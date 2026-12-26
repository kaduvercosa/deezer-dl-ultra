"""Linha viva, capa Apple, multi_tags completo e letra na matriz."""

from __future__ import annotations

import os

from deezer_dl.api.cliente import faixa_de
from deezer_dl.api.gateway import faixa_de_gw
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _ajustar_multi
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras.servico import gravar_letra_nativa, saidas_faltantes
from deezer_dl.tags.escrita import montar_tags


def _faixa() -> Faixa:
    return Faixa(
        id="1",
        titulo="Song",
        artista="Main",
        artistas=["Main", "Feat"],
        album="Album",
        generos=["Pop", "Rock"],
        compositores=["A", "B"],
    )


def test_multi_tags_ligado_separa_desligado_virgula() -> None:
    ligado = montar_tags(_faixa(), multi=True)
    assert ligado["ARTIST"] == ["Main", "Feat"]
    assert ligado["GENRE"] == ["Pop", "Rock"]
    assert ligado["COMPOSER"] == ["A", "B"]
    desligado = montar_tags(_faixa(), multi=False)
    assert desligado["ARTIST"] == ["Main, Feat"]
    assert desligado["GENRE"] == ["Pop, Rock"]
    assert desligado["COMPOSER"] == ["A, B"]


def test_contributors_e_gateway_trazem_todos_artistas() -> None:
    faixa = faixa_de(
        {
            "id": 1,
            "title": "S",
            "artist": {"name": "Main"},
            "contributors": [
                {"name": "Main", "role": "Main"},
                {"name": "Feat", "role": "Featured"},
                {"name": "Comp", "role": "Composer"},
            ],
        }
    )
    assert faixa.artistas == ["Main", "Feat"]
    assert faixa.compositores == ["Comp"]
    gw = faixa_de_gw(
        {
            "SNG_ID": "1",
            "SNG_TITLE": "S",
            "ART_NAME": "Main",
            "ARTISTS": [{"ART_NAME": "Main"}, {"ART_NAME": "Feat"}],
        }
    )
    assert gw.artistas == ["Main", "Feat"]


def test_retroativo_multi() -> None:
    assert _ajustar_multi(["A; B"], True) == ["A", "B"]
    assert _ajustar_multi(["A", "B"], False) == ["A, B"]
    assert _ajustar_multi(["Tyler, The Creator"], True) == ["Tyler, The Creator"]


def test_capa_apple_prioridade(monkeypatch) -> None:
    from deezer_dl.downloads import capa as capa_mod

    async def fake_apple(settings, faixa, grupo, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    class Cliente:
        def baixar_capa(self, url):
            return b"APPLE" if "apple" in url else b"DEEZER"

    monkeypatch.setattr(capa_mod, "_capa_apple", fake_apple)
    faixa = _faixa()
    faixa.capa_url = "https://deezer/capa.jpg"
    dados, origem = capa_mod.buscar_capa_album(Settings(og_cover=True), Cliente(), [faixa])
    assert dados == b"APPLE"
    assert origem.startswith("Apple")


def test_letra_nativa_arquivo_ttml_e_lrc(tmp_path) -> None:
    caminho = str(tmp_path / "faixa.flac")
    open(caminho, "wb").write(b"fake")
    settings = Settings(lyrics_format="ambos", lyrics_location="arquivo")
    resultado = gravar_letra_nativa(settings, _faixa(), caminho, "[00:01.00]Hello\n[00:02.00]World", True)
    assert resultado["success"] is True
    assert os.path.isfile(str(tmp_path / "faixa.lrc"))
    assert os.path.isfile(str(tmp_path / "faixa.ttml"))
    assert saidas_faltantes(settings, caminho) == []


def test_boot_configura_linha_viva(monkeypatch) -> None:
    from deezer_dl.cli import _configurar_demora_da_cli

    chamadas = {}

    class FakePaths:
        @staticmethod
        def eh_ios():
            return True

    import deezer_dl.cli as cli_mod

    monkeypatch.setattr(cli_mod, "paths_mod", FakePaths)
    import ultra_core.demora as demora

    monkeypatch.setattr(demora, "configurar_demora", lambda **kw: chamadas.update(kw))
    _configurar_demora_da_cli(["dl", "x"])
    assert chamadas["tty"] is True
    assert chamadas["atalho"] is False
    _configurar_demora_da_cli(["dl", "--atalho"])
    assert chamadas["tty"] is False
    assert chamadas["atalho"] is True


def test_flags_letra_download() -> None:
    import argparse

    from deezer_dl.cli import _aplicar_flags

    settings = Settings()
    args = argparse.Namespace(
        lyrics_format="ambos",
        lyrics_location="ambos",
        lyrics_word_sync=True,
        lyrics_auto_translation=True,
        lyrics_provider=["lrclib", "musixmatch"],
    )
    _aplicar_flags(args, settings)
    assert settings.lyrics_format == "ambos"
    assert settings.lyrics_location == "ambos"
    assert settings.save_lrc is True
    assert settings.lyrics_word_sync is True
    assert settings.lyrics_auto_translation is True
    assert settings.lyrics_providers == "musixmatch,lrclib"  # ordem da cascata
    _aplicar_flags(argparse.Namespace(no_lrc_files=True), settings)
    assert settings.lyrics_location == "embutida"


def test_completar_letra_fallback_nativo(tmp_path, monkeypatch) -> None:
    from deezer_dl.letras import servico

    caminho = str(tmp_path / "faixa.mp3")
    open(caminho, "wb").write(b"fake")
    monkeypatch.setattr(servico, "buscar_e_gravar", lambda *a, **k: {"success": False, "source": None})

    class Cliente:
        def buscar_letra(self, faixa_id):
            return "[00:01.00]Hello", True

    settings = Settings(lyrics_format="lrc", lyrics_location="arquivo")
    resultado = servico.completar_letra(settings, _faixa(), caminho, cliente=Cliente())
    assert resultado["success"] is True
    assert resultado["source"] == "Deezer"
    # Segunda passada: completa, não rebusca.
    resultado2 = servico.completar_letra(settings, _faixa(), caminho, cliente=Cliente())
    assert resultado2.get("ja_completa") is True
