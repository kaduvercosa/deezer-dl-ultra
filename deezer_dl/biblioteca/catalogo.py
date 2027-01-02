"""Catálogo local da biblioteca: sentinelas, histórico, checklist e relatórios.

Mesmas superfícies do qobuz (``library missing/history/review/
reconcile``, checklist de artistas sincronizado e
``.report.json``/``report.html``/``collection_index.jsonl`` por
download), sobre o catálogo JSON e as sentinelas ``.missing.txt``
que o deezer já mantém. Nada aqui toca a rede; escrita é atômica e
idempotente, e relatório de download é extra (nunca derruba o lote).
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from deezer_dl.biblioteca.local import (
    biblioteca_resumo,
    comparar_catalogo,
    duplicatas,
    gravar_json_atomico,
    pendencias_retry,
)
from deezer_dl.nucleo.executores import executar_sync, rodar

_PASTAS_ARQUIVADAS = {"_duplicatas", "_removidas", "_quarentena"}


def sentinelas(pasta: str) -> list[dict[str, Any]]:
    """Pendências estruturadas dos ``.missing.txt`` sob a pasta."""
    achadas: list[dict[str, Any]] = []
    visitados: set[tuple[int, int]] = set()
    for raiz, subpastas, arquivos in os.walk(pasta, onerror=lambda _e: None, followlinks=True):
        try:
            st = os.stat(raiz)
            chave = (st.st_dev, st.st_ino)
        except OSError:
            chave = (0, 0)
        if chave in visitados:
            subpastas[:] = []
            continue
        visitados.add(chave)
        subpastas[:] = sorted(s for s in subpastas if s.casefold() not in _PASTAS_ARQUIVADAS)
        for nome in sorted(arquivos):
            if nome.casefold() != ".missing.txt":
                continue
            caminho = os.path.join(raiz, nome)
            contexto = ""
            ids: list[str] = []
            ordem: dict[str, str] = {}
            try:
                with open(caminho, encoding="utf-8", errors="replace") as fh:
                    linhas = fh.readlines()
            except OSError:
                continue
            for linha_bruta in linhas:
                linha = linha_bruta.strip()
                if linha.startswith("#contexto:"):
                    contexto = linha[len("#contexto:") :]
                elif linha.startswith("#faixa:"):
                    partes = linha[len("#faixa:") :].split("|", 3)
                    if len(partes) >= 2 and partes[0]:
                        ordem[partes[0]] = partes[-1]
                elif linha and not linha.startswith("#"):
                    ids.append(linha)
            if ids:
                achadas.append(
                    {
                        "pasta": raiz,
                        "contexto": contexto,
                        "ids": ids,
                        "arquivos": {i: ordem.get(i, "") for i in ids},
                    }
                )
    return achadas


def _caminho_historico(pasta_perfil: str) -> str:
    return os.path.join(pasta_perfil, "historico-biblioteca.jsonl")


def registrar_historico(pasta_perfil: str, evento: str, **dados: Any) -> None:
    """Anexa um evento ao histórico (sync-db/reconcile/download).

    Extra: falha de escrita nunca derruba a operação principal.
    """
    if not pasta_perfil:
        return
    try:
        os.makedirs(pasta_perfil, exist_ok=True)
        registro = {
            "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "evento": evento,
            **dados,
        }
        with open(_caminho_historico(pasta_perfil), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except OSError:
        pass


def ler_historico(pasta_perfil: str, limite: int | None = None) -> list[dict[str, Any]]:
    caminho = _caminho_historico(pasta_perfil)
    if not os.path.isfile(caminho):
        return []
    eventos: list[dict[str, Any]] = []
    try:
        with open(caminho, encoding="utf-8", errors="replace") as fh:
            for linha in fh:
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    dado = json.loads(linha)
                except ValueError:
                    continue
                if isinstance(dado, dict):
                    eventos.append(dado)
    except OSError:
        return []
    eventos.reverse()  # mais recente primeiro, igual ao qobuz
    return eventos[:limite] if limite else eventos


# -- checklist de artistas -------------------------------------------------
# Formato espelhável no Apple Notas (mesmo desenho do qobuz):
#   - [ ] Nome do Artista [DEEZER_ARTISTA:Nome do Artista]
# Marcar [x] e sincronizar grava o estado local; exportar de novo
# reflete o estado. Sem ID numérico inventado: a chave é o nome
# normalizado, que é o que a biblioteca local conhece.

_RE_CHECKLIST = re.compile(r"^\s*-\s*\[(?P<marca>[ xX])\]\s*(?P<nome>.+?)\s*$")


def _caminho_estado_checklist(pasta_perfil: str) -> str:
    return os.path.join(pasta_perfil, "artistas-conferidos.json")


def estado_checklist(pasta_perfil: str) -> dict[str, bool]:
    caminho = _caminho_estado_checklist(pasta_perfil)
    if not os.path.isfile(caminho):
        return {}
    try:
        with open(caminho, encoding="utf-8") as fh:
            bruto = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(bruto, dict):
        return {}
    return {str(k): bool(v) for k, v in bruto.items()}


def exportar_checklist(nomes: list[str], estado: dict[str, bool]) -> str:
    linhas = ["# Artistas para conferir (deezer-dl-ultra)", ""]
    for nome in nomes:
        marca = "x" if estado.get(nome.casefold()) else " "
        linhas.append(f"- [{marca}] {nome} [DEEZER_ARTISTA:{nome}]")
    return "\n".join(linhas) + "\n"


def importar_checklist(texto: str) -> dict[str, bool]:
    """Estados marcados na checklist; linha sem marca válida é ignorada."""
    estado: dict[str, bool] = {}
    for linha in texto.splitlines():
        achado = _RE_CHECKLIST.match(linha)
        if not achado:
            continue
        nome = achado.group("nome")
        marcador = re.search(r"\[DEEZER_ARTISTA:(.+?)\]\s*$", nome)
        if marcador:
            nome = marcador.group(1)
        nome = nome.strip()
        if nome:
            estado[nome.casefold()] = achado.group("marca").lower() == "x"
    return estado


def sincronizar_checklist(pasta_perfil: str, texto: str) -> dict[str, bool]:
    """Mescla a checklist no estado local (idempotente, atômico)."""
    estado = estado_checklist(pasta_perfil)
    estado.update(importar_checklist(texto))
    os.makedirs(pasta_perfil, exist_ok=True)
    gravar_json_atomico(_caminho_estado_checklist(pasta_perfil), estado)
    return estado


# -- review ----------------------------------------------------------------


def dados_review(
    pasta: str,
    catalogo: list[dict[str, object]] | None,
    *,
    workers: int = 1,
    limite: int | None = None,
    com_duplicatas: bool = False,
) -> dict[str, Any]:
    """Auditoria local só leitura (``library review``)."""
    resumo = biblioteca_resumo(pasta, workers=workers, limite=limite)
    comparacao = comparar_catalogo(pasta, catalogo, workers=workers, limite=limite)
    pendentes = sentinelas(pasta)
    dados: dict[str, Any] = {
        "pasta": pasta,
        "resumo": resumo,
        "catalogo": {
            "entradas": comparacao["catalogo"],
            "novos_no_disco": comparacao["novos_no_disco"],
            "sumidos_do_disco": comparacao["sumidos_do_disco"],
            "sem_id": comparacao["sem_id"],
            "sem_isrc": comparacao["sem_isrc"],
        },
        "pendencias_sentinela": pendentes,
        "total_pendencias": sum(len(p["ids"]) for p in pendentes),
    }
    if com_duplicatas:
        dados["duplicatas"] = duplicatas(pasta, workers=workers, limite=limite)
    return dados


def relatorio_review_html(dados: dict[str, Any]) -> str:
    resumo = dados.get("resumo") or {}
    linhas = [
        "<!doctype html>",
        '<html lang="pt-BR"><head><meta charset="utf-8">',
        "<title>Revisão da biblioteca — deezer-dl-ultra</title></head><body>",
        "<h1>Revisão da biblioteca</h1>",
        f"<p>Pasta: {html.escape(str(dados.get('pasta') or ''))}</p>",
        "<ul>",
    ]
    for rotulo, chave in (
        ("Arquivos", "arquivos"),
        ("Álbuns", "albuns"),
        ("Artistas", "artistas"),
        ("Sem letra", "sem_letra"),
        ("Sem tags", "sem_tags"),
        ("Sem capa", "sem_capa"),
        ("Sem ID", "sem_id"),
    ):
        valor = resumo.get(chave)
        total = len(valor) if isinstance(valor, list) else valor
        linhas.append(f"<li>{rotulo}: {html.escape(str(total if total is not None else '?'))}</li>")
    linhas.append(f"<li>Pendências de sentinela: {dados.get('total_pendencias', 0)}</li>")
    linhas.append("</ul>")
    duplicatas_dados = dados.get("duplicatas")
    if duplicatas_dados:
        linhas.append("<h2>Duplicatas</h2><ul>")
        for grupo in (
            duplicatas_dados.values()
            if isinstance(duplicatas_dados, dict)
            else duplicatas_dados
            if isinstance(duplicatas_dados, list)
            else []
        ):
            caminhos = (
                grupo.get("caminhos") or grupo.get("arquivos") or [] if isinstance(grupo, dict) else grupo
            )
            linhas.append("<li>" + html.escape("; ".join(str(c) for c in caminhos)) + "</li>")
        linhas.append("</ul>")
    linhas.append("</body></html>")
    return "\n".join(linhas) + "\n"


def relatorio_review_csv(dados: dict[str, Any]) -> str:
    import csv
    import io

    resumo = dados.get("resumo") or {}
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")
    escritor.writerow(["categoria", "total"])
    for chave in ("arquivos", "albuns", "artistas"):
        valor = resumo.get(chave)
        escritor.writerow([chave, len(valor) if isinstance(valor, list) else valor])
    for chave in ("sem_letra", "sem_tags", "sem_capa", "sem_id", "sem_isrc"):
        valor = resumo.get(chave)
        escritor.writerow([chave, len(valor) if isinstance(valor, list) else ""])
    escritor.writerow(["pendencias_sentinela", dados.get("total_pendencias", 0)])
    duplicatas_dados = dados.get("duplicatas")
    if duplicatas_dados:
        grupos = (
            list(duplicatas_dados.values())
            if isinstance(duplicatas_dados, dict)
            else duplicatas_dados
            if isinstance(duplicatas_dados, list)
            else []
        )
        escritor.writerow(["duplicatas", len(grupos)])
        for indice, grupo in enumerate(grupos, 1):
            caminhos = (
                grupo.get("caminhos") or grupo.get("arquivos") or [] if isinstance(grupo, dict) else grupo
            )
            for caminho in caminhos:
                escritor.writerow([f"duplicata_{indice}", str(caminho)])
    return saida.getvalue()


# -- relatórios do download -------------------------------------------------


async def gravar_relatorios_download_async(
    settings: Any,
    plano: Any,
    resultados: list[Any],
    *,
    titulo: str,
    subtitulo: str = "",
    prazo_s: float = 30.0,
) -> str:
    """``.report.json`` + ``report.html`` na pasta e índice da coleção.

    Mesmo formato do núcleo que o qobuz grava. Extra: qualquer falha
    vira aviso conciso devolvido, nunca muda o resultado do download.
    ``no_database`` desliga só o ``collection_index.jsonl``. O teto
    de parede vale para o relatório inteiro: relatório pendurado
    não segura o lote (antes só o chamador async tinha teto, via
    ``join`` de fio próprio).
    """
    if not resultados or not plano.pasta:
        return ""
    try:
        from ultra_core.auxiliares import relatorio as _rel
        from ultra_core.auxiliares.report_viewer import renderizar_html

        primeira = plano.faixas[0] if plano.faixas else None
        contexto = str(getattr(plano, "contexto", "") or "")
        tipo = (
            "playlist"
            if plano.tipo_destino == "playlist" or contexto.startswith(("playlist:", "playlist-id:"))
            else "album"
        )
        # Metadados canônicos da coleção, não rótulos da interface
        # (titulo/subtitulo da tela são "Álbum"/"artista -- título").
        if tipo == "playlist":
            titulo_colecao = (
                subtitulo or contexto.split(":", 2)[-1] or os.path.basename(plano.pasta.rstrip(os.sep))
            )
            artista_colecao = ""
        else:
            titulo_colecao = (primeira.album if primeira else "") or titulo
            artista_colecao = ((primeira.artista_album or primeira.artista) if primeira else "") or subtitulo
        previstas = [
            {
                "numero": faixa.numero or indice + 1,
                "id": faixa.id,
                "item_id": faixa.id,
                "titulo": faixa.titulo,
                "artista": faixa.artista,
                "artista_album": faixa.artista_album or faixa.artista,
                "isrc": faixa.isrc,
                "compositor": ", ".join(faixa.compositores),
            }
            for indice, faixa in enumerate(plano.faixas)
        ]

        async def _gravar() -> None:
            await _rel.init_report(
                plano.pasta,
                tipo=tipo,
                titulo=titulo_colecao,
                artista=artista_colecao,
                item_id=(primeira.album_id if primeira and tipo == "album" else "") or "",
                extra={
                    "url": f"https://www.deezer.com/album/{primeira.album_id}"
                    if primeira and primeira.album_id and tipo == "album"
                    else "",
                    "upc": primeira.upc if primeira else "",
                },
                faixas_previstas=previstas,
            )
            for resultado in resultados:
                faixa = resultado.faixa
                incompleto = getattr(resultado, "estado", "") in (
                    "existente incompleto",
                    "existente corrompido",
                )
                status = (
                    "falha"
                    if resultado.erro or incompleto
                    else ("pulada" if resultado.pulada else "concluido")
                )
                await _rel.update_track_status(
                    plano.pasta,
                    faixa.numero or resultado.posicao_lote or 0,
                    faixa.id,
                    faixa.titulo,
                    status,
                    artista=faixa.artista,
                    artista_album=faixa.artista_album or faixa.artista,
                    motivo=resultado.erro or resultado.detalhe_estado or "",
                    isrc=faixa.isrc,
                    letras=(
                        {"situacao": "sucesso", "fonte": resultado.letra_origem}
                        if resultado.letra_origem
                        else {"situacao": "nao_encontrada"}
                    ),
                )
            completo = bool(getattr(plano, "album_completo", True) or tipo == "playlist") and all(
                not r.erro
                and getattr(r, "estado", "")
                not in ("existente incompleto", "existente corrompido", "parcial")
                for r in resultados
            )
            await _rel.finalize_report(plano.pasta, completo=completo)

        def _fechar() -> None:
            # Leitura/render/escrita do HTML e índice são disco:
            # fora do laço, no pool dedicado, contexto preservado.
            report = _rel.ler_relatorio(os.path.join(plano.pasta, _rel.REPORT_FILENAME))
            if report:
                with open(os.path.join(plano.pasta, "report.html"), "w", encoding="utf-8") as fh:
                    fh.write(renderizar_html(report))
            if not getattr(settings, "no_database", False) and tipo == "album" and primeira is not None:
                qualidade = next((r.qualidade_real for r in resultados if r.qualidade_real), "")
                formato = qualidade.split()[0] if qualidade else ""
                _rel.generate_index_entry(
                    os.path.join(settings.directory, "collection_index.jsonl"),
                    primeira.album_id or "",
                    titulo_colecao,
                    artista_colecao,
                    plano.pasta,
                    formato,
                    None,
                    None,
                    primeira.data or (str(primeira.ano) if primeira.ano else ""),
                    f"https://www.deezer.com/album/{primeira.album_id}" if primeira.album_id else "",
                )

        async def _tudo() -> None:
            await _gravar()
            await rodar("disco", _fechar)

        try:
            await asyncio.wait_for(_tudo(), timeout=max(0.0, float(prazo_s)))
        except (asyncio.TimeoutError, TimeoutError):
            return f"relatório do download não gravado: passou do prazo ({prazo_s:g}s)"
        return ""
    except Exception as exc:  # relatório é extra
        return f"relatório do download não gravado: {exc}"


def gravar_relatorios_download(
    settings: Any,
    plano: Any,
    resultados: list[Any],
    *,
    titulo: str,
    subtitulo: str = "",
) -> str:
    """Ponte síncrona de :func:`gravar_relatorios_download_async`.

    Sem laço rodando, ``asyncio.run``; com laço rodando (chamador
    async chamando a API legada), fio daemon com laço próprio via
    ``executar_sync`` -- nunca bloqueia nem reentra no laço de
    quem chama, e o contexto é preservado nos dois caminhos.
    """
    return executar_sync(
        lambda: gravar_relatorios_download_async(
            settings, plano, resultados, titulo=titulo, subtitulo=subtitulo
        )
    )


__all__ = [
    "dados_review",
    "estado_checklist",
    "exportar_checklist",
    "gravar_relatorios_download",
    "gravar_relatorios_download_async",
    "importar_checklist",
    "ler_historico",
    "pendencias_retry",
    "registrar_historico",
    "relatorio_review_csv",
    "relatorio_review_html",
    "sentinelas",
    "sincronizar_checklist",
]
