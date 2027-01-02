"""Config honrada (retries/rpm/artists_with_comma), templates do
núcleo e organize preservando Playlist/."""

from __future__ import annotations

import os

from deezer_dl.api.cliente import ClienteDeezer, _Limitador
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import organizar
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import (
    artista_principal,
    nome_arquivo,
    nomes_protegidos,
    pasta_album,
    pasta_playlist,
    planejar_album,
    planejar_playlist,
)
from tests.unit.test_modos import MP3


def _faixa(**kwargs) -> Faixa:
    base = dict(
        id="1",
        titulo="Um",
        artista="Earth, Wind & Fire",
        artista_album="Earth, Wind & Fire",
        album="Álbum",
        numero=3,
        ano=2020,
        explicita=True,
    )
    base.update(kwargs)
    return Faixa(**base)


def test_templates_padrao_iguais_nucleo(tmp_path):
    settings = Settings(directory=str(tmp_path))
    faixa = _faixa()
    assert pasta_album(settings, faixa, quality_tag="FLAC 16/44,1") == os.path.join(
        str(tmp_path), "Album", "Earth, Wind & Fire - Álbum (2020) [FLAC 16／44,1]"
    )
    assert nome_arquivo(settings, faixa) == "03. Um 🅴"
    assert pasta_playlist(settings, "Minha Lista") == os.path.join(str(tmp_path), "Playlist", "Minha Lista")


def test_artists_with_comma_protege_nome(tmp_path):
    assert list(nomes_protegidos("Earth, Wind & Fire; Crosby, Stills")) == [
        "Earth, Wind & Fire",
        "Crosby, Stills",
    ]
    assert list(nomes_protegidos(True)) == []  # legado bool não quebra
    assert artista_principal("Earth, Wind & Fire", "Earth, Wind & Fire") == "Earth, Wind & Fire"
    settings = Settings(directory=str(tmp_path), artists_with_comma="Earth, Wind & Fire")
    assert "Earth, Wind & Fire - Álbum" in pasta_album(settings, _faixa())


def test_retries_e_rpm_aplicados_no_cliente():
    cliente = ClienteDeezer(retries=7, requests_per_minute=120)
    assert cliente._politica_stream.tentativas == 7
    assert cliente._politica_capa.tentativas == 3  # capa limitada
    assert (120, 60.0) in cliente._limitador._janelas
    assert (50, 5.0) in cliente._limitador._janelas
    import deezer_dl.api.cliente as cliente_mod

    cliente_mod._INSTANTES_API.clear()
    limitador = _Limitador(maximo=2, janela=5.0, por_minuto=2)
    limitador.esperar()
    limitador.esperar()
    assert len(limitador._instantes) == 2
    cliente_mod._INSTANTES_API.clear()


def test_biblioteca_legada_nao_duplica(tmp_path):
    settings = Settings(directory=str(tmp_path))
    legada = tmp_path / "Earth, Wind & Fire - Álbum (2020)"
    legada.mkdir()
    (legada / "03. Um.mp3").write_bytes(MP3)
    plano = planejar_album(settings, None, [_faixa()])
    assert plano.pasta == str(legada)
    mix_legada = tmp_path / "Mix"
    mix_legada.mkdir()
    (mix_legada / "01. Um.mp3").write_bytes(MP3)
    plano_playlist = planejar_playlist(settings, None, "Mix", [_faixa()])
    assert plano_playlist.pasta == str(mix_legada)


def test_organize_preserva_playlist(tmp_path):
    from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK

    def mp3(caminho, album="Álbum"):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(MP3)
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Um"))
        tags.add(TPE1(encoding=3, text="Artista"))
        tags.add(TPE2(encoding=3, text="Artista"))
        tags.add(TALB(encoding=3, text=album))
        tags.add(TRCK(encoding=3, text="1"))
        tags.save(str(caminho))

    mp3(tmp_path / "Playlist" / "Mix" / "01. Um.mp3", album="Outro")
    mp3(tmp_path / "solta.mp3")
    movidos, erros = organizar(
        str(tmp_path), folder_format=Settings().folder_format, track_format=Settings().track_format
    )
    assert not erros
    assert (tmp_path / "Playlist" / "Mix" / "01. Um.mp3").is_file()
    # Pasta padrão com formato+qualidade real sondada do arquivo
    # (cálculo do núcleo #137): MP3 de 128 kbps vira [MP3 128].
    assert (tmp_path / "Album" / "Artista - Álbum [MP3 128]" / "01. Um.mp3").is_file()
    assert len(movidos) == 1
    movidos2, _erros2 = organizar(
        str(tmp_path),
        folder_format=Settings().folder_format,
        track_format=Settings().track_format,
        include_playlists=True,
    )
    assert movidos2  # com a flag, a playlist entra no organize


