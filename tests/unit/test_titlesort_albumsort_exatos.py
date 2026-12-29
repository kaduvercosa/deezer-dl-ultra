"""TITLESORT/ALBUMSORT exatos: cópia de TITLE/ALBUM, sem código.

Regressão do relato: player trata "Die" como artigo alemão e ordena
"Die On This Hill" na letra O quando o código de ordenação sai
errado/ausente. Download, existente completado e ``tags``
retroativo (local e catálogo) gravam o título/álbum exatos em
todos os formatos, sobrescrevendo código antigo, idempotente.
"""

from __future__ import annotations

import argparse
import importlib

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _tags, retag_agrupado
from deezer_dl.configuracao.settings import Settings
from deezer_dl.tags import escrita
from tests.unit.test_devin_pr3 import _m4a_minimo, _opus_minimo
from tests.unit.test_paridade_fatia2 import _ogg_minimo

TITULO = "Die On This Hill"
ALBUM = "The Hill Album"
MP3_BYTES = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _faixa(**kw) -> Faixa:
    base = {
        "id": "1",
        "titulo": TITULO,
        "artista": "Artista",
        "artista_album": "Artista",
        "album": ALBUM,
        "album_id": "9",
        "numero": 1,
        "total_faixas": 1,
    }
    base.update(kw)
    return Faixa(**base)


def _flac(caminho):
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (44100 << 44) | (1 << 41) | ((16 - 1) << 36) | 44100
    streaminfo[10:18] = valor.to_bytes(8, "big")
    caminho.write_bytes(b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo))
    return caminho


def _mp3(caminho):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3_BYTES)
    return caminho


def test_montar_tags_sort_exato_e_toggles():
    tags = escrita.montar_tags(_faixa())
    assert tags["TITLE"] == [TITULO] and tags["TITLESORT"] == [TITULO]
    assert tags["ALBUM"] == [ALBUM] and tags["ALBUMSORT"] == [ALBUM]
    # ARTISTSORT/ALBUMARTISTSORT como hoje: catálogo não os gera.
    assert "ARTISTSORT" not in tags and "ALBUMARTISTSORT" not in tags
    sem_titulo = escrita.montar_tags(_faixa(), omitir=("no_track_title_tag", "no_album_title_tag"))
    assert "TITLE" not in sem_titulo and "TITLESORT" not in sem_titulo
    assert "ALBUM" not in sem_titulo and "ALBUMSORT" not in sem_titulo
    vazio = escrita.montar_tags(_faixa(titulo="", album=""))
    assert "TITLESORT" not in vazio and "ALBUMSORT" not in vazio


def test_gravar_mp3_sobrescreve_tsot_tsoa_e_txxx_velho(tmp_path):
    from mutagen.id3 import TALB, TIT2, TSOA, TSOT, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.add(TSOA(encoding=3, text="Hill Album, The"))
    audio.tags.add(TXXX(encoding=3, desc="titlesort", text="On This Hill (velho)"))
    audio.save()

    mudancas = escrita.gravar(str(caminho), _faixa(), qualidade_real="MP3 320 kbps")
    assert "TITLESORT" in mudancas and "ALBUMSORT" in mudancas
    tags = MP3(str(caminho)).tags
    assert [str(v) for v in tags["TSOT"].text] == [TITULO]
    assert [str(v) for v in tags["TSOA"].text] == [ALBUM]
    assert not [q for q in tags.getall("TXXX") if str(q.desc).upper() == "TITLESORT"]
    assert escrita.gravar(str(caminho), _faixa(), qualidade_real="MP3 320 kbps") == []


def test_gravar_flac_opus_ogg_sort_exato(tmp_path):
    from mutagen.flac import FLAC
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    casos = []
    flac = _flac(tmp_path / "a.flac")
    audio_flac = FLAC(str(flac))
    audio_flac["TITLESORT"] = ["On This Hill"]
    audio_flac["ALBUMSORT"] = ["Hill Album, The"]
    audio_flac.save()
    casos.append((flac, FLAC))

    opus = _opus_minimo(tmp_path / "b.opus")
    audio_opus = OggOpus(str(opus))
    audio_opus["TITLESORT"] = ["On This Hill"]
    audio_opus["ALBUMSORT"] = ["Hill Album, The"]
    audio_opus.save()
    casos.append((opus, OggOpus))

    ogg = _ogg_minimo(tmp_path / "c.ogg")
    audio_ogg = OggVorbis(str(ogg))
    audio_ogg["TITLESORT"] = ["On This Hill"]
    audio_ogg["ALBUMSORT"] = ["Hill Album, The"]
    audio_ogg.save()
    casos.append((ogg, OggVorbis))

    for caminho, classe in casos:
        escrita.gravar(str(caminho), _faixa())
        relido = classe(str(caminho))
        assert list(relido["titlesort"]) == [TITULO], caminho
        assert list(relido["albumsort"]) == [ALBUM], caminho
        assert escrita.gravar(str(caminho), _faixa()) == [], caminho


