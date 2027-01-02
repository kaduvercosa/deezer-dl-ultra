"""Navegador de arquivos/pastas do ``inspect``, igual ao qobuz.

Tela prompt_toolkit em tela cheia: pastas primeiro, áudios depois,
só o nome de cada item (nunca o caminho absoluto gigante da lista)
e cabeçalho com caminho curto (``~/…/Pasta`` ou ``…/Pai/Pasta``).
Estado puro e testável; a TUI é fina sobre ele, como na busca.
Teclas iguais ao qobuz: ↑↓/jk move, PageUp/Down pula 10, g/G
extremos, 1-9 pula, Enter/→/l entra ou escolhe, ←/h/Backspace
volta, r redesenha, Esc/Ctrl+C cancela.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from prompt_toolkit.key_binding import KeyPressEvent

from deezer_dl.biblioteca.local import EXTENSOES
from deezer_dl.nucleo.orquestracao import em_fio
from deezer_dl.ui.apresentacao import comando as _comando_texto
from deezer_dl.ui.apresentacao import linha as _linha_pasta

EXTENSOES_NAVEGADOR = EXTENSOES + (".alac", ".wav", ".aiff", ".aif", ".ape", ".wv")


def caminho_curto(caminho: str, *, largura: int = 48) -> str:
    """Caminho legível e curto p/ cabeçalho/lista, sem absoluto gigante.

    Dentro da home vira ``~/...``; fora, mantém só os últimos
    componentes com ``…/``. Se ainda passar da largura, corta o
    meio preservando começo e fim (nome final nunca some).
    """
    absoluto = os.path.abspath(os.path.expanduser(caminho or "."))
    casa = os.path.abspath(os.path.expanduser("~"))
    if absoluto == casa:
        curto = "~"
    elif absoluto.startswith(casa + os.sep):
        curto = "~" + absoluto[len(casa) :]
    else:
        partes = [p for p in absoluto.split(os.sep) if p]
        curto = absoluto if len(partes) <= 3 else "…/" + "/".join(partes[-3:])
    curto = curto.replace(os.sep, "/")
    if len(curto) > largura and largura >= 12:
        resto = largura - 1
        inicio = resto // 3
        curto = curto[:inicio] + "…" + curto[-(resto - inicio) :]
    return curto


@dataclass
class Entrada:
    nome: str
    caminho: str
    is_dir: bool

    @property
    def rotulo(self) -> str:
        return f"📁 {self.nome}/" if self.is_dir else f"🎵 {self.nome}"


def listar_entradas(diretorio: str) -> list[Entrada]:
    """Pastas (sem ocultas) e depois áudios, só nomes curtos."""
    try:
        with os.scandir(diretorio) as it:
            brutos = list(it)
    except OSError:
        return []
    pastas = sorted(
        (e for e in brutos if e.is_dir(follow_symlinks=True) and not e.name.startswith(".")),
        key=lambda e: e.name.lower(),
    )
    arquivos = sorted(
        (
            e
            for e in brutos
            if e.is_file(follow_symlinks=True)
            and not e.name.startswith(".")
            and e.name.lower().endswith(EXTENSOES_NAVEGADOR)
        ),
        key=lambda e: e.name.lower(),
    )
    return [Entrada(e.name, e.path, True) for e in pastas] + [
        Entrada(e.name, e.path, False) for e in arquivos
    ]


@dataclass
class EstadoNavegador:
    diretorio: str
    entradas: list[Entrada] = field(default_factory=list)
    cursor: int = 0

    def __post_init__(self) -> None:
        self.diretorio = os.path.abspath(os.path.expanduser(self.diretorio or "."))
        if os.path.isfile(self.diretorio):
            self.diretorio = os.path.dirname(self.diretorio)
        self.recarregar()

    def recarregar(self) -> None:
        self.entradas = listar_entradas(self.diretorio)
        self.cursor = min(self.cursor, max(0, len(self.entradas) - 1))

    def mover(self, delta: int) -> None:
        if self.entradas:
            self.cursor = max(0, min(len(self.entradas) - 1, self.cursor + delta))

    def entrar_ou_escolher(self) -> str | None:
        """Pasta entra; arquivo devolve o caminho escolhido."""
        if not self.entradas:
            return None
        item = self.entradas[self.cursor]
        if item.is_dir:
            self.diretorio = item.caminho
            self.cursor = 0
            self.recarregar()
            return None
        return item.caminho

    def voltar(self) -> None:
        pai = os.path.dirname(self.diretorio)  # raiz é pai de si mesma (C:\\)
        if pai and pai != self.diretorio:
            self.diretorio = pai
            self.cursor = 0
            self.recarregar()

    def tecla(self, nome: str) -> str | None:
        """Aplica a tecla; devolve caminho, ``cancelar`` ou None."""
        if nome in ("up", "k"):
            self.mover(-1)
        elif nome in ("down", "j"):
            self.mover(1)
        elif nome == "pageup":
            self.mover(-10)
        elif nome == "pagedown":
            self.mover(10)
        elif nome == "g":
            self.cursor = 0
        elif nome == "G":
            self.cursor = max(0, len(self.entradas) - 1)
        elif nome.isdecimal() and nome != "0":
            indice = int(nome) - 1
            if indice < len(self.entradas):
                self.cursor = indice
        elif nome in ("enter", "right", "l"):
            return self.entrar_ou_escolher()
        elif nome in ("left", "h", "backspace"):
            self.voltar()
        elif nome == "r":
            self.recarregar()
        elif nome in ("escape", "c-c"):
            return "cancelar"
        return None


def renderizar(estado: EstadoNavegador, *, largura: int = 80) -> list[str]:
    """Texto da tela (fallback/teste): caminho curto + nomes só."""
    linhas = [
        _comando_texto("Escolha um arquivo de áudio"),
        f"📂 Pasta: {caminho_curto(estado.diretorio, largura=max(24, largura - 10))}",
        "",
    ]
    linhas[1] = _linha_pasta(linhas[1], largura=largura)
    if not estado.entradas:
        linhas.append("   (pasta vazia ou sem arquivos de áudio)")
    for i, item in enumerate(estado.entradas):
        prefixo = "▶ " if i == estado.cursor else "  "
        linhas.append(f" {prefixo}{item.rotulo}"[:largura])
    import textwrap

    legenda = "[↑↓/jk] Mover · [→/l/Enter] Entrar/Escolher · [←/h] Voltar · [1-9] Ir para · [Esc] Cancelar"
    linhas.append("")
    for parte in textwrap.wrap(legenda, width=max(20, largura), break_on_hyphens=False):
        for tecla in ("[↑↓/jk]", "[→/l/Enter]", "[←/h]", "[1-9]", "[Esc]"):
            parte = parte.replace(tecla, _comando_texto(tecla), 1)
        linhas.append(parte)
    return linhas


def navegar(diretorio_inicial: str, *, accent: str = "") -> str | None:
    """TUI prompt_toolkit; None se cancelar ou sem prompt_toolkit."""
    try:
        from prompt_toolkit import Application
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import HSplit, Layout, ScrollOffsets, Window
        from prompt_toolkit.layout.controls import FormattedTextControl
        from prompt_toolkit.styles import Style
        from ultra_core.ui.seletor import tema_seletor
    except Exception:
        return None
    estado = EstadoNavegador(diretorio_inicial)
    resultado: dict[str, str | None] = {"caminho": None}
    ligacoes = KeyBindings()

    def _registrar(nome: str) -> Callable[[KeyPressEvent], None]:
        def manipulador(evento: KeyPressEvent) -> None:
            acao = estado.tecla(nome)
            if acao == "cancelar":
                evento.app.exit()
            elif acao:
                resultado["caminho"] = acao
                evento.app.exit()
            else:
                evento.app.invalidate()

        return manipulador

    for tecla in (
        "up",
        "down",
        "pageup",
        "pagedown",
        "enter",
        "right",
        "left",
        "backspace",
        "escape",
        "c-c",
    ):
        ligacoes.add(tecla)(_registrar(tecla))
    for tecla in "jklhgrG123456789":
        ligacoes.add(tecla)(_registrar(tecla))

    def _cabecalho() -> list[tuple[str, str]]:
        return [
            ("class:title", "\n === Escolha um arquivo de áudio ===\n\n"),
            ("class:footer", f" 📂 {caminho_curto(estado.diretorio)}\n"),
        ]

    def _lista() -> list[tuple[str, str]]:
        if not estado.entradas:
            return [("class:footer", "\n   (pasta vazia ou sem arquivos de áudio)\n")]
        linhas: list[tuple[str, str]] = []
        for i, item in enumerate(estado.entradas):
            estilo = "class:hovered" if i == estado.cursor else ("class:item_title" if item.is_dir else "")
            prefixo = "▶ " if i == estado.cursor else "  "
            if i == estado.cursor:
                # Rolagem segue a seleção em pastas longas.
                linhas.append(("[SetCursorPosition]", ""))
            linhas.append((estilo, f" {prefixo}{item.rotulo}\n"))
        return linhas

    def _rodape() -> list[tuple[str, str]]:
        return [
            (
                "class:footer",
                " [↑↓/jk] Mover   [→/l/Enter] Entrar/Escolher   [←/h] Voltar   "
                "[1-9] Ir para   [Esc] Cancelar\n",
            )
        ]

    layout = Layout(
        HSplit(
            [
                Window(content=FormattedTextControl(text=cast(Any, _cabecalho)), dont_extend_height=True),
                Window(
                    content=FormattedTextControl(text=cast(Any, _lista), focusable=True),
                    scroll_offsets=ScrollOffsets(top=2, bottom=2),
                    wrap_lines=False,
                ),
                Window(content=FormattedTextControl(text=cast(Any, _rodape)), dont_extend_height=True),
            ]
        )
    )
    aplicacao: Application[None] = Application(
        layout=layout,
        key_bindings=ligacoes,
        full_screen=True,
        style=Style.from_dict(tema_seletor(accent)),
        mouse_support=True,
    )
    aplicacao.run()
    return resultado["caminho"]


def pasta_inicial_inspect(configurada: str = "") -> str:
    """Pasta inicial do navegador, por dispositivo (igual qobuz).

    Configurada existente vence; iOS/a-Shell abre em Documents,
    Termux na Music compartilhada, desktop em ~/Music ou ~/Música;
    fallback cwd/home. Nunca devolve pasta inexistente se houver
    alternativa.
    """
    from deezer_dl.configuracao import paths as paths_mod

    candidatas: list[str] = []
    if configurada:
        candidatas.append(os.path.expanduser(configurada))
    casa = os.path.expanduser("~")
    if paths_mod.eh_ios():
        candidatas.extend([os.path.join(casa, "Documents"), casa])
    candidatas.extend(
        [
            os.path.join(casa, "storage", "music"),
            "/sdcard/Music",
            os.path.join(casa, "Music"),
            os.path.join(casa, "Música"),
            os.getcwd(),
            casa,
        ]
    )
    for candidata in candidatas:
        if candidata and os.path.isdir(candidata):
            return candidata
    return casa


# --- fronteira async: TUI prompt_toolkit fora do laço -------------


async def navegar_async(diretorio_inicial: str, *, accent: str = "") -> str | None:
    """``navegar`` fora do laço (Application tem laço próprio)."""
    return await em_fio(navegar, diretorio_inicial, accent=accent, categoria="isolado")


async def listar_entradas_async(diretorio: str) -> list[Entrada]:
    """Varredura da pasta fora do laço, mesma ordem da tela."""
    return await em_fio(listar_entradas, diretorio)
