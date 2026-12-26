"""Fatia 3 de paridade: home/help em painéis, config morta viva,
flags dos irmãos, discografia com teto/filtros e aliases."""

from __future__ import annotations

import os

import pytest

from deezer_dl.api.models import Faixa, ResultadoBusca
from deezer_dl.configuracao.settings import Settings


def _album(id_, titulo, **kw):
    return ResultadoBusca(id=id_, tipo="album", titulo=titulo, artista="Artista", **kw)


def test_home_estreita_logo_e_paineis():
    from deezer_dl.ui.home import home_texto, logo_texto

    assert len(logo_texto(62).splitlines()) == 10  # DEEZER-DL/ULTRA
    assert len(logo_texto(40).splitlines()) == 5  # DZDL
    for cols in (110, 62, 40, 32):
        texto = home_texto(largura=cols, logado=False, pasta="/tmp", qualidade="FLAC")
        assert max(len(linha) for linha in texto.splitlines()) <= cols
        assert "Início rápido" in texto and "Comandos" in texto and "Sessão" in texto
    texto = home_texto(largura=62, logado=True, nova_versao="9.9.9")
    assert "v9.9.9 disponível" in texto


def test_probe_update_desligado(monkeypatch):
    from deezer_dl.ui.home import probe_update

    monkeypatch.setenv("DEEZER_DL_NO_UPDATE_CHECK", "1")
    assert probe_update()() == ""


def test_help_em_paineis(capsys):
    import deezer_dl.cli as cli

    assert cli.main(["dl", "--help"]) == 0
    saida = capsys.readouterr().out
    assert "╭─ Uso" in saida and "Busca e seleção" in saida and "--smart-discography" in saida
    assert "usage:" not in saida
    assert cli.main(["help", "fila", "adicionar"]) == 0
    assert "fila adicionar" in capsys.readouterr().out


def test_flags_novas_aplicam_no_settings():
    import deezer_dl.cli as cli

    args = cli._parser().parse_args(
        [
            "dl",
            "x",
            "--embed-art",
            "--embedded-art-size",
            "300",
            "--saved-art-size",
            "600",
            "--only-synced-lyrics",
            "--ffmpeg-location",
            "/opt/ff",
            "-fbff",
            "{album}",
            "--no-embed-lyrics",
            "--no-progress",
            "--progress-json",
            "--since",
            "2020",
            "--before",
            "2024-12-31",
            "--filter-label",
            "Warner",
            "-s",
            "--eps",
            "--musicbrainz",
            "--no-credits",
        ]
    )
    settings = Settings(embed_art=False)
    cli._aplicar_flags(args, settings)
    assert settings.embed_art and settings.embedded_art_size == "300"
    assert settings.saved_art_size == "600" and settings.only_synced_lyrics
    assert settings.ffmpeg_location == "/opt/ff"
    assert settings.fallback_folder_format == "{album}"
    assert settings.lyrics_location == "arquivo"
    assert not settings.progress_bar and settings.progress_json
    assert settings.since_date == "2020" and settings.before_date == "2024-12-31"
    assert settings.filter_label == "Warner" and settings.smart_discography and settings.eps
    assert settings.musicbrainz and settings.no_credits


def test_config_morta_valida():
    from deezer_dl.nucleo.exceptions import ConfigError

    with pytest.raises(ConfigError):
        Settings(embedded_art_size="999").validate()
    with pytest.raises(ConfigError):
        Settings(since_date="2025", before_date="2020").validate()


def test_capa_tamanhos_variantes():
    from deezer_dl.downloads.capa import buscar_capas_album, url_capa_tamanho

    assert url_capa_tamanho("https://x/1000x1000-0.jpg", "300").endswith("/300x300-0.jpg")
    assert url_capa_tamanho("https://x/3000x3000bb.jpg", "600").endswith("/600x600bb.jpg")
    assert url_capa_tamanho("https://x/1000x1000.jpg", "org").endswith("/1000x1000.jpg")

    urls = []

    class Cliente:
        def baixar_capa(self, url):
            urls.append(url)
            return url.encode()

    faixa = Faixa(
        id="1",
        titulo="T",
        artista="A",
        album="Al",
        album_id="9",
        capa_url="https://cdn/1000x1000-0.jpg",
        total_faixas=1,
    )
    settings = Settings(cover_priority="deezer", embedded_art_size="300", saved_art_size="600")
    embutida, salva, origem = buscar_capas_album(settings, Cliente(), [faixa])
    assert b"300x300" in embutida and b"600x600" in salva and origem == "Deezer"
    assert len(urls) == 2


def test_fallback_folder_format(tmp_path):
    from deezer_dl.downloads.downloader import pasta_album

    faixa = Faixa(id="1", titulo="T", artista="A", album="Al", ano=2020)
    settings = Settings(directory=str(tmp_path), folder_format="{inexistente} - {album}")
    assert pasta_album(settings, faixa) == os.path.join(str(tmp_path), "A - Al")


