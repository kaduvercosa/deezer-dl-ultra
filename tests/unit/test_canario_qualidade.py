"""Canário de qualidade do doctor: mock/contrato, sem conta real."""

from __future__ import annotations

import json

from deezer_dl.api import auth
from deezer_dl.api.models import Faixa
from deezer_dl.cli import canario
from deezer_dl.cli import main as cli_main

MP3_SAMPLE = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20


class _ClienteFake:
    def __init__(self, rotulo: str = "MP3 128 kbps"):
        self.rotulo = rotulo
        self.qualidades_pedidas: list[int] = []

    def faixa(self, faixa_id: str) -> Faixa:
        return Faixa(id=faixa_id, titulo="Faixa", artista="Artista")

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        self.qualidades_pedidas.append(qualidade)
        return MP3_SAMPLE, self.rotulo, ".mp3", "MP3"


def _estado(hq, lossless, country="BR", hires=None):
    return {
        "can_stream_hq": hq,
        "can_stream_lossless": lossless,
        "can_stream_hires": hires,
        "country": country,
        "offer_name": "Deezer Premium",
        "plano": auth.rotulo_plano(hq, lossless),
    }


def test_maior_formato_so_com_prova():
    # Lossless provado tenta o teto Hi-Res sobre o mesmo FLAC
    # conhecido; Hi-Res negado por prova limita ao FLAC comum.
    assert canario.maior_formato_provado(_estado(True, True))[0] == 3
    assert canario.maior_formato_provado(_estado(True, True, hires=False)) == (2, "FLAC")
    assert canario.maior_formato_provado(_estado(True, True, hires=True))[0] == 3
    assert canario.maior_formato_provado(_estado(True, False)) == (1, "MP3 320 kbps")
    assert canario.maior_formato_provado(_estado(False, False)) == (0, "MP3 128 kbps")
    assert canario.maior_formato_provado(_estado(None, None)) is None
    assert canario.maior_formato_provado(_estado(None, False)) is None


def test_canario_desconhecido_nao_baixa_nada():
    cliente = _ClienteFake()
    relatorio = canario.executar_canario(cliente, _estado(None, None, country=""), "123")
    assert relatorio["ok"] is False
    assert cliente.qualidades_pedidas == []
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "can_stream_hq=None" in linhas
    assert "country=(vazio)" in linhas


def test_canario_hq_tenta_320_e_sonda_entregue_com_fallback():
    cliente = _ClienteFake("MP3 128 kbps")
    relatorio = canario.executar_canario(cliente, _estado(True, False), "123")
    assert cliente.qualidades_pedidas == [1]
    assert relatorio["ok"] is True
    assert relatorio["formato_tentado"] == "MP3 320 kbps"
    assert relatorio["formato_entregue"] == "MP3 128 kbps"
    assert relatorio["sondado"] == "MP3 128 kbps"
    assert relatorio["bitrate_kbps"] == 128
    assert "fallback de qualidade" in str(relatorio["aviso"])
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "arl" not in linhas.lower()


def test_canario_padrao_provado_nao_tenta_maior():
    cliente = _ClienteFake()
    relatorio = canario.executar_canario(cliente, _estado(False, False), "123")
    assert cliente.qualidades_pedidas == [0]
    assert "sem tentar formato maior" in str(relatorio["aviso"])


def test_assinatura_e_sondagem_fixture():
    assert canario.assinatura(b"fLaC" + b"\x00" * 40) == "fLaC (FLAC)"
    assert canario.assinatura(b"ID3" + b"\x00" * 40).startswith("ID3")
    assert canario.assinatura(b"\x00\x00\x00\x18ftypM4A ") == "ftyp (MP4/M4A)"
    sonda = canario.sondar_bytes(MP3_SAMPLE, ".mp3")
    assert sonda["sondado"] == "MP3 128 kbps"
    assert sonda["assinatura"].startswith("frame sync")


def test_doctor_canario_sem_faixa_pede_referencia(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path))
    assert cli_main(["doctor", "--canario-qualidade", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["canario_qualidade"]["ok"] is False
    assert "URL ou ID da faixa" in dados["canario_qualidade"]["motivo"]


def test_canario_audio_ilegivel_falha():
    class ClienteLixo(_ClienteFake):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return b"nao-e-audio" * 10, "MP3 320 kbps", ".mp3", "MP3"

    relatorio = canario.executar_canario(ClienteLixo(), _estado(True, False), "123")
    assert relatorio["ok"] is False
    assert relatorio["reconhecido"] is False
    assert "não foi reconhecido" in str(relatorio["motivo"])


def test_canario_falha_download_vira_relatorio():
    from deezer_dl.nucleo.exceptions import DeezerUltraError

    class ClienteSemStream(_ClienteFake):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            raise DeezerUltraError("o Deezer não liberou stream para a faixa 123 em MP3_320")

    relatorio = canario.executar_canario(ClienteSemStream(), _estado(True, False), "123")
    assert relatorio["ok"] is False
    assert "não liberou stream" in str(relatorio["motivo"])
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "resultado: falhou" in linhas


def test_canario_referencia_album_vira_relatorio():
    relatorio = canario.executar_canario(
        _ClienteFake(), _estado(True, False), "https://www.deezer.com/album/123"
    )
    assert relatorio["ok"] is False
    assert "URL/ID de uma faixa" in str(relatorio["motivo"])
