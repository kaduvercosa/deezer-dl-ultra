"""CLI do deezer-dl-ultra: mesmos comandos/modos dos irmãos.

Catálogo/busca pela API pública oficial sem login; favoritos e
recursos de conta via ARL ou OAuth oficial. Com ARL baixa a faixa
completa conforme o plano; --preview baixa a prévia oficial de
30s sem login. Modo local executa de verdade. Ctrl+C/EOF 130,
uso 2 pt-BR.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import re
import sys
import time
import traceback
from collections.abc import Callable
from typing import Any

from deezer_dl import __version__
from deezer_dl import automacao as automacao_mod
from deezer_dl import selecao as selecao_mod
from deezer_dl.api import auth
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa, ResultadoBusca
from deezer_dl.api.referencia import Referencia, eh_id, resolver_referencia
from deezer_dl.biblioteca.local import (
    artistas,
    biblioteca_resumo,
    comparar_catalogo,
    desfazer_organizar,
    duplicatas,
    embutir_capa,
    indice_local,
    inspecionar,
    limpeza,
    listar_audio,
    nomes_sugeridos,
    organizar,
    pendencias_retry,
    retag_agrupado,
    stats,
    tem_capa,
)
from deezer_dl.cli import assistente
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli import login as login_mod
from deezer_dl.configuracao import paths as paths_mod
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.constants import QUALITY_LABELS, QUALITY_NAMES
from deezer_dl.downloads.downloader import (
    PlanoLote,
    ResultadoItem,
    baixar_plano,
    gravar_capa_e_sentinela,
    localizar_arquivos_existentes,
    nomes_m3u_colecao,
    planejar_album,
    planejar_playlist,
    trabalhadores_efetivos,
    verificar_espaco,
)
from deezer_dl.nucleo.exceptions import DeezerUltraError
from deezer_dl.ui.apresentacao import Apresentacao, apresentacao, destino_curto, terminal
from deezer_dl.ui.home import home_texto, probe_update

COMANDOS = [
    "dl",
    "search",
    "sync-playlist",
    "sync-favorites",
    "import-playlist",
    "export-playlist",
    "lucky",
    "artists",
    "watch",
    "retry",
    "fila",
    "tags",
    "lyrics",
    "duplicates",
    "cleanup",
    "organize",
    "library",
    "stats",
    "scan",
    "inspect",
    "config",
    "doctor",
    "login",
    "auth",
    "logout",
    "perfil",
    "perfis",
    "completion",
    "update",
    "atalho",
    "adicionar",
    "sync-db",
    "hooks",
]

_ALIASES = {
    "user": "auth",
    "account": "auth",
    "me": "auth",
    "info": "auth",
    "cfg": "config",
    "lib": "library",
    "dups": "duplicates",
    "clean": "cleanup",
    "rename": "organize",
    "check": "doctor",
    "upgrade": "update",
    "sp": "sync-playlist",
    "sf": "sync-favorites",
    "ip": "import-playlist",
    "i": "search",
    "interactive": "search",
    "fun": "search",
    "library-scan": "scan",
    "add": "adicionar",
    "artist-review": "artists",
    "profile": "auth",
    "profiles": "perfis",
}


class _Parser(argparse.ArgumentParser):
    """Erro de uso em pt-BR, saída 2, sem despejar a ajuda inteira."""

    def error(self, message: str) -> None:  # type: ignore[override]
        print(f"[!] uso incorreto: {message}", file=sys.stderr)
        print("Veja: dzdl --help (ou dzdl <comando> --help)", file=sys.stderr)
        raise SystemExit(2)


_AJUDA_NO_TAG: list[tuple[str, str]] = [
    ("no_album_artist_tag", "não adiciona a tag do artista do álbum"),
    ("no_album_title_tag", "não adiciona a tag de título do álbum"),
    ("no_track_artist_tag", "não adiciona a tag do artista da faixa"),
    ("no_track_title_tag", "não adiciona a tag de título da faixa"),
    ("no_release_date_tag", "não adiciona a tag da data de lançamento"),
    ("no_media_type_tag", "não adiciona a tag do tipo de mídia (media type)"),
    ("no_genre_tag", "não adiciona a tag do gênero"),
    ("no_replaygain_tag", "não adiciona tags de ReplayGain nos arquivos de áudio"),
    ("no_album_url_tag", "não adiciona a tag de URL do álbum do Deezer"),
    ("no_track_number_tag", "não adiciona o número da faixa"),
    ("no_track_total_tag", "não adiciona o total de faixas"),
    ("no_disc_number_tag", "não adiciona o número do disco"),
    ("no_disc_total_tag", "não adiciona o total de discos"),
    ("no_composer_tag", "não adiciona a tag do compositor"),
    ("no_conductor_tag", "não adiciona a tag do regente (música clássica)"),
    ("no_ensemble_tag", "não adiciona a tag do conjunto/orquestra/coro (música clássica)"),
    ("no_work_tag", "não adiciona a tag da obra (música clássica)"),
    ("no_credits_tag", "não adiciona as tags de créditos (produtor, mixagem, letrista...)"),
    ("no_release_type_tag", "não adiciona a tag RELEASETYPE (album, single, ep...)"),
    ("no_link_tags", "não grava links em tags próprias, só no COMMENT"),
    ("no_explicit_tag", "não adiciona a tag de conteúdo explícito"),
    ("no_copyright_tag", "não adiciona a tag de copyright"),
    ("no_label_tag", "não adiciona a tag da gravadora/selo"),
    ("no_upc_tag", "não adiciona a tag do UPC/código de barras"),
    ("no_isrc_tag", "não adiciona a tag do ISRC"),
]


def _data_lancamento(texto: str) -> str:
    """``--since``/``--before``: YYYY-MM-DD ou YYYY, senão erro de uso."""
    valor = (texto or "").strip()
    if not re.fullmatch(r"\d{4}(-\d{2}-\d{2})?", valor):
        raise argparse.ArgumentTypeError(f"data inválida: {texto!r} (use YYYY-MM-DD ou YYYY)")
    return valor


def _inteiro_positivo(texto: str) -> int:
    """``-n`` do lucky/``--every``: mínimo 1, senão erro de uso (2)."""
    try:
        valor = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"número inválido: {texto!r}") from None
    if valor < 1:
        raise argparse.ArgumentTypeError(f"precisa ser pelo menos 1 (recebido: {valor})")
    return valor


def _flags_atalho(p: argparse.ArgumentParser) -> None:
    """``--atalho`` igual aos irmãos: banner de 32 + resumo total."""
    p.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro, telas de 32)")
    p.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")


def _flags_globais(p: argparse.ArgumentParser, *, suprimir: bool = False) -> None:
    """Flags globais válidas antes e depois do comando, igual irmãos."""
    padrao = argparse.SUPPRESS if suprimir else None
    p.add_argument("-v", "--verbose", action="store_true", default=padrao)
    p.add_argument("--quiet", action="store_true", default=padrao)
    p.add_argument("--no-color", action="store_true", default=padrao, help="sem cor (equivale a NO_COLOR)")
    p.add_argument("--perfil", "--profile", default=padrao if suprimir else "", help="perfil de configuração")
    p.add_argument("--proxy", default=padrao, help="proxy http(s):// ou socks5://")
    p.add_argument(
        "--ui",
        choices=["auto", "compact", "comfortable", "cartao", "compacto", "tabela"],
        default=padrao,
        help=(
            "densidade visual: auto detecta a largura; compact usa cartões para "
            "celular/iPad; comfortable privilegia detalhes "
            "(cartao|compacto|tabela, valores antigos, viram --layout)"
        ),
    )
    p.add_argument(
        "--layout",
        "--interactive-layout",
        dest="interactive_layout",
        choices=["auto", "cartao", "compacto", "tabela"],
        default=padrao,
        help="layout do seletor interativo (interactive_layout no config.ini)",
    )
    p.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default=padrao,
        help="controle fino do logger (sobrepõe -v/--quiet)",
    )


def _flags_download(p: argparse.ArgumentParser) -> None:
    p.add_argument("-d", "--directory", default="", help="pasta de download")
    p.add_argument(
        "-q",
        "--quality",
        type=int,
        default=None,
        choices=[0, 1, 2, 3],
        help="qualidade pedida (tier/teto): 0=MP3 128, 1=MP3 320, 2=FLAC, "
        "3=teto Hi-Res FLAC até 24/192 (mesmo FLAC da API; a real é sondada)",
    )
    p.add_argument("--dry-run", action="store_true", help="simula sem baixar nem gravar")
    p.add_argument("--multi-tags", action="store_true")
    p.add_argument("--no-multi-tags", action="store_true")
    p.add_argument("--max-workers", type=int, default=None)
    p.add_argument("--concurrency", type=int, default=None, help="alias de --max-workers")
    # segment-workers/download-parts removidos na fatia 2: stream
    # completo é fronteira e a prévia é arquivo único (sem partes).
    p.add_argument(
        "--adaptive-workers",
        action="store_true",
        help="workers adaptativos ao tamanho do lote (teto: --max-workers)",
    )
    p.add_argument(
        "--no-pipeline",
        action="store_true",
        help="letra dentro do worker (padrão: estágio próprio após o download)",
    )
    p.add_argument("--check-storage", action="store_true", default=None)
    p.add_argument("--no-check-storage", action="store_true")
    p.add_argument("--no-fallback", action="store_true", help="não aceitar qualidade menor")
    p.add_argument("--preview", action="store_true", help="baixar a prévia oficial de 30s")
    p.add_argument("--albums-only", action="store_true")
    p.add_argument("--no-m3u", action="store_true")
    p.add_argument("--no-db", action="store_true")
    p.add_argument("--playlist-as-albums", action="store_true")
    p.add_argument("-ff", "--folder-format", default="")
    p.add_argument("-tf", "--track-format", default="")
    p.add_argument("--no-lyrics", action="store_true")
    p.add_argument("--no-lrc-files", action="store_true")
    p.add_argument("--lyrics-format", choices=["lrc", "ttml", "ambos"], default="")
    p.add_argument("--lyrics-location", choices=["embutida", "arquivo", "ambos"], default="")
    p.add_argument("--lyrics-word-sync", action="store_true")
    p.add_argument("--lyrics-auto-translation", action="store_true")
    p.add_argument("--lyrics-provider", action="append", default=[])
    p.add_argument("--og-cover", action="store_true", default=None)
    p.add_argument("--no-og-cover", action="store_true")
    p.add_argument(
        "--cover-priority",
        default="",
        metavar="FONTES",
        help="prioridade da capa: apple,deezer (padrão, Deezer por último) | deezer,apple | apple | deezer",
    )
    p.add_argument("--no-cover", action="store_true")
    p.add_argument("--limit-rate", default="", help="limite de taxa da prévia/capa (ex.: 500K, 5M)")
    p.add_argument("--delay", type=float, default=None, help="pausa em segundos antes de cada faixa")
    p.add_argument("--events", default="", help="arquivo NDJSON de eventos")
    p.add_argument("--on-complete", default="", help="comando ao concluir cada lançamento (DEEZER_DL_*)")
    p.add_argument("--on-error", default="", help="comando quando um lançamento termina incompleto")
    p.add_argument("--on-finish", default="", help="comando uma vez, no fim da sessão")
    p.add_argument("--webhook", default="", metavar="URL", help="POST JSON dos eventos para esta URL")
    p.add_argument("--ntfy", default="", metavar="TOPICO_OU_URL", help="notifica no ntfy ao fim da sessão")
    p.add_argument(
        "--rescan",
        default="",
        metavar="SERVIDORES",
        help="reescaneia a biblioteca se baixou arquivo novo: navidrome, subsonic, plex, jellyfin",
    )
    p.add_argument(
        "-b",
        "--blacklist",
        default="",
        metavar="ARQUIVO",
        help="arquivo com palavras-chave para ignorar (blacklist)",
    )
    p.add_argument(
        "--verify-download",
        action="store_true",
        help="decodifica cada faixa com ffmpeg após baixar (detecta corrupção real)",
    )
    p.add_argument("-e", "--embed-art", action="store_true", help="embute a capa no arquivo de áudio")
    p.add_argument("--no-embed-art", action="store_true", help="não embute a capa (cover.jpg continua)")
    p.add_argument(
        "--embedded-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default="",
        help="tamanho da capa embutida (padrão: org, ou embedded_art_size do config.ini)",
    )
    p.add_argument(
        "--saved-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default="",
        help="tamanho do cover.jpg salvo (padrão: org, ou saved_art_size do config.ini)",
    )
    p.add_argument(
        "-fbff",
        "--fallback-folder-format",
        default="",
        metavar="PADRÃO",
        help="formato de pasta reserva quando --folder-format falha",
    )
    p.add_argument(
        "--playlist-folder-format",
        default="",
        metavar="PADRÃO",
        help="formato da pasta de playlist (playlist_folder no config.ini)",
    )
    p.add_argument("--multiple-disc-prefix", default="", metavar="PADRÃO", help="prefixo da pasta de disco")
    p.add_argument("--multiple-disc-one-dir", action="store_true", help="discos na mesma pasta")
    p.add_argument(
        "--multiple-disc-track-format", default="", metavar="PADRÃO", help="formato da faixa em vários discos"
    )
    p.add_argument("--only-synced-lyrics", action="store_true", help="só letra sincronizada")
    p.add_argument(
        "--no-embed-lyrics",
        action="store_true",
        help="não embute a letra (só arquivo .lrc/.ttml; legado de --lyrics-location arquivo)",
    )
    p.add_argument(
        "--ffmpeg-location",
        default="",
        metavar="PASTA_OU_ARQUIVO",
        help="pasta ou arquivo do ffmpeg (também ffmpeg_location no config.ini)",
    )
    p.add_argument("--no-progress", action="store_true", help="sem linhas de progresso (progress_bar=false)")
    p.add_argument(
        "--progress-json",
        action="store_true",
        help="progresso em JSON (uma linha por faixa concluída; progress_json=true)",
    )
    p.add_argument(
        "--since",
        type=_data_lancamento,
        default=None,
        metavar="DATA",
        help="só lançamentos a partir desta data, inclusive (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--before",
        type=_data_lancamento,
        default=None,
        metavar="DATA",
        help="só lançamentos até esta data, inclusive (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--filter-label",
        default="",
        metavar="GRAVADORA",
        help="só lançamentos desta gravadora (nome)",
    )
    p.add_argument(
        "-s",
        "--smart-discography",
        action="store_true",
        help="discografia inteligente: filtra tributos/spam e duplicados do artista",
    )
    p.add_argument("--eps", action="store_true", help="discografia: baixar só os EPs")
    p.add_argument("--no-credits", action="store_true", help="não gerar o Tracklist.txt de créditos")
    p.add_argument("--with-credits", action="store_true", help="gerar o Tracklist.txt (sobrescreve o config)")
    p.add_argument(
        "--musicbrainz",
        action="store_true",
        help="grava IDs do MusicBrainz quando título/álbum/artista conferem (~1s/faixa)",
    )
    p.add_argument(
        "--abrir-pasta",
        action="store_true",
        help="ao terminar, abre a pasta de downloads (no iOS/a-Shell nada acontece)",
    )
    p.add_argument(
        "--notificar",
        action="store_true",
        help="notificação do sistema ao fim do download (também notificar=true no config.ini)",
    )
    for _toggle, _ajuda in _AJUDA_NO_TAG:
        p.add_argument("--" + _toggle.replace("_", "-"), action="store_true", help=_ajuda)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="dzdl",
        description="Terminal para o Deezer: catálogo público, conta ARL/OAuth, downloads completos e prévia oficial.",
        epilog=(
            "Início rápido: dzdl login  |  dzdl dl <url>  |  dzdl doctor\n"
            "Login sem app_id: dzdl login  |  OAuth: dzdl login --oauth"
        ),
    )
    p.add_argument("--version", action="version", version=f"deezer-dl-ultra {__version__}")
    p.add_argument("-r", "--reset", action="store_true", help="assistente de configuração")
    _flags_globais(p)
    p.add_argument("--sync-db", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("--find-duplicates", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("--watch", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("-sc", "--show-config", action="store_true")
    p.add_argument(
        "-p",
        "--purge",
        action="store_true",
        help="apaga o índice local de downloads (catalogo-local.json) do perfil",
    )
    sub = p.add_subparsers(dest="comando", metavar="comando")

    dl = sub.add_parser(
        "dl",
        help="baixar faixa, álbum ou playlist",
        epilog="Exemplo: dzdl dl https://www.deezer.com/br/album/302127 --preview",
    )
    dl.add_argument("alvos", nargs="+", help="URL(s) ou ID(s) numérico(s); @arquivo lê uma lista")
    dl.add_argument("--tag-only", action="store_true", help="só retag, sem baixar áudio")
    dl.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro, telas de 32)")
    dl.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")
    dl.add_argument("--no-sentinel", action="store_true")
    _flags_download(dl)

    busca = sub.add_parser(
        "search",
        aliases=["i", "interactive", "fun"],
        help="buscar no catálogo (sem termo: menu tipo/favoritos)",
    )
    busca.add_argument("termo", nargs="*", help="termo; vazio abre o menu tipo/favoritos")
    busca.add_argument(
        "-t",
        "--tipo",
        "--type",
        default=None,
        choices=["track", "album", "artist", "playlist", "favorites"],
        help="tipo (padrão: track com termo; sem termo e sem -t, menu)",
    )
    busca.add_argument("-n", "-l", "--limite", "--limit", type=int, default=25)
    busca.add_argument("--indice", "--index", type=int, default=0, help="página inicial (paginação)")
    busca.add_argument("-sd", "--sort-date", action="store_true", help="ordenar por data, mais novo primeiro")
    busca.add_argument(
        "-sq",
        "--skip-quality",
        action="store_true",
        help="não pergunta a qualidade: usa -q/config (interactive_skip_quality)",
    )
    # --layout/--interactive-layout vem de _flags_globais (antes ou
    # depois do comando, fatia 1); duplicar aqui quebra o argparse.
    busca.add_argument("--multiplo", "--multi", action="store_true", help="seleção múltipla com espaço")
    busca.add_argument("--enfileirar", action="store_true", help="selecionados vão para a fila única")
    busca.add_argument("--listar", "--sem-interativo", action="store_true", help="só lista, sem seletor")
    busca.add_argument(
        "--interativo",
        action="store_true",
        help="força o seletor textual mesmo sem TTY (a-Shell/pipe)",
    )
    _flags_atalho(busca)
    _flags_download(busca)

    lucky = sub.add_parser("lucky", help="baixar os N primeiros resultados da busca")
    lucky.add_argument("termo", nargs="+")
    lucky.add_argument(
        "-t", "--tipo", "--type", default="track", choices=["track", "album", "artist", "playlist"]
    )
    lucky.add_argument(
        "-n",
        "--number",
        type=_inteiro_positivo,
        default=1,
        help="quantos resultados baixar (padrão 1; mínimo 1, teto de 100)",
    )
    _flags_atalho(lucky)
    _flags_download(lucky)

    for nome, ajuda in [
        ("sync-playlist", "sincronizar playlist com a pasta (diff nominal, órfãs p/ _removidas/)"),
        ("sync-favorites", "sincronizar favoritos com a pasta (diff nominal, órfãs p/ _removidas/)"),
        ("watch", "observar pasta e completar letras de áudios novos/alterados"),
    ]:
        sp = sub.add_parser(
            nome,
            aliases=["sp"] if nome == "sync-playlist" else ["sf"] if nome == "sync-favorites" else [],
            help=ajuda,
        )
        sp.add_argument("alvo", nargs="?", default="", help="URL (sync) ou pasta (watch)")
        sp.add_argument(
            "-y", "--yes", action="store_true", help="não pede confirmação antes de baixar/remover"
        )
        sp.add_argument(
            "--every",
            type=_inteiro_positivo,
            default=None,
            metavar="MIN",
            help="repetir a cada MIN minutos",
        )
        if nome != "watch":
            sp.add_argument(
                "--download-new",
                action="store_true",
                help="só os novos desde a última sincronização (estado guardado)",
            )
            sp.add_argument(
                "--download-missing",
                action="store_true",
                help="só os que faltam na pasta da coleção (diff por DEEZER_ID)",
            )
            sp.add_argument(
                "--force",
                action="store_true",
                help="executa o diff sem prompt (órfãs p/ _removidas/); repetir é idempotente",
            )
            _flags_atalho(sp)
        else:
            sp.add_argument(
                "--intervalo", type=float, default=5.0, metavar="SEG", help="intervalo da varredura"
            )
            sp.add_argument("--uma-vez", action="store_true", help="uma varredura e sai")
            sp.add_argument("--force", action="store_true", help="refazer letra mesmo se já existe")
        _flags_download(sp)

    imp = sub.add_parser(
        "import-playlist", aliases=["ip"], help="importar playlist de arquivo (matching ISRC/fuzzy)"
    )
    imp.add_argument("arquivo", help="TXT/CSV/JSON ou manifesto Ultra Playlist v1")
    imp.add_argument("-n", "--name", default="", help="nome da pasta da playlist (padrão: nome no arquivo)")
    imp.add_argument(
        "--auto",
        action="store_true",
        help="aceita automaticamente correspondências duvidosas (>=60%%) e pula o menu",
    )
    imp.add_argument(
        "--force",
        action="store_true",
        help="sem menu/prompt (dúvida 60-75%% só com --auto); repetir é idempotente",
    )
    _flags_atalho(imp)
    _flags_download(imp)

    exp = sub.add_parser("export-playlist", help="exportar manifesto Ultra Playlist v1")
    exp.add_argument("alvo", help="URL da playlist ou pasta local")
    exp.add_argument("-o", "--output", required=True)
    exp.add_argument(
        "--force", action="store_true", help="sobrescreve o manifesto atual sem prompt (idempotente)"
    )
    exp.add_argument(
        "--dry-run", action="store_true", help="prévia do manifesto, sem gravar (vale com --force)"
    )
    exp.add_argument("--json", action="store_true", help="só o manifesto em JSON puro na saída")

    sub.add_parser("hooks", help="mostra eventos/hooks configurados (sem executar)")
    fila = sub.add_parser("fila", help="fila de links para baixar depois")
    fila_sub = fila.add_subparsers(dest="acao")
    fila_add = fila_sub.add_parser("adicionar", aliases=["add"], help="coloca links na fila")
    fila_add.add_argument("links", nargs="+")
    fila_sub.add_parser("listar", help="mostra a fila única")
    fila_sub.add_parser("repetir", help="devolve à fila os que falharam")
    fila_retry = fila_sub.add_parser("retry", help="baixa de novo só o que falhou")
    _flags_download(fila_retry)
    fila_retry.add_argument("--atalho", action="store_true")
    fila_retry.add_argument("--atalho-json", action="store_true")
    fila_nome = fila_sub.add_parser("nome", help="nome real do link (Artista — Título)")
    fila_nome.add_argument("link")
    fila_remover = fila_sub.add_parser("remover", help="remove item da fila pelo número")
    fila_remover.add_argument("numero", type=int)
    fila_limpar = fila_sub.add_parser("limpar", help="apaga links da fila")
    fila_limpar.add_argument("--falhados", action="store_true")
    fila_baixar = fila_sub.add_parser("baixar", help="baixa o que está na fila única")
    _flags_download(fila_baixar)
    fila_baixar.add_argument("--atalho", action="store_true")
    fila_baixar.add_argument("--atalho-json", action="store_true")

    locais: list[tuple[str, str, list[str]]] = [
        ("tags", "retag retroativo local", []),
        ("lyrics", "letras retroativas", []),
        ("duplicates", "duplicatas por conteúdo", ["dups"]),
        ("cleanup", "limpeza (simula; --apagar remove)", ["clean"]),
        ("organize", "organizar pastas/nomes pelas tags", ["rename"]),
        ("scan", "varrer pasta para o catálogo local", ["library-scan"]),
        ("inspect", "inspecionar arquivo ou pasta", []),
        ("artists", "artistas da biblioteca/conta", ["artist-review"]),
        ("retry", "retomar downloads incompletos", []),
        ("library", "biblioteca local", ["lib"]),
        ("stats", "estatísticas da biblioteca", []),
        ("sync-db", "sincronizar o índice local", []),
    ]
    for nome, ajuda, aliases in locais:
        sp = sub.add_parser(nome, aliases=aliases, help=ajuda)
        if nome == "library":
            sp.add_argument(
                "argumentos",
                nargs="*",
                help="[listar|resumo|artistas|albuns|sem-letra|sem-tags] [pasta]",
            )
        else:
            sp.add_argument("pasta", nargs="?", default="")
        sp.add_argument("--dry-run", action="store_true")
        sp.add_argument("--json", action="store_true")
        sp.add_argument("--limit", type=int, default=None)
        sp.add_argument("--max-workers", type=int, default=None)
        if nome == "tags":
            sp.add_argument("--multi-tags", action="store_true")
            sp.add_argument("--no-multi-tags", action="store_true")
            sp.add_argument("--offline", action="store_true")
            sp.add_argument("--suggest-names", action="store_true")
            sp.add_argument("--report", nargs="?", const="-", default="")
            sp.add_argument("--continuous-track-numbers", action="store_true")
            sp.add_argument(
                "--preserve-track-numbers",
                "--preservar-numeracao",
                action="store_true",
                help="não troca posição/total locais (playlist legada sem sentinela)",
            )
            sp.add_argument(
                "--tags-only", action="store_true", help="só tags (capa não é pesquisada nem alterada)"
            )
            sp.add_argument("--covers-only", action="store_true", help="só capas (nenhuma tag é regravada)")
            sp.add_argument(
                "--both", action="store_true", help="tags e capas (padrão; sem flag, pergunta no terminal)"
            )
            sp.add_argument("--force-covers", action="store_true")
            sp.add_argument("--musicbrainz", action="store_true", help="grava IDs do MusicBrainz conferidos")
            sp.add_argument("--ffmpeg-location", default="", metavar="PASTA_OU_ARQUIVO")
            sp.add_argument(
                "--calcular-replaygain",
                action="store_true",
                help="calcula com FFmpeg local GAIN/PEAK ausentes ou zerados (EBU R128, -18 LUFS)",
            )
            sp.add_argument(
                "--replaygain-tolerante",
                action="store_true",
                help="com --calcular-replaygain, repete uma vez ignorando frames danificados",
            )
            for _toggle, _ajuda in _AJUDA_NO_TAG:
                sp.add_argument("--" + _toggle.replace("_", "-"), action="store_true", help=_ajuda)
        if nome == "lyrics":
            sp.add_argument("--force", action="store_true")
            sp.add_argument("--provedor", "--lyrics-provider", action="append", default=[])
            sp.add_argument("--refazer-pausas", action="store_true")
            sp.add_argument("--formato", choices=["lrc", "ttml", "ambos"], default="")
            sp.add_argument("--local", choices=["embutida", "arquivo", "ambos"], default="")
            sp.add_argument("--word-sync", action="store_true")
            sp.add_argument("--traducao-automatica", action="store_true")
        if nome in ("tags", "lyrics"):
            grupo_resume = sp.add_mutually_exclusive_group()
            grupo_resume.add_argument(
                "--resume",
                action="store_true",
                help="continua execução interrompida: pula os arquivos já terminados",
            )
            grupo_resume.add_argument(
                "--incremental",
                action="store_true",
                help="só processa arquivos novos ou alterados desde a última execução",
            )
        if nome == "cleanup":
            sp.add_argument("--apagar", action="store_true", help="remove de verdade")
            sp.add_argument("--idade", type=float, default=None, metavar="HORAS")
        if nome == "organize":
            sp.add_argument("-ff", "--folder-format", default="")
            sp.add_argument("-tf", "--track-format", default="")
            sp.add_argument("--show-files", action="store_true")
            sp.add_argument("--undo", action="store_true", help="desfaz pelo diário do organize")
            sp.add_argument("--journal", default="", help="arquivo diário (undo)")
        if nome == "inspect":
            sp.add_argument("--resumo", action="store_true")
            sp.add_argument("--completo", action="store_true")
        if nome == "stats":
            sp.add_argument("--artistas", action="store_true")
        if nome == "artists":
            sp.add_argument(
                "--modo",
                choices=["alfabetica", "sorteio"],
                default="alfabetica",
                help="lista em ordem alfabética ou sorteia um artista p/ conferir",
            )
            sp.add_argument(
                "--sem-sincronizar",
                action="store_true",
                help="só biblioteca local, sem consultar os favoritos da conta",
            )
        if nome == "duplicates":
            sp.add_argument("--por-isrc", action="store_true", help="agrupar pela mesma gravação (ISRC)")
            sp.add_argument("--mover", action="store_true", help="move as sobras p/ _duplicatas (sem apagar)")
            sp.add_argument("--desfazer", action="store_true", help="devolve o que --mover moveu")
        if nome == "scan":
            sp.add_argument(
                "--catalogo",
                "--catalog",
                dest="catalogo",
                default="",
                help="catalogo-local.json do sync-db (padrão: o do perfil)",
            )
        if nome == "retry":
            sp.add_argument("--preview", action="store_true", help="baixar a prévia oficial de 30s")
            sp.add_argument("--atalho", action="store_true")
            sp.add_argument("--atalho-json", action="store_true")

    doctor = sub.add_parser("doctor", aliases=["check"], help="diagnóstico do ambiente")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--fix", action="store_true", help="cria pasta e completa config")
    doctor.add_argument(
        "--canario-qualidade",
        nargs="?",
        const="",
        default=None,
        metavar="URL_OU_ID_DA_FAIXA",
        help="canário opt-in: tenta o maior formato que o entitlement provado "
        "libera numa faixa e sonda o arquivo entregue (saída sanitizada)",
    )

    login = sub.add_parser(
        "login",
        help="entrar com ARL (navegador, cookie local ou colagem) ou OAuth oficial",
        epilog=(
            "Formas de entrar:\n"
            "  dzdl login --browser            abre o navegador (Playwright) e captura o ARL\n"
            "  dzdl login --from-browser       lê o ARL de um navegador já logado (browser-cookie3)\n"
            "  dzdl login --web                página local em 127.0.0.1:11113 com campo mascarado\n"
            "  dzdl login                      cola o ARL oculto no terminal (compatível com a-Shell)\n"
            "  dzdl login --oauth              OAuth oficial de desenvolvedor\n"
            "Detalhes: docs/LOGIN.md"
        ),
    )
    login.add_argument(
        "--browser",
        "--navegador",
        dest="browser",
        nargs="?",
        const="chromium",
        default="",
        help="abrir navegador (chromium/firefox/webkit via Playwright) e capturar o ARL automaticamente",
    )
    login.add_argument(
        "--from-browser",
        dest="from_browser",
        nargs="?",
        const="auto",
        default="",
        help="ler o cookie ARL de um navegador já logado (auto/chrome/firefox/edge/brave/...)",
    )
    login.add_argument(
        "--web",
        action="store_true",
        help="subir página local guiada em 127.0.0.1:11113 para validar e salvar o ARL",
    )
    login.add_argument(
        "--no-browser",
        dest="no_browser",
        action="store_true",
        help="com --web, não abrir o navegador automaticamente",
    )
    login.add_argument(
        "--port",
        type=int,
        default=11113,
        help="porta local para --web (padrão: 11113, ao lado de Qobuz 11111 e Tidal 11112)",
    )
    login.add_argument("--arl", action="store_true", help="colar ARL em entrada oculta no terminal (padrão)")
    login.add_argument(
        "--token", action="store_true", help="alternativa: colar um access_token já obtido (oculto)"
    )
    login.add_argument("--oauth", action="store_true", help="usar OAuth oficial com app_id em vez de ARL")
    login.add_argument("--status", action="store_true", help="só mostrar o estado do login")

    auth_cmd = sub.add_parser(
        "auth", aliases=["user", "account", "me", "info", "profile"], help="estado do login guardado"
    )
    auth_cmd.add_argument("--json", action="store_true")

    logout = sub.add_parser("logout", help="apagar a sessão guardada neste aparelho")
    logout.add_argument("-y", "--yes", action="store_true")

    sub.add_parser("perfis", aliases=["profiles"], help="listar perfis")
    perfil = sub.add_parser("perfil", help="mostrar ou criar perfil de configuração")
    perfil.add_argument("nome", nargs="?", default="")

    cfg = sub.add_parser("config", aliases=["cfg"], help="configuração")
    cfg.add_argument(
        "acao",
        nargs="?",
        default="show",
        choices=["show", "path", "get", "set", "reset", "completar", "perfis", "preferencias"],
    )
    cfg.add_argument("chave", nargs="?", default="")
    cfg.add_argument("valor", nargs="?", default="")
    cfg.add_argument("--json", action="store_true")
    cfg.add_argument("--nova", action="store_true", help="criar chave fora da tabela")

    comp = sub.add_parser("completion", help="completar comandos no shell")
    comp.add_argument("shell", nargs="?", default="bash")

    update = sub.add_parser("update", aliases=["upgrade"], help="verificar versão nova")
    update.add_argument("--check", action="store_true")
    update.add_argument("--json", action="store_true")

    adicionar = sub.add_parser("adicionar", aliases=["add"], help="coloca links na fila única com nome")
    adicionar.add_argument("links", nargs="+")
    adicionar.add_argument("--simular", action="store_true")
    sub.add_parser("atalho", help="atalho iOS/a-Shell")
    # Aliases apontam p/ o mesmo parser: deduplica por identidade.
    # Recursivo: fila/config têm subparsers próprios.
    vistos: set[int] = set()

    def _globais_recursivo(parser: argparse.ArgumentParser) -> None:
        for acao in parser._actions:
            escolhas = getattr(acao, "choices", None)
            if isinstance(escolhas, dict):
                for filho in {id(s): s for s in escolhas.values()}.values():
                    if id(filho) not in vistos:
                        vistos.add(id(filho))
                        _flags_globais(filho, suprimir=True)
                        _globais_recursivo(filho)

    _globais_recursivo(p)
    return p


def _pasta_perfil(args: argparse.Namespace) -> str | None:
    if getattr(args, "perfil", ""):
        return settings_mod.pasta_perfil(args.perfil)
    return None


def _settings(args: argparse.Namespace) -> settings_mod.Settings:
    # --dry-run simula sem gravar nada: nem a autocorreção de
    # container iOS antigo regrava o config (vale só em memória).
    settings = settings_mod.carregar(_pasta_perfil(args), persistir=not getattr(args, "dry_run", False))
    if getattr(args, "proxy", None):
        settings.proxy = args.proxy
    return settings


def _cliente(args: argparse.Namespace, settings: settings_mod.Settings) -> ClienteDeezer:
    sessao = auth.ler_sessao(_pasta_perfil(args))
    return ClienteDeezer(
        sessao.access_token,
        arl=sessao.arl,
        proxy=settings.proxy,
        limite_taxa_bytes=settings_mod.limite_taxa_bytes(settings.limit_rate),
        catalog_provider=settings.catalog_provider,
    )


def _nome_musica_artista(caminho: str) -> str:
    """``Artista - Título`` das tags, sem caminho (igual qobuz).

    Fallback: nome do arquivo sem diretório, extensão nem prefixo
    de faixa; truncado em 54 como o qobuz.
    """
    try:
        from deezer_dl.biblioteca.local import _primeira, _tags

        tags_arquivo = _tags(caminho)
        artista = _primeira(tags_arquivo, "artist", "albumartist")
        titulo = _primeira(tags_arquivo, "title")
    except Exception:
        artista = titulo = ""
    if not titulo:
        titulo = os.path.splitext(os.path.basename(caminho))[0]
        titulo = re.sub(r"^\d{1,3}\s*[-_. ]\s*", "", titulo)
    nome = f"{artista} - {titulo}" if artista else titulo
    nome = re.sub(r"\s+", " ", nome).strip()
    return nome[:53].rstrip() + "…" if len(nome) > 54 else nome


def _escolher_modo_tags(args: argparse.Namespace) -> None:
    """Pergunta só tags/só capas/ambos igual qobuz/tidal (só terminal).

    Com --tags-only/--covers-only/--both, --offline, --json ou
    --report não pergunta: flag manda, padrão é ambos. Sem terminal
    interativo (script/cron/pipe/Atalho) também não pergunta.
    """
    if (
        getattr(args, "tags_only", False)
        or getattr(args, "covers_only", False)
        or getattr(args, "both", False)
        or getattr(args, "offline", False)
        or getattr(args, "json", False)
        or getattr(args, "report", "")
    ):
        return
    try:
        interativo = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        interativo = False
    if not interativo:
        return
    print()
    print("O que atualizar?")
    print("  1) tags e capas   (padrão)")
    print("  2) só tags        (a capa não é pesquisada nem alterada)")
    print("  3) só capas       (nenhuma tag é regravada)")
    # Ctrl+C/EOF cancelam de verdade (CLI retorna 130); Enter é
    # a única resposta vazia que escolhe o padrão.
    resposta = input("Escolha [1-3, Enter = 1]: ").strip()
    if resposta == "2":
        args.tags_only = True
    elif resposta == "3":
        args.covers_only = True
    elif resposta not in ("", "1"):
        print(f"[!] Opção '{resposta}' não reconhecida: usando tags e capas.", file=sys.stderr)


def _comando_sem_dry_run() -> str:
    """Comando sugerido = argv original sem --dry-run (devin PR #15).

    Reproduz perfil, pasta real e todas as opções do lote revisado;
    sem argv reconhecível, não sugere comando de gravação.
    """
    import shlex

    argv = list(sys.argv[1:])
    if not {"tags", "cleanup", "clean"} & set(argv):
        return ""
    argv = [a for a in argv if a != "--dry-run"]
    if os.name == "nt":
        import subprocess

        return "dzdl " + subprocess.list2cmdline(argv)
    return "dzdl " + " ".join(shlex.quote(a) for a in argv)


def _apresentacao(settings: settings_mod.Settings):
    """Painel no accent + densidade/layout resolvidos das flags/config."""
    return apresentacao(
        settings.accent_color,
        ui_density=getattr(settings, "ui_density", "auto"),
        layout=getattr(settings, "interactive_layout", "auto"),
    )


def _resolver_ui_layout(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    """--ui é densidade; valor antigo de layout vira --layout (irmãos)."""
    ui_valor = getattr(args, "ui", None) or "auto"
    layout_flag = getattr(args, "interactive_layout", None)
    if ui_valor in ("cartao", "compacto", "tabela"):
        layout_flag = layout_flag or ui_valor
        ui_valor = "auto"
    settings.ui_density = ui_valor
    if layout_flag:
        settings.interactive_layout = layout_flag


def _aplicar_flags(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    if getattr(args, "directory", ""):
        settings.directory = args.directory
    if getattr(args, "quality", None) is not None:
        settings.quality = args.quality
    trabalhadores = getattr(args, "max_workers", None) or getattr(args, "concurrency", None)
    if trabalhadores:
        settings.max_workers = trabalhadores
    if getattr(args, "check_storage", None):
        settings.check_storage = True
    if getattr(args, "no_check_storage", False):
        settings.check_storage = False
    if getattr(args, "adaptive_workers", False):
        settings.adaptive_workers = True
    if getattr(args, "no_pipeline", False):
        settings.pipeline = False
    if getattr(args, "limit_rate", ""):
        settings.limit_rate = args.limit_rate
    if getattr(args, "delay", None) is not None:
        settings.delay = float(args.delay)
    if getattr(args, "playlist_as_albums", False):
        settings.playlist_as_albums = True
    if getattr(args, "no_m3u", False):
        settings.no_m3u = True
    if getattr(args, "events", ""):
        settings.events_file = args.events
    if getattr(args, "on_complete", ""):
        settings.on_complete = args.on_complete
    if getattr(args, "on_error", ""):
        settings.on_error = args.on_error
    if getattr(args, "on_finish", ""):
        settings.on_finish = args.on_finish
    if getattr(args, "no_fallback", False):
        settings.allow_quality_fallback = False
    if getattr(args, "preview", False):
        settings.preview = True
    if getattr(args, "multi_tags", False):
        settings.multi_value_tags = True
    if getattr(args, "no_multi_tags", False):
        settings.multi_value_tags = False
    if getattr(args, "folder_format", ""):
        settings.folder_format = args.folder_format
    if getattr(args, "track_format", ""):
        settings.track_format = args.track_format
    if getattr(args, "no_lyrics", False):
        settings.lyrics = False
    if getattr(args, "no_lrc_files", False):
        settings.save_lrc = False
        if settings.lyrics_location in ("arquivo", "ambos"):
            settings.lyrics_location = "embutida"
    if getattr(args, "lyrics_format", ""):
        settings.lyrics_format = args.lyrics_format
    if getattr(args, "lyrics_location", ""):
        settings.lyrics_location = args.lyrics_location
        settings.save_lrc = settings.lyrics_location in ("arquivo", "ambos")
    if getattr(args, "lyrics_word_sync", False):
        settings.lyrics_word_sync = True
    if getattr(args, "lyrics_auto_translation", False):
        settings.lyrics_auto_translation = True
    if getattr(args, "lyrics_provider", None):
        settings.lyrics_providers = ",".join(args.lyrics_provider)
    if getattr(args, "cover_priority", ""):
        settings.cover_priority = args.cover_priority
    if getattr(args, "no_og_cover", False):
        settings.og_cover = False
    if getattr(args, "no_cover", False):
        settings.embed_art = False
        settings.save_cover_file = False
    if getattr(args, "proxy", ""):
        settings.proxy = args.proxy
    if getattr(args, "albums_only", False):
        settings.albums_only = True
    if getattr(args, "no_db", False):
        settings.no_database = True
    if getattr(args, "og_cover", False):
        settings.og_cover = True
    # Flags que antes eram aceitas e ignoradas (mortas): agora valem
    # por cima do config.ini, igual aos irmãos.
    if getattr(args, "events", ""):
        settings.events_file = args.events
    for _chave in ("on_complete", "on_error", "on_finish"):
        if getattr(args, _chave, ""):
            setattr(settings, _chave, getattr(args, _chave))
    if getattr(args, "verify_download", False):
        settings.verify_after_download = True
    if getattr(args, "blacklist", ""):
        settings.blacklist = args.blacklist
    for _toggle, _ajuda in _AJUDA_NO_TAG:
        if getattr(args, _toggle, False):
            setattr(settings, _toggle, True)
    if getattr(args, "embed_art", False):
        settings.embed_art = True
    if getattr(args, "no_embed_art", False):
        settings.embed_art = False
    if getattr(args, "embedded_art_size", ""):
        settings.embedded_art_size = args.embedded_art_size
    if getattr(args, "saved_art_size", ""):
        settings.saved_art_size = args.saved_art_size
    if getattr(args, "fallback_folder_format", ""):
        settings.fallback_folder_format = args.fallback_folder_format
    if getattr(args, "playlist_folder_format", ""):
        settings.playlist_folder = args.playlist_folder_format
    if getattr(args, "multiple_disc_prefix", ""):
        settings.multiple_disc_prefix = args.multiple_disc_prefix
    if getattr(args, "multiple_disc_one_dir", False):
        settings.multiple_disc_one_dir = True
    if getattr(args, "multiple_disc_track_format", ""):
        settings.multiple_disc_track_format = args.multiple_disc_track_format
    if getattr(args, "only_synced_lyrics", False):
        settings.only_synced_lyrics = True
        settings.synced_lyrics = True
    if getattr(args, "no_embed_lyrics", False):
        settings.lyrics_location = "arquivo"
        settings.save_lrc = True
    if getattr(args, "ffmpeg_location", ""):
        settings.ffmpeg_location = args.ffmpeg_location
    if getattr(args, "no_progress", False):
        settings.progress_bar = False
    if getattr(args, "progress_json", False):
        settings.progress_json = True
    if getattr(args, "since", None):
        settings.since_date = args.since
    if getattr(args, "before", None):
        settings.before_date = args.before
    if getattr(args, "filter_label", ""):
        settings.filter_label = args.filter_label
    if getattr(args, "smart_discography", False):
        settings.smart_discography = True
    if getattr(args, "eps", False):
        settings.eps = True
    if getattr(args, "no_credits", False):
        settings.no_credits = True
    if getattr(args, "with_credits", False):
        settings.no_credits = False
    if getattr(args, "musicbrainz", False):
        settings.musicbrainz = True
    if getattr(args, "notificar", False):
        settings.notificar = True
    _resolver_ui_layout(args, settings)
    settings.validate()


def _expandir_alvos(alvos: list[str]) -> list[str]:
    saida: list[str] = []
    for alvo in alvos:
        if alvo.startswith("@"):
            caminho = os.path.expanduser(alvo[1:])
            if not os.path.isfile(caminho):
                raise DeezerUltraError(f"lista de alvos não encontrada: {caminho}")
            with open(caminho, encoding="utf-8") as fh:
                saida.extend(linha.strip() for linha in fh if linha.strip())
        else:
            saida.append(alvo)
    return saida


def _indice_faixa(resultado: ResultadoItem, total: int) -> str:
    faixa = resultado.faixa
    if (faixa.total_discos or 1) > 1:
        return f"[{faixa.disco or 1}.{faixa.numero or 0:02d}]"
    return f"[{faixa.numero or 0:02d}/{total:02d}]"


# Respiro entre blocos do terminal (painel -> etapas -> árvore ->
# resumo -> próximo painel): um bloco novo nunca cola no anterior,
# igual ao juntar_blocos dos irmãos. O Atalho não usa isto (texto
# puro próprio) e o primeiro bloco da execução não leva respiro.
_bloco_emitido = False


def _respiro() -> None:
    global _bloco_emitido
    if _bloco_emitido:
        print()
    _bloco_emitido = True


def _emitir_linhas(linhas: list[str]) -> None:
    if linhas:
        _respiro()
        print("\n".join(linhas))


def _ramos_resultado(
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultado: ResultadoItem,
    *,
    dry_run: bool = False,
) -> list[tuple[str, str]]:
    """Ramos da árvore da faixa: Arquivo/Capa/Letras/Qualidade.

    Só o que a execução/tag provam: capa com origem (e reuso do
    álbum), letra com provedor e sincronização, qualidade real
    entregue e aviso de fallback quando ficou abaixo do pedido.
    """
    ramos: list[tuple[str, str]] = []
    if resultado.caminho:
        ramos.append(("Arquivo", os.path.basename(resultado.caminho)))
    capa_origem = resultado.capa_origem
    if not capa_origem:
        capa_origem = plano.capas.get(resultado.faixa.album_id, (None, ""))[1]
    if settings.embed_art or settings.save_cover_file:
        if capa_origem:
            reuso = (
                "reutilizada do álbum"
                if len(plano.faixas) > 1
                and sum(1 for f in plano.faixas if f.album_id == resultado.faixa.album_id) > 1
                else ""
            )
            ramos.append(("Capa", " · ".join(p for p in (capa_origem, reuso) if p)))
        elif not dry_run and not resultado.erro:
            ramos.append(("Capa", "sem capa encontrada"))
    if settings.lyrics and not dry_run:
        if resultado.letra_origem:
            ramos.append(("Letras", resultado.letra_origem))
        elif not resultado.erro:
            ramos.append(("Letras", "nenhuma letra encontrada"))
    qualidade = resultado.qualidade_real
    if qualidade or resultado.aviso:
        ramos.append(("Qualidade", " · ".join(p for p in (qualidade, resultado.aviso) if p)))
    return ramos


def _emitir_arvore(
    ap: Apresentacao,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    *,
    dry_run: bool = False,
) -> None:
    """Árvore de downloads no desenho do qobuz (bloco atômico/faixa).

    Sequencial e paralelo usam o mesmo bloco do núcleo
    (``Concluído``/``Não concluída`` + ramos rotulados no largo, sem
    rótulo no estreito, quebra dentro da largura); existente/dry-run
    sai como aviso amarelo com os mesmos ramos em detalhe. A árvore
    sai depois do estágio de letra: provedor/sincronia entram de
    verdade, nunca somem por pipeline.
    """
    if not resultados:
        return
    _respiro()
    terminal = ap.terminal
    total = len(plano.faixas) or len(resultados)
    for resultado in resultados:
        indice = _indice_faixa(resultado, total).strip("[]")
        nome = resultado.faixa.titulo or resultado.faixa.id
        ramos = _ramos_resultado(settings, plano, resultado, dry_run=dry_run)
        token_indice = terminal.set_track_index(indice)
        try:
            if resultado.pulada and not resultado.erro:
                rotulo = "Dry-run" if dry_run else "Já existe"
                terminal.skip(f"{rotulo}: {nome}")
                for pos, (ramo, texto) in enumerate(ramos):
                    marca = terminal.tree_last() if pos == len(ramos) - 1 else terminal.tree_mid()
                    terminal.detail(terminal.faint(f"{marca} {ramo}  {texto}"), indent=11)
                continue
            token_vista = terminal.begin_track_view(parallel=True)
            try:
                if resultado.erro:
                    terminal.anotar_ramo("Erro", resultado.erro)
                for ramo, texto in ramos:
                    if ramo == "Arquivo":
                        terminal.done(terminal.tail("Áudio transferido", texto))
                    elif ramo == "Letras":
                        terminal.lyrics(terminal.tail("Letras:", texto))
                    else:
                        terminal.anotar_ramo(ramo, texto)
                terminal.finish_track_view(nome, success=not resultado.erro)
            finally:
                terminal.end_track_view(token_vista)
        finally:
            terminal.reset_track_index(token_indice)


def _resumo_lote(
    ap: Apresentacao,
    titulo: str,
    subtitulo: str,
    pasta: str,
    resultados: list[ResultadoItem],
    *,
    dry_run: bool = False,
) -> None:
    baixadas = [r for r in resultados if r.caminho and not r.pulada and not r.erro]
    puladas = [r for r in resultados if r.pulada and not r.erro]
    falhas = [r for r in resultados if r.erro]
    contagem: dict[str, int] = {}
    for resultado in baixadas + puladas:
        if resultado.qualidade_real:
            contagem[resultado.qualidade_real] = contagem.get(resultado.qualidade_real, 0) + 1
    from deezer_dl.downloads.qualidade import posto_qualidade

    qualidade = " · ".join(
        f"{nome} ×{total}" if total > 1 else nome
        for nome, total in sorted(
            contagem.items(), key=lambda item: (-(posto_qualidade(item[0]) or -1), item[0])
        )
    )
    itens = []
    for resultado in resultados:
        if resultado.erro:
            status, detalhe = "falha", resultado.erro
        elif resultado.pulada:
            status = "dry-run" if dry_run else "existente"
            detalhe = resultado.qualidade_real
        else:
            status, detalhe = "baixada", resultado.qualidade_real
            if resultado.capa_origem:
                detalhe = " · ".join(p for p in (detalhe, f"capa {resultado.capa_origem}") if p)
            if resultado.letra_origem:
                detalhe = " · ".join(p for p in (detalhe, f"letra {resultado.letra_origem}") if p)
            if resultado.aviso:
                detalhe = f"{detalhe} · aviso: {resultado.aviso}"
        itens.append(
            (
                resultado.faixa.titulo or resultado.faixa.id,
                status,
                _indice_faixa(resultado, len(resultados)),
                detalhe,
            )
        )
    _emitir_linhas(
        ap.resumo_download(
            titulo,
            subtitulo=subtitulo,
            pares=[
                ("Destino", destino_curto(pasta)),
                ("Baixadas", str(len(baixadas))),
                ("Existentes", str(len(puladas))),
                ("Falhas", str(len(falhas))),
            ],
            itens=itens,
            qualidade=qualidade,
        )
    )


def _capa_do_lote(cliente: ClienteDeezer, url: str, settings: settings_mod.Settings) -> bytes | None:
    if not url or not (settings.embed_art or settings.save_cover_file):
        return None
    try:
        return cliente.baixar_capa(url)
    except Exception:
        return None  # capa é extra: nunca derruba o download


def _executar_plano(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    plano: PlanoLote,
    *,
    titulo: str,
    subtitulo: str,
    capa_url: str = "",
    playlist: bool = False,
    contexto: str = "",
) -> int:
    ap = _apresentacao(settings)
    dry_run = bool(getattr(args, "dry_run", False))
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    # Capa por álbum em paralelo, sobreposta ao download (pipeline):
    # playlist agrupa por álbum, álbum/faixa uma vez; reuso avisa uma
    # única vez (nunca por faixa). A capa só é esperada nas tags.
    capa = None
    buscar_capas = None
    if not dry_run and plano.faixas and (settings.embed_art or settings.save_cover_file):
        from deezer_dl.downloads.capa import capas_do_plano

        def buscar_capas() -> dict[str, tuple[bytes, str]]:
            capas = capas_do_plano(
                settings,
                cliente,
                plano.faixas,
                trabalhadores=settings.max_workers,
                salvas=plano.capas_salvas,
            )
            if not capas and capa_url:
                conteudo = _capa_do_lote(cliente, capa_url, settings)
                if conteudo:
                    capas = {(plano.faixas[0].album_id or plano.faixas[0].id): (conteudo, "Deezer")}
            return capas

        if len(plano.faixas) > 1 and not atalho:
            albuns = len({f.album_id or f.id for f in plano.faixas})
            _emitir_linhas(
                ap.texto(
                    f"Capa: buscada uma vez por álbum ({albuns} álbum(ns)), "
                    "em paralelo ao download, e reutilizada nas faixas."
                )
            )
    total = len(plano.faixas)
    concluidas = 0
    ordem_conclusao: list[ResultadoItem] = []
    iniciou = False

    def inicio(_indice: int, faixa: Faixa) -> None:
        # Etapa ao vivo igual aos irmãos: [01/02] Baixando: título.
        # No paralelo as largadas saem conforme o worker pega a
        # faixa; o bloco final de cada uma sai atômico na árvore.
        nonlocal iniciou
        if atalho or not settings.progress_bar:
            return
        if not iniciou:
            _respiro()
            iniciou = True
        terminal = ap.terminal
        token = terminal.set_track_index(_indice_faixa(ResultadoItem(faixa=faixa), total).strip("[]"))
        try:
            terminal.progress(f"{'Simulando' if dry_run else 'Baixando'}: {faixa.titulo or faixa.id}")
        finally:
            terminal.reset_track_index(token)

    def progresso(resultado: ResultadoItem) -> None:
        nonlocal concluidas
        concluidas += 1
        if settings.progress_json and not atalho:
            print(
                json.dumps(
                    {
                        "evento": "faixa_concluida",
                        "indice": concluidas,
                        "total": total,
                        "id": resultado.faixa.id,
                        "titulo": resultado.faixa.titulo,
                        "estado": "falha"
                        if resultado.erro
                        else "existente"
                        if resultado.pulada
                        else "baixada",
                        "qualidade_real": resultado.qualidade_real,
                        "erro": resultado.erro,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        nome = resultado.faixa.titulo or resultado.faixa.id
        nome_completo = f"{resultado.faixa.artista} — {nome}".strip(" —")
        if atalho:
            etapa = "falha" if resultado.erro else ("existente" if resultado.pulada else "pronta")
            atalho_mod.EMISSOR.tela(concluidas, total, nome_completo, etapa)
            return
        # Terminal: a árvore sai depois do estágio de letra (provedor
        # e sincronia dentro do bloco), na ordem de conclusão.
        ordem_conclusao.append(resultado)

    def etapa(texto: str) -> None:
        # Etapa da letra (provedor) na tela do Atalho; no terminal a
        # árvore já mostra o resultado da faixa.
        if atalho and texto.startswith("letra:"):
            provedor = texto.split(":", 1)[1].strip()
            atalho_mod.EMISSOR.etapa_letra(
                min(concluidas + 1, total) if total else 1,
                total,
                subtitulo,
                provedor,
                sincronizada=True,
            )

    if atalho and total:
        primeira = plano.faixas[0]
        atalho_mod.EMISSOR.tela(1, total, f"{primeira.artista} — {primeira.titulo}".strip(" —"), "baixando")
    resultados = asyncio.run(
        baixar_plano(
            settings,
            cliente,
            plano,
            capa=capa,
            dry_run=dry_run,
            progresso=progresso,
            etapa=etapa,
            buscar_capas=buscar_capas,
            inicio=inicio,
        )
    )
    if plano.capas and capa is None:
        capa, plano.capa_origem = next(iter(plano.capas.values()))
    if not dry_run:
        gravar_capa_e_sentinela(
            settings,
            plano,
            resultados,
            capa,
            sentinela=not getattr(args, "no_sentinel", False),
            contexto=contexto or plano.contexto or (f"playlist:{subtitulo}" if playlist else ""),
            preview=settings.preview,
        )
        if playlist and not getattr(args, "no_m3u", False) and not settings.no_m3u:
            _gravar_m3u(plano, resultados, settings)
        _eventos_e_hooks(args, settings, plano, resultados, titulo=titulo, subtitulo=subtitulo)
    if atalho:
        atalho_mod.registrar(resultados)
    else:
        _emitir_arvore(
            ap,
            settings,
            plano,
            ordem_conclusao or resultados,
            dry_run=dry_run,
        )
        _resumo_lote(ap, titulo, subtitulo, plano.pasta, resultados, dry_run=dry_run)
    if not dry_run and not atalho:
        _apos_download(args, settings, plano.pasta)
    return 1 if any(r.erro for r in resultados) else 0


def _apos_download(args: argparse.Namespace, settings: settings_mod.Settings, pasta: str) -> None:
    """``--abrir-pasta``/``--notificar`` (opt-in) ao fim do download.

    Notificação também liga com ``notificar=true`` no config.ini.
    Falha de qualquer um nunca muda o resultado do download; no
    iOS/a-Shell não há rota e o aviso diz a pasta, conciso.
    """
    if getattr(args, "abrir_pasta", False):
        if not _abrir_pasta(pasta):
            print(f"Não consegui abrir a pasta neste sistema; ela é: {pasta}", file=sys.stderr)
    if getattr(args, "notificar", False) or settings.notificar:
        try:
            from ultra_core.plataforma import notificar

            notificar("deezer-dl-ultra", "Download concluído.", habilitado=True)
        except Exception:
            pass


def _abrir_pasta(pasta: str) -> bool:
    """Abre a pasta no gerenciador do sistema; False sem rota (iOS)."""
    import shutil
    import subprocess

    if paths_mod.eh_ios():
        return False
    if sys.platform.startswith("win"):
        comando = ["explorer", pasta]
    elif sys.platform == "darwin":
        comando = ["open", pasta]
    elif shutil.which("xdg-open"):
        comando = ["xdg-open", pasta]
    elif shutil.which("termux-open"):
        comando = ["termux-open", pasta]
    else:
        return False
    try:
        subprocess.run(comando, timeout=10, check=False, capture_output=True)
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False


def _gravar_m3u(
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    settings: settings_mod.Settings | None = None,
) -> None:
    nomes = nomes_m3u_colecao(settings, plano, resultados)
    if not nomes and plano.m3u_ordem:
        # Retry: regenera da ordem completa da playlist, nunca só do
        # subconjunto recuperado (as já baixadas continuam no M3U).
        nomes = [nome for nome in plano.m3u_ordem if os.path.isfile(os.path.join(plano.pasta, nome))]
        for resultado in resultados:
            if resultado.caminho and not resultado.erro:
                nome = os.path.relpath(resultado.caminho, plano.pasta)
                if nome not in nomes:
                    nomes.append(nome)
    elif not nomes:
        nomes = [os.path.relpath(r.caminho, plano.pasta) for r in resultados if r.caminho and not r.erro]
    if not nomes:
        return
    try:
        os.makedirs(plano.pasta, exist_ok=True)
        with open(
            os.path.join(plano.pasta, "playlist.m3u"),
            "w",
            encoding="utf-8",
        ) as fh:
            fh.write("\n".join(["#EXTM3U", *nomes]) + "\n")
    except OSError:
        pass


# Sessão de automação da execução (hooks/webhook/ntfy/rescan):
# criada no primeiro lançamento e fechada uma vez no fim do comando
# (main), para --on-finish/ntfy/rescan rodarem uma vez só, mesmo com
# vários alvos/álbuns. Dry-run nunca cria nem dispara.
_SESSAO_AUTOMACAO: automacao_mod.Sessao | None = None
_SESSAO_OK = True


def _avisar_hook(mensagem: str, *, info: bool = False) -> None:
    # No Atalho o resultado é só o resumo em texto puro: aviso de
    # hook não vaza para a tela de 32 nem para o resumo.
    if atalho_mod.ativo():
        return
    print(mensagem if info else f"[!] {mensagem}", file=sys.stderr if not info else sys.stdout)


def _sessao_automacao(
    args: argparse.Namespace, settings: settings_mod.Settings
) -> automacao_mod.Sessao | None:
    global _SESSAO_AUTOMACAO
    if _SESSAO_AUTOMACAO is not None:
        return _SESSAO_AUTOMACAO
    cfg, avisos = automacao_mod.carregar(
        settings, args, segredos_ini=settings_mod.ler_segredos_automacao(_pasta_perfil(args))
    )
    for aviso in avisos:
        _avisar_hook(aviso)
    if not cfg.algo_ligado():
        return None
    _SESSAO_AUTOMACAO = automacao_mod.Sessao(cfg, avisar=_avisar_hook)
    return _SESSAO_AUTOMACAO


def _fechar_sessao_automacao(ok: bool = True) -> None:
    global _SESSAO_AUTOMACAO, _SESSAO_OK
    sessao, _SESSAO_AUTOMACAO = _SESSAO_AUTOMACAO, None
    ok_final, _SESSAO_OK = _SESSAO_OK, True
    if sessao is not None:
        sessao.finalizar(ok and ok_final)


def _eventos_e_hooks(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    *,
    titulo: str = "",
    subtitulo: str = "",
) -> None:
    """Eventos NDJSON + hooks do lançamento (sessão fecha no main)."""
    global _SESSAO_OK
    arquivo_eventos = getattr(args, "events", "") or settings.events_file
    if arquivo_eventos and arquivo_eventos != "-":
        try:
            with open(os.path.expanduser(arquivo_eventos), "a", encoding="utf-8") as fh:
                for resultado in resultados:
                    fh.write(
                        json.dumps(
                            {
                                "id": resultado.faixa.id,
                                "titulo": resultado.faixa.titulo,
                                "caminho": resultado.caminho,
                                "qualidade_real": resultado.qualidade_real,
                                "aviso": resultado.aviso,
                                "erro": resultado.erro,
                                "pulada": resultado.pulada,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
        except OSError:
            pass
    elif arquivo_eventos == "-" and not atalho_mod.ativo():
        # "-" = stderr (irmãos); no Atalho vazaria p/ o resultado.
        for resultado in resultados:
            print(
                json.dumps(
                    {"id": resultado.faixa.id, "titulo": resultado.faixa.titulo, "erro": resultado.erro},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
    sessao = _sessao_automacao(args, settings)
    if sessao is None:
        return
    falhas = sum(1 for r in resultados if r.erro)
    novas = sum(1 for r in resultados if r.caminho and not r.pulada and not r.erro)
    puladas = sum(1 for r in resultados if r.pulada and not r.erro)
    concluidas = len(resultados) - falhas
    if falhas:
        _SESSAO_OK = False
    primeira = plano.faixas[0] if plano.faixas else None
    qualidades = sorted({r.qualidade_real for r in resultados if r.qualidade_real and not r.erro})
    sessao.registrar_lancamento(
        {
            "evento": "lancamento_concluido",
            "titulo": subtitulo or titulo,
            "artista": (primeira.artista_album or primeira.artista) if primeira else "",
            "pasta": plano.pasta,
            "id": (primeira.album_id or primeira.id) if primeira else "",
            "tipo": titulo.lower() if titulo else "",
            "completo": falhas == 0,
            "ok": falhas == 0,
            "qualidade_real": " · ".join(qualidades),
            "faixas_novas": novas,
            "resumo": {
                "total": len(resultados),
                "concluidas": concluidas,
                "falhas": falhas,
                "puladas": puladas,
            },
        }
    )


def _palavras_blacklist(args: argparse.Namespace, settings: settings_mod.Settings) -> list[str]:
    """Blacklist da flag/config; arquivo explícito ausente avisa uma vez."""
    explicita = getattr(args, "blacklist", "")
    caminho = explicita or settings.blacklist
    palavras = selecao_mod.carregar_blacklist(caminho)
    if explicita and not os.path.isfile(os.path.expanduser(explicita)):
        _avisar_hook(f"Blacklist não encontrada: {explicita} (seguindo sem filtro)")
    elif palavras and not getattr(args, "_blacklist_avisada", False):
        args._blacklist_avisada = True
        if not atalho_mod.ativo():
            print(f"Blacklist: {len(palavras)} palavra(s) de {caminho}")
    return palavras


def _filtrar_blacklist(
    args: argparse.Namespace, settings: settings_mod.Settings, faixas: list[Faixa]
) -> list[Faixa]:
    """Tira faixas/álbuns na blacklist (pulada não entra na sentinela)."""
    palavras = _palavras_blacklist(args, settings)
    mantidas, puladas = selecao_mod.filtrar_faixas(faixas, palavras)
    if puladas and not atalho_mod.ativo():
        for faixa, palavra in puladas:
            print(f"Pulado (blacklist '{palavra}'): {faixa.artista} — {faixa.titulo}".strip(" —"))
    return mantidas


def _paralelo_limite(itens: list, funcao, trabalhadores: int, ao_concluir=None) -> list:
    """Mapa paralelo limitado preservando ordem (planejamento).

    ``ao_concluir(resultado)``, quando dado, roda assim que cada
    item termina (na thread principal), sem esperar o lote inteiro
    recolher: é o checkpoint por arquivo dos retroativos, p/
    interrupção no meio não perder o já concluído (review devin
    PR #8).
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    limite = max(1, min(int(trabalhadores or 1), 8, len(itens) or 1))
    if limite == 1:
        resultados = []
        for item in itens:
            resultado = funcao(item)
            if ao_concluir is not None:
                ao_concluir(resultado)
            resultados.append(resultado)
        return resultados
    resultados = [None] * len(itens)
    with ThreadPoolExecutor(max_workers=limite, thread_name_prefix="dzdl-plano") as pool:
        futuros = {pool.submit(funcao, item): indice for indice, item in enumerate(itens)}
        for futuro in as_completed(futuros):
            resultado = futuro.result()
            if ao_concluir is not None:
                ao_concluir(resultado)
            resultados[futuros[futuro]] = resultado
    return resultados


def _cache_catalogo(args: argparse.Namespace) -> dict:
    cache = getattr(args, "_cache_catalogo", None)
    if cache is None:
        cache = {}
        args._cache_catalogo = cache
    return cache


def _buscar_catalogo(args: argparse.Namespace, cliente: ClienteDeezer, tipo: str, item_id: str):
    """Faixa/álbum/playlist do cache de planejamento ou da API."""
    cache = _cache_catalogo(args)
    chave = (tipo, item_id)
    if chave in cache:
        valor = cache[chave]
        if isinstance(valor, Exception):
            raise valor
        return valor
    if tipo == "track":
        valor = cliente.faixa(item_id)
    elif tipo == "album":
        valor = cliente.album(item_id)
    else:
        valor = cliente.playlist(item_id)
    # Grava p/ painel e download reaproveitarem a mesma busca
    # (painel de conteúdo busca antes; sem isto buscava 2x).
    cache[chave] = valor
    return valor


def _prefetch_alvos(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    alvos: list[str],
) -> None:
    """Planeja alvos em paralelo: resolve e busca metadados de uma vez.

    Só metadados (faixa/álbum/playlist); o download continua no pool
    com ``max_workers`` por plano, na ordem pedida. Erro de um alvo
    fica guardado e é levantado no seu turno (não derruba os demais).
    """
    refs: list[Referencia] = []
    for alvo in alvos:
        try:
            refs.append(resolver_referencia(alvo, proxy=settings.proxy))
        except DeezerUltraError:
            continue  # o loop principal reporta no turno do alvo
    pedidos = list(
        dict.fromkeys(
            (ref.tipo, ref.track_id or ref.id) for ref in refs if ref.tipo in ("track", "album", "playlist")
        )
    )
    if len(pedidos) < 2:
        return
    cache = _cache_catalogo(args)

    def buscar(pedido: tuple[str, str]) -> tuple[tuple[str, str], object]:
        tipo, item_id = pedido
        try:
            if tipo == "track":
                return pedido, cliente.faixa(item_id)
            if tipo == "album":
                return pedido, cliente.album(item_id)
            return pedido, cliente.playlist(item_id)
        except Exception as exc:  # guardado p/ o turno do alvo
            return pedido, exc

    for pedido, valor in _paralelo_limite(pedidos, buscar, settings.max_workers):
        cache.setdefault(pedido, valor)


def _duracao_texto(segundos: float | None) -> str:
    if not segundos:
        return ""
    total = int(round(segundos))
    horas, resto = divmod(total, 3600)
    minutos, segs = divmod(resto, 60)
    return f"{horas}:{minutos:02d}:{segs:02d}" if horas else f"{minutos}:{segs:02d}"


def _ano_texto(ano: int | None, data: str = "") -> str:
    if ano:
        return str(ano)
    trecho = (data or "")[:4]
    return trecho if trecho.isdigit() else ""


def _pares_conteudo(
    args: argparse.Namespace, cliente: ClienteDeezer, ref: Referencia
) -> tuple[Referencia, list[tuple[str, str]]]:
    """Conteúdo do painel inicial, igual qobuz/tidal.

    Busca o item antes do painel (cache reaproveitado no download)
    e devolve só campos reais, sem vazio. ID pelado resolve o tipo
    pela primeira busca que responder, mesma ordem do download.
    Falha levanta: painel só com ID é enganoso, o erro sai normal.
    """
    tipos = (
        [ref.tipo]
        if ref.tipo in ("track", "album", "playlist", "artist")
        else [
            "track",
            "album",
            "playlist",
            "artist",
        ]
    )
    ultimo: Exception | None = None
    for tipo in tipos:
        try:
            if tipo == "artist":
                bruto = cliente.artista(ref.id)
                nome = str(bruto.get("name") or "")
                if not nome:
                    raise DeezerUltraError(f"artista {ref.id}: catálogo não devolveu o nome")
                pares_artista = [("Nome", nome)]
                lancamentos = bruto.get("nb_album")
                if lancamentos:
                    pares_artista.append(("Lançamentos", str(lancamentos)))
                return Referencia(tipo="artist", id=ref.id), pares_artista
            item = _buscar_catalogo(args, cliente, tipo, ref.track_id or ref.id)
        except Exception as exc:  # ID pelado tenta o próximo tipo
            ultimo = exc
            if ref.tipo:
                raise
            continue
        pares: list[tuple[str, str]] = []

        def juntar(rotulo: str, valor: object, destino: list = pares) -> None:
            texto = str(valor or "").strip()
            if texto:
                destino.append((rotulo, texto))

        if tipo == "album":
            juntar("Título", item.titulo)
            juntar("Artista", item.artista)
            juntar("Tipo", {"album": "Álbum", "ep": "EP", "single": "Single"}.get(item.record_type, ""))
            juntar("Ano", _ano_texto(item.ano, item.data))
            juntar("Gravadora", item.gravadora)
            juntar("Gênero", item.genero or ", ".join(item.generos))
            total = item.total_faixas or len(item.faixas)
            discos = max((f.total_discos or 1) for f in item.faixas) if item.faixas else 1
            juntar("Faixas", f"{total} · {discos} discos" if total and discos > 1 else total or "")
            duracao = item.duracao_segundos or sum(f.duracao_segundos or 0 for f in item.faixas)
            juntar("Duração", _duracao_texto(duracao))
        elif tipo == "track":
            juntar("Título", item.titulo)
            juntar("Artista", item.artista)
            juntar("Álbum", item.album)
            if item.numero:
                juntar(
                    "Faixa",
                    f"{item.numero} de {item.total_faixas}" if item.total_faixas else item.numero,
                )
            juntar("Ano", _ano_texto(item.ano, item.data))
            juntar("Duração", _duracao_texto(item.duracao_segundos))
            juntar("Gênero", item.genero or ", ".join(item.generos))
            juntar("Gravadora", item.gravadora)
            juntar("ISRC", item.isrc)
        else:  # playlist
            juntar("Título", item.titulo)
            juntar("Criador", item.curador)
            juntar("Faixas", item.total_faixas or len(item.faixas) or "")
            juntar("Duração", _duracao_texto(sum(f.duracao_segundos or 0 for f in item.faixas)))
        return Referencia(tipo=tipo, id=ref.id, track_id=ref.track_id), pares
    raise DeezerUltraError(f"ID {ref.id} não encontrado no catálogo") from ultimo


def _baixar_ref(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    if settings.albums_only and ref.tipo == "track":
        raise DeezerUltraError("albums_only ligado: faixa avulsa recusada (baixe o álbum inteiro)")
    if ref.tipo == "artist":
        return _baixar_artista(args, settings, cliente, ref)
    if ref.tipo == "playlist":
        playlist = _buscar_catalogo(args, cliente, "playlist", ref.id)
        if getattr(args, "playlist_as_albums", False) or settings.playlist_as_albums:
            albuns = sorted({f.album_id for f in playlist.faixas if f.album_id})
            # Planejamento paralelo: álbuns buscados de uma vez,
            # downloads na ordem com o pool de cada plano.
            _prefetch_alvos(
                args,
                settings,
                cliente,
                [f"https://www.deezer.com/album/{album_id}" for album_id in albuns],
            )
            codigo = 0
            filtrado = False
            for album_id in albuns:
                codigo_album = _baixar_ref(args, settings, cliente, Referencia(tipo="album", id=album_id))
                if codigo_album == 3:
                    filtrado = True
                else:
                    codigo |= codigo_album
            # 3 só se TODOS filtrados; sucesso/erro real vence.
            return codigo if codigo else (3 if filtrado and albuns else 0)
        faixas = _filtrar_blacklist(args, settings, playlist.faixas)
        if settings.since_date or settings.before_date:
            # A resposta resumida da playlist não traz a data:
            # enriquece quem não tem pela faixa do catálogo antes de
            # filtrar (devin PR #10), em paralelo com limite.
            sem_data = [f for f in faixas if not f.data and not f.ano]
            if sem_data:

                def _enriquecer(faixa):
                    try:
                        completa = cliente.faixa(faixa.id)
                        faixa.data, faixa.ano = completa.data, completa.ano
                    except Exception:
                        pass  # sem prova, o filtro corta e avisa
                    return faixa

                _paralelo_limite(sem_data, _enriquecer, settings.max_workers)
            antes = len(faixas)
            faixas = [f for f in faixas if _data_no_intervalo(f.data, f.ano, settings)]
            if len(faixas) < antes:
                print(f"playlist: {antes - len(faixas)} faixa(s) fora do intervalo de datas")
        if not faixas:
            print(f"playlist {playlist.titulo}: nada a baixar após os filtros")
            # Bloqueio total é decisão permanente (0); filtro de
            # data é temporário, a fila mantém o link (3).
            return 3 if (settings.since_date or settings.before_date) else 0
        plano = planejar_playlist(settings, cliente, playlist.titulo, faixas)
        return _executar_plano(
            args,
            settings,
            cliente,
            plano,
            titulo="Playlist",
            subtitulo=playlist.titulo,
            capa_url=playlist.capa_url,
            playlist=True,
            contexto=f"playlist-id:{playlist.id}:{playlist.titulo}",
        )
    if ref.tipo == "track" or ref.track_id:
        faixa = _buscar_catalogo(args, cliente, "track", ref.track_id or ref.id)
        if not _data_no_intervalo(faixa.data, faixa.ano, settings):
            print(f"faixa fora do intervalo de datas ({faixa.data or 'sem data'}); nada a baixar")
            return 3  # filtrado: fila mantém o link
        if settings.filter_label and not faixa.gravadora and faixa.album_id:
            try:
                faixa.gravadora = cliente.album_info(faixa.album_id).gravadora
            except Exception:
                pass
        if not _gravadora_confere(faixa.gravadora, settings):
            print(f"faixa fora da gravadora {settings.filter_label}; nada a baixar")
            return 3  # filtrado: fila mantém o link
        if not _filtrar_blacklist(args, settings, [faixa]):
            return 0
        # Faixa avulsa: pedido parcial, não desmembra álbum etiquetado.
        plano = planejar_album(settings, cliente, [faixa], completo=False)
        return _executar_plano(
            args,
            settings,
            cliente,
            plano,
            titulo="Faixa",
            subtitulo=f"{faixa.artista} -- {faixa.titulo}",
            capa_url=faixa.capa_url,
            contexto=f"track:{faixa.id}",
        )
    if ref.tipo == "album":
        album = _buscar_catalogo(args, cliente, "album", ref.id)
        if not _data_no_intervalo(album.data, album.ano, settings):
            print(f"álbum fora do intervalo de datas ({album.data or 'sem data'}); nada a baixar")
            return 3  # filtrado: fila mantém o link
        if not _gravadora_confere(album.gravadora, settings):
            print(f"álbum fora da gravadora {settings.filter_label}; nada a baixar")
            return 3  # filtrado: fila mantém o link
        if settings.eps and album.record_type and album.record_type != "ep":
            print(f"--eps: {album.titulo} é {album.record_type}, não EP; nada a baixar")
            return 3  # filtrado: fila mantém o link
        if not album.faixas:
            raise DeezerUltraError(f"álbum {ref.id} sem faixas na resposta da Deezer")
        faixas_album = _filtrar_blacklist(args, settings, album.faixas)
        if not faixas_album:
            print(f"álbum {album.titulo}: todas as faixas na blacklist; nada a baixar")
            return 0
        plano = planejar_album(
            settings, cliente, faixas_album, completo=len(faixas_album) == len(album.faixas)
        )
        plano.ordem_completa = True  # álbum inteiro substitui a ordem
        return _executar_plano(
            args,
            settings,
            cliente,
            plano,
            titulo="Álbum",
            subtitulo=f"{album.artista} -- {album.titulo}",
            capa_url=album.capa_url,
            contexto=f"album:{album.id}",
        )
    # ID pelado: tenta faixa, álbum, playlist e artista, nessa ordem.
    ultimo: Exception | None = None
    for tipo in ("track", "album", "playlist", "artist"):
        try:
            return _baixar_ref(args, settings, cliente, Referencia(tipo=tipo, id=ref.id))
        except DeezerUltraError as exc:
            ultimo = exc
    raise DeezerUltraError(f"ID {ref.id} não encontrado no catálogo público") from ultimo


def _normalizar_texto(texto: str) -> str:
    import unicodedata

    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return " ".join("".join(c for c in sem_acento if not unicodedata.combining(c)).lower().split())


def _data_no_intervalo(data: str, ano: int | None, settings: settings_mod.Settings) -> bool:
    """``--since``/``--before`` inclusivos; sem data, fora do filtro.

    Ano pelado em ``--since 2020`` vale 2020-01-01 e em
    ``--before 2020`` vale o ano inteiro (2020-12-31), igual ao
    qobuz. Lançamento sem data não prova estar no intervalo: pula
    (o chamador avisa a contagem, nunca em silêncio).
    """
    desde = settings.since_date
    ate = settings.before_date
    if not desde and not ate:
        return True
    valor = (data or "")[:10] or (f"{ano}-01-01" if ano else "")
    if not valor:
        return False
    if desde and valor < (desde if len(desde) > 4 else f"{desde}-01-01"):
        return False
    if ate and valor > (ate if len(ate) > 4 else f"{ate}-12-31"):
        return False
    return True


def _gravadora_confere(gravadora: str, settings: settings_mod.Settings) -> bool:
    """``--filter-label`` por nome (sem caixa/acento); vazio não confere."""
    alvo = _normalizar_texto(settings.filter_label)
    if not alvo:
        return True
    return bool(gravadora) and _normalizar_texto(gravadora) == alvo


def _filtrar_discografia(albuns: list, settings: settings_mod.Settings, nome_artista: str) -> list:
    """Filtros da discografia: eps, datas, gravadora e smart.

    Smart (``--smart-discography``/config): tira tributo/cover/
    karaoke pelo título, lançamento de outro artista (feature) e
    duplicado de mesmo título+ano (fica o de mais faixas). Cada
    filtro que corta avisa uma linha concisa com a contagem.
    """
    total = len(albuns)

    def _cortar(mantidos: list, motivo: str) -> list:
        cortados = total - len(mantidos)
        if cortados:
            print(f"discografia: {cortados} lançamento(s) fora ({motivo})")
        return mantidos

    if settings.eps:
        albuns = _cortar([a for a in albuns if a.record_type == "ep"], "--eps: só EPs")
        total = len(albuns)
    if settings.albums_only:
        albuns = _cortar(
            [a for a in albuns if a.record_type in ("album", "compilation", "")],
            "albums_only: só álbuns",
        )
        total = len(albuns)
    if settings.since_date or settings.before_date:
        albuns = _cortar(
            [a for a in albuns if _data_no_intervalo(a.data, a.ano, settings)],
            f"fora de {settings.since_date or '...'} a {settings.before_date or '...'}",
        )
        total = len(albuns)
    if settings.filter_label:
        albuns = _cortar(
            [a for a in albuns if _gravadora_confere(a.gravadora, settings)],
            f"gravadora != {settings.filter_label}",
        )
        total = len(albuns)
    if settings.smart_discography:
        spam = ("tribute", "tributo", "karaoke", "cover version", "made famous", "in the style of")
        artista_norm = _normalizar_texto(nome_artista)
        mantidos = []
        vistos: dict[tuple[str, int | None], ResultadoBusca] = {}
        for album in albuns:
            titulo_norm = _normalizar_texto(album.titulo)
            if any(palavra in titulo_norm for palavra in spam):
                continue
            if album.artista and _normalizar_texto(album.artista) != artista_norm:
                continue  # feature em lançamento de outro artista
            chave = (titulo_norm, album.ano)
            anterior = vistos.get(chave)
            if anterior is None:
                vistos[chave] = album
                mantidos.append(album)
            elif (album.total_faixas or 0) > (anterior.total_faixas or 0):
                mantidos[mantidos.index(anterior)] = album
                vistos[chave] = album
        albuns = _cortar(mantidos, "smart-discography: tributo/feature/duplicado")
    return albuns


def _baixar_artista(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    bruto = cliente.artista(ref.id)
    nome = str(bruto.get("name") or "")
    if not nome:
        raise DeezerUltraError(f"artista {ref.id}: catálogo não devolveu o nome")
    # Teto da discografia = default_limit do config (500), não 100
    # fixo: artista com mais de 100 lançamentos perdia o resto em
    # silêncio. A API pagina por dentro (cliente.artista_albuns).
    albuns = cliente.artista_albuns(ref.id, max(1, int(settings.default_limit or 500)))
    if settings.filter_label and albuns and not any(a.gravadora for a in albuns):
        # A listagem do artista nem sempre traz a gravadora: enriquece
        # uma vez por álbum pela API pública, sem inventar valor.
        for album in albuns:
            try:
                album.gravadora = cliente.album_info(album.id).gravadora
            except Exception:
                pass  # sem prova, o filtro corta e avisa a contagem
    albuns = _filtrar_discografia(albuns, settings, nome)
    palavras = _palavras_blacklist(args, settings)
    if palavras:
        mantidos = []
        for resultado in albuns:
            palavra = selecao_mod.na_blacklist(resultado.titulo, palavras)
            if palavra:
                if not atalho_mod.ativo():
                    print(f"Pulado (blacklist '{palavra}'): {resultado.titulo}")
            else:
                mantidos.append(resultado)
        albuns = mantidos
    if not albuns:
        raise DeezerUltraError(f"nenhum lançamento de {nome} após os filtros da discografia")
    print(f"Artista: {nome} -- {len(albuns)} álbum(ns)")
    _prefetch_alvos(
        args,
        settings,
        cliente,
        [f"https://www.deezer.com/album/{resultado.id}" for resultado in albuns],
    )
    codigo = 0
    for resultado in albuns:
        codigo |= _baixar_ref(args, settings, cliente, Referencia(tipo="album", id=resultado.id))
    return codigo


def _cmd_dl(
    args: argparse.Namespace,
    alvos: list[str] | None = None,
    codigos_por_alvo: dict[str, int] | None = None,
) -> int:
    dry_run = bool(getattr(args, "dry_run", False))

    def _registrar_item_fila(item: dict[str, object] | None, codigo_item: int) -> None:
        # @fila registra igual a `fila baixar`; dry-run não grava e
        # item legado em memória (sem caminho) não tem onde gravar.
        # Código 3 = filtrado (data/gravadora/eps): não baixou, o
        # link fica pendente p/ baixar sem o filtro (devin PR #10).
        if codigo_item == 3:
            return
        if item is None or dry_run or getattr(args, "tag_only", False) or not item.get("caminho"):
            return
        if codigo_item == 0:
            try:
                os.remove(str(item["caminho"]))
            except OSError:
                pass
        else:
            _mover_item_fila(item, "falhou", erro="download não concluído; rode dzdl fila retry")

    brutos = alvos if alvos is not None else args.alvos
    # (alvo, perfil, item): alvo direto usa o perfil do comando; item
    # de @fila usa o perfil gravado nele e carrega o próprio item p/
    # o resultado atualizar o estado no disco, igual a `fila baixar`
    # (review devin: sucesso saía da fila, falha virava .falhou).
    alvos_perfil: list[tuple[str, str, dict[str, object] | None]] = [
        (b, getattr(args, "perfil", "") or "", None) for b in brutos if b != "@fila"
    ]
    if "@fila" in brutos:
        # Simulação não grava nada: nem a migração da fila antiga.
        for item in _itens_fila(migrar=not dry_run):
            if item["estado"] == "pendente" and item["programa"] == "deezer":
                alvos_perfil.append((str(item["link"]), str(item["perfil"] or ""), item))
    settings = _settings(args)
    _aplicar_flags(args, settings)
    ap = _apresentacao(settings)
    cliente = _cliente(args, settings)
    perfil_atual = getattr(args, "perfil", "") or ""
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if settings.preview and not atalho:
        print(
            "Aviso: a prévia oficial de 30s será salva com tags/capa. "
            "Confira os termos do Deezer para o uso que você fará dela; "
            "nesta rodada (--preview) só a prévia de 30s é baixada."
        )
    if len(alvos_perfil) > 1 and not getattr(args, "tag_only", False):
        diretos = [
            bruto for bruto, perfil, item_fila in alvos_perfil if item_fila is None and perfil == perfil_atual
        ]
        expandidos_prefetch: list[str] = []
        for bruto in diretos:
            try:
                expandidos_prefetch.extend(_expandir_alvos([bruto]))
            except (DeezerUltraError, OSError):
                continue
        if len(expandidos_prefetch) > 1:
            _prefetch_alvos(args, settings, cliente, expandidos_prefetch)
    codigo = 0
    filtrado = False
    baixou = False
    for bruto, perfil, item_fila in alvos_perfil:
        if perfil != perfil_atual:
            args_perfil = argparse.Namespace(**vars(args))
            args_perfil.perfil = perfil
            settings = _settings(args_perfil)
            _aplicar_flags(args, settings)
            ap = _apresentacao(settings)
            cliente = _cliente(args_perfil, settings)
            perfil_atual = perfil
        # Falha de um alvo (link inválido, lista @ ausente) é do item,
        # nunca do lote: a fila registra e os seguintes continuam.
        try:
            expandidos = _expandir_alvos([bruto])
        except (DeezerUltraError, OSError) as exc:
            print(f"[!] {bruto}: {exc}", file=sys.stderr)
            if codigos_por_alvo is not None:
                codigos_por_alvo[bruto] = 1
            _registrar_item_fila(item_fila, 1)
            codigo |= 1
            continue
        codigo_bruto = 0
        for alvo in expandidos:
            try:
                ref = resolver_referencia(alvo, proxy=settings.proxy)
            except DeezerUltraError as exc:
                print(f"[!] {alvo}: {exc}", file=sys.stderr)
                codigo_bruto |= 1
                continue
            if not atalho:
                aviso = verificar_espaco(settings)
                trabalhadores = trabalhadores_efetivos(settings, 2)
                modo = (
                    "Sequencial (1 worker)"
                    if trabalhadores <= 1
                    else f"Paralelo ({settings.max_workers} workers)"
                )
                if settings.lyrics:
                    provedores = settings.lyrics_providers or "provedores do núcleo"
                    sincronia = "sincronizada" if settings.synced_lyrics else "sem exigência de sincronia"
                    if settings.only_synced_lyrics:
                        sincronia = "só sincronizada"
                    letra = (
                        f"{provedores} · {sincronia} · {settings.lyrics_format}/{settings.lyrics_location}"
                    )
                else:
                    letra = "desligada"
                if settings.embed_art or settings.save_cover_file:
                    from deezer_dl.downloads.capa import ordem_fontes

                    rotulos = {"apple": "Apple HQ com prova", "deezer": "Deezer"}
                    capa = " → ".join(rotulos[f] for f in ordem_fontes(settings)) + " · uma vez por álbum"
                else:
                    capa = "desligada"
                # Conteúdo antes do painel, igual qobuz/tidal:
                # título/artista/ano/faixas/duração reais, nunca só
                # o ID. Falha de busca não emite painel enganoso;
                # o download tenta de novo e reporta o erro normal.
                try:
                    ref, pares = _pares_conteudo(args, cliente, ref)
                except Exception:
                    pares = []
                if pares:
                    pares += [
                        (
                            "Qualidade pedida",
                            f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})",
                        ),
                        ("Destino", destino_curto(settings.directory)),
                        ("Modo", modo),
                        ("Capa", capa),
                        ("Letra", letra),
                    ]
                    if aviso:
                        pares.append(("Espaço livre", aviso))
                    _emitir_linhas(
                        ap.painel(
                            {
                                "album": "ÁLBUM",
                                "track": "FAIXA",
                                "playlist": "PLAYLIST",
                                "artist": "ARTISTA",
                            }.get(ref.tipo, "DEEZER"),
                            pares=pares,
                        )
                    )
            if dry_run and not atalho:
                _emitir_linhas(
                    ap.texto(f"Simulação: {ref.tipo or 'id'} {ref.id} -- nada será baixado nem gravado")
                )
            try:
                if getattr(args, "tag_only", False):
                    codigo_alvo = _retag_ref(args, settings, cliente, ref)
                else:
                    codigo_alvo = _baixar_ref(args, settings, cliente, ref)
            except DeezerUltraError as exc:
                print(f"[!] {exc}", file=sys.stderr)
                codigo_alvo = 1
            if codigo_alvo == 3:
                codigo_bruto = 3 if codigo_bruto == 0 else codigo_bruto
            else:
                codigo_bruto |= codigo_alvo
        if codigos_por_alvo is not None:
            codigos_por_alvo[bruto] = codigo_bruto
        _registrar_item_fila(item_fila, codigo_bruto)
        if codigo_bruto == 3:
            filtrado = True
        else:
            codigo |= codigo_bruto
            baixou = baixou or codigo_bruto == 0
    # 3 = tudo filtrado, nada baixado (a fila mantém o link); com
    # download ou erro de verdade, o código real vence.
    return codigo if codigo else (3 if filtrado and not baixou else 0)


def _retag_ref(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    """--tag-only: metadados do catálogo nas tags do que já está no disco."""
    from deezer_dl.tags import escrita as tags_escrita

    if ref.tipo == "playlist":
        playlist = cliente.playlist(ref.id)
        faixas = playlist.faixas
        plano = planejar_playlist(settings, cliente, playlist.titulo, faixas)
    elif ref.tipo == "track" or ref.track_id:
        faixas = [cliente.faixa(ref.track_id or ref.id)]
        plano = planejar_album(settings, cliente, faixas, completo=False)
    else:
        faixas = cliente.album(ref.id).faixas
        plano = planejar_album(settings, cliente, faixas)
    # Busca somente leitura também nas variantes etiquetadas
    # ([FLAC 24／192]/mista): álbum baixado em qualidade 3 mora lá,
    # e procurar só na pasta sem etiqueta retagava zero arquivos
    # com sucesso (review devin PR #8). Identidade por DEEZER_ID na
    # variante; nome igual de outra faixa nunca é sobrescrito.
    achados, raizes = localizar_arquivos_existentes(settings, plano)
    alterados = 0
    for faixa in faixas:
        caminho = achados.get(faixa.id, "")
        if not caminho:
            continue
        from deezer_dl.downloads.downloader import ids_musicbrainz

        if tags_escrita.gravar(
            caminho,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real="",  # sem download: COMMENT real preservado
            dry_run=bool(getattr(args, "dry_run", False)),
            omitir=tags_escrita.toggles_ligados(settings),
            musicbrainz_ids=None if getattr(args, "dry_run", False) else ids_musicbrainz(settings, faixa),
        ):
            alterados += 1
    verbo = "seriam retagados" if getattr(args, "dry_run", False) else "retagado(s)"
    pastas = sorted(set(raizes.values())) or [plano.pasta]
    print(f"tag-only: {alterados} arquivo(s) {verbo} em {', '.join(pastas)}")
    return 0


def _perguntar_qualidade(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    """Qualidade no fim da seleção (``-sq``/config pula a pergunta).

    Sem TTY não pergunta: usa -q/config. Resposta: 0/1/2/3 ou ``p``
    para a prévia oficial; vazio mantém o configurado.
    """
    if getattr(args, "skip_quality", False) or settings.interactive_skip_quality:
        return
    if getattr(args, "quality", None) is not None or getattr(args, "preview", False):
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    print(
        "Qualidade: 0=MP3 128 · 1=MP3 320 · 2=FLAC · "
        f"3=FLAC Hi-Res (teto 24/192) · p=prévia 30s [atual: {QUALITY_NAMES[settings.quality]}]"
    )
    try:
        resposta = input("- ").strip().lower()
    except EOFError:
        return
    if resposta in ("0", "1", "2", "3"):
        settings.quality = int(resposta)
    elif resposta in ("p", "preview", "previa", "prévia"):
        settings.preview = True
    settings.validate()


def _eh_atalho(args: argparse.Namespace) -> bool:
    return atalho_mod.ativo() or bool(getattr(args, "atalho", False))


def _terminal_interativo() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _nome_resultado(item: ResultadoBusca) -> str:
    """``Título - Artista [E]`` (música-artista, sem caminho)."""
    from deezer_dl.cli.colecoes import nome_faixa

    return nome_faixa(item.titulo, item.artista, item.explicita)


def _menu_texto(titulo: str, opcoes: list[str]) -> int | None:
    """Menu numerado conciso; devolve o índice ou None (cancelar/EOF)."""
    print(titulo)
    for numero, opcao in enumerate(opcoes, 1):
        print(f"  [{numero}] {opcao}")
    print("  [0] Cancelar")
    while True:
        try:
            resposta = input(f"Escolha (0-{len(opcoes)}): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if resposta == "0":
            return None
        if resposta.isdigit() and 1 <= int(resposta) <= len(opcoes):
            return int(resposta) - 1
        print(f"[!] escolha entre 0 e {len(opcoes)}", file=sys.stderr)


def _favoritos_resultados(
    cliente: ClienteDeezer, subtipo: str, limite: int
) -> tuple[list[ResultadoBusca], str, str]:
    """Favoritos da conta como resultados do seletor (tipo, título)."""
    if subtipo == "track":
        resultados = [
            ResultadoBusca(
                id=faixa.id,
                tipo="track",
                titulo=faixa.titulo,
                artista=faixa.artista,
                artista_id=faixa.artista_id,
                album=faixa.album,
                album_id=faixa.album_id,
                duracao_segundos=faixa.duracao_segundos,
                ano=faixa.ano,
                data=faixa.data,
                explicita=faixa.explicita,
                capa_url=faixa.capa_url,
                link=faixa.link,
                isrc=faixa.isrc,
            )
            for faixa in cliente.favoritos_faixas(limite)
        ]
        return resultados, "track", "Favoritos: faixas"
    if subtipo == "album":
        return cliente.favoritos_albuns(limite), "album", "Favoritos: álbuns"
    if subtipo == "artist":
        return cliente.favoritos_artistas(limite), "artist", "Favoritos: artistas"
    return cliente.minhas_playlists(limite), "playlist", "Minhas playlists"


def _cmd_search(args: argparse.Namespace) -> int:
    """Busca interativa real (seletor do núcleo) com fallback textual.

    Sem termo e sem ``-t`` abre o menu dos irmãos (faixas/álbuns/
    artistas/playlists/favoritos; favoritos abre o submenu da conta).
    Com termo, ``-t`` manda (padrão track). No terminal: TUI
    tabela/cartão/compacto, seleção única/múltipla, drill-down
    artista→álbuns→faixas (e álbum/playlist→faixas), baixar ou
    enfileirar, paginação (``m``), histórico ↑↓ e qualidade no fim
    (``-sq`` pula). Sem TTY lista enriquecido; ``--interativo``
    força o seletor textual (a-Shell/pipe) e ``--listar`` só lista.
    ``--atalho`` não tem seleção possível: baixa o 1º resultado
    (ou enfileira com ``--enfileirar``), banner e resumo total.
    """
    from deezer_dl.cli import busca as busca_mod

    settings = _settings(args)
    _aplicar_flags(args, settings)
    cliente = _cliente(args, settings)
    pasta_config = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    termo = " ".join(getattr(args, "termo", []) or []).strip()
    tipo = getattr(args, "tipo", None) or getattr(args, "type", None)
    atalho = _eh_atalho(args)
    limite = max(1, int(getattr(args, "limite", 25) or 25))
    indice = max(0, int(getattr(args, "indice", 0) or 0))
    dry_run = bool(getattr(args, "dry_run", False))
    resultados: list[ResultadoBusca] | None = None
    titulo_lista = ""
    paginar_raiz: Callable[[Any], int] | None = None

    if atalho and not termo and tipo != "favorites":
        raise DeezerUltraError("uso: dzdl search --atalho <termo> [-t track|album|artist|playlist]")
    if tipo == "favorites" or (not termo and not tipo):
        # Menu tipo/favoritos igual qobuz/tidal. Sem terminal (e sem
        # --interativo textual) não há menu: uso claro, sem travar.
        if tipo != "favorites":
            if not (_terminal_interativo() or getattr(args, "interativo", False)):
                raise DeezerUltraError(
                    "uso: dzdl search <termo> [-t track|album|artist|playlist] "
                    "(sem termo, o menu pede terminal ou --interativo)"
                )
            escolha = _menu_texto("O que buscar?", ["Faixas", "Álbuns", "Artistas", "Playlists", "Favoritos"])
            if escolha is None:
                return 0
            tipo = ["track", "album", "artist", "playlist", "favorites"][escolha]
        if tipo == "favorites":
            if atalho:
                subtipo = "track"
            else:
                if not (_terminal_interativo() or getattr(args, "interativo", False)):
                    raise DeezerUltraError("favoritos pedem terminal ou --interativo p/ escolher o tipo")
                escolha_fav = _menu_texto(
                    "Quais favoritos?",
                    ["Faixas", "Álbuns", "Artistas", "Minhas playlists"],
                )
                if escolha_fav is None:
                    return 0
                subtipo = ["track", "album", "artist", "playlist"][escolha_fav]
            resultados, tipo, titulo_lista = _favoritos_resultados(cliente, subtipo, limite)
            termo = titulo_lista
    if resultados is None:
        tipo = tipo or "track"
        if not termo:
            if not (busca_mod.eh_interativo() or getattr(args, "interativo", False)):
                raise DeezerUltraError("uso: dzdl search <termo> [-t track|album|artist|playlist]")
            termo = busca_mod.perguntar_termo(
                tipo, busca_mod.carregar_historico(pasta_config), settings.accent_color
            )
            if not termo:
                return 0
        if not dry_run and not atalho:
            # Simulação/Atalho não gravam nada: nem o termo no
            # histórico (review devin PR #7).
            busca_mod.salvar_historico(pasta_config, termo)
        resultados = cliente.buscar(termo, tipo, limite, indice=indice)
        titulo_lista = f"Busca: {termo}"

        def paginar_raiz(estado: Any, _termo: str = termo, _tipo: str = tipo) -> int:
            novos = cliente.buscar(_termo, _tipo, limite, indice=indice + len(estado.itens))
            return estado.acrescentar(novos)

    if not resultados:
        if atalho:
            atalho_mod.registrar_aviso(termo, "nada encontrado")
            return 1
        print(f"search: nada encontrado para {termo!r} ({tipo})")
        return 1
    if atalho:
        item = resultados[0]
        if getattr(args, "listar", False):
            # --listar é somente leitura também no Atalho: não baixa
            # nem enfileira (review devin PR #21).
            atalho_mod.registrar_aviso(
                _nome_resultado(item),
                f"listar: {len(resultados)} resultado(s); nada baixado",
            )
            return 0
        for atributo in ("tag_only", "no_sentinel", "atalho_json"):
            if not hasattr(args, atributo):
                setattr(args, atributo, False)
        if getattr(args, "enfileirar", False):
            link = item.link or f"https://www.deezer.com/{item.tipo}/{item.id}"
            if dry_run:
                atalho_mod.registrar_aviso(_nome_resultado(item), "dry-run: iria p/ a fila")
                return 0
            _gravar_item_deezer(link, perfil=getattr(args, "perfil", "") or "", nome=item.rotulo())
            atalho_mod.registrar_aviso(_nome_resultado(item), "na fila")
            return 0
        try:
            return _baixar_ref(args, settings, cliente, Referencia(tipo=item.tipo, id=item.id))
        except DeezerUltraError as exc:
            atalho_mod.registrar_aviso(_nome_resultado(item), f"falha: {exc}")
            return 1
    tipo = tipo or "track"
    layout = getattr(args, "interactive_layout", "") or settings.interactive_layout
    if layout == "auto" and settings.ui_density == "compact":
        layout = "compacto"  # --ui compact: seletor compacto (fatia 1)
    interativo = bool(getattr(args, "interativo", False)) or (
        busca_mod.eh_interativo() and not getattr(args, "listar", False)
    )
    if not interativo:
        estado_lista = busca_mod.EstadoBusca(itens=resultados, titulo=titulo_lista, tipo=tipo)
        if getattr(args, "sort_date", False) or settings.interactive_sort_date:
            estado_lista.ordenar_data()
        for linha in busca_mod.renderizar(
            estado_lista, largura=busca_mod.largura_terminal(), preferencia=layout, janela=limite
        ):
            print(linha)
        print("Baixar: dzdl dl <ID> [--preview] · interativo: dzdl search <termo> --interativo")
        return 0

    multiplo = bool(getattr(args, "multiplo", False))
    # Pilha de drill-down: (estado, buscador de próxima página|None)
    pilha: list[tuple[busca_mod.EstadoBusca, Callable[[busca_mod.EstadoBusca], int] | None]] = []

    def estado_raiz() -> busca_mod.EstadoBusca:
        estado = busca_mod.EstadoBusca(
            itens=list(resultados), titulo=titulo_lista, tipo=tipo, multiplo=multiplo
        )
        if getattr(args, "sort_date", False) or settings.interactive_sort_date:
            estado.ordenar_data()
        return estado

    pilha.append((estado_raiz(), paginar_raiz))
    while pilha:
        estado, paginar = pilha[-1]
        acao, selecionados = busca_mod.selecionar(
            estado,
            preferencia=layout,
            accent=settings.accent_color,
            forcar_textual=bool(getattr(args, "interativo", False)) and not busca_mod.eh_interativo(),
        )
        if acao == "sair":
            return 0
        if acao == "voltar":
            pilha.pop()
            continue
        if acao == "mais":
            if paginar is None or not paginar(estado):
                print("search: sem mais resultados")
            continue
        if acao == "abrir" and selecionados:
            alvo = selecionados[0]
            if alvo.tipo == "artist":
                albuns = cliente.artista_albuns(alvo.id, limite)
                for album in albuns:
                    if not album.artista:
                        album.artista = alvo.titulo
                artista_id = alvo.id

                def paginar_albuns(est: busca_mod.EstadoBusca, aid: str = artista_id) -> int:
                    return est.acrescentar(cliente.artista_albuns(aid, limite, indice=len(est.itens)))

                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=albuns,
                            titulo=f"Álbuns de {alvo.titulo}",
                            tipo="album",
                            multiplo=multiplo,
                        ),
                        paginar_albuns,
                    )
                )
            elif alvo.tipo == "album":
                faixas = cliente.album_faixas(alvo.id)
                for faixa in faixas:
                    faixa.album = faixa.album or alvo.titulo
                    faixa.album_id = faixa.album_id or alvo.id
                    faixa.artista = faixa.artista or alvo.artista
                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=faixas,
                            titulo=f"{alvo.rotulo()} — faixas",
                            tipo="track",
                            multiplo=True,
                        ),
                        None,
                    )
                )
            elif alvo.tipo == "playlist":
                faixas = cliente.playlist_faixas(alvo.id)
                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=faixas,
                            titulo=f"{alvo.titulo} — faixas",
                            tipo="track",
                            multiplo=True,
                        ),
                        None,
                    )
                )
            else:
                print("search: faixa não abre; Enter baixa, f enfileira")
            continue
        if acao in ("baixar", "enfileirar") and selecionados:
            if getattr(args, "enfileirar", False):
                acao = "enfileirar"
            if acao == "enfileirar":
                for item in selecionados:
                    link = item.link or f"https://www.deezer.com/{item.tipo}/{item.id}"
                    if dry_run:
                        print(
                            f"[dry-run] fila: seria adicionado "
                            f"[ DEEZER · {item.tipo.upper()} ] {_nome_resultado(item)}"
                        )
                        continue
                    _gravar_item_deezer(link, perfil=getattr(args, "perfil", "") or "", nome=item.rotulo())
                    print(f"fila: adicionado [ DEEZER · {item.tipo.upper()} ] {_nome_resultado(item)}")
                return 0
            _perguntar_qualidade(args, settings)
            for atributo in ("tag_only", "no_sentinel", "atalho", "atalho_json"):
                if not hasattr(args, atributo):
                    setattr(args, atributo, False)
            codigo = 0
            total_sel = len(selecionados)
            for posicao, item in enumerate(selecionados, 1):
                from deezer_dl.cli.colecoes import indice_texto

                print(f"{indice_texto(posicao, total_sel)} Baixando: {_nome_resultado(item)}")
                try:
                    codigo |= _baixar_ref(args, settings, cliente, Referencia(tipo=item.tipo, id=item.id))
                except DeezerUltraError as exc:
                    print(f"[!] {exc}", file=sys.stderr)
                    codigo |= 1
            return codigo
    return 0


