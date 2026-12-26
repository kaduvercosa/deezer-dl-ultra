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


_SIMBOLOS = {
    "alterado": "✓",
    "inalterado": "•",
    "atencao": "⚠",
    "erro": "✖",
    "info": "•",
}
_SIMBOLOS_ASCII = {
    "alterado": "v",
    "inalterado": "-",
    "atencao": "!",
    "erro": "x",
    "info": "*",
}


def _sem_marcador(linhas: list[str], status: str = "alterado", *, unicode_ligado: bool = True) -> list[str]:
    """``[+] [01/N]`` vira ``[01/N] ✓``: símbolo explícito, sem marcador.

    Igual qobuz download/resumo/Atalho: alterado ``✓``, inalterado
    ``•``, atenção ``⚠``, erro ``✖``; cabeçalho ``[01/27] ✓ Artista
    - Título``, sem caminho e com a cor do status.
    """
    if not linhas:
        return linhas
    simbolo = (_SIMBOLOS if unicode_ligado else _SIMBOLOS_ASCII).get(status, "•" if unicode_ligado else "-")
    primeira = re.sub(
        r"^(\s*)((?:\x1b\[[0-9;]*m)*)\[[+\-!]\](\x1b\[0m)?\s+(\[\d+/\d+\])",
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(4)} {simbolo}{m.group(3) or ''}",
        linhas[0],
    )
    return [primeira, *linhas[1:]]


def blocos_tags(
    ap: Any,
    detalhes: dict[str, list[tuple[str, list[str]]]],
    *,
    total_verificados: int | None = None,
    nomes: dict[str, str] | None = None,
) -> list[list[str]]:
    """Painel ÁLBUM + bloco por arquivo, diffs deduplicados.

    O mesmo arquivo alterado no retag local e no de catálogo sai
    uma vez só, com os diffs das duas etapas juntos e sem repetir.
    Cabeçalho igual qobuz: ``[01/N] Artista - Título`` com número
    geral sobre o total verificado, sem ``[+]`` e sem caminho.
    """
    blocos: list[list[str]] = []
    contador = 0
    total_itens = sum(len({rel for rel, _d in itens}) for itens in detalhes.values())
    total_geral = total_verificados or total_itens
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
        for rel, diffs in sorted(por_arquivo.items()):
            contador += 1
            estruturados = [d for d in (diff_de_texto(x) for x in diffs) if isinstance(d, DiffCampo)]
            textos = [x for x in diffs if not isinstance(diff_de_texto(x), DiffCampo)]
            titulo = (nomes or {}).get(rel) or os.path.splitext(os.path.basename(rel))[0]
            blocos.append(
                _sem_marcador(
                    ap.bloco_item(
                        BlocoItem(
                            titulo=titulo,
                            status="alterado",
                            indice=(contador, total_geral),
                            detalhes=textos,
                            diffs=estruturados,
                        )
                    ),
                    "alterado",
                    unicode_ligado=ap.terminal.unicode_ligado,
                )
            )
    return blocos


def blocos_itens_simples(
    ap: Any,
    itens: list[tuple[str, str, list[Any]]],
    *,
    total_verificados: int | None = None,
    inicio: int = 1,
) -> list[list[str]]:
    """Blocos ``(título, status, detalhes)`` no desenho qobuz.

    Cabeçalho ``[01/N] Título``: número geral sobre o total
    verificado, sem ``[+]``/``[-]``/``[!]`` e sem caminho (quem
    chama passa nome da música-artista como título).
    """
    total_geral = total_verificados or (inicio - 1 + len(itens))
    return [
        _sem_marcador(
            ap.bloco_item(
                BlocoItem(
                    titulo=titulo,
                    status=status,
                    detalhes=detalhes,
                    indice=(inicio + i, total_geral),
                )
            ),
            status,
            unicode_ligado=ap.terminal.unicode_ligado,
        )
        for i, (titulo, status, detalhes) in enumerate(itens)
    ]


def emitir(*blocos: Any) -> None:
    texto = juntar_blocos(*[b for b in blocos if b])
    if texto:
        print(texto)
