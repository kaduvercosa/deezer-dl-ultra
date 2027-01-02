"""ReplayGain calculado localmente (FFmpeg/EBU R128 via ultra-core).

Mesmo contrato dos irmãos (``tags --calcular-replaygain``): mede o
áudio com ``ultra_core.replaygain.analisar_replaygain`` (-18 LUFS) e
preenche só ``REPLAYGAIN_TRACK_GAIN``/``PEAK`` ausentes, zerados ou
inválidos. Valor válido já gravado (de outro programa ou de uma
medição anterior) nunca é substituído, e sem FFmpeg o arquivo fica
intacto com o motivo no relatório. ``dry_run`` mede e mostra o que
seria gravado, sem escrever nada.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable
from typing import Protocol

from deezer_dl.biblioteca.local import _primeira, _tags, listar_audio
from deezer_dl.tags import escrita as tags_escrita

CAMPOS = ("REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK")


class AnaliseReplayGain(Protocol):
    """Contrato da medição (ultra-core ou dublê de teste)."""

    @property
    def ganho_db(self) -> float: ...

    @property
    def pico(self) -> float: ...


_NUMERO = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def numero_replaygain(valor: object) -> float | None:
    """Número de um valor ReplayGain (``-4.00 dB``), ou None se inválido."""
    texto = str(valor or "").strip()
    achado = _NUMERO.match(texto)
    if not achado:
        return None
    try:
        numero = float(achado.group(0))
    except ValueError:
        return None
    return numero if math.isfinite(numero) else None


def replaygain_valido(chave: str, valor: object) -> bool:
    """Valor aproveitável: ganho finito; pico linear positivo e finito.

    Zero conta como ausente nos dois (é o resíduo que os irmãos
    preenchem: ``0.00 dB``/``0.00000000`` de gravação incompleta).
    """
    numero = numero_replaygain(valor)
    if numero is None or numero == 0:
        return False
    return numero > 0 if chave.endswith("_PEAK") else True


def pendentes(caminho: str) -> list[str]:
    """Campos de ReplayGain de faixa que faltam/estão inválidos."""
    tags = _tags(caminho)
    return [chave for chave in CAMPOS if not replaygain_valido(chave, _primeira(tags, chave.lower()))]


def _medir_padrao(
    caminho: str, *, ffmpeg_location: str, tolerante: bool
) -> tuple[AnaliseReplayGain | None, str]:
    from ultra_core.replaygain import analisar_replaygain

    motivos: list[str] = []
    analise = analisar_replaygain(
        caminho,
        ffmpeg_location=ffmpeg_location or None,
        recuperar_erros=tolerante,
        on_error=motivos.append,
    )
    return analise, (motivos[0] if motivos else "")


def completar_arquivo_estado(
    caminho: str,
    *,
    dry_run: bool = False,
    tolerante: bool = False,
    ffmpeg_location: str = "",
    medir: Callable[..., tuple[AnaliseReplayGain | None, str]] | None = None,
) -> tuple[list[str], str, str]:
    """Como ``completar_arquivo``, mais o estado p/ o progresso.

    Estado: ``valido`` (já tinha GAIN/PEAK), ``gravado`` (medição
    gravada, ou que seria em dry-run) ou ``pendente`` (medição
    indisponível, ex.: sem FFmpeg -- nada gravado). Só ``valido``/
    ``gravado`` podem virar checkpoint: marcar ``pendente`` como
    feito fazia o ``--incremental`` pular o arquivo para sempre,
    mesmo depois de instalar o FFmpeg (review devin PR #8).
    """
    faltantes = pendentes(caminho)
    if not faltantes:
        return [], "já tinha GAIN/PEAK válidos", "valido"
    analise, motivo = (medir or _medir_padrao)(caminho, ffmpeg_location=ffmpeg_location, tolerante=tolerante)
    if analise is None:
        return [], motivo or "não foi possível medir (FFmpeg indisponível?)", "pendente"
    valores_todos = {
        "REPLAYGAIN_TRACK_GAIN": [f"{analise.ganho_db:.2f} dB"],
        "REPLAYGAIN_TRACK_PEAK": [f"{analise.pico:.8f}"],
    }
    valores = {chave: valores_todos[chave] for chave in faltantes}
    gravados = tags_escrita.gravar_valores(caminho, valores, dry_run=dry_run)
    nomes = " e ".join(chave.removeprefix("REPLAYGAIN_TRACK_") for chave in faltantes)
    tolerante_marca = " (medição tolerante)" if getattr(analise, "medicao_tolerante", False) else ""
    verbo = "seriam gravados" if dry_run else "gravado(s)"
    detalhe = f"{nomes} {verbo}: {valores_todos['REPLAYGAIN_TRACK_GAIN'][0]}{tolerante_marca}"
    return gravados, detalhe, "gravado"


def completar_arquivo(
    caminho: str,
    *,
    dry_run: bool = False,
    tolerante: bool = False,
    ffmpeg_location: str = "",
    medir: Callable[..., tuple[AnaliseReplayGain | None, str]] | None = None,
) -> tuple[list[str], str]:
    """Preenche GAIN/PEAK faltantes de um arquivo.

    Devolve ``(campos_gravados_ou_que_seriam, detalhe)``. Sem campo
    pendente, nem mede. Falha de medição não grava nada e o detalhe
    traz o motivo (ex.: FFmpeg ausente).
    """
    gravados, detalhe, _estado = completar_arquivo_estado(
        caminho,
        dry_run=dry_run,
        tolerante=tolerante,
        ffmpeg_location=ffmpeg_location,
        medir=medir,
    )
    return gravados, detalhe


def completar_pasta(
    raiz: str,
    *,
    dry_run: bool = False,
    tolerante: bool = False,
    ffmpeg_location: str = "",
    limite: int | None = None,
    arquivos: list[str] | None = None,
    medir: Callable[..., tuple[AnaliseReplayGain | None, str]] | None = None,
    ao_processar: Callable[[str, str], None] | None = None,
) -> tuple[int, list[str], list[str]]:
    """ReplayGain retroativo numa pasta: ``(alterados, erros, detalhes)``.

    Arquivo ilegível vira erro nomeado sem derrubar o lote; motivo de
    medição repetido (FFmpeg ausente) aparece uma vez só no detalhe.
    ``ao_processar(caminho, estado)`` avisa cada arquivo assim que
    ele conclui (``valido``/``gravado``/``pendente``/``erro``), p/ o
    checkpoint por arquivo do resume/incremental (review devin
    PR #8): pendente/erro nunca viram progresso.
    """
    candidatos = arquivos if arquivos is not None else listar_audio(raiz)
    if limite is not None:
        candidatos = candidatos[: max(0, limite)]
    alterados = 0
    erros: list[str] = []
    detalhes: list[str] = []
    motivos_vistos: set[str] = set()
    for caminho in candidatos:
        try:
            gravados, detalhe, estado = completar_arquivo_estado(
                caminho,
                dry_run=dry_run,
                tolerante=tolerante,
                ffmpeg_location=ffmpeg_location,
                medir=medir,
            )
        except Exception as exc:  # arquivo ilegível não derruba o lote
            erros.append(f"{caminho}: {exc}")
            if ao_processar is not None:
                ao_processar(caminho, "erro")
            continue
        if ao_processar is not None:
            ao_processar(caminho, estado)
        if gravados:
            alterados += 1
            detalhes.append(f"{os.path.basename(caminho)}: {detalhe}")
        elif detalhe and "já tinha" not in detalhe and detalhe not in motivos_vistos:
            motivos_vistos.add(detalhe)
            detalhes.append(f"ReplayGain não calculado: {detalhe}")
    return alterados, erros, detalhes
