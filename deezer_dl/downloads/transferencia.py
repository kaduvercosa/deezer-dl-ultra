"""Transferência HTTP controlada do download (áudio, prévia e capa).

Antes, o stream completo baixava com ``timeout=120`` escalar (120 s
para cada fase, inclusive leitura), sem retry, sem progresso e sem
conferir o tamanho entregue: servidor que aceita e pinga 1 byte a
cada 119 s travava a faixa para sempre na tela "Baixando", um 503
transitório derrubava a faixa na primeira tentativa e um corpo
parcial podia ser aceito como completo. Mesmo controle profissional
dos irmãos (qobuz: timeout 60/connect 10, retry com retomada Range e
progresso por callback; tidal: retry com backoff respeitando
``Retry-After``), adaptado ao stream cifrado do Deezer:

- timeout por fase: conectar 10 s, ler (sem nenhum byte) 20 s,
  pool 10 s -- stall sem dados morre em 20 s, não em 120 s;
- janela de progresso: menos de 16 KiB em 30 s é pingando, não
  download lento legítimo (que passa de sobra); aborta e retoma.
  Com ``--limit-rate`` baixo a janela acompanha o limite pedido;
- prazo total generoso (30 min no stream) só como teto de sanidade,
  sem matar conexão lenta de verdade;
- retry limitado (4 tentativas) com backoff exponencial + jitter,
  respeitando ``Retry-After`` (teto de 60 s), só em falha
  transitória: timeout/rede, corpo interrompido/incompleto, 408,
  425, 429 e 5xx. 4xx definitivo não repete;
- retomada por ``Range`` dentro da mesma chamada, validada por
  ``Content-Range``/total/``If-Range``: servidor que ignora o Range
  (200) reinicia do zero com o corpo que mandou, total divergente
  descarta o parcial. Parcial nunca vira arquivo final nem é
  reaproveitado entre chamadas (outra qualidade/formato emendaria
  conteúdo diferente no mesmo nome);
- URL assinada expirada (401/403/410) pode ser renovada pelo
  chamador entre tentativas; se o conteúdo renovado for outro
  (formato/faixa mudou), o parcial é descartado;
- progresso real por callback (bytes, total, velocidade, ETA,
  tentativa), no máximo a cada 0,5 s, incluindo a espera entre
  tentativas -- a tela nunca fica muda sem motivo;
- cancelamento cooperativo por ``threading.Event`` conferido entre
  blocos e durante as esperas: Ctrl+C não espera o timeout de
  leitura nem deixa parcial fingindo pronto;
- erro final classificado e conciso, sem URL/assinatura.

O módulo não imprime nada: quem chama traduz o progresso para a
superfície dele (linha viva do terminal, Atalho, JSON).
"""

from __future__ import annotations

import asyncio
import email.utils
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from deezer_dl.nucleo.exceptions import DeezerUltraError

__all__ = [
    "ErroTransferencia",
    "PoliticaTransferencia",
    "ProgressoTransferencia",
    "TransferenciaCancelada",
    "baixar_url_controlado",
    "baixar_url_controlado_async",
    "formatar_bytes",
    "formatar_progresso",
    "retry_after_segundos",
]

# Capa é extra pequeno e nunca pode parecer travamento: a busca
# Apple tem teto total próprio (cada consulta do núcleo leva até
# 8 s e são várias em sequência -- sem teto, somavam minutos na
# tela "Capa: Apple"), vencido ele cai para a capa Deezer. 30 s
# de busca, igual à espera do qobuz (15 s era pouco p/ achar a
# capa certa, Eduardo 2026-12-28); transferência 30 s e espera
# do lote 60 s, sem copiar a ausência de teto do qobuz.
PRAZO_BUSCA_CAPA_APPLE_S = 30.0
PRAZO_TRANSFERENCIA_CAPA_S = 30.0
PRAZO_ESPERA_CAPA_S = 60.0
# Capa primeiro: o áudio só larga depois de a capa resolver, mas
# capa demorada não trava o lote -- vencidos 30 s (igual qobuz,
# com aviso único), o áudio começa e a busca segue em paralelo
# até o teto de espera do lote; capa tardia é anunciada no fecho.
PRAZO_CAPA_ANTES_AUDIO_S = 30.0

_STATUS_RETENTAVEIS = frozenset({408, 425, 429, 500, 502, 503, 504})
_STATUS_RENOVAR_URL = frozenset({401, 403, 410})
_CONTENT_RANGE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)


@dataclass(frozen=True)
class PoliticaTransferencia:
    """Limites de uma transferência; os padrões são os do stream."""

    tentativas: int = 4
    timeout_conectar: float = 10.0
    timeout_leitura: float = 20.0  # sem nenhum byte = stall
    timeout_pool: float = 10.0
    janela_stall_s: float = 30.0
    minimo_janela_bytes: int = 16 * 1024  # abaixo disso em 30 s é pingando
    prazo_total_s: float = 3600.0  # teto de sanidade, não mata lento legítimo
    espera_base_s: float = 0.5
    espera_teto_s: float = 8.0
    retry_after_teto_s: float = 60.0
    intervalo_progresso_s: float = 0.5

    def timeout_httpx(self) -> httpx.Timeout:
        return httpx.Timeout(
            self.timeout_leitura,
            connect=self.timeout_conectar,
            read=self.timeout_leitura,
            write=self.timeout_conectar,
            pool=self.timeout_pool,
        )


@dataclass(frozen=True)
class ProgressoTransferencia:
    baixados: int
    total: int | None  # None = servidor não declarou o tamanho
    velocidade_bps: float
    eta_s: float | None
    tentativa: int
    total_tentativas: int
    estado: str = "baixando"  # baixando | aguardando | concluido | falhou
    motivo: str = ""  # conciso, sem URL (ex.: "HTTP 429")
    # Sinal estruturado da tentativa que acabou de falhar (categoria
    # estável: limite/sem_dados/sem_resposta/...), p/ o limitador
    # adaptativo aprender mesmo quando a retentativa recupera --
    # sem depender do texto do motivo. Vazio = sem falha agora.
    falha: str = ""
    status_http: int | None = None

    @property
    def fracao(self) -> float | None:
        if not self.total:
            return None
        return min(1.0, self.baixados / self.total)


