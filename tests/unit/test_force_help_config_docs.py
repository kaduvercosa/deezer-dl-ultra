"""Inventário: --force/help/aliases e explicação de cada chave."""

from __future__ import annotations

import os

from ultra_core import configuracao as cfg_core

from deezer_dl import cli
from deezer_dl.configuracao import settings as settings_mod

RAIZ = os.path.join(os.path.dirname(__file__), "..", "..")


def _subparsers():
    parser = cli._parser()
    for acao in parser._actions:
        escolhas = getattr(acao, "choices", None)
        if isinstance(escolhas, dict):
            return escolhas
    raise AssertionError("sem subparsers")


def test_todo_comando_tem_help_e_aliases_visiveis(capsys):
    comandos = _subparsers()
    ajuda_geral = cli.home_texto("95;168;211")
    for nome in comandos:
        assert nome in ajuda_geral, nome
    for nome, sub in comandos.items():
        texto = sub.format_help()
        assert "-h" in texto and "--help" in texto, nome


def test_force_help_por_comando_local():
    comandos = _subparsers()
    esperado = {
        "duplicates": "--mover",
        "cleanup": "--apagar",
        "inspect": "--auditar",
        "scan": "--gravar --force",
        "doctor": "--fix sem prompt",
        "retry": "sobrescrevendo pela config atual",
    }
    for nome, trecho in esperado.items():
        assert trecho in " ".join(comandos[nome].format_help().split()), nome
    for nome in ("fila",):
        assert comandos[nome] is not None
    # dry-run nos destrutivos de fila/logout
    assert "--dry-run" in comandos["logout"].format_help()


def test_retry_force_sem_pendencia_nao_erra(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    vazia = tmp_path / "musica"
    vazia.mkdir()
    assert cli.main(["retry", str(vazia), "--force"]) == 0
    assert "nada pendente" in capsys.readouterr().out


def test_toda_chave_config_explicada():
    tabela = cfg_core.tabela_completa(settings_mod.CHAVES_EXTRAS)
    exemplo = open(os.path.join(RAIZ, "docs", "config.example.ini"), encoding="utf-8").read()
    wiki = open(os.path.join(RAIZ, "docs", "wiki", "Configuração.md"), encoding="utf-8").read()
    for nome in tabela:
        assert settings_mod.descricao_chave(nome), nome
        assert nome in exemplo, nome
        assert f"`{nome}`" in wiki, nome
    assert "disable_keyring" in exemplo
    assert "Playlist/{playlist_name}" in exemplo
