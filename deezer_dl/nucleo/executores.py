"""Infraestrutura assíncrona compartilhada: pools, grupo e ponte.

Antes, cada modo criava o seu ``ThreadPoolExecutor``/fio daemon ou
caía no executor padrão do laço (``asyncio.to_thread``): escrita do
download, scan da biblioteca, hash/FFT, capa e letra disputavam as
mesmas threads sem teto pensado para o a-Shell, e um scan grande
podia deixar a escrita esperando atrás de leitura de tags. Aqui
cada classe de trabalho bloqueante tem pool dedicado, preguiçoso
(nasce no primeiro uso) e compartilhado pelo processo:

* ``escrita`` (8): gravar bytes do download e tags do pós -- nunca
  espera atrás de scan/capa (mesmo teto dos irmãos qobuz/tidal);
* ``disco`` (4): operações de arquivo/pasta e relatórios (mesmo
  teto do ``disco`` do ultra-core);
* ``scan`` (4): leitura de biblioteca/duplicatas/retroativos e
  sondagem de existentes (mesmo teto dos irmãos);
* ``cpu`` (2): hash, FFT do espectro e afins -- CPU de verdade,
  mais fios só esquentam o aparelho (mesmo teto do ultra-core);
* ``letras`` (3): busca de letra, que é rede com cooldown de 429
  (mesmo teto do qobuz);
* ``rede`` (4): capa (Apple/Deezer) e consultas pontuais -- capa é
  extra e não disputa banda com o áudio (teto que ``capas_do_plano``
  já usava).

``letras``/``rede`` são pools de fios **daemon**: capa/letra têm
prazo com abandono de propósito (provedor pendurado não segura o
lote) e fio não-daemon prenderia a saída do processo no
``atexit`` do ``concurrent.futures`` mesmo abandonado. As demais
categorias usam ``ThreadPoolExecutor`` comum: trabalho de
escrita/disco/scan/cpu entregue ao pool termina antes de o
processo sair, como nos irmãos.

Contexto (``contextvars``): ``submit`` direto roda isolado, com
contexto vazio explícito -- no build free-threaded (3.15t) o fio
novo herdaria o contexto do criador e um ``ContextVar.set`` sem
reset vazaria para a tarefa seguinte no mesmo fio. Quem quer
propagar usa :func:`rodar`, que copia o contexto de quem chama
como o ``asyncio.to_thread`` fazia.

Regra de uso: função rodando num pool não deve esperar outra do
MESMO pool (submeter e bloquear no resultado pode travar a fila
limitada inteira). Quem orquestra esperando resultado de outra
categoria usa categoria distinta da dos trabalhadores -- é o
desenho da capa (orquestração fora do pool, busca em ``rede``).
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import queue
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from typing import Any, TypeVar

_T = TypeVar("_T")

# Tetos por categoria (ver docstring do módulo). Pequenos de
# propósito: o alvo é o a-Shell/iPhone, não um servidor.
_TETOS: dict[str, int] = {
    "escrita": 8,
    "disco": 4,
    "scan": 4,
    "cpu": 2,
    "letras": 3,
    "rede": 4,
}
# Categorias abandonáveis: fio daemon, prazo vencido abandona sem
# prender a saída do processo (capa/letra penduradas).
_ABANDONAVEIS = frozenset({"letras", "rede"})
# Apelidos dos irmãos, para quem migra código do qobuz/tidal:
# ``pos`` (pós-processamento) é escrita de tags/verificação e
# ``heavy``/``pesado`` é o trabalho pesado de CPU/disco do pós.
_APELIDOS = {"pos": "escrita", "heavy": "cpu", "pesado": "cpu"}

_pools: dict[str, Executor] = {}
_trava = threading.Lock()
_local = threading.local()


def categoria_canonica(nome: str) -> str:
    """Nome canônico da categoria (resolve apelido); erro se desconhecida."""
    canonica = _APELIDOS.get(str(nome or "").strip().lower(), str(nome or "").strip().lower())
    if canonica not in _TETOS:
        raise ValueError(f"executor desconhecido: {nome!r} (vale {', '.join(sorted(_TETOS))})")
    return canonica


def tetos() -> dict[str, int]:
    """Tetos de fios por categoria (documentação/testes)."""
    return dict(_TETOS)


def isolada(funcao: Callable[..., _T]) -> Callable[..., _T]:
    """``funcao`` rodando com contexto vazio, sem herdar o de quem chama.

    Para fio cru/de fundo e ``submit`` direto: mesmo comportamento
    no build com GIL (fio nasce vazio) e no free-threaded (fio novo
    herdaria o contexto do criador). Contexto novo a cada chamada:
    um mesmo ``Context`` não pode ser entrado ao mesmo tempo em
    fios diferentes.
    """

    @functools.wraps(funcao)
    def embrulho(*args: Any, **kwargs: Any) -> _T:
        return contextvars.Context().run(partial(funcao, *args, **kwargs))

    return embrulho


def thread_isolada(
    alvo: Callable[[], Any],
    *,
    daemon: bool | None = None,
    nome: str | None = None,
) -> threading.Thread:
    """Fio (ainda não iniciado) que roda ``alvo`` com contexto vazio."""
    return threading.Thread(target=isolada(alvo), daemon=daemon, name=nome)


def _marcando(categoria: str, funcao: Callable[..., _T]) -> Callable[..., _T]:
    """Marca o fio como trabalhador da categoria durante a tarefa.

    É o que permite detectar espera aninhada no mesmo pool
    (:func:`esta_no_pool`) e degradar para sequencial em vez de
    travar a fila limitada inteira.
    """

    @functools.wraps(funcao)
    def embrulho(*args: Any, **kwargs: Any) -> _T:
        categorias: set[str] = getattr(_local, "categorias", None) or set()
        _local.categorias = categorias
        categorias.add(categoria)
        try:
            return funcao(*args, **kwargs)
        finally:
            categorias.discard(categoria)

    return embrulho


def esta_no_pool(nome: str) -> bool:
    """True se o fio atual já é trabalhador da categoria ``nome``."""
    return categoria_canonica(nome) in (getattr(_local, "categorias", None) or set())


class _PoolIsolado(ThreadPoolExecutor):
    """``ThreadPoolExecutor`` sem vazamento de contexto entre tarefas."""

    def __init__(self, categoria: str, max_workers: int) -> None:
        self.categoria = categoria
        super().__init__(max_workers=max_workers, thread_name_prefix=f"dzdl-{categoria}")

    def submit(self, fn: Callable[..., _T], /, *args: Any, **kwargs: Any) -> Future[_T]:
        return super().submit(_marcando(self.categoria, isolada(fn)), *args, **kwargs)


class _PoolDaemon(Executor):
    """Pool limitado de fios daemon, para trabalho abandonável.

    Mesmo contrato de ``submit``/``map``/``shutdown`` do
    ``ThreadPoolExecutor``, mas os fios são daemon: tarefa
    abandonada por prazo (capa/letra pendurada) não prende a saída
    do processo. Os fios nascem sob demanda até o teto e ficam
    reaproveitados; ``shutdown(cancel_futures=True)`` cancela o
    que ainda está na fila. Tarefa abandonada rodando
    (:meth:`abandonar`) aposenta o fio dela e um substituto nasce
    para a fila não ficar refém de provedor pendurado -- sem
    isso, quatro buscas de capa penduradas consumiam o pool
    ``rede`` pelo resto do processo. O fio aposentado sai ao
    terminar a tarefa abandonada; o total de fios tem teto
    (3x o da categoria) para abandono em massa não virar enxame.
    """

    def __init__(self, categoria: str, max_workers: int) -> None:
        self.categoria = categoria
        self._max_workers = max(1, int(max_workers))
        self._fila: queue.SimpleQueue[tuple[Future[Any], Callable[[], Any]] | None] = queue.SimpleQueue()
        self._trava = threading.Lock()
        self._fios: list[threading.Thread] = []
        self._ociosos = 0
        self._encerrado = False
        self._na_fila: set[Future[Any]] = set()
        self._executando: dict[Future[Any], threading.Thread] = {}
        self._aposentados: set[threading.Thread] = set()
        self._sequencia = 0

    def submit(self, fn: Callable[..., _T], /, *args: Any, **kwargs: Any) -> Future[_T]:
        futuro: Future[_T] = Future()
        chamada = _marcando(self.categoria, isolada(partial(fn, *args, **kwargs)))
        with self._trava:
            if self._encerrado:
                raise RuntimeError("pool já encerrado; não aceita tarefa nova")
            self._na_fila.add(futuro)
            ativos = len(self._fios) - len(self._aposentados)
            # Nasce fio se a fila passa dos ociosos: só olhar
            # ``_ociosos == 0`` deixava pool recriado com 1 fio
            # ocioso atendendo a fila inteira sozinho.
            if ativos < self._max_workers and len(self._na_fila) > self._ociosos:
                self._nascer_locked()
        self._fila.put((futuro, chamada))
        return futuro

    def _nascer_locked(self) -> None:
        fio = threading.Thread(
            target=self._trabalhar,
            name=f"dzdl-{self.categoria}-{self._sequencia}",
            daemon=True,
        )
        self._sequencia += 1
        self._fios.append(fio)
        fio.start()

    def abandonar(self, futuro: Future[Any]) -> bool:
        """Abandona a espera e repõe a capacidade do pool.

        Na fila: cancela e nem começa. Rodando: aposenta o fio
        (ele sai ao terminar a tarefa abandonada) e nasce um
        substituto se ninguém está ocioso, até o teto de fios.
        Devolve False se já terminou ou o teto de fios foi
        atingido (aí a fila espera o prazo de quem chama).
        """
        with self._trava:
            if futuro.done():
                return False
            if futuro in self._na_fila:
                return futuro.cancel()
            fio = self._executando.get(futuro)
            if fio is None or fio in self._aposentados or self._encerrado:
                return False
            if len(self._fios) >= self._max_workers * 3:
                return False
            self._aposentados.add(fio)
            if self._ociosos == 0:
                self._nascer_locked()
            return True

    def _trabalhar(self) -> None:
        while True:
            with self._trava:
                self._ociosos += 1
            try:
                item = self._fila.get()
            finally:
                with self._trava:
                    self._ociosos -= 1
            if item is None:  # sentinela do shutdown
                return
            futuro, chamada = item
            with self._trava:
                self._na_fila.discard(futuro)
                self._executando[futuro] = threading.current_thread()
            if not futuro.set_running_or_notify_cancel():
                with self._trava:
                    self._executando.pop(futuro, None)
                continue  # cancelada na fila: nem começa
            try:
                resultado = chamada()
            except BaseException as exc:  # repassado a quem espera
                futuro.set_exception(exc)
            else:
                futuro.set_result(resultado)
            with self._trava:
                self._executando.pop(futuro, None)
                aposentado = threading.current_thread() in self._aposentados
                if aposentado:
                    self._aposentados.discard(threading.current_thread())
                    if threading.current_thread() in self._fios:
                        self._fios.remove(threading.current_thread())
            if aposentado:
                return  # fio aposentado pelo abandono: substituto já nasceu

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._trava:
            if self._encerrado:
                fios = list(self._fios)
            else:
                self._encerrado = True
                fios = list(self._fios)
                if cancel_futures:
                    for futuro in list(self._na_fila):
                        futuro.cancel()
            # Uma sentinela por fio: quem está ocupado sai ao
            # terminar a tarefa atual; tarefa abandonada em fio
            # daemon não segura o shutdown(wait=False) nem a saída.
            for _ in fios:
                self._fila.put(None)
        if wait:
            atual = threading.current_thread()
            for fio in fios:
                if fio is not atual:
                    fio.join()


def executor(nome: str) -> Executor:
    """Pool dedicado da categoria, criado no primeiro uso e reaproveitado.

    Reaproveitado entre laços de eventos: ``asyncio.run`` repetido
    no mesmo processo usa os mesmos pools.
    """
    categoria = categoria_canonica(nome)
    atual = _pools.get(categoria)
    if atual is None:
        with _trava:
            atual = _pools.get(categoria)
            if atual is None:
                if categoria in _ABANDONAVEIS:
                    atual = _PoolDaemon(categoria, _TETOS[categoria])
                else:
                    atual = _PoolIsolado(categoria, _TETOS[categoria])
                _pools[categoria] = atual
    return atual


def submeter(nome: str, funcao: Callable[..., _T], /, *args: Any, **kwargs: Any) -> Future[_T]:
    """Entrega ``funcao`` ao pool da categoria (contexto isolado).

    Para chamador síncrono que quer prazo/abandono: ``futuro.result
    (timeout=...)`` vencido abandona a espera chamando
    :func:`abandonar` (repõe a capacidade nas categorias
    ``rede``/``letras``, de fios daemon que não prendem a saída).
    """
    return executor(nome).submit(funcao, *args, **kwargs)


def abandonar(nome: str, futuro: Future[Any]) -> bool:
    """Abandona ``futuro`` do pool sem consumir a capacidade dele.

    Nas categorias abandonáveis (``rede``/``letras``), tarefa
    rodando aposenta o fio e um substituto nasce (ver
    ``_PoolDaemon.abandonar``); nas demais, só cancela o que
    ainda está na fila. Quem espera com prazo deve chamar isto
    ao vencer, em vez de só ``futuro.cancel()``.
    """
    pool = executor(nome)
    if isinstance(pool, _PoolDaemon):
        return pool.abandonar(futuro)
    return futuro.cancel()


async def rodar(nome: str, funcao: Callable[..., _T], /, *args: Any, **kwargs: Any) -> _T:
    """``funcao(*args, **kwargs)`` no pool dedicado, com o contexto atual.

    Preserva o ``contextvars`` de quem chama, como o
    ``asyncio.to_thread`` fazia (vista da árvore, settings da
    operação). Cancelar quem espera não mata o fio (igual ao
    ``to_thread``): o trabalho já entregue termina; quem chama
    trata o estado. Tarefa ainda na fila, porém, é cancelada e
    nem começa -- cancelamento não deixa trabalho órfão enfileirado.
    """
    contexto = contextvars.copy_context()
    chamada = partial(contexto.run, partial(funcao, *args, **kwargs))
    laco = asyncio.get_running_loop()
    futuro = executor(nome).submit(chamada)
    try:
        return await asyncio.wrap_future(futuro, loop=laco)
    except asyncio.CancelledError:
        abandonar(nome, futuro)
        raise


async def rodar_isolado(funcao: Callable[..., _T], /, *args: Any, **kwargs: Any) -> _T:
    """Orquestração bloqueante em fio daemon próprio, fora dos pools.

    Para quem espera resultado de um pool (ex.: resolver a capa
    pendente, que aguarda buscas do pool ``rede``): rodar dentro do
    próprio pool travaria a fila limitada, e no executor padrão do
    laço disputaria sem teto com o resto. Um fio por chamada,
    limitado por quem chama (workers do lote); contexto preservado
    como em :func:`rodar`; cancelar quem espera abandona o fio
    daemon (o prazo de quem orquestra continua valendo dentro dele).
    """
    contexto = contextvars.copy_context()
    laco = asyncio.get_running_loop()
    futuro: asyncio.Future[_T] = laco.create_future()

    def _alvo() -> None:
        try:
            resultado = contexto.run(partial(funcao, *args, **kwargs))
        except BaseException as exc:  # repassado a quem espera
            erro = exc  # ``exc`` some ao sair do except; a entrega é tardia

            def _falhar() -> None:
                if not futuro.done():
                    futuro.set_exception(erro)

            try:
                laco.call_soon_threadsafe(_falhar)
            except RuntimeError:
                pass  # laço já fechou: resultado tardio descartado
        else:

            def _entregar() -> None:
                if not futuro.done():
                    futuro.set_result(resultado)

            try:
                laco.call_soon_threadsafe(_entregar)
            except RuntimeError:
                pass

    threading.Thread(target=isolada(_alvo), name="dzdl-orquestracao", daemon=True).start()
    return await futuro


async def mapear(
    nome: str,
    funcao: Callable[[Any], _T],
    itens: Iterable[Any],
    *,
    limite: int | None = None,
) -> list[_T]:
    """Aplica ``funcao`` bloqueante aos itens no pool, em ordem.

    No máximo ``limite`` (teto da categoria por padrão) ao mesmo
    tempo e sem materializar uma tarefa por item além da janela:
    lote grande não vira lote de tarefas. Exceção de um item
    propaga depois de cancelar a janela pendente (quem chama
    decide se é falha do item ou do lote, como antes na série).
    """
    lista = list(itens)
    if not lista:
        return []
    categoria = categoria_canonica(nome)
    janela = max(1, min(int(limite or _TETOS[categoria]), _TETOS[categoria], len(lista)))
    resultados: list[Any] = [None] * len(lista)
    proximo = 0
    pendentes: dict[int, asyncio.Task[_T]] = {}
    try:
        while proximo < len(lista) or pendentes:
            while proximo < len(lista) and len(pendentes) < janela:
                pendentes[proximo] = asyncio.ensure_future(rodar(categoria, funcao, lista[proximo]))
                proximo += 1
            indice = min(pendentes)
            resultados[indice] = await pendentes.pop(indice)
    except BaseException:
        for tarefa in pendentes.values():
            tarefa.cancel()
        if pendentes:
            await asyncio.gather(*pendentes.values(), return_exceptions=True)
        raise
    return resultados


def encerrar_pools(*, esperar: bool = True) -> None:
    """Encerra os pools criados; o próximo uso cria outros.

    Para testes e fechamento ordenado. Com ``esperar=False`` não
    bloqueia em tarefa pendurada (categorias abandonáveis saem
    como daemon de qualquer forma).
    """
    with _trava:
        atuais = list(_pools.values())
        _pools.clear()
    for atual in atuais:
        atual.shutdown(wait=esperar, cancel_futures=not esperar)


# ---------------------------------------------------------------------------
# Grupo de tarefas: TaskGroup no Python 3.11+, reserva manual no 3.10.
# ---------------------------------------------------------------------------


class GrupoDeErros(Exception):
    """Várias tarefas falharam (reserva do 3.10, sem ``ExceptionGroup``).

    No 3.11+ o grupo nativo levanta ``ExceptionGroup``/
    ``BaseExceptionGroup``; no 3.10, com mais de uma exceção, esta
    classe carrega todas em ``exceptions``. Com uma só, a exceção
    original propaga como ela mesma nos dois caminhos de reserva
    de erro único -- quem chama trata a falha, não o embrulho.
    """

    def __init__(self, mensagem: str, excecoes: Iterable[BaseException]) -> None:
        self.exceptions = tuple(excecoes)
        super().__init__(mensagem)


class _GrupoManual:
    """Reserva do ``asyncio.TaskGroup`` para o Python 3.10.

    Mesma semântica que importa aqui: sair do bloco espera todas;
    exceção no corpo ou numa tarefa cancela as demais e espera o
    cancelamento assentar antes de propagar; cancelamento de quem
    espera cancela as filhas e propaga ``CancelledError``.
    """

    def __init__(self) -> None:
        self._tarefas: list[asyncio.Task[Any]] = []

    def create_task(
        self,
        coro: Awaitable[_T],
        *,
        name: str | None = None,
        context: contextvars.Context | None = None,
    ) -> asyncio.Task[_T]:
        if context is not None:
            # Contexto explícito só existe no TaskGroup nativo
            # (3.11+); recusar antes de agendar, sem tarefa órfã.
            raise TypeError("context explícito exige Python 3.11+ (TaskGroup nativo)")
        tarefa: asyncio.Task[_T] = asyncio.ensure_future(coro)
        if name:
            tarefa.set_name(name)
        self._tarefas.append(tarefa)
        return tarefa

    async def __aenter__(self) -> _GrupoManual:
        return self

    async def __aexit__(self, tipo: Any, valor: Any, _tb: Any) -> bool:
        if not self._tarefas:
            return False
        try:
            if valor is not None:
                # Corpo falhou (ou cancelamento): cancela as filhas
                # e espera assentarem antes de propagar o original.
                for tarefa in self._tarefas:
                    tarefa.cancel()
                await asyncio.gather(*self._tarefas, return_exceptions=True)
                return False
            # Espera todas; a primeira falha cancela as restantes,
            # como o TaskGroup nativo faz.
            pendentes = set(self._tarefas)
            erros: list[BaseException] = []
            while pendentes:
                concluidas, pendentes = await asyncio.wait(pendentes, return_when=asyncio.FIRST_EXCEPTION)
                for tarefa in concluidas:
                    if tarefa.cancelled():
                        continue
                    exc = tarefa.exception()
                    if exc is not None:
                        erros.append(exc)
                if erros and pendentes:
                    for tarefa in pendentes:
                        tarefa.cancel()
                    await asyncio.gather(*pendentes, return_exceptions=True)
                    for tarefa in pendentes:
                        if not tarefa.cancelled():
                            exc = tarefa.exception()
                            if exc is not None and not isinstance(exc, asyncio.CancelledError):
                                erros.append(exc)
                    break
            if len(erros) == 1:
                raise erros[0]
            if erros:
                raise GrupoDeErros(f"{len(erros)} tarefas falharam no grupo", erros)
            return False
        except asyncio.CancelledError:
            # Quem esperava foi cancelado: filhas cancelam junto e
            # o cancelamento propaga (nunca vira erro de tarefa).
            for tarefa in self._tarefas:
                tarefa.cancel()
            await asyncio.gather(*self._tarefas, return_exceptions=True)
            raise


@asynccontextmanager
async def grupo_tarefas() -> AsyncIterator[Any]:
    """Grupo de tarefas estruturado, igual em todo Python suportado.

    Uso::

        async with grupo_tarefas() as grupo:
            tarefa = grupo.create_task(coro())
        resultado = tarefa.result()

    Python 3.11+ usa ``asyncio.TaskGroup`` nativo (a preferência
    do dono); 3.10 usa a reserva manual com a mesma semântica de
    espera/cancelamento. Diferença conhecida: várias exceções no
    3.11+ viram ``ExceptionGroup`` e no 3.10 :class:`GrupoDeErros`.
    """
    if sys.version_info >= (3, 11):
        async with asyncio.TaskGroup() as grupo:
            yield grupo
    else:
        async with _GrupoManual() as grupo_manual:
            yield grupo_manual


async def agrupar(*coros: Awaitable[_T]) -> list[_T]:
    """Roda as corrotinas no grupo e devolve os resultados em ordem.

    Falha de uma cancela as demais (semântica do grupo); quem quer
    resultado parcial trata a exceção dentro da própria corrotina.
    """
    tarefas: list[asyncio.Task[_T]] = []
    async with grupo_tarefas() as grupo:
        for coro in coros:
            tarefas.append(grupo.create_task(coro))
    return [tarefa.result() for tarefa in tarefas]


# ---------------------------------------------------------------------------
# Ponte síncrona: corrotina a partir de código síncrono, sem travar o laço.
# ---------------------------------------------------------------------------


def executar_sync(
    fabrica: Callable[[], Awaitable[_T]],
    *,
    prazo_s: float | None = None,
) -> _T:
    """Roda a corrotina de ``fabrica()`` e devolve o resultado, síncrono.

    Sem laço rodando no fio atual: ``asyncio.run`` direto. Com
    laço rodando (chamador async chamando API síncrona legada): a
    corrotina roda em fio daemon próprio com laço próprio -- nunca
    bloqueia nem reentra no laço de quem chama. ``prazo_s`` vencido
    levanta ``TimeoutError`` e abandona o fio daemon (o trabalho
    tardio é descartado); sem prazo, espera o fim e propaga a
    exceção original. O contexto de quem chama é preservado nos
    dois caminhos.
    """
    contexto = contextvars.copy_context()

    def _rodar() -> _T:
        return contexto.run(lambda: asyncio.run(_com_prazo(fabrica, prazo_s)))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _rodar()
    resultado: dict[str, Any] = {}

    def _alvo() -> None:
        try:
            resultado["valor"] = _rodar()
        except BaseException as exc:  # repassado a quem chama
            resultado["erro"] = exc

    fio = threading.Thread(target=isolada(_alvo), name="dzdl-ponte-sync", daemon=True)
    fio.start()
    fio.join(prazo_s)
    if fio.is_alive():
        raise TimeoutError(f"operação assíncrona passou do prazo ({prazo_s:g}s)")
    if "erro" in resultado:
        raise resultado["erro"]
    return resultado["valor"]


async def _com_prazo(fabrica: Callable[[], Awaitable[_T]], prazo_s: float | None) -> _T:
    if prazo_s is None:
        return await fabrica()
    try:
        return await asyncio.wait_for(fabrica(), timeout=max(0.0, float(prazo_s)))
    except (asyncio.TimeoutError, TimeoutError) as exc:
        raise TimeoutError(f"operação assíncrona passou do prazo ({prazo_s:g}s)") from exc


__all__ = [
    "GrupoDeErros",
    "abandonar",
    "agrupar",
    "categoria_canonica",
    "encerrar_pools",
    "esta_no_pool",
    "executar_sync",
    "executor",
    "grupo_tarefas",
    "isolada",
    "mapear",
    "rodar",
    "rodar_isolado",
    "submeter",
    "tetos",
    "thread_isolada",
]
