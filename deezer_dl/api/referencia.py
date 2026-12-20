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


def parse_referencia(texto: str) -> Referencia:
    bruto = (texto or "").strip()
    if eh_id(bruto):
        return Referencia(tipo="", id=bruto)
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