def _cmd_lucky(args: argparse.Namespace) -> int:
    """Baixa os N primeiros resultados (``-n``), igual aos irmãos.

    Antes baixava o N-ésimo. ``-n`` mínimo 1 (parser), teto de 100
    com aviso; menos resultados que N baixa os que há e avisa. Um
    item que falha não aborta os outros.
    """
    from deezer_dl.cli.colecoes import indice_texto

    settings = _settings(args)
    _aplicar_flags(args, settings)
    termo = " ".join(args.termo)
    tipo = getattr(args, "tipo", None) or getattr(args, "type", "track") or "track"
    numero = int(getattr(args, "number", 1) or 1)
    atalho = _eh_atalho(args)
    if numero > 100:
        if atalho:
            atalho_mod.registrar_aviso(termo, f"-n {numero} acima do teto de 100; baixando 100")
        else:
            print(f"lucky: -n {numero} acima do teto de 100; baixando os 100 primeiros")
        numero = 100
    cliente = _cliente(args, settings)
    resultados = cliente.buscar(termo, tipo, numero)
    if not resultados:
        if atalho:
            atalho_mod.registrar_aviso(termo, "nada encontrado")
            return 1
        raise DeezerUltraError(f"lucky: nada encontrado para {termo!r} ({tipo})")
    escolhidos = resultados[:numero]
    if len(escolhidos) < numero:
        if atalho:
            atalho_mod.registrar_aviso(termo, f"só {len(escolhidos)} resultado(s)")
        else:
            print(f"lucky: só {len(escolhidos)} resultado(s) p/ {termo!r} ({tipo})")
    for atributo in ("tag_only", "no_sentinel", "atalho_json"):
        if not hasattr(args, atributo):
            setattr(args, atributo, False)
    codigo = 0
    for posicao, item in enumerate(escolhidos, 1):
        if not atalho:
            print(f"{indice_texto(posicao, len(escolhidos))} {_nome_resultado(item)}")
        try:
            codigo |= _baixar_ref(args, settings, cliente, Referencia(tipo=tipo, id=item.id))
        except DeezerUltraError as exc:
            if atalho:
                atalho_mod.registrar_aviso(_nome_resultado(item), f"falha: {exc}")
            else:
                print(f"[!] {_nome_resultado(item)}: {exc}", file=sys.stderr)
            codigo |= 1
    return codigo


