"""Home/ajuda no desenho único: ``render_home`` do núcleo + sessão.

Mesmo desenho do qobuz/tidal: logo em accent (DEEZER-DL/ULTRA no
largo, DZDL no estreito), versão em cinza logo abaixo, aviso de
update quando o probe acha versão nova, painéis de início rápido,
comandos (tabela no largo, cartões no estreito), flags globais e
dicas -- tudo pelo ``ultra_core.ui.paineis.render_home``. A sessão
(login guardado, qualidade pedida, pasta) sai em painel próprio,
sem tocar a rede. Regra do Eduardo: só comandos e rótulos antes de
':' em accent; explicações na cor padrão. Sem cor, texto puro.
"""

from __future__ import annotations

import os
from collections.abc import Callable

from deezer_dl import __version__
from deezer_dl.ui.apresentacao import apresentacao, largura_terminal, terminal

_LOGO_FONT = {
    "A": ["01110", "10001", "11111", "10001", "10001"],
    "D": ["11110", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "11110", "10000", "11111"],
    "L": ["10000", "10000", "10000", "10000", "11111"],
    "R": ["11110", "10001", "11110", "10100", "10010"],
    "T": ["11111", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "01110"],
    "Z": ["11111", "00010", "00100", "01000", "11111"],
    "-": ["00000", "00000", "11111", "00000", "00000"],
}


def _render_word(word: str) -> list[str]:
    rows = ["" for _ in range(5)]
    for i, ch in enumerate(word):
        glyph = _LOGO_FONT[ch]
        for r in range(5):
            rows[r] += "".join("\u2588" if px == "1" else " " for px in glyph[r])
            if i != len(word) - 1:
                rows[r] += " "
    return rows


