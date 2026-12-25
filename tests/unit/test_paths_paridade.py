"""Matriz de caminhos por plataforma (paridade qobuz/tidal/ultra-core).

Config/credenciais na pasta nativa de cada sistema, legado em
~/.config descoberto sem perda, downloads na base do núcleo
(Termux storage incluído) e atalho iCloud do a-Shell.
"""

from __future__ import annotations

import os
import sys

from deezer_dl.configuracao import paths


def _ambiente(tmp_path, monkeypatch, plataforma):
    casa = tmp_path / "casa"
    casa.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(casa))
    monkeypatch.setenv("USERPROFILE", str(casa))
    monkeypatch.delenv(paths.ENV_CONFIG_DIR, raising=False)
    monkeypatch.delenv(paths.ENV_DOCUMENTS, raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("TERMUX_VERSION", raising=False)
    monkeypatch.delenv("PREFIX", raising=False)
    monkeypatch.setattr(sys, "platform", plataforma)
    return casa


def test_config_windows_appdata_e_legado_descoberto(tmp_path, monkeypatch):
    casa = _ambiente(tmp_path, monkeypatch, "win32")
    roaming = tmp_path / "Roaming"
    monkeypatch.setenv("APPDATA", str(roaming))
    assert paths.pasta_config_padrao() == os.path.join(str(roaming), "deezer-dl-ultra")
    # Instalação antiga em ~/.config continua valendo (sem perda).
    legada = casa / ".config" / "deezer-dl-ultra"
    legada.mkdir(parents=True)
    (legada / "credentials.json").write_text("{}", encoding="utf-8")
    assert paths.pasta_config_padrao() == str(legada)
    assert paths.caminho_credenciais() == str(legada / "credentials.json")
    # Com config na nativa, a nativa manda.
    nativa = roaming / "deezer-dl-ultra"
    nativa.mkdir(parents=True)
    (nativa / "config.ini").write_text("[deezer-dl-ultra]\n", encoding="utf-8")
    assert paths.pasta_config_padrao() == str(nativa)


def test_config_macos_linux_xdg_termux(tmp_path, monkeypatch):
    casa = _ambiente(tmp_path, monkeypatch, "darwin")
    assert paths.pasta_config_padrao() == os.path.join(
        str(casa), "Library", "Application Support", "deezer-dl-ultra"
    )
    _ambiente(tmp_path, monkeypatch, "linux")
    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    assert paths.pasta_config_padrao() == os.path.join(str(xdg), "deezer-dl-ultra")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert paths.pasta_config_padrao() == os.path.join(str(casa), ".config", "deezer-dl-ultra")
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    assert paths.pasta_config_padrao() == os.path.join(str(casa), ".config", "deezer-dl-ultra")


def test_downloads_padrao_por_plataforma(tmp_path, monkeypatch):
    casa = _ambiente(tmp_path, monkeypatch, "win32")
    assert paths.default_download_folder() == os.path.join(str(casa), "Downloads", "Deezer Downloads")
    monkeypatch.setenv("TERMUX_VERSION", "0.118")
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths.default_download_folder() == os.path.join(str(casa), "Downloads", "Deezer Downloads")
    (casa / "storage" / "shared" / "Download").mkdir(parents=True)
    assert paths.default_download_folder() == os.path.join(
        str(casa), "storage", "shared", "Download", "Deezer Downloads"
    )


def test_atalho_icloud(tmp_path, monkeypatch):
    _ambiente(tmp_path, monkeypatch, "ios")
    icloud = tmp_path / "icloud"
    icloud.mkdir()
    monkeypatch.setenv(paths.ENV_ICLOUD, str(icloud))
    assert paths.normalizar_caminho_ios("icloud:Deezer Downloads") == os.path.join(
        str(icloud), "Deezer Downloads"
    )
    assert paths.normalizar_caminho_ios("~iCloud/Deezer Downloads") == os.path.join(
        str(icloud), "Deezer Downloads"
    )
    # Sem iCloud no aparelho: literal preservado, nada cai em outra pasta.
    monkeypatch.setenv(paths.ENV_ICLOUD, str(tmp_path / "nao-existe"))
    assert paths.normalizar_caminho_ios("icloud:Deezer Downloads") == "icloud:Deezer Downloads"
