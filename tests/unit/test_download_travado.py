"""Download travado em "Baixando": controle profissional da transferência.

Regressão determinística, sem rede real: transporte falso + relógio/
sono/sorteio injetados. Servidor que aceita e pinga, parcial que
para, 429/5xx, conexão que cai, URL expirada e cancelamento nunca
congelam a faixa nem o lote, e parcial nunca vira arquivo pronto.
"""

from __future__ import annotations

import asyncio
import gzip
import os
import threading

import httpx
import pytest

from deezer_dl.api.gateway import ClienteGateway, UsuarioGateway
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.transferencia import (
    ErroTransferencia,
    PoliticaTransferencia,
    ProgressoTransferencia,
    TransferenciaCancelada,
    baixar_url_controlado,
    formatar_progresso,
)

pytestmark = pytest.mark.unit

_CORPO = b"x" * 100_000


class _Relogio:
    def __init__(self) -> None:
        self.t = 0.0
        self.sonos: list[float] = []

    def __call__(self) -> float:
        return self.t

    def dormir(self, segundos: float) -> None:
        self.sonos.append(segundos)
        self.t += segundos


def _baixar(handler, *, relogio=None, politica=None, **kwargs):
    relogio = relogio or _Relogio()
    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        return baixar_url_controlado(
            cliente,
            "https://cdn.exemplo/audio.bin?sig=segredo",
            limite_bytes=10 * 1024 * 1024,
            politica=politica or PoliticaTransferencia(),
            relogio=relogio,
            dormir=relogio.dormir,
            sorteio=lambda _a, _b: 0.0,
            **kwargs,
        )
    finally:
        cliente.close()


def _resposta_parcial(request: httpx.Request, corpo: bytes = _CORPO) -> httpx.Response:
    """Honra Range como um CDN de verdade (206 + Content-Range)."""
    faixa = request.headers.get("range", "")
    if faixa.startswith("bytes="):
        inicio = int(faixa.removeprefix("bytes=").rstrip("-"))
        resto = corpo[inicio:]
        return httpx.Response(
            206,
            headers={
                "content-range": f"bytes {inicio}-{len(corpo) - 1}/{len(corpo)}",
                "content-length": str(len(resto)),
            },
            content=resto,
        )
    return httpx.Response(200, headers={"content-length": str(len(corpo))}, content=corpo)


class _Pingando(httpx.SyncByteStream):
    """Aceita e pinga: 1 KiB a cada 10 s do relógio falso."""

    def __init__(self, relogio: _Relogio) -> None:
        self._relogio = relogio

    def __iter__(self):
        for _ in range(200):
            self._relogio.t += 10.0
            yield b"x" * 1024


def test_pingando_aborta_por_stall_e_retoma_com_range():
    relogio = _Relogio()
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(
                200,
                headers={"content-length": str(len(_CORPO))},
                stream=_Pingando(relogio),
            )
        return _resposta_parcial(request)

    eventos: list[ProgressoTransferencia] = []
    dados = _baixar(handler, relogio=relogio, progresso=eventos.append)
    assert dados == _CORPO
    assert len(pedidos) == 2
    # Retomou de onde o stall parou, não do zero.
    assert pedidos[1].headers["range"].startswith("bytes=")
    assert int(pedidos[1].headers["range"].removeprefix("bytes=").rstrip("-")) > 0
    assert any(e.estado == "aguardando" and "pingando" in e.motivo for e in eventos)
    assert eventos[-1].estado == "concluido"


def test_parcial_que_para_nunca_e_aceito_como_completo():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            # Corpo termina antes do declarado (10 de 1000 bytes).
            return httpx.Response(200, headers={"content-length": "1000"}, content=b"x" * 10)
        return _resposta_parcial(request, b"x" * 1000)

    assert _baixar(handler) == b"x" * 1000
    assert pedidos[1].headers["range"] == "bytes=10-"


def test_range_ignorado_reinicia_do_zero_com_o_corpo_recebido():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(503, content=b"erro")
        if len(pedidos) == 2:
            return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, content=_CORPO[:5000])
        # Servidor ignora o Range e manda o corpo inteiro de novo.
        return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, content=_CORPO)

    assert _baixar(handler) == _CORPO
    assert pedidos[2].headers["range"] == "bytes=5000-"


def test_429_respeita_retry_after_e_progresso_avisa_espera():
    relogio = _Relogio()
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos == 1:
            return httpx.Response(429, headers={"retry-after": "7"}, content=b"limite")
        return _resposta_parcial(request)

    eventos: list[ProgressoTransferencia] = []
    assert _baixar(handler, relogio=relogio, progresso=eventos.append) == _CORPO
    assert sum(relogio.sonos) >= 7  # esperou o Retry-After, em fatias
    aguardando = [e for e in eventos if e.estado == "aguardando"]
    assert aguardando and "HTTP 429" in aguardando[0].motivo
    assert aguardando[0].tentativa == 2