class ErroTransferencia(DeezerUltraError):
    """Falha classificada da transferência (categoria estável p/ a tela)."""

    def __init__(
        self,
        mensagem: str,
        *,
        categoria: str,
        tentativas: int = 1,
        baixados: int = 0,
        total: int | None = None,
    ) -> None:
        super().__init__(mensagem)
        self.categoria = categoria
        self.tentativas = tentativas
        self.baixados = baixados
        self.total = total


class TransferenciaCancelada(ErroTransferencia):
    """Cancelamento pedido (Ctrl+C): não é falha do servidor nem retry."""


def formatar_bytes(valor: float) -> str:
    """``12,3 MiB`` / ``512 KiB`` / ``900 B`` (pt-BR, conciso)."""
    if valor >= 1024 * 1024:
        return f"{valor / (1024 * 1024):.1f} MiB".replace(".", ",")
    if valor >= 1024:
        return f"{valor / 1024:.0f} KiB"
    return f"{int(valor)} B"


def formatar_progresso(progresso: ProgressoTransferencia) -> str:
    """Uma linha curta: ``12,3/30,0 MiB · 41% · 2,1 MiB/s · restam ~8s``."""
    if progresso.total:
        partes = [f"{formatar_bytes(progresso.baixados)}/{formatar_bytes(progresso.total)}"]
        partes.append(f"{(progresso.fracao or 0) * 100:.0f}%")
    else:
        partes = [formatar_bytes(progresso.baixados)]
    if progresso.velocidade_bps > 0:
        partes.append(f"{formatar_bytes(progresso.velocidade_bps)}/s")
    if progresso.eta_s is not None and progresso.estado == "baixando":
        partes.append(f"restam ~{max(1, round(progresso.eta_s))}s")
    if progresso.tentativa > 1:
        partes.append(f"tentativa {progresso.tentativa}/{progresso.total_tentativas}")
    if progresso.motivo:
        partes.append(progresso.motivo)
    return " · ".join(partes)


