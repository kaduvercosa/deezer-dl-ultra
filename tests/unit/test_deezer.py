"""Testes offline do deezer-dl-ultra (transporte falso, sem rede)."""

from __future__ import annotations

import asyncio
import json
import os

import httpx
import pytest

from deezer_dl.api import auth, oauth
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import eh_id, eh_link_curto, parse_referencia, resolver_referencia
from deezer_dl.configuracao import paths
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import (
    baixar_faixa,
    baixar_plano,
    gravar_capa_e_sentinela,
    nome_arquivo,
    planejar_album,
    planejar_playlist,
)
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError, StreamProtegidoError

FAIXA_JSON = {
    "id": 3135556,
    "title": "One More Time",
    "duration": 320,
    "explicit_lyrics": False,
    "preview": "https://cdn.example/p.mp3",
    "isrc": "GBDUW0000059",
    "bpm": 123,
    "artist": {"id": 27, "name": "Daft Punk"},
    "album": {"id": 302127, "title": "Discovery", "cover_xl": "https://cdn.example/xl.jpg"},
    "contributors": [{"name": "Daft Punk"}],
}


def transporte(rotas):
    def handler(request: httpx.Request) -> httpx.Response:
        caminho = request.url.path
        if caminho in rotas:
            valor = rotas[caminho]
            if isinstance(valor, bytes):
                return httpx.Response(200, content=valor)
            return httpx.Response(200, json=valor)
        return httpx.Response(
            200, json={"error": {"type": "DataException", "message": "no data", "code": 800}}
        )

    return httpx.MockTransport(handler)


def cliente(rotas, token=""):
    return ClienteDeezer(token, transporte=transporte(rotas))


def test_referencia():
    assert eh_id("302127") and not eh_id("B077FLX9ZQ")
    assert parse_referencia("https://www.deezer.com/br/album/302127").tipo == "album"
    assert parse_referencia("https://www.deezer.com/track/3135556").id == "3135556"
    url_redirecionada = (
        "https://www.deezer.com/br/track/4394711781"
        "?host=6997424323&utm_campaign=clipboard-generic&utm_source=user_sharing"
        "&utm_content=track-4394711781&deferredFl=1&universal_link=1"
    )
    ref = parse_referencia(url_redirecionada)
    assert ref.tipo == "track" and ref.id == "4394711781"
    assert parse_referencia("deezer.com/br/track/4394711781").id == "4394711781"
    assert parse_referencia("302127").tipo == ""
    assert eh_link_curto("https://link.deezer.com/s/35l002wjQRD8ptN2sW1aN")
    assert eh_link_curto("https://deezer.page.link/abc123")
    assert eh_link_curto("https://dzr.page.link/abc123")
    assert eh_link_curto("link.deezer.com/s/35l002wjQRD8ptN2sW1aN")
    assert not eh_link_curto(url_redirecionada)
    assert not eh_link_curto("302127")
    with pytest.raises(DeezerUltraError):
        parse_referencia("https://link.deezer.com/s/35l002wjQRD8ptN2sW1aN")
    with pytest.raises(DeezerUltraError):
        parse_referencia("https://example.com/x")


def test_resolver_referencia_link_curto():
    destino = (
        "https://www.deezer.com/br/track/4394711781"
        "?host=6997424323&utm_campaign=clipboard-generic&utm_source=user_sharing"
        "&utm_content=track-4394711781&deferredFl=1&universal_link=1"
    )

    def handler_ok(request: httpx.Request) -> httpx.Response:
        if request.url.host == "link.deezer.com":
            return httpx.Response(302, headers={"Location": destino})
        return httpx.Response(200, text="ok")

    ref = resolver_referencia(
        "https://link.deezer.com/s/35l002wjQRD8ptN2sW1aN",
        transporte=httpx.MockTransport(handler_ok),
    )
    assert ref.tipo == "track" and ref.id == "4394711781"

    def handler_sem_redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="ainda curto")

    with pytest.raises(DeezerUltraError):
        resolver_referencia(
            "https://link.deezer.com/s/35l002wjQRD8ptN2sW1aN",
            transporte=httpx.MockTransport(handler_sem_redirect),
        )

    def handler_erro(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede", request=request)

    with pytest.raises(DeezerUltraError):
        resolver_referencia(
            "https://link.deezer.com/s/35l002wjQRD8ptN2sW1aN",
            transporte=httpx.MockTransport(handler_erro),
        )


def test_formatar_qualidade_real(monkeypatch):
    from ultra_core.qualidade import QualidadeReal

    from deezer_dl.downloads import downloader

    monkeypatch.setattr(
        downloader,
        "sondar_qualidade",
        lambda _: QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100),
    )
    assert downloader._formatar_qualidade_real("a.flac", "FLAC") == "FLAC 16bit/44,1kHz"

    monkeypatch.setattr(
        downloader,
        "sondar_qualidade",
        lambda _: QualidadeReal(formato="FLAC", bits=24, taxa_hz=48000),
    )
    assert downloader._formatar_qualidade_real("b.flac", "FLAC") == "FLAC 24bit/48kHz"

    monkeypatch.setattr(
        downloader,
        "sondar_qualidade",
        lambda _: QualidadeReal(formato="MP3", bitrate_kbps=320),
    )
    assert downloader._formatar_qualidade_real("c.mp3", "MP3 320 kbps") == "MP3 320 kbps"

    monkeypatch.setattr(downloader, "sondar_qualidade", lambda _: None)
    assert downloader._formatar_qualidade_real("d.flac", "FLAC") == "FLAC"