def test_gravar_m4a_sonm_soal_e_freeform_velho_sai(tmp_path):
    from mutagen.mp4 import MP4

    caminho = _m4a_minimo(tmp_path / "a.m4a")
    audio = MP4(str(caminho))
    audio.add_tags()
    audio.tags["sonm"] = ["On This Hill"]
    audio.tags["soal"] = ["Hill Album, The"]
    audio.tags["----:com.apple.iTunes:TITLESORT"] = [b"On This Hill (velho)"]
    audio.save()

    escrita.gravar(str(caminho), _faixa())
    tags = MP4(str(caminho)).tags
    assert tags["sonm"] == [TITULO] and tags["soal"] == [ALBUM]
    assert "----:com.apple.iTunes:TITLESORT" not in tags
    assert escrita.gravar(str(caminho), _faixa()) == []


def test_completar_existente_corrige_sort_errado_e_idempotente(tmp_path):
    from mutagen.id3 import TSOT
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa())
    audio = MP3(str(caminho))
    audio.tags.delall("TSOT")
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.delall("TSOA")
    audio.save()

    faltantes = escrita.tags_faltantes(str(caminho), _faixa())
    assert faltantes["TITLESORT"] == [TITULO] and faltantes["ALBUMSORT"] == [ALBUM]
    alteradas = escrita.completar_tags_faltantes(str(caminho), _faixa())
    assert "TITLESORT" in alteradas and "ALBUMSORT" in alteradas
    assert _tags(str(caminho))["titlesort"] == [TITULO]
    assert _tags(str(caminho))["albumsort"] == [ALBUM]
    assert escrita.completar_tags_faltantes(str(caminho), _faixa()) == []
    assert "TITLESORT" not in escrita.tags_faltantes(str(caminho), _faixa())


def test_vazio_nunca_apaga_sort_existente(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa())
    escrita.gravar(str(caminho), _faixa(titulo="", album=""))
    tags = _tags(str(caminho))
    assert tags["title"] == [TITULO] and tags["titlesort"] == [TITULO]
    assert tags["album"] == [ALBUM] and tags["albumsort"] == [ALBUM]


def test_toggle_titulo_remove_sort_canonico_e_velho(tmp_path):
    from mutagen.mp4 import MP4

    caminho = _m4a_minimo(tmp_path / "a.m4a")
    escrita.gravar(str(caminho), _faixa())
    audio = MP4(str(caminho))
    audio.tags["----:com.apple.iTunes:ALBUMSORT"] = [b"Hill Album, The"]
    audio.save()
    escrita.gravar(
        str(caminho),
        _faixa(),
        omitir=("no_track_title_tag", "no_album_title_tag"),
    )
    tags = MP4(str(caminho)).tags
    for atomo in ("\xa9nam", "sonm", "\xa9alb", "soal", "----:com.apple.iTunes:ALBUMSORT"):
        assert atomo not in tags, atomo


def test_artistsort_existente_preservado_e_toggle_remove(tmp_path):
    from mutagen.id3 import TSOP, TXXX
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    audio = MP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TSOP(encoding=3, text="Creator, Tyler"))
    audio.tags.add(TXXX(encoding=3, desc="ARTISTSORT", text="Creator, Tyler (velho)"))
    audio.save()
    escrita.gravar(str(caminho), _faixa())
    tags = MP3(str(caminho)).tags
    assert [str(v) for v in tags["TSOP"].text] == ["Creator, Tyler"]
    escrita.gravar(str(caminho), _faixa(), omitir=("no_track_artist_tag",))
    tags = MP3(str(caminho)).tags
    assert "TSOP" not in tags
    assert not [q for q in tags.getall("TXXX") if str(q.desc).upper() == "ARTISTSORT"]