class _FalhaTentativa(Exception):
    """Interno: esta tentativa falhou; ``retentavel`` decide o retry."""

    def __init__(
        self,
        categoria: str,
        motivo: str,
        *,
        retentavel: bool = True,
        retry_after: float | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(motivo)
        self.categoria = categoria
        self.motivo = motivo
        self.retentavel = retentavel
        self.retry_after = retry_after
        self.status = status


def retry_after_segundos(headers: httpx.Headers, teto: float) -> float | None:
    """``Retry-After`` em segundos ou data HTTP, limitado ao teto."""
    bruto = (headers.get("retry-after") or "").strip()
    if not bruto:
        return None
    try:
        return min(teto, max(0.0, float(bruto)))
    except ValueError:
        pass
    try:
        instante = email.utils.parsedate_to_datetime(bruto).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None
    return min(teto, max(0.0, instante - time.time()))


def _inteiro_header(headers: httpx.Headers, nome: str) -> int | None:
    bruto = (headers.get(nome) or "").strip()
    if not bruto:
        return None
    try:
        valor = int(bruto)
    except ValueError:
        return None
    return valor if valor >= 0 else None


def baixar_url_controlado(
    cliente: httpx.Client,
    url: str,
    *,
    limite_bytes: int,
    politica: PoliticaTransferencia | None = None,
    progresso: Callable[[ProgressoTransferencia], None] | None = None,
    cancelar: threading.Event | None = None,
    limite_taxa_bytes: int = 0,
    renovar_url: Callable[[int, str], tuple[str, str] | None] | None = None,
    chave_conteudo_inicial: str = "",
    headers_extra: dict[str, str] | None = None,
    range_inicial: bool = False,
    ao_responder: Callable[[dict[str, str]], None] | None = None,
    relogio: Callable[[], float] = time.monotonic,
    dormir: Callable[[float], None] = time.sleep,
    sorteio: Callable[[float, float], float] = random.uniform,
) -> bytes:
    """Baixa ``url`` inteira com timeout/stall/retry/Range/progresso.

    ``renovar_url(tentativa, categoria)`` é chamado antes de cada
    tentativa seguinte e pode devolver ``(url_nova, chave_conteudo)``:
    chave diferente da atual descarta o parcial (conteúdo mudou).
    ``ao_responder(headers)`` recebe os headers de cada resposta
    aceita (o chamador sanitiza). Devolve os bytes completos e
    conferidos contra o tamanho declarado, ou levanta
    :class:`ErroTransferencia` classificado.
    """
    pol = politica or PoliticaTransferencia()
    tentativas_max = max(1, int(pol.tentativas))
    inicio = relogio()
    buffer = bytearray()
    total: int | None = None
    etag = ""
    codificado = False  # content-encoding != identity: sem Range/total confiável
    chave_conteudo = chave_conteudo_inicial
    url_atual = url
    ultimo_progresso = 0.0
    # Janela móvel (instante, bytes acumulados) p/ velocidade e stall.
    janela: deque[tuple[float, int]] = deque()

    def decorrido() -> float:
        return relogio() - inicio

    def velocidade() -> float:
        if len(janela) < 2:
            return 0.0
        t0, b0 = janela[0]
        t1, b1 = janela[-1]
        return (b1 - b0) / (t1 - t0) if t1 > t0 else 0.0

    def emitir(
        tentativa: int,
        estado: str = "baixando",
        motivo: str = "",
        *,
        forcar: bool = False,
        falha: str = "",
        status_http: int | None = None,
    ) -> None:
        nonlocal ultimo_progresso
        if progresso is None:
            return
        agora = relogio()
        if not forcar and agora - ultimo_progresso < pol.intervalo_progresso_s:
            return
        ultimo_progresso = agora
        vel = velocidade()
        eta = (total - len(buffer)) / vel if total and vel > 0 and len(buffer) < total else None
        try:
            progresso(
                ProgressoTransferencia(
                    baixados=len(buffer),
                    total=total,
                    velocidade_bps=vel,
                    eta_s=eta,
                    tentativa=tentativa,
                    total_tentativas=tentativas_max,
                    estado=estado,
                    motivo=motivo,
                    falha=falha,
                    status_http=status_http,
                )
            )
        except Exception:
            pass  # progresso é exibição: nunca derruba o download

    def conferir_cancelamento(tentativa: int) -> None:
        if cancelar is not None and cancelar.is_set():
            raise TransferenciaCancelada(
                "download cancelado; nada foi gravado nesta faixa",
                categoria="cancelado",
                tentativas=tentativa,
                baixados=len(buffer),
                total=total,
            )

    def conferir_prazo(tentativa: int) -> None:
        if decorrido() > pol.prazo_total_s:
            raise ErroTransferencia(
                f"download excedeu o prazo total de {pol.prazo_total_s / 60:.0f} min "
                f"({formatar_bytes(len(buffer))}"
                + (f" de {formatar_bytes(total)}" if total else "")
                + "); nada foi gravado nesta faixa",
                categoria="prazo",
                tentativas=tentativa,
                baixados=len(buffer),
                total=total,
            )

    def dormir_controlado(segundos: float, tentativa: int) -> None:
        # Fatias curtas: cancelamento/prazo não esperam a espera inteira.
        restante = max(0.0, segundos)
        while restante > 0:
            conferir_cancelamento(tentativa)
            fatia = min(restante, 0.25)
            dormir(fatia)
            restante -= fatia
        conferir_cancelamento(tentativa)

    def _ler_total() -> int | None:
        return total

    def _definir_total(valor: int | None) -> None:
        nonlocal total
        total = valor

    def _definir_etag(valor: str) -> None:
        nonlocal etag
        etag = valor

    def _definir_codificado(valor: bool) -> None:
        nonlocal codificado
        codificado = valor

    def _conferir(tentativa: int) -> None:
        conferir_cancelamento(tentativa)
        conferir_prazo(tentativa)

    def _emissor(tentativa: int) -> Callable[..., None]:
        def _emitir(estado: str = "baixando", motivo: str = "", forcar: bool = False) -> None:
            emitir(tentativa, estado, motivo, forcar=forcar)

        return _emitir

    def _conferidor(tentativa: int) -> Callable[[], None]:
        def _conferir_tentativa() -> None:
            _conferir(tentativa)

        return _conferir_tentativa

    ultima_falha: _FalhaTentativa | None = None
    for tentativa in range(1, tentativas_max + 1):
        conferir_cancelamento(tentativa)
        conferir_prazo(tentativa)
        if tentativa > 1 and renovar_url is not None and ultima_falha is not None:
            renovada = renovar_url(tentativa, ultima_falha.categoria)
            if renovada is not None:
                url_nova, chave_nova = renovada
                if url_nova:
                    url_atual = url_nova
                if chave_nova != chave_conteudo:
                    # Conteúdo renovado é outro (formato/faixa): emendar
                    # o parcial antigo corromperia o arquivo.
                    buffer.clear()
                    total = None
                    etag = ""
                    janela.clear()
                chave_conteudo = chave_nova
        try:
            emitir(tentativa, "aguardando", "conectando", forcar=True)
            _tentativa(
                cliente,
                url_atual,
                pol=pol,
                limite_bytes=limite_bytes,
                buffer=buffer,
                estado_total=_ler_total,
                definir_total=_definir_total,
                etag=etag,
                definir_etag=_definir_etag,
                codificado=codificado,
                definir_codificado=_definir_codificado,
                janela=janela,
                inicio=inicio,
                relogio=relogio,
                limite_taxa_bytes=limite_taxa_bytes,
                headers_extra=headers_extra,
                range_inicial=range_inicial,
                ao_responder=ao_responder,
                emitir=_emissor(tentativa),
                conferir=_conferidor(tentativa),
                dormir=dormir_controlado,
                tentativa=tentativa,
            )
        except _FalhaTentativa as falha:
            ultima_falha = falha
            if not falha.retentavel or tentativa >= tentativas_max:
                # Falha definitiva também é sinal imediato (estado
                # ``falhou``): quem orquestra corta o adaptativo sem
                # esperar a exceção subir a pilha inteira.
                emitir(
                    tentativa,
                    "falhou",
                    falha.motivo,
                    forcar=True,
                    falha=falha.categoria,
                    status_http=falha.status,
                )
                raise ErroTransferencia(
                    _mensagem_final(falha, tentativa, len(buffer), total),
                    categoria=falha.categoria,
                    tentativas=tentativa,
                    baixados=len(buffer),
                    total=total,
                ) from None
            espera = falha.retry_after
            if espera is None:
                base = min(pol.espera_teto_s, pol.espera_base_s * (2 ** (tentativa - 1)))
                espera = base + sorteio(0.0, base * 0.2)
            # A espera nunca empurra além do prazo total.
            espera = max(0.0, min(espera, pol.prazo_total_s - decorrido()))
            emitir(
                tentativa + 1,
                "aguardando",
                f"{falha.motivo} · nova tentativa em {espera:.0f}s",
                forcar=True,
                falha=falha.categoria,
                status_http=falha.status,
            )
            dormir_controlado(espera, tentativa)
            continue
        emitir(tentativa, "concluido", forcar=True)
        return bytes(buffer)

    # Inalcançável (o laço sempre retorna ou levanta), p/ o tipador.
    raise ErroTransferencia(
        "download falhou sem motivo registrado",
        categoria="rede",
        tentativas=tentativas_max,
        baixados=len(buffer),
        total=total,
    )


def _mensagem_final(falha: _FalhaTentativa, tentativas: int, baixados: int, total: int | None) -> str:
    onde = formatar_bytes(baixados) + (f" de {formatar_bytes(total)}" if total else "")
    if tentativas > 1:
        return (
            f"download falhou [{falha.categoria}]: {falha.motivo} "
            f"({onde}, {tentativas} tentativas); nada foi gravado nesta faixa"
        )
    return f"download falhou [{falha.categoria}]: {falha.motivo} ({onde}); nada foi gravado nesta faixa"


def _tentativa(
    cliente: httpx.Client,
    url: str,
    *,
    pol: PoliticaTransferencia,
    limite_bytes: int,
    buffer: bytearray,
    estado_total: Callable[[], int | None],
    definir_total: Callable[[int | None], None],
    etag: str,
    definir_etag: Callable[[str], None],
    codificado: bool,
    definir_codificado: Callable[[bool], None],
    janela: deque[tuple[float, int]],
    inicio: float,
    relogio: Callable[[], float],
    limite_taxa_bytes: int,
    headers_extra: dict[str, str] | None,
    range_inicial: bool,
    ao_responder: Callable[[dict[str, str]], None] | None,
    emitir: Callable[..., None],
    conferir: Callable[[], None],
    dormir: Callable[[float, int], None],
    tentativa: int,
) -> None:
    """Uma tentativa: GET (com Range se há parcial) até completar."""
    # Identity: Range/total valem sobre os bytes que guardamos.
    # headers_extra: identidade do pedido (UA/Accept do app web
    # no CDN); nunca credencial/URL assinada.
    headers: dict[str, str] = {"Accept-Encoding": "identity", **(headers_extra or {})}
    _ultimo_status = [0]
    if codificado and buffer:
        # Resposta anterior veio codificada apesar do pedido: o
        # parcial é decodificado e Range emendaria representação
        # codificada -- recomeça limpo.
        buffer.clear()
        definir_total(None)
        definir_etag("")
        janela.clear()
    retomando = len(buffer) > 0
    if retomando:
        headers["Range"] = f"bytes={len(buffer)}-"
        if etag:
            headers["If-Range"] = etag
    elif range_inicial:
        # Mesmo pedido do player oficial: Range desde o início
        # (206 com Content-Range prova total; 200 também vale).
        headers["Range"] = "bytes=0-"
    try:
        with cliente.stream("GET", url, headers=headers, timeout=pol.timeout_httpx()) as resposta:
            status = resposta.status_code
            _ultimo_status[0] = status
            if status in _STATUS_RETENTAVEIS:
                raise _FalhaTentativa(
                    "limite" if status == 429 else "servidor",
                    f"HTTP {status}",
                    retry_after=retry_after_segundos(resposta.headers, pol.retry_after_teto_s),
                    status=status,
                )
            if status == 416 and retomando:
                # Content-Range: bytes */TOTAL prova o tamanho: igual
                # ao buffer = completo confirmado; maior = falta
                # trecho (retoma dele); menor = parcial inválido.
                faixa_416 = re.search(
                    r"bytes\s+\*/(\d+)", resposta.headers.get("content-range", ""), re.IGNORECASE
                )
                total_416 = int(faixa_416.group(1)) if faixa_416 else estado_total()
                conhecido = estado_total()
                if total_416 is not None and len(buffer) == total_416 and conhecido in (None, total_416):
                    definir_total(total_416)
                    return  # completo provado, não inferido
                # Total divergente do conhecido: os bytes são prefixo
                # de outra versão. Falta trecho mas o servidor recusou
                # este Range: repetir o mesmo pedido não avança. Nos
                # dois casos descarta e recomeça sem Range.
                buffer.clear()
                definir_total(None)
                definir_etag("")
                janela.clear()
                raise _FalhaTentativa("interrompido", "retomada recusada (HTTP 416), recomeçando")
            if status >= 400:
                raise _FalhaTentativa(
                    "acesso" if status < 500 else "servidor",
                    f"HTTP {status}",
                    retentavel=status in _STATUS_RENOVAR_URL,
                    status=status,
                )
            if status not in (200, 206):
                raise _FalhaTentativa("servidor", f"HTTP {status} inesperado", status=status)

            total = estado_total()
            if status == 206:
                faixa = _CONTENT_RANGE.search(resposta.headers.get("content-range", ""))
                if faixa is None or int(faixa.group(1)) != len(buffer):
                    # Retomada não confere: descartar e recomeçar limpo.
                    buffer.clear()
                    definir_total(None)
                    definir_etag("")
                    janela.clear()
                    raise _FalhaTentativa("interrompido", "retomada não conferiu (Content-Range)")
                total_resposta = None if faixa.group(3) == "*" else int(faixa.group(3))
                if total is not None and total_resposta is not None and total_resposta != total:
                    buffer.clear()
                    definir_total(None)
                    definir_etag("")
                    janela.clear()
                    raise _FalhaTentativa("interrompido", "tamanho mudou na retomada, recomeçando")
                if total_resposta is not None:
                    total = total_resposta
                # Content-Range com total "*": o content-length é só
                # do trecho e NÃO prova o fim do arquivo (review
                # devin PR #22). Total segue desconhecido e, ao fim
                # do trecho, a próxima tentativa confirma com Range
                # do novo offset (416 com */total prova o fim).
            else:
                # 200: corpo inteiro (Range ignorado reinicia do zero).
                if retomando:
                    buffer.clear()
                    janela.clear()
                total = _inteiro_header(resposta.headers, "content-length")
            if total is not None and total > limite_bytes:
                raise _FalhaTentativa(
                    "tamanho",
                    f"arquivo excede o limite de {limite_bytes // (1024 * 1024)} MiB",
                    retentavel=False,
                )
            codificacao = (resposta.headers.get("content-encoding") or "identity").strip().lower()
            definir_codificado(codificacao not in ("", "identity"))
            if codificacao not in ("", "identity"):
                total = None  # content-length é do corpo codificado
            definir_total(total)
            definir_etag((resposta.headers.get("etag") or "").strip())
            # Janela de ritmo é desta tentativa: amostras da conexão
            # anterior (parada + espera) abortavam retomada saudável
            # no primeiro bloco (review devin PR #22).
            janela.clear()
            if ao_responder is not None:
                ao_responder(dict(resposta.headers))
            emitir("baixando", "retomando" if retomando and status == 206 else "", True)

            minimo_janela = pol.minimo_janela_bytes
            if limite_taxa_bytes:
                # Quem pediu taxa baixa não é "pingando": a janela
                # acompanha metade do ritmo pedido.
                minimo_janela = min(minimo_janela, max(1, int(limite_taxa_bytes * pol.janela_stall_s * 0.5)))
            bytes_no_inicio = len(buffer)
            inicio_tentativa = relogio()
            primeiro_bloco: tuple[float, int] | None = None
            # Sem chunk_size: o httpx entrega conforme chega da rede.
            # Com tamanho fixo ele segura até encher o bloco -- stall
            # e progresso só enxergavam de 64 em 64 KiB, e os bytes
            # já recebidos se perdiam se a conexão caísse no meio.
            for bloco in resposta.iter_bytes():
                conferir()
                if not bloco:
                    continue
                buffer.extend(bloco)
                if len(buffer) > limite_bytes:
                    raise _FalhaTentativa(
                        "tamanho",
                        f"arquivo excede o limite de {limite_bytes // (1024 * 1024)} MiB",
                        retentavel=False,
                    )
                agora = relogio()
                if primeiro_bloco is None:
                    primeiro_bloco = (agora, len(buffer))
                janela.append((agora, len(buffer)))
                # Mantém um âncora antes da janela p/ medir o ritmo.
                while len(janela) > 2 and janela[1][0] <= agora - pol.janela_stall_s:
                    janela.popleft()
                if agora - inicio >= pol.janela_stall_s and len(janela) >= 2:
                    t0, b0 = janela[0]
                    if agora - t0 >= pol.janela_stall_s and len(buffer) - b0 < minimo_janela:
                        raise _FalhaTentativa(
                            "sem_dados",
                            f"servidor pingando ({formatar_bytes(len(buffer) - b0)} "
                            f"em {pol.janela_stall_s:.0f}s)",
                        )
                if primeiro_bloco is not None:
                    # Ritmo médio desde o primeiro bloco: pega o
                    # pingando desde o começo mesmo com a janela
                    # móvel ainda curta (blocos pequenos e raros).
                    t_primeiro, b_primeiro = primeiro_bloco
                    decorrido_blocos = agora - t_primeiro
                    if (
                        decorrido_blocos >= pol.janela_stall_s
                        and (len(buffer) - b_primeiro) / decorrido_blocos < minimo_janela / pol.janela_stall_s
                    ):
                        raise _FalhaTentativa(
                            "sem_dados",
                            f"servidor pingando ({formatar_bytes(len(buffer) - b_primeiro)} "
                            f"em {decorrido_blocos:.0f}s)",
                        )
                emitir()
                if limite_taxa_bytes:
                    esperado = (len(buffer) - bytes_no_inicio) / limite_taxa_bytes
                    decorrido_tentativa = agora - inicio_tentativa
                    if esperado > decorrido_tentativa:
                        dormir(esperado - decorrido_tentativa, tentativa)
    except _FalhaTentativa:
        raise
    except httpx.TimeoutException as exc:
        raise _FalhaTentativa(
            "sem_resposta",
            f"sem resposta do servidor ({type(exc).__name__})",
        ) from exc
    except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.ProxyError) as exc:
        raise _FalhaTentativa(
            "interrompido",
            f"conexão interrompida ({type(exc).__name__})",
        ) from exc
    except httpx.HTTPError as exc:
        raise _FalhaTentativa(
            "rede",
            f"falha de rede ({type(exc).__name__})",
            retentavel=False,
        ) from exc

    total = estado_total()
    if total is None and _ultimo_status[0] == 206:
        raise _FalhaTentativa("interrompido", "trecho retomado sem tamanho total; confirmando o fim")
    if total is not None and len(buffer) < total:
        # Corpo terminou antes do declarado: incompleto retoma, nunca
        # é aceito como completo (o parcial de 10/1000 bytes passava).
        raise _FalhaTentativa("interrompido", "corpo terminou antes do tamanho declarado")
    if total is not None and len(buffer) > total:
        raise _FalhaTentativa(
            "tamanho",
            f"corpo maior que o declarado ({formatar_bytes(len(buffer))} de {formatar_bytes(total)})",
            retentavel=False,
        )
    if not buffer:
        raise _FalhaTentativa("interrompido", "resposta vazia do servidor")


