"""Painel de conteúdo, teto de letra, vigia transitória e ano vazio.

Foto de Eduardo (2026-12-26): painel ÁLBUM só com ID, letra
travada por minutos com "Aguardando" permanente repetido e pasta
com ano vazio ``()``.
"""

from __future__ import annotations

import argparse
import os
import time

import pytest

from deezer_dl import cli
from deezer_dl.api.models import Album, Faixa, Playlist
from deezer_dl.api.referencia import Referencia
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import nome_arquivo, pasta_album


def _faixa(**kw) -> Faixa:
    base = dict(
        id="1",
        titulo="tão bem",
        artista="Delacruz",
        album="Álbum Teste",
        album_id="9",
        numero=3,
        total_faixas=7,
        duracao_segundos=185,
        ano=2026,
        genero="MPB",
        gravadora="Gravadora X",
        isrc="BRXXX2600001",
    )
    base.update(kw)
    return Faixa(**base)


class _Cliente:
    def __init__(self):
        self.chamadas = []

    def album(self, album_id):
        self.chamadas.append(("album", album_id))
        return Album(
            id=album_id,
            titulo="Álbum Teste",
            artista="Delacruz",
            ano=2026,
            data="2026-01-10",
            faixas=[_faixa(id=str(i), numero=i) for i in range(1, 8)],
            genero="MPB",
            gravadora="Gravadora X",
            total_faixas=7,
            record_type="album",
        )

    def faixa(self, faixa_id):
        self.chamadas.append(("track", faixa_id))
        return _faixa(id=faixa_id)

    def playlist(self, playlist_id):
        self.chamadas.append(("playlist", playlist_id))
        return Playlist(
            id=playlist_id,
            titulo="Minha Playlist",
            faixas=[_faixa(id="1"), _faixa(id="2")],
            curador="Eduardo",
            total_faixas=2,
        )

    def artista(self, artista_id):
        self.chamadas.append(("artist", artista_id))
        return {"name": "Delacruz", "nb_album": 12}


def test_pares_conteudo_album_igual_qobuz_e_cache():
    args = argparse.Namespace()
    cliente = _Cliente()
    ref, pares = cli._pares_conteudo(args, cliente, Referencia(tipo="album", id="9"))
    assert ref.tipo == "album"
    assert pares == [
        ("Título", "Álbum Teste"),
        ("Artista", "Delacruz"),
        ("Tipo", "Álbum"),
        ("Ano", "2026"),
        ("Gravadora", "Gravadora X"),
        ("Gênero", "MPB"),
        ("Faixas", "7"),
        ("Duração", "21:35"),
    ]
    # Download reaproveita a busca do painel (sem buscar 2x).
    album = cli._buscar_catalogo(args, cliente, "album", "9")
    assert album.titulo == "Álbum Teste"
    assert cliente.chamadas == [("album", "9")]


def test_pares_conteudo_faixa_playlist_artista_sem_vazio():
    cliente = _Cliente()
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="track", id="1"))
    assert ("Faixa", "3 de 7") in pares
    assert ("ISRC", "BRXXX2600001") in pares
    assert all(valor for _, valor in pares)
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="playlist", id="5"))
    assert pares[:3] == [("Título", "Minha Playlist"), ("Criador", "Eduardo"), ("Faixas", "2")]
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="artist", id="7"))
    assert pares == [("Nome", "Delacruz"), ("Lançamentos", "12")]


def test_pares_conteudo_id_pelado_resolve_tipo():
    class Cliente(_Cliente):
        def faixa(self, faixa_id):
            raise cli.DeezerUltraError("não é faixa")

    ref, pares = cli._pares_conteudo(argparse.Namespace(), Cliente(), Referencia(tipo="", id="9"))
    assert ref.tipo == "album"
    assert pares[0] == ("Título", "Álbum Teste")


def test_letra_orcamento_por_fonte_e_teto_total(tmp_path):
    import importlib

    import deezer_dl.letras.servico as servico

    importlib.reload(servico)  # desfaz o mock autouse do conftest
    vistos = {}

    class MotorLento:
        fechado = False

        def fetch_and_inject(self, caminho, artista, titulo, album, **kw):
            vistos.update(kw)
            time.sleep(5)
            return {"success": True, "source": "LRCLIB"}

        def close(self):
            MotorLento.fechado = True

    inicio = time.monotonic()
    resultado = servico.buscar_e_gravar(
        Settings(), _faixa(), str(tmp_path / "x.mp3"), engine=MotorLento(), tempo_maximo=0.2
    )
    assert time.monotonic() - inicio < 2
    assert resultado["success"] is False
    assert "tempo esgotado" in resultado["error"]
    assert vistos["network_budget"] == servico.LYRICS_NETWORK_BUDGET
    assert MotorLento.fechado is True


