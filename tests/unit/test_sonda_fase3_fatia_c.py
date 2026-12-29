"""Sonda fase 3, fatia C: multi_tags convertendo o existente.

Regra do Eduardo: ligado = uma tag por valor; desligado = todos
separados por vírgula numa tag, nunca só o principal; completar
faltantes em união, idempotente, vazio nunca apaga, extra existente
preservado e Tyler, The Creator intacto. Vale p/ download/existente
(``tags_faltantes``/``completar_tags_faltantes``) em todos os campos
multi (não só GENRE) e p/ o retroativo local offline (créditos em
Vorbis/TXXX/freeform, split só por ``;`` sem catálogo).
"""

from __future__ import annotations

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _normalizar_arquivo, _tags, retag_agrupado
from deezer_dl.tags import escrita
from tests.unit.test_devin_pr3 import _m4a_minimo
from tests.unit.test_modos import MP3

FORMATOS = ("flac", "mp3", "m4a")

CREDITOS = {
    "LYRICIST": ["LyrA", "LyrB"],
    "PRODUCER": ["ProdA", "ProdB"],
    "MIXER": ["MixA", "MixB"],
    "ENGINEER": ["EngA", "EngB"],
    "ARRANGER": ["ArrA", "ArrB"],
    "CONDUCTOR": ["CondA", "CondB"],
}


def _flac() -> bytes:
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (44100 << 44) | (1 << 41) | (15 << 36) | 44100
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def _arquivo(tmp_path, formato: str, iniciais: dict[str, list[str]]) -> str:
    caminho = tmp_path / f"faixa.{formato}"
    if formato == "flac":
        caminho.write_bytes(_flac())
    elif formato == "mp3":
        caminho.write_bytes(MP3)
    else:
        _m4a_minimo(caminho)
    escrita.gravar_valores(str(caminho), iniciais)
    return str(caminho)


def _faixa(**kw) -> Faixa:
    kw.setdefault("artista", "Main")
    kw.setdefault("artistas", ["Main", "Feat"])
    kw.setdefault("artista_album", "AlbumMain")
    kw.setdefault("artistas_album", ["AlbumMain", "AlbumFeat"])
    kw.setdefault("generos", ["Rock", "Pop"])
    kw.setdefault("compositores", ["CompA", "CompB"])
    kw.setdefault("creditos", {papel: list(nomes) for papel, nomes in CREDITOS.items()})
    return Faixa(id="1", titulo="Song", **kw)


def _esperado(valores: list[str], multi: bool) -> list[str]:
    return valores if multi else [", ".join(valores)]


@pytest.mark.parametrize("formato", FORMATOS)
@pytest.mark.parametrize("multi", (True, False))
@pytest.mark.parametrize(
    "artista_inicial",
    (["Main"], ["Main, Feat"], ["Main", "Feat"], ["Main; Feat"]),
)
def test_existente_converte_e_completa_todos_multi(tmp_path, formato, multi, artista_inicial):
    caminho = _arquivo(
        tmp_path,
        formato,
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": artista_inicial,
            "ALBUMARTIST": ["AlbumMain"],  # só principal: completa
            # Conjunto igual, formato errado p/ o multi pedido.
            "GENRE": ["Rock", "Pop"] if not multi else ["Rock, Pop"],
            "COMPOSER": ["CompA"],
            "LYRICIST": ["LyrA", "LyrB"],
            "PRODUCER": ["ProdA, ProdB"],
            "MIXER": ["MixA; MixB"],
            "ENGINEER": ["EngA"],
            "ARRANGER": ["ArrA, ArrB"],
            "CONDUCTOR": ["CondA", "CondB"],
        },
    )
    faixa = _faixa()
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    tags = _tags(caminho)
    assert tags["artist"] == _esperado(["Main", "Feat"], multi)
    assert tags["albumartist"] == _esperado(["AlbumMain", "AlbumFeat"], multi)
    assert tags["genre"] == _esperado(["Rock", "Pop"], multi)
    assert tags["composer"] == _esperado(["CompA", "CompB"], multi)
    for papel, nomes in CREDITOS.items():
        assert tags[papel.lower()] == _esperado(nomes, multi), papel
    # Segunda passada: sem diff, nada regrava.
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}
    assert escrita.completar_tags_faltantes(caminho, faixa, multi=multi) == []


