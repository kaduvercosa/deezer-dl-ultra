"""Modelos do catálogo Deezer, no vocabulário comum da família ultra.

Só campos que a API pública oficial (api.deezer.com) entrega e que o
programa usa; campo ausente fica ``None``/vazio e nunca é inventado
nem apaga valor existente em tag (regra da família).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Faixa:
    id: str
    titulo: str
    artista: str = ""
    artista_id: str = ""
    album: str = ""
    album_id: str = ""
    artista_album: str = ""
    numero: int | None = None
    total_faixas: int | None = None
    disco: int | None = None
    total_discos: int | None = None
    duracao_segundos: float | None = None
    ano: int | None = None
    data: str = ""
    isrc: str = ""
    explicita: bool | None = None
    capa_url: str = ""
    compositores: list[str] = field(default_factory=list)
    artistas: list[str] = field(default_factory=list)  # principal + featured
    generos: list[str] = field(default_factory=list)
    genero: str = ""
    gravadora: str = ""
    copyright: str = ""
    preview_url: str = ""  # prévia oficial de 30s da API pública
    bpm: float | None = None
    # Metadados opcionais do gateway autenticado (ARL) para download completo
    track_token: str = ""
    md5_origin: str = ""
    media_version: str = ""
    filesize_flac: int = 0
    filesize_mp3_320: int = 0
    filesize_mp3_128: int = 0
    gain: float | None = None
    lyrics_id: str = ""
    upc: str = ""
    link: str = ""
    album_link: str = ""
    artista_link: str = ""
    explicit_content_lyrics: int | None = None
    rank: int | None = None


@dataclass
class Album:
    id: str
    titulo: str
    artista: str = ""
    artista_id: str = ""
    ano: int | None = None
    data: str = ""
    faixas: list[Faixa] = field(default_factory=list)
    capa_url: str = ""
    generos: list[str] = field(default_factory=list)
    genero: str = ""
    gravadora: str = ""
    copyright: str = ""
    total_faixas: int | None = None
    upc: str = ""
    link: str = ""
    artista_link: str = ""
    duracao_segundos: float | None = None


@dataclass
class Playlist:
    id: str
    titulo: str
    faixas: list[Faixa] = field(default_factory=list)
    capa_url: str = ""
    curador: str = ""
    link: str = ""
    descricao: str = ""
    total_faixas: int | None = None


@dataclass
class ResultadoBusca:
    id: str
    tipo: str  # track | album | artist | playlist
    titulo: str
    artista: str = ""
