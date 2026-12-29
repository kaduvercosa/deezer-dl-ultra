"""Debug de etapas do download (opt-in, ``--log-level DEBUG``/``-v``).

Cada etapa do caminho painel -> capa -> booklet -> largada ->
reserva/existente -> letra pré-busca -> token/gateway -> stream
-> primeiro byte -> barra -> fecho registra início/fim com
timestamp monotônico, decorrido, thread/task, prazo esperado e
resultado curto. Watchdog (só com debug ligado): etapa além do
prazo esperado é registrada uma vez e depois no máximo a cada
30 s, com a última etapa concluída -- sem spam e sem segurar o
download (fio daemon próprio, só lê o registro).

Nunca loga ARL/JWT/cookie/Authorization/URL assinada/token/
código: todo texto passa por :func:`sanitizar` (URL vira
esquema+host, segredo nomeado vira ``<redacted>``). Terminal
normal/Atalho/JSON/quiet não veem nada: o logger nasce em INFO
e só o DEBUG explícito libera.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

logger = logging.getLogger("deezer_dl.debug")

_RE_URL = re.compile(r"(?i)\b(https?://)([^\s/'\"<>@]+@)?([^\s/'\"<>?#]+)(?:[^\s'\"<>]*)")
_RE_SEGREDO = re.compile(
    r"(?i)\b(access_token|refresh_token|api[_-]?key|arl|authorization|cookie|"
    r"password|passwd|secret|sig|signature|token|license_token|track_token|"
    r"api_token|jwt|code)\b(\s*[:=]\s*|\s+)([^\s&;,'\"<>]+)"
)
_RE_BEARER = re.compile(r"(?i)\bBearer\s+[^\s'\"<>]+")

PRAZO_PADRAO_S = 10.0
_INTERVALO_WATCHDOG_S = 1.0
_REPETICAO_WATCHDOG_S = 30.0


def sanitizar(texto: Any) -> str:
    """Texto seguro p/ log: URL só esquema+host, segredo redigido."""
    limpo = _RE_URL.sub(lambda m: f"{m.group(1)}{m.group(3)}/<redacted>", str(texto))
    limpo = _RE_BEARER.sub("Bearer <redacted>", limpo)
    return _RE_SEGREDO.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", limpo)


def ativo() -> bool:
    return logger.isEnabledFor(logging.DEBUG)


def _quem() -> str:
    fio = threading.current_thread().name
    try:
        tarefa = asyncio.current_task()
    except RuntimeError:
        tarefa = None
    if tarefa is not None:
        return f"{fio}/{tarefa.get_name()}"
    return fio


class _Registro:
    __slots__ = ("nome", "inicio", "prazo_s", "quem", "ultimo_aviso")

    def __init__(self, nome: str, prazo_s: float, quem: str) -> None:
        self.nome = nome
        self.inicio = time.monotonic()
        self.prazo_s = prazo_s
        self.quem = quem
        self.ultimo_aviso = 0.0


_ativas: dict[int, _Registro] = {}
_ultima_concluida = ""
_trava = threading.Lock()
_sequencia = 0
_watchdog: threading.Thread | None = None


def _garantir_watchdog() -> None:
    global _watchdog
    with _trava:
        if _watchdog is not None and _watchdog.is_alive():
            return
        _watchdog = threading.Thread(target=_vigiar, name="dzdl-debug-watchdog", daemon=True)
        _watchdog.start()


def _vigiar() -> None:
    while True:
        time.sleep(_INTERVALO_WATCHDOG_S)
        if not ativo():
            continue
        agora = time.monotonic()
        with _trava:
            vencidas = [
                registro
                for registro in _ativas.values()
                if agora - registro.inicio > registro.prazo_s
                and agora - registro.ultimo_aviso >= _REPETICAO_WATCHDOG_S
            ]
            for registro in vencidas:
                registro.ultimo_aviso = agora
            ultima = _ultima_concluida
        for registro in vencidas:
            logger.debug(
                "watchdog etapa=%s decorrido=%.1fs prazo=%.1fs quem=%s ultima_concluida=%s esperando=%s",
                sanitizar(registro.nome),
                agora - registro.inicio,
                registro.prazo_s,
                registro.quem,
                sanitizar(ultima or "-"),
                sanitizar(registro.nome),
            )


def _abrir(nome: str, prazo_s: float | None) -> int | None:
    if not ativo():
        return None
    global _sequencia
    registro = _Registro(nome, float(prazo_s or PRAZO_PADRAO_S), _quem())
    with _trava:
        _sequencia += 1
        chave = _sequencia
        _ativas[chave] = registro
    _garantir_watchdog()
    logger.debug(
        "etapa inicio=%s t=%.3f prazo=%.1fs quem=%s",
        sanitizar(nome),
        registro.inicio,
        registro.prazo_s,
        registro.quem,
    )
    return chave


def _fechar(chave: int | None, resultado: str) -> None:
    if chave is None:
        return
    global _ultima_concluida
    with _trava:
        registro = _ativas.pop(chave, None)
        if registro is not None:
            _ultima_concluida = registro.nome
    if registro is None:
        return
    logger.debug(
        "etapa fim=%s decorrido=%.3fs quem=%s resultado=%s",
        sanitizar(registro.nome),
        time.monotonic() - registro.inicio,
        registro.quem,
        sanitizar(resultado),
    )


@contextlib.contextmanager
def etapa(nome: str, *, prazo_s: float | None = None) -> Iterator[None]:
    """Etapa síncrona instrumentada (no-op fora do DEBUG)."""
    chave = _abrir(nome, prazo_s)
    try:
        yield
    except BaseException as exc:
        _fechar(chave, f"erro {type(exc).__name__}")
        raise
    else:
        _fechar(chave, "ok")


@contextlib.asynccontextmanager
async def etapa_async(nome: str, *, prazo_s: float | None = None) -> AsyncIterator[None]:
    """Etapa assíncrona instrumentada (no-op fora do DEBUG)."""
    chave = _abrir(nome, prazo_s)
    try:
        yield
    except BaseException as exc:
        _fechar(chave, f"erro {type(exc).__name__}")
        raise
    else:
        _fechar(chave, "ok")


def marco(nome: str, detalhe: str = "") -> None:
    """Marco pontual (primeiro byte, barra nasceu, painel emitido)."""
    if ativo():
        logger.debug(
            "marco=%s t=%.3f quem=%s %s",
            sanitizar(nome),
            time.monotonic(),
            _quem(),
            sanitizar(detalhe),
        )
