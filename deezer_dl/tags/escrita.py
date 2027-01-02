"""Escrita de tags do deezer-dl-ultra (MP3, FLAC, Opus e MP4).

Regra da família: nunca apagar valor existente com vazio; só
substituir com valor novo. Multi-tags só quando ligado na config.
Qualidade no COMMENT é a real entregue (representação baixada), nunca
o teto do nível configurado. Capa embutida só quando há bytes de capa
e a config pede; letra embutida só com texto real da conta.
``TITLESORT``/``ALBUMSORT`` são cópia exata de ``TITLE``/``ALBUM``:
sem código de ordenação próprio, o player não trata palavra inicial
(ex.: "Die") como artigo e não ordena a faixa na letra errada.
"""

from __future__ import annotations

import base64
import os
import struct
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

from ultra_core.comentario import (
    CATEGORIAS_COMENTARIO,
    comparar_comentarios,
    mesclar_comentario,
    montar_comentario,
    valor_do_slot_comentario,
)

from deezer_dl.api.models import Faixa
from deezer_dl.nucleo.explicito import (
    ADVISORY_EXPLICITO,
    CHAVES_ADVISORY,
    advisory_de_tags,
    avaliacoes_rating,
    limpar_marcador,
    tem_marcador,
    titulo_com_marcador,
)


def lang_uslt(texto: str) -> str:
    """Idioma ISO do USLT pelo texto entregue; desconhecido = ``xxx``.

    Nunca chuta ``por``/``eng``: detecção forte do núcleo nomeia o
    idioma (PT vira ``por``, EN vira ``eng``) e sem evidência o
    frame fica neutro (``xxx``), igual ao motor do ultra-core.
    """
    try:
        from deezer_dl.letras.servico import idioma_real

        idioma = idioma_real(texto)
    except Exception:
        idioma = ""
    try:
        from ultra_core.letras.idiomas import uslt_lang

        return str(uslt_lang(idioma or None))
    except Exception:
        return {"pt": "por", "en": "eng"}.get(idioma, "xxx")


# Toggle ``no_*_tag`` ligado => a tag não é gravada E a que uma
# gravação anterior deixou sai do arquivo (mesmo contrato dos
# irmãos). É ordem explícita de quem desligou, não "vazio apaga":
# dado ausente continua nunca removendo valor existente. Campos que
# o Deezer não entrega (regente, obra, tipo de mídia...) entram só
# pela remoção: se outro programa gravou, o toggle tira.
TOGGLES_REMOVER: dict[str, tuple[str, ...]] = {
    "no_album_artist_tag": ("ALBUMARTIST", "ALBUMARTISTSORT"),
    "no_album_title_tag": ("ALBUM", "ALBUMSORT"),
    "no_track_artist_tag": ("ARTIST", "ARTISTSORT"),
    "no_track_title_tag": ("TITLE", "TITLESORT"),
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
        # Só 06.1: gravar também 06.2 (``capa``) com a mesma origem
        # duplicava a linha no COMMENT (relato do Eduardo).
        slots["capa_embutida"] = capa_origem
    if letra_origem:
        slots["letra"] = letra_origem
    return slots


def deduplicar_comentario(comentario: str) -> str:
    """COMMENT canônico sem duplicata, notas 08 preservadas.

    Slot repetido cai pela mescla do núcleo (primeira ocorrência
    vence, excedente de outro serviço desce p/ notas); ``Capa: X``
    ao lado de ``Capa embutida: X`` é a mesma informação duas vezes
    (o deezer gravava os dois slots com a mesma origem) e sai;
    nota 08 repetida palavra por palavra também sai, nota distinta
    fica na ordem do usuário. Idempotente: segunda passada não muda.
    """
    texto = (comentario or "").strip("\n")
    if not texto.strip():
        return ""
    mesclado = mesclar_comentario(texto, {}, servico="Deezer")
    linhas = [linha.rstrip() for linha in mesclado.splitlines() if linha.strip()]
    capa_embutida = valor_do_slot_comentario(mesclado, "capa_embutida") or ""
    saida: list[str] = []
    vistas: set[str] = set()
    for linha in linhas:
        if capa_embutida and linha == f"Capa: {capa_embutida}":
            continue
        if linha in vistas:
            continue
        vistas.add(linha)
        saida.append(linha)
    return "\n".join(saida)


def diffs_comentario_slots(antes: str, depois: str) -> list[str]:
    """Diff do COMMENT por slot (endereço fixo), igual ao qobuz.

    Só os slots que mudaram de valor, um por linha no formato
    ``COMMENT 06.1 (Capa embutida): antigo -> novo`` (JSON e tela
    leem o mesmo texto; a tela agrupa num diff só e o núcleo põe o
    cabeçalho da categoria). Reordenação/deduplicação pura, sem
    valor novo, vira uma linha só -- nunca o COMMENT inteiro
    repetido nem um genérico "slots atualizados".
    """
    texto_antes = str(antes or "")
    texto_depois = str(depois or "")
    if texto_antes == texto_depois:
        return []
    rotulos = {
        slot.chave: (slot.rotulo_modelo or "Notas").format(servico="Deezer")
        for categoria in CATEGORIAS_COMENTARIO
        for slot in categoria.slots
    }
    diferencas = comparar_comentarios(texto_antes, texto_depois)
    if not diferencas:
        return ["COMMENT: ordem canônica aplicada (categorias 01–08)"]
    return [
        f"COMMENT {diferenca.endereco} ({rotulos.get(diferenca.slot, diferenca.slot)}): "
        f"{diferenca.antigo or '(vazio)'} -> {diferenca.novo or '(vazio)'}"
        for diferenca in diferencas
    ]


def comentarios_sem_duplicata(comentarios: list[str], novo: str) -> list[str]:
    """Valores COMMENT finais: gerenciado + notas distintas.

    Valor adicional igual ao gerenciado (ou que deduplicado vira o
    mesmo COMMENT) é duplicata e sai; nota de terceiro distinta
    fica intacta, na ordem.
    """
    saida = [novo]
    for valor in comentarios[1:]:
        if not valor.strip():
            continue
        if valor == novo or deduplicar_comentario(valor) == deduplicar_comentario(novo):
            continue
        if valor not in saida:
            saida.append(valor)
    return saida


def ler_comentarios(caminho: str) -> list[str]:
    """Todos os valores de COMMENT, gerenciado primeiro.

    O gerenciado é o quadro COMM sem descrição (MP3), o átomo
    nativo ``©cmt`` (M4A/MP4 -- o modo simplificado do Mutagen nem
    sempre o expõe, e a origem da letra mora nele) ou o 1º valor
    (demais formatos); os adicionais são notas de terceiros e o
    retag nunca os apaga (review devin).
    """
    try:
        if caminho.lower().endswith(".mp3"):
            from mutagen.id3 import ID3

            quadros = [q for q in ID3(caminho).getall("COMM") if q.text]
            quadros.sort(key=lambda q: bool(getattr(q, "desc", "")))
            return [str(q.text[0]) for q in quadros]
        if caminho.lower().endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            # O mutagen infere tags=None; em runtime é MP4Tags ou None.
            tags_brutas: MP4Tags | None = MP4(caminho).tags
            tags_mp4: Any = tags_brutas or {}
            valores = [str(v) for v in tags_mp4.get("\xa9cmt") or [] if str(v).strip()]
            if valores:
                return valores
            for chave, livres in tags_mp4.items():
                if str(chave).startswith("----:") and str(chave).rsplit(":", 1)[-1].upper() == "COMMENT":
                    decodificados = [
                        v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in livres or []
                    ]
                    decodificados = [v for v in decodificados if v.strip()]
                    if decodificados:
                        return decodificados
            return []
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


def comentario_tecnico_presente(caminho: str) -> bool:
    """Há COMMENT técnico (slots), não só nota do dono (08)?

    Diff de slot (ex.: formato da qualidade) não é falta: completar
    atualiza sem declarar incompleto. Ausente ou só nota é falta
    provada do COMMENT das 8 categorias.
    """
    comentario = ler_comentario(caminho)
    return bool(
        valor_do_slot_comentario(comentario, "fonte")
        or valor_do_slot_comentario(comentario, "qualidade")
        or valor_do_slot_comentario(comentario, "trk_id")
    )


def origem_do_comentario(caminho: str, slot: str) -> str:
    """Valor de um slot do COMMENT (ex.: ``letra``/``capa``), ou ``""``.

    É o que a árvore/resumo mostram p/ arquivo já existente: provedor
    e sincronia da letra e origem da capa vêm da tag gravada, nunca
    de promessa da execução atual.
    """
    comentario = ler_comentario(caminho)
    valor = valor_do_slot_comentario(comentario, slot) or ""
    if not valor and slot == "capa":
        valor = valor_do_slot_comentario(comentario, "capa_embutida") or ""
    return valor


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
    criar_comentario: bool = False,
) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}

    def por(chave: str, valor: object) -> None:
        if valor is None or valor == "":
            return
        tags[chave] = [str(valor)]

    def lista(chave: str, valores: list[str]) -> None:
        # multi_tags: uma tag por valor; desligado: todos numa tag só,
        # separados por vírgula (nunca só o principal). A mesma
        # deduplicação casefold do retag local evita que o catálogo
        # reintroduza o mesmo crédito com variação apenas de caixa.
        limpos = _dedup_casefold([v.strip() for v in valores if v and v.strip()])
        if limpos:
            tags[chave] = limpos if multi else [", ".join(limpos)]

    # Título limpo + exatamente um 🅴 se explícita (igual qobuz);
    # limpa sem marcador mesmo se a API trouxer o símbolo final.
    titulo_final = titulo_com_marcador(faixa.titulo, faixa.explicita)
    por("TITLE", titulo_final)
    # Ordenação exata: cópia do TITLE final (🅴 incluso), sem tirar
    # artigo nem gerar código (player ordena pela letra real).
    por("TITLESORT", titulo_final)
    lista("ARTIST", faixa.artistas or [faixa.artista])
    lista(
        "ALBUMARTIST",
        faixa.artistas_album or [faixa.artista_album or faixa.artista],
    )
    por("ALBUM", limpar_marcador(faixa.album))
    por("ALBUMSORT", limpar_marcador(faixa.album))
    por("DATE", faixa.data or faixa.ano)
    por("ISRC", faixa.isrc)
    por("DEEZER_ID", faixa.id)
    por("DEEZER_ALBUM_ID", faixa.album_id)
    por("DEEZER_ARTIST_ID", faixa.artista_id)
    por("DEEZER_PLAYLIST_ID", faixa.playlist_id)
    por("DEEZER_PLAYLIST_TITLE", faixa.playlist_titulo)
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
    elif qualidade_real or capa_origem or letra_origem or (criar_comentario and slots):
        # Retag de catálogo: COMMENT nasce com fonte/links mesmo sem
        # comentário prévio (não depende de capa/letra já existirem).
        comentario = montar_comentario(slots, servico="Deezer")
    else:
        comentario = ""
    comentario = deduplicar_comentario(comentario)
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
    # Advisory completo igual aos irmãos, só quando o catálogo
    # afirma explícita: ``None`` (desconhecido) não inventa nem
    # apaga; limpa afirmada remove o resíduo em quem grava.
    if faixa.explicita:
        for chave_advisory, valor_advisory in ADVISORY_EXPLICITO.items():
            por(chave_advisory, valor_advisory)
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