@pytest.mark.parametrize("formato", FORMATOS)
@pytest.mark.parametrize("multi", (True, False))
def test_tyler_intacto_e_extra_preservado(tmp_path, formato, multi):
    caminho = _arquivo(
        tmp_path,
        formato,
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Tyler, The Creator", "Extra"],
        },
    )
    faixa = _faixa(artista="Tyler, The Creator", artistas=["Tyler, The Creator", "Feat"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    assert _tags(caminho)["artist"] == _esperado(["Tyler, The Creator", "Extra", "Feat"], multi)
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}


@pytest.mark.parametrize("formato", FORMATOS)
def test_tyler_juntado_com_feat_separa_sem_partir(tmp_path, formato):
    caminho = _arquivo(
        tmp_path,
        formato,
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "ARTIST": ["Tyler, The Creator, Feat"]},
    )
    faixa = _faixa(artista="Tyler, The Creator", artistas=["Tyler, The Creator", "Feat"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert _tags(caminho)["artist"] == ["Tyler, The Creator", "Feat"]


@pytest.mark.parametrize("formato", FORMATOS)
@pytest.mark.parametrize("multi", (True, False))
def test_catalogo_vazio_nao_apaga_e_sem_catalogo_so_reformata(tmp_path, formato, multi):
    caminho = _arquivo(
        tmp_path,
        formato,
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Main", "Feat"],
            "PRODUCER": ["Prod Extra; Outro"],
            "MIXER": ["Mix, Com Virgula"],
        },
    )
    vazia = Faixa(id="1", titulo="Song")
    escrita.completar_tags_faltantes(caminho, vazia, multi=multi)
    tags = _tags(caminho)
    assert tags["artist"] == _esperado(["Main", "Feat"], multi)
    assert tags["producer"] == _esperado(["Prod Extra", "Outro"], multi)
    # Sem catálogo, vírgula é ambígua: nome fica intacto num valor só.
    assert tags["mixer"] == ["Mix, Com Virgula"]
    assert escrita.tags_faltantes(caminho, vazia, multi=multi) == {}


@pytest.mark.parametrize("formato", FORMATOS)
def test_extra_sem_catalogo_preservado_com_catalogo_nos_outros(tmp_path, formato):
    caminho = _arquivo(
        tmp_path,
        formato,
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Main"],
            "PRODUCER": ["Prod Extra"],
        },
    )
    faixa = _faixa(creditos={})
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    tags = _tags(caminho)
    assert tags["artist"] == ["Main", "Feat"]
    assert tags["producer"] == ["Prod Extra"]


@pytest.mark.parametrize("formato", FORMATOS)
def test_dry_run_diff_sem_gravar(tmp_path, formato):
    caminho = _arquivo(
        tmp_path,
        formato,
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "ARTIST": ["Main"]},
    )
    antes = open(caminho, "rb").read()
    faltantes = escrita.tags_faltantes(caminho, _faixa(), multi=True)
    assert faltantes["ARTIST"] == ["Main", "Feat"]
    assert faltantes["PRODUCER"] == ["ProdA", "ProdB"]
    assert open(caminho, "rb").read() == antes
    diffs: list[str] = []
    assert _normalizar_arquivo(caminho, dry_run=True, multi=False, diffs=diffs) in (True, False)
    assert open(caminho, "rb").read() == antes


def test_toggle_creditos_remove_sem_reformatar(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["ProdA; ProdB"]},
    )
    faixa = _faixa()
    faltantes = escrita.tags_faltantes(caminho, faixa, multi=True, omitir=("no_credits_tag",))
    assert "PRODUCER" not in faltantes
    escrita.completar_tags_faltantes(caminho, faixa, multi=True, omitir=("no_credits_tag",))
    assert "producer" not in _tags(caminho)


