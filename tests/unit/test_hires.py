"""Hi-Res 24/192: teto sem formato inventado, veredito e pasta real."""

from __future__ import annotations

import asyncio
import os

import pytest

from deezer_dl.api import auth
from deezer_dl.api.models import Faixa
from deezer_dl.cli import _parser, canario
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.constants import QUALITY_BY_NAME, QUALITY_MAP
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.qualidade import (
    aviso_fallback,
    detectar_drm,
    etiqueta_pasta_de_rotulo,
    posto_qualidade,
    sanitizar_headers,
    veredito_hires,
)
from deezer_dl.nucleo.exceptions import ConfigError, DownloadError


def _flac(bits: int, taxa: int) -> bytes:
    """FLAC mínimo com STREAMINFO válido p/ o probe (mutagen)."""
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


class _ClienteFlac:
    tem_arl = True

    def __init__(self, por_id: dict[str, tuple[int, int]]):
        self.por_id = por_id
        self.qualidades: list[int] = []
        self.ultimos_headers_stream = {
            "content-type": "audio/flac",
            "content-length": "123",
            "cookie": "arl=segredo",
            "location": "https://cdn.exemplo/x?sig=segredo",
        }

    def faixa(self, faixa_id: str) -> Faixa:
        return Faixa(id=faixa_id, titulo="Faixa", artista="Artista", album="Álbum", ano=2026)

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        self.qualidades.append(qualidade)
        bits, taxa = self.por_id[faixa.id]
        return _flac(bits, taxa), "FLAC", ".flac", "FLAC"


def _estado(hires=None):
    return {
        "can_stream_hq": True,
        "can_stream_lossless": True,
        "can_stream_hires": hires,
        "country": "BR",
        "offer_name": "Fixture",
        "plano": auth.rotulo_plano(True, True, hires),
    }


def test_teto_3_pede_flac_24():
    assert QUALITY_MAP[3] == "FLAC_24"
    assert QUALITY_BY_NAME["FLAC"] == 2
    assert QUALITY_BY_NAME["FLAC_24"] == 3
    Settings(directory="/tmp/dl", quality=3).validate()
    with pytest.raises(ConfigError):
        Settings(directory="/tmp/dl", quality=4).validate()
    args = _parser().parse_args(["dl", "123", "--quality", "3"])
    assert args.quality == 3


def test_config_set_quality_3(tmp_path):
    settings = settings_mod.definir("quality", "3", str(tmp_path))
    assert settings.quality == 3
    with pytest.raises(ConfigError):
        settings_mod.definir("quality", "4", str(tmp_path))


def test_entitlement_hires_tri_state_persiste(tmp_path):
    pasta = str(tmp_path)
    auth.salvar_sessao(auth.Sessao(arl="a", can_stream_lossless=True), pasta)
    relida = auth.ler_sessao(pasta)
    assert relida.can_stream_hires is None  # ausente nunca vira False
    estado = auth.estado_login(pasta)
    assert estado["can_stream_hires"] is None
    assert estado["hires_confirmado"] is False
    assert "Hi-Res" not in str(estado["plano"])

    auth.atualizar_entitlement(relida, {"can_stream_hires": True})
    auth.salvar_sessao(relida, pasta)
    assert auth.ler_sessao(pasta).can_stream_hires is True
    assert "Hi-Res" in auth.rotulo_plano(True, True, True)

    # Valor vazio/ausente não apaga prova guardada.
    auth.atualizar_entitlement(relida, {"can_stream_hires": None})
    assert relida.can_stream_hires is True
    auth.atualizar_entitlement(relida, {"can_stream_hires": False})
    auth.salvar_sessao(relida, pasta)
    assert auth.ler_sessao(pasta).can_stream_hires is False


def test_veredito_acima_de_cd():
    assert veredito_hires("FLAC", 24, 192000)[0] == "hires_confirmado"
    assert veredito_hires("FLAC", 24, 44100)[2] is True
    assert veredito_hires("FLAC", 16, 48000)[2] is True
    codigo, texto, acima = veredito_hires("FLAC", 16, 44100)
    assert (codigo, acima) == ("cd_ou_abaixo", False)
    assert "16bit/44,1kHz" in texto
    assert veredito_hires("FLAC", None, None)[0] == "indeterminado"
    assert veredito_hires("MP3", 24, 192000)[0] == "indeterminado"


def test_posto_fallback_e_etiqueta():
    assert posto_qualidade("FLAC 24bit/192kHz", "FLAC") == 3
    assert posto_qualidade("FLAC 16bit/44,1kHz", "FLAC") == 2
    assert aviso_fallback(3, "FLAC 24bit/192kHz", "FLAC") == ""
    aviso = aviso_fallback(3, "FLAC 16bit/44,1kHz", "FLAC")
    assert "24b -> 16b" in aviso
    assert "teto 24/192" in aviso
    assert "entregue FLAC 16bit/44,1kHz" in aviso
    assert etiqueta_pasta_de_rotulo("FLAC 24bit/192kHz") == "FLAC 24/192"
    assert etiqueta_pasta_de_rotulo("qualidade desconhecida") == ""


