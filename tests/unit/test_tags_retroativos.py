"""Tags retroativo: catálogo agrupado, diff, multi e caminho curto.

Foto de Eduardo: ``tags`` alterou só 1 arquivo, multi off, caminho
absoluto gigante no painel, sem diff nem total examinado.
"""

from __future__ import annotations

import argparse
import importlib

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _tags, retag_agrupado
from deezer_dl.configuracao.settings import Settings


def _mp3(caminho, *, genero="Unknown Genre", deezer_id="1", comentario="nota"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import COMM, ID3, TALB, TCON, TIT2, TPE1, TPE2, TSOA, TSOT, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(TPE1(encoding=3, text="Artista"))
    tags.add(TPE2(encoding=3, text="Artista"))
    tags.add(TALB(encoding=3, text="Álbum"))
    # Sort exato como o download atual grava: sem ele o retag
    # local alteraria o arquivo (TITLESORT/ALBUMSORT faltantes).
    tags.add(TSOT(encoding=3, text="Faixa"))
    tags.add(TSOA(encoding=3, text="Álbum"))
    tags.add(TCON(encoding=3, text=genero))
    tags.add(COMM(encoding=3, lang="por", desc="", text=comentario))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    tags.save(str(caminho))


class _ClienteFake:
    def faixa(self, faixa_id):
        return Faixa(
            id=faixa_id,
            titulo="Faixa",
            artista="Artista",
            artista_album="Artista",
            album="Álbum",
            album_id="9",
            genero="MPB; Pop",
            data="2026-01-10",
            ano=2026,
            gravadora="Gravadora X",
            upc="123456789012",
            isrc="BRXXX2600001",
        )


def test_tags_catalogo_agrupado_diff_genero_data_multi_off(tmp_path):
    importlib.reload(cli)  # conftest desliga rede; aqui cliente é fake
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1")
    _mp3(raiz / "b.mp3", deezer_id="2")
    detalhes: dict = {}
    alterados, erros, grupos = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3"), str(raiz / "b.mp3")],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes=detalhes,
        cliente=_ClienteFake(),
    )
    assert alterados == 2 and not erros
    assert grupos == {"Artista — Álbum": 2}
    tags = _tags(str(raiz / "a.mp3"))
    assert tags["genre"] == ["MPB, Pop"]  # multi off: uma tag só
    assert tags["date"] == ["2026-01-10"]
    assert tags["label"] == ["Gravadora X"]
    assert tags["upc"] == ["123456789012"]
    diffs = [d for itens in detalhes.values() for _rel, ds in itens for d in ds]
    assert any(d.startswith("GENRE: Unknown Genre -> MPB, Pop") for d in diffs)
    assert any(d.startswith("DATE:") for d in diffs)
    # Segunda passada: sem diff, nada regrava.
    alterados2, _e, _g = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3")],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=_ClienteFake(),
    )
    assert alterados2 == 0


def test_tags_catalogo_multi_on_separa(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3")],
        multi=True,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=_ClienteFake(),
    )
    assert _tags(str(raiz / "a.mp3"))["genre"] == ["MPB", "Pop"]


def test_tags_multi_catalogo_nao_regrava_artist_em_sentidos_opostos(tmp_path, monkeypatch, capsys):
    importlib.reload(cli)
    from mutagen.id3 import ID3, TPE1

    raiz = tmp_path / "musica"
    caminho = raiz / "a.mp3"
    artistas = ["Malibu", "Lourena", "Delacruz", "Malibù", "DeLacruz"]
    _mp3(caminho, deezer_id="1")
    audio = ID3(str(caminho))
    audio.delall("TPE1")
    audio.add(TPE1(encoding=3, text=artistas))
    audio.save(str(caminho))

    class ClienteArtistas:
        def faixa(self, faixa_id):
            return Faixa(
                id=faixa_id,
                titulo="Faixa",
                artista="Malibu",
                artistas=artistas,
                artista_album="Malibu",
                album="Álbum",
                album_id="9",
                genero="MPB",
            )

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: ClienteArtistas())
    comando = ["tags", str(raiz), "--multi-tags", "--tags-only"]

    assert cli.main(comando) == 0
    primeira = capsys.readouterr().out
    assert primeira.count("~ ARTIST:") == 1
    artistas_canonicos = artistas[:-1]
    assert _tags(str(caminho))["artist"] == artistas_canonicos

    assert cli.main(comando) == 0
    segunda = capsys.readouterr().out
    assert "~ ARTIST:" not in segunda
    assert _tags(str(caminho))["artist"] == artistas_canonicos