def explicita_do_arquivo(caminho: str) -> bool | None:
    """Prova de explícita no arquivo: advisory nativo ou 🅴/[E] no TITLE.

    Arquivo de outro programa só com ``rtng``/``ITUNESADVISORY``/
    ``RATING`` conta como explícito; valor limpo explícito prova o
    contrário; sem prova, ``None`` (não rebaixa nem inventa).
    """
    presentes = _presentes_tags(caminho)
    advisory = advisory_de_tags(presentes)
    if advisory is not None:
        return advisory
    titulo = (presentes.get("TITLE") or [""])[0]
    return True if tem_marcador(titulo) else None


def faixa_sem_rebaixar_explicito(faixa: Faixa, tags_antigas: dict[str, list[str]]) -> Faixa:
    """Catálogo desconhecido (``None``) não apaga explícito provado."""
    if faixa.explicita is not None:
        return faixa
    advisory = advisory_de_tags(tags_antigas)
    titulo = (tags_antigas.get("TITLE") or tags_antigas.get("title") or [""])[0]
    # Advisory limpo explícito (0/Clean/rtng=2) é prova de limpa:
    # marcador legado no TITLE não ressuscita o explícito.
    if advisory is True or (advisory is None and tem_marcador(titulo)):
        import dataclasses

        return dataclasses.replace(faixa, explicita=True)
    return faixa


def _faixa_efetiva(caminho: str, faixa: Faixa) -> Faixa:
    if faixa.explicita is not None:
        return faixa
    return faixa_sem_rebaixar_explicito(faixa, _presentes_tags(caminho))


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
    comentario_anterior: str = "",
    criar_comentario: bool = False,
) -> list[str]:
    """Grava só o que mudou; devolve os campos alterados (diff real).

    COMMENT mescla nas 8 categorias do núcleo sobre o atual: notas
    do usuário ficam na 08, slot sem valor novo mantém o antigo e
    vazio nunca apaga. ``forcar_ordem_comentario`` (retroativo
    ``tags``) regrava mesmo quando só a ordem canonicaliza.
    ``omitir`` são os toggles ``no_*_tag`` ligados: a tag não entra
    e a existente sai. ``dry_run`` calcula o diff sem gravar nada.
    """
    faixa = _faixa_efetiva(caminho, faixa)
    extensao = os.path.splitext(caminho)[1].lower()
    comentarios = ler_comentarios(caminho)
    sem_comentario = not comentarios
    if sem_comentario and comentario_anterior:
        # Substituição (force/reparo): notas 08 do arquivo antigo
        # entram na mescla do novo, deduplicadas.
        comentarios = [comentario_anterior]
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
        criar_comentario=criar_comentario,
    )
    if sem_comentario and comentario_anterior and not tags.get("COMMENT"):
        # Mescla igual ao anterior ainda precisa gravar no arquivo
        # novo (senão a nota 08 some na substituição).
        tags["COMMENT"] = [deduplicar_comentario(comentario_anterior)]
    removidas = list(chaves_removidas(omitir))
    # Catálogo sem título/álbum: TITLE/ALBUM local fica (vazio
    # nunca apaga) e o sort é cópia exata dele, não do catálogo.
    completar_sort_fonte_local(tags, caminho, omitir)
    if faixa.explicita is False and "EXPLICIT" not in removidas:
        # Catálogo afirma "não explícita": resíduo de gravação
        # anterior sai (ausência é o valor, igual aos irmãos).
        removidas.extend(("EXPLICIT", "ITUNESADVISORY", "RATING"))
    # RATING em estrelas é avaliação do usuário, não advisory:
    # nunca sobrescrever/apagar (EXPLICIT/ITUNESADVISORY carregam
    # o aviso quando a avaliação ocupa o RATING).
    avaliacoes = avaliacoes_rating(_presentes_tags(caminho).get("RATING"))
    if avaliacoes:
        if tags.get("RATING") == ["Explicit"]:
            tags.pop("RATING")
        if "RATING" in removidas:
            removidas = [chave for chave in removidas if chave != "RATING"]
            tags["RATING"] = avaliacoes
    if len(comentarios) > 1:
        # Nota adicional distinta fica; duplicata do gerenciado sai
        # mesmo quando o gerenciado já estava canônico.
        base = tags["COMMENT"][0] if tags.get("COMMENT") else deduplicar_comentario(comentarios[0])
        sem_duplicata = comentarios_sem_duplicata(comentarios, base)
        if tags.get("COMMENT") or sem_duplicata != comentarios:
            tags["COMMENT"] = sem_duplicata if extensao != ".mp3" else [base]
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


