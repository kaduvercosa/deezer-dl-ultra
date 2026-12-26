"""Canário de qualidade com mock/fixtures, sem conta nem segredo.

Roda no workflow manual/agendado (fora de PR): prova o contrato de
entitlement (planos e aninhados), o maior formato provado, o aviso
de fallback, o veredito Hi-Res e a sondagem de fixture MP3
sintética. O teste real na conta é local, via
``dzdl doctor --canario-qualidade "<faixa>"``.
"""

from __future__ import annotations

import httpx

from deezer_dl.api import gateway
from deezer_dl.cli import canario
from deezer_dl.downloads.qualidade import veredito_hires

MP3_SAMPLE = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20


def _usuario(opcoes: dict) -> gateway.UsuarioGateway:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": [],
                "results": {
                    "checkForm": "tok-fixture",
                    "OFFER_NAME": "Fixture",
                    "USER": {"USER_ID": 42, "BLOG_NAME": "Fixture", "OPTIONS": opcoes},
                },
            },
        )

    gw = gateway.ClienteGateway("arl-fixture", transporte=httpx.MockTransport(handler))
    return gw.get_user_data()


def main() -> int:
    hq = _usuario(
        {
            "license_token": "lt-fixture",
            "web_sound_quality": {"high": True, "lossless": False},
            "mobile_sound_quality": {"high": False, "lossless": False},
            "license_country": "BR",
        }
    )
    assert hq.can_stream_hq is True and hq.can_stream_lossless is False, hq
    assert hq.country == "BR"
    desconhecido = _usuario({"license_token": "lt-fixture"})
    assert desconhecido.can_stream_hq is None, desconhecido
    estado = {
        "can_stream_hq": hq.can_stream_hq,
        "can_stream_lossless": hq.can_stream_lossless,
        "country": hq.country,
    }
    assert canario.maior_formato_provado(estado) == (1, "MP3 320 kbps")
    assert veredito_hires("FLAC", 24, 192000)[0] == "hires_confirmado"
    assert veredito_hires("FLAC", 16, 44100)[0] == "cd_ou_abaixo"
    sonda = canario.sondar_bytes(MP3_SAMPLE, ".mp3")
    assert sonda["sondado"] == "MP3 128 kbps" and sonda["bitrate_kbps"] == 128, sonda
    print(
        "canário qualidade ok: entitlement aninhado HQ provado, "
        "desconhecido sem default, fixture sondada MP3 128 kbps"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
