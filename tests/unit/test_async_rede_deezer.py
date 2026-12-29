"""Arquitetura async da rede/download do deezer (sem rede real)."""

from __future__ import annotations

import asyncio
import threading

import httpx
import pytest

from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.gateway import ClienteGateway
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.transferencia import (
    PoliticaTransferencia,
    TransferenciaCancelada,
    baixar_url_controlado_async,
)


def _rodar(coro):
    return asyncio.run(coro)


def test_transferencia_async_retoma_range_e_respeita_retry_after() -> None:
    pedidos: list[str] = []
    corpo = b"0123456789"

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request.headers.get("range", ""))
        if len(pedidos) == 1:
            return httpx.Response(
                206,
                content=corpo[:4],
                headers={"content-range": "bytes 0-3/10", "content-length": "4"},
            )
        if len(pedidos) == 2:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(
            206,
            content=corpo[4:],
            headers={"content-range": "bytes 4-9/10", "content-length": "6"},
        )

    eventos = []

    async def cenario() -> bytes:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as cliente:
            return await baixar_url_controlado_async(
                cliente,
                "https://cdn.exemplo/audio",
                limite_bytes=100,
                politica=PoliticaTransferencia(tentativas=4, espera_base_s=0),
                range_inicial=True,
                progresso=eventos.append,
            )

    assert _rodar(cenario()) == corpo
    assert pedidos == ["bytes=0-", "bytes=4-", "bytes=4-"]
    # 429 recuperado emite o sinal estruturado também no async.
    assert any(e.falha == "limite" and e.status_http == 429 for e in eventos)


def test_transferencia_async_cancelamento_evento_e_tarefa() -> None:
    async def cenario() -> None:
        evento = asyncio.Event()
        evento.set()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"x"))
        ) as cliente:
            with pytest.raises(TransferenciaCancelada):
                await baixar_url_controlado_async(
                    cliente,
                    "https://cdn.exemplo/audio",
                    limite_bytes=10,
                    cancelar=evento,
                )

    _rodar(cenario())


def test_cliente_publico_async_usa_asyncclient_e_limitador_async() -> None:
    vistos: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        vistos.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "id": 123,
                "title": "Faixa",
                "artist": {"id": 1, "name": "Artista"},
                "album": {"id": 2, "title": "Álbum"},
                "duration": 10,
            },
        )

    async def cenario() -> Faixa:
        cliente = ClienteDeezer(transporte=httpx.MockTransport(handler), catalog_provider="publica")
        try:
            return await cliente.faixa_async("123")
        finally:
            await cliente.fechar_async()

    faixa = _rodar(cenario())
    assert faixa.titulo == "Faixa"
    assert vistos and vistos[0] == "/track/123"


def test_gateway_async_letra_graphql_com_idioma_e_prazo() -> None:
    idiomas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "auth.deezer.com" in str(request.url):
            return httpx.Response(200, json={"jwt": "jwt-curto"})
        idiomas.append(request.headers.get("accept-language", ""))
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "text": "linha",
                            "synchronizedLines": [
                                {
                                    "line": "hello",
                                    "lineTranslated": "olá",
                                    "lrcTimestamp": "[00:01.00]",
                                    "milliseconds": 1000,
                                    "duration": 1000,
                                }
                            ],
                        }
                    }
                }
            },
        )

    async def cenario():
        gateway = ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
        return await gateway.get_lyrics_graphql_async("123", idioma="pt", prazo_s=5)

    texto, sincronizada, bilingue, pares = _rodar(cenario())
    assert sincronizada and bilingue
    assert "hello" in texto and "olá" in texto
    assert pares[0][1:] == ("hello", "olá")
    assert idiomas == ["pt-BR"]


def test_baixar_plano_nao_manda_faixa_inteira_para_thread(tmp_path, monkeypatch) -> None:
    fio_laco = threading.get_ident()
    fios: dict[str, int] = {}

    async def baixar_faixa_async_fake(settings, cliente, faixa, pasta, **_kw):
        fios["faixa"] = threading.get_ident()
        return downloader.ResultadoItem(faixa=faixa, caminho=str(tmp_path / "a.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", baixar_faixa_async_fake)
    faixa = Faixa(id="1", titulo="T", artista="A", album="Álbum")
    plano = downloader.PlanoLote(pasta=str(tmp_path), faixas=[faixa], destinos={0: str(tmp_path / "a.flac")})
    settings = Settings(directory=str(tmp_path), lyrics=False, max_workers=1)

    resultados = _rodar(downloader.baixar_plano(settings, object(), plano))

    assert resultados[0].caminho.endswith("a.flac")
    assert fios["faixa"] == fio_laco


def test_sobrescrita_sync_vence_async_herdado() -> None:
    """Dublê que sobrescreve só o sync não é contornado pelo async."""

    class Base:
        def baixar_preview(self, faixa):
            return b"base"

        async def baixar_preview_async(self, faixa, **_kw):
            return b"async"

    class Duble(Base):
        def baixar_preview(self, faixa):
            raise RuntimeError("prévia indisponível")

    faixa = Faixa(id="1", titulo="T", artista="A", album="Álbum")
    with pytest.raises(RuntimeError, match="prévia indisponível"):
        _rodar(
            downloader._chamar_com_progresso_async(
                Duble(), "baixar_preview", faixa, progresso=None, cancelar=None
            )
        )
    # Sem sobrescrita, o async da base continua sendo o caminho.
    assert (
        _rodar(
            downloader._chamar_com_progresso_async(
                Base(), "baixar_preview", faixa, progresso=None, cancelar=None
            )
        )
        == b"async"
    )
