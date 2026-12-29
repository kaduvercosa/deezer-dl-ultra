"""Sonda fase 2: existente reconhecido sem incompleto eterno."""

import os
import unicodedata

from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader as dl


def test_flac_vence_mp3_e_ogg_e_caixa_unicode(tmp_path):
    pasta = str(tmp_path)
    for nome in ("01. Música.mp3", "01. Música.FLAC"):
        open(os.path.join(pasta, nome), "wb").close()
    achado = dl._existente(pasta, unicodedata.normalize("NFD", "01. Música"), "1")
    assert achado.endswith(".FLAC")
    open(os.path.join(pasta, "02. Outra.ogg"), "wb").close()
    assert dl._existente(pasta, "02. Outra", "2").endswith(".ogg")


def test_fallback_aceita_existente_sem_loop(tmp_path, monkeypatch):
    settings = Settings(directory=str(tmp_path), quality=2, allow_quality_fallback=True, check_storage=False)
    mp3 = str(tmp_path / "01. Um.mp3")
    open(mp3, "wb").close()
    monkeypatch.setattr(dl, "_formatar_qualidade_real", lambda c, q: "MP3 128kbps")
    monkeypatch.setattr(dl, "qualidade_da_tag", lambda c: "")
    assert dl._reutilizavel(settings, mp3) is True  # estado preservado, não completo


def test_isrc_divergente_recusa_homonimo(tmp_path, monkeypatch):
    pasta = str(tmp_path)
    open(os.path.join(pasta, "01. Um.flac"), "wb").close()
    monkeypatch.setattr(dl, "id_da_tag", lambda c: "")
    monkeypatch.setattr(dl, "isrc_da_tag", lambda c: "BRXXX0000001")
    assert dl._existente(pasta, "01. Um", "9", faixa_isrc="BRXXX0000002") == ""
    assert dl._existente(pasta, "01. Um", "9", faixa_isrc="BRXXX0000001")
