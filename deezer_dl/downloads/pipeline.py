"""Pipeline de download: rede e pós-processamento separados.

Mesmo desenho do qobuz-dl-ultra: sem pipeline, a vaga de rede de
uma faixa fica presa durante a faixa INTEIRA (baixar, verificar,
capa, tags, letra). Com pipeline, ao terminar o áudio a faixa
libera a vaga de rede -- a próxima transferência já começa -- e
segue no estágio pós (verificação/capa/tags/letra/organizar) com
vaga própria e limitada. Faixas em andamento ficam limitadas por
``workers + vagas do pós`` (backpressure, fila nunca sem limite).

Adaptativo (``adaptive_workers``): ``AdaptiveLimiter`` AIMD igual
ao qobuz -- começa em ``ceil(sqrt(total))``, sobe 1 a cada
sucessos seguidos até o teto configurado e corta pela metade em
throttle (429/stall/timeout de rede), no máximo uma vez por
cooldown. Nunca passa do ``max_workers`` configurado; mudança de
limite é anunciada (nunca espera muda).
"""

from __future__ import annotations

import asyncio
import collections
import contextvars
import time
from collections.abc import Callable
from typing import Any

MAX_POST_WORKERS = 4

OnChange = Callable[[int, int, str], None]

current_handoff: contextvars.ContextVar[PipelineHandoff | None] = contextvars.ContextVar(
    "deezer_pipeline_handoff", default=None
)


def post_limit(max_workers: int) -> int:
    """Vagas do pós: ``max_workers``, no máximo ``MAX_POST_WORKERS``."""
    return max(1, min(int(max_workers), MAX_POST_WORKERS))


class AdaptiveLimiter:
    """Semáforo AIMD usado como vaga de rede (igual qobuz)."""

    def __init__(
        self,
        max_limit: int,
        *,
        min_limit: int = 1,
        initial_limit: int | None = None,
        grow_after: int = 4,
        cooldown: float = 5.0,
        on_change: OnChange | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_limit = max(1, int(max_limit))
        self.min_limit = max(1, min(int(min_limit), self.max_limit))
        initial = min(2, self.max_limit) if initial_limit is None else int(initial_limit)
        self._limit = max(self.min_limit, min(initial, self.max_limit))
        self._grow_after = max(1, int(grow_after))
        self._cooldown = cooldown
        self._on_change = on_change
        self._clock = clock
        self._in_use = 0
        self._streak = 0
        self._last_cut: float | None = None
        self._waiters: collections.deque[asyncio.Future[None]] = collections.deque()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def in_use(self) -> int:
        return self._in_use

    def _wake(self) -> None:
        while self._waiters and self._in_use < self._limit:
            waiter = self._waiters.popleft()
            if waiter.done():
                continue
            self._in_use += 1
            waiter.set_result(None)

    async def acquire(self) -> None:
        if self._in_use < self._limit and not self._waiters:
            self._in_use += 1
            return
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                self.release()
            else:
                try:
                    self._waiters.remove(waiter)
                except ValueError:
                    pass
            raise

    def release(self) -> None:
        self._in_use = max(0, self._in_use - 1)
        self._wake()

    async def __aenter__(self) -> AdaptiveLimiter:
        await self.acquire()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.release()

    def _set_limit(self, new: int, reason: str) -> None:
        old = self._limit
        if new == old:
            return
        self._limit = new
        if self._on_change is not None:
            self._on_change(old, new, reason)
        self._wake()

    def on_success(self) -> None:
        self._streak += 1
        if self._streak >= self._grow_after and self._limit < self.max_limit:
            self._streak = 0
            self._set_limit(self._limit + 1, "rede estável")

    def on_throttle(self, reason: str = "instabilidade da rede ou limite do servidor") -> None:
        self._streak = 0
        now = self._clock()
        if self._last_cut is not None and now - self._last_cut < self._cooldown:
            return
        new = max(self.min_limit, self._limit // 2)
        if new < self._limit:
            self._last_cut = now
            self._set_limit(new, reason)


class PipelineHandoff:
    """Elo faixa↔pipeline: libera a rede ao fim do áudio."""

    def __init__(
        self,
        rede: Any,
        post: asyncio.Semaphore,
        limiter: AdaptiveLimiter | None = None,
    ) -> None:
        self._rede = rede
        self._post = post
        self._limiter = limiter
        self._event = asyncio.Event()
        self._rede_held = False
        self._post_held = False
        # Faixa que sinalizou throttle (mesmo recuperando) não é
        # sucesso limpo: não conta p/ subir o limite (devin PR #72).
        self._throttle = False

    def segurar_rede(self) -> None:
        self._rede_held = True

    async def downloaded(self) -> None:
        """Áudio terminou: libera a vaga de rede ANTES de esperar o pós."""
        if self._event.is_set():
            return
        self._event.set()
        if self._limiter is not None and not self._throttle:
            self._limiter.on_success()
        if self._rede_held:
            self._rede_held = False
            self._rede.release()
        await self._post.acquire()
        self._post_held = True

    def report_throttle(self, reason: str = "falha no download") -> None:
        self._throttle = True
        if self._limiter is not None:
            self._limiter.on_throttle(reason)

    def release(self) -> None:
        """Devolve vagas ainda seguradas (seguro chamar de novo)."""
        if self._rede_held:
            self._rede_held = False
            self._rede.release()
        if self._post_held:
            self._post_held = False
            self._post.release()


async def avisar_audio_baixado() -> None:
    """Chamado pela faixa ao fim da transferência (no-op sem pipeline)."""
    handoff = current_handoff.get()
    if handoff is not None:
        await handoff.downloaded()


def reportar_throttle(motivo: str) -> None:
    handoff = current_handoff.get()
    if handoff is not None:
        handoff.report_throttle(motivo)
