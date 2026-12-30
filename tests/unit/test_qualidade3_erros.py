"""Qualidade 3: erro certo (entitlement/formato/DRM/região/fallback).

Sem falso sucesso: recusa da Media API mostra categoria e código,
fallback avisa com o motivo registrado, faixa substituta avisa,
FLAC até CD não vira Hi-Res e conteúdo que não é o formato
liberado não é gravado.
"""

from __future__ import annotations

import json
import os

import httpx
import pytest

from deezer_dl.api import gateway
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.cli import canario
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import criptografia
from deezer_dl.downloads.downloader import baixar_faixa
from deezer_dl.downloads.qualidade import aviso_fallback
from deezer_dl.nucleo.exceptions import DeezerUltraError, DownloadError

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20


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


def _gateway(respostas_midia, *, opcoes=None):
    """Gateway falso: ``respostas_midia(formato, token) -> httpx.Response``."""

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
                                "license_token": "lt-segredo",
                                "license_country": "BR",
                                "web_hq": True,
                                "mobile_hq": True,
                                "web_lossless": True,
                                "mobile_lossless": True,
                                **(opcoes or {}),
                            },
                        },
                    },
                },
            )
        body = json.loads(request.read())
        formato = body["media"][0]["formats"][0]["format"]
        token = body["track_tokens"][0]
        return respostas_midia(formato, token)

    gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
    gw.get_user_data()
    return gw


def _erro_midia(codigo, mensagem=""):
    erro = {"code": codigo}
    if mensagem:
        erro["message"] = mensagem
    return httpx.Response(200, json={"data": [{"errors": [erro]}]})


def _ok_midia(formato="FLAC"):
    return httpx.Response(
        200,
        json={
            "data": [
                {"media": [{"format": formato, "sources": [{"url": "https://cdn.dzcdn.net/mobile/1/ok"}]}]}
            ]
        },
    )


@pytest.mark.parametrize(
    ("mensagem", "categoria"),
    [
        ("This track is not available in your country", "região/direitos territoriais"),
        ("territory rights denied", "região/direitos territoriais"),
        ("subscription does not include lossless", "entitlement/plano da conta"),
        ("premium plan required", "entitlement/plano da conta"),
        ("format FLAC not available for this track", "formato indisponível para a faixa"),
        ("DRM protected content", "DRM/proteção"),
        ("license_token expired", "sessão/token"),
    ],
)
def test_qualidade3_erro_classificado_pela_resposta(mensagem, categoria):
    gw = _gateway(lambda formato, token: _erro_midia(2002, mensagem))
    with pytest.raises(DeezerUltraError) as excinfo:
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=True)
    texto = str(excinfo.value)
    assert "qualidade 3" in texto and "FLAC Hi-Res" in texto
    assert categoria in texto
    assert "código 2002" in texto
    assert "Fallback permitido foi tentado (FLAC_24 -> FLAC -> MP3_320 -> MP3_128)" in texto
    assert "Nada foi baixado nem gravado" in texto
    assert "lt-segredo" not in texto and "arl-teste" not in texto


def test_qualidade3_codigo_desconhecido_nao_inventa_entitlement():
    # Lossless provado False é contexto, não causa afirmada: código
    # pelado continua "causa não classificada".
    gw = _gateway(
        lambda formato, token: _erro_midia(2002),
        opcoes={"web_lossless": False, "mobile_lossless": False},
    )
    with pytest.raises(DeezerUltraError) as excinfo:
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=False)
    texto = str(excinfo.value)
    assert "causa não classificada pela resposta do Deezer" in texto
    assert "código 2002" in texto
    assert "entitlement provado: a conta não tem lossless confirmado" in texto
    assert "Fallback desligado (--no-fallback): formato menor não foi tentado" in texto
    assert "MP3_320 [" not in texto  # menor nem foi tentado


def test_qualidade3_http403_ambiguo_nao_afirma_causa():
    gw = _gateway(lambda formato, token: httpx.Response(403))
    with pytest.raises(DeezerUltraError) as excinfo:
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=True)
    texto = str(excinfo.value)
    assert "HTTP 403" in texto
    assert "entitlement, região ou licença/URL expirada; HTTP 403 não distingue" in texto


