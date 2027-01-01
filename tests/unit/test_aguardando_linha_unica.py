"""Foto 2026-12-26: "Aguardando" repetido a cada atualização do download.

A linha viva estourava a largura (prefixo "[*] " fora da conta),
quebrava no a-Shell e cada redesenho virava linha permanente, com o
"[10/20] Baixando" colado no fim dela. Progresso agora é uma linha
transitória única agregada; "Aguardando" só em stall/retry real.
"""

from __future__ import annotations

import re

from deezer_dl.cli import _escrever_linha_transitoria, _truncar_visivel

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_truncar_visivel_nunca_ocupa_ultima_coluna():
    texto = "[*] Aguardando: 2 esperas · mais antiga: baixando faixa · Deezer · Doja Cat — slide · 2,6 MiB/17,6 MiB · 15% · 646 KiB/s · restam ~23s · aguardando a rede"
    cortado = _truncar_visivel(texto, 79)
    assert len(_ANSI.sub("", cortado)) <= 79
    assert "…" in cortado and "aguardando a rede" in cortado


def test_truncar_visivel_preserva_ansi_e_texto_curto():
    curto = "\033[38;2;1;2;3m[*] Baixando: \033[0mslide · 15%"
    assert _truncar_visivel(curto, 79) == curto
    longo = "\033[38;2;1;2;3m[*] Baixando: \033[0m" + "x" * 200
    cortado = _truncar_visivel(longo, 79)
    assert len(_ANSI.sub("", cortado)) <= 79
    assert cortado.startswith("\033[38;2;1;2;3m")


def test_linha_transitoria_unica_sobrescreve_sem_quebra(monkeypatch, capsys):
    monkeypatch.setattr("deezer_dl.cli._terminal_vivo", lambda **kw: True)
    monkeypatch.setattr("deezer_dl.cli._largura_terminal", lambda: 80)
    for pct in (15, 20, 38, 51, 91):
        _escrever_linha_transitoria(f"[*] [03/20] Baixando: slide · 2,6 MiB/17,6 MiB · {pct}% · 646 KiB/s")
    saida = capsys.readouterr().err
    # Viva única sobrescrita no mesmo lugar: cada redesenho apaga
    # a linha física e escreve a nova, sem branco próprio e sem
    # nenhuma atualização virar permanente repetida.
    assert saida.count("[*] [03/20] Baixando: slide") == 5
    from deezer_dl import cli

    assert cli._TRANSITORIA_LINHAS == 1  # só a viva, sem branco próprio


def test_arvore_na_ordem_de_conclusao_do_paralelo(capsys):
    """Bloco atômico por faixa, na ordem em que concluiu (qobuz)."""
    from deezer_dl.api.models import Faixa
    from deezer_dl.cli import _emitir_fecho_faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
    from deezer_dl.ui.apresentacao import apresentacao

    faixas = [
        Faixa(id=str(i), titulo=f"faixa{i}", artista="Artista", album="Disco", numero=i) for i in (1, 2, 3)
    ]
    plano = PlanoLote(faixas=faixas, pasta="/tmp")
    settings = Settings(lyrics=False)
    terminal = apresentacao().terminal
    for i in (2, 0, 1):  # conclusão do paralelo fora de ordem
        resultado = ResultadoItem(
            faixa=faixas[i],
            caminho=f"/tmp/{i}.flac",
            posicao_lote=i + 1,
            qualidade_real="FLAC 16bit/44.1kHz",
            tamanho_bytes=10_000_000,
            tempo_download_s=2.0,
        )
        _emitir_fecho_faixa(terminal, settings, plano, resultado, total=3)
    saida = capsys.readouterr().out
    posicoes = [saida.index(f"Concluído: faixa{i}") for i in (3, 1, 2)]
    assert posicoes == sorted(posicoes)
    assert "Arquivo" in saida and "Qualidade" in saida and "Capa" not in saida


def test_truncar_visivel_titulo_cjk_conta_celulas():
    import unicodedata

    texto = "[*] [01/20] Baixando: なのテーゼなのテーゼ · 2,6 MiB/17,6 MiB · 15% · 646 KiB/s"
    cortado = _truncar_visivel(texto, 59)
    celulas = sum(2 if unicodedata.east_asian_width(c) in {"W", "F"} else 1 for c in _ANSI.sub("", cortado))
    assert celulas <= 59
    assert "646 KiB/s" in cortado  # fim preservado


def test_terminal_vivo_stderr_redirecionado_desliga(tmp_path, monkeypatch):
    import sys

    from deezer_dl.cli import _terminal_vivo

    monkeypatch.setattr(sys, "argv", ["dzdl", "dl", "LINK"])
    with open(tmp_path / "erros.log", "w") as log:
        monkeypatch.setattr(sys, "stderr", log)
        assert _terminal_vivo() is False


def test_truncar_nao_fatia_numero_da_velocidade():
    texto = (
        "[*] [03/20] Baixando: chrome hearts (feat. Sully10x) · "
        "9,4 MiB/20,2 MiB · 46% · 646 KiB/s · restam ~17s · 4 faixas"
    )
    cortado = _truncar_visivel(texto, 79)
    assert len(_ANSI.sub("", cortado)) <= 79
    assert "…6 KiB/s" not in cortado
    assert "646 KiB/s" in cortado or "KiB/s" not in cortado


def test_progresso_80_preserva_percentual_e_velocidade_inteiros():
    from deezer_dl.cli import _truncar_visivel

    linha = (
        "\033[35m[*] Baixando:\033[0m [10/20] chrome hearts (feat. Sully10x) "
        "· 12,3 MiB de 26,7 MiB · 46% · 646 KiB/s · restam ~17s"
    )
    visivel = _ANSI.sub("", _truncar_visivel(linha, 79))
    assert len(visivel) <= 79
    assert "46%" in visivel and "646 KiB/s" in visivel


def test_progresso_38_nao_ocupa_ultima_coluna():
    from deezer_dl.cli import _truncar_visivel

    linha = "\033[35m[*] Baixando [10/20]:\033[0m chrome hearts · 46% · 646 KiB/s · restam ~17s"
    visivel = _ANSI.sub("", _truncar_visivel(linha, 37))
    assert len(visivel) <= 37


def test_progresso_38_paralelo_mantem_contagem_de_faixas():
    linha = (
        "\033[35m[*] Baixando [10/20]:\033[0m chrome hearts (feat. Sully10x) "
        "· 46% · 646 KiB/s · restam ~17s · 4 faixas"
    )
    visivel = _ANSI.sub("", _truncar_visivel(linha, 37))
    assert len(visivel) <= 37 and "4 faixas" in visivel
