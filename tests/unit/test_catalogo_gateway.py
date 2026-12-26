"""Catálogo substituível: gateway (ARL) primeiro, pública fallback."""

from __future__ import annotations

import json

import httpx
import pytest

from deezer_dl.api.cliente import ClienteDeezer, normalizar_catalog_provider
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.nucleo.exceptions import DeezerUltraError

TRACK_GW = {
    "SNG_ID": "3135556",
    "SNG_TITLE": "One More Time",
    "ART_NAME": "Daft Punk",
    "ART_ID": "27",
    "ALB_TITLE": "Discovery",
    "ALB_ID": "302127",
    "DURATION": "320",
    "ISRC": "GBDUW0000059",
    "ALB_PICTURE": "abc123",
    "TRACK_NUMBER": "1",
    "DISK_NUMBER": "1",
}


def _cliente(handler, **kwargs):
    return ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(handler), **kwargs)


def _handler(gateway_falha=False, publica_falha=False, chamadas=None):
    def handler(request: httpx.Request) -> httpx.Response:
        chamadas.append(str(request.url)) if chamadas is not None else None
        if request.url.host == "api.deezer.com":
            if publica_falha:
                return httpx.Response(410, json={})
            if request.url.path == "/track/3135556":
                return httpx.Response(
                    200,
                    json={
                        "id": 3135556,
                        "title": "One More Time (pública)",
                        "artist": {"id": 27, "name": "Daft Punk"},
                        "album": {"id": 302127, "title": "Discovery"},
                        "preview": "https://example.invalid/preview.mp3",
                    },
                )
            if request.url.path == "/search":
                return httpx.Response(
                    200,
                    json={"data": [{"id": 1, "title": "Pública", "artist": {"name": "X"}}]},
                )
            return httpx.Response(404, json={})
        metodo = request.url.params.get("method", "")
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "token-teste",
                        "USER": {"USER_ID": "42", "BLOG_NAME": "Teste", "OPTIONS": {}},
                    },
                },
            )
        if gateway_falha:
            return httpx.Response(200, json={"error": {"GATEWAY_ERROR": "indisponível"}, "results": {}})
        if metodo == "song.getData":
            return httpx.Response(200, json={"error": [], "results": TRACK_GW})
        if metodo == "deezer.pageSearch":
            corpo = json.loads(request.content or b"{}")
            assert corpo["query"] == "daft punk"
            return httpx.Response(
                200,
                json={"error": [], "results": {"TRACK": {"data": [TRACK_GW], "total": 1}}},
            )
        if metodo == "deezer.pageAlbum":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "DATA": {
                            "ALB_ID": "302127",
                            "ALB_TITLE": "Discovery",
                            "ART_NAME": "Daft Punk",
                            "ART_ID": "27",
                            "NB_SONG": 1,
                            "DIGITAL_RELEASE_DATE": "2001-03-12",
                            "ALB_PICTURE": "abc123",
                        },
                        "SONGS": {"data": [TRACK_GW], "total": 1},
                    },
                },
            )
        if metodo == "deezer.pageProfile":
            corpo = json.loads(request.content or b"{}")
            if corpo.get("tab") == "albums":
                dados = [{"ALB_ID": "302127", "ALB_TITLE": "Discovery", "ART_NAME": "Daft Punk"}]
            else:
                dados = [{"ART_ID": "27", "ART_NAME": "Daft Punk"}]
            return httpx.Response(
                200,
                json={"error": [], "results": {"TAB": {corpo.get("tab"): {"data": dados}}}},
            )
        return httpx.Response(200, json={"error": {"GATEWAY_ERROR": "método inesperado"}, "results": {}})

    return handler


def test_gateway_primeiro_publica_so_completa_metadados():
    chamadas: list[str] = []
    cliente = _cliente(_handler(chamadas=chamadas))
    faixa = cliente.faixa("3135556")
    assert faixa.titulo == "One More Time"
    assert cliente.ultima_fonte_catalogo == "gateway"
    # Faixa do gateway sem gênero/data/gravadora/UPC: pública só é
    # chamada p/ completar metadados do álbum, nunca p/ substituir
    # a faixa (handler devolve 404 e o gateway fica intacto).
    publicas = [url for url in chamadas if "api.deezer.com" in url]
    assert publicas and all("/album/302127" in url for url in publicas)


def test_busca_e_album_pelo_gateway():
    cliente = _cliente(_handler())
    assert cliente.buscar("daft punk")[0].titulo == "One More Time"
    album = cliente.album("302127")
    assert album.titulo == "Discovery"
    assert album.total_faixas == 1
    assert album.faixas[0].total_faixas == 1
    assert cliente.favoritos_albuns()[0].titulo == "Discovery"
    assert cliente.favoritos_artistas()[0].titulo == "Daft Punk"


