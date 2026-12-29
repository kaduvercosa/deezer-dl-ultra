"""Sonda completa 2026-12-28: existente, largada, viva e locks.

Foto do Eduardo (EP sequencial no a-Shell): existente saía
``Baixando:`` e depois ``Pulando:``; a faixa seguinte ficava em
``Baixando:`` sem barra/etapa/motivo. Estes testes travam o desenho
do qobuz (existente só ``Pulando:``, largada só quando o áudio vai
baixar) e as causas async que congelavam a tela (trava de estado do
gateway segurada durante a rede, fase antes do primeiro byte muda).
"""

from __future__ import annotations

import asyncio
import threading
import time

import httpx
import pytest

from deezer_dl import cli
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.gateway import ClienteGateway
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import baixar_faixa
from deezer_dl.downloads.transferencia import (
    PoliticaTransferencia,
    ProgressoTransferencia,
    baixar_url_controlado_async,
)
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _faixa() -> Faixa:
    return Faixa(
        id="42",
        titulo="Música",
        artista="Artista",
        album="Álbum",
        album_id="9",
        numero=1,
        total_faixas=2,
        total_faixas_album=2,
        ano=2026,
        data="2026-01-02",
        genero="Pop",
        generos=["Pop"],
    )


class _Cliente:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def __init__(self, ordem: list[str]):
        self.ordem = ordem

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        self.ordem.append("stream")
        return MP3, "MP3", ".mp3", "MP3 128kbps"


def test_existente_nao_anuncia_baixando_antes_de_pular(tmp_path):
    faixa = _faixa()
    caminho = str(tmp_path / "01. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        faixa,
        qualidade_real="MP3 128kbps",
        capa=b"\xff\xd8\xffcapa\xff\xd9",
        capa_origem="Apple",
        letra="[00:01.00] verso",
        letra_origem="LRCLIB · sincronizada · lrc/embutida",
    )
    ordem: list[str] = []
    resultado = baixar_faixa(
        Settings(directory=str(tmp_path), quality=1, lyrics=False, check_storage=False),
        _Cliente(ordem),
        faixa,
        str(tmp_path),
        destino_reservado=caminho,
        inicio=lambda: ordem.append("largada"),
    )
    assert resultado.pulada
    assert ordem == []  # nem largada, nem stream: só o Pulando do fecho


def test_largada_sai_antes_do_stream_quando_vai_baixar(tmp_path):
    ordem: list[str] = []
    resultado = baixar_faixa(
        Settings(directory=str(tmp_path), quality=1, lyrics=False, check_storage=False),
        _Cliente(ordem),
        _faixa(),
        str(tmp_path),
        inicio=lambda: ordem.append("largada"),
    )
    assert not resultado.erro
    assert ordem == ["largada", "stream"]


def test_viva_da_largada_so_aparece_com_demora():
    viva = cli._LinhaVivaEtapas(total=2, sequencial=True, limiar_s=5.0)
    viva.registrar(2, "AGAIN", "Áudio", provedor="Deezer", agora=100.0)
    assert viva.texto(agora=101.0, indice_atual=2) == ""
    viva.atualizar_audio(
        2,
        "AGAIN",
        ProgressoTransferencia(0, None, 0.0, None, 1, 5, "aguardando", "resolvendo stream"),
        agora=101.0,
    )
    assert viva.texto(agora=101.0, indice_atual=2) == ""  # fase normal
    texto = viva.texto(agora=106.0, indice_atual=2)
    assert "Áudio: Deezer" in texto and "resolvendo stream" in texto


def test_conectando_nova_tentativa_nao_some_da_viva():
    viva = cli._LinhaVivaEtapas(total=1, sequencial=True, limiar_s=5.0)
    viva.registrar(1, "Faixa", "Áudio", provedor="Deezer", agora=100.0)
    viva.atualizar_audio(
        1,
        "Faixa",
        ProgressoTransferencia(0, None, 0.0, None, 1, 4, "aguardando", "HTTP 503"),
        agora=101.0,
    )
    assert "HTTP 503" in viva.texto(agora=101.0, indice_atual=1)
    viva.atualizar_audio(
        1,
        "Faixa",
        ProgressoTransferencia(0, None, 0.0, None, 2, 4, "aguardando", "conectando"),
        agora=102.0,
    )
    texto = viva.texto(agora=102.0, indice_atual=1)
    assert "conectando" in texto and "tentativa 2/4" in texto


