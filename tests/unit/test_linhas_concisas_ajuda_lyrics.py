"""Linhas concisas, ajuda completa e ``lyrics`` igual ao qobuz.

Foto do a-Shell (2026-12-27): demora/Estado/Letras grandes demais.
Ajuda: toda flag do parser com descrição curta, home completa.
Lyrics: flags/painel/bloco/resumo no desenho do qobuz, índice da
leva, nome artista-título com explícito, sem caminho nem ``[+]``.
"""

from __future__ import annotations

import argparse
import asyncio
import re

from deezer_dl import cli
from deezer_dl.cli.atalho import detalhe_estado_curto
from deezer_dl.ui.home import COMANDOS_HOME, FLAGS_GLOBAIS, home_texto

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _sem_ansi(texto: str) -> str:
    return ANSI.sub("", texto)


def _parsers(parser, caminho=""):
    yield caminho, parser
    for acao in parser._actions:
        if isinstance(acao, argparse._SubParsersAction):
            vistos = set()
            for nome, sub in acao.choices.items():
                if id(sub) in vistos:
                    continue
                vistos.add(id(sub))
                yield from _parsers(sub, f"{caminho} {nome}".strip())


def test_demora_da_foto_curta():
    longa = (
        "[*] Aguardando: 2 esperas · mais antiga: consultando MusicBrainz · "
        "MusicBrainz · hate that i made you love me · aguardando vaga · há 17s"
    )
    assert cli._encurtar_demora(longa) == "[*] Aguardando: MusicBrainz · 17s"
    assert cli._encurtar_demora("[*] MusicBrainz: aguardando · 17s") == ("[*] Aguardando: MusicBrainz · 17s")
    assert cli._encurtar_demora("[*] 2 esperas · MusicBrainz há 17s") == ("[*] Aguardando: MusicBrainz · 17s")


def test_estado_da_foto_curto():
    detalhe = (
        "áudio íntegro (ffprobe+duração), capa Apple Music HQ (Apple/iTunes), "
        "letra LrcRed (sincronizada, bilíngue EN+PT, tradução automática, "
        "campo LYRICS-PT)"
    )
    curto = detalhe_estado_curto(
        detalhe,
        estado="existente completo",
        capa_origem="Apple Music HQ (Apple/iTunes)",
        letra_origem="LrcRed (sincronizada, bilíngue EN+PT, tradução automática, campo LYRICS-PT)",
    )
    assert curto.startswith("completo · capa Apple · letra LrcRed sincronizada")
    for ruido in ("ffprobe", "HQ", "Apple/iTunes", "LYRICS-PT", "EN+PT"):
        assert ruido not in curto


def test_toda_flag_do_parser_tem_descricao_curta():
    sem, longas = [], []
    for caminho, parser in _parsers(cli._parser()):
        for acao in parser._actions:
            if isinstance(acao, (argparse._HelpAction, argparse._SubParsersAction)):
                continue
            if not acao.help or acao.help == argparse.SUPPRESS:
                sem.append((caminho, acao.option_strings or [acao.dest]))
            elif len(acao.help) > 72:
                longas.append((caminho, acao.option_strings, acao.help))
    assert sem == []
    assert longas == []


def test_home_comandos_aliases_e_flags_globais_completos():
    parser = cli._parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    nomes_home = {c[0] for c in COMANDOS_HOME}
    aliases_home = {
        alias.strip()
        for _n, aliases, *_resto in COMANDOS_HOME
        for alias in aliases.split(",")
        if alias.strip()
    }
    assert set(sub.choices) == nomes_home | aliases_home
    globais_parser = {opcao for acao in parser._actions for opcao in acao.option_strings}
    texto_home = " ".join(rotulo for rotulo, _d in FLAGS_GLOBAIS)
    for opcao in globais_parser:
        assert opcao in texto_home, opcao
    for _rotulo, descricao in FLAGS_GLOBAIS:
        assert descricao and len(descricao) <= 56