def reconciliar_explicito_local(
    caminho: str, *, dry_run: bool = False, omitir: Collection[str] = ()
) -> list[str]:
    """Offline: advisory/TITLE/TITLESORT reconciliam do próprio arquivo.

    Prova é o advisory nativo (``rtng`` incluso) ou o marcador no
    TITLE; sem prova, nada muda (desconhecido não rebaixa). Explícita
    completa o trio e exatamente um 🅴; limpa provada tira o resíduo.
    Devolve diffs ``CHAVE: antigo -> novo``.
    """
    presentes = _presentes_tags(caminho)
    titulo = (presentes.get("TITLE") or [""])[0]
    explicita = advisory_de_tags(presentes)
    if explicita is None and (tem_marcador(titulo) or tem_marcador((presentes.get("TITLESORT") or [""])[0])):
        explicita = True
    if explicita is None:
        return []
    valores: dict[str, list[str]] = {}
    if titulo and "no_track_title_tag" not in omitir:
        final = titulo_com_marcador(titulo, explicita)
        valores["TITLE"] = [final]
        valores["TITLESORT"] = [final]
    removidas: list[str] = []
    # Avaliação em estrelas no RATING fica: advisory vai em
    # EXPLICIT/ITUNESADVISORY e limpa só tira o resíduo advisory.
    avaliacoes = avaliacoes_rating(presentes.get("RATING"))
    if explicita:
        if "no_explicit_tag" not in omitir:
            valores.update({chave: [valor] for chave, valor in ADVISORY_EXPLICITO.items()})
            if avaliacoes:
                valores.pop("RATING", None)
    else:
        removidas = list(CHAVES_ADVISORY)
        if avaliacoes:
            removidas.remove("RATING")
            valores["RATING"] = avaliacoes
    mudancas = gravar_valores(caminho, valores, dry_run=dry_run, removidas=removidas)
    diffs: list[str] = []
    for chave in mudancas:
        antigo = "; ".join(presentes.get(chave, [])) or "(vazio)"
        novo = "; ".join(valores.get(chave, [])) or "(removida)"
        diffs.append(f"{chave}: {antigo} -> {novo}")
    return diffs


def atualizar_slot_comentario(caminho: str, slot: str, origem: str) -> list[str]:
    """Atualiza um slot do COMMENT (deduplicado, notas 08 mantidas).

    P/ origem nova de capa/letra que substituiu a antiga: completar
    só faltantes não trocaria o slot já presente.
    """
    from ultra_core.comentario import mesclar_comentario

    comentarios = ler_comentarios(caminho)
    novo = deduplicar_comentario(mesclar_comentario(comentarios[0] if comentarios else "", {slot: origem}))
    valores = comentarios_sem_duplicata(comentarios or [novo], novo)
    if caminho.lower().endswith(".mp3"):
        valores = [novo]
    return gravar_valores(caminho, {"COMMENT": valores})


ROTULOS_TAGS = {
    "TITLE": "título",
    "TITLESORT": "título (ordenação)",
    "ARTIST": "artista",
    "ALBUMARTIST": "artista do álbum",
    "ALBUM": "álbum",
    "ALBUMSORT": "álbum (ordenação)",
    "DATE": "data",
    "GENRE": "gênero",
    "LABEL": "gravadora",
    "COPYRIGHT": "copyright",
    "ISRC": "ISRC",
    "UPC": "UPC",
    "DEEZER_ID": "DEEZER_ID",
    "DEEZER_ALBUM_ID": "ID do álbum",
    "DEEZER_ARTIST_ID": "ID do artista",
    "DEEZER_TRACK_URL": "link da faixa",
    "DEEZER_ALBUM_URL": "link do álbum",
    "DEEZER_ARTIST_URL": "link do artista",
    "TRACKNUMBER": "número da faixa",
    "TRACKTOTAL": "total de faixas",
    "DISCNUMBER": "número do disco",
    "DISCTOTAL": "total de discos",
    "COMPOSER": "compositor",
    "LYRICIST": "letrista",
    "PRODUCER": "produtor",
    "MIXER": "mixagem",
    "ENGINEER": "engenharia",
    "ARRANGER": "arranjo",
    "CONDUCTOR": "regente",
    "COMMENT": "COMMENT",
    "EXPLICIT": "explícita",
    "ITUNESADVISORY": "explícita (iTunes)",
    "RATING": "explícita (rating)",
    "BPM": "BPM",
    "RELEASETYPE": "tipo de lançamento",
}


# Campos de ordenação com representação canônica própria (MP3
# TSOT/TSOA/TSOP/TSO2, M4A sonm/soal/soar/soaa, Vorbis a própria
# chave). Só TITLESORT/ALBUMSORT nascem aqui, cópia exata de
# TITLE/ALBUM; ARTISTSORT/ALBUMARTISTSORT seguem como hoje (o
# catálogo não os gera) e só entram p/ a representação velha
# (TXXX/freeform) sair quando o campo é gravado/removido.
CAMPOS_ORDENACAO = ("TITLESORT", "ALBUMSORT", "ARTISTSORT", "ALBUMARTISTSORT")
_QUADROS_ORDENACAO_MP3 = {
    "TITLESORT": "TSOT",
    "ALBUMSORT": "TSOA",
    "ARTISTSORT": "TSOP",
    "ALBUMARTISTSORT": "TSO2",
}

# Campos multivalorados do deezer (``montar_tags``): ligado, uma tag
# por valor; desligado, todos separados por vírgula numa tag só,
# nunca só o principal. É a lista de créditos do núcleo
# (``ultra_core.tags.CAMPOS_MULTI_VALOR_PADRAO``) sem os ``*SORT``
# (o Deezer não os entrega) e com ``CONDUCTOR``, que o catálogo traz.
CAMPOS_MULTI = (
    "ARTIST",
    "ALBUMARTIST",
    "GENRE",
    "COMPOSER",
    "LYRICIST",
    "PRODUCER",
    "MIXER",
    "ENGINEER",
    "ARRANGER",
    "CONDUCTOR",
)

try:
    from ultra_core.tags import NOMES_COM_VIRGULA_PADRAO as _NOMES_COM_VIRGULA
except Exception:  # núcleo antigo sem a lista: protege ao menos o clássico
    _NOMES_COM_VIRGULA = frozenset({"Tyler, The Creator"})


def _dedup_casefold(valores: Iterable[str]) -> list[str]:
    """Sem repetir por ``casefold``, preservando a primeira grafia."""
    vistos: set[str] = set()
    saida: list[str] = []
    for valor in valores:
        limpo = str(valor).strip()
        if limpo and limpo.casefold() not in vistos:
            vistos.add(limpo.casefold())
            saida.append(limpo)
    return saida


def _tokens_segmento_multi(
    segmento: str, catalogo: list[str], *, genero: bool, multi: bool
) -> list[tuple[str, bool]]:
    """Um valor presente vira os valores que ele realmente guarda.

    ``;`` já foi quebrado por quem chama. Nome só quebra com prova
    da lista inteira: o segmento é a junção exata (``", ".join``) de
    valores do catálogo/protegidos (``Tyler, The Creator, Feat``) --
    coincidência de um fragmento (``Smith, John`` com ``Smith`` no
    catálogo) não parte o nome local; nome protegido/com vírgula do
    catálogo ou dois valores provados também provam a fronteira
    (``Tyler, The Creator, Extra``). Desligado, a tag única já é o
    formato certo e a leitura solta só confere a união p/ rejuntar
    igual (idempotente). Gênero mantém a quebra legada
    por vírgula em todas as partes (gênero não é nome de pessoa),
    respeitando gênero do catálogo com vírgula remontável.
    """
    protegidos = {nome.casefold() for nome in (*catalogo, *_NOMES_COM_VIRGULA)}
    if segmento.casefold() in protegidos or "," not in segmento:
        return [(segmento, segmento.casefold() in protegidos)]
    partes = [parte.strip() for parte in segmento.split(",") if parte.strip()]
    if len(partes) < 2:
        return [(segmento, False)]
    # Remonta as partes casando o nome protegido mais longo em cada
    # posição; parte sem casamento é extra de um pedaço só.
    tokens: list[tuple[str, bool]] = []
    indice = 0
    while indice < len(partes):
        casou = 0
        for fim in range(len(partes), indice, -1):
            if ", ".join(partes[indice:fim]).casefold() in protegidos:
                casou = fim
                break
        if casou:
            tokens.append((", ".join(partes[indice:casou]), True))
            indice = casou
        else:
            tokens.append((partes[indice], False))
            indice += 1
    if genero or not multi:
        return tokens
    provados = [token for token, provado in tokens if provado]
    if len(provados) == len(tokens) or len(provados) >= 2 or any("," in t for t in provados):
        return tokens
    return [(segmento, False)]


def _quebrar_segmento_multi(segmento: str, catalogo: list[str], *, genero: bool, multi: bool) -> list[str]:
    return [
        token for token, _provado in _tokens_segmento_multi(segmento, catalogo, genero=genero, multi=multi)
    ]


