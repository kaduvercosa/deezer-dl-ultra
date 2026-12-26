"""Relatório detalhado do ``inspect`` no nível do qobuz-dl-ultra.

Técnico, tags agrupadas por assunto, outras tags, COMMENT, links
inteiros, capas com tipo/dimensões, letras com sincronia/linhas/
prévia, diagnóstico com dicas, auditoria da qualidade prometida
(pasta/COMMENT) contra o áudio real, integridade/volume do
``--completo`` e autenticidade espectral com corte/Nyquist/veredito
e gráfico HTML. Sem numpy: FFT pura, p/ rodar no a-Shell/iOS.
"""

from __future__ import annotations

import html
import math
import os
import re
import struct
import subprocess
from typing import Any
from urllib.parse import urlsplit

from deezer_dl.biblioteca.local import (
    _primeira,
    _tags,
    auditar_arquivo,
    inspecionar,
    letra_embutida,
    sidecars_letra,
)

_GRUPOS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Identificação",
        (
            "title",
            "artist",
            "albumartist",
            "album",
            "date",
            "year",
            "genre",
            "composer",
            "lyricist",
            "producer",
            "label",
            "organization",
            "copyright",
            "releasetype",
            "explicit",
            "bpm",
        ),
    ),
    (
        "Faixa e disco",
        ("tracknumber", "tracktotal", "discnumber", "disctotal", "isrc", "upc", "barcode"),
    ),
    (
        "IDs do Deezer e externos",
        (
            "deezer_id",
            "deezer_album_id",
            "deezer_artist_id",
            "musicbrainz_trackid",
            "musicbrainz_albumid",
            "musicbrainz_artistid",
        ),
    ),
    (
        "ReplayGain",
        (
            "replaygain_track_gain",
            "replaygain_track_peak",
            "replaygain_album_gain",
            "replaygain_album_peak",
        ),
    ),
)
_ROTULOS = {
    "title": "Título",
    "artist": "Artista",
    "albumartist": "Artista do álbum",
    "album": "Álbum",
    "date": "Data",
    "year": "Ano",
    "genre": "Gênero",
    "composer": "Compositor",
    "lyricist": "Letrista",
    "producer": "Produtor",
    "label": "Gravadora",
    "organization": "Gravadora",
    "copyright": "Copyright",
    "releasetype": "Tipo de lançamento",
    "explicit": "Explícita",
    "bpm": "BPM",
    "tracknumber": "Faixa",
    "tracktotal": "Total de faixas",
    "discnumber": "Disco",
    "disctotal": "Total de discos",
    "isrc": "ISRC",
    "upc": "UPC",
    "barcode": "Código de barras",
    "deezer_id": "DEEZER_ID",
    "deezer_album_id": "ID do álbum (Deezer)",
    "deezer_artist_id": "ID do artista (Deezer)",
    "musicbrainz_trackid": "MusicBrainz faixa",
    "musicbrainz_albumid": "MusicBrainz álbum",
    "musicbrainz_artistid": "MusicBrainz artista",
}
_DICAS = {
    "sem título": "dzdl tags PASTA completa pelo catálogo (com DEEZER_ID) ou confira a origem.",
    "sem artista": "dzdl tags PASTA completa pelo catálogo (com DEEZER_ID).",
    "sem álbum": "dzdl tags PASTA completa pelo catálogo (com DEEZER_ID).",
    "sem DEEZER_ID": "sem ID o retag de catálogo não casa; baixe de novo ou organize pelo nome.",
    "sem ISRC": "dzdl tags PASTA completa pelo catálogo quando houver DEEZER_ID.",
    "sem gênero": "dzdl tags PASTA completa gênero/data pelo catálogo.",
    "sem data": "dzdl tags PASTA completa gênero/data pelo catálogo.",
    "sem capa embutida": "dzdl tags PASTA --covers-only embute a capa (Apple primeiro).",
    "sem letra": "dzdl lyrics PASTA busca letra sincronizada nos provedores.",
}
_TIPOS_CAPA = {
    0: "outra",
    1: "ícone",
    2: "ícone",
    3: "frente",
    4: "verso",
    5: "encarte",
    6: "mídia/disco",
    7: "artista",
    8: "artista",
    9: "maestro",
    10: "banda",
    11: "compositor",
    12: "letrista",
    13: "local",
    14: "gravação",
    15: "apresentação",
    16: "captura",
    17: "peixe",
    18: "ilustração",
    19: "logo do artista",
    20: "logo da gravadora",
}


