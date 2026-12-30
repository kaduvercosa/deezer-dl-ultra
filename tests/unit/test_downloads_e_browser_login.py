"""Testes de criptografia BF_CBC_STRIPE, gateway, download completo e login no navegador."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import types
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest

from deezer_dl.api import auth, browser_login, gateway
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import criptografia
from deezer_dl.downloads.downloader import baixar_faixa
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError, StreamProtegidoError

MP3_SAMPLE = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20  # ~8340 bytes (> 1 stripe)


def _encrypt_stripe(dados: bytes, track_id: str) -> bytes:
    """Cifra dados com Blowfish-CBC em stripes BF_CBC_STRIPE (inverso exato)."""
    from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
    from cryptography.hazmat.primitives.ciphers import Cipher, modes

    chave = criptografia.gerar_chave_blowfish(track_id)
    out = bytearray()
    for offset in range(0, len(dados), criptografia.TAMANHO_STRIPE):
        stripe = dados[offset : offset + criptografia.TAMANHO_STRIPE]
        if len(stripe) >= criptografia.BLOCO_CRIPTO:
            enc = Cipher(Blowfish(chave), modes.CBC(criptografia.IV_DEEZER)).encryptor()
            bloco = enc.update(stripe[: criptografia.BLOCO_CRIPTO]) + enc.finalize()
            out.extend(bloco)
            out.extend(stripe[criptografia.BLOCO_CRIPTO :])
        else:
            out.extend(stripe)
    return bytes(out)


def test_gerar_chave_blowfish_e_roundtrip_multi_stripe():
    track_id = "3135556"
    digest = hashlib.md5(track_id.encode()).hexdigest().encode()
    esperada = bytes(digest[i] ^ digest[i + 16] ^ b"g4el58wc0zvf9na1"[i] for i in range(16))
    assert criptografia.gerar_chave_blowfish(track_id) == esperada
    assert criptografia.backend_disponivel() == "cryptography"

    # 2 stripes inteiros + cauda >= 2048 + cauda curta < 2048
    for tamanho in (
        criptografia.TAMANHO_STRIPE * 2 + 2500,
        criptografia.TAMANHO_STRIPE + 500,
        1000,
    ):
        original = os.urandom(tamanho)
        cifrado = _encrypt_stripe(original, track_id)
        if tamanho >= criptografia.BLOCO_CRIPTO:
            assert cifrado != original
        recuperado = criptografia.descriptografar_bytes(cifrado, track_id, remover_padding=False)
        assert recuperado == original


def test_remover_padding_inicial_preserva_mp4():
    assert criptografia.remover_padding_inicial(b"\x00\x00\x00\x00fLaCtest") == b"fLaCtest"
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x01" * 16
    assert criptografia.remover_padding_inicial(mp4) == mp4
    assert criptografia.remover_padding_inicial(b"") == b""


def test_criptografia_sem_backend_e_segredo_invalido(monkeypatch):
    monkeypatch.setenv(criptografia.ENV_STREAM_SECRET, "curto")
    with pytest.raises(StreamProtegidoError, match="16 bytes"):
        criptografia.gerar_chave_blowfish("123")
    monkeypatch.delenv(criptografia.ENV_STREAM_SECRET, raising=False)
    monkeypatch.setattr(criptografia, "_resolver_backend", lambda: ("", None))
    with pytest.raises(StreamProtegidoError, match="Blowfish"):
        criptografia.descriptografar_bloco(b"\x00" * 16, b"x" * 16)


def test_gateway_user_refresh_e_sem_vazamento():
    arl = "arl-super-secreto-123"
    licenca = "licenca-secreta-456"
    chamadas: list[str] = []
    precisa_renovar = True

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal precisa_renovar
        metodo = request.url.params.get("method", "")
        chamadas.append(metodo)
        assert request.headers.get("cookie") == f"arl={arl}"
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "tok-gw",
                        "USER": {
                            "USER_ID": 42,
                            "BLOG_NAME": "Eduardo",
                            "LOVEDTRACKS_ID": 999,
                            "OPTIONS": {
                                "license_token": licenca,
                                "web_hq": True,
                                "web_lossless": True,
                                "license_country": "BR",
                            },
                        },
                    },
                },
            )
        if metodo == "song.getData":
            if precisa_renovar:
                precisa_renovar = False
                return httpx.Response(
                    200, json={"error": {"VALID_TOKEN_REQUIRED": "Invalid CSRF"}, "results": {}}
                )
            assert request.url.params.get("api_token") == "tok-gw"
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "SNG_ID": "3135556",
                        "SNG_TITLE": "One More Time",
                        "ART_NAME": "Daft Punk",
                        "TRACK_TOKEN": "tt-1",
                        "FILESIZE_FLAC": "20000000",
                    },
                },
            )
        return httpx.Response(404)

    gw = gateway.ClienteGateway(arl, transporte=httpx.MockTransport(handler))
    usuario = gw.get_user_data()
    assert usuario.id == "42"
    assert usuario.can_stream_lossless is True
    assert arl not in repr(gw)
    assert licenca not in repr(usuario)
    assert arl not in repr(usuario)

    faixa = gw.get_track("3135556")
    assert faixa["SNG_ID"] == "3135556"
    assert chamadas.count("deezer.getUserData") == 2


def test_gateway_colecoes_discografia_e_lyrics():
    def handler(request: httpx.Request) -> httpx.Response:
        metodo = request.url.params.get("method", "")
        body = json.loads(request.read() or b"{}")
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "t",
                        "USER": {"USER_ID": 7, "BLOG_NAME": "K", "OPTIONS": {"license_token": "lt"}},
                    },
                },
            )
        if metodo == "song.getFavoriteIds":
            return httpx.Response(
                200, json={"error": [], "results": {"data": [{"SNG_ID": i} for i in range(1, 55)]}}
            )
        if metodo == "song.getListData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {"data": [{"SNG_ID": str(i), "SNG_TITLE": f"T{i}"} for i in body["SNG_IDS"]]},
                },
            )
        if metodo == "deezer.pageProfile":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {"TAB": {"playlists": {"data": [{"PLAYLIST_ID": 9, "TITLE": "Mix"}]}}},
                },
            )
        if metodo == "album.getDiscography":
            start = body.get("start", 0)
            if start == 0:
                return httpx.Response(
                    200, json={"error": [], "results": {"data": [{"ALB_ID": 1}], "total": 2}}
                )
            return httpx.Response(200, json={"error": [], "results": {"data": [{"ALB_ID": 2}], "total": 2}})
        if metodo == "song.getLyrics":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "LYRICS_SYNC_JSON": [
                            {"lrc_timestamp": "[00:01.00]", "line": "One more time"},
                        ]
                    },
                },
            )
        return httpx.Response(404)

    gw = gateway.ClienteGateway("arl-x", transporte=httpx.MockTransport(handler))
    fav_ids = gw.get_favorite_track_ids()
    assert len(fav_ids) == 54
    tracks = gw.get_tracks_by_ids(fav_ids)
    assert len(tracks) == 54
    assert gw.get_user_playlists()[0]["TITLE"] == "Mix"
    assert len(gw.get_artist_discography("27")) == 2
    letra, sync = gw.get_lyrics("3135556")
    assert sync is True and "[00:01.00]One more time" in letra


def test_gateway_resolve_stream_fallback_e_track_fallback():
    vistos: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.deezer.com":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "t",
                        "USER": {
                            "USER_ID": 1,
                            "BLOG_NAME": "U",
                            "OPTIONS": {"license_token": "lt", "web_hq": True, "web_lossless": False},
                        },
                    },
                },
            )
        body = json.loads(request.read())
        fmt = body["media"][0]["formats"][0]["format"]
        tt = body["track_tokens"][0]
        vistos.append((tt, fmt))
        if tt == "tt-fallback" and fmt == "MP3_320":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "media": [
                                {"format": fmt, "sources": [{"url": "https://cdn.dzcdn.net/mobile/1/ok"}]}
                            ]
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"data": [{"errors": [{"code": 2002}]}]})

    gw = gateway.ClienteGateway("arl-y", transporte=httpx.MockTransport(handler))
    track_data = {
        "SNG_ID": "100",
        "TRACK_TOKEN": "tt-main",
        "FALLBACK": {"SNG_ID": "200", "TRACK_TOKEN": "tt-fallback"},
    }
    url, fmt, ext, rotulo, efetivo = gw.resolve_stream_url(track_data, qualidade=2, allow_fallback=True)
    assert url.endswith("/ok")
    assert fmt == "MP3_320"
    assert ext == ".mp3"
    assert rotulo == "MP3 320 kbps"
    assert efetivo == "200"

    with pytest.raises(DeezerUltraError, match="FLAC"):
        gw.resolve_stream_url(track_data, qualidade=2, allow_fallback=False)


def test_download_completo_arl_descriptografa_e_ajusta_extensao(tmp_path):
    cifrado = _encrypt_stripe(MP3_SAMPLE, "3135556")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.deezer.com":
            metodo = request.url.params.get("method", "")
            if metodo == "deezer.getUserData":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "results": {
                            "checkForm": "t",
                            "USER": {
                                "USER_ID": 1,
                                "BLOG_NAME": "U",
                                "OPTIONS": {"license_token": "lt", "web_hq": True, "web_lossless": False},
                            },
                        },
                    },
                )
            if metodo == "song.getData":
                return httpx.Response(
                    200,
                    json={"error": [], "results": {"SNG_ID": "3135556", "TRACK_TOKEN": "tt-1"}},
                )
            if metodo == "song.getLyrics":
                return httpx.Response(
                    200,
                    json={"error": [], "results": {"LYRICS_TEXT": "Yeah one more time"}},
                )
        if request.url.host == "media.deezer.com":
            body = json.loads(request.read())
            fmt = body["media"][0]["formats"][0]["format"]
            if fmt == "MP3_320":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "media": [
                                    {
                                        "format": fmt,
                                        "sources": [{"url": "https://e-cdns-proxy-a.dzcdn.net/mobile/1/abc"}],
                                    }
                                ]
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"data": [{"errors": [{"code": 2002}]}]})
        if request.url.host == "e-cdns-proxy-a.dzcdn.net":
            return httpx.Response(200, content=cifrado)
        return httpx.Response(404)

    cliente = ClienteDeezer(arl="arl-valido", transporte=httpx.MockTransport(handler))
    settings = Settings(directory=str(tmp_path / "dl"), quality=2, allow_quality_fallback=True, lyrics=True)
    faixa = Faixa(
        id="3135556",
        titulo="One More Time",
        artista="Daft Punk",
        album="Discovery",
        numero=1,
    )
    resultado = baixar_faixa(settings, cliente, faixa, str(tmp_path / "dl"))
    assert resultado.caminho.endswith(".mp3")
    assert os.path.isfile(resultado.caminho)
    # Qualidade real sondada do arquivo (frame da amostra é 128 kbps),
    # nunca o tier pedido/entregue pela Media API como promessa.
    assert resultado.qualidade_real == "MP3 128 kbps"
    assert resultado.codec == "MP3"
    assert resultado.tier == "FLAC"

    # Re-download pula o arquivo existente
    de_novo = baixar_faixa(settings, cliente, faixa, str(tmp_path / "dl"))
    assert de_novo.pulada is True


def test_browser_login_playwright_mock(monkeypatch):
    estado: dict[str, Any] = {"polls": 0, "closed": False}

    class FakePage:
        def goto(self, url, **_kwargs):
            assert "deezer.com/login" in url

        def is_closed(self):
            return False

    class FakeContext:
        def new_page(self):
            return FakePage()

        def cookies(self, _urls):
            estado["polls"] += 1
            if estado["polls"] == 1:
                return [{"name": "arl", "value": "guest-invalido"}]
            return [{"name": "arl", "value": "arl-bom"}]

    class FakeBrowser:
        def new_context(self):
            return FakeContext()

        def is_connected(self):
            return True

        def close(self):
            estado["closed"] = True

    class FakeChromium:
        def launch(self, headless=False):
            assert headless is False
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    fake_sync = types.ModuleType("playwright.sync_api")
    fake_sync.sync_playwright = lambda: FakePlaywright()  # type: ignore[attr-defined]
    fake_pkg = types.ModuleType("playwright")
    monkeypatch.setitem(sys.modules, "playwright", fake_pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync)
    monkeypatch.setattr(browser_login.time, "sleep", lambda _s: None)

    def validador(valor: str) -> dict[str, Any]:
        if valor == "arl-bom":
            return {"id": "77", "name": "Kadu"}
        raise AuthError("inválido")

    arl, info = browser_login.capturar_arl_playwright(validador=validador, timeout=15)
    assert arl == "arl-bom"
    assert info["name"] == "Kadu"
    assert estado["closed"] is True

    with pytest.raises(AuthError, match="inválido"):
        browser_login.capturar_arl_playwright(navegador="opera")


def test_browser_login_cookie3_mock(monkeypatch):
    class FakeCookie:
        def __init__(self, name, value, domain):
            self.name = name
            self.value = value
            self.domain = domain

    fake_bc3 = types.ModuleType("browser_cookie3")
    fake_bc3.firefox = lambda domain_name="": [  # type: ignore[attr-defined]
        FakeCookie("arl", "outro", "example.com"),
        FakeCookie("arl", "arl-firefox", ".deezer.com"),
    ]
    monkeypatch.setitem(sys.modules, "browser_cookie3", fake_bc3)

    arl, nav, info = browser_login.capturar_arl_navegador_instalado(
        "firefox",
        validador=lambda v: {"id": "9", "name": "FF"} if v == "arl-firefox" else {},
    )
    assert arl == "arl-firefox"
    assert nav == "firefox"
    assert info["id"] == "9"


def test_browser_login_web_server_roundtrip():
    capturado: dict[str, Any] = {}
    url_pronta = threading.Event()
    url_holder: list[str] = []

    def on_status(msg: str) -> None:
        m = re.search(r"http://127\.0\.0\.1:\d+/", msg)
        if m:
            url_holder.append(m.group(0))
            url_pronta.set()

    def validador(v: str) -> dict[str, Any]:
        if v == "arl-web-ok":
            return {"id": "55", "name": "WebUser", "can_stream_lossless": True}
        raise AuthError("ARL recusado pelo teste")

    def runner() -> None:
        arl, info = browser_login.executar_login_web(
            porta=0,
            timeout=15,
            abrir_navegador=False,
            validador=validador,
            on_status=on_status,
        )
        capturado["arl"] = arl
        capturado["info"] = info

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    assert url_pronta.wait(timeout=5)
    base = url_holder[0]

    with httpx.Client(timeout=5) as c:
        page = c.get(base)
        assert page.status_code == 200
        assert "deezer.com/login" in page.text
        m = re.search(r'name="csrf" value="([^"]+)"', page.text)
        assert m
        csrf = m.group(1)

        # CSRF inválido -> 403
        bad_csrf = c.post(base + "salvar", content=urlencode({"csrf": "errado", "arl": "x"}))
        assert bad_csrf.status_code == 403

        # ARL inválido -> 401 e não ecoa o segredo
        bad_arl = c.post(base + "salvar", content=urlencode({"csrf": csrf, "arl": "arl-secreto-ruim"}))
        assert bad_arl.status_code == 401
        assert "arl-secreto-ruim" not in bad_arl.text

        # ARL válido -> 200 e conclui
        ok = c.post(base + "salvar", content=urlencode({"csrf": csrf, "arl": "arl-web-ok"}))
        assert ok.status_code == 200
        assert "WebUser" in ok.text
        assert "arl-web-ok" not in ok.text

    t.join(timeout=5)
    assert capturado["arl"] == "arl-web-ok"
    assert capturado["info"]["can_stream_lossless"] is True


def test_cli_cliente_arl_auth_e_doctor(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    import deezer_dl.cli as cli

    sessao = auth.Sessao(
        arl="arl-nao-pode-vazar",
        usuario_id="10",
        nome="Kadu",
        metodo="arl-browser",
        can_stream_hq=True,
        can_stream_lossless=True,
        country="BR",
    )
    auth.salvar_sessao(sessao, str(tmp_path))

    # _cliente agora propaga sessao.arl
    args = cli._parser().parse_args(["doctor"])
    c = cli._cliente(args, cli._settings(args))
    assert c.tem_arl is True

    # auth exibe plano e origem sem expor o ARL
    assert cli.main(["auth"]) == 0
    out = capsys.readouterr().out
    assert "Lossless (FLAC)" in out
    assert "Playwright" in out
    assert "BR" in out
    assert "arl-nao-pode-vazar" not in out

    # doctor --json reporta decrypt backend e plano da conta
    assert cli.main(["doctor", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    nomes = {item["nome"] for item in doc["itens"]}
    assert "Stream / Decrypt" in nomes
    assert "Login navegador" in nomes
    assert "Plano da conta" in nomes
