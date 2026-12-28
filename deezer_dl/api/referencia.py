"""Referência Deezer: URL (com ou sem idioma), link curto/redirecionado ou ID numérico pelado."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from ultra_core.http_cliente import make_async_client, make_sync_client

from deezer_dl.nucleo.exceptions import DeezerUltraError

_TIPOS = {"track": "track", "album": "album", "artist": "artist", "playlist": "playlist"}
_RE_ID = re.compile(r"^\d+$")
HOSTS_CURTOS = ("link.deezer.com", "deezer.page.link", "dzr.page.link")
_USER_AGENT = "deezer-dl-ultra"


@dataclass
class Referencia:
    tipo: str  # track | album | artist | playlist | "" (ID pelado)
    id: str
    track_id: str = ""


def eh_id(texto: str) -> bool:
    return bool(_RE_ID.match((texto or "").strip()))


def _normalizar_url(texto: str) -> str:
    bruto = (texto or "").strip()
    if not bruto or "://" in bruto:
        return bruto
    return f"https://{bruto}"


def eh_link_curto(texto: str) -> bool:
    """True para links curtos do Deezer que redirecionam para a URL final."""
    bruto = (texto or "").strip()
    if not bruto or eh_id(bruto):
        return False
    try:
        host = (urlparse(_normalizar_url(bruto)).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return host in HOSTS_CURTOS


def resolver_link_curto(
    url: str,
    *,
    proxy: str = "",
    timeout: float = 15.0,
    transporte: httpx.BaseTransport | None = None,
) -> str:
    """Segue redirecionamentos de um link curto do Deezer e devolve a URL final."""
    alvo = _normalizar_url(url)
    try:
        with make_sync_client(
            transport=transporte,
            proxy=proxy or None,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as cliente:
            with cliente.stream("GET", alvo) as resposta:
                return str(resposta.url)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise DeezerUltraError(
            f"não consegui abrir o link curto do Deezer ({type(exc).__name__}): {url}"
        ) from exc


def parse_referencia(texto: str) -> Referencia:
    bruto = (texto or "").strip()
    if eh_id(bruto):
        return Referencia(tipo="", id=bruto)
    if bruto.lower().startswith("deezer:") and not bruto.lower().startswith("deezer://"):
        resto = bruto.split(":", 1)[1].strip()
        if eh_id(resto):
            return Referencia(tipo="", id=resto)
        bruto = resto
    if bruto.lower().startswith("deezer://"):
        bruto = "https://www.deezer.com/" + bruto[len("deezer://") :].lstrip("/")
    if eh_link_curto(bruto):
        raise DeezerUltraError(f"Link: link curto do Deezer precisa ser resolvido antes do parse: {texto!r}")
    partes = [p for p in urlparse(_normalizar_url(bruto)).path.split("/") if p]
    # deezer.com/track/123, deezer.com/br/album/123
    for i, parte in enumerate(partes[:-1]):
        tipo = _TIPOS.get(parte.lower())
        if tipo and eh_id(partes[i + 1]):
            return Referencia(tipo=tipo, id=partes[i + 1])
    raise DeezerUltraError(
        f"Link: referência Deezer não reconhecida: {texto!r} "
        "(use URL de faixa/álbum/artista/playlist, link curto ou o ID numérico)"
    )


def resolver_referencia(
    texto: str,
    *,
    proxy: str = "",
    timeout: float = 15.0,
    transporte: httpx.BaseTransport | None = None,
) -> Referencia:
    """Resolve links curtos redirecionados do Deezer (se preciso) e faz o parse."""
    bruto = (texto or "").strip()
    if eh_link_curto(bruto):
        url_final = resolver_link_curto(
            bruto,
            proxy=proxy,
            timeout=timeout,
            transporte=transporte,
        )
        if eh_link_curto(url_final):
            raise DeezerUltraError(
                f"Link: o link curto não redirecionou para faixa/álbum/artista/playlist: {texto!r}"
            )
        return parse_referencia(url_final)
    return parse_referencia(bruto)


async def resolver_link_curto_async(
    url: str,
    *,
    proxy: str = "",
    timeout: float = 15.0,
    transporte: httpx.AsyncBaseTransport | None = None,
) -> str:
    alvo = _normalizar_url(url)
    try:
        async with make_async_client(
            transport=transporte,
            proxy=proxy or None,
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as cliente:
            async with cliente.stream("GET", alvo) as resposta:
                return str(resposta.url)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise DeezerUltraError(
            f"não consegui abrir o link curto do Deezer ({type(exc).__name__}): {url}"
        ) from exc


async def resolver_referencia_async(
    texto: str,
    *,
    proxy: str = "",
    timeout: float = 15.0,
    transporte: httpx.AsyncBaseTransport | None = None,
) -> Referencia:
    bruto = (texto or "").strip()
    if eh_link_curto(bruto):
        url_final = await resolver_link_curto_async(
            bruto, proxy=proxy, timeout=timeout, transporte=transporte
        )
        if eh_link_curto(url_final):
            raise DeezerUltraError(
                f"Link: o link curto não redirecionou para faixa/álbum/artista/playlist: {texto!r}"
            )
        return parse_referencia(url_final)
    return parse_referencia(bruto)
