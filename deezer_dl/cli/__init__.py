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
import csv
import json
import os
import platform
import sys
import time
from typing import Any

from deezer_dl import __version__
from deezer_dl.api import auth
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import Referencia, eh_id, resolver_referencia
from deezer_dl.biblioteca.local import (
    artistas,
    desfazer_organizar,
    duplicatas,
    indice_local,
    inspecionar,
    limpeza,
    listar_audio,
    organizar,
    pendencias_retry,
    retag_agrupado,
    stats,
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
    nome_arquivo,
    planejar_album,
    planejar_playlist,
    verificar_espaco,
)
from deezer_dl.nucleo.exceptions import DeezerUltraError
from deezer_dl.ui.apresentacao import Apresentacao, apresentacao
from deezer_dl.ui.home import home_texto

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
}


class _Parser(argparse.ArgumentParser):
    """Erro de uso em pt-BR, saída 2, sem despejar a ajuda inteira."""

    def error(self, message: str) -> None:  # type: ignore[override]
        print(f"[!] uso incorreto: {message}", file=sys.stderr)
        print("Veja: dzdl --help (ou dzdl <comando> --help)", file=sys.stderr)
        raise SystemExit(2)


def _flags_download(p: argparse.ArgumentParser) -> None:
    p.add_argument("-d", "--directory", default="", help="pasta de download")
    p.add_argument(
        "-q",
        "--quality",
        type=int,
        default=None,
        choices=[0, 1, 2],
        help="qualidade pedida (tier): 0=MP3 128, 1=MP3 320, 2=FLAC; a real é sondada do arquivo",
    )
    p.add_argument("--dry-run", action="store_true", help="simula sem baixar nem gravar")
    p.add_argument("--multi-tags", action="store_true")
    p.add_argument("--no-multi-tags", action="store_true")
    p.add_argument("--max-workers", type=int, default=None)
    p.add_argument("--concurrency", type=int, default=None, help="alias de --max-workers")
    p.add_argument("--segment-workers", type=int, default=None)
    p.add_argument("--download-parts", type=int, default=None, choices=[1, 2, 3, 4])
    p.add_argument("--adaptive-workers", action="store_true")
    p.add_argument("--no-pipeline", action="store_true")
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
    p.add_argument("--no-cover", action="store_true")
    p.add_argument("--limit-rate", default="")
    p.add_argument("--delay", type=float, default=None)
    p.add_argument("--proxy", default="")
    p.add_argument("--events", default="", help="arquivo NDJSON de eventos")
    p.add_argument("--on-complete", default="")
    p.add_argument("--on-error", default="")
    p.add_argument("--on-finish", default="")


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
    p.add_argument("--perfil", "--profile", default="", help="perfil de configuração")
    p.add_argument("-r", "--reset", action="store_true", help="assistente de configuração")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--no-color", action="store_true", help="sem cor (equivale a NO_COLOR)")
    p.add_argument("--sync-db", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("--find-duplicates", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("--watch", nargs="?", const="", default=None, metavar="PASTA")
    p.add_argument("-sc", "--show-config", action="store_true")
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

    busca = sub.add_parser("search", aliases=["i", "interactive", "fun"], help="buscar no catálogo")
    busca.add_argument("termo", nargs="+")
    busca.add_argument("-t", "--tipo", default="track", choices=["track", "album", "artist", "playlist"])
    busca.add_argument("-n", "--limite", "--limit", type=int, default=25)
    _flags_download(busca)

    lucky = sub.add_parser("lucky", help="baixar o primeiro resultado da busca")
    lucky.add_argument("termo", nargs="+")
    lucky.add_argument("-t", "--type", default="track", choices=["track", "album", "artist", "playlist"])
    lucky.add_argument("-n", "--number", type=int, default=1)
    _flags_download(lucky)

    for nome, ajuda in [
        ("sync-playlist", "sincronizar playlist com a biblioteca"),
        ("sync-favorites", "sincronizar favoritos da conta"),
        ("watch", "acompanhar novidades"),
    ]:
        sp = sub.add_parser(
            nome,
            aliases=["sp"] if nome == "sync-playlist" else ["sf"] if nome == "sync-favorites" else [],
            help=ajuda,
        )
        sp.add_argument("alvo", nargs="?", default="")
        sp.add_argument("-y", "--yes", action="store_true")
        sp.add_argument("--every", type=int, default=None, metavar="MIN")
        _flags_download(sp)

    imp = sub.add_parser("import-playlist", aliases=["ip"], help="importar playlist de arquivo")
    imp.add_argument("arquivo")
    imp.add_argument("-n", "--name", default="")
    imp.add_argument("--auto", action="store_true")
    imp.add_argument("--dry-run", action="store_true")

    exp = sub.add_parser("export-playlist", help="exportar manifesto Ultra Playlist")
    exp.add_argument("alvo", help="URL da playlist ou pasta local")
    exp.add_argument("-o", "--output", required=True)
    exp.add_argument("--force", action="store_true")

    sub.add_parser("hooks", help="mostra eventos/hooks configurados (sem executar)")
    fila = sub.add_parser("fila", help="fila de links para baixar depois")
    fila_sub = fila.add_subparsers(dest="acao")
    fila_add = fila_sub.add_parser("adicionar", help="coloca links na fila")
    fila_add.add_argument("links", nargs="+")
    fila_sub.add_parser("listar", help="mostra a fila única")
    fila_sub.add_parser("repetir", help="devolve à fila os que falharam")
    fila_retry = fila_sub.add_parser("retry", help="baixa de novo só o que falhou")
    _flags_download(fila_retry)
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
        ("artists", "artistas da biblioteca", []),
        ("retry", "retomar downloads incompletos", []),
        ("library", "biblioteca local", ["lib"]),
        ("stats", "estatísticas da biblioteca", []),
        ("sync-db", "sincronizar o índice local", []),
    ]
    for nome, ajuda, aliases in locais:
        sp = sub.add_parser(nome, aliases=aliases, help=ajuda)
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
            sp.add_argument("--tags-only", action="store_true")
            sp.add_argument("--covers-only", action="store_true")
            sp.add_argument("--both", action="store_true")
            sp.add_argument("--force-covers", action="store_true")
        if nome == "lyrics":
            sp.add_argument("--force", action="store_true")
            sp.add_argument("--provedor", "--lyrics-provider", action="append", default=[])
            sp.add_argument("--refazer-pausas", action="store_true")
            sp.add_argument("--formato", choices=["lrc", "ttml", "ambos"], default="")
            sp.add_argument("--local", choices=["embutida", "arquivo", "ambos"], default="")
            sp.add_argument("--word-sync", action="store_true")
            sp.add_argument("--traducao-automatica", action="store_true")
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
        if nome == "duplicates":
            sp.add_argument("--por-isrc", action="store_true")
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
        "auth", aliases=["user", "account", "me", "info"], help="estado do login guardado"
    )
    auth_cmd.add_argument("--json", action="store_true")

    logout = sub.add_parser("logout", help="apagar a sessão guardada neste aparelho")
    logout.add_argument("-y", "--yes", action="store_true")

    sub.add_parser("perfis", help="listar perfis")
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

    adicionar = sub.add_parser("adicionar", help="coloca links na fila única com nome")
    adicionar.add_argument("links", nargs="+")
    adicionar.add_argument("--simular", action="store_true")
    sub.add_parser("atalho", help="atalho iOS/a-Shell")
    return p


