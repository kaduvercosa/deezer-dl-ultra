"""Seleção de lançamentos: blacklist de palavras-chave.

Mesmo contrato dos irmãos: arquivo de texto com uma palavra/frase
por linha (``#`` comenta, linha vazia ignora), padrão
``blacklist.txt`` no diretório atual e só vale se existir. O título
casa por palavra inteira (``live`` não pega ``Alive``), sem
distinguir caixa. Faixa/álbum na blacklist é pulado sem baixar e
sem entrar na sentinela de pendências.
"""

from __future__ import annotations

import os
import re
from typing import Any


def carregar_blacklist(caminho: str) -> list[str]:
    """Palavras da blacklist; arquivo ausente/ilegível = sem filtro."""
    if not caminho or not os.path.isfile(os.path.expanduser(caminho)):
        return []
    try:
        with open(os.path.expanduser(caminho), encoding="utf-8") as fh:
            return [
                linha.strip().lower() for linha in fh if linha.strip() and not linha.lstrip().startswith("#")
            ]
    except OSError:
        return []


def na_blacklist(titulo: str, palavras: list[str]) -> str:
    """A palavra que casou com o título (``""`` se nenhuma)."""
    texto = (titulo or "").lower()
    for palavra in palavras:
        if palavra and re.search(rf"(?<!\w){re.escape(palavra)}(?!\w)", texto):
            return palavra
    return ""


def filtrar_faixas(faixas: list[Any], palavras: list[str]) -> tuple[list[Any], list[tuple[Any, str]]]:
    """``(mantidas, [(faixa, palavra), ...])`` pelo título da faixa/álbum."""
    if not palavras:
        return list(faixas), []
    mantidas: list[Any] = []
    puladas: list[tuple[Any, str]] = []
    for faixa in faixas:
        palavra = na_blacklist(getattr(faixa, "titulo", ""), palavras) or na_blacklist(
            getattr(faixa, "album", ""), palavras
        )
        if palavra:
            puladas.append((faixa, palavra))
        else:
            mantidas.append(faixa)
    return mantidas, puladas