def _segmentos_remontados(atuais: list[str], catalogo: list[str]) -> list[str]:
    """Segmentos (``;``) com nome protegido remontado na fronteira.

    Nome com vírgula partido entre tags vizinhas volta a ser um
    segmento só, inclusive quando a segunda parte abre uma lista
    (``["Tyler", "The Creator, Feat"]`` vira ``["Tyler, The
    Creator", "Feat"]``). Tag ambígua inteira nunca é consumida:
    ``["Kowalski, Tyler", "The Creator"]`` fica como está.
    """
    protegidos = {nome.casefold() for nome in (*catalogo, *_NOMES_COM_VIRGULA)}
    segmentos = [
        limpo for atual in atuais for segmento in str(atual).split(";") if (limpo := segmento.strip())
    ]
    indice = 0
    while indice < len(segmentos) - 1:
        esquerda = [parte.strip() for parte in segmentos[indice].split(",") if parte.strip()]
        direita = [parte.strip() for parte in segmentos[indice + 1].split(",") if parte.strip()]
        # Só consome fronteira quando a esquerda é um fragmento só
        # (sem vírgula -- tag ambígua inteira como ``Kowalski,
        # Tyler`` nunca é partida) que completa nome protegido no
        # início da direita; o sufixo local da direita (``Clara
        # Costa``) fica como segmento separado, sem precisar constar
        # do catálogo. Direita inteira já nome do catálogo/protegido
        # (``Ana, Maria``) nunca é consumida pela fronteira.
        casou: int | None = None
        if len(esquerda) == 1 and segmentos[indice + 1].casefold() not in protegidos:
            for fim in range(len(direita), 0, -1):
                candidato = ", ".join([*esquerda, *direita[:fim]])
                if candidato.casefold() in protegidos:
                    casou = fim
                    break
        if not casou:
            indice += 1
            continue
        segmentos[indice] = ", ".join([*esquerda, *direita[:casou]])
        resto_texto = ", ".join(direita[casou:])
        if resto_texto:
            segmentos[indice + 1] = resto_texto
        else:
            del segmentos[indice + 1]
    return segmentos


def _valores_presentes_multi(
    atuais: list[str], catalogo: list[str], *, genero: bool, multi: bool
) -> list[str]:
    """Valores reais do campo presente: ``;`` sempre separa, vírgula
    só com a prova do catálogo (ver ``_quebrar_segmento_multi``)."""
    valores: list[str] = []
    for segmento in _segmentos_remontados(atuais, catalogo):
        valores.extend(_quebrar_segmento_multi(segmento, catalogo, genero=genero, multi=multi))
    # Nome com vírgula partido em tags vizinhas por outro programa
    # (``["Tyler", "The Creator"]``) volta a ser um valor só quando a
    # junção é nome do catálogo/protegido.
    protegidos = {nome.casefold() for nome in (*catalogo, *_NOMES_COM_VIRGULA)}
    remontados: list[str] = []
    indice = 0
    while indice < len(valores):
        casou = 0
        for fim in range(len(valores), indice + 1, -1):
            if ", ".join(valores[indice:fim]).casefold() in protegidos:
                casou = fim
                break
        if casou:
            remontados.append(", ".join(valores[indice:casou]))
            indice = casou
        else:
            remontados.append(valores[indice])
            indice += 1
    return _dedup_casefold(remontados)


def _uniao_multi(atuais: list[str], catalogo: list[str], *, multi: bool, genero: bool = False) -> list[str]:
    """União existente + catálogo formatada conforme ``multi_tags``.

    Existente primeiro (extra e grafia do usuário preservados),
    faltantes do catálogo depois, dedup por ``casefold``; ligado,
    uma tag por valor, desligado, todos por vírgula numa tag só.
    Catálogo vazio nunca apaga: sem catálogo, só reformata o
    presente (``;`` separa, lista junta quando desligado).
    """
    if not multi and not genero:
        # Tag única: fragmento ambíguo não deduplica (``Silva, Ana``
        # + ``Souza, Ana`` junta inteiro, sem perder o segundo Ana);
        # só valor provado do catálogo/protegido deduplica e o
        # faltante do catálogo entra no fim. Idempotente: rejuntar a
        # tag já juntada devolve o mesmo texto.
        # Segmento inteiro repetido (só caixa muda) é duplicata de
        # limite conhecido; fragmento ambíguo dentro de segmento
        # distinto continua preservado.
        remontados = _dedup_casefold(_segmentos_remontados(atuais, catalogo))
        # Unidades com limite conhecido (provado ou segmento de um
        # token só) x fragmentos ambíguos: presença do catálogo só
        # atravessando fronteira entre unidades, nunca contida num
        # crédito reconhecido (``Ana`` dentro de ``Silva, Ana`` não
        # comprova o crédito separado ``Ana``).
        unidades: list[tuple[str, bool]] = []
        provados_vistos: set[str] = set()
        for segmento in remontados:
            tokens = _tokens_segmento_multi(segmento, catalogo, genero=False, multi=False)
            # Repetição exata dentro da mesma tag única não
            # deduplica: a sequência pode admitir créditos separados
            # (``Silva, Ana, Silva, Ana`` guarda o ``Silva`` local).
            # Duplicata só de caixa (``Main, Guest, main``) é o mesmo
            # crédito e sai, preservando a primeira grafia — mas só
            # com o segmento inteiro confirmado: havendo fragmento
            # ambíguo (``Lima, Costa, LIMA, Ana``), o ``LIMA`` pode
            # ser parte de crédito local e fica.
            segmento_confirmado = all(provado or len(tokens) == 1 for _t, provado in tokens)
            vistos_segmento: dict[str, str] = {}
            for token, provado in tokens:
                completo = provado or len(tokens) == 1
                if completo:
                    if token.casefold() in provados_vistos:
                        continue
                    grafia = vistos_segmento.get(token.casefold())
                    # ``SILVA, Ana`` após ``Silva, Ana``, com ``Ana``
                    # no catálogo (qualquer caixa), guarda crédito
                    # local ``SILVA`` + ``Ana`` da passada anterior:
                    # sufixo do catálogo e parte com a mesma grafia
                    # denunciam a fronteira fundida. Sem decomposição
                    # (``TYLER, The Creator``; ``SILVA, ANA`` com
                    # todas as partes em outra caixa), é duplicata.
                    partes_token = token.split(", ")
                    catalogo_casefold = {nome.casefold() for nome in catalogo}
                    decomposicao = (
                        grafia is not None
                        and any(
                            ", ".join(partes_token[corte:]).casefold() in catalogo_casefold
                            for corte in range(1, len(partes_token))
                        )
                        and any(
                            parte_grafia == parte_token
                            for parte_grafia, parte_token in zip(
                                grafia.split(", "), partes_token, strict=True
                            )
                        )
                    )
                    if segmento_confirmado and grafia is not None and grafia != token and not decomposicao:
                        continue
                    vistos_segmento.setdefault(token.casefold(), token)
                unidades.append((token, completo))
            provados_vistos |= set(vistos_segmento)
        # Presença por sobreposição só com as unidades originais:
        # crédito recém-acrescentado não comprova o próximo.
        unidades_originais = list(unidades)
        for valor in catalogo:
            limpo = valor.strip()
            if not limpo or limpo.casefold() in provados_vistos:
                continue
            texto = ", ".join(token for token, _completo in unidades_originais).casefold()
            nome = limpo.casefold()
            fronteiras: set[int] = set()
            posicao = 0
            for token, _completo in unidades_originais[:-1]:
                posicao += len(token.casefold()) + 2
                fronteiras.add(posicao - 2)
            # Unidade reconhecida repetida: o nome contido nela pode
            # ser o crédito acrescentado na passada anterior e
            # fundido na releitura (``Silva, Ana, Silva, Ana`` guarda
            # ``Silva`` + ``Ana``); contido em unidade única, não.
            contagem: dict[str, int] = {}
            for token, _completo in unidades_originais:
                contagem[token.casefold()] = contagem.get(token.casefold(), 0) + 1
            intervalos: list[tuple[int, int, str]] = []
            posicao = 0
            for token, _completo in unidades_originais:
                intervalos.append((posicao, posicao + len(token.casefold()), token.casefold()))
                posicao += len(token.casefold()) + 2
            presente = False
            inicio = texto.find(nome)
            while inicio >= 0 and not presente:
                fim = inicio + len(nome)
                borda = (inicio == 0 or texto[inicio - 2 : inicio] == ", ") and (
                    fim == len(texto) or texto[fim : fim + 2] == ", "
                )
                contido_duplicado = any(
                    ini <= inicio and fim <= fim_unidade and contagem[unidade] > 1
                    for ini, fim_unidade, unidade in intervalos
                )
                if borda and (any(inicio < fronteira < fim for fronteira in fronteiras) or contido_duplicado):
                    presente = True
                inicio = texto.find(nome, inicio + 1)
            if not presente:
                provados_vistos.add(limpo.casefold())
                unidades.append((limpo, True))
        saida = [token for token, _completo in unidades]
        return [", ".join(saida)] if saida else []
    uniao = _dedup_casefold(
        [*_valores_presentes_multi(atuais, catalogo, genero=genero, multi=multi), *catalogo]
    )
    if not uniao:
        return []
    return uniao if multi else [", ".join(uniao)]


