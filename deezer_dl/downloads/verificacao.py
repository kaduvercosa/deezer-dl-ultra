"""Verificação pós-download (``--verify-download``).

Mesmo contrato dos irmãos: decodifica o arquivo inteiro com FFmpeg
(``-xerror``: o primeiro erro de decode já derruba) para detectar
corrupção real no áudio. Sem FFmpeg (ou build sem o decoder), a
verificação é pulada com aviso uma vez só e o arquivo fica — feature
ausente nunca vira "áudio corrompido". Timeout também mantém o
arquivo. Só erro de decode de verdade reprova.

Sem FFmpeg, a sonda de qualidade do núcleo (mutagen) continua como
rede de segurança mínima: arquivo que nem é reconhecido como áudio
reprova, como já fazia ``verify_after_download``.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from ultra_core.ffmpeg import argv_ffmpeg, descobrir_ffmpeg, executar_ffmpeg
from ultra_core.qualidade import sondar_qualidade

from deezer_dl.ui.apresentacao import emitir_aviso

# Prazo da decodificação de uma faixa (irmãos: mesmo teto).
TIMEOUT_VERIFICACAO = 300.0

_avisou_sem_ffmpeg = False


def _avisar_uma_vez(motivo: str) -> None:
    global _avisou_sem_ffmpeg
    if not _avisou_sem_ffmpeg:
        _avisou_sem_ffmpeg = True
        emitir_aviso(
            f"Verificação: --verify-download indisponível ({motivo}); arquivos mantidos sem verificação de decode."
        )


def verificar_audio(
    caminho: str,
    *,
    ffmpeg_location: str = "",
    timeout: float = TIMEOUT_VERIFICACAO,
) -> tuple[bool, str]:
    """``(ok, motivo)`` da verificação de um arquivo já baixado.

    ``ok=False`` só com prova de corrupção (decode falhou ou o
    arquivo não é áudio reconhecível); indisponibilidade do FFmpeg
    devolve ``ok=True`` com o motivo para o aviso único.
    """
    descoberta = descobrir_ffmpeg(ffmpeg_location or None)
    if not descoberta.ffmpeg:
        _avisar_uma_vez(descoberta.motivo or "FFmpeg não encontrado")
        sonda = sondar_qualidade(caminho)
        if sonda is None or not sonda.conhecida:
            return False, "arquivo não reconhecido como áudio"
        return True, "sem FFmpeg; só a sonda de formato conferiu"
    comando = argv_ffmpeg(
        descoberta.ffmpeg,
        ["-v", "error", "-xerror", "-nostdin", "-i", caminho, "-f", "null", "-"],
    )
    try:
        resultado = executar_ffmpeg(comando, timeout=timeout)
    except subprocess.TimeoutExpired:
        emitir_aviso(
            f"Verificação: passou do prazo ({timeout:g}s); arquivo mantido: {os.path.basename(caminho)}"
        )
        return True, "timeout da verificação; arquivo mantido"
    except OSError as exc:
        _avisar_uma_vez(f"não foi possível executar o FFmpeg ({type(exc).__name__})")
        return True, "FFmpeg não executável; arquivo mantido"
    if resultado.returncode == 0:
        return True, ""
    detalhe = ""
    for linha in reversed((resultado.stderr or "").splitlines()):
        if linha.strip():
            detalhe = linha.strip()[:160]
            break
    return False, f"áudio corrompido na verificação de decode{': ' + detalhe if detalhe else ''}"


def sondar_ffprobe(
    caminho: str,
    *,
    ffmpeg_location: str = "",
    timeout: float = 30.0,
) -> tuple[dict[str, Any] | None, str]:
    """Sonda ffprobe (codec/duração/taxa/bits), sem decodificar.

    ``(dados, "")`` com ``codec``/``duracao``/``taxa_hz``/``bits``/
    ``bitrate`` do primeiro stream de áudio; ``(None, motivo)`` quando
    o ffprobe não existe, falha ou não acha stream -- indisponível
    nunca vira prova de corrupção sozinho (quem chama degrada
    honesto e diz o método que realmente conferiu).
    """
    descoberta = descobrir_ffmpeg(ffmpeg_location or None)
    ffprobe = getattr(descoberta, "ffprobe", None)
    if not ffprobe:
        return None, descoberta.motivo or "ffprobe não encontrado"
    comando = argv_ffmpeg(
        ffprobe,
        [
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,bits_per_raw_sample,bits_per_sample,bit_rate,duration",
            "-show_entries",
            "format=duration,size,bit_rate",
            "-of",
            "json",
            caminho,
        ],
    )
    try:
        resultado = executar_ffmpeg(comando, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "ffprobe passou do prazo"
    except OSError as exc:
        return None, f"ffprobe não executável ({type(exc).__name__})"
    if resultado.returncode != 0:
        detalhe = ""
        for linha in reversed((resultado.stderr or "").splitlines()):
            if linha.strip():
                detalhe = linha.strip()[:160]
                break
        return None, f"ffprobe não leu o arquivo{': ' + detalhe if detalhe else ''}"
    try:
        bruto = json.loads(resultado.stdout or "{}")
    except ValueError:
        return None, "ffprobe devolveu saída ilegível"
    streams = bruto.get("streams") if isinstance(bruto, dict) else None
    if not streams or not isinstance(streams[0], dict):
        return None, "ffprobe não achou stream de áudio"
    stream = streams[0]
    formato = bruto.get("format") if isinstance(bruto.get("format"), dict) else {}

    def _numero(valor: Any) -> float | None:
        try:
            numero = float(valor)
        except (TypeError, ValueError):
            return None
        return numero if numero > 0 else None

    bits = _numero(stream.get("bits_per_raw_sample")) or _numero(stream.get("bits_per_sample"))
    return (
        {
            "codec": str(stream.get("codec_name") or "").upper(),
            "duracao": _numero(stream.get("duration")) or _numero(formato.get("duration")),
            "taxa_hz": _numero(stream.get("sample_rate")),
            "bits": int(bits) if bits else None,
            "bitrate": _numero(stream.get("bit_rate")) or _numero(formato.get("bit_rate")),
            "tamanho": _numero(formato.get("size")),
        },
        "",
    )


def decodificar_audio(
    caminho: str,
    *,
    ffmpeg_location: str = "",
    timeout: float = TIMEOUT_VERIFICACAO,
) -> tuple[bool | None, str]:
    """Decode inteiro com ``-xerror``, tri-state e sem imprimir.

    ``True`` decodificou, ``False`` erro de decode provado, ``None``
    não deu para conferir (sem FFmpeg/timeout/não executável) com o
    motivo -- a auditoria do existente usa isto sem o aviso único do
    ``--verify-download`` e sem transformar ausência em corrupção.
    """
    descoberta = descobrir_ffmpeg(ffmpeg_location or None)
    if not descoberta.ffmpeg:
        return None, descoberta.motivo or "FFmpeg não encontrado"
    comando = argv_ffmpeg(
        descoberta.ffmpeg,
        ["-v", "error", "-xerror", "-nostdin", "-i", caminho, "-f", "null", "-"],
    )
    try:
        resultado = executar_ffmpeg(comando, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"decode passou do prazo ({timeout:g}s)"
    except OSError as exc:
        return None, f"FFmpeg não executável ({type(exc).__name__})"
    if resultado.returncode == 0:
        return True, ""
    detalhe = ""
    for linha in reversed((resultado.stderr or "").splitlines()):
        if linha.strip():
            detalhe = linha.strip()[:160]
            break
    return False, f"erro de decode{': ' + detalhe if detalhe else ''}"