def _fmt_duracao(segundos: object) -> str:
    try:
        total = int(round(float(str(segundos))))
    except (TypeError, ValueError):
        return "-"
    return f"{total // 60}:{total % 60:02d}"


def _fmt_tamanho(bytes_: object) -> str:
    try:
        valor = float(str(bytes_))
    except (TypeError, ValueError):
        return "-"
    if valor >= 1e6:
        return f"{valor / 1e6:.2f} MB".replace(".", ",")
    return f"{valor / 1e3:.0f} KB"


def qualidade_real(dados: dict[str, object]) -> str:
    formato = str(dados.get("formato") or "").upper()
    bits, taxa = dados.get("bit_depth"), dados.get("sample_rate")
    if bits and taxa:
        khz = f"{float(str(taxa)) / 1000:g}".replace(".", ",")
        return f"{formato} {bits}bit/{khz}kHz"
    bitrate = dados.get("bitrate")
    if bitrate:
        return f"{formato} {round(float(str(bitrate)) / 1000)}kbps"
    return formato or "-"


def _dimensoes(dados_img: bytes) -> tuple[int, int] | None:
    if dados_img[:8] == b"\x89PNG\r\n\x1a\n" and len(dados_img) >= 24:
        return struct.unpack(">II", dados_img[16:24])
    if dados_img[:2] == b"\xff\xd8":
        pos = 2
        while pos + 9 < len(dados_img):
            if dados_img[pos] != 0xFF:
                pos += 1
                continue
            marcador = dados_img[pos + 1]
            if marcador in (0xC0, 0xC1, 0xC2):
                altura, largura = struct.unpack(">HH", dados_img[pos + 5 : pos + 9])
                return largura, altura
            if marcador in (0xD8, 0xD9) or 0xD0 <= marcador <= 0xD7:
                pos += 2
                continue
            tamanho = struct.unpack(">H", dados_img[pos + 2 : pos + 4])[0]
            pos += 2 + max(tamanho, 2)
    return None


