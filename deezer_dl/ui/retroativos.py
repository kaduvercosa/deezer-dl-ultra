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
_RE_DIFF_SLOT = re.compile(r"^COMMENT (\d{2}(?:\.\d+)?) \((.+?)\): (.+?) -> (.+)$", re.S)


def diff_de_texto(texto: str) -> DiffCampo | str:
    """``CAMPO: antigo -> novo`` vira diff estruturado do núcleo.

    Slot do COMMENT (``COMMENT 06.1 (Capa embutida): a -> b``)
    vira linha ``Rótulo: valor`` do diff ``COMMENT``: o núcleo
    destrincha, põe o cabeçalho da categoria uma vez e alinha a
    coluna de rótulo, igual ao qobuz.
    """
    bruto = str(texto or "").strip()
    slot = _RE_DIFF_SLOT.match(bruto)
    if slot:
        _endereco, rotulo, antigo, novo = slot.groups()
        return DiffCampo(
            "COMMENT",
            () if antigo.strip() == "(vazio)" else [f"{rotulo.strip()}: {antigo.strip()}"],
            () if novo.strip() == "(vazio)" else [f"{rotulo.strip()}: {novo.strip()}"],
        )
    achado = _RE_DIFF.match(bruto)
    if not achado:
        return bruto
    campo, antigo, novo = achado.groups()
    return DiffCampo(
        campo.strip(),
        () if antigo.strip() == "(vazio)" else [antigo.strip()],
        () if novo.strip() == "(vazio)" else [novo.strip()],
    )


def _diffs_estruturados(diffs: list[str]) -> tuple[list[DiffCampo], list[str]]:
    """Diffs estruturados + textos, COMMENT agrupado num diff só.

    Vários slots alterados (local + catálogo + capa) saem num
    único ``~ COMMENT:`` com só os slots que mudaram, sem repetir
    linha igual das duas etapas.
    """
    estruturados: list[DiffCampo] = []
    textos: list[str] = []
    for texto in diffs:
        diff = diff_de_texto(texto)
        if not isinstance(diff, DiffCampo):
            if texto not in textos:
                textos.append(texto)
            continue
        existente = (
            next((d for d in estruturados if d.campo == "COMMENT"), None) if diff.campo == "COMMENT" else None
        )
        if existente is None:
            estruturados.append(diff)
            continue
        antigos = list(existente.antigos)
        novos = list(existente.novos)
        for valor in diff.antigos:
            if valor not in antigos:
                antigos.append(valor)
        for valor in diff.novos:
            if valor not in novos:
                novos.append(valor)
        estruturados[estruturados.index(existente)] = DiffCampo(diff.campo, antigos, novos)
    return estruturados, textos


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


def _sem_marcador(
    linhas: list[str],
    status: str = "alterado",
    *,
    unicode_ligado: bool = True,
    simbolo: bool = True,
) -> list[str]:
    """``[+] [01/N]`` vira ``[01/N] ✓``: símbolo explícito, sem marcador.

    Igual qobuz download/resumo/Atalho: alterado ``✓``, inalterado
    ``•``, atenção ``⚠``, erro ``✖``; cabeçalho ``[01/27] ✓ Artista
    - Título``, sem caminho e com a cor do status. Com
    ``simbolo=False`` (``tags``, desenho aprovado) sai só
    ``[03/16] Artista - Título``: nenhum símbolo extra, a cor do
    status e o diff já dizem o resultado, igual ao qobuz.
    """
    if not linhas:
        return linhas
    marca = (_SIMBOLOS if unicode_ligado else _SIMBOLOS_ASCII).get(status, "•" if unicode_ligado else "-")

    def _trocar(m: re.Match[str]) -> str:
        numero, total = m.group(4)[1:-1].split("/")
        largura = max(2, len(total))
        indice = f"[{int(numero):0{largura}d}/{int(total):0{largura}d}]"
        extra = f" {marca}" if simbolo else ""
        return f"{m.group(1)}{m.group(2)}{indice}{extra}{m.group(3) or ''}"

    primeira = re.sub(
        r"^(\s*)((?:\x1b\[[0-9;]*m)*)\[[+\-!i]\](\x1b\[0m)?\s+(\[\d+/\d+\])",
        _trocar,
        linhas[0],
    )
    return [primeira, *linhas[1:]]


