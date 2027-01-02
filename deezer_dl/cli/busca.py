"""Busca interativa do deezer-dl-ultra sobre ``ultra_core.ui.seletor``.

Mesmo desenho dos irmãos: layout tabela/cartão/compacto resolvido
pelo núcleo, tema do accent, histórico ↑↓ e detalhe do item focado.
A tela em si (prompt_toolkit) é fina; o estado/teclas/renderização
são puros e testáveis. Sem TTY, tela estreita (a-Shell) ou sem
prompt_toolkit, cai no fallback textual numerado, que também aceita
seleção múltipla (``1,3-5``), drill-down e paginação por comandos.

Teclas (TUI) / comandos (texto):
  ↑↓/j k mover · espaço marcar (múltipla) · a todos · n nenhum
  Enter baixar · f enfileirar · →/l abrir (artista→álbuns→faixas)
  ←/b voltar · m mais resultados (paginação) · s ordenar por data
  q/Esc sair
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from prompt_toolkit.key_binding import KeyPressEvent

from ultra_core.ui.seletor import (
    HistoricoBusca,
    fragmentos_compactos,
    layout_tabela,
    linhas_detalhe_compacto,
    ordenar_itens,
    render_caixa_busca,
    resolver_layout,
    tema_prompt,
    tema_seletor,
    textos_linha_compacta,
)
from ultra_core.ui.texto import alinhar, truncar

from deezer_dl.api.models import ResultadoBusca
from deezer_dl.nucleo.explicito import limpar_marcador, titulo_com_marcador
from deezer_dl.nucleo.orquestracao import em_fio, ler_terminal
from deezer_dl.ui.apresentacao import aviso as _aviso_texto
from deezer_dl.ui.apresentacao import comando as _comando_texto
from deezer_dl.ui.apresentacao import linha as _linha_texto

# Abaixo disto (a-Shell no iPhone) o auto vira compacto.
LARGURA_COMPACTO_AUTO = 60
_TIPOS_ROTULO = {"track": "faixas", "album": "álbuns", "artist": "artistas", "playlist": "playlists"}


@dataclass
class EstadoBusca:
    """Estado puro do seletor: itens, foco, marcados e pilha."""

    itens: list[ResultadoBusca]
    titulo: str = ""
    tipo: str = "track"
    multiplo: bool = False
    foco: int = 0
    marcados: set[int] = field(default_factory=set)
    ordenado_data: bool = False

    def mover(self, delta: int) -> None:
        if self.itens:
            self.foco = max(0, min(len(self.itens) - 1, self.foco + delta))

    def alternar(self) -> None:
        if not self.itens:
            return
        if self.foco in self.marcados:
            self.marcados.discard(self.foco)
        else:
            if not self.multiplo:
                self.marcados.clear()
            self.marcados.add(self.foco)

    def marcar_todos(self) -> None:
        self.marcados = set(range(len(self.itens)))

    def marcar_nenhum(self) -> None:
        self.marcados.clear()

    def selecionados(self) -> list[ResultadoBusca]:
        if self.marcados:
            return [self.itens[i] for i in sorted(self.marcados) if i < len(self.itens)]
        return [self.itens[self.foco]] if self.itens else []

    def focado(self) -> ResultadoBusca | None:
        return self.itens[self.foco] if self.itens else None

    def acrescentar(self, novos: list[ResultadoBusca]) -> int:
        """Paginação: junta sem duplicar ID; devolve quantos entraram."""
        vistos = {item.id for item in self.itens}
        entrou = 0
        for item in novos:
            if item.id and item.id in vistos:
                continue
            vistos.add(item.id)
            self.itens.append(item)
            entrou += 1
        return entrou

    def ordenar_data(self) -> None:
        """Alterna relevância <-> data (mais novo primeiro)."""
        self.ordenado_data = not self.ordenado_data
        if not self.ordenado_data:
            return
        metas = [{**item.meta(), "_indice": i} for i, item in enumerate(self.itens)]
        ordem = [int(m["_indice"]) for m in ordenar_itens(metas, "data_desc")]
        marcados_ids = {self.itens[i].id for i in self.marcados}
        focado = self.focado()
        focado_id = focado.id if focado else ""
        self.itens = [self.itens[i] for i in ordem]
        self.marcados = {i for i, item in enumerate(self.itens) if item.id in marcados_ids}
        self.foco = next((i for i, item in enumerate(self.itens) if item.id == focado_id), 0)

    def tecla(self, nome: str) -> str | None:
        """Tecla -> ação (``baixar``/``enfileirar``/``abrir``/``voltar``/
        ``mais``/``sair``) ou None se só mexeu no estado."""
        tecla = (nome or "").strip().lower()
        if tecla in ("up", "k"):
            self.mover(-1)
        elif tecla in ("down", "j"):
            self.mover(1)
        elif tecla in ("pageup",):
            self.mover(-10)
        elif tecla in ("pagedown",):
            self.mover(10)
        elif tecla in ("home", "g"):
            self.foco = 0
        elif tecla in ("end",):
            self.foco = max(0, len(self.itens) - 1)
        elif tecla in ("space", " "):
            self.alternar()
            if self.multiplo:
                self.mover(1)
        elif tecla == "a":
            self.marcar_todos()
        elif tecla == "n":
            self.marcar_nenhum()
        elif tecla == "s":
            self.ordenar_data()
        elif tecla in ("enter", "c-m", "c-j"):
            return "baixar"
        elif tecla == "f":
            return "enfileirar"
        elif tecla in ("right", "l", "tab"):
            return "abrir"
        elif tecla in ("left", "b", "backspace"):
            return "voltar"
        elif tecla in ("m", "+"):
            return "mais"
        elif tecla in ("q", "escape", "c-c"):
            return "sair"
        return None


def layout_efetivo(preferencia: str, tipo: str, largura: int, multiplo: bool) -> str:
    """Layout final pelo núcleo; tela estreita força compacto no auto."""
    cabe, _larguras, _cabecalhos, _bordas = layout_tabela(largura, multiplo, tipo)
    return resolver_layout(
        preferencia or "auto",
        cabe,
        tipo,
        largura,
        largura_max_compacto=LARGURA_COMPACTO_AUTO,
    )


def _prefixo(estado: EstadoBusca, indice: int) -> str:
    ponteiro = "❯" if indice == estado.foco else " "
    if estado.multiplo:
        marca = "☑" if indice in estado.marcados else "☐"
        return f"{ponteiro}{marca} "
    return f"{ponteiro} "


def _celulas_tabela(item: ResultadoBusca, tipo: str) -> list[str]:
    meta = item.meta()
    if tipo == "album":
        return [
            titulo_com_marcador(item.titulo, item.explicita),
            item.artista,
            "álbum",
            str(item.ano or ""),
            str(item.total_faixas or ""),
            item.duracao_texto,
        ]
    if tipo == "playlist":
        return [limpar_marcador(item.titulo), item.artista, str(item.total_faixas or ""), item.duracao_texto]
    if tipo == "artist":
        return [limpar_marcador(item.titulo), f"{item.total_faixas} lanç." if item.total_faixas else ""]
    return [
        titulo_com_marcador(item.titulo, item.explicita),
        item.artista,
        limpar_marcador(item.album),
        str(meta["type"]),
        str(item.ano or ""),
        item.duracao_texto,
    ]


def renderizar(
    estado: EstadoBusca,
    *,
    largura: int = 80,
    preferencia: str = "auto",
    janela: int = 15,
    accent: str = "",
) -> list[str]:
    """Linhas do seletor (tabela/cartão/compacto); rótulo/legenda accent."""
    largura = max(24, int(largura))
    layout = layout_efetivo(preferencia, estado.tipo, largura, estado.multiplo)
    titulo = estado.titulo or f"Busca ({_TIPOS_ROTULO.get(estado.tipo, estado.tipo)})"
    cabeca = truncar(f"{titulo} — {len(estado.itens)} resultado(s) [{layout}]", largura)
    linhas = [_linha_texto(cabeca, accent, largura=largura), ""]
    if not estado.itens:
        linhas.append("  nada encontrado")
        return linhas
    inicio = max(0, min(estado.foco - janela // 2, max(0, len(estado.itens) - janela)))
    visiveis = list(range(inicio, min(len(estado.itens), inicio + janela)))
    if layout == "tabela":
        cabe, larguras, cabecalhos, bordas = layout_tabela(largura, estado.multiplo, estado.tipo)
        if cabe:
            # Deezer não promete qualidade na busca: a última coluna
            # do desenho do núcleo vira DURAÇÃO (valor real da API).
            if cabecalhos and cabecalhos[-1] == "QUALIDADE":
                cabecalhos[-1] = "DURAÇÃO"
            prefixo_vazio = " " * (3 if estado.multiplo else 2)
            linhas.append(prefixo_vazio + bordas["top"])
            linhas.append(
                prefixo_vazio
                + "│ "
                + " │ ".join(alinhar(c, w) for c, w in zip(cabecalhos, larguras, strict=True))
                + " │"
            )
            linhas.append(prefixo_vazio + bordas["mid"])
            for indice in visiveis:
                celulas = _celulas_tabela(estado.itens[indice], estado.tipo)
                linhas.append(
                    _prefixo(estado, indice)
                    + "│ "
                    + " │ ".join(alinhar(c, w) for c, w in zip(celulas, larguras, strict=True))
                    + " │"
                )
            linhas.append(prefixo_vazio + bordas["bot"])
        else:
            layout = "cartao"
    if layout == "compacto":
        for indice in visiveis:
            item = estado.itens[indice]
            principal, secundario, ano, qualidade = textos_linha_compacta(item.meta(), estado.tipo, largura)
            if item.tipo in ("track", "album"):
                principal = titulo_com_marcador(principal, item.explicita)
            else:
                principal = limpar_marcador(principal)
            fragmentos = fragmentos_compactos(
                _prefixo(estado, indice), principal, secundario, ano, qualidade or item.duracao_texto, largura
            )
            linhas.append("".join(texto for _tipo, texto in fragmentos))
        focado = estado.focado()
        if focado is not None:
            for _classe, texto in linhas_detalhe_compacto(focado.meta(), estado.tipo, largura):
                if texto.strip():
                    linhas.append(truncar(texto, largura))
    elif layout == "cartao":
        for indice in visiveis:
            item = estado.itens[indice]
            # [03/16] posição real, zero à esquerda; nome
            # música-artista e explícita 🅴 no fim, sem caminho/[+].
            largura_indice = max(2, len(str(len(estado.itens))))
            rotulo_base = (
                f"{limpar_marcador(item.titulo)} - {item.artista}"
                if item.artista and item.tipo in ("track", "album")
                else limpar_marcador(item.titulo)
            )
            rotulo = (
                titulo_com_marcador(rotulo_base, item.explicita)
                if item.tipo in ("track", "album")
                else rotulo_base
            )
            linhas.append(
                truncar(
                    f"{_prefixo(estado, indice)}"
                    f"[{indice + 1:0{largura_indice}d}/{len(estado.itens):0{largura_indice}d}] {rotulo}",
                    largura,
                )
            )
            detalhe = item.detalhe()
            if detalhe:
                linhas.append(truncar(f"     {detalhe} · id {item.id}", largura))
    if inicio > 0 or inicio + janela < len(estado.itens):
        linhas.append(f"  … mostrando {inicio + 1}-{inicio + len(visiveis)} de {len(estado.itens)}")
    legenda = truncar(
        "↑↓ mover · espaço marcar · Enter baixar · f enfileirar · → abrir · "
        "← voltar · m mais · s data · q sair",
        largura,
    )
    for tecla in ("↑↓", "espaço", "Enter", "f", "→", "←", "m", "s", "q"):
        legenda = legenda.replace(f"{tecla} ", f"{_comando_texto(tecla, accent)} ", 1)
    linhas += ["", legenda]
    return linhas


def interpretar_selecao(texto: str, total: int) -> list[int]:
    """``1,3-5`` -> índices 0-based válidos, sem repetir, na ordem."""
    saida: list[int] = []
    for parte in (texto or "").replace(";", ",").split(","):
        parte = parte.strip()
        if not parte:
            continue
        if "-" in parte:
            inicio_txt, fim_txt = parte.split("-", 1)
            if inicio_txt.strip().isdecimal() and fim_txt.strip().isdecimal():
                inicio, fim = int(inicio_txt), int(fim_txt)
                passo = 1 if fim >= inicio else -1
                for numero in range(inicio, fim + passo, passo):
                    if 1 <= numero <= total and numero - 1 not in saida:
                        saida.append(numero - 1)
            continue
        if parte.isdecimal():
            numero = int(parte)
            if 1 <= numero <= total and numero - 1 not in saida:
                saida.append(numero - 1)
    return saida


def _selecao_exata(texto: str, total: int) -> bool:
    """Todo número citado existe na lista? (``1,99`` com 5 itens: não)

    ``interpretar_selecao`` filtra os válidos; para agir, a seleção
    digitada precisa ser exata, senão parte do pedido some em
    silêncio ou outro item entra no lugar.
    """
    partes = [p.strip() for p in (texto or "").replace(";", ",").split(",") if p.strip()]
    if not partes or total <= 0:
        return False
    for parte in partes:
        if "-" in parte:
            inicio_txt, _, fim_txt = parte.partition("-")
            if not (inicio_txt.strip().isdecimal() and fim_txt.strip().isdecimal()):
                return False
            inicio, fim = int(inicio_txt), int(fim_txt)
            if not (1 <= inicio <= total and 1 <= fim <= total):
                return False
        elif not parte.isdecimal() or not 1 <= int(parte) <= total:
            return False
    return True


def caminho_historico(pasta_config: str) -> str:
    return os.path.join(pasta_config, "search-history.txt")


def carregar_historico(pasta_config: str) -> HistoricoBusca:
    historico = HistoricoBusca()
    try:
        with open(caminho_historico(pasta_config), encoding="utf-8") as fh:
            for linha in fh:
                historico.registrar(linha)
    except OSError:
        pass
    return historico


def salvar_historico(pasta_config: str, termo: str) -> None:
    """Acrescenta o termo (sem repetir o último), teto de 50 linhas."""
    termo = (termo or "").strip()
    if not termo:
        return
    caminho = caminho_historico(pasta_config)
    try:
        os.makedirs(pasta_config, exist_ok=True)
        existentes: list[str] = []
        if os.path.isfile(caminho):
            with open(caminho, encoding="utf-8") as fh:
                existentes = [linha.rstrip("\n") for linha in fh if linha.strip()]
        if existentes and existentes[-1] == termo:
            return
        existentes = [*existentes, termo][-50:]
        with open(caminho, "w", encoding="utf-8") as fh:
            fh.write("\n".join(existentes) + "\n")
    except OSError:
        pass  # histórico é extra: nunca derruba a busca


def largura_terminal() -> int:
    try:
        return shutil.get_terminal_size().columns
    except OSError:
        return 80


def eh_interativo() -> bool:
    return bool(
        getattr(sys.stdin, "isatty", lambda: False)() and getattr(sys.stdout, "isatty", lambda: False)()
    )


def perguntar_termo(tipo: str, historico: HistoricoBusca, accent: str = "") -> str:
    """Prompt de nova pesquisa com histórico ↑↓ (prompt_toolkit se der)."""
    print(render_caixa_busca(_TIPOS_ROTULO.get(tipo, tipo), largura=largura_terminal()))
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.history import InMemoryHistory
        from prompt_toolkit.styles import Style

        memoria = InMemoryHistory()
        # Recarrega o histórico persistido p/ ↑↓ funcionar na sessão
        # (anterior() anda do mais novo ao mais antigo).
        coletados: list[str] = []
        for _ in range(len(historico)):
            anterior = historico.anterior()
            if not anterior or anterior in coletados:
                break
            coletados.append(anterior)
        for termo_antigo in reversed(coletados):
            memoria.append_string(termo_antigo)
        sessao: PromptSession[str] = PromptSession(history=memoria)
        return sessao.prompt(
            [("class:prompt_cursor", "❯ ")],
            style=Style.from_dict(tema_prompt(accent)),
        ).strip()
    except Exception:
        return ler_terminal("❯ ").strip()


def selecionar_textual(
    estado: EstadoBusca,
    *,
    preferencia: str = "auto",
    largura: int | None = None,
    ler: Callable[[str], str] | None = None,
    imprimir: Callable[[str], None] = print,
) -> tuple[str, list[ResultadoBusca]]:
    """Fallback sem TTY/tela estreita: lista numerada + comando.

    Comandos: número(s) ``1,3-5`` baixa; ``f 1,3`` enfileira;
    ``o 2``/``abrir 2`` drill-down; ``m`` mais; ``s`` ordenar data;
    ``b`` voltar; ``q``/vazio sair. EOF sai sem baixar nada.
    """
    largura = largura or largura_terminal()
    ler = ler or input
    while True:
        for linha in renderizar(estado, largura=largura, preferencia=preferencia):
            imprimir(linha)
        imprimir(
            _linha_texto("Seleção: 1,3-5 baixar · f 1 enfileirar · o 1 abrir · m mais · b voltar · q sair")
        )
        try:
            bruto = ler("- ").strip()
        except EOFError:
            return "sair", []
        if not bruto or bruto.lower() in ("q", "sair"):
            return "sair", []
        comando, _, resto = bruto.partition(" ")
        comando = comando.lower()
        if comando in ("m", "mais", "+"):
            return "mais", []
        if comando in ("b", "voltar"):
            return "voltar", []
        if comando in ("s", "data"):
            estado.ordenar_data()
            continue
        if comando in ("f", "enfileirar", "o", "abrir", "baixar"):
            # Número dado e inválido (fora da lista ou ilegível)
            # rejeita a seleção: nunca cai no item em foco, senão
            # ``f 99`` enfileirava outro item (review devin PR #7).
            # Sem número, o foco é o alvo, como antes.
            if resto.strip() and not _selecao_exata(resto, len(estado.itens)):
                imprimir(_aviso_texto("Seleção inválida: escolha um item da lista"))
                continue
            indices = interpretar_selecao(resto, len(estado.itens))
            if not indices:
                if not estado.itens:
                    imprimir(_aviso_texto("Seleção inválida: escolha um item da lista"))
                    continue
                indices = [estado.foco]
            acao = {"f": "enfileirar", "enfileirar": "enfileirar", "o": "abrir", "abrir": "abrir"}.get(
                comando, "baixar"
            )
            if acao == "abrir":
                estado.foco = indices[0]
                return "abrir", [estado.itens[indices[0]]]
            return acao, [estado.itens[i] for i in indices]
        if _selecao_exata(bruto, len(estado.itens)):
            indices = interpretar_selecao(bruto, len(estado.itens))
            return "baixar", [estado.itens[i] for i in indices]
        imprimir(_aviso_texto("Seleção inválida: use números como 1 ou 1,3-5 (q sai)"))


def selecionar_tui(
    estado: EstadoBusca,
    *,
    preferencia: str = "auto",
    accent: str = "",
) -> tuple[str, list[ResultadoBusca]]:
    """TUI prompt_toolkit sobre o estado puro; erro -> textual."""
    from prompt_toolkit import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style

    resultado: dict[str, object] = {"acao": "sair", "itens": []}
    ligacoes = KeyBindings()

    def _texto() -> list[tuple[str, str]]:
        linhas = renderizar(estado, largura=largura_terminal(), preferencia=preferencia)
        return [("", "\n".join(linhas))]

    def _registrar(nome: str) -> Callable[..., None]:
        def manipulador(evento: KeyPressEvent) -> None:
            acao = estado.tecla(nome)
            if acao:
                resultado["acao"] = acao
                resultado["itens"] = (
                    [estado.focado()] if acao == "abrir" and estado.focado() else estado.selecionados()
                )
                evento.app.exit()

        return manipulador

    for tecla in (
        "up",
        "down",
        "pageup",
        "pagedown",
        "home",
        "end",
        "space",
        "enter",
        "right",
        "left",
        "tab",
        "backspace",
        "escape",
    ):
        ligacoes.add(tecla)(_registrar(tecla))
    for tecla in "jkangqsfbm+l":
        ligacoes.add(tecla)(_registrar(tecla))
    ligacoes.add("c-c")(_registrar("c-c"))

    aplicacao: Application[None] = Application(
        layout=Layout(Window(FormattedTextControl(text=cast(Any, _texto)))),
        key_bindings=ligacoes,
        style=Style.from_dict(tema_seletor(accent)),
        full_screen=False,
        mouse_support=False,
    )
    aplicacao.run()
    itens = resultado["itens"]
    return str(resultado["acao"]), list(itens) if isinstance(itens, list) else []


def selecionar(
    estado: EstadoBusca,
    *,
    preferencia: str = "auto",
    accent: str = "",
    forcar_textual: bool = False,
) -> tuple[str, list[ResultadoBusca]]:
    """TUI em TTY largo o bastante; senão fallback textual numerado."""
    if not forcar_textual and eh_interativo() and largura_terminal() >= 40:
        try:
            return selecionar_tui(estado, preferencia=preferencia, accent=accent)
        except Exception:
            pass  # a-Shell/sem prompt_toolkit: textual resolve
    return selecionar_textual(estado, preferencia=preferencia)


# --- fronteira async: TUI/prompt/histórico fora do laço -----------
# prompt_toolkit (Application/PromptSession) tem laço próprio e o
# fallback lê ``input``: rodar no laço do comando travaria os dois.
# A corrotina só espera em fio; estado/seleção e telas são os mesmos.


async def perguntar_termo_async(tipo: str, historico: HistoricoBusca, accent: str = "") -> str:
    """``perguntar_termo`` fora do laço (prompt/histórico ↑↓)."""
    return await em_fio(perguntar_termo, tipo, historico, accent, categoria="isolado")


async def selecionar_async(
    estado: EstadoBusca,
    *,
    preferencia: str = "auto",
    accent: str = "",
    forcar_textual: bool = False,
) -> tuple[str, list[ResultadoBusca]]:
    """``selecionar`` (TUI ou textual) fora do laço, mesma tela."""
    return await em_fio(
        selecionar,
        estado,
        preferencia=preferencia,
        accent=accent,
        forcar_textual=forcar_textual,
        categoria="isolado",
    )


async def carregar_historico_async(pasta_config: str) -> HistoricoBusca:
    """Histórico de busca do disco fora do laço."""
    return await em_fio(carregar_historico, pasta_config)


async def salvar_historico_async(pasta_config: str, termo: str) -> None:
    """Gravação do histórico fora do laço."""
    await em_fio(salvar_historico, pasta_config, termo)