def _capas(caminho: str) -> list[dict[str, object]]:
    capas: list[dict[str, object]] = []
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            for pic in FLAC(caminho).pictures:
                capas.append(
                    {
                        "tipo": _TIPOS_CAPA.get(int(getattr(pic, "type", 3) or 3), "outra"),
                        "mime": str(getattr(pic, "mime", "") or ""),
                        "largura": getattr(pic, "width", None) or None,
                        "altura": getattr(pic, "height", None) or None,
                        "bytes": len(pic.data or b""),
                        "descricao": str(getattr(pic, "desc", "") or ""),
                    }
                )
        elif minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio = MP3(caminho)
            quadros_apic: list[Any] = audio.tags.getall("APIC") if audio.tags else []
            for quadro in quadros_apic:
                dim = _dimensoes(quadro.data or b"")
                capas.append(
                    {
                        "tipo": _TIPOS_CAPA.get(int(getattr(quadro, "type", 3) or 3), "outra"),
                        "mime": str(getattr(quadro, "mime", "") or ""),
                        "largura": dim[0] if dim else None,
                        "altura": dim[1] if dim else None,
                        "bytes": len(quadro.data or b""),
                        "descricao": str(getattr(quadro, "desc", "") or ""),
                    }
                )
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio_mp4 = MP4(caminho)
            tags_mp4: dict[str, Any] = dict(audio_mp4.tags or {})
            capas_mp4: list[Any] = list(tags_mp4.get("covr", []))
            for capa in capas_mp4:
                bruto = bytes(capa)
                dim = _dimensoes(bruto)
                capas.append(
                    {
                        "tipo": "frente",
                        "mime": "image/png" if bruto[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg",
                        "largura": dim[0] if dim else None,
                        "altura": dim[1] if dim else None,
                        "bytes": len(bruto),
                        "descricao": "",
                    }
                )
        elif minusculo.endswith((".ogg", ".opus")):
            import base64

            from mutagen.flac import Picture
            from mutagen.oggopus import OggOpus
            from mutagen.oggvorbis import OggVorbis

            audio_ogg = OggOpus(caminho) if minusculo.endswith(".opus") else OggVorbis(caminho)
            for valor in audio_ogg.get("METADATA_BLOCK_PICTURE", []):
                try:
                    pic = Picture(base64.b64decode(valor))
                except Exception:
                    continue
                capas.append(
                    {
                        "tipo": _TIPOS_CAPA.get(int(getattr(pic, "type", 3) or 3), "outra"),
                        "mime": str(getattr(pic, "mime", "") or ""),
                        "largura": getattr(pic, "width", None) or None,
                        "altura": getattr(pic, "height", None) or None,
                        "bytes": len(pic.data or b""),
                        "descricao": str(getattr(pic, "desc", "") or ""),
                    }
                )
    except Exception:
        return capas
    for capa in capas:
        avisos = []
        largura, altura = capa.get("largura"), capa.get("altura")
        if largura and altura:
            if int(str(largura)) != int(str(altura)):
                avisos.append("não quadrada")
            if min(int(str(largura)), int(str(altura))) < 500:
                avisos.append("pequena (<500px)")
        capa["avisos"] = avisos
    return capas


def _resumo_letra(texto: str, *, ttml: bool = False) -> dict[str, object]:
    if ttml or "<tt" in texto[:500].lower():
        linhas = re.findall(r"<p\b[^>]*>(.*?)</p>", texto, flags=re.I | re.S)
        limpas = [re.sub(r"<[^>]+>", "", linha).strip() for linha in linhas]
        limpas = [linha for linha in limpas if linha]
        return {
            "sincronizada": bool(re.search(r"\bbegin\s*=", texto)),
            "formato": "TTML",
            "linhas": len(limpas),
            "previa": limpas[:3],
        }
    linhas = [linha.strip() for linha in texto.splitlines() if linha.strip()]
    sincronizada = any(re.match(r"\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]", linha) for linha in linhas)
    previa = [re.sub(r"^\[[^\]]+\]\s*", "", linha) for linha in linhas[:3]]
    return {
        "sincronizada": sincronizada,
        "formato": "LRC" if sincronizada else "texto",
        "linhas": len(linhas),
        "previa": previa,
    }


def _letras(caminho: str, tags: dict[str, list[str]]) -> dict[str, object]:
    embutida = letra_embutida(caminho)
    ttml = _primeira(tags, "lyrics_ttml")
    externas = []
    for sidecar in sidecars_letra(caminho):
        try:
            with open(sidecar, encoding="utf-8", errors="replace") as fh:
                texto = fh.read()
        except OSError:
            continue
        externas.append(
            {
                "arquivo": os.path.basename(sidecar),
                **_resumo_letra(texto, ttml=sidecar.lower().endswith(".ttml")),
            }
        )
    onde = []
    if embutida or ttml:
        onde.append("embutida")
    if externas:
        onde.append("arquivo")
    return {
        "onde": " + ".join(onde) if onde else "ausente",
        "embutida": _resumo_letra(embutida) if embutida else None,
        "embutida_ttml": _resumo_letra(ttml, ttml=True) if ttml else None,
        "externas": externas,
    }


def _promessa_qualidade(texto: str) -> dict[str, object] | None:
    """Qualidade prometida em pasta/COMMENT: [FLAC 24/96], FLAC 16bit/44,1kHz, MP3 320kbps."""
    achado = re.search(
        r"\b(FLAC|MP3|M4A|OPUS|OGG)\b[^\]\n]{0,24}?(?:(\d{1,2})\s*(?:bit\s*/?|[-/])\s*(\d{2,3}(?:[.,]\d)?)\s*(?:kHz)?|(\d{2,3})\s*kbps)",
        texto,
        flags=re.I,
    ) or re.search(r"\b(FLAC|MP3|M4A|OPUS|OGG)\b", texto, flags=re.I)
    if not achado:
        return None
    formato = achado.group(1).upper()
    grupos = achado.groups()
    bits = int(grupos[1]) if len(grupos) > 1 and grupos[1] else None
    taxa = float(grupos[2].replace(",", ".")) * 1000 if len(grupos) > 2 and grupos[2] else None
    kbps = int(grupos[3]) if len(grupos) > 3 and grupos[3] else None
    if bits is None and kbps is None and formato in ("FLAC", "MP3"):
        # Só o formato já é promessa (ex.: pasta [FLAC] com MP3 dentro).
        return {"formato": formato, "bits": None, "taxa_hz": None, "kbps": None, "texto": achado.group(0)}
    return {"formato": formato, "bits": bits, "taxa_hz": taxa, "kbps": kbps, "texto": achado.group(0)}


def _confere_promessa(promessa: dict[str, object], dados: dict[str, object]) -> bool:
    formato_real = str(dados.get("formato") or "").upper()
    if promessa["formato"] != formato_real:
        # M4A pode guardar AAC/ALAC; só formato diferente claro reprova.
        if not (promessa["formato"] == "M4A" and formato_real == "M4A"):
            return False
    if promessa.get("bits") and dados.get("bit_depth"):
        if int(str(promessa["bits"])) != int(str(dados["bit_depth"])):
            return False
    if promessa.get("taxa_hz") and dados.get("sample_rate"):
        if abs(float(str(promessa["taxa_hz"])) - float(str(dados["sample_rate"]))) > 600:
            return False
    if promessa.get("kbps") and dados.get("bitrate"):
        real_kbps = float(str(dados["bitrate"])) / 1000
        if abs(float(str(promessa["kbps"])) - real_kbps) > max(24.0, real_kbps * 0.12):
            return False
    return True


def auditoria_qualidade(caminho: str, dados: dict[str, object]) -> dict[str, object]:
    """Pasta e COMMENT prometem o que o áudio realmente é? (só leitura)"""
    tags = _tags(caminho)
    pasta = os.path.basename(os.path.dirname(os.path.abspath(caminho)))
    promessa_pasta = _promessa_qualidade(pasta)
    comentario = (_primeira(tags, "comment") or "").splitlines()
    linha_qualidade = next(
        (
            linha
            for linha in comentario
            if "qualidade" in linha.casefold() or "FLAC" in linha or "MP3" in linha
        ),
        "",
    )
    promessa_comentario = _promessa_qualidade(linha_qualidade) if linha_qualidade else None
    return {
        "real": qualidade_real(dados),
        "pasta": pasta,
        "pasta_diz": promessa_pasta["texto"] if promessa_pasta else None,
        "pasta_ok": _confere_promessa(promessa_pasta, dados) if promessa_pasta else None,
        "comentario_diz": promessa_comentario["texto"] if promessa_comentario else None,
        "comentario_ok": _confere_promessa(promessa_comentario, dados) if promessa_comentario else None,
    }


def detalhe_arquivo(caminho: str, dados: dict[str, object] | None = None) -> dict[str, object]:
    """Relatório detalhado serializável de um arquivo (inspect)."""
    dados = dados or inspecionar(caminho)
    tags = _tags(caminho)
    usadas: set[str] = set()
    grupos: dict[str, list[tuple[str, str]]] = {}
    for nome_grupo, chaves in _GRUPOS:
        pares = []
        for chave in chaves:
            valores = [v.strip() for v in tags.get(chave, []) if v.strip()]
            if valores:
                usadas.add(chave)
                pares.append((_ROTULOS.get(chave, chave.upper()), "; ".join(valores)))
        if pares:
            grupos[nome_grupo] = pares
    links = [
        (chave.replace("_", " ").upper(), valores[0])
        for chave, valores in sorted(tags.items())
        if chave.endswith("_url") and valores and valores[0].strip()
    ]
    usadas.update(chave for chave in tags if chave.endswith("_url"))
    outras = [
        (chave.upper(), "; ".join(v.strip() for v in valores if v.strip()))
        for chave, valores in sorted(tags.items())
        if chave not in usadas
        and chave not in ("comment", "lyrics", "unsyncedlyrics", "lyrics_ttml")
        and any(v.strip() for v in valores)
    ]
    canais = dados.get("canais")
    rotulo_canais = {1: "1 (mono)", 2: "2 (estéreo)"}.get(
        int(str(canais)) if canais else 0, str(canais or "-")
    )
    bitrate = dados.get("bitrate")
    tamanho, duracao = dados.get("tamanho_bytes"), dados.get("duracao")
    bitrate_real = None
    if tamanho and duracao:
        bitrate_real = round(float(str(tamanho)) * 8 / float(str(duracao)) / 1000)
    problemas = auditar_arquivo(caminho, dados)
    return {
        "tecnico": [
            ("Arquivo", os.path.basename(caminho)),
            ("Tamanho", _fmt_tamanho(tamanho)),
            ("Formato", str(dados.get("formato") or "-").upper()),
            ("Codec", str(dados.get("codec") or "-")),
            (
                "Compressão",
                "lossless" if str(dados.get("formato")).lower() in ("flac", "alac", "wav") else "lossy",
            ),
            (
                "Taxa de amostragem",
                f"{float(str(dados['sample_rate'])) / 1000:g} kHz".replace(".", ",")
                if dados.get("sample_rate")
                else "-",
            ),
            ("Bits", str(dados.get("bit_depth") or "-")),
            ("Canais", rotulo_canais),
            ("Duração", _fmt_duracao(duracao)),
            ("Bitrate informado", f"{round(float(str(bitrate)) / 1000)} kbps" if bitrate else "-"),
            ("Bitrate real do arquivo", f"{bitrate_real} kbps" if bitrate_real else "-"),
            ("Qualidade real", qualidade_real(dados)),
        ],
        "grupos_tags": grupos,
        "outras_tags": outras,
        "comment": tags.get("comment", []),
        "links": links,
        "capas": _capas(caminho),
        "letras": _letras(caminho, tags),
        "diagnostico": [{"problema": problema, "dica": _DICAS.get(problema, "")} for problema in problemas],
        "auditoria_qualidade": auditoria_qualidade(caminho, dados),
    }


def integridade_volume(caminho: str, *, ffmpeg_location: str = "") -> dict[str, object]:
    """``--completo``: decode inteiro + volume/pico (ebur128) via FFmpeg."""
    try:
        from ultra_core.ffmpeg import argv_ffmpeg, descobrir_ffmpeg, executar_ffmpeg

        descoberta = descobrir_ffmpeg(ffmpeg_location or None)
        ffmpeg = descoberta.ffmpeg
        motivo = descoberta.motivo
    except Exception:
        ffmpeg, motivo = "", "FFmpeg não encontrado"
    if not ffmpeg:
        return {"disponivel": False, "ok": None, "motivo": motivo or "FFmpeg não encontrado"}
    comando = argv_ffmpeg(
        ffmpeg,
        [
            "-v",
            "info",
            "-xerror",
            "-nostdin",
            "-i",
            caminho,
            "-filter_complex",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
    )
    try:
        resultado = executar_ffmpeg(comando, timeout=300)
    except subprocess.TimeoutExpired:
        return {"disponivel": False, "ok": None, "motivo": "decode passou do prazo (300s)"}
    except OSError as exc:
        return {"disponivel": False, "ok": None, "motivo": f"FFmpeg não executável ({exc})"}
    saida = (resultado.stderr or "") + (resultado.stdout or "")
    if resultado.returncode != 0:
        detalhe = next((linha.strip() for linha in reversed(saida.splitlines()) if linha.strip()), "")
        return {
            "disponivel": True,
            "ok": False,
            "motivo": f"erro de decode{': ' + detalhe[:140] if detalhe else ''}",
        }

    def _numero(padrao: str) -> float | None:
        achado = re.search(padrao, saida)
        return float(achado.group(1)) if achado else None

    lufs = _numero(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
    lra = _numero(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU")
    pico = _numero(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")
    return {
        "disponivel": True,
        "ok": True,
        "motivo": "decode inteiro sem erro",
        "lufs_integrado": lufs,
        "lra_lu": lra,
        "true_peak_dbfs": pico,
        "clipping": bool(pico is not None and pico > -0.3),
    }


def _fft(valores: list[complex]) -> list[complex]:
    """FFT iterativa pura (sem numpy, p/ a-Shell)."""
    n = len(valores)
    j = 0
    resultado = list(valores)
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            resultado[i], resultado[j] = resultado[j], resultado[i]
    tamanho = 2
    while tamanho <= n:
        angulo = -2 * math.pi / tamanho
        wlen = complex(math.cos(angulo), math.sin(angulo))
        for inicio in range(0, n, tamanho):
            w = 1 + 0j
            metade = tamanho // 2
            for k in range(metade):
                u = resultado[inicio + k]
                v = resultado[inicio + k + metade] * w
                resultado[inicio + k] = u + v
                resultado[inicio + k + metade] = u - v
                w *= wlen
        tamanho *= 2
    return resultado


def espectro_detalhado(
    caminho: str, dados: dict[str, object] | None = None, *, ffmpeg_location: str = ""
) -> dict[str, object]:
    """Autenticidade espectral na taxa nativa (sem reamostrar p/ 44,1).

    Quatro janelas espalhadas, FFT com Hann, média espectral; corte
    onde a energia cai e fica no piso. Veredito é heurística honesta:
    conteúdo acústico pode não ter agudos sem ser falso.
    """
    dados = dados or inspecionar(caminho)
    taxa = int(float(str(dados.get("sample_rate") or 44100)))
    duracao = float(str(dados.get("duracao") or 0))
    try:
        from ultra_core.ffmpeg import descobrir_ffmpeg

        ffmpeg = descobrir_ffmpeg(ffmpeg_location or None).ffmpeg
    except Exception:
        ffmpeg = ""
    if not ffmpeg:
        return {"disponivel": False, "motivo": "FFmpeg não encontrado (espectro opcional)"}
    tamanho = 16384
    inicios = [0.0]
    if duracao > 20:
        inicios = [duracao * fracao for fracao in (0.08, 0.35, 0.62, 0.88)]
    magnitudes = [0.0] * (tamanho // 2)
    janelas = 0
    segundos = 0.0
    for inicio in inicios:
        comando = [
            ffmpeg,
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{inicio:.3f}",
            "-t",
            f"{tamanho / taxa:.3f}",
            "-i",
            caminho,
            "-ac",
            "1",
            "-ar",
            str(taxa),
            "-f",
            "s16le",
            "-",
        ]
        try:
            processo = subprocess.run(
                comando, capture_output=True, timeout=60, stdin=subprocess.DEVNULL, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"disponivel": False, "motivo": f"FFmpeg não decodificou: {exc}"}
        bruto = processo.stdout or b""
        if processo.returncode != 0 or len(bruto) < 8192:
            continue
        amostras = struct.unpack(f"<{len(bruto) // 2}h", bruto[: len(bruto) // 2 * 2])
        segundos += len(amostras) / taxa
        trecho = list(amostras[:tamanho])
        trecho.extend([0] * (tamanho - len(trecho)))
        janela = [
            complex(amostra * (0.5 - 0.5 * math.cos(2 * math.pi * i / (tamanho - 1))), 0)
            for i, amostra in enumerate(trecho)
        ]
        espectro = _fft(janela)
        for i in range(tamanho // 2):
            magnitudes[i] += abs(espectro[i])
        janelas += 1
    if not janelas:
        return {"disponivel": False, "motivo": "áudio curto demais ou decode vazio"}
    magnitudes = [valor / janelas for valor in magnitudes]
    pico_i = max(range(1, len(magnitudes)), key=lambda i: magnitudes[i])
    pico_hz = pico_i * taxa / tamanho
    # Suaviza em blocos p/ o corte não depender de um bin isolado.
    bloco = max(4, len(magnitudes) // 256)
    curva = []
    for inicio in range(0, len(magnitudes), bloco):
        fatia = magnitudes[inicio : inicio + bloco]
        curva.append((inicio * taxa / tamanho, sum(fatia) / len(fatia)))
    referencia = max(valor for _hz, valor in curva[1:]) or 1.0
    limiar = referencia * 0.004  # ≈ -48 dB do pico médio
    corte_hz = curva[-1][0]
    for indice in range(len(curva) - 1, 0, -1):
        if curva[indice][1] > limiar:
            corte_hz = curva[indice][0]
            break
    nyquist = taxa / 2
    bandas_limites = {
        "graves": (20, 250),
        "medios": (250, 4000),
        "agudos": (4000, 12000),
        "brilho": (12000, nyquist),
    }
    energias = {}
    for nome, (baixo, alto) in bandas_limites.items():
        energias[nome] = sum(valor * valor for hz, valor in curva if baixo <= hz < alto)
    total = sum(energias.values()) or 1.0
    formato = str(dados.get("formato") or "").lower()
    lossless = formato in ("flac", "alac", "wav")
    proporcao = round(100 * corte_hz / nyquist, 1) if nyquist else 0.0
    if not lossless:
        veredito = "inconclusivo"
        mensagem = "formato lossy: corte alto é esperado do codec, não prova falsificação."
    elif corte_hz >= 20000:
        veredito = "genuino"
        mensagem = "energia até perto de 20 kHz ou além: compatível com lossless de verdade."
    elif corte_hz < 17000 and nyquist >= 22050:
        veredito = "suspeito"
        mensagem = (
            "corte bem abaixo de 20 kHz num lossless: pode ser transcode de lossy "
            "(ou gravação sem agudos); confira a origem."
        )
    else:
        veredito = "inconclusivo"
        mensagem = "corte intermediário: pode ser o conteúdo (acústico/voz) sem agudos."
    return {
        "disponivel": True,
        "taxa_hz": taxa,
        "nyquist_hz": int(nyquist),
        "corte_hz": int(corte_hz),
        "banda_utilizada_pct": proporcao,
        "pico_hz": int(pico_hz),
        "janelas": janelas,
        "segundos": round(segundos, 1),
        "bandas_pct": {nome: round(100 * valor / total, 1) for nome, valor in energias.items()},
        "veredito": veredito,
        "mensagem": mensagem,
        "curva": [
            [round(hz), round(20 * math.log10(max(valor, 1e-9) / referencia), 1)] for hz, valor in curva[::2]
        ],
    }


def grafico_espectro_html(caminho: str, espectro: dict[str, object]) -> str:
    """HTML autocontido com a curva, ao lado do áudio; devolve o caminho."""
    curva = espectro.get("curva") or []
    if not espectro.get("disponivel") or not curva:
        return ""
    nyquist = float(str(espectro.get("nyquist_hz") or 22050))
    largura, altura = 900, 320
    pontos = []
    for hz, db in curva if isinstance(curva, list) else []:
        x = 50 + (float(hz) / nyquist) * (largura - 70)
        y = 20 + (max(-90.0, min(0.0, float(db))) / -90.0) * (altura - 60)
        pontos.append(f"{x:.1f},{y:.1f}")
    corte = float(str(espectro.get("corte_hz") or 0))
    x_corte = 50 + (corte / nyquist) * (largura - 70)
    x_20k = 50 + (20000 / nyquist) * (largura - 70) if nyquist >= 20000 else None
    nome = html.escape(os.path.basename(caminho))
    veredito = html.escape(str(espectro.get("veredito") or ""))
    mensagem = html.escape(str(espectro.get("mensagem") or ""))
    linha_20k = (
        f'<line x1="{x_20k:.1f}" y1="20" x2="{x_20k:.1f}" y2="{altura - 40}" '
        'stroke="#888" stroke-dasharray="4"/><text x="%0.1f" y="16" fill="#888">20 kHz</text>' % x_20k
        if x_20k
        else ""
    )
    documento = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<title>Espectro — {nome}</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;background:#fff;color:#111}}
@media(prefers-color-scheme:dark){{body{{background:#111;color:#eee}}}}</style></head>
<body><h1>Espectro — {nome}</h1>
<p>Veredito: <strong>{veredito}</strong> · corte ≈ {int(corte)} Hz de
{int(nyquist)} Hz (Nyquist), banda utilizada {espectro.get("banda_utilizada_pct")}%.</p>
<p>{mensagem} Heurística: gravação sem agudos pode parecer cortada sem ser falsa.</p>
<svg viewBox="0 0 {largura} {altura}" width="100%" role="img" aria-label="Curva espectral">
<rect x="{x_corte:.1f}" y="20" width="{max(0.0, largura - 20 - x_corte):.1f}"
height="{altura - 60}" fill="#c0392b" opacity="0.12"/>
{linha_20k}
<line x1="{x_corte:.1f}" y1="20" x2="{x_corte:.1f}" y2="{altura - 40}" stroke="#c0392b"/>
<polyline fill="none" stroke="#7d3c98" stroke-width="2" points="{" ".join(pontos)}"/>
</svg><p>Área avermelhada: acima do corte detectado. Eixo vertical: dB relativos ao pico.</p>
</body></html>
"""
    destino = os.path.splitext(caminho)[0] + "-espectro.html"
    with open(destino, "w", encoding="utf-8") as fh:
        fh.write(documento)
    return destino


def link_destino(caminho: str, destino: str) -> str:
    """URL gravada p/ ``--abrir deezer|album|artista|apple|apple-album``."""
    tags = _tags(caminho)
    chaves = {
        "deezer": ("deezer_track_url",),
        "album": ("deezer_album_url",),
        "artista": ("deezer_artist_url",),
        "apple": ("apple_music_track_url",),
        "apple-album": ("apple_music_album_url",),
    }.get(destino, ())
    url = _primeira(tags, *chaves)
    if url and _url_destino_segura(url, destino):
        return url
    # Arquivo antigo: link pode morar só no COMMENT.
    for linha in (_primeira(tags, "comment") or "").splitlines():
        achado = re.search(r"https?://\S+", linha)
        if not achado:
            continue
        candidato = achado.group(0).rstrip(").,")
        if not _url_destino_segura(candidato, destino):
            continue
        if destino in ("deezer", "album", "artista"):
            if destino == "album" and "/album/" in candidato:
                return candidato
            if destino == "artista" and "/artist/" in candidato:
                return candidato
            if destino == "deezer" and "/track/" in candidato:
                return candidato
        if destino.startswith("apple"):
            return candidato
    return ""


def _url_destino_segura(url: str, destino: str) -> bool:
    """Só https do serviço pedido: tag de terceiro não abre programa."""
    try:
        partes = urlsplit(url.strip())
    except ValueError:
        return False
    if partes.scheme != "https" or partes.username or partes.password:
        return False
    host = (partes.hostname or "").lower()
    if destino in ("deezer", "album", "artista"):
        return host == "deezer.com" or host.endswith(".deezer.com")
    if destino.startswith("apple"):
        return host == "music.apple.com"
    return False