def test_qualidade3_sem_track_token_diz_formato_sem_inventar_regiao():
    gw = _gateway(lambda formato, token: _ok_midia())
    with pytest.raises(DeezerUltraError) as excinfo:
        gw.resolve_stream_url({"SNG_ID": "1"}, 3, allow_fallback=True)
    texto = str(excinfo.value)
    assert "TRACK_TOKEN" in texto
    assert "formato indisponível para a faixa" in texto
    assert "a resposta não diz" in texto


def test_erro_servidor_sanitizado_sem_url_nem_token():
    mensagem = "denied https://media.deezer.com/x?sig=segredo license_token=abc123"
    gw = _gateway(lambda formato, token: _erro_midia(9, mensagem))
    with pytest.raises(DeezerUltraError) as excinfo:
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, 3, allow_fallback=False)
    texto = str(excinfo.value)
    assert "segredo" not in texto and "abc123" not in texto
    assert "<url omitida>" in texto


def test_classificar_erro_stream_direto():
    assert gateway.classificar_erro_stream("", http_status=401) == "sessão/token"
    assert gateway.classificar_erro_stream("", http_status=429) == "limite de requisições"
    assert gateway.classificar_erro_stream("", http_status=503) == "servidor do Deezer"
    assert (
        gateway.classificar_erro_stream("erro qualquer") == "causa não classificada pela resposta do Deezer"
    )


def test_resolve_registra_faixa_substituta_e_tentativas():
    def respostas(formato, token):
        if token == "tt-sub" and formato == "FLAC":
            return _ok_midia(formato)
        return _erro_midia(2002, "not available in your country")

    gw = _gateway(respostas)
    _url, formato, _ext, _rotulo, efetiva = gw.resolve_stream_url(
        {
            "SNG_ID": "100",
            "TRACK_TOKEN": "tt-main",
            "FALLBACK": {"SNG_ID": "200", "TRACK_TOKEN": "tt-sub"},
        },
        3,
        allow_fallback=True,
    )
    assert formato == "FLAC" and efetiva == "200"
    info = gw.ultima_resolucao_stream
    assert info["faixa_substituta"] is True
    assert info["faixa_original"] == "100" and info["faixa_efetiva"] == "200"
    assert info["tentativas_recusadas"]
    assert info["tentativas_recusadas"][0]["categoria"] == "região/direitos territoriais"


def test_download_qualidade3_fallback_mp3_avisa_motivo_regiao(tmp_path):
    cifrado = _encrypt_stripe(MP3, "3135556")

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
                                    "web_hq": True,
                                    "web_lossless": True,
                                },
                            },
                        },
                    },
                )
            return httpx.Response(
                200, json={"error": [], "results": {"SNG_ID": "3135556", "TRACK_TOKEN": "tt"}}
            )
        if request.url.host == "media.deezer.com":
            body = json.loads(request.read())
            formato = body["media"][0]["formats"][0]["format"]
            if formato == "MP3_320":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "media": [
                                    {
                                        "format": formato,
                                        "sources": [{"url": "https://e-cdns-proxy-a.dzcdn.net/mobile/1/x"}],
                                    }
                                ]
                            }
                        ]
                    },
                )
            return _erro_midia(2002, "FLAC not available in your country")
        return httpx.Response(200, content=cifrado)

    cliente = ClienteDeezer(arl="arl-valido", transporte=httpx.MockTransport(handler))
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixa = Faixa(id="3135556", titulo="Um", artista="Artista", album="Álbum", numero=1)
    resultado = baixar_faixa(settings, cliente, faixa, str(tmp_path / "dl"))
    assert resultado.caminho.endswith(".mp3") and os.path.isfile(resultado.caminho)
    assert "fallback:" in resultado.aviso
    assert "região/direitos territoriais" in resultado.aviso
    assert "motivo: FLAC" in resultado.aviso
    assert "Hi-Res" in resultado.aviso  # pedido era o teto, não sucesso silencioso


def test_download_faixa_substituta_avisa_mesmo_em_hires(tmp_path):
    class ClienteSub:
        tem_arl = True
        ultimas_entregas_stream = {
            "1": {
                "formato_pedido": "FLAC",
                "formato_entregue": "FLAC",
                "faixa_original": "1",
                "faixa_efetiva": "2",
                "faixa_substituta": True,
                "tentativas_recusadas": [],
            }
        }

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return _flac(24, 192000), "FLAC", ".flac", "FLAC"

    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixa = Faixa(id="1", titulo="Um", artista="Artista", album="Álbum", numero=1)
    resultado = baixar_faixa(settings, ClienteSub(), faixa, str(tmp_path / "dl"))
    assert resultado.qualidade_real == "FLAC 24bit/192kHz"
    assert "faixa substituta entregue pelo Deezer" in resultado.aviso
    assert "pedida 1, entregue 2" in resultado.aviso