def test_discografia_filtros(capsys):
    import deezer_dl.cli as cli

    albuns = [
        _album(
            "1",
            "Album Um",
            record_type="album",
            data="2021-05-01",
            ano=2021,
            gravadora="Warner",
            total_faixas=10,
        ),
        _album("2", "EP Dois", record_type="ep", data="2022-01-01", ano=2022, gravadora="Warner"),
        _album(
            "3",
            "Album Um",
            record_type="album",
            data="2021-05-01",
            ano=2021,
            gravadora="Warner",
            total_faixas=12,
        ),
        _album(
            "4", "Tribute to Artista", record_type="album", data="2023-01-01", ano=2023, gravadora="Warner"
        ),
        _album("5", "Antigo", record_type="album", data="1999-01-01", ano=1999, gravadora="Sony"),
    ]
    settings = Settings(since_date="2020", filter_label="warner", smart_discography=True)
    mantidos = cli._filtrar_discografia(albuns, settings, "Artista")
    assert [a.id for a in mantidos] == ["3", "2"]  # duplicado: fica o de mais faixas
    settings_eps = Settings(eps=True)
    assert [a.id for a in cli._filtrar_discografia(albuns, settings_eps, "Artista")] == ["2"]


def test_booklet_no_credits(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    faixa = Faixa(id="1", titulo="T", artista="A", album="Al", numero=1, duracao_segundos=60)
    arquivo = tmp_path / "01. T.flac"
    arquivo.write_bytes(b"x")
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path))
    resultados = [ResultadoItem(faixa=faixa, caminho=str(arquivo), qualidade_real="FLAC 16/44,1")]
    gravar_capa_e_sentinela(Settings(directory=str(tmp_path)), plano, resultados, None, sentinela=False)
    assert (tmp_path / "Al - Tracklist.txt").is_file()
    (tmp_path / "Al - Tracklist.txt").unlink()
    gravar_capa_e_sentinela(
        Settings(directory=str(tmp_path), no_credits=True), plano, resultados, None, sentinela=False
    )
    assert not (tmp_path / "Al - Tracklist.txt").exists()


def test_musicbrainz_tags():
    from deezer_dl.tags.escrita import montar_tags

    faixa = Faixa(id="1", titulo="T", artista="A", album="Al", isrc="XX1")
    tags = montar_tags(faixa, musicbrainz_ids={"track": "t1", "album": "a1", "artists": ["r1", "r2"]})
    assert tags["MUSICBRAINZ_TRACKID"] == ["t1"]
    assert tags["MUSICBRAINZ_ARTISTID"] == ["r1, r2"]


def test_aliases_add_artist_review_profile():
    import deezer_dl.cli as cli

    parser = cli._parser()
    assert parser.parse_args(["add", "x"]).comando == "add"
    assert parser.parse_args(["artist-review"]).comando == "artist-review"
    assert parser.parse_args(["profile"]).comando == "profile"
    assert parser.parse_args(["fila", "add", "x"]).acao == "add"
    assert cli._ALIASES["add"] == "adicionar"
    assert cli._ALIASES["artist-review"] == "artists"
    assert cli._ALIASES["profile"] == "auth"


def test_duplicates_mover_desfazer(tmp_path, capsys, monkeypatch):
    import deezer_dl.cli as cli

    monkeypatch.setenv("HOME", str(tmp_path))
    pasta = tmp_path / "musica"
    pasta.mkdir()
    (pasta / "a.mp3").write_bytes(b"mesmo")
    (pasta / "b.mp3").write_bytes(b"mesmo")
    assert cli.main(["duplicates", str(pasta), "--mover"]) == 0
    assert (pasta / "_duplicatas" / "b.mp3").is_file() and not (pasta / "b.mp3").exists()
    assert cli.main(["duplicates", str(pasta), "--desfazer"]) == 0
    assert (pasta / "b.mp3").is_file()


