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
    texto, sincronizada, bilingue, pares = gw.get_lyrics_graphql("123")
    assert sincronizada and bilingue
    assert texto == "[00:01.00]Hello\n[00:01.00]Olá\n[00:03.00]World"
    assert pares[0] == (1000, "Hello", "Olá")
    # JWT só no Authorization do pipe; ARL só no cookie do auth.
    pipe = [h for u, h in pedidos if "pipe.deezer.com" in u][0]
    assert pipe["authorization"] == "Bearer jwt-falso"
    assert "arl-falso" not in str(pipe)


def test_graphql_plana_nao_bloqueia_gateway_sincronizada(monkeypatch):
    from deezer_dl.api.cliente import ClienteDeezer

    cliente = object.__new__(ClienteDeezer)
    cliente._arl = "arl-falso"

    class Gateway:
        def get_lyrics_graphql(self, faixa_id):
            return "Verso plano", False, False, ()

        def get_lyrics(self, faixa_id):
            return "[00:12.00]Verso", True

    cliente._gateway = Gateway()
    assert cliente.buscar_letra_detalhada("1") == ("[00:12.00]Verso", True, False, ())


def test_capas_ordem_primeira_faixa_com_alias():
    buscadas = []

    class Cliente:
        def baixar_capa(self, url):
            buscadas.append(url)
            return url.encode()

    def faixa(fid, album, capa):
        return Faixa(id=fid, titulo=f"T{fid}", artista="Artista", album=album, capa_url=capa)

    faixas = [
        faixa("1", "A", ""),
        faixa("2", "B", "https://e-cdns-images.dzcdn.net/images/cover/bbb/1000x1000.jpg"),
        faixa("3", "A", "https://e-cdns-images.dzcdn.net/images/cover/aaa/1000x1000.jpg"),
    ]
    salvas = {}
    capas = capas_do_plano(Settings(cover_priority="deezer"), Cliente(), faixas, salvas=salvas)
    assert len(buscadas) == 2
    primeira = next(iter(salvas.values()))
    assert b"aaa" in primeira  # cover.jpg é do álbum A (1ª faixa)
    assert capas[chave_capa(faixas[0])][0] == primeira


def test_provedor_deezer_estruturada_ttml_traducao():
    from deezer_dl.letras.servico import MotorLetras

    motor = object.__new__(MotorLetras)
    motor.__dict__["_cache_nativa"] = {}

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra_detalhada(self, faixa_id):
            pares = tuple(
                (12000 + i * 2000, f"Hello world again {i}", f"Olá mundo outra vez eu e você {i}")
                for i in range(8)
            )
            texto = "\n".join(
                f"[00:{12 + i * 2:02d}.00]{original}\n[00:{12 + i * 2:02d}.00]{traducao}"
                for i, (_ms, original, traducao) in enumerate(pares)
            )
            return texto, True, True, pares

    motor.definir_nativa(Cliente(), "1")
    candidata = motor._provider_deezer(None)
    assert candidata.bilingual and candidata.translation_kind == "humana"
    assert candidata.estruturada is not None
    linha = candidata.estruturada.linhas[0]
    assert linha.texto.startswith("Hello world again") and "Olá mundo" in linha.traducao
    from ultra_core.letras.ttml import renderizar_ttml

    ttml = renderizar_ttml(candidata.estruturada)
    assert "Olá mundo outra vez" in ttml and "translat" in ttml.lower()
    assert candidata.estruturada.idioma_traducao == "pt"


def test_graphql_tempo_so_lrc_vira_ms():
    def handler(request):
        if "auth.deezer.com" in str(request.url):
            return httpx.Response(200, json={"jwt": "jwt-falso"})
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "text": "",
                            "synchronizedLines": [
                                {
                                    "line": "Um",
                                    "lineTranslated": "One",
                                    "lrcTimestamp": "[00:12.34]",
                                    "milliseconds": None,
                                    "duration": 0,
                                }
                            ],
                        }
                    }
                }
            },
        )

    gw = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler))
    _texto, _sinc, _bil, pares = gw.get_lyrics_graphql("1")
    assert pares == ((12340, "Um", "One"),)


def test_ttml_traducao_sem_idioma_preservada_sem_rotulo(tmp_path):
    from ultra_core.letras.engine import LyricsCandidate
    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra, renderizar_ttml

    from deezer_dl.letras.servico import MotorLetras

    estruturada = LetraEstruturada(
        linhas=(LinhaLetra(texto="Hello", inicio_ms=12000, traducao="Olá mundo outra vez"),),
        idioma_original="en",
        idioma_traducao="",
        tipo_traducao="humana",
    )
    assert "Olá" not in renderizar_ttml(estruturada)  # núcleo omite sem idioma
    audio = tmp_path / "faixa.flac"
    audio.write_bytes(b"fLaC")
    lado = tmp_path / "faixa.ttml"
    lado.write_text(renderizar_ttml(estruturada), encoding="utf-8")
    motor = object.__new__(MotorLetras)
    candidata = LyricsCandidate("[00:12.00]Hello", "Deezer", True, bilingual=True, estruturada=estruturada)
    motor._preservar_traducao_ttml(candidata, (str(audio), False, False, False, True, None))
    ttml = lado.read_text(encoding="utf-8")
    assert '<text for="L1">Olá mundo outra vez</text>' in ttml
    assert 'xml:lang="pt"' not in ttml  # sem idioma chutado
    assert '<ttm:translation type="subtitle" xml:lang=""' in ttml  # cancela herança en
