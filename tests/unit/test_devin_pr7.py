"""Regressões dos 8 apontamentos do devin no PR #7 (fatia 2).

Sync incremental x M3U/pendências, watch sem --force, numeração com
--limit e edições misturadas, --dry-run da busca, kbps da prévia,
seletor textual e scan parcial. Tudo offline, cliente falso.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os

from deezer_dl.api.models import Faixa, Playlist, ResultadoBusca
from deezer_dl.biblioteca.local import comparar_catalogo, letra_embutida, retag_agrupado
from deezer_dl.cli import busca as busca_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _faixa(fid: str, titulo: str, numero: int, **kw) -> Faixa:
    kw.setdefault("total_faixas", 3)
    kw.setdefault("album_id", "9")
    return Faixa(
        id=fid,
        titulo=titulo,
        artista="Artista",
        album="Álbum",
        numero=numero,
        **kw,
    )


def _mp3(caminho, faixa: Faixa, **kw) -> str:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), faixa, **kw)
    return str(caminho)


# -- 1. sync incremental não perde M3U nem pendências -------------------------


def _cenario_sync(tmp_path, monkeypatch, *, favoritos: bool):
    import deezer_dl.cli as cli

    cfg = tmp_path / "cfg"
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(cfg))
    destino = tmp_path / "saida"
    assert cli.main(["config", "set", "directory", str(destino)]) == 0
    faixas = [_faixa("1", "Um", 1), _faixa("2", "Dois", 2), _faixa("3", "Tres", 3)]
    pasta = destino / ("Favoritos" if favoritos else "Mix")
    # A baixada, B pendente na sentinela, C ainda nem existe na conta.
    _mp3(pasta / "01. Um.mp3", faixas[0], qualidade_real="MP3 prévia 30s · 128 kbps")
    (pasta / "playlist.m3u").write_text("#EXTM3U\n01. Um.mp3\n", encoding="utf-8")
    contexto = "playlist-id:favoritos:Favoritos" if favoritos else "playlist-id:99:Mix"
    (pasta / ".missing.txt").write_text(
        f"#contexto:{contexto}\n#preview:1\n#faixa:1|1|3|01. Um.mp3\n#faixa:2|2|3|02. Dois.mp3\n2\n",
        encoding="utf-8",
    )
    chave = "favoritos" if favoritos else "playlist:99"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "sync-estado.json").write_text(json.dumps({chave: ["1", "2"]}), encoding="utf-8")

    class ClienteFake:
        tem_arl = False

        def playlist(self, playlist_id):
            return Playlist(id="99", titulo="Mix", faixas=list(faixas))

        def favoritos_faixas(self, limite=1000):
            return list(faixas)

        def baixar_preview(self, faixa):
            return MP3

        def baixar_capa(self, url):
            return b"\xff\xd8\xff" + b"\x00" * 50

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake())
    if favoritos:
        codigo = cli.main(["sync-favorites", "--preview", "--download-new", "-y"])
    else:
        codigo = cli.main(
            ["sync-playlist", "https://www.deezer.com/playlist/99", "--preview", "--download-new", "-y"]
        )
    assert codigo == 0
    m3u = (pasta / "playlist.m3u").read_text(encoding="utf-8").splitlines()
    # M3U da coleção completa: A continua, C entra na ordem, B (sem
    # arquivo) não entra -- mas a pendência dela não some do retry.
    assert m3u == ["#EXTM3U", "01. Um.mp3", "03. Tres.mp3"]
    sentinela = (pasta / ".missing.txt").read_text(encoding="utf-8")
    assert "\n2\n" in sentinela
    assert "#faixa:2|2|3|02. Dois.mp3" in sentinela
    assert "#faixa:3|3|3|03. Tres.mp3" in sentinela


def test_devin_sync_playlist_incremental_preserva_m3u_e_pendencia(tmp_path, monkeypatch):
    _cenario_sync(tmp_path, monkeypatch, favoritos=False)


def test_devin_sync_favoritos_incremental_preserva_m3u_e_pendencia(tmp_path, monkeypatch):
    _cenario_sync(tmp_path, monkeypatch, favoritos=True)


def test_devin_sync_colecao_remove_quem_saiu_sem_perder_pendencia(tmp_path):
    import deezer_dl.cli as cli
    from deezer_dl.downloads.downloader import (
        ResultadoItem,
        gravar_capa_e_sentinela,
        planejar_playlist,
    )

    settings = Settings(directory=str(tmp_path), preview=True)
    um, dois, tres = (_faixa("1", "Um", 1), _faixa("2", "Dois", 2), _faixa("3", "Tres", 3))
    plano = planejar_playlist(settings, None, "Mix", [tres], colecao_completa=[um, dois, tres])
    pasta = tmp_path / "Playlist" / "Mix"
    _mp3(pasta / "01. Um.mp3", um)
    caminho_tres = _mp3(pasta / "03. Tres.mp3", tres)
    (pasta / ".missing.txt").write_text(
        "#contexto:playlist-id:99:Mix\n#preview:1\n"
        "#faixa:1|1|3|01. Um.mp3\n#faixa:2|2|3|02. Dois.mp3\n"
        "#faixa:4|4|3|04. Quatro.mp3\n2\n4\n",
        encoding="utf-8",
    )
    resultados = [ResultadoItem(faixa=tres, caminho=caminho_tres)]
    gravar_capa_e_sentinela(settings, plano, resultados, None, contexto="playlist-id:99:Mix", preview=True)
    cli._gravar_m3u(plano, resultados, settings)
    sentinela = (pasta / ".missing.txt").read_text(encoding="utf-8")
    assert "\n2\n" in sentinela  # pendência fora do lote fica
    assert "#faixa:4" not in sentinela and "\n4\n" not in sentinela  # saiu da coleção
    assert (pasta / "playlist.m3u").read_text(encoding="utf-8").splitlines() == [
        "#EXTM3U",
        "01. Um.mp3",
        "03. Tres.mp3",
    ]


# -- 2. watch/completar: plana manual sobe p/ sincronizada (2026-12-27) ---


def _mp3_letra_editada(tmp_path):
    caminho = tmp_path / "01. Um.mp3"
    _mp3(caminho, _faixa("1", "Um", 1), letra="letra editada à mão")
    assert letra_embutida(str(caminho)) == "letra editada à mão"
    return caminho


def test_devin_watch_sem_force_sobe_plana_manual(tmp_path, monkeypatch):
    import deezer_dl.cli as cli

    caminho = _mp3_letra_editada(tmp_path)
    settings = Settings(lyrics_location="ambos", lyrics_format="lrc")

    class ClienteFake:
        def buscar_letra(self, faixa_id):
            return "[00:01.00]letra do Deezer", True

    monkeypatch.setattr(cli, "_cliente", lambda args, s: ClienteFake())
    estado, fonte = cli._processar_letra_arquivo(argparse.Namespace(), settings, str(caminho))
    assert estado == "gravada" and fonte.startswith("Deezer · sincronizada")
    # .lrc faltante preenchido e embutida plana trocada pela
    # sincronizada válida (mesmo campo/config), sem --force.
    assert (tmp_path / "01. Um.lrc").is_file()
    assert "letra do Deezer" in letra_embutida(str(caminho))
    # Com --force, aí sim a nativa substitui os dois locais.
    estado, _fonte = cli._processar_letra_arquivo(argparse.Namespace(), settings, str(caminho), force=True)
    assert estado == "gravada"
    assert "letra do Deezer" in letra_embutida(str(caminho))


def test_devin_completar_letra_sem_force_sobe_plana_manual(tmp_path):
    from deezer_dl.letras import servico

    caminho = _mp3_letra_editada(tmp_path)
    settings = Settings(lyrics_location="ambos", lyrics_format="lrc")

    class ClienteFake:
        def buscar_letra(self, faixa_id):
            return "[00:01.00]letra do Deezer", True

    resultado = servico.completar_letra(settings, _faixa("1", "Um", 1), str(caminho), cliente=ClienteFake())
    assert resultado["success"] is True
    assert (tmp_path / "01. Um.lrc").is_file()
    assert "letra do Deezer" in letra_embutida(str(caminho))


# -- 3/4. numeração contínua: --limit e edições -------------------------------


def _album_mp3s(raiz, total: int, **kw):
    caminhos = []
    for numero in range(1, total + 1):
        faixa = _faixa(str(numero), f"Faixa {numero}", numero, total_faixas=total, **kw)
        caminhos.append(_mp3(raiz / f"{numero:02d}. Faixa {numero}.mp3", faixa))
    return caminhos


def _trck(caminho: str) -> str:
    from mutagen.mp3 import MP3 as MutagenMP3

    return str(MutagenMP3(caminho).tags["TRCK"])


def test_devin_numeracao_continua_com_limit_usa_album_inteiro(tmp_path):
    from mutagen.id3 import TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    caminhos = _album_mp3s(tmp_path / "album", 10)
    for numero, caminho in enumerate(caminhos, 1):
        audio = MutagenMP3(caminho)
        audio.tags.delall("TRCK")
        audio.tags.add(TRCK(encoding=3, text=str(numero)))
        audio.save()
    retag_agrupado(str(tmp_path), continuo=True, limite=3)
    # Limite é de gravação, não de cálculo: total continua 10.
    assert [_trck(c) for c in caminhos[:3]] == ["1/10", "2/10", "3/10"]
    assert _trck(caminhos[3]) == "4"  # fora do limite: intacta


def test_devin_numeracao_continua_nao_mistura_edicoes(tmp_path):
    edicao_a = _album_mp3s(tmp_path / "edicao-a", 2)
    edicao_b = _album_mp3s(tmp_path / "edicao-b", 2)
    retag_agrupado(str(tmp_path), continuo=True)
    assert [_trck(c) for c in edicao_a] == ["1/2", "2/2"]
    assert [_trck(c) for c in edicao_b] == ["1/2", "2/2"]


def test_devin_numeracao_continua_discos_na_mesma_edicao(tmp_path):
    raiz = tmp_path / "album"
    disco1 = _mp3(
        raiz / "CD 01" / "01. Um.mp3",
        _faixa("1", "Um", 1, total_faixas=1, disco=1, total_discos=2),
    )
    disco2 = _mp3(
        raiz / "CD 02" / "01. Dois.mp3",
        _faixa("2", "Dois", 1, total_faixas=1, disco=2, total_discos=2),
    )
    retag_agrupado(str(tmp_path), continuo=True)
    assert _trck(disco1) == "1/2"
    assert _trck(disco2) == "2/2"


def test_devin_numeracao_continua_upc_separa_edicoes_na_mesma_pasta(tmp_path):
    raiz = tmp_path / "mistura"
    a1 = _mp3(raiz / "a1.mp3", _faixa("1", "Um", 1, total_faixas=2, upc="1111111111111"))
    a2 = _mp3(raiz / "a2.mp3", _faixa("2", "Dois", 2, total_faixas=2, upc="1111111111111"))
    b1 = _mp3(raiz / "b1.mp3", _faixa("3", "Um", 1, total_faixas=2, upc="2222222222222"))
    b2 = _mp3(raiz / "b2.mp3", _faixa("4", "Dois", 2, total_faixas=2, upc="2222222222222"))
    retag_agrupado(str(tmp_path), continuo=True)
    assert [_trck(c) for c in (a1, a2, b1, b2)] == ["1/2", "2/2", "1/2", "2/2"]


def test_devin_numeracao_continua_link_album_separa_edicoes(tmp_path):
    raiz = tmp_path / "mistura"
    a1 = _mp3(
        raiz / "a1.mp3", _faixa("1", "Um", 1, total_faixas=2, album_id="111"), qualidade_real="MP3 320 kbps"
    )
    a2 = _mp3(
        raiz / "a2.mp3", _faixa("2", "Dois", 2, total_faixas=2, album_id="111"), qualidade_real="MP3 320 kbps"
    )
    b1 = _mp3(
        raiz / "b1.mp3", _faixa("3", "Um", 1, total_faixas=2, album_id="222"), qualidade_real="MP3 320 kbps"
    )
    b2 = _mp3(
        raiz / "b2.mp3", _faixa("4", "Dois", 2, total_faixas=2, album_id="222"), qualidade_real="MP3 320 kbps"
    )
    retag_agrupado(str(tmp_path), continuo=True)
    assert [_trck(c) for c in (a1, a2, b1, b2)] == ["1/2", "2/2", "1/2", "2/2"]


def test_devin_numeracao_continua_upc_parcial_nao_parte_edicao(tmp_path):
    a1 = _mp3(tmp_path / "a" / "a1.mp3", _faixa("1", "Um", 1, total_faixas=2, upc="1111111111111"))
    a2 = _mp3(tmp_path / "a" / "a2.mp3", _faixa("2", "Dois", 2, total_faixas=2))  # sem UPC
    b1 = _mp3(tmp_path / "b" / "b1.mp3", _faixa("3", "Um", 1, total_faixas=2, upc="2222222222222"))
    b2 = _mp3(tmp_path / "b" / "b2.mp3", _faixa("4", "Dois", 2, total_faixas=2))  # sem UPC
    retag_agrupado(str(tmp_path), continuo=True)
    assert [_trck(c) for c in (a1, a2, b1, b2)] == ["1/2", "2/2", "1/2", "2/2"]


# -- 5. busca --dry-run não grava fila nem histórico --------------------------


def test_devin_busca_dry_run_nao_grava_fila_nem_historico(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli

    cfg = tmp_path / "cfg"
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(cfg))

    class ClienteFake:
        tem_arl = False

        def buscar(self, termo, tipo, limite, indice=0):
            return [ResultadoBusca(id="27", tipo="artist", titulo="Daft Punk")]

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake())
    assert cli.main(["search", "daft", "-t", "artist", "--listar", "--dry-run"]) == 0
    monkeypatch.setattr("builtins.input", lambda _p="": "f 1")
    assert cli.main(["search", "daft", "-t", "artist", "--interativo", "--enfileirar", "--dry-run"]) == 0
    saida = capsys.readouterr().out
    assert "Simulação:" in saida
    assert not list((tmp_path / "fila-unica").glob("*.link"))
    assert not (cfg / "search-history.txt").exists()


# -- 6. prévia existente preserva os kbps -------------------------------------


def test_devin_previa_existente_preserva_kbps_na_letra(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, baixar_plano

    faixa = _faixa("1", "Um", 1)
    caminho = _mp3(tmp_path / "01. Um.mp3", faixa, qualidade_real="MP3 prévia 30s · 128 kbps")

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, f):
            raise AssertionError("existente não baixa de novo")

        def buscar_letra(self, faixa_id):
            return "[00:01.00]Oi", True

    settings = Settings(directory=str(tmp_path), preview=True, lyrics=True, lyrics_location="embutida")
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path), destinos={0: caminho})
    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano))
    assert resultados[0].pulada is True
    assert "128 kbps" in resultados[0].qualidade_real
    assert "128 kbps" in escrita.ler_comentario(caminho)
    assert "Oi" in letra_embutida(caminho)


# -- 7. seletor textual rejeita número inválido --------------------------------


def _estado_busca():
    itens = [
        ResultadoBusca(id=str(i), tipo="track", titulo=f"Item {i}", artista="Artista") for i in (1, 2, 3)
    ]
    return busca_mod.EstadoBusca(itens=itens, tipo="track")


def test_devin_seletor_textual_numero_invalido_nao_seleciona_foco():
    for invalido, valido, acao_esperada, id_esperado in (
        ("f 99", "f 2", "enfileirar", "2"),
        ("baixar 99", "baixar 1", "baixar", "1"),
        ("abrir 99", "o 3", "abrir", "3"),
        ("1,99", "1", "baixar", "1"),
        ("f 0", "f", "enfileirar", "1"),  # sem número: foco, como antes
    ):
        respostas = iter([invalido, valido])
        impressas: list[str] = []
        acao, itens = busca_mod.selecionar_textual(
            _estado_busca(), ler=lambda _p, r=respostas: next(r), imprimir=impressas.append
        )
        assert acao == acao_esperada
        assert [item.id for item in itens] == [id_esperado]
        assert any("inválida" in linha for linha in impressas)


# -- 8. scan parcial não aponta sumidos ----------------------------------------


def _catalogo(raiz, total: int):
    entradas = []
    for numero in range(1, total + 1):
        caminho = raiz / f"{numero:02d}.mp3"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(MP3)
        entradas.append({"caminho": str(caminho), "id": str(numero)})
    return entradas


def test_devin_scan_com_limit_nao_aponta_sumidos(tmp_path):
    raiz = tmp_path / "musica"
    catalogo = _catalogo(raiz, 10)
    comparacao = comparar_catalogo(str(raiz), catalogo, limite=3)
    assert comparacao["sumidos_do_disco"] == []
    assert comparacao["novos_no_disco"] == []
    # Sumido de verdade dentro da raiz continua apontado, mesmo com limit.
    os.remove(raiz / "09.mp3")
    comparacao = comparar_catalogo(str(raiz), catalogo, limite=3)
    assert comparacao["sumidos_do_disco"] == [str(raiz / "09.mp3")]


def test_devin_scan_subpasta_e_caminho_relativo(tmp_path, monkeypatch):
    raiz = tmp_path / "musica"
    catalogo = _catalogo(raiz, 4)
    sub = raiz / "sub"
    sub.mkdir()
    dentro = sub / "dentro.mp3"
    dentro.write_bytes(MP3)
    catalogo.append({"caminho": str(dentro), "id": "5"})
    # Varrer só a subpasta não acusa o resto do catálogo como sumido.
    comparacao = comparar_catalogo(str(sub), catalogo)
    assert comparacao["sumidos_do_disco"] == []
    os.remove(dentro)
    comparacao = comparar_catalogo(str(sub), catalogo)
    assert comparacao["sumidos_do_disco"] == [str(dentro)]
    # Catálogo com caminho relativo x raiz absoluta: mesmo arquivo.
    monkeypatch.chdir(tmp_path)
    catalogo_relativo = [
        {"caminho": os.path.relpath(str(e["caminho"]), tmp_path), "id": e["id"]} for e in catalogo[:4]
    ]
    comparacao = comparar_catalogo(str(raiz), catalogo_relativo)
    assert comparacao["sumidos_do_disco"] == []
    assert comparacao["novos_no_disco"] == []