def painel_album_tags(ap: Any, grupo: str) -> list[str]:
    """Painel ``ÁLBUM`` do grupo ``Artista — Álbum`` (uma vez/álbum)."""
    artista, _, album = str(grupo or "").partition(" — ")
    pares = [("Artista", artista)] if artista else []
    if album:
        pares.append(("Álbum", album))
    return ap.painel("ÁLBUM", pares=pares)


def bloco_arquivo_tags(
    ap: Any,
    titulo: str,
    *,
    status: str,
    indice: int,
    total: int,
    diffs: list[str] | None = None,
    detalhes: list[Any] | None = None,
) -> list[str]:
    """Bloco de UM arquivo concluído do ``tags`` (streaming).

    ``[03/16] Artista - Título`` sem símbolo nem marcador, diffs
    deduplicados embaixo (COMMENT por slots num diff só) e
    resultado explícito quando nada mudou. Quem chama emite na
    hora, com flush, na ordem de conclusão.
    """
    estruturados, textos = _diffs_estruturados(list(diffs or []))
    itens: list[Any] = [*textos, *(detalhes or [])]
    return _sem_marcador(
        ap.bloco_item(
            BlocoItem(
                titulo=titulo,
                status=status,
                indice=(indice, total),
                detalhes=itens,
                diffs=estruturados,
            )
        ),
        status,
        unicode_ligado=ap.terminal.unicode_ligado,
        simbolo=False,
    )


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
                blocos.append(painel_album_tags(ap, grupo))
            titulo = (nomes or {}).get(rel) or os.path.splitext(os.path.basename(rel))[0]
            resultado = (resultados_sem_diff or {}).get(rel, "sem alteração")
            status = "alterado" if diffs else ("atencao" if resultado != "sem alteração" else "inalterado")
            blocos.append(
                bloco_arquivo_tags(
                    ap,
                    titulo,
                    status=status,
                    indice=posicao,
                    total=total_geral,
                    diffs=diffs,
                    detalhes=[("Resultado", resultado)] if not diffs else [],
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
            titulo = (nomes or {}).get(rel) or os.path.splitext(os.path.basename(rel))[0]
            blocos.append(
                bloco_arquivo_tags(
                    ap, titulo, status="alterado", indice=contador, total=total_geral, diffs=diffs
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
    simbolo: bool = True,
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
            simbolo=simbolo,
        )
        for i, (titulo, status, detalhes) in enumerate(itens)
    ]


def emitir(*blocos: Any, sem_simbolo: bool = False) -> None:
    from deezer_dl.ui.apresentacao import antes_permanente, quiet_ativo

    if quiet_ativo():
        return
    texto = juntar_blocos(*[b for b in blocos if b])
    if texto:
        if sem_simbolo:
            # ``tags`` aprovado: nenhum símbolo extra, nem na
            # conclusão do resumo (``[+]`` do núcleo sai inteiro).
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[[+\-!i]\](\x1b\[0m)? ", r"\1", texto)
        else:
            # Resumo/conclusão sem [+]/[-]/[!]: símbolo explícito.
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[31m))\[!\]", r"\1✖", texto)
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[\+\]", r"\1✓", texto)
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[-\]", r"\1•", texto)
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[!\]", r"\1⚠", texto)
            texto = re.sub(r"(?m)^(\s*(?:\x1b\[[0-9;]*m)*)\[i\]", r"\1•", texto)
        # Bloco permanente nasce na linha da viva (etapa/demora),
        # sem pular linha: o respiro entre blocos só sai se não
        # havia viva ocupando esse lugar; a viva volta embaixo.
        preparo = antes_permanente(True, bloco=True)
        repor, respiro = preparo if preparo is not None else (None, True)
        try:
            print(("\n" if respiro else "") + texto, flush=True)
        finally:
            if repor is not None:
                repor()