def test_retag_local_offline_corrige_sort_e_segunda_sem_diff(tmp_path):
    from mutagen.flac import FLAC
    from mutagen.id3 import TALB, TIT2, TSOA, TSOT
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4

    raiz = tmp_path / "musica"
    raiz.mkdir()
    mp3 = _mp3(raiz / "a.mp3")
    audio = MP3(str(mp3))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.add(TSOA(encoding=3, text="Hill Album, The"))
    audio.save()

    flac = _flac(raiz / "b.flac")
    audio_flac = FLAC(str(flac))
    audio_flac["TITLE"] = [TITULO]
    audio_flac["ALBUM"] = [ALBUM]
    audio_flac["ARTIST"] = ["Artista"]
    audio_flac["ALBUMARTIST"] = ["Artista"]
    audio_flac["TITLESORT"] = ["On This Hill"]
    audio_flac.save()

    m4a = _m4a_minimo(raiz / "c.m4a")
    audio_m4a = MP4(str(m4a))
    audio_m4a.add_tags()
    audio_m4a.tags["\xa9nam"] = [TITULO]
    audio_m4a.tags["\xa9alb"] = [ALBUM]
    audio_m4a.tags["\xa9ART"] = ["Artista"]
    audio_m4a.tags["aART"] = ["Artista"]
    audio_m4a.tags["sonm"] = ["On This Hill"]
    audio_m4a.tags["----:com.apple.iTunes:ALBUMSORT"] = [b"Hill Album, The"]
    audio_m4a.save()

    detalhes: dict = {}
    alterados, erros, _grupos = retag_agrupado(str(raiz), detalhes=detalhes)
    assert not erros and alterados == 3
    for caminho in (mp3, flac, m4a):
        tags = _tags(str(caminho))
        assert tags["titlesort"] == [TITULO], caminho
        assert tags["albumsort"] == [ALBUM], caminho
    diffs = [d for itens in detalhes.values() for _rel, ds in itens for d in ds]
    assert any(d == f"TITLESORT: On This Hill -> {TITULO}" for d in diffs)
    alterados2, erros2, _ = retag_agrupado(str(raiz))
    assert alterados2 == 0 and not erros2


def test_retag_local_dry_run_nao_grava_sort(tmp_path):
    from mutagen.id3 import TALB, TIT2, TSOT
    from mutagen.mp3 import MP3

    raiz = tmp_path / "musica"
    raiz.mkdir()
    mp3 = _mp3(raiz / "a.mp3")
    audio = MP3(str(mp3))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()
    alterados, erros, _ = retag_agrupado(str(raiz), dry_run=True)
    assert not erros and alterados == 1
    assert _tags(str(mp3))["titlesort"] == ["On This Hill"]


class _ClienteFake:
    def faixa(self, faixa_id):
        return _faixa(id=faixa_id)


def test_tags_catalogo_retroativo_corrige_sort_e_idempotente(tmp_path):
    from mutagen.id3 import TALB, TIT2, TSOA, TSOT, TXXX
    from mutagen.mp3 import MP3

    importlib.reload(cli)
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "a.mp3")
    audio = MP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.tags.add(TSOA(encoding=3, text="Hill Album, The"))
    audio.tags.add(TXXX(encoding=3, desc="DEEZER_ID", text="1"))
    audio.save()

    detalhes: dict = {}
    alterados, erros, _grupos = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(caminho)],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes=detalhes,
        cliente=_ClienteFake(),
    )
    assert alterados == 1 and not erros
    tags = _tags(str(caminho))
    assert tags["titlesort"] == [TITULO] and tags["albumsort"] == [ALBUM]
    diffs = [d for itens in detalhes.values() for _rel, ds in itens for d in ds]
    assert any(d == f"TITLESORT: On This Hill -> {TITULO}" for d in diffs)
    alterados2, erros2, _ = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(caminho)],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=_ClienteFake(),
    )
    assert alterados2 == 0 and not erros2


def test_tags_incremental_checkpoint_antigo_nao_pula_sort(tmp_path, monkeypatch):
    from mutagen.id3 import TSOT
    from mutagen.mp3 import MP3

    from deezer_dl.biblioteca.progresso import Progresso

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "a.mp3")
    escrita.gravar(str(caminho), _faixa())
    audio = MP3(str(caminho))
    audio.tags.delall("TSOT")
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()
    # Checkpoint da versão anterior ao sort exato, arquivo "feito".
    progresso = Progresso.abrir(
        str(tmp_path / "cfg"),
        str(raiz),
        "tags:single:por-disco:sem-omitir:capa:apple,deezer:embed:sem-mb",
    )
    progresso.comecar(manter_feitos=False)
    progresso.marcar(str(caminho))
    progresso.terminar()
    assert cli.main(["tags", str(raiz), "--offline", "--incremental", "--tags-only"]) == 0
    assert _tags(str(caminho))["titlesort"] == [TITULO]


