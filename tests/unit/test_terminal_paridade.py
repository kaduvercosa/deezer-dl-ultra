"""Organização visual do terminal igual à do qobuz (foto 2026-12-25).

Painéis/etapas/árvore/resumo com respiro entre blocos, destino de
container iOS encurtado e quebrando dentro do painel no estreito,
capa/letra com provedor e sincronização na árvore e no resumo, e
qualidade real Hi-Res (24bit) sem prometer o teto quando veio 16bit.
"""

from __future__ import annotations

import argparse
import os
import re

import pytest

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import planejar_album, planejar_playlist
from deezer_dl.ui.apresentacao import destino_curto

CONTAINER = (
    "/var/mobile/Containers/Data/Application/12345678-1234-1234-1234-123456789ABC/Documents/Deezer Downloads"
)


def _flac(bits: int, taxa: int) -> bytes:
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


class _Cliente:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        bits, taxa = (24, 96000) if faixa.id == "1" else (16, 44100)
        return _flac(bits, taxa), "FLAC", ".flac", "FLAC"

    def baixar_capa(self, url):
        return b"\xff\xd8\xff\xe0capa"


def _faixas(total: int = 2) -> list[Faixa]:
    return [
        Faixa(
            id=str(i),
            titulo=f"Faixa {i} Bem Longa Para Quebrar No Estreito",
            artista="Artista",
            album="Álbum Teste",
            album_id="a1",
            numero=i,
            total_faixas=total,
            ano=2026,
            capa_url="https://exemplo/capa.jpg",
        )
        for i in range(1, total + 1)
    ]


@pytest.fixture()
def _letra(monkeypatch):
    import deezer_dl.letras.servico as letras

    monkeypatch.setattr(
        letras,
        "buscar_e_gravar",
        lambda settings, faixa, caminho, **kwargs: {
            "success": True,
            "source": "LRCLIB",
            "synchronized": True,
            "lyrics_format": "lrc",
            "lyrics_location": "embutida",
        },
    )


def _executar(
    tmp_path, monkeypatch, capsys, *, largura, workers, tipo="album", total=2, qualidade=3, esperado=0
):
    monkeypatch.setenv("COLUMNS", str(largura))
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False
    destino = os.path.join(
        str(tmp_path),
        "Containers/Data/Application/UUID-1234/Documents/Deezer Downloads",
    )
    settings = Settings(directory=destino, quality=qualidade, max_workers=workers, check_storage=False)
    faixas = _faixas(total)
    plano = (
        planejar_playlist(settings, _Cliente(), "Minha Playlist", faixas)
        if tipo == "playlist"
        else planejar_album(settings, _Cliente(), faixas)
    )
    ap = cli._apresentacao(settings)
    cli._emitir_linhas(
        ap.painel(
            "ÁLBUM",
            pares=[
                ("ID", "a1"),
                ("Destino", destino_curto(settings.directory)),
                ("Modo", "Sequencial (1 worker)" if workers == 1 else f"Paralelo ({workers} workers)"),
            ],
        )
    )
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=False, no_m3u=False)
    codigo = cli._executar_plano(
        args,
        settings,
        _Cliente(),
        plano,
        titulo="Álbum",
        subtitulo="Artista -- Álbum Teste",
        playlist=tipo == "playlist",
    )
    assert codigo == esperado
    return capsys.readouterr().out


def test_destino_curto_container_ios_e_home(monkeypatch, tmp_path):
    assert destino_curto(CONTAINER) == "~/Documents/Deezer Downloads"
    assert destino_curto(CONTAINER + "/Artista - Álbum") == "~/Documents/Deezer Downloads/Artista - Álbum"
    # HOME e USERPROFILE juntos: expanduser no Windows usa
    # USERPROFILE e ignora HOME (mesmo padrão de test_container_ios).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert destino_curto(str(tmp_path / "Musica")) == "~/Musica"
    # Caminho Windows com drive e caixa diferente da home gravada.
    monkeypatch.setenv("USERPROFILE", r"C:\Users\Eduardo")
    assert destino_curto(r"C:\Users\Eduardo\Music\Deezer Downloads") == "~/Music/Deezer Downloads"
    assert destino_curto(r"c:\users\eduardo\Music") == "~/Music"
    assert destino_curto("/Volumes/Externo/Musica") == "/Volumes/Externo/Musica"
    assert destino_curto("") == ""


@pytest.mark.parametrize("largura", [40, 72])
@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize("tipo", ["album", "playlist"])
def test_render_album_playlist_sequencial_paralelo(
    tmp_path, monkeypatch, capsys, _letra, largura, workers, tipo
):
    saida = _executar(tmp_path, monkeypatch, capsys, largura=largura, workers=workers, tipo=tipo)
    linhas = saida.splitlines()
    # Nada vaza da largura do terminal (painel/árvore quebram dentro).
    assert all(len(linha) <= largura for linha in linhas), [linha for linha in linhas if len(linha) > largura]
    # Respiro: painel, etapa de capa, largadas, árvore e resumo
    # nunca colados um no outro.
    assert "╰" in saida and "\n\nCapa:" in saida
    assert "\n\n[01/02] Baixando:" in saida or "\n\n[02/02] Baixando:" in saida
    assert re.search(r"\n\n\[0[12]/02\] └─ Concluído:", saida)
    assert "\n\n╭─ Álbum" in saida
    # Destino curto, sem UUID do container.
    assert "~/Documents/Deezer" in saida
    assert "UUID-1234" not in saida
    # Capa e letra com provedor/sincronia na árvore e no resumo.
    assert "LRCLIB" in saida and "sincronizada" in saida
    assert "reutilizada do álbum" in saida
    assert "capa Deezer" in " ".join(saida.replace("│", " ").split()) and "letra LRCLIB" in " ".join(
        saida.replace("│", " ").split()
    )
    # Qualidade real: 24bit entregue aparece; 16bit com aviso de
    # fallback do teto Hi-Res, nunca prometido como Hi-Res.
    assert "FLAC 24bit/96kHz" in saida
    assert "FLAC 16bit/44,1kHz" in saida
    assert "fallback:" in saida
    if largura >= 60:
        assert "Arquivo" in saida and "Letras" in saida and "Capa" in saida and "Qualidade" in saida


def test_render_faixa_unica_estreita(tmp_path, monkeypatch, capsys, _letra):
    saida = _executar(tmp_path, monkeypatch, capsys, largura=40, workers=1, tipo="album", total=1)
    assert "[01/01] Baixando:" in saida
    assert "Concluído:" in saida
    assert "LRCLIB" in saida
    assert all(len(linha) <= 40 for linha in saida.splitlines())


def test_existente_mostra_capa_letra_da_tag(tmp_path, monkeypatch, capsys, _letra):
    _executar(tmp_path, monkeypatch, capsys, largura=72, workers=1, qualidade=2)
    # Segunda execução: tudo já existe; árvore lê capa/letra da tag.
    # Capa Deezer sem prova Apple = existente incompleto: código 1
    # (não é sucesso silencioso; item fica p/ retry/--force).
    saida = _executar(tmp_path, monkeypatch, capsys, largura=72, workers=1, qualidade=2, esperado=1)
    assert "existente" in saida and "[E]" not in saida.split("existente")[0][-20:]
    assert "LRCLIB" in saida and "sincronizada" in saida
    assert "Deezer" in saida
