"""Fatia A da fase 3: vista única, índice/painel/resumo do qobuz.

Terminal/apresentação são singleton configurável (accent/densidade/
layout/quiet persistem painel → árvore → resumo, sem vazar entre
comandos/testes); índice de exibição via ``format_index`` do núcleo
(álbum 1 disco, multi-disco, faixa avulsa com/sem total, playlist)
em largada/ramos/fecho/existente/erro/resumo, sem sufixo no título;
painel depois de planejar com Destino relativo à base, ``Máx. no
catálogo`` só com prova ``filesize_flac``, rótulo único de qualidade
e sem ``Espaço livre``; resumo com item só título, sem contadores
extras e qualidade real agrupada, nunca o teto.
"""

from __future__ import annotations

import argparse
import os
import re

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import Referencia
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, planejar_album, planejar_playlist
from deezer_dl.ui import apresentacao as ui
from deezer_dl.ui.apresentacao import (
    apresentacao,
    configure,
    destino_relativo,
    padrao,
    reset_terminal,
    terminal,
)

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _faixa(**kwargs) -> Faixa:
    base = dict(
        id="1",
        titulo="Um",
        artista="Artista",
        album="Disco",
        album_id="a1",
        numero=1,
        total_faixas=3,
        ano=2026,
    )
    base.update(kwargs)
    return Faixa(**base)


def _executar(tmp_path, monkeypatch, faixas, *, titulo="Álbum", playlist=False, workers=1, resultados=None):
    """``_executar_plano`` com baixar_fake (sucesso/existente/falha)."""
    settings = Settings(directory=str(tmp_path), max_workers=workers, lyrics=False, check_storage=False)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False

    async def baixar_fake(settings_, cliente, plano_, **kw):
        saida = []
        for indice, faixa in enumerate(plano_.faixas):
            kw["inicio"](indice, faixa)
            resultado = (resultados or {}).get(
                indice,
                ResultadoItem(
                    faixa=faixa,
                    caminho=os.path.join(str(tmp_path), f"{indice + 1:02d}. {faixa.titulo}.flac"),
                    qualidade_real="FLAC 16bit/44,1kHz",
                    posicao_lote=indice + 1,
                ),
            )
            resultado.posicao_lote = indice + 1
            kw["concluido"](resultado)
            saida.append(resultado)
        return saida

    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: False)
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=True, no_m3u=True)
    return cli._executar_plano(
        args, settings, object(), plano, titulo=titulo, subtitulo="Artista -- Disco", playlist=playlist
    )


def test_singleton_identidade_e_persistencia():
    assert terminal() is padrao and terminal("") is padrao
    assert apresentacao() is apresentacao()
    assert apresentacao().terminal is padrao
    configure("255;0;0", ui_density="compact", layout="tabela", quiet=True)
    # Painel → árvore → resumo: nada reconfigura por chamada.
    assert terminal().accent.rgb == (255, 0, 0)
    assert terminal().quiet is True and terminal().layout_interativo == "tabela"
    assert apresentacao().largura == 48
    assert ui.quiet_ativo() is True
    # Reset do comando/teste volta ao padrão na mesma instância.
    reset_terminal()
    assert terminal() is padrao and terminal().quiet is False
    assert terminal().accent.rgb != (255, 0, 0) and apresentacao().largura != 48


