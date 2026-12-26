"""Capa por álbum: Apple HQ com prova primeiro, Deezer por último.

Prioridade configurável (``cover_priority``/``--cover-priority``):
padrão ``apple,deezer`` -- a capa do Deezer é a última opção, só
entra se a Apple não encontrar (ou falhar o download dela).
``deezer,apple`` inverte, ``apple``/``deezer`` usam só uma fonte e
``og_cover=false``/``--no-og-cover`` desliga a Apple (só Deezer),
como antes.

Playlist agrupa por álbum e busca a capa uma vez por álbum; álbum
inteiro busca uma vez e reutiliza em todas as faixas; faixa avulsa
busca só a dela. Quem chama avisa o reuso uma única vez. Capa é
extra: qualquer falha degrada para a capa do Deezer ou nenhuma,
nunca derruba o download.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ultra_core.demora import vigiar, vigiar_async

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings


def ordem_fontes(settings: Settings) -> tuple[str, ...]:
    """Fontes de capa na ordem tentada, já com ``og_cover`` aplicado."""
    fontes = tuple(
        f.strip().lower() for f in str(getattr(settings, "cover_priority", "") or "").split(",") if f.strip()
    ) or ("apple", "deezer")
    fontes = tuple(f for f in fontes if f in ("apple", "deezer"))
    if not getattr(settings, "og_cover", True):
        fontes = tuple(f for f in fontes if f != "apple") or ("deezer",)
    return fontes


async def _capa_apple(settings: Settings, faixa: Faixa, faixas_album: list[Faixa]) -> tuple[str, str]:
    """(url, origem) da capa Apple HQ, ou ("", "") sem prova."""
    if not settings.og_cover:
        return "", ""
    try:
        from ultra_core.apple.capa import get_apple_hq_cover

        async with vigiar_async("buscando capa na Apple", servico="Apple Music", item=faixa.album):
            url, fonte, _motivo = await get_apple_hq_cover(
                upc=faixa.upc or None,
                isrc=faixa.isrc or None,
                artist=faixa.artista_album or faixa.artista,
                album=faixa.album,
                track_title=faixa.titulo,
                album_tracks=[f.titulo for f in faixas_album] or None,
                album_track_count=len(faixas_album) or faixa.total_faixas,
                reference_cover_url=faixa.capa_url or None,
                duration=faixa.duracao_segundos,
                track_number=faixa.numero,
                disc_number=faixa.disco,
            )
    except Exception:
        return "", ""
    if url:
        return url, f"Apple Music HQ ({fonte})" if fonte else "Apple Music HQ"
    return "", ""


def buscar_capa_album(
    settings: Settings,
    cliente: Any,
    faixas_album: list[Faixa],
) -> tuple[bytes | None, str]:
    """Capa de um álbum (bytes, origem), buscada uma vez p/ o grupo."""
    if not faixas_album or not (settings.embed_art or settings.save_cover_file):
        return None, ""
    faixa = faixas_album[0]
    for fonte in ordem_fontes(settings):
        if fonte == "apple":
            url, origem = asyncio.run(_capa_apple(settings, faixa, faixas_album))
        else:
            url, origem = faixa.capa_url, "Deezer"
        if not url:
            continue
        try:
            with vigiar("baixando capa", servico=origem, item=faixa.album):
                conteudo = cliente.baixar_capa(url)
        except Exception:
            continue  # próxima fonte da prioridade (Deezer por último)
        if conteudo:
            return conteudo, origem
    return None, ""


def capas_do_plano(
    settings: Settings,
    cliente: Any,
    faixas: list[Faixa],
    *,
    trabalhadores: int = 4,
) -> dict[str, tuple[bytes, str]]:
    """Uma capa por álbum presente no lote (playlist agrupada).

    Álbuns distintos buscam em paralelo com limite (``trabalhadores``,
    teto 4: capa é extra e não disputa banda com o áudio); a ordem do
    dict segue a primeira aparição de cada álbum no lote. Quem chama
    pode rodar isto em thread/tarefa sobreposta ao download: a capa só
    é necessária na hora de gravar as tags.
    """
    por_album: dict[str, list[Faixa]] = {}
    for faixa in faixas:
        por_album.setdefault(faixa.album_id or faixa.id, []).append(faixa)
    if not por_album:
        return {}
    limite = max(1, min(4, int(trabalhadores or 1), len(por_album)))
    if limite == 1:
        resultados = {aid: buscar_capa_album(settings, cliente, grupo) for aid, grupo in por_album.items()}
    else:
        with ThreadPoolExecutor(max_workers=limite, thread_name_prefix="dzdl-capa") as pool:
            futuros = {
                aid: pool.submit(buscar_capa_album, settings, cliente, grupo)
                for aid, grupo in por_album.items()
            }
            resultados = {aid: futuro.result() for aid, futuro in futuros.items()}
    return {aid: (conteudo, origem) for aid, (conteudo, origem) in resultados.items() if conteudo}
