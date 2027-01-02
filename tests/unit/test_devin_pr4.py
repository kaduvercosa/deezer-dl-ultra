"""Regressões dos 8 apontamentos devin do PR #4 (integração do #3).

@fila registra resultado, link curto entra na fila, retag preserva
comentários adicionais, TTML embutido em M4A é reconhecido, gênero
não vota sem álbum, organize usa a etiqueta de pasta do download,
M3U acompanha os movimentos (com undo) e max_workers legado 17-32
não bloqueia a CLI.
"""

from __future__ import annotations

import argparse
import struct

from deezer_dl.biblioteca.local import _tags, desfazer_organizar, organizar, retag_agrupado
from deezer_dl.configuracao.settings import Settings

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _mp3_com_tags(caminho, *, titulo="Um", numero="1", album="Álbum", genero=None, comentario=None):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    from mutagen.id3 import COMM, TALB, TCON, TIT2, TPE1, TPE2, TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=titulo))
    audio.tags.add(TPE1(encoding=3, text="Artista"))
    audio.tags.add(TPE2(encoding=3, text="Artista"))
    if album:
        audio.tags.add(TALB(encoding=3, text=album))
    audio.tags.add(TRCK(encoding=3, text=numero))
    if genero:
        audio.tags.add(TCON(encoding=3, text=genero))
    if comentario:
        audio.tags.add(COMM(encoding=3, lang="por", desc="", text=comentario))
    audio.save()
    return caminho


def _preparar_fila(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from deezer_dl.configuracao import settings as settings_mod

    base = tmp_path / "cfg"
    base.mkdir()
    monkeypatch.setattr(settings_mod, "pasta_config_padrao", lambda: str(base))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    return cli, base


def test_devin_atalho_fila_registra_resultado(tmp_path, monkeypatch):
    cli, _base = _preparar_fila(tmp_path, monkeypatch)
    cli._gravar_item_deezer("https://www.deezer.com/album/111")
    cli._gravar_item_deezer("https://www.deezer.com/album/222")
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(tmp_path / "dl")))
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: object())
    monkeypatch.setattr(cli, "_baixar_ref", lambda args, settings, cliente, ref: 0 if ref.id == "111" else 1)
    args = argparse.Namespace(alvos=["@fila"], perfil="", dry_run=False, atalho=True, tag_only=False)
    assert cli._cmd_dl(args) == 1
    itens = cli._itens_fila()
    # Sucesso saiu da fila; falha virou .falhou (retry encontra).
    assert [(i["link"], i["estado"]) for i in itens] == [("https://www.deezer.com/album/222", "falhou")]


def test_devin_adicionar_aceita_link_curto(tmp_path, monkeypatch):
    cli, _base = _preparar_fila(tmp_path, monkeypatch)
    from deezer_dl import fila as fila_mod
    from deezer_dl.api.referencia import Referencia

    vistos = {}
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(proxy="http://proxy:8080"))
    monkeypatch.setattr(
        cli,
        "resolver_referencia",
        lambda link, proxy="": vistos.update(proxy=proxy) or Referencia(tipo="album", id="111"),
    )
    monkeypatch.setattr(fila_mod, "buscar_nome", lambda link: "Artista — Álbum")
    args = argparse.Namespace(
        acao="adicionar", links=["https://link.deezer.com/s/abc"], perfil="", atalho=False
    )
    assert cli._cmd_fila(args) == 0
    assert vistos["proxy"] == "http://proxy:8080"  # proxy do perfil
    itens = cli._itens_fila()
    assert [i["link"] for i in itens] == ["https://link.deezer.com/s/abc"]


def test_devin_retag_preserva_comentarios_adicionais_mp3(tmp_path):
    from mutagen.id3 import COMM
    from mutagen.mp3 import MP3 as MutagenMP3

    from deezer_dl.api.models import Faixa
    from deezer_dl.tags.escrita import gravar

    caminho = _mp3_com_tags(tmp_path / "Um.mp3", comentario="Fonte: Deezer\nminha nota")
    audio = MutagenMP3(str(caminho))
    audio.tags.add(COMM(encoding=3, lang="eng", desc="Revisão", text="nota de revisão"))
    audio.save()
    faixa = Faixa(id="9", titulo="Um", artista="Artista", album="Álbum", album_id="5")
    gravar(str(caminho), faixa)
    quadros = MutagenMP3(str(caminho)).tags.getall("COMM")
    textos = {(q.desc, q.lang): str(q.text[0]) for q in quadros}
    assert textos[("Revisão", "eng")] == "nota de revisão"
    assert "minha nota" in textos[("", "por")]
    assert "https://www.deezer.com/track/9" in textos[("", "por")]


def test_devin_ttml_embutido_m4a_reconhecido(tmp_path):
    from mutagen.mp4 import MP4

    import deezer_dl.cli as cli

    def box(tipo, payload):
        return struct.pack(">I", 8 + len(payload)) + tipo + payload

    caminho = tmp_path / "a.m4a"
    caminho.write_bytes(box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b""))
    audio = MP4(str(caminho))
    audio.add_tags()
    audio.tags["----:com.apple.iTunes:LYRICS_TTML"] = [b"<tt>letra</tt>"]
    audio.save()
    assert _tags(str(caminho))["lyrics_ttml"] == ["<tt>letra</tt>"]
    s = Settings(lyrics_location="embutida", lyrics_format="ttml")
    assert cli._saidas_letra_faltantes(s, str(caminho), _tags(str(caminho))) == []