def test_retag_local_detalhes_diff_e_grupo(tmp_path):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", genero="Rock; Pop")
    _mp3(raiz / "b.mp3", genero="Rock; Pop")
    detalhes: dict = {}
    alterados, erros, _grupos = retag_agrupado(str(raiz), multi=False, detalhes=detalhes)
    assert alterados == 2 and not erros
    diffs = [d for itens in detalhes.values() for _rel, ds in itens for d in ds]
    assert any("GENRE:" in d and "Rock, Pop" in d for d in diffs)
    rels = [rel for itens in detalhes.values() for rel, _ds in itens]
    assert sorted(rels) == ["a.mp3", "b.mp3"]  # relativo, sem absoluto


def test_painel_tags_examinados_sem_alteracao_caminho_curto(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", genero="MPB")
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["tags", str(raiz), "--offline"]) == 0
    saida = capsys.readouterr().out
    assert "Examinados" in saida and "1 arquivo(s)" in saida
    assert "sem alteração" in saida and "Já corretos" in saida
    assert "Multi-tags" in saida
    assert str(tmp_path) not in saida  # nada de caminho absoluto gigante


def test_tags_catalogo_publico_completa_pelo_album_info(tmp_path):
    importlib.reload(cli)
    from deezer_dl.api.models import Album

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")

    class ClientePublico:
        def faixa(self, faixa_id):
            return Faixa(
                id=faixa_id,
                titulo="Faixa",
                artista="Artista",
                album="Álbum",
                album_id="9",
                isrc="BRXXX2600001",
            )

        def album_info(self, album_id):
            return Album(
                id=album_id,
                titulo="Álbum",
                genero="MPB",
                gravadora="Gravadora X",
                upc="123456789012",
                data="2026-01-10",
            )

    alterados, erros, _g = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3")],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=ClientePublico(),
    )
    assert alterados == 1 and not erros
    tags = _tags(str(raiz / "a.mp3"))
    assert tags["genre"] == ["MPB"]
    assert tags["label"] == ["Gravadora X"]
    assert tags["upc"] == ["123456789012"]


def test_upc_parcial_nao_parte_numeracao_continua(tmp_path):
    raiz = tmp_path / "musica"
    link = "Fonte: Deezer\nhttps://www.deezer.com/album/9"
    _mp3(raiz / "a.mp3", deezer_id="1", comentario=link)
    _mp3(raiz / "b.mp3", deezer_id="2", comentario=link)
    from deezer_dl.tags.escrita import gravar_valores

    gravar_valores(str(raiz / "a.mp3"), {"UPC": ["123456789012"]})
    alterados, erros, _g = retag_agrupado(str(raiz), continuo=True)
    assert not erros
    assert _tags(str(raiz / "a.mp3"))["tracknumber"] == ["1/2"]
    assert _tags(str(raiz / "b.mp3"))["tracknumber"] == ["2/2"]
    assert alterados >= 1


