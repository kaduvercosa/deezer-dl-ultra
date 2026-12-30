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
    # Sinal estruturado p/ o adaptativo: stall é ``sem_dados``,
    # sem depender do texto do motivo (devin PR #64).
    assert any(e.falha == "sem_dados" for e in eventos)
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
    assert aguardando[0].motivo == "conectando"  # antes dos cabeçalhos
    espera_429 = [e for e in aguardando if "HTTP 429" in e.motivo]
    assert espera_429 and espera_429[0].tentativa == 2
    assert espera_429[0].falha == "limite" and espera_429[0].status_http == 429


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
            json={"data": [{"media": [{"format": "FLAC", "sources": [{"url": "https://cdn.exemplo/x"}]}]}]},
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


def test_retomada_206_sem_total_nao_aceita_trecho_como_completo():
    # Review devin PR #22: Content-Range "bytes 1024-2047/*" com
    # content-length do trecho não prova o fim; só o 416 com
    # "bytes */total" confirma. Trecho intermediário nunca conclui.
    corpo = b"z" * 3000
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            # Sem tamanho declarado e conexão cai com 1024 bytes.
            return httpx.Response(200, stream=_CaiApos(corpo[:1024]))
        if len(pedidos) == 2:
            assert request.headers["range"] == "bytes=1024-"
            return httpx.Response(
                206,
                headers={"content-range": "bytes 1024-2047/*", "content-length": "1024"},
                content=corpo[1024:2048],
            )
        if len(pedidos) == 3:
            assert request.headers["range"] == "bytes=2048-"
            return httpx.Response(
                206,
                headers={
                    "content-range": f"bytes 2048-2999/{len(corpo)}",
                    "content-length": "952",
                },
                content=corpo[2048:],
            )
        raise AssertionError("pedido inesperado")

    assert _baixar(handler) == corpo
    assert len(pedidos) == 3


class _CaiApos(httpx.SyncByteStream):
    def __init__(self, dados: bytes) -> None:
        self._dados = dados

    def __iter__(self):
        yield self._dados
        raise httpx.RemoteProtocolError("caiu")


def test_416_com_total_confirma_fim_sem_inferir():
    corpo = b"w" * 2048
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, stream=_CaiApos(corpo))
        return httpx.Response(416, headers={"content-range": f"bytes */{len(corpo)}"}, content=b"")

    assert _baixar(handler) == corpo
    assert pedidos[1].headers["range"] == f"bytes={len(corpo)}-"


def test_media_api_falha_de_rede_repete_mesmo_formato(monkeypatch):
    pedidos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos == 1:
            raise httpx.ConnectError("sem rede", request=request)
        return httpx.Response(
            200,
            json={
                "data": [{"media": [{"format": "MP3_320", "sources": [{"url": "https://cdn.exemplo/y"}]}]}]
            },
        )

    gw = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gw._usuario = UsuarioGateway(id="1", name="Teste", license_token="licenca")
    gw._api_token = "token-de-teste"
    monkeypatch.setattr("deezer_dl.api.gateway.time.sleep", lambda _s: None)
    assert gw.get_track_url("token", "MP3_320", faixa_id="123") == "https://cdn.exemplo/y"
    assert pedidos == 2


class _ClienteProgresso:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback, progresso=None, cancelar=None):
        if progresso is not None:
            progresso(
                ProgressoTransferencia(
                    baixados=50,
                    total=100,
                    velocidade_bps=1024.0,
                    eta_s=1.0,
                    tentativa=1,
                    total_tentativas=4,
                )
            )
            progresso(
                ProgressoTransferencia(
                    baixados=50,
                    total=100,
                    velocidade_bps=0.0,
                    eta_s=None,
                    tentativa=2,
                    total_tentativas=4,
                    estado="aguardando",
                    motivo="HTTP 429 · nova tentativa em 2s",
                )
            )
        return _flac_valido(), "FLAC", ".flac", "FLAC"

    def baixar_capa(self, url):
        return b"\xff\xd8\xff\xe0capa"