# Quadro ID3 padrão de cada campo multi (créditos fora daqui moram
# em ``TXXX:<campo>``, que é onde o deezer grava; outro programa pode
# ter gravado LYRICIST em TEXT e CONDUCTOR em TPE3).
_QUADROS_MULTI_MP3 = {
    "ARTIST": "TPE1",
    "ALBUMARTIST": "TPE2",
    "GENRE": "TCON",
    "COMPOSER": "TCOM",
    "LYRICIST": "TEXT",
    "CONDUCTOR": "TPE3",
}


def _presentes_tags(caminho: str) -> dict[str, list[str]]:
    from deezer_dl.biblioteca.local import _tags

    presentes: dict[str, list[str]] = {}
    for chave, valores in _tags(caminho).items():
        limpos = [str(v).strip() for v in valores if str(v).strip()]
        if limpos:
            presentes[str(chave).upper()] = limpos
    if "LABEL" not in presentes and presentes.get("ORGANIZATION"):
        presentes["LABEL"] = presentes["ORGANIZATION"]
    if "UPC" not in presentes and presentes.get("BARCODE"):
        presentes["UPC"] = presentes["BARCODE"]
    # Campo multi pode morar em duas representações (TXXX do deezer +
    # quadro padrão de outro programa; átomo + freeform no M4A, caixa
    # da descrição/sufixo variando): a união lê todas, senão completar
    # grava numa e a outra velha mantém o campo "faltante" para sempre.
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".mp3"):
            from mutagen.id3 import ID3

            id3 = ID3(caminho)
            for campo in CAMPOS_MULTI:
                valores_campo: list[str] = []
                for quadro in id3.getall("TXXX"):
                    if str(getattr(quadro, "desc", "")).upper() == campo:
                        valores_campo.extend(str(v) for v in quadro.text)
                quadro_id = _QUADROS_MULTI_MP3.get(campo)
                if quadro_id:
                    padrao = id3.get(quadro_id)
                    if padrao is not None:
                        valores_campo.extend(str(v) for v in padrao.text)
                limpos = list(dict.fromkeys(v.strip() for v in valores_campo if v.strip()))
                if limpos:
                    presentes[campo] = limpos
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio = MP4(caminho)
            # O mutagen infere tags=None; em runtime é MP4Tags ou None.
            tags_mp4: MP4Tags | None = audio.tags
            if tags_mp4:
                for campo in CAMPOS_MULTI:
                    valores_campo = []
                    atomo = _ATOMOS_MP4.get(campo)
                    if atomo:
                        valores_campo.extend(str(v) for v in tags_mp4.get(atomo, []))
                    for chave_atomo in tags_mp4.keys():
                        texto_chave = str(chave_atomo)
                        if texto_chave.startswith("----:") and (
                            texto_chave.rsplit(":", 1)[-1].upper() == campo
                        ):
                            valores_campo.extend(
                                v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                                for v in tags_mp4[chave_atomo]
                            )
                    limpos = list(dict.fromkeys(v.strip() for v in valores_campo if v.strip()))
                    if limpos:
                        presentes[campo] = limpos
    except Exception:
        pass
    return presentes


def _representacoes_duplicadas(caminho: str) -> set[str]:
    """Campos multi com mais de uma representação física no arquivo.

    Valor igual na canônica e na velha (``TXXX:LYRICIST`` + ``TEXT``,
    átomo + freeform, caixa variando) some no dedup da leitura; sem
    este sinal o diff pareceria vazio e a cópia velha nunca sairia.
    """
    duplicadas: set[str] = set()
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".mp3"):
            from mutagen.id3 import ID3

            id3 = ID3(caminho)
            for campo in CAMPOS_MULTI:
                representacoes = sum(
                    1
                    for quadro in id3.getall("TXXX")
                    if str(getattr(quadro, "desc", "")).upper() == campo and quadro.text
                )
                quadro_id = _QUADROS_MULTI_MP3.get(campo)
                if quadro_id and id3.get(quadro_id) is not None and id3.get(quadro_id).text:
                    representacoes += 1
                if representacoes > 1:
                    duplicadas.add(campo)
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio = MP4(caminho)
            # O mutagen infere tags=None; em runtime é MP4Tags ou None.
            tags_mp4: MP4Tags | None = audio.tags
            if tags_mp4:
                for campo in CAMPOS_MULTI:
                    representacoes = 0
                    atomo = _ATOMOS_MP4.get(campo)
                    if atomo and tags_mp4.get(atomo):
                        representacoes += 1
                    representacoes += sum(
                        1
                        for chave_atomo in tags_mp4.keys()
                        if str(chave_atomo).startswith("----:")
                        and str(chave_atomo).rsplit(":", 1)[-1].upper() == campo
                        and tags_mp4[chave_atomo]
                    )
                    if representacoes > 1:
                        duplicadas.add(campo)
    except Exception:
        pass
    return duplicadas


def _representacoes_ordenacao(
    caminho: str,
) -> dict[str, tuple[list[list[str]], list[list[str]]]]:
    """Representações físicas de TITLESORT/ALBUMSORT, valor cru.

    ``{campo: (canônicas, velhas)}``: canônica é TSOT/TSOA,
    sonm/soal ou a chave Vorbis; velha é ``TXXX:<campo>``/freeform
    em qualquer caixa. Separadas porque legado sozinho com texto
    certo ainda precisa migrar p/ a canônica (player que só lê a
    padrão ficaria sem ordenação) -- a leitura comum funde tudo e
    apara espaços, escondendo a divergência exata.
    """
    representacoes: dict[str, tuple[list[list[str]], list[list[str]]]] = {
        campo: ([], []) for campo in ("TITLESORT", "ALBUMSORT")
    }
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".mp3"):
            from mutagen.id3 import ID3

            id3 = ID3(caminho)
            for campo, (canonicas, velhas) in representacoes.items():
                for quadro in id3.getall(_QUADROS_ORDENACAO_MP3[campo]):
                    canonicas.append([str(v) for v in quadro.text])
                for quadro in id3.getall("TXXX"):
                    if str(getattr(quadro, "desc", "")).upper() == campo:
                        velhas.append([str(v) for v in quadro.text])
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio = MP4(caminho)
            # O mutagen infere tags=None; em runtime é MP4Tags ou None.
            tags_mp4: MP4Tags | None = audio.tags
            if tags_mp4:
                for campo, (canonicas, velhas) in representacoes.items():
                    atomo = _ATOMOS_MP4[campo]
                    if atomo in tags_mp4:
                        canonicas.append([str(v) for v in tags_mp4[atomo]])
                    for chave_atomo in tags_mp4.keys():
                        texto_chave = str(chave_atomo)
                        if (
                            texto_chave.startswith("----:")
                            and texto_chave.rsplit(":", 1)[-1].upper() == campo
                        ):
                            velhas.append(
                                [
                                    v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                                    for v in tags_mp4[chave_atomo]
                                ]
                            )
        elif minusculo.endswith((".flac", ".opus", ".ogg")):
            audio_vorbis: Any
            if minusculo.endswith(".flac"):
                from mutagen.flac import FLAC

                audio_vorbis = FLAC(caminho)
            elif minusculo.endswith(".opus"):
                from mutagen.oggopus import OggOpus

                audio_vorbis = OggOpus(caminho)
            else:
                from mutagen.oggvorbis import OggVorbis

                audio_vorbis = OggVorbis(caminho)
            for campo, (canonicas, _velhas) in representacoes.items():
                if campo in audio_vorbis:
                    canonicas.append([str(v) for v in audio_vorbis[campo]])
    except Exception:
        pass
    return representacoes