def test_download_conteudo_que_nao_e_formato_nao_grava(tmp_path):
    class ClienteLixo:
        tem_arl = True

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return b"<html>erro</html>" + b"\x00" * 9000, "FLAC", ".flac", "FLAC"

    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixa = Faixa(id="1", titulo="Um", artista="Artista", album="Álbum")
    with pytest.raises(DownloadError, match="formato entregue não confere"):
        baixar_faixa(settings, ClienteLixo(), faixa, str(tmp_path / "dl"))
    assert not list((tmp_path / "dl").rglob("*.flac"))


def test_cliente_assinatura_divergente_sem_falso_sucesso():
    cifrado = _encrypt_stripe(b"<html>erro</html>" + b"\x00" * 9000, "1")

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
                            "USER": {"USER_ID": 42, "OPTIONS": {"license_token": "lt"}},
                        },
                    },
                )
            return httpx.Response(200, json={"error": [], "results": {"SNG_ID": "1", "TRACK_TOKEN": "tt"}})
        if request.url.host == "media.deezer.com":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "media": [
                                {
                                    "format": "FLAC_24",
                                    "sources": [{"url": "https://e-cdns-proxy-a.dzcdn.net/mobile/1/x"}],
                                }
                            ]
                        }
                    ]
                },
            )
        return httpx.Response(200, content=cifrado, headers={"content-type": "text/html"})

    cliente = ClienteDeezer(arl="arl-valido", transporte=httpx.MockTransport(handler))
    faixa = Faixa(id="1", titulo="Um", artista="Artista", album="Álbum")
    with pytest.raises(DeezerUltraError, match="formato entregue não confere"):
        cliente.baixar_stream_completo(faixa, qualidade=3, allow_fallback=False)


def test_aviso_qualidade3_cd_e_desconhecida_sem_falso_sucesso():
    aviso_cd = aviso_fallback(3, "FLAC 16bit/44,1kHz", "FLAC")
    assert "sem Hi-Res provado" in aviso_cd
    assert "sem Hi-Res provado" in aviso_cd
    assert aviso_fallback(3, "FLAC 24bit/192kHz", "FLAC") == ""
    aviso_desc = aviso_fallback(3, "FLAC", "FLAC")
    # Rótulo FLAC sem bits/taxa = posto FLAC comum, abaixo do teto.
    assert "fallback:" in aviso_desc
    aviso_sem_prova = aviso_fallback(3, "qualidade desconhecida", "")
    assert "qualidade não provada" in aviso_sem_prova


def test_canario_fallback_regiao_nao_e_sucesso_hires():
    class ClienteCanario:
        ultimos_headers_stream: dict[str, str] = {}
        ultimas_entregas_stream = {
            "123": {
                "formato_pedido": "FLAC",
                "formato_entregue": "MP3_320",
                "faixa_original": "123",
                "faixa_efetiva": "123",
                "faixa_substituta": False,
                "tentativas_recusadas": [
                    {
                        "formato": "FLAC",
                        "faixa_id": "123",
                        "categoria": "região/direitos territoriais",
                        "erro": "código 2002: not available in your country",
                    }
                ],
            }
        }

        def faixa(self, faixa_id):
            return Faixa(id=faixa_id, titulo="Um", artista="Artista", album="Álbum")

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            assert qualidade == 3
            return MP3, "MP3 320 kbps", ".mp3", "MP3"

    estado = {
        "can_stream_hq": True,
        "can_stream_lossless": True,
        "can_stream_hires": None,
        "country": "BR",
        "offer_name": "",
        "plano": "Lossless (FLAC)",
    }
    relatorio = canario.executar_canario(ClienteCanario(), estado, "123")
    assert relatorio["ok"] is True  # diagnóstico rodou; Hi-Res é outra coisa
    assert relatorio["sucesso_hires"] is False
    assert "região/direitos territoriais" in str(relatorio["aviso"])
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "tentativas recusadas antes do fallback" in linhas
    assert "resultado: fallback (não é a qualidade pedida)" in linhas
