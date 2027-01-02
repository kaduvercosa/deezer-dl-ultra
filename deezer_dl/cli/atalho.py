"""Atalho do iOS: texto puro, telas de até 32 caracteres ordenadas.

Mesmo desenho aprovado dos irmãos (Eduardo, 2026-12-25): durante a
execução só o banner do iOS anda (comando nativo ``progress`` do
a-Shell, só no iOS; nunca vaza p/ o terminal), cada tela cabe em 32
caracteres no formato ``[01/10] Nome - Etapa`` -- nome cortado com
``…``, etapa sempre inteira (Download, Capa, Letra, provedor +
sincronia numa tela só, Tags, Pronta ✓/Falha/Já existia).

O download roda em paralelo, mas a exibição é um buffer ordenado:
as etapas completas de um item antes das do próximo, na ordem total
do plano (numeração geral), 1 s por tela, sem intercalar, sem
descartar/coalescer etapa e sem travar o download. O anel avança
com o que foi *exibido* (monotônico na sessão) e só fecha em 100%
depois que a última tela drenou -- nunca antes dos títulos. Sem
tela nova por alguns segundos, um heartbeat renova título/anel só
no banner (nunca no terminal nem no texto final).

No fim sai só o resumo total da rodada, em texto puro (sem
JSON/ANSI/caixa), com ``Artista — Título`` também no sucesso,
independente do tipo baixado; a linha JSON interna só com
``--atalho-json`` (delegação da fila única). Erro antes do plano
entra como falha nomeada: resumo nunca é ``0 de 0`` com erro.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import threading
import time
from collections.abc import Callable

from ultra_core.atalho import etapa_letra, tela_etapa_escalonada

from deezer_dl import _partida
from deezer_dl.nucleo.executores import thread_isolada

INTERVALO_S = 1.0
BATIDA_S = 2.0  # heartbeat do banner, igual à partida dos irmãos
TITULO_MAX = 32
ESCALA_ANEL = 1000  # unidades finas por faixa, igual irmãos

# Etapa livre antiga (compatibilidade) -> etapa escalonada inteira.
_ETAPAS = {
    "baixando": "Download",
    "download": "Download",
    "capa": "Capa",
    "letra": "Letra",
    "tags": "Tags",
    "pronta": "Pronta ✓",
    "pronto": "Pronta ✓",
    "falha": "Falha",
    "existente": "Já existia",
    "ja_existia": "Já existia",
}
_TERMINAIS = {"Pronta ✓", "Falha", "Já existia"}


def _capa_curta(origem: str) -> str:
    """Fonte da capa em uma palavra (``Apple``/``Deezer``), sem HQ/tamanho."""
    texto = str(origem or "").strip()
    if not texto:
        return ""
    if texto.lower().startswith("apple"):
        return "Apple"
    if texto.lower().startswith("deezer"):
        return "Deezer"
    return texto.split(" · ")[0].split(" (")[0].strip()


def _letra_curta(origem: str) -> str:
    """Letra curta: ``LrcRed sincronizada``/``Deezer sem sincronização``.

    Provedor + sincronia (+ bilíngue) bastam na linha do terminal e
    do Atalho; idioma, campo, formato/local e tipo de tradução ficam
    no COMMENT/tags/inspect, onde o detalhe completo já mora.
    """
    primeira = str(origem or "").split("; ", 1)[0]
    # Formato do COMMENT: ``LrcRed · sincronizada · tradução ...``;
    # legado da foto: ``LrcRed (sincronizada, bilíngue EN+PT, ...)``.
    normalizada = re.sub(r"[(),]", "·", primeira)
    partes = [parte.strip() for parte in normalizada.split("·") if parte.strip()]
    if not partes:
        return ""
    provedor = partes[0]
    sincronia = ""
    if any(parte in ("sincronizada", "sincronizadas") for parte in partes):
        sincronia = "sincronizada"
    elif any(parte == "sem sincronização" for parte in partes):
        sincronia = "sem sincronização"
    bilingue = (
        "bilíngue"
        if any(
            parte.lower().startswith(("tradução", "traducao", "bilíngue", "bilingue", "bilingual"))
            for parte in partes
        )
        else ""
    )
    return " ".join(parte for parte in (provedor, sincronia, bilingue) if parte)


def _trecho_curto(trecho: str) -> str:
    """Um item do detalhe do existente, sem explicação redundante."""
    texto = " ".join(str(trecho or "").split()).strip(" ;,")
    # Origem longa da letra/capa vira provedor/fonte + sincronia.
    texto = re.sub(
        r"\bletra ([^;,()]+?)(?: · [^;,()]+)+",
        lambda m: "letra " + _letra_curta(m.group(0)[len("letra ") :]),
        texto,
    )
    texto = re.sub(
        r"\bcapa (Apple|Deezer)\b[^;,()]*?→\s*(Apple|Deezer)\b[^;,()]*",
        r"capa \1 → \2",
        texto,
    )
    texto = re.sub(
        r"\bcapa (?:Apple|Deezer)\b[^;,()]*?(?=(?:,|;|\)|$))",
        lambda m: "capa " + _capa_curta(m.group(0)[5:]),
        texto,
    )
    substituicoes = (
        (r"áudio íntegro \([^)]*\)", "áudio íntegro"),
        (r"áudio incerto \([^)]*\); ação: rebaixar com --force", "áudio incerto · ação: dl --force"),
        (r"capa sem origem registrada mantida \(pode ser personalizada\)", "capa sem origem mantida"),
        (
            r"letra sem sincronia sem origem registrada mantida \(pode ser manual\)",
            "letra sem sincronia mantida",
        ),
        (r"capa Apple sem prova \([^)]*\)", "capa sem prova Apple"),
        (r"capa Deezer mantida \([^)]*\)", "capa Deezer mantida"),
        (r"capa mantida sem prova Apple \([^)]*\)", "capa sem prova Apple"),
        (r"capa não encontrada nesta execução", "sem capa encontrada"),
        (r"capa não embutiu \([^)]*\)", "capa não embutiu"),
        (r"letra não completou \([^)]*\)", "letra não completou"),
        (r"tags não completaram \([^)]*\)", "tags não completaram"),
        (r"letra sem sincronia mantida \(nenhum provedor sincronizado\)", "letra sem sincronia"),
        (r"sem letra sincronizada \(só havia sem sincronia; descartada\)", "sem letra sincronizada"),
        (r"sem letra nos provedores \(pode ser instrumental\)", "sem letra nos provedores"),
        (r"sem letra sincronizada nos provedores \(sem sincronia é descartada\)", "sem letra sincronizada"),
        (r"letra sem sincronia \(nenhum provedor sincronizado\)", "letra sem sincronia"),
        (r"COMMENT deduplicado \(notas 08 mantidas\)", "COMMENT deduplicado"),
        (r"tags/COMMENT pela config atual", "tags/COMMENT"),
        (r"letra (?:sincronizada|anterior) mantida \(([^;()]+)(?:;[^)]*)?\)", r"letra \1 mantida"),
        (r"\b\d+×\d+\b", ""),
        (r"\bHQ\b", ""),
        (r"\(Apple/iTunes\)", ""),
        (r"\(Apple: ([^)]*)\)", r"· Apple: \1"),
    )
    for padrao, troca in substituicoes:
        texto = re.sub(padrao, troca, texto)
    texto = re.sub(r"\s+", " ", texto).strip(" ;,·")
    texto = texto.replace(" ; ação:", " · ação:").replace("; ação:", " · ação:")
    # Ação alternativa longa: a primeira já resolve; a outra fica no
    # detalhe completo (COMMENT/inspect/JSON), não na linha curta.
    texto = re.sub(r"(ação: [^·;]+?) ou (?:dl|tags|lyrics) --[a-z-]+", r"\1", texto)
    texto = re.sub(r"ação: conferir edição ou --force", "ação: dl --force", texto)
    return texto.strip(" ;,·")


def detalhe_estado_curto(
    detalhe: str = "",
    *,
    estado: str = "",
    capa_origem: str = "",
    letra_origem: str = "",
) -> str:
    """Estado do existente em linha curta p/ terminal e Atalho.

    ``completo · capa Apple · letra LrcRed sincronizada`` em vez da
    prova inteira (ffprobe, HQ, campo da tradução); completado/
    preservado/incompleto mantêm o que mudou/faltou e a ação, sem
    repetir ``faltava`` nem a explicação entre parênteses. O detalhe
    completo continua em ``detalhe_estado`` (JSON/eventos/catálogo)
    e no COMMENT/tags/inspect.
    """
    rotulo = str(estado or "").removeprefix("existente ").strip()
    if rotulo == "completo":
        partes = ["completo"]
        capa = _capa_curta(capa_origem)
        letra = _letra_curta(letra_origem)
        if capa:
            partes.append(f"capa {capa}")
        if letra:
            partes.append(f"letra {letra}")
        return " · ".join(partes)
    texto = " ".join(str(detalhe or "").split()).strip()
    if not texto:
        return rotulo
    # Só o desfecho interessa na linha: completado/preservado/
    # restante (e o motivo de rebaixar); ``faltava ...`` é o passado
    # que o próprio desfecho já conta.
    segmentos: list[str] = []
    for parte in texto.split("; "):
        parte = parte.strip()
        if parte.startswith("faltava "):
            continue
        for prefixo in ("completado ", "preservado ", "restante "):
            if parte.startswith(prefixo):
                parte = parte[len(prefixo) :]
                break
        if parte:
            segmentos.append(parte)
    itens: list[str] = []
    for segmento in segmentos:
        # Ação colada no segmento anterior continua com ele.
        if segmento.startswith("ação:") and itens:
            itens[-1] = f"{itens[-1]} · {segmento}"
            continue
        # Motivo de rebaixar: só a categoria, sem a medição inteira;
        # ``--force`` sozinho o ``áudio rebaixado`` já conta.
        segmento = re.sub(r"^existente (prévia/truncado|corrompido|incerto):.*$", r"\1", segmento)
        if segmento == "--force":
            continue
        for item in segmento.split(", "):
            curto = _trecho_curto(item)
            if curto and curto not in itens:
                itens.append(curto)
    if rotulo:
        itens.insert(0, rotulo)
    return " · ".join(itens)


def _base_anel() -> tuple[int, int]:
    """Base cumulativa da sessão (fila única delega com offset)."""
    bruto = os.environ.get("ULTRA_DL_FILA_ANEL", "").strip()
    try:
        feito, total = bruto.split("/", 1)
        return max(0, int(feito)), max(0, int(total))
    except (ValueError, AttributeError):
        return 0, 0


def _prefixo_sessao() -> str:
    """``Fila i/N``/``Download i/N`` da delegação, só com >1 link."""
    bruto = os.environ.get("ULTRA_DL_FILA_POSICAO", "").strip()
    try:
        indice, total = (int(parte) for parte in bruto.split("/", 1))
    except ValueError:
        return ""
    if total <= 1 or indice < 1:
        return ""
    indice = min(indice, total)  # nunca atual maior que total
    modo = os.environ.get("ULTRA_DL_FILA_MODO", "").strip().lower()
    rotulo = "Download" if modo == "direto" else "Fila"
    return f"{rotulo} {indice}/{total}"


def ativo() -> bool:
    return os.environ.get("DEEZER_DL_ATALHO", "").strip() == "1"


class _Plano:
    """Um plano (álbum/playlist/faixa/retry) no buffer ordenado."""

    def __init__(self, total: int) -> None:
        self.total = max(0, total)
        # indice (1-based) -> [(texto_tela, terminal), ...] na ordem
        # em que as etapas aconteceram dentro do item.
        self.eventos: dict[int, list[tuple[str, bool]]] = {}
        self.terminais: set[int] = set()
        self.liberado = False  # chamador encerrou: drena o que houver


def _consumidor_fecha_banner() -> bool:
    """O consumidor fecha o banner só no fim da rodada?

    Canal de progresso (`ULTRA_DL_FILA_PROGRESSO`) ou
    `ULTRA_DL_FILA_SEM_DONE=1`: o pai é dono do banner e fecha no
    fim -- o `--done` daqui encerraria no meio da rodada.
    `ULTRA_DL_FILA_EXECUTADOS=i/N` (consumidor novo) diz a posição
    na rodada EXECUTADA: `i < N` ainda tem item depois, não fecha.
    Sem canal/sem-done/sinal é consumidor antigo: a posição
    `ULTRA_DL_FILA_POSICAO=i/N` dele é ambígua -- `retry 1` com 2
    falhas manda `1/2` executando um só, igual ao primeiro de uma
    fila de 2 -- e confiar nela deixava o banner pendurado no
    retry único (pai antigo também não fecha). Menor dano: fecha
    aqui; no multi-item antigo o banner fecha entre itens e o
    próximo reabre com as telas dele (validar no aparelho).
    """
    if os.environ.get("ULTRA_DL_FILA_PROGRESSO", "").strip():
        return True
    if os.environ.get("ULTRA_DL_FILA_SEM_DONE", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        return True
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        indice, _, total = os.environ.get("ULTRA_DL_FILA_EXECUTADOS", "").strip().partition("/")
        return indice.isdigit() and total.isdigit() and int(indice) < int(total)
    return False


class Emissor:
    """Buffer ordenado de telas do banner (1 s/tela, sem descartar).

    Eventos chegam de qualquer worker, em qualquer ordem; a
    exibição mostra um item por vez, na ordem total do plano, todas
    as etapas dele antes do próximo. Item posterior espera no
    buffer mesmo já pronto. ``fechar()`` drena tudo antes de fechar
    o anel em 100% e mandar o ``--done``.

    A exibição roda na thread do laço de eventos (tarefa assíncrona),
    nunca numa thread separada: o ios_system do a-Shell só registra a
    primeira thread do processo, e o ``progress`` chamado de outra
    thread não chega ao banner -- era o 0% "0 of 1" com timeout da
    foto de 2026-12-31 (qobuz/tidal sempre emitiram do laço, via
    ``os.system``). Sem laço (testes síncronos fora do iOS), um fio de
    exibição mantém o mesmo contrato; no iOS sem laço, ``fechar()``
    drena na thread principal.
    """

    def __init__(
        self,
        *,
        intervalo: float = INTERVALO_S,
        batida_s: float = BATIDA_S,
        executar: Callable[[str], None] | None = None,
    ) -> None:
        self._intervalo = intervalo
        self._batida_s = batida_s
        self._executar_injetado = executar is not None
        self._executar = executar or self._progress_titulo
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._tarefa: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._acordar_evento: asyncio.Event | None = None
        self._pausado = False  # delegado (qobuz/tidal) dono do banner
        self._silenciado = False  # dry-run/simulação: sem telas/done
        self._aberto = False  # sessão/plano assumiu o banner
        self._fechado = False  # fechar() idempotente (--done 1x)
        self._sessao = False  # heartbeat desde o início do comando
        self._fase_sessao = "carregando"
        self._inicio_sessao = 0.0
        self._tela_real_exibida = False
        self._anel_fecha_no_fim = False  # plano/delegado, não piso da partida
        self._pendente_exibicao: tuple[str, bool] | None = None
        self._trava_exibicao = threading.Lock()
        self._planos: list[_Plano] = []
        self._plano_atual = 0
        self._item_atual = 1
        self._pos_evento = 0
        self._fechando = False
        self._interrompido = False  # Ctrl+C: fecha já, sem drenar/100%
        self._ultima_tela = ""
        self._ultima_exibicao = 0.0
        self.telas: list[str] = []
        self.batidas: list[str] = []
        self._anel_base, self._anel_total_base = _base_anel()
        self._anel_feito = self._anel_base
        self._anel_total = self._anel_total_base
        self._itens_sessao = 0  # total de itens dos planos registrados
        self._terminais_exibidos = 0
        self._prefixo = _prefixo_sessao()

    # -- progress do a-Shell (só iOS) ----------------------------------
    # Igual qobuz/tidal: ``progress`` é comando nativo do a-Shell e só
    # existe pelo ``os.system`` da thread principal (o ios_system só
    # registra a primeira thread do processo; de worker/thread
    # separada ele não chega ao banner). Título/anel/--done saem em
    # sequência, na ordem exibida, da thread do laço -- pool aqui
    # reordenaria o banner e tiraria a chamada da thread registrada.
    @staticmethod
    def _executar_progress(argumentos: list[str]) -> None:
        if argumentos[:1] == ["--title"] and len(argumentos) > 1:
            comando = f"progress --title {shlex.quote(argumentos[1])}"
        elif argumentos:
            comando = f"progress {argumentos[0]}"
        else:
            return
        # Delegado: escreve no arquivo do consumidor, que reemite na
        # thread principal (a única registrada pelo ios_system) --
        # da thread deste filho o comando nativo não chega ao banner.
        caminho = _partida.arquivo_progresso()
        if caminho:
            try:
                with open(caminho, "a", encoding="utf-8") as arquivo:
                    arquivo.write(comando + "\n")
                    arquivo.flush()
            except OSError:
                pass
            return
        if not _partida.eh_ios():
            return
        if threading.current_thread() is not threading.main_thread():
            return  # rede de segurança: nunca do worker (ver acima)
        try:
            os.system(f"{comando} >/dev/null 2>&1")
        except OSError:
            pass

    @staticmethod
    async def executar_progress_async(argumentos: list[str]) -> None:
        """``progress`` da thread do laço (ordem é do chamador)."""
        Emissor._executar_progress(argumentos)

    @staticmethod
    def _progress_titulo(tela: str) -> None:
        Emissor._executar_progress(["--title", tela])

    def _progress_anel(self) -> None:
        if not self._anel_total:
            return
        self._executar_progress([f"{self._anel_feito}/{self._anel_total}"])

    # -- sessão (heartbeat desde o início, antes do plano) --------------
    def _titulo_sessao(self) -> str:
        """`Deezer · fase · N s` em até 32 caracteres, segundos inteiros."""
        decorrido = int(time.monotonic() - self._inicio_sessao) if self._inicio_sessao else 0
        decorrido -= decorrido % 2
        sufixo = f" · {decorrido} s"
        base = f"Deezer · {self._fase_sessao}"
        if self._prefixo:
            com_prefixo = f"{self._prefixo} · {base}"
            if len(com_prefixo) + len(sufixo) <= TITULO_MAX:
                base = com_prefixo
        if len(base) + len(sufixo) > TITULO_MAX:
            base = base[: TITULO_MAX - len(sufixo) - 1].rstrip() + "…"
        return base + sufixo

    def iniciar_sessao(self, *, fase: str | None = None) -> None:
        """Heartbeat do banner desde o início do comando (thread do laço).

        Cobre login/catálogo/indexação antes do plano existir -- sem
        isto o iOS via silêncio total e cancelava o Long Command.
        Assume da partida (`_partida`, que cobriu a importação) e
        renova título/anel a cada ``batida_s`` até a primeira tela;
        depois, o heartbeat renova a última tela exibida.
        """
        if self._silenciado:
            return
        self._aberto = True
        self.absorver_anel(*_partida.ultimo_anel(), fecha_no_fim=False)
        _partida.parar()
        with self._cond:
            if fase:
                self._fase_sessao = fase
            if not self._sessao:
                self._sessao = True
                self._inicio_sessao = time.monotonic()
            if not self._ultima_tela:
                self._ultima_tela = self._titulo_sessao()
            self._iniciar_locked()
            self._acordar_locked()
            self._cond.notify_all()
        if not self._pausado:
            self._progress_titulo(self._ultima_tela)
            self._progress_anel()

    def fase_sessao(self, nome: str) -> None:
        """Troca a fase do heartbeat pré-plano (ex.: `lendo o link`)."""
        if self._silenciado:
            return
        with self._cond:
            self._fase_sessao = nome
            if self._sessao and not self._tela_real_exibida:
                self._ultima_tela = self._titulo_sessao()
            titulo = self._ultima_tela
            mostrar = self._sessao and not self._tela_real_exibida and not self._pausado
        if mostrar and titulo:
            self._progress_titulo(titulo)
            self._progress_anel()

    def silenciar(self) -> None:
        """Dry-run/simulação: sem banner, telas, heartbeat nem --done.

        O resumo final continua (é do `main`, não do emissor).
        """
        with self._cond:
            self._silenciado = True
            self._sessao = False
            self._acordar_locked()
            self._cond.notify_all()

    def pausar(self) -> None:
        """Entrega o banner ao delegado (qobuz/tidal emite o dele)."""
        with self._cond:
            self._pausado = True
            self._acordar_locked()
            self._cond.notify_all()

    def retomar(self) -> None:
        """Retoma o banner após o delegado, do piso de anel absorvido."""
        with self._cond:
            self._pausado = False
            if self._sessao and not self._tela_real_exibida:
                self._ultima_tela = self._titulo_sessao()
            titulo = self._ultima_tela
            self._acordar_locked()
            self._cond.notify_all()
        if titulo:
            self._progress_titulo(titulo)
            self._progress_anel()

    async def drenar(self) -> None:
        """Espera as telas pendentes exibirem (antes de delegar).

        Interrompido não espera: o cancelamento fecha rápido pelo
        `fechar(interrompido=True)` do main, sem exibir o buffer.
        """
        if self._interrompido:
            return
        prazo = time.monotonic() + (self._pendentes_total() + 2) * (self._intervalo + 1.0) + 10.0
        while time.monotonic() < prazo:
            if self._pendentes_total() == 0 and self._pendente_exibicao is None:
                return
            await asyncio.sleep(0.05)

    def _pendentes_total(self) -> int:
        with self._cond:
            return self._pendentes_locked()

    def _acordar_locked(self) -> None:
        loop, evento = self._loop, self._acordar_evento
        if loop is not None and evento is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(evento.set)
            except RuntimeError:
                pass

    # -- entrada de eventos ---------------------------------------------
    def registrar_plano(self, total: int) -> int:
        """Registra o plano antes do pool; devolve o id do plano.

        A ordem total nasce aqui: item posterior nunca passa na
        frente, mesmo terminando antes no paralelo.
        """
        if self._silenciado:
            return -1
        self._aberto = True
        self.absorver_anel(*_partida.ultimo_anel(), fecha_no_fim=False)
        _partida.parar()  # o modo completo assume o banner
        with self._cond:
            plano = _Plano(total)
            self._anel_fecha_no_fim = True
            self._planos.append(plano)
            self._itens_sessao += plano.total
            self._atualizar_anel()
            self._iniciar_locked()
            self._acordar_locked()
            self._cond.notify_all()
            return len(self._planos) - 1

    def liberar_plano(self, plano_id: int) -> None:
        """Encerra o plano: o que está no buffer drena na ordem.

        Chamado depois de enfileirar o terminal de cada item (ou em
        erro do plano inteiro): item sem terminal não segura o
        banner para sempre.
        """
        with self._cond:
            if 0 <= plano_id < len(self._planos):
                self._planos[plano_id].liberado = True
            self._acordar_locked()
            self._cond.notify_all()

    def etapa_item(
        self,
        plano_id: int,
        indice: int,
        total: int,
        nome: str,
        etapa: str,
        *,
        terminal: bool | None = None,
    ) -> None:
        """Uma etapa real de um item do plano, na ordem total."""
        if self._silenciado:
            return
        # Índice é posição/total do lote/fila, nunca número da
        # faixa no álbum contra total do lote ([08/01] proibido).
        total = max(1, int(total or 1))
        indice = min(max(1, int(indice or 1)), total)
        texto_etapa = _ETAPAS.get(etapa.strip().lower(), etapa.strip())
        if not texto_etapa:
            return
        eh_terminal = texto_etapa in _TERMINAIS if terminal is None else terminal
        tela = tela_etapa_escalonada(
            indice,
            total,
            nome,
            texto_etapa,
            limite=TITULO_MAX,
            prefixo=self._prefixo,
        )[:TITULO_MAX]
        with self._cond:
            while plano_id >= len(self._planos):
                self._planos.append(_Plano(total))
                self._itens_sessao += max(0, total)
            plano = self._planos[plano_id]
            eventos = plano.eventos.setdefault(indice, [])
            # Repetição consecutiva da mesma etapa não duplica a
            # exibição; etapa repetida depois de outra volta.
            if eventos and eventos[-1][0] == tela:
                if eh_terminal:
                    plano.terminais.add(indice)
                self._acordar_locked()
                self._cond.notify_all()
                return
            eventos.append((tela, eh_terminal))
            if eh_terminal:
                plano.terminais.add(indice)
            self._iniciar_locked()
            self._acordar_locked()
            self._cond.notify_all()

    def etapa_letra_item(
        self,
        plano_id: int,
        indice: int,
        total: int,
        nome: str,
        provedor: str,
        *,
        sincronizada: bool | None = None,
        traducao: bool = False,
        sem_letra: bool = False,
    ) -> None:
        """Tela da letra: provedor real + sincronia numa tela só."""
        self.etapa_item(
            plano_id,
            indice,
            total,
            nome,
            etapa_letra(
                provedor,
                sincronizada=sincronizada,
                traducao=traducao,
                sem_letra=sem_letra,
            ),
            terminal=False,
        )

    # Compatibilidade com a API anterior (plano implícito único).
    def tela(self, numero: int, total: int, nome: str, etapa: str) -> None:
        if self._silenciado:
            return
        with self._cond:
            if not self._planos:
                self._planos.append(_Plano(total))
                self._itens_sessao += max(0, total)
            plano_id = len(self._planos) - 1
        self.etapa_item(plano_id, numero, total, nome, etapa)

    def etapa_letra(
        self,
        numero: int,
        total: int,
        nome: str,
        provedor: str,
        *,
        sincronizada: bool | None = None,
        traducao: bool = False,
        sem_letra: bool = False,
    ) -> None:
        with self._cond:
            if not self._planos:
                self._planos.append(_Plano(total))
                self._itens_sessao += max(0, total)
            plano_id = len(self._planos) - 1
        self.etapa_letra_item(
            plano_id,
            numero,
            total,
            nome,
            provedor,
            sincronizada=sincronizada,
            traducao=traducao,
            sem_letra=sem_letra,
        )

    def anel(self, feito: int, total: int) -> None:
        """Anel manual (compatibilidade): monotônico, sem regredir.

        O caminho normal é o anel pela exibição; este método mantém
        o contrato antigo de acumular planos sem zerar.
        """
        with self._cond:
            if feito == 0 and self._anel_feito > self._anel_base:
                self._anel_base = self._anel_feito
            total_unidades = self._anel_base + max(total, 1) * ESCALA_ANEL
            feito_unidades = self._anel_base + min(max(feito, 0), max(total, 1)) * ESCALA_ANEL
            self._anel_feito = max(self._anel_feito, feito_unidades)
            self._anel_total = max(self._anel_total, total_unidades, self._anel_feito)
            self._progress_anel()

    def absorver_anel(self, feito: int, total: int, *, fecha_no_fim: bool = True) -> None:
        """Piso monotônico de anel já exibido (delegado ou partida).

        ``fecha_no_fim=False`` é o piso da partida: renova sem
        regredir, mas erro antes do plano não fecha o anel em 100%.
        """
        with self._cond:
            self._anel_feito = max(self._anel_feito, max(0, feito))
            self._anel_total = max(self._anel_total, max(0, total), self._anel_feito)
            if fecha_no_fim and total:
                self._anel_fecha_no_fim = True

    def _atualizar_anel(self, *, parcial: int = 0) -> None:
        """Anel a partir do exibido: terminais + fração da etapa."""
        total_unidades = self._anel_total_base + self._itens_sessao * ESCALA_ANEL
        feito_unidades = (
            self._anel_base + self._terminais_exibidos * ESCALA_ANEL + min(parcial, ESCALA_ANEL - 1)
        )
        # Monotônico: feito nunca regride; total só cresce com plano
        # novo registrado (sessão cumulativa, igual aos irmãos).
        # 100% só no fechar(), depois da última tela drenar.
        teto = total_unidades - 1 if total_unidades > 0 else feito_unidades
        self._anel_feito = max(self._anel_feito, min(feito_unidades, max(teto, 0)))
        self._anel_total = max(self._anel_total, total_unidades, self._anel_feito)

    # -- exibição ---------------------------------------------------------
    def _iniciar_locked(self) -> None:
        if self._thread is not None or self._tarefa is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            # Exibição na thread do laço: é dela que o `progress`
            # chega ao banner no a-Shell (ver docstring da classe).
            self._loop = loop
            self._acordar_evento = asyncio.Event()
            self._tarefa = loop.create_task(self._rodar_async())
            return
        if _partida.eh_ios() and not self._executar_injetado:
            # Sem laço no iOS, thread separada não alcança o banner:
            # `fechar()` drena na thread principal.
            return
        self._thread = thread_isolada(self._rodar, nome="dzdl-atalho", daemon=True)
        self._thread.start()

    def _proxima_tela_locked(self) -> tuple[str, bool] | None:
        """Próxima tela na ordem total, ou ``None`` se deve esperar.

        Espera quando o item atual ainda não tem a próxima etapa e
        o plano não foi liberado: tela de item posterior fica no
        buffer, sem intercalar.
        """
        while self._plano_atual < len(self._planos):
            plano = self._planos[self._plano_atual]
            if self._item_atual > plano.total:
                self._plano_atual += 1
                self._item_atual = 1
                self._pos_evento = 0
                continue
            eventos = plano.eventos.get(self._item_atual, [])
            if self._pos_evento < len(eventos):
                tela, terminal = eventos[self._pos_evento]
                self._pos_evento += 1
                if terminal:
                    self._item_atual += 1
                    self._pos_evento = 0
                self._pendente_exibicao = (tela, terminal)
                return tela, terminal
            if self._item_atual in plano.terminais or plano.liberado or self._fechando:
                # Item encerrado sem tela (ou plano liberado/fechando):
                # avança sem inventar etapa.
                self._item_atual += 1
                self._pos_evento = 0
                continue
            return None
        return None

    def _pendentes_locked(self) -> int:
        pendentes = 0
        for indice_plano, plano in enumerate(self._planos):
            for indice_item, eventos in plano.eventos.items():
                if indice_plano < self._plano_atual:
                    continue
                if indice_plano == self._plano_atual and indice_item < self._item_atual:
                    continue
                if indice_plano == self._plano_atual and indice_item == self._item_atual:
                    pendentes += max(0, len(eventos) - self._pos_evento)
                else:
                    pendentes += len(eventos)
        return pendentes

    def _exibir(self, tela: str, terminal: bool) -> None:
        """Mostra uma tela no banner e anda o anel (thread do laço)."""
        if self._interrompido:
            return  # cancelado: nenhuma tela depois do fechamento
        with self._trava_exibicao:
            with self._cond:
                if self._pendente_exibicao == (tela, terminal):
                    self._pendente_exibicao = None
                self.telas.append(tela)
                self._ultima_tela = tela
                self._tela_real_exibida = True
                self._ultima_exibicao = time.monotonic()
                if terminal:
                    self._terminais_exibidos += 1
                    self._atualizar_anel()
                else:
                    # Fração da etapa dentro do item: anel anda sem
                    # prometer item pronto antes do terminal exibido.
                    self._atualizar_anel(parcial=ESCALA_ANEL // 2)
            self._executar(tela)
            self._progress_anel()

    def _batida(self) -> None:
        """Heartbeat: renova título/anel só no banner, nunca no texto."""
        with self._cond:
            if self._fechando or self._pausado or self._interrompido:
                return
            if self._sessao and not self._tela_real_exibida:
                self._ultima_tela = self._titulo_sessao()
            titulo = self._ultima_tela
            if not titulo:
                return
            self.batidas.append(titulo)
        self._progress_titulo(titulo)
        self._progress_anel()

    async def _rodar_async(self) -> None:
        """Exibição na thread do laço: 1 s/tela, heartbeat sem tela nova."""
        ultimo = 0.0
        try:
            while True:
                with self._cond:
                    if self._fechando:
                        return
                    if self._pausado:
                        proxima = None
                    elif self._pendente_exibicao is not None:
                        # Consumida antes da pausa: exibe antes da próxima.
                        proxima = self._pendente_exibicao
                    else:
                        proxima = self._proxima_tela_locked()
                    tem_titulo = bool(self._ultima_tela or self._sessao)
                if proxima is None:
                    evento = self._acordar_evento
                    espera = self._batida_s if tem_titulo else 1.0
                    if evento is None:
                        await asyncio.sleep(espera)
                        self._batida()
                        continue
                    try:
                        await asyncio.wait_for(evento.wait(), timeout=espera)
                    except (asyncio.TimeoutError, TimeoutError):
                        self._batida()
                    finally:
                        evento.clear()
                    continue
                tela, terminal = proxima
                espera = self._intervalo - (time.monotonic() - ultimo)
                if espera > 0:
                    await asyncio.sleep(espera)
                with self._cond:
                    pausado = self._pausado
                if pausado:
                    # Delegado assumiu o banner com a tela já consumida:
                    # ela fica pendente e `retomar`/`fechar` a exibe.
                    await asyncio.sleep(self._batida_s)
                    with self._cond:
                        if not self._pausado and self._pendente_exibicao == proxima:
                            self._exibir(tela, terminal)
                            ultimo = time.monotonic()
                    continue
                self._exibir(tela, terminal)
                ultimo = time.monotonic()
        except asyncio.CancelledError:
            # Laço encerrando: o que ficou no buffer (e a tela já
            # consumida) drena no `fechar()`, na thread principal.
            raise

    def _rodar(self) -> None:
        """Fio de exibição só sem laço e fora do iOS (testes síncronos)."""
        ultimo = 0.0
        while True:
            with self._cond:
                while True:
                    if self._fechando:
                        return
                    proxima = None if self._pausado else self._proxima_tela_locked()
                    if proxima is not None:
                        break
                    # Sem tela nova: heartbeat só no banner renova
                    # título/anel p/ o iOS não dar timeout numa
                    # etapa longa (letra/capa/rede). Nunca no
                    # terminal nem no texto final.
                    espera = self._batida_s if (self._ultima_tela or self._sessao) else 1.0
                    if not self._cond.wait(timeout=espera):
                        self._batida()
            tela, terminal = proxima
            espera = self._intervalo - (time.monotonic() - ultimo)
            if espera > 0:
                time.sleep(espera)
            self._exibir(tela, terminal)
            ultimo = time.monotonic()

    def fechar(self, *, interrompido: bool = False) -> None:
        """Drena todas as telas (1 s cada) e só então fecha o anel.

        O ``100%`` e o ``--done`` vêm depois da última tela: fechar
        o anel síncrono antes dos títulos drenarem mostrava 100%
        com banner atrasado. Sem plano nenhum (erro antes), não
        inventa ``1/1``: só o ``--done``. Chamado da thread
        principal (fim do comando, laço já encerrado): o que a
        tarefa de exibição não drenou sai aqui, na ordem.

        ``interrompido=True`` (Ctrl+C/cancelamento, devin): fecha
        rápido, sem exibir as telas pendentes a 1 s cada e sem
        fechar o anel em 100% -- fingir conclusão no cancelamento
        é falso sucesso; o resumo diz a falha/não concluído e o
        ``--done`` sai exatamente uma vez, como nos irmãos
        (qobuz/tidal `finalizar(interrompida=True)` não drena com
        espera nem fecha o anel com item pendente).
        """
        if self._fechado:
            return
        self._fechado = True
        if interrompido:
            with self._cond:
                self._interrompido = True
        if self._silenciado:
            # Sem telas/done do emissor; se a partida abriu antes da
            # detecção do dry-run, o fechamento final do main/atexit
            # manda o --done exatamente uma vez (não confirmar aqui).
            _partida.parar()
            return
        _partida.parar()
        with self._cond:
            pendentes = 0 if interrompido else self._pendentes_locked()
            self._fechando = True
            self._pausado = False
            for plano in self._planos:
                plano.liberado = True
            if interrompido:
                # Buffer descartado: nenhuma tela pendente depois
                # do cancelamento, nem pela tarefa/fio de exibição.
                self._pendente_exibicao = None
                for plano in self._planos:
                    plano.eventos.clear()
            thread = self._thread
            tarefa = self._tarefa
            self._acordar_locked()
            self._cond.notify_all()
        if tarefa is not None and not tarefa.done():
            try:
                loop_atual: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            except RuntimeError:
                loop_atual = None
            if loop_atual is not None and loop_atual is self._loop:
                tarefa.cancel()
        if thread is not None:
            # Interrompido: o fio acorda pelo notify e sai; espera
            # curta só p/ ele não exibir depois do --done (a guarda
            # _interrompido em _exibir cobre o resto).
            thread.join(timeout=2.0 if interrompido else (pendentes + 2) * (self._intervalo + 1.0) + 10.0)
            with self._cond:
                if self._thread is thread:
                    self._thread = None
        if not interrompido:
            # Dreno síncrono do restante (tarefa cancelada com o laço ou
            # iOS sem laço): tela já consumida primeiro, depois o buffer.
            ultimo = self._ultima_exibicao
            while True:
                with self._cond:
                    proxima = self._pendente_exibicao or self._proxima_tela_locked()
                if proxima is None:
                    break
                espera = self._intervalo - (time.monotonic() - ultimo) if ultimo else 0.0
                if espera > 0:
                    time.sleep(espera)
                self._exibir(*proxima)
                ultimo = time.monotonic()
        with self._cond:
            self._tarefa = None
            self._loop = None
            self._acordar_evento = None
            if not interrompido and self._anel_total and self._anel_fecha_no_fim:
                self._anel_feito = self._anel_total
                self._progress_anel()
        # Com o canal de progresso presente quem fecha o banner é o
        # consumidor, no fim da rodada inteira. Idem com
        # `ULTRA_DL_FILA_SEM_DONE=1` (consumidor em modo Atalho sem
        # canal) ou antes do último item (`i/N`, `i < N`): o
        # `--done` daqui encerraria o banner compartilhado no meio.
        # Sessão delegada sem nada disso é consumidor antigo
        # (ultra-core 0.10.8/9 sem canal), que não fecha -- aí quem
        # fecha é este dono, como antes.
        if not _consumidor_fecha_banner():
            self._executar_progress(["--done"])
        # Posse confirmada: dono mandou o --done ou o consumidor
        # (canal/SEM_DONE) fecha no fim da rodada.
        _partida.confirmar_fechado()

    def reiniciar(self) -> None:
        """Descarta a sessão anterior e aguarda seu emissor encerrar."""
        with self._cond:
            thread = self._thread
            tarefa = self._tarefa
            self._fechando = True
            # Reiniciar não deve drenar a fila antiga. Se o fio
            # continuar vivo após o join, ele pode publicar telas
            # antigas na sessão que acabou de começar.
            self._planos.clear()
            self._pendente_exibicao = None
            self._acordar_locked()
            self._cond.notify_all()
        if tarefa is not None and not tarefa.done():
            try:
                loop_atual: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
            except RuntimeError:
                loop_atual = None
            if loop_atual is not None and loop_atual is self._loop:
                tarefa.cancel()
        if thread is not None:
            thread.join()
        with self._cond:
            self._thread = None
            self._tarefa = None
            self._loop = None
            self._acordar_evento = None
            self._planos = []
            self._plano_atual = 0
            self._item_atual = 1
            self._pos_evento = 0
            self._fechando = False
            self._interrompido = False
            self._pausado = False
            self._silenciado = False
            self._aberto = False
            self._fechado = False
            self._sessao = False
            self._fase_sessao = "carregando"
            self._inicio_sessao = 0.0
            self._tela_real_exibida = False
            self._anel_fecha_no_fim = False
            self._pendente_exibicao = None
            self._ultima_tela = ""
            self._ultima_exibicao = 0.0
            self.telas = []
            self.batidas = []
            self._anel_base, self._anel_total_base = _base_anel()
            self._anel_feito = self._anel_base
            self._anel_total = self._anel_total_base
            self._itens_sessao = 0
            self._terminais_exibidos = 0
            self._prefixo = _prefixo_sessao()


EMISSOR = Emissor()

# Acumulador da rodada: o resumo final é UM só, total da fila/lote.
_CONTAGEM = {"baixadas": 0, "existentes": 0, "falhas": 0, "completados": 0, "incompletos": 0}
_ITENS: list[dict[str, str]] = []


def reiniciar() -> None:
    """Zera emissor e acumulador p/ o comando atual."""
    EMISSOR.reiniciar()
    _CONTAGEM.update(baixadas=0, existentes=0, falhas=0, completados=0, incompletos=0)
    _ITENS.clear()


def _registrar_item(
    nome: str,
    estado: str,
    *,
    qualidade: str = "",
    aviso: str = "",
    erro: str = "",
    programa: str = "deezer",
    detalhe_estado: str = "",
) -> None:
    # Completado conta também como existente (total não duplica);
    # incompleto/corrompido é categoria própria, nunca sucesso.
    chave = {
        "baixada": "baixadas",
        "existente": "existentes",
        "existente completado": "existentes",
        "existente preservado": "existentes",
        "existente incompleto": "incompletos",
        "existente corrompido": "incompletos",
        "parcial": "incompletos",
        "falha": "falhas",
    }[estado]
    _CONTAGEM[chave] += 1
    if estado == "existente completado":
        _CONTAGEM["completados"] += 1
    _ITENS.append(
        {
            "nome": nome,
            "estado": estado,
            "qualidade_real": qualidade,
            "aviso": aviso,
            "erro": erro,
            "programa": programa,
            "detalhe_estado": detalhe_estado,
        }
    )


def registrar(resultados: list) -> None:
    from deezer_dl.api.models import titulo_com_versao
    from deezer_dl.downloads.downloader import artista_principal

    for resultado in resultados:
        # Resumo total: artista principal (sem feat., igual à pasta)
        # e título com a versão, diferenciando versões.
        titulo = titulo_com_versao(resultado.faixa.titulo, getattr(resultado.faixa, "versao", ""))
        nome = f"{artista_principal(resultado.faixa.artista)} — {titulo}".strip(" —") or resultado.faixa.id
        # Existente completado/incompleto/corrompido entra no
        # resumo total com nome e motivo, nunca sucesso silencioso.
        estado_existente = getattr(resultado, "estado", "") or ""
        if resultado.erro:
            estado = "falha"
        elif estado_existente in (
            "existente completado",
            "existente preservado",
            "existente incompleto",
            "existente corrompido",
            "parcial",
        ):
            estado = estado_existente
        elif resultado.pulada:
            estado = estado_existente or "existente"
        else:
            estado = estado_existente or "baixada"
        if estado not in (
            "baixada",
            "existente",
            "existente completado",
            "existente preservado",
            "existente incompleto",
            "existente corrompido",
            "parcial",
            "falha",
        ):
            estado = "existente" if resultado.pulada else "baixada"
        _registrar_item(
            nome,
            estado,
            qualidade=resultado.qualidade_real,
            aviso=getattr(resultado, "aviso", ""),
            erro=resultado.erro,
            detalhe_estado=getattr(resultado, "detalhe_estado", ""),
        )


def registrar_aviso(nome: str, aviso: str) -> None:
    """Nome + aviso no resumo total, sem contar como faixa baixada.

    P/ search/lucky/sync/import no Atalho: nada encontrado, órfã
    movida p/ ``_removidas/`` e já sincronizada aparecem com o nome
    no resumo, sem inflar baixadas/existentes/falhas.
    """
    if nome:
        _ITENS.append(
            {
                "nome": nome,
                "estado": "aviso",
                "qualidade_real": "",
                "aviso": aviso,
                "erro": "",
                "programa": "deezer",
                "detalhe_estado": "",
            }
        )


def registrar_falha(nome: str, erro: str, *, programa: str = "deezer") -> None:
    """Falha antes do plano (link/login/catálogo): entra no resumo.

    Sem isto, erro antes de qualquer faixa virava ``0 de 0`` com
    código de saída 1 -- falso vazio no Atalho.
    """
    _registrar_item(nome or "Download", "falha", erro=erro, programa=programa)


def registrar_externo(programa: str, itens: list[dict[str, str]]) -> None:
    """Itens de item delegado (qobuz/tidal) no mesmo resumo total."""
    sinonimos = {
        "baixada": "baixada",
        "nova": "baixada",
        "pronta": "baixada",
        "concluida": "baixada",
        "concluída": "baixada",
        "existente": "existente",
        "pulada": "existente",
        "ja_existia": "existente",
        "já existia": "existente",
        "existente completado": "existente completado",
        "completado": "existente completado",
        "existente preservado": "existente preservado",
        "preservado": "existente preservado",
        "existente incompleto": "existente incompleto",
        "incompleto": "existente incompleto",
        "parcial": "parcial",
        "existente corrompido": "existente corrompido",
        "corrompido": "existente corrompido",
        "falha": "falha",
        "faltou": "falha",
        "erro": "falha",
    }
    for item in itens:
        estado = sinonimos.get(str(item.get("estado", "falha")).strip().lower(), "falha")
        _registrar_item(
            item.get("nome") or programa,
            estado,
            qualidade=item.get("qualidade_real", ""),
            aviso=item.get("aviso", ""),
            erro=item.get("erro", ""),
            programa=programa,
            detalhe_estado=item.get("detalhe_estado", ""),
        )


def contagem_total() -> int:
    # Completados já estão em existentes: não somar de novo.
    return (
        _CONTAGEM["baixadas"]
        + _CONTAGEM["existentes"]
        + _CONTAGEM.get("incompletos", 0)
        + _CONTAGEM["falhas"]
    )


def resumo_texto() -> str:
    baixadas = _CONTAGEM["baixadas"]
    existentes = _CONTAGEM["existentes"]
    falhas = _CONTAGEM["falhas"]
    completados = _CONTAGEM.get("completados", 0)
    incompletos = _CONTAGEM.get("incompletos", 0)
    total = contagem_total()
    programas = {item.get("programa", "deezer") for item in _ITENS}
    rotulo = "Fila" if len(programas) > 1 or (programas and programas != {"deezer"}) else "Deezer"
    linha = f"{rotulo}: {baixadas} baixada(s), {existentes} existente(s)"
    if completados:
        linha += f", {completados} completado(s)"
    if incompletos:
        linha += f", {incompletos} incompleto(s)"
    linha += f", {falhas} falha(s) de {total}."
    linhas = [linha]
    rotulos = {
        "existente completado": "Completado",
        "existente preservado": "Preservado",
        "existente incompleto": "Incompleto",
        "existente corrompido": "Corrompido",
        "parcial": "Incompleto",
    }
    for item in _ITENS:
        nome = item["nome"]
        if rotulo == "Fila" and item.get("programa"):
            nome = f"{nome} ({item['programa']})"
        if item["estado"] == "falha":
            linhas.append(f"Falha: {nome} — {item['erro']}" if item["erro"] else f"Falha: {nome}")
        elif item["estado"] in rotulos:
            # Linha curta: o detalhe completo fica no JSON interno.
            detalhe = detalhe_estado_curto(item.get("detalhe_estado") or "", estado=item["estado"])
            detalhe = detalhe.removeprefix(rotulos[item["estado"]].lower()).strip(" ·")
            detalhe = detalhe or item.get("qualidade_real") or ""
            linhas.append(
                f"{rotulos[item['estado']]}: {nome} — {detalhe}"
                if detalhe
                else f"{rotulos[item['estado']]}: {nome}"
            )
        elif item["estado"] == "aviso":
            linhas.append(f"Aviso: {nome} — {item['aviso']}" if item.get("aviso") else f"Aviso: {nome}")
        elif item["estado"] == "existente":
            detalhe = f" ({item['qualidade_real']})" if item.get("qualidade_real") else ""
            linhas.append(f"Existente: {nome}{detalhe}")
        else:
            detalhe = f" ({item['qualidade_real']})" if item.get("qualidade_real") else ""
            linhas.append(f"Baixada: {nome}{detalhe}")
    # Motivo repetido agrega uma vez, nomes na ordem (núcleo #135).
    from collections import Counter

    from deezer_dl.downloads.qualidade import aviso_curto

    avisos_por_item = [
        (item, aviso_curto(item["aviso"], item.get("qualidade_real") or ""))
        for item in _ITENS
        if item.get("aviso") and item["estado"] not in ("falha", "aviso")
    ]
    contagem_avisos = Counter(aviso for _item, aviso in avisos_por_item)
    emitidos: set[str] = set()
    for item, aviso in avisos_por_item:
        nome = item["nome"]
        if rotulo == "Fila" and item.get("programa"):
            nome = f"{nome} ({item['programa']})"
        if contagem_avisos[aviso] >= 2:
            if aviso in emitidos:
                continue
            emitidos.add(aviso)
            nomes = ", ".join(outro["nome"] for outro, outro_aviso in avisos_por_item if outro_aviso == aviso)
            linhas.append(f"Aviso: {nomes} — {aviso}")
        else:
            linhas.append(f"Aviso: {nome} — {aviso}")
    return "\n".join(linhas)


def resumo_json() -> str:
    return json.dumps(
        {
            "programa": "deezer",
            "ok": _CONTAGEM["falhas"] == 0 and _CONTAGEM.get("incompletos", 0) == 0,
            "baixadas": _CONTAGEM["baixadas"],
            "existentes": _CONTAGEM["existentes"],
            "falhas": _CONTAGEM["falhas"],
            "completados": _CONTAGEM.get("completados", 0),
            "incompletos": _CONTAGEM.get("incompletos", 0),
            "total": contagem_total(),
            "itens": _ITENS,
            "nomes": [item["nome"] for item in _ITENS],
            "anel": {
                "feito": EMISSOR._anel_feito,
                "total": EMISSOR._anel_total,
            },
        },
        ensure_ascii=False,
    )