def test_barra_que_falha_nao_tenta_tqdm_de_novo():
    tentativas = []

    def fabrica(**kwargs):
        tentativas.append(kwargs)
        raise RuntimeError("sem tqdm no aparelho")

    barra = cli._BarraSequencial(fabrica=fabrica)
    barra.iniciar(0)
    assert barra.falhou and not barra.ativa
    barra.iniciar(1)
    barra.atualizar(1, ProgressoTransferencia(10, 100, 1.0, 1.0, 1, 4))
    assert len(tentativas) == 1  # viva de etapas assume, sem retry mudo


def test_transferencia_anuncia_conectando_antes_dos_cabecalhos():
    eventos: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        eventos.append("requisicao")
        return httpx.Response(200, content=b"abcd")

    async def rodar() -> bytes:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as cliente:
            return await baixar_url_controlado_async(
                cliente,
                "https://exemplo.invalid/audio",
                limite_bytes=1024,
                politica=PoliticaTransferencia(tentativas=1),
                progresso=lambda prog: eventos.append(f"{prog.estado}:{prog.motivo}"),
            )

    assert asyncio.run(rodar()) == b"abcd"
    assert eventos[0] == "aguardando:conectando"
    assert eventos.index("aguardando:conectando") < eventos.index("requisicao")


def test_resolver_stream_anuncia_antes_da_media_api():
    cliente = ClienteDeezer(arl="arl-de-teste")
    faixa = _faixa()
    faixa.track_token = "token-de-teste"
    progressos: list[ProgressoTransferencia] = []

    async def resolver_falha(*args, **kwargs):
        assert progressos and progressos[-1].motivo == "resolvendo stream"
        raise RuntimeError("media api demorou")

    cliente.gateway.resolve_stream_url_async = resolver_falha  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="media api"):
        asyncio.run(cliente.baixar_stream_completo_async(faixa, progresso=progressos.append))
    assert progressos[0].estado == "aguardando"


def test_renovacao_sync_nao_congela_snapshot_async():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {}, "results": {"ok": 1}})

    gateway = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    gateway._api_token = "token-velho"
    entrou = threading.Event()
    liberar = threading.Event()

    def get_user_data_lento(*, prazo_s=None):
        entrou.set()
        assert liberar.wait(timeout=5)
        gateway._api_token = "token-novo"
        return object()

    gateway.get_user_data = get_user_data_lento  # type: ignore[method-assign]
    fio = threading.Thread(target=gateway._renovar_sessao_sync, args=("token-velho", None), daemon=True)
    fio.start()
    assert entrou.wait(timeout=5)
    try:
        # Snapshot do caminho async não espera a renovação sync:
        # antes, _lock segurada na rede congelava o laço inteiro.
        resultado = asyncio.run(asyncio.wait_for(gateway._gw_call_async("song.getData", {}), timeout=2))
        assert resultado == {"ok": 1}
    finally:
        liberar.set()
        fio.join(timeout=5)
    assert not fio.is_alive()


def test_renovacao_async_single_flight():
    gateway = ClienteGateway("arl-de-teste")
    gateway._api_token = "token-velho"
    chamadas = 0

    async def get_user_data_lento(*, prazo_s=None):
        nonlocal chamadas
        chamadas += 1
        await asyncio.sleep(0.05)
        gateway._api_token = "token-novo"
        return object()

    gateway.get_user_data_async = get_user_data_lento  # type: ignore[method-assign]

    async def rodar() -> None:
        await asyncio.gather(
            gateway._renovar_sessao_async("token-velho", None),
            gateway._renovar_sessao_async("token-velho", None),
            gateway._renovar_sessao_async("token-velho", None),
        )

    asyncio.run(rodar())
    assert chamadas == 1


def test_jwt_single_flight_sem_trava_na_rede():
    chamadas = 0
    trava = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal chamadas
        with trava:
            chamadas += 1
        time.sleep(0.05)
        return httpx.Response(200, json={"jwt": "jwt-de-teste"})

    gateway = ClienteGateway("arl-de-teste", transporte=httpx.MockTransport(handler))
    resultados: list[str] = []
    fios = [threading.Thread(target=lambda: resultados.append(gateway._jwt_do_arl())) for _ in range(4)]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(timeout=5)
    assert resultados == ["jwt-de-teste"] * 4
    assert chamadas == 1
