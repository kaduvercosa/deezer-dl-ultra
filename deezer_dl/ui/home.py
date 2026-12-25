"""Home/ajuda no desenho único: painéis agrupados, sessão e início rápido.

Regra do Eduardo (2026-12-13): só comandos e rótulos antes de ':' em
accent_color; explicações na cor padrão do terminal. Sem cor
(NO_COLOR/pipe), sai texto puro. A home mostra o estado real local
(login guardado ou não, pasta, qualidade pedida) sem tocar a rede.
"""

from __future__ import annotations

from deezer_dl import __version__
from deezer_dl.ui.apresentacao import apresentacao, terminal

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
    """Logo DEEZER-DL / ULTRA; tela estreita cai p/ DZDL (desenho irmãos)."""
    line1, line2 = _render_word("DEEZER-DL"), _render_word("ULTRA")
    if cols >= len(line1[0]) + 5:
        linhas = []
        for word in (line1, line2):
            pad = " " * max((cols - len(word[0])) // 2, 0)
            linhas += [pad + row for row in word]
        return "\n".join(linhas)
    short = _render_word("DZDL")
    pad = " " * max((cols - len(short[0])) // 2, 0)
    return "\n".join(pad + row for row in short)


GRUPOS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Conta",
        [
            ("login", "entrar com ARL (--browser, --from-browser, --web, --arl)"),
            ("auth / user / me", "estado do login guardado e plano, sem expor segredo"),
            ("logout", "apagar a sessão guardada neste aparelho"),
            ("config reset", "assistente de primeira configuração"),
            ("doctor", "diagnóstico (login, decrypt, navegador, ultra-core)"),
        ],
    ),
    (
        "Baixar e buscar",
        [
            ("dl <url|id>", "baixar completo (ARL) ou prévia oficial (--preview)"),
            ("search [termo]", "busca interativa (-t tipo, -sq, --layout, --multiplo)"),
            ("lucky <termo>", "baixar o primeiro resultado da busca"),
            ("sync-playlist <url>", "sync com diff (--download-new/--missing/--every)"),
            ("sync-favorites", "favoritos com diff (--download-new/--missing/--every)"),
            ("import-playlist <arquivo>", "importar playlist de arquivo/lista"),
            ("export-playlist <url>", "exportar manifesto Ultra Playlist"),
            ("artists", "artistas da biblioteca / da conta"),
            ("watch [pasta]", "observar pasta e completar letras"),
            ("retry [pasta]", "retomar downloads incompletos"),
            ("fila", "fila única udl/Qobuz/Tidal/Deezer (adicionar/listar/retry/baixar)"),
        ],
    ),
    (
        "Biblioteca local",
        [
            ("tags [pasta]", "retag retroativo (--calcular-replaygain, --resume, relatório)"),
            ("lyrics [pasta]", "letras retroativas (.lrc, embutidas, --resume)"),
            ("duplicates [pasta]", "duplicatas por conteúdo ou --por-isrc"),
            ("cleanup [pasta]", "limpeza (simula; --apagar remove)"),
            ("organize [pasta]", "organizar pastas/nomes pelas tags"),
            ("library / stats / scan", "biblioteca (listar/albuns/sem-letra), scan x catálogo"),
            ("inspect <arquivo|pasta>", "inspecionar áudio (qualidade real, tags)"),
            ("sync-db [pasta]", "sincronizar o índice local"),
        ],
    ),
    (
        "Programa",
        [
            ("config show|get|set|path", "configuração (completar/preferencias também)"),
            ("perfil / perfis", "perfis de configuração separados"),
            ("completion bash|zsh|fish", "completar comandos no shell"),
            ("update --check", "verificar se há versão nova"),
            ("atalho", "atalho do iOS/a-Shell (dl --atalho, telas de 32)"),
            ("hooks", "eventos/hooks/webhook/ntfy/rescan configurados"),
        ],
    ),
]

COMANDOS: list[tuple[str, str]] = [item for _grupo, itens in GRUPOS for item in itens]


def home_texto(
    accent: str = "",
    *,
    logado: bool | None = None,
    pasta: str = "",
    qualidade: str = "",
    largura: int | None = None,
    ui_density: str = "auto",
    layout: str = "auto",
) -> str:
    ap = apresentacao(accent, largura=largura, ui_density=ui_density, layout=layout)
    cols = largura or 72
    term = terminal(accent)
    logo = logo_texto(min(cols, 110))
    if term.cor_ligada:
        logo = f"{term.accent.escape}{logo}\x1b[0m"
    versao = f"v{__version__}"
    recuo = " " * max((min(cols, 110) - len(versao)) // 2, 0)
    if term.cor_ligada:
        versao = f"{recuo}\x1b[38;5;245m{versao}\x1b[0m"
    else:
        versao = recuo + versao
    blocos: list[list[str]] = [[logo, versao]]
    sessao: list[tuple[str, str]] = []
    if logado is not None:
        sessao.append(
            ("Login", "sessão guardada neste aparelho" if logado else "sem login (catálogo público funciona)")
        )
    if qualidade:
        sessao.append(("Qualidade pedida", qualidade))
    if pasta:
        sessao.append(("Pasta", pasta))
    blocos.append(
        ap.painel(
            f"deezer-dl-ultra {__version__}",
            pares=sessao,
            linhas=[
                "Terminal para o Deezer, irmão do qobuz, tidal e amazon ultra.",
                "Com ARL + backend Blowfish baixa faixas completas conforme",
                "o plano (FLAC/320/128). Sem login, prévia oficial de 30s.",
            ],
        )
    )
    blocos.append(
        ap.painel(
            "Início rápido",
            linhas=[
                "1. dzdl login --browser (ou --from-browser / --web / --arl)",
                "2. dzdl search <termo>: busca no catálogo público, sem login",
                "3. dzdl dl <url>: baixa completo com ARL (ou --preview 30s)",
                "4. dzdl doctor: confere login, decrypt, navegador e ultra-core",
            ],
        )
    )
    for grupo, itens in GRUPOS:
        blocos.append(ap.painel(grupo, linhas=[f"{cmd}: {desc}" for cmd, desc in itens]))
    blocos.append(
        ap.painel(
            "Ajuda",
            linhas=[
                "dzdl <comando> --help: opções e exemplo de cada comando",
                "dzdl login --help: login ARL pelo navegador ou colagem",
                "docs/LOGIN.md e docs/COMANDOS.md: referência completa",
            ],
        )
    )
    from ultra_core.ui.apresentacao import juntar_blocos

    return juntar_blocos(*blocos)
