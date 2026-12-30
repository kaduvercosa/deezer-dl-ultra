"""Canário opt-in de qualidade do ``doctor`` (conta real, local).

Tenta só o maior formato que o entitlement **provado** libera:
lossless provado pede o teto Hi-Res (``quality=3`` = ``FLAC_24``
primeiro, com fallback avisado) para o veredito sair do arquivo
sondado (acima ou não de
16-bit/44,1 kHz); Hi-Res provado ``False`` limita ao FLAC comum.
O download padrão também é ``quality=3``, mas o canário continua
guiado pela prova de entitlement, não pela config.
HQ -> MP3 320, padrão provado -> MP3 128 sem tentar maior,
desconhecido -> não baixa nada. Saída sanitizada: nenhum
ARL/cookie/token/URL assinada aparece; headers só pela allowlist
e DRM detectado é relatado sem nenhum contorno.
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

from deezer_dl.api.referencia import resolver_referencia
from deezer_dl.downloads.downloader import _aviso_entrega, aviso_fallback
from deezer_dl.downloads.qualidade import (
    assinatura_audio,
    detectar_drm,
    sanitizar_headers,
    veredito_hires,
)
from deezer_dl.nucleo.exceptions import DeezerUltraError

_FORMATOS = {
    0: "MP3 128 kbps",
    1: "MP3 320 kbps",
    2: "FLAC",
    3: "FLAC_24 (teto Hi-Res 24bit/192kHz; fallback FLAC/MP3 avisado)",
}


def maior_formato_provado(estado: dict[str, object]) -> tuple[int, str] | None:
    """Maior formato que o entitlement provado libera, ou ``None``."""
    if estado.get("can_stream_lossless") is True:
        # Hi-Res negado por prova limita ao FLAC; provado ou não
        # confirmado tenta FLAC_24 com fallback avisado.
        if estado.get("can_stream_hires") is False:
            return 2, _FORMATOS[2]
        return 3, _FORMATOS[3]
    if estado.get("can_stream_hq") is True:
        return 1, _FORMATOS[1]
    if estado.get("can_stream_hq") is False and estado.get("can_stream_lossless") is False:
        return 0, _FORMATOS[0]
    return None


def assinatura(dados: bytes) -> str:
    """Assinatura do contêiner pelos primeiros bytes (sem inventar codec)."""
    return assinatura_audio(dados)


def sondar_bytes(dados: bytes, extensao: str) -> dict[str, object]:
    """Qualidade real sondada do arquivo entregue (mutagen/ultra-core)."""
    from ultra_core.qualidade import sondar_qualidade

    resultado: dict[str, object] = {"assinatura": assinatura(dados), "bytes": len(dados)}
    fd, caminho = tempfile.mkstemp(prefix="dzdl-canario-", suffix=extensao or ".bin")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(dados)
        info = sondar_qualidade(caminho)
    finally:
        if os.path.exists(caminho):
            os.remove(caminho)
    if info is None or not info.conhecida:
        resultado["sondado"] = "não reconhecido como áudio conhecido"
        resultado["reconhecido"] = False
        return resultado
    resultado["reconhecido"] = True
    resultado["sondado"] = info.rotulo_curto
    resultado["formato_sondado"] = info.formato
    resultado["bitrate_kbps"] = info.bitrate_kbps
    resultado["bits"] = info.bits
    resultado["taxa_hz"] = info.taxa_hz
    return resultado


def executar_canario(
    cliente: Any, estado: dict[str, object], referencia: str, *, proxy: str = ""
) -> dict[str, object]:
    """Roda o canário e devolve o relatório sanitizado (sem segredo)."""
    relatorio: dict[str, object] = {
        "can_stream_hq": estado.get("can_stream_hq"),
        "can_stream_lossless": estado.get("can_stream_lossless"),
        "can_stream_hires": estado.get("can_stream_hires"),
        "country": estado.get("country") or "",
        "offer_name": estado.get("offer_name") or "",
        "plano": estado.get("plano") or "",
    }
    maior = maior_formato_provado(estado)
    if maior is None:
        relatorio["ok"] = False
        relatorio["motivo"] = (
            "entitlement não confirmado: o canário não tenta formato maior "
            "sem prova; rode `dzdl auth`/`dzdl login` e tente de novo"
        )
        return relatorio
    qualidade, rotulo_tentado = maior
    relatorio["formato_tentado"] = rotulo_tentado
    relatorio["qualidade_pedida"] = qualidade
    if qualidade == 0:
        relatorio["aviso"] = (
            "sem HQ/lossless provado nesta conta: canário limitado a MP3 128 kbps, sem tentar formato maior"
        )
    try:
        ref = resolver_referencia(referencia, proxy=proxy)
        if ref.tipo not in ("", "track"):
            raise DeezerUltraError("canário de qualidade pede URL/ID de uma faixa (track)")
        faixa = cliente.faixa(ref.id)
        relatorio["faixa"] = f"{faixa.artista} — {faixa.titulo}".strip(" —") or faixa.id
        conteudo, rotulo_entregue, extensao, codec = cliente.baixar_stream_completo(
            faixa, qualidade=qualidade, allow_fallback=True
        )
    except DeezerUltraError as exc:
        # Falha esperada vira relatório sanitizado (doctor --json
        # emite o mesmo envelope), nunca só erro em stderr.
        relatorio["ok"] = False
        relatorio["motivo"] = str(exc)
        return relatorio
    relatorio["formato_entregue"] = rotulo_entregue
    relatorio["filesize_flac_24"] = int(getattr(faixa, "filesize_flac_24", 0) or 0)
    relatorio["fallback_filesize_flac_24"] = int(getattr(faixa, "fallback_filesize_flac_24", 0) or 0)
    entregas = getattr(cliente, "ultimas_entregas_stream", None)
    info_entrega = entregas.get(faixa.id, {}) if isinstance(entregas, dict) else {}
    if isinstance(info_entrega, dict) and info_entrega:
        relatorio["formato_pedido_api"] = info_entrega.get("formato_pedido") or ""
        relatorio["formato_entregue_api"] = info_entrega.get("formato_entregue") or ""
        relatorio["faixa_substituta"] = bool(info_entrega.get("faixa_substituta"))
        relatorio["token_alternativo"] = bool(info_entrega.get("token_alternativo"))
        relatorio["faixa_efetiva"] = info_entrega.get("faixa_efetiva") or faixa.id
        relatorio["tentativas_recusadas"] = info_entrega.get("tentativas_recusadas") or []
        # Dica do song.getData fresco (canário/debug): >0 coincidiu
        # com liberação, =0 não prova ausência de Hi-Res.
        relatorio["filesize_flac_24"] = int(info_entrega.get("filesize_flac_24") or 0)
        relatorio["fallback_filesize_flac_24"] = int(info_entrega.get("fallback_filesize_flac_24") or 0)
    relatorio["formato_api_conhecido"] = str(relatorio.get("formato_entregue_api") or "") or (
        "FLAC_24" if qualidade == 3 else "FLAC" if qualidade == 2 else rotulo_entregue
    )
    headers = sanitizar_headers(getattr(cliente, "ultimos_headers_stream", None))
    relatorio["headers_sanitizados"] = headers
    marcadores_drm = detectar_drm(conteudo, headers)
    relatorio["drm_marcadores"] = marcadores_drm
    relatorio.update(sondar_bytes(conteudo, extensao))
    bits_sondados = relatorio.get("bits")
    taxa_sondada = relatorio.get("taxa_hz")
    codigo, texto, acima = veredito_hires(
        str(relatorio.get("formato_sondado") or codec or ""),
        bits_sondados if isinstance(bits_sondados, int) else None,
        taxa_sondada if isinstance(taxa_sondada, int) else None,
    )
    relatorio["hires_veredito"] = codigo
    relatorio["hires_texto"] = texto
    relatorio["acima_de_cd"] = acima
    # Aviso com o motivo registrado da Media API (entitlement/
    # formato/DRM/região) e faixa substituta, igual ao download.
    from deezer_dl.configuracao.settings import Settings as _Settings

    aviso = _aviso_entrega(
        _Settings(quality=qualidade),
        cliente,
        faixa,
        str(relatorio.get("sondado") or rotulo_entregue),
        codec,
    ) or aviso_fallback(qualidade, str(relatorio.get("sondado") or rotulo_entregue), codec)
    if aviso:
        relatorio["aviso"] = aviso
    # "ok" do canário = diagnóstico rodou e o arquivo é áudio; sucesso
    # Hi-Res é outra coisa e nunca é fingido com fallback/CD.
    relatorio["sucesso_hires"] = bool(qualidade == 3 and codigo == "hires_confirmado" and not aviso)
    if marcadores_drm:
        relatorio["ok"] = False
        relatorio["motivo"] = (
            "DRM detectado na entrega (" + ", ".join(marcadores_drm) + "); nenhum contorno é tentado"
        )
        return relatorio
    if not relatorio.get("reconhecido"):
        relatorio["ok"] = False
        relatorio["motivo"] = "arquivo entregue não foi reconhecido como áudio na sondagem"
        return relatorio
    relatorio["ok"] = True
    return relatorio


def linhas_relatorio(relatorio: dict[str, object]) -> list[str]:
    """Relatório em texto puro sanitizado, pronto para colar no chat."""
    linhas = [
        "Canário de qualidade (saída sanitizada, sem credencial):",
        f"can_stream_hq={relatorio.get('can_stream_hq')}",
        f"can_stream_lossless={relatorio.get('can_stream_lossless')}",
        f"can_stream_hires={relatorio.get('can_stream_hires')}",
        f"country={relatorio.get('country') or '(vazio)'}",
        f"offer_name={relatorio.get('offer_name') or '(vazio)'}",
        f"plano={relatorio.get('plano') or '(não confirmado)'}",
    ]
    if relatorio.get("motivo") and not relatorio.get("formato_tentado"):
        linhas.append(f"resultado: não rodou -- {relatorio['motivo']}")
        return linhas
    linhas.append(f"faixa: {relatorio.get('faixa')}")
    linhas.append(f"formato tentado (maior provado): {relatorio.get('formato_tentado')}")
    linhas.append(f"formato entregue: {relatorio.get('formato_entregue')}")
    if relatorio.get("formato_pedido_api") or relatorio.get("formato_entregue_api"):
        linhas.append(
            "formato API: pedido "
            f"{relatorio.get('formato_pedido_api') or '?'} · entregue "
            f"{relatorio.get('formato_entregue_api') or '?'}"
        )
    if "filesize_flac_24" in relatorio:
        linhas.append(
            "FILESIZE_FLAC_24 (dica, não promessa): principal "
            f"{relatorio.get('filesize_flac_24')} · substituta "
            f"{relatorio.get('fallback_filesize_flac_24')}"
        )
    tentativas = relatorio.get("tentativas_recusadas")
    if isinstance(tentativas, list) and tentativas:
        resumo = "; ".join(
            f"{item.get('formato')} [{item.get('categoria')}] {item.get('erro')}"
            for item in tentativas
            if isinstance(item, dict)
        )
        linhas.append(f"tentativas recusadas antes do fallback: {resumo}")
    if relatorio.get("faixa_substituta"):
        linhas.append(f"faixa substituta entregue pelo Deezer (efetiva {relatorio.get('faixa_efetiva')})")
    elif relatorio.get("token_alternativo"):
        linhas.append("token alternativo da mesma faixa (FALLBACK), sem troca de faixa")
    linhas.append(
        f"sondado do arquivo: {relatorio.get('sondado')} "
        f"(assinatura {relatorio.get('assinatura')}, {relatorio.get('bytes')} bytes)"
    )
    if relatorio.get("hires_texto"):
        linhas.append(f"veredito Hi-Res: {relatorio['hires_texto']}")
    headers = relatorio.get("headers_sanitizados")
    if isinstance(headers, dict) and headers:
        linhas.append("headers sanitizados: " + ", ".join(f"{k}={v}" for k, v in sorted(headers.items())))
    marcadores = relatorio.get("drm_marcadores")
    texto_drm = (
        ", ".join(str(m) for m in marcadores)
        if isinstance(marcadores, list) and marcadores
        else "nenhum marcador detectado"
    )
    linhas.append("DRM: " + texto_drm)
    linhas.append(f"aviso: {relatorio.get('aviso') or 'sem fallback'}")
    if relatorio.get("motivo"):
        linhas.append(f"resultado: falhou -- {relatorio['motivo']}")
    elif relatorio.get("aviso"):
        linhas.append("resultado: fallback (não é a qualidade pedida)")
    return linhas