def test_cliente_busca_e_album():
    c = cliente(
        {
            "/search": {"data": [FAIXA_JSON], "total": 1},
            "/album/302127": {
                "id": 302127,
                "title": "Discovery",
                "artist": {"name": "Daft Punk"},
                "release_date": "2001-03-12",
                "label": "Virgin",
                "genres": {"data": [{"name": "Electronic"}]},
                "cover_xl": "https://cdn.example/xl.jpg",
                "nb_tracks": 1,
                "tracks": {"data": [FAIXA_JSON]},
            },
            "/album/302127/tracks": {"data": [FAIXA_JSON], "total": 1},
        }
    )
    achados = c.buscar("daft punk")
    assert achados[0].titulo == "One More Time" and achados[0].tipo == "track"
    album = c.album("302127")
    assert album.titulo == "Discovery" and album.faixas[0].numero == 1
    assert album.faixas[0].preview_url.endswith("p.mp3")
    assert album.faixas[0].genero == "Electronic"


def test_cliente_conta_exige_token_e_usa_oauth():
    with pytest.raises(AuthError):
        cliente({}).favoritos_faixas()
    c = cliente(
        {"/user/me": {"id": 1, "name": "Eduardo"}, "/user/me/tracks": {"data": [FAIXA_JSON], "total": 1}},
        token="tok",
    )
    assert c.usuario()["name"] == "Eduardo"
    assert c.favoritos_faixas()[0].id == "3135556"


def test_oauth_url_codigo_e_troca():
    url = oauth.url_autorizacao("123", "https://localhost/callback")
    assert "app_id=123" in url and "perms=" in url
    assert oauth.extrair_codigo("https://localhost/callback?code=abc123") == "abc123"
    assert oauth.extrair_codigo(" abc123\n") == "abc123"
    token = oauth.trocar_codigo(
        "123",
        "segredo",
        "abc",
        transporte=transporte({"/oauth/access_token.php": {"access_token": "tok9"}}),
    )
    assert token == "tok9"


def test_auth_guardar_sem_expor(tmp_path):
    sessao = auth.Sessao(access_token="tok-secreto", app_id="1", nome="Eduardo")
    auth.salvar_sessao(sessao, str(tmp_path))
    assert auth.tem_login(str(tmp_path))
    estado = auth.estado_login(str(tmp_path))
    assert estado["logado"] and "tok-secreto" not in json.dumps(estado)
    if os.name == "posix":  # Windows: proteção é a ACL da pasta
        assert oct(os.stat(tmp_path / "credentials.json").st_mode)[-3:] == "600"
    auth.logout(str(tmp_path))
    assert not auth.tem_login(str(tmp_path))


def _settings(tmp_path, preview=False):
    s = Settings(directory=str(tmp_path / "downloads"), preview=preview)
    return s


def _faixa():
    return Faixa(
        id="3135556",
        titulo="One More Time",
        artista="Daft Punk",
        artista_album="Daft Punk",
        album="Discovery",
        numero=1,
        total_faixas=14,
        ano="2001",
        preview_url="https://cdn.example/p.mp3",
    )


def test_stream_protegido_degrada_claro(tmp_path):
    with pytest.raises(StreamProtegidoError, match="protegido"):
        baixar_faixa(_settings(tmp_path), cliente({}), _faixa(), str(tmp_path))


def test_preview_baixa_tageia_e_pula_existente(tmp_path):
    mp3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 4
    c = cliente({"/p.mp3": mp3})
    # baixar_bytes usa URL absoluta: transporte responde por caminho
    s = _settings(tmp_path, preview=True)
    resultado = baixar_faixa(s, c, _faixa(), str(tmp_path))
    assert resultado.caminho.endswith(".mp3") and os.path.isfile(resultado.caminho)
    assert resultado.qualidade_real.startswith("MP3 prévia 30s")  # probe real (kbps)
    de_novo = baixar_faixa(s, c, _faixa(), str(tmp_path))
    assert de_novo.pulada