def test_gateway_falha_cai_para_publica_com_motivo():
    cliente = _cliente(_handler(gateway_falha=True))
    faixa = cliente.faixa("3135556")
    assert faixa.titulo == "One More Time (pública)"
    assert cliente.ultima_fonte_catalogo == "publica"
    assert "gateway" in cliente.ultimo_fallback_catalogo


def test_sem_login_usa_publica_e_registra_motivo():
    cliente = ClienteDeezer(transporte=httpx.MockTransport(_handler()))
    assert cliente.faixa("3135556").titulo.endswith("(pública)")
    assert "sem login ARL" in cliente.ultimo_fallback_catalogo


def test_ordem_invertida_e_fonte_unica():
    cliente = _cliente(_handler(), catalog_provider="publica,gateway")
    assert cliente.faixa("3135556").titulo.endswith("(pública)")
    so_gateway = _cliente(_handler(gateway_falha=True), catalog_provider="gateway")
    with pytest.raises(DeezerUltraError, match="Gateway"):
        so_gateway.faixa("3135556")
    with pytest.raises(DeezerUltraError, match="chart sem rota"):
        _cliente(_handler(), catalog_provider="gateway").chart(1)


def test_duas_fontes_falham_erro_claro():
    cliente = _cliente(_handler(gateway_falha=True, publica_falha=True))
    with pytest.raises(DeezerUltraError, match="falhou nas fontes"):
        cliente.faixa("3135556")


def test_catalog_provider_config():
    assert normalizar_catalog_provider("gw, public") == "gateway,publica"
    assert settings_mod.normalizar_catalog_provider("publica") == "publica"
    with pytest.raises(DeezerUltraError):
        normalizar_catalog_provider("spotify")
    with pytest.raises(settings_mod.ConfigError):
        settings_mod.Settings(catalog_provider="spotify").validate()


def test_preview_com_arl_completa_url_na_publica():
    chamadas: list[str] = []
    cliente = _cliente(_handler(chamadas=chamadas))
    faixa = cliente.faixa("3135556")
    assert faixa.preview_url == ""
    cliente.baixar_bytes = lambda url: b"preview"  # type: ignore[method-assign]
    assert cliente.baixar_preview(faixa) == b"preview"
    assert faixa.preview_url.endswith("preview.mp3")
    assert "prévia" in cliente.ultimo_fallback_catalogo


def test_parcial_gateway_cai_para_publica_e_ep_completa():
    cliente = _cliente(_handler())
    # Playlist parcial no gateway -> erro p/ fallback, nunca parcial.
    cliente.gateway.get_playlist_info = lambda pid: {  # type: ignore[method-assign]
        "DATA": {"PLAYLIST_ID": pid, "TITLE": "P", "NB_SONG": 3},
        "SONGS": {"data": [TRACK_GW], "total": 3},
    }
    cliente.gateway.get_playlist_tracks = lambda pid: [TRACK_GW]  # type: ignore[method-assign]
    with pytest.raises(DeezerUltraError, match="parcial"):
        cliente._playlist_gateway("9")
    # EP: gateway sem record_type completa na pública.
    cliente.gateway.get_artist_discography = lambda aid: [  # type: ignore[method-assign]
        {"ALB_ID": "55", "ALB_TITLE": "EP X", "ART_NAME": "A"}
    ]
    from deezer_dl.api.models import ResultadoBusca

    cliente._artista_albuns_publico = lambda aid, limite=100, indice=0: [  # type: ignore[method-assign]
        ResultadoBusca(id="55", tipo="album", titulo="EP X", record_type="ep", total_faixas=4)
    ]
    albuns = cliente.artista_albuns("27")
    assert albuns[0].record_type == "ep"
    assert albuns[0].total_faixas == 4


def test_faixa_substituta_preservada():
    from deezer_dl.api.gateway import faixa_de_gw

    faixa = faixa_de_gw(
        {**TRACK_GW, "TRACK_TOKEN": "tok", "FALLBACK": {"SNG_ID": "999", "TRACK_TOKEN": "tok2"}}
    )
    assert faixa.fallback_id == "999"
    assert faixa.fallback_token == "tok2"


def test_parcial_publica_tambem_falha_claro():
    cliente = ClienteDeezer(transporte=httpx.MockTransport(_handler()))
    cliente._get = lambda path, params=None: {  # type: ignore[method-assign]
        "id": 9,
        "title": "P",
        "nb_tracks": 3,
        "creator": {"name": "X"},
    }
    cliente._paginas = lambda path, limite: [  # type: ignore[method-assign]
        {"id": 1, "title": "Uma", "artist": {"name": "A"}, "album": {"title": "B"}}
    ]
    with pytest.raises(DeezerUltraError, match="parcial na API pública"):
        cliente._playlist_publica("9")
