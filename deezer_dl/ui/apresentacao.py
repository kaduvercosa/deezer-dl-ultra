"""Desenho único da família ultra, ligado ao accent do config.

Mesma regra dos irmãos: painel de até 72 colunas com conteúdo dentro,
pares ``Rótulo: valor`` com rótulo em accent e valor/explicação na cor
padrão, um respiro entre blocos, ``NO_COLOR`` sem ANSI. A implementação
mora no ultra-core; aqui só ligamos terminal/accent do programa.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
from typing import Any

from ultra_core.ui import TerminalUI
from ultra_core.ui.apresentacao import Apresentacao, colorir_rotulo, juntar_blocos, parece_rotulo
from ultra_core.ui.cor import Accent, detectar_cor

from deezer_dl.configuracao.accent import resolver_accent


def terminal(
    accent_color: str = "",
    *,
    ui_density: str = "auto",
    layout: str = "auto",
    quiet: bool = False,
    verbose: bool = False,
) -> TerminalUI:
    definir_accent_atual(accent_color)
    cor = detectar_cor(os.environ, sys.argv)
    # Nome de cor básico ("red"/"vermelho") é resolvido para o RGB da
    # cor e inválido cai na cor padrão com aviso -- nunca degrada em
    # silêncio nem bloqueia a abertura (configuracao/accent.py).
    # --ui (densidade) e --layout (seletor) vão ao TerminalUI do
    # núcleo, igual aos irmãos; valor inválido já foi recusado antes.
    return TerminalUI(
        accent=Accent.de_texto(resolver_accent(accent_color), cor=cor),
        quiet=quiet,
        verbose=verbose,
        ui_mode=None if ui_density == "auto" else ui_density,
        layout_interativo=layout if layout in ("auto", "cartao", "compacto", "tabela") else "auto",
    )


def apresentacao(
    accent_color: str = "",
    *,
    largura: int | None = None,
    ui_density: str = "auto",
    layout: str = "auto",
) -> Apresentacao:
    # Densidade compacta encolhe o painel (celular/iPad); comfortable
    # privilegia detalhe no teto de 72. Largura explícita manda.
    if largura is None and ui_density == "compact":
        largura = 48
    elif largura is None and ui_density == "comfortable":
        largura = 72
    return Apresentacao(terminal(accent_color, ui_density=ui_density, layout=layout), largura=largura)


# Quiet da execução: só avisos/erros (stderr) e saída pedida
# (JSON/Atalho/completion/config get) falam; painel/resumo/linha
# informativa calam. Quem liga é a CLI, uma vez por comando.
_QUIET = False


def definir_quiet(quiet: bool) -> None:
    global _QUIET
    _QUIET = bool(quiet)


def quiet_ativo() -> bool:
    return _QUIET


def emitir(accent_color: str, *blocos: Any) -> None:
    if _QUIET:
        return
    texto = juntar_blocos(*blocos)
    if texto:
        print(texto)


# Accent da execução atual, para as linhas soltas (status/aviso/erro/
# prompt) saírem na mesma cor dos painéis sem cada comando repassar a
# configuração. ``terminal()``/``apresentacao()`` registram o accent
# resolvido; sem registro vale o padrão do núcleo.
_ACCENT_ATUAL = ""


def definir_accent_atual(accent_color: str) -> None:
    global _ACCENT_ATUAL
    if accent_color:
        _ACCENT_ATUAL = resolver_accent(accent_color)


def largura_terminal() -> int:
    """Colunas do terminal (``COLUMNS``/fd), teto da home dos irmãos."""
    try:
        cols = shutil.get_terminal_size().columns
    except OSError:
        cols = 72
    return max(24, min(cols, 110))


def _largura_linha(largura: int | None) -> int:
    # Linha solta segue o teto da home/doctor (100) e nunca estoura
    # a tela estreita: min(100, terminal - 1), piso legível de 24.
    # Painel/resumo continuam no teto de 72 do núcleo.
    if largura is not None:
        return max(24, min(100, int(largura)))
    return max(24, min(100, largura_terminal() - 1))


_RE_COMANDO = re.compile(r"(?<![\w/.-])((?:dzdl|deezer-dl)(?: [a-z][a-z0-9-]*)?)")


def _colorir_comandos(texto: str, term: TerminalUI) -> str:
    """Accent só no comando (``dzdl doctor``); flags/explicação padrão."""
    if not term.cor_ligada:
        return texto
    escape = term.accent.escape
    reset = term.c("\x1b[0m")
    return _RE_COMANDO.sub(lambda m: f"{escape}{m.group(1)}{reset}", texto)


def linha(
    texto: Any,
    accent_color: str | None = None,
    *,
    recuo: int = 0,
    largura: int | None = None,
) -> str:
    """Linha solta no desenho único: rótulo/comando em accent, resto padrão.

    Quebra na largura da tela (teto 100, estreita manda) com
    continuação alinhada depois do ``Rótulo:`` -- nada agarrado nem
    estourando no celular. Texto já com ANSI ou multilinha volta como
    está (quem montou já desenhou); URL longa quebra sem perder nada.
    """
    bruto = str(texto or "")
    if not bruto.strip() or "\n" in bruto or "\x1b[" in bruto:
        return bruto
    term = terminal(_ACCENT_ATUAL if accent_color is None else accent_color)
    limite = _largura_linha(largura)
    margem = " " * max(0, recuo)
    cabeca, sep, _cauda = bruto.partition(":")
    recuo_cont = recuo + 2
    if sep and parece_rotulo(cabeca.strip()):
        recuo_cont = recuo + len(cabeca.strip()) + 2
    quebradas = textwrap.wrap(
        bruto,
        width=max(10, limite - recuo),
        subsequent_indent=" " * max(0, recuo_cont - recuo),
        # URL/caminho longo fica inteiro (copiável), nunca partido.
        break_long_words=False,
        break_on_hyphens=False,
    ) or [bruto]
    # Marcador/emoji antes do rótulo ("📂 Pasta: ...") fica fora da cor.
    marcador = re.match(r"^(\S{1,2} )(.+)$", quebradas[0])
    if marcador and not marcador.group(1)[0].isalnum():
        primeira = marcador.group(1) + _colorir_comandos(colorir_rotulo(marcador.group(2), term), term)
    else:
        primeira = _colorir_comandos(colorir_rotulo(quebradas[0], term), term)
    resto = [_colorir_comandos(parte, term) for parte in quebradas[1:]]
    return "\n".join(margem + parte for parte in [primeira, *resto])


def aviso(
    texto: Any,
    accent_color: str | None = None,
    *,
    erro: bool = False,
    largura: int | None = None,
) -> str:
    """Aviso/erro conciso: marcador no tom, rótulo/comando em accent.

    Mesmo desenho dos irmãos: ``[!]`` amarelo (aviso) ou vermelho
    (erro), explicação na cor padrão e quebra alinhada na largura
    estreita. Sem cor, texto puro com o marcador.
    """
    bruto = str(texto or "").strip()
    if bruto.startswith("[!] "):
        bruto = bruto[4:].strip()
    term = terminal(_ACCENT_ATUAL if accent_color is None else accent_color)
    marcador = "[!]"
    if term.cor_ligada:
        tom = "\x1b[31m" if erro else "\x1b[33m"
        marcador = f"{tom}[!]{term.c(chr(27) + '[0m')}"
    corpo = linha(bruto, accent_color, recuo=4, largura=largura)
    linhas = corpo.splitlines() or [""]
    primeira = linhas[0][4:] if linhas[0].startswith("    ") else linhas[0].lstrip()
    return "\n".join([f"{marcador} {primeira}", *linhas[1:]])


def comando(texto: str, accent_color: str | None = None) -> str:
    """Nome de comando solto (sem ``:``) em accent; resto padrão."""
    term = terminal(_ACCENT_ATUAL if accent_color is None else accent_color)
    if not term.cor_ligada:
        return texto
    return f"{term.accent.escape}{texto}{term.c(chr(27) + '[0m')}"


def emitir_linha(
    texto: Any, accent_color: str | None = None, *, recuo: int = 0, funcional: bool = False
) -> None:
    # funcional = saída pedida p/ concluir a ação (ex.: URL do login
    # manual com --no-browser): quiet não pode escondê-la.
    if _QUIET and not funcional:
        return
    print(linha(texto, accent_color, recuo=recuo))


def emitir_aviso(texto: Any, accent_color: str | None = None, *, erro: bool = False) -> None:
    print(aviso(texto, accent_color, erro=erro), file=sys.stderr)


def prompt(rotulo: str, atual: str = "", accent_color: str | None = None) -> str:
    """Prompt no desenho dos irmãos: rótulo em accent, ``- `` em accent.

    O valor atual/explicação ficam na cor padrão; sem cor, texto puro
    idêntico ao de sempre (``Rótulo [atual]:\\n- ``).
    """
    sufixo = f" [{atual}]" if atual else ""
    term = terminal(_ACCENT_ATUAL if accent_color is None else accent_color)
    if not term.cor_ligada:
        return f"{rotulo}{sufixo}:\n- "
    escape = term.accent.escape
    reset = term.c("\x1b[0m")
    return f"{escape}{rotulo}:{reset}{sufixo}\n{escape}- {reset}"


def destino_curto(caminho: str) -> str:
    """Destino legível no painel: container iOS e home viram ``~/...``.

    O caminho expandido do a-Shell
    (``/var/mobile/Containers/Data/Application/<UUID>/Documents/...``)
    estourava o painel estreito quebrando no meio do UUID; o que
    importa mostrar é ``~/Documents/...``. Caminho fora da home e sem
    container fica como está (o painel quebra dentro da borda).
    Só exibição: o destino real de gravação não muda.
    """
    texto = str(caminho or "").replace("\\", "/")
    if not texto:
        return texto
    marcador = "/Containers/Data/Application/"
    if marcador in texto:
        resto = texto.split(marcador, 1)[1]
        partes = resto.split("/", 1)
        if len(partes) == 2 and partes[1].startswith("Documents"):
            return "~/" + partes[1]
    # Home no Windows é USERPROFILE (expanduser ignora HOME lá) e
    # shells tipo Git Bash definem HOME: aceitar os dois, o prefixo
    # mais longo primeiro. Comparação sem caixa só em caminho com
    # drive/UNC ou no próprio Windows (POSIX é sensível a caixa).
    candidatas = {
        valor.replace("\\", "/").rstrip("/")
        for valor in (os.path.expanduser("~"), os.environ.get("HOME", ""), os.environ.get("USERPROFILE", ""))
        if valor and valor != "~"
    }
    sem_caixa = os.name == "nt" or texto[1:3] == ":/" or texto.startswith("//")
    comparavel = texto.casefold() if sem_caixa else texto
    for casa in sorted(candidatas, key=len, reverse=True):
        prefixo = casa.casefold() if sem_caixa else casa
        if comparavel == prefixo or comparavel.startswith(prefixo + "/"):
            return "~" + texto[len(casa) :]
    return texto
