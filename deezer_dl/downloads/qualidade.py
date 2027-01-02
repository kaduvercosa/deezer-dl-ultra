"""Teto Hi-Res, veredito da qualidade real, headers e DRM.

``quality=3`` é um **teto configurável** (até FLAC 24-bit/192 kHz):
pede ``FLAC_24`` primeiro e cai p/ ``FLAC``/MP3 com aviso. Só o
arquivo entregue, sondado, diz bits/taxa reais -- inclusive quando
o Hi-Res vem dentro do formato ``FLAC``. Nada aqui descriptografa
ou contorna DRM.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

# Cálculo de pasta centralizado do núcleo #137, detectado sem
# quebrar clone desencontrado (núcleo publicado antigo não tem os
# nomes; import direto derrubaria até o mypy do CI contra o PyPI).
import ultra_core.qualidade as _qualidade_nucleo
from ultra_core.qualidade import QualidadeReal, agregar_qualidades

_agregar_de_arquivos_nucleo: Any = getattr(_qualidade_nucleo, "agregar_qualidades_de_arquivos", None)
_valores_agregado_nucleo: Any = getattr(_qualidade_nucleo, "valores_template_agregado", None)

QUALIDADE_HIRES = 3
BITS_TETO_HIRES = 24
TAXA_TETO_HIRES_HZ = 192_000
BITS_CD = 16
TAXA_CD_HZ = 44_100

# Só headers de transporte/conteúdo sem credencial entram em
# relatório. Cookie, Authorization, Location assinada, Set-Cookie e
# qualquer header fora da lista são descartados, nunca mascarados
# parcialmente (máscara ainda vaza comprimento/prefixo).
_HEADERS_SEGUROS = (
    "accept-ranges",
    "content-length",
    "content-range",
    "content-type",
    "last-modified",
    "server",
)
_VALOR_PERIGOSO = re.compile(
    r"(https?://|bearer\s|cookie|token|arl|license|signature|sig=|expires=)",
    re.IGNORECASE,
)

# Marcadores estruturais de DRM (detecção apenas; sem bypass).
# UUID do Widevine no box ``pssh`` e boxes de proteção MP4.
_WIDEVINE_UUID = bytes.fromhex("edef8ba979d64acea3c827dcd51d21ed")
_BOXES_DRM = (b"pssh", b"sinf", b"schm", b"tenc", b"enca", b"encv")
_TRECHO_DRM = 1024 * 1024


def sanitizar_headers(headers: Mapping[str, object] | None) -> dict[str, str]:
    """Headers seguros p/ relatório: allowlist, sem URL/credencial."""
    if not headers:
        return {}
    por_nome = {str(nome).strip().lower(): valor for nome, valor in headers.items()}
    saida: dict[str, str] = {}
    for nome in _HEADERS_SEGUROS:
        bruto = por_nome.get(nome)
        if bruto is None:
            continue
        valor = "".join(c for c in str(bruto) if c.isprintable()).strip()[:160]
        if valor and not _VALOR_PERIGOSO.search(valor):
            saida[nome] = valor
    return saida


def detectar_drm(
    dados: bytes,
    headers: Mapping[str, object] | None = None,
) -> list[str]:
    """Marcadores de DRM no contêiner/headers, sem tentar abrir nada.

    Boxes MP4 só contam em contêiner ``ftyp`` (áudio FLAC/MP3 com a
    sequência solta nos dados não vira falso DRM); o UUID Widevine e
    um ``Content-Type`` declarando DRM contam em qualquer entrega.
    """
    marcadores: list[str] = []
    seguros = sanitizar_headers(headers)
    tipo = seguros.get("content-type", "").lower()
    if "drm" in tipo or "widevine" in tipo or "playready" in tipo or "fairplay" in tipo:
        marcadores.append("content-type DRM")
    trecho = dados[:_TRECHO_DRM]
    if _WIDEVINE_UUID in trecho:
        marcadores.append("Widevine (pssh)")
    if len(dados) > 8 and dados[4:8] == b"ftyp":
        for box in _BOXES_DRM:
            if box in trecho and box.decode() not in " ".join(marcadores):
                marcadores.append(f"box {box.decode()}")
    return marcadores


def _khz(taxa_hz: int) -> str:
    return f"{taxa_hz / 1000:g}".replace(".", ",")


def acima_de_cd(bits: int | None, taxa_hz: int | None) -> bool | None:
    """``True`` acima de 16/44,1; ``False`` provado até CD; senão None."""
    if bits is None or taxa_hz is None:
        return None
    return bits > BITS_CD or taxa_hz > TAXA_CD_HZ


def veredito_hires(
    formato: str | None,
    bits: int | None,
    taxa_hz: int | None,
) -> tuple[str, str, bool | None]:
    """``(código, texto, acima_de_cd)`` só pelo arquivo sondado."""
    acima = acima_de_cd(bits, taxa_hz)
    if (formato or "").upper() != "FLAC" or acima is None or bits is None or taxa_hz is None:
        return (
            "indeterminado",
            "Hi-Res não provado: bits/taxa FLAC não sondados do arquivo entregue",
            None,
        )
    if acima:
        return (
            "hires_confirmado",
            f"Hi-Res confirmado no arquivo entregue: FLAC {bits}bit/"
            f"{_khz(taxa_hz)}kHz, acima de 16bit/44,1kHz",
            True,
        )
    return (
        "cd_ou_abaixo",
        f"sem Hi-Res nesta entrega: FLAC {bits}bit/{_khz(taxa_hz)}kHz, não passa de 16bit/44,1kHz",
        False,
    )


def _qualidade_de_rotulo(rotulo: str, codec: str = "") -> QualidadeReal:
    texto = f"{codec} {rotulo}".strip()
    maiusculo = texto.upper()
    formato = "FLAC" if "FLAC" in maiusculo else "MP3" if "MP3" in maiusculo else ""
    bits = taxa_hz = bitrate = None
    casamento = re.search(r"(\d+)\s*bit\s*/\s*([\d.,]+)\s*kHz", texto, re.IGNORECASE)
    if casamento:
        bits = int(casamento.group(1))
        taxa_hz = round(float(casamento.group(2).replace(",", ".")) * 1000)
    else:
        casamento_pasta = re.search(r"\b(\d+)\s*/\s*([\d.,]+)\b", texto)
        if formato == "FLAC" and casamento_pasta:
            bits = int(casamento_pasta.group(1))
            taxa_hz = round(float(casamento_pasta.group(2).replace(",", ".")) * 1000)
    casamento_kbps = re.search(r"(\d+)\s*kbps", texto, re.IGNORECASE)
    if casamento_kbps:
        bitrate = int(casamento_kbps.group(1))
    return QualidadeReal(
        formato=formato or None,
        bits=bits,
        taxa_hz=taxa_hz,
        bitrate_kbps=bitrate,
    )


def posto_qualidade(rotulo: str, codec: str = "") -> int | None:
    """Posto do entregue: 3 Hi-Res provado, 2 FLAC, 1 MP3 320, 0 MP3 128."""
    qualidade = _qualidade_de_rotulo(rotulo, codec)
    if qualidade.formato == "FLAC":
        return QUALIDADE_HIRES if acima_de_cd(qualidade.bits, qualidade.taxa_hz) else 2
    if qualidade.bitrate_kbps is not None:
        return 1 if qualidade.bitrate_kbps >= 320 else 0
    if "320" in rotulo:
        return 1
    if "128" in rotulo:
        return 0
    return None


_ROTULOS_PEDIDOS = {
    0: "MP3 128 kbps",
    1: "MP3 320 kbps",
    2: "FLAC",
    3: "Hi-Res (teto 24/192)",
}


def assinatura_audio(dados: bytes) -> str:
    """Assinatura do contêiner entregue, sem inventar codec."""
    if dados.startswith(b"fLaC"):
        return "fLaC (FLAC)"
    if dados.startswith(b"ID3"):
        return "ID3 (MP3 com tag)"
    if len(dados) >= 2 and dados[0] == 0xFF and dados[1] & 0xE0 == 0xE0:
        return "frame sync MPEG (MP3)"
    if len(dados) > 8 and dados[4:8] == b"ftyp":
        return "ftyp (MP4/M4A)"
    if dados.lstrip()[:1] in (b"<", b"{"):
        return "texto/HTML/JSON (não é áudio)"
    return "desconhecida"


def formato_entregue_confere(dados: bytes, formato_api: str) -> bool:
    """A assinatura confere com o formato que a Media API liberou?

    FLAC exige ``fLaC``; MP3 exige ID3 ou frame sync. Página de
    erro/lixo descriptografado nunca vira sucesso com extensão
    de áudio.
    """
    formato = (formato_api or "").upper()
    if formato in ("FLAC", "FLAC_24"):
        return dados.startswith(b"fLaC")
    if formato.startswith("MP3"):
        return dados.startswith(b"ID3") or (len(dados) >= 2 and dados[0] == 0xFF and dados[1] & 0xE0 == 0xE0)
    return False


def aviso_fallback(
    qualidade_pedida: int,
    qualidade_real: str,
    codec: str = "",
    *,
    motivo: str = "",
) -> str:
    """Aviso quando o entregue ficou abaixo do pedido/teto (nunca mudo).

    Qualidade real desconhecida também avisa: sem bits/taxa/bitrate
    sondados não há sucesso provado, sobretudo no teto Hi-Res.
    FLAC entregue até CD é dito como formato entregue sem Hi-Res --
    isso, sozinho, não prova entitlement, catálogo nem região.
    ``motivo`` é a recusa registrada da Media API, quando houver.
    """
    pedida = _ROTULOS_PEDIDOS.get(qualidade_pedida, str(qualidade_pedida))
    posto = posto_qualidade(qualidade_real, codec)
    if posto is None:
        return f"qualidade não provada: pedido {pedida}, entregue {qualidade_real or 'desconhecida'}"
    if posto >= qualidade_pedida:
        return ""
    if qualidade_pedida == QUALIDADE_HIRES and posto == 2:
        bits = _qualidade_de_rotulo(qualidade_real, codec).bits
        setinha = f"24b -> {bits}b · " if bits else ""
        texto = f"fallback: {setinha}pedido {pedida}, entregue {qualidade_real} · sem Hi-Res provado"
    else:
        texto = f"fallback: pedido {pedida}, entregue {qualidade_real}"
    if motivo:
        texto += f" · motivo: {motivo}"
    return texto


def aviso_curto(aviso: str, qualidade_real: str = "") -> str:
    """Aviso p/ a linha do terminal/Atalho, sem repetir o já mostrado.

    O ramo ``Qualidade`` e o resumo já dizem a qualidade real
    entregue: o aviso curto fica só com pedido/motivo/faixa
    substituta. O aviso completo continua em ``ResultadoItem.aviso``
    (JSON/eventos/canário).
    """
    texto = " ".join(str(aviso or "").split()).strip()
    if qualidade_real:
        texto = texto.replace(f", entregue {qualidade_real}", "")
    texto = texto.replace(" (sem Hi-Res provado; causa não provada)", " · sem Hi-Res provado")
    texto = texto.replace(" (causa não provada)", "")
    texto = texto.replace("; motivo:", " · motivo:")
    texto = re.sub(
        r"faixa substituta entregue pelo Deezer \(pedida ([^,]+), entregue ([^)]+)\); "
        r"nome/tags/pasta são da faixa pedida -- confira se é a mesma gravação",
        r"faixa substituta do Deezer (pedida \1, entregue \2) · confira a gravação",
        texto,
    )
    texto = texto.replace("fallback de formato registrado:", "fallback de formato:")
    # Motivo verboso da Media API vira conciso na linha (o completo
    # fica no aviso/JSON): sem repetir a frase em toda faixa.
    texto = re.sub(
        r"motivo: FLAC_24 \[causa não classificada[^\]]*\] Media API não devolveu "
        r"fonte de stream nem erro explicativo",
        "motivo: FLAC_24 sem fonte (causa não classificada)",
        texto,
    )
    texto = texto.replace(
        "Media API não devolveu fonte de stream nem erro explicativo",
        "sem fonte de stream",
    )
    return texto.strip(" ;·")


def etiqueta_pasta(qualidades: Iterable[QualidadeReal | None]) -> str:
    """Etiqueta real da pasta (``FLAC 16/44.1``), vazia se desconhecida.

    Cálculo centralizado do ultra-core (#137,
    ``valores_template_agregado``): uniforme ``FLAC 16/44.1``/
    ``FLAC 24/48``/``MP3 320``, misto lista as distintas reais
    (``FLAC 24/96 · 16/44.1``) sem prometer o teto configurado nem
    a maior faixa pelas outras. Qualidade desconhecida em qualquer
    faixa bloqueia a etiqueta: pasta não promete pelas outras o
    que uma não provou. Núcleo antigo sem o cálculo: o agregado
    local devolve a mesma etiqueta.
    """
    agregado = agregar_qualidades(qualidades)
    if agregado.tem_desconhecida:
        return ""
    if _valores_agregado_nucleo is not None:
        return str(_valores_agregado_nucleo(agregado)["quality_tag"] or "")
    return agregado.quality_tag


def etiqueta_pasta_de_arquivos(caminhos: Iterable[str]) -> str:
    """Etiqueta da pasta sondando os arquivos reais (download/organize).

    ``agregar_qualidades_de_arquivos`` do núcleo (#137): cada
    arquivo é sondado (FLAC 16/44.1, Hi-Res real, MP3 pelo bitrate),
    o misto lista as qualidades reais sem dividir o álbum nem
    prometer o teto, ilegível conta como desconhecida e bloqueia
    a etiqueta. Núcleo antigo: sonda um a um pelo mesmo probe.
    """
    lista = list(caminhos)
    if _agregar_de_arquivos_nucleo is not None:
        agregado = _agregar_de_arquivos_nucleo(lista)
        if agregado.tem_desconhecida:
            return ""
        if _valores_agregado_nucleo is not None:
            return str(_valores_agregado_nucleo(agregado)["quality_tag"] or "")
        return agregado.quality_tag
    from ultra_core.qualidade import sondar_qualidade

    return etiqueta_pasta(sondar_qualidade(caminho) for caminho in lista)


def etiqueta_pasta_de_rotulo(rotulo: str, codec: str = "") -> str:
    """Etiqueta de um rótulo real (ex.: COMMENT), ou ``""``."""
    return etiqueta_pasta([_qualidade_de_rotulo(rotulo, codec)])


def agregado_resumo(rotulos: Iterable[str | None]) -> tuple[str, bool]:
    """``(texto, misto)`` do resumo, agrupado pelo agregado real.

    Igual ao ``dados_resumo`` do qobuz: uniforme vira uma linha
    (``FLAC 16bit/44,1kHz · 3 faixas``), misto uma por qualidade com
    contagem, da maior p/ a menor, desconhecida (``None``/rótulo sem
    prova) por último -- nunca a maior faixa como o álbum inteiro.
    Prévia é grupo próprio (``MP3 prévia 30s · 128 kbps``): agrupar
    com MP3 completo de mesmo bitrate esconderia que é prévia.
    ``misto`` diz se o detalhe por item precisa repetir a qualidade.
    """
    normais: list[QualidadeReal | None] = []
    previas: dict[str, int] = {}
    for rotulo in rotulos:
        texto = str(rotulo or "").strip()
        if "prévia" in texto.lower():
            previas[texto] = previas.get(texto, 0) + 1
        elif texto:
            qualidade = _qualidade_de_rotulo(texto)
            normais.append(qualidade if qualidade.conhecida else None)
        else:
            normais.append(None)
    partes: list[str] = []
    grupos = 0
    if normais:
        agregado = agregar_qualidades(normais)
        # Desconhecida sai do agregado p/ entrar depois da prévia.
        conhecidas = [q for q in normais if q is not None]
        if conhecidas:
            partes.append(agregar_qualidades(conhecidas).texto_resumo())
            grupos += len(agregar_qualidades(conhecidas).grupos)
        desconhecidas = agregado.desconhecidas
    else:
        desconhecidas = 0
    for texto, total in sorted(previas.items()):
        unidade = "faixa" if total == 1 else "faixas"
        partes.append(f"{texto} · {total} {unidade}")
        grupos += 1
    if desconhecidas:
        unidade = "faixa" if desconhecidas == 1 else "faixas"
        partes.append(f"qualidade desconhecida · {desconhecidas} {unidade}")
        grupos += 1
    return " · ".join(partes), grupos > 1


def qualidade_prevista_faixa(faixa: Any, qualidade_pedida: int) -> QualidadeReal:
    """Qualidade prevista da faixa antes de baixar (p/ o DESTINO).

    Só o que o catálogo prova: ``FILESIZE_FLAC_24 > 0`` prevê
    FLAC 24-bit (taxa só o arquivo sondado diz -- nunca 24/192 por
    teto), ``FILESIZE_FLAC > 0`` prevê FLAC sem bits, MP3 pelos
    filesizes de 320/128. Sem filesize (API pública), vale o formato
    do tier pedido, sem bits/taxa inventados. Pedido menor que o
    catálogo prevê o pedido (quem pede MP3 128 não recebe FLAC).
    """
    flac24 = int(getattr(faixa, "filesize_flac_24", 0) or 0) or int(
        getattr(faixa, "fallback_filesize_flac_24", 0) or 0
    )
    flac = int(getattr(faixa, "filesize_flac", 0) or 0)
    mp3_320 = int(getattr(faixa, "filesize_mp3_320", 0) or 0)
    mp3_128 = int(getattr(faixa, "filesize_mp3_128", 0) or 0)
    if qualidade_pedida >= 3 and flac24:
        return QualidadeReal(formato="FLAC", bits=24)
    if qualidade_pedida >= 2 and (flac or flac24):
        return QualidadeReal(formato="FLAC")
    if qualidade_pedida >= 1 and mp3_320:
        return QualidadeReal(formato="MP3", bitrate_kbps=320)
    if mp3_128 and (qualidade_pedida <= 0 or flac or flac24 or mp3_320):
        # Catálogo provou teto menor que o pedido: prevê o fallback
        # real (MP3 128), não o tier que a faixa não tem.
        return QualidadeReal(formato="MP3", bitrate_kbps=128)
    # Sem prova do catálogo: formato do tier, sem número inventado.
    if qualidade_pedida >= 2:
        return QualidadeReal(formato="FLAC")
    return QualidadeReal(formato="MP3", bitrate_kbps=320 if qualidade_pedida == 1 else 128)


def etiqueta_prevista(faixas: Iterable[Any], qualidade_pedida: int) -> str:
    """Etiqueta prevista da pasta (``FLAC``/``FLAC 24``/``MP3 320``).

    Agregado do ultra-core sobre a prevista de cada faixa: misto
    lista as distintas (``FLAC 24 · FLAC``), nunca a maior pelas
    outras nem o teto 24/192. A etiqueta final da pasta continua
    sendo a sondada do arquivo (``FLAC 16/44.1`` etc.).
    """
    lista = list(faixas)
    if not lista:
        return ""
    return etiqueta_pasta(qualidade_prevista_faixa(faixa, qualidade_pedida) for faixa in lista)
