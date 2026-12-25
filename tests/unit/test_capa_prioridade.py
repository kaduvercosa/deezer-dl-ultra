"""Prioridade da capa: Apple HQ primeiro, Deezer por último.

``cover_priority``/``--cover-priority`` configuram a ordem
(padrão ``apple,deezer``); ``og_cover=false`` desliga a Apple.
Vale no download e no retroativo (``--covers-only``).
"""

from __future__ import annotations

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import capa as capa_mod
from deezer_dl.nucleo.exceptions import ConfigError


class _Cliente:
    def __init__(self, falhas=()):
        self.baixadas: list[str] = []
        self.falhas = set(falhas)

    def baixar_capa(self, url):
        self.baixadas.append(url)
        if url in self.falhas:
            raise RuntimeError("rede")
        return b"capa:" + url.encode()


def _faixa() -> Faixa:
    return Faixa(
        id="1",
        titulo="Faixa",
        artista="Artista",
        album="Álbum",
        album_id="a1",
        capa_url="https://deezer/capa.jpg",
    )


@pytest.fixture()
def _apple(monkeypatch):
    async def _com_prova(settings, faixa, faixas_album):
        return "https://apple/capa.jpg", "Apple Music HQ (teste)"

    monkeypatch.setattr(capa_mod, "_capa_apple", _com_prova)


def test_padrao_apple_primeiro_deezer_nem_tenta(_apple):
    cliente = _Cliente()
    conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    assert origem.startswith("Apple Music HQ")
    assert cliente.baixadas == ["https://apple/capa.jpg"]


def test_deezer_ultima_opcao_se_apple_nao_encontrar(monkeypatch):
    async def _sem_prova(settings, faixa, faixas_album):
        return "", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _sem_prova)
    cliente = _Cliente()
    conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    assert (conteudo, origem) == (b"capa:https://deezer/capa.jpg", "Deezer")


def test_deezer_ultima_opcao_se_download_apple_falhar(_apple):
    cliente = _Cliente(falhas={"https://apple/capa.jpg"})
    _conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    assert origem == "Deezer"
    assert cliente.baixadas == ["https://apple/capa.jpg", "https://deezer/capa.jpg"]


def test_prioridade_invertida_e_fonte_unica(_apple):
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(cover_priority="deezer,apple"), cliente, [_faixa()])
    assert origem == "Deezer"
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(cover_priority="apple"), cliente, [_faixa()])
    assert origem.startswith("Apple")
    assert cliente.baixadas == ["https://apple/capa.jpg"]


def test_no_og_cover_so_deezer(_apple):
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(og_cover=False), cliente, [_faixa()])
    assert origem == "Deezer"
    assert cliente.baixadas == ["https://deezer/capa.jpg"]


def test_ordem_fontes_e_validacao():
    assert capa_mod.ordem_fontes(Settings()) == ("apple", "deezer")
    assert capa_mod.ordem_fontes(Settings(og_cover=False)) == ("deezer",)
    Settings(cover_priority=" Deezer , Apple ").validate()
    with pytest.raises(ConfigError):
        Settings(cover_priority="spotify").validate()
    with pytest.raises(ConfigError):
        Settings(cover_priority="apple,apple").validate()


def test_flag_cover_priority():
    from deezer_dl.cli import _aplicar_flags, _parser

    args = _parser().parse_args(["dl", "123", "--cover-priority", "deezer,apple"])
    settings = Settings()
    _aplicar_flags(args, settings)
    assert settings.cover_priority == "deezer,apple"
    args = _parser().parse_args(["dl", "123", "--cover-priority", "spotify"])
    with pytest.raises(ConfigError):
        _aplicar_flags(args, Settings())