def test_ajuda_de_cada_comando_mostra_todas_as_flags(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    parser = cli._parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    for nome, _aliases, descricao, _uso, _ex in COMANDOS_HOME:
        texto = cli._ajuda_comando_texto(parser, nome)
        assert texto, nome
        limpo = _sem_ansi(texto)
        assert descricao in limpo, nome
        alvo = sub.choices[nome]
        for acao in alvo._actions:
            for opcao in acao.option_strings:
                if opcao in ("-h", "--help"):
                    continue  # a própria ajuda
                assert opcao in limpo, (nome, opcao)
    # Subações da fila também.
    for acao_nome in ("adicionar", "listar", "retry", "baixar", "limpar", "remover", "nome", "repetir"):
        texto = cli._ajuda_comando_texto(parser, "fila", acao_nome)
        assert texto and "Uso" in _sem_ansi(texto), acao_nome


def test_home_e_ajuda_cabem_no_iphone(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    for largura in (79, 60, 48, 40, 37):
        monkeypatch.setenv("COLUMNS", str(largura))
        for texto in (
            home_texto(largura=largura, logado=False, pasta="~/Music", qualidade="FLAC"),
            cli._ajuda_comando_texto(cli._parser(), "lyrics") or "",
            cli._ajuda_comando_texto(cli._parser(), "dl") or "",
        ):
            for linha in _sem_ansi(texto).splitlines():
                assert len(linha) <= largura, (largura, linha)


def test_ajuda_accent_so_no_comando_e_flag(monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("COLUMNS", "79")
    texto = cli._ajuda_comando_texto(cli._parser(), "lyrics") or ""
    assert "\x1b[" in texto
    # Descrição fora do accent: escape fecha antes da explicação.
    # Flag em accent, explicação na cor padrão (sem escape antes dela).
    linha = next(ln for ln in texto.splitlines() if _sem_ansi(ln).strip(" │").startswith("--force"))
    assert "\x1b[" in linha.split("--force")[0] or "\x1b[" in linha
    assert "refaz/completa" not in linha or linha.index("\x1b[0m") < linha.index("refaz/completa")


def test_lyrics_flags_iguais_ao_qobuz():
    parser = cli._parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    flags = {op for a in sub.choices["lyrics"]._actions for op in a.option_strings}
    esperadas = {
        "--lyrics-provider",
        "--only-synced-lyrics",
        "--no-only-synced-lyrics",
        "--lyrics-auto-translation",
        "--no-lyrics-auto-translation",
        "--lyrics-format",
        "--lyrics-location",
        "--force",
        "--limit",
        "--max-workers",
        "--concurrency",
        "--watch",
        "--dry-run",
        "--resume",
        "--incremental",
        "--refazer-pausas",
        "--no-undo",
        "--undo",
        "--undo-list",
        "--undo-force",
    }
    assert esperadas <= flags
    args = parser.parse_args(
        [
            "lyrics",
            "/tmp/x",
            "--lyrics-format",
            "ttml",
            "--lyrics-location",
            "arquivo",
            "--lyrics-auto-translation",
            "--concurrency",
            "2",
        ]
    )
    assert (args.formato, args.local, args.traducao_automatica, args.max_workers) == (
        "ttml",
        "arquivo",
        True,
        2,
    )
    # Aliases em português continuam valendo.
    args = parser.parse_args(["lyrics", "/tmp/x", "--formato", "lrc", "--local", "embutida"])
    assert (args.formato, args.local) == ("lrc", "embutida")


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("DEEZER_DL_PERFIL", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "79")


def _mp3(caminho, titulo="Faixa", artista="Artista", explicito=False):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import ID3, TALB, TIT2, TPE1, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text=artista))
    tags.add(TALB(encoding=3, text="Álbum"))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text="1"))
    if explicito:
        tags.add(TXXX(encoding=3, desc="EXPLICIT", text="1"))
    tags.save(str(caminho))