def logo_texto(cols: int = 72) -> str:
    """Logo DEEZER-DL / ULTRA centrado; estreito cai p/ DZDL.

    A arte inteira tem 53 colunas: cabe de 58 em diante (62 do
    celular deitado mostra DEEZER-DL/ULTRA); em 40 (celular em pé)
    sai o DZDL de 23, nunca arte cortada nem linha estourando a
    largura pedida.
    """
    line1, line2 = _render_word("DEEZER-DL"), _render_word("ULTRA")
    if cols >= len(line1[0]) + 5:
        linhas = []
        for word in (line1, line2):
            pad = " " * max((cols - len(word[0])) // 2, 0)
            linhas += [(pad + row).rstrip() for row in word]
        return "\n".join(linhas)
    short = _render_word("DZDL")
    pad = " " * max((cols - len(short[0])) // 2, 0)
    return "\n".join((pad + row).rstrip() for row in short)


# nome, aliases, descrição, uso, exemplo (uso/exemplo sem o programa).
COMANDOS_HOME: list[tuple[str, str, str, str, str]] = [
    (
        "login",
        "",
        "entrar com ARL (navegador, cookie local ou colagem) ou OAuth",
        "login [--browser|--web|--arl]",
        "login",
    ),
    (
        "auth",
        "user, account, me, info, profile",
        "estado do login guardado e plano, sem expor segredo",
        "auth [--json]",
        "auth",
    ),
    ("logout", "", "apagar a sessão guardada neste aparelho", "logout [-y]", "logout"),
    (
        "dl",
        "",
        "baixar faixa, álbum, artista ou playlist (completo ou --preview)",
        "dl [opções] <url|id>",
        "dl https://www.deezer.com/album/302127",
    ),
    (
        "search",
        "i, interactive, fun",
        "busca interativa; sem termo, menu de tipo/favoritos",
        "search [termo] [-t tipo]",
        'search -t album "Daft Punk"',
    ),
    (
        "lucky",
        "",
        "baixar os N primeiros resultados (-n)",
        "lucky [-t tipo] [-n N] <termo>",
        'lucky "Discovery" -n 3',
    ),
    (
        "sync-playlist",
        "sp",
        "sync com diff nominal; órfãs p/ _removidas/",
        "sync-playlist <url> [-y]",
        "sp <url> --download-missing",
    ),
    (
        "sync-favorites",
        "sf",
        "favoritos com diff nominal; órfãs p/ _removidas/",
        "sync-favorites [-y]",
        "sf --download-new",
    ),
    (
        "import-playlist",
        "ip",
        "importar com matching ISRC/fuzzy p/ pasta local",
        "import-playlist <arquivo> [--name NOME]",
        "ip lista.csv --auto",
    ),
    (
        "export-playlist",
        "",
        "exportar Ultra Playlist v1 (--force/--json)",
        "export-playlist <url|pasta> -o <arquivo>",
        "export-playlist <url> -o mix.json",
    ),
    (
        "artists",
        "artist-review",
        "artistas da biblioteca/conta (alfabética ou sorteio)",
        "artists [--modo sorteio] [--ordenar nome]",
        "artists --modo sorteio",
    ),
    ("watch", "", "observar pasta e completar letras", "watch [pasta]", "watch ~/Music"),
    ("retry", "", "retomar downloads incompletos (sentinela e fila)", "retry [pasta]", "retry --atalho"),
    ("fila", "", "fila única udl/Qobuz/Tidal/Deezer", "fila [adicionar|listar|retry|baixar]", "fila retry"),
    ("adicionar", "add", "coloca links na fila única com nome", "adicionar <link>...", 'adicionar "LINK"'),
    (
        "tags",
        "",
        "retag retroativo (capas, ReplayGain, --force/--undo)",
        "tags [pasta] [--force|--undo]",
        "tags --calcular-replaygain ~/Music",
    ),
    (
        "lyrics",
        "",
        "letras retroativas (.lrc/ttml, --force/--undo/--json)",
        "lyrics [pasta] [--force|--undo]",
        "lyrics ~/Music",
    ),
    (
        "duplicates",
        "dups",
        "duplicatas por conteúdo ou ISRC (--mover/--desfazer)",
        "duplicates [pasta]",
        "duplicates ~/Music --por-isrc",
    ),
    (
        "cleanup",
        "clean",
        "limpeza de temporários/pastas vazias (simula; --apagar remove)",
        "cleanup [pasta]",
        "cleanup --apagar",
    ),
    (
        "organize",
        "rename",
        "organizar pastas/nomes pelas tags (--undo desfaz)",
        "organize [pasta]",
        "organize --dry-run ~/Music",
    ),
    (
        "library",
        "lib",
        "biblioteca local (listar/albuns/sem-capa/formatos/generos)",
        "library [ação] [pasta]",
        "library sem-letra",
    ),
    (
        "stats",
        "",
        "estatísticas da biblioteca (formatos, artistas, gêneros)",
        "stats [--artistas|--generos|--anos]",
        "stats --artistas",
    ),
    (
        "scan",
        "library-scan",
        "disco x catálogo local (novos/sumidos, --gravar)",
        "scan [pasta] [--gravar]",
        "scan ~/Music",
    ),
    (
        "inspect",
        "",
        "inspecionar áudio (--auditar/--comparar/--espectro)",
        "inspect <arquivo|pasta> [--auditar]",
        "inspect faixa.flac --completo",
    ),
    ("sync-db", "", "sincronizar o índice local", "sync-db [pasta]", "sync-db ~/Music"),
    (
        "doctor",
        "check",
        "diagnóstico (origem editável/clone, ultra-core)",
        "doctor [--fix] [--json] [--dry-run]",
        "doctor",
    ),
    (
        "config",
        "cfg",
        "configuração (backup/exportar/importar/completar/reset -y)",
        "config [ação] [chave] [valor]",
        "config preferencias",
    ),
    (
        "perfil",
        "",
        "mostrar ou criar perfil de configuração",
        "perfil [nome] [--force] [--json]",
        "perfil casa",
    ),
    ("perfis", "profiles", "listar perfis de configuração", "perfis", "perfis"),
    (
        "completion",
        "",
        "completar comandos no shell",
        "completion [bash|zsh|fish|powershell]",
        "completion bash",
    ),
    (
        "update",
        "upgrade",
        "verificar/aplicar versão nova (-y, origem pip/clone)",
        "update [--check|-y]",
        "update --check",
    ),
    (
        "hooks",
        "",
        "hooks configurados e exemplos (--exemplos/--json)",
        "hooks [--exemplos]",
        "hooks --exemplos",
    ),
    ("atalho", "", "atalho do iOS/a-Shell (dl --atalho, telas de 32)", "atalho", "atalho"),
]

GRUPOS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Conta", [(c[0], c[2]) for c in COMANDOS_HOME[:3]]),
    ("Baixar e buscar", [(c[0], c[2]) for c in COMANDOS_HOME[3:15]]),
    ("Biblioteca local", [(c[0], c[2]) for c in COMANDOS_HOME[15:25]]),
    ("Programa", [(c[0], c[2]) for c in COMANDOS_HOME[25:]]),
]

COMANDOS: list[tuple[str, str]] = [(c[0], c[2]) for c in COMANDOS_HOME]

FLAGS_GLOBAIS: list[tuple[str, str]] = [
    ("-h, --help", "esta ajuda (ou a do comando)"),
    ("--perfil/--profile NOME", "perfil de configuração separado"),
    ("-r, --reset", "assistente de primeira configuração"),
    ("-v, --verbose", "log detalhado"),
    ("--quiet", "só avisos e erros"),
    ("--no-color", "sem cor (equivale a NO_COLOR)"),
    ("--ui MODO", "densidade visual: auto, compact ou comfortable"),
    ("--layout/--interactive-layout MODO", "layout do seletor: auto, cartao, compacto ou tabela"),
    ("-p, --purge", "apaga o índice local de downloads do perfil"),
    ("--proxy URL", "proxy http(s):// ou socks5://"),
    ("--log-level NÍVEL", "DEBUG/INFO/WARNING/ERROR/CRITICAL"),
    ("--sync-db [PASTA]", "atalho de: sync-db [PASTA]"),
    ("--find-duplicates [PASTA]", "atalho de: duplicates [PASTA]"),
    ("--watch [PASTA]", "atalho de: watch [PASTA]"),
    ("-sc, --show-config", "atalho de: config show"),
    ("--version", "versão instalada"),
]

INICIO_RAPIDO: list[tuple[str, str, str]] = [
    ("1", "dzdl login", "entra na conta (métodos guiados; desktop: --browser)"),
    ("2", "dzdl search <termo>", "busca no catálogo (gateway; pública é fallback)"),
    ("3", "dzdl dl <url>", "baixa completo com ARL (ou --preview, prévia de 30s)"),
    ("4", "dzdl doctor", "se algo não funcionar"),
]

DICAS: list[tuple[str, str]] = [
    ("dzdl <comando> --help", "opções e exemplo de cada comando, em painéis"),
    ("dzdl config get quality", "lê uma chave do config.ini (set/completar também)"),
    ("dzdl tags --undo", "desfaz o último lote de tags (lyrics --undo idem)"),
    ("dzdl config backup", "cópia do config.ini sem credenciais"),
]


def _largura_terminal(largura: int | None, ui_density: str) -> int:
    if largura:
        return max(24, int(largura))
    if ui_density == "compact":
        return 48
    # shutil respeita COLUMNS e o fd; os.get_terminal_size() sozinho
    # ignorava COLUMNS e a home estourava a tela estreita (a-Shell).
    return largura_terminal()


def home_texto(
    accent: str = "",
    *,
    logado: bool | None = None,
    pasta: str = "",
    qualidade: str = "",
    largura: int | None = None,
    ui_density: str = "auto",
    layout: str = "auto",
    nova_versao: str = "",
) -> str:
    """Home completa: logo/versão/update, painéis do núcleo e sessão."""
    from ultra_core.ui.apresentacao import juntar_blocos
    from ultra_core.ui.paineis import ComandoInfo, render_aviso_update, render_home

    cols = _largura_terminal(largura, ui_density)
    term = terminal(accent, ui_density=ui_density, layout=layout)
    ap = apresentacao(accent, largura=cols, ui_density=ui_density, layout=layout)
    logo = logo_texto(min(cols, 110))
    # render_home colore logo/versão e monta uso/início/comandos/flags.
    texto = render_home(
        "dzdl",
        [ComandoInfo(nome=n, aliases=a, descricao=d, uso=u, exemplo=e) for n, a, d, u, e in COMANDOS_HOME],
        texto_versao=" " * max((min(cols, 110) - len(f"deezer-dl-ultra v{__version__}")) // 2, 0)
        + f"deezer-dl-ultra v{__version__}",
        logo=logo,
        flags=FLAGS_GLOBAIS,
        inicio_rapido=INICIO_RAPIDO,
        dicas=DICAS,
        largura=cols,
        terminal=term,
    )
    blocos: list[str] = [texto]
    if nova_versao and nova_versao != __version__:
        from deezer_dl.configuracao.origem import comando_atualizacao, origem_instalacao

        aviso = render_aviso_update(
            __version__,
            nova_versao,
            # Clone/editável não se atualiza pelo pip: comando honesto.
            comando=comando_atualizacao(origem_instalacao()),
            largura=cols,
            terminal=term,
        )
        # Aviso logo abaixo da versão: entra depois do logo (10 ou 5
        # linhas) + versão + uso, antes dos painéis.
        linhas = texto.splitlines()
        corte = min(len(logo.splitlines()) + 2, len(linhas))
        blocos = ["\n".join([*linhas[:corte], aviso, *linhas[corte:]])]
    sessao: list[tuple[str, str]] = []
    if logado is not None:
        sessao.append(
            ("Login", "sessão guardada neste aparelho" if logado else "sem login (catálogo pela API pública)")
        )
    if qualidade:
        sessao.append(("Qualidade pedida", qualidade))
    if pasta:
        sessao.append(("Pasta", pasta))
    if sessao:
        blocos.append("\n".join(ap.painel("Sessão", pares=sessao)))
    return juntar_blocos(*blocos)


def probe_update(timeout: float = 1.2) -> Callable[[], str]:
    """Consulta o PyPI em segundo plano; devolve ``esperar()``.

    Igual ao qobuz: roda enquanto a home monta, ``esperar()`` devolve
    a versão nova ou ``""`` (sem rede/timeout/desligado/atualizado a
    home sai igual). Desliga com ``DEEZER_DL_NO_UPDATE_CHECK=1``.
    """
    if os.environ.get("DEEZER_DL_NO_UPDATE_CHECK", "").strip().lower() not in ("", "0", "false"):
        return lambda: ""

    def _consultar() -> str:
        try:
            import json
            import urllib.request

            pedido = urllib.request.Request(
                "https://pypi.org/pypi/deezer-dl-ultra/json",
                headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
            )
            with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
                dados = json.load(resposta)
            ultima = str(dados.get("info", {}).get("version", "")).lstrip("vV")
            return ultima if ultima and _versao_maior(ultima, __version__) else ""
        except Exception:
            return ""  # probe é extra: home nunca quebra por rede

    # Pool ``rede`` (fio daemon): probe pendurado abandona sem
    # prender a saída, igual ao fio daemon próprio de antes.
    from deezer_dl.nucleo.executores import abandonar, submeter

    futuro = submeter("rede", _consultar)

    def _esperar() -> str:
        try:
            return futuro.result(timeout=timeout + 0.3) or ""
        except Exception:
            abandonar("rede", futuro)
            return ""

    return _esperar


def _versao_maior(candidata: str, atual: str) -> bool:
    def partes(v: str) -> tuple[int, ...]:
        numeros = []
        for pedaco in v.replace("-", ".").split("."):
            digitos = "".join(c for c in pedaco if c.isdecimal())
            numeros.append(int(digitos) if digitos else 0)
        return tuple(numeros)

    return partes(candidata) > partes(atual)