def test_5xx_esgota_tentativas_com_erro_classificado_e_sem_url():
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        return httpx.Response(503, content=b"erro")

    with pytest.raises(ErroTransferencia) as excinfo:
        _baixar(handler)
    assert pedidos == 4
    assert excinfo.value.categoria == "servidor"
    assert excinfo.value.tentativas == 4
    assert "segredo" not in str(excinfo.value)
    assert "cdn.exemplo" not in str(excinfo.value)


def test_404_definitivo_nao_repete():
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        return httpx.Response(404, content=b"nada")

    with pytest.raises(ErroTransferencia) as excinfo:
        _baixar(handler)
    assert pedidos == 1
    assert excinfo.value.categoria == "acesso"


class _CaiNoMeio(httpx.SyncByteStream):
    def __iter__(self):
        yield b"x" * 4000
        raise httpx.RemoteProtocolError("conexão caiu")


def test_conexao_que_cai_no_meio_retoma():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, stream=_CaiNoMeio())
        return _resposta_parcial(request)

    assert _baixar(handler) == _CORPO
    assert pedidos[1].headers["range"] == "bytes=4000-"


def test_timeout_de_leitura_repete_e_timeout_e_por_fase():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            raise httpx.ReadTimeout("sem dados", request=request)
        return _resposta_parcial(request)

    assert _baixar(handler) == _CORPO
    timeout = pedidos[0].extensions["timeout"]
    assert timeout["connect"] == 10.0
    assert timeout["read"] == 20.0  # stall sem bytes: 20 s, não 120 s
    assert timeout["pool"] == 10.0


def test_url_expirada_renova_e_conteudo_novo_descarta_parcial():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, content=_CORPO[:3000])
        if len(pedidos) == 2:
            return httpx.Response(403, content=b"expirada")
        return _resposta_parcial(request)

    renovacoes: list[tuple[int, str]] = []

    def renovar(tentativa: int, categoria: str):
        renovacoes.append((tentativa, categoria))
        if categoria != "acesso":
            return None
        # Formato/faixa renovados são outro conteúdo: parcial fora.
        return "https://cdn.exemplo/audio2.bin?sig=nova", "MP3_320:999"

    assert _baixar(handler, renovar_url=renovar) == _CORPO
    assert renovacoes[-1][1] == "acesso"
    assert "range" not in pedidos[2].headers  # recomeçou limpo
    assert "audio2.bin" in str(pedidos[2].url)


def test_cancelamento_durante_espera_e_no_meio_do_corpo():
    cancelar = threading.Event()
    relogio = _Relogio()

    def dormir_cancelando(segundos: float) -> None:
        relogio.dormir(segundos)
        cancelar.set()

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "30"}, content=b"limite")

    cliente = httpx.Client(transport=httpx.MockTransport(handler_429))
    try:
        with pytest.raises(TransferenciaCancelada):
            baixar_url_controlado(
                cliente,
                "https://cdn.exemplo/audio.bin",
                limite_bytes=1024,
                cancelar=cancelar,
                relogio=relogio,
                dormir=dormir_cancelando,
                sorteio=lambda _a, _b: 0.0,
            )
    finally:
        cliente.close()
    assert relogio.t < 30  # não esperou o Retry-After inteiro

    cancelar2 = threading.Event()

    def progresso_cancela(_prog: ProgressoTransferencia) -> None:
        cancelar2.set()

    with pytest.raises(TransferenciaCancelada):
        _baixar(
            lambda request: _resposta_parcial(request),
            progresso=progresso_cancela,
            cancelar=cancelar2,
        )


def test_prazo_total_e_teto_de_sanidade():
    relogio = _Relogio()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, stream=_Pingando(relogio))

    politica = PoliticaTransferencia(prazo_total_s=25.0, minimo_janela_bytes=1)
    with pytest.raises(ErroTransferencia) as excinfo:
        _baixar(handler, relogio=relogio, politica=politica)
    assert excinfo.value.categoria == "prazo"


def test_progresso_real_bytes_velocidade_eta_e_formato_conciso():
    relogio = _Relogio()

    class _Devagar(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(4):
                relogio.t += 1.0
                yield b"x" * 25_000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, stream=_Devagar())

    eventos: list[ProgressoTransferencia] = []
    assert _baixar(handler, relogio=relogio, progresso=eventos.append) == _CORPO
    baixando = [e for e in eventos if e.estado == "baixando"]
    assert baixando and baixando[-1].fracao == 1.0
    assert any(e.velocidade_bps > 0 for e in baixando)
    texto = formatar_progresso(baixando[-1])
    assert "%" in texto and "KiB" in texto and len(texto) < 60