def _cmd_retry(args: argparse.Namespace) -> int:
    """Retoma os .missing.txt na pasta da sentinela, do jeito original.

    Destino é a pasta onde a sentinela mora (não o padrão atual do
    perfil), o modo --preview gravado na sentinela vale de novo, a
    posição/nome de cada faixa é o do lote original e o M3U é
    regenerado da ordem completa. Sentinela antiga, sem metadados,
    retoma na mesma pasta com o preview do perfil/flag.
    """
    import dataclasses

    settings = _settings(args)
    _aplicar_flags(args, settings)
    raiz = os.path.expanduser(getattr(args, "pasta", "") or settings.directory)
    grupos: list[dict[str, object]] = []
    if os.path.isdir(raiz):
        for pasta, _sub, arquivos in os.walk(raiz):
            for nome in sorted(arquivos):
                if not nome.endswith(".missing.txt"):
                    continue
                contexto = ""
                preview: bool | None = None
                ordem: list[tuple[str, str, str, str]] = []
                ids: list[str] = []
                with open(os.path.join(pasta, nome), encoding="utf-8", errors="replace") as fh:
                    for linha in fh:
                        linha = linha.strip()
                        if linha.startswith("#contexto:"):
                            contexto = linha[len("#contexto:") :]
                        elif linha.startswith("#preview:"):
                            preview = linha[len("#preview:") :] == "1"
                        elif linha.startswith("#faixa:"):
                            partes = linha[len("#faixa:") :].split("|", 3)
                            if len(partes) == 3 and partes[0]:
                                partes = [partes[0], partes[1], "", partes[2]]
                            if len(partes) == 4 and partes[0]:
                                ordem.append((partes[0], partes[1], partes[2], partes[3]))
                        elif eh_id(linha):
                            ids.append(linha)
                if ids:
                    grupos.append(
                        {
                            "pasta": pasta,
                            "contexto": contexto,
                            "preview": preview,
                            "ordem": ordem,
                            "ids": ids,
                        }
                    )
    if not grupos:
        args.comando = "retry"
        return _cmd_local(args)
    for atributo in ("tag_only", "no_sentinel", "playlist_as_albums", "no_m3u", "dry_run"):
        if not hasattr(args, atributo):
            setattr(args, atributo, False)
    cliente = _cliente(args, settings)
    codigo = 0
    for grupo in grupos:
        pasta = str(grupo["pasta"])
        contexto = str(grupo["contexto"])
        ordem_bruta = grupo["ordem"]
        ordem_grupo: list[tuple[str, str, str, str]] = (
            list(ordem_bruta) if isinstance(ordem_bruta, list) else []
        )
        ids_brutos = grupo["ids"]
        ids_grupo: list[str] = list(ids_brutos) if isinstance(ids_brutos, list) else []
        por_id = {fid: (numero, total, nome) for fid, numero, total, nome in ordem_grupo}
        settings_grupo = settings
        if grupo["preview"] is not None and not getattr(args, "preview", False):
            settings_grupo = dataclasses.replace(settings, preview=bool(grupo["preview"]))
        faixas: list[Faixa] = []
        destinos: dict[int, str] = {}

        def _faixa_retry(fid: str) -> Faixa | Exception:
            try:
                return cliente.faixa(fid)
            except DeezerUltraError as exc:
                return exc

        # Planejamento do retry em paralelo (ordem da sentinela fica).
        buscadas = _paralelo_limite(ids_grupo, _faixa_retry, settings.max_workers)
        for fid, buscada in zip(ids_grupo, buscadas, strict=True):
            if isinstance(buscada, Exception):
                print(f"[!] retry {fid}: {buscada}", file=sys.stderr)
                codigo |= 1
                continue
            faixa = buscada
            if not _filtrar_blacklist(args, settings, [faixa]):
                continue  # blacklist: não baixa; continua pendente na sentinela
            numero, total, nome = por_id.get(fid, ("", "", ""))
            if numero.isdigit():
                faixa.numero = int(numero)
            if total.isdigit():
                # Total original do lote; sem ele, o da API (pode ser
                # desconhecido) -- nunca o tamanho do subconjunto.
                faixa.total_faixas = int(total)
            if nome:
                destinos[len(faixas)] = os.path.join(pasta, nome)
            faixas.append(faixa)
        if not faixas:
            continue
        m3u_ordem = [nome for _fid, _numero, _total, nome in ordem_grupo]
        if not m3u_ordem:
            m3u_existente = os.path.join(pasta, "playlist.m3u")
            if os.path.isfile(m3u_existente):
                with open(m3u_existente, encoding="utf-8", errors="replace") as fh:
                    m3u_ordem = [linha.strip() for linha in fh if linha.strip() and not linha.startswith("#")]
        eh_playlist = contexto.startswith(("playlist:", "playlist-id:")) or (
            not contexto and os.path.isfile(os.path.join(pasta, "playlist.m3u"))
        )
        plano = PlanoLote(
            faixas=faixas,
            pasta=pasta,
            qualidades={f.id: "MP3 prévia 30s" if settings_grupo.preview else "" for f in faixas},
            destinos=destinos,
            m3u_ordem=m3u_ordem,
            contexto=contexto,
            preview=settings_grupo.preview,
            ordem_completa=False,
            # Retry mora na pasta da sentinela (playlist ou álbum,
            # onde ela estiver): nunca renomeia p/ pasta de álbum
            # com etiqueta, mesmo recuperando faixa com quality=3
            # (review devin PR #8).
            tipo_destino="retry",
        )
        if contexto.startswith("playlist-id:"):
            subtitulo = contexto.split(":", 2)[2] if contexto.count(":") >= 2 else pasta
        elif ":" in contexto:
            subtitulo = contexto.split(":", 1)[1]
        else:
            subtitulo = pasta
        codigo |= _executar_plano(
            args,
            settings_grupo,
            cliente,
            plano,
            titulo="Retry",
            subtitulo=subtitulo,
            playlist=eh_playlist,
            contexto=contexto,
            capa_url="" if eh_playlist else (faixas[0].capa_url if faixas else ""),
        )
    return codigo