def test_devin_genero_nao_vota_sem_album(tmp_path):
    raiz = tmp_path / "musica"
    _mp3_com_tags(raiz / "Um.mp3", titulo="Um", album="", genero="Rock")
    _mp3_com_tags(raiz / "Dois.mp3", titulo="Dois", album="", genero="Rock")
    _mp3_com_tags(raiz / "Tres.mp3", titulo="Tres", album="", genero="Jazz")
    retag_agrupado(str(raiz))
    from mutagen.mp3 import MP3 as MutagenMP3

    genero = str(MutagenMP3(str(raiz / "Tres.mp3")).tags.get("TCON").text[0])
    assert genero == "Jazz"


def test_devin_organize_etiqueta_pasta_igual_download(tmp_path):
    raiz = tmp_path / "musica"
    _mp3_com_tags(raiz / "bagunca" / "Um.mp3", titulo="Um")
    _mp3_com_tags(
        raiz / "outra" / "Dois.mp3",
        titulo="Dois",
        album="Prévia",
        comentario="Qualidade: MP3 prévia 30s\nFonte: Deezer",
    )
    organizar(
        str(raiz),
        folder_format="{album_artist} - {album} ({year}) [{quality_tag}]",
        track_format="{track_number}. {title}",
    )
    # Completo: etiqueta real sondada do arquivo ([MP3 128], igual
    # ao download em qualquer qualidade) e sem () de ano vazio;
    # prévia: etiqueta fica.
    assert (raiz / "Artista - Álbum [MP3 128]" / "01. Um.mp3").is_file()
    assert (raiz / "Artista - Prévia [MP3 prévia]" / "01. Dois.mp3").is_file()


def test_devin_organize_m3u_acompanha_e_undo_restaura(tmp_path):
    raiz = tmp_path / "musica"
    origem = raiz / "colecao"
    _mp3_com_tags(origem / "Um.mp3", titulo="Um", album="Álbum Um")
    _mp3_com_tags(origem / "Dois.mp3", titulo="Dois", album="Álbum Dois")
    m3u = origem / "playlist.m3u"
    original = "#EXTM3U\n#EXTINF:-1,Um\nUm.mp3\n#EXTINF:-1,Dois\nDois.mp3\n"
    m3u.write_text(original, encoding="utf-8")
    diario = tmp_path / "diario.jsonl"
    organizar(
        str(raiz),
        folder_format="{album_artist} - {album}",
        track_format="{track_number}. {title}",
        journal=str(diario),
    )
    # Álbuns se dividiram: M3U fica, mas aponta p/ os destinos reais.
    linhas = [ln for ln in m3u.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert linhas == [
        "../Artista - Álbum Um/01. Um.mp3",
        "../Artista - Álbum Dois/01. Dois.mp3",
    ]
    desfazer_organizar(str(diario), raiz=str(raiz))
    assert (origem / "Um.mp3").is_file() and (origem / "Dois.mp3").is_file()
    assert m3u.read_text(encoding="utf-8") == original


def test_devin_max_workers_legado_nao_bloqueia(tmp_path):
    from deezer_dl.configuracao import settings as settings_mod

    pasta = tmp_path / "cfg"
    pasta.mkdir()
    (pasta / "config.ini").write_text(f"[{settings_mod.SECAO}]\nmax_workers = 20\n", encoding="utf-8")
    assert settings_mod.carregar(str(pasta)).max_workers == 16
    # E o config set que corrige também funciona sobre o legado.
    assert settings_mod.definir("max_workers", "8", str(pasta)).max_workers == 8


def test_devin_tag_only_nao_remove_da_fila(tmp_path, monkeypatch):
    cli, _base = _preparar_fila(tmp_path, monkeypatch)
    cli._gravar_item_deezer("https://www.deezer.com/album/111")
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(tmp_path / "dl")))
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: object())
    monkeypatch.setattr(cli, "_retag_ref", lambda args, settings, cliente, ref: 0)
    args = argparse.Namespace(alvos=["@fila"], perfil="", dry_run=False, atalho=True, tag_only=True)
    assert cli._cmd_dl(args) == 0
    assert [i["estado"] for i in cli._itens_fila()] == ["pendente"]


def test_devin_m3u_legado_e_undo_sem_sobrescrever_edicao(tmp_path):
    raiz = tmp_path / "musica"
    origem = raiz / "colecao"
    _mp3_com_tags(origem / "Um.mp3", titulo="Um", album="Álbum Um")
    _mp3_com_tags(origem / "Dois.mp3", titulo="Dois", album="Álbum Dois")
    m3u = origem / "playlist.m3u"
    original = "#EXTM3U\nUm.mp3\nCanção.mp3\n".encode("cp1252")
    m3u.write_bytes(original)
    diario = tmp_path / "diario.jsonl"
    organizar(
        str(raiz),
        folder_format="{album_artist} - {album}",
        track_format="{track_number}. {title}",
        journal=str(diario),
    )
    # Canção preservada em cp1252, sem caractere de substituição.
    assert "Canção.mp3".encode("cp1252") in m3u.read_bytes()
    # Edição posterior não é sobrescrita pelo undo.
    editado = m3u.read_bytes() + "Extra.mp3\n".encode("cp1252")
    m3u.write_bytes(editado)
    _movidos, erros = desfazer_organizar(str(diario), raiz=str(raiz))
    assert m3u.read_bytes() == editado
    assert any("editado depois" in e for e in erros)