async def baixar_url_controlado_async(
    cliente: httpx.AsyncClient,
    url: str,
    *,
    limite_bytes: int,
    politica: PoliticaTransferencia | None = None,
    progresso: Callable[[ProgressoTransferencia], None] | None = None,
    cancelar: threading.Event | asyncio.Event | None = None,
    limite_taxa_bytes: int = 0,
    renovar_url: Callable[[int, str], Any] | None = None,
    chave_conteudo_inicial: str = "",
    headers_extra: dict[str, str] | None = None,
    range_inicial: bool = False,
    ao_responder: Callable[[dict[str, str]], None] | None = None,
    relogio: Callable[[], float] = time.monotonic,
    dormir: Callable[[float], Any] | None = None,
    sorteio: Callable[[float, float], float] = random.uniform,
) -> bytes:
    """Versão async: baixa ``url`` inteira com timeout/stall/retry/Range/progresso.

    ``renovar_url(tentativa, categoria)`` é chamado antes de cada
    tentativa seguinte e pode devolver ``(url_nova, chave_conteudo)``:
    chave diferente da atual descarta o parcial (conteúdo mudou).
    ``ao_responder(headers)`` recebe os headers de cada resposta
    aceita (o chamador sanitiza). Devolve os bytes completos e
    conferidos contra o tamanho declarado, ou levanta
    :class:`ErroTransferencia` classificado.
    """
    pol = politica or PoliticaTransferencia()
    tentativas_max = max(1, int(pol.tentativas))
    inicio = relogio()
    buffer = bytearray()
    total: int | None = None
    etag = ""
    codificado = False  # content-encoding != identity: sem Range/total confiável
    chave_conteudo = chave_conteudo_inicial
    url_atual = url
    ultimo_progresso = 0.0
    # Janela móvel (instante, bytes acumulados) p/ velocidade e stall.
    janela: deque[tuple[float, int]] = deque()

    def decorrido() -> float:
        return relogio() - inicio

    def velocidade() -> float:
        if len(janela) < 2:
            return 0.0
        t0, b0 = janela[0]
        t1, b1 = janela[-1]
        return (b1 - b0) / (t1 - t0) if t1 > t0 else 0.0

    def emitir(
        tentativa: int,
        estado: str = "baixando",
        motivo: str = "",
        *,
        forcar: bool = False,
        falha: str = "",
        status_http: int | None = None,
    ) -> None:
        nonlocal ultimo_progresso
        if progresso is None:
            return
        agora = relogio()
        if not forcar and agora - ultimo_progresso < pol.intervalo_progresso_s:
            return
        ultimo_progresso = agora
        vel = velocidade()
        eta = (total - len(buffer)) / vel if total and vel > 0 and len(buffer) < total else None
        try:
            progresso(
                ProgressoTransferencia(
                    baixados=len(buffer),
                    total=total,
                    velocidade_bps=vel,
                    eta_s=eta,
                    tentativa=tentativa,
                    total_tentativas=tentativas_max,
                    estado=estado,
                    motivo=motivo,
                    falha=falha,
                    status_http=status_http,
                )
            )
        except Exception:
            pass  # progresso é exibição: nunca derruba o download

    def conferir_cancelamento(tentativa: int) -> None:
        if cancelar is not None and cancelar.is_set():
            raise TransferenciaCancelada(
                "download cancelado; nada foi gravado nesta faixa",
                categoria="cancelado",
                tentativas=tentativa,
                baixados=len(buffer),
                total=total,
            )

    def conferir_prazo(tentativa: int) -> None:
        if decorrido() > pol.prazo_total_s:
            raise ErroTransferencia(
                f"download excedeu o prazo total de {pol.prazo_total_s / 60:.0f} min "
                f"({formatar_bytes(len(buffer))}"
                + (f" de {formatar_bytes(total)}" if total else "")
                + "); nada foi gravado nesta faixa",
                categoria="prazo",
                tentativas=tentativa,
                baixados=len(buffer),
                total=total,
            )

    async def dormir_controlado(segundos: float, tentativa: int) -> None:
        # Fatias curtas: cancelamento/prazo não esperam a espera inteira.
        restante = max(0.0, segundos)
        while restante > 0:
            conferir_cancelamento(tentativa)
            fatia = min(restante, 0.25)
            await (dormir(fatia) if dormir is not None else asyncio.sleep(fatia))
            restante -= fatia
        conferir_cancelamento(tentativa)

    def _ler_total() -> int | None:
        return total

    def _definir_total(valor: int | None) -> None:
        nonlocal total
        total = valor

    def _definir_etag(valor: str) -> None:
        nonlocal etag
        etag = valor

    def _definir_codificado(valor: bool) -> None:
        nonlocal codificado
        codificado = valor

    def _conferir(tentativa: int) -> None:
        conferir_cancelamento(tentativa)
        conferir_prazo(tentativa)

    def _emissor(tentativa: int) -> Callable[..., None]:
        def _emitir(estado: str = "baixando", motivo: str = "", forcar: bool = False) -> None:
            emitir(tentativa, estado, motivo, forcar=forcar)

        return _emitir

    def _conferidor(tentativa: int) -> Callable[[], None]:
        def _conferir_tentativa() -> None:
            _conferir(tentativa)

        return _conferir_tentativa

    ultima_falha: _FalhaTentativa | None = None
    for tentativa in range(1, tentativas_max + 1):
        conferir_cancelamento(tentativa)
        conferir_prazo(tentativa)
        if tentativa > 1 and renovar_url is not None and ultima_falha is not None:
            renovada = renovar_url(tentativa, ultima_falha.categoria)
            if asyncio.iscoroutine(renovada):
                renovada = await renovada
            if renovada is not None:
                url_nova, chave_nova = renovada
                if url_nova:
                    url_atual = url_nova
                if chave_nova != chave_conteudo:
                    # Conteúdo renovado é outro (formato/faixa): emendar
                    # o parcial antigo corromperia o arquivo.
                    buffer.clear()
                    total = None
                    etag = ""
                    janela.clear()
                chave_conteudo = chave_nova
        try:
            emitir(tentativa, "aguardando", "conectando", forcar=True)
            await _tentativa_async(
                cliente,
                url_atual,
                pol=pol,
                limite_bytes=limite_bytes,
                buffer=buffer,
                estado_total=_ler_total,
                definir_total=_definir_total,
                etag=etag,
                definir_etag=_definir_etag,
                codificado=codificado,
                definir_codificado=_definir_codificado,
                janela=janela,
                inicio=inicio,
                relogio=relogio,
                limite_taxa_bytes=limite_taxa_bytes,
                headers_extra=headers_extra,
                range_inicial=range_inicial,
                ao_responder=ao_responder,
                emitir=_emissor(tentativa),
                conferir=_conferidor(tentativa),
                dormir=dormir_controlado,
                tentativa=tentativa,
            )
        except _FalhaTentativa as falha:
            ultima_falha = falha
            if not falha.retentavel or tentativa >= tentativas_max:
                # Falha definitiva também é sinal imediato (estado
                # ``falhou``): quem orquestra corta o adaptativo sem
                # esperar a exceção subir a pilha inteira.
                emitir(
                    tentativa,
                    "falhou",
                    falha.motivo,
                    forcar=True,
                    falha=falha.categoria,
                    status_http=falha.status,
                )
                raise ErroTransferencia(
                    _mensagem_final(falha, tentativa, len(buffer), total),
                    categoria=falha.categoria,
                    tentativas=tentativa,
                    baixados=len(buffer),
                    total=total,
                ) from None
            espera = falha.retry_after
            if espera is None:
                base = min(pol.espera_teto_s, pol.espera_base_s * (2 ** (tentativa - 1)))
                espera = base + sorteio(0.0, base * 0.2)
            # A espera nunca empurra além do prazo total.
            espera = max(0.0, min(espera, pol.prazo_total_s - decorrido()))
            emitir(
                tentativa + 1,
                "aguardando",
                f"{falha.motivo} · nova tentativa em {espera:.0f}s",
                forcar=True,
                falha=falha.categoria,
                status_http=falha.status,
            )
            await dormir_controlado(espera, tentativa)
            continue
        emitir(tentativa, "concluido", forcar=True)
        return bytes(buffer)

    # Inalcançável (o laço sempre retorna ou levanta), p/ o tipador.
    raise ErroTransferencia(
        "download falhou sem motivo registrado",
        categoria="rede",
        tentativas=tentativas_max,
        baixados=len(buffer),
        total=total,
    )