def test_plano_sentinela_e_dry_run(tmp_path):
    s = _settings(tmp_path, preview=True)
    plano = planejar_album(s, cliente({}), [_faixa()])
    assert "MP3 prévia" in plano.pasta
    resultados = asyncio.run(baixar_plano(s, cliente({}), plano, dry_run=True))
    assert resultados[0].pulada and not os.path.exists(plano.pasta)
    plano2 = planejar_playlist(s, cliente({}), "Minha", [_faixa()])
    assert plano2.pasta.endswith("Minha")
    from deezer_dl.downloads.downloader import ResultadoItem

    gravar_capa_e_sentinela(
        s, plano, [ResultadoItem(faixa=_faixa(), erro="x")], None, contexto="album:302127"
    )
    sentinela = open(os.path.join(plano.pasta, ".missing.txt")).read()
    assert "3135556" in sentinela and "#contexto:album:302127" in sentinela
    gravar_capa_e_sentinela(s, plano, [ResultadoItem(faixa=_faixa())], None)
    assert not os.path.exists(os.path.join(plano.pasta, ".missing.txt"))


def test_nome_arquivo_e_settings(tmp_path, monkeypatch):
    assert nome_arquivo(_settings(tmp_path), _faixa()) == "01. One More Time"
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    settings_mod.definir("preview", "true", str(tmp_path))
    settings_mod.definir("accent_color", "red", str(tmp_path))
    lido = settings_mod.carregar(str(tmp_path))
    assert lido.preview is True and lido.accent_color == "255;0;0"
    with pytest.raises(DeezerUltraError):
        settings_mod.definir("quality", "9", str(tmp_path))


def test_paths_documents(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEZER_DL_ULTRA_DOCUMENTS", str(tmp_path))
    assert paths.pasta_documents() == str(tmp_path)
    assert paths.default_download_folder().endswith("Deezer Downloads")


def test_cli_superficie_e_degradacao(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    from deezer_dl.cli import main

    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert main([]) == 0
    assert "deezer-dl-ultra" in capsys.readouterr().out
    assert main(["doctor"]) == 0
    assert main(["config", "show"]) == 0
    assert main(["auth"]) == 1  # sem login, catálogo público ok
    with pytest.raises(SystemExit) as exc2:
        main(["comando-que-nao-existe"])
    assert exc2.value.code == 2
    import deezer_dl.cli as cli

    falso = cliente(
        {
            "/album/302127": {
                "id": 302127,
                "title": "Discovery",
                "artist": {"name": "Daft Punk"},
                "release_date": "2001-03-12",
                "nb_tracks": 1,
                "tracks": {"data": [FAIXA_JSON]},
            },
            "/album/302127/tracks": {"data": [FAIXA_JSON], "total": 1},
        }
    )
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: falso)
    assert main(["dl", "https://www.deezer.com/br/album/302127", "--dry-run"]) == 0
    assert main(["sync-favorites"]) == 1  # pede login, não simula
    saida = capsys.readouterr().out
    assert "login" in saida.lower()


def test_cli_search_preview_com_cliente_falso(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    import deezer_dl.cli as cli

    falso = cliente({"/search": {"data": [FAIXA_JSON], "total": 1}})
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: falso)
    assert cli.main(["search", "daft", "punk"]) == 0
    assert "One More Time" in capsys.readouterr().out


def test_assistente_nao_interativo(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    from deezer_dl.cli import assistente

    respostas = iter(["", "n", str(tmp_path / "dl"), "2", "", "", "", "n", "n", "s", "n", "n", "4", "s"])
    codigo = assistente.executar(
        str(tmp_path),
        perguntar=lambda prompt, padrao="": next(respostas, padrao),
    )
    assert codigo == 0
    assert (tmp_path / "config.ini").exists()


def test_validar_arl_usa_gateway_e_nao_expoe_credencial():
    arl = "credencial-teste-nao-real"
    observado = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observado["url"] = str(request.url)
        observado["cookie"] = request.headers.get("cookie", "")
        observado["body"] = request.read()
        return httpx.Response(
            200,
            json={"results": {"USER": {"USER_ID": 12345, "BLOG_NAME": "Conta de teste"}}},
        )

    c = ClienteDeezer(transporte=httpx.MockTransport(handler))
    usuario = c.validar_arl(arl)
    assert usuario == {"id": "12345", "name": "Conta de teste"}
    assert observado["cookie"] == f"arl={arl}"
    assert "deezer.getUserData" in observado["url"]
    assert arl not in repr(usuario)


def test_validar_arl_recusa_usuario_zero():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": {"USER": {"USER_ID": 0}}})

    with pytest.raises(AuthError, match="inválida ou expirada"):
        ClienteDeezer(transporte=httpx.MockTransport(handler)).validar_arl("arl-teste")


def test_sessao_arl_eh_guardada_como_login(tmp_path):
    sessao = auth.Sessao(arl="arl-secreto-de-teste", usuario_id="123", nome="Conta", metodo="arl")
    caminho = auth.salvar_sessao(sessao, str(tmp_path))
    recuperada = auth.ler_sessao(str(tmp_path))
    assert auth.tem_login(str(tmp_path))
    assert recuperada.arl == "arl-secreto-de-teste"
    assert auth.estado_login(str(tmp_path))["metodo"] == "arl"
    if os.name == "posix":
        assert os.stat(caminho).st_mode & 0o777 == 0o600