def test_completar_sort_segue_titulo_local_editado_nao_catalogo(tmp_path):
    # Devin PR #74: existente preserva TITLE editado; o sort tem de
    # copiar o título que fica no arquivo, não o do catálogo.
    from mutagen.id3 import TALB, TIT2, TSOT
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa(titulo="On This Hill", album="Hill Album"))
    audio = MP3(str(caminho))
    audio.tags.delall("TIT2")
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.delall("TALB")
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.delall("TSOT")
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()
    alteradas = escrita.completar_tags_faltantes(
        str(caminho), _faixa(titulo="On This Hill", album="Hill Album")
    )
    assert "TITLESORT" in alteradas and "ALBUMSORT" in alteradas
    tags = _tags(str(caminho))
    assert tags["title"] == [TITULO] and tags["titlesort"] == [TITULO]
    assert tags["album"] == [ALBUM] and tags["albumsort"] == [ALBUM]
    assert (
        escrita.completar_tags_faltantes(str(caminho), _faixa(titulo="On This Hill", album="Hill Album"))
        == []
    )


def test_completar_sort_sem_titulo_no_catalogo_usa_local(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa())
    from mutagen.mp3 import MP3

    audio = MP3(str(caminho))
    audio.tags.delall("TSOT")
    audio.tags.delall("TSOA")
    audio.save()
    alteradas = escrita.completar_tags_faltantes(str(caminho), _faixa(titulo="", album=""))
    assert "TITLESORT" in alteradas and "ALBUMSORT" in alteradas
    tags = _tags(str(caminho))
    assert tags["titlesort"] == [TITULO] and tags["albumsort"] == [ALBUM]


def test_gravar_catalogo_vazio_sort_copia_titulo_local(tmp_path):
    from mutagen.id3 import TSOT
    from mutagen.mp3 import MP3

    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa())
    audio = MP3(str(caminho))
    audio.tags.delall("TSOT")
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()
    escrita.gravar(str(caminho), _faixa(titulo="", album=""))
    assert _tags(str(caminho))["titlesort"] == [TITULO]


def test_completar_legado_correto_migra_para_canonica_mp3_m4a(tmp_path):
    # Devin PR #74: TXXX/freeform sozinho com texto certo não é
    # canônica; completar migra p/ TSOT/sonm e a 2ª passada cala.
    from mutagen.id3 import TALB, TIT2, TXXX
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4

    mp3 = _mp3(tmp_path / "a.mp3")
    audio = MP3(str(mp3))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TXXX(encoding=3, desc="TITLESORT", text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="ALBUMSORT", text=ALBUM))
    audio.save()
    escrita.completar_tags_faltantes(str(mp3), _faixa())
    tags_mp3 = MP3(str(mp3)).tags
    assert [str(v) for v in tags_mp3["TSOT"].text] == [TITULO]
    assert [str(v) for v in tags_mp3["TSOA"].text] == [ALBUM]
    assert not [q for q in tags_mp3.getall("TXXX") if str(q.desc).upper() in ("TITLESORT", "ALBUMSORT")]
    assert escrita.completar_tags_faltantes(str(mp3), _faixa()) == []

    m4a = _m4a_minimo(tmp_path / "b.m4a")
    audio_m4a = MP4(str(m4a))
    audio_m4a.add_tags()
    audio_m4a.tags["\xa9nam"] = [TITULO]
    audio_m4a.tags["\xa9alb"] = [ALBUM]
    audio_m4a.tags["----:com.apple.iTunes:TITLESORT"] = [TITULO.encode()]
    audio_m4a.tags["----:com.apple.iTunes:ALBUMSORT"] = [ALBUM.encode()]
    audio_m4a.save()
    escrita.completar_tags_faltantes(str(m4a), _faixa())
    tags_m4a = MP4(str(m4a)).tags
    assert tags_m4a["sonm"] == [TITULO] and tags_m4a["soal"] == [ALBUM]
    assert "----:com.apple.iTunes:TITLESORT" not in tags_m4a
    assert escrita.completar_tags_faltantes(str(m4a), _faixa()) == []


