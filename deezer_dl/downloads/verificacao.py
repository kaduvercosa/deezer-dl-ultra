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

import os
import subprocess

from ultra_core.ffmpeg import argv_ffmpeg, descobrir_ffmpeg, executar_ffmpeg
from ultra_core.qualidade import sondar_qualidade

# Prazo da decodificação de uma faixa (irmãos: mesmo teto).
TIMEOUT_VERIFICACAO = 300.0

_avisou_sem_ffmpeg = False


def _avisar_uma_vez(motivo: str) -> None:
    global _avisou_sem_ffmpeg
    if not _avisou_sem_ffmpeg:
        _avisou_sem_ffmpeg = True
        print(f"--verify-download indisponível: {motivo}; arquivos mantidos sem verificação de decode.")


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
        print(f"verificação passou do prazo ({timeout:g}s); arquivo mantido: {os.path.basename(caminho)}")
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
