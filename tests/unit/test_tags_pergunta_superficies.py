"""Pergunta do tags: só TTY sem flag, superfícies limpas, coerência.

Ctrl+C real/EOF cancelam 130 sem traceback nem gravar; pergunta só
depois de validar config/pasta; --force/--force-covers/
--musicbrainz/--calcular-replaygain decidem o modo (ambos) sem a
opção contrária virar no-op; só capas não grava tag nem ReplayGain
(só capa + slot dela no COMMENT); emissão na ordem do álbum.
"""

from __future__ import annotations

import argparse
import os
import re

import pytest

from deezer_dl import cli


def _mp3(caminho, *, deezer_id="1", titulo="Faixa", faixa_num=""):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import COMM, ID3, TALB, TIT2, TPE1, TPE2, TRCK, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text="Artista"))
    tags.add(TPE2(encoding=3, text="Artista"))
    tags.add(TALB(encoding=3, text="Álbum"))
    if faixa_num:
        tags.add(TRCK(encoding=3, text=faixa_num))
    tags.add(COMM(encoding=3, lang="por", desc="", text="nota do usuário"))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    tags.save(str(caminho))


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))


def _tty(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)


@pytest.mark.parametrize(
    "flags",
    [
        {"progress_json": True},
        {"atalho_json": True},
        {"force_covers": True},
        {"musicbrainz": True},
        {"calcular_replaygain": True},
        {"suggest_names": True},
        {"desfazer": True},
    ],
)
def test_superficie_limpa_e_flag_decisiva_nao_perguntam(flags, monkeypatch):
    _tty(monkeypatch)

    async def nao_perguntar(_prompt):  # pragma: no cover - não pode chamar
        raise AssertionError("superfície limpa/flag decisiva: não pergunta")

    monkeypatch.setattr(cli, "perguntar", nao_perguntar)
    cli._escolher_modo_tags(argparse.Namespace(**flags))


def test_sem_tty_nao_pergunta(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(cli.paths_mod, "eh_ios", lambda: False)

    async def nao_perguntar(_prompt):  # pragma: no cover
        raise AssertionError("sem TTY: não pergunta")

    monkeypatch.setattr(cli, "perguntar", nao_perguntar)
    cli._escolher_modo_tags(argparse.Namespace())


def test_ashell_sem_tty_pergunta(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr(cli.paths_mod, "eh_ios", lambda: True)

    async def responder(_prompt):
        return "3"

    monkeypatch.setattr(cli, "perguntar", responder)
    args = argparse.Namespace()
    cli._escolher_modo_tags(args)
    assert args.covers_only is True


@pytest.mark.parametrize(
    "argv",
    [
        ["tags", "/tmp", "--covers-only", "--calcular-replaygain"],
        ["tags", "/tmp", "--tags-only", "--force-covers"],
        ["tags", "/tmp", "--offline", "--covers-only"],
        ["tags", "/tmp", "--offline", "--both"],
        ["tags", "/tmp", "--offline", "--force-covers"],
        ["tags", "/tmp", "--covers-only", "--musicbrainz"],
    ],
)
def test_conflitos_coerentes_erro_de_uso(argv, capsys):
    assert cli.main(argv) == 2
    assert "uso:" in capsys.readouterr().err + capsys.readouterr().out


def test_pergunta_depois_de_validar_pasta(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    _tty(monkeypatch)

    async def nao_perguntar(_prompt):  # pragma: no cover
        raise AssertionError("pasta inválida: erra antes de perguntar")

    monkeypatch.setattr(cli, "perguntar", nao_perguntar)
    assert cli.main(["tags", str(tmp_path / "nao-existe")]) == 1
    assert "O que atualizar?" not in capsys.readouterr().out


@pytest.mark.parametrize("erro", [KeyboardInterrupt, EOFError])
def test_cancelar_pergunta_130_sem_gravar(erro, tmp_path, monkeypatch):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    antes = (raiz / "a.mp3").read_bytes()
    _cfg(tmp_path, monkeypatch)
    _tty(monkeypatch)

    async def cancelar(_prompt):
        raise erro

    monkeypatch.setattr(cli, "perguntar", cancelar)
    assert cli.main(["tags", str(raiz)]) == 130
    assert (raiz / "a.mp3").read_bytes() == antes


def test_so_capas_sem_tags_nem_replaygain_ordem_album(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    for numero in (2, 1, 3):
        _mp3(
            raiz / f"{numero}.mp3",
            deezer_id=str(numero),
            titulo=f"Faixa {numero}",
            faixa_num=f"{numero}/3",
        )
    _cfg(tmp_path, monkeypatch)

    def capas_fake(args, settings, pasta, **kwargs):
        caminho = kwargs["arquivos"][0]
        kwargs["detalhes"].setdefault("Artista — Álbum", []).append(
            (os.path.basename(caminho), ["COVER: (vazio) -> Apple Music"])
        )
        return 1, []

    monkeypatch.setattr(cli, "_capas_retroativas", capas_fake)
    from deezer_dl.tags import replaygain as rg_mod

    def rg_nao_pode(*a, **k):  # pragma: no cover
        raise AssertionError("só capas não calcula ReplayGain")

    monkeypatch.setattr(rg_mod, "completar_pasta", rg_nao_pode)
    assert cli.main(["tags", str(raiz), "--covers-only", "--max-workers", "3"]) == 0
    saida = capsys.readouterr().out
    indices = re.findall(r"\[(\d\d)/03\] Artista - Faixa (\d)", saida)
    assert indices == [("01", "1"), ("02", "2"), ("03", "3")]
    assert "só capas (nenhuma tag é regravada)" in saida


def test_progress_json_do_perfil_nao_pergunta(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _cfg(tmp_path, monkeypatch)
    cfg = tmp_path / "cfg"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "config.ini").write_text("[deezer-dl-ultra]\nprogress_json = true\n", encoding="utf-8")
    _tty(monkeypatch)

    async def nao_perguntar(_prompt):  # pragma: no cover
        raise AssertionError("progress_json do perfil: não pergunta")

    monkeypatch.setattr(cli, "perguntar", nao_perguntar)
    assert cli.main(["tags", str(raiz), "--offline"]) == 0
    assert "O que atualizar?" not in capsys.readouterr().out