def test_tamanho_declarado_acima_do_limite_nao_repete():
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        return httpx.Response(200, headers={"content-length": "999999999"}, content=b"x")

    with pytest.raises(ErroTransferencia) as excinfo:
        _baixar(handler)
    assert pedidos == 1
    assert excinfo.value.categoria == "tamanho"


def test_media_api_transitorio_repete_mesmo_formato(monkeypatch):
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos == 1:
            return httpx.Response(503, headers={"retry-after": "0"}, content=b"erro")
        return httpx.Response(
            200,
            json={"data": [{"media": [{"sources": [{"url": "https://cdn.exemplo/x"}]}]}]},
        )

    gw = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gw._usuario = UsuarioGateway(id="1", name="Teste", license_token="licenca")
    gw._api_token = "token-de-teste"
    monkeypatch.setattr("deezer_dl.api.gateway.time.sleep", lambda _s: None)
    assert gw.get_track_url("token", "FLAC", faixa_id="123") == "https://cdn.exemplo/x"
    assert pedidos == 2
    assert gw.ultimas_tentativas_stream == []  # transitório não vira recusa


def _flac_valido() -> bytes:
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (44100 << 44) | (1 << 41) | (15 << 36) | 44100
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


class _ClienteLote:
    """Uma faixa trava até cancelar; a outra baixa normal."""

    tem_arl = True
    ultimos_headers_stream: dict = {}

    def __init__(self, cancelar: threading.Event) -> None:
        self._cancelar = cancelar

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback, progresso=None, cancelar=None):
        if faixa.id == "travada":
            # Espera o cancelamento como a transferência real faria.
            assert cancelar is not None
            cancelar.wait(timeout=10)
            raise TransferenciaCancelada(
                "download cancelado; nada foi gravado nesta faixa",
                categoria="cancelado",
            )
        return _flac_valido(), "FLAC", ".flac", "FLAC"


def test_um_item_travado_cancelado_nao_congela_o_lote(tmp_path):
    cancelar = threading.Event()
    settings = Settings(directory=str(tmp_path), quality=2, lyrics=False, pipeline=False)
    faixas = [
        Faixa(id="travada", titulo="Travada", artista="Artista", album="Álbum", numero=1),
        Faixa(id="boa", titulo="Boa", artista="Artista", album="Álbum", numero=2),
    ]
    plano = downloader.planejar_album(settings, None, faixas)
    cliente = _ClienteLote(cancelar)

    async def rodar():
        tarefa = asyncio.ensure_future(downloader.baixar_plano(settings, cliente, plano, cancelar=cancelar))
        await asyncio.sleep(0.3)
        cancelar.set()
        return await asyncio.wait_for(tarefa, timeout=10)

    resultados = asyncio.run(rodar())
    por_id = {r.faixa.id: r for r in resultados}
    assert "cancelado" in por_id["travada"].erro
    assert por_id["boa"].erro == "" and os.path.isfile(por_id["boa"].caminho)
    # Nenhum parcial fingindo pronto na pasta.
    arquivos = [nome for _r, _p, nomes in os.walk(tmp_path) for nome in nomes]
    assert not any("Travada" in nome or nome.startswith(".dzdl-") for nome in arquivos)


def test_url_renovada_mesmo_conteudo_preserva_parcial_e_range():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, content=_CORPO[:3000])
        if len(pedidos) == 2:
            return httpx.Response(410, content=b"expirada")
        return _resposta_parcial(request)

    def renovar(_tentativa: int, categoria: str):
        if categoria != "acesso":
            return None
        return "https://cdn.exemplo/audio.bin?sig=nova", "FLAC:123"

    dados = _baixar(handler, renovar_url=renovar, chave_conteudo_inicial="FLAC:123")
    assert dados == _CORPO
    assert pedidos[2].headers["range"] == "bytes=3000-"


def test_resposta_codificada_nao_confia_no_tamanho_nem_retoma():
    pedidos: list[httpx.Request] = []
    corpo = b"y" * 5000

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        comprimido = gzip.compress(corpo)
        return httpx.Response(
            200,
            headers={
                "content-length": str(len(comprimido)),
                "content-encoding": "gzip",
            },
            content=comprimido,
        )

    # Decodificado (5000) é maior que o content-length codificado:
    # não pode fingir corpo maior/incompleto pelo tamanho errado.
    assert _baixar(handler) == corpo
    assert pedidos[0].headers["accept-encoding"] == "identity"