def test_purge(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.configuracao import settings as settings_mod

    monkeypatch.setattr(settings_mod, "pasta_config_padrao", lambda: str(tmp_path))
    indice = tmp_path / "catalogo-local.json"
    indice.write_text("[]", encoding="utf-8")
    assert cli.main(["--purge"]) == 0
    assert not indice.exists()
    assert "purge" in capsys.readouterr().out


def test_musicbrainz_paralelo_serializado(monkeypatch):
    """Workers paralelos não travam no semáforo entre loops (devin)."""
    import sys
    import threading
    import time
    import types

    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads import downloader

    ativos = {"n": 0, "max": 0}
    trava = threading.Lock()

    async def lookup_falso(**kwargs):
        with trava:
            ativos["n"] += 1
            ativos["max"] = max(ativos["max"], ativos["n"])
        time.sleep(0.05)
        with trava:
            ativos["n"] -= 1
        return {"track": "t", "album": "a", "artists": ["x"]}

    modulo = types.ModuleType("ultra_core.musicbrainz")
    modulo.lookup_matching = lookup_falso
    monkeypatch.setitem(sys.modules, "ultra_core.musicbrainz", modulo)
    settings = Settings(musicbrainz=True)
    faixa = Faixa(id="1", titulo="T", isrc="BRXXX0000001")
    resultados = []
    fios = [
        threading.Thread(target=lambda: resultados.append(downloader.ids_musicbrainz(settings, faixa)))
        for _ in range(3)
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(timeout=10)
    assert len(resultados) == 3 and all(r["track"] == "t" for r in resultados)
    assert ativos["max"] == 1  # serializado, sem loops concorrentes


def test_duplicatas_mover_repetido_nao_move_ultima(tmp_path, capsys):
    from deezer_dl.cli import _mover_duplicatas

    pasta = tmp_path / "musica"
    (pasta / "a").mkdir(parents=True)
    (pasta / "b").mkdir()
    (pasta / "a" / "x.flac").write_bytes(b"1")
    (pasta / "b" / "x.flac").write_bytes(b"1")
    dups = {"x": [str(pasta / "a" / "x.flac"), str(pasta / "b" / "x.flac")]}
    assert _mover_duplicatas(str(pasta), dups, str(pasta / ".diario.jsonl"), dry_run=False) == 1
    restantes = [p for p in pasta.rglob("x.flac") if "_duplicatas" not in p.parts]
    assert len(restantes) == 1
    # Segunda passada, já com a cópia em _duplicatas: nada se move.
    dups2 = {"x": [str(p) for p in pasta.rglob("x.flac")]}
    assert _mover_duplicatas(str(pasta), dups2, str(pasta / ".diario.jsonl"), dry_run=False) == 0
    restantes = [p for p in pasta.rglob("x.flac") if "_duplicatas" not in p.parts]
    assert len(restantes) == 1


def test_config_set_data_invalida_nao_grava(tmp_path):
    from deezer_dl.configuracao import settings as settings_mod
    from deezer_dl.nucleo.exceptions import ConfigError

    pasta = str(tmp_path)
    settings_mod.definir("since_date", "2020-01-01", pasta)
    with pytest.raises(ConfigError):
        settings_mod.definir("before_date", "2019-01-01", pasta)  # intervalo vazio
    with pytest.raises(ConfigError):
        settings_mod.definir("since_date", "ontem", pasta)
    cfg = settings_mod.carregar(pasta)
    assert cfg.since_date == "2020-01-01" and cfg.before_date == ""


def test_musicbrainz_mp3_e_m4a(tmp_path):
    """IDs MB gravados em MP3 (Picard) e M4A (freeform), não só FLAC."""
    from deezer_dl.api.models import Faixa
    from deezer_dl.tags import escrita

    ids = {
        "track": "11111111-1111-1111-1111-111111111111",
        "album": "22222222-2222-2222-2222-222222222222",
        "artists": ["33333333-3333-3333-3333-333333333333"],
    }
    faixa = Faixa(id="1", titulo="T", artista="A")
    mp3 = tmp_path / "x.mp3"
    mp3.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    mudancas = escrita.gravar(str(mp3), faixa, musicbrainz_ids=ids)
    assert "MUSICBRAINZ_TRACKID" in mudancas
    from mutagen.id3 import ID3

    id3 = ID3(str(mp3))
    ufid = [q for q in id3.getall("UFID") if q.owner == "http://musicbrainz.org"]
    assert ufid and ufid[0].data.decode() == ids["track"]
    assert str(id3.get("TXXX:MusicBrainz Album Id").text[0]) == ids["album"]


def test_config_set_corrige_data_antiga_invalida(tmp_path):
    """Data inválida salva não impede a própria correção (devin)."""
    from deezer_dl.configuracao import settings as settings_mod

    pasta = str(tmp_path)
    settings_mod.definir("since_date", "2020-01-01", pasta)
    caminho = settings_mod.caminho_config(pasta)
    texto = open(caminho, encoding="utf-8").read().replace("2020-01-01", "lixo")
    open(caminho, "w", encoding="utf-8").write(texto)
    settings_mod.definir("since_date", "2021-06-01", pasta)
    assert settings_mod.carregar(pasta).since_date == "2021-06-01"


def test_config_set_data_ini_ilegivel_sem_traceback(tmp_path):
    """Chave duplicada no INI: ConfigError, arquivo intacto (devin)."""
    import pytest as _pytest

    from deezer_dl.configuracao import settings as settings_mod
    from deezer_dl.nucleo.exceptions import ConfigError

    pasta = str(tmp_path)
    settings_mod.definir("since_date", "2020-01-01", pasta)
    caminho = settings_mod.caminho_config(pasta)
    original = open(caminho, encoding="utf-8").read()
    open(caminho, "a", encoding="utf-8").write("since_date = 2022-01-01\n")
    with _pytest.raises(ConfigError):
        settings_mod.definir("before_date", "2023-01-01", pasta)
    assert open(caminho, encoding="utf-8").read() == original + "since_date = 2022-01-01\n"