def test_mp3_text_e_tpe3_existentes_completam_sem_duplicar(tmp_path):
    caminho = _arquivo(tmp_path, "mp3", {"TITLE": ["Song"], "DEEZER_ID": ["1"]})
    from mutagen.id3 import TEXT, TPE3
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TEXT(encoding=3, text=["LyrA"]))
    audio.tags.add(TPE3(encoding=3, text=["CondA, CondB"]))
    audio.save()
    faixa = _faixa()
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    tags = _tags(caminho)
    assert tags["lyricist"] == ["LyrA", "LyrB"]
    assert tags["conductor"] == ["CondA", "CondB"]
    audio = MutagenMP3(caminho)
    assert not audio.tags.getall("TEXT") and not audio.tags.getall("TPE3")
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_m4a_freeform_minusculo_completa_sem_duplicar(tmp_path):
    caminho = _arquivo(tmp_path, "m4a", {"TITLE": ["Song"], "DEEZER_ID": ["1"]})
    from mutagen.mp4 import MP4

    audio = MP4(caminho)
    audio.tags["----:com.apple.iTunes:producer"] = [b"ProdA"]
    audio.save()
    faixa = _faixa()
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert _tags(caminho)["producer"] == ["ProdA", "ProdB"]
    assert "----:com.apple.iTunes:producer" not in MP4(caminho).tags
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


# --- Retroativo local offline (sem catálogo) --------------------------


@pytest.mark.parametrize("formato", FORMATOS)
@pytest.mark.parametrize("multi", (True, False))
def test_retroativo_local_creditos_offline(tmp_path, formato, multi):
    caminho = _arquivo(
        tmp_path,
        formato,
        {
            "TITLE": ["Song"],
            "ARTIST": ["Tyler, The Creator"],
            "ALBUMARTIST": ["AlbumMain; AlbumFeat"],
            "GENRE": ["Rock"],
            "COMPOSER": ["CompA; CompB"],
            "LYRICIST": ["LyrA", "LyrB"],
            "PRODUCER": ["ProdA; ProdB"],
            "MIXER": ["MixA", "MixB"],
            "ENGINEER": ["EngA; EngB"],
            "ARRANGER": ["ArrA", "ArrB"],
            "CONDUCTOR": ["CondA; CondB"],
        },
    )
    diffs: list[str] = []
    assert _normalizar_arquivo(caminho, multi=multi, diffs=diffs)
    tags = _tags(caminho)
    assert tags["artist"] == ["Tyler, The Creator"]  # vírgula ambígua intacta
    assert tags["albumartist"] == _esperado(["AlbumMain", "AlbumFeat"], multi)
    assert tags["composer"] == _esperado(["CompA", "CompB"], multi)
    for papel, nomes in CREDITOS.items():
        assert tags[papel.lower()] == _esperado(nomes, multi), papel
    assert any(d.startswith("PRODUCER:") for d in diffs)
    assert any(d.startswith("CONDUCTOR:") for d in diffs)
    # Segunda passada: sem diff.
    diffs2: list[str] = []
    assert not _normalizar_arquivo(caminho, multi=multi, diffs=diffs2)
    assert diffs2 == []


@pytest.mark.parametrize("multi", (True, False))
def test_retroativo_mp3_text_tpe3_e_txxx(tmp_path, multi):
    caminho = _arquivo(
        tmp_path,
        "mp3",
        {"TITLE": ["Song"], "PRODUCER": ["ProdA; ProdB"]},
    )
    from mutagen.id3 import TEXT, TPE3
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TEXT(encoding=3, text=["LyrA; LyrB"]))
    audio.tags.add(TPE3(encoding=3, text=["CondA", "CondB"]))
    audio.save()
    diffs: list[str] = []
    assert _normalizar_arquivo(caminho, multi=multi, diffs=diffs)
    tags = _tags(caminho)
    assert tags["lyricist"] == _esperado(["LyrA", "LyrB"], multi)
    assert tags["conductor"] == _esperado(["CondA", "CondB"], multi)
    assert tags["producer"] == _esperado(["ProdA", "ProdB"], multi)
    assert not _normalizar_arquivo(caminho, multi=multi)


