"""Letras retroativas sobre a biblioteca local.

A busca de letra em si mora no ultra-core (mesma dos irmãos); aqui fica
a varredura local e o relatório, sem inventar provedor novo.
"""

from __future__ import annotations

import os

from deezer_dl.biblioteca.local import listar_audio


def sem_lrc(raiz: str) -> list[str]:
    """Faixas sem arquivo .lrc ao lado (candidatas ao retroativo)."""
    return [c for c in listar_audio(raiz) if not os.path.isfile(os.path.splitext(c)[0] + ".lrc")]
