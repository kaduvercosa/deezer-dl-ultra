"""Capa por edição (devin #40) + letra GraphQL traduzida."""

from __future__ import annotations

import httpx

from deezer_dl.api.gateway import ClienteGateway
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.capa import capas_do_plano, chave_capa


def _faixa(fid, capa_url=""):
    return Faixa(id=fid, titulo=f"T{fid}", artista="Artista", album="Álbum", capa_url=capa_url)


def test_edicoes_homonimas_nao_compartilham_capa():
    a = _faixa("1", "https://e-cdns-images.dzcdn.net/images/cover/aaa/1000x1000-000000-80-0-0.jpg")
    b = _faixa("2", "https://e-cdns-images.dzcdn.net/images/cover/bbb/500x500-000000-80-0-0.jpg")
    a2 = _faixa("3", "https://e-cdns-images.dzcdn.net/images/cover/aaa/250x250-000000-80-0-0.jpg")
    assert chave_capa(a) == chave_capa(a2)  # mesma arte, outro tamanho
    assert chave_capa(a) != chave_capa(b)  # edição diferente


def test_playlist_primeira_sem_url_usa_segunda_uma_busca():
    buscadas = []

    class Cliente:
        def baixar_capa(self, url):
            buscadas.append(url)
            return b"jpeg"

    faixas = [
        _faixa("1", ""),
        _faixa("2", "https://e-cdns-images.dzcdn.net/images/cover/aaa/1000x1000.jpg"),
    ]
    settings = Settings(cover_priority="deezer")
    capas = capas_do_plano(settings, Cliente(), faixas)
    assert len(buscadas) == 1
    assert capas[chave_capa(faixas[0])][0] == b"jpeg"
    assert capas[chave_capa(faixas[1])][0] == b"jpeg"


def test_graphql_sincronizada_traduzida_sem_expor_segredo():
    pedidos = []

    def handler(request):
        pedidos.append((str(request.url), dict(request.headers)))
        if "auth.deezer.com" in str(request.url):
            return httpx.Response(200, json={"jwt": "jwt-falso"})
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "text": "Hello",
                            "synchronizedLines": [
                                {
                                    "line": "Hello",
                                    "lineTranslated": "Olá",
                                    "lrcTimestamp": "[00:01.00]",
                                    "milliseconds": 1000,
                                    "duration": 2000,
                                },
                                {
                                    "line": "World",
                                    "lineTranslated": "",
                                    "lrcTimestamp": "",
                                    "milliseconds": 3000,
                                    "duration": 2000,
                                },
                            ],
                        }
                    }
                }
            },
        )

    gw = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler))
    texto, sincronizada, bilingue = gw.get_lyrics_graphql("123")
    assert sincronizada and bilingue
    assert texto == "[00:01.00]Hello\n[00:01.00]Olá\n[00:03.00]World"
    # JWT só no Authorization do pipe; ARL só no cookie do auth.
    pipe = [h for u, h in pedidos if "pipe.deezer.com" in u][0]
    assert pipe["authorization"] == "Bearer jwt-falso"
    assert "arl-falso" not in str(pipe)
