"""Capa salva e booklet antes do áudio, como no qobuz."""

import asyncio
import os

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader as dl


def _plano(tmp_path, tipo="album"):
    faixa = Faixa(id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=1)
    plano = dl.PlanoLote(faixas=[faixa], pasta=str(tmp_path / "Disco"), tipo_destino=tipo)
    plano.destinos = {0: os.path.join(plano.pasta, "01. Um.flac")}
    plano.capas = {"a1": (b"\xff\xd8\xffcapa", "Apple")}
    return plano


def test_prepara_capa_e_booklet_e_corrige_qualidade(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)

    origem, booklet = dl.preparar_album(settings, plano)

    assert origem == "Apple" and booklet.endswith("Tracklist.txt")
    assert os.path.isfile(os.path.join(plano.pasta, "cover.jpg"))
    assert "QUALIDADE : pedida " in open(plano.booklet, encoding="utf-8").read()
    feito = dl.ResultadoItem(faixa=plano.faixas[0], qualidade_real="FLAC 16bit/44.1kHz")
    dl._corrigir_qualidade_booklet(plano, [feito])
    assert "QUALIDADE : FLAC 16bit/44.1kHz" in open(plano.booklet, encoding="utf-8").read()


def test_playlist_e_album_completo_no_disco_nao_preparam(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    assert dl.preparar_album(settings, _plano(tmp_path, "playlist")) == ("", "")
    plano = _plano(tmp_path)
    os.makedirs(plano.pasta)
    open(plano.destinos[0], "wb").close()
    assert dl.preparar_album(settings, plano) == ("", "")


def test_baixar_plano_chama_o_preparo_antes_da_primeira_largada(tmp_path, monkeypatch):
    settings = Settings(directory=str(tmp_path), check_storage=False, lyrics=False)
    plano = _plano(tmp_path)
    ordem = []

    def fake_baixar(settings_, cliente, faixa, pasta, **kwargs):
        return dl.ResultadoItem(faixa=faixa, erro="sem rede")

    monkeypatch.setattr(dl, "baixar_faixa", fake_baixar)
    asyncio.run(
        dl.baixar_plano(
            settings,
            object(),
            plano,
            antes_do_audio=lambda: ordem.append("preparo"),
            inicio=lambda *a: ordem.append("largada"),
        )
    )
    assert ordem == ["preparo", "largada"]


def test_linha_viva_so_aparece_quando_parece_travado(monkeypatch):
    from deezer_dl import cli

    monkeypatch.setattr(cli._LinhaVivaEtapas, "LIMIAR_S", 30.0)
    viva = cli._LinhaVivaEtapas(1, sequencial=True)
    viva.registrar(1, "Um", "Capa", provedor="Apple", agora=100.0)
    assert viva.texto(agora=129.0, indice_atual=1) == ""
    assert "Capa" in viva.texto(agora=131.0, indice_atual=1)