def test_cli_progresso_json_e_marcos_do_atalho(tmp_path, monkeypatch, capsys):
    import argparse
    import json as json_mod

    from deezer_dl import cli

    faixa = Faixa(id="1", titulo="Faixa", artista="Artista", album="Álbum", album_id="a1", numero=1)
    settings = Settings(
        directory=str(tmp_path), quality=2, lyrics=False, progress_json=True, check_storage=False
    )
    plano = downloader.planejar_album(settings, None, [faixa])
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=False, no_m3u=False)
    assert (
        cli._executar_plano(args, settings, _ClienteProgresso(), plano, titulo="Álbum", subtitulo="Artista")
        == 0
    )
    eventos = [
        json_mod.loads(linha) for linha in capsys.readouterr().out.splitlines() if linha.startswith("{")
    ]
    progresso = [e for e in eventos if e["evento"] == "download_progresso"]
    assert progresso and progresso[0]["baixados"] == 50 and progresso[0]["total_bytes"] == 100
    assert progresso[1]["estado"] == "aguardando" and progresso[1]["tentativa"] == 2

    # Atalho: só marcos de 25% e espera, telas de até 32 caracteres.
    # O acumulador do resumo é global da rodada: isola e restaura
    # p/ não poluir outro teste conforme a ordem (pytest-randomly).
    contagem_antes = dict(cli.atalho_mod._CONTAGEM)
    itens_antes = list(cli.atalho_mod._ITENS)
    telas: list[str] = []
    monkeypatch.setattr(cli.atalho_mod.EMISSOR, "tela", lambda n, t, nome, etapa: telas.append(etapa))
    settings2 = Settings(directory=str(tmp_path / "atalho"), quality=2, lyrics=False, check_storage=False)
    plano2 = downloader.planejar_album(settings2, None, [faixa])
    args2 = argparse.Namespace(dry_run=False, atalho=True, no_sentinel=False, no_m3u=False)
    assert (
        cli._executar_plano(
            args2, settings2, _ClienteProgresso(), plano2, titulo="Álbum", subtitulo="Artista"
        )
        == 0
    )
    assert "baixando 50%" in telas
    assert "aguardando 2/4" in telas
    cli.atalho_mod._CONTAGEM.clear()
    cli.atalho_mod._CONTAGEM.update(contagem_antes)
    cli.atalho_mod._ITENS[:] = itens_antes


def test_retomada_saudavel_nao_aborta_pela_janela_da_tentativa_anterior():
    # Devin PR #22: amostras da conexão parada não podem abortar a
    # retomada no primeiro bloco.
    relogio = _Relogio()
    pedidos: list[httpx.Request] = []

    class _LentoDepoisCai(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * 1024
            relogio.t += 15
            yield b"x" * 1024
            relogio.t += 20
            raise httpx.ReadTimeout("sem dados")

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": str(len(_CORPO))}, stream=_LentoDepoisCai())
        return _resposta_parcial(request)

    assert _baixar(handler, relogio=relogio) == _CORPO
    assert len(pedidos) == 2


def test_416_total_divergente_descarta_prefixo_de_outra_versao():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": "240000"}, content=b"a" * 80_000)
        if len(pedidos) == 2:
            return httpx.Response(416, headers={"content-range": "bytes */80000"}, content=b"")
        assert "range" not in request.headers
        return httpx.Response(200, headers={"content-length": "80000"}, content=b"b" * 80_000)

    assert _baixar(handler) == b"b" * 80_000


def test_416_com_falta_recomeca_sem_range_em_vez_de_repetir_recusado():
    pedidos: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if len(pedidos) == 1:
            return httpx.Response(200, headers={"content-length": "80000"}, content=b"a" * 20_000)
        if len(pedidos) == 2:
            return httpx.Response(416, headers={"content-range": "bytes */80000"}, content=b"")
        assert "range" not in request.headers
        return httpx.Response(200, headers={"content-length": "80000"}, content=b"a" * 80_000)

    assert _baixar(handler) == b"a" * 80_000
    assert len(pedidos) == 3


def test_media_api_cooldown_retry_after_data_vale_proximo_formato(monkeypatch):
    import email.utils
    import time as time_mod

    pedidos = 0
    dormiu: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos <= 3:
            data = email.utils.formatdate(time_mod.time() + 20, usegmt=True)
            return httpx.Response(429, headers={"retry-after": data}, content=b"limite")
        return httpx.Response(
            200,
            json={
                "data": [{"media": [{"format": "MP3_320", "sources": [{"url": "https://cdn.exemplo/z"}]}]}]
            },
        )

    gw = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gw._usuario = UsuarioGateway(id="1", name="Teste", license_token="licenca")
    gw._api_token = "token-de-teste"
    # Relógio falso: dormir avança o monotônico (o cooldown relê o
    # prazo após cada espera; com relógio real o teste dormiria 60s).
    relogio = [time_mod.monotonic()]

    def dormir_falso(segundos: float) -> None:
        dormiu.append(segundos)
        relogio[0] += segundos

    monkeypatch.setattr("deezer_dl.api.gateway.time.sleep", dormir_falso)
    monkeypatch.setattr("deezer_dl.api.gateway.time.monotonic", lambda: relogio[0])
    # FLAC esgota com cooldown; MP3 seguinte espera o cooldown antes.
    assert gw.get_track_url("token", "FLAC", faixa_id="123") is None
    assert gw.get_track_url("token", "MP3_320", faixa_id="123") == "https://cdn.exemplo/z"
    assert sum(dormiu) >= 15  # respeitou a data, não repetiu em 0,5s


def test_media_api_cancelamento_interrompe_espera(monkeypatch):
    cancelar = threading.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "30"}, content=b"limite")

    gw = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gw._usuario = UsuarioGateway(id="1", name="Teste", license_token="licenca")
    gw._api_token = "token-de-teste"

    def dormir_e_cancelar(_s: float) -> None:
        cancelar.set()

    monkeypatch.setattr("deezer_dl.api.gateway.time.sleep", dormir_e_cancelar)
    with pytest.raises(TransferenciaCancelada):
        gw.get_track_url("token", "FLAC", faixa_id="123", cancelar=cancelar)