def test_headers_sanitizados_allowlist():
    seguros = sanitizar_headers(
        {
            "Content-Type": "audio/flac",
            "Content-Length": "42",
            "Cookie": "arl=segredo",
            "Authorization": "Bearer segredo",
            "Location": "https://cdn.exemplo/x?sig=segredo",
            "Server": "https://interno.exemplo",
            "X-Custom": "qualquer",
        }
    )
    assert seguros == {"content-type": "audio/flac", "content-length": "42"}
    assert "segredo" not in str(seguros)


def test_drm_detecta_sem_bypass_e_sem_falso_positivo_flac():
    mp4_drm = b"\x00\x00\x00\x18ftypM4A " + b"\x00\x00\x00\x10pssh" + b"\x00" * 8
    assert "box pssh" in detectar_drm(mp4_drm)
    widevine = _flac(24, 192000) + bytes.fromhex("edef8ba979d64acea3c827dcd51d21ed")
    assert detectar_drm(widevine) == ["Widevine (pssh)"]
    assert detectar_drm(b"audio", {"content-type": "application/drm"}) == ["content-type DRM"]
    # Sequência solta em FLAC não é box MP4: sem falso positivo.
    assert detectar_drm(_flac(16, 44100) + b"psshsinf") == []


def test_canario_hires_confirmado_headers_sem_segredo():
    cliente = _ClienteFlac({"1": (24, 192000)})
    relatorio = canario.executar_canario(cliente, _estado(), "1")
    assert cliente.qualidades == [3]
    assert relatorio["ok"] is True
    assert relatorio["hires_veredito"] == "hires_confirmado"
    assert relatorio["acima_de_cd"] is True
    assert relatorio["bits"] == 24
    assert relatorio["taxa_hz"] == 192000
    assert relatorio["formato_api_conhecido"] == "FLAC_24"
    linhas = "\n".join(canario.linhas_relatorio(relatorio))
    assert "veredito Hi-Res" in linhas
    assert "can_stream_hires=None" in linhas
    assert "segredo" not in linhas
    assert "cookie" not in linhas.lower()


def test_canario_cd_fallback_e_hires_negado_limita_flac():
    cliente = _ClienteFlac({"1": (16, 44100)})
    relatorio = canario.executar_canario(cliente, _estado(), "1")
    assert relatorio["ok"] is True
    assert relatorio["hires_veredito"] == "cd_ou_abaixo"
    assert "fallback:" in str(relatorio["aviso"])

    cliente2 = _ClienteFlac({"1": (16, 44100)})
    relatorio2 = canario.executar_canario(cliente2, _estado(hires=False), "1")
    assert cliente2.qualidades == [2]
    assert "fallback" not in str(relatorio2.get("aviso") or "")


def test_canario_drm_falha_sem_contorno():
    class ClienteDrm(_ClienteFlac):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            dados = b"\x00\x00\x00\x18ftypM4A " + b"\x00\x00\x00\x10pssh" + b"\x00" * 32
            return dados, "FLAC", ".flac", "FLAC"

    relatorio = canario.executar_canario(ClienteDrm({"1": (24, 192000)}), _estado(), "1")
    assert relatorio["ok"] is False
    assert "DRM detectado" in str(relatorio["motivo"])
    assert "nenhum contorno" in str(relatorio["motivo"])


def _baixar_album(tmp_path, por_id):
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixas = [
        Faixa(
            id=faixa_id,
            titulo=f"Faixa {faixa_id}",
            artista="Artista",
            album="Álbum",
            ano=2026,
            numero=int(faixa_id),
        )
        for faixa_id in por_id
    ]
    plano = downloader.planejar_album(settings, None, faixas)
    cliente = _ClienteFlac(por_id)
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    return settings, plano, cliente, resultados


def test_pasta_hires_uniforme_qualidade_real(tmp_path):
    _settings, plano, cliente, resultados = _baixar_album(tmp_path, {"1": (24, 192000)})
    assert cliente.qualidades == [3]
    assert os.path.basename(plano.pasta).endswith("[FLAC 24／192]")
    assert resultados[0].qualidade_real == "FLAC 24bit/192kHz"
    assert resultados[0].aviso == ""
    assert os.path.isfile(resultados[0].caminho)
    assert "[FLAC 24／192]" in resultados[0].caminho


def test_pasta_cd_e_mista_sem_prometer_teto(tmp_path):
    _s, plano, _c, resultados = _baixar_album(tmp_path, {"1": (16, 44100)})
    assert os.path.basename(plano.pasta).endswith("[FLAC 16／44.1]")
    assert "fallback:" in resultados[0].aviso

    _s2, plano2, _c2, resultados2 = _baixar_album(tmp_path / "misto", {"1": (24, 192000), "2": (16, 44100)})
    assert os.path.basename(plano2.pasta).endswith("[FLAC 24／192 · 16／44.1]")
    assert resultados2[0].aviso == ""
    assert "fallback" in resultados2[1].aviso


def test_download_drm_nao_grava(tmp_path):
    class ClienteDrm(_ClienteFlac):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            dados = b"\x00\x00\x00\x18ftypM4A " + b"\x00\x00\x00\x10sinf" + b"\x00" * 32
            return dados, "FLAC", ".flac", "FLAC"

    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixa = Faixa(id="1", titulo="Faixa", artista="Artista", album="Álbum")
    with pytest.raises(DownloadError, match="DRM detectado"):
        downloader.baixar_faixa(settings, ClienteDrm({"1": (24, 192000)}), faixa, settings.directory)
    assert not list((tmp_path / "dl").rglob("*.flac"))