def test_retag_agrupado_offline_converte_creditos(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "ARTIST": ["Main"],
            "ALBUM": ["Album"],
            "GENRE": ["Rock"],
            "PRODUCER": ["ProdA; ProdB"],
            "COMPOSER": ["CompA", "CompB"],
        },
    )
    alterados, erros, _grupos = retag_agrupado(str(tmp_path), multi=True)
    assert alterados == 1 and not erros
    tags = _tags(caminho)
    assert tags["producer"] == ["ProdA", "ProdB"]
    assert tags["composer"] == ["CompA", "CompB"]
    alterados2, _erros2, _g2 = retag_agrupado(str(tmp_path), multi=True)
    assert alterados2 == 0


# --- Apontamentos do devin no PR --------------------------------------


def test_genero_extra_adjacente_separa_tudo(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "GENRE": ["Funk, Soul, Rock"]},
    )
    faixa = _faixa()
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert _tags(caminho)["genre"] == ["Funk", "Soul", "Rock", "Pop"]
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_nome_local_com_fragmento_do_catalogo_nao_parte(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["Smith, John"]},
    )
    faixa = _faixa(creditos={"PRODUCER": ["Smith"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert _tags(caminho)["producer"] == ["Smith, John", "Smith"]
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_m4a_nota_livre_de_comment_preservada(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "m4a",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "COMMENT": ["Gerenciado"]},
    )
    from mutagen.mp4 import MP4

    audio = MP4(caminho)
    audio.tags["----:com.apple.iTunes:COMMENT"] = ["Edição da coleção pessoal".encode()]
    audio.save()
    escrita.atualizar_slot_comentario(caminho, "capa_embutida", "Apple HQ")
    tags = MP4(caminho).tags
    assert tags["----:com.apple.iTunes:COMMENT"] == ["Edição da coleção pessoal".encode()]
    assert "Apple HQ" in tags["\xa9cmt"][0]


def test_mp3_representacao_duplicada_igual_limpa(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "mp3",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "LYRICIST": ["LyrA"]},
    )
    from mutagen.id3 import TEXT
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TEXT(encoding=3, text=["LyrA"]))
    audio.save()
    faixa = _faixa(creditos={"LYRICIST": ["LyrA"]})
    assert escrita.tags_faltantes(caminho, faixa, multi=True)["LYRICIST"] == ["LyrA"]
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert not MutagenMP3(caminho).tags.getall("TEXT")
    assert _tags(caminho)["lyricist"] == ["LyrA"]
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_m4a_representacao_duplicada_igual_limpa(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "m4a",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["ProdA"]},
    )
    from mutagen.mp4 import MP4

    audio = MP4(caminho)
    audio.tags["----:com.apple.iTunes:producer"] = [b"ProdA"]
    audio.save()
    faixa = _faixa(creditos={"PRODUCER": ["ProdA"]})
    assert escrita.tags_faltantes(caminho, faixa, multi=True)["PRODUCER"] == ["ProdA"]
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert "----:com.apple.iTunes:producer" not in MP4(caminho).tags
    assert _tags(caminho)["producer"] == ["ProdA"]
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_desligado_com_extra_idempotente_e_ligado_converte(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "ARTIST": ["Tyler, The Creator, Extra, Feat"]},
    )
    faixa = _faixa(artista="Tyler, The Creator", artistas=["Tyler, The Creator", "Feat"])
    assert "ARTIST" not in escrita.tags_faltantes(caminho, faixa, multi=False)
    escrita.completar_tags_faltantes(caminho, faixa, multi=True)
    assert _tags(caminho)["artist"] == ["Tyler, The Creator", "Extra", "Feat"]
    assert escrita.tags_faltantes(caminho, faixa, multi=True) == {}


def test_desligado_nomes_locais_com_fragmento_repetido_nao_perde(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Silva, Ana", "Souza, Ana"],
        },
    )
    faixa = _faixa(creditos={})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Souza, Ana"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


@pytest.mark.parametrize("multi", (True, False))
def test_tyler_partido_entre_tag_e_lista_nao_duplica(tmp_path, multi):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Tyler", "The Creator, Feat"],
        },
    )
    faixa = _faixa(artista="Tyler, The Creator", artistas=["Tyler, The Creator", "Feat"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    assert _tags(caminho)["artist"] == _esperado(["Tyler, The Creator", "Feat"], multi)
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}


def test_desligado_duplicata_completa_so_caixa_deduplica(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Ana Silva", "ANA SILVA"],
        },
    )
    faixa = _faixa(creditos={})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Ana Silva"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