def _cmd_login(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if getattr(args, "status", False):
        return _cmd_auth(args)
    navegador = "auto"
    if getattr(args, "browser", ""):
        metodo = "browser"
        navegador = str(args.browser)
    elif getattr(args, "from_browser", ""):
        metodo = "from-browser"
        navegador = str(args.from_browser)
    elif getattr(args, "web", False):
        metodo = "web"
    elif getattr(args, "token", False):
        metodo = "token"
    elif getattr(args, "oauth", False):
        metodo = "oauth"
    else:
        metodo = "arl"
    _guardou, app_id = login_mod.executar_login(
        _pasta_perfil(args),
        accent=settings.accent_color,
        app_id_atual=settings.app_id,
        metodo=metodo,
        navegador=navegador,
        porta=int(getattr(args, "port", 11113) or 11113),
        abrir_navegador=not getattr(args, "no_browser", False),
    )
    if app_id and app_id != settings.app_id:
        settings.app_id = app_id
        settings_mod.salvar(settings, _pasta_perfil(args))
    return 0


def _estado_conta_atualizado(
    pasta: str | None, settings: settings_mod.Settings
) -> tuple[dict[str, object], str]:
    """Estado da conta, reconfirmando entitlement ARL na API.

    Sessão antiga/sem campos (ou salva por parsing que não lia os
    campos aninhados) se corrige sozinha: o entitlement recém-provado
    é fundido na sessão guardada sem apagar valor com vazio. Falha de
    rede não inventa plano: mostra o guardado, dizendo que não foi
    possível confirmar agora.
    """
    sessao = auth.ler_sessao(pasta)
    if not sessao.arl:
        return auth.estado_login(pasta), ""
    if (sessao.can_stream_hq or sessao.can_stream_lossless) and sessao.country:
        # HQ/lossless já provado e país guardado: nada a reconfirmar
        # (auth/doctor não viram chamada de rede à toa). O caso do
        # relato -- padrão/desconhecido e país vazio -- reconfirma.
        return auth.estado_login(pasta), ""
    try:
        dados = ClienteDeezer(proxy=settings.proxy).validar_arl_completo(sessao.arl)
    except Exception as exc:  # rede/sessão: nunca ecoar credencial
        detalhe = str(exc) if isinstance(exc, DeezerUltraError) else type(exc).__name__
        return (
            auth.estado_login(pasta),
            f"entitlement guardado; não foi possível confirmar agora ({detalhe})",
        )
    # Logout/troca de conta durante a consulta vence: só grava se a
    # sessão guardada ainda for a mesma que foi consultada.
    atual = auth.ler_sessao(pasta)
    if atual.arl != sessao.arl or atual.metodo != sessao.metodo:
        return auth.estado_login(pasta), "sessão mudou durante a consulta; resposta descartada"
    auth.atualizar_entitlement(atual, dados)
    auth.salvar_sessao(atual, pasta)
    return auth.estado_login(pasta), "entitlement confirmado agora na API do Deezer"


def _cmd_auth(args: argparse.Namespace) -> int:
    settings = _settings(args)
    estado, nota_validacao = _estado_conta_atualizado(_pasta_perfil(args), settings)
    if getattr(args, "json", False):
        if nota_validacao:
            estado = {**estado, "validacao": nota_validacao}
        print(json.dumps(estado, ensure_ascii=False, indent=2))
        return 0 if estado.get("logado") else 1
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    if not estado.get("logado"):
        _retro.emitir(
            ap.painel(
                "CONTA",
                pares=[
                    ("Login", "sem sessão guardada"),
                    ("Catálogo", "API pública; com ARL, gateway primeiro"),
                ],
            ),
            ap.resumo(
                "Resumo",
                [("Sessão", "ausente", "login necessário p/ faixas completas")],
                conclusao="Conta Deezer: sem login",
                status_conclusao="atencao",
                comando="dzdl login --browser",
                rotulo_comando="Para entrar",
                sufixo_comando="(ou --from-browser, --web, --arl)",
            ),
        )
        return 1
    guardado = estado.get("guardado_em")
    quando = (
        time.strftime("%d/%m/%Y %H:%M", time.localtime(int(str(guardado)))) if guardado else "não registrado"
    )
    metodo = str(estado.get("metodo") or "")
    pares: list[tuple[str, str]] = [
        ("Login", "sessão guardada neste aparelho (valor nunca exibido)"),
        ("Método", str(estado.get("origem") or metodo or "OAuth oficial")),
        ("Conta", str(estado.get("nome") or estado.get("usuario_id") or "não registrada")),
        ("Guardado em", quando),
    ]
    pares.append(("Plano", str(estado.get("plano") or "não confirmado")))
    if estado.get("offer_name"):
        pares.append(("Oferta", str(estado["offer_name"])))
    pares.append(("País", str(estado.get("country") or "não confirmado")))
    pares.append(
        (
            "Validação",
            nota_validacao or "a API valida o token no uso da conta",
        )
    )
    _retro.emitir(
        ap.painel("CONTA", pares=pares),
        ap.resumo(
            "Resumo",
            [("Sessão", "guardada", "valor nunca exibido")],
            conclusao="Conta Deezer: logado",
            comando="dzdl login",
            rotulo_comando="Trocar de conta",
            sufixo_comando="(sair: dzdl logout)",
        ),
    )
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    pasta = _pasta_perfil(args)
    if args.acao == "reset":
        return assistente.executar(pasta)
    if args.acao == "path":
        settings_path = _settings(args)
        ap_path = _apresentacao(settings_path)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_path.painel("CONFIGURAÇÃO", pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))]),
            ap_path.resumo(
                "Resumo",
                [("Arquivo", settings_mod.caminho_config(pasta), "")],
                conclusao="Config: caminho do arquivo",
            ),
        )
        return 0
    if args.acao == "perfis":
        return _cmd_perfis(args)
    if args.acao == "completar":
        acrescentadas = settings_mod.completar(pasta)
        settings_comp = _settings(args)
        ap_comp = _apresentacao(settings_comp)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_comp.painel(
                "CONFIGURAÇÃO",
                pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))],
                linhas=[f"{chave}: acrescentada" for chave in acrescentadas],
            ),
            ap_comp.resumo(
                "Resumo",
                [("Acrescentadas", len(acrescentadas), "chave(s)")],
                conclusao=f"Config completar: {len(acrescentadas)} chave(s) acrescentada(s)",
            ),
        )
        return 0
    if args.acao == "preferencias":
        return assistente.executar(pasta)
    if args.acao == "set":
        # Set não carrega as preferências antes: valor inválido já no
        # arquivo (ex.: cover_priority duplicado) não pode bloquear
        # justamente o comando que o corrige (review devin PR #8).
        # ``definir`` valida o novo valor antes de gravar.
        if not args.chave or args.valor == "":
            raise DeezerUltraError("uso: dzdl config set <chave> <valor>")
        antigo_valor = ""
        try:
            antigo_valor = str(getattr(_settings(args), args.chave, ""))
        except Exception:
            antigo_valor = ""
        novo = settings_mod.definir(args.chave, args.valor, pasta)
        ap_set = _apresentacao(novo)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_set.painel_opcao_alterada(args.chave, antigo_valor, str(getattr(novo, args.chave))),
            ap_set.resumo(
                "Resumo",
                [(args.chave, str(getattr(novo, args.chave)), "valor gravado")],
                conclusao=f"Config: {args.chave} atualizado",
            ),
        )
        return 0
    settings = _settings(args)
    if args.acao == "get":
        if not args.chave:
            raise DeezerUltraError("uso: dzdl config get <chave>")
        from ultra_core import configuracao as _cfg_core

        if args.chave in _cfg_core.CHAVES_SENSIVEIS:
            print("<redacted>" if settings_mod.ler_segredos_automacao(pasta).get(args.chave) else "")
            return 0
        if not hasattr(settings, args.chave):
            raise DeezerUltraError(f"chave desconhecida: {args.chave}")
        print(getattr(settings, args.chave))
        return 0
    dados = {
        nome: getattr(settings, nome)
        for nome in sorted(vars(settings))
        if nome != "app_id" or not getattr(settings, nome)
    }
    if getattr(settings, "app_id", ""):
        dados["app_id"] = "<redacted>"
    if args.json:
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
    else:
        ap = _apresentacao(settings)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap.painel(
                "CONFIGURAÇÃO",
                pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))]
                + [(nome, str(valor) if str(valor).strip() else "(vazio)") for nome, valor in dados.items()],
            ),
            ap.resumo(
                "Resumo",
                [("Chaves", len(dados), "opção(ões)")],
                conclusao="Configuração exibida (credencial não mora aqui)",
                comando="dzdl config set <chave> <valor>",
                rotulo_comando="Para alterar",
            ),
        )
    return 0


def _item_catalogo_doctor(pasta: str | None, settings: settings_mod.Settings) -> tuple[str, str, str]:
    sessao = auth.ler_sessao(pasta)
    ordem = settings.catalog_provider
    if sessao.arl:
        detalhe = {
            "gateway,publica": "gateway (ARL) primeiro; API pública como fallback",
            "publica,gateway": "API pública primeiro; gateway (ARL) como fallback",
            "gateway": "só gateway (ARL); chart/prévia sem rota",
            "publica": "só API pública (fim anunciado p/ 2027)",
        }[ordem]
        return ("ok" if ordem != "publica" else "aviso", "Catálogo", detalhe)
    if sessao.access_token:
        return ("aviso", "Catálogo", "API pública com OAuth; gateway só com ARL (fim anunciado p/ 2027)")
    return ("aviso", "Catálogo", "API pública sem login; com ARL, gateway primeiro (fim anunciado p/ 2027)")


def _cmd_doctor(args: argparse.Namespace) -> int:
    settings = _settings(args)
    pasta = _pasta_perfil(args)
    estado, _nota = _estado_conta_atualizado(pasta, settings)
    try:
        import ultra_core

        nucleo = ultra_core.__version__
    except ImportError:
        nucleo = ""
    if getattr(args, "fix", False):
        os.makedirs(settings.directory, exist_ok=True)
        settings_mod.completar(pasta)
    from deezer_dl.api import browser_login
    from deezer_dl.downloads import criptografia

    backend_bf = criptografia.backend_disponivel()
    tem_pw = browser_login.playwright_disponivel()
    tem_bc3 = browser_login.browser_cookie3_disponivel()
    itens: list[tuple[str, str, str]] = [
        ("ok", "Versão", f"deezer-dl-ultra {__version__}"),
        ("ok", "Python", f"{platform.python_version()} ({sys.platform})"),
        ("ok" if nucleo else "FALHA", "ultra-core", nucleo or "não instalado"),
        (
            "ok" if estado.get("logado") else "aviso",
            "Login",
            f"sessão guardada ({estado.get('origem') or estado.get('metodo')})"
            if estado.get("logado")
            else "sem login (catálogo pela API pública; com ARL, gateway primeiro)",
        ),
        (
            "ok" if backend_bf else "aviso",
            "Stream / Decrypt",
            f"BF_CBC_STRIPE ativo via {backend_bf}"
            if backend_bf
            else 'sem backend Blowfish -- instale: pip install "deezer-dl-ultra[crypto]"',
        ),
        (
            "ok" if (tem_pw or tem_bc3) else "aviso",
            "Login navegador",
            ", ".join(
                parte
                for parte in (
                    "Playwright (--browser)" if tem_pw else "",
                    "browser-cookie3 (--from-browser)" if tem_bc3 else "",
                    "página local (--web)",
                )
                if parte
            ),
        ),
        (
            "ok" if os.path.isfile(settings_mod.caminho_config(pasta)) else "aviso",
            "Configuração",
            settings_mod.caminho_config(pasta)
            + ("" if os.path.isfile(settings_mod.caminho_config(pasta)) else " (ainda não existe)"),
        ),
        (
            "ok" if os.path.isfile(paths_mod.caminho_credenciais(pasta)) else "aviso",
            "Credenciais",
            paths_mod.caminho_credenciais(pasta)
            + (
                " (sessão guardada, valor nunca exibido)"
                if os.path.isfile(paths_mod.caminho_credenciais(pasta))
                else " (ainda não existe -- rode: dzdl login)"
            ),
        ),
        (
            "ok" if os.path.isdir(settings.directory) else "aviso",
            "Pasta de download",
            settings.directory + ("" if os.path.isdir(settings.directory) else " (ainda não existe)"),
        ),
        ("ok", "Qualidade pedida", f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})"),
        _item_catalogo_doctor(pasta, settings),
    ]
    if estado.get("logado"):
        plano = str(estado.get("plano") or "não confirmado")
        pais = str(estado.get("country") or "não confirmado")
        nivel = "ok" if estado.get("entitlement_confirmado") else "aviso"
        itens.append((nivel, "Plano da conta", f"{plano} · país {pais}"))
    try:
        from ultra_core.ffmpeg import descobrir_ffmpeg, sondar_ffmpeg

        descoberta = descobrir_ffmpeg(settings.ffmpeg_location or None)
        sonda = sondar_ffmpeg(descoberta, ffmpeg_location=settings.ffmpeg_location or None)
        detalhe_ffmpeg = (
            f"{descoberta.ffmpeg} ({descoberta.origem})"
            + (f" · versão {sonda.versao}" if getattr(sonda, "versao", "") else "")
            if descoberta.ffmpeg
            else (descoberta.motivo or "não encontrado (opcional p/ prévia; usado em análise/ReplayGain)")
        )
        itens.append(("ok" if descoberta.ffmpeg else "aviso", "FFmpeg", detalhe_ffmpeg))
        if descoberta.avisos:
            itens.append(("aviso", "FFmpeg (avisos)", "; ".join(descoberta.avisos)))
    except Exception as exc:
        itens.append(("aviso", "FFmpeg", f"sonda indisponível: {exc}"))
    # accent_color inválido não bloqueia nada (cai na cor padrão com
    # aviso), mas o doctor aponta; nome válido não é aviso.
    aviso_accent = settings_mod.aviso_accent(pasta)
    if aviso_accent:
        itens.append(("aviso", "accent_color", aviso_accent))
    canario = None
    referencia_canario = getattr(args, "canario_qualidade", None)
    if referencia_canario is not None:
        from deezer_dl.cli import canario as canario_mod

        if not referencia_canario:
            canario = {
                "ok": False,
                "motivo": 'informe a faixa: dzdl doctor --canario-qualidade "<URL ou ID da faixa>"',
            }
        else:
            canario = canario_mod.executar_canario(
                _cliente(args, settings), estado, referencia_canario, proxy=settings.proxy
            )
    if getattr(args, "json", False):
        dados: dict[str, object] = {
            "itens": [{"nivel": n, "nome": nome, "detalhe": d} for n, nome, d in itens],
            "login": estado,
        }
        if canario is not None:
            dados["canario_qualidade"] = canario
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
        return 0 if canario is None or canario.get("ok") else 1
    from ultra_core.ui.paineis import render_doctor

    from deezer_dl.ui.apresentacao import terminal

    term_doctor = terminal(settings.accent_color)
    print(
        render_doctor(
            "Doctor · saúde do ambiente",
            itens,
            acoes=[
                ("dzdl login --browser", "abrir navegador e capturar ARL automaticamente"),
                ("dzdl login --web", "página local 127.0.0.1:11113 (sem Playwright)"),
                ("dzdl dl <url>", "baixar completo (ARL) ou --preview para 30s"),
            ],
            largura=term_doctor.width(max_width=110),
            terminal=term_doctor,
        )
    )
    ap_doctor = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    falhas_doctor = sum(1 for nivel, _n, _d in itens if nivel == "FALHA")
    avisos_doctor = sum(1 for nivel, _n, _d in itens if nivel == "aviso")
    _retro.emitir(
        ap_doctor.resumo(
            "Resumo",
            [
                ("OK", sum(1 for nivel, _n, _d in itens if nivel == "ok"), "item(ns)"),
                ("Avisos", avisos_doctor, "item(ns)"),
                ("Falhas", falhas_doctor, "item(ns)"),
            ],
            conclusao=f"Doctor: {falhas_doctor} falha(s), {avisos_doctor} aviso(s)",
            status_conclusao="erro" if falhas_doctor else ("atencao" if avisos_doctor else "alterado"),
            comando="dzdl doctor --fix" if avisos_doctor or falhas_doctor else "",
            rotulo_comando="Para corrigir",
        )
    )
    if canario is not None:
        from deezer_dl.cli import canario as canario_mod

        print("\n".join(canario_mod.linhas_relatorio(canario)))
        return 0 if canario.get("ok") and not falhas_doctor else 1
    return 1 if falhas_doctor else 0


def _cmd_perfis(args: argparse.Namespace) -> int:
    base = settings_mod.pasta_config_padrao()
    nomes = ["padrão"]
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        nomes += [
            nome
            for nome in sorted(os.listdir(pasta_perfis))
            if os.path.isdir(os.path.join(pasta_perfis, nome))
        ]
    settings = _settings(args)
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    _retro.emitir(
        ap.painel(
            "PERFIS", pares=[("Atual", getattr(args, "perfil", "") or "padrão"), ("Total", len(nomes))]
        ),
        ap.legenda_cores(),
        *_retro.blocos_itens_simples(
            ap,
            [
                (
                    nome,
                    "alterado" if nome == (getattr(args, "perfil", "") or "padrão") else "inalterado",
                    [("Uso", f"dzdl --perfil {nome} dl <url>" if nome != "padrão" else "sem --perfil")],
                )
                for nome in nomes
            ],
            total_verificados=len(nomes),
        ),
        ap.resumo(
            "Resumo",
            [("Perfis", len(nomes), "perfil(is)")],
            conclusao=f"Perfis: {len(nomes)}",
        ),
    )
    return 0


def _cmd_perfil(args: argparse.Namespace) -> int:
    if not args.nome:
        return _cmd_perfis(args)
    pasta = settings_mod.pasta_perfil(args.nome)
    settings = _settings(args)
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    if os.path.isfile(settings_mod.caminho_config(pasta)):
        _retro.emitir(
            ap.painel("PERFIL", pares=[("Nome", args.nome), ("Estado", "já existe")]),
            ap.resumo(
                "Resumo",
                [("Perfil", args.nome, "já existe")],
                conclusao=f"Perfil {args.nome} já existe",
                status_conclusao="atencao",
                comando=f"dzdl --perfil {args.nome} dl <url>",
                rotulo_comando="Para usar",
            ),
        )
        return 0
    settings_mod.salvar(settings, pasta)
    _retro.emitir(
        ap.painel("PERFIL", pares=[("Nome", args.nome), ("Estado", "criado")]),
        ap.resumo(
            "Resumo",
            [("Perfil", args.nome, "criado")],
            conclusao=f"Perfil {args.nome} criado",
            comando=f"dzdl --perfil {args.nome} dl <url>",
            rotulo_comando="Para usar",
        ),
    )
    return 0


def _cmd_completion(args: argparse.Namespace) -> int:
    comandos = " ".join(COMANDOS)
    if args.shell == "bash":
        print(f'complete -W "{comandos}" dzdl deezer-dl')
    elif args.shell == "zsh":
        print(f"compdef '_arguments \"1:comando:({comandos})\"' dzdl deezer-dl")
    elif args.shell == "fish":
        for comando in COMANDOS:
            print(f"complete -c dzdl -n '__fish_use_subcommand' -a {comando}")
            print(f"complete -c deezer-dl -n '__fish_use_subcommand' -a {comando}")
    elif args.shell in ("powershell", "pwsh"):
        lista_ps = ",".join(f"'{c}'" for c in COMANDOS)
        print(
            "Register-ArgumentCompleter -CommandName dzdl,deezer-dl -ScriptBlock { "
            f'param($wordToComplete) @({lista_ps}) | Where-Object {{ $_ -like "$wordToComplete*" }} | '
            "ForEach-Object { [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) } }"
        )
    else:
        raise DeezerUltraError(f"shell não suportado: {args.shell} (use bash, zsh, fish ou powershell)")
    return 0


def _fila_compartilhada():
    """Fila única do núcleo (udl/Qobuz/Tidal/Deezer, mesmo diretório).

    Com ultra-core que já reconhece deezer, delega tudo a ele. Com o
    0.10.6 publicado (ainda sem deezer no roteador), usa o mesmo
    diretório/formato de item (``.link``/``.falhou`` JSON com
    ``programa=deezer``) p/ os itens do Deezer e deixa os dos irmãos
    intactos com aviso -- nada some nem duplica quando o núcleo novo
    chegar.
    """
    from ultra_core import fila as fila_core

    return fila_core


def _core_reconhece_deezer() -> bool:
    try:
        from ultra_core.orquestrador.referencia import PROGRAMAS

        return "deezer" in PROGRAMAS
    except Exception:
        return False


def _ler_fila_antiga() -> list[tuple[str, str, str, str]]:
    """Itens da fila antiga: (caminho, perfil, link, estado).

    Só leitura: quem decide gravar é ``_migrar_fila_antiga``; a
    simulação (``--dry-run``) usa esta lista em memória, sem tocar
    no disco. Item ``baixado`` não volta: já concluído não é
    pendência (review devin).
    """
    base = settings_mod.pasta_config_padrao()
    candidatos: list[tuple[str, str]] = [(os.path.join(base, "fila.json"), "")]
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        for nome in sorted(os.listdir(pasta_perfis)):
            candidatos.append((os.path.join(pasta_perfis, nome, "fila.json"), nome))
    achados: list[tuple[str, str, str, str]] = []
    for caminho, perfil in candidatos:
        if not os.path.isfile(caminho):
            continue
        try:
            with open(caminho, encoding="utf-8") as fh:
                antigo = json.load(fh)
        except (OSError, ValueError):
            continue
        itens_antigos = antigo if isinstance(antigo, list) else antigo.get("itens", [])
        for item in itens_antigos if isinstance(itens_antigos, list) else []:
            if isinstance(item, str):
                link, estado = item, "pendente"
            elif isinstance(item, dict):
                link = str(item.get("link") or item.get("url") or "")
                estado = str(item.get("estado") or "pendente")
            else:
                continue
            if not link or estado == "baixado":
                continue
            achados.append((caminho, perfil, link, "falhou" if estado == "falhou" else "pendente"))
    return achados


def _migrar_fila_antiga() -> None:
    """Importa a fila antiga (fila.json por perfil) p/ a fila única.

    Idempotente: item já presente (mesmo link+perfil) não duplica, e o
    arquivo antigo é renomeado p/ ``fila.json.migrada`` após importar,
    p/ a migração não rodar de novo a cada comando. Item ``baixado``
    não é importado (não volta à fila).
    """
    existentes: set[tuple[str, str]] = set()
    fila_core = _fila_compartilhada()
    diretorio = fila_core.diretorio_padrao()
    if os.path.isdir(diretorio):
        for entrada in os.listdir(diretorio):
            if entrada.endswith((".link", ".falhou")):
                try:
                    with open(os.path.join(diretorio, entrada), encoding="utf-8") as fh:
                        dados = json.load(fh)
                    existentes.add((str(dados.get("link") or ""), str(dados.get("perfil") or "")))
                except (OSError, ValueError, AttributeError):
                    continue
    caminhos: set[str] = set()
    for caminho, perfil, link, estado in _ler_fila_antiga():
        caminhos.add(caminho)
        if (link, perfil) in existentes:
            continue
        gravado = _gravar_item_deezer(link, perfil=perfil)
        if estado == "falhou":
            os.replace(gravado, gravado[: -len(".link")] + ".falhou")
        existentes.add((link, perfil))
    # Renomeia também arquivo só com baixados (migração concluída).
    base = settings_mod.pasta_config_padrao()
    candidatos = [os.path.join(base, "fila.json")]
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        candidatos += [
            os.path.join(pasta_perfis, nome, "fila.json") for nome in sorted(os.listdir(pasta_perfis))
        ]
    for caminho in candidatos:
        if os.path.isfile(caminho):
            try:
                os.replace(caminho, caminho + ".migrada")
            except OSError:
                pass


def _itens_fila(*, migrar: bool = True) -> list[dict[str, object]]:
    """Itens da fila única; ``migrar=False`` é só leitura (dry-run).

    Sem migrar, os itens legados entram em memória (sem gravar item
    nem renomear ``fila.json``), deduplicados por link+perfil.
    """
    if migrar:
        _migrar_fila_antiga()
    fila_core = _fila_compartilhada()
    fila = fila_core.FilaCompartilhada()
    itens = []
    for item in fila.todos():
        programa = item.programa
        if not programa:
            # Core antigo não conhece deezer e zera o programa ao ler;
            # o JSON gravado continua dizendo o dono.
            try:
                with open(item.caminho, encoding="utf-8") as fh:
                    programa = str(json.load(fh).get("programa") or "")
            except (OSError, ValueError, AttributeError):
                programa = ""
        itens.append(
            {
                "link": item.link,
                "programa": programa,
                "estado": item.estado,
                "perfil": item.perfil,
                "flags": list(item.flags),
                "erro": item.erro,
                "caminho": item.caminho,
                "nome": getattr(item, "nome_aprendido", "") or "",
            }
        )
    # Itens deezer gravados pelo fallback (core antigo não os lista
    # como programa conhecido, mas o arquivo está no mesmo diretório).
    if not _core_reconhece_deezer():
        conhecidos = {str(i["caminho"]) for i in itens}
        diretorio = fila_core.diretorio_padrao()
        if os.path.isdir(diretorio):
            for nome in sorted(os.listdir(diretorio)):
                if not nome.endswith((".link", ".falhou", ".andamento")):
                    continue
                caminho = os.path.join(diretorio, nome)
                if caminho in conhecidos:
                    continue
                try:
                    with open(caminho, encoding="utf-8") as fh:
                        dados = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(dados, dict) and dados.get("programa") == "deezer" and dados.get("link"):
                    estado = (
                        "pendente"
                        if nome.endswith(".link")
                        else "falhou"
                        if nome.endswith(".falhou")
                        else "andamento"
                    )
                    itens.append(
                        {
                            "link": dados["link"],
                            "programa": "deezer",
                            "estado": estado,
                            "perfil": dados.get("perfil", ""),
                            "flags": dados.get("flags", []),
                            "erro": dados.get("erro", ""),
                            "caminho": caminho,
                            "nome": dados.get("nome", ""),
                        }
                    )
        itens.sort(key=lambda i: os.path.basename(str(i["caminho"])))
    if not migrar:
        conhecidos_legado = {(str(i["link"]), str(i["perfil"] or "")) for i in itens}
        for _caminho, perfil, link, estado in _ler_fila_antiga():
            if (link, perfil) in conhecidos_legado:
                continue
            conhecidos_legado.add((link, perfil))
            itens.append(
                {
                    "link": link,
                    "programa": "deezer",
                    "estado": estado,
                    "perfil": perfil,
                    "flags": [],
                    "erro": "",
                    "caminho": "",
                    "nome": "",
                }
            )
    return itens


def _gravar_item_deezer(link: str, *, perfil: str = "", nome: str = "") -> str:
    """Item deezer no formato da fila única (fallback core 0.10.6)."""
    import time as _time
    import uuid

    fila_core = _fila_compartilhada()
    diretorio = fila_core.diretorio_padrao()
    os.makedirs(diretorio, exist_ok=True)
    # Prefixo estritamente crescente: no Windows o time_ns é grosso
    # e itens da mesma rajada empatavam, com a ordem caindo no uuid.
    maior = 0
    for entrada in os.listdir(diretorio):
        prefixo = entrada.split("-", 1)[0]
        if prefixo.isdigit():
            maior = max(maior, int(prefixo))
    base = f"{max(_time.time_ns(), maior + 1):020d}-{uuid.uuid4().hex}"
    caminho = os.path.join(diretorio, base + ".link")
    dados = {
        "id": base.rsplit("-", 1)[-1],
        "link": link,
        "programa": "deezer",
        "perfil": perfil,
        "flags": [],
        "tentativas": 0,
        "erro": "",
        "criado_em": _time.time(),
    }
    if nome:
        dados["nome"] = nome
    with open(caminho, "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False)
        fh.write("\n")
    return caminho


def _mover_item_fila(item: dict[str, object], estado: str, erro: str = "") -> None:
    caminho = str(item["caminho"])
    sufixo = {"pendente": ".link", "falhou": ".falhou", "andamento": ".andamento"}[estado]
    base = caminho.rsplit(".", 1)[0]
    destino = base + sufixo
    try:
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError):
        dados = {"link": item["link"], "programa": item["programa"]}
    if isinstance(dados, dict):
        dados["erro"] = erro
        if estado == "falhou":
            dados["tentativas"] = int(dados.get("tentativas") or 0) + 1
        with open(caminho, "w", encoding="utf-8") as fh:
            json.dump(dados, fh, ensure_ascii=False)
            fh.write("\n")
    if destino != caminho:
        os.replace(caminho, destino)


