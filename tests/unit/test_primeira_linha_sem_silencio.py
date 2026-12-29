"""Primeira linha sem silêncio: travamento do deezer (foto EP S).

Causa específica do deezer (qobuz/tidal não têm): o catálogo
padrão com ARL passa pelo gateway, e ``_gw_call``/
``_gw_call_async`` não tinham vigia nenhum; os demais caminhos
async usavam ``vigiar`` síncrono, que não arma a tarefa de tick
do laço -- fora de ``baixar_plano`` ninguém redesenhava a espera
e a fase pré-painel (painel só sai depois de planejar) ficava
muda por tempo indeterminado. O qobuz usa ``vigiar_async`` em
toda chamada da API; aqui o deezer copia esse desenho.

Cenário da foto antiga (EP S, Carol Biazin, 4 faixas sequencial,
capa Apple salva, booklet concluído, ``[01/04] Baixando: Segue
Com A Tua Vida`` sem barra/etapa): no HEAD atual a barra nasce
na largada; o que faltava era a etapa nomeada já na largada
(motivo conhecido ``resolvendo stream`` sem esperar o limiar de
5 s nem o primeiro progresso do cliente) e flush nas linhas
permanentes (stdout não-TTY no a-Shell é bufferizado em bloco).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import httpx
import pytest

from deezer_dl import cli
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import Referencia
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote

pytestmark = pytest.mark.unit


def _demora_capturada(monkeypatch, limiar_viva=0.05):
    """Vigia padrão escrevendo numa lista, limiar curto p/ o teste."""
    from ultra_core import demora

    escritas: list[str] = []
    demora.reiniciar_demora_para_testes()
    demora.configurar_demora(
        escrever=escritas.append,
        tty=True,
        limiar_viva=limiar_viva,
        limiar_permanente=float("inf"),
        limiar_conhecida=float("inf"),
    )
    monkeypatch.setattr(demora, "reiniciar_demora_para_testes", demora.reiniciar_demora_para_testes)
    return escritas


def test_gateway_async_lento_mostra_viva_antes_do_painel(monkeypatch):
    """Gateway/token pendurado pré-painel: viva nomeada, nunca silêncio."""
    escritas = _demora_capturada(monkeypatch)

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.4)
        return httpx.Response(200, json={"results": {"USER": {"USER_ID": 1}}})

    cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(handler))

    async def cenario():
        tarefa = asyncio.ensure_future(cliente.gateway.get_user_data_async())
        await asyncio.sleep(0.25)
        # Ainda esperando o gateway: a viva já nomeia a espera.
        assert any("Deezer" in texto for texto in escritas), escritas
        return await tarefa

    try:
        asyncio.run(cenario())
    finally:
        from ultra_core import demora

        demora.reiniciar_demora_para_testes()


def test_api_publica_async_lenta_mostra_viva(monkeypatch):
    """``_get_async`` com vigiar_async: tick do laço redesenha a viva."""
    escritas = _demora_capturada(monkeypatch)

    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.4)
        return httpx.Response(200, json={"id": 1, "title": "Um"})

    cliente = ClienteDeezer(transporte=httpx.MockTransport(handler))

    async def cenario():
        tarefa = asyncio.ensure_future(cliente._get_async("/track/1"))
        await asyncio.sleep(0.25)
        assert any("Deezer" in texto for texto in escritas), escritas
        return await tarefa

    try:
        asyncio.run(cenario())
    finally:
        from ultra_core import demora

        demora.reiniciar_demora_para_testes()


def _plano_ep_s(tmp_path):
    titulos = ["Segue Com A Tua Vida", "Dois", "Três", "Quatro"]
    faixas = [
        Faixa(
            id=str(i + 1),
            titulo=titulo,
            artista="Carol Biazin",
            album="S",
            album_id="ep1",
            numero=i + 1,
            total_faixas=4,
            ano=2019,
        )
        for i, titulo in enumerate(titulos)
    ]
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path / "S"), tipo_destino="album")
    plano.destinos = {
        i: os.path.join(plano.pasta, f"0{i + 1}. {titulo}.flac") for i, titulo in enumerate(titulos)
    }
    plano.capas = {"ep1": (b"\xff\xd8\xffcapa", "Apple Music HQ (Apple/iTunes)")}
    return plano


def test_ep_s_segue_com_a_tua_vida_barra_e_etapa_na_largada(tmp_path, monkeypatch, capsys):
    """Foto antiga no HEAD: painel, capa/booklet, largada com barra+etapa."""
    settings = Settings(directory=str(tmp_path), max_workers=1, lyrics=False, check_storage=False)
    plano = _plano_ep_s(tmp_path)
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    cli._bloco_emitido = False
    cli._ultimo_branco_final = False
    cli._emitir_painel(
        settings,
        Referencia(tipo="album", id="ep1"),
        [("Título", "S"), ("Artista", "Carol Biazin"), ("Faixas", "4")],
        plano,
    )

    class ClientePendurado:
        tem_arl = True

        async def baixar_stream_completo_async(self, faixa, **kw):
            await asyncio.sleep(3600)  # sem primeiro byte nem progresso

    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=True, no_m3u=True, force=False)

    async def cenario():
        tarefa = asyncio.ensure_future(
            cli._executar_plano(
                args,
                settings,
                ClientePendurado(),
                plano,
                titulo="Álbum",
                subtitulo="Carol Biazin -- S",
            )
        )
        await asyncio.sleep(0.3)
        captura = capsys.readouterr()
        tarefa.cancel()
        try:
            await tarefa
        except asyncio.CancelledError:
            pass
        return captura

    captura = asyncio.run(cenario())
    saida = captura.out
    # Um branco antes do painel, um depois; nada agarrado nem duplo.
    assert saida.startswith("\n")
    assert "\n\n\n" not in saida
    assert "FLAC (FLAC)" not in saida and "ESPAÇO LIVRE" not in saida.upper()
    assert "Capa salva" in saida and "Booklet" in saida
    assert "[01/04] Baixando: Segue Com A Tua Vida" in saida
    # Barra desde a largada e etapa nomeada já (motivo conhecido),
    # sem esperar 5 s nem o primeiro progresso do cliente.
    assert "⬇️" in captura.err
    assert "Áudio: Deezer" not in captura.err  # com barra, sem viva do áudio
    assert "⬇️" in captura.err


def test_multi_painel_sem_branco_duplo(tmp_path, capsys):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano_ep_s(tmp_path)
    cli._bloco_emitido = False
    cli._ultimo_branco_final = False
    for _ in range(2):
        cli._emitir_painel(
            settings,
            Referencia(tipo="album", id="ep1"),
            [("Título", "S")],
            plano,
        )
    saida = capsys.readouterr().out
    assert saida.startswith("\n")
    assert "\n\n\n" not in saida


def test_emitir_retroativo_primeiro_bloco_com_respiro(capsys):
    from deezer_dl.ui import retroativos

    retroativos.emitir("painel")
    retroativos.emitir("legenda")
    saida = capsys.readouterr().out
    assert saida == "\npainel\n\nlegenda\n"


def test_linha_permanente_com_flush(monkeypatch):
    class Fluxo:
        def __init__(self):
            self.escritas = []
            self.flushes = 0

        def write(self, texto):
            self.escritas.append(texto)
            return len(texto)

        def flush(self):
            self.flushes += 1

    fluxo = Fluxo()
    monkeypatch.setattr(sys, "stdout", fluxo)
    cli._linha("Aviso: teste")
    assert fluxo.flushes >= 1


def test_prazos_capa_iguais_qobuz_sem_travar():
    from deezer_dl.downloads.transferencia import (
        PRAZO_BUSCA_CAPA_APPLE_S,
        PRAZO_CAPA_ANTES_AUDIO_S,
        PRAZO_ESPERA_CAPA_S,
    )

    assert PRAZO_BUSCA_CAPA_APPLE_S == 30.0
    assert PRAZO_CAPA_ANTES_AUDIO_S == 30.0
    assert PRAZO_ESPERA_CAPA_S == 60.0


def test_debug_sanitiza_segredos():
    from deezer_dl.nucleo.debug_etapas import sanitizar

    texto = sanitizar(
        "https://cdn.exemplo/audio.flac?sig=abc123 arl=segredo "
        "Authorization: Bearer xyz token=abc license_token=def"
    )
    assert "abc123" not in texto and "segredo" not in texto
    assert "xyz" not in texto and "def" not in texto
    assert "cdn.exemplo" in texto


def test_debug_etapa_e_watchdog_so_no_debug(caplog):
    import logging
    import time

    from deezer_dl.nucleo import debug_etapas

    with caplog.at_level(logging.INFO, logger="deezer_dl.debug"):
        with debug_etapas.etapa("gateway deezer.getAlbumPage"):
            pass
    assert "etapa inicio" not in caplog.text  # terminal normal limpo

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="deezer_dl.debug"):
        with debug_etapas.etapa("gateway deezer.getAlbumPage", prazo_s=0.05):
            time.sleep(1.3)  # watchdog registra a etapa vencida
    assert "etapa inicio=gateway deezer.getAlbumPage" in caplog.text
    assert "watchdog etapa=gateway deezer.getAlbumPage" in caplog.text
    assert "etapa fim=gateway deezer.getAlbumPage" in caplog.text
