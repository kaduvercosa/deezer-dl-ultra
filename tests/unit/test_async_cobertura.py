"""Cobertura real dos espelhos async: gateway, cliente público e verificação."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from deezer_dl.api import gateway
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.biblioteca import inspect_detalhe
from deezer_dl.downloads import verificacao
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
    "TRACK_TOKEN": "tt-1",
}

FAIXA_JSON = {
    "id": 3135556,
    "title": "One More Time",
    "duration": 320,
    "explicit_lyrics": False,
    "preview": "https://cdn.example/p.mp3",
    "isrc": "GBDUW0000059",
    "artist": {"id": 27, "name": "Daft Punk"},
    "album": {"id": 302127, "title": "Discovery", "cover_xl": "https://cdn.example/xl.jpg"},
}


def _handler_gateway(request: httpx.Request) -> httpx.Response:
    if request.url.host == "media.deezer.com":
        return httpx.Response(
            200,
            json={
                "data": [{"media": [{"format": "FLAC", "sources": [{"url": "https://cdn.example/x.flac"}]}]}]
            },
        )
    if request.url.host == "auth.deezer.com":
        return httpx.Response(200, json={"jwt": "jwt-teste"})
    if "graphql" in request.url.path or request.url.host == "pipe.deezer.com":
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "synchronizedLines": [
                                {
                                    "lrcTimestamp": "[00:01.00]",
                                    "line": "One more time",
                                    "lineTranslated": "Mais uma vez",
                                }
                            ]
                        }
                    }
                }
            },
        )
    metodo = request.url.params.get("method", "")
    corpo = json.loads(request.content or b"{}")
    resultados: dict[str, object] = {
        "deezer.getUserData": {
            "checkForm": "token-teste",
            "USER": {
                "USER_ID": "42",
                "BLOG_NAME": "Teste",
                "OPTIONS": {"license_token": "lt", "web_hq": True, "web_lossless": True},
            },
        },
        "song.getData": TRACK_GW,
        "deezer.pageSearch": {"TRACK": {"data": [TRACK_GW], "total": 1}},
        "deezer.pageAlbum": {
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
        "deezer.pageArtist": {"DATA": {"ART_ID": "27", "ART_NAME": "Daft Punk"}},
        "artist.getData": {"ART_ID": "27", "ART_NAME": "Daft Punk"},
        "song.getListByAlbum": {"data": [TRACK_GW]},
        "deezer.pagePlaylist": {
            "DATA": {"PLAYLIST_ID": "9", "TITLE": "Mix", "NB_SONG": 1},
            "SONGS": {"data": [TRACK_GW], "total": 1},
        },
        "playlist.getSongs": {"data": [TRACK_GW]},
        "song.getFavoriteIds": {"data": [{"SNG_ID": "3135556"}]},
        "song.getLyrics": {"LYRICS_SYNC_JSON": [{"lrc_timestamp": "[00:01.00]", "line": "One more time"}]},
    }
    if metodo == "deezer.pageProfile":
        aba = corpo.get("tab", "playlists")
        dados = {
            "playlists": [{"PLAYLIST_ID": 9, "TITLE": "Mix"}],
            "albums": [{"ALB_ID": "302127", "ALB_TITLE": "Discovery", "ART_NAME": "Daft Punk"}],
            "artists": [{"ART_ID": "27", "ART_NAME": "Daft Punk"}],
            "tracks": [TRACK_GW],
        }.get(aba, [])
        return httpx.Response(200, json={"error": [], "results": {"TAB": {aba: {"data": dados}}}})
    if metodo == "song.getListData":
        return httpx.Response(
            200,
            json={
                "error": [],
                "results": {
                    "data": [{"SNG_ID": str(i), "SNG_TITLE": f"T{i}"} for i in corpo.get("SNG_IDS", [])]
                },
            },
        )
    if metodo == "album.getDiscography":
        inicio = corpo.get("start", 0)
        dados = [{"ALB_ID": 1}] if inicio == 0 else [{"ALB_ID": 2}]
        return httpx.Response(200, json={"error": [], "results": {"data": dados, "total": 2}})
    if metodo in resultados:
        return httpx.Response(200, json={"error": [], "results": resultados[metodo]})
    return httpx.Response(200, json={"error": {"GATEWAY_ERROR": metodo}, "results": {}})


def test_gateway_async_catalogo_conta_e_letra():
    async def rodar():
        gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(_handler_gateway))
        usuario = await gw.get_user_data_async()
        assert usuario.id == "42"
        assert (await gw.get_track_async("3135556"))["SNG_ID"] == "3135556"
        assert (await gw.search_async("daft punk"))["TRACK"]["total"] == 1
        assert (await gw.get_album_page_async("302127"))["DATA"]["ALB_TITLE"] == "Discovery"
        assert (await gw.get_artist_page_async("27"))["DATA"]["ART_NAME"] == "Daft Punk"
        assert (await gw.get_artist_info_async("27"))["ART_NAME"] == "Daft Punk"
        assert len(await gw.get_album_tracks_async("302127")) == 1
        assert (await gw.get_playlist_info_async("9"))["DATA"]["TITLE"] == "Mix"
        assert len(await gw.get_playlist_tracks_async("9")) == 1
        assert (await gw.get_user_playlists_async())[0]["TITLE"] == "Mix"
        assert await gw.get_favorite_track_ids_async() == ["3135556"]
        assert len(await gw.get_tracks_by_ids_async(["1", "2"])) == 2
        assert len(await gw.get_artist_discography_async("27")) == 2
        assert len(await gw.get_profile_tab_async("albums")) == 1
        letra, sync = await gw.get_lyrics_async("3135556")
        assert sync and "One more time" in letra
        url = await gw.get_track_url_async("tt-1", "FLAC", faixa_id="3135556")
        assert url == "https://cdn.example/x.flac"
        resolvida = await gw.resolve_stream_url_async(TRACK_GW, qualidade=2, allow_fallback=True)
        assert resolvida[0] == "https://cdn.example/x.flac"
        assert isinstance(await gw.ultimas_tentativas_stream_async(), list)
        assert isinstance(await gw.ultima_resolucao_stream_async(), dict)

    asyncio.run(rodar())


def test_cliente_async_gateway_e_publica():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.deezer.com":
            caminho = request.url.path
            if caminho == "/search":
                return httpx.Response(200, json={"data": [FAIXA_JSON], "total": 1})
            if caminho == "/track/3135556":
                return httpx.Response(200, json=FAIXA_JSON)
            if caminho == "/album/302127":
                return httpx.Response(
                    200,
                    json={
                        "id": 302127,
                        "title": "Discovery",
                        "artist": {"id": 27, "name": "Daft Punk"},
                        "release_date": "2001-03-12",
                        "label": "Virgin",
                        "genres": {"data": [{"name": "Electronic"}]},
                        "cover_xl": "https://cdn.example/xl.jpg",
                        "nb_tracks": 1,
                        "tracks": {"data": [FAIXA_JSON]},
                    },
                )
            if caminho == "/album/302127/tracks":
                return httpx.Response(200, json={"data": [FAIXA_JSON], "total": 1})
            if caminho == "/artist/27":
                return httpx.Response(
                    200, json={"id": 27, "name": "Daft Punk", "picture_xl": "https://cdn.example/a.jpg"}
                )
            if caminho == "/artist/27/albums":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": 302127,
                                "title": "Discovery",
                                "artist": {"name": "Daft Punk"},
                                "cover_xl": "https://cdn.example/xl.jpg",
                            }
                        ],
                        "total": 1,
                    },
                )
            if caminho == "/playlist/9":
                return httpx.Response(
                    200,
                    json={
                        "id": 9,
                        "title": "Mix",
                        "creator": {"name": "Teste"},
                        "tracks": {"data": [FAIXA_JSON]},
                    },
                )
            if caminho == "/playlist/9/tracks":
                return httpx.Response(200, json={"data": [FAIXA_JSON], "total": 1})
            if caminho == "/chart/0/tracks":
                return httpx.Response(200, json={"data": [FAIXA_JSON], "total": 1})
            if caminho == "/user/me":
                return httpx.Response(200, json={"id": 1, "name": "Eduardo"})
            if caminho.startswith("/user/me/"):
                return httpx.Response(200, json={"data": [FAIXA_JSON], "total": 1})
            return httpx.Response(404, json={})
        if request.url.host == "cdn.example":
            return httpx.Response(200, content=b"bytes-teste")
        return _handler_gateway(request)

    async def rodar():
        cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(handler))
        assert (await cliente.buscar_async("daft punk"))[0].titulo == "One More Time"
        assert (await cliente.faixa_async("3135556")).titulo == "One More Time"
        assert (await cliente.album_async("302127")).titulo == "Discovery"
        assert (await cliente.album_info_async("302127")).titulo == "Discovery"
        assert len(await cliente.album_faixas_async("302127")) == 1
        assert (await cliente.artista_async("27"))["name"] == "Daft Punk"
        assert len(await cliente.artista_albuns_async("27")) >= 1
        assert (await cliente.playlist_async("9")).titulo == "Mix"
        assert len(await cliente.playlist_faixas_async("9")) == 1
        assert (await cliente.favoritos_albuns_async())[0].titulo == "Discovery"
        assert (await cliente.favoritos_artistas_async())[0].titulo == "Daft Punk"
        assert (await cliente.minhas_playlists_async())[0].titulo == "Mix"
        assert (await cliente.favoritos_faixas_async())[0].id == "3135556"
        assert await cliente.baixar_bytes_async("https://cdn.example/xl.jpg") == b"bytes-teste"
        assert await cliente.baixar_capa_async("https://cdn.example/xl.jpg") == b"bytes-teste"
        await cliente.fechar_async()

        publica = ClienteDeezer("tok", transporte=httpx.MockTransport(handler))
        assert (await publica.buscar_async("daft punk"))[0].titulo == "One More Time"
        assert (await publica.faixa_async("3135556")).titulo == "One More Time"
        assert (await publica.album_async("302127")).titulo == "Discovery"
        assert (await publica.artista_async("27"))["name"] == "Daft Punk"
        assert (await publica.playlist_async("9")).titulo == "Mix"
        assert (await publica.chart_async(1))[0].titulo == "One More Time"
        assert (await publica.usuario_async())["name"] == "Eduardo"
        assert (await publica.favoritos_faixas_async())[0].id == "3135556"
        await publica.fechar_async()

    asyncio.run(rodar())


def test_verificacao_async_sem_ffprobe(tmp_path, monkeypatch):
    arquivo = tmp_path / "faixa.flac"
    arquivo.write_bytes(b"fLaC" + b"\0" * 100)
    monkeypatch.setattr("shutil.which", lambda *_a, **_k: None)

    async def rodar():
        dados, _msg = await verificacao.sondar_ffprobe_async(str(arquivo))
        assert dados is None
        resultado = await verificacao.verificar_audio_async(str(arquivo))
        assert resultado is not None
        ok, _msg = await verificacao.decodificar_audio_async(str(arquivo))
        assert ok is not True
        assert await inspect_detalhe.integridade_volume_async(str(arquivo)) is not None

    asyncio.run(rodar())


def test_gateway_async_erro_e_prazo():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"GATEWAY_ERROR": "fora"}, "results": {}})

    async def rodar():
        gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
        with pytest.raises(DeezerUltraError):
            await gw.get_track_async("1")

    asyncio.run(rodar())