def _cmd_fila(args: argparse.Namespace) -> int:
    acao = getattr(args, "acao", None) or "listar"
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if acao == "nome":
        from deezer_dl.fila import buscar_nome, ultimo_erro

        nome = buscar_nome(args.link)
        if nome:
            print(nome)
            return 0
        print(ultimo_erro() or "sem nome para este link", file=sys.stderr)
        return 1
    if acao == "adicionar":
        from deezer_dl.fila import buscar_nome

        adicionados = 0
        for link in args.links:
            try:
                # Link curto compartilhado resolve antes do parse,
                # igual ao dl (review devin: a fila recusava o link
                # válido); o item guarda o link como veio e o
                # download resolve de novo.
                ref = resolver_referencia(link, proxy=_settings(args).proxy)
            except DeezerUltraError as exc:
                print(f"[!] {link}: {exc}", file=sys.stderr)
                continue
            nome = buscar_nome(link) or ""
            if _core_reconhece_deezer():
                fila_core = _fila_compartilhada()
                resultado = fila_core.FilaCompartilhada().adicionar(
                    link, programa="deezer", perfil=getattr(args, "perfil", "") or ""
                )
                # Adicao do núcleo: campo é ``resultado`` (novo/
                # repetido/andamento/invalido); ``estado`` era o nome
                # errado e quebrava com o ultra-core que já delega
                # deezer (master pós-PR #82).
                if getattr(resultado, "resultado", getattr(resultado, "estado", "")) == "invalido":
                    print(f"[!] link não aceito na fila única: {link}", file=sys.stderr)
                    continue
            else:
                existentes = {str(i["link"]) for i in _itens_fila() if i["estado"] == "pendente"}
                if link in existentes:
                    print(f"fila: já estava pendente: {nome or link}")
                    continue
                _gravar_item_deezer(link, perfil=getattr(args, "perfil", "") or "", nome=nome)
            adicionados += 1
            rotulo = f"[ DEEZER · {ref.tipo.upper() or 'ID'} ] {nome or ref.id}"
            print(rotulo if atalho else f"fila: adicionado {rotulo}")
        return 0 if adicionados else 1
    # Simulação não grava nada: nem a migração da fila antiga roda.
    itens = _itens_fila(migrar=not (acao in ("baixar", "retry") and getattr(args, "dry_run", False)))
    if acao == "limpar":
        removidos = 0
        for item in itens:
            if getattr(args, "falhados", False) and item["estado"] != "falhou":
                continue
            try:
                os.remove(str(item["caminho"]))
                removidos += 1
            except OSError:
                pass
        if atalho:
            print(f"fila: {removidos} link(s) removido(s)")
        else:
            ap_limpar = _apresentacao(_settings(args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_limpar.resumo(
                    "Resumo",
                    [("Removidos", removidos, "link(s)")],
                    conclusao=f"Fila: {removidos} link(s) removido(s)",
                )
            )
        return 0
    if acao == "remover":
        if not 1 <= args.numero <= len(itens):
            raise DeezerUltraError(f"fila: número fora da lista: {args.numero}")
        os.remove(str(itens[args.numero - 1]["caminho"]))
        if atalho:
            print(f"fila: item {args.numero} removido")
        else:
            ap_remover = _apresentacao(_settings(args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_remover.resumo(
                    "Resumo",
                    [("Removido", args.numero, "item da fila")],
                    conclusao=f"Fila: item {args.numero} removido",
                )
            )
        return 0
    if acao == "repetir":
        voltaram = 0
        for item in itens:
            if item["estado"] == "falhou":
                _mover_item_fila(item, "pendente")
                voltaram += 1
        if atalho:
            print(f"fila: {voltaram} falho(s) de volta a pendente (baixar: dzdl fila baixar)")
        else:
            ap_repetir = _apresentacao(_settings(args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_repetir.resumo(
                    "Resumo",
                    [("Pendentes de novo", voltaram, "falho(s)")],
                    conclusao=f"Fila: {voltaram} falho(s) de volta a pendente",
                    comando="dzdl fila baixar",
                    rotulo_comando="Para baixar",
                )
            )
        return 0
    if acao in ("baixar", "retry"):
        alvo_estado = "falhou" if acao == "retry" else "pendente"
        alvos = [i for i in itens if i["estado"] == alvo_estado]
        proprios = [i for i in alvos if i["programa"] == "deezer"]
        alheios = [i for i in alvos if i["programa"] != "deezer"]
        if alheios and not _core_reconhece_deezer():
            print(
                f"fila: {len(alheios)} item(ns) de outro programa ficam na fila única "
                "(este ultra-core ainda não delega deezer; baixe pelo udl/programa dono)",
                file=sys.stderr,
            )
        if not proprios:
            print("fila: nada do Deezer para baixar" if acao == "baixar" else "fila: nenhum falho do Deezer")
            return 0
        for atributo in ("tag_only", "no_sentinel", "playlist_as_albums", "no_m3u", "dry_run"):
            if not hasattr(args, atributo):
                setattr(args, atributo, False)
        codigo = 0
        for item in proprios:
            link = str(item["link"])
            codigos: dict[str, int] = {}
            # Cada item baixa com a config do perfil gravado nele
            # (fila antiga era por perfil): item de outro perfil não
            # cai na biblioteca do perfil do comando (review devin).
            args_item = argparse.Namespace(**vars(args))
            args_item.perfil = str(item["perfil"] or "")
            codigo_item = _cmd_dl(args_item, [link], codigos)
            # --tag-only não baixa: item continua pendente/falho.
            # Código 3 = filtrado: continua pendente, sem virar
            # falha nem apagar falhas anteriores do lote.
            if codigo_item == 3:
                pass
            elif not getattr(args, "dry_run", False) and not getattr(args, "tag_only", False):
                if codigo_item == 0:
                    try:
                        os.remove(str(item["caminho"]))
                    except OSError:
                        pass
                else:
                    _mover_item_fila(item, "falhou", erro="download não concluído; rode dzdl fila retry")
            if codigo_item != 3:
                codigo |= codigo_item
        return codigo
    settings_fila = _settings(args)
    ap_fila = _apresentacao(settings_fila)
    from deezer_dl.ui import retroativos as _retro

    if not itens:
        _retro.emitir(
            ap_fila.resumo(
                "Resumo",
                [("Itens", 0, "na fila única")],
                conclusao="Fila vazia",
                comando="dzdl fila adicionar <url>",
                rotulo_comando="Para adicionar",
            )
        )
        return 0
    blocos_fila: list = [
        ap_fila.painel(
            "FILA ÚNICA",
            pares=[
                ("Itens", len(itens)),
                ("Pendentes", sum(1 for i in itens if i["estado"] == "pendente")),
                ("Falharam", sum(1 for i in itens if i["estado"] == "falhou")),
            ],
        ),
        ap_fila.legenda_cores(),
    ]
    for estado_fila, titulo_fila in (("pendente", "ESPERANDO"), ("falhou", "FALHARAM")):
        grupo_fila = [(i, item) for i, item in enumerate(itens, 1) if item["estado"] == estado_fila]
        if not grupo_fila:
            continue
        blocos_fila.append(ap_fila.painel(titulo_fila, pares=[("Itens", len(grupo_fila))]))
        for numero_fila, item in grupo_fila:
            nome_fila = str(item["nome"] or item["link"])
            detalhes_fila = [
                ("Programa", str(item["programa"]).upper()),
                ("Estado", str(item["estado"])),
            ]
            if item.get("perfil"):
                detalhes_fila.append(("Perfil", str(item["perfil"])))
            if nome_fila != str(item["link"]):
                detalhes_fila.append(("Link", str(item["link"])))
            blocos_fila.extend(
                _retro.blocos_itens_simples(
                    ap_fila,
                    [(nome_fila, "atencao" if estado_fila == "falhou" else "info", detalhes_fila)],
                    total_verificados=len(itens),
                    inicio=numero_fila,
                )
            )
    blocos_fila.append(
        ap_fila.resumo(
            "Resumo",
            [
                ("Pendentes", sum(1 for i in itens if i["estado"] == "pendente"), "item(ns)"),
                ("Falharam", sum(1 for i in itens if i["estado"] == "falhou"), "item(ns)"),
            ],
            conclusao=f"Fila: {len(itens)} item(ns)",
            comando="dzdl fila baixar",
            rotulo_comando="Para baixar",
        )
    )
    _retro.emitir(*blocos_fila)
    return 0


def _caminho_estado_sync(args: argparse.Namespace) -> str:
    pasta = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    return os.path.join(pasta, "sync-estado.json")


def _ler_estado_sync_bruto(args: argparse.Namespace) -> dict[str, Any]:
    try:
        with open(_caminho_estado_sync(args), encoding="utf-8") as fh:
            dados = json.load(fh)
        if isinstance(dados, dict):
            return dados
    except (OSError, ValueError):
        pass
    return {}


def _ler_estado_sync(args: argparse.Namespace) -> dict[str, list[str]]:
    """IDs por coleção; aceita o formato antigo (lista) e o novo.

    Novo: ``{"ids": [...], "pasta": "..."}`` — a pasta associada à
    identidade estável impede duas playlists homônimas de moverem
    faixas uma da outra (review devin PR #21).
    """
    saida: dict[str, list[str]] = {}
    for chave, valor in _ler_estado_sync_bruto(args).items():
        if isinstance(valor, list):
            saida[str(chave)] = [str(i) for i in valor]
        elif isinstance(valor, dict) and isinstance(valor.get("ids"), list):
            saida[str(chave)] = [str(i) for i in valor["ids"]]
    return saida


def _pastas_estado_sync(args: argparse.Namespace) -> dict[str, str]:
    return {
        str(chave): os.path.abspath(str(valor["pasta"]))
        for chave, valor in _ler_estado_sync_bruto(args).items()
        if isinstance(valor, dict) and valor.get("pasta")
    }


def _gravar_estado_sync(args: argparse.Namespace, chave: str, ids: list[str], pasta: str = "") -> None:
    caminho = _caminho_estado_sync(args)
    estado = _ler_estado_sync_bruto(args)
    anterior = estado.get(chave)
    pasta_final = pasta or (anterior.get("pasta", "") if isinstance(anterior, dict) else "")
    pasta_abs = os.path.abspath(pasta_final) if pasta_final else ""
    if pasta_abs:
        # Nova dona comprovada da pasta: vínculo antigo com o mesmo
        # caminho sai (histórico de IDs fica), senão ele bloqueia a
        # nova e libera a antiga p/ mover faixas dela (devin #21).
        for outra_chave, valor in estado.items():
            if (
                outra_chave != chave
                and isinstance(valor, dict)
                and valor.get("pasta")
                and os.path.abspath(str(valor["pasta"])) == pasta_abs
            ):
                valor["pasta"] = ""
    estado[chave] = {"ids": ids, "pasta": pasta_abs}
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as fh:
        json.dump(estado, fh, ensure_ascii=False, indent=2)


def _dono_pasta_sync(pasta: str, args: argparse.Namespace) -> str:
    """Identidade dona da pasta: sentinela, senão estado do sync."""
    if not os.path.isdir(pasta):
        return ""  # pasta apagada não bloqueia homônima nova
    try:
        with open(os.path.join(pasta, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
            for linha in fh:
                if linha.startswith("#contexto:playlist-id:"):
                    resto = linha[len("#contexto:playlist-id:") :].strip()
                    identidade = resto.split(":", 1)[0]
                    return "favoritos" if identidade == "favoritos" else f"playlist:{identidade}"
    except OSError:
        pass
    alvo = os.path.abspath(pasta)
    for chave, pasta_estado in _pastas_estado_sync(args).items():
        if pasta_estado == alvo:
            return chave
    return ""


def _sync_colecao(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    *,
    nome: str,
    colecao_bruta: list[Faixa],
    chave_estado: str,
    rotulo: str,
    contexto: str,
    capa_url: str = "",
    lista_completa: bool = True,
) -> int:
    """Espelha a coleção da conta na pasta dela, igual aos irmãos.

    Diff nominal antes de agir: a baixar e a remover com
    ``[03/16] Título - Artista [E]`` (posição real, sem caminho,
    sem ``[+]``), já sincronizadas contadas. Confirmação no
    terminal salvo ``-y``/``--force``/``--atalho``/``--every``/
    ``--dry-run`` (script/cron/Atalho nunca travam em prompt).
    Órfã com ``DEEZER_ID`` fora da conta vai p/ ``_removidas/``
    (com ``.lrc``/``.ttml``), só depois de todos os downloads
    darem certo; arquivo sem ID nunca é removido e conta como
    sincronizado quando reconhecido por ISRC ou título+artista.
    ``--download-new``/``--download-missing`` filtram o a baixar;
    repetir sem mudança é idempotente (diff zero, sem prompt).
    """
    from deezer_dl.cli import colecoes as col
    from deezer_dl.ui import retroativos as _retro

    # ID repetido na coleção conta uma vez p/ download/diff; a
    # posição real é a da primeira ocorrência.
    colecao: list[Faixa] = []
    vistos: set[str] = set()
    for faixa in colecao_bruta:
        if faixa.id and faixa.id in vistos:
            continue
        vistos.add(faixa.id)
        colecao.append(faixa)
    for posicao, faixa in enumerate(colecao, 1):
        faixa.numero = posicao
        faixa.total_faixas = len(colecao)
    plano_vazio = planejar_playlist(settings, cliente, nome, [], colecao_completa=colecao)
    pasta = plano_vazio.pasta
    from deezer_dl.downloads.downloader import _reutilizavel

    locais = col.escanear_pasta(pasta)
    diff = col.diff_sync(colecao, locais, satisfaz=lambda caminho: _reutilizavel(settings, caminho))
    estado_sync = _ler_estado_sync(args)
    anteriores = estado_sync.get(chave_estado, [])
    # Pasta homônima de outra coleção nunca é mexida; pasta legada
    # sem dono comprovado preserva órfãs na 1ª sync (adota e grava
    # a associação; da 2ª em diante move). Lista truncada idem.
    dono = _dono_pasta_sync(pasta, args)
    colisao = bool(dono and dono != chave_estado)
    dono_desconhecido = bool(not dono and locais and diff.orfas and chave_estado not in estado_sync)
    orfas_bloqueadas = bool(diff.orfas and (colisao or dono_desconhecido or not lista_completa))
    motivo_orfas = (
        "pasta de outra coleção homônima"
        if colisao
        else "pasta sem dono comprovado (1ª sync preserva)"
        if dono_desconhecido
        else "lista da conta pode estar truncada"
        if not lista_completa
        else ""
    )
    orfas_a_mover = [] if orfas_bloqueadas else list(diff.orfas)
    removidos_conta = [i for i in anteriores if i not in vistos]
    quer_new = bool(getattr(args, "download_new", False))
    quer_missing = bool(getattr(args, "download_missing", False))
    # Blacklist só tira do download: faixa ignorada continua na
    # coleção (arquivo local dela nunca vira órfã).
    selecionadas = _filtrar_blacklist(args, settings, list(diff.a_baixar))
    if quer_new and not quer_missing:
        selecionadas = [f for f in selecionadas if f.id not in anteriores]
    atalho = _eh_atalho(args)
    dry_run = bool(getattr(args, "dry_run", False))
    if not atalho:
        _resolver_ui_layout(args, settings)
        ap = _apresentacao(settings)
        pares: list[tuple[str, Any]] = [
            ("Coleção", nome),
            ("Faixas", len(colecao)),
            ("Pasta", destino_curto(pasta)),
            ("A baixar", len(selecionadas)),
            ("A remover", f"{len(orfas_a_mover)} p/ {col.PASTA_REMOVIDAS}/"),
            ("Já sincronizadas", len(diff.sincronizadas)),
        ]
        if quer_new:
            pares.append(("Novos desde a última sync", sum(1 for f in colecao if f.id not in anteriores)))
        if removidos_conta:
            pares.append(("Removidos da conta", len(removidos_conta)))
        if diff.sem_id:
            pares.append(("Sem DEEZER_ID (nunca removidos)", len(diff.sem_id)))
        if diff.reconhecidas:
            pares.append(("Reconhecidos sem ID", len(diff.reconhecidas)))
        if orfas_bloqueadas:
            pares.append(("Órfãs preservadas", f"{len(diff.orfas)} ({motivo_orfas})"))
        blocos: list[Any] = [ap.painel("SINCRONIZAÇÃO", pares=pares)]
        if selecionadas:
            blocos.append(ap.titulo_secao("Faixas a baixar"))
            blocos.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [
                        (
                            col.nome_faixa(f.titulo, f.artista, f.explicita),
                            "info",
                            [("Resultado", "baixar")],
                        )
                        for f in selecionadas
                    ],
                    total_verificados=len(colecao),
                    indices=[f.numero or 0 for f in selecionadas],
                )
            )
        if diff.orfas:
            titulo_orfas = (
                "Órfãs preservadas (sem mover)"
                if orfas_bloqueadas
                else f"Órfãs a remover (p/ {col.PASTA_REMOVIDAS}/, sem apagar)"
            )
            blocos.append(ap.titulo_secao(titulo_orfas))
            blocos.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [
                        (
                            orfa.nome(),
                            "atencao",
                            [
                                (
                                    "Resultado",
                                    "preservada: " + motivo_orfas
                                    if orfas_bloqueadas
                                    else f"mover p/ {col.PASTA_REMOVIDAS}/",
                                )
                            ],
                        )
                        for orfa in diff.orfas
                    ],
                    total_verificados=len(diff.orfas),
                )
            )
        _retro.emitir(*blocos)
    if dry_run:
        if not atalho:
            print(f"{rotulo}: prévia (--dry-run); nada baixado, movido ou gravado")
        else:
            atalho_mod.registrar_aviso(nome, "prévia: nada baixado ou movido")
        return 0
    if colisao:
        # Baixar misturaria as coleções e sobrescreveria M3U/sentinela
        # da outra: recusa concisa, nada mexido.
        if atalho:
            atalho_mod.registrar_aviso(nome, "pasta de outra coleção homônima; nada mexido")
        else:
            print(
                f"{rotulo}: pasta já é de outra coleção homônima; nada baixado ou movido",
                file=sys.stderr,
            )
        return 1
    precisa_confirmar = bool(selecionadas or orfas_a_mover) and not (
        getattr(args, "yes", False)
        or getattr(args, "force", False)
        or atalho
        or getattr(args, "every", None)
        or not _terminal_interativo()
    )
    if precisa_confirmar:
        try:
            resposta = input("Prosseguir com a sincronização? [s/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            resposta = ""
        if resposta not in ("s", "sim", "y", "yes"):
            print(f"{rotulo}: sincronização cancelada; nada baixado ou movido")
            return 0
    codigo = 0
    if selecionadas:
        plano = planejar_playlist(settings, cliente, nome, selecionadas, colecao_completa=colecao)
        plano.caminhos_colecao = {
            faixa_id: os.path.relpath(caminho, pasta) for faixa_id, caminho in diff.reconhecidas.items()
        }
        codigo = _executar_plano(
            args,
            settings,
            cliente,
            plano,
            titulo=nome,
            subtitulo=f"{len(colecao)} faixa(s)",
            capa_url=capa_url,
            playlist=True,
            contexto=contexto,
        )
    removidas = 0
    if orfas_bloqueadas and codigo == 0:
        if atalho:
            atalho_mod.registrar_aviso(nome, f"órfãs preservadas: {motivo_orfas}")
        else:
            print(f"{rotulo}: órfãs preservadas ({motivo_orfas})")
    if orfas_a_mover and codigo != 0:
        if atalho:
            atalho_mod.registrar_aviso(nome, "remoções canceladas: download incompleto")
        else:
            print(f"{rotulo}: remoções canceladas (download incompleto); órfãs intactas")
    elif orfas_a_mover:
        ocupados = col.ocupados_removidas(pasta)
        for orfa in orfas_a_mover:
            if col.mover_orfa(pasta, orfa.caminho, ocupados):
                removidas += 1
                if atalho:
                    atalho_mod.registrar_aviso(orfa.nome(), f"movida p/ {col.PASTA_REMOVIDAS}/")
            else:
                codigo |= 1
                if atalho:
                    atalho_mod.registrar_aviso(orfa.nome(), "falha ao mover órfã")
                else:
                    print(f"[!] {rotulo}: falha ao mover órfã {orfa.nome()}", file=sys.stderr)
        col.limpar_pastas_vazias(pasta)
    if not selecionadas or removidas:
        # M3U/sentinela reconciliam com a coleção final (órfã fora,
        # reconhecida dentro), mesmo sem lote novo.
        _reconciliar_colecao_sync(
            args, settings, cliente, nome, colecao, contexto, reconhecidas=diff.reconhecidas
        )
    if codigo == 0:
        _gravar_estado_sync(args, chave_estado, [f.id for f in colecao], pasta)
        if not selecionadas and not orfas_a_mover:
            if atalho:
                atalho_mod.registrar_aviso(nome, "já sincronizada")
            else:
                print(f"{rotulo}: já sincronizada ({len(diff.sincronizadas)} faixa(s))")
        elif removidas and not atalho:
            print(f"{rotulo}: {removidas} órfã(s) movida(s) p/ {col.PASTA_REMOVIDAS}/")
    return codigo


def _repetir_every(args: argparse.Namespace, rotulo: str, executar: Callable[[], int]) -> int:
    """``--every MIN`` honrado: repete até Ctrl+C (130 no main)."""
    minutos = getattr(args, "every", None)
    codigo = executar()
    if not minutos:
        return codigo
    print(f"{rotulo}: repetindo a cada {minutos} min (Ctrl+C para parar)")
    while True:
        time.sleep(max(1, int(minutos)) * 60)
        # Rodada nova busca catálogo novo: cache da rodada anterior
        # escondia faixa adicionada/removida da playlist (devin).
        args._cache_catalogo = {}
        codigo = executar()


def _reconciliar_colecao_sync(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    nome: str,
    colecao: list[Faixa],
    contexto: str,
    reconhecidas: dict[str, str] | None = None,
) -> None:
    """Sync sem lote: M3U/sentinela ainda reconciliam com a coleção.

    Faixa que saiu da playlist/favoritos perde a pendência e sai do
    M3U mesmo quando nada novo foi baixado; dry-run não grava nada.
    """
    if getattr(args, "dry_run", False):
        return
    plano = planejar_playlist(settings, cliente, nome, [], colecao_completa=colecao)
    plano.caminhos_colecao = {
        faixa_id: os.path.relpath(caminho, plano.pasta) for faixa_id, caminho in (reconhecidas or {}).items()
    }
    gravar_capa_e_sentinela(
        settings,
        plano,
        [],
        None,
        sentinela=not getattr(args, "no_sentinel", False),
        contexto=contexto,
        preview=settings.preview,
    )
    if not getattr(args, "no_m3u", False) and not settings.no_m3u:
        _gravar_m3u(plano, [], settings)


def _sync_favoritos_uma_vez(args: argparse.Namespace) -> int:
    settings = _settings(args)
    _aplicar_flags(args, settings)
    cliente = _cliente(args, settings)
    # Sync decide remoção pela lista: pede a completa (gateway já
    # aceita 100 mil), não o teto de exibição de 1.000. Se vier
    # exatamente o teto, pode estar truncada e órfã não move.
    limite_favoritos = 100000
    faixas = cliente.favoritos_faixas(limite_favoritos)
    if not faixas:
        if _eh_atalho(args):
            atalho_mod.registrar_aviso("Favoritos", "nenhum favorito na conta")
        else:
            print("sync-favorites: nenhum favorito na conta (ou todos na blacklist)")
        return 0
    return _sync_colecao(
        args,
        settings,
        cliente,
        nome="Favoritos",
        colecao_bruta=faixas,
        chave_estado="favoritos",
        rotulo="sync-favorites",
        contexto="playlist-id:favoritos:Favoritos",
        lista_completa=len(faixas) < limite_favoritos,
    )


def _cmd_favoritos(args: argparse.Namespace) -> int:
    return _repetir_every(args, "sync-favorites", lambda: _sync_favoritos_uma_vez(args))


def _sync_playlist_uma_vez(args: argparse.Namespace) -> int:
    if not getattr(args, "alvo", ""):
        raise DeezerUltraError("uso: dzdl sync-playlist <url da playlist>")
    settings = _settings(args)
    _aplicar_flags(args, settings)
    cliente = _cliente(args, settings)
    ref = resolver_referencia(args.alvo, proxy=settings.proxy)
    # Sync sempre consulta a playlist atual, nunca o cache de
    # planejamento (rodada --every precisa ver mudança na conta).
    playlist = cliente.playlist(ref.id)
    if not playlist.faixas:
        if _eh_atalho(args):
            atalho_mod.registrar_aviso(playlist.titulo or "Playlist", "playlist vazia; nada removido")
        else:
            print("sync-playlist: playlist vazia; nada sincronizado e nada local removido")
        return 0
    return _sync_colecao(
        args,
        settings,
        cliente,
        nome=playlist.titulo,
        colecao_bruta=playlist.faixas,
        chave_estado=f"playlist:{playlist.id}",
        rotulo="sync-playlist",
        contexto=f"playlist-id:{playlist.id}:{playlist.titulo}",
        capa_url=playlist.capa_url,
    )


def _cmd_sync_playlist(args: argparse.Namespace) -> int:
    return _repetir_every(args, "sync-playlist", lambda: _sync_playlist_uma_vez(args))


def _cmd_watch(args: argparse.Namespace) -> int:
    """Observa a pasta e completa letras de áudios novos/alterados.

    Não é alias de favoritos: varre a pasta (``alvo`` ou a de
    download), processa quem está sem letra e, sem ``--uma-vez``,
    continua observando mudanças (mtime/tamanho) a cada
    ``--intervalo`` segundos ou ``--every`` minutos. Ctrl+C sai 130.
    """
    settings = _settings(args)
    _aplicar_flags(args, settings)
    pasta = os.path.expanduser(getattr(args, "alvo", "") or settings.directory)
    if not os.path.isdir(pasta):
        raise DeezerUltraError(f"watch: pasta não encontrada: {pasta}")
    intervalo = float(getattr(args, "intervalo", 5.0) or 5.0)
    if getattr(args, "every", None):
        intervalo = max(1, int(args.every)) * 60.0
    trabalhadores = getattr(args, "max_workers", None) or settings.max_workers
    vistos: dict[str, tuple[float, int]] = {}
    primeira = True
    while True:
        atuais: dict[str, tuple[float, int]] = {}
        for caminho in listar_audio(pasta):
            try:
                info = os.stat(caminho)
            except OSError:
                continue
            atuais[caminho] = (info.st_mtime, info.st_size)
        alvos = [
            caminho for caminho, assinatura in atuais.items() if primeira or vistos.get(caminho) != assinatura
        ]
        vistos = atuais
        if alvos:
            resultados = _paralelo_limite(
                alvos,
                lambda caminho: (
                    caminho,
                    *_processar_letra_arquivo(
                        args,
                        settings,
                        caminho,
                        force=bool(getattr(args, "force", False)),
                        dry_run=bool(getattr(args, "dry_run", False)),
                    ),
                ),
                trabalhadores,
            )
            for caminho, estado, fonte in resultados:
                if estado == "gravada":
                    print(f"watch: letra gravada ({fonte}): {caminho}")
                elif estado == "sem-letra":
                    print(f"watch: sem letra nos provedores: {caminho}")
            gravadas = sum(1 for _c, estado, _f in resultados if estado == "gravada")
            print(f"watch: {len(alvos)} arquivo(s) conferido(s), {gravadas} letra(s) gravada(s) em {pasta}")
        primeira = False
        if getattr(args, "uma_vez", False):
            return 0
        print(f"watch: observando {pasta} a cada {intervalo:g}s (Ctrl+C para parar)")
        time.sleep(max(0.1, intervalo))


def _filtrar_importacao(
    cliente: ClienteDeezer, settings: settings_mod.Settings, faixas: list[Faixa]
) -> tuple[list[Faixa], int]:
    """Filtros do perfil na importação, igual ao ``dl`` de faixa.

    ``albums_only`` recusa faixa avulsa; data/gravadora cortam com
    enriquecimento quando a faixa casada não traz o dado (sem prova,
    fora do filtro). Devolve (mantidas, cortadas) — nunca ignora a
    preferência em silêncio (review devin PR #21).
    """
    if settings.albums_only:
        return [], len(faixas)
    if settings.since_date or settings.before_date:
        sem_data = [f for f in faixas if not f.data and not f.ano]
        if sem_data:

            def _enriquecer_data(faixa: Faixa) -> Faixa:
                try:
                    completa = cliente.faixa(faixa.id)
                    faixa.data, faixa.ano = completa.data, completa.ano
                except Exception:
                    pass
                return faixa

            _paralelo_limite(sem_data, _enriquecer_data, settings.max_workers)
        mantidas = [f for f in faixas if _data_no_intervalo(f.data, f.ano, settings)]
    else:
        mantidas = list(faixas)
    if settings.filter_label:
        sem_gravadora = [f for f in mantidas if not f.gravadora and f.album_id]
        if sem_gravadora:

            def _enriquecer_gravadora(faixa: Faixa) -> Faixa:
                try:
                    faixa.gravadora = cliente.album_info(faixa.album_id).gravadora
                except Exception:
                    pass
                return faixa

            _paralelo_limite(sem_gravadora, _enriquecer_gravadora, settings.max_workers)
        mantidas = [f for f in mantidas if _gravadora_confere(f.gravadora, settings)]
    return mantidas, len(faixas) - len(mantidas)


def _cmd_import_playlist(args: argparse.Namespace) -> int:
    """Importa TXT/CSV/JSON/manifesto v1 p/ a pasta da playlist.

    Matching igual aos irmãos: ID do Deezer direto, ISRC exato,
    depois fuzzy ``artista título`` (75% aceita, 60-75% pergunta no
    terminal ou aceita com ``--auto``, abaixo pula). Menu no
    terminal ([1] baixar p/ a pasta, [0] cancelar) salvo
    ``--auto``/``--force``/``--atalho``/sem TTY; ``--dry-run`` só
    mostra o matching. ``--name`` nomeia a pasta da playlist.
    Criar a playlist na conta Deezer não tem rota verificada neste
    cliente (só lê conta), então o destino é a pasta local + M3U,
    como a opção 1 do qobuz/tidal.
    """
    from deezer_dl.cli import colecoes as col
    from deezer_dl.ui import retroativos as _retro

    caminho = os.path.expanduser(args.arquivo)
    leitura = col.ler_playlist_import(caminho)
    nome = (getattr(args, "name", "") or "").strip() or leitura.nome
    settings = _settings(args)
    _aplicar_flags(args, settings)
    cliente = _cliente(args, settings)
    atalho = _eh_atalho(args)
    dry_run = bool(getattr(args, "dry_run", False))
    auto = bool(getattr(args, "auto", False))
    plano_previa = planejar_playlist(settings, cliente, nome, [], colecao_completa=[])
    if not atalho:
        _resolver_ui_layout(args, settings)
        ap = _apresentacao(settings)
        linhas_menu: list[str] = []
        if not dry_run and not auto and not getattr(args, "force", False) and _terminal_interativo():
            linhas_menu = [
                "O que deseja fazer?",
                "[1] Baixar faixas (matching no Deezer → pasta da playlist)",
                "[0] Cancelar",
                "Conta Deezer: sem rota verificada p/ criar playlist; destino é a pasta local.",
            ]
        _retro.emitir(
            ap.painel(
                "IMPORTAR PLAYLIST",
                pares=[
                    ("Playlist", nome),
                    ("Origem", leitura.origem),
                    ("Faixas", len(leitura.entradas)),
                    ("Pasta", destino_curto(plano_previa.pasta)),
                ],
                linhas=linhas_menu,
            )
        )
        if linhas_menu:
            while True:
                try:
                    escolha = input("Escolha (0-1): ").strip()
                except (EOFError, KeyboardInterrupt):
                    escolha = "0"
                if escolha in ("0", "1"):
                    break
                print("[!] escolha entre 0 e 1", file=sys.stderr)
            if escolha == "0":
                print("import-playlist: cancelado; nada baixado")
                return 0
    matches: list[col.MatchImport] = []
    for posicao, entrada in enumerate(leitura.entradas, 1):
        match = col.casar_entrada(cliente, entrada, posicao)
        if match.via == "duvida":
            if auto:
                match.via = "fuzzy"
            elif not dry_run and not atalho and not getattr(args, "force", False) and _terminal_interativo():
                print(
                    f"{col.indice_texto(posicao, len(leitura.entradas))} "
                    f"Dúvida ({match.score * 100:.0f}%): {entrada.nome()} → {match.nome_resultado()}"
                )
                try:
                    resposta = input("Baixar esta faixa mesmo assim? [s/N]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    resposta = ""
                match.via = "fuzzy" if resposta in ("s", "sim", "y", "yes") else "sem-match"
                if match.via == "sem-match":
                    match.resultado = None
            else:
                # Sem terminal/Atalho/dry-run: dúvida não baixa em
                # silêncio; --auto é quem aceita 60-75%.
                match.via = "duvida"
        matches.append(match)
    casadas = [m for m in matches if m.casada and m.via != "duvida"]
    duvidas = [m for m in matches if m.via == "duvida"]
    sem_match = [m for m in matches if not m.casada]
    if not atalho:
        ap = _apresentacao(settings)
        blocos: list[Any] = []
        for match in matches:
            if match.casada and match.via != "duvida":
                detalhe = {"id": "ID direto", "isrc": "ISRC exato"}.get(
                    match.via, f"fuzzy {match.score * 100:.0f}%"
                )
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [(match.nome_resultado(), "alterado", [("Resultado", detalhe)])],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
            elif match.via == "duvida":
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                match.entrada.nome(),
                                "atencao",
                                [
                                    (
                                        "Resultado",
                                        f"dúvida {match.score * 100:.0f}%: {match.nome_resultado()} "
                                        "(--auto aceita)",
                                    )
                                ],
                            )
                        ],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
            else:
                motivo = match.erro or f"sem correspondência (melhor {match.score * 100:.0f}%)"
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [(match.entrada.nome(), "erro", [("Resultado", motivo)])],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
        blocos.append(
            ap.painel(
                "PRÉVIA DA IMPORTAÇÃO" if dry_run else "MATCHING",
                pares=[
                    ("Playlist", nome),
                    ("Encontradas", f"{len(casadas)} de {len(matches)}"),
                    ("Dúvidas 60-75%", len(duvidas)),
                    ("Sem correspondência", len(sem_match)),
                ],
                linhas=["Prévia: nada baixado nem gravado."] if dry_run else [],
            )
        )
        _retro.emitir(*blocos)
    if dry_run:
        return 0 if casadas else 1
    if atalho:
        # No Atalho não há lista/painel: dúvida e sem-match entram
        # nomeados no resumo total, sem inflar as contagens.
        for match in duvidas:
            atalho_mod.registrar_aviso(
                match.entrada.nome(),
                f"dúvida {match.score * 100:.0f}% não baixada (--auto aceita)",
            )
        for match in sem_match:
            atalho_mod.registrar_aviso(match.entrada.nome(), match.erro or "sem correspondência")
    if not casadas:
        if atalho and not (duvidas or sem_match):
            atalho_mod.registrar_aviso(nome, "nenhuma faixa encontrada no Deezer")
        return 1

    # Faixas completas em paralelo; posição/total são os da origem
    # ([03/16] real), mesmo quando alguma entrada não casou.
    def _faixa_import(match: col.MatchImport) -> Faixa | Exception:
        if match.faixa is not None:
            return match.faixa
        try:
            return cliente.faixa(match.deezer_id())
        except Exception as exc:
            return exc

    buscadas = _paralelo_limite(casadas, _faixa_import, settings.max_workers)
    faixas: list[Faixa] = []
    ids_vistos: set[str] = set()
    codigo = 0
    for match, buscada in zip(casadas, buscadas, strict=True):
        if isinstance(buscada, Exception):
            codigo |= 1
            if atalho:
                atalho_mod.registrar_aviso(match.nome_resultado(), f"falha: {buscada}")
            else:
                print(f"[!] {match.nome_resultado()}: {buscada}", file=sys.stderr)
            continue
        if buscada.id in ids_vistos:
            continue  # duplicada na origem: baixa uma vez, na 1ª posição
        ids_vistos.add(buscada.id)
        buscada.numero = match.posicao
        buscada.total_faixas = len(matches)
        faixas.append(buscada)
    if not faixas:
        return 1
    faixas, cortadas_filtro = _filtrar_importacao(cliente, settings, faixas)
    if cortadas_filtro:
        motivo_filtro = (
            "albums_only ligado: faixa avulsa recusada"
            if settings.albums_only
            else "fora dos filtros de data/gravadora do perfil"
        )
        if atalho:
            atalho_mod.registrar_aviso(nome, f"{cortadas_filtro} faixa(s) {motivo_filtro}")
        else:
            print(f"import-playlist: {cortadas_filtro} faixa(s) {motivo_filtro}")
        codigo |= 3
    if not faixas:
        return codigo or 3
    faixas = _filtrar_blacklist(args, settings, faixas)
    if not faixas:
        if atalho:
            atalho_mod.registrar_aviso(nome, "todas as faixas na blacklist")
        return codigo
    plano = planejar_playlist(settings, cliente, nome, faixas, colecao_completa=faixas)
    codigo |= _executar_plano(
        args,
        settings,
        cliente,
        plano,
        titulo=nome,
        subtitulo=f"{len(faixas)} de {len(matches)} faixa(s) importada(s)",
        playlist=True,
        contexto=f"playlist:{nome}",
    )
    if sem_match or duvidas:
        codigo |= 1
    return codigo


def _cmd_export_playlist(args: argparse.Namespace) -> int:
    """Manifesto Ultra Playlist v1 (igual qobuz/tidal), só metadados.

    ``--force`` sobrescreve o manifesto atual sem prompt e repetir
    gera os mesmos bytes; ``--force --dry-run`` é só prévia;
    ``--json`` imprime só o manifesto em JSON puro.
    """
    from deezer_dl.cli import colecoes as col

    destino = os.path.expanduser(args.output)
    if os.path.isdir(os.path.expanduser(args.alvo)):
        pasta = os.path.expanduser(args.alvo)
        nome = os.path.basename(os.path.normpath(pasta)) or "Playlist"

        def _arquivada(item: dict[str, object]) -> bool:
            # _removidas/_duplicatas dentro da pasta são arquivo, não
            # coleção atual; apontar direto p/ elas exporta o arquivo.
            if nome in (col.PASTA_REMOVIDAS, "_duplicatas"):
                return False
            relativo = os.path.relpath(str(item.get("caminho") or ""), pasta)
            return any(parte in (col.PASTA_REMOVIDAS, "_duplicatas") for parte in relativo.split(os.sep)[:-1])

        faixas = [
            {
                "title": str(item.get("titulo") or "")
                or os.path.splitext(os.path.basename(str(item.get("caminho") or "")))[0],
                "artist": str(item.get("artista") or ""),
                "album": str(item.get("album") or ""),
                "isrc": str(item.get("isrc") or ""),
            }
            for item in indice_local(pasta)
            if not _arquivada(item)
        ]
    else:
        settings = _settings(args)
        ref = resolver_referencia(args.alvo, proxy=settings.proxy)
        playlist = _cliente(args, settings).playlist(ref.id)
        nome = playlist.titulo
        faixas = [
            {"title": f.titulo, "artist": f.artista, "album": f.album, "isrc": f.isrc}
            for f in playlist.faixas
        ]
    payload = col.manifesto_v1(nome, faixas)
    if not payload["tracks"]:
        raise DeezerUltraError("playlist vazia: nenhum manifesto gravado")
    if getattr(args, "dry_run", False):
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                f"export-playlist: prévia de '{nome}' ({len(payload['tracks'])} faixa(s)) "
                f"p/ {destino}; nada gravado"
            )
        return 0
    col.gravar_manifesto(destino, payload, force=bool(getattr(args, "force", False)))
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"export-playlist: {len(payload['tracks'])} faixa(s) em {destino}")
    return 0