def test_lyrics_painel_bloco_resumo_igual_qobuz(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3", explicito=True)
    _mp3(raiz / "02. Outra.mp3", titulo="Outra")
    codigo = cli.main(["lyrics", str(raiz), "--dry-run", "--max-workers", "1"])
    saida = _sem_ansi(capsys.readouterr().out)
    assert codigo == 0
    # Painel inicial no desenho do qobuz.
    for trecho in (
        "LETRAS RETROATIVAS",
        "Pasta",
        "Idioma alvo",
        "Gravação",
        "Prioridade",
        "humana no alvo > automática no alvo",  # painel trunca o resto,
        "Paralelismo",
        "Simulação",
    ):
        assert trecho in saida, trecho
    # Índice da leva com zero à esquerda, nome artista-título, explícito.
    assert "[01/02]" in saida and "[02/02]" in saida
    assert "Artista - Faixa 🅴" in saida
    assert "[+]" not in saida and str(raiz) not in saida.split("Resumo")[0].split("Pasta")[1]
    # Bloco e resumo concisos.
    assert "Seria alterada" in saida
    for trecho in (
        "Resumo",
        "Arquivos analisados",
        "Atualizados",
        "Sem alterações",
        "Simulação concluída: nada foi gravado.",
    ):
        assert trecho in saida, trecho
    # Painel uma vez só.
    assert saida.count("LETRAS RETROATIVAS") == 1


def test_lyrics_undo_list_e_no_undo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    assert cli.main(["lyrics", str(raiz), "--undo-list"]) == 0
    assert "Nenhum lote guardado" in _sem_ansi(capsys.readouterr().out)
    assert cli.main(["lyrics", str(raiz), "--undo-list", "--json"]) == 0
    assert '"arquivos": []' in capsys.readouterr().out


def test_upgrade_plana_manual_e_provedor_por_sincronizada(tmp_path, monkeypatch):
    """Existente sem sincronia sobe p/ sincronizada; COMMENT troca."""
    import argparse as _ap

    from deezer_dl.biblioteca.local import letra_embutida
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.letras import servico
    from deezer_dl.tags import escrita
    from tests.unit.test_letras_so_sincronizadas_padrao import (
        LETRA_SEM_SYNC,
        LETRA_SYNC,
        _arquivo,
        _faixa,
        _provedor_fake,
    )

    _provedor_fake(monkeypatch, sincronizada=True, fonte="LrcRed")
    # Manual plana, sem --force: substitui no mesmo campo.
    caminho = _arquivo(tmp_path, letra=LETRA_SEM_SYNC)
    estado, fonte = cli._processar_letra_arquivo(_ap.Namespace(), Settings(), caminho, force=False)
    assert (estado, fonte) == ("gravada", "LrcRed")
    assert letra_embutida(caminho) == LETRA_SYNC
    comentario = escrita.ler_comentario(caminho)
    assert "LrcRed" in comentario and "sincronizada" in comentario
    assert comentario.count("Letra:") == 1
    # Idempotente: segunda passada não regrava nem rebaixa.
    estado, _motivo = cli._processar_letra_arquivo(_ap.Namespace(), Settings(), caminho, force=False)
    assert estado == "existente"
    assert letra_embutida(caminho) == LETRA_SYNC

    # Metadata Deezer sem tempos registrada: idem, com --force.
    caminho2 = str(tmp_path / "02. Outra.mp3")
    from tests.unit.test_modos import MP3

    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho2,
        _faixa(),
        qualidade_real="MP3 128kbps",
        letra=LETRA_SEM_SYNC,
        letra_origem="Deezer · sem sincronização · lrc/embutida",
    )
    estado, fonte = cli._processar_letra_arquivo(_ap.Namespace(), Settings(), caminho2, force=True)
    assert (estado, fonte) == ("gravada", "LrcRed")
    assert letra_embutida(caminho2) == LETRA_SYNC
    comentario2 = escrita.ler_comentario(caminho2)
    assert "LrcRed" in comentario2 and "sem sincronização" not in comentario2

    # Sincronizada boa + --force + só plana na cascata: não rebaixa.
    _provedor_fake(monkeypatch, sincronizada=False, fonte="Genius")
    estado, _motivo = cli._processar_letra_arquivo(_ap.Namespace(), Settings(), caminho, force=True)
    assert letra_embutida(caminho) == LETRA_SYNC
    assert servico is not None


