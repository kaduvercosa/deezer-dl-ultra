"""Escrita de tags do deezer-dl-ultra (MP3, FLAC, Opus e MP4).

Regra da família: nunca apagar valor existente com vazio; só
substituir com valor novo. Multi-tags só quando ligado na config.
Qualidade no COMMENT é a real entregue (representação baixada), nunca
o teto do nível configurado. Capa embutida só quando há bytes de capa
e a config pede; letra embutida só com texto real da conta.
"""

from __future__ import annotations

import base64
import os
import struct

from deezer_dl.api.models import Faixa


def montar_tags(
    faixa: Faixa,
    *,
    multi: bool = False,
    qualidade_real: str = "",
    letra: str = "",
) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}

    def por(chave: str, valor: object) -> None:
        if valor is None or valor == "":
            return
        texto = str(valor)
        tags[chave] = [p.strip() for p in texto.split(";") if p.strip()] if multi else [texto]

    por("TITLE", faixa.titulo)
    por("ARTIST", faixa.artista)
    por("ALBUMARTIST", faixa.artista_album or faixa.artista)
    por("ALBUM", faixa.album)
    por("DATE", faixa.data or faixa.ano)
    por("ISRC", faixa.isrc)
    por("DEEZER_ID", faixa.id)
    por("GENRE", faixa.genero)
    por("LABEL", faixa.gravadora)
    por("COPYRIGHT", faixa.copyright)
    if faixa.compositores:
        tags["COMPOSER"] = list(faixa.compositores) if multi else ["; ".join(faixa.compositores)]
    if faixa.numero:
        por("TRACKNUMBER", faixa.numero)
    if faixa.total_faixas:
        por("TRACKTOTAL", faixa.total_faixas)
    if faixa.disco:
        por("DISCNUMBER", faixa.disco)
    if faixa.total_discos:
        por("DISCTOTAL", faixa.total_discos)
    if qualidade_real:
        por("COMMENT", qualidade_real)
    if letra:
        tags["LYRICS"] = [letra]
    return tags


def _mime_capa(capa: bytes) -> str:
    if capa.startswith(b"\x89PNG"):
        return "image/png"
    return "image/jpeg"


def gravar(
    caminho: str,
    faixa: Faixa,
    *,
    multi: bool = False,
    qualidade_real: str = "",
    capa: bytes | None = None,
    letra: str = "",
    dry_run: bool = False,
) -> list[str]:
    """Grava só o que mudou; devolve os campos alterados (diff real)."""
    extensao = os.path.splitext(caminho)[1].lower()
    tags = montar_tags(faixa, multi=multi, qualidade_real=qualidade_real, letra=letra)
    if extensao == ".mp3":
        return _gravar_mp3(caminho, faixa, tags, capa, dry_run=dry_run)
    if extensao == ".flac":
        return _gravar_flac(caminho, tags, capa, dry_run=dry_run)
    if extensao == ".opus":
        return _gravar_opus(caminho, tags, capa, dry_run=dry_run)
    if extensao in (".mp4", ".m4a"):
        return _gravar_mp4(caminho, faixa, tags, capa, dry_run=dry_run)
    return []


def _gravar_flac(
    caminho: str, tags: dict[str, list[str]], capa: bytes | None, *, dry_run: bool = False
) -> list[str]:
    from mutagen.flac import FLAC, Picture

    audio = FLAC(caminho)
    mudancas: list[str] = []
    for chave, valores in tags.items():
        if list(audio.get(chave, [])) != valores:
            audio[chave] = valores
            mudancas.append(chave)
    if capa:
        foto = Picture()
        foto.type = 3  # capa frontal
        foto.mime = _mime_capa(capa)
        foto.data = capa
        audio.clear_pictures()
        audio.add_picture(foto)
        mudancas.append("COVER")
    if mudancas and not dry_run:
        audio.save()
    return mudancas


def _gravar_opus(
    caminho: str, tags: dict[str, list[str]], capa: bytes | None, *, dry_run: bool = False
) -> list[str]:
    from mutagen.oggopus import OggOpus

    audio = OggOpus(caminho)
    mudancas: list[str] = []
    for chave, valores in tags.items():
        if list(audio.get(chave, [])) != valores:
            audio[chave] = valores
            mudancas.append(chave)
    if capa:
        # METADATA_BLOCK_PICTURE: bloco FLAC Picture em base64 (padrão Vorbis).
        mime = _mime_capa(capa).encode("ascii")
        bloco = struct.pack(">I", 3)
        bloco += struct.pack(">I", len(mime)) + mime
        bloco += struct.pack(">I", 0)  # descrição vazia
        bloco += struct.pack(">IIII", 0, 0, 0, 0)  # dimensões/profundidade/cores
        bloco += struct.pack(">I", len(capa)) + capa
        audio["METADATA_BLOCK_PICTURE"] = [base64.b64encode(bloco).decode("ascii")]
        mudancas.append("COVER")
    if mudancas and not dry_run:
        audio.save()
    return mudancas