def test_tags_catalogo_falha_album_nao_marca_checkpoint(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")

    class ClienteAlbumFalha:
        def faixa(self, faixa_id):
            return Faixa(
                id=faixa_id,
                titulo="Faixa",
                artista="Artista",
                album="Álbum",
                album_id="9",
                isrc="BRXXX2600001",
            )

        def album_info(self, album_id):
            raise RuntimeError("API fora do ar")

    marcados: list[str] = []
    alterados, erros, _g = cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3")],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=ClienteAlbumFalha(),
        ao_processar=marcados.append,
    )
    # Grava o que veio (ISRC), avisa incompleto e NÃO marca
    # checkpoint: a retomada tenta completar pelo álbum.
    assert alterados == 1
    assert _tags(str(raiz / "a.mp3"))["isrc"] == ["BRXXX2600001"]
    assert marcados == []
    assert erros and "incompleto" in erros[0] and "API fora do ar" in erros[0]


def test_tags_catalogo_multi_on_generos_do_album_lista(tmp_path):
    importlib.reload(cli)
    from deezer_dl.api.models import Album

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")

    class ClientePublico:
        def faixa(self, faixa_id):
            return Faixa(
                id=faixa_id,
                titulo="Faixa",
                artista="Artista",
                album="Álbum",
                album_id="9",
                isrc="BRXXX2600001",
            )

        def album_info(self, album_id):
            return Album(
                id=album_id,
                titulo="Álbum",
                genero="Rock, Pop",
                generos=["Rock", "Pop"],
                gravadora="Gravadora X",
                upc="123456789012",
                data="2026-01-10",
            )

    cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(raiz / "a.mp3")],
        multi=True,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=ClientePublico(),
    )
    assert _tags(str(raiz / "a.mp3"))["genre"] == ["Rock", "Pop"]


def test_tags_sem_id_nao_bloqueia_lote_incremental(tmp_path, monkeypatch):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="")
    _mp3(raiz / "b.mp3", deezer_id="2")
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: _ClienteFake())
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0
    # b.mp3 chegou ao catálogo no segundo lote (a.mp3 sem ID não
    # ocupou a vaga de novo).
    assert _tags(str(raiz / "b.mp3"))["date"] == ["2026-01-10"]


def test_tags_falha_album_nao_bloqueia_proximo_lote(tmp_path, monkeypatch):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1")
    _mp3(raiz / "b.mp3", deezer_id="2")

    class ClienteAlbumQuebrado:
        def faixa(self, faixa_id):
            if faixa_id == "1":
                return Faixa(
                    id="1",
                    titulo="Faixa",
                    artista="Artista",
                    album="Álbum A",
                    album_id="9",
                    isrc="BRXXX2600001",
                )
            return Faixa(
                id="2",
                titulo="Faixa",
                artista="Artista",
                artista_album="Artista",
                album="Álbum B",
                album_id="10",
                genero="MPB",
                data="2026-01-10",
                ano=2026,
                gravadora="Gravadora X",
                upc="123456789012",
                isrc="BRXXX2600002",
            )

        def album_info(self, album_id):
            raise RuntimeError("404")

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: ClienteAlbumQuebrado())
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0
    assert _tags(str(raiz / "a.mp3"))["isrc"] == ["BRXXX2600001"]
    # Segundo lote avança p/ b.mp3 em vez de repetir a.mp3.
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0
    assert _tags(str(raiz / "b.mp3"))["date"] == ["2026-01-10"]
    # Terceiro lote tenta a.mp3 de novo (elegível, sem checkpoint).
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0


class _ClienteAlbumQuebrado:
    def __init__(self):
        self.consultas_album = 0
        self.faixas_consultadas: list[str] = []

    def faixa(self, faixa_id):
        self.faixas_consultadas.append(faixa_id)
        return Faixa(
            id=faixa_id,
            titulo="Faixa",
            artista="Artista",
            album="Álbum A",
            album_id="9",
            isrc="BRXXX2600001",
        )

    def album_info(self, album_id):
        self.consultas_album += 1
        raise RuntimeError("404")


