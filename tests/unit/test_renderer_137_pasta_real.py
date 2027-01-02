"""Renderer único do ultra-core #137 + pasta com qualidade real.

Booklet -> primeiro ``Baixando`` com exatamente um branco, nenhum
branco entre blocos de faixa, paralelo sem ordenação/fila de
exibição (``Baixando``/``Concluído`` à medida que acontecem, sem
``Baixando`` duplicado no fecho nem depois do ``Concluído`` da
mesma faixa), linha viva única nomeando a espera após 5 s e pasta
padrão pelo cálculo centralizado do núcleo em qualquer qualidade
(``[FLAC 16/44.1]``, Hi-Res real, misto sem prometer o teto),
inclusive no ``organize`` sondando os arquivos do álbum.
"""

from __future__ import annotations

import argparse
import os
import re

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
from deezer_dl.downloads.qualidade import etiqueta_pasta, etiqueta_pasta_de_arquivos

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _flac(bits: int, taxa: int) -> bytes:
    """FLAC mínimo com STREAMINFO válido p/ o probe (mutagen)."""
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def _faixas(total=3):
    return [
        Faixa(
            id=str(i),
            titulo=f"Faixa {nome}",
            artista="Artista",
            album="Disco",
            album_id="a1",
            numero=i,
            total_faixas=total,
            ano=2026,
        )
        for i, nome in enumerate(["Um", "Dois", "Três"][:total], start=1)
    ]


def _executar(tmp_path, monkeypatch, *, workers, ordem_conclusao, booklet=True):
    faixas = _faixas()
    settings = Settings(directory=str(tmp_path), max_workers=workers, lyrics=False, check_storage=False)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = True  # painel inicial já saiu
    cli._ultimo_branco_final = False
    if booklet:
        monkeypatch.setattr(
            "deezer_dl.downloads.downloader.preparar_album",
            lambda settings_, plano_: ("Apple", "booklet.pdf"),
        )

    async def baixar_fake(settings_, cliente, plano_, **kw):
        if booklet:
            kw["antes_do_audio"]()
        for indice, faixa in enumerate(plano_.faixas):
            kw["inicio"](indice, faixa)
        resultados = []
        for indice in ordem_conclusao:
            faixa = plano_.faixas[indice]
            resultado = ResultadoItem(
                faixa=faixa,
                caminho=os.path.join(str(tmp_path), f"0{indice + 1}.flac"),
                qualidade_real="FLAC 16bit/44.1kHz",
                tamanho_bytes=10_000_000,
                tempo_download_s=2.0,
                posicao_lote=indice + 1,
            )
            kw["progresso"](resultado)
            kw["concluido"](resultado)
            resultados.append(resultado)
        return sorted(resultados, key=lambda r: r.posicao_lote)

    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: False)
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=True, no_m3u=True)
    codigo = cli._executar_plano(
        args, settings, object(), plano, titulo="Álbum", subtitulo="Artista -- Disco"
    )
    assert codigo == 0


def test_booklet_um_branco_e_paralelo_sem_fila_nem_duplicar(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=3, ordem_conclusao=[2, 0, 1])
    saida = _ANSI.sub("", capsys.readouterr().out)
    linhas = saida.splitlines()
    # Exatamente um branco entre o Concluído do Booklet e o 1º Baixando.
    i_booklet = next(i for i, linha in enumerate(linhas) if "Concluído: booklet.pdf" in linha)
    assert linhas[i_booklet + 1] == ""
    assert "Baixando: Faixa Um" in linhas[i_booklet + 2]
    # Baixando uma vez por faixa, nunca duplicado no fecho.
    for nome in ("Um", "Dois", "Três"):
        assert saida.count(f"Baixando: Faixa {nome}") == 1
        assert saida.count(f"Concluído: Faixa {nome}") == 1
    # Conclusão fora de ordem sai na ordem em que aconteceu (sem
    # fila de exibição segurando quem terminou antes).
    assert saida.index("Concluído: Faixa Três") < saida.index("Concluído: Faixa Um")
    assert saida.index("Concluído: Faixa Um") < saida.index("Concluído: Faixa Dois")
    # Nenhum branco entre blocos de faixa (o único é o do painel
    # do resumo: um branco antes dele).
    i_primeiro = next(i for i, linha in enumerate(linhas) if "Baixando:" in linha)
    i_resumo = next(i for i, linha in enumerate(linhas) if "RESUMO" in linha)
    assert linhas[i_resumo - 1] == ""
    assert "" not in linhas[i_primeiro : i_resumo - 1]


def test_sequencial_sem_baixando_duplicado_no_fecho(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=1, ordem_conclusao=[0, 1, 2], booklet=False)
    saida = _ANSI.sub("", capsys.readouterr().out)
    for nome in ("Um", "Dois", "Três"):
        assert saida.count(f"Baixando: Faixa {nome}") == 1
        assert saida.count(f"Concluído: Faixa {nome}") == 1


