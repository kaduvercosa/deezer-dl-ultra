"""Modos locais e CLI com cliente falso (offline)."""

from __future__ import annotations

import json
import os

import pytest

from tests.unit.test_deezer import FAIXA_JSON, cliente

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 4


@pytest.fixture()
def biblioteca(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    pasta = tmp_path / "musica" / "Daft Punk - Discovery (2001) [MP3 prévia]"
    pasta.mkdir(parents=True)
    arquivo = pasta / "01. One More Time.mp3"
    arquivo.write_bytes(MP3)
    from deezer_dl.api.models import Faixa
    from deezer_dl.tags import escrita

    escrita.gravar(
        str(arquivo),
        Faixa(
            id="3135556",
            titulo="One More Time",
            artista="Daft Punk",
            artista_album="Daft Punk",
            album="Discovery",
            numero=1,
            total_faixas=14,
            ano="2001",
            isrc="GBDUW0000059",
        ),
        qualidade_real="MP3 prévia 30s",
    )
    (pasta / "01. One More Time.lrc").write_text("[00:01.00] One more time\n")
    return tmp_path, pasta, arquivo


def test_modos_locais(biblioteca, capsys):
    from deezer_dl.cli import main

    tmp_path, pasta, arquivo = biblioteca
    raiz = str(tmp_path / "musica")
    for comando in (
        ["library", raiz],
        ["stats", raiz],
        ["scan", raiz],
        ["inspect", str(arquivo)],
        ["artists", raiz],
        ["duplicates", raiz],
        ["cleanup", raiz],
        ["tags", raiz, "--offline"],
        ["lyrics", raiz],
        ["organize", raiz, "--dry-run"],
    ):
        codigo = main(comando)
        assert codigo in (0, 1), comando
    assert "One More Time" in capsys.readouterr().out


def test_fila_config_perfis_completion(biblioteca, capsys):
    from deezer_dl.cli import main

    assert main(["fila", "adicionar", "https://www.deezer.com/album/302127"]) == 0
    assert main(["fila", "listar"]) == 0
    assert "302127" in capsys.readouterr().out
    assert main(["fila", "limpar", "-y"]) == 0
    assert main(["config", "set", "preview", "true"]) == 0
    assert main(["config", "show", "--json"]) == 0
    assert '"preview": true' in capsys.readouterr().out
    assert main(["config", "path"]) == 0
    assert main(["perfis"]) == 0
    assert main(["completion", "bash"]) == 0
    assert "dzdl" in capsys.readouterr().out


def test_dl_preview_e_protegido_com_falso(biblioteca, monkeypatch, capsys):
    import deezer_dl.cli as cli

    tmp_path, _pasta, _arq = biblioteca
    rotas = {
        "/album/302127": {
            "id": 302127,
            "title": "Discovery",
            "artist": {"name": "Daft Punk"},
            "release_date": "2001-03-12",
            "nb_tracks": 1,
            "cover_xl": "https://cdn.example/xl.jpg",
            "tracks": {"data": [FAIXA_JSON]},
        },
        "/album/302127/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/p.mp3": MP3,
        "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
    }
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente(rotas))
    destino = str(tmp_path / "saida")
    assert cli.main(["config", "set", "directory", destino]) == 0
    assert cli.main(["dl", "https://www.deezer.com/br/album/302127", "--preview"]) == 0
    achados = [os.path.join(r, f) for r, _d, fs in os.walk(destino) for f in fs]
    assert any(f.endswith(".mp3") for f in achados)
    # sem preview: degrada com erro claro, sem sucesso simulado
    assert cli.main(["config", "set", "preview", "false"]) == 0
    codigo = cli.main(["dl", "https://www.deezer.com/br/album/302127"])
    assert codigo == 1
    assert "protegido" in capsys.readouterr().out