def test_google_nao_chamado_com_humana_nem_sem_sincronia(monkeypatch):
    from types import SimpleNamespace

    from ultra_core.letras.engine import LyricsEngine

    from deezer_dl.letras import servico

    chamadas = []

    def google_fake(self, candidata, budget=None):
        chamadas.append(candidata)
        return candidata

    monkeypatch.setattr(LyricsEngine, "_com_traducao_automatica", google_fake)
    motor = object.__new__(servico.MotorLetras)
    motor.settings = SimpleNamespace(lyrics_auto_translation=True, only_synced_lyrics=True)
    humana = SimpleNamespace(bilingual=True, synchronized=True, text="[00:01.00]Hello")
    assert motor._com_traducao_automatica(humana, 1) is humana
    plana = SimpleNamespace(bilingual=False, synchronized=False, text="Hello")
    assert motor._com_traducao_automatica(plana, 1) is plana
    assert chamadas == []
    # Sincronizada sem tradução: Google entra por último (1 chamada).
    motor.definir_etapa(lambda _t: None)
    sincronizada = SimpleNamespace(bilingual=False, synchronized=True, text="[00:01.00]Hello")
    motor._com_traducao_automatica(sincronizada, 1)
    assert chamadas == [sincronizada]


def test_isrc_upc_passam_ao_motor_na_prebusca():
    import importlib

    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.letras import servico

    servico = importlib.reload(servico)  # conftest desliga a pré-busca
    capturado = {}

    class MotorFake:
        def fetch_and_inject(self, *args, **kwargs):
            return {}

        def buscar_prefetch(self, **kwargs):
            capturado.update(kwargs)
            return {"tipo": "sem_letra", "result": {}}

    faixa = Faixa(
        id="42",
        titulo="Música",
        artista="Artista",
        album="Álbum",
        isrc="BRXXX2600001",
        upc="123456789012",
        numero=3,
        duracao_segundos=200,
    )
    resultado = asyncio.run(servico.prebuscar_letra_async(Settings(), faixa, engine=MotorFake()))
    assert resultado is not None, capturado
    assert capturado["isrc"] == "BRXXX2600001"
    assert capturado["upc"] == "123456789012"
    assert capturado["duration"] == 200


def test_lyrics_painel_traducao_automatica_ligada_e_desligada(tmp_path, monkeypatch, capsys):
    """Painel mostra a tradução opt-in e a desativação temporária."""
    _cfg(tmp_path, monkeypatch)
    config = tmp_path / "cfg"
    config.mkdir()
    (config / "config.ini").write_text(
        "[deezer-dl-ultra]\nlyrics_auto_translation = true\n",
        encoding="utf-8",
    )
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    assert cli.main(["lyrics", str(raiz), "--dry-run", "--max-workers", "1"]) == 0
    saida = _sem_ansi(capsys.readouterr().out)
    assert "Tradução automática" in saida and "ligada: Google" in saida
    assert (
        cli.main(["lyrics", str(raiz), "--dry-run", "--max-workers", "1", "--sem-traducao-automatica"]) == 0
    )
    saida = _sem_ansi(capsys.readouterr().out)
    assert "Tradução automática" in saida
    assert "desligada no config: Google não entra" in saida
    assert "--traducao-automatica" in saida


def test_demora_permanente_pipe_quebra_na_largura(monkeypatch, capsys):
    """CI PR #50: Demora encerrada estourava tela de 40 colunas."""
    import ultra_core.demora as demora

    from deezer_dl.cli import _configurar_demora_da_cli

    chamadas = {}
    monkeypatch.setattr(demora, "configurar_demora", lambda **kw: chamadas.update(kw))
    monkeypatch.setenv("COLUMNS", "40")
    _configurar_demora_da_cli(["scan", "/tmp/Music"])
    assert chamadas["escrever"] is not None
    chamadas["escrever"]("[!] Demora encerrada: [*] Deezer: aguardando · há 31s\n")
    linhas = [linha for linha in capsys.readouterr().err.splitlines() if linha.strip()]
    assert linhas
    assert all(len(linha) <= 40 for linha in linhas), linhas