def test_viva_unica_nomeia_espera_e_cede_para_etapa_local(monkeypatch):
    from deezer_dl.ui.apresentacao import (
        abrir_vista_faixa,
        adiar_viva_faixa,
        fechar_vista_faixa,
        padrao,
        reset_terminal,
    )

    reset_terminal()
    relogio = [1000.0]
    monkeypatch.setattr(padrao, "relogio", lambda: relogio[0])
    monkeypatch.setattr(padrao, "suporta_linha_viva", lambda: True)
    vivas: list[str] = []
    monkeypatch.setattr(padrao, "step_inline", vivas.append)
    padrao._ultima_permanente_em = relogio[0]
    vista = abrir_vista_faixa(paralelo=True, titulo="Faixa Lenta", indice="01/03")
    try:
        relogio[0] += 4
        assert padrao.verificar_linha_viva_faixa() is False  # antes dos 5 s
        relogio[0] += 3
        assert padrao.verificar_linha_viva_faixa() is True
        assert vivas == ["Aguardando: [01/03] Faixa Lenta · sem atualização há 7s"]
        # Viva de etapas do deezer nomeando: a do núcleo cede.
        adiar_viva_faixa()
        relogio[0] += 3
        assert padrao.verificar_linha_viva_faixa() is False
        assert len(vivas) == 1
    finally:
        fechar_vista_faixa(vista)
        reset_terminal()


def test_etiqueta_pasta_calculo_centralizado(tmp_path):
    from ultra_core.qualidade import QualidadeReal

    flac16 = QualidadeReal(formato="FLAC", bits=16, taxa_hz=44100)
    flac24 = QualidadeReal(formato="FLAC", bits=24, taxa_hz=96000)
    mp3 = QualidadeReal(formato="MP3", bitrate_kbps=320)
    assert etiqueta_pasta([flac16, flac16]) == "FLAC 16/44.1"
    assert etiqueta_pasta([flac24]) == "FLAC 24/96"
    assert etiqueta_pasta([mp3]) == "MP3 320"
    # Misto lista as reais, sem prometer a maior pelas outras.
    assert etiqueta_pasta([flac24, flac16]) == "FLAC 24/96 · 16/44.1"
    assert etiqueta_pasta([flac16, None]) == ""  # desconhecida bloqueia
    # Sondando arquivos reais (organize/download).
    um = tmp_path / "01.flac"
    dois = tmp_path / "02.flac"
    um.write_bytes(_flac(16, 44100))
    dois.write_bytes(_flac(24, 48000))
    assert etiqueta_pasta_de_arquivos([str(um)]) == "FLAC 16/44.1"
    assert etiqueta_pasta_de_arquivos([str(um), str(dois)]) == "FLAC 24/48 · 16/44.1"


def test_pasta_real_em_qualquer_qualidade(tmp_path):
    from deezer_dl.downloads.downloader import _pasta_qualidade_real, pasta_album

    for quality, bits, taxa, etiqueta in (
        (2, 16, 44100, "FLAC 16／44.1"),
        (3, 16, 44100, "FLAC 16／44.1"),  # teto não vira promessa
        (3, 24, 192000, "FLAC 24／192"),
    ):
        base = tmp_path / f"q{quality}-{bits}"
        base.mkdir()
        settings = Settings(directory=str(base), quality=quality)
        faixas = _faixas(2)
        plano = PlanoLote(faixas=faixas, pasta=pasta_album(settings, faixas[0]))
        os.makedirs(plano.pasta)
        resultados = []
        for i, faixa in enumerate(faixas, start=1):
            caminho = os.path.join(plano.pasta, f"0{i}.flac")
            with open(caminho, "wb") as fh:
                fh.write(_flac(bits, taxa))
            resultados.append(ResultadoItem(faixa=faixa, caminho=caminho, posicao_lote=i))
        _pasta_qualidade_real(settings, plano, resultados)
        assert os.path.basename(plano.pasta).endswith(f"[{etiqueta}]"), plano.pasta
        assert all(os.path.isfile(r.caminho) for r in resultados)


def test_organize_sonda_e_nao_divide_album_misto(tmp_path):
    from mutagen.flac import FLAC

    from deezer_dl.biblioteca.local import organizar

    def flac(caminho, numero, bits, taxa):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(_flac(bits, taxa))
        audio = FLAC(str(caminho))
        audio["title"] = f"Faixa {numero}"
        audio["artist"] = "Artista"
        audio["albumartist"] = "Artista"
        audio["album"] = "Disco"
        audio["tracknumber"] = str(numero)
        audio["date"] = "2026"
        audio.save()

    origem = tmp_path / "bagunca"
    flac(origem / "solta1.flac", 1, 24, 96000)
    flac(origem / "solta2.flac", 2, 16, 44100)
    # Capa/booklet do álbum: moram com as faixas, na pasta única.
    (origem / "cover.jpg").write_bytes(b"capa")
    (origem / "booklet.pdf").write_bytes(b"booklet")
    (origem / "Disco - Tracklist.txt").write_text("creditos", encoding="utf-8")
    movidos, erros = organizar(
        str(tmp_path),
        folder_format=Settings().folder_format,
        track_format=Settings().track_format,
    )
    assert not erros
    # Uma pasta só: dividir por qualidade quebraria o álbum em
    # pastas parciais e separaria capa/booklet das faixas; a
    # etiqueta lista as qualidades reais mistas sondadas, sem
    # prometer o teto, e a ordem das faixas se preserva.
    destino = tmp_path / "Album" / "Artista - Disco (2026) [FLAC 24／96 · 16／44.1]"
    assert (destino / "01. Faixa 1.flac").is_file()
    assert (destino / "02. Faixa 2.flac").is_file()
    assert (destino / "cover.jpg").is_file()
    assert (destino / "booklet.pdf").is_file()
    assert (destino / "Disco - Tracklist.txt").is_file()
    assert len(movidos) == 5
