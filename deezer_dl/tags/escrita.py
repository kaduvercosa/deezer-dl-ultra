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
from collections.abc import Collection, Iterable
from typing import Any

from ultra_core.comentario import mesclar_comentario, montar_comentario, valor_do_slot_comentario

from deezer_dl.api.models import Faixa

# Toggle ``no_*_tag`` ligado => a tag não é gravada E a que uma
# gravação anterior deixou sai do arquivo (mesmo contrato dos
# irmãos). É ordem explícita de quem desligou, não "vazio apaga":
# dado ausente continua nunca removendo valor existente. Campos que
# o Deezer não entrega (regente, obra, tipo de mídia...) entram só
# pela remoção: se outro programa gravou, o toggle tira.
TOGGLES_REMOVER: dict[str, tuple[str, ...]] = {
    "no_album_artist_tag": ("ALBUMARTIST", "ALBUMARTISTSORT"),
    "no_album_title_tag": ("ALBUM",),
    "no_track_artist_tag": ("ARTIST", "ARTISTSORT"),
    "no_track_title_tag": ("TITLE",),
    "no_release_date_tag": ("DATE",),
    "no_media_type_tag": ("MEDIATYPE",),
    "no_genre_tag": ("GENRE",),
    "no_replaygain_tag": (
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
    ),
    "no_album_url_tag": ("DEEZER ALBUM URL", "DEEZER_ALBUM_URL"),
    "no_track_number_tag": ("TRACKNUMBER",),
    "no_track_total_tag": ("TRACKTOTAL",),
    "no_disc_number_tag": ("DISCNUMBER",),
    "no_disc_total_tag": ("DISCTOTAL",),
    "no_composer_tag": ("COMPOSER",),
    "no_conductor_tag": ("CONDUCTOR",),
    "no_ensemble_tag": ("ENSEMBLE",),
    "no_work_tag": ("WORK",),
    "no_credits_tag": ("LYRICIST", "PRODUCER", "MIXER", "ENGINEER", "ARRANGER"),
    "no_release_type_tag": ("RELEASETYPE",),
    "no_link_tags": (
        "DEEZER_TRACK_URL",
        "DEEZER_ALBUM_URL",
        "DEEZER_ARTIST_URL",
        "APPLE_MUSIC_TRACK_URL",
        "APPLE_MUSIC_ALBUM_URL",
    ),
    "no_explicit_tag": ("EXPLICIT", "ITUNESADVISORY", "RATING"),
    "no_copyright_tag": ("COPYRIGHT",),
    "no_label_tag": ("LABEL",),
    "no_upc_tag": ("UPC", "BARCODE"),
    "no_isrc_tag": ("ISRC",),
}


def chaves_removidas(omitir: Iterable[str] = ()) -> tuple[str, ...]:
    """Chaves a apagar pelos toggles ligados (ordem estável, sem repetir)."""
    removidas: list[str] = []
    for toggle in omitir:
        for chave in TOGGLES_REMOVER.get(str(toggle), ()):
            if chave not in removidas:
                removidas.append(chave)
    return tuple(removidas)


def toggles_ligados(settings: object) -> tuple[str, ...]:
    """Toggles ``no_*_tag`` ligados num Settings (ou objeto parecido)."""
    return tuple(nome for nome in TOGGLES_REMOVER if getattr(settings, nome, False))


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


