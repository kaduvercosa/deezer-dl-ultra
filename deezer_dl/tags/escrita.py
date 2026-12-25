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
from typing import Any

from ultra_core.comentario import mesclar_comentario, montar_comentario, valor_do_slot_comentario

from deezer_dl.api.models import Faixa


def _duracao_texto(segundos: float | None) -> str:
    if not segundos:
        return ""
    total = int(round(segundos))
    return f"{total // 60}:{total % 60:02d}"


def slots_comentario(
    faixa: Faixa,
    *,
    qualidade_real: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
) -> dict[str, str]:
    """Slots das 8 categorias do COMMENT (endereço fixo, núcleo).

    Só o que esta execução realmente sabe: slot vazio colapsa e
    mesclar preserva o antigo/notas do usuário na categoria 08.
    Qualidade é a real entregue (prévia), nunca o tier pedido;
    máximo do serviço não é prometido (stream protegido).
    """
    slots: dict[str, str] = {"fonte": "Deezer"}
    if qualidade_real:
        slots["qualidade"] = qualidade_real
    if faixa.duracao_segundos:
        slots["duracao"] = _duracao_texto(faixa.duracao_segundos)
    if faixa.data or faixa.ano:
        slots["lancamento"] = faixa.data or str(faixa.ano)
    if faixa.id:
        slots["trk_id"] = faixa.id
        slots["faixa_servico"] = faixa.link or f"https://www.deezer.com/track/{faixa.id}"
    if faixa.album_id:
        slots["album_servico"] = faixa.album_link or f"https://www.deezer.com/album/{faixa.album_id}"
    if faixa.artista_id:
        slots["artista_servico"] = faixa.artista_link or f"https://www.deezer.com/artist/{faixa.artista_id}"
    if apple_faixa:
        slots["faixa_apple"] = apple_faixa
    if apple_album:
        slots["album_apple"] = apple_album
    if capa_origem:
        slots["capa_embutida"] = capa_origem
        slots["capa"] = capa_origem
    if letra_origem:
        slots["letra"] = letra_origem
    return slots


def ler_comentarios(caminho: str) -> list[str]:
    """Todos os valores de COMMENT, gerenciado primeiro.

    O gerenciado é o quadro COMM sem descrição (MP3) ou o 1º valor
    (demais formatos); os adicionais são notas de terceiros e o
    retag nunca os apaga (review devin).
    """
    try:
        if caminho.lower().endswith(".mp3"):
            from mutagen.id3 import ID3

            quadros = [q for q in ID3(caminho).getall("COMM") if q.text]
            quadros.sort(key=lambda q: bool(getattr(q, "desc", "")))
            return [str(q.text[0]) for q in quadros]
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=True)
        if audio is not None and audio.tags:
            for chave, valores in audio.tags.items():
                if str(chave).lower() in ("comment", "description") and valores:
                    return [str(v) for v in valores]
    except Exception:
        pass
    return []


def ler_comentario(caminho: str) -> str:
    """COMMENT gerenciado atual do arquivo, "" se não houver."""
    comentarios = ler_comentarios(caminho)
    return comentarios[0] if comentarios else ""


def qualidade_do_comentario(comentario: str) -> str:
    """Qualidade real do slot 02.1; legado pelado volta como está."""
    valor = valor_do_slot_comentario(comentario, "qualidade")
    if valor:
        return valor
    texto = (comentario or "").strip()
    return texto.splitlines()[0].strip() if texto and ":" not in texto.splitlines()[0] else ""