def test_vigia_terminal_so_transitoria(monkeypatch):
    chamadas = {}

    class FakePaths:
        @staticmethod
        def eh_ios():
            return True

    monkeypatch.setattr(cli, "paths_mod", FakePaths)
    import ultra_core.demora as demora

    monkeypatch.setattr(demora, "configurar_demora", lambda **kw: chamadas.update(kw))
    cli._configurar_demora_da_cli(["dl", "x"])
    assert chamadas["tty"] is True
    assert chamadas["limiar_permanente"] == float("inf")
    cli._configurar_demora_da_cli(["dl", "--atalho"])
    assert chamadas["tty"] is False
    assert chamadas["limiar_permanente"] == 30.0


def test_ano_vazio_sem_parenteses_na_pasta_e_nome(tmp_path):
    settings = Settings(directory=str(tmp_path))
    faixa = _faixa(ano=None, data="")
    pasta = pasta_album(settings, faixa, quality_tag="FLAC 16/44.1")
    assert os.path.basename(pasta) == "Delacruz - Álbum Teste [FLAC 16／44.1]"
    assert "()" not in pasta
    settings.track_format = "{track_number}. {title} ({year})"
    assert nome_arquivo(settings, faixa) == "03. tão bem"
    # Ano derivado da data quando o campo ano não veio.
    faixa_data = _faixa(ano=None, data="2024-05-01")
    assert os.path.basename(pasta_album(settings, faixa_data)) == "Delacruz - Álbum Teste (2024)"


@pytest.mark.parametrize("largura", [40, 72])
def test_painel_album_renderizado_com_conteudo(monkeypatch, capsys, largura):
    monkeypatch.setenv("COLUMNS", str(largura))
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False
    settings = Settings(check_storage=False)
    ap = cli._apresentacao(settings)
    _, pares = cli._pares_conteudo(argparse.Namespace(), _Cliente(), Referencia(tipo="album", id="9"))
    cli._emitir_linhas(ap.painel("ÁLBUM", pares=pares))
    saida = capsys.readouterr().out
    assert "Álbum Teste" in saida
    assert "Delacruz" in saida
    assert "7" in saida
    assert "ID" not in saida


def test_gateway_enriquece_genero_data_ano_gravadora_upc_na_publica():
    import httpx

    from deezer_dl.api.cliente import ClienteDeezer

    track_gw = {
        "SNG_ID": "1",
        "SNG_TITLE": "tão bem",
        "ART_NAME": "Delacruz",
        "ALB_TITLE": "Álbum Teste",
        "ALB_ID": "9",
        "DURATION": "185",
        "TRACK_NUMBER": "3",
    }

    def handler(request):
        if request.url.host == "api.deezer.com":
            assert request.url.path == "/album/9"
            return httpx.Response(
                200,
                json={
                    "id": 9,
                    "title": "Álbum Teste",
                    "artist": {"id": 7, "name": "Delacruz"},
                    "release_date": "2026-01-10",
                    "genres": {"data": [{"name": "MPB"}]},
                    "label": "Gravadora X",
                    "nb_tracks": 7,
                    "upc": "123456789012",
                    "record_type": "album",
                    "duration": 1295,
                },
            )
        metodo = request.url.params.get("method", "")
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "token-teste",
                        "USER": {"USER_ID": "42", "BLOG_NAME": "Teste", "OPTIONS": {}},
                    },
                },
            )
        if metodo == "deezer.pageAlbum":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "DATA": {
                            "ALB_ID": "9",
                            "ALB_TITLE": "Álbum Teste",
                            "ART_NAME": "Delacruz",
                            "NB_SONG": 1,
                            # Data do gateway vence: enriquecer não apaga.
                            "DIGITAL_RELEASE_DATE": "2025-12-01",
                        },
                        "SONGS": {"data": [track_gw], "total": 1},
                    },
                },
            )
        return httpx.Response(200, json={"error": {"GATEWAY_ERROR": "inesperado"}, "results": {}})

    cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(handler))
    album = cliente.album("9")
    assert album.genero == "MPB"
    assert album.gravadora == "Gravadora X"
    assert album.upc == "123456789012"
    assert album.record_type == "album"
    assert album.data == "2025-12-01"  # gateway preservado
    assert album.ano == 2025
    faixa = album.faixas[0]
    assert faixa.genero == "MPB"
    assert faixa.data == "2025-12-01"
    assert faixa.ano == 2025
    assert faixa.gravadora == "Gravadora X"
    assert faixa.upc == "123456789012"
    assert cliente.ultimo_fallback_catalogo == "metadados: API pública"
