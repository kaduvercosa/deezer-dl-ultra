"""Renderização dos modos retroativos no desenho único da família.

Mesma gramática do qobuz/tidal: painel inicial, legenda das cores,
painel ``ÁLBUM`` por grupo, bloco por arquivo com o nome UMA vez e
diffs estruturados embaixo, resumo explicado e comando sugerido.
A implementação dos blocos mora no ultra-core
(``Apresentacao.bloco_item/resumo/legenda_cores``); aqui só montamos
os dados do deezer, sem print solto nem caminho repetido por campo.
"""

from __future__ import annotations

import os
import re
from typing import Any

from ultra_core.ui.apresentacao import BlocoItem, DiffCampo, juntar_blocos

_RE_DIFF = re.compile(r"^([A-Z][A-Z0-9_ ]*): (.+?) -> (.+)$", re.S)


def diff_de_texto(texto: str) -> DiffCampo | str:
    """``CAMPO: antigo -> novo`` vira diff estruturado do núcleo."""
    bruto = str(texto or "").strip()
    achado = _RE_DIFF.match(bruto)
    if not achado:
        return bruto
    campo, antigo, novo = achado.groups()
    return DiffCampo(
        campo.strip(),
        () if antigo.strip() == "(vazio)" else [antigo.strip()],
        () if novo.strip() == "(vazio)" else [novo.strip()],
    )


def nome_curto(caminho: str, pasta: str = "") -> str:
    """Nome exibido uma vez: relativo à raiz, sem caminho gigante."""
    texto = str(caminho or "")
    if pasta:
        try:
            rel = os.path.relpath(texto, pasta)
            if not rel.startswith(".."):
                return rel
        except ValueError:
            pass
    return os.path.basename(texto) or texto


def blocos_tags(ap: Any, detalhes: dict[str, list[tuple[str, list[str]]]]) -> list[list[str]]:
    """Painel ÁLBUM + bloco por arquivo, diffs deduplicados.

    O mesmo arquivo alterado no retag local e no de catálogo sai
    uma vez só, com os diffs das duas etapas juntos e sem repetir.
    """
    blocos: list[list[str]] = []
    for grupo in sorted(detalhes):
        por_arquivo: dict[str, list[str]] = {}
        for rel, diffs in detalhes[grupo]:
            vistos = por_arquivo.setdefault(rel, [])
            for diff in diffs:
                if diff not in vistos:
                    vistos.append(diff)
        if not por_arquivo:
            continue
        artista, _, album = grupo.partition(" — ")
        pares = [("Artista", artista)] if artista else []
        if album:
            pares.append(("Álbum", album))
        pares.append(("Arquivos", f"{len(por_arquivo)} alterado(s)"))
        blocos.append(ap.painel("ÁLBUM", pares=pares))
        itens = []
        for i, (rel, diffs) in enumerate(sorted(por_arquivo.items()), 1):
            estruturados = [d for d in (diff_de_texto(x) for x in diffs) if isinstance(d, DiffCampo)]
            textos = [x for x in diffs if not isinstance(diff_de_texto(x), DiffCampo)]
            itens.append(
                BlocoItem(
                    titulo=rel,
                    status="alterado",
                    indice=(i, len(por_arquivo)),
                    detalhes=textos,
                    diffs=estruturados,
                )
            )
        blocos.append(ap.blocos_itens(itens))
    return blocos


def blocos_itens_simples(
    ap: Any,
    itens: list[tuple[str, str, list[Any]]],
) -> list[list[str]]:
    """Blocos ``(título, status, detalhes)`` numerados, nome uma vez."""
    if not itens:
        return []
    return [
        ap.blocos_itens(
            [
                BlocoItem(titulo=titulo, status=status, detalhes=detalhes, indice=(i, len(itens)))
                for i, (titulo, status, detalhes) in enumerate(itens, 1)
            ]
        )
    ]


def emitir(*blocos: Any) -> None:
    texto = juntar_blocos(*[b for b in blocos if b])
    if texto:
        print(texto)
