"""FLAC_24: pedido Hi-Res provado, ordem, token fresco e avisos.

Base: teste real de Eduardo em 2026-12-30 (conta Premium BR):
5/7 faixas confirmadas liberaram ``FLAC_24``, às vezes só pelo
token ``FALLBACK``; Takkra/Roni recusaram ``FLAC_24`` mas o
``FLAC`` entregue sondava 24-bit. Qualidade final é sempre a do
arquivo sondado, nunca o nome do formato.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from deezer_dl.api import gateway
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.cli import canario
from deezer_dl.configuracao.constants import DEFAULT_QUALITY
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import criptografia
from deezer_dl.downloads.downloader import _aviso_entrega, _reutilizavel
from deezer_dl.downloads.qualidade import aviso_fallback, formato_entregue_confere
from deezer_dl.nucleo.exceptions import DeezerUltraError


def _flac(bits: int, taxa: int) -> bytes:
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo) + b"\x00" * 9000


def _encrypt_stripe(dados: bytes, track_id: str) -> bytes:
    from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
    from cryptography.hazmat.primitives.ciphers import Cipher, modes

    chave = criptografia.gerar_chave_blowfish(track_id)
    out = bytearray()
    for offset in range(0, len(dados), criptografia.TAMANHO_STRIPE):
        stripe = dados[offset : offset + criptografia.TAMANHO_STRIPE]
        if len(stripe) >= criptografia.BLOCO_CRIPTO:
            enc = Cipher(Blowfish(chave), modes.CBC(criptografia.IV_DEEZER)).encryptor()
            out.extend(enc.update(stripe[: criptografia.BLOCO_CRIPTO]) + enc.finalize())
            out.extend(stripe[criptografia.BLOCO_CRIPTO :])
        else:
            out.extend(stripe)
    return bytes(out)


def _ok(formato: str, url: str = "https://cdn.dzcdn.net/mobile/1/ok") -> httpx.Response:
    return httpx.Response(
        200,
        json={"data": [{"media": [{"format": formato, "sources": [{"url": url}]}]}]},
    )


def _erro() -> httpx.Response:
    return httpx.Response(200, json={"data": [{"errors": [{"code": 2002}]}]})


def _gateway(respostas, vistos: list[tuple[str, str]]):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.deezer.com":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "tok",
                        "USER": {
                            "USER_ID": 42,
                            "OPTIONS": {
                                "license_token": "lt",
                                "license_country": "BR",
                                "web_hq": True,
                                "mobile_hq": True,
                                "web_lossless": True,
                                "mobile_lossless": True,
                            },
                        },
                    },
                },
            )
        body = json.loads(request.read())
        formato = body["media"][0]["formats"][0]["format"]
        token = body["track_tokens"][0]
        vistos.append((token, formato))
        return respostas(formato, token)

    gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
    gw.get_user_data()
    return gw


TRACK = {
    "SNG_ID": "100",
    "TRACK_TOKEN": "tt-main",
    "FILESIZE_FLAC_24": 0,
    "FALLBACK": {"SNG_ID": "200", "TRACK_TOKEN": "tt-sub", "FILESIZE_FLAC_24": 141280289},
}


def test_padrao_quality3_e_config_salvo_preservado(tmp_path):
    from deezer_dl.configuracao.settings import carregar

    assert DEFAULT_QUALITY == 3
    assert Settings(directory="/tmp/dl").quality == 3
    (tmp_path / "config.ini").write_text("[deezer-dl-ultra]\nquality = 2\n", encoding="utf-8")
    assert carregar(str(tmp_path), persistir=False).quality == 2


def test_flac24_substituta_vence_flac_principal():
    vistos: list[tuple[str, str]] = []

    def respostas(formato, token):
        if token == "tt-sub" and formato == "FLAC_24":
            return _ok(formato)
        if token == "tt-main" and formato == "FLAC":
            return _ok(formato)  # CD da principal não pode vencer
        return _erro()

    gw = _gateway(respostas, vistos)
    _url, formato, ext, _rotulo, efetiva = gw.resolve_stream_url(TRACK, 3, allow_fallback=True)
    assert (formato, ext, efetiva) == ("FLAC_24", ".flac", "200")
    assert vistos == [("tt-main", "FLAC_24"), ("tt-sub", "FLAC_24")]
    info = gw.ultima_resolucao_stream
    assert info["faixa_substituta"] is True
    assert info["filesize_flac_24"] == 0
    assert info["fallback_filesize_flac_24"] == 141280289


def test_flac24_substituta_mesmo_id_token_diferente():
    vistos: list[tuple[str, str]] = []
    gw = _gateway(
        lambda formato, token: _ok(formato) if token == "tt-sub" else _erro(),
        vistos,
    )
    track = {
        "SNG_ID": "100",
        "TRACK_TOKEN": "tt-main",
        "FALLBACK": {"SNG_ID": "100", "TRACK_TOKEN": "tt-sub"},
    }
    _url, formato, _ext, _rotulo, efetiva = gw.resolve_stream_url(track, 3, allow_fallback=True)
    assert formato == "FLAC_24" and efetiva == "100"
    # Mesmo ID: token alternativo, não troca de faixa.
    assert gw.ultima_resolucao_stream["faixa_substituta"] is False
    assert gw.ultima_resolucao_stream["token_alternativo"] is True
    assert vistos == [("tt-main", "FLAC_24"), ("tt-sub", "FLAC_24")]


def test_no_fallback_so_flac24():
    vistos: list[tuple[str, str]] = []
    gw = _gateway(lambda formato, token: _erro(), vistos)
    with pytest.raises(DeezerUltraError, match="FLAC_24"):
        gw.resolve_stream_url(TRACK, 3, allow_fallback=False)
    assert vistos == [("tt-main", "FLAC_24"), ("tt-sub", "FLAC_24")]


@pytest.mark.parametrize(
    ("qualidade", "primeiro"),
    [(0, "MP3_128"), (1, "MP3_320"), (2, "FLAC"), (3, "FLAC_24")],
)
def test_primeiro_formato_por_qualidade(qualidade, primeiro):
    vistos: list[tuple[str, str]] = []
    gw = _gateway(lambda formato, token: _ok(formato), vistos)
    gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, qualidade, allow_fallback=True)
    assert vistos == [("tt", primeiro)]


def test_resposta_rebaixada_recusada_e_fallback_registrado():
    vistos: list[tuple[str, str]] = []

    def respostas(formato, token):
        if formato == "FLAC_24":
            return _ok("FLAC")  # rebaixamento silencioso da API
        return _ok(formato)

    gw = _gateway(respostas, vistos)
    _url, formato, _ext, _rotulo, _efetiva = gw.resolve_stream_url(
        {"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=True
    )
    assert formato == "FLAC"
    tentativas = gw.ultima_resolucao_stream["tentativas_recusadas"]
    assert tentativas[0]["formato"] == "FLAC_24"
    assert "devolveu FLAC quando FLAC_24" in tentativas[0]["erro"]


def test_resposta_sem_formato_recusada():
    vistos: list[tuple[str, str]] = []

    def respostas(formato, token):
        if formato == "FLAC_24":
            return httpx.Response(
                200,
                json={"data": [{"media": [{"sources": [{"url": "https://cdn.dzcdn.net/x"}]}]}]},
            )
        return _ok(formato)

    gw = _gateway(respostas, vistos)
    _url, formato, *_resto = gw.resolve_stream_url(
        {"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=True
    )
    assert formato == "FLAC"
    assert "formato não informado" in gw.ultima_resolucao_stream["tentativas_recusadas"][0]["erro"]


def test_async_flac24_formato_por_fora_e_rebaixada():
    vistos: list[tuple[str, str]] = []

    def respostas(formato, token):
        if token == "tt-sub" and formato == "FLAC_24":
            return _ok("FLAC")  # rebaixada: recusa e segue p/ FLAC
        if formato == "FLAC":
            return _ok(formato)
        return _erro()

    gw = _gateway(respostas, vistos)

    async def rodar():
        return await gw.resolve_stream_url_async(TRACK, 3, allow_fallback=True)

    _url, formato, _ext, _rotulo, efetiva = asyncio.run(rodar())
    assert formato == "FLAC" and efetiva == "100"
    assert vistos[:3] == [("tt-main", "FLAC_24"), ("tt-sub", "FLAC_24"), ("tt-main", "FLAC")]


def test_filesize_flac24_parseado_principal_e_substituta():
    faixa = gateway.faixa_de_gw(
        {
            "SNG_ID": "1",
            "SNG_TITLE": "Um",
            "ART_NAME": "Artista",
            "FILESIZE_FLAC_24": "97991191",
            "FALLBACK": {"SNG_ID": "2", "FILESIZE_FLAC_24": 123},
        }
    )
    assert faixa.filesize_flac_24 == 97991191
    assert faixa.fallback_filesize_flac_24 == 123


def test_formato_entregue_confere_flac24():
    assert formato_entregue_confere(_flac(24, 96000), "FLAC_24")
    assert not formato_entregue_confere(b"<html>erro</html>", "FLAC_24")


def test_aviso_setinha_e_takkra_sem_aviso():
    aviso = aviso_fallback(3, "FLAC 16bit/44,1kHz", "FLAC", motivo="FLAC_24 recusado")
    assert "24b -> 16b" in aviso and "motivo: FLAC_24 recusado" in aviso
    assert aviso_fallback(3, "FLAC 24bit/44,1kHz", "FLAC") == ""

    class Cliente:
        ultimas_entregas_stream = {
            "1": {
                "formato_pedido": "FLAC_24",
                "formato_entregue": "FLAC",
                "faixa_original": "1",
                "faixa_efetiva": "1",
                "faixa_substituta": False,
                "tentativas_recusadas": [
                    {
                        "formato": "FLAC_24",
                        "faixa_id": "1",
                        "categoria": "causa não classificada pela resposta do Deezer",
                        "erro": "sem fonte",
                    }
                ],
            }
        }

    faixa = Faixa(id="1", titulo="Elements", artista="Takkra", album="Technicolor Talk")
    settings = Settings(directory="/tmp/dl", quality=3)
    assert _aviso_entrega(settings, Cliente(), faixa, "FLAC 24bit/44,1kHz", "FLAC") == ""


def test_existente_16_reutilizado_sem_force(tmp_path):
    caminho = tmp_path / "faixa.flac"
    caminho.write_bytes(_flac(16, 44100))
    settings = Settings(directory=str(tmp_path), quality=3, allow_quality_fallback=False, lyrics=False)
    assert _reutilizavel(settings, str(caminho)) is True


def _handler_cliente(vistos: list[tuple[str, str]], *, fresco: bool = True):
    cifrado = _encrypt_stripe(_flac(24, 96000), "100")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.deezer.com":
            metodo = request.url.params.get("method", "")
            if metodo == "deezer.getUserData":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "results": {
                            "checkForm": "tok",
                            "USER": {
                                "USER_ID": 42,
                                "OPTIONS": {
                                    "license_token": "lt",
                                    "license_country": "BR",
                                    "web_lossless": True,
                                    "mobile_lossless": True,
                                },
                            },
                        },
                    },
                )
            if metodo == "song.getData":
                vistos.append(("song.getData", ""))
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "results": {
                            "SNG_ID": "100",
                            "TRACK_TOKEN": "tt-fresco" if fresco else "tt-velho",
                            "FILESIZE_FLAC_24": 89138144,
                        },
                    },
                )
        if request.url.host == "media.deezer.com":
            body = json.loads(request.read())
            formato = body["media"][0]["formats"][0]["format"]
            token = body["track_tokens"][0]
            vistos.append((token, formato))
            if token == "tt-fresco" and formato == "FLAC_24":
                # URL sem dzcdn/mobile/media: cifrado vem do formato.
                return _ok(formato, url="https://cdn.exemplo/ok")
            return _erro()
        return httpx.Response(200, content=cifrado)

    return handler


def test_cliente_quality3_token_fresco_e_flac24_cifrado():
    vistos: list[tuple[str, str]] = []
    cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(_handler_cliente(vistos)))
    faixa = Faixa(
        id="100",
        titulo="Um",
        artista="Artista",
        album="Álbum",
        track_token="tt-velho",
    )
    audio, _rotulo, ext, codec = cliente.baixar_stream_completo(faixa, qualidade=3, allow_fallback=False)
    assert audio.startswith(b"fLaC") and ext == ".flac" and codec == "FLAC"
    assert vistos == [("song.getData", ""), ("tt-fresco", "FLAC_24")]
    assert cliente.ultimas_entregas_stream["100"]["filesize_flac_24"] == 89138144


def test_cliente_async_quality3_token_fresco_e_flac24_cifrado():
    vistos: list[tuple[str, str]] = []
    cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(_handler_cliente(vistos)))
    faixa = Faixa(id="100", titulo="Um", artista="Artista", album="Álbum", track_token="tt-velho")

    async def rodar():
        return await cliente.baixar_stream_completo_async(faixa, qualidade=3, allow_fallback=False)

    audio, _rotulo, ext, codec = asyncio.run(rodar())
    assert audio.startswith(b"fLaC") and ext == ".flac" and codec == "FLAC"
    assert vistos == [("song.getData", ""), ("tt-fresco", "FLAC_24")]


def test_canario_mostra_filesize_flac24_como_dica():
    class ClienteCanario:
        ultimos_headers_stream: dict[str, str] = {}
        ultimas_entregas_stream = {
            "1": {
                "formato_pedido": "FLAC_24",
                "formato_entregue": "FLAC_24",
                "faixa_original": "1",
                "faixa_efetiva": "1",
                "faixa_substituta": False,
                "filesize_flac_24": 89138144,
                "fallback_filesize_flac_24": 0,
                "tentativas_recusadas": [],
            }
        }

        def faixa(self, faixa_id):
            return Faixa(id=faixa_id, titulo="Um", artista="Artista", album="Álbum")

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            assert qualidade == 3
            return _flac(24, 96000), "FLAC Hi-Res", ".flac", "FLAC"

    estado = {
        "can_stream_hq": True,
        "can_stream_lossless": True,
        "can_stream_hires": None,
        "country": "BR",
        "offer_name": "",
        "plano": "Lossless (FLAC)",
    }
    relatorio = canario.executar_canario(ClienteCanario(), estado, "1")
    assert relatorio["formato_api_conhecido"] == "FLAC_24"
    assert relatorio["filesize_flac_24"] == 89138144
    assert relatorio["sucesso_hires"] is True
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "formato API: pedido FLAC_24 · entregue FLAC_24" in linhas
    assert "FILESIZE_FLAC_24 (dica, não promessa): principal 89138144" in linhas


def test_qualidade2_faixa_pedida_vence_substituta_superior() -> None:
    """Fora do Hi-Res, ordem atual: principal esgota formatos antes da substituta."""
    vistos: list[tuple[str, str]] = []

    def respostas(formato, token):
        if token == "tt-main" and formato == "MP3_320":
            return _ok(formato)
        if token == "tt-sub" and formato == "FLAC":
            return _ok(formato)
        return _erro()

    gw = _gateway(respostas, vistos)
    _url, formato, _ext, _rot, efetiva = gw.resolve_stream_url(TRACK, 2, allow_fallback=True)
    assert (formato, efetiva) == ("MP3_320", "100")
    assert vistos == [("tt-main", "FLAC"), ("tt-main", "MP3_320")]


def test_canario_token_alternativo_mesmo_id_confirma_hires() -> None:
    from deezer_dl.cli.canario import linhas_relatorio

    relatorio = {
        "faixa": "100",
        "formato_tentado": "FLAC_24",
        "formato_entregue": "FLAC",
        "token_alternativo": True,
        "faixa_substituta": False,
        "sondado": "FLAC 24/96",
        "assinatura": "fLaC",
        "bytes": 10,
        "hires_texto": "Hi-Res confirmado",
    }
    linhas = linhas_relatorio(relatorio)
    assert any("token alternativo da mesma faixa" in linha for linha in linhas)
    assert not any("faixa substituta" in linha for linha in linhas)
    assert not any("fallback (não é a qualidade pedida)" in linha for linha in linhas)