def test_retag_local_titulo_so_em_tag_livre_mp3_m4a(tmp_path):
    # Devin PR #74: TITLE/ALBUM só em TXXX/freeform também é fonte.
    from mutagen.id3 import TSOT, TXXX
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4

    raiz = tmp_path / "musica"
    raiz.mkdir()
    mp3 = _mp3(raiz / "a.mp3")
    audio = MP3(str(mp3))
    audio.add_tags()
    audio.tags.add(TXXX(encoding=3, desc="TITLE", text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="ALBUM", text=ALBUM))
    audio.tags.add(TSOT(encoding=3, text="On This Hill"))
    audio.save()

    m4a = _m4a_minimo(raiz / "b.m4a")
    audio_m4a = MP4(str(m4a))
    audio_m4a.add_tags()
    audio_m4a.tags["----:com.apple.iTunes:TITLE"] = [TITULO.encode()]
    audio_m4a.tags["----:com.apple.iTunes:ALBUM"] = [ALBUM.encode()]
    audio_m4a.tags["sonm"] = ["On This Hill"]
    audio_m4a.save()

    alterados, erros, _ = retag_agrupado(str(raiz))
    assert not erros and alterados == 2
    for caminho in (mp3, m4a):
        tags = _tags(str(caminho))
        assert tags["titlesort"] == [TITULO], caminho
        assert tags["albumsort"] == [ALBUM], caminho
    alterados2, erros2, _ = retag_agrupado(str(raiz))
    assert alterados2 == 0 and not erros2
    # Toggle de título: sort não nasce e o existente sai junto.
    alterados3, erros3, _ = retag_agrupado(str(raiz), omitir=("no_track_title_tag",))
    assert not erros3 and alterados3 == 2
    for caminho in (mp3, m4a):
        assert "titlesort" not in _tags(str(caminho)), caminho


def test_fonte_livre_conflitante_ultima_vence_mp3_m4a(tmp_path):
    # Devin PR #74: leitura da biblioteca usa a última tag livre
    # equivalente; o sort copia essa, não a primeira.
    from mutagen.id3 import TXXX
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4

    raiz = tmp_path / "musica"
    raiz.mkdir()
    mp3 = _mp3(raiz / "a.mp3")
    audio = MP3(str(mp3))
    audio.add_tags()
    audio.tags.add(TXXX(encoding=3, desc="TITLE", text="On This Hill"))
    audio.tags.add(TXXX(encoding=3, desc="title", text=TITULO))
    audio.tags.add(TXXX(encoding=3, desc="ALBUM", text="Hill Album"))
    audio.tags.add(TXXX(encoding=3, desc="album", text=ALBUM))
    audio.save()
    assert _tags(str(mp3))["title"] == [TITULO]

    m4a = _m4a_minimo(raiz / "b.m4a")
    audio_m4a = MP4(str(m4a))
    audio_m4a.add_tags()
    audio_m4a.tags["----:com.apple.iTunes:TITLE"] = [b"On This Hill"]
    audio_m4a.tags["----:outro:TITLE"] = [TITULO.encode()]
    audio_m4a.tags["----:com.apple.iTunes:ALBUM"] = [b"Hill Album"]
    audio_m4a.tags["----:outro:ALBUM"] = [ALBUM.encode()]
    audio_m4a.save()
    assert _tags(str(m4a))["title"] == [TITULO]

    alterados, erros, _ = retag_agrupado(str(raiz))
    assert not erros and alterados == 2
    for caminho in (mp3, m4a):
        tags = _tags(str(caminho))
        assert tags["titlesort"] == [TITULO], caminho
        assert tags["albumsort"] == [ALBUM], caminho
    # Completar existente segue a mesma seleção.
    escrita.completar_tags_faltantes(str(mp3), _faixa(titulo="On This Hill", album="Hill Album"))
    assert _tags(str(mp3))["titlesort"] == [TITULO]


class _ClienteSemAlbum:
    def faixa(self, faixa_id):
        return _faixa(id=faixa_id, titulo="", album="")


def test_tags_catalogo_dry_run_mostra_sort_planejado_local(tmp_path):
    # Devin PR #74: simulação mostra o valor que entraria, mesmo
    # vindo do TITLE/ALBUM local, sem gravar nada.
    from mutagen.id3 import TALB, TIT2, TXXX
    from mutagen.mp3 import MP3

    importlib.reload(cli)
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "a.mp3")
    audio = MP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=TITULO))
    audio.tags.add(TALB(encoding=3, text=ALBUM))
    audio.tags.add(TXXX(encoding=3, desc="DEEZER_ID", text="1"))
    audio.save()
    detalhes: dict = {}
    alterados, erros, _ = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(caminho)],
        multi=False,
        dry_run=True,
        omitir=(),
        trabalhadores=1,
        detalhes=detalhes,
        cliente=_ClienteSemAlbum(),
    )
    assert alterados == 1 and not erros
    diffs = [d for itens in detalhes.values() for _rel, ds in itens for d in ds]
    assert f"TITLESORT: (vazio) -> {TITULO}" in diffs
    assert f"ALBUMSORT: (vazio) -> {ALBUM}" in diffs
    assert "titlesort" not in _tags(str(caminho))