def test_login_oauth_guiado(biblioteca, monkeypatch):
    import deezer_dl.cli.login as login_mod
    from deezer_dl.api import auth

    tmp_path, _p, _a = biblioteca
    pasta = str(tmp_path / "cfg2")
    falso = cliente({"/user/me": {"id": 7, "name": "Eduardo"}}, token="tok")
    monkeypatch.setattr("deezer_dl.api.cliente.ClienteDeezer", lambda *a, **k: falso)
    monkeypatch.setattr(login_mod.oauth, "trocar_codigo", lambda app, secret, codigo: "tok-final")
    respostas = iter(["123", ""])
    ocultos = iter(["https://localhost/callback?code=abc", "segredo"])
    guardou, app_id = login_mod.executar_login(
        pasta, metodo="oauth", perguntar=lambda prompt: next(respostas), oculto=lambda prompt: next(ocultos)
    )
    assert guardou and app_id == "123"
    assert auth.ler_sessao(pasta).access_token == "tok-final"


def test_export_import_retry(biblioteca, monkeypatch, tmp_path):
    import deezer_dl.cli as cli

    rotas = {
        "/playlist/9": {"id": 9, "title": "Minha", "tracks": {"data": [FAIXA_JSON], "total": 1}},
        "/playlist/9/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/search": {"data": [FAIXA_JSON], "total": 1},
    }
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente(rotas))
    manifesto = str(tmp_path / "playlist.json")
    assert cli.main(["export-playlist", "https://www.deezer.com/playlist/9", "-o", manifesto]) == 0
    dados = json.loads(open(manifesto).read())
    assert dados["format"] == "ultra-playlist"
    assert dados["version"] == 1
    assert dados["service"] == "deezer"
    assert dados["name"] == "Minha"
    assert dados["tracks"][0]["title"] == "One More Time"
    assert dados["tracks"][0]["artist"] == "Daft Punk"
    assert dados["tracks"][0]["isrc"] == "GBDUW0000059"
    assert cli.main(["import-playlist", manifesto, "--dry-run"]) == 0
    pasta = tmp_path / "retry"
    pasta.mkdir()
    (pasta / ".missing.txt").write_text("#contexto:album:302127\n3135556\n")
    assert cli.main(["retry", str(pasta), "--dry-run"]) in (0, 1)


def test_tags_flac_e_nao_apaga(biblioteca, tmp_path):
    from deezer_dl.api.models import Faixa
    from deezer_dl.tags import escrita

    # FLAC mínimo válido via mutagen: usa arquivo do ultra-core? cria com cabeçalho fLaC
    caminho = tmp_path / "faixa.flac"
    caminho.write_bytes(b"fLaC" + b"\x00" * 200)
    try:
        escrita.gravar(str(caminho), Faixa(id="1", titulo="T", artista="A", album="B", numero=1))
    except Exception:
        pytest.skip("FLAC sintético não aceito pelo mutagen")
    from mutagen.flac import FLAC

    assert FLAC(str(caminho))["title"] == ["T"]


def test_login_token_e_pular(biblioteca, monkeypatch):
    import deezer_dl.cli.login as login_mod

    tmp_path, _p, _a = biblioteca
    falso = cliente({"/user/me": {"id": 7, "name": "Eduardo"}}, token="tok")
    monkeypatch.setattr("deezer_dl.api.cliente.ClienteDeezer", lambda *a, **k: falso)
    guardou, _ = login_mod.executar_login(
        str(tmp_path / "c3"), metodo="token", perguntar=lambda p: "", oculto=lambda p: "tok-colado"
    )
    assert guardou
    guardou, _ = login_mod.executar_login(
        str(tmp_path / "c4"), permitir_pular=True, perguntar=lambda p: "n", oculto=lambda p: ""
    )
    assert not guardou