@pytest.mark.parametrize("multi", (True, False))
def test_kowalski_tyler_creditos_locais_preservados(tmp_path, multi):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Kowalski, Tyler", "The Creator"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Tyler, The Creator"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    esperado = (
        ["Kowalski, Tyler", "The Creator", "Tyler, The Creator"]
        if multi
        else ["Kowalski, Tyler, The Creator"]
    )
    assert _tags(caminho)["producer"] == esperado
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}


@pytest.mark.parametrize("multi", (True, False))
def test_tyler_partido_antes_de_credito_local_remonta(tmp_path, multi):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Tyler", "The Creator, Clara Costa"],
        },
    )
    faixa = _faixa(artista="Tyler, The Creator", artistas=["Tyler, The Creator"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    assert _tags(caminho)["artist"] == _esperado(["Tyler, The Creator", "Clara Costa"], multi)
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}


@pytest.mark.parametrize("multi", (True, False))
def test_fronteira_nao_consome_direita_inteira_do_catalogo(tmp_path, multi):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Silva", "Ana, Maria"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Ana, Maria"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=multi)
    esperado = ["Silva", "Ana, Maria", "Silva, Ana"] if multi else ["Silva, Ana, Maria"]
    assert _tags(caminho)["producer"] == esperado
    assert escrita.tags_faltantes(caminho, faixa, multi=multi) == {}


def test_desligado_credito_contido_em_outro_acrescenta(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["Silva, Ana"]},
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Ana"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Ana"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_segunda_passada_nao_perde_credito_local(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Silva, Ana", "Silva"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Ana"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Silva, Ana"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Silva, Ana"]


def test_desligado_acrescentado_nao_comprova_proximo(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["Silva, Ana"]},
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Silva", "Ana, Silva"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Silva, Ana, Silva"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_eszett_nao_desloca_fronteira(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Weiß, J", "Cole, Maria"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["J, Cole"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Weiß, J, Cole, Maria"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_composto_duplicado_so_caixa_recebe_contido(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Silva, Ana, SILVA, ANA"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Ana"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, Ana"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_duplicata_so_caixa_na_mesma_tag_sai(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "ARTIST": ["Main, Guest, main"]},
    )
    faixa = _faixa(artistas=["Main", "Guest"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["artist"] == ["Main, Guest"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_fragmento_local_caixa_diferente_preservado(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Lima, Costa, LIMA, Ana"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Lima", "Costa"]})
    assert "PRODUCER" not in escrita.tags_faltantes(caminho, faixa, multi=False)
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Lima, Costa, LIMA, Ana"]


def test_desligado_local_caixa_diferente_segunda_passada(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {"TITLE": ["Song"], "DEEZER_ID": ["1"], "PRODUCER": ["Silva, Ana", "SILVA"]},
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "Ana"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, SILVA, Ana"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, SILVA, Ana"]


def test_desligado_tyler_duplicata_parcial_caixa_sai(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "ARTIST": ["Tyler, The Creator, TYLER, The Creator"],
        },
    )
    faixa = _faixa(artistas=["Tyler, The Creator"])
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["artist"] == ["Tyler, The Creator"]
    assert escrita.tags_faltantes(caminho, faixa, multi=False) == {}


def test_desligado_sufixo_caixa_catalogo_nao_perde_local(tmp_path):
    caminho = _arquivo(
        tmp_path,
        "flac",
        {
            "TITLE": ["Song"],
            "DEEZER_ID": ["1"],
            "PRODUCER": ["Silva, Ana", "SILVA", "Ana"],
        },
    )
    faixa = _faixa(creditos={"PRODUCER": ["Silva, Ana", "ANA"]})
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, SILVA, Ana"]
    escrita.completar_tags_faltantes(caminho, faixa, multi=False)
    assert _tags(caminho)["producer"] == ["Silva, Ana, SILVA, Ana"]
