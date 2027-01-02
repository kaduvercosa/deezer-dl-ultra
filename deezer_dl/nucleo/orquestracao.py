"""Orquestração assíncrona uniforme dos comandos fora do download.

Fronteira única igual à dos irmãos ultra: ``asyncio.run`` só na
borda da CLI (``rodar_na_borda``/``fronteira_comando``), comandos
entram por corrotinas e nada que bloqueia roda no laço. O trabalho
bloqueante vai para os pools dedicados de
:mod:`deezer_dl.nucleo.executores` (``em_fio``/``perguntar``/
``mapa_em_fio`` por categoria), o grupo estruturado é o
``grupo_tarefas`` de lá (``TaskGroup`` no 3.11+, reserva manual no
3.10) e processo filho é o de :mod:`deezer_dl.nucleo.processos`
(prazo/cancelamento matam o grupo inteiro). Este módulo é só a
porta dos comandos: nenhuma infra duplicada.

``mapa_limitado`` preserva a ordem dos resultados e chama
``ao_concluir`` na ordem de conclusão, no laço (checkpoint dos
retroativos), como o mapa de threads fazia. Cancelar um
``await em_fio(...)`` não mata a thread (limite do Python, igual à
capa/letra do plano): a tarefa ainda na fila nem começa e o
resultado tardio é descartado.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager, contextmanager, nullcontext
from functools import wraps
from typing import Any, TypeVar, cast

from deezer_dl.nucleo import executores, processos
from deezer_dl.nucleo.processos import ResultadoProcesso

_T = TypeVar("_T")
_R = TypeVar("_R")

# Nome que os comandos/testes já usam; é o mesmo resultado de
# ``processos`` (returncode/stdout/stderr em bytes).
ResultadoSubprocesso = ResultadoProcesso


def rodar_na_borda(corrotina: Coroutine[Any, Any, _R]) -> _R:
    """Único ``asyncio.run`` do programa: a borda síncrona da CLI."""
    return asyncio.run(corrotina)


def fronteira_comando(funcao: Callable[..., Coroutine[Any, Any, _R]]) -> Callable[..., Any]:
    """Comando async com porta síncrona compatível.

    Fora de um laço (``main``, testes, delegação), roda a corrotina
    na borda e devolve o resultado; dentro do laço, devolve a
    corrotina para o chamador aguardar -- nunca um ``asyncio.run``
    aninhado. A API pública síncrona antiga continua valendo sem
    duplicar o corpo do comando.
    """

    @wraps(funcao)
    def envelope(*args: Any, **kwargs: Any) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return rodar_na_borda(funcao(*args, **kwargs))
        return funcao(*args, **kwargs)

    # Atributo dinâmico lido por testes/delegação (hasattr/getattr).
    cast(Any, envelope).__async_original__ = funcao
    return envelope


async def chamar(funcao: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Chama seam síncrono ou async e aguarda só se for aguardável.

    Mantém os pontos de substituição (monkeypatch/teste e módulos
    ainda síncronos) sem obrigar cada chamador a saber se o alvo já
    migrou para corrotina.
    """
    resultado = funcao(*args, **kwargs)
    if inspect.isawaitable(resultado):
        return await resultado
    return resultado


async def em_fio(
    funcao: Callable[..., _R],
    *args: Any,
    categoria: str = "disco",
    **kwargs: Any,
) -> _R:
    """Bloqueio síncrono fora do laço, no pool dedicado da categoria.

    ``categoria`` é a classe do trabalho (``scan`` leitura/tags,
    ``escrita`` gravação, ``rede`` cliente síncrono legado,
    ``letras``, ``cpu``, ``disco`` o resto): teto pensado para o
    a-Shell, sem disputar o executor padrão do laço.
    ``categoria="isolado"`` é o fluxo interativo/orquestração que
    espera gente ou outro pool: fio daemon próprio, sem ocupar
    vaga limitada.
    """
    if categoria == "isolado":
        return await executores.rodar_isolado(funcao, *args, **kwargs)
    return await executores.rodar(categoria, funcao, *args, **kwargs)


_leituras_terminal = 0
_lock_leituras = threading.Lock()


@contextmanager
def registrar_leitura_terminal() -> Iterator[None]:
    """Marca leitura de terminal em curso, no próprio fio.

    O registro só sai quando a leitura termina de verdade: se o
    Ctrl+C cancela a corrotina, o fio do ``input()`` continua
    preso no stdin segurando o lock dele, e a borda precisa
    saber disso p/ sair 130 sem o shutdown travar/abortar.
    """
    global _leituras_terminal
    with _lock_leituras:
        _leituras_terminal += 1
    try:
        yield
    finally:
        with _lock_leituras:
            _leituras_terminal -= 1


def prompt_bloqueado() -> bool:
    """Há leitura de terminal ainda esperando resposta?"""
    with _lock_leituras:
        return _leituras_terminal > 0


def ler_terminal(prompt: str) -> str:
    """``input`` registrado (login/assistente/busca inclusos)."""
    with registrar_leitura_terminal():
        return input(prompt)


async def perguntar(prompt: str, ler: Callable[[str], str] | None = None) -> str:
    """``input`` fora do laço; EOF propaga como no caminho síncrono.

    A espera é do usuário no vigia de demora
    (``aguardando_usuario``): pensar na resposta não dispara
    linha viva/permanente de "Aguardando" nem conta como demora
    da etapa seguinte -- o vigia volta a contar depois da
    resposta, quando o trabalho de verdade começa (a-Shell
    incluso, onde o prompt espera sem TTY).
    """
    try:
        from ultra_core.demora import vigiar

        contexto: Any = vigiar("Escolha", aguardando_usuario=True)
    except Exception:  # núcleo sem vigia: prompt segue igual
        contexto = nullcontext()

    def _ler_registrado() -> str:
        with registrar_leitura_terminal():
            return (ler if ler is not None else input)(prompt)

    with contexto:
        return await executores.rodar_isolado(_ler_registrado)