def _cmd_hooks(args: argparse.Namespace) -> int:
    """Eventos/hooks configurados, sem executar nada (paridade irmãos).

    Segredo nunca aparece: webhook/ntfy mostram só ligado/desligado
    (o tópico/URL pode carregar token).
    """
    settings = _settings(args)
    _resolver_ui_layout(args, settings)
    cfg, avisos = automacao_mod.carregar(
        settings, args, segredos_ini=settings_mod.ler_segredos_automacao(_pasta_perfil(args))
    )
    ap = _apresentacao(settings)
    pares = [
        ("events_file", cfg.eventos_arquivo or "(desligado)"),
        ("on_complete", cfg.on_complete or "(desligado)"),
        ("on_error", cfg.on_error or "(desligado)"),
        ("on_finish", cfg.on_finish or "(desligado)"),
        ("hook_timeout", f"{cfg.timeout_comando:g}s"),
        ("hook_http_timeout", f"{cfg.timeout_http:g}s"),
        ("webhook", "ligado (URL não exibida)" if cfg.webhook_url else "(desligado)"),
        ("webhook_events", ", ".join(cfg.webhook_eventos)),
        ("ntfy", "ligado (tópico não exibido)" if cfg.ntfy else "(desligado)"),
        ("ntfy_events", ", ".join(cfg.ntfy_eventos)),
        ("rescan", ", ".join(cfg.rescan) if cfg.rescan else "(desligado)"),
        ("subsonic_url", cfg.subsonic_url or "(desligado)"),
        ("plex_url", cfg.plex_url or "(desligado)"),
        ("jellyfin_url", cfg.jellyfin_url or "(desligado)"),
        ("blacklist", settings.blacklist),
    ]
    from deezer_dl.ui import retroativos as _retro

    _retro.emitir(
        ap.painel("HOOKS", pares=pares, linhas=avisos),
        ap.resumo(
            "Resumo",
            [("Hooks", sum(1 for _n, v in pares if v != "(desligado)"), "ligado(s)")],
            conclusao="Hooks exibidos (segredo nunca aparece)",
            comando="dzdl config set on_complete <comando>",
            rotulo_comando="Para configurar",
            sufixo_comando="(idem on_error/on_finish/events_file/rescan)",
        ),
    )
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    import urllib.error
    import urllib.request

    url = "https://pypi.org/pypi/deezer-dl-ultra/json"
    try:
        with urllib.request.urlopen(url, timeout=5) as resposta:
            dados = json.load(resposta)
        ultima = str(dados.get("info", {}).get("version", ""))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            mensagem = "ainda não publicado no PyPI (primeira release pendente)"
            print(
                json.dumps({"atual": __version__, "ultima": None, "estado": mensagem}, ensure_ascii=False)
                if args.json
                else f"update: {mensagem}"
            )
            return 0
        raise DeezerUltraError(f"não foi possível verificar atualização: HTTP {exc.code}") from exc
    except OSError as exc:
        raise DeezerUltraError(f"não foi possível verificar atualização: {exc}") from exc
    nova = bool(ultima) and ultima != __version__
    if args.json:
        print(json.dumps({"atual": __version__, "ultima": ultima, "nova": nova}, ensure_ascii=False))
    else:
        settings_up = _settings(args)
        ap_up = _apresentacao(settings_up)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_up.painel(
                "ATUALIZAÇÃO",
                pares=[("Atual", __version__), ("Última", ultima or "desconhecida")],
            ),
            ap_up.resumo(
                "Resumo",
                [("Nova versão", "sim" if nova else "não", "")],
                conclusao=f"Update: atual {__version__}, última {ultima or 'desconhecida'}",
                status_conclusao="atencao" if nova else "alterado",
                comando="pip install -U deezer-dl-ultra" if nova else "",
                rotulo_comando="Para atualizar",
            ),
        )
    return 10 if (args.check and nova) else 0


_ACOES_LIBRARY = ("listar", "resumo", "artistas", "albuns", "sem-letra", "sem-tags")


def _pasta_local(args: argparse.Namespace, settings: settings_mod.Settings) -> str:
    if getattr(args, "comando", "") == "library":
        argumentos = list(getattr(args, "argumentos", []) or [])
        args.acao_library = "resumo"
        if argumentos and argumentos[0] in _ACOES_LIBRARY:
            args.acao_library = argumentos.pop(0)
        args.pasta = argumentos[0] if argumentos else ""
    pasta = getattr(args, "pasta", "") or settings.directory
    pasta = os.path.expanduser(pasta)
    if args.comando == "inspect":
        if not os.path.exists(pasta):
            raise DeezerUltraError(f"arquivo ou pasta não encontrado: {pasta}")
    elif not os.path.isdir(pasta):
        raise DeezerUltraError(
            f"pasta não encontrada: {pasta} (configure com "
            "dzdl config set directory <pasta> ou passe a pasta no comando)"
        )
    return pasta


def _saidas_letra_faltantes(settings, caminho: str, tags_arquivo: dict) -> list[tuple[str, str]]:
    """Saídas (local, formato) pedidas que ainda faltam p/ a faixa.

    Local e formato são independentes: ``.lrc`` existente não impede
    gerar o ``.ttml`` nem a letra embutida que faltam (review devin).
    Embutida reconhece o quadro nativo (USLT no MP3, ©lyr no M4A)
    via ``letra_embutida``, não só a tag simplificada.
    """
    from deezer_dl.biblioteca.local import _primeira, letra_embutida

    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    base = os.path.splitext(caminho)[0]
    faltantes: list[tuple[str, str]] = []
    for local in locais:
        for formato in formatos:
            if local == "arquivo":
                existe = os.path.isfile(base + "." + formato)
            elif formato == "ttml":
                existe = bool(_primeira(tags_arquivo, "lyrics_ttml"))
            else:
                existe = bool(letra_embutida(caminho))
            if not existe:
                faltantes.append((local, formato))
    return faltantes


def _letra_ja_existe(settings, caminho: str, tags_arquivo: dict) -> bool:
    """Todas as saídas pedidas já preenchidas?"""
    return not _saidas_letra_faltantes(settings, caminho, tags_arquivo)


def _atualizar_origem_letra(caminho: str, origem: str) -> None:
    """Grava só o slot LETRA do COMMENT, preservando todo o resto.

    FLAC/Opus/Ogg (Vorbis), MP3 (quadro COMM) e M4A (átomo ©cmt):
    valores extras de comentário ficam intactos (review devin).
    """
    from ultra_core.comentario import mesclar_comentario

    from deezer_dl.tags.escrita import ler_comentario

    novo = mesclar_comentario(ler_comentario(caminho), {"letra": origem})
    minusculo = caminho.lower()
    if minusculo.endswith((".flac", ".opus", ".ogg")):
        audio: Any
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(caminho)
        elif minusculo.endswith(".opus"):
            from mutagen.oggopus import OggOpus

            audio = OggOpus(caminho)
        else:
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(caminho)
        chave = "COMMENT" if "COMMENT" in audio or "DESCRIPTION" not in audio else "DESCRIPTION"
        valores = list(audio.get(chave, []))
        audio[chave] = [novo, *valores[1:]]
        audio.save()
    elif minusculo.endswith(".mp3"):
        from mutagen.id3 import COMM
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        if audio_mp3.tags is None:
            audio_mp3.add_tags()
        assert audio_mp3.tags is not None
        quadros = audio_mp3.tags.getall("COMM")
        if quadros:
            # Gerenciado = quadro sem descrição; os demais ficam.
            alvo = next((q for q in quadros if not getattr(q, "desc", "")), quadros[0])
            alvo.text = [novo]
        else:
            audio_mp3.tags.add(COMM(encoding=3, lang="por", desc="", text=novo))
        audio_mp3.save()
    elif minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4

        audio_mp4 = MP4(caminho)
        if audio_mp4.tags is None:
            audio_mp4.add_tags()
        assert audio_mp4.tags is not None
        valores = list(audio_mp4.tags.get("\xa9cmt", []))
        audio_mp4.tags["\xa9cmt"] = [novo, *valores[1:]]
        audio_mp4.save()


