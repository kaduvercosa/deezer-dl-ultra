"""Desenho único da família ultra, ligado ao accent do config.

Mesma regra dos irmãos: painel de até 72 colunas com conteúdo dentro,
pares ``Rótulo: valor`` com rótulo em accent e valor/explicação na cor
padrão, um respiro entre blocos, ``NO_COLOR`` sem ANSI. A implementação
mora no ultra-core; aqui só ligamos terminal/accent do programa.

Terminal/vista únicos, igual ao ``ui.padrao`` do qobuz: ``padrao`` é a
única instância de :class:`TerminalUI` e ``_VISTA`` a única
:class:`Apresentacao` dela. ``configure`` ajusta uma vez por comando
(accent/densidade/layout/quiet/verbose/largura) e
``terminal()``/``apresentacao()`` devolvem sempre a mesma instância,
configurando só o que foi passado explicitamente -- accent, densidade,
layout e quiet persistem do painel à árvore e ao resumo, sem cada
chamada remontar um terminal novo e perder o ajuste. Linha solta,
aviso, prompt e comando usam a mesma vista. ``reset_terminal`` volta
ao padrão na mesma instância (início de comando e testes: accent de
um teste/comando nunca vaza para o próximo).
"""

from __future__ import annotations

import importlib
import os
import re
import shutil
import stat
import sys
import textwrap
from typing import Any

from ultra_core.ui import TerminalUI
from ultra_core.ui.apresentacao import Apresentacao, colorir_rotulo, parece_rotulo
from ultra_core.ui.apresentacao import juntar_blocos as _juntar_blocos_legado
from ultra_core.ui.cor import Accent, detectar_cor

from deezer_dl.configuracao import paths as paths_mod
from deezer_dl.configuracao.accent import resolver_accent

# Renderer único do núcleo novo: espaçamento igual nos três.
# Núcleo publicado antigo sem o módulo: mesmo contrato pela
# Apresentação, sem quebrar clone desencontrado.
try:
    _renderer_nucleo: Any = importlib.import_module("ultra_core.ui.renderer")
except ImportError:
    _renderer_nucleo = None

Bloco: Any = getattr(_renderer_nucleo, "Bloco", None)
Renderer: Any = getattr(_renderer_nucleo, "Renderer", None)
TipoBloco: Any = getattr(_renderer_nucleo, "TipoBloco", None)
if _renderer_nucleo is not None:
    juntar_blocos = _renderer_nucleo.juntar_blocos
    respiro_entre = _renderer_nucleo.respiro_entre
else:
    juntar_blocos = _juntar_blocos_legado

    def respiro_entre(anterior: Any, seguinte: Any) -> bool:
        return str(getattr(anterior, "value", anterior)) == "painel" or str(
            getattr(seguinte, "value", seguinte)
        ) in ("painel", "secao")