def test_tags_replaygain_pendente_nao_bloqueia_catalogo(tmp_path, monkeypatch):
    importlib.reload(cli)
    from deezer_dl.tags import replaygain

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1")
    _mp3(raiz / "b.mp3", deezer_id="")
    cliente = _ClienteAlbumQuebrado()
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: cliente)
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (None, "FFmpeg não encontrado"),
    )
    comando = ["tags", str(raiz), "--incremental", "--limit", "1", "--calcular-replaygain", "--tags-only"]
    assert cli.main(comando) == 0  # a.mp3: catálogo falha, RG pendente
    assert cliente.consultas_album == 1
    assert cli.main(comando) == 0  # b.mp3: sem ID, RG pendente
    assert cliente.consultas_album == 1
    assert cli.main(comando) == 0  # a.mp3 volta a consultar o catálogo
    assert cliente.consultas_album == 2


def test_tags_dry_run_sem_retomada_escolhe_mesmo_lote(tmp_path, monkeypatch):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1")
    _mp3(raiz / "b.mp3", deezer_id="2")
    cliente = _ClienteAlbumQuebrado()
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: cliente)
    # Deixa tentativa registrada em a.mp3.
    assert cli.main(["tags", str(raiz), "--incremental", "--limit", "1", "--tags-only"]) == 0
    cliente.faixas_consultadas.clear()
    # Sem retomada, simulação e real começam do zero: mesmo lote.
    assert cli.main(["tags", str(raiz), "--limit", "1", "--dry-run", "--tags-only"]) == 0
    assert cliente.faixas_consultadas == ["1"]
    cliente.faixas_consultadas.clear()
    assert cli.main(["tags", str(raiz), "--limit", "1", "--tags-only"]) == 0
    assert cliente.faixas_consultadas == ["1"]


class _ClienteCompleto:
    def __init__(self):
        self.capas_baixadas = 0

    def faixa(self, faixa_id):
        return Faixa(
            id=faixa_id,
            titulo="Faixa Nova",
            artista="Artista",
            artista_id="7",
            artistas=["Artista", "Convidada"],
            album="Álbum",
            album_id="9",
            artista_album="Artista",
            numero=3,
            total_faixas=10,
            disco=1,
            total_discos=None,
            data="2026-01-10",
            ano=2026,
            isrc="BRXXX2600001",
            generos=["MPB", "Pop"],
            genero="MPB, Pop",
            gravadora="Gravadora X",
            copyright="℗ 2026 Gravadora X",
            compositores=["Compositora"],
            creditos={"LYRICIST": ["Letrista"], "PRODUCER": ["Produtora"]},
            upc="123456789012",
            bpm=120.0,
            explicita=True,
            record_type="album",
            capa_url="https://example.invalid/capa.jpg",
            link="https://www.deezer.com/track/1",
            album_link="https://www.deezer.com/album/9",
            artista_link="https://www.deezer.com/artist/7",
        )

    def baixar_capa(self, url):
        self.capas_baixadas += 1
        return b"\xff\xd8\xff\xe0capa-jpeg"


def _retag_catalogo(raiz, cliente, *, multi):
    # Explícita do catálogo renomeia só o marcador: a.mp3 -> a 🅴.mp3.
    caminho = raiz / "a 🅴.mp3" if (raiz / "a 🅴.mp3").exists() else raiz / "a.mp3"
    return cli._tags_catalogo_retroativas(
        argparse.Namespace(),
        Settings(),
        str(raiz),
        [str(caminho)],
        multi=multi,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=cliente,
    )


