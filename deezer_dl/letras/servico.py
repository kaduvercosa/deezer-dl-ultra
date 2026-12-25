"""Letras pelo motor compartilhado do ultra-core (mesmo dos irmãos).

A API pública do Deezer não entrega letras: quem busca é a cascata
de provedores substituíveis do núcleo (LRCLIB, Musixmatch, BiniLyrics
etc.), com ISRC/UPC/duração da faixa Deezer como identidade. Formato
(lrc/ttml/ambos), local (embutida/arquivo/ambos), word-sync e
tradução automática opt-in são as chaves comuns do núcleo; o
resultado informa provedor/sincronização p/ COMMENT e Atalho.
Falha de letra nunca derruba o download.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ultra_core.demora import vigiar
from ultra_core.letras.engine import LyricsEngine
from ultra_core.letras.provedores import OpcoesLetra, normalizar_provedores_de_letra

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings


def opcoes(settings: Settings) -> OpcoesLetra:
    provedores = normalizar_provedores_de_letra(settings.lyrics_providers)
    return OpcoesLetra(
        lyrics_providers=provedores,
        lyrics_word_sync=settings.lyrics_word_sync,
        lyrics_translation_lang=settings.lyrics_translation_lang,
        lyrics_auto_translation=settings.lyrics_auto_translation,
        lyrics_format=settings.lyrics_format,
        lyrics_location=settings.lyrics_location,
        lyrics_ttml=settings.lyrics_ttml,
    )


def buscar_e_gravar(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    engine: Any = None,
    etapa: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Busca e grava a letra da faixa; devolve o resultado do motor.

    ``etapa`` recebe o provedor vencedor (``letra: LRCLIB``) p/ a tela
    do Atalho/árvore; sem letra, devolve ``success=False`` sem erro.
    """
    if not settings.lyrics:
        return {"success": False, "source": None, "error": "letras desligadas"}
    fechar = engine is None
    try:
        if engine is None:
            import httpx

            sessao = httpx.Client(
                follow_redirects=True,
                trust_env=False,
                proxy=settings.proxy or None,
                timeout=30,
            )
            motor = LyricsEngine(settings=opcoes(settings), session=sessao)
        else:
            motor = engine
        with vigiar(
            "buscando letra",
            servico="provedores de letra",
            item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
        ):
            resultado = motor.fetch_and_inject(
                caminho,
                faixa.artista,
                faixa.titulo,
                faixa.album,
                lyrics_format=settings.lyrics_format,
                lyrics_location=settings.lyrics_location,
                track_number=faixa.numero,
                isrc=faixa.isrc or None,
                upc=faixa.upc or None,
                duration=int(faixa.duracao_segundos) if faixa.duracao_segundos else None,
                track_id=faixa.id or None,
                quiet=True,
                buffer_output=True,
            )
    except Exception as exc:  # letra é extra: nunca derruba o lote
        return {"success": False, "source": None, "error": str(exc)}
    finally:
        if fechar:
            try:
                motor.close()
            except Exception:
                pass
    if not isinstance(resultado, dict):
        resultado = {"success": bool(resultado), "source": None}
    if etapa is not None and resultado.get("success"):
        fonte = resultado.get("source") or "provedor"
        etapa(f"letra: {fonte}")
    return resultado


def origem_letra(resultado: dict[str, Any]) -> str:
    """Linha do slot 07 (LETRA) do COMMENT a partir do resultado."""
    if not resultado.get("success"):
        return ""
    fonte = str(resultado.get("source") or "provedor")
    partes = [fonte]
    partes.append("sincronizada" if resultado.get("synchronized") else "sem sincronização")
    if resultado.get("bilingual"):
        tipo = resultado.get("translation_kind") or "humana"
        partes.append(f"tradução {tipo}")
    formato = str(resultado.get("lyrics_format") or "")
    local = str(resultado.get("lyrics_location") or "")
    if formato or local:
        partes.append("/".join(p for p in (formato, local) if p))
    return " · ".join(partes)
