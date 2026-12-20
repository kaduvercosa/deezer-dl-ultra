"""Orquestração de download sobre o pool do ultra-core.

Mesmo contrato dos irmãos: workers fixos + fila limitada
(backpressure), ordem preservada, exceção por item sem derrubar o
lote, dry-run sem gravar nem disparar hook, existente pulado sem
regravar, sentinela .missing.txt e resumo com qualidade real.

Plataforma: o stream completo do Deezer é protegido e este programa
não o descriptografa. Sem ``--preview``, cada faixa degrada com erro
claro por item (e entra na sentinela); com ``--preview``, baixa a
prévia oficial de 30s da API pública, tageia e mostra a qualidade
real dela. Nada de arquivo quebrado nem sucesso simulado.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ultra_core.pool import run_pool

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.constants import QUALITY_NAMES
from deezer_dl.configuracao.settings import Settings
from deezer_dl.nucleo.exceptions import DownloadError, StreamProtegidoError
from deezer_dl.tags import escrita as tags_escrita

_EXTENSOES_CONHECIDAS = (".mp3", ".flac", ".opus", ".m4a", ".mp4")
QUALIDADE_PREVIEW = "MP3 prévia 30s"


@dataclass
class ResultadoItem:
    faixa: Faixa
    caminho: str = ""
    erro: str = ""
    pulada: bool = False
    qualidade_real: str = ""
    tier: str = ""
    codec: str = ""


@dataclass
class PlanoLote:
    faixas: list[Faixa]
    pasta: str
    qualidades: dict[str, str] = field(default_factory=dict)
    erros: dict[str, str] = field(default_factory=dict)


def _limpar_nome(nome: str) -> str:
    limpo = "".join(c if c not in '/\\:*?"<>|' else "／" for c in nome)
    return " ".join(limpo.split()).strip(" .")


def nome_arquivo(settings: Settings, faixa: Faixa) -> str:
    valores = {
        "track_number": f"{faixa.numero:02d}" if faixa.numero else "00",
        "disc_number": faixa.disco or 1,
        "title": faixa.titulo,
        "track_title": faixa.titulo,
        "track_title_base": faixa.titulo,
        "artist": faixa.artista,
        "album_artist": faixa.artista_album or faixa.artista,
        "album": faixa.album,
        "year": faixa.ano or "",
        "id": faixa.id,
    }
    formato = settings.track_format
    if (faixa.total_discos or 1) > 1:
        formato = settings.multiple_disc_track_format
    try:
        nome = formato.format(**valores)
    except (KeyError, IndexError, ValueError):
        nome = f"{valores['track_number']}. {faixa.titulo}"
    return _limpar_nome(nome) or faixa.id


def pasta_album(settings: Settings, faixa: Faixa, *, quality_tag: str = "") -> str:
    pasta = settings.folder_format.format(
        album_artist=faixa.artista_album or faixa.artista,
        artist=faixa.artista,
        album=faixa.album,
        year=faixa.ano or "",
        quality_tag=quality_tag,
    ).strip()
    if not quality_tag:
        pasta = pasta.replace("[]", "").replace("[ ]", "").strip()
    return os.path.join(settings.directory, _limpar_nome(pasta))


def pasta_playlist(settings: Settings, nome: str) -> str:
    try:
        pasta = settings.playlist_folder_format.format(playlist_name=nome)
    except (KeyError, IndexError, ValueError):
        pasta = nome
    return os.path.join(settings.directory, _limpar_nome(pasta) or "Playlist")


def verificar_espaco(settings: Settings) -> str:
    if not settings.check_storage:
        return ""
    alvo = settings.directory
    while alvo and not os.path.exists(alvo):
        alvo = os.path.dirname(alvo)
    try:
        livre = shutil.disk_usage(alvo or ".").free
    except OSError as exc:
        return f"não foi possível verificar espaço livre: {exc}"
    return f"{livre / 1e9:.1f} GB livres".replace(".", ",")


def id_da_tag(caminho: str) -> str:
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=True)
        if audio is not None and audio.tags:
            for chave in ("deezer_id", "DEEZER_ID"):
                valores = audio.tags.get(chave)
                if valores:
                    return str(valores[0])
    except Exception:
        pass
    return ""


def _existente(pasta: str, nome: str, faixa_id: str = "") -> str:
    for extensao in _EXTENSOES_CONHECIDAS:
        caminho = os.path.join(pasta, nome + extensao)
        if os.path.isfile(caminho):
            tag = id_da_tag(caminho)
            if faixa_id and tag and tag != faixa_id:
                continue
            return caminho
    return ""


def _qualidade_plano(settings: Settings) -> str:
    return QUALIDADE_PREVIEW if settings.preview else QUALITY_NAMES[settings.quality]


def planejar_album(settings: Settings, cliente: Any, faixas: list[Faixa]) -> PlanoLote:
    qualidade = _qualidade_plano(settings)
    etiqueta = "MP3 prévia" if settings.preview else ""
    pasta = pasta_album(settings, faixas[0], quality_tag=etiqueta) if faixas else settings.directory
    return PlanoLote(
        faixas=faixas,
        pasta=pasta,
        qualidades={f.id: qualidade for f in faixas},
    )


def planejar_playlist(settings: Settings, cliente: Any, nome: str, faixas: list[Faixa]) -> PlanoLote:
    plano = planejar_album(settings, cliente, faixas)
    plano.pasta = pasta_playlist(settings, nome)
    return plano


def baixar_faixa(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    pasta: str,
    *,
    capa: bytes | None = None,
) -> ResultadoItem:
    nome = nome_arquivo(settings, faixa)
    destino = os.path.join(pasta, nome + ".mp3")
    if os.path.isfile(destino):
        tag = id_da_tag(destino)
        if tag and tag != faixa.id:
            nome = f"{nome} [{faixa.id}]"
            destino = os.path.join(pasta, nome + ".mp3")
    existente = _existente(pasta, nome, faixa.id)
    if existente:
        return ResultadoItem(
            faixa=faixa,
            caminho=existente,
            pulada=True,
            qualidade_real=QUALIDADE_PREVIEW if settings.preview else "",
            tier=QUALITY_NAMES[settings.quality],
            codec="MP3",
        )
    if not settings.preview:
        raise StreamProtegidoError(
            f"{faixa.titulo or faixa.id}: stream completo do Deezer é "
            "protegido e este programa não o descriptografa; use "
            "--preview para a prévia oficial de 30s"
        )
    conteudo = cliente.baixar_preview(faixa)
    if not conteudo:
        raise DownloadError(f"{faixa.titulo or faixa.id}: prévia vazia")
    os.makedirs(pasta, exist_ok=True)
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".dzdl-", suffix=".mp3")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(conteudo)
        tags_escrita.gravar(
            temporario,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real=QUALIDADE_PREVIEW,
            capa=capa if settings.embed_art else None,
        )
        os.replace(temporario, destino)
        temporario = ""
    finally:
        if temporario and os.path.exists(temporario):
            os.remove(temporario)
    return ResultadoItem(
        faixa=faixa,
        caminho=destino,
        qualidade_real=QUALIDADE_PREVIEW,
        tier=QUALITY_NAMES[settings.quality],
        codec="MP3",
    )


def gravar_capa_e_sentinela(
    settings: Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    capa: bytes | None,
    *,
    sentinela: bool = True,
    contexto: str = "",
) -> None:
    if not resultados:
        return
    if capa and settings.save_cover_file:
        try:
            os.makedirs(plano.pasta, exist_ok=True)
            destino = os.path.join(plano.pasta, "cover.jpg")
            if not os.path.isfile(destino):
                with open(destino, "wb") as fh:
                    fh.write(capa)
        except OSError:
            pass
    if sentinela and settings.write_sentinel:
        caminho = os.path.join(plano.pasta, ".missing.txt")
        try:
            anteriores: list[str] = []
            contexto_anterior = ""
            if os.path.isfile(caminho):
                with open(caminho, encoding="utf-8", errors="replace") as fh:
                    for linha in fh:
                        linha = linha.strip()
                        if linha.startswith("#contexto:"):
                            contexto_anterior = linha[len("#contexto:") :]
                        elif linha:
                            anteriores.append(linha)
            resolvidos = {r.faixa.id for r in resultados if not r.erro}
            faltantes = [a for a in anteriores if a not in resolvidos]
            for resultado in resultados:
                if resultado.erro and resultado.faixa.id not in faltantes:
                    faltantes.append(resultado.faixa.id)
            contexto_final = contexto or contexto_anterior
            if faltantes:
                os.makedirs(plano.pasta, exist_ok=True)
                linhas = [f"#contexto:{contexto_final}"] if contexto_final else []
                linhas += faltantes
                with open(caminho, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(linhas) + "\n")
            elif os.path.isfile(caminho):
                os.remove(caminho)
        except OSError:
            pass


async def baixar_plano(
    settings: Settings,
    cliente: Any,
    plano: PlanoLote,
    *,
    capa: bytes | None = None,
    dry_run: bool = False,
    progresso: Callable[[ResultadoItem], None] | None = None,
) -> list[ResultadoItem]:
    async def worker(_indice: int, faixa: Faixa) -> ResultadoItem:
        if dry_run:
            resultado = ResultadoItem(
                faixa=faixa,
                caminho=os.path.join(plano.pasta, nome_arquivo(settings, faixa) + ".mp3"),
                pulada=True,
                qualidade_real=plano.qualidades.get(faixa.id, ""),
                tier=QUALITY_NAMES[settings.quality],
                codec="MP3",
            )
        else:
            try:
                resultado = await asyncio.to_thread(
                    baixar_faixa, settings, cliente, faixa, plano.pasta, capa=capa
                )
            except Exception as exc:
                resultado = ResultadoItem(faixa=faixa, erro=str(exc))
        if progresso is not None:
            progresso(resultado)
        return resultado

    resultados = await run_pool(plano.faixas, worker, workers=max(1, settings.max_workers))
    saida: list[ResultadoItem] = []
    for item in resultados:
        if isinstance(item, Exception):
            raise DownloadError(str(item)) from item
        saida.append(item)
    return saida


async def baixar_lote(
    settings: Settings,
    faixas: list[Faixa],
    baixar_um: Callable[[Faixa, str], Awaitable[str]],
    *,
    dry_run: bool = False,
) -> list[ResultadoItem]:
    async def worker(_indice: int, faixa: Faixa) -> ResultadoItem:
        destino = os.path.join(pasta_album(settings, faixa), nome_arquivo(settings, faixa) + ".mp3")
        if dry_run or os.path.isfile(destino):
            return ResultadoItem(faixa=faixa, caminho=destino, pulada=True)
        try:
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            caminho = await baixar_um(faixa, destino)
        except Exception as exc:
            return ResultadoItem(faixa=faixa, erro=str(exc))
        return ResultadoItem(faixa=faixa, caminho=caminho)

    resultados = await run_pool(faixas, worker, workers=max(1, settings.max_workers))
    saida: list[ResultadoItem] = []
    for item in resultados:
        if isinstance(item, Exception):
            raise DownloadError(str(item)) from item
        saida.append(item)
    return saida


def baixar_lote_sync(
    settings: Settings,
    faixas: list[Faixa],
    baixar_um: Callable[[Faixa, str], Awaitable[str]],
    *,
    dry_run: bool = False,
) -> list[ResultadoItem]:
    return asyncio.run(baixar_lote(settings, faixas, baixar_um, dry_run=dry_run))