async def _tentativa_async(
    cliente: httpx.AsyncClient,
    url: str,
    *,
    pol: PoliticaTransferencia,
    limite_bytes: int,
    buffer: bytearray,
    estado_total: Callable[[], int | None],
    definir_total: Callable[[int | None], None],
    etag: str,
    definir_etag: Callable[[str], None],
    codificado: bool,
    definir_codificado: Callable[[bool], None],
    janela: deque[tuple[float, int]],
    inicio: float,
    relogio: Callable[[], float],
    limite_taxa_bytes: int,
    headers_extra: dict[str, str] | None,
    range_inicial: bool,
    ao_responder: Callable[[dict[str, str]], None] | None,
    emitir: Callable[..., None],
    conferir: Callable[[], None],
    dormir: Callable[[float, int], Any],
    tentativa: int,
) -> None:
    """Uma tentativa: GET (com Range se há parcial) até completar."""
    # Identity: Range/total valem sobre os bytes que guardamos.
    # headers_extra: identidade do pedido (UA/Accept do app web
    # no CDN); nunca credencial/URL assinada.
    headers: dict[str, str] = {"Accept-Encoding": "identity", **(headers_extra or {})}
    _ultimo_status = [0]
    if codificado and buffer:
        # Resposta anterior veio codificada apesar do pedido: o
        # parcial é decodificado e Range emendaria representação
        # codificada -- recomeça limpo.
        buffer.clear()
        definir_total(None)
        definir_etag("")
        janela.clear()
    retomando = len(buffer) > 0
    if retomando:
        headers["Range"] = f"bytes={len(buffer)}-"
        if etag:
            headers["If-Range"] = etag
    elif range_inicial:
        # Mesmo pedido do player oficial: Range desde o início
        # (206 com Content-Range prova total; 200 também vale).
        headers["Range"] = "bytes=0-"
    try:
        async with cliente.stream("GET", url, headers=headers, timeout=pol.timeout_httpx()) as resposta:
            status = resposta.status_code
            _ultimo_status[0] = status
            if status in _STATUS_RETENTAVEIS:
                raise _FalhaTentativa(
                    "limite" if status == 429 else "servidor",
                    f"HTTP {status}",
                    retry_after=retry_after_segundos(resposta.headers, pol.retry_after_teto_s),
                    status=status,
                )
            if status == 416 and retomando:
                # Content-Range: bytes */TOTAL prova o tamanho: igual
                # ao buffer = completo confirmado; maior = falta
                # trecho (retoma dele); menor = parcial inválido.
                faixa_416 = re.search(
                    r"bytes\s+\*/(\d+)", resposta.headers.get("content-range", ""), re.IGNORECASE
                )
                total_416 = int(faixa_416.group(1)) if faixa_416 else estado_total()
                conhecido = estado_total()
                if total_416 is not None and len(buffer) == total_416 and conhecido in (None, total_416):
                    definir_total(total_416)
                    return  # completo provado, não inferido
                # Total divergente do conhecido: os bytes são prefixo
                # de outra versão. Falta trecho mas o servidor recusou
                # este Range: repetir o mesmo pedido não avança. Nos
                # dois casos descarta e recomeça sem Range.
                buffer.clear()
                definir_total(None)
                definir_etag("")
                janela.clear()
                raise _FalhaTentativa("interrompido", "retomada recusada (HTTP 416), recomeçando")
            if status >= 400:
                raise _FalhaTentativa(
                    "acesso" if status < 500 else "servidor",
                    f"HTTP {status}",
                    retentavel=status in _STATUS_RENOVAR_URL,
                    status=status,
                )
            if status not in (200, 206):
                raise _FalhaTentativa("servidor", f"HTTP {status} inesperado", status=status)

            total = estado_total()
            if status == 206:
                faixa = _CONTENT_RANGE.search(resposta.headers.get("content-range", ""))
                if faixa is None or int(faixa.group(1)) != len(buffer):
                    # Retomada não confere: descartar e recomeçar limpo.
                    buffer.clear()
                    definir_total(None)
                    definir_etag("")
                    janela.clear()
                    raise _FalhaTentativa("interrompido", "retomada não conferiu (Content-Range)")
                total_resposta = None if faixa.group(3) == "*" else int(faixa.group(3))
                if total is not None and total_resposta is not None and total_resposta != total:
                    buffer.clear()
                    definir_total(None)
                    definir_etag("")
                    janela.clear()
                    raise _FalhaTentativa("interrompido", "tamanho mudou na retomada, recomeçando")
                if total_resposta is not None:
                    total = total_resposta
                # Content-Range com total "*": o content-length é só
                # do trecho e NÃO prova o fim do arquivo (review
                # devin PR #22). Total segue desconhecido e, ao fim
                # do trecho, a próxima tentativa confirma com Range
                # do novo offset (416 com */total prova o fim).
            else:
                # 200: corpo inteiro (Range ignorado reinicia do zero).
                if retomando:
                    buffer.clear()
                    janela.clear()
                total = _inteiro_header(resposta.headers, "content-length")
            if total is not None and total > limite_bytes:
                raise _FalhaTentativa(
                    "tamanho",
                    f"arquivo excede o limite de {limite_bytes // (1024 * 1024)} MiB",
                    retentavel=False,
                )
            codificacao = (resposta.headers.get("content-encoding") or "identity").strip().lower()
            definir_codificado(codificacao not in ("", "identity"))
            if codificacao not in ("", "identity"):
                total = None  # content-length é do corpo codificado
            definir_total(total)
            definir_etag((resposta.headers.get("etag") or "").strip())
            # Janela de ritmo é desta tentativa: amostras da conexão
            # anterior (parada + espera) abortavam retomada saudável
            # no primeiro bloco (review devin PR #22).
            janela.clear()
            if ao_responder is not None:
                ao_responder(dict(resposta.headers))
            emitir("baixando", "retomando" if retomando and status == 206 else "", True)

            minimo_janela = pol.minimo_janela_bytes
            if limite_taxa_bytes:
                # Quem pediu taxa baixa não é "pingando": a janela
                # acompanha metade do ritmo pedido.
                minimo_janela = min(minimo_janela, max(1, int(limite_taxa_bytes * pol.janela_stall_s * 0.5)))
            bytes_no_inicio = len(buffer)
            inicio_tentativa = relogio()
            primeiro_bloco: tuple[float, int] | None = None
            # Sem chunk_size: o httpx entrega conforme chega da rede.
            # Com tamanho fixo ele segura até encher o bloco -- stall
            # e progresso só enxergavam de 64 em 64 KiB, e os bytes
            # já recebidos se perdiam se a conexão caísse no meio.
            async for bloco in resposta.aiter_bytes():
                conferir()
                if not bloco:
                    continue
                buffer.extend(bloco)
                if len(buffer) > limite_bytes:
                    raise _FalhaTentativa(
                        "tamanho",
                        f"arquivo excede o limite de {limite_bytes // (1024 * 1024)} MiB",
                        retentavel=False,
                    )
                agora = relogio()
                if primeiro_bloco is None:
                    primeiro_bloco = (agora, len(buffer))
                janela.append((agora, len(buffer)))
                # Mantém um âncora antes da janela p/ medir o ritmo.
                while len(janela) > 2 and janela[1][0] <= agora - pol.janela_stall_s:
                    janela.popleft()
                if agora - inicio >= pol.janela_stall_s and len(janela) >= 2:
                    t0, b0 = janela[0]
                    if agora - t0 >= pol.janela_stall_s and len(buffer) - b0 < minimo_janela:
                        raise _FalhaTentativa(
                            "sem_dados",
                            f"servidor pingando ({formatar_bytes(len(buffer) - b0)} "
                            f"em {pol.janela_stall_s:.0f}s)",
                        )
                if primeiro_bloco is not None:
                    # Ritmo médio desde o primeiro bloco: pega o
                    # pingando desde o começo mesmo com a janela
                    # móvel ainda curta (blocos pequenos e raros).
                    t_primeiro, b_primeiro = primeiro_bloco
                    decorrido_blocos = agora - t_primeiro
                    if (
                        decorrido_blocos >= pol.janela_stall_s
                        and (len(buffer) - b_primeiro) / decorrido_blocos < minimo_janela / pol.janela_stall_s
                    ):
                        raise _FalhaTentativa(
                            "sem_dados",
                            f"servidor pingando ({formatar_bytes(len(buffer) - b_primeiro)} "
                            f"em {decorrido_blocos:.0f}s)",
                        )
                emitir()
                if limite_taxa_bytes:
                    esperado = (len(buffer) - bytes_no_inicio) / limite_taxa_bytes
                    decorrido_tentativa = agora - inicio_tentativa
                    if esperado > decorrido_tentativa:
                        await dormir(esperado - decorrido_tentativa, tentativa)
    except _FalhaTentativa:
        raise
    except httpx.TimeoutException as exc:
        raise _FalhaTentativa(
            "sem_resposta",
            f"sem resposta do servidor ({type(exc).__name__})",
        ) from exc
    except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.ProxyError) as exc:
        raise _FalhaTentativa(
            "interrompido",
            f"conexão interrompida ({type(exc).__name__})",
        ) from exc
    except httpx.HTTPError as exc:
        raise _FalhaTentativa(
            "rede",
            f"falha de rede ({type(exc).__name__})",
            retentavel=False,
        ) from exc

    total = estado_total()
    if total is None and _ultimo_status[0] == 206:
        raise _FalhaTentativa("interrompido", "trecho retomado sem tamanho total; confirmando o fim")
    if total is not None and len(buffer) < total:
        # Corpo terminou antes do declarado: incompleto retoma, nunca
        # é aceito como completo (o parcial de 10/1000 bytes passava).
        raise _FalhaTentativa("interrompido", "corpo terminou antes do tamanho declarado")
    if total is not None and len(buffer) > total:
        raise _FalhaTentativa(
            "tamanho",
            f"corpo maior que o declarado ({formatar_bytes(len(buffer))} de {formatar_bytes(total)})",
            retentavel=False,
        )
    if not buffer:
        raise _FalhaTentativa("interrompido", "resposta vazia do servidor")
