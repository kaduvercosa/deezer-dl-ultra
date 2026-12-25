"""Referência Deezer: URL (com ou sem idioma) ou ID numérico pelado."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from deezer_dl.nucleo.exceptions import DeezerUltraError

_TIPOS = {"track": "track", "album": "album", "artist": "artist", "playlist": "playlist"}
_RE_ID = re.compile(r"^\d+$")


@dataclass
class Referencia:
    tipo: str  # track | album | artist | playlist | "" (ID pelado)
    id: str
    track_id: str = ""


def eh_id(texto: str) -> bool:
    return bool(_RE_ID.match((texto or "").strip()))


def eh_link_curto(texto: str) -> bool:
    # Host exato, conferido antes de qualquer requisição: texto com
    # "link.deezer.com/" no caminho de outro domínio não é link curto.
    bruto = (texto or "").strip()
    if "://" not in bruto:
        bruto = "https://" + bruto
    return (urlparse(bruto).hostname or "").lower() == "link.deezer.com"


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
    partes = [p for p in urlparse(bruto).path.split("/") if p]
    # deezer.com/track/123, deezer.com/br/album/123, link.deezer.com/...
    for i, parte in enumerate(partes[:-1]):
        tipo = _TIPOS.get(parte.lower())
        if tipo and eh_id(partes[i + 1]):
            return Referencia(tipo=tipo, id=partes[i + 1])
    raise DeezerUltraError(
        f"referência Deezer não reconhecida: {texto!r} "
        "(use URL de faixa/álbum/artista/playlist ou o ID numérico)"
    )