def _fontes_ordenacao(caminho: str) -> dict[str, str]:
    """TITLE/ALBUM locais crus por campo de ordenação (``""`` se não há).

    Mesma seleção da leitura da biblioteca (``_tags``): canônica
    presente manda (TIT2/TALB, ©nam/©alb, chave Vorbis); sem ela,
    a última tag livre equivalente (``TXXX:TITLE``/freeform em
    qualquer caixa/namespace) é a exibida e é dela que o sort
    copia, sem aparar.
    """
    fontes = {"TITLESORT": "", "ALBUMSORT": ""}
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".mp3"):
            from mutagen.id3 import ID3

            id3 = ID3(caminho)
            for campo_sort, quadro_id, campo_fonte in (
                ("TITLESORT", "TIT2", "TITLE"),
                ("ALBUMSORT", "TALB", "ALBUM"),
            ):
                quadro = id3.get(quadro_id)
                if quadro is not None:
                    valores = [str(v) for v in quadro.text]
                else:
                    representacoes = [
                        [str(v) for v in q.text]
                        for q in id3.getall("TXXX")
                        if str(getattr(q, "desc", "")).upper() == campo_fonte
                    ]
                    valores = representacoes[-1] if representacoes else []
                fonte = next((v for v in valores if v.strip()), "")
                if fonte:
                    fontes[campo_sort] = fonte
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio = MP4(caminho)
            # O mutagen infere tags=None; em runtime é MP4Tags ou None.
            tags_mp4: MP4Tags | None = audio.tags
            if tags_mp4:
                for campo_sort, atomo, campo_fonte in (
                    ("TITLESORT", "\xa9nam", "TITLE"),
                    ("ALBUMSORT", "\xa9alb", "ALBUM"),
                ):
                    if atomo in tags_mp4:
                        valores = [str(v) for v in tags_mp4[atomo]]
                    else:
                        representacoes = [
                            [
                                v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                                for v in tags_mp4[chave_atomo]
                            ]
                            for chave_atomo in tags_mp4.keys()
                            if str(chave_atomo).startswith("----:")
                            and str(chave_atomo).rsplit(":", 1)[-1].upper() == campo_fonte
                        ]
                        valores = representacoes[-1] if representacoes else []
                    fonte = next((v for v in valores if v.strip()), "")
                    if fonte:
                        fontes[campo_sort] = fonte
        elif minusculo.endswith((".flac", ".opus", ".ogg")):
            audio_vorbis: Any
            if minusculo.endswith(".flac"):
                from mutagen.flac import FLAC

                audio_vorbis = FLAC(caminho)
            elif minusculo.endswith(".opus"):
                from mutagen.oggopus import OggOpus

                audio_vorbis = OggOpus(caminho)
            else:
                from mutagen.oggvorbis import OggVorbis

                audio_vorbis = OggVorbis(caminho)
            for campo_sort, campo_fonte in (("TITLESORT", "TITLE"), ("ALBUMSORT", "ALBUM")):
                valores = [str(v) for v in audio_vorbis.get(campo_fonte, [])]
                fonte = next((v for v in valores if v.strip()), "")
                if fonte:
                    fontes[campo_sort] = fonte
    except Exception:
        pass
    return fontes


def completar_sort_fonte_local(
    tags: dict[str, list[str]], caminho: str, omitir: Collection[str] = ()
) -> dict[str, list[str]]:
    """Preenche TITLESORT/ALBUMSORT ausentes do plano pela fonte local.

    Catálogo sem título/álbum não apaga o TITLE/ALBUM do arquivo;
    o sort planejado é cópia exata dele. Mesmo plano p/ gravar e
    p/ a simulação/diff mostrarem o valor que realmente entra.
    """
    removidas = chaves_removidas(omitir)
    fontes = _fontes_ordenacao(caminho)
    for campo_sort in ("TITLESORT", "ALBUMSORT"):
        if campo_sort not in tags and campo_sort not in removidas and fontes.get(campo_sort):
            tags[campo_sort] = [fontes[campo_sort]]
    return tags


def tags_faltantes(
    caminho: str,
    faixa: Faixa,
    *,
    multi: bool = False,
    qualidade_real: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    omitir: Collection[str] = (),
) -> dict[str, list[str]]:
    """Tags do catálogo que faltam no arquivo (só completar, nunca trocar).

    Valor presente diferente do catálogo fica (edição do usuário ou
    numeração de playlist não é "faltante"); vazio do catálogo nunca
    apaga. Exceção: TITLESORT/ALBUMSORT são cópia exata do
    TITLE/ALBUM que fica no arquivo (local editado preservado
    vence o catálogo; catálogo só quando o arquivo não tem) --
    código antigo errado, duplicado ou só em representação velha
    (TXXX/freeform) é corrigido/migrado, senão o player ordena
    pela letra errada p/ sempre. Parciais que
    completam sem perder: data só com ano ganha
    a data completa do mesmo ano, todo campo multi (artista, artista
    do álbum, gênero, compositor e créditos) ganha os valores do
    catálogo que faltam em união com o presente e converte o formato
    conforme ``multi_tags`` -- ligado uma tag por valor, desligado
    todos por vírgula numa tag só, nunca só o principal, extra
    existente preservado e nome com vírgula intacto -- e número sem
    total ganha o total. Campo multi presente sem catálogo só
    reformata (``;`` separa, lista junta quando desligado). COMMENT
    entra quando a mescla das 8 categorias acrescenta slot
    (capa/letra/qualidade/links). Só entra no diff o que difere do
    presente: segunda passada não regrava nada.
    """
    faixa = _faixa_efetiva(caminho, faixa)
    comentarios = ler_comentarios(caminho)
    esperadas = montar_tags(
        faixa,
        multi=multi,
        qualidade_real=qualidade_real,
        comentario_atual=comentarios[0] if comentarios else "",
        capa_origem=capa_origem,
        letra_origem=letra_origem,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
        omitir=omitir,
    )
    # Lista crua do catálogo (uma entrada por valor) p/ a união dos
    # campos multi; ``esperadas`` já vem formatada p/ gravar direto.
    catalogo_cru = montar_tags(faixa, multi=True, omitir=omitir)
    presentes = _presentes_tags(caminho)
    # TITLE local editado fica, mas o marcador reconcilia com o
    # catálogo (🅴 único se explícita, nenhum se limpa); sem prova
    # (None) o título local não é tocado.
    if faixa.explicita is not None and presentes.get("TITLE") and "no_track_title_tag" not in omitir:
        esperadas["TITLE"] = [titulo_com_marcador(presentes["TITLE"][0], faixa.explicita)]
    ordenacao_presente = _representacoes_ordenacao(caminho)
    fontes_locais = _fontes_ordenacao(caminho)
    # Sort copia o TITLE/ALBUM que fica no arquivo (local editado
    # vence o catálogo), com o marcador reconciliado.
    titulo_que_fica = fontes_locais["TITLESORT"] or faixa.titulo
    if faixa.explicita is not None:
        titulo_que_fica = titulo_com_marcador(titulo_que_fica, faixa.explicita)
    fontes_finais = {
        "TITLESORT": titulo_que_fica,
        "ALBUMSORT": limpar_marcador(fontes_locais["ALBUMSORT"] or faixa.album),
    }
    faltantes: dict[str, list[str]] = {}

    def _sort_faltante(campo: str) -> None:
        fonte = fontes_finais[campo]
        if not fonte.strip() or campo in chaves_removidas(omitir):
            return
        canonicas, velhas = ordenacao_presente[campo]
        if canonicas != [[fonte]] or velhas:
            faltantes[campo] = [fonte]

    for chave, valores in esperadas.items():
        if chave in CAMPOS_MULTI:
            continue  # união/conversão abaixo, não só completar ausente
        if chave in ("TITLESORT", "ALBUMSORT"):
            _sort_faltante(chave)
            continue
        atuais = presentes.get(chave, [])
        if chave == "COMMENT":
            if valores and valores[0] != (comentarios[0] if comentarios else ""):
                faltantes[chave] = valores
            continue
        if chave in ("TRACKNUMBER", "DISCNUMBER"):
            if not atuais:
                faltantes[chave] = valores
            continue
        if chave in ("TRACKTOTAL", "DISCTOTAL"):
            numero_chave = "TRACKNUMBER" if chave == "TRACKTOTAL" else "DISCNUMBER"
            atuais_numero = presentes.get(numero_chave, [""])
            tem_total = bool(atuais) or "/" in atuais_numero[0]
            if not tem_total:
                faltantes[chave] = valores
            continue
        if chave in CHAVES_ADVISORY and atuais and atuais != valores:
            # RATING em estrelas é avaliação: completar não troca.
            if chave != "RATING" or not avaliacoes_rating(atuais):
                faltantes[chave] = valores
            continue
        if chave in ("TITLE", "ALBUM") and atuais and atuais != valores:
            # Só o marcador difere (base igual): reconcilia; título
            # local editado de verdade continua preservado acima.
            if limpar_marcador(atuais[0]) == limpar_marcador(valores[0]):
                faltantes[chave] = valores
            continue
        if chave == "DATE" and atuais:
            atual, esperado = atuais[0], valores[0]
            if len(atual) == 4 and atual.isdecimal() and esperado.startswith(atual) and len(esperado) > 4:
                faltantes[chave] = valores
            continue
        if not atuais:
            faltantes[chave] = valores
    # Catálogo sem título/álbum: o sort nasce da fonte local.
    for campo_sort in ("TITLESORT", "ALBUMSORT"):
        if campo_sort not in esperadas:
            _sort_faltante(campo_sort)
    removidas = set(chaves_removidas(omitir))
    duplicadas = _representacoes_duplicadas(caminho)
    for campo in CAMPOS_MULTI:
        if campo in removidas:
            continue  # toggle ligado remove; não reformata p/ regravar
        atuais = presentes.get(campo, [])
        catalogo = catalogo_cru.get(campo, [])
        if not atuais and not catalogo:
            continue
        uniao = _uniao_multi(atuais, catalogo, multi=multi, genero=campo == "GENRE")
        # Duplicada física entra mesmo com valor já canônico: gravar
        # é o que apaga a representação velha (2ª passada limpa).
        if uniao and (uniao != atuais or campo in duplicadas):
            faltantes[campo] = uniao
    return faltantes