def test_devin_legado_nao_anula_personalizado_nem_agrupador(tmp_path):
    settings = Settings(directory=str(tmp_path))
    mix = tmp_path / "Mix"
    mix.mkdir()
    (mix / "01. Um.mp3").write_bytes(MP3)
    personalizado = Settings(directory=str(tmp_path), playlist_folder="Seleções/{playlist_name}")
    plano = planejar_playlist(personalizado, None, "Mix", [_faixa()])
    assert plano.pasta == os.path.join(str(tmp_path), "Seleções", "Mix")
    # Coleção chamada Playlist: agrupador não é destino legado.
    agrupador = tmp_path / "Playlist" / "Mix"
    agrupador.mkdir(parents=True)
    (agrupador / "01. Um.mp3").write_bytes(MP3)
    plano2 = planejar_playlist(settings, None, "Playlist", [_faixa()])
    assert plano2.pasta == os.path.join(str(tmp_path), "Playlist", "Playlist")


def test_devin_nome_alternativo_exige_id(tmp_path):
    from deezer_dl.downloads.downloader import _existente

    (tmp_path / "01. Intro.mp3").write_bytes(MP3)  # sem DEEZER_ID
    assert _existente(str(tmp_path), "01. Intro [E]", "42") == ""
    assert _existente(str(tmp_path), "01. Intro", "42").endswith("01. Intro.mp3")


def test_devin_limitador_historico_compartilhado():
    import deezer_dl.api.cliente as cliente_mod

    cliente_mod._INSTANTES_API.clear()
    try:
        um = _Limitador(maximo=50, janela=5.0, por_minuto=240)
        dois = _Limitador(maximo=50, janela=5.0, por_minuto=240)
        um.esperar()
        assert len(dois._instantes) == 1
    finally:
        cliente_mod._INSTANTES_API.clear()


def test_devin_etiqueta_pasta_pai_e_csv_duplicatas(tmp_path):
    from deezer_dl.downloads.downloader import _pastas_variantes_etiqueta

    settings = Settings(
        directory=str(tmp_path), folder_format="Album/[{quality_tag}]/{album_title}", quality=3
    )
    entregue = tmp_path / "Album" / "[FLAC 24／96]" / "Álbum"
    entregue.mkdir(parents=True)
    (entregue / "03. Um.flac").write_bytes(MP3)
    base = pasta_album(settings, _faixa())
    assert str(entregue) in _pastas_variantes_etiqueta(settings, base, _faixa())

    import csv
    import io

    from deezer_dl.biblioteca.catalogo import relatorio_review_csv

    texto = relatorio_review_csv({"resumo": {}, "duplicatas": {"h": ["Mix; Vol. 1/01.mp3", "Backup/01.mp3"]}})
    linhas = list(csv.reader(io.StringIO(texto), delimiter=";"))
    assert all(len(linha) == 2 for linha in linhas)
    assert ["duplicata_1", "Mix; Vol. 1/01.mp3"] in linhas


def test_devin_playlist_ep_legada_sem_m3u(tmp_path):
    settings = Settings(directory=str(tmp_path))
    ep = tmp_path / "EP"
    ep.mkdir()
    (ep / "01. Um.mp3").write_bytes(MP3)
    plano = planejar_playlist(settings, None, "EP", [_faixa()])
    assert plano.pasta == str(ep)


def test_devin_variante_nao_aceita_playlist_nem_ep_agrupador(tmp_path):
    from deezer_dl.downloads.downloader import _pastas_variantes_etiqueta

    settings = Settings(directory=str(tmp_path), folder_format="Album/{quality_tag}/{album_title}", quality=3)
    playlist = tmp_path / "Playlist" / "Álbum"
    playlist.mkdir(parents=True)
    (playlist / "03. Um.flac").write_bytes(MP3)
    base = pasta_album(settings, _faixa())
    assert _pastas_variantes_etiqueta(settings, base, _faixa()) == []

    ep = tmp_path / "EP"
    ep.mkdir()
    (ep / "01. Um.mp3").write_bytes(MP3)
    agrupador = Settings(directory=str(tmp_path), folder_format="{release_type}")
    plano = planejar_playlist(agrupador, None, "EP", [_faixa()])
    assert plano.pasta == os.path.join(str(tmp_path), "Playlist", "EP")


def test_devin_ep_id_sozinho_nao_desvia_playlist(tmp_path):
    from deezer_dl.tags import escrita

    ep = tmp_path / "EP"
    ep.mkdir()
    arquivo = ep / "03. Um.mp3"
    arquivo.write_bytes(MP3)
    escrita.gravar(str(arquivo), _faixa())
    agrupador = Settings(directory=str(tmp_path), folder_format="{release_type}")
    plano = planejar_playlist(agrupador, None, "EP", [_faixa()])
    # ID identifica a faixa, não a coleção: destino canônico.
    assert plano.pasta == os.path.join(str(tmp_path), "Playlist", "EP")


def test_devin_ep_legada_com_associacao_playlist(tmp_path):
    ep = tmp_path / "EP"
    ep.mkdir()
    (ep / "01. Um.mp3").write_bytes(MP3)
    (ep / ".deezer-playlist-id").write_text("123\n", encoding="utf-8")
    agrupador = Settings(directory=str(tmp_path), folder_format="{release_type}")
    plano = planejar_playlist(agrupador, None, "EP", [_faixa()], playlist_id="123")
    assert plano.pasta == str(ep)
    outra = planejar_playlist(agrupador, None, "EP", [_faixa()], playlist_id="999")
    assert outra.pasta == os.path.join(str(tmp_path), "Playlist", "EP")
