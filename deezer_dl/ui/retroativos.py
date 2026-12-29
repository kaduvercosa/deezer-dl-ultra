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

    def _trocar(m: re.Match[str]) -> str:
        numero, total = m.group(4)[1:-1].split("/")
        largura = max(2, len(total))
        indice = f"[{int(numero):0{largura}d}/{int(total):0{largura}d}]"
        return f"{m.group(1)}{m.group(2)}{indice} {simbolo}{m.group(3) or ''}"

    primeira = re.sub(
        r"^(\s*)((?:\x1b\[[0-9;]*m)*)\[[+\-!i]\](\x1b\[0m)?\s+(\[\d+/\d+\])",
        _trocar,
        linhas[0],
    )
    return [primeira, *linhas[1:]]


def blocos_tags(
    ap: Any,
    detalhes: dict[str, list[tuple[str, list[str]]]],
    *,
    total_verificados: int | None = None,
    nomes: dict[str, str] | None = None,
    verificados: list[str] | None = None,
    indices: list[int] | None = None,
    resultados_sem_diff: dict[str, str] | None = None,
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
    total_geral = total_verificados or (len(verificados) if verificados else total_itens)
    if verificados:
        # Posição real de cada verificado, alterado ou não:
        # sem alteração também sai, com •, no seu [03/16].
        diffs_por_rel: dict[str, list[str]] = {}
        grupo_por_rel: dict[str, str] = {}
        for grupo_v, itens_v in detalhes.items():
            for rel_v, diffs_v in itens_v:
                grupo_por_rel[rel_v] = grupo_v
                vistos_v = diffs_por_rel.setdefault(rel_v, [])
                for diff_v in diffs_v:
                    if diff_v not in vistos_v:
                        vistos_v.append(diff_v)
        grupo_atual = ""
        for ordem, rel in enumerate(verificados):
            posicao = indices[ordem] if indices and ordem < len(indices) else ordem + 1
            diffs = diffs_por_rel.get(rel, [])
            grupo = grupo_por_rel.get(rel, "")
            if diffs and grupo and grupo != grupo_atual:
                grupo_atual = grupo
                artista_g, _, album_g = grupo.partition(" — ")
                pares_g = [("Artista", artista_g)] if artista_g else []
                if album_g:
                    pares_g.append(("Álbum", album_g))
                blocos.append(ap.painel("ÁLBUM", pares=pares_g))
            titulo = (nomes or {}).get(rel) or os.path.splitext(os.path.basename(rel))[0]
            estruturados = [d for d in (diff_de_texto(x) for x in diffs) if isinstance(d, DiffCampo)]
            textos = [x for x in diffs if not isinstance(diff_de_texto(x), DiffCampo)]
            resultado = (resultados_sem_diff or {}).get(rel, "sem alteração")
            status = "alterado" if diffs else ("atencao" if resultado != "sem alteração" else "inalterado")
            blocos.append(
                _sem_marcador(
                    ap.bloco_item(
                        BlocoItem(
                            titulo=titulo,
                            status=status,
                            indice=(posicao, total_geral),
                            detalhes=textos or ([("Resultado", resultado)] if not diffs else []),
                            diffs=estruturados,
                        )
                    ),
                    status,
                    unicode_ligado=ap.terminal.unicode_ligado,
                )
            )
        return blocos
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
    indices: list[int] | None = None,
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
                    indice=((indices[i] if indices and i < len(indices) else inicio + i), total_geral),
                )
            ),
            status,
            unicode_ligado=ap.terminal.unicode_ligado,
        )
        for i, (titulo, status, detalhes) in enumerate(itens)
    ]


def emitir(*blocos: Any) -> None:
    from deezer_dl.ui.apresentacao import quiet_ativo

    if quiet_ativo():
        return
    texto = juntar_blocos(*[b for b in blocos if b])
    if texto:
        # Resumo/conclusão sem [+]/[-]/[!]: símbolo explícito.
        texto = re.sub(r"(?m)^(\s*(?:\x1b\[31m))\[!\]", r"\1✖", texto)
        texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[\+\]", r"\1✓", texto)
        texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[-\]", r"\1•", texto)
        texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[!\]", r"\1⚠", texto)
        texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[i\]", r"\1•", texto)
        print("\n" + texto, flush=True)