def test_cores_no_ashell_mesmo_quando_stdout_nao_e_tty(monkeypatch, tmp_path):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("DEEZER_DL_ATALHO", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr("deezer_dl.ui.apresentacao.paths_mod.eh_ios", lambda: True)
    monkeypatch.setattr("sys.argv", ["deezer-dl"])
    monkeypatch.setattr("sys.stdout", type("Pipe", (), {"isatty": lambda _self: False})())
    reset_terminal()
    assert terminal().cor_ligada

    monkeypatch.setenv("DEEZER_DL_ATALHO", "1")
    assert not ui._detectar_cor_execucao()
    monkeypatch.delenv("DEEZER_DL_ATALHO")
    monkeypatch.setattr("sys.argv", ["deezer-dl", "config", "reset", "--atalho"])
    assert not ui._detectar_cor_execucao()
    monkeypatch.setattr("sys.argv", ["deezer-dl"])

    with (tmp_path / "saida.txt").open("w", encoding="utf-8") as arquivo:
        monkeypatch.setattr("sys.stdout", arquivo)
        assert not ui._detectar_cor_execucao()

    monkeypatch.setattr("sys.stdout", type("Pipe", (), {"isatty": lambda _self: False})())
    monkeypatch.setenv("NO_COLOR", "1")
    reset_terminal()
    assert not terminal().cor_ligada


def test_singleton_linha_aviso_prompt_mesma_vista(monkeypatch, capsys):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    configure("255;0;0")
    ui.emitir_linha("Linha: de teste")
    ui.emitir_aviso("Aviso: de teste")
    captura = capsys.readouterr()
    saida = captura.out + captura.err + ui.prompt("Escolha")
    # Accent configurado uma vez vale p/ linha/aviso/prompt (38;2;255;0;0).
    assert saida.count("38;2;255;0;0") >= 3


def test_indice_matriz_qobuz():
    indice = cli._indice_exibicao
    assert indice(_faixa(numero=1, total_faixas=3), 1, 3) == "[01/03]"
    assert indice(_faixa(numero=1, disco=2, total_discos=2), 4, 6) == "[02.01]"
    assert indice(_faixa(numero=3, total_faixas_album=12), 1, 1, contexto="faixa") == "[03/12]"
    assert indice(_faixa(numero=3, total_faixas=0), 1, 1, contexto="faixa") == "[03]"
    assert indice(_faixa(numero=1, disco=2, total_discos=2), 1, 1, contexto="faixa") == "[02.01]"
    assert indice(_faixa(numero=1, total_faixas=20), 1, 20, contexto="playlist") == "[01/20]"
    # Multi-disco sem total_discos no catálogo: máximo do plano.
    plano = PlanoLote(
        faixas=[_faixa(id="1", numero=1, disco=1), _faixa(id="2", numero=1, disco=2)],
        pasta="/tmp",
    )
    assert cli._indices_exibicao(plano, "album") == ["[01.01]", "[02.01]"]


def test_multi_disco_sequencial_existente_falha_resumo(tmp_path, monkeypatch, capsys):
    faixas = [
        _faixa(id="1", titulo="Um", numero=1, disco=2, total_discos=2, explicita=True),
        _faixa(id="2", titulo="Dois", numero=2, disco=2, total_discos=2),
        _faixa(id="3", titulo="Três", numero=3, disco=2, total_discos=2),
    ]
    resultados = {
        1: ResultadoItem(
            faixa=faixas[1],
            caminho=str(tmp_path / "02. Dois.flac"),
            pulada=True,
            qualidade_real="FLAC 16bit/44,1kHz",
        ),
        2: ResultadoItem(faixa=faixas[2], erro="HTTP 404 no stream"),
    }
    assert _executar(tmp_path, monkeypatch, faixas, resultados=resultados) == 1
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "[02.01] Baixando: Um" in saida
    assert "[02.01] └─ Concluído: Um" in saida
    assert "[02.02] Pulando: 02. Dois.flac" in saida
    assert "[02.03] Erro: HTTP 404" in saida
    # Resumo: mesmo índice, item só título (sem artista/[E]/sufixo).
    junto = " ".join(saida.replace("│", " ").split())
    assert "[02.01] Um" in junto and "[02.02] Dois" in junto and "[02.03] Três" in junto
    assert "faixa 01 do álbum" not in saida and "Um - Artista" not in junto
    # Sem contadores extras do desenho antigo.
    for extra in ("Completados", "Preservados", "Incompletos", "Corrompidos"):
        assert extra not in saida


def test_multi_disco_paralelo_bloco(tmp_path, monkeypatch, capsys):
    faixas = [_faixa(id="1", titulo="Um", numero=1, disco=2, total_discos=2)]
    assert _executar(tmp_path, monkeypatch, faixas, workers=4) == 0
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "[02.01] └─ Concluído: Um" in saida
    assert "[02.01] Um" in " ".join(saida.replace("│", " ").split())


def test_faixa_avulsa_indice_com_e_sem_total(tmp_path, monkeypatch, capsys):
    faixa = _faixa(numero=3, total_faixas=0, total_faixas_album=12, explicita=True)
    assert _executar(tmp_path, monkeypatch, [faixa], titulo="Faixa") == 0
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "[03/12] Baixando: Um" in saida and "[03/12] └─ Concluído: Um" in saida
    assert "faixa 03 do álbum" not in saida
    assert "[03/12] Um" in " ".join(saida.replace("│", " ").split())

    faixa = _faixa(numero=3, total_faixas=0, total_faixas_album=0)
    assert _executar(tmp_path, monkeypatch, [faixa], titulo="Faixa") == 0
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "[03] Baixando: Um" in saida and "[03/01]" not in saida


def test_playlist_indice_posicao_total(tmp_path, monkeypatch, capsys):
    faixas = [
        _faixa(id=str(i), titulo=f"Faixa {i}", numero=i, total_faixas=20, album=f"Álbum {i}") for i in (1, 2)
    ]
    assert _executar(tmp_path, monkeypatch, faixas, titulo="Playlist", playlist=True) == 0
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "[01/20] Baixando: Faixa 1" in saida and "[02/20] Baixando: Faixa 2" in saida
    assert "RESUMO DA PLAYLIST" in saida
    junto = " ".join(saida.replace("│", " ").split())
    assert "[01/20] Faixa 1" in junto and "[02/20] Faixa 2" in junto


def _pares(settings, tipo, plano):
    return cli._pares_painel(settings, Referencia(tipo=tipo, id="x"), [("Álbum", "Disco")], plano)


def test_painel_album_destino_relativo_e_ordem(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    faixas = [_faixa(id="1", numero=1, filesize_flac=100), _faixa(id="2", numero=2, filesize_flac=100)]
    plano = planejar_album(settings, None, faixas)
    pares = _pares(settings, "album", plano)
    rotulos = [rotulo for rotulo, _ in pares]
    assert rotulos[-3:] == ["Qualidade pedida", "Modo", "Destino"]
    assert "Máx. no catálogo" not in rotulos
    assert dict(pares)["Qualidade pedida"] == "FLAC"  # rótulo único, sem "FLAC (FLAC)"
    esperado = os.path.relpath(plano.pasta, str(tmp_path)).replace(os.sep, "/")
    # DESTINO com a qualidade prevista igual à pasta final ([FLAC]),
    # não a pasta do plano ainda sem etiqueta.
    assert dict(pares)["Destino"] == f"{esperado} [FLAC]"
    assert "Espaço livre" not in rotulos


def test_painel_album_pasta_legada_adotada(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa(
        artista="Earth, Wind & Fire", artista_album="Earth, Wind & Fire", album="Álbum", ano=2020, numero=3
    )
    legada = tmp_path / "Earth, Wind & Fire - Álbum (2020)"
    legada.mkdir()
    (legada / "03. Um.mp3").write_bytes(b"mp3")
    plano = planejar_album(settings, None, [faixa])
    assert plano.pasta == str(legada)
    assert dict(_pares(settings, "album", plano))["Destino"] == "Earth, Wind & Fire - Álbum (2020) [FLAC]"


def test_painel_playlist_destino_relativo(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    plano = planejar_playlist(settings, None, "Minha Lista", [_faixa(filesize_flac=10)])
    pares = dict(_pares(settings, "playlist", plano))
    esperado = os.path.relpath(plano.pasta, str(tmp_path)).replace(os.sep, "/")
    assert pares["Destino"] == esperado and "Minha Lista" in esperado
    assert "Máx. no catálogo" not in pares


def test_painel_faixa_sem_modo_destino(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=3)
    plano = planejar_album(settings, None, [_faixa(filesize_flac=10)], completo=False)
    pares = _pares(settings, "track", plano)
    rotulos = [rotulo for rotulo, _ in pares]
    assert "Modo" not in rotulos and "Destino" not in rotulos
    # Divergência imposta: pedida mantida (entregue desconhecida).
    assert dict(pares)["Qualidade pedida"] == "FLAC Hi-Res (teto 24/192)"
    assert "Máx. no catálogo" not in dict(pares)


def test_painel_largura_40(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "40")
    monkeypatch.setenv("NO_COLOR", "1")
    settings = Settings(directory=str(tmp_path), quality=2, check_storage=False)
    plano = planejar_album(settings, None, [_faixa(filesize_flac=10)])
    cli._emitir_painel(settings, Referencia(tipo="album", id="a1"), [("Álbum", "Disco")], plano)
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert all(len(linha) <= 40 for linha in saida.splitlines())
    assert "DESTINO" in saida and "Espaço" not in saida and "FLAC (FLAC)" not in saida


def test_destino_relativo_fora_da_base_curto():
    assert destino_relativo("/base/Album/X", "/base") == "Album/X"
    assert destino_relativo("/outra/X", "/base") == "/outra/X"
    assert destino_relativo("/base", "/base") == "/base"


def test_resumo_qualidade_mista_agrupada_e_uniforme(tmp_path, monkeypatch, capsys):
    faixas = [_faixa(id=str(i), titulo=f"Faixa {i}", numero=i) for i in (1, 2, 3)]
    resultados = {
        0: ResultadoItem(
            faixa=faixas[0], caminho=str(tmp_path / "01.flac"), qualidade_real="FLAC 24bit/96kHz"
        ),
        1: ResultadoItem(
            faixa=faixas[1], caminho=str(tmp_path / "02.flac"), qualidade_real="FLAC 16bit/44,1kHz"
        ),
        2: ResultadoItem(faixa=faixas[2], caminho=str(tmp_path / "03.flac"), qualidade_real=""),
    }
    assert _executar(tmp_path, monkeypatch, faixas, resultados=resultados) == 0
    saida = _ANSI.sub("", capsys.readouterr().out)
    junto = " ".join(saida.replace("│", " ").split())
    assert (
        "Qualidade entregue: FLAC 24bit/96kHz · 1 faixa · FLAC 16bit/44,1kHz · 1 faixa "
        "· qualidade desconhecida · 1 faixa"
    ) in junto
    # Misto: detalhe do item repete a qualidade real de cada um.
    assert "[01/03] Faixa 1 — FLAC 24bit/96kHz" in junto
    assert "[03/03] Faixa 3 — qualidade desconhecida" in junto

    assert _executar(tmp_path, monkeypatch, faixas[:2]) == 0
    junto = " ".join(_ANSI.sub("", capsys.readouterr().out).replace("│", " ").split())
    assert "Qualidade entregue: FLAC 16bit/44,1kHz · 2 faixas" in junto
    # Uniforme: item só título, sem repetir qualidade no detalhe.
    assert "[01/03] Faixa 1 —" not in junto


def test_quiet_paralelo_falha_e_estado_nao_calam(tmp_path, monkeypatch, capsys):
    # Devin PR #59: vista única com quiet ligado não pode descartar
    # o bloco da falha paralela nem o Estado acionável do existente.
    from deezer_dl.ui.apresentacao import definir_quiet

    faixas = [_faixa(id="1", titulo="Um", numero=1), _faixa(id="2", titulo="Dois", numero=2)]
    resultados = {
        0: ResultadoItem(faixa=faixas[0], erro="sem prévia oficial"),
        1: ResultadoItem(
            faixa=faixas[1],
            caminho=str(tmp_path / "02. Dois.flac"),
            pulada=True,
            qualidade_real="FLAC 16bit/44,1kHz",
            estado="existente incompleto",
            detalhe_estado="restante capa; ação: dl --force",
        ),
    }
    definir_quiet(True)
    try:
        codigo = _executar(tmp_path, monkeypatch, faixas, workers=4, resultados=resultados)
    finally:
        definir_quiet(False)
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert codigo == 1
    assert "Não concluída: Um" in saida and "sem prévia oficial" in saida
    assert "Pulando: 02. Dois.flac" in saida and "dl --force" in saida
    assert "Baixando:" not in saida and "RESUMO" not in saida


def test_blacklist_primeira_faixa_nao_define_pasta(tmp_path, monkeypatch, capsys):
    # Devin PR #59: plano definitivo depois da blacklist; modelo
    # {artist}/{album} usa a primeira faixa mantida, não a excluída.
    from deezer_dl.api.models import Album

    faixas = [
        _faixa(id="1", titulo="Excluída", artista="Ana", artista_album="Ana", album="Coletânea", numero=1),
        _faixa(id="2", titulo="Mantida", artista="Beto", artista_album="Beto", album="Coletânea", numero=2),
    ]
    album = Album(id="a1", titulo="Coletânea", artista="Vários", faixas=faixas, total_faixas=2)
    blacklist = tmp_path / "blacklist.txt"
    blacklist.write_text("Excluída\n", encoding="utf-8")
    settings = Settings(
        directory=str(tmp_path),
        check_storage=False,
        folder_format="{artist}/{album}",
        blacklist=str(blacklist),
    )
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(cli, "_buscar_catalogo", lambda args_, cliente, tipo, item_id: album)
    planos = []

    async def executar_fake(args_, settings_, cliente, plano, **kw):
        planos.append(plano)
        return 0

    monkeypatch.setattr(cli, "_executar_plano", executar_fake)
    args = argparse.Namespace(atalho=False, quiet=False)
    assert cli._baixar_ref(args, settings, object(), Referencia(tipo="album", id="a1")) == 0
    assert planos and planos[0].pasta == os.path.join(str(tmp_path), "Beto", "Coletânea")
    assert [f.titulo for f in planos[0].faixas] == ["Mantida"]
    saida = _ANSI.sub("", capsys.readouterr().out)
    # Ordem visual: painel (Destino da pasta definitiva) → aviso.
    assert "Beto/Coletânea" in saida
    assert saida.index("DESTINO") < saida.index("Pulado: Ana")
