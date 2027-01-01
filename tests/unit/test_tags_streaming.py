"""Tags streaming: cabeçalho, pergunta, bloco por arquivo, viva.

Desenho aprovado (vídeo funcional): cabeçalho no início com
respiro 1/1, pergunta tags/capas/ambos funcionando, bloco de cada
arquivo concluído com flush mesmo em pipe, ``max_workers`` na
ordem do álbum com índice da emissão, linha viva só
após 5 s sem bloco (etapa/provedor/tempo/teto) sumindo no bloco
sem linha permanente, quiet/Atalho/JSON limpos, 40 colunas com
guia, accent só no rótulo, resumo igual ao qobuz, sem símbolo/🅴
extra e diff do COMMENT por slots.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time

import pytest

from deezer_dl import cli
from deezer_dl.tags.escrita import diffs_comentario_slots
from deezer_dl.ui.apresentacao import apresentacao, configure
from deezer_dl.ui.retroativos import bloco_arquivo_tags


def _mp3(
    caminho,
    *,
    genero="Unknown Genre",
    deezer_id="1",
    explicito=False,
    titulo="Faixa",
    isrc="",
    album="Álbum",
    artista="Artista",
    faixa_num="",
):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import COMM, ID3, TALB, TCON, TIT2, TPE1, TPE2, TSOA, TSOT, TSRC, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text=artista))
    tags.add(TPE2(encoding=3, text=artista))
    tags.add(TALB(encoding=3, text=album))
    tags.add(TSOT(encoding=3, text=titulo))
    tags.add(TSOA(encoding=3, text=album))
    if faixa_num:
        from mutagen.id3 import TRCK

        tags.add(TRCK(encoding=3, text=faixa_num))
    tags.add(TCON(encoding=3, text=genero))
    tags.add(COMM(encoding=3, lang="por", desc="", text="nota"))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    if isrc:
        tags.add(TSRC(encoding=3, text=isrc))
    if explicito:
        tags.add(TXXX(encoding=3, desc="EXPLICIT", text="1"))
    tags.save(str(caminho))


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))


def _catalogo_fake(monkeypatch, comportamento):
    """Substitui a etapa de catálogo registrando concorrência."""

    def fake(args, settings, pasta, arquivos, **kwargs):
        caminho = arquivos[0]
        comportamento(caminho)
        detalhes = kwargs["detalhes"]
        detalhes.setdefault("Artista — Álbum", []).append(
            (os.path.basename(caminho), ["GENRE: Unknown Genre -> MPB"])
        )
        ao = kwargs.get("ao_processar")
        if ao is not None and not kwargs.get("dry_run"):
            ao(caminho)
        return 1, [], {"Artista — Álbum": 1}

    monkeypatch.setattr(cli, "_tags_catalogo_retroativas", fake)


def test_cabecalho_antes_das_etapas_respiro_e_resumo_qobuz(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    eventos: list[str] = []
    from deezer_dl.ui import retroativos as retro

    emitir_original = retro.emitir

    def emitir_registrado(*blocos, **kwargs):
        texto = "\n".join(linha for bloco in blocos for linha in (bloco or []))
        eventos.append(texto)
        return emitir_original(*blocos, **kwargs)

    monkeypatch.setattr(retro, "emitir", emitir_registrado)
    _catalogo_fake(monkeypatch, lambda _c: eventos.append("ETAPA-CATALOGO"))
    assert cli.main(["tags", str(raiz)]) == 0
    saida = capsys.readouterr().out
    # Cabeçalho primeiro, etapa depois, bloco depois, resumo por último.
    assert "TAGS RETROATIVAS" in eventos[0]
    assert eventos[1] == "ETAPA-CATALOGO"
    assert "[01/01] Artista - Faixa" in eventos[2] or "[01/01] Artista - Faixa" in eventos[3]
    assert "Resumo" in eventos[-1]
    # Respiro exatamente 1/1: uma linha em branco antes do painel,
    # entre painel/legenda e antes do bloco/resumo; nunca duas.
    assert saida.startswith("\n╭─ TAGS RETROATIVAS")
    assert "\n\n\n" not in saida
    assert "\n\n Legenda das cores:" in saida
    # Resumo igual ao qobuz.
    for rotulo in ("Arquivos analisados", "Atualizados", "Já corretos", "Erros"):
        assert rotulo in saida
    assert "Correção de tags concluída." in saida
    assert "[+]" not in saida and "✓" not in saida


def test_pergunta_escolha_e_flags(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)

    async def responder_dois(_prompt):
        return "2"

    monkeypatch.setattr(cli, "perguntar", responder_dois)
    assert cli.main(["tags", str(raiz)]) == 0
    saida = capsys.readouterr().out
    assert "O que atualizar?" in saida
    assert "1) tags e capas" in saida and "2) só tags" in saida and "3) só capas" in saida
    assert "só tags (a capa não é pesquisada" in saida

    # Unidade: escolhas 1/3/inválida e flags que não perguntam.
    for resposta, esperado in (("1", (False, False)), ("3", (False, True)), ("x", (False, False))):
        args = argparse.Namespace()

        async def responder(_prompt, _r=resposta):
            return _r

        monkeypatch.setattr(cli, "perguntar", responder)
        cli._escolher_modo_tags(args)  # fronteira: fora do laço roda e devolve
        assert (getattr(args, "tags_only", False), getattr(args, "covers_only", False)) == esperado
    capsys.readouterr()

    async def nao_perguntar(_prompt):  # pragma: no cover - não pode chamar
        raise AssertionError("flag manda: não pergunta")

    monkeypatch.setattr(cli, "perguntar", nao_perguntar)
    for flags in (
        {"tags_only": True},
        {"covers_only": True},
        {"both": True},
        {"offline": True},
        {"json": True},
        {"report": "-"},
        {"dry_run": True},
        {"force": True},
        {"quiet": True},
        {"atalho": True},
    ):
        cli._escolher_modo_tags(argparse.Namespace(**flags))


def test_pergunta_ctrl_c_retorna_130(tmp_path, monkeypatch):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)

    async def cancelar(_prompt):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "perguntar", cancelar)
    assert cli.main(["tags", str(raiz)]) == 130


def test_bloco_antes_do_ultimo_com_flush_em_pipe(tmp_path, monkeypatch):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Primeira")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Segunda")
    _cfg(tmp_path, monkeypatch)
    liberar = threading.Event()

    def comportamento(caminho):
        if caminho.endswith("b.mp3"):
            liberar.wait(timeout=10)

    _catalogo_fake(monkeypatch, comportamento)
    leitura, escrita = os.pipe()
    saida_pipe = os.fdopen(escrita, "w", encoding="utf-8")
    monkeypatch.setattr(sys, "stdout", saida_pipe)
    resultado: dict[str, int] = {}
    fio = threading.Thread(
        target=lambda: resultado.setdefault("codigo", cli.main(["tags", str(raiz), "--max-workers", "1"])),
        daemon=True,
    )
    # Leitor em fio próprio: select em pipe não existe no Windows
    # (WinError 10038); ler bloqueando noutro fio prova o flush do
    # mesmo jeito em qualquer plataforma.
    pedacos: list[bytes] = []
    primeiro_bloco = threading.Event()

    def ler_pipe() -> None:
        while True:
            pedaco = os.read(leitura, 65536)
            if not pedaco:
                return
            pedacos.append(pedaco)
            if b"[01/02]" in b"".join(pedacos):
                primeiro_bloco.set()

    leitor = threading.Thread(target=ler_pipe, daemon=True)
    leitor.start()
    fio.start()
    try:
        # Primeiro bloco já saiu (flush em pipe) com o segundo ainda
        # preso na etapa: streaming de verdade, não lote no fim.
        assert primeiro_bloco.wait(timeout=10)
        assert fio.is_alive()
    finally:
        liberar.set()
        fio.join(timeout=10)
        saida_pipe.close()
        leitor.join(timeout=10)
        os.close(leitura)
    assert resultado["codigo"] == 0


def test_max_workers_ordem_do_album_e_zero(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    for i in range(4):
        _mp3(raiz / f"{i}.mp3", deezer_id=str(i), titulo=f"Faixa {i}")
    _cfg(tmp_path, monkeypatch)
    trava = threading.Lock()
    ativos = {"agora": 0, "maximo": 0}
    atrasos = {"0.mp3": 0.35, "1.mp3": 0.05, "2.mp3": 0.05, "3.mp3": 0.05}

    def comportamento(caminho):
        with trava:
            ativos["agora"] += 1
            ativos["maximo"] = max(ativos["maximo"], ativos["agora"])
        time.sleep(atrasos[os.path.basename(caminho)])
        with trava:
            ativos["agora"] -= 1

    _catalogo_fake(monkeypatch, comportamento)
    assert cli.main(["tags", str(raiz), "--max-workers", "2"]) == 0
    saida = capsys.readouterr().out
    assert ativos["maximo"] == 2  # max_workers real, sem estourar
    indices = re.findall(r"\[(\d\d)/04\] Artista - Faixa", saida)
    assert sorted(indices) == ["01", "02", "03", "04"]  # cada um uma vez
    # Paralelo fora de ordem, emissão na ordem certa do álbum:
    # índice da emissão, em sequência, com flush por bloco.
    assert indices == sorted(indices)

    vazia = tmp_path / "vazia"
    vazia.mkdir()
    assert cli.main(["tags", str(vazia), "--offline"]) == 0
    saida_zero = capsys.readouterr().out
    assert "TAGS RETROATIVAS" in saida_zero
    assert "[01/" not in saida_zero
    assert "Arquivos analisados" in saida_zero


def test_linha_viva_so_apos_5s_com_etapa_provedor_tempo_teto_e_limpeza(monkeypatch, capsys):
    linha = cli._LinhaVivaEtapas(16, limiar_s=5.0)
    linha.registrar(3, "Artista - Faixa", "Capa", provedor="Apple", teto=30.0, agora=100.0)
    assert linha.texto(agora=104.9) == ""  # espera curta não polui
    texto = linha.texto(agora=106.0)
    assert "Capa: Apple · 6s de 30s" in texto
    linha.limpar(3)  # bloco do arquivo concluído: viva some
    assert linha.texto(agora=120.0) == ""

    # Desenho transitório apaga tudo, sem linha permanente.
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **_k: True)
    linha2 = cli._LinhaVivaEtapas(16, limiar_s=0.0)
    linha2.registrar(1, "Faixa", "Tags", provedor="Deezer", agora=time.monotonic() - 10)
    linha2.desenhar()
    linha2.apagar()
    erro = capsys.readouterr().err
    assert "Tags: Deezer" in erro
    assert "\r\x1b[K" in erro  # limpeza, não permanente
    assert "\r\n[" not in erro  # viva sem branco próprio
    # Some sem pular linha: o próximo resultado nasce na linha dela.
    assert cli._SEPARADOR_PENDENTE is False
    assert cli._TRANSITORIA_SEPARADA is False
    assert cli._TRANSITORIA_LINHAS == 0


def test_40_colunas_guia_e_accent_so_no_rotulo(monkeypatch):
    texto = "[|] Capa: Apple Music · 6s de 30s · aguardando resposta do provedor"
    linhas = cli._quebrar_viva(texto, 40)
    assert all(cli._largura_texto(linha) <= 39 for linha in linhas)
    assert any(linha.startswith("  │ ") for linha in linhas[1:])
    junto = " ".join(linha.replace("│", " ") for linha in linhas)
    for trecho in ("Capa:", "Apple", "6s de 30s"):
        assert trecho in junto  # nada cortado na tela estreita

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    configure("red", cor=True)
    ap = apresentacao("red", largura=40)
    painel = "\n".join(ap.painel("TAGS RETROATIVAS", pares=[("Pasta", "Musica")]))
    assert "\x1b[38;2;255;0;0mPasta:\x1b[0m Musica" in painel  # accent só no rótulo
    linha = cli._LinhaVivaEtapas(16, accent_escape=ap.terminal.accent.escape, limiar_s=0.0)
    linha.registrar(3, "Faixa", "Capa", provedor="Apple", teto=30.0, agora=100.0)
    assert linha.texto(agora=106.0).startswith("\x1b[38;2;255;0;0m[|] Capa:\x1b[0m Apple")


def test_quiet_atalho_json_limpos(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["--quiet", "tags", str(raiz), "--offline"]) == 0
    assert capsys.readouterr().out == ""

    assert cli.main(["tags", str(raiz), "--offline", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["total_arquivos"] == 1 and dados["alterados"] == 0

    monkeypatch.setenv("DEEZER_DL_ATALHO", "1")
    assert cli.main(["tags", str(raiz), "--offline"]) == 0
    saida_atalho = capsys.readouterr().out
    assert saida_atalho.count("\n") == 1  # só o resumo total
    assert saida_atalho.startswith("Tags: ")
    assert "╭" not in saida_atalho and "\x1b[" not in saida_atalho


def test_ctrl_c_no_pipeline_sem_resumo_falso(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    for i in range(3):
        _mp3(raiz / f"{i}.mp3", deezer_id=str(i), titulo=f"Faixa {i}")
    _cfg(tmp_path, monkeypatch)
    processados: list[str] = []

    def comportamento(caminho):
        processados.append(os.path.basename(caminho))
        if caminho.endswith("1.mp3"):
            raise KeyboardInterrupt

    _catalogo_fake(monkeypatch, comportamento)
    assert cli.main(["tags", str(raiz), "--max-workers", "1"]) == 130
    saida = capsys.readouterr().out
    assert "[01/03]" in saida  # concluído antes da interrupção saiu
    assert "Resumo" not in saida  # sem resumo falso
    assert "2.mp3" not in processados  # pendente cancelado


def test_sem_simbolo_nem_explicito_extra_e_comment_por_slots(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", explicito=True)
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["tags", str(raiz), "--offline"]) == 0
    saida = capsys.readouterr().out
    assert "[01/01] Artista - Faixa" in saida
    # Sem símbolo extra no cabeçalho; 🅴 só no diff de TITLE/TITLESORT.
    assert "Artista - Faixa 🅴" not in saida and "✓" not in saida and "[+]" not in saida
    assert "+ Faixa 🅴" in saida

    diffs = diffs_comentario_slots(
        "Fonte: Deezer\nCapa embutida: Deezer\nnota do usuario",
        "Fonte: Deezer\nCapa embutida: Apple Music\nLetra: Deezer\nnota do usuario",
    )
    assert diffs == [
        "COMMENT 06.1 (Capa embutida): Deezer -> Apple Music",
        "COMMENT 07.1 (Letra): (vazio) -> Deezer",
    ]
    ap = apresentacao("", largura=72)
    bloco = "\n".join(
        bloco_arquivo_tags(ap, "Artista - Faixa", status="alterado", indice=3, total=16, diffs=diffs)
    )
    assert bloco.startswith("[03/16] Artista - Faixa")
    assert bloco.count("~ COMMENT:") == 1  # slots agrupados num diff só
    assert "06 CAPA" in bloco and "07 LETRA" in bloco
    assert "-   Capa embutida" in bloco and "+   Capa embutida" in bloco
    # Reordenação pura: uma linha, sem repetir o COMMENT inteiro.
    assert diffs_comentario_slots("Capa: X\nFonte: Deezer", "Fonte: Deezer\nCapa: X") in (
        [],
        ["COMMENT: ordem canônica aplicada (categorias 01–08)"],
    )


@pytest.mark.parametrize("resposta", ["2", "3"])
def test_escolha_muda_o_modo_de_verdade(resposta, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)

    async def responder(_prompt):
        return resposta

    monkeypatch.setattr(cli, "perguntar", responder)
    args = argparse.Namespace()
    cli._escolher_modo_tags(args)  # fronteira: fora do laço roda e devolve
    if resposta == "2":
        assert args.tags_only is True
    else:
        assert args.covers_only is True


def test_cancelamento_da_fronteira_para_o_lote(tmp_path, monkeypatch, capsys):
    """Ctrl+C real: cancela a corrotina; arquivo novo não começa."""
    import asyncio

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Primeira")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Segunda")
    _cfg(tmp_path, monkeypatch)
    comecou = threading.Event()
    liberar = threading.Event()
    processados: list[str] = []

    def comportamento(caminho):
        processados.append(os.path.basename(caminho))
        comecou.set()
        liberar.wait(timeout=10)

    _catalogo_fake(monkeypatch, comportamento)
    args = cli._parser().parse_args(["tags", str(raiz), "--max-workers", "1", "--both"])

    async def cenario():
        tarefa = asyncio.create_task(cli._cmd_local(args))
        assert await asyncio.to_thread(comecou.wait, 10)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        liberar.set()
        # Dá tempo de o fio do lote acordar e (não) seguir.
        await asyncio.sleep(1.0)

    asyncio.run(cenario())
    assert processados == ["a.mp3"]
    saida = capsys.readouterr().out
    assert "Resumo" not in saida


def test_musicbrainz_sem_correspondencia_nao_bloqueia_incremental(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "01.mp3", deezer_id="1", titulo="Sem match", isrc="BRXXX2600001")
    _mp3(raiz / "02.mp3", deezer_id="2", titulo="Com match", isrc="BRXXX2600002")
    _cfg(tmp_path, monkeypatch)
    _catalogo_fake(monkeypatch, lambda _c: None)
    consultas: list[str] = []

    def ids_fake(_settings, faixa):
        consultas.append(faixa.titulo)
        if faixa.titulo == "Com match":
            return {"track": "mb-track", "album": "mb-album", "artists": ["mb-artista"]}
        return None

    monkeypatch.setattr("deezer_dl.downloads.downloader.ids_musicbrainz", ids_fake)
    argv = ["tags", str(raiz), "--musicbrainz", "--incremental", "--limit", "1", "--tags-only"]
    assert cli.main(argv) == 0
    capsys.readouterr()
    assert cli.main(argv) == 0
    saida = capsys.readouterr().out
    # A sem-match foi marcada tentada: a segunda execução alcança a 02.
    assert consultas == ["Sem match", "Com match"]
    assert "MUSICBRAINZ_TRACKID" in saida


def test_capas_retroativas_no_bloco_e_erro(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Com capa")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Sem capa")
    _cfg(tmp_path, monkeypatch)

    def capas_fake(args, settings, pasta, **kwargs):
        caminho = kwargs["arquivos"][0]
        if caminho.endswith("b.mp3"):
            return 0, ["b.mp3: capa não corrigida (nenhuma capa encontrada)"]
        kwargs["detalhes"].setdefault("Artista — Álbum", []).append(
            (
                os.path.basename(caminho),
                ["COVER: deezer -> Apple Music", "COMMENT 06.1 (Capa embutida): Deezer -> Apple Music"],
            )
        )
        return 1, []

    monkeypatch.setattr(cli, "_capas_retroativas", capas_fake)
    assert cli.main(["tags", str(raiz), "--covers-only"]) == 1
    saida = capsys.readouterr().out
    assert "COVER" in saida and "Apple Music" in saida
    assert "Capa embutida" in saida
    assert "capa não corrigida" in saida
    assert "Capas embutidas" in saida


def test_falha_capa_apple_e_cacheada_uma_vez_por_album(tmp_path, monkeypatch):
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads import capa as capa_mod

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Primeira")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Segunda")
    chamadas = []

    class Cliente:
        def faixa(self, faixa_id):
            return Faixa(
                id=faixa_id,
                titulo=f"Faixa {faixa_id}",
                artista="Artista",
                album="Álbum",
                album_id="album-compartilhado",
            )

    def capa_timeout(*_args, **_kwargs):
        chamadas.append(1)
        raise TimeoutError("Apple indisponível")

    monkeypatch.setattr(capa_mod, "buscar_capa_album", capa_timeout)
    gravadas, erros = cli._capas_retroativas(
        argparse.Namespace(force_covers=True),
        Settings(),
        str(raiz),
        limite=None,
        trabalhadores=2,
        forcar=False,
        dry_run=False,
        arquivos=[str(raiz / "a.mp3"), str(raiz / "b.mp3")],
        estado={"cliente": Cliente()},
    )

    assert gravadas == 0
    assert chamadas == [1]
    assert len(erros) == 2
    assert all("nenhuma capa encontrada" in erro for erro in erros)


def test_simulacao_resumo_e_comando_para_aplicar(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    _catalogo_fake(monkeypatch, lambda _c: None)
    assert cli.main(["tags", str(raiz), "--dry-run", "--tags-only"]) == 0
    saida = capsys.readouterr().out
    assert "Resumo da simulação" in saida
    assert "Seriam atualizados" in saida
    assert "Simulação concluída" in saida


def test_grupos_json_soma_faixas_do_album(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Uma")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Outra")
    _cfg(tmp_path, monkeypatch)
    _catalogo_fake(monkeypatch, lambda _c: None)
    assert cli.main(["tags", str(raiz), "--tags-only", "--json"]) == 0
    relatorio = json.loads(capsys.readouterr().out)
    assert relatorio["grupos"] == {"Artista — Álbum": 2}


def test_atalho_covers_only_conta_capas(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1")
    _cfg(tmp_path, monkeypatch)

    def capas_fake(args, settings, pasta, **kwargs):
        caminho = kwargs["arquivos"][0]
        kwargs["detalhes"].setdefault("Artista — Álbum", []).append(
            (os.path.basename(caminho), ["COVER: deezer -> Apple Music"])
        )
        return 1, []

    monkeypatch.setattr(cli, "_capas_retroativas", capas_fake)
    monkeypatch.setenv("DEEZER_DL_ATALHO", "1")
    assert cli.main(["tags", str(raiz), "--covers-only"]) == 0
    saida = capsys.readouterr().out.strip()
    assert saida.startswith("Tags:")
    assert "1 capa(s) embutida(s)" in saida
    assert "\n" not in saida


def test_numeracao_continua_mp3_aparece_no_diff(tmp_path, monkeypatch, capsys):
    from mutagen.id3 import ID3, TPOS, TRCK

    raiz = tmp_path / "musica"
    for nome, disco in (("a.mp3", "1/2"), ("b.mp3", "2/2")):
        _mp3(raiz / nome, deezer_id=nome[0], titulo=nome)
        tags = ID3(str(raiz / nome))
        tags.add(TPOS(encoding=3, text=disco))
        tags.add(TRCK(encoding=3, text="1/1"))
        tags.save(str(raiz / nome))
    _cfg(tmp_path, monkeypatch)
    codigo = cli.main(
        ["tags", str(raiz), "--offline", "--continuous-track-numbers", "--dry-run", "--tags-only"]
    )
    saida = capsys.readouterr().out
    assert "TRACKNUMBER" in saida
    assert codigo == 0


def test_cancelamento_nao_dispara_voto_de_genero(tmp_path, monkeypatch):
    """Catálogo falha depois do Ctrl+C: voto local não grava."""
    import asyncio

    from mutagen.id3 import ID3

    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", deezer_id="1", titulo="Uma", genero="MPB")
    _mp3(raiz / "b.mp3", deezer_id="2", titulo="Outra", genero="Unknown Genre")
    _cfg(tmp_path, monkeypatch)
    comecou = threading.Event()
    liberar = threading.Event()

    def catalogo_falho(args, settings, pasta, arquivos, **kwargs):
        caminho = arquivos[0]
        if caminho.endswith("b.mp3"):
            comecou.set()
            liberar.wait(timeout=10)
            kwargs["ao_falhar"](caminho)
            return 0, [f"{caminho}: catálogo: sumiu"], {}
        kwargs["ao_processar"](caminho)
        return 1, [], {"Artista — Álbum": 1}

    monkeypatch.setattr(cli, "_tags_catalogo_retroativas", catalogo_falho)
    args = cli._parser().parse_args(["tags", str(raiz), "--max-workers", "1", "--tags-only"])

    async def cenario():
        tarefa = asyncio.create_task(cli._cmd_local(args))
        assert await asyncio.to_thread(comecou.wait, 10)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        liberar.set()
        await asyncio.sleep(1.0)

    asyncio.run(cenario())
    genero = str(ID3(str(raiz / "b.mp3"))["TCON"].text[0])
    assert genero == "Unknown Genre"


def test_albuns_intercalados_emitem_agrupados_com_painel_uma_vez(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    # Varredura intercala A/B; conclusão também (A1 demora).
    _mp3(raiz / "a1.mp3", deezer_id="1", titulo="A Um", album="Álbum A", faixa_num="1")
    _mp3(raiz / "b1.mp3", deezer_id="2", titulo="B Um", album="Álbum B", faixa_num="1")
    _mp3(raiz / "a2.mp3", deezer_id="3", titulo="A Dois", album="Álbum A", faixa_num="2")
    _mp3(raiz / "b2.mp3", deezer_id="4", titulo="B Dois", album="Álbum B", faixa_num="2")
    _cfg(tmp_path, monkeypatch)
    atrasos = {"a1.mp3": 0.3, "b1.mp3": 0.02, "a2.mp3": 0.02, "b2.mp3": 0.02}

    def fake_album(args, settings, pasta, arquivos, **kwargs):
        caminho = arquivos[0]
        time.sleep(atrasos[os.path.basename(caminho)])
        grupo = "Artista — Álbum A" if os.path.basename(caminho).startswith("a") else "Artista — Álbum B"
        kwargs["detalhes"].setdefault(grupo, []).append(
            (os.path.basename(caminho), ["GENRE: Unknown Genre -> MPB"])
        )
        if kwargs.get("ao_processar") is not None and not kwargs.get("dry_run"):
            kwargs["ao_processar"](caminho)
        return 1, [], {grupo: 1}

    monkeypatch.setattr(cli, "_tags_catalogo_retroativas", fake_album)
    assert cli.main(["tags", str(raiz), "--max-workers", "4"]) == 0
    saida = capsys.readouterr().out
    posicoes = [saida.index(titulo) for titulo in ("A Um", "A Dois", "B Um", "B Dois")]
    assert posicoes == sorted(posicoes)  # agrupado por álbum, faixa na ordem
    indices = re.findall(r"\[(\d\d)/04\] Artista - ", saida)
    assert indices == ["01", "02", "03", "04"]
    # Painel do álbum uma vez, no início de cada grupo.
    assert saida.count("Álbum A") >= 1 and saida.count("Álbum B") >= 1
    painel_a = saida.index("Álbum A")
    assert painel_a < posicoes[0]


def test_edicoes_homonimas_nao_misturam_nem_dividem_painel(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    for pasta, upc in (("original", "111"), ("remaster", "222")):
        for numero in (1, 2):
            caminho = raiz / pasta / f"{numero}.mp3"
            _mp3(
                caminho,
                deezer_id=f"{upc}{numero}",
                titulo=f"{pasta} {numero}",
                album="Mesmo Álbum",
                faixa_num=str(numero),
            )
            from mutagen.id3 import ID3, TXXX

            tags = ID3(str(caminho))
            tags.add(TXXX(encoding=3, desc="UPC", text=upc))
            tags.save(str(caminho))
    _cfg(tmp_path, monkeypatch)
    _catalogo_fake(monkeypatch, lambda _c: None)
    assert cli.main(["tags", str(raiz), "--max-workers", "4"]) == 0
    saida = capsys.readouterr().out
    posicoes = [saida.index(titulo) for titulo in ("original 1", "original 2", "remaster 1", "remaster 2")]
    assert posicoes == sorted(posicoes)


def test_ordem_emissao_identificador_parcial_e_total_flac():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}
    catalogo = ["/m/1.mp3", "/m/2.mp3", "/m/3.mp3"]
    tags = {
        "/m/1.mp3": {**base, "upc": ["123"], "comment": ["https://www.deezer.com/album/42"]},
        "/m/2.mp3": dict(base),
        "/m/3.mp3": {**base, "comment": ["https://www.deezer.com/album/42"]},
    }
    info = ordem_emissao_album(catalogo, tags)
    assert len({info[c][0] for c in catalogo}) == 1
    # Disco 2 misto: FLAC total separado x MP3 n/total, mesma escala.
    catalogo2 = ["/m/a.flac", "/m/b.flac", "/m/c.flac", "/m/d.mp3"]
    tags2 = {
        "/m/a.flac": {**base, "discnumber": ["1"], "tracknumber": ["1"], "tracktotal": ["4"]},
        "/m/b.flac": {**base, "discnumber": ["1"], "tracknumber": ["2"], "tracktotal": ["4"]},
        "/m/c.flac": {**base, "discnumber": ["2"], "tracknumber": ["1"], "tracktotal": ["4"]},
        "/m/d.mp3": {**base, "discnumber": ["2"], "tracknumber": ["2/4"]},
    }
    info2 = ordem_emissao_album(catalogo2, tags2)
    assert info2["/m/c.flac"][3] < info2["/m/d.mp3"][3]


def test_ordem_emissao_continuo_parcial_flac():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}
    catalogo = ["/m/a.flac", "/m/b.flac", "/m/c.flac", "/m/d.flac"]
    tags = {
        "/m/a.flac": {**base, "discnumber": ["1"], "tracknumber": ["1/4"]},
        "/m/b.flac": {**base, "discnumber": ["1"], "tracknumber": ["2/4"]},
        "/m/c.flac": {**base, "discnumber": ["2"], "tracknumber": ["3/4"]},
        "/m/d.flac": {**base, "discnumber": ["2"], "tracknumber": ["2"], "tracktotal": ["4"]},
    }
    info = ordem_emissao_album(catalogo, tags)
    assert info["/m/c.flac"][3] < info["/m/d.flac"][3]


def test_ordem_emissao_disco_longo_local_total_album():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}
    catalogo = [f"/m/{i}.mp3" for i in range(7)]
    tags = {}
    for i, caminho in enumerate(catalogo):
        disco, numero = (1, i + 1) if i < 2 else (2, i - 1)
        tags[caminho] = {
            **base,
            "discnumber": [str(disco)],
            "tracknumber": [f"{numero}/7"],
        }
    info = ordem_emissao_album(catalogo, tags)
    assert [info[c][3] for c in catalogo] == [1, 2, 1, 2, 3, 4, 5]


def test_ordem_emissao_misto_e_disco_incompleto():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}
    # Misto: 3/7,4/7,5/7 convertidas + 4,5 locais (disco 2 de 5).
    catalogo = [f"/m/{i}.flac" for i in range(7)]
    tags = {}
    for i, caminho in enumerate(catalogo):
        if i < 2:
            tags[caminho] = {**base, "discnumber": ["1"], "tracknumber": [f"{i + 1}/7"]}
        elif i < 5:
            tags[caminho] = {**base, "discnumber": ["2"], "tracknumber": [f"{i + 1}/7"]}
        else:
            tags[caminho] = {**base, "discnumber": ["2"], "tracknumber": [str(i - 1)]}
    info = ordem_emissao_album(catalogo, tags)
    assert [info[c][3] for c in catalogo[2:]] == [1, 2, 3, 4, 5]
    # Disco incompleto local 1,3,4 sem total: ordem local fica.
    catalogo2 = [f"/n/{i}.flac" for i in range(6)]
    tags2 = {}
    for i, caminho in enumerate(catalogo2):
        disco, numero = (1, i + 1) if i < 3 else (2, (1, 3, 4)[i - 3])
        tags2[caminho] = {**base, "discnumber": [str(disco)], "tracknumber": [str(numero)]}
    info2 = ordem_emissao_album(catalogo2, tags2)
    assert [info2[c][3] for c in catalogo2[3:]] == [1, 3, 4]


def test_ordem_emissao_atribuicao_local_global():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}

    def info_disc2(numeros):
        catalogo = [f"/m/{i}.mp3" for i in range(2 + len(numeros))]
        tags = {
            catalogo[0]: {**base, "discnumber": ["1"], "tracknumber": ["1"]},
            catalogo[1]: {**base, "discnumber": ["1"], "tracknumber": ["2"]},
        }
        for caminho, numero in zip(catalogo[2:], numeros, strict=True):
            tags[caminho] = {**base, "discnumber": ["2"], "tracknumber": [numero]}
        info = ordem_emissao_album(catalogo, tags)
        return [info[c][3] for c in catalogo[2:]]

    assert info_disc2(["1/7", "2/7", "3/7", "4/7", "7/7"]) == [1, 2, 3, 4, 5]
    assert info_disc2(["1", "4", "3"]) == [1, 2, 3]


def test_ordem_emissao_disco_grande_misto():
    from deezer_dl.biblioteca.local import ordem_emissao_album

    base = {"albumartist": ["Artista"], "album": ["Álbum"]}
    catalogo = [f"/m/{i}.mp3" for i in range(48)]
    tags = {}
    for i in range(16):
        tags[catalogo[i]] = {**base, "discnumber": ["1"], "tracknumber": [str(i + 1)]}
    resto = catalogo[16:]
    for caminho, numero in zip(
        resto,
        [f"{n}/48" for n in range(17, 32)] + [str(n) for n in range(17, 32)] + ["16", "32"],
        strict=True,
    ):
        tags[caminho] = {**base, "discnumber": ["2"], "tracknumber": [numero]}
    info = ordem_emissao_album(catalogo, tags)
    assert [info[c][3] for c in resto[:15]] == list(range(1, 16))
    assert [info[c][3] for c in resto[15:30]] == list(range(17, 32))