def _processar_letra_arquivo(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    caminho: str,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> tuple[str, str]:
    """Letra retroativa de um arquivo: (estado, fonte).

    Estado: ``gravada``/``existente``/``sem-letra``/``sem-tags``/
    ``dry-run``. Mesma matriz formato x local do download; saída
    existente nunca é regravada sem ``force``.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags
    from deezer_dl.letras.servico import buscar_e_gravar, origem_letra

    tags_arquivo = _tags(caminho)
    faixa_local = Faixa(
        id=_primeira(tags_arquivo, "deezer_id"),
        titulo=_primeira(tags_arquivo, "title"),
        artista=_primeira(tags_arquivo, "artist", "albumartist"),
        album=_primeira(tags_arquivo, "album"),
        isrc=_primeira(tags_arquivo, "isrc"),
        upc=_primeira(tags_arquivo, "upc"),
    )
    if not faixa_local.titulo or not faixa_local.artista:
        return "sem-tags", ""
    if dry_run:
        return "dry-run", ""
    faltantes = _saidas_letra_faltantes(settings, caminho, tags_arquivo)
    if not force and not faltantes:
        return "existente", ""
    total_saidas = (2 if settings.lyrics_location == "ambos" else 1) * (
        2 if settings.lyrics_format == "ambos" else 1
    )
    if force or len(faltantes) == total_saidas:
        resultado_letra: dict[str, object] = buscar_e_gravar(settings, faixa_local, caminho)
    else:
        import dataclasses

        resultado_letra = {"success": False, "source": None}
        for local_falta, formato_falta in faltantes:
            parcial = dataclasses.replace(settings, lyrics_location=local_falta, lyrics_format=formato_falta)
            parcial_resultado = buscar_e_gravar(parcial, faixa_local, caminho)
            if parcial_resultado.get("success"):
                resultado_letra = parcial_resultado
    # Fallback nativo só nas saídas que ainda faltam (recalculadas
    # depois dos provedores): sem --force ele nunca recebe a matriz
    # completa, senão sobrescreve a letra embutida editada à mão ao
    # completar só o .lrc (review devin PR #7). Com --force e
    # provedor sem resultado, a matriz completa é o pedido.
    restantes = _saidas_letra_faltantes(settings, caminho, _tags(caminho))
    if faixa_local.id and (restantes or (force and not resultado_letra.get("success"))):
        try:
            import dataclasses

            from deezer_dl.letras.servico import gravar_letra_nativa

            texto_nativo, sync_nativo = _cliente(args, settings).buscar_letra(faixa_local.id)
            if texto_nativo:
                if force and not resultado_letra.get("success"):
                    resultado_letra = gravar_letra_nativa(
                        settings, faixa_local, caminho, texto_nativo, sync_nativo
                    )
                else:
                    for local_falta, formato_falta in restantes:
                        parcial = dataclasses.replace(
                            settings, lyrics_location=local_falta, lyrics_format=formato_falta
                        )
                        nativo = gravar_letra_nativa(parcial, faixa_local, caminho, texto_nativo, sync_nativo)
                        if nativo.get("success"):
                            resultado_letra = nativo
        except Exception:
            pass
    if resultado_letra.get("success"):
        origem = origem_letra(resultado_letra)
        if origem:
            try:
                _atualizar_origem_letra(caminho, origem)
            except Exception:
                pass
        return "gravada", str(resultado_letra.get("source") or "provedor")
    return "sem-letra", ""


def _capas_retroativas(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    *,
    limite: int | None,
    trabalhadores: int,
    forcar: bool,
    dry_run: bool,
    ao_processar=None,
    arquivos: list[str] | None = None,
) -> tuple[int, list[str]]:
    """Capas do catálogo embutidas retroativamente (``--covers-only``).

    Só arquivo com DEEZER_ID e sem capa (``--force-covers`` refaz);
    busca da faixa/capa em paralelo limitado, uma capa por álbum.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags

    if arquivos is None:
        arquivos = listar_audio(pasta)
        if limite is not None:
            arquivos = arquivos[: max(0, limite)]
    candidatos: list[tuple[str, str]] = []
    for caminho in arquivos:
        faixa_id = _primeira(_tags(caminho), "deezer_id")
        if faixa_id and (forcar or not tem_capa(caminho)):
            candidatos.append((caminho, faixa_id))
    if not candidatos:
        return 0, []
    cliente = _cliente(args, settings)
    capas_por_album: dict[str, bytes | None] = {}
    import threading

    trava_capas = threading.Lock()

    def buscar(candidato: tuple[str, str]) -> tuple[str, bytes | None, str]:
        caminho, faixa_id = candidato
        try:
            faixa = cliente.faixa(faixa_id)
            chave = faixa.album_id or faixa.id
            with trava_capas:
                capa = capas_por_album.get(chave)
                conhecida = chave in capas_por_album
            if not conhecida:
                # Mesma prioridade do download: Apple HQ primeiro,
                # capa do Deezer só como última opção.
                import dataclasses

                from deezer_dl.downloads.capa import buscar_capa_album

                capa, _origem = buscar_capa_album(
                    dataclasses.replace(settings, embed_art=True), cliente, [faixa]
                )
                with trava_capas:
                    capas_por_album[chave] = capa
            if not capa:
                return caminho, None, f"{caminho}: nenhuma capa encontrada para a faixa {faixa_id}"
            return caminho, capa, ""
        except Exception as exc:
            return caminho, None, f"{caminho}: {exc}"

    gravadas = 0
    erros: list[str] = []
    for caminho, capa, erro in _paralelo_limite(candidatos, buscar, trabalhadores):
        if erro or not capa:
            erros.append(erro or f"{caminho}: capa vazia")
            continue
        try:
            if embutir_capa(caminho, capa, dry_run=dry_run, forcar=forcar):
                gravadas += 1
        except Exception as exc:
            erros.append(f"{caminho}: {exc}")
            continue
        # Embutir muda a assinatura do arquivo: quem chamou renova
        # o checkpoint da etapa anterior já, por arquivo (review
        # devin PR #8).
        if ao_processar is not None and not dry_run:
            ao_processar(caminho)
    return gravadas, erros


def _curto(caminho: str, pasta: str = "") -> str:
    """Caminho curto p/ painel/lista retroativa (JSON segue completo)."""
    from deezer_dl.cli.navegador import caminho_curto

    if pasta and os.path.isdir(pasta):
        relativo = os.path.relpath(caminho, pasta)
        if not relativo.startswith(".." + os.sep):
            return relativo
    return caminho_curto(caminho)


def _tags_catalogo_retroativas(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    arquivos: list[str],
    *,
    multi: bool,
    dry_run: bool,
    omitir: tuple[str, ...],
    trabalhadores: int,
    detalhes: dict[str, list[tuple[str, list[str]]]],
    cliente: object = None,
    ao_processar: object = None,
    ao_falhar: object = None,
    continuo: bool = False,
    preservar_numeracao: bool = False,
    atualizar_capas: bool = True,
) -> tuple[int, list[str], dict[str, int]]:
    """Retag completo pelo catálogo Deezer, igual qobuz/tidal.

    Só arquivo com DEEZER_ID; uma busca por faixa e álbum
    reaproveitado (1 consulta/álbum). Grava o conjunto completo
    via ``montar_tags``/``gravar`` (título, artistas, álbum,
    número/disco, gênero, data, gravadora, copyright, tipo,
    créditos, ISRC, UPC, BPM, explícita, IDs/links, COMMENT
    mesclado preservando qualidade/capa/letra/notas) e capa
    embutida só quando ausente (Apple primeiro, Deezer último).
    Valor ausente nunca apaga existente; segunda passada sem
    diff não regrava nada (idempotente). Diff por arquivo em
    ``detalhes``, nome uma vez por arquivo no painel.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags, tem_capa
    from deezer_dl.tags import escrita as _escrita

    candidatos: list[tuple[str, str]] = []
    for caminho in arquivos:
        faixa_id = _primeira(_tags(caminho), "deezer_id")
        if faixa_id:
            candidatos.append((caminho, faixa_id))
    if not candidatos:
        return 0, [], {}
    cliente_real = cliente or _cliente(args, settings)
    import threading

    trava_album = threading.Lock()
    albuns_cache: dict[str, object] = {}
    pastas_playlist: dict[str, bool] = {}

    def _pasta_e_playlist(pasta_arquivo: str) -> bool:
        with trava_album:
            if pasta_arquivo in pastas_playlist:
                return pastas_playlist[pasta_arquivo]
        resultado = False
        try:
            with open(os.path.join(pasta_arquivo, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
                for linha in fh:
                    if linha.startswith("#contexto:playlist"):
                        resultado = True
                        break
        except OSError:
            resultado = False
        with trava_album:
            pastas_playlist[pasta_arquivo] = resultado
        return resultado

    capas_cache: dict[str, tuple[bytes | None, str]] = {}

    def _album_info(album_id: str) -> tuple[object, str]:
        """``(info, erro)``: falha de consulta ≠ álbum sem metadados.

        Sem essa distinção, faixa incompleta ganhava checkpoint e
        nunca era retomada (review devin PR #13).
        """
        with trava_album:
            if album_id in albuns_cache:
                return albuns_cache[album_id]  # type: ignore[return-value]
        info: object = None
        erro = ""
        buscar_info = getattr(cliente_real, "album_info", None)
        if album_id and callable(buscar_info):
            try:
                info = buscar_info(album_id)
            except Exception as exc:
                erro = str(exc)
        with trava_album:
            albuns_cache[album_id] = (info, erro)
        return info, erro

    def _capa_album(faixa: object) -> tuple[bytes | None, str]:
        chave = str(getattr(faixa, "album_id", "") or getattr(faixa, "id", ""))
        with trava_album:
            if chave in capas_cache:
                return capas_cache[chave]
        capa: bytes | None = None
        origem = ""
        try:
            import dataclasses

            from deezer_dl.downloads.capa import buscar_capa_album

            capa, origem = buscar_capa_album(
                dataclasses.replace(settings, embed_art=True),
                cliente_real,
                [faixa],  # type: ignore[list-item]
            )
        except Exception:
            capa, origem = None, ""
        with trava_album:
            capas_cache[chave] = (capa, origem)
        return capa, origem

    def buscar(candidato: tuple[str, str]) -> tuple[str, object, str, str, str]:
        caminho, faixa_id = candidato
        try:
            faixa = cliente_real.faixa(faixa_id)  # type: ignore[attr-defined]
        except Exception as exc:
            return caminho, None, "", f"{caminho}: catálogo: {exc}", ""
        # Completa pelo álbum (1 consulta reaproveitada): título,
        # artista do álbum, gênero, data, gravadora, UPC, total,
        # copyright, tipo e capa. Só preenche o que falta.
        incompleto = ""
        info, erro_album = _album_info(str(faixa.album_id or ""))
        if erro_album and not (faixa.genero and faixa.gravadora and faixa.upc):
            incompleto = f"{caminho}: catálogo (álbum): {erro_album}"
        if info is not None:
            faixa.album = faixa.album or str(getattr(info, "titulo", "") or "")
            faixa.artista_album = faixa.artista_album or str(getattr(info, "artista", "") or "")
            if not faixa.artistas_album:
                faixa.artistas_album = list(getattr(info, "artistas", []) or [])
            faixa.genero = faixa.genero or str(getattr(info, "genero", "") or "")
            if not faixa.generos:
                faixa.generos = list(getattr(info, "generos", []) or [])
            faixa.gravadora = faixa.gravadora or str(getattr(info, "gravadora", "") or "")
            faixa.copyright = faixa.copyright or str(getattr(info, "copyright", "") or "")
            faixa.upc = faixa.upc or str(getattr(info, "upc", "") or "")
            faixa.data = faixa.data or str(getattr(info, "data", "") or "")
            faixa.ano = faixa.ano or getattr(info, "ano", None)
            faixa.record_type = faixa.record_type or str(getattr(info, "record_type", "") or "")
            faixa.capa_url = faixa.capa_url or str(getattr(info, "capa_url", "") or "")
            total_album = getattr(info, "total_faixas", None)
            if total_album:
                faixa.total_faixas_album = faixa.total_faixas_album or total_album
                faixa.total_faixas = faixa.total_faixas or total_album
        if continuo or preservar_numeracao:
            # Numeração contínua/preservada é local; catálogo não
            # briga com ela (oscilava a cada execução).
            faixa.numero = None
            faixa.total_faixas = None
        tags_locais = _tags(caminho)
        # Legado sem DEEZER_PLAYLIST_ID: total local maior que o
        # do álbum denuncia numeração de coleção (playlist).
        numero_local = _primeira(tags_locais, "tracknumber")
        _num_loc, _, _tot_loc = numero_local.partition("/")
        total_album_catalogo = faixa.total_faixas_album or faixa.total_faixas or 0
        if _tot_loc.strip().isdigit() and total_album_catalogo and int(_tot_loc) > total_album_catalogo:
            faixa.numero = None
            faixa.total_faixas = None
        playlist_id_local = _primeira(tags_locais, "deezer_playlist_id")
        if playlist_id_local:
            # Playlist baixada: posição/total são da coleção,
            # não do álbum; retag preserva e regrava a origem.
            faixa.numero = None
            faixa.total_faixas = None
            faixa.playlist_id = playlist_id_local
            faixa.playlist_titulo = _primeira(tags_locais, "deezer_playlist_title")
        grupo = f"{faixa.artista_album or faixa.artista} — {faixa.album}".strip(" —")
        return caminho, faixa, grupo, "", incompleto

    alterados = 0
    erros: list[str] = []
    falhas_catalogo: list[str] = []
    por_grupo: dict[str, int] = {}
    for caminho, faixa, grupo, erro, incompleto in _paralelo_limite(candidatos, buscar, trabalhadores):
        if erro or faixa is None:
            falhas_catalogo.append(erro)
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)  # type: ignore[operator]
            continue
        if incompleto:
            # Grava o que veio, mas sem checkpoint: a retomada
            # tenta completar pelo álbum.
            falhas_catalogo.append(incompleto)
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)  # type: ignore[operator]
        antes = _tags(caminho)
        # Capa só quando ausente: existente nunca é refeita no
        # retag comum (--force-covers é o caminho p/ refazer).
        capa: bytes | None = None
        capa_origem = _escrita.origem_do_comentario(caminho, "capa")
        if (
            atualizar_capas
            and settings.embed_art
            and callable(getattr(cliente_real, "baixar_capa", None))
            and not tem_capa(caminho)
        ):
            capa, origem_capa = _capa_album(faixa)
            if capa and origem_capa:
                capa_origem = origem_capa
        try:
            mudancas = _escrita.gravar(
                caminho,
                faixa,
                multi=multi,
                qualidade_real=_escrita.origem_do_comentario(caminho, "qualidade"),
                capa=capa,
                capa_origem=capa_origem,
                letra_origem=_escrita.origem_do_comentario(caminho, "letra"),
                forcar_ordem_comentario=True,
                dry_run=dry_run,
                omitir=omitir,
            )
        except Exception as exc:
            erros.append(f"{caminho}: {exc}")
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)  # type: ignore[operator]
            continue
        if not mudancas:
            if ao_processar is not None and not dry_run and not incompleto:
                ao_processar(caminho)  # type: ignore[operator]
            continue
        alterados += 1
        por_grupo[grupo] = por_grupo.get(grupo, 0) + 1
        depois = _tags(caminho) if not dry_run else antes
        valores = _escrita.montar_tags(
            faixa,
            multi=multi,
            omitir=omitir,
        )
        diffs = []
        for chave in mudancas:
            if chave == "COVER":
                diffs.append(f"COVER: (ausente) -> {capa_origem or 'embutida'}")
                continue
            antigo = "; ".join(antes.get(chave.lower(), [])) or "(vazio)"
            novo = "; ".join(depois.get(chave.lower(), valores.get(chave, []))) or "(vazio)"
            if chave == "COMMENT" and antigo != "(vazio)":
                diffs.append("COMMENT: slots atualizados (ordem canônica)")
            else:
                diffs.append(f"{chave}: {antigo} -> {novo}")
        detalhes.setdefault(grupo, []).append((_curto(caminho, pasta), diffs))
        if ao_processar is not None and not dry_run and not incompleto:
            ao_processar(caminho)  # type: ignore[operator]
    if falhas_catalogo:
        primeiro = falhas_catalogo[0]
        for marcador in (": catálogo (álbum): ", ": catálogo: "):
            if marcador in primeiro:
                primeiro = primeiro.split(marcador, 1)[-1]
                break
        erros.append(
            f"catálogo: {len(falhas_catalogo)} arquivo(s) com retag de catálogo "
            f"incompleto (retomada tenta de novo); primeiro erro: {primeiro}"
        )
    return alterados, erros, por_grupo


def _progresso_retroativo(
    args: argparse.Namespace, pasta: str, modo: str, arquivos: list[str], *, dry: bool, forcar: bool = False
):
    """Abre o progresso do retroativo e filtra resume/incremental.

    Devolve ``(progresso, a_processar, pulados)``. Dry-run lê o
    estado (para mostrar o que pularia) mas nunca grava progresso.
    Sem --resume/--incremental, a execução completa zera a lista ao
    começar e marca cada arquivo: é a base do próximo resume.
    ``forcar`` (--force) ignora os checkpoints na seleção -- eles
    chegavam tarde demais, o filtro já tinha pulado o arquivo --
    mas preserva os feitos ao começar (review devin PR #8).
    """
    from deezer_dl.biblioteca.progresso import Progresso

    base = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    progresso = Progresso.abrir(base, pasta, modo)
    retomar = bool(getattr(args, "resume", False) or getattr(args, "incremental", False)) and not forcar
    if retomar:
        progresso.ligar_pulo()
    a_processar, pulados = progresso.filtrar(arquivos)
    if not dry:
        progresso.comecar(manter_feitos=retomar or forcar)
    return progresso, a_processar, pulados


def _mover_duplicatas(pasta: str, dups: dict[str, list[str]], diario: str, *, dry_run: bool) -> int:
    """Move as sobras (todas menos a 1ª de cada grupo) p/ ``_duplicatas``.

    Nunca apaga e nunca sobrescreve: destino ocupado ganha sufixo.
    O diário JSONL guarda origem->destino p/ ``--desfazer``.
    """
    import shutil

    destino_base = os.path.join(pasta, "_duplicatas")
    movidos = 0
    for caminhos in dups.values():
        # Cópia já em _duplicatas não conta como a que fica: repetir
        # --mover movia a última cópia da biblioteca (devin PR #10).
        fora = [
            c
            for c in sorted(caminhos)
            if os.path.commonpath([os.path.abspath(c), os.path.abspath(destino_base)])
            != os.path.abspath(destino_base)
        ]
        for origem in fora[1:]:
            relativo = os.path.relpath(origem, pasta)
            destino = os.path.join(destino_base, relativo)
            if os.path.abspath(destino) == os.path.abspath(origem):
                continue
            base, ext = os.path.splitext(destino)
            contador = 1
            while os.path.exists(destino):
                contador += 1
                destino = f"{base} ({contador}){ext}"
            movidos += 1
            if dry_run:
                continue
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            shutil.move(origem, destino)
            with open(diario, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"origem": origem, "destino": destino}, ensure_ascii=False) + "\n")
    return movidos


def _desfazer_duplicatas(diario: str, *, dry_run: bool) -> int:
    """Devolve o que ``--mover`` moveu, pelo diário; sem sobrescrever."""
    import shutil

    if not os.path.isfile(diario):
        return 0
    entradas = []
    with open(diario, encoding="utf-8") as fh:
        for linha in fh:
            try:
                entradas.append(json.loads(linha))
            except ValueError:
                continue
    devolvidos = 0
    restantes = []
    for entrada in reversed(entradas):
        origem, destino = str(entrada.get("origem", "")), str(entrada.get("destino", ""))
        if not destino or not os.path.isfile(destino) or os.path.exists(origem):
            restantes.append(entrada)
            continue
        devolvidos += 1
        if dry_run:
            restantes.append(entrada)
            continue
        os.makedirs(os.path.dirname(origem) or ".", exist_ok=True)
        shutil.move(destino, origem)
    if not dry_run:
        with open(diario, "w", encoding="utf-8") as fh:
            for entrada in reversed(restantes):
                fh.write(json.dumps(entrada, ensure_ascii=False) + "\n")
    return devolvidos


def _cmd_local(args: argparse.Namespace) -> int:
    if args.comando == "tags" and (getattr(args, "suggest_names", False) or getattr(args, "report", "")):
        # Só leitura desde o início: nem config/checkpoint grava.
        args.dry_run = True
    settings = _settings(args)
    _resolver_ui_layout(args, settings)
    if (
        args.comando == "inspect"
        and not getattr(args, "pasta", "")
        and not getattr(args, "json", False)
        and not getattr(args, "resumo", False)
        and not getattr(args, "completo", False)
    ):
        from deezer_dl.cli.busca import eh_interativo

        if eh_interativo():
            # Igual qobuz: navegador prompt_toolkit antes de validar
            # a pasta padrão (que pode nem existir ainda).
            from deezer_dl.cli.navegador import navegar

            inicial = settings.directory
            if not os.path.isdir(os.path.expanduser(inicial)):
                inicial = os.getcwd() if os.path.isdir(os.getcwd()) else os.path.expanduser("~")
            escolhido = navegar(inicial, accent=settings.accent_color)
            if not escolhido:
                print("inspect: cancelado")
                return 0
            args.pasta = escolhido
    pasta = _pasta_local(args, settings)
    dry = bool(getattr(args, "dry_run", False))
    quer_json = bool(getattr(args, "json", False))
    limite_local = getattr(args, "limit", None)
    trabalhadores = getattr(args, "max_workers", None) or settings.max_workers
    ap = _apresentacao(settings)
    if args.comando == "library":
        from deezer_dl.ui import retroativos as _retro

        acao = getattr(args, "acao_library", "resumo")
        resumo_bib: dict[str, Any] = biblioteca_resumo(pasta, workers=trabalhadores, limite=limite_local)
        if quer_json:
            print(json.dumps(resumo_bib, ensure_ascii=False, indent=2, default=str))
            return 0
        if acao == "listar":
            itens_bib = []
            for entrada in indice_local(pasta, workers=trabalhadores, limite=limite_local):
                nome = " — ".join(x for x in (str(entrada["artista"]), str(entrada["titulo"])) if x)
                itens_bib.append(
                    (
                        nome or _nome_musica_artista(str(entrada["caminho"])),
                        "inalterado",
                        [("Arquivo", os.path.basename(str(entrada["caminho"])))],
                    )
                )
            _retro.emitir(
                ap.painel("BIBLIOTECA", pares=[("Pasta", _curto(pasta)), ("Arquivos", len(itens_bib))]),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(ap, itens_bib),
                ap.resumo(
                    "Resumo",
                    [("Arquivos", len(itens_bib), "faixa(s) na biblioteca")],
                    conclusao=f"Biblioteca: {len(itens_bib)} arquivo(s)",
                    status_conclusao="alterado",
                ),
            )
            return 0
        if acao in ("artistas", "albuns"):
            fonte = resumo_bib["artistas"] if acao == "artistas" else resumo_bib["albuns"]
            titulo_bib = "ARTISTAS" if acao == "artistas" else "ÁLBUNS"
            _retro.emitir(
                ap.painel(titulo_bib, pares=[("Pasta", _curto(pasta)), ("Total", len(fonte))]),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap,
                    [(nome, "inalterado", [("Faixas", f"{total} faixa(s)")]) for nome, total in fonte],
                ),
                ap.resumo(
                    "Resumo",
                    [(titulo_bib.title(), len(fonte), "na biblioteca")],
                    conclusao=f"{titulo_bib.title()}: {len(fonte)}",
                    status_conclusao="alterado",
                ),
            )
            return 0
        if acao in ("sem-letra", "sem-tags"):
            lista_sem = resumo_bib["sem_letra" if acao == "sem-letra" else "sem_tags"]
            titulo_sem = "SEM LETRA" if acao == "sem-letra" else "SEM TAGS COMPLETAS"
            _retro.emitir(
                ap.painel(titulo_sem, pares=[("Pasta", _curto(pasta)), ("Arquivos", len(lista_sem))]),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap,
                    [
                        (_nome_musica_artista(caminho), "atencao", [("Resultado", titulo_sem.lower())])
                        for caminho in lista_sem
                    ],
                ),
                ap.resumo(
                    "Resumo",
                    [("Arquivos", len(lista_sem), titulo_sem.lower())],
                    conclusao=f"{titulo_sem.title()}: {len(lista_sem)} arquivo(s)",
                    status_conclusao="atencao" if lista_sem else "inalterado",
                    comando=(
                        "dzdl "
                        + (
                            f"--perfil {__import__('shlex').quote(args.perfil)} "
                            if getattr(args, "perfil", "")
                            else ""
                        )
                        + f"{'lyrics' if acao == 'sem-letra' else 'tags'} {__import__('shlex').quote(pasta)}"
                    )
                    if lista_sem
                    else "",
                    rotulo_comando="Para corrigir",
                ),
            )
            return 0
        dados = stats(pasta, limite=limite_local)
        _retro.emitir(
            ap.painel(
                "BIBLIOTECA",
                pares=[
                    ("Pasta", _curto(pasta)),
                    ("Arquivos", str(dados["arquivos"])),
                    ("Tamanho", f"{int(str(dados['bytes'])) / 1e9:.2f} GB".replace(".", ",")),
                    ("Álbuns", str(len(resumo_bib["albuns"]))),
                    ("Artistas", str(len(resumo_bib["artistas"]))),
                ],
            ),
            ap.resumo(
                "Resumo",
                [
                    ("Sem letra", len(resumo_bib["sem_letra"]), "arquivo(s)"),
                    ("Sem tags", len(resumo_bib["sem_tags"]), "arquivo(s)"),
                ],
                conclusao=f"Biblioteca: {dados['arquivos']} arquivo(s)",
                status_conclusao="alterado",
                comando="dzdl library [listar|artistas|albuns|sem-letra|sem-tags]",
                rotulo_comando="Ações",
            ),
        )
    elif args.comando == "stats":
        from deezer_dl.ui import retroativos as _retro

        dados = stats(pasta, limite=limite_local)
        formatos_stats: dict[str, int] = {}
        for caminho in listar_audio(pasta):
            ext = os.path.splitext(caminho)[1].upper().lstrip(".") or "?"
            formatos_stats[ext] = formatos_stats.get(ext, 0) + 1
        dados["formatos"] = dict(sorted(formatos_stats.items()))
        if quer_json:
            print(json.dumps(dados, ensure_ascii=False, indent=2))
        else:
            blocos_stats: list = [
                ap.painel(
                    "ESTATÍSTICAS",
                    pares=[
                        ("Pasta", _curto(str(dados["pasta"]))),
                        ("Arquivos", str(dados["arquivos"])),
                        ("Tamanho", f"{int(str(dados['bytes'])) / 1e9:.2f} GB".replace(".", ",")),
                        ("Formatos", ", ".join(f"{k} ×{v}" for k, v in formatos_stats.items()) or "-"),
                    ],
                )
            ]
            if getattr(args, "artistas", False):
                blocos_stats.append(ap.legenda_cores())
                blocos_stats.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (nome, "inalterado", [("Faixas", f"{total} faixa(s)")])
                            for nome, total in artistas(pasta, workers=trabalhadores, limite=limite_local)[
                                :20
                            ]
                        ],
                    )
                )
            blocos_stats.append(
                ap.resumo(
                    "Resumo",
                    [("Arquivos", dados["arquivos"], "na biblioteca")],
                    conclusao=f"Estatísticas: {dados['arquivos']} arquivo(s)",
                    status_conclusao="alterado",
                )
            )
            _retro.emitir(*blocos_stats)
    elif args.comando == "scan":
        from deezer_dl.ui import retroativos as _retro

        catalogo_caminho = os.path.expanduser(getattr(args, "catalogo", "") or "") or os.path.join(
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "catalogo-local.json"
        )
        catalogo = None
        if os.path.isfile(catalogo_caminho):
            try:
                with open(catalogo_caminho, encoding="utf-8") as fh:
                    bruto = json.load(fh)
                catalogo = bruto if isinstance(bruto, list) else None
            except (OSError, ValueError):
                catalogo = None
        comparacao: dict[str, Any] = comparar_catalogo(
            pasta, catalogo, workers=trabalhadores, limite=limite_local
        )
        if quer_json:
            saida_scan = {k: v for k, v in comparacao.items() if k != "entradas"}
            saida_scan["arquivos_lista"] = [str(e["caminho"]) for e in comparacao["entradas"]]
            print(json.dumps(saida_scan, ensure_ascii=False, indent=2))
        else:
            blocos_scan: list = [
                ap.painel(
                    "SCAN DISCO X CATÁLOGO",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Áudios", str(comparacao["arquivos"])),
                        (
                            "Formatos",
                            ", ".join(f"{k} ×{v}" for k, v in comparacao["formatos"].items()) or "-",
                        ),
                        ("Catálogo", f"{comparacao['catalogo']} entrada(s) em {_curto(catalogo_caminho)}"),
                    ],
                ),
                ap.legenda_cores(),
            ]
            if catalogo is None:
                blocos_scan.append(
                    ap.resumo(
                        "Resumo",
                        [("Catálogo", 0, "sem catálogo local")],
                        conclusao="Scan: sem catálogo local p/ comparar",
                        status_conclusao="atencao",
                        comando="dzdl sync-db",
                        rotulo_comando="Para criar",
                    )
                )
            else:
                catalogo_por_caminho = {
                    str(e.get("caminho") or ""): e for e in catalogo or [] if isinstance(e, dict)
                }
                for titulo_scan, chave_scan in (
                    ("NOVOS NO DISCO", "novos_no_disco"),
                    ("SUMIDOS DO DISCO", "sumidos_do_disco"),
                ):
                    caminhos_scan = comparacao[chave_scan]
                    if caminhos_scan:
                        blocos_scan.append(ap.painel(titulo_scan, pares=[("Arquivos", len(caminhos_scan))]))
                        itens_scan = []
                        for c in caminhos_scan[:20]:
                            entrada_cat = catalogo_por_caminho.get(str(c), {})
                            nome_cat = " - ".join(
                                x
                                for x in (
                                    str(entrada_cat.get("artista") or ""),
                                    str(entrada_cat.get("titulo") or ""),
                                )
                                if x
                            )
                            itens_scan.append(
                                (
                                    nome_cat or _nome_musica_artista(str(c)),
                                    "atencao",
                                    [
                                        ("Resultado", titulo_scan.lower()),
                                        ("Pasta", _curto(os.path.dirname(str(c)), pasta) or "."),
                                    ],
                                )
                            )
                        blocos_scan.extend(_retro.blocos_itens_simples(ap, itens_scan))
                blocos_scan.append(
                    ap.resumo(
                        "Resumo",
                        [
                            ("Novos", len(comparacao["novos_no_disco"]), "no disco"),
                            ("Sumidos", len(comparacao["sumidos_do_disco"]), "do disco"),
                            ("Sem DEEZER_ID", len(comparacao["sem_id"]), "arquivo(s)"),
                            ("Sem ISRC", len(comparacao["sem_isrc"]), "arquivo(s)"),
                        ],
                        conclusao=f"Scan: {comparacao['arquivos']} áudio(s) conferido(s)",
                        status_conclusao="atencao"
                        if comparacao["novos_no_disco"] or comparacao["sumidos_do_disco"]
                        else "alterado",
                    )
                )
            _retro.emitir(*blocos_scan)
    elif args.comando == "duplicates":
        por_isrc = bool(getattr(args, "por_isrc", False))
        diario_dup = os.path.join(pasta, "_duplicatas", ".diario.jsonl")
        from deezer_dl.ui import retroativos as _retro

        if getattr(args, "desfazer", False):
            devolvidos_dup = _desfazer_duplicatas(diario_dup, dry_run=dry)
            _retro.emitir(
                ap.resumo(
                    "Resumo",
                    [("Devolvidos", devolvidos_dup, "arquivo(s)")],
                    conclusao=f"Duplicatas: {devolvidos_dup} arquivo(s) {'seriam devolvidos' if dry else 'devolvido(s)'}",
                )
            )
            return 0
        dups = duplicatas(pasta, por_isrc=por_isrc, workers=trabalhadores, limite=limite_local)
        if quer_json:
            print(json.dumps(dups, ensure_ascii=False, indent=2))
        else:
            movidos_dup = 0
            if getattr(args, "mover", False):
                movidos_dup = _mover_duplicatas(pasta, dups, diario_dup, dry_run=dry)
            blocos_dup: list = [
                ap.painel(
                    "DUPLICATAS",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Critério", "ISRC" if por_isrc else "conteúdo"),
                        ("Grupos", f"{len(dups)} grupo(s)"),
                        ("Modo", "simulação (nada movido)" if dry else "conferência"),
                    ],
                ),
                ap.legenda_cores(),
            ]
            for chave, caminhos in sorted(dups.items()):
                blocos_dup.append(ap.painel("GRUPO", pares=[("Chave", chave), ("Arquivos", len(caminhos))]))
                mantido = next(
                    (c for c in caminhos if "_duplicatas" not in c.split(os.sep)),
                    caminhos[0] if caminhos else "",
                )
                itens_dup = []
                for caminho in caminhos:
                    if "_duplicatas" in caminho.split(os.sep):
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "inalterado",
                                [
                                    ("Resultado", "já em _duplicatas"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                    elif caminho == mantido:
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "inalterado",
                                [
                                    ("Resultado", "mantido"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                    else:
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "atencao",
                                [
                                    ("Resultado", "sobra"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                blocos_dup.extend(_retro.blocos_itens_simples(ap, itens_dup))
            blocos_dup.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Grupos", len(dups), "grupo(s) de duplicatas"),
                        (
                            "Sobras",
                            sum(max(0, len(c) - 1) for c in dups.values()),
                            "arquivo(s) além do mantido",
                        ),
                        ("Movidas", movidos_dup, "sobra(s) p/ _duplicatas"),
                    ],
                    conclusao=f"Duplicatas: {len(dups)} grupo(s) encontrado(s)",
                    comando="dzdl duplicates --desfazer" if movidos_dup and not dry else "",
                    rotulo_comando="Para desfazer",
                )
            )
            _retro.emitir(*blocos_dup)
    elif args.comando == "artists":
        from deezer_dl.ui import retroativos as _retro

        lista = artistas(pasta, workers=trabalhadores, limite=limite_local)
        conta: list[str] = []
        aviso_conta = ""
        if not getattr(args, "sem_sincronizar", False) and auth.tem_login(_pasta_perfil(args)):
            try:
                conta = [a.titulo for a in _cliente(args, settings).favoritos_artistas() if a.titulo]
            except Exception:
                conta = []
            if not conta and not quer_json:
                aviso_conta = "favoritos da conta indisponíveis nesta sessão; só biblioteca local"
        if getattr(args, "modo", "alfabetica") == "sorteio":
            import random

            nomes = sorted({nome for nome, _t in lista} | set(conta), key=str.lower)
            if quer_json:
                print(json.dumps({"sorteado": random.choice(nomes) if nomes else None}, ensure_ascii=False))
            elif nomes:
                sorteado = random.choice(nomes)
                _retro.emitir(
                    ap.painel("ARTISTA SORTEADO", pares=[("Artista", sorteado)]),
                    ap.resumo(
                        "Resumo",
                        [("Candidatos", len(nomes), "artista(s)")],
                        conclusao=f"Artista sorteado p/ conferir: {sorteado}",
                        status_conclusao="alterado",
                    ),
                )
            else:
                _retro.emitir(
                    ap.resumo(
                        "Resumo",
                        [("Candidatos", 0, "artista(s)")],
                        conclusao="Artists: nenhum artista na biblioteca/conta p/ sortear",
                        status_conclusao="atencao",
                    )
                )
            return 0
        if quer_json:
            print(json.dumps({"biblioteca": lista, "conta": conta}, ensure_ascii=False, indent=2))
        else:
            itens_artistas = [
                (nome, "inalterado", [("Faixas", f"{total} faixa(s)")]) for nome, total in lista
            ] + [
                (nome, "info", [("Origem", "favorito da conta")]) for nome in conta if nome not in dict(lista)
            ]
            blocos_artistas: list = [
                ap.painel(
                    "ARTISTAS",
                    pares=[("Pasta", _curto(pasta)), ("Biblioteca", len(lista)), ("Conta", len(conta))],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(ap, itens_artistas),
                ap.resumo(
                    "Resumo",
                    [("Artistas", len(itens_artistas), "na biblioteca/conta")],
                    conclusao=f"Artistas: {len(itens_artistas)}",
                    status_conclusao="atencao" if aviso_conta else "inalterado",
                ),
            ]
            if aviso_conta:
                blocos_artistas.extend(
                    _retro.blocos_itens_simples(ap, [("Conta Deezer", "atencao", [aviso_conta])])
                )
            _retro.emitir(*blocos_artistas)
    elif args.comando == "inspect":
        from deezer_dl.cli.navegador import caminho_curto
        from deezer_dl.ui import retroativos as _retro

        alvos = listar_audio(pasta)
        if limite_local is not None:
            alvos = alvos[: max(0, limite_local)]
        if not alvos and os.path.isdir(pasta):
            _retro.emitir(
                ap.resumo(
                    "Resumo",
                    [("Arquivos", 0, "áudio(s) na pasta")],
                    conclusao=f"Inspect: 0 arquivo(s) de áudio em {caminho_curto(pasta)}",
                    status_conclusao="atencao",
                )
            )
            return 0
        alvos = alvos or [pasta]

        def _inspecionar_um(caminho: str) -> tuple[str, dict[str, object] | None, str]:
            try:
                return caminho, inspecionar(caminho), ""
            except ValueError as exc:
                return caminho, None, str(exc)

        inspecionados = _paralelo_limite(alvos, _inspecionar_um, trabalhadores)
        erros_inspect: list[tuple[str, str]] = []
        resultados: list[dict[str, object]] = []
        blocos_inspect: list = [
            ap.painel(
                "INSPECT",
                pares=[
                    ("Pasta", _curto(pasta)),
                    ("Arquivos", f"{len(alvos)} examinado(s)"),
                    ("Modo", "completo" if getattr(args, "completo", False) else "resumo por arquivo"),
                ],
            ),
            ap.legenda_cores(),
        ]
        itens_inspect = []
        for caminho, dados, erro in inspecionados:
            exibido = os.path.relpath(caminho, pasta) if os.path.isdir(pasta) else os.path.basename(caminho)
            if exibido.startswith(".." + os.sep):
                exibido = caminho_curto(caminho)
            if dados is None:
                erros_inspect.append((exibido, erro))
                continue
            resultados.append(dados)
            if quer_json or getattr(args, "resumo", False):
                continue
            qualidade = str(dados["formato"]).upper()
            if dados["bit_depth"] and dados["sample_rate"]:
                qualidade += f" {dados['bit_depth']}bit/{int(str(dados['sample_rate'])) / 1000:g}kHz".replace(
                    ".", ","
                )
            try:
                from ultra_core.qualidade import sondar_qualidade

                sonda = sondar_qualidade(caminho)
                if sonda is not None and sonda.bitrate_kbps:
                    qualidade += f" {sonda.bitrate_kbps}kbps"
            except Exception:
                pass
            nome = " — ".join(x for x in (str(dados["artista"]), str(dados["titulo"])) if x)
            detalhes_inspect = [
                ("Faixa", nome or "-"),
                ("Álbum", str(dados["album"]) or "-"),
                ("Qualidade", qualidade),
                ("Capa", "embutida" if dados.get("tem_capa") else "ausente"),
                ("Letra", "embutida" if dados["tem_letra"] else "ausente"),
                ("Tags", f"{dados.get('total_tags', 0)} campo(s)"),
            ]
            itens_inspect.append(
                (
                    nome or exibido,
                    "atencao" if not dados.get("tem_capa") or not dados["tem_letra"] else "inalterado",
                    detalhes_inspect,
                )
            )
            if getattr(args, "completo", False):
                from deezer_dl.biblioteca.local import _tags

                tags_arquivo = _tags(caminho)
                duracao = dados.get("duracao")
                blocos_inspect.append(
                    ap.painel(
                        "TÉCNICO",
                        pares=[
                            ("Arquivo", exibido),
                            ("Formato", qualidade),
                            ("Codec", str(dados.get("codec") or "-")),
                            ("Canais", str(dados.get("canais") or "-")),
                            ("Duração", f"{float(str(duracao)):.1f}s".replace(".", ",") if duracao else "-"),
                            (
                                "Tamanho",
                                f"{int(str(dados.get('tamanho_bytes') or 0)) / 1e6:.2f} MB".replace(".", ","),
                            ),
                        ],
                    )
                )
                blocos_inspect.append(
                    ap.painel(
                        f"TAGS ({len(tags_arquivo)} campos)",
                        pares=[
                            (chave.upper(), valor if valor.strip() else "")
                            for chave, valores in sorted(tags_arquivo.items())
                            if chave != "comment"
                            for valor in ["; ".join(valores)]
                        ],
                    )
                )
                comentarios = tags_arquivo.get("comment", [])
                if comentarios:
                    blocos_inspect.append(
                        ap.painel("COMMENT", linhas=ap.linhas_comentario(comentarios, servico="Deezer"))
                    )
                links = [
                    (chave.replace("_", " ").upper(), valores[0])
                    for chave, valores in sorted(tags_arquivo.items())
                    if chave.endswith("_url") and valores
                ]
                if links:
                    blocos_inspect.append(ap.painel_links(links, titulo="LINKS"))
                blocos_inspect.append(
                    ap.painel(
                        "CAPAS E LETRAS",
                        pares=[
                            ("Capa embutida", "sim" if dados.get("tem_capa") else "não"),
                            ("Letra embutida", "sim" if dados["tem_letra"] else "não"),
                        ],
                    )
                )
        if quer_json:
            print(json.dumps(resultados, ensure_ascii=False, indent=2, default=str))
        else:
            formatos: dict[str, int] = {}
            for dados in resultados:
                formatos[str(dados["formato"])] = formatos.get(str(dados["formato"]), 0) + 1
            com_letra = sum(1 for dados in resultados if dados["tem_letra"])
            com_capa = sum(1 for dados in resultados if dados.get("tem_capa"))
            if itens_inspect:
                blocos_inspect.extend(
                    _retro.blocos_itens_simples(ap, itens_inspect, total_verificados=len(alvos))
                )
            if erros_inspect:
                blocos_inspect.extend(
                    _retro.blocos_itens_simples(ap, [(nome, "erro", [erro]) for nome, erro in erros_inspect])
                )
            blocos_inspect.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Arquivos", len(resultados), "inspecionado(s)"),
                        ("Formatos", ", ".join(f"{k} ×{v}" for k, v in sorted(formatos.items())) or "-", ""),
                        ("Com capa", com_capa, "arquivo(s)"),
                        ("Com letra", com_letra, "arquivo(s)"),
                        ("Erros", len(erros_inspect), "arquivo(s) ilegível(is)"),
                    ],
                    conclusao=f"Inspect: {len(resultados)} arquivo(s), {len(erros_inspect)} erro(s)",
                    status_conclusao="atencao" if erros_inspect else "inalterado",
                )
            )
            _retro.emitir(*blocos_inspect)
        return 1 if erros_inspect else 0
    elif args.comando == "tags":
        if getattr(args, "tags_only", False) and getattr(args, "covers_only", False):
            raise DeezerUltraError(
                "tags: --tags-only e --covers-only juntos não fazem sentido (nada foi alterado)"
            )
        if getattr(args, "suggest_names", False) or getattr(args, "report", ""):
            # Igual qobuz: só olhar, nunca gravar nem perguntar.
            args.dry_run = True
        else:
            _escolher_modo_tags(args)
        # Padrão igual qobuz/tidal: tags e capas. --tags-only não
        # pesquisa capa; --covers-only não regrava tag; --offline
        # fica só no retag local (capa preservada).
        quer_capas = bool(not getattr(args, "tags_only", False)) and (
            bool(
                getattr(args, "covers_only", False)
                or getattr(args, "both", False)
                or getattr(args, "force_covers", False)
            )
            or not getattr(args, "offline", False)
        )
        if quer_capas and getattr(args, "offline", False):
            raise DeezerUltraError(
                "tags --offline não busca capa no catálogo; "
                "tire --offline ou use só o retag local (nada foi alterado)"
            )
        if getattr(args, "musicbrainz", False):
            settings.musicbrainz = True
        if getattr(args, "ffmpeg_location", ""):
            settings.ffmpeg_location = args.ffmpeg_location
        multi = settings.multi_value_tags
        if getattr(args, "multi_tags", False):
            multi = True
        if getattr(args, "no_multi_tags", False):
            multi = False
        for _toggle, _ajuda in _AJUDA_NO_TAG:
            if getattr(args, _toggle, False):
                setattr(settings, _toggle, True)
        from deezer_dl.tags import escrita as _tags_escrita

        omitir = _tags_escrita.toggles_ligados(settings)
        calcular_rg = bool(getattr(args, "calcular_replaygain", False))
        if getattr(args, "replaygain_tolerante", False) and not calcular_rg:
            print("[!] --replaygain-tolerante exige --calcular-replaygain; opção ignorada.", file=sys.stderr)
        if calcular_rg and settings.no_replaygain_tag:
            print(
                "[!] --calcular-replaygain com no_replaygain_tag ligado: nada será calculado.",
                file=sys.stderr,
            )
            calcular_rg = False
        # Progresso resume/incremental com checkpoint SEPARADO por
        # etapa (tags x replaygain), marcado por arquivo assim que
        # a etapa conclui -- não no fim do lote inteiro (review
        # devin PR #8): interrupção não perde o já gravado, e
        # ReplayGain pendente (sem FFmpeg) ou com erro nunca vira
        # "feito" só porque o retag deu certo. --covers-only
        # sozinho não zera estado nenhum.
        catalogo_tags = listar_audio(pasta)
        quer_retag = not getattr(args, "covers_only", False)
        preservar_numeracao = bool(getattr(args, "preserve_track_numbers", False))
        # Preservação explícita vence a preferência persistida de
        # numeração contínua (devin PR #14).
        continuo = bool(
            (getattr(args, "continuous_track_numbers", False) or settings.continuous_track_numbers)
            and not preservar_numeracao
        )
        # Chave do retag amarrada às opções efetivas que mudam a
        # saída (multi, numeração contínua, toggles omitir): com a
        # chave única, `tags --calcular-replaygain` renovava o
        # checkpoint e o `--incremental --no-replaygain-tag`
        # seguinte pulava as faixas, mantendo o ReplayGain que
        # devia remover (review devin PR #8). Opções iguais
        # continuam pulando o inalterado; o checkpoint de
        # ReplayGain segue separado.
        modo_tags = ":".join(
            [
                "tags",
                "multi" if multi else "single",
                "preservar" if preservar_numeracao else ("continuo" if continuo else "por-disco"),
                "omitir:" + ",".join(sorted(omitir)) if omitir else "sem-omitir",
            ]
        )
        progresso_tags = None
        progresso_rg = None
        progresso_catalogo = None
        arquivos_tags: list[str] = []
        arquivos_rg: list[str] = []
        arquivos_catalogo: list[str] = []
        progresso_capas = None
        capas_concluidas: set[str] = set()
        quer_catalogo = quer_retag and not getattr(args, "offline", False)
        if quer_retag:
            progresso_tags, arquivos_tags, _pulados_tags = _progresso_retroativo(
                args, pasta, modo_tags, catalogo_tags, dry=dry
            )
        if quer_catalogo:
            # Progresso de catálogo separado do local (igual
            # ReplayGain): --offline feito não pula o online.
            progresso_catalogo, arquivos_catalogo, _pulados_cat = _progresso_retroativo(
                args, pasta, modo_tags + ":catalogo", catalogo_tags, dry=dry
            )
            # Sem DEEZER_ID não há retag de catálogo: fora da
            # união antes do --limit, senão ocupa a vaga do lote
            # em toda execução e bloqueia quem tem ID (devin
            # PR #13). O retag local segue independente.
            from deezer_dl.biblioteca.local import _primeira as _primeira_tag
            from deezer_dl.biblioteca.local import _tags as _tags_arquivo

            arquivos_catalogo = [c for c in arquivos_catalogo if _primeira_tag(_tags_arquivo(c), "deezer_id")]
        if calcular_rg:
            progresso_rg, arquivos_rg, _pulados_rg = _progresso_retroativo(
                args, pasta, "replaygain", catalogo_tags, dry=dry
            )
        # Pulado = nenhuma etapa pedida precisa dele. --limit corta
        # os arquivos tocados pelo comando (união das etapas, na
        # ordem do catálogo); o cálculo do retag continua no
        # catálogo inteiro (numeração/gênero, review devin PR #8).
        arquivos_capas = []
        if quer_capas:
            from deezer_dl.biblioteca.local import _primeira as _primeira_capa
            from deezer_dl.biblioteca.local import _tags as _tags_capa

            for caminho_capa in catalogo_tags:
                if _primeira_capa(_tags_capa(caminho_capa), "deezer_id") and (
                    getattr(args, "force_covers", False) or not tem_capa(caminho_capa)
                ):
                    arquivos_capas.append(caminho_capa)
            if getattr(args, "force_covers", False):
                # Capa forçada tem progresso próprio: retomada não
                # recoloca no lote quem já teve a capa substituída
                # nesta sequência (review devin PR #17).
                _antes_capas = set(arquivos_capas)
                progresso_capas, arquivos_capas, _pulados_capas = _progresso_retroativo(
                    args, pasta, modo_tags + ":capas-forcadas", arquivos_capas, dry=dry
                )
                capas_concluidas = _antes_capas - set(arquivos_capas)
        candidatos = set(arquivos_tags) | set(arquivos_rg) | set(arquivos_catalogo) | set(arquivos_capas)
        candidatos_retag = set(arquivos_tags) | set(arquivos_rg) | set(arquivos_catalogo)
        pulados = len(catalogo_tags) - len(candidatos_retag) if (quer_retag or calcular_rg) else 0
        # Quem o filtro pulou já tinha o retag feito: etapa posterior
        # que regrava o arquivo (capa/ReplayGain) renova a assinatura
        # do checkpoint dele sem refazer o retag. Candidato que
        # falhou ou ficou fora do --limit nunca entra aqui (fora do
        # limite continua candidato, só não é tocado agora).
        tags_prontos = set(catalogo_tags) - set(arquivos_tags) if quer_retag else set()
        catalogo_prontos = set(catalogo_tags) - set(arquivos_catalogo) if quer_catalogo else set()
        if limite_local is not None:
            # Quem já tentou alguma etapa e ficou pendente vai
            # p/ o fim da fila do lote: continua elegível, mas
            # não bloqueia os demais (review devin PR #13).
            # Sem retomada, a execução real descarta tentativas
            # anteriores (comecar limpa): a simulação idem, p/
            # prever o mesmo lote. Ordem de caminho dentro de
            # cada grupo (ordenação estável).
            usa_tentados = bool(getattr(args, "resume", False) or getattr(args, "incremental", False))
            progressos = [
                p
                for p in (progresso_tags, progresso_catalogo, progresso_rg, progresso_capas)
                if p is not None
            ]

            def _prioridade_lote(caminho: str) -> int:
                if usa_tentados and any(p.ja_tentado(caminho) for p in progressos):
                    return 1
                return 0

            ordenados = sorted((c for c in catalogo_tags if c in candidatos), key=_prioridade_lote)
            tocados = set(ordenados[: max(0, limite_local)])
            arquivos_tags = [c for c in arquivos_tags if c in tocados]
            arquivos_rg = [c for c in arquivos_rg if c in tocados]
            arquivos_catalogo = [c for c in arquivos_catalogo if c in tocados]
            arquivos_capas = [c for c in arquivos_capas if c in tocados]
        import threading

        trava_prontos = threading.Lock()

        def _renovar_tags(caminho: str) -> None:
            if dry:
                return
            with trava_prontos:
                pronto = caminho in tags_prontos
                pronto_cat = caminho in catalogo_prontos
            if pronto and progresso_tags is not None:
                progresso_tags.marcar(caminho)
            if pronto_cat and progresso_catalogo is not None:
                progresso_catalogo.marcar(caminho)
            # Só renova capa já concluída; quem conclui é
            # _ao_gravar_capa (review devin PR #17).
            if progresso_capas is not None and caminho in capas_concluidas:
                progresso_capas.marcar(caminho)

        def _ao_gravar_capa(caminho: str) -> None:
            if dry:
                return
            if progresso_capas is not None:
                progresso_capas.marcar(caminho)
            capas_concluidas.add(caminho)
            _renovar_tags(caminho)

        def _ao_processar_catalogo(caminho: str) -> None:
            if dry:
                return
            with trava_prontos:
                catalogo_prontos.add(caminho)
                tags_prontos.add(caminho)
            if progresso_catalogo is not None:
                progresso_catalogo.marcar(caminho)
            if progresso_tags is not None:
                progresso_tags.marcar(caminho)

        falhos_catalogo: set[str] = set()

        def _ao_falhar_catalogo(caminho: str) -> None:
            falhos_catalogo.add(caminho)
            if dry:
                return
            if progresso_catalogo is not None:
                progresso_catalogo.marcar_tentado(caminho)
            # A gravação parcial mudou a assinatura: renova só o
            # checkpoint local já pronto, senão o arquivo volta
            # como pendente local e fura a fila do lote.
            with trava_prontos:
                pronto_local = caminho in tags_prontos
            if pronto_local and progresso_tags is not None:
                progresso_tags.marcar(caminho)

        def _ao_processar(caminho: str, erro: bool) -> None:
            if dry:
                return
            if erro:
                if progresso_tags is not None:
                    progresso_tags.marcar_tentado(caminho)
                return
            with trava_prontos:
                tags_prontos.add(caminho)
            if progresso_tags is not None:
                progresso_tags.marcar(caminho)

        alterados = 0
        erros_tags: list[str] = []
        por_grupo: dict[str, int] = {}
        detalhes_tags: dict[str, list[tuple[str, list[str]]]] = {}
        if quer_retag:
            alterados, erros_tags, por_grupo = retag_agrupado(
                pasta,
                dry_run=dry,
                multi=multi,
                workers=trabalhadores,
                continuo=continuo,
                arquivos=arquivos_tags,
                catalogo=catalogo_tags,
                omitir=omitir,
                ao_processar=_ao_processar,
                detalhes=detalhes_tags,
                arquivos_sem_voto=set(arquivos_catalogo) if quer_catalogo else None,
            )
            if quer_catalogo:
                # Igual qobuz/tidal: retag completo pelo catálogo
                # (todas as tags + capa ausente + COMMENT),
                # agrupado por álbum; --offline fica só local.
                alterados_cat, erros_cat, grupos_cat = _tags_catalogo_retroativas(
                    args,
                    settings,
                    pasta,
                    arquivos_catalogo,
                    multi=multi,
                    dry_run=dry,
                    omitir=omitir,
                    trabalhadores=trabalhadores,
                    detalhes=detalhes_tags,
                    ao_processar=_ao_processar_catalogo,
                    ao_falhar=_ao_falhar_catalogo,
                    continuo=continuo,
                    preservar_numeracao=preservar_numeracao,
                    atualizar_capas=quer_capas,
                )
                # Arquivo alterado nas duas etapas conta uma vez no
                # total de arquivos; grupos somam as etapas.
                ja_contados = {rel for itens in detalhes_tags.values() for rel, _d in itens}
                alterados = len(ja_contados) if detalhes_tags else alterados + alterados_cat
                # Catálogo indisponível não derruba o retag local:
                # aviso conciso, resultado local continua válido.
                for aviso_cat in erros_cat:
                    print(f"[!] {aviso_cat}", file=sys.stderr)
                for grupo_cat, total_cat in grupos_cat.items():
                    por_grupo[grupo_cat] = max(por_grupo.get(grupo_cat, 0), total_cat)
                if falhos_catalogo and not dry:
                    # Catálogo falhou p/ estes: voto local de
                    # gênero volta a valer como fallback.
                    _alt_voto, _erros_voto, _grupos_voto = retag_agrupado(
                        pasta,
                        dry_run=dry,
                        multi=multi,
                        workers=trabalhadores,
                        continuo=continuo,
                        arquivos=sorted(falhos_catalogo),
                        catalogo=catalogo_tags,
                        omitir=omitir,
                        ao_processar=_ao_processar,
                        detalhes=detalhes_tags,
                    )
                    ja_contados = {rel for itens in detalhes_tags.values() for rel, _d in itens}
                    alterados = len(ja_contados) if detalhes_tags else alterados + _alt_voto
        if settings.musicbrainz and quer_retag and not dry:
            from deezer_dl.biblioteca.local import _tags as _tags_mb
            from deezer_dl.downloads.downloader import ids_musicbrainz

            for caminho in arquivos_tags:
                tags_mb = _tags_mb(caminho)
                faixa_mb = Faixa(
                    id="",
                    titulo=(tags_mb.get("title") or [""])[0],
                    artista=(tags_mb.get("artist") or [""])[0],
                    album=(tags_mb.get("album") or [""])[0],
                    isrc=(tags_mb.get("isrc") or [""])[0],
                    upc=(tags_mb.get("upc") or tags_mb.get("barcode") or [""])[0],
                )
                ids = ids_musicbrainz(settings, faixa_mb)
                if ids:
                    valores_mb: dict[str, list[str]] = {}
                    if ids.get("track"):
                        valores_mb["MUSICBRAINZ_TRACKID"] = [str(ids["track"])]
                    if ids.get("album"):
                        valores_mb["MUSICBRAINZ_ALBUMID"] = [str(ids["album"])]
                    if ids.get("artists"):
                        valores_mb["MUSICBRAINZ_ARTISTID"] = [str(a) for a in ids["artists"]]
                    if valores_mb:
                        _tags_escrita.gravar_valores(caminho, valores_mb)
        capas_gravadas = 0
        if quer_capas:
            capas_gravadas, erros_capas = _capas_retroativas(
                args,
                settings,
                pasta,
                limite=limite_local,
                trabalhadores=trabalhadores,
                forcar=bool(getattr(args, "force_covers", False)),
                dry_run=dry,
                ao_processar=_ao_gravar_capa,
                arquivos=arquivos_capas,
            )
            erros_tags.extend(erros_capas)
        sugestoes: list[tuple[str, str]] = []
        if getattr(args, "suggest_names", False):
            sugestoes = nomes_sugeridos(pasta, limite=limite_local, workers=trabalhadores)
        detalhes_rg: list[str] = []
        alterados_rg = 0
        if calcular_rg:
            from deezer_dl.tags import replaygain as _rg

            def _ao_processar_rg(caminho: str, estado: str) -> None:
                # Só válido/gravado vira checkpoint; pendente (sem
                # FFmpeg) e erro ficam p/ a próxima execução
                # (review devin PR #8), registrados como tentativa
                # p/ não bloquear o lote (review devin PR #13).
                if dry:
                    return
                if estado not in ("valido", "gravado"):
                    if progresso_rg is not None:
                        progresso_rg.marcar_tentado(caminho)
                    return
                if progresso_rg is not None:
                    progresso_rg.marcar(caminho)
                _renovar_tags(caminho)

            alterados_rg, erros_rg, detalhes_rg = _rg.completar_pasta(
                pasta,
                dry_run=dry,
                tolerante=bool(getattr(args, "replaygain_tolerante", False)),
                ffmpeg_location=settings.ffmpeg_location,
                arquivos=arquivos_rg,
                ao_processar=_ao_processar_rg,
            )
            erros_tags = [*erros_tags, *erros_rg]
        if not dry:
            if progresso_tags is not None:
                progresso_tags.terminar()
            if progresso_catalogo is not None:
                progresso_catalogo.terminar()
            if progresso_rg is not None:
                progresso_rg.terminar()
        relatorio = {
            "pasta": pasta,
            "examinados": len(catalogo_tags),
            "alterados": alterados,
            "sem_alteracao": max(0, len(arquivos_tags) - alterados) if quer_retag else 0,
            "detalhes": {
                grupo: [{"arquivo": rel, "diff": diffs} for rel, diffs in itens]
                for grupo, itens in sorted(detalhes_tags.items())
            },
            "capas": capas_gravadas,
            "erros": erros_tags,
            "dry_run": dry,
            "multi_tags": multi,
            "offline": bool(getattr(args, "offline", False)),
            "grupos": por_grupo,
            "sugestoes": [{"caminho": c, "sugerido": n} for c, n in sugestoes],
            "pulados_resume": pulados,
            "replaygain_alterados": alterados_rg,
            "replaygain_detalhes": detalhes_rg,
        }
        if getattr(args, "report", ""):
            texto = json.dumps(relatorio, ensure_ascii=False, indent=2)
            if args.report == "-":
                print(texto)
            else:
                with open(os.path.expanduser(args.report), "w", encoding="utf-8") as fh:
                    fh.write(texto + "\n")
                print(f"tags: relatório em {args.report}")
        elif quer_json:
            print(json.dumps(relatorio, ensure_ascii=False, indent=2))
        else:
            from deezer_dl.ui import retroativos as _retro

            blocos_tags: list = [
                ap.painel(
                    "TAGS RETROATIVAS",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Examinados", f"{len(catalogo_tags)} arquivo(s)"),
                        ("Multi-tags", "sim" if multi else "não"),
                        (
                            "Fonte",
                            "local (--offline)" if getattr(args, "offline", False) else "catálogo + local",
                        ),
                        ("Modo", "simulação (nada gravado)" if dry else "gravação"),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_tags(
                    ap,
                    detalhes_tags,
                    total_verificados=len(catalogo_tags),
                    nomes={
                        _curto(caminho, pasta): _nome_musica_artista(caminho) for caminho in catalogo_tags
                    },
                    verificados=[_curto(caminho, pasta) for caminho in catalogo_tags],
                ),
            ]
            if sugestoes:
                blocos_tags.append(
                    ap.painel(
                        "NOMES SUGERIDOS",
                        linhas=[f"{_curto(c, pasta)} -> {n}" for c, n in sugestoes],
                    )
                )
            if detalhes_rg:
                blocos_tags.append(ap.painel("REPLAYGAIN", linhas=detalhes_rg))
            campos: dict[str, int] = {}
            for itens in detalhes_tags.values():
                for _rel, diffs in itens:
                    for diff in diffs:
                        campo = diff.split(":", 1)[0].strip()
                        campos[campo] = campos.get(campo, 0) + 1
            linhas_resumo: list[tuple[str, Any, str]] = [
                ("Alterados", alterados, "arquivo(s) " + ("seriam alterados" if dry else "alterados")),
                (
                    "Sem alteração",
                    max(0, len(arquivos_tags) - alterados) if quer_retag else 0,
                    "arquivo(s) já corretos",
                ),
                ("Capas", capas_gravadas, "capa(s) " + ("seriam embutidas" if dry else "embutidas")),
            ]
            if pulados:
                linhas_resumo.append(("Pulados", pulados, "já feitos (--resume/--incremental)"))
            if campos:
                top = ", ".join(f"{c} ({n})" for c, n in sorted(campos.items(), key=lambda kv: -kv[1])[:10])
                linhas_resumo.append(("Campos", top, "mais alterados"))
            if erros_tags:
                linhas_resumo.append(("Erros", len(erros_tags), "ver abaixo; retomada tenta de novo"))
            blocos_tags.append(
                ap.resumo(
                    "Resumo",
                    linhas_resumo,
                    conclusao=(
                        f"Tags: {alterados} arquivo(s) {'seriam alterados' if dry else 'alterado(s)'}"
                    ),
                    status_conclusao="atencao" if erros_tags else "alterado",
                    comando=_comando_sem_dry_run() if dry and alterados else "",
                    rotulo_comando="Para aplicar",
                )
            )
            if erros_tags:
                blocos_tags.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _curto(erro.split(": ", 1)[0], pasta) if ": " in erro else "Erro",
                                "erro",
                                [erro.split(": ", 1)[-1]],
                            )
                            for erro in erros_tags
                        ],
                    )
                )
            _retro.emitir(*blocos_tags)
        if quer_json or bool(getattr(args, "report", False)):
            for erro in erros_tags:
                print(f"[!] {erro}", file=sys.stderr)
        return 1 if erros_tags else 0
    elif args.comando == "cleanup":
        apagar = bool(getattr(args, "apagar", False)) and not dry
        resultado = limpeza(
            pasta, apagar=apagar, idade_horas=getattr(args, "idade", None), limite=limite_local
        )
        total = len(resultado["temporarios"]) + len(resultado["pastas_vazias"])
        if quer_json:
            print(json.dumps(resultado, ensure_ascii=False, indent=2))
        else:
            from deezer_dl.ui import retroativos as _retro

            itens_limpeza = [
                (_curto(c, pasta), "alterado" if apagar else "atencao", [("Tipo", "temporário")])
                for c in resultado["temporarios"]
            ] + [
                (_curto(c, pasta), "alterado" if apagar else "atencao", [("Tipo", "pasta vazia")])
                for c in resultado["pastas_vazias"]
            ]
            _retro.emitir(
                ap.painel(
                    "CLEANUP",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Modo", "apagando" if apagar else "simulação (nada apagado)"),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(ap, itens_limpeza),
                ap.resumo(
                    "Resumo",
                    [
                        ("Temporários", len(resultado["temporarios"]), "arquivo(s)"),
                        ("Pastas vazias", len(resultado["pastas_vazias"]), "pasta(s)"),
                    ],
                    conclusao=f"Cleanup: {total} item(ns) {'removido(s)' if apagar else 'seriam removidos'}",
                    comando=(
                        ""
                        if apagar or not total
                        else (_comando_sem_dry_run() + " --apagar" if _comando_sem_dry_run() else "")
                    ),
                    rotulo_comando="Para apagar",
                ),
            )
    elif args.comando == "organize":
        journal = getattr(args, "journal", "") or os.path.join(
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "organize-journal.jsonl"
        )
        if getattr(args, "undo", False):
            movidos, erros_organize = desfazer_organizar(journal, dry_run=dry, raiz=pasta)
            verbo = "seriam devolvidos" if dry else "devolvido(s)"
        else:
            movidos, erros_organize = organizar(
                pasta,
                dry_run=dry,
                folder_format=getattr(args, "folder_format", "") or settings.folder_format,
                track_format=getattr(args, "track_format", "") or settings.track_format,
                journal="" if dry else journal,
                workers=trabalhadores,
                limite=limite_local,
            )
            verbo = "seriam movidos" if dry else "movido(s)"
        if quer_json:
            print(json.dumps({"movidos": movidos, "erros": erros_organize}, ensure_ascii=False, indent=2))
        else:
            from deezer_dl.ui import retroativos as _retro

            por_destino: dict[str, list[tuple[str, str]]] = {}
            for origem, destino in movidos:
                por_destino.setdefault(os.path.dirname(destino), []).append((origem, destino))
            blocos_org: list = [
                ap.painel(
                    "ORGANIZAÇÃO DA BIBLIOTECA",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        (
                            "Modo",
                            "simulação (nada movido)"
                            if dry
                            else ("desfazer" if getattr(args, "undo", False) else "organizando"),
                        ),
                        ("Arquivos", f"{len(movidos)} {verbo}"),
                    ],
                ),
                ap.legenda_cores(),
            ]
            for destino_pasta in sorted(por_destino):
                blocos_org.append(
                    ap.painel(
                        "DESTINO",
                        pares=[("Pasta", _curto(destino_pasta, pasta) or ".")],
                    )
                )
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _nome_musica_artista(origem if dry else destino),
                                "atencao" if dry else "alterado",
                                [("Destino", os.path.basename(destino))],
                            )
                            for origem, destino in por_destino[destino_pasta]
                        ],
                    )
                )
            if getattr(args, "show_files", False):
                movidos_origem = {origem for origem, _destino in movidos}
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _nome_musica_artista(caminho),
                                "atencao" if caminho in movidos_origem else "inalterado",
                                [("Resultado", "move" if caminho in movidos_origem else "fica")],
                            )
                            for caminho in listar_audio(pasta)
                        ],
                    )
                )
            comando_undo = ""
            if not dry and movidos and not getattr(args, "undo", False):
                import shlex

                comando_undo = f"dzdl organize {shlex.quote(pasta)} --undo"
                if getattr(args, "perfil", ""):
                    comando_undo = (
                        f"dzdl --perfil {shlex.quote(args.perfil)} organize {shlex.quote(pasta)} --undo"
                    )
                if getattr(args, "journal", ""):
                    comando_undo += f" --journal {shlex.quote(journal)}"
            blocos_org.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Movidos", len(movidos), f"arquivo(s) {verbo}"),
                        ("Destinos", len(por_destino), "pasta(s) de destino"),
                        ("Erros", len(erros_organize), "arquivo(s) com falha"),
                    ],
                    conclusao=f"Organize: {len(movidos)} arquivo(s) {verbo}",
                    status_conclusao="atencao" if erros_organize else "alterado",
                    comando=comando_undo,
                    rotulo_comando="Para desfazer",
                    sufixo_comando=f"(diário: {_curto(journal)})" if comando_undo else "",
                )
            )
            if erros_organize:
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (_curto(e.split(": ", 1)[0], pasta), "erro", [e.split(": ", 1)[-1]])
                            for e in erros_organize
                        ],
                    )
                )
            _retro.emitir(*blocos_org)
        if quer_json:
            for erro in erros_organize:
                print(f"[!] {erro}", file=sys.stderr)
        return 1 if erros_organize else 0
    elif args.comando == "lyrics":
        # Config atual relida na hora: --force sobrescreve com o
        # desenho vigente (formato/local/tradução), não o do início
        # de uma sessão longa nem padrão desatualizado.
        settings = _settings(args)
        # Retroativo pelo motor do núcleo, com workers reais
        # (--max-workers): cada arquivo é independente.
        if getattr(args, "formato", ""):
            settings.lyrics_format = args.formato
        if getattr(args, "local", ""):
            settings.lyrics_location = args.local
        if getattr(args, "word_sync", False):
            settings.lyrics_word_sync = True
        if getattr(args, "traducao_automatica", False):
            settings.lyrics_auto_translation = True
        if getattr(args, "provedor", None):
            settings.lyrics_providers = ",".join(args.provedor)
        arquivos = listar_audio(pasta)
        if getattr(args, "limit", None):
            arquivos = arquivos[: args.limit]
        # Progresso amarrado aos requisitos de saída (review devin
        # PR #8): formato/local (e sincronia/tradução/provedores)
        # diferentes são outro trabalho -- LRC embutido feito não
        # pula o TTML externo pedido depois com --incremental.
        modo_letra = ":".join(
            [
                "lyrics",
                settings.lyrics_format,
                settings.lyrics_location,
                "word" if settings.lyrics_word_sync else "linha",
                "trad:" + settings.lyrics_translation_lang
                if settings.lyrics_auto_translation
                else "sem-trad",
                "sync" if settings.synced_lyrics else "livre",
                "so-sync" if settings.only_synced_lyrics else "qualquer",
                "ttml-legado" if settings.lyrics_ttml else "sem-ttml-legado",
                settings.lyrics_providers or "padrao",
            ]
        )
        forcar_letra = bool(getattr(args, "force", False))
        progresso_letra, a_processar_letra, pulados_letra = _progresso_retroativo(
            args, pasta, modo_letra, arquivos, dry=dry, forcar=forcar_letra
        )
        if pulados_letra:
            # Saída externa apagada não muda a assinatura do áudio:
            # quem o progresso pularia mas está sem a saída pedida
            # volta p/ a fila (review devin PR #8).
            from deezer_dl.biblioteca.local import _tags as _tags_letra

            na_fila = set(a_processar_letra)
            for caminho in arquivos:
                if caminho not in na_fila and _saidas_letra_faltantes(
                    settings, caminho, _tags_letra(caminho)
                ):
                    na_fila.add(caminho)
            a_processar_letra = [c for c in arquivos if c in na_fila]
            pulados_letra = len(arquivos) - len(a_processar_letra)
        trabalhadores = getattr(args, "max_workers", None) or settings.max_workers

        concluidas_letra = [0]

        def _checkpoint_letra(resultado) -> None:
            concluidas_letra[0] += 1
            caminho_c, estado_c, _fonte_c = resultado
            largura = len(str(len(a_processar_letra)))
            try:
                print(
                    f"[{concluidas_letra[0]:0{largura}d}/{len(a_processar_letra)}] "
                    f"{_nome_musica_artista(caminho_c)} — {estado_c}",
                    flush=True,
                )
            except (BrokenPipeError, OSError, UnicodeEncodeError):
                pass  # progresso nunca derruba a gravação
            # Marca já, por arquivo concluído (review devin PR #8):
            # gravada e já completa viram progresso; sem-letra/
            # sem-tags continua pendente p/ próxima execução.
            caminho, estado, _fonte = resultado
            if not dry and estado in ("gravada", "existente"):
                progresso_letra.marcar(caminho)

        resultados_letra = _paralelo_limite(
            a_processar_letra,
            lambda caminho: (
                caminho,
                *_processar_letra_arquivo(args, settings, caminho, force=forcar_letra, dry_run=dry),
            ),
            trabalhadores,
            ao_concluir=_checkpoint_letra,
        )
        gravados = sum(1 for _c, estado, _f in resultados_letra if estado == "gravada")
        sem_letra = [
            caminho for caminho, estado, _f in resultados_letra if estado in ("sem-letra", "sem-tags")
        ]
        provedores_usados: dict[str, int] = {}
        for _c, estado, fonte in resultados_letra:
            if estado == "gravada" and fonte:
                provedores_usados[fonte] = provedores_usados.get(fonte, 0) + 1
        if not dry:
            progresso_letra.terminar()
        from deezer_dl.ui import retroativos as _retro

        itens_letra = []
        for caminho, estado, fonte in resultados_letra:
            if estado == "gravada":
                itens_letra.append(
                    (
                        _nome_musica_artista(caminho),
                        "alterado",
                        [("Resultado", "letra gravada"), ("Fonte", fonte or "-")],
                    )
                )
            elif estado in ("sem-letra", "sem-tags"):
                itens_letra.append(
                    (
                        _nome_musica_artista(caminho),
                        "atencao",
                        [("Resultado", "sem letra" if estado == "sem-letra" else "sem tags p/ buscar")],
                    )
                )
            elif estado == "existente":
                itens_letra.append(
                    (_nome_musica_artista(caminho), "inalterado", [("Resultado", "já completa")])
                )
        _retro.emitir(
            ap.painel(
                "LETRAS RETROATIVAS",
                pares=[
                    ("Pasta", _curto(pasta)),
                    ("Arquivos", f"{len(arquivos)} examinado(s)"),
                    ("Formato/local", f"{settings.lyrics_format}/{settings.lyrics_location}"),
                    ("Modo", "simulação (nada gravado)" if dry else "gravação"),
                ],
            ),
            ap.legenda_cores(),
            *_retro.blocos_itens_simples(ap, itens_letra, total_verificados=len(arquivos)),
            ap.resumo(
                "Resumo",
                [
                    ("Gravadas", gravados, "letra(s)"),
                    ("Sem letra", len(sem_letra), "faixa(s) sem letra nos provedores"),
                    ("Pulados", pulados_letra, "já feitos (--resume/--incremental)"),
                    *[
                        (fonte, total, "letra(s) deste provedor")
                        for fonte, total in sorted(provedores_usados.items())
                    ],
                ],
                conclusao=f"Letras: {gravados} gravada(s), {len(sem_letra)} sem letra",
                status_conclusao="atencao" if sem_letra else "alterado",
            ),
        )
        if sem_letra and not dry:
            raise DeezerUltraError(
                f"{len(sem_letra)} faixa(s) continuam sem letra nos provedores configurados"
            )
    elif args.comando == "sync-db":
        from deezer_dl.ui import retroativos as _retro

        if settings.no_database and not dry:
            _retro.emitir(
                ap.resumo(
                    "Resumo",
                    [("Índice", "não gravado", "no_database ligado")],
                    conclusao="Sync-db: índice não gravado (no_database)",
                    status_conclusao="atencao",
                )
            )
            return 0
        entradas = indice_local(pasta, workers=trabalhadores, limite=limite_local)
        destino = ""
        if not dry:
            destino_pasta = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
            os.makedirs(destino_pasta, exist_ok=True)
            destino = os.path.join(destino_pasta, "catalogo-local.json")
            with open(destino, "w", encoding="utf-8") as fh:
                json.dump(entradas, fh, ensure_ascii=False, indent=2)
        _retro.emitir(
            ap.painel(
                "SYNC-DB",
                pares=[
                    ("Pasta", _curto(pasta)),
                    ("Faixas", len(entradas)),
                    ("Modo", "simulação" if dry else "gravação"),
                    ("Destino", _curto(destino) if destino else "-"),
                ],
            ),
            ap.resumo(
                "Resumo",
                [("Indexadas", len(entradas), "faixa(s)")],
                conclusao=f"Sync-db: {len(entradas)} faixa(s) {'seriam indexadas' if dry else 'indexadas'}",
            ),
        )
    elif args.comando == "retry":
        from deezer_dl.ui import retroativos as _retro

        pendencias = pendencias_retry(pasta)
        if not pendencias:
            _retro.emitir(
                ap.resumo(
                    "Resumo",
                    [("Pendências", 0, "na sentinela")],
                    conclusao=f"Retry: nada pendente em {_curto(pasta)}",
                )
            )
            return 0
        _retro.emitir(
            ap.painel("RETRY", pares=[("Pasta", _curto(pasta)), ("Pendências", len(pendencias))]),
            ap.legenda_cores(),
            *_retro.blocos_itens_simples(
                ap,
                [
                    (
                        _nome_musica_artista(str(p)) if os.path.isfile(str(p)) else str(p),
                        "atencao",
                        [("Resultado", "pendente na sentinela")],
                    )
                    for p in pendencias
                ],
                total_verificados=len(pendencias),
            ),
            ap.resumo(
                "Resumo",
                [("Pendências", len(pendencias), "na sentinela")],
                conclusao=f"Retry: {len(pendencias)} pendência(s)",
                status_conclusao="atencao",
                comando="dzdl fila retry",
                rotulo_comando="Para baixar",
            ),
        )
        raise DeezerUltraError(f"retry: {len(pendencias)} pendência(s) na sentinela")
    return 0


_GRUPOS_AJUDA: list[tuple[str, tuple[str, ...]]] = [
    (
        "Busca e seleção",
        (
            "--type",
            "--tipo",
            "--number",
            "--limit",
            "--limite",
            "--sort-date",
            "--filter-label",
            "--since",
            "--before",
            "--albums-only",
            "--blacklist",
            "--smart-discography",
            "--eps",
            "--playlist-as-albums",
            "--indice",
            "--index",
            "--multiplo",
            "--multi",
            "--enfileirar",
            "--listar",
            "--sem-interativo",
            "--interativo",
            "--skip-quality",
        ),
    ),
    (
        "Qualidade e execução",
        (
            "--quality",
            "--no-fallback",
            "--verify-download",
            "--dry-run",
            "--preview",
            "--max-workers",
            "--concurrency",
            "--adaptive-workers",
            "--no-pipeline",
            "--check-storage",
            "--no-check-storage",
            "--delay",
            "--limit-rate",
            "--proxy",
            "--no-progress",
            "--progress-json",
            "--abrir-pasta",
            "--notificar",
            "--tag-only",
            "--no-sentinel",
            "--atalho",
            "--atalho-json",
        ),
    ),
    (
        "Pasta e nomes",
        (
            "--directory",
            "--folder-format",
            "--fallback-folder-format",
            "--track-format",
            "--playlist-folder-format",
            "--multiple-disc-prefix",
            "--multiple-disc-one-dir",
            "--multiple-disc-track-format",
        ),
    ),
    (
        "Capa",
        (
            "--embed-art",
            "--no-embed-art",
            "--og-cover",
            "--no-og-cover",
            "--cover-priority",
            "--no-cover",
            "--embedded-art-size",
            "--saved-art-size",
        ),
    ),
    (
        "Letras",
        (
            "--no-lyrics",
            "--no-lrc-files",
            "--no-embed-lyrics",
            "--only-synced-lyrics",
            "--lyrics-format",
            "--lyrics-location",
            "--lyrics-word-sync",
            "--lyrics-auto-translation",
            "--lyrics-provider",
            "--provedor",
            "--formato",
            "--local",
            "--word-sync",
            "--traducao-automatica",
            "--force",
            "--refazer-pausas",
        ),
    ),
    (
        "Tags e créditos",
        (
            "--multi-tags",
            "--no-multi-tags",
            "--musicbrainz",
            "--no-credits",
            "--with-credits",
            "--ffmpeg-location",
        ),
    ),
    (
        "Automação",
        (
            "--events",
            "--on-complete",
            "--on-error",
            "--on-finish",
            "--webhook",
            "--ntfy",
            "--rescan",
            "--no-m3u",
            "--no-db",
        ),
    ),
]


def _ajuda_comando_texto(parser: argparse.ArgumentParser, comando: str, subacao: str = "") -> str | None:
    """Ajuda de um comando em painéis (``render_ajuda_comando`` do núcleo).

    Montada do parser real: comando/flag novo aparece sozinho.
    Devolve ``None`` se o comando não existe (argparse decide o erro).
    """
    from ultra_core.ui.paineis import render_ajuda_comando

    sub_action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
    if sub_action is None:
        return None
    nome = _ALIASES.get(comando, comando)
    alvo = sub_action.choices.get(nome) or sub_action.choices.get(comando)
    if alvo is None:
        return None
    rotulo = nome
    if subacao:
        fila_action = next((a for a in alvo._actions if isinstance(a, argparse._SubParsersAction)), None)
        if fila_action is not None:
            sub = fila_action.choices.get(_ALIASES.get(subacao, subacao)) or fila_action.choices.get(subacao)
            if sub is not None:
                alvo, rotulo = sub, f"{nome} {subacao}"
    descricao = ""
    for escolha in sub_action._choices_actions:
        if escolha.dest == nome:
            descricao = escolha.help or ""
    # Uso curto curado (COMANDOS_HOME), não o usage gigante do
    # argparse com dezenas de flags -- as opções vão nos painéis.
    from deezer_dl.ui.home import COMANDOS_HOME

    uso_curado = next((u for n, _a, _d, u, _e in COMANDOS_HOME if n == nome), "")
    uso = f"dzdl {uso_curado}" if uso_curado and not subacao else f"dzdl {rotulo} [opções]"
    grupos: dict[str, list[tuple[str, str]]] = {}
    resto: list[tuple[str, str]] = []
    for acao in alvo._actions:
        if isinstance(acao, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if acao.option_strings:
            rotulo_op = ", ".join(acao.option_strings)
            if acao.metavar:
                rotulo_op += f" {acao.metavar}"
            elif acao.nargs not in (0, None) and acao.choices:
                rotulo_op += " {" + ",".join(str(c) for c in acao.choices) + "}"
            elif acao.nargs not in (0, None) and acao.dest:
                rotulo_op += f" {acao.dest.upper()}"
            item = (rotulo_op, acao.help or "")
            grupo = next(
                (titulo for titulo, flags in _GRUPOS_AJUDA if any(f in acao.option_strings for f in flags)),
                None,
            )
            if grupo is None and any(
                f.startswith("--no-") and f.endswith("-tag") for f in acao.option_strings
            ):
                grupo = "Tags e créditos"
            if grupo:
                grupos.setdefault(grupo, []).append(item)
            else:
                resto.append(item)
        else:
            grupos.setdefault("Argumentos", []).append((acao.metavar or acao.dest, acao.help or ""))
    ordenados = [(titulo, grupos[titulo]) for titulo, _f in _GRUPOS_AJUDA if titulo in grupos]
    if "Argumentos" in grupos:
        ordenados.insert(0, ("Argumentos", grupos["Argumentos"]))
    if resto:
        ordenados.append(("Opções", resto))
    exemplo = next((e for n, _a, _d, _u, e in COMANDOS_HOME if n == nome and not subacao), "")
    try:
        settings = settings_mod.carregar()
        accent = settings.accent_color
    except Exception:
        accent = ""
    return render_ajuda_comando(
        "dzdl",
        uso,
        descricao,
        ordenados,
        exemplo=exemplo,
        terminal=terminal(accent),
    )


def _interceptar_ajuda(bruto: list[str]) -> int | None:
    """``-h``/``--help``/``help`` em painéis; ``None`` = segue o parser."""
    if not bruto:
        return None
    quer_ajuda = any(item in ("-h", "--help") for item in bruto)
    if bruto[0] == "help":
        quer_ajuda = True
        bruto = bruto[1:]
        if not bruto:
            bruto = ["--help"]
    if not quer_ajuda:
        return None
    comandos = [item for item in bruto if not item.startswith("-")]
    parser = _parser()
    if comandos:
        texto = _ajuda_comando_texto(parser, comandos[0], comandos[1] if len(comandos) > 1 else "")
        if texto is not None:
            print(texto)
            return 0
        return None  # comando desconhecido: erro do argparse, como antes
    try:
        settings = settings_mod.carregar()
        accent, pasta = settings.accent_color, settings.directory
        qualidade = f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})"
        logado: bool | None = auth.tem_login()
    except Exception:
        accent, pasta, qualidade, logado = "", "", "", None
    print(home_texto(accent, logado=logado, pasta=pasta, qualidade=qualidade, nova_versao=probe_update()()))
    return 0


def _main_interno(argv: list[str] | None = None) -> int:
    bruto = list(sys.argv[1:] if argv is None else argv)
    atalho_json = "--atalho-json" in bruto
    if "--atalho" in bruto or atalho_json:
        os.environ["DEEZER_DL_ATALHO"] = "1"
    ajuda = _interceptar_ajuda(bruto)
    if ajuda is not None:
        return ajuda
    parser = _parser()
    args = parser.parse_args(bruto)
    args.atalho = bool(getattr(args, "atalho", False)) or atalho_mod.ativo()
    args.atalho_json = atalho_json
    if getattr(args, "no_color", False):
        os.environ["NO_COLOR"] = "1"
    comando = _ALIASES.get(args.comando or "", args.comando or "")
    args.comando = comando or None
    try:
        if args.reset:
            return assistente.executar(_pasta_perfil(args), reiniciar=True)
        if getattr(args, "purge", False):
            destino = os.path.join(
                _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "catalogo-local.json"
            )
            if os.path.isfile(destino):
                os.remove(destino)
                print(f"purge: índice local apagado ({destino}); rode dzdl sync-db p/ recriar")
            else:
                print("purge: nenhum índice local para apagar")
            return 0
        if args.show_config:
            args.acao, args.chave, args.valor, args.json = "show", "", "", False
            return _cmd_config(args)
        if args.sync_db is not None:
            args.comando, args.pasta = "sync-db", args.sync_db
            args.dry_run, args.json = False, False
            return _cmd_local(args)
        if args.find_duplicates is not None:
            args.comando, args.pasta = "duplicates", args.find_duplicates
            args.dry_run, args.json, args.por_isrc = False, False, False
            return _cmd_local(args)
        if args.watch is not None:
            args.comando, args.alvo = "watch", args.watch
            args.every, args.intervalo, args.uma_vez, args.force = None, 5.0, False, False
            comando = "watch"
        if not args.comando:
            config_existe = os.path.isfile(settings_mod.caminho_config(_pasta_perfil(args)))
            incompleto = bool(config_existe and _settings(args).assistente_incompleto)
            if (not config_existe or incompleto) and sys.stdin.isatty() and sys.stdout.isatty():
                return assistente.executar(_pasta_perfil(args))
            settings = _settings(args)
            _resolver_ui_layout(args, settings)
            esperar_update = probe_update()
            print(
                home_texto(
                    settings.accent_color,
                    ui_density=settings.ui_density,
                    layout=settings.interactive_layout,
                    logado=auth.tem_login(_pasta_perfil(args)),
                    pasta=settings.directory,
                    qualidade=f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})",
                    nova_versao=esperar_update(),
                )
            )
            return 0
        if comando == "dl":
            return _cmd_dl(args)
        if comando == "config":
            return _cmd_config(args)
        if comando == "doctor":
            return _cmd_doctor(args)
        if comando == "login":
            return _cmd_login(args)
        if comando == "auth":
            return _cmd_auth(args)
        if comando == "logout":
            if auth.tem_login(_pasta_perfil(args)) and not args.yes and sys.stdin.isatty():
                resposta = input("Apagar a sessão guardada? [s/N]:\n- ").strip().lower()
                if resposta not in ("s", "sim", "y", "yes"):
                    print("logout cancelado; sessão mantida")
                    return 0
            print("sessão removida" if auth.logout(_pasta_perfil(args)) else "sem sessão guardada")
            return 0
        if comando == "retry":
            return _cmd_retry(args)
        if comando in (
            "stats",
            "library",
            "scan",
            "duplicates",
            "lyrics",
            "tags",
            "cleanup",
            "organize",
            "inspect",
            "artists",
            "retry",
            "sync-db",
        ):
            return _cmd_local(args)
        if comando == "fila":
            return _cmd_fila(args)
        if comando == "import-playlist":
            return _cmd_import_playlist(args)
        if comando == "export-playlist":
            return _cmd_export_playlist(args)
        if comando == "hooks":
            return _cmd_hooks(args)
        if comando == "update":
            return _cmd_update(args)
        if comando == "search":
            return _cmd_search(args)
        if comando == "lucky":
            return _cmd_lucky(args)
        if comando == "sync-playlist":
            return _cmd_sync_playlist(args)
        if comando == "sync-favorites":
            return _cmd_favoritos(args)
        if comando == "watch":
            return _cmd_watch(args)
        if comando == "completion":
            return _cmd_completion(args)
        if comando == "adicionar":
            args.acao = "adicionar"
            if getattr(args, "simular", False):
                for link in args.links:
                    print(f"[simular] entraria na fila única: {link}")
                return 0
            return _cmd_fila(args)
        if comando == "atalho":
            print(
                "Atalho do iOS (a-Shell, Long Command):\n"
                "  dzdl fila adicionar <url>   (confirma com Artista — Título)\n"
                "  dzdl dl --atalho @fila      (baixa a fila única; telas de 32)\n"
                "  dzdl dl --atalho <url> --preview\n"
                "  dzdl fila retry --atalho    (só o que falhou)\n"
                "No fim sai só o resumo total, em texto puro."
            )
            return 0
        if comando == "perfis":
            return _cmd_perfis(args)
        if comando == "perfil":
            return _cmd_perfil(args)
        raise DeezerUltraError(f"comando desconhecido: {comando}")
    except KeyboardInterrupt:
        return 130
    except EOFError:
        return 130
    except (DeezerUltraError, ValueError, OSError) as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


def _configurar_demora_da_cli(argv: list[str]) -> None:
    """Linha viva da demora: aparece com flush e some ao terminar.

    Sem isto o vigia padrão no a-Shell (stderr sem TTY) só emitia
    linhas permanentes repetidas de "Aguardando". Terminal de
    verdade (stdout TTY ou a-Shell/iOS) ganha linha sobrescritível
    com flush, só em demora real, que some ao terminar: sem linha
    permanente repetida nem fechamento (regra de Eduardo). Pipe/
    log/JSON/Atalho mantêm o aviso permanente do núcleo.
    """
    try:
        from ultra_core.demora import configurar_demora

        modo_env = (os.environ.get("ULTRA_CORE_DEMORA") or "").strip().lower()
        atalho = "--atalho" in argv or "--atalho-json" in argv
        json_modo = modo_env == "json" or "--json" in argv or "--progress-json" in argv
        terminal = bool(getattr(sys.stdout, "isatty", lambda: False)()) or paths_mod.eh_ios()
        quiet = modo_env == "quiet" or "--quiet" in argv
        viva = terminal and not atalho and not json_modo
        configurar_demora(
            quiet=quiet,
            ativo=modo_env not in {"off", "0", "nao", "não", "false"},
            json_modo=json_modo,
            atalho=atalho,
            tty=viva,
            # Terminal: só a linha viva transitória (flush, some
            # depois); permanente/fechamento nunca. Quiet e pipe
            # mantêm os limiares do núcleo.
            limiar_permanente=float("inf") if viva and not quiet else 30.0,
            cor=False if ("--no-color" in argv or "NO_COLOR" in os.environ) else None,
        )
    except Exception:
        pass  # aviso de demora nunca derruba o comando


_RE_URL_LOG = re.compile(r"(?i)\b(https?://)([^\s/'\"<>@]+@)?([^\s/'\"<>?#]+)(?:[^\s'\"<>]*)")
_RE_SEGREDO_LOG = re.compile(
    r"(?i)\b(access_token|refresh_token|api[_-]?key|arl|authorization|cookie|password|passwd|secret|"
    r"sig|signature|token|x-plex-token)\b(\s*[:=]\s*|\s+)([^\s&;,'\"<>]+)"
)
_RE_BEARER_LOG = re.compile(r"(?i)\bBearer\s+[^\s'\"<>]+")


def _redigir_log(texto: str) -> str:
    """URL vira só esquema+host; segredo nomeado vira ``<redacted>``.

    URL assinada de download e URL de webhook com token no caminho/
    query nunca vão ao stderr capturado (review devin PR #8).
    """
    texto = _RE_URL_LOG.sub(lambda m: f"{m.group(1)}{m.group(3)}/<redacted>", texto)
    texto = _RE_BEARER_LOG.sub("Bearer <redacted>", texto)
    return _RE_SEGREDO_LOG.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", texto)


class _FiltroRedacaoLog(logging.Filter):
    """Redige mensagem e traceback de todo registro que passa."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = _redigir_log(record.getMessage())
            record.args = ()
        except Exception:
            pass  # log nunca derruba o comando
        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = _redigir_log(
                    "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                )
            except Exception:
                record.exc_text = "<traceback redigido>"
        return True


def _configurar_logging(argv: list[str]) -> None:
    """--log-level manda; senão -v=DEBUG, --quiet=WARNING, padrão INFO.

    Log vai para o stderr e nunca polui o resultado do Atalho
    (lá o nível sobe para WARNING, salvo --log-level explícito).
    HTTP de terceiros (httpx/httpcore/...) não entra no INFO
    padrão: o INFO do httpx imprime a URL inteira de cada pedido,
    incluindo URL assinada e webhook com token (review devin
    PR #8). Só DEBUG explícito libera, e mesmo assim todo registro
    passa pelo filtro de redação de URL/segredo.
    """
    nivel = None
    for i, item in enumerate(argv):
        if item == "--log-level" and i + 1 < len(argv):
            nivel = argv[i + 1].upper()
        elif item.startswith("--log-level="):
            nivel = item.split("=", 1)[1].upper()
    if nivel not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        if "-v" in argv or "--verbose" in argv:
            nivel = "DEBUG"
        elif "--quiet" in argv or "--atalho" in argv or "--atalho-json" in argv:
            nivel = "WARNING"
        else:
            nivel = "INFO"
    logging.basicConfig(level=getattr(logging, nivel), format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("deezer_dl").setLevel(getattr(logging, nivel))
    nivel_http = logging.DEBUG if nivel == "DEBUG" else max(getattr(logging, nivel), logging.WARNING)
    for nome_http in ("httpx", "httpcore", "urllib3", "requests", "aiohttp", "hpack", "h2"):
        logging.getLogger(nome_http).setLevel(nivel_http)
    raiz = logging.getLogger()
    if not raiz.handlers:
        novo_manipulador = logging.StreamHandler()
        novo_manipulador.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        raiz.addHandler(novo_manipulador)
    for manipulador in raiz.handlers:
        if not any(isinstance(filtro, _FiltroRedacaoLog) for filtro in manipulador.filters):
            manipulador.addFilter(_FiltroRedacaoLog())


def main(argv: list[str] | None = None) -> int:
    """Porta única: no Atalho, resumo total em texto puro no fim."""
    global _bloco_emitido
    _bloco_emitido = False
    bruto = list(sys.argv[1:] if argv is None else argv)
    _configurar_demora_da_cli(bruto)
    _configurar_logging(bruto)
    atalho = "--atalho" in bruto or "--atalho-json" in bruto
    try:
        codigo = _main_interno(bruto)
    finally:
        # --on-finish/ntfy/rescan: uma vez só, no fim da sessão.
        _fechar_sessao_automacao(True)
    if atalho:
        atalho_mod.EMISSOR.fechar()
        print(atalho_mod.resumo_texto())
        if "--atalho-json" in bruto:
            print(atalho_mod.resumo_json())
    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