def montar_tags(
    faixa: Faixa,
    *,
    multi: bool = False,
    qualidade_real: str = "",
    letra: str = "",
    letra_ttml: str = "",
    comentario_atual: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    forcar_ordem_comentario: bool = False,
) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}

    def por(chave: str, valor: object) -> None:
        if valor is None or valor == "":
            return
        tags[chave] = [str(valor)]

    def lista(chave: str, valores: list[str]) -> None:
        # multi_tags: uma tag por valor; desligado: todos numa tag só,
        # separados por vírgula (nunca só o principal).
        limpos = list(dict.fromkeys(v.strip() for v in valores if v and v.strip()))
        if limpos:
            tags[chave] = limpos if multi else [", ".join(limpos)]

    por("TITLE", faixa.titulo)
    lista("ARTIST", faixa.artistas or [faixa.artista])
    por("ALBUMARTIST", faixa.artista_album or faixa.artista)
    por("ALBUM", faixa.album)
    por("DATE", faixa.data or faixa.ano)
    por("ISRC", faixa.isrc)
    por("DEEZER_ID", faixa.id)
    lista("GENRE", faixa.generos or ([faixa.genero] if faixa.genero else []))
    por("LABEL", faixa.gravadora)
    por("COPYRIGHT", faixa.copyright)
    lista("COMPOSER", faixa.compositores)
    if faixa.numero:
        por("TRACKNUMBER", faixa.numero)
    if faixa.total_faixas:
        por("TRACKTOTAL", faixa.total_faixas)
    if faixa.disco:
        por("DISCNUMBER", faixa.disco)
    if faixa.total_discos:
        por("DISCTOTAL", faixa.total_discos)
    slots = slots_comentario(
        faixa,
        qualidade_real=qualidade_real,
        capa_origem=capa_origem,
        letra_origem=letra_origem,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
    )
    if comentario_atual:
        comentario = mesclar_comentario(comentario_atual, slots, servico="Deezer")
    elif qualidade_real or capa_origem or letra_origem:
        comentario = montar_comentario(slots, servico="Deezer")
    else:
        comentario = ""
    if comentario and (comentario != comentario_atual or forcar_ordem_comentario):
        tags["COMMENT"] = [comentario]
    if letra:
        tags["LYRICS"] = [letra]
    if letra_ttml:
        tags["LYRICS_TTML"] = [letra_ttml]
    if faixa.upc:
        por("UPC", faixa.upc)
    if faixa.bpm:
        por("BPM", f"{faixa.bpm:g}")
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
    letra_ttml: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    forcar_ordem_comentario: bool = False,
    dry_run: bool = False,
) -> list[str]:
    """Grava só o que mudou; devolve os campos alterados (diff real).

    COMMENT mescla nas 8 categorias do núcleo sobre o atual: notas
    do usuário ficam na 08, slot sem valor novo mantém o antigo e
    vazio nunca apaga. ``forcar_ordem_comentario`` (retroativo
    ``tags``) regrava mesmo quando só a ordem canonicaliza.
    """
    extensao = os.path.splitext(caminho)[1].lower()
    comentarios = ler_comentarios(caminho)
    tags = montar_tags(
        faixa,
        multi=multi,
        qualidade_real=qualidade_real,
        letra=letra,
        letra_ttml=letra_ttml,
        comentario_atual=comentarios[0] if comentarios else "",
        capa_origem=capa_origem,
        letra_origem=letra_origem,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
        forcar_ordem_comentario=forcar_ordem_comentario,
    )
    if tags.get("COMMENT") and len(comentarios) > 1 and extensao != ".mp3":
        # Valores adicionais de comentário ficam (só o gerenciado,
        # 1º, é mesclado); no MP3 o quadro alvo é trocado no lugar.
        tags["COMMENT"] = [tags["COMMENT"][0], *comentarios[1:]]
    if extensao == ".mp3":
        return _gravar_mp3(
            caminho,
            faixa,
            tags,
            capa,
            dry_run=dry_run,
            comentario_atual=comentarios[0] if comentarios else "",
        )
    if extensao == ".flac":
        return _gravar_flac(caminho, tags, capa, dry_run=dry_run)
    if extensao in (".opus", ".ogg"):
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
    audio: Any
    if caminho.lower().endswith(".ogg"):
        from mutagen.oggvorbis import OggVorbis

        audio = OggVorbis(caminho)
    else:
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
    for chave in ("LYRICS_TTML", "UPC", "DEEZER_ID", "ISRC"):
        valores = tags.get(chave)
        if valores:
            atomo_livre = f"----:com.apple.iTunes:{chave}"
            if list(audio.tags.get(atomo_livre, [])) != [v.encode("utf-8") for v in valores]:
                audio.tags[atomo_livre] = [v.encode("utf-8") for v in valores]
                mudancas.append(chave)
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
    caminho: str,
    faixa: Faixa,
    tags: dict[str, list[str]],
    capa: bytes | None,
    *,
    dry_run: bool = False,
    comentario_atual: str = "",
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
        if str(id3.get("TRCK", "")) != texto:
            id3.delall("TRCK")
            id3.add(TRCK(encoding=3, text=texto))
            mudancas.append("TRACKNUMBER")
    if faixa.disco:
        texto = f"{faixa.disco}/{faixa.total_discos}" if faixa.total_discos else str(faixa.disco)
        if str(id3.get("TPOS", "")) != texto:
            id3.delall("TPOS")
            id3.add(TPOS(encoding=3, text=texto))
            mudancas.append("DISCNUMBER")
    for chave in ("DEEZER_ID", "ISRC", "UPC", "BPM", "LYRICS_TTML"):
        if tags.get(chave):
            id3.delall(f"TXXX:{chave}")
            id3.add(TXXX(encoding=3, desc=chave, text=tags[chave]))
            mudancas.append(chave)
    if tags.get("COMMENT"):
        # Só o quadro gerenciado muda (o de mesmo texto atual, ou o
        # sem descrição); quadros adicionais ficam com idioma e
        # descrição intactos (review devin).
        alvo = None
        for quadro in id3.getall("COMM"):
            if quadro.text and str(quadro.text[0]) == comentario_atual and comentario_atual:
                alvo = quadro
                break
            if alvo is None and not getattr(quadro, "desc", ""):
                alvo = quadro
        if alvo is not None:
            alvo.text = tags["COMMENT"]
        else:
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