def completar_tags_faltantes(
    caminho: str,
    faixa: Faixa,
    *,
    multi: bool = False,
    qualidade_real: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    omitir: Collection[str] = (),
) -> list[str]:
    """Grava só as tags faltantes; devolve as chaves alteradas.

    Mesmo caminho de escrita do ``gravar`` (diff real, COMMENT
    mesclado, toggles ``no_*_tag`` removendo o que a config atual
    manda tirar), mas valor existente diferente nunca é trocado e
    segunda passada sem faltante não regrava nada.
    """
    faixa = _faixa_efetiva(caminho, faixa)
    faltantes = tags_faltantes(
        caminho,
        faixa,
        multi=multi,
        qualidade_real=qualidade_real,
        capa_origem=capa_origem,
        letra_origem=letra_origem,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
        omitir=omitir,
    )
    removidas = list(chaves_removidas(omitir))
    if faixa.explicita is False:
        for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING"):
            if chave not in removidas:
                removidas.append(chave)
    avaliacoes = avaliacoes_rating(_presentes_tags(caminho).get("RATING"))
    if avaliacoes and "RATING" in removidas:
        # Limpa/toggle tira o advisory, não a avaliação em estrelas.
        removidas = [chave for chave in removidas if chave != "RATING"]
        if _presentes_tags(caminho).get("RATING") != avaliacoes:
            faltantes["RATING"] = avaliacoes
    comentarios = ler_comentarios(caminho)
    if len(comentarios) > 1:
        base = faltantes["COMMENT"][0] if faltantes.get("COMMENT") else deduplicar_comentario(comentarios[0])
        sem_duplicata = comentarios_sem_duplicata(comentarios, base)
        if faltantes.get("COMMENT") or sem_duplicata != comentarios:
            faltantes["COMMENT"] = sem_duplicata if not caminho.lower().endswith(".mp3") else [base]
    if not faltantes and not removidas:
        return []
    extensao = os.path.splitext(caminho)[1].lower()
    if extensao == ".mp3":
        return _gravar_mp3(
            caminho,
            faixa,
            faltantes,
            None,
            comentario_atual=comentarios[0] if comentarios else "",
            removidas=removidas,
            omitir=omitir,
        )
    if extensao == ".flac":
        return _gravar_flac(caminho, faltantes, None, removidas=removidas)
    if extensao in (".opus", ".ogg"):
        return _gravar_opus(caminho, faltantes, None, removidas=removidas)
    if extensao in (".mp4", ".m4a"):
        return _gravar_mp4(caminho, faixa, faltantes, None, removidas=removidas, omitir=omitir)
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
    "TITLESORT": "sonm",
    "ALBUMSORT": "soal",
    "ARTISTSORT": "soar",
    "ALBUMARTISTSORT": "soaa",
    # Advisory nativo do iTunes: inteiro (1 explícito), não freeform.
    "ITUNESADVISORY": "rtng",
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
    # O mutagen infere tags=None; em runtime é MP4Tags ou None.
    tags_mp4: MP4Tags | None = audio.tags
    if tags_mp4 is None:
        audio.add_tags()
        tags_mp4 = audio.tags
    assert tags_mp4 is not None
    mudancas: list[str] = []

    def _apagar_livres(chave: str, *, manter: str | None = None) -> bool:
        """Freeform do campo em qualquer caixa sai (representação
        velha ao lado da canônica manteria o campo faltante p/ sempre)."""
        apagou = False
        for chave_atomo in list(tags_mp4.keys()):
            texto_chave = str(chave_atomo)
            if (
                texto_chave.startswith("----:")
                and texto_chave.rsplit(":", 1)[-1].upper() == chave.upper()
                and texto_chave != manter
            ):
                del tags_mp4[chave_atomo]
                apagou = True
        return apagou

    for chave in removidas or []:
        atomo = _ATOMOS_MP4.get(chave)
        if atomo and atomo in tags_mp4:
            del tags_mp4[atomo]
            mudancas.append(chave)
        if _apagar_livres(chave) and chave not in mudancas:
            mudancas.append(chave)
    # Número/total moram no mesmo par: omitir um preserva o outro.
    if "TRACKNUMBER" in (removidas or []) or "TRACKTOTAL" in (removidas or []):
        atual = list(tags_mp4.get("trkn", []))
        if atual:
            numero, total = atual[0]
            novo_par = (
                0 if "TRACKNUMBER" in (removidas or []) else numero,
                0 if "TRACKTOTAL" in (removidas or []) else total,
            )
            if novo_par == (0, 0):
                del tags_mp4["trkn"]
            elif [novo_par] != atual:
                tags_mp4["trkn"] = [novo_par]
            mudancas.extend(
                c for c in ("TRACKNUMBER", "TRACKTOTAL") if c in (removidas or []) and c not in mudancas
            )
    if "DISCNUMBER" in (removidas or []) or "DISCTOTAL" in (removidas or []):
        atual = list(tags_mp4.get("disk", []))
        if atual:
            numero, total = atual[0]
            novo_par = (
                0 if "DISCNUMBER" in (removidas or []) else numero,
                0 if "DISCTOTAL" in (removidas or []) else total,
            )
            if novo_par == (0, 0):
                del tags_mp4["disk"]
            elif [novo_par] != atual:
                tags_mp4["disk"] = [novo_par]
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
            if _apagar_livres(chave, manter=atomo_livre) and chave not in mudancas:
                mudancas.append(chave)
            if list(tags_mp4.get(atomo_livre, [])) != [v.encode("utf-8") for v in valores]:
                tags_mp4[atomo_livre] = [v.encode("utf-8") for v in valores]
                if chave not in mudancas:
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
            if list(tags_mp4.get(atomo_mb, [])) != [v.encode("utf-8") for v in valores_mb]:
                tags_mp4[atomo_mb] = [v.encode("utf-8") for v in valores_mb]
                mudancas.append(chave)
    for chave, atomo in _ATOMOS_MP4.items():
        valores = tags.get(chave)
        if valores:
            # Campo multi/ordenação/advisory perde a representação
            # livre velha; nota livre de COMMENT/TITLE fica.
            if (chave in CAMPOS_MULTI or chave in CAMPOS_ORDENACAO or chave in CHAVES_ADVISORY) and (
                _apagar_livres(chave)
            ):
                if chave not in mudancas:
                    mudancas.append(chave)
            if atomo == "rtng":
                # rtng é inteiro no átomo; "1" do advisory vira 1.
                try:
                    inteiros = [int(float(valores[0])) or 1]
                except (TypeError, ValueError):
                    inteiros = [1]
                if list(tags_mp4.get(atomo, [])) != inteiros:
                    tags_mp4[atomo] = inteiros
                    if chave not in mudancas:
                        mudancas.append(chave)
            elif list(tags_mp4.get(atomo, [])) != valores:
                tags_mp4[atomo] = valores
                if chave not in mudancas:
                    mudancas.append(chave)
    # Par número/total: componente ausente preserva o existente
    # (catálogo sem total de discos não apaga o total local).
    for atomo_par, numero, total_novo, chave_num, chave_tot, omit_num, omit_tot in (
        (
            "trkn",
            int(tags["TRACKNUMBER"][0]) if tags.get("TRACKNUMBER") else None,
            int(tags["TRACKTOTAL"][0]) if tags.get("TRACKTOTAL") else None,
            "TRACKNUMBER",
            "TRACKTOTAL",
            "no_track_number_tag",
            "no_track_total_tag",
        ),
        (
            "disk",
            int(tags["DISCNUMBER"][0]) if tags.get("DISCNUMBER") else None,
            int(tags["DISCTOTAL"][0]) if tags.get("DISCTOTAL") else None,
            "DISCNUMBER",
            "DISCTOTAL",
            "no_disc_number_tag",
            "no_disc_total_tag",
        ),
    ):
        if not numero and not total_novo:
            continue
        atual_par = list(tags_mp4.get(atomo_par, []))
        num_atual, tot_atual = atual_par[0] if atual_par else (0, 0)
        novo_par_lista = [
            (
                0 if omit_num in omitir else (numero or num_atual),
                0 if omit_tot in omitir else (total_novo or tot_atual),
            )
        ]
        if atual_par != novo_par_lista:
            tags_mp4[atomo_par] = novo_par_lista
            mudancas.append(chave_num if numero else chave_tot)
    if capa:
        formato = MP4Cover.FORMAT_PNG if _mime_capa(capa) == "image/png" else MP4Cover.FORMAT_JPEG
        tags_mp4["covr"] = [MP4Cover(capa, imageformat=formato)]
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
        TSO2,
        TSOA,
        TSOP,
        TSOT,
        TXXX,
        UFID,
        USLT,
    )
    from mutagen.mp3 import MP3

    audio = MP3(caminho)
    # O mutagen infere tags=None; em runtime é ID3 ou None.
    id3: ID3 | None = audio.tags
    if id3 is None:
        audio.add_tags()
        id3 = audio.tags
    assert id3 is not None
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
        "TITLESORT": TSOT,
        "ALBUMSORT": TSOA,
        "ARTISTSORT": TSOP,
        "ALBUMARTISTSORT": TSO2,
    }
    mudancas: list[str] = []
    quadros = {chave: classe.__name__ for chave, classe in simples.items()}
    # LYRICIST/CONDUCTOR de outro programa moram em TEXT/TPE3; o
    # deezer grava em TXXX. Remover/gravar mexe nas duas
    # representações, senão a velha mantém o campo faltante p/ sempre.
    quadros.update({"LYRICIST": "TEXT", "CONDUCTOR": "TPE3"})

    def _apagar_txxx(chave: str, *, manter_desc: str | None = None) -> bool:
        apagou = False
        for quadro in list(id3.getall("TXXX")):
            desc = str(getattr(quadro, "desc", ""))
            if desc.upper() == chave.upper() and desc != manter_desc:
                del id3[quadro.HashKey]
                apagou = True
        return apagou

    for chave in removidas or []:
        if chave in quadros and id3.getall(quadros[chave]):
            id3.delall(quadros[chave])
            mudancas.append(chave)
        if chave in ("TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL"):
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
        if _apagar_txxx(chave) and chave not in mudancas:
            mudancas.append(chave)
    for chave, classe in simples.items():
        valores = tags.get(chave)
        if valores:
            if (chave in CAMPOS_MULTI or chave in CAMPOS_ORDENACAO) and _apagar_txxx(chave):
                if chave not in mudancas:
                    mudancas.append(chave)
            novo_quadro = classe(encoding=3, text=valores)
            if str(id3.get(classe.__name__, "")) != str(novo_quadro):
                id3.delall(classe.__name__)
                id3.add(novo_quadro)
                if chave not in mudancas:
                    mudancas.append(chave)
    # Par número/total: componente ausente preserva o existente.
    for quadro_par, classe_par, numero_par, total_novo, chave_num, chave_tot, omit_num, omit_tot in (
        (
            "TRCK",
            TRCK,
            int(tags["TRACKNUMBER"][0]) if tags.get("TRACKNUMBER") else None,
            int(tags["TRACKTOTAL"][0]) if tags.get("TRACKTOTAL") else None,
            "TRACKNUMBER",
            "TRACKTOTAL",
            "no_track_number_tag",
            "no_track_total_tag",
        ),
        (
            "TPOS",
            TPOS,
            int(tags["DISCNUMBER"][0]) if tags.get("DISCNUMBER") else None,
            int(tags["DISCTOTAL"][0]) if tags.get("DISCTOTAL") else None,
            "DISCNUMBER",
            "DISCTOTAL",
            "no_disc_number_tag",
            "no_disc_total_tag",
        ),
    ):
        if not numero_par and not total_novo:
            continue
        atual_texto = str(id3.get(quadro_par, ""))
        num_atual, _, tot_atual = atual_texto.partition("/")
        num_final = "" if omit_num in omitir else str(numero_par or num_atual or "")
        tot_final = "" if omit_tot in omitir else str(total_novo or tot_atual or "")
        texto = f"{num_final}/{tot_final}" if tot_final else num_final
        if texto and atual_texto != texto:
            id3.delall(quadro_par)
            id3.add(classe_par(encoding=3, text=texto))
            mudancas.append(chave_num if numero_par else chave_tot)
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
            if _apagar_txxx(chave, manter_desc=chave) and chave not in mudancas:
                mudancas.append(chave)
            quadro_padrao = quadros.get(chave)
            if quadro_padrao and id3.getall(quadro_padrao):
                # Valor já migrou p/ o TXXX (união do completar) ou é
                # substituição do retag: quadro padrão velho sai.
                id3.delall(quadro_padrao)
                if chave not in mudancas:
                    mudancas.append(chave)
            atuais = [str(v) for q in id3.getall(f"TXXX:{chave}") for v in q.text]
            if atuais != tags[chave]:
                id3.delall(f"TXXX:{chave}")
                id3.add(TXXX(encoding=3, desc=chave, text=tags[chave]))
                if chave not in mudancas:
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
            # Quadro adicional duplicado do gerenciado sai; nota
            # distinta (descrição/texto próprios) fica intacta.
            extras_duplicados: list[str] = []
            for quadro in list(id3.getall("COMM")):
                if quadro is alvo or not quadro.text:
                    continue
                texto_quadro = str(quadro.text[0])
                if texto_quadro in (comentario_atual, tags["COMMENT"][0]) or (
                    deduplicar_comentario(texto_quadro) == tags["COMMENT"][0]
                ):
                    # Nota distinta nos demais textos do quadro
                    # duplicado não some junto (devin PR #23).
                    extras_duplicados.extend(
                        str(v)
                        for v in quadro.text[1:]
                        if str(v) not in (comentario_atual, tags["COMMENT"][0])
                    )
                    del id3[quadro.HashKey]
                    if "COMMENT" not in mudancas:
                        mudancas.append("COMMENT")
            # Só o primeiro valor é gerenciado; notas adicionais
            # do mesmo quadro ficam intactas (sem repetir o gerenciado).
            extras = list(
                dict.fromkeys(
                    [str(v) for v in alvo.text[1:] if str(v) not in (comentario_atual, tags["COMMENT"][0])]
                    + extras_duplicados
                )
            )
            if (
                not alvo.text
                or str(alvo.text[0]) != tags["COMMENT"][0]
                or extras != [str(v) for v in alvo.text[1:]]
            ):
                alvo.text = [tags["COMMENT"][0], *extras]
                if "COMMENT" not in mudancas:
                    mudancas.append("COMMENT")
        else:
            id3.add(COMM(encoding=3, lang="por", desc="", text=tags["COMMENT"]))
            mudancas.append("COMMENT")
    if tags.get("LYRICS"):
        # Só o USLT principal (desc vazia/fonte): USLT de
        # tradução (desc LYRICS-<LANG>) e plano ficam.
        quadros_principais = [
            q
            for q in id3.getall("USLT")
            if str(getattr(q, "desc", "") or "").upper() != "UNSYNCEDLYRICS"
            and not str(getattr(q, "desc", "") or "").upper().startswith("LYRICS-")
        ]
        atuais_uslt = [str(q.text) for q in quadros_principais]
        lang = lang_uslt(tags["LYRICS"][0])
        langs_atuais = [str(getattr(q, "lang", "")) for q in quadros_principais]
        if atuais_uslt != [tags["LYRICS"][0]] or langs_atuais != [lang]:
            for quadro in quadros_principais:
                del id3[quadro.HashKey]
            id3.add(USLT(encoding=3, lang=lang, desc="", text=tags["LYRICS"][0]))
            mudancas.append("LYRICS")
    if capa:
        id3.delall("APIC")
        id3.add(APIC(encoding=3, mime=_mime_capa(capa), type=3, desc="", data=capa))
        mudancas.append("COVER")
    if mudancas and not dry_run:
        audio.save()
    return mudancas