def _detectar_cor_execucao() -> bool:
    """a-Shell pode não marcar stdout como TTY, embora seja terminal.

    Usa o mesmo reconhecimento iOS da linha viva, sem sobrepor
    ``NO_COLOR``, ``--no-color`` ou ``TERM=dumb`` (tratados antes
    pelo detector do ultra-core). Saídas do Atalho continuam em texto
    puro; arquivos redirecionados também não herdam a exceção do iOS.
    """
    if os.environ.get("DEEZER_DL_ATALHO") == "1" or "--atalho" in sys.argv or "--atalho-json" in sys.argv:
        return False
    try:
        saida_regular = stat.S_ISREG(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        saida_regular = False
    return detectar_cor(
        os.environ,
        sys.argv,
        isatty=True if paths_mod.eh_ios() and not saida_regular else None,
    )


# Instância padrão única (mesmo nome do qobuz/tidal: ``ui.padrao``).
padrao = TerminalUI(accent=Accent.de_texto("", cor=_detectar_cor_execucao()))
_VISTA = Apresentacao(padrao)

# Sentinela de "não passado": ``None`` explícito em ``largura`` volta
# ao teto do terminal, enquanto omitir preserva o ajuste atual.
_SEM_VALOR = object()

# Quiet da execução: só avisos/erros (stderr) e saída pedida
# (JSON/Atalho/completion/config get) falam; painel/resumo/linha
# informativa calam. Quem liga é a CLI, uma vez por comando; o mesmo
# valor mora no ``padrao`` (árvore/resumo do núcleo respeitam).
_QUIET = False

# Accent da execução atual, para as linhas soltas (status/aviso/erro/
# prompt) saírem na mesma cor dos painéis sem cada comando repassar a
# configuração. ``configure``/``terminal()``/``apresentacao()``
# registram o accent resolvido; sem registro vale o padrão do núcleo.
_ACCENT_ATUAL = ""


def _atualizar_cor() -> None:
    """Cor segue o ambiente/argv da execução (``NO_COLOR``/``FORCE_COLOR``).

    Era o comportamento da fábrica antiga (detectar a cada chamada):
    ``--no-color``/ajuda ligam ``NO_COLOR`` no meio do processo e a
    próxima linha já sai sem ANSI. Accent/densidade/layout/quiet não
    são tocados aqui -- esses persistem até o próximo ``configure``.
    """
    padrao.configure(cor=_detectar_cor_execucao())


def configure(
    accent_color: str | None = None,
    *,
    ui_density: str | None = None,
    layout: str | None = None,
    quiet: bool | None = None,
    verbose: bool | None = None,
    largura: Any = _SEM_VALOR,
    cor: bool | None = None,
) -> TerminalUI:
    """Configura a vista única; só o passado explicitamente muda.

    Nome de cor básico ("red"/"vermelho") é resolvido para o RGB da
    cor e inválido cai na cor padrão com aviso -- nunca degrada em
    silêncio nem bloqueia a abertura (configuracao/accent.py).
    ``--ui`` (densidade) e ``--layout`` (seletor) vão ao TerminalUI do
    núcleo, igual aos irmãos; valor inválido já foi recusado antes.
    ``largura`` explícita manda no painel; densidade compacta encolhe
    (48, celular/iPad), comfortable privilegia detalhe (72) e ``auto``
    volta ao teto do terminal.
    """
    global _ACCENT_ATUAL, _QUIET
    if accent_color is not None:
        resolvido = resolver_accent(accent_color)
        _ACCENT_ATUAL = resolvido
        padrao.configure(accent=Accent.de_texto(resolvido, cor=_detectar_cor_execucao()))
    if cor is not None:
        padrao.configure(cor=cor)
    else:
        _atualizar_cor()
    if ui_density is not None or layout is not None:
        padrao.configure(
            ui_mode=None if ui_density is None else (None if ui_density == "auto" else ui_density),
            layout_interativo=(
                None
                if layout is None
                else (layout if layout in ("auto", "cartao", "compacto", "tabela") else "auto")
            ),
        )
        # configure(ui_mode=None) do núcleo mantém o atual: densidade
        # ``auto`` explícita precisa voltar ao automático de verdade.
        if ui_density == "auto":
            padrao.ui_mode = None
    if quiet is not None:
        _QUIET = bool(quiet)
        padrao.configure(quiet=_QUIET)
    if verbose is not None:
        padrao.configure(verbose=verbose)
    if largura is not _SEM_VALOR:
        _VISTA._largura = largura
    elif ui_density is not None:
        _VISTA._largura = {"compact": 48, "comfortable": 72}.get(ui_density)
    return padrao


def reset_terminal() -> TerminalUI:
    """Volta a vista única ao padrão, na mesma instância.

    Início de comando (``main``) e testes: accent/densidade/layout/
    quiet/largura de um comando ou teste nunca vazam para o próximo,
    sem trocar a identidade que painel/árvore/resumo já seguram.
    """
    global _ACCENT_ATUAL, _QUIET
    _ACCENT_ATUAL = ""
    _QUIET = False
    padrao.configure(
        accent=Accent.de_texto("", cor=_detectar_cor_execucao()),
        quiet=False,
        verbose=False,
        layout_interativo="auto",
    )
    padrao.ui_mode = None
    padrao._pending_status = False
    padrao._ultima_linha_vazia = False
    padrao._indice.set("")
    padrao._vista.set(None)
    _VISTA._largura = None
    _atualizar_cor()
    return padrao


def terminal(
    accent_color: str | None = None,
    *,
    ui_density: str | None = None,
    layout: str | None = None,
    quiet: bool | None = None,
    verbose: bool | None = None,
) -> TerminalUI:
    """O terminal único (``padrao``), configurando só o explícito."""
    return configure(accent_color, ui_density=ui_density, layout=layout, quiet=quiet, verbose=verbose)


def apresentacao(
    accent_color: str | None = None,
    *,
    largura: Any = _SEM_VALOR,
    ui_density: str | None = None,
    layout: str | None = None,
) -> Apresentacao:
    """A vista única ligada ao terminal único (mesma instância)."""
    configure(accent_color, ui_density=ui_density, layout=layout, largura=largura)
    return _VISTA


def renderer() -> Any:
    """Renderer único do núcleo ligado ao terminal único, ou None.

    Núcleo antigo sem ``ultra_core.ui.renderer``: quem chama usa a
    porta antiga do terminal (mesmo respiro, sem quebrar clone
    desencontrado).
    """
    fabrica = getattr(padrao, "renderer", None)
    if callable(fabrica):
        try:
            return fabrica()
        except Exception:
            return None
    return None


def definir_quiet(quiet: bool) -> None:
    configure(quiet=quiet)


def quiet_ativo() -> bool:
    return _QUIET


# Hook da CLI p/ a viva transitória (etapa/demora) virar a
# permanente na mesma linha, sem deixá-la órfã virando linha
# repetida: quem imprime chama antes (``com_respiro`` = bloco
# com um branco antes; ``bloco`` = fecha bloco e separa o
# próximo) e repõe a viva depois, se ela continua. O hook diz
# se o respiro ainda precisa sair -- com viva na tela, não.
# Sem CLI carregada (testes da UI sozinha), nada acontece.
_ANTES_PERMANENTE: Any = None


def definir_antes_permanente(hook: Any) -> None:
    global _ANTES_PERMANENTE
    _ANTES_PERMANENTE = hook


def antes_permanente(com_respiro: bool, *, bloco: bool = False) -> Any:
    """Prepara a tela p/ permanente: ``(repor, respiro)`` ou None."""
    if _ANTES_PERMANENTE is None:
        return None
    try:
        return _ANTES_PERMANENTE(com_respiro, bloco=bloco)
    except Exception:
        return None  # tela nunca derruba o comando


def emitir(accent_color: str, *blocos: Any) -> None:
    if _QUIET:
        return
    if accent_color:
        configure(accent_color)
    texto = juntar_blocos(*blocos)
    if texto:
        preparo = antes_permanente(True, bloco=True)
        repor, respiro = preparo if preparo is not None else (None, True)
        try:
            print(("\n" if respiro else "") + texto, flush=True)
        finally:
            if repor is not None:
                repor()


def definir_accent_atual(accent_color: str) -> None:
    if accent_color:
        configure(accent_color)


def _term(accent_color: str | None = None) -> TerminalUI:
    """Vista única p/ linha/aviso/prompt/comando (accent explícito configura)."""
    if accent_color is not None:
        return configure(accent_color)
    _atualizar_cor()
    return padrao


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
    term = _term(accent_color)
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
    term = _term(accent_color)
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
    term = _term(accent_color)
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
    preparo = antes_permanente(False)
    repor = preparo[0] if preparo is not None else None
    try:
        print(linha(texto, accent_color, recuo=recuo), flush=True)
    finally:
        if repor is not None:
            repor()


def emitir_aviso(texto: Any, accent_color: str | None = None, *, erro: bool = False) -> None:
    preparo = antes_permanente(False)
    repor = preparo[0] if preparo is not None else None
    try:
        print(aviso(texto, accent_color, erro=erro), file=sys.stderr, flush=True)
    finally:
        if repor is not None:
            repor()


def prompt(rotulo: str, atual: str = "", accent_color: str | None = None) -> str:
    """Prompt no desenho dos irmãos: rótulo em accent, ``- `` em accent.

    O valor atual/explicação ficam na cor padrão; sem cor, texto puro
    idêntico ao de sempre (``Rótulo [atual]:\\n- ``).
    """
    sufixo = f" [{atual}]" if atual else ""
    term = _term(accent_color)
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


def destino_relativo(caminho: str, base: str = "") -> str:
    """Destino do painel igual ao ``destination_label`` do qobuz.

    Pasta do plano relativa à base de download (``Album/Artista -
    Álbum (2026) [FLAC]``), nunca a raiz sozinha; fora da base (outro
    drive, pasta legada adotada fora, retry em outra árvore) vale o
    ``destino_curto`` (container iOS/home viram ``~/...``). Só
    exibição: o destino real de gravação não muda.
    """
    texto = str(caminho or "")
    if not texto:
        return texto
    if base:
        try:
            relativo = os.path.relpath(texto, str(base))
        except ValueError:  # outro drive no Windows
            relativo = ""
        if relativo and relativo != "." and not relativo.startswith(".."):
            return relativo.replace(os.sep, "/")
    return destino_curto(texto)