# Chaves Vorbis -> átomos MP4 (só os campos que o MP4 tem de forma padrão).
_ATOMOS_MP4 = {
    "TITLE": "\xa9nam",
    "ARTIST": "\xa9ART",
    "ALBUMARTIST": "aART",
    "ALBUM": "\xa9alb",
    "DATE": "\xa9day",
    "GENRE": "\xa9gen",
    "COMPOSER": "\xa9wrt",
    "COPYRIGHT": "cprt",
    "LYRICS": "\xa9lyr",
    "COMMENT": "\xa9cmt",
}


def _gravar_mp4(
    caminho: str,
    faixa: Faixa,
    tags: dict[str, list[str]],
    capa: bytes | None,
    *,
    dry_run: bool = False,
) -> list[str]:
    from mutagen.mp4 import MP4, MP4Cover

    audio = MP4(caminho)
    if audio.tags is None:
        audio.add_tags()
    assert audio.tags is not None
    mudancas: list[str] = []
    for chave, atomo in _ATOMOS_MP4.items():
        valores = tags.get(chave)
        if valores and list(audio.tags.get(atomo, [])) != valores:
            audio.tags[atomo] = valores
            mudancas.append(chave)
    if faixa.numero:
        par = [(faixa.numero, faixa.total_faixas or 0)]
        if list(audio.tags.get("trkn", [])) != par:
            audio.tags["trkn"] = par
            mudancas.append("TRACKNUMBER")
    if faixa.disco:
        par_disco = [(faixa.disco, faixa.total_discos or 0)]
        if list(audio.tags.get("disk", [])) != par_disco:
            audio.tags["disk"] = par_disco
            mudancas.append("DISCNUMBER")
    if capa:
        formato = MP4Cover.FORMAT_PNG if _mime_capa(capa) == "image/png" else MP4Cover.FORMAT_JPEG
        audio.tags["covr"] = [MP4Cover(capa, imageformat=formato)]
        mudancas.append("COVER")
    if mudancas and not dry_run:
        audio.save()
    return mudancas


def _gravar_mp3(
    caminho: str, faixa: Faixa, tags: dict[str, list[str]], capa: bytes | None, *, dry_run: bool = False
) -> list[str]:
    from mutagen.id3 import (
        APIC,
        COMM,
        TALB,
        TCOM,
        TCON,
        TCOP,
        TDRC,
        TIT2,
        TPE1,
        TPE2,
        TPOS,
        TPUB,
        TRCK,
        TXXX,
        USLT,
    )
    from mutagen.mp3 import MP3

    audio = MP3(caminho)
    if audio.tags is None:
        audio.add_tags()
    assert audio.tags is not None
    id3 = audio.tags
    simples = {
        "TITLE": TIT2,
        "ARTIST": TPE1,
        "ALBUMARTIST": TPE2,
        "ALBUM": TALB,
        "DATE": TDRC,
        "GENRE": TCON,
        "COMPOSER": TCOM,
        "LABEL": TPUB,
        "COPYRIGHT": TCOP,
    }
    mudancas: list[str] = []
    for chave, classe in simples.items():
        valores = tags.get(chave)
        if valores:
            novo = classe(encoding=3, text=valores)
            if str(id3.get(classe.__name__, "")) != str(novo):
                id3.delall(classe.__name__)
                id3.add(novo)
                mudancas.append(chave)
    if faixa.numero:
        texto = f"{faixa.numero}/{faixa.total_faixas}" if faixa.total_faixas else str(faixa.numero)
        id3.delall("TRCK")
        id3.add(TRCK(encoding=3, text=texto))
        mudancas.append("TRACKNUMBER")
    if faixa.disco:
        texto = f"{faixa.disco}/{faixa.total_discos}" if faixa.total_discos else str(faixa.disco)
        id3.delall("TPOS")
        id3.add(TPOS(encoding=3, text=texto))
        mudancas.append("DISCNUMBER")
    for chave in ("DEEZER_ID", "ISRC"):
        if tags.get(chave):
            id3.delall(f"TXXX:{chave}")
            id3.add(TXXX(encoding=3, desc=chave, text=tags[chave]))
            mudancas.append(chave)
    if tags.get("COMMENT"):
        id3.delall("COMM")
        id3.add(COMM(encoding=3, lang="por", desc="", text=tags["COMMENT"]))
        mudancas.append("COMMENT")
    if tags.get("LYRICS"):
        id3.delall("USLT")
        id3.add(USLT(encoding=3, lang="por", desc="", text=tags["LYRICS"][0]))
        mudancas.append("LYRICS")
    if capa:
        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime=_mime_capa(capa), type=3, desc="", data=capa))
        mudancas.append("COVER")
    if mudancas and not dry_run:
        audio.save()
    return mudancas