def origem_do_comentario(caminho: str, slot: str) -> str:
    """Valor de um slot do COMMENT (ex.: ``letra``/``capa``), ou ``""``.

    É o que a árvore/resumo mostram p/ arquivo já existente: provedor
    e sincronia da letra e origem da capa vêm da tag gravada, nunca
    de promessa da execução atual.
    """
    return valor_do_slot_comentario(ler_comentario(caminho), slot) or ""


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
    omitir: Collection[str] = (),
    replaygain: tuple[float, float] | None = None,
    musicbrainz_ids: dict[str, Any] | None = None,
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
    lista(
        "ALBUMARTIST",
        faixa.artistas_album or [faixa.artista_album or faixa.artista],
    )
    por("ALBUM", faixa.album)
    por("DATE", faixa.data or faixa.ano)
    por("ISRC", faixa.isrc)
    por("DEEZER_ID", faixa.id)
    por("DEEZER_ALBUM_ID", faixa.album_id)
    por("DEEZER_ARTIST_ID", faixa.artista_id)
    por("DEEZER_TRACK_URL", faixa.link)
    por("DEEZER_ALBUM_URL", faixa.album_link)
    por("DEEZER_ARTIST_URL", faixa.artista_link)
    lista(
        "GENRE",
        faixa.generos or [g.strip() for g in str(faixa.genero or "").split(";") if g.strip()],
    )
    por("LABEL", faixa.gravadora)
    por("COPYRIGHT", faixa.copyright)
    por("RELEASETYPE", faixa.record_type)
    lista("COMPOSER", faixa.compositores)
    for papel in ("LYRICIST", "PRODUCER", "MIXER", "ENGINEER", "ARRANGER", "CONDUCTOR"):
        lista(papel, list(faixa.creditos.get(papel, [])))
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
    # Explícita só quando o catálogo afirma: ausência é o valor de
    # "não explícita" e ``None`` (desconhecido) não inventa nem apaga.
    if faixa.explicita:
        por("EXPLICIT", "1")
    if musicbrainz_ids:
        # Só IDs conferidos pelo núcleo (título/versão/álbum/artista);
        # ausente não apaga o que outro programa gravou.
        por("MUSICBRAINZ_TRACKID", musicbrainz_ids.get("track"))
        por("MUSICBRAINZ_ALBUMID", musicbrainz_ids.get("album"))
        artistas_mb = musicbrainz_ids.get("artists") or []
        lista("MUSICBRAINZ_ARTISTID", [str(a) for a in artistas_mb])
    if replaygain is not None:
        ganho_db, pico = replaygain
        por("REPLAYGAIN_TRACK_GAIN", f"{ganho_db:.2f} dB")
        por("REPLAYGAIN_TRACK_PEAK", f"{pico:.8f}")
    for chave in chaves_removidas(omitir):
        tags.pop(chave, None)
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
    omitir: Collection[str] = (),
    replaygain: tuple[float, float] | None = None,
    musicbrainz_ids: dict[str, Any] | None = None,
) -> list[str]:
    """Grava só o que mudou; devolve os campos alterados (diff real).

    COMMENT mescla nas 8 categorias do núcleo sobre o atual: notas
    do usuário ficam na 08, slot sem valor novo mantém o antigo e
    vazio nunca apaga. ``forcar_ordem_comentario`` (retroativo
    ``tags``) regrava mesmo quando só a ordem canonicaliza.
    ``omitir`` são os toggles ``no_*_tag`` ligados: a tag não entra
    e a existente sai. ``dry_run`` calcula o diff sem gravar nada.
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
        omitir=omitir,
        replaygain=replaygain,
        musicbrainz_ids=musicbrainz_ids,
    )
    removidas = list(chaves_removidas(omitir))
    if faixa.explicita is False and "EXPLICIT" not in removidas:
        # Catálogo afirma "não explícita": resíduo de gravação
        # anterior sai (ausência é o valor, igual aos irmãos).
        removidas.extend(("EXPLICIT", "ITUNESADVISORY", "RATING"))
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
            removidas=removidas,
            omitir=omitir,
        )
    if extensao == ".flac":
        return _gravar_flac(caminho, tags, capa, dry_run=dry_run, removidas=removidas)
    if extensao in (".opus", ".ogg"):
        return _gravar_opus(caminho, tags, capa, dry_run=dry_run, removidas=removidas)
    if extensao in (".mp4", ".m4a"):
        return _gravar_mp4(caminho, faixa, tags, capa, dry_run=dry_run, removidas=removidas, omitir=omitir)
    return []


def gravar_valores(
    caminho: str,
    valores: dict[str, list[str]],
    *,
    dry_run: bool = False,
    removidas: list[str] | None = None,
) -> list[str]:
    """Grava só ``valores`` (diff real), sem tocar no resto.

    Base do ReplayGain retroativo: preenche GAIN/PEAK faltantes sem
    retag completo. Valor vazio nunca entra (quem chama só passa
    valor novo de verdade); ``removidas`` é remoção explícita.
    """
    limpos = {k: [v for v in vs if v and v.strip()] for k, vs in valores.items()}
    limpos = {k: vs for k, vs in limpos.items() if vs}
    extensao = os.path.splitext(caminho)[1].lower()
    vazia = Faixa(id="", titulo="")
    if extensao == ".mp3":
        return _gravar_mp3(caminho, vazia, limpos, None, dry_run=dry_run, removidas=removidas or [])
    if extensao == ".flac":
        return _gravar_flac(caminho, limpos, None, dry_run=dry_run, removidas=removidas or [])
    if extensao in (".opus", ".ogg"):
        return _gravar_opus(caminho, limpos, None, dry_run=dry_run, removidas=removidas or [])
    if extensao in (".mp4", ".m4a"):
        return _gravar_mp4(caminho, vazia, limpos, None, dry_run=dry_run, removidas=removidas or [])
    return []


def _remover_vorbis(audio: Any, removidas: list[str]) -> list[str]:
    """Apaga chaves Vorbis (qualquer caixa); devolve as que existiam."""
    mudancas: list[str] = []
    existentes = {str(chave).upper(): str(chave) for chave in audio.keys()}
    for chave in removidas:
        real = existentes.get(chave.upper())
        if real is not None:
            del audio[real]
            mudancas.append(chave)
    return mudancas


def _gravar_flac(
    caminho: str,
    tags: dict[str, list[str]],
    capa: bytes | None,
    *,
    dry_run: bool = False,
    removidas: list[str] | None = None,
) -> list[str]:
    from mutagen.flac import FLAC, Picture

    audio = FLAC(caminho)
    mudancas: list[str] = _remover_vorbis(audio, removidas or [])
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
    caminho: str,
    tags: dict[str, list[str]],
    capa: bytes | None,
    *,
    dry_run: bool = False,
    removidas: list[str] | None = None,
) -> list[str]:
    audio: Any
    if caminho.lower().endswith(".ogg"):
        from mutagen.oggvorbis import OggVorbis

        audio = OggVorbis(caminho)
    else:
        from mutagen.oggopus import OggOpus

        audio = OggOpus(caminho)
    mudancas: list[str] = _remover_vorbis(audio, removidas or [])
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
    removidas: list[str] | None = None,
    omitir: Collection[str] = (),
) -> list[str]:
    from mutagen.mp4 import MP4, MP4Cover

    audio = MP4(caminho)
    if audio.tags is None:
        audio.add_tags()
    assert audio.tags is not None
    mudancas: list[str] = []
    for chave in removidas or []:
        atomo = _ATOMOS_MP4.get(chave)
        if atomo and atomo in audio.tags:
            del audio.tags[atomo]
            mudancas.append(chave)
        livre = f"----:com.apple.iTunes:{chave}"
        if livre in audio.tags:
            del audio.tags[livre]
            if chave not in mudancas:
                mudancas.append(chave)
    # Número/total moram no mesmo par: omitir um preserva o outro.
    if "TRACKNUMBER" in (removidas or []) or "TRACKTOTAL" in (removidas or []):
        atual = list(audio.tags.get("trkn", []))
        if atual:
            numero, total = atual[0]
            novo_par = (
                0 if "TRACKNUMBER" in (removidas or []) else numero,
                0 if "TRACKTOTAL" in (removidas or []) else total,
            )
            if novo_par == (0, 0):
                del audio.tags["trkn"]
            elif [novo_par] != atual:
                audio.tags["trkn"] = [novo_par]
            mudancas.extend(
                c for c in ("TRACKNUMBER", "TRACKTOTAL") if c in (removidas or []) and c not in mudancas
            )
    if "DISCNUMBER" in (removidas or []) or "DISCTOTAL" in (removidas or []):
        atual = list(audio.tags.get("disk", []))
        if atual:
            numero, total = atual[0]
            novo_par = (
                0 if "DISCNUMBER" in (removidas or []) else numero,
                0 if "DISCTOTAL" in (removidas or []) else total,
            )
            if novo_par == (0, 0):
                del audio.tags["disk"]
            elif [novo_par] != atual:
                audio.tags["disk"] = [novo_par]
            mudancas.extend(
                c for c in ("DISCNUMBER", "DISCTOTAL") if c in (removidas or []) and c not in mudancas
            )
    _tratadas_mp4 = set(_ATOMOS_MP4) | {
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "MUSICBRAINZ_TRACKID",
        "MUSICBRAINZ_ALBUMID",
        "MUSICBRAINZ_ARTISTID",
        "COVER",
    }
    for chave in [c for c in tags if c not in _tratadas_mp4]:
        valores = tags.get(chave)
        if valores:
            atomo_livre = f"----:com.apple.iTunes:{chave}"
            if list(audio.tags.get(atomo_livre, [])) != [v.encode("utf-8") for v in valores]:
                audio.tags[atomo_livre] = [v.encode("utf-8") for v in valores]
                mudancas.append(chave)
    # MusicBrainz no M4A com os nomes do Picard (devin PR #10).
    for chave, nome_picard in (
        ("MUSICBRAINZ_TRACKID", "MusicBrainz Track Id"),
        ("MUSICBRAINZ_ALBUMID", "MusicBrainz Album Id"),
        ("MUSICBRAINZ_ARTISTID", "MusicBrainz Artist Id"),
    ):
        valores_mb = tags.get(chave)
        if valores_mb:
            atomo_mb = f"----:com.apple.iTunes:{nome_picard}"
            if list(audio.tags.get(atomo_mb, [])) != [v.encode("utf-8") for v in valores_mb]:
                audio.tags[atomo_mb] = [v.encode("utf-8") for v in valores_mb]
                mudancas.append(chave)
    for chave, atomo in _ATOMOS_MP4.items():
        valores = tags.get(chave)
        if valores and list(audio.tags.get(atomo, [])) != valores:
            audio.tags[atomo] = valores
            mudancas.append(chave)
    # Par número/total: componente ausente preserva o existente
    # (catálogo sem total de discos não apaga o total local).
    for atomo_par, numero, total_novo, chave_num, chave_tot, omit_num, omit_tot in (
        (
            "trkn",
            faixa.numero,
            faixa.total_faixas,
            "TRACKNUMBER",
            "TRACKTOTAL",
            "no_track_number_tag",
            "no_track_total_tag",
        ),
        (
            "disk",
            faixa.disco,
            faixa.total_discos,
            "DISCNUMBER",
            "DISCTOTAL",
            "no_disc_number_tag",
            "no_disc_total_tag",
        ),
    ):
        if not numero and not total_novo:
            continue
        atual_par = list(audio.tags.get(atomo_par, []))
        num_atual, tot_atual = atual_par[0] if atual_par else (0, 0)
        novo_par = [
            (
                0 if omit_num in omitir else (numero or num_atual),
                0 if omit_tot in omitir else (total_novo or tot_atual),
            )
        ]
        if atual_par != novo_par:
            audio.tags[atomo_par] = novo_par
            mudancas.append(chave_num if numero else chave_tot)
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
    removidas: list[str] | None = None,
    omitir: Collection[str] = (),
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
        UFID,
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
    quadros = {chave: classe.__name__ for chave, classe in simples.items()}
    for chave in removidas or []:
        if chave in quadros and id3.getall(quadros[chave]):
            id3.delall(quadros[chave])
            mudancas.append(chave)
        elif chave in ("TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL"):
            quadro_id = "TRCK" if chave.startswith("TRACK") else "TPOS"
            atual = str(id3.get(quadro_id, ""))
            if atual:
                numero, _, total = atual.partition("/")
                novo = numero if chave.endswith("TOTAL") else (f"/{total}" if total else "")
                if novo.strip("/"):
                    if novo != atual:
                        id3.delall(quadro_id)
                        classe_par = TRCK if quadro_id == "TRCK" else TPOS
                        id3.add(classe_par(encoding=3, text=novo))
                        mudancas.append(chave)
                else:
                    id3.delall(quadro_id)
                    mudancas.append(chave)
        elif id3.getall(f"TXXX:{chave}"):
            id3.delall(f"TXXX:{chave}")
            mudancas.append(chave)
    for chave, classe in simples.items():
        valores = tags.get(chave)
        if valores:
            novo = classe(encoding=3, text=valores)
            if str(id3.get(classe.__name__, "")) != str(novo):
                id3.delall(classe.__name__)
                id3.add(novo)
                mudancas.append(chave)
    # Par número/total: componente ausente preserva o existente.
    for quadro_par, classe_par, numero, total_novo, chave_num, chave_tot, omit_num, omit_tot in (
        (
            "TRCK",
            TRCK,
            faixa.numero,
            faixa.total_faixas,
            "TRACKNUMBER",
            "TRACKTOTAL",
            "no_track_number_tag",
            "no_track_total_tag",
        ),
        (
            "TPOS",
            TPOS,
            faixa.disco,
            faixa.total_discos,
            "DISCNUMBER",
            "DISCTOTAL",
            "no_disc_number_tag",
            "no_disc_total_tag",
        ),
    ):
        if not numero and not total_novo:
            continue
        atual_texto = str(id3.get(quadro_par, ""))
        num_atual, _, tot_atual = atual_texto.partition("/")
        num_final = "" if omit_num in omitir else str(numero or num_atual or "")
        tot_final = "" if omit_tot in omitir else str(total_novo or tot_atual or "")
        texto = f"{num_final}/{tot_final}" if tot_final else num_final
        if texto and atual_texto != texto:
            id3.delall(quadro_par)
            id3.add(classe_par(encoding=3, text=texto))
            mudancas.append(chave_num if numero else chave_tot)
    # MusicBrainz no padrão Picard (igual ao núcleo/qobuz): track
    # em UFID http://musicbrainz.org, álbum/artista em TXXX.
    if tags.get("MUSICBRAINZ_TRACKID"):
        atuais_ufid = [
            q.data.decode("ascii", "replace")
            for q in id3.getall("UFID")
            if q.owner == "http://musicbrainz.org"
        ]
        if atuais_ufid != tags["MUSICBRAINZ_TRACKID"]:
            for quadro in list(id3.getall("UFID")):
                if quadro.owner == "http://musicbrainz.org":
                    del id3[quadro.HashKey]
            id3.add(UFID(owner="http://musicbrainz.org", data=tags["MUSICBRAINZ_TRACKID"][0].encode()))
            mudancas.append("MUSICBRAINZ_TRACKID")
    for chave, descricao in (
        ("MUSICBRAINZ_ALBUMID", "MusicBrainz Album Id"),
        ("MUSICBRAINZ_ARTISTID", "MusicBrainz Artist Id"),
    ):
        if tags.get(chave):
            atuais_mb = [str(v) for q in id3.getall(f"TXXX:{descricao}") for v in q.text]
            if atuais_mb != tags[chave]:
                id3.delall(f"TXXX:{descricao}")
                id3.add(TXXX(encoding=3, desc=descricao, text=tags[chave]))
                mudancas.append(chave)
    _tratadas_mp3 = set(simples) | {
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "COMMENT",
        "LYRICS",
        "MUSICBRAINZ_TRACKID",
        "MUSICBRAINZ_ALBUMID",
        "MUSICBRAINZ_ARTISTID",
        "COVER",
    }
    for chave in [c for c in tags if c not in _tratadas_mp3]:
        if tags.get(chave):
            atuais = [str(v) for q in id3.getall(f"TXXX:{chave}") for v in q.text]
            if atuais != tags[chave]:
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
            # Só o primeiro valor é gerenciado; notas adicionais
            # do mesmo quadro ficam intactas.
            if not alvo.text or str(alvo.text[0]) != tags["COMMENT"][0]:
                alvo.text = [tags["COMMENT"][0], *[str(v) for v in alvo.text[1:]]]
                mudancas.append("COMMENT")
        else:
            id3.add(COMM(encoding=3, lang="por", desc="", text=tags["COMMENT"]))
            mudancas.append("COMMENT")
    if tags.get("LYRICS"):
        atuais_uslt = [str(q.text) for q in id3.getall("USLT")]
        if atuais_uslt != [tags["LYRICS"][0]]:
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
