"""CLI do deezer-dl-ultra: mesmos comandos/modos dos irmãos.

Catálogo/busca pela API pública oficial sem login; favoritos e
recursos de conta via ARL ou OAuth oficial. Stream completo protegido
degrada com erro claro por faixa; --preview baixa a prévia oficial
de 30s. Modo local executa de verdade. Ctrl+C/EOF 130, uso 2 pt-BR.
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

from deezer_dl import __version__
from deezer_dl.api import auth
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import Referencia, eh_id, resolver_referencia
from deezer_dl.biblioteca.local import (
    artistas,
    duplicatas,
    gravar_lrc_embutido,
    indice_local,
    inspecionar,
    limpeza,
    listar_audio,
    normalizar_tags,
    organizar,
    pendencias_retry,
    stats,
)
from deezer_dl.cli import assistente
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
from deezer_dl.letras.retroativo import sem_lrc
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
    "sync-db",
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
        help="0=MP3 128, 1=MP3 320, 2=FLAC (stream protegido; ver --preview)",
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
        description="Terminal para o Deezer: catálogo público, conta OAuth e prévia oficial.",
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

    fila = sub.add_parser("fila", help="fila de links para baixar depois")
    fila_sub = fila.add_subparsers(dest="acao")
    fila_add = fila_sub.add_parser("adicionar", help="coloca links na fila")
    fila_add.add_argument("links", nargs="+")
    fila_sub.add_parser("listar", help="mostra a fila")
    fila_sub.add_parser("repetir", help="devolve à fila os que falharam")
    fila_limpar = fila_sub.add_parser("limpar", help="apaga links da fila")
    fila_limpar.add_argument("--falhados", action="store_true")
    fila_baixar = fila_sub.add_parser("baixar", help="baixa o que está na fila")
    _flags_download(fila_baixar)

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
        if nome == "cleanup":
            sp.add_argument("--apagar", action="store_true", help="remove de verdade")
            sp.add_argument("--idade", type=float, default=None, metavar="HORAS")
        if nome == "organize":
            sp.add_argument("-ff", "--folder-format", default="")
            sp.add_argument("-tf", "--track-format", default="")
            sp.add_argument("--show-files", action="store_true")
        if nome == "inspect":
            sp.add_argument("--resumo", action="store_true")
            sp.add_argument("--completo", action="store_true")
        if nome == "stats":
            sp.add_argument("--artistas", action="store_true")
        if nome == "duplicates":
            sp.add_argument("--por-isrc", action="store_true")
        if nome == "retry":
            sp.add_argument("--preview", action="store_true", help="baixar a prévia oficial de 30s")

    doctor = sub.add_parser("doctor", aliases=["check"], help="diagnóstico do ambiente")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--fix", action="store_true", help="cria pasta e completa config")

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
    if getattr(args, "no_og_cover", False):
        settings.og_cover = False
    if getattr(args, "no_cover", False):
        settings.embed_art = False
        settings.save_cover_file = False
    if getattr(args, "proxy", ""):
        settings.proxy = args.proxy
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
    capa = None if dry_run else _capa_do_lote(cliente, capa_url, settings)
    total = len(plano.faixas)

    def progresso(resultado: ResultadoItem) -> None:
        indice = _indice_faixa(resultado, total)
        nome = resultado.faixa.titulo or resultado.faixa.id
        if resultado.erro:
            print(f"{indice} {nome} -- falha: {resultado.erro}")
        elif resultado.pulada:
            print(
                f"{indice} {nome} -- {'dry-run' if dry_run else 'já existe'}"
                + (f" ({resultado.qualidade_real})" if resultado.qualidade_real else "")
            )
        else:
            print(f"{indice} {nome} -- {resultado.qualidade_real}")

    resultados = asyncio.run(
        baixar_plano(
            settings,
            cliente,
            plano,
            capa=capa,
            dry_run=dry_run,
            progresso=progresso,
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
    settings = _settings(args)
    _aplicar_flags(args, settings)
    brutos = alvos if alvos is not None else args.alvos
    ap = apresentacao(settings.accent_color)
    dry_run = bool(getattr(args, "dry_run", False))
    cliente = _cliente(args, settings)
    codigo = 0
    for bruto in brutos:
        # Falha de um alvo (link inválido, lista @ ausente) é do item,
        # nunca do lote: a fila registra e os seguintes continuam.
        try:
            expandidos = _expandir_alvos([bruto])
        except (DeezerUltraError, OSError) as exc:
            print(f"[!] {bruto}: {exc}", file=sys.stderr)
            if codigos_por_alvo is not None:
                codigos_por_alvo[bruto] = 1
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
            if dry_run:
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


def _cmd_auth(args: argparse.Namespace) -> int:
    settings = _settings(args)
    estado = auth.estado_login(_pasta_perfil(args))
    if getattr(args, "json", False):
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
    if metodo.startswith("arl"):
        if estado.get("can_stream_lossless"):
            plano = "Lossless (FLAC)"
        elif estado.get("can_stream_hq"):
            plano = "HQ (MP3 320 kbps)"
        else:
            plano = "Padrão (MP3 128 kbps)"
        pares.append(("Plano", plano))
        if estado.get("country"):
            pares.append(("País", str(estado["country"])))
    pares.append(("Validação", "a API valida o token no uso da conta"))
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
    estado = auth.estado_login(pasta)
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
    if str(estado.get("metodo") or "").startswith("arl"):
        plano = (
            "Lossless (FLAC)"
            if estado.get("can_stream_lossless")
            else ("HQ (MP3 320 kbps)" if estado.get("can_stream_hq") else "Padrão (MP3 128 kbps)")
        )
        itens.append(("ok", "Plano da conta", plano))
    # accent_color inválido não bloqueia nada (cai na cor padrão com
    # aviso), mas o doctor aponta; nome válido não é aviso.
    aviso_accent = settings_mod.aviso_accent(pasta)
    if aviso_accent:
        itens.append(("aviso", "accent_color", aviso_accent))
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "itens": [{"nivel": n, "nome": nome, "detalhe": d} for n, nome, d in itens],
                    "login": estado,
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
        return 0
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


def _arquivo_fila(args: argparse.Namespace) -> str:
    pasta = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    os.makedirs(pasta, exist_ok=True)
    return os.path.join(pasta, "fila.json")


def _ler_fila(args: argparse.Namespace) -> list[dict[str, str]]:
    caminho = _arquivo_fila(args)
    if not os.path.isfile(caminho):
        return []
    try:
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
        return dados if isinstance(dados, list) else []
    except (OSError, ValueError):
        return []


def _gravar_fila(args: argparse.Namespace, fila: list[dict[str, str]]) -> None:
    with open(_arquivo_fila(args), "w", encoding="utf-8") as fh:
        json.dump(fila, fh, ensure_ascii=False, indent=2)


def _cmd_fila(args: argparse.Namespace) -> int:
    fila = _ler_fila(args)
    acao = getattr(args, "acao", None) or "listar"
    if acao == "adicionar":
        novos = [link for link in args.links if link not in {i["link"] for i in fila}]
        fila.extend({"link": link, "estado": "pendente"} for link in novos)
        _gravar_fila(args, fila)
        print(f"fila: {len(novos)} link(s) adicionado(s), {len(fila)} no total")
        return 0
    if acao == "limpar":
        antes = len(fila)
        fila = [i for i in fila if i.get("estado") != "falhou"] if args.falhados else []
        _gravar_fila(args, fila)
        print(f"fila: {antes - len(fila)} link(s) removido(s)")
        return 0
    if acao == "repetir":
        for item in fila:
            if item.get("estado") == "falhou":
                item["estado"] = "pendente"
        _gravar_fila(args, fila)
        print(f"fila: {sum(1 for i in fila if i['estado'] == 'pendente')} pendente(s)")
        return 0
    if acao == "baixar":
        pendentes = [i["link"] for i in fila if i.get("estado") == "pendente"]
        if not pendentes:
            print("fila: nada pendente")
            return 0
        args.alvos = pendentes
        codigos: dict[str, int] = {}
        codigo = _cmd_dl(args, pendentes, codigos)
        if not getattr(args, "dry_run", False):
            for item in fila:
                if item.get("estado") == "pendente" and item["link"] in codigos:
                    item["estado"] = "baixado" if codigos[item["link"]] == 0 else "falhou"
            _gravar_fila(args, fila)
        return codigo
    if not fila:
        print("fila vazia. Adicione com: dzdl fila adicionar <url>")
        return 0
    for i, item in enumerate(fila, 1):
        print(f"{i:02d}. [{item.get('estado', 'pendente')}] {item['link']}")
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
        alterados, erros_tags = normalizar_tags(
            pasta, dry_run=dry, multi=multi, limite=getattr(args, "limit", None)
        )
        relatorio = {
            "pasta": pasta,
            "alterados": alterados,
            "erros": erros_tags,
            "dry_run": dry,
            "multi_tags": multi,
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
            print(
                "\n".join(
                    ap.painel(
                        "Tags",
                        pares=[
                            ("Arquivos", f"{alterados} {'seriam alterados' if dry else 'alterado(s)'}"),
                            ("Pasta", pasta),
                            ("Multi-tags", "sim" if multi else "não"),
                        ],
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
        movidos, erros_organize = organizar(
            pasta,
            dry_run=dry,
            folder_format=getattr(args, "folder_format", ""),
            track_format=getattr(args, "track_format", ""),
        )
        if quer_json:
            print(json.dumps({"movidos": movidos, "erros": erros_organize}, ensure_ascii=False, indent=2))
        else:
            linhas = [f"  {origem} -> {destino}" for origem, destino in movidos]
            linhas.append(f"organize: {len(movidos)} arquivo(s) {'seriam movidos' if dry else 'movido(s)'}")
            print("\n".join(ap.painel("Organize", linhas=linhas)))
        for erro in erros_organize:
            print(f"[!] {erro}", file=sys.stderr)
        return 1 if erros_organize else 0
    elif args.comando == "lyrics":
        faltando = sem_lrc(pasta)
        if getattr(args, "limit", None):
            faltando = faltando[: args.limit]
        gravados = 0
        if not dry:
            gravados = sum(1 for caminho in faltando if gravar_lrc_embutido(caminho))
            faltando = [c for c in sem_lrc(pasta)]
            if getattr(args, "limit", None):
                faltando = faltando[: args.limit]
        print(
            "\n".join(
                ap.painel(
                    "Letras",
                    pares=[
                        ("Gravados", f"{gravados} .lrc a partir da letra embutida"),
                        ("Sem .lrc", str(len(faltando))),
                        ("Pasta", pasta),
                    ],
                )
            )
        )
        if faltando and not dry:
            raise DeezerUltraError(
                f"{len(faltando)} faixa(s) continuam sem .lrc (API pública do Deezer não entrega letras)"
            )
    elif args.comando == "sync-db":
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


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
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
        if comando == "atalho":
            print("No a-Shell: dzdl search <termo>, depois dzdl dl <url> --preview")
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


if __name__ == "__main__":
    raise SystemExit(main())
