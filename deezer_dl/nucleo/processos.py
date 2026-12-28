"""Subprocesso assíncrono com prazo, kill e cancelamento limpos.

Um único caminho para ``ffmpeg``/``ffprobe``, comando de hook e
processos pontuais: ``asyncio.create_subprocess_exec`` (ou
``_shell`` para o comando do usuário, que é shell de propósito),
entrada/saída por pipe, teto de parede com ``kill`` + espera da
morte (nada de processo órfão segurando arquivo) e cancelamento
de quem espera também matando o processo antes de propagar.

Limites honestos:

* No iOS/a-Shell não há ``fork``/``exec`` de verdade: comandos
  nativos do a-Shell (``progress``, ``openurl``) e o ``ffmpeg``
  de lá só funcionam pelo ``subprocess.run`` que o próprio
  a-Shell intercepta. Quem chama nesses caminhos mantém o
  síncrono no iOS (ver ``cli/atalho.py``/``cli/login.py``) e usa
  este helper fora dele; hook nem tenta no iOS, como antes.
* Laço sem suporte a subprocesso (``SelectorEventLoop`` no
  Windows) levanta ``NotImplementedError`` na criação: quem chama
  degrada com aviso, igual aos irmãos.
"""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deezer_dl.nucleo.executores import executar_sync


@dataclass(frozen=True)
class ResultadoProcesso:
    """Saída completa de um processo encerrado (bytes, sem decode)."""

    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""

    def texto_stdout(self) -> str:
        return self.stdout.decode("utf-8", "replace")

    def texto_stderr(self) -> str:
        return self.stderr.decode("utf-8", "replace")


async def _matar_e_esperar(processo: Any) -> None:
    """Kill + espera da morte, mesmo sob cancelamento repetido.

    Sem esperar, o processo morto vira zumbi/órfão segurando
    pipe/arquivo; sem ``shield``, um segundo cancelamento durante
    a espera abandonaria o processo ainda vivo.
    """
    # Grupo inteiro: comando de shell/ffmpeg pode ter filhos
    # segurando os pipes -- matar só o pai deixava o filho vivo e
    # o ``communicate`` esperando o EOF dele até o fim natural.
    try:
        if os.name == "posix" and processo.pid:
            os.killpg(os.getpgid(processo.pid), signal.SIGKILL)
        else:
            processo.kill()
    except (ProcessLookupError, OSError):
        try:
            processo.kill()
        except (ProcessLookupError, OSError):
            pass  # já terminou sozinho entre o prazo e o kill
    esperar = asyncio.ensure_future(processo.wait())
    while not esperar.done():
        try:
            await asyncio.shield(esperar)
        except asyncio.CancelledError:
            continue  # cancelamento novo não abandona o processo


async def _comunicar(
    processo: Any,
    entrada: bytes | None,
    prazo_s: float | None,
) -> ResultadoProcesso:
    try:
        if prazo_s is None:
            stdout, stderr = await processo.communicate(entrada)
        else:
            stdout, stderr = await asyncio.wait_for(
                processo.communicate(entrada), timeout=max(0.0, float(prazo_s))
            )
    except (asyncio.TimeoutError, TimeoutError) as exc:
        await _matar_e_esperar(processo)
        raise TimeoutError(f"processo passou do prazo ({prazo_s:g}s) e foi interrompido") from exc
    except asyncio.CancelledError:
        await _matar_e_esperar(processo)
        raise
    return ResultadoProcesso(
        returncode=int(processo.returncode or 0),
        stdout=stdout or b"",
        stderr=stderr or b"",
    )


async def executar_processo(
    argv: Sequence[str],
    *,
    entrada: bytes | None = None,
    prazo_s: float | None = None,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    capturar: bool = True,
) -> ResultadoProcesso:
    """Roda ``argv`` sem shell e devolve código + saída completa.

    ``entrada=None`` fecha o stdin (``DEVNULL``); bytes vão pelo
    pipe. ``prazo_s`` vencido mata o processo, espera a morte e
    levanta ``TimeoutError``; cancelar quem espera faz o mesmo e
    propaga ``CancelledError``. Executável ausente/sem permissão
    levanta ``OSError`` na criação, como o ``subprocess.run``.
    ``capturar=False`` herda o terminal (delegação da fila mostra
    as telas do programa dono ao vivo); a saída volta vazia.
    """
    comando = [str(parte) for parte in argv]
    if not comando or not comando[0]:
        raise ValueError("argv vazio: informe o executável")
    if capturar:
        processo = await asyncio.create_subprocess_exec(
            *comando,
            stdin=asyncio.subprocess.PIPE if entrada is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            start_new_session=os.name == "posix",
        )
        return await _comunicar(processo, entrada, prazo_s)
    processo = await asyncio.create_subprocess_exec(
        *comando,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        start_new_session=os.name == "posix",
    )
    return await _comunicar(processo, None, prazo_s)


async def executar_shell(
    comando: str,
    *,
    entrada: bytes | None = None,
    prazo_s: float | None = None,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ResultadoProcesso:
    """Roda ``comando`` no shell do usuário (hook configurado).

    Só para comando que a própria pessoa configurou: dados do
    download nunca são colados no texto (vão em ambiente/stdin,
    ver ``automacao.py``). Mesmo prazo/kill/cancelamento de
    :func:`executar_processo`.
    """
    if not str(comando or "").strip():
        raise ValueError("comando vazio")
    processo = await asyncio.create_subprocess_shell(
        comando,
        stdin=asyncio.subprocess.PIPE if entrada is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        start_new_session=os.name == "posix",
    )
    return await _comunicar(processo, entrada, prazo_s)


def executar_processo_sync(
    argv: Sequence[str],
    *,
    entrada: bytes | None = None,
    prazo_s: float | None = None,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ResultadoProcesso:
    """Ponte síncrona de :func:`executar_processo` (API legada).

    Sem laço rodando usa ``asyncio.run``; com laço rodando, fio
    daemon com laço próprio (ver ``executores.executar_sync``) --
    nunca bloqueia nem reentra no laço de quem chama. O prazo é o
    do processo (kill incluído), sem prazo extra da ponte.
    """
    return executar_sync(lambda: executar_processo(argv, entrada=entrada, prazo_s=prazo_s, cwd=cwd, env=env))


def sem_subprocesso() -> bool:
    """True onde abrir processo pode encerrar o app (iOS/a-Shell).

    Não vale para os comandos nativos do a-Shell (``progress``/
    ``openurl`` via ``subprocess.run`` interceptado); vale para
    processo de verdade (hook, ffmpeg via exec).
    """
    import sys

    return sys.platform in {"ios", "emscripten", "wasi"}


__all__ = [
    "ResultadoProcesso",
    "executar_processo",
    "executar_processo_sync",
    "executar_shell",
    "sem_subprocesso",
]