def _pasta_perfil(args: argparse.Namespace) -> str | None:
    if getattr(args, "perfil", ""):
        return settings_mod.pasta_perfil(args.perfil)
    return None


def _settings(args: argparse.Namespace) -> settings_mod.Settings:
    # --dry-run simula sem gravar nada: nem a autocorreção de
    # container iOS antigo regrava o config (vale só em memória).
    return settings_mod.carregar(_pasta_perfil(args), persistir=not getattr(args, "dry_run", False))


def _cliente(args: argparse.Namespace, settings: settings_mod.Settings) -> ClienteDeezer:
    sessao = auth.ler_sessao(_pasta_perfil(args))
    return ClienteDeezer(sessao.access_token, arl=sessao.arl, proxy=settings.proxy)


def _aplicar_flags(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    if getattr(args, "directory", ""):
        settings.directory = args.directory
    if getattr(args, "quality", None) is not None:
        settings.quality = args.quality
    trabalhadores = getattr(args, "max_workers", None) or getattr(args, "concurrency", None)
    if trabalhadores:
        settings.max_workers = trabalhadores
    if getattr(args, "no_check_storage", False):
        settings.check_storage = False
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
    qualidade = " · ".join(
        f"{nome} ×{total}" if total > 1 else nome for nome, total in sorted(contagem.items())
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
    print(
        "\n".join(
            ap.resumo_download(
                titulo,
                subtitulo=subtitulo,
                pares=[
                    ("Destino", pasta),
                    ("Baixadas", str(len(baixadas))),
                    ("Existentes", str(len(puladas))),
                    ("Falhas", str(len(falhas))),
                ],
                itens=itens,
                qualidade=qualidade,
            )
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
    ap = apresentacao(settings.accent_color)
    dry_run = bool(getattr(args, "dry_run", False))
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    # Capa por álbum: playlist agrupa por álbum, álbum/faixa uma vez;
    # reuso avisa uma única vez (nunca por faixa).
    capa = None
    if not dry_run and plano.faixas:
        from deezer_dl.downloads.capa import capas_do_plano

        plano.capas = capas_do_plano(settings, cliente, plano.faixas)
        if plano.capas:
            capa, plano.capa_origem = next(iter(plano.capas.values()))
        elif capa_url:
            capa = _capa_do_lote(cliente, capa_url, settings)
            plano.capa_origem = "Deezer" if capa else ""
        if capa and len(plano.faixas) > 1 and not atalho:
            albuns = len({f.album_id or f.id for f in plano.faixas})
            print(
                f"Capa reutilizada: buscada uma vez por álbum ({albuns} álbum(ns), "
                f"origem {plano.capa_origem or 'Deezer'}) e reaproveitada nas faixas."
            )
    total = len(plano.faixas)
    concluidas = 0

    def progresso(resultado: ResultadoItem) -> None:
        nonlocal concluidas
        concluidas += 1
        indice = _indice_faixa(resultado, total)
        nome = resultado.faixa.titulo or resultado.faixa.id
        nome_completo = f"{resultado.faixa.artista} — {nome}".strip(" —")
        if atalho:
            etapa = "falha" if resultado.erro else ("existente" if resultado.pulada else "pronta")
            atalho_mod.EMISSOR.tela(concluidas, total, nome_completo, etapa)
            return
        ramo = "└─" if concluidas == total else "├─"
        if resultado.erro:
            print(f"{ramo} {indice} {nome} — falha: {resultado.erro}")
        elif resultado.pulada:
            print(
                f"{ramo} {indice} {nome} — {'dry-run' if dry_run else 'já existe'}"
                + (f" ({resultado.qualidade_real})" if resultado.qualidade_real else "")
            )
        else:
            print(
                f"{ramo} {indice} {nome} — {resultado.qualidade_real}"
                + (f" · aviso: {resultado.aviso}" if resultado.aviso else "")
            )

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
        )
    )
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
        if playlist and not getattr(args, "no_m3u", False):
            _gravar_m3u(plano, resultados)
        _eventos_e_hooks(args, settings, plano, resultados)
    if atalho:
        atalho_mod.registrar(resultados)
    else:
        _resumo_lote(ap, titulo, subtitulo, plano.pasta, resultados, dry_run=dry_run)
    return 1 if any(r.erro for r in resultados) else 0


def _gravar_m3u(plano: PlanoLote, resultados: list[ResultadoItem]) -> None:
    if plano.m3u_ordem:
        # Retry: regenera da ordem completa da playlist, nunca só do
        # subconjunto recuperado (as já baixadas continuam no M3U).
        nomes = [nome for nome in plano.m3u_ordem if os.path.isfile(os.path.join(plano.pasta, nome))]
        for resultado in resultados:
            if resultado.caminho and not resultado.erro:
                nome = os.path.basename(resultado.caminho)
                if nome not in nomes:
                    nomes.append(nome)
    else:
        nomes = [os.path.basename(r.caminho) for r in resultados if r.caminho and not r.erro]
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


def _eventos_e_hooks(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
) -> None:
    arquivo_eventos = getattr(args, "events", "") or settings.events_file
    if arquivo_eventos:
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
    import subprocess

    falhas = any(r.erro for r in resultados)
    for comando in (
        settings.on_error if falhas else settings.on_complete,
        settings.on_finish,
    ):
        if comando:
            try:
                subprocess.run(
                    comando,
                    shell=True,
                    timeout=settings.hook_timeout,
                    env={**os.environ, "DZDL_PASTA": plano.pasta},
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass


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
        playlist = cliente.playlist(ref.id)
        if getattr(args, "playlist_as_albums", False):
            albuns = sorted({f.album_id for f in playlist.faixas if f.album_id})
            codigo = 0
            for album_id in albuns:
                codigo |= _baixar_ref(args, settings, cliente, Referencia(tipo="album", id=album_id))
            return codigo
        plano = planejar_playlist(settings, cliente, playlist.titulo, playlist.faixas)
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
        faixa = cliente.faixa(ref.track_id or ref.id)
        plano = planejar_album(settings, cliente, [faixa])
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
        album = cliente.album(ref.id)
        if not album.faixas:
            raise DeezerUltraError(f"álbum {ref.id} sem faixas na resposta da Deezer")
        plano = planejar_album(settings, cliente, album.faixas)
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
    albuns = cliente.artista_albuns(ref.id, 100)
    if not albuns:
        raise DeezerUltraError(f"nenhum álbum de {nome} encontrado na busca")
    print(f"Artista: {nome} -- {len(albuns)} álbum(ns)")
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
    ap = apresentacao(settings.accent_color)
    cliente = _cliente(args, settings)
    perfil_atual = getattr(args, "perfil", "") or ""
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if settings.preview and not atalho:
        print(
            "Aviso: a prévia oficial de 30s será salva com tags/capa. "
            "Confira os termos do Deezer para o uso que você fará dela; "
            "nesta rodada (--preview) só a prévia de 30s é baixada."
        )
    codigo = 0
    for bruto, perfil, item_fila in alvos_perfil:
        if perfil != perfil_atual:
            args_perfil = argparse.Namespace(**vars(args))
            args_perfil.perfil = perfil
            settings = _settings(args_perfil)
            _aplicar_flags(args, settings)
            ap = apresentacao(settings.accent_color)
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
                pares = [
                    ("ID", ref.id),
                    (
                        "Qualidade pedida",
                        f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})",
                    ),
                    ("Destino", settings.directory),
                    ("Modo", f"Paralelo ({settings.max_workers} workers)"),
                ]
                if aviso:
                    pares.append(("Espaço livre", aviso))
                print(
                    "\n".join(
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
                )
            if dry_run and not atalho:
                print(f"[dry-run] {ref.tipo or 'id'} {ref.id}: nada será baixado nem gravado")
            try:
                if getattr(args, "tag_only", False):
                    codigo_alvo = _retag_ref(args, settings, cliente, ref)
                else:
                    codigo_alvo = _baixar_ref(args, settings, cliente, ref)
            except DeezerUltraError as exc:
                print(f"[!] {exc}", file=sys.stderr)
                codigo_alvo = 1
            codigo_bruto |= codigo_alvo
        if codigos_por_alvo is not None:
            codigos_por_alvo[bruto] = codigo_bruto
        _registrar_item_fila(item_fila, codigo_bruto)
        codigo |= codigo_bruto
    return codigo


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
        plano = planejar_album(settings, cliente, faixas)
    else:
        faixas = cliente.album(ref.id).faixas
        plano = planejar_album(settings, cliente, faixas)
    alterados = 0
    for faixa in faixas:
        # Mesmo nome de outra faixa (playlist): arquivo com sufixo
        # [ID] é o desta; sem sufixo, só retaga se a tag não disser
        # outro ID -- nunca sobrescreve tags da faixa vizinha.
        nomes = [nome_arquivo(settings, faixa)]
        nomes.append(f"{nomes[0]} [{faixa.id}]")
        for nome in nomes:
            achou = False
            for extensao in (".mp3", ".flac", ".opus", ".m4a", ".mp4"):
                caminho = os.path.join(plano.pasta, nome + extensao)
                if not os.path.isfile(caminho):
                    continue
                from deezer_dl.downloads.downloader import id_da_tag

                id_tag = id_da_tag(caminho)
                if id_tag and id_tag != faixa.id:
                    continue
                achou = True
                if tags_escrita.gravar(
                    caminho,
                    faixa,
                    multi=settings.multi_value_tags,
                    qualidade_real="",  # sem download: COMMENT real preservado
                    dry_run=bool(getattr(args, "dry_run", False)),
                ):
                    alterados += 1
                break
            if achou:
                break
    verbo = "seriam retagados" if getattr(args, "dry_run", False) else "retagado(s)"
    print(f"tag-only: {alterados} arquivo(s) {verbo} em {plano.pasta}")
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    settings = _settings(args)
    _aplicar_flags(args, settings)
    termo = " ".join(args.termo)
    resultados = _cliente(args, settings).buscar(termo, args.tipo, args.limite)
    ap = apresentacao(settings.accent_color)
    if not resultados:
        print(f"search: nada encontrado para {termo!r} ({args.tipo})")
        return 1
    pares = [
        (resultado.id, resultado.titulo + (f" -- {resultado.artista}" if resultado.artista else ""))
        for resultado in resultados
    ]
    print(
        "\n".join(
            ap.painel(
                f"Busca: {termo} ({args.tipo})", pares=pares, linhas=["Baixar prévia: dzdl dl <ID> --preview"]
            )
        )
    )
    return 0


def _cmd_lucky(args: argparse.Namespace) -> int:
    settings = _settings(args)
    _aplicar_flags(args, settings)
    termo = " ".join(args.termo)
    tipo = getattr(args, "type", "track")
    resultados = _cliente(args, settings).buscar(termo, tipo, max(args.number, 1))
    if len(resultados) < args.number:
        raise DeezerUltraError(f"lucky: nada encontrado para {termo!r} ({tipo})")
    escolhido = resultados[args.number - 1]
    print(
        f"lucky: {escolhido.titulo}"
        + (f" -- {escolhido.artista}" if escolhido.artista else "")
        + f" ({escolhido.id})"
    )
    ref = Referencia(tipo=tipo, id=escolhido.id)
    cliente = _cliente(args, settings)
    return _baixar_ref(args, settings, cliente, ref)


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
        for fid in ids_grupo:
            try:
                faixa = cliente.faixa(fid)
            except DeezerUltraError as exc:
                print(f"[!] retry {fid}: {exc}", file=sys.stderr)
                codigo |= 1
                continue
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
    ap = apresentacao(settings.accent_color)
    if not estado.get("logado"):
        print(
            "\n".join(
                ap.painel(
                    "Conta Deezer",
                    linhas=[
                        "Login: sem sessão guardada (catálogo público funciona sem login)",
                        "Para baixar faixas completas: dzdl login --browser, --from-browser, --web ou --arl",
                    ],
                )
            )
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
    print(
        "\n".join(
            ap.painel(
                "Conta Deezer",
                pares=pares,
                linhas=["Trocar de conta: dzdl login · Sair: dzdl logout"],
            )
        )
    )
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    pasta = _pasta_perfil(args)
    if args.acao == "reset":
        return assistente.executar(pasta)
    if args.acao == "path":
        print(settings_mod.caminho_config(pasta))
        return 0
    if args.acao == "perfis":
        return _cmd_perfis(args)
    if args.acao == "completar":
        acrescentadas = settings_mod.completar(pasta)
        print(
            f"config completar: {len(acrescentadas)} chave(s) acrescentada(s)"
            + (f" ({', '.join(acrescentadas)})" if acrescentadas else " -- nada faltava")
        )
        return 0
    if args.acao == "preferencias":
        return assistente.executar(pasta)
    settings = _settings(args)
    if args.acao == "get":
        if not args.chave:
            raise DeezerUltraError("uso: dzdl config get <chave>")
        if not hasattr(settings, args.chave):
            raise DeezerUltraError(f"chave desconhecida: {args.chave}")
        print(getattr(settings, args.chave))
        return 0
    if args.acao == "set":
        if not args.chave or args.valor == "":
            raise DeezerUltraError("uso: dzdl config set <chave> <valor>")
        novo = settings_mod.definir(args.chave, args.valor, pasta)
        print(f"{args.chave}: {getattr(novo, args.chave)}")
        return 0
    dados = {nome: getattr(settings, nome) for nome in sorted(vars(settings))}
    if args.json:
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
    else:
        ap = apresentacao(settings.accent_color)
        print(
            "\n".join(
                ap.painel(
                    "Configuração",
                    pares=[(nome, str(valor)) for nome, valor in dados.items()],
                    linhas=[
                        f"Arquivo: {settings_mod.caminho_config(pasta)}",
                        "Credencial não mora aqui: dzdl login / dzdl auth",
                    ],
                )
            )
        )
    return 0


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
            else "sem login (catálogo público ok; downloads completos pedem dzdl login)",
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
        ("ok", "Catálogo", "API pública oficial (api.deezer.com), sem login"),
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
    itens.append(
        (
            "aviso",
            "API pública",
            "api.deezer.com sem login; a Deezer anunciou fim da API pública p/ 2027 — erro claro se desligar",
        )
    )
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

    print(
        render_doctor(
            "Doctor -- deezer-dl-ultra",
            itens,
            acoes=[
                ("dzdl login --browser", "abrir navegador e capturar ARL automaticamente"),
                ("dzdl login --web", "página local 127.0.0.1:11113 (sem Playwright)"),
                ("dzdl dl <url>", "baixar completo (ARL) ou --preview para 30s"),
            ],
            largura=72,
            terminal=terminal(settings.accent_color),
        )
    )
    if canario is not None:
        from deezer_dl.cli import canario as canario_mod

        print("\n".join(canario_mod.linhas_relatorio(canario)))
        return 0 if canario.get("ok") else 1
    return 0


def _cmd_perfis(args: argparse.Namespace) -> int:
    base = settings_mod.pasta_config_padrao()
    print("padrão")
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        for nome in sorted(os.listdir(pasta_perfis)):
            if os.path.isdir(os.path.join(pasta_perfis, nome)):
                print(nome)
    return 0


def _cmd_perfil(args: argparse.Namespace) -> int:
    if not args.nome:
        print(f"perfil atual: {args.perfil or 'padrão'}")
        return _cmd_perfis(args)
    pasta = settings_mod.pasta_perfil(args.nome)
    if os.path.isfile(settings_mod.caminho_config(pasta)):
        print(f"perfil já existe: {args.nome} (use --perfil {args.nome})")
        return 0
    settings_mod.salvar(_settings(args), pasta)
    print(f"perfil criado: {args.nome} (use --perfil {args.nome})")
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
    else:
        raise DeezerUltraError(f"shell não suportado: {args.shell} (use bash, zsh ou fish)")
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
                if resultado.estado == "invalido":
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
        print(f"fila: {removidos} link(s) removido(s)")
        return 0
    if acao == "remover":
        if not 1 <= args.numero <= len(itens):
            raise DeezerUltraError(f"fila: número fora da lista: {args.numero}")
        os.remove(str(itens[args.numero - 1]["caminho"]))
        print(f"fila: item {args.numero} removido")
        return 0
    if acao == "repetir":
        voltaram = 0
        for item in itens:
            if item["estado"] == "falhou":
                _mover_item_fila(item, "pendente")
                voltaram += 1
        print(f"fila: {voltaram} falho(s) de volta a pendente (baixar: dzdl fila baixar)")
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
            codigo |= codigo_item
            # --tag-only não baixa: item continua pendente/falho.
            if not getattr(args, "dry_run", False) and not getattr(args, "tag_only", False):
                if codigo_item == 0:
                    try:
                        os.remove(str(item["caminho"]))
                    except OSError:
                        pass
                else:
                    _mover_item_fila(item, "falhou", erro="download não concluído; rode dzdl fila retry")
        return codigo
    if not itens:
        print("fila vazia. Adicione com: dzdl fila adicionar <url>")
        return 0
    for i, item in enumerate(itens, 1):
        nome = str(item["nome"] or item["link"])
        detalhe = f" ({item['link']})" if nome != str(item["link"]) else ""
        print(f"{i:02d}. [{item['estado']}] [{str(item['programa']).upper()}] {nome}{detalhe}")
    return 0


def _cmd_favoritos(args: argparse.Namespace) -> int:
    settings = _settings(args)
    _aplicar_flags(args, settings)
    cliente = _cliente(args, settings)
    faixas = cliente.favoritos_faixas()
    if not faixas:
        print("sync-favorites: nenhum favorito na conta")
        return 0
    plano = planejar_playlist(settings, cliente, "Favoritos", faixas)
    return _executar_plano(
        args,
        settings,
        cliente,
        plano,
        titulo="Favoritos",
        subtitulo="faixas favoritas da conta",
        playlist=True,
        contexto="playlist-id:favoritos:Favoritos",
    )


def _cmd_import_playlist(args: argparse.Namespace) -> int:
    caminho = os.path.expanduser(args.arquivo)
    if not os.path.isfile(caminho):
        raise DeezerUltraError(f"arquivo de playlist não encontrado: {caminho}")
    itens: list[str] = []
    if caminho.lower().endswith(".json"):
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
        bruto = dados.get("faixas", dados) if isinstance(dados, dict) else dados
        for item in bruto if isinstance(bruto, list) else []:
            itens.append(
                str(item.get("id") or item.get("url") or item.get("titulo") or item)
                if isinstance(item, dict)
                else str(item)
            )
    elif caminho.lower().endswith(".csv"):
        with open(caminho, encoding="utf-8", newline="") as fh:
            for linha in csv.reader(fh):
                if linha and linha[0].strip():
                    itens.append(" - ".join(c.strip() for c in linha if c.strip()))
    else:
        with open(caminho, encoding="utf-8") as fh:
            itens = [linha.strip() for linha in fh if linha.strip()]
    nome = args.name or os.path.splitext(os.path.basename(caminho))[0]
    print(f"import-playlist: {len(itens)} item(ns) em '{nome}'")
    for item in itens[:20]:
        print(f"  {item}")
    if len(itens) > 20:
        print(f"  ... e mais {len(itens) - 20}")
    if args.dry_run:
        print("[dry-run] nada foi baixado nem gravado")
        return 0
    settings = _settings(args)
    cliente = _cliente(args, settings)
    alvos: list[str] = []
    for item in itens:
        if eh_id(item) or "deezer." in item:
            alvos.append(item)
        elif args.auto:
            resultados = cliente.buscar(item, "track", 1)
            if resultados:
                alvos.append(resultados[0].id)
            else:
                print(f"[!] sem resultado na busca: {item}", file=sys.stderr)
        else:
            print(f"[!] item sem ID/URL (use --auto para buscar): {item}", file=sys.stderr)
    if not alvos:
        return 1
    args.alvos = alvos
    args.dry_run = False
    for atributo in ("tag_only", "no_sentinel", "playlist_as_albums", "no_m3u"):
        if not hasattr(args, atributo):
            setattr(args, atributo, False)
    return _cmd_dl(args, alvos)


def _cmd_export_playlist(args: argparse.Namespace) -> int:
    destino = os.path.expanduser(args.output)
    if os.path.exists(destino) and not args.force:
        raise DeezerUltraError(f"destino já existe: {destino} (use --force)")
    if os.path.isdir(os.path.expanduser(args.alvo)):
        faixas = indice_local(os.path.expanduser(args.alvo))
        manifesto = {"formato": "ultra-playlist", "origem": "deezer-dl-ultra", "faixas": faixas}
        with open(destino, "w", encoding="utf-8") as fh:
            json.dump(manifesto, fh, ensure_ascii=False, indent=2)
        print(f"export-playlist: {len(faixas)} faixa(s) em {destino}")
        return 0
    settings = _settings(args)
    ref = resolver_referencia(args.alvo, proxy=settings.proxy)
    playlist = _cliente(args, settings).playlist(ref.id)
    manifesto = {
        "formato": "ultra-playlist",
        "origem": "deezer-dl-ultra",
        "titulo": playlist.titulo,
        "id": playlist.id,
        "faixas": [
            {
                "id": faixa.id,
                "titulo": faixa.titulo,
                "artista": faixa.artista,
                "album": faixa.album,
                "album_id": faixa.album_id,
            }
            for faixa in playlist.faixas
        ],
    }
    with open(destino, "w", encoding="utf-8") as fh:
        json.dump(manifesto, fh, ensure_ascii=False, indent=2)
    print(f"export-playlist: {len(playlist.faixas)} faixa(s) em {destino}")
    return 0


def _cmd_hooks(args: argparse.Namespace) -> int:
    """Eventos/hooks configurados, sem executar nada (paridade irmãos)."""
    settings = _settings(args)
    ap = apresentacao(settings.accent_color)
    pares = [
        ("events_file", settings.events_file or "(desligado)"),
        ("on_complete", settings.on_complete or "(desligado)"),
        ("on_error", settings.on_error or "(desligado)"),
        ("on_finish", settings.on_finish or "(desligado)"),
        ("hook_timeout", f"{settings.hook_timeout}s"),
    ]
    print("\n".join(ap.painel("Hooks", pares=pares)))
    print("Configurar: dzdl config set on_complete <comando> (idem on_error/on_finish/events_file)")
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
        print(
            f"update: atual {__version__}, última {ultima or 'desconhecida'}"
            + (" -- há versão nova: pip install -U deezer-dl-ultra" if nova else "")
        )
    return 10 if (args.check and nova) else 0


def _pasta_local(args: argparse.Namespace, settings: settings_mod.Settings) -> str:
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


def _cmd_local(args: argparse.Namespace) -> int:
    settings = _settings(args)
    pasta = _pasta_local(args, settings)
    dry = bool(getattr(args, "dry_run", False))
    quer_json = bool(getattr(args, "json", False))
    ap = apresentacao(settings.accent_color)
    if args.comando in ("stats", "library"):
        dados = stats(pasta)
        if quer_json:
            print(json.dumps(dados, ensure_ascii=False, indent=2))
        else:
            pares = [
                ("Arquivos", str(dados["arquivos"])),
                ("Tamanho", f"{int(str(dados['bytes'])) / 1e9:.2f} GB".replace(".", ",")),
                ("Pasta", str(dados["pasta"])),
            ]
            if getattr(args, "artistas", False):
                pares += [(nome, f"{total} faixa(s)") for nome, total in artistas(pasta)[:20]]
            print("\n".join(ap.painel("Biblioteca", pares=pares)))
    elif args.comando == "scan":
        arquivos = listar_audio(pasta)
        if quer_json:
            print(json.dumps({"pasta": pasta, "arquivos": arquivos}, ensure_ascii=False, indent=2))
        else:
            print("\n".join(ap.painel("Scan", pares=[("Áudios", str(len(arquivos))), ("Pasta", pasta)])))
    elif args.comando == "duplicates":
        dups = duplicatas(pasta)
        if quer_json:
            print(json.dumps(dups, ensure_ascii=False, indent=2))
        else:
            linhas = [f"{len(dups)} grupo(s) de duplicatas em {pasta}"]
            for caminhos in dups.values():
                linhas.extend(f"  {caminho}" for caminho in caminhos)
            print("\n".join(ap.painel("Duplicatas", linhas=linhas)))
    elif args.comando == "artists":
        lista = artistas(pasta)
        if quer_json:
            print(json.dumps(lista, ensure_ascii=False, indent=2))
        else:
            print(
                "\n".join(
                    ap.painel(
                        "Artistas",
                        pares=[(nome, f"{total} faixa(s)") for nome, total in lista]
                        or [("Artistas", "nenhum áudio com tag de artista")],
                    )
                )
            )
    elif args.comando == "inspect":
        erros = 0
        alvos = listar_audio(pasta)
        if not alvos and os.path.isdir(pasta):
            print(f"inspect: 0 arquivo(s) de áudio em {pasta}")
            return 0
        resultados: list[dict[str, object]] = []
        for caminho in alvos or [pasta]:
            try:
                dados = inspecionar(caminho)
            except ValueError as exc:
                print(f"[!] {exc}", file=sys.stderr)
                erros += 1
                continue
            resultados.append(dados)
            if not quer_json:
                qualidade = ""
                if dados["bit_depth"] and dados["sample_rate"]:
                    qualidade = (
                        f" {dados['bit_depth']}bit/{int(str(dados['sample_rate'])) / 1000:g}kHz"
                    ).replace(".", ",")
                nome = " - ".join(x for x in (str(dados["artista"]), str(dados["titulo"])) if x)
                try:
                    from ultra_core.qualidade import sondar_qualidade

                    sonda = sondar_qualidade(caminho)
                    if sonda is not None and sonda.bitrate_kbps:
                        qualidade += f" {sonda.bitrate_kbps}kbps"
                except Exception:
                    pass
                print(f"{caminho}: {dados['formato']}{qualidade} {nome}".rstrip())
        if quer_json:
            print(json.dumps(resultados, ensure_ascii=False, indent=2, default=str))
        return 1 if erros else 0
    elif args.comando == "tags":
        if getattr(args, "covers_only", False) or getattr(args, "force_covers", False):
            raise DeezerUltraError(
                "atualizar capas pelo catálogo é no download: "
                "dzdl dl <url> --tag-only (nada foi alterado aqui)"
            )
        multi = settings.multi_value_tags
        if getattr(args, "multi_tags", False):
            multi = True
        if getattr(args, "no_multi_tags", False):
            multi = False
        alterados, erros_tags, por_grupo = retag_agrupado(
            pasta, dry_run=dry, multi=multi, limite=getattr(args, "limit", None)
        )
        relatorio = {
            "pasta": pasta,
            "alterados": alterados,
            "erros": erros_tags,
            "dry_run": dry,
            "multi_tags": multi,
            "grupos": por_grupo,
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
            linhas_grupo = [f"{grupo}: {total} arquivo(s)" for grupo, total in sorted(por_grupo.items())]
            print(
                "\n".join(
                    ap.painel(
                        "Tags (agrupado por álbum)",
                        pares=[
                            ("Arquivos", f"{alterados} {'seriam alterados' if dry else 'alterado(s)'}"),
                            ("Pasta", pasta),
                            ("Multi-tags", "sim" if multi else "não"),
                        ],
                        linhas=linhas_grupo,
                    )
                )
            )
        for erro in erros_tags:
            print(f"[!] {erro}", file=sys.stderr)
        return 1 if erros_tags else 0
    elif args.comando == "cleanup":
        apagar = bool(getattr(args, "apagar", False)) and not dry
        resultado = limpeza(pasta, apagar=apagar, idade_horas=getattr(args, "idade", None))
        total = len(resultado["temporarios"]) + len(resultado["pastas_vazias"])
        if quer_json:
            print(json.dumps(resultado, ensure_ascii=False, indent=2))
        else:
            linhas = [f"  {c}" for c in resultado["temporarios"] + resultado["pastas_vazias"]]
            linhas.append(
                f"cleanup: {total} item(ns) {'removido(s)' if apagar else 'seriam removidos'}"
                + ("" if apagar else " (use --apagar)")
            )
            print("\n".join(ap.painel("Cleanup", linhas=linhas)))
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
            )
            verbo = "seriam movidos" if dry else "movido(s)"
        if quer_json:
            print(json.dumps({"movidos": movidos, "erros": erros_organize}, ensure_ascii=False, indent=2))
        else:
            # Diff agrupado por pasta de destino (revisão tipo beets).
            por_destino: dict[str, list[tuple[str, str]]] = {}
            for origem, destino in movidos:
                por_destino.setdefault(os.path.dirname(destino), []).append((origem, destino))
            linhas = []
            for destino_pasta in sorted(por_destino):
                linhas.append(f"{destino_pasta}:")
                linhas.extend(
                    f"  {os.path.basename(origem)} -> {os.path.basename(destino)}"
                    for origem, destino in por_destino[destino_pasta]
                )
            linhas.append(f"organize: {len(movidos)} arquivo(s) {verbo}")
            print("\n".join(ap.painel("Organize", linhas=linhas)))
            if not dry and movidos and not getattr(args, "undo", False):
                # Fora do painel, numa linha só copiável, com a pasta
                # (e perfil/diário) usados: sem isso o undo procurava
                # a biblioteca padrão e não devolvia nada (devin).
                import shlex

                comando_undo = f"dzdl organize {shlex.quote(pasta)} --undo"
                if getattr(args, "perfil", ""):
                    comando_undo = (
                        f"dzdl --perfil {shlex.quote(args.perfil)} organize {shlex.quote(pasta)} --undo"
                    )
                if getattr(args, "journal", ""):
                    comando_undo += f" --journal {shlex.quote(journal)}"
                print(f"Desfazer: {comando_undo}")
                print(f"Diário: {journal}")
        for erro in erros_organize:
            print(f"[!] {erro}", file=sys.stderr)
        return 1 if erros_organize else 0
    elif args.comando == "lyrics":
        # Retroativo pelo motor do núcleo: provedores substituíveis,
        # formato/local/word-sync/tradução opt-in das chaves comuns.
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
        gravados = 0
        sem_letra: list[str] = []
        provedores_usados: dict[str, int] = {}
        from deezer_dl.api.models import Faixa as _Faixa
        from deezer_dl.biblioteca.local import _primeira, _tags
        from deezer_dl.letras.servico import buscar_e_gravar, origem_letra

        for caminho in arquivos:
            tags_arquivo = _tags(caminho)
            faixa_local = _Faixa(
                id=_primeira(tags_arquivo, "deezer_id"),
                titulo=_primeira(tags_arquivo, "title"),
                artista=_primeira(tags_arquivo, "artist", "albumartist"),
                album=_primeira(tags_arquivo, "album"),
                isrc=_primeira(tags_arquivo, "isrc"),
                upc=_primeira(tags_arquivo, "upc"),
            )
            if not faixa_local.titulo or not faixa_local.artista:
                sem_letra.append(caminho)
                continue
            if dry:
                continue
            faltantes = _saidas_letra_faltantes(settings, caminho, tags_arquivo)
            if not getattr(args, "force", False) and not faltantes:
                continue  # sem --force, letra existente nunca é trocada
            if getattr(args, "force", False) or len(faltantes) == (
                (2 if settings.lyrics_location == "ambos" else 1)
                * (2 if settings.lyrics_format == "ambos" else 1)
            ):
                resultado_letra: dict[str, object] = buscar_e_gravar(settings, faixa_local, caminho)
            else:
                # Só as saídas que faltam, uma a uma: a existente
                # (arquivo ou embutida) nunca é regravada.
                import dataclasses

                resultado_letra = {"success": False, "source": None}
                for local_falta, formato_falta in faltantes:
                    parcial = dataclasses.replace(
                        settings, lyrics_location=local_falta, lyrics_format=formato_falta
                    )
                    parcial_resultado = buscar_e_gravar(parcial, faixa_local, caminho)
                    if parcial_resultado.get("success"):
                        resultado_letra = parcial_resultado
            if not resultado_letra.get("success") and faixa_local.id:
                # Fallback nativo Deezer na mesma matriz formato x local.
                try:
                    from deezer_dl.letras.servico import gravar_letra_nativa

                    texto_nativo, sync_nativo = _cliente(args, settings).buscar_letra(faixa_local.id)
                    if texto_nativo:
                        resultado_letra = gravar_letra_nativa(
                            settings, faixa_local, caminho, texto_nativo, sync_nativo
                        )
                except Exception:
                    pass
            if resultado_letra.get("success"):
                gravados += 1
                fonte = str(resultado_letra.get("source") or "provedor")
                provedores_usados[fonte] = provedores_usados.get(fonte, 0) + 1
                origem = origem_letra(resultado_letra)
                if origem:
                    # Só o slot 07 do COMMENT: retag completo trocaria
                    # ALBUMARTIST etc. de coletânea (review devin).
                    try:
                        _atualizar_origem_letra(caminho, origem)
                    except Exception:
                        pass
            else:
                sem_letra.append(caminho)
        print(
            "\n".join(
                ap.painel(
                    "Letras",
                    pares=[
                        ("Gravados", f"{gravados} letra(s)" + (" (dry-run: nada gravado)" if dry else "")),
                        ("Sem letra", str(len(sem_letra))),
                        ("Formato/local", f"{settings.lyrics_format}/{settings.lyrics_location}"),
                        ("Pasta", pasta),
                    ],
                    linhas=[f"{fonte}: {total}" for fonte, total in sorted(provedores_usados.items())],
                )
            )
        )
        if sem_letra and not dry:
            raise DeezerUltraError(
                f"{len(sem_letra)} faixa(s) continuam sem letra nos provedores configurados"
            )
    elif args.comando == "sync-db":
        if settings.no_database and not dry:
            print("sync-db: no_database ligado no config; índice não gravado")
            return 0
        entradas = indice_local(pasta)
        if dry:
            print(f"[dry-run] sync-db: {len(entradas)} faixa(s) seriam indexadas")
        else:
            destino_pasta = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
            os.makedirs(destino_pasta, exist_ok=True)
            destino = os.path.join(destino_pasta, "catalogo-local.json")
            with open(destino, "w", encoding="utf-8") as fh:
                json.dump(entradas, fh, ensure_ascii=False, indent=2)
            print(f"sync-db: {len(entradas)} faixa(s) indexadas em {destino}")
    elif args.comando == "retry":
        pendencias = pendencias_retry(pasta)
        if not pendencias:
            print(f"retry: nada pendente em {pasta}")
            return 0
        for pendencia in pendencias:
            print(f"  {pendencia}")
        raise DeezerUltraError(f"retry: {len(pendencias)} pendência(s) na sentinela")
    return 0


def _main_interno(argv: list[str] | None = None) -> int:
    bruto = list(sys.argv[1:] if argv is None else argv)
    atalho_json = "--atalho-json" in bruto
    if "--atalho" in bruto or atalho_json:
        os.environ["DEEZER_DL_ATALHO"] = "1"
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
            comando = "watch"
        if not args.comando:
            config_existe = os.path.isfile(settings_mod.caminho_config(_pasta_perfil(args)))
            incompleto = bool(config_existe and _settings(args).assistente_incompleto)
            if (not config_existe or incompleto) and sys.stdin.isatty() and sys.stdout.isatty():
                return assistente.executar(_pasta_perfil(args))
            settings = _settings(args)
            print(
                home_texto(
                    settings.accent_color,
                    logado=auth.tem_login(_pasta_perfil(args)),
                    pasta=settings.directory,
                    qualidade=f"{QUALITY_NAMES[settings.quality]} ({QUALITY_LABELS[settings.quality]})",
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
            if not args.alvo:
                raise DeezerUltraError("uso: dzdl sync-playlist <url da playlist>")
            args.alvos = [args.alvo]
            return _cmd_dl(args, [args.alvo])
        if comando in ("sync-favorites", "watch"):
            return _cmd_favoritos(args)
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
    verdade (stdout TTY ou a-Shell/iOS) ganha linha sobrescritível;
    pipe/log/JSON/Atalho não recebem transitória.
    """
    try:
        from ultra_core.demora import configurar_demora

        modo_env = (os.environ.get("ULTRA_CORE_DEMORA") or "").strip().lower()
        atalho = "--atalho" in argv or "--atalho-json" in argv
        json_modo = modo_env == "json" or "--json" in argv or "--progress-json" in argv
        terminal = bool(getattr(sys.stdout, "isatty", lambda: False)()) or paths_mod.eh_ios()
        configurar_demora(
            quiet=modo_env == "quiet" or "--quiet" in argv,
            ativo=modo_env not in {"off", "0", "nao", "não", "false"},
            json_modo=json_modo,
            atalho=atalho,
            tty=terminal and not atalho and not json_modo,
            cor=False if ("--no-color" in argv or "NO_COLOR" in os.environ) else None,
        )
    except Exception:
        pass  # aviso de demora nunca derruba o comando


def main(argv: list[str] | None = None) -> int:
    """Porta única: no Atalho, resumo total em texto puro no fim."""
    bruto = list(sys.argv[1:] if argv is None else argv)
    _configurar_demora_da_cli(bruto)
    atalho = "--atalho" in bruto or "--atalho-json" in bruto
    codigo = _main_interno(bruto)
    if atalho:
        atalho_mod.EMISSOR.fechar()
        print(atalho_mod.resumo_texto())
        if "--atalho-json" in bruto:
            print(atalho_mod.resumo_json())
    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