def test_capas_canceladas_nao_iniciam_nem_baixam(tmp_path):
    from deezer_dl.downloads.capa import capas_do_plano

    class _ClienteCapa:
        chamadas = 0

        def baixar_capa(self, url, *, cancelar=None):
            self.chamadas += 1
            return b"capa"

    cliente = _ClienteCapa()
    settings = Settings(directory=str(tmp_path), quality=2, cover_priority="deezer")
    faixas = [
        Faixa(id=str(i), titulo="T", artista="A", album="Álbum", album_id=f"a{i}", capa_url="https://x/c.jpg")
        for i in range(4)
    ]
    cancelar = threading.Event()
    cancelar.set()
    assert capas_do_plano(settings, cliente, faixas, cancelar=cancelar) == {}
    assert cliente.chamadas == 0


def test_media_api_retry_after_zero_repete_imediatamente(monkeypatch):
    pedidos = 0
    dormiu: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, content=b"limite")
        return httpx.Response(
            200,
            json={"data": [{"media": [{"format": "FLAC", "sources": [{"url": "https://cdn.exemplo/w"}]}]}]},
        )

    gw = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gw._usuario = UsuarioGateway(id="1", name="Teste", license_token="licenca")
    gw._api_token = "token-de-teste"
    monkeypatch.setattr("deezer_dl.api.gateway.time.sleep", lambda s: dormiu.append(s))
    assert gw.get_track_url("token", "FLAC", faixa_id="123") == "https://cdn.exemplo/w"
    assert dormiu == []  # zero é permissão imediata, não backoff


def test_capas_em_andamento_canceladas_nao_seguram_o_retorno(tmp_path):
    import time as time_mod

    from deezer_dl.downloads.capa import capas_do_plano

    cancelar = threading.Event()

    class _ClienteCapaLento:
        def baixar_capa(self, url, *, cancelar=None):
            # Transferência real aborta entre blocos ao cancelar.
            assert cancelar is not None
            cancelar.wait(timeout=10)
            raise TransferenciaCancelada("cancelado", categoria="cancelado")

    settings = Settings(directory=str(tmp_path), quality=2, cover_priority="deezer")
    faixas = [
        Faixa(
            id=str(i),
            titulo="T",
            artista="A",
            album="Álbum",
            album_id=f"a{i}",
            capa_url="https://x/c.jpg",
        )
        for i in range(4)
    ]
    resultado: dict = {}
    thread = threading.Thread(
        target=lambda: resultado.update(
            capas_do_plano(settings, _ClienteCapaLento(), faixas, cancelar=cancelar)
        )
    )
    inicio = time_mod.monotonic()
    thread.start()
    time_mod.sleep(0.3)
    cancelar.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert time_mod.monotonic() - inicio < 5
    assert resultado == {}


def test_timeout_recuperado_e_falha_definitiva_emitem_sinal_estruturado():
    """Devin PR #64: cada tentativa que falha emite ``falha``.

    Timeout recuperado emite ``sem_resposta`` na espera da
    retentativa; falha definitiva emite estado ``falhou`` com a
    categoria antes de a exceção subir.
    """
    pedidos = 0

    def handler_timeout(request: httpx.Request) -> httpx.Response:
        nonlocal pedidos
        pedidos += 1
        if pedidos == 1:
            raise httpx.ReadTimeout("sem dados", request=request)
        return _resposta_parcial(request, b"x" * 1000)

    eventos: list[ProgressoTransferencia] = []
    assert _baixar(handler_timeout, progresso=eventos.append) == b"x" * 1000
    assert any(e.falha == "sem_resposta" and e.estado == "aguardando" for e in eventos)

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "0"}, content=b"limite")

    eventos_definitiva: list[ProgressoTransferencia] = []
    with pytest.raises(ErroTransferencia) as excinfo:
        _baixar(
            handler_429,
            politica=PoliticaTransferencia(tentativas=2),
            progresso=eventos_definitiva.append,
        )
    assert excinfo.value.categoria == "limite"
    assert eventos_definitiva[-1].estado == "falhou"
    assert eventos_definitiva[-1].falha == "limite"
    assert eventos_definitiva[-1].status_http == 429