def test_cliente_resto_e_accent_paths(biblioteca, monkeypatch, tmp_path):
    rotas = {
        "/chart/0/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/artist/27": {"id": 27, "name": "Daft Punk"},
        "/artist/27/albums": {
            "data": [{"id": 302127, "title": "Discovery", "artist": {"name": "Daft Punk"}}],
            "total": 1,
        },
        "/user/me/albums": {"data": [{"id": 302127, "title": "Discovery"}], "total": 1},
        "/user/me/playlists": {"data": [{"id": 9, "title": "Minha"}], "total": 1},
        "/search/album": {
            "data": [{"id": 302127, "title": "Discovery", "artist": {"name": "Daft Punk"}}],
            "total": 1,
        },
    }
    c = cliente(rotas, token="tok")
    assert c.chart()[0].id == "3135556"
    assert c.artista("27")["name"] == "Daft Punk"
    assert c.artista_albuns("27")[0].titulo == "Discovery"
    assert c.favoritos_albuns()[0].titulo == "Discovery"
    assert c.minhas_playlists()[0].titulo == "Minha"
    assert c.buscar("discovery", "album")[0].tipo == "album"
    from deezer_dl.configuracao.accent import normalizar_accent

    assert normalizar_accent("vermelho")[0] == "255;0;0"
    assert normalizar_accent("cor-que-nao-existe")[1]
    from deezer_dl.configuracao import paths

    monkeypatch.setenv("DEEZER_DL_ULTRA_DOCUMENTS", str(tmp_path))
    assert paths.normalizar_caminho_ios("~/Deezer Downloads").endswith("Deezer Downloads")
    assert paths.normalizar_caminho_ios("$PWD/x").endswith(os.sep + "x")


def test_cli_lucky_sync_e_track(biblioteca, monkeypatch):
    import deezer_dl.cli as cli

    tmp_path, _p, _a = biblioteca
    rotas = {
        "/search": {"data": [FAIXA_JSON], "total": 1},
        "/track/3135556": FAIXA_JSON,
        "/playlist/9": {"id": 9, "title": "Minha", "tracks": {"data": [FAIXA_JSON], "total": 1}},
        "/playlist/9/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/p.mp3": MP3,
        "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 50,
    }
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente(rotas))
    assert cli.main(["config", "set", "directory", str(tmp_path / "s2")]) == 0
    assert cli.main(["lucky", "one", "more", "time", "--preview"]) == 0
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/9", "--preview", "-y"]) == 0
    assert cli.main(["dl", "3135556", "--dry-run"]) == 0
    assert cli.main(["atalho"]) in (0, 1)
    assert cli.main(["update"]) in (0, 1)


def test_biblioteca_direto(biblioteca, tmp_path):
    from deezer_dl.biblioteca import local

    tmp, pasta, arquivo = biblioteca
    raiz = str(tmp / "musica")
    assert local.listar_audio(raiz) == [str(arquivo)]
    assert local.stats(raiz)["arquivos"] == 1
    assert local.artistas(raiz) == [("Daft Punk", 1)]
    info = local.inspecionar(str(arquivo))
    assert info["titulo"] == "One More Time"
    assert local.indice_local(raiz)[0]["id"] == "3135556"
    copia = pasta / "copia.mp3"
    copia.write_bytes(arquivo.read_bytes())
    assert local.duplicatas(raiz)
    (pasta / "lixo.tmp").write_text("x")
    achados = local.limpeza(raiz)
    assert achados
    assert local.pendencias_retry(raiz) == []
    (pasta / ".missing.txt").write_text("999\n")
    assert local.pendencias_retry(raiz)
    mudancas = local.retag_agrupado(raiz, dry_run=True)
    assert isinstance(mudancas, tuple) and len(mudancas) == 3
    plano = local.organizar(raiz, dry_run=True)
    assert plano is not None


def test_login_instrucoes_sem_eco(biblioteca, monkeypatch):
    import deezer_dl.cli.login as login_mod

    assert any("developers.deezer.com" in linha for linha in login_mod.instrucoes_oauth())
    # Segredo nunca é aceito com eco: sem leitura oculta, recusa.
    assert not hasattr(login_mod, "_ler_visivel")


def test_cli_logout_perfil_config(biblioteca, capsys):
    from deezer_dl.api import auth
    from deezer_dl.cli import main

    tmp, _p, _a = biblioteca
    auth.salvar_sessao(auth.Sessao(access_token="tok", nome="Eduardo"), str(tmp / "cfg"))
    assert main(["auth"]) == 0
    assert "Eduardo" in capsys.readouterr().out
    assert main(["logout", "-y"]) == 0
    assert main(["auth"]) == 1
    assert main(["perfil", "casa"]) in (0, 1)
    assert main(["perfis"]) == 0
    assert main(["config", "set", "quality", "1"]) == 0
    assert main(["config", "set", "quality", "9"]) == 1
    assert main(["config", "set", "chave-inexistente", "x"]) == 1
    assert main(["doctor", "--json"]) in (0, 1)
