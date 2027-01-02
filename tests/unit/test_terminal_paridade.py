"""Organização visual do terminal igual à do qobuz (foto 2026-12-25).

Painéis/etapas/árvore/resumo com respiro entre blocos, destino de
container iOS encurtado e quebrando dentro do painel no estreito,
árvore idêntica à do qobuz (sequencial com ramos ao vivo, paralelo
com bloco atômico na ordem de conclusão, sem ramo Capa nem linha
agregada), letra com provedor e sincronização, e qualidade real
Hi-Res (24bit) sem prometer o teto quando veio 16bit.
"""

from __future__ import annotations

import argparse
import os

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

    def buscar(settings, faixa, caminho, **kwargs):
        from deezer_dl.tags import escrita

        escrita.gravar_valores(caminho, {"LYRICS": ["[00:01.00] verso sincronizado"]})
        return {
            "success": True,
            "source": "LRCLIB",
            "synchronized": True,
            "lyrics_format": "lrc",
            "lyrics_location": "embutida",
        }

    monkeypatch.setattr(letras, "buscar_e_gravar", buscar)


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
    # Painel real, depois de planejar: Destino é a pasta do plano
    # relativa à base (qobuz), nunca a raiz com UUID do container.
    from deezer_dl.api.referencia import Referencia

    cli._emitir_painel(
        settings,
        Referencia(tipo=tipo, id="a1"),
        [("Álbum", "Álbum Teste"), ("Artista", "Artista"), ("Faixas", str(total))],
        plano,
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
    # Respiro: painel -> largadas e árvore -> resumo nunca colados.
    assert "\n\n[01/02] Baixando:" in saida or "\n\n[02/02] Baixando:" in saida
    assert "\n\n╭─ RESUMO DO ÁLBUM" in saida
    if workers == 1:
        # Sem branco entre blocos de faixa (Baixando/Concluído):
        # respiro só do painel/resumo.
        assert "\n\n[02/02] Baixando:" not in saida
    # Sem nota de reuso da capa na largada (idêntico ao qobuz);
    # sem ramo Capa na árvore e sem linha agregada/"Buscando letra".
    junto = " ".join(saida.split())
    assert "capa uma vez por álbum" not in junto
    assert "reutilizada nas faixas" not in junto
    assert "├─ Capa" not in saida and "└─ Capa" not in saida
    assert "Buscando letra" not in saida and "Aguardando:" not in saida
    # Destino relativo à base (pasta do plano), sem raiz/UUID.
    assert "DESTINO" in saida and "Álbum Teste" in saida
    assert "~/Documents" not in saida
    assert "UUID-1234" not in saida
    # Letra com provedor/sincronia na árvore.
    assert "LRCLIB" in saida and "sincronizada" in saida
    # Qualidade real: 24bit entregue aparece; 16bit com aviso de
    # fallback do teto Hi-Res, nunca prometido como Hi-Res.
    assert "FLAC 24bit/96kHz" in saida
    assert "FLAC 16bit/44,1kHz" in saida
    assert "fallback:" in saida
    if workers == 1:
        # Sequencial: ramos ao vivo e um só └─ por faixa.
        assert "├─ Áudio transferido" in saida
        assert "Procurando letras" not in saida
        assert "├─ Letras:" in saida and "├─ Qualidade" in saida
        # Álbum tem também o fecho do booklet, antes das faixas.
        assert saida.count("└─ Concluído:") == (3 if tipo == "album" else 2)
        if tipo == "album":
            assert saida.index("Gerando Digital Booklet...") < saida.index("Baixando:")
    elif largura >= 60:
        # Paralelo largo: bloco atômico com ramos rotulados do qobuz.
        assert "Arquivo" in saida and "Origem" in saida
        assert "Letras" in saida and "Qualidade" in saida


def test_render_faixa_unica_estreita(tmp_path, monkeypatch, capsys, _letra):
    saida = _executar(tmp_path, monkeypatch, capsys, largura=40, workers=1, tipo="album", total=1)
    assert "[01/01] Baixando:" in saida
    assert "Concluído:" in saida
    assert "LRCLIB" in saida
    assert all(len(linha) <= 40 for linha in saida.splitlines())


def test_existente_mostra_capa_letra_da_tag(tmp_path, monkeypatch, capsys, _letra):
    _executar(tmp_path, monkeypatch, capsys, largura=72, workers=1, qualidade=2)
    # Segunda execução: tudo já existe; árvore lê capa/letra da tag.
    # Capa Deezer sem prova Apple = existente preservado: código 0,
    # fora de retry eterno, com motivo/ação no Estado (sonda fase 2).
    saida = _executar(tmp_path, monkeypatch, capsys, largura=72, workers=1, qualidade=2, esperado=0)
    assert "existente" in saida and "[E]" not in saida.split("existente")[0][-20:]
    assert "LRCLIB" in saida and "sincronizada" in saida
    assert "Deezer" in saida
