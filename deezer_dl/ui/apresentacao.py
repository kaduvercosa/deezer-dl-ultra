"""Desenho único da família ultra, ligado ao accent do config.

Mesma regra dos irmãos: painel de até 72 colunas com conteúdo dentro,
pares ``Rótulo: valor`` com rótulo em accent e valor/explicação na cor
padrão, um respiro entre blocos, ``NO_COLOR`` sem ANSI. A implementação
mora no ultra-core; aqui só ligamos terminal/accent do programa.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from ultra_core.ui import TerminalUI
from ultra_core.ui.apresentacao import Apresentacao, juntar_blocos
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


def emitir(accent_color: str, *blocos: Any) -> None:
    texto = juntar_blocos(*blocos)
    if texto:
        print(texto)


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
    casa = os.path.expanduser("~").replace("\\", "/").rstrip("/")
    if casa and (texto == casa or texto.startswith(casa + "/")):
        return "~" + texto[len(casa) :]
    return texto