def test_tags_catalogo_completo_idempotente_multi_on(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    cliente = _ClienteCompleto()
    alterados, erros, _g = _retag_catalogo(raiz, cliente, multi=True)
    assert alterados == 1 and not erros
    tags = _tags(str(raiz / "a 🅴.mp3"))
    assert tags["title"] == ["Faixa Nova 🅴"]
    assert tags["artist"] == ["Artista", "Convidada"]
    assert tags["albumartist"] == ["Artista"]
    assert tags["album"] == ["Álbum"]
    assert tags["genre"] == ["MPB", "Pop"]
    assert tags["date"] == ["2026-01-10"]
    assert tags["label"] == ["Gravadora X"]
    assert tags["composer"] == ["Compositora"]
    assert tags["lyricist"] == ["Letrista"]
    assert tags["producer"] == ["Produtora"]
    assert tags["isrc"] == ["BRXXX2600001"]
    assert tags["upc"] == ["123456789012"]
    assert "comment" in tags and "Deezer" in tags["comment"][0]
    from deezer_dl.biblioteca.local import tem_capa

    assert tem_capa(str(raiz / "a 🅴.mp3"))
    # Segunda passada: nada muda. Capa Deezer procura Apple de
    # novo (prioridade), mas a mesma capa não é regravada.
    alterados2, erros2, _g2 = _retag_catalogo(raiz, cliente, multi=True)
    assert alterados2 == 0 and not erros2
    assert cliente.capas_baixadas == 2


def test_tags_catalogo_completo_idempotente_multi_off(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    cliente = _ClienteCompleto()
    alterados, erros, _g = _retag_catalogo(raiz, cliente, multi=False)
    assert alterados == 1 and not erros
    tags = _tags(str(raiz / "a 🅴.mp3"))
    assert tags["artist"] == ["Artista, Convidada"]
    assert tags["genre"] == ["MPB, Pop"]
    alterados2, erros2, _g2 = _retag_catalogo(raiz, cliente, multi=False)
    assert alterados2 == 0 and not erros2


def test_tags_catalogo_preserva_notas_mp3_e_total_discos(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    caminho = str(raiz / "a.mp3")
    from mutagen.id3 import COMM, TPOS
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(COMM(encoding=3, lang="por", desc="", text=["Fonte: Deezer", "Minha nota"]))
    audio.tags.add(TPOS(encoding=3, text="1/3"))
    audio.save()
    alterados, erros, _g = _retag_catalogo(raiz, _ClienteCompleto(), multi=True)
    assert alterados == 1 and not erros
    audio = MutagenMP3(str(raiz / "a 🅴.mp3"))
    quadros = audio.tags.getall("COMM")
    valores = [str(v) for q in quadros for v in q.text]
    assert "Minha nota" in valores
    assert str(audio.tags["TPOS"]) == "1/3"  # total local preservado


def test_tags_catalogo_preserva_numeracao_playlist(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    caminho = str(raiz / "a.mp3")
    from deezer_dl.tags.escrita import gravar_valores

    gravar_valores(
        caminho,
        {"DEEZER_PLAYLIST_ID": ["55"], "DEEZER_PLAYLIST_TITLE": ["Minha Playlist"]},
    )
    from mutagen.id3 import TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TRCK(encoding=3, text="8/30"))
    audio.save()
    alterados, erros, _g = _retag_catalogo(raiz, _ClienteCompleto(), multi=True)
    assert alterados == 1 and not erros
    tags = _tags(str(raiz / "a 🅴.mp3"))
    assert tags["tracknumber"] == ["8/30"]  # posição da playlist, não do álbum
    assert tags["deezer_playlist_id"] == ["55"]
    assert tags["deezer_playlist_title"] == ["Minha Playlist"]


def test_tags_catalogo_preserva_numeracao_playlist_legada(tmp_path):
    # Sem DEEZER_PLAYLIST_ID (baixado antes): sentinela da pasta
    # com contexto de playlist é a evidência; numeração fica.
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    caminho = str(raiz / "a.mp3")
    from mutagen.id3 import TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TRCK(encoding=3, text="8/30"))
    audio.save()
    (raiz / ".missing.txt").write_text("#contexto:playlist-id:55|Minha Playlist\n", encoding="utf-8")
    alterados, erros, _g = _retag_catalogo(raiz, _ClienteCompleto(), multi=True)
    assert alterados == 1 and not erros
    assert _tags(str(raiz / "a 🅴.mp3"))["tracknumber"] == ["8/30"]
