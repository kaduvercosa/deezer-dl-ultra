"""Autocorreção de caminho de container iOS antigo no config.

Reinstalar o a-Shell troca o UUID do container; o config restaurado
fica com ``.../Containers/Data/Application/<UUID velho>/Documents/...``.
Na leitura, esse valor é regravado uma vez como ``~/Documents/...``
(mesmo sufixo) e o aviso some. Destino externo realmente
indisponível é preservado, sem regravar.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from deezer_dl.configuracao import paths
from deezer_dl.configuracao import settings as settings_mod

ANTIGO = "/var/mobile/Containers/Data/Application/UUID-ANTIGO/Documents"
EXTERNO = "/var/mobile/Library/Mobile Documents/com~apple~CloudDocs/Deezer Downloads"


@pytest.fixture()
def ios(tmp_path, monkeypatch):
    """HOME dentro de um container novo, com Documents existente."""
    casa = tmp_path / "Containers" / "Data" / "Application" / "UUID-NOVO"
    (casa / "Documents" / "Deezer Downloads").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))  # expanduser no Windows
    monkeypatch.setattr(sys, "platform", "ios")
    monkeypatch.delenv("DEEZER_DL_ULTRA_DOCUMENTS", raising=False)
    monkeypatch.delenv("DEEZER_DL_ULTRA_CONFIG_DIR", raising=False)
    assert paths.eh_ios()
    return casa


def _gravar_config(pasta, texto):
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / "config.ini"
    caminho.write_text(texto, encoding="utf-8")
    return caminho


def test_caminho_portatil_container_antigo_so_sufixo_documents(ios):
    corrigir = paths.caminho_portatil_container_antigo
    assert corrigir(f"{ANTIGO}/Deezer Downloads") == "~/Documents/Deezer Downloads"
    assert corrigir(f"{ANTIGO}/Musica/Sub Pasta") == "~/Documents/Musica/Sub Pasta"
    assert corrigir(ANTIGO) == "~/Documents"
    assert corrigir(f"/private{ANTIGO}/Deezer Downloads") == "~/Documents/Deezer Downloads"
    # Container atual já vale; portátil/relativo não é caminho gravado velho.
    assert corrigir(str(ios / "Documents" / "Deezer Downloads")) is None
    assert corrigir("~/Documents/Deezer Downloads") is None
    assert corrigir("Deezer Downloads") is None
    assert corrigir("$PWD/Deezer Downloads") is None
    # Externo indisponível e container sem sufixo Documents: preservados.
    assert corrigir(EXTERNO) is None
    assert corrigir("/Volumes/Externo/Deezer Downloads") is None
    assert corrigir("/var/mobile/Containers/Data/Application/UUID-ANTIGO/Library/X") is None
    assert corrigir("") is None


def test_carregar_regrava_uma_vez_directory_e_video(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[deezer-dl-ultra]\n"
        "# comentário preservado\n"
        f"directory = {ANTIGO}/Deezer Downloads\n"
        f"video_directory = {ANTIGO}/Deezer Videos\n",
    )
    settings = settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/Deezer Downloads" in texto
    assert "video_directory = ~/Documents/Deezer Videos" in texto
    assert "# comentário preservado" in texto
    assert ANTIGO not in texto
    assert settings.directory == str(ios / "Documents" / "Deezer Downloads")
    # Uma vez só: a leitura seguinte não regrava nada.
    os.utime(caminho, (1_000_000, 1_000_000))
    settings_mod.carregar(str(pasta))
    assert caminho.read_text(encoding="utf-8") == texto
    assert caminho.stat().st_mtime == 1_000_000


def test_externo_indisponivel_preservado_sem_regravar(ios, tmp_path):
    pasta = tmp_path / "cfg"
    original = f"[deezer-dl-ultra]\ndirectory = {EXTERNO}\nvideo_directory = /Volumes/Externo/Videos\n"
    caminho = _gravar_config(pasta, original)
    os.utime(caminho, (1_000_000, 1_000_000))
    settings = settings_mod.carregar(str(pasta))
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000
    # Escolha externa intacta (só normalizada pelo SO).
    assert settings.directory.replace(os.sep, "/").endswith(
        "Mobile Documents/com~apple~CloudDocs/Deezer Downloads"
    )


def test_container_atual_nao_regrava(ios, tmp_path):
    pasta = tmp_path / "cfg"
    original = f"[deezer-dl-ultra]\ndirectory = {ios}/Documents/Deezer Downloads\n"
    caminho = _gravar_config(pasta, original)
    os.utime(caminho, (1_000_000, 1_000_000))
    settings_mod.carregar(str(pasta))
    assert caminho.read_text(encoding="utf-8") == original
    assert caminho.stat().st_mtime == 1_000_000


def test_fora_do_ios_nao_regrava(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    pasta = tmp_path / "cfg"
    original = f"[deezer-dl-ultra]\ndirectory = {ANTIGO}/Deezer Downloads\n"
    caminho = _gravar_config(pasta, original)
    settings = settings_mod.carregar(str(pasta))
    assert caminho.read_text(encoding="utf-8") == original
    # Fora do iOS o caminho fica como gravado (só normalizado pelo SO).
    assert settings.directory.replace(os.sep, "/").endswith("UUID-ANTIGO/Documents/Deezer Downloads")


def test_doctor_sem_aviso_apos_autocorrecao(ios, capsys):
    pasta = ios / "Documents" / ".deezer-dl-ultra"
    caminho = _gravar_config(pasta, f"[deezer-dl-ultra]\ndirectory = {ANTIGO}/Deezer Downloads\n")
    from deezer_dl.cli import main

    assert main(["doctor", "--json"]) == 0
    itens = {i["nome"]: i for i in json.loads(capsys.readouterr().out)["itens"]}
    assert itens["Pasta de download"]["nivel"] == "ok"
    assert "ainda não existe" not in itens["Pasta de download"]["detalhe"]
    assert "directory = ~/Documents/Deezer Downloads" in caminho.read_text(encoding="utf-8")


def test_opcoes_irmas_recuadas_preservadas(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[deezer-dl-ultra]\n"
        f"    directory = {ANTIGO}/Deezer Downloads\n"
        "    quality = 0\n"
        "    preview = true\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/Deezer Downloads" in texto
    assert "quality = 0" in texto and "preview = true" in texto
    relido = settings_mod.carregar(str(pasta))
    assert relido.quality == 0 and relido.preview is True


def test_default_herdado_corrigido_na_origem(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        f"[DEFAULT]\ndirectory = {ANTIGO}/Deezer Downloads\n[deezer-dl-ultra]\npreview = true\n",
    )
    settings = settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert texto.count("directory") == 1  # sem cópia local por cima da herança
    assert "[DEFAULT]\ndirectory = ~/Documents/Deezer Downloads" in texto
    assert settings.directory == str(ios / "Documents" / "Deezer Downloads")


def test_explicito_sobrescreve_default_sem_tocar_nele(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        f"[DEFAULT]\ndirectory = {ANTIGO}/Outra Pasta\n"
        f"[deezer-dl-ultra]\ndirectory = {ANTIGO}/Deezer Downloads\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert f"[DEFAULT]\ndirectory = {ANTIGO}/Outra Pasta" in texto
    assert "[deezer-dl-ultra]\ndirectory = ~/Documents/Deezer Downloads" in texto


def test_dry_run_nao_regrava_config(ios, capsys):
    pasta = ios / "Documents" / ".deezer-dl-ultra"
    original = f"[deezer-dl-ultra]\ndirectory = {ANTIGO}/Deezer Downloads\n"
    caminho = _gravar_config(pasta, original)
    from deezer_dl.cli import main

    assert main(["stats", "--dry-run"]) == 0
    capsys.readouterr()
    assert caminho.read_text(encoding="utf-8") == original
    # Sem simulação, a leitura seguinte autocorrige normalmente.
    settings_mod.carregar()
    assert "directory = ~/Documents/Deezer Downloads" in caminho.read_text(encoding="utf-8")


def test_cabecalho_com_comentario_corrige_secao_local(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        f"[DEFAULT]\ndirectory = /Volumes/Music\n[deezer-dl-ultra] # iOS\ndirectory = {ANTIGO}/Music\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Music" in texto
    assert "[deezer-dl-ultra] # iOS\ndirectory = ~/Documents/Music" in texto


def test_cabecalho_com_colchete_no_comentario_e_outra_secao(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[deezer-dl-ultra] # [iOS]\ndirectory = /Volumes/Music\n"
        f"[deezer-dl-ultra]\ndirectory = {ANTIGO}/Music\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "[deezer-dl-ultra] # [iOS]\ndirectory = /Volumes/Music" in texto
    assert "[deezer-dl-ultra]\ndirectory = ~/Documents/Music" in texto


def test_continuacao_com_colchete_nao_e_cabecalho(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[DEFAULT]\ndirectory = /Volumes/Music\n"
        "[deezer-dl-ultra]\n"
        "on_complete = echo concluído\n"
        '    [ -d "$HOME/Archive" ] && echo ok\n'
        f"directory = {ANTIGO}/Music\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Music" in texto
    assert '    [ -d "$HOME/Archive" ] && echo ok' in texto
    assert "directory = ~/Documents/Music" in texto
    assert ANTIGO not in texto


def test_tabulacao_conta_um_no_recuo(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        f"[deezer-dl-ultra]\n    directory = {ANTIGO}/Deezer Downloads\n\n\tquality = 0\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "directory = ~/Documents/Deezer Downloads" in texto
    assert "\tquality = 0" in texto
    assert settings_mod.carregar(str(pasta)).quality == 0


def test_directory_com_tabulacao_e_local(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[DEFAULT]\ndirectory = /Volumes/Music\n"
        "[deezer-dl-ultra]\n"
        "    preview = true\n"
        f"\tdirectory = {ANTIGO}/Music\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Music" in texto
    assert "\tdirectory = ~/Documents/Music" in texto


def test_recuo_unicode_e_continuacao(ios, tmp_path):
    pasta = tmp_path / "cfg"
    caminho = _gravar_config(
        pasta,
        "[DEFAULT]\ndirectory = /Volumes/Archive\n"
        "[deezer-dl-ultra]\n"
        "  on_complete = echo concluído\n"
        "\t  [DEFAULT]\n"
        f"  directory = {ANTIGO}/Music\n",
    )
    settings_mod.carregar(str(pasta))
    texto = caminho.read_text(encoding="utf-8")
    assert "[DEFAULT]\ndirectory = /Volumes/Archive" in texto
    assert "  directory = ~/Documents/Music" in texto