async def chamar_metodo_async(objeto: Any, nome: str, *args: Any, **kwargs: Any) -> Any:
    """``objeto.<nome>_async`` quando existe; sync legado no pool ``rede``.

    Quem sobrescreve só o método síncrono (dublê/subclasse legada)
    continua mandando: o ``*_async`` herdado/delegado não contorna
    a sobrescrita -- senão a falha simulada sumia e a chamada real
    acontecia por baixo.
    """
    funcao_async = getattr(objeto, f"{nome}_async", None)
    if funcao_async is not None:
        mro = type(objeto).__mro__
        dono_sync = next((c for c in mro if nome in c.__dict__), None)
        dono_async = next((c for c in mro if f"{nome}_async" in c.__dict__), None)
        if dono_sync is None or (dono_async is not None and mro.index(dono_sync) >= mro.index(dono_async)):
            return await funcao_async(*args, **kwargs)
    return await executores.rodar("rede", getattr(objeto, nome), *args, **kwargs)


class _Grupo:
    """Adaptador ``criar_task`` sobre o grupo de ``executores``."""

    def __init__(self, grupo: Any) -> None:
        self._grupo = grupo

    def criar_task(self, corrotina: Awaitable[_R], *, nome: str | None = None) -> asyncio.Task[_R]:
        return self._grupo.create_task(corrotina, name=nome)


@asynccontextmanager
async def grupo_tarefas() -> AsyncIterator[_Grupo]:
    """Grupo estruturado: falha/cancelamento cancela as irmãs.

    3.11+ usa ``asyncio.TaskGroup``; 3.10 usa a reserva manual com
    o mesmo comportamento observável (primeira exceção propaga,
    nenhuma tarefa fica órfã) -- ver ``executores.grupo_tarefas``.
    """
    async with executores.grupo_tarefas() as grupo:
        yield _Grupo(grupo)


async def mapa_limitado(
    itens: Iterable[_T],
    funcao: Callable[[_T], Any],
    limite: int,
    *,
    ao_concluir: Callable[[Any], Any] | None = None,
) -> list[Any]:
    """Mapa concorrente limitado, resultados na ordem de entrada.

    ``funcao`` pode ser corrotina ou função comum (o retorno
    aguardável é aguardado). ``ao_concluir(resultado)`` roda no
    laço, na ordem de conclusão -- é o checkpoint por arquivo dos
    retroativos. Falha ou cancelamento cancela as irmãs pelo grupo.
    """
    lista = list(itens)
    if not lista:
        return []
    teto = max(1, min(int(limite or 1), 8, len(lista)))
    semaforo = asyncio.Semaphore(teto)
    resultados: list[Any] = [None] * len(lista)

    async def executar(indice: int, item: _T) -> tuple[int, Any]:
        async with semaforo:
            resultado = funcao(item)
            if inspect.isawaitable(resultado):
                resultado = await resultado
            return indice, resultado

    async with grupo_tarefas() as grupo:
        tarefas = [grupo.criar_task(executar(indice, item)) for indice, item in enumerate(lista)]
        for concluida in asyncio.as_completed(tarefas):
            indice, resultado = await concluida
            resultados[indice] = resultado
            if ao_concluir is not None:
                retorno = ao_concluir(resultado)
                if inspect.isawaitable(retorno):
                    await retorno
    return resultados


async def mapa_em_fio(
    itens: Iterable[_T],
    funcao: Callable[[_T], _R],
    limite: int,
    *,
    categoria: str = "scan",
    ao_concluir: Callable[[Any], Any] | None = None,
) -> list[_R]:
    """``mapa_limitado`` p/ função síncrona bloqueante, no pool da categoria.

    Substitui o ``ThreadPoolExecutor`` do planejamento/retroativo:
    cada item roda no pool dedicado (teto da categoria por cima do
    ``limite`` pedido), o laço segue livre p/ progresso/
    cancelamento e a ordem é a de entrada.
    """

    async def executar(item: _T) -> _R:
        return await em_fio(funcao, item, categoria=categoria)

    return await mapa_limitado(itens, executar, limite, ao_concluir=ao_concluir)


async def executar_subprocesso(
    argv: Sequence[str],
    *,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    entrada: bytes | None = None,
    capturar: bool = True,
) -> ResultadoSubprocesso:
    """Processo filho async com prazo/cancelamento limpos.

    ``capturar=False`` herda stdin/stdout/stderr do terminal (a
    delegação da fila mostra as telas do programa dono ao vivo).
    Estourar o prazo levanta ``TimeoutError`` já com o grupo morto;
    cancelar a tarefa também mata o grupo.
    """
    return await processos.executar_processo(
        argv, entrada=entrada, prazo_s=timeout, cwd=cwd, env=env, capturar=capturar
    )


async def executar_shell(
    comando: str,
    *,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    entrada: bytes | None = None,
) -> ResultadoSubprocesso:
    """Shell do usuário (hook configurado), mesmo prazo/kill."""
    return await processos.executar_shell(comando, entrada=entrada, prazo_s=timeout, cwd=cwd, env=env)


__all__ = [
    "ResultadoSubprocesso",
    "chamar",
    "chamar_metodo_async",
    "em_fio",
    "executar_shell",
    "executar_subprocesso",
    "fronteira_comando",
    "grupo_tarefas",
    "mapa_em_fio",
    "mapa_limitado",
    "perguntar",
    "rodar_na_borda",
]
