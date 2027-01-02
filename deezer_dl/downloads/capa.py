"""Capa por álbum: Apple HQ com prova primeiro, Deezer por último.

Prioridade configurável (``cover_priority``/``--cover-priority``):
padrão ``apple,deezer`` -- a capa do Deezer é a última opção, só
entra se a Apple não encontrar (ou falhar o download dela).
``deezer,apple`` inverte, ``apple``/``deezer`` usam só uma fonte e
``og_cover=false``/``--no-og-cover`` desliga a Apple (só Deezer),
como antes.

Playlist agrupa por álbum e busca a capa uma vez por álbum; álbum
inteiro busca uma vez e reutiliza em todas as faixas; faixa avulsa
busca só a dela. Quem chama avisa o reuso uma única vez. Capa é
extra: qualquer falha degrada para a capa do Deezer ou nenhuma,
nunca derruba o download.

A prova de identidade da Apple recebe o total REAL do álbum
(``nb_tracks``), nunca o tamanho do grupo baixado: faixa avulsa de
álbum de 13 faixas passava ``album_track_count=1`` e todo candidato
Apple era vetado (``Deezer 1, Apple 13``), sobrando a capa do Deezer
sem motivo exibido. Total/UPC que faltam (rota gateway, faixa
avulsa, playlist) são enriquecidos pela API pública uma vez por
álbum, sem apagar valor existente; quando a Apple perde, o motivo
vai junto da origem exibida (``Deezer (Apple: ...)``).
"""

from __future__ import annotations

import asyncio
import inspect
import re
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

from ultra_core.biblioteca.nomes import classify_release_type
from ultra_core.demora import vigiar, vigiar_async

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.transferencia import PRAZO_BUSCA_CAPA_APPLE_S, PRAZO_ESPERA_CAPA_S
from deezer_dl.nucleo.executores import abandonar, submeter, thread_isolada

# Enriquecer total/UPC na API pública é só prova p/ a Apple: se a
# consulta demorar, a busca segue sem ela em vez de segurar a capa
# (e o áudio) atrás de um pedido que nem é a capa.
_T = TypeVar("_T")

PRAZO_ENRIQUECER_CAPA_S = 5.0
# Reserva p/ baixar a capa Deezer depois de a Apple vencer o teto:
# sem ela, o timeout da Apple comia o prazo inteiro e o fallback
# nunca chegava a tentar.
RESERVA_FALLBACK_CAPA_S = 5.0


def _identidade_capa_url(url: str) -> str:
    """Identidade estável da imagem Deezer, sem tamanho/query.

    ``.../cover/<hash>/1000x1000-....jpg`` -> ``<hash>``: mesma
    arte em tamanhos diferentes é a mesma edição; hash diferente
    é edição diferente, mesmo com artista/título iguais.
    """
    texto = str(url or "").split("?", 1)[0].strip()
    if not texto:
        return ""
    partes = [p for p in texto.split("/") if p]
    if "cover" in partes:
        indice = partes.index("cover")
        if indice + 1 < len(partes):
            return partes[indice + 1].casefold()
    return _RE_TAMANHO_URL.sub("", texto).casefold()


def chave_capa(faixa: Faixa) -> str:
    """Identidade do álbum p/ agrupar a busca de capa uma vez só.

    ``album_id`` manda; sem ele (playlist/gateway), UPC; sem UPC,
    artista do álbum + álbum normalizados + identidade da capa
    Deezer quando há URL -- edições homônimas com artes distintas
    não compartilham a primeira capa (devin PR #40). Faixa avulsa
    sem álbum fica na própria identidade (busca só a dela).
    """
    if faixa.album_id:
        return f"album:{faixa.album_id}"
    if faixa.upc:
        return f"upc:{faixa.upc}"
    album = " ".join(str(faixa.album or "").casefold().split())
    artista = " ".join(str(faixa.artista_album or faixa.artista or "").casefold().split())
    if album:
        identidade = _identidade_capa_url(getattr(faixa, "capa_url", ""))
        return f"nome:{artista}|{album}|capa:{identidade}" if identidade else f"nome:{artista}|{album}"
    return f"faixa:{faixa.id}"


def buscar_uma_vez(
    cache: dict[str, _T],
    travas: dict[str, threading.Lock],
    trava_global: threading.Lock,
    chave: str,
    buscar: Callable[[], _T],
) -> _T:
    """Single-flight por chave: paralelo não repete a mesma busca.

    Retroativos (tags/capas) consultavam o cache, soltavam a trava
    e buscavam fora dela: duas faixas do mesmo álbum em paralelo
    buscavam a capa duas vezes. Aqui quem chega depois espera a
    busca em andamento e reaproveita o resultado (inclusive vazio).
    """
    with trava_global:
        trava = travas.setdefault(chave, threading.Lock())
    with trava:
        if chave in cache:
            return cache[chave]
        resultado = buscar()
        cache[chave] = resultado
        return resultado


def ordem_fontes(settings: Settings) -> tuple[str, ...]:
    """Fontes de capa na ordem tentada, já com ``og_cover`` aplicado."""
    fontes = tuple(
        f.strip().lower() for f in str(getattr(settings, "cover_priority", "") or "").split(",") if f.strip()
    ) or ("apple", "deezer")
    fontes = tuple(f for f in fontes if f in ("apple", "deezer"))
    if not getattr(settings, "og_cover", True):
        fontes = tuple(f for f in fontes if f != "apple") or ("deezer",)
    return fontes


_RE_TAMANHO_URL = re.compile(r"/(\d{2,5})x(\d{2,5})(?=[-./a-z])")


def url_capa_tamanho(url: str, tamanho: str) -> str:
    """URL da capa no tamanho pedido (``embedded_art_size``/``saved_art_size``).

    Deezer (``.../1000x1000-000000-80-0-0.jpg``) e Apple
    (``.../3000x3000bb.jpg``) servem o tamanho pelo segmento
    ``<n>x<n>`` da URL: trocar o segmento pede a variante, sem
    redimensionar bytes (sem Pillow no a-Shell). ``org``/``max`` e
    URL sem segmento ficam como vieram (a maior que a fonte deu).
    """
    valor = str(tamanho or "org").strip().lower()
    if valor in ("org", "max", "") or not url:
        return url
    return _RE_TAMANHO_URL.sub(f"/{valor}x{valor}", url, count=1)


def _release_kind(faixa: Faixa, total_album: int | None, record_type: str = "") -> str | None:
    """'single' x 'full' (EP/álbum) p/ a prova Apple, como no qobuz.

    ``record_type`` da API pública manda quando existe. Sem ele,
    contagem só prova nos extremos: 1 faixa = single, 4+ = full;
    álbum curto de 2-3 faixas não vira single por heurística
    (vetava a edição certa sem UPC, devin PR #9) -- fica None e a
    prova não cobra o que não sabe.
    """
    tipo = (record_type or "").strip().lower()
    if tipo == "single":
        return "single"
    if tipo in ("album", "ep", "compilation", "live"):
        return "full"
    try:
        kind = classify_release_type(title=faixa.album, track_count=total_album)
    except Exception:
        kind = ""
    if kind in ("ep", "album", "compilation", "live"):
        return "full"
    if kind == "single" and (total_album == 1 or "single" in faixa.album.lower()):
        return "single"
    if total_album is not None and total_album >= 4:
        return "full"
    if total_album == 1:
        return "single"
    return None


def _enriquecer_album(
    cliente: Any, faixas_album: list[Faixa], total_album: int | None, upc: str
) -> tuple[int | None, str, str]:
    """Total/UPC do álbum pela API pública, uma vez, sem apagar nada.

    Rota gateway e faixa avulsa/playlist chegam sem UPC e às vezes
    com total errado (tamanho da playlist) ou ausente; o álbum
    público traz ``nb_tracks``/``upc``. Só busca quando falta UPC ou
    total. Falha degrada: capa é extra, prova segue com o que há.
    Campos vazios da faixa são preenchidos (tags ganham o total/UPC
    reais); valor existente nunca é apagado nem trocado.
    """
    faixa = faixas_album[0]
    if upc and total_album and total_album >= 4:
        return total_album, upc, ""
    album_id = faixa.album_id
    buscar = getattr(cliente, "album_info", None) or getattr(cliente, "album", None)
    if not album_id or not callable(buscar):
        return total_album, upc, ""
    try:
        with vigiar("buscando dados do álbum no Deezer", servico="Deezer", item=faixa.album):
            album = buscar(album_id)
    except Exception:
        return total_album, upc, ""
    total_publico = getattr(album, "total_faixas", None)
    if total_publico:
        # Total público é o do álbum; o que veio pode ser o tamanho
        # da playlist/lote, que vetava a prova Apple.
        total_album = int(total_publico)
    upc_publico = str(getattr(album, "upc", "") or "")
    if upc_publico and not upc:
        upc = upc_publico
    # Preenche TODAS as faixas do grupo (favoritos do mesmo álbum
    # gravavam total/UPC só na primeira, devin PR #9); existente
    # nunca é apagado nem trocado.
    for item in faixas_album:
        if total_album and not item.total_faixas:
            item.total_faixas = total_album
        if total_album and not item.total_faixas_album:
            item.total_faixas_album = total_album
        if upc and not item.upc:
            item.upc = upc
    return total_album, upc, str(getattr(album, "record_type", "") or "")


def _unicas_por_id(faixas: list[Faixa]) -> list[Faixa]:
    vistas: set[str] = set()
    saida = []
    for faixa in faixas:
        if faixa.id and faixa.id in vistas:
            continue
        vistas.add(faixa.id)
        saida.append(faixa)
    return saida


def _motivo_curto(motivo: str) -> str:
    """Motivo da Apple em poucas palavras, sem perder a verdade.

    Terminal conciso como o qobuz: categoria curta em vez do texto
    inteiro da prova (que continua no trace do núcleo).
    """
    limpo = " ".join(motivo.split())
    baixo = limpo.lower()
    if "número de faixas" in baixo or "contagem" in baixo:
        return "contagem de faixas diferente"
    if "artista" in baixo:
        return "artista não confere"
    if "título" in baixo or "titulo" in baixo:
        return "título não confere"
    if "edição" in baixo or "edicao" in baixo:
        return "edição diferente"
    if "mesma arte" in baixo or "imagem" in baixo:
        return "arte diferente da referência"
    if "sem prova" in baixo or "identidade" in baixo:
        return "sem prova de identidade"
    if "sem resposta" in baixo:
        return limpo[:80]  # já é curto e nomeia o teto vencido
    return limpo[:80]


async def _capa_apple(
    settings: Settings,
    faixa: Faixa,
    faixas_album: list[Faixa],
    total_album: int | None,
    upc: str,
    record_type: str = "",
    *,
    prazo_s: float = PRAZO_BUSCA_CAPA_APPLE_S,
) -> tuple[str, str, str]:
    """(url, origem, motivo) da capa Apple HQ; motivo explica a perda.

    Teto total ``prazo_s`` sobre a busca inteira: cada consulta do
    núcleo leva até 8 s e a cascata (UPC/ISRC/busca/países/prova)
    soma várias -- sem teto, a tela ficava minutos em
    ``Capa: Apple`` sem fallback. Vencido, motivo nomeia o teto e
    quem chama cai para a capa Deezer.
    """
    if not settings.og_cover:
        return "", "", "Apple desligada (og_cover=false)"
    # Diário de erros (#100): falha repetida da Apple p/ este álbum
    # pula direto p/ o fallback dentro do backoff, sem gastar os
    # 30 s de novo; sucesso limpa, falha nova registra.
    from deezer_dl.nucleo.diario import chave as _chave_diario
    from deezer_dl.nucleo.diario import diario as _diario

    _chave_capa = _chave_diario(faixa.album_id or faixa.artista_album or faixa.artista, faixa.album)
    _decisao = _diario().decisao("capa", "apple", _chave_capa)
    if getattr(_decisao, "pular", False):
        return "", "", "Apple pulada pelo diário de erros (falha repetida); usando fallback"
    unicas = {f.id for f in faixas_album if f.id}
    grupo_completo = bool(total_album and len(unicas) >= total_album)
    # Grupo completo busca só em modo álbum: fallback por faixa
    # aceitaria edição que a lista vetou (devin PR #9).
    modos = [grupo_completo]
    motivo: str | None = ""

    async def _buscar() -> tuple[str, str, str]:
        nonlocal motivo
        from ultra_core.apple.capa import get_apple_hq_cover

        async with vigiar_async("buscando capa na Apple", servico="Apple Music", item=faixa.album):
            for modo_album in modos:
                url, fonte, motivo = await get_apple_hq_cover(
                    upc=upc or None,
                    isrc=faixa.isrc or None,
                    artist=faixa.artista_album or faixa.artista,
                    album=faixa.album,
                    # Modo álbum sem faixa: verify_mode/deep do núcleo
                    # exigem track_title vazio p/ confirmar pela lista.
                    track_title=None if modo_album else faixa.titulo,
                    release_kind=_release_kind(faixa, total_album, record_type),
                    deep_album_search=modo_album,
                    # Lista só quando é o álbum inteiro; parcial
                    # engana a prova (grupo baixado != álbum).
                    # Títulos por ID único: homônimas distintas
                    # contam duas vezes na prova, repetida não.
                    album_tracks=([f.titulo for f in _unicas_por_id(faixas_album)] if modo_album else None),
                    fallback_countries=True,
                    strict_edition=True,
                    album_track_count=total_album,
                    reference_cover_url=faixa.capa_url or None,
                    duration=None if modo_album else faixa.duracao_segundos,
                    track_number=None if modo_album else faixa.numero,
                    disc_number=None if modo_album else faixa.disco,
                )
                if url:
                    return url, f"Apple Music HQ ({fonte})" if fonte else "Apple Music HQ", ""
        return "", "", _motivo_curto(str(motivo or "sem prova de identidade"))

    _inicio_busca = time.monotonic()
    try:
        url, origem, motivo = await asyncio.wait_for(_buscar(), timeout=max(0.0, float(prazo_s)))
    except (asyncio.TimeoutError, TimeoutError):
        _diario().registrar_falha(
            "capa",
            "apple",
            _chave_capa,
            tipo="timeout",
            motivo="Apple sem resposta",
            prazo_s=float(prazo_s),
            duracao_s=time.monotonic() - _inicio_busca,
            fallback="deezer",
        )
        return "", "", f"Apple sem resposta em {max(0.0, float(prazo_s)):g}s"
    except Exception as exc:
        _diario().registrar_falha(
            "capa",
            "apple",
            _chave_capa,
            tipo=type(exc).__name__,
            motivo="erro na busca Apple",
            prazo_s=float(prazo_s),
            duracao_s=time.monotonic() - _inicio_busca,
            fallback="deezer",
        )
        return "", "", f"erro na busca Apple ({type(exc).__name__})"
    if url:
        _diario().registrar_sucesso("capa", "apple", _chave_capa)
    else:
        _diario().registrar_fallback("capa", "apple", _chave_capa, "deezer")
    return url, origem, motivo or ""


def _baixar_capa(cliente: Any, url: str, cancelar: threading.Event | None) -> bytes:
    funcao = cliente.baixar_capa
    try:
        parametros: dict[str, inspect.Parameter] = dict(inspect.signature(funcao).parameters)
    except (TypeError, ValueError):
        parametros = {}
    if cancelar is not None and "cancelar" in parametros:
        return funcao(url, cancelar=cancelar)
    return funcao(url)


def _baixar_capa_com_prazo(cliente: Any, url: str, cancelar: threading.Event | None, prazo_s: float) -> bytes:
    """Bytes da capa com teto de parede, abandonável no pool ``rede``.

    O evento de prazo só interrompe entre blocos: leitura HTTP
    bloqueada (ou cliente sem ``cancelar``) segurava o chamador
    além do teto e comia a reserva do fallback. Vencido o prazo,
    quem chama segue (próxima fonte) e o resultado tardio é
    descartado; fio daemon não prende a saída do processo.
    """
    # Pool ``rede`` (fios daemon, teto 4): prazo/abandono iguais
    # aos do fio daemon próprio de antes, sem criar fio por capa.
    # A orquestração do álbum fica FORA do pool: ela espera estas
    # buscas, e esperar de dentro do mesmo pool travaria a fila.
    futuro = submeter("rede", _baixar_capa, cliente, url, cancelar)
    try:
        return futuro.result(timeout=max(0.0, float(prazo_s))) or b""
    except Exception as exc:
        if futuro.done() and not futuro.cancelled():
            raise  # erro real da transferência, repassado como antes
        # Prazo vencido (na fila ou rodando): cancela o que ainda
        # não começou e sinaliza antes de abandonar -- leitura que
        # voltar a responder para no próximo ponto de cancelamento,
        # sem continuar gastando rede/retentativas (devin PR #47).
        abandonar("rede", futuro)
        if cancelar is not None:
            cancelar.set()
        raise TimeoutError("transferência da capa sem resposta no prazo") from exc


def _capa_apple_com_prazo(
    settings: Settings,
    faixa: Faixa,
    faixas_album: list[Faixa],
    total_album: int | None,
    upc: str,
    record_type: str,
    prazo_s: float,
) -> tuple[str, str, str]:
    """Busca Apple com teto total, abandonável no pool ``rede``.

    O ``wait_for`` de ``_capa_apple`` cancela a espera, mas a busca
    do núcleo é blindada (``shield``/dedup) e pode seguir por
    dentro; rodar no pool ``rede`` (fios daemon) esperando só até
    o prazo garante que o fallback Deezer começa no teto mesmo se
    o cancelamento demorar a fazer efeito -- e nunca segura a
    saída do processo.
    """
    if prazo_s <= 0:
        return "", "", f"Apple sem resposta em {max(0.0, float(prazo_s)):g}s"

    def _rodar() -> tuple[str, str, str]:
        try:
            parametros: dict[str, inspect.Parameter] = dict(inspect.signature(_capa_apple).parameters)
        except (TypeError, ValueError):
            parametros = {}
        coro = (
            _capa_apple(settings, faixa, faixas_album, total_album, upc, record_type, prazo_s=prazo_s)
            if "prazo_s" in parametros
            else _capa_apple(settings, faixa, faixas_album, total_album, upc, record_type)
        )
        try:
            return asyncio.run(coro)
        except Exception as exc:  # capa é extra: motivo, nunca exceção
            return "", "", f"erro na busca Apple ({type(exc).__name__})"

    futuro = submeter("rede", _rodar)
    try:
        return futuro.result(timeout=prazo_s)
    except Exception:
        abandonar("rede", futuro)  # na fila nem começa; rodando, repõe o fio
        return "", "", f"Apple sem resposta em {prazo_s:g}s"


def _enriquecer_com_prazo(
    cliente: Any,
    faixas_album: list[Faixa],
    total_album: int | None,
    upc: str,
    prazo_s: float,
) -> tuple[int | None, str, str]:
    """Enriquecimento com teto: lento demais, segue sem ele."""
    if prazo_s <= 0 or (upc and total_album and total_album >= 4):
        return total_album, upc, ""

    def _rodar() -> tuple[int | None, str, str]:
        try:
            return _enriquecer_album(cliente, faixas_album, total_album, upc)
        except Exception:
            return total_album, upc, ""

    futuro = submeter("rede", _rodar)
    try:
        return futuro.result(timeout=prazo_s)
    except Exception:
        abandonar("rede", futuro)
        return total_album, upc, ""


def _evento_prazo(
    cancelar: threading.Event | None, restante_s: float
) -> tuple[threading.Event, threading.Event]:
    """Evento que liga no prazo ou no cancelamento do chamador.

    Devolve ``(evento, parar)``: quem chama liga ``parar`` ao fim
    p/ o fio vigia sair. É o que faz o download dos bytes da capa
    respeitar o prazo total do álbum, não só o da transferência.
    """
    evento = threading.Event()
    parar = threading.Event()
    fim = time.monotonic() + max(0.0, float(restante_s))

    def _vigiar() -> None:
        while not parar.is_set():
            if (cancelar is not None and cancelar.is_set()) or time.monotonic() >= fim:
                evento.set()
                return
            parar.wait(0.05)

    thread_isolada(_vigiar, nome="dzdl-capa-prazo", daemon=True).start()
    return evento, parar


def _buscar_capas_album_interno(
    settings: Settings,
    cliente: Any,
    faixas_album: list[Faixa],
    *,
    cancelar: threading.Event | None = None,
    prazo_s: float = PRAZO_ESPERA_CAPA_S,
    ao_trocar_fonte: Any = None,
    reserva_externa: bool = False,
) -> tuple[bytes | None, bytes | None, str]:
    """Capas de um álbum (embutida, salva, origem), buscadas uma vez.

    ``embedded_art_size``/``saved_art_size`` pedem variantes da
    mesma URL; iguais (padrão ``org``/``org``) baixam uma vez só e
    os mesmos bytes servem embutida e ``cover.jpg``.

    Origem diz a fonte real; se a Apple foi tentada antes e perdeu,
    o motivo curto vai junto (``Deezer (Apple: ...)``) em vez de
    sumir -- era assim que o veto por contagem ficou invisível.

    Prazo total ``prazo_s`` do álbum inteiro (enriquecer + busca
    Apple com teto próprio + download dos bytes), com reserva p/
    o fallback Deezer: capa é extra e nunca segura o lote nem
    parece travamento. ``ao_trocar_fonte(fonte, teto_s)`` avisa a
    linha viva a cada fonte (Apple vencida vira ``Capa: Deezer``
    na tela, não fica ``Apple`` até o fim).
    """
    if not faixas_album or not (settings.embed_art or settings.save_cover_file):
        return None, None, ""
    if cancelar is not None and cancelar.is_set():
        return None, None, ""
    prazo_final = time.monotonic() + max(0.0, float(prazo_s))

    def _restante() -> float:
        return max(0.0, prazo_final - time.monotonic())

    def _avisar_fonte(fonte: str, teto_s: float) -> None:
        if ao_trocar_fonte is not None:
            try:
                ao_trocar_fonte(fonte, teto_s)
            except Exception:
                pass  # tela nunca derruba a busca

    # Representante com arte quando houver: referência Apple e
    # fallback Deezer não dependem da 1ª faixa vir sem URL.
    faixa = next((f for f in faixas_album if f.capa_url), faixas_album[0])
    fontes = ordem_fontes(settings)
    # Só total comprovado do álbum: total_faixas pode ser o tamanho
    # da playlist (numeração), que vetava a capa correta (devin).
    total_album = next((f.total_faixas_album for f in faixas_album if f.total_faixas_album), None)
    upc = next((f.upc for f in faixas_album if f.upc), "")
    record_type = ""
    if "apple" in fontes and not (upc and total_album and total_album >= 4):
        prazo_enriquecer = min(
            PRAZO_ENRIQUECER_CAPA_S,
            max(0.0, _restante() - PRAZO_BUSCA_CAPA_APPLE_S - RESERVA_FALLBACK_CAPA_S),
        )
        if prazo_enriquecer > 0:
            _avisar_fonte("Deezer", prazo_enriquecer)
            total_album, upc, record_type = _enriquecer_com_prazo(
                cliente, faixas_album, total_album, upc, prazo_enriquecer
            )
    motivo_apple = ""
    for posicao, fonte in enumerate(fontes):
        if cancelar is not None and cancelar.is_set():
            return None, None, ""
        if _restante() <= 0:
            break
        # Reserva do fallback vale p/ a fonte inteira (busca +
        # transferência + retentativas), não só p/ achar a URL:
        # capa Apple encontrada mas pendurada no download não pode
        # comer o tempo do Deezer (devin PR #47). Proporcional:
        # prazo curto de teste/chamador também deixa a primeira
        # fonte tentar e a seguinte baixar.
        # Sem URL Deezer no álbum, o nome na lista não é fallback
        # de verdade: não reduzir a Apple por alternativa que não
        # existe (devin PR #47).
        # ``reserva_externa``: imagem da playlist fora das faixas,
        # tentada pelo chamador depois -- também merece janela
        # dentro do prazo do lote (devin PR #47).
        posteriores_viaveis = reserva_externa or any(
            posterior == "apple" or any(f.capa_url for f in faixas_album)
            for posterior in fontes[posicao + 1 :]
        )
        reserva = min(RESERVA_FALLBACK_CAPA_S, _restante() / 4) if posteriores_viaveis else 0.0
        limite_fonte = prazo_final - reserva
        inicio_fonte = time.monotonic()
        if fonte == "apple":
            prazo_apple = min(PRAZO_BUSCA_CAPA_APPLE_S, max(0.0, limite_fonte - inicio_fonte))
            # Sem espremer a transferência em busca+reserva: a
            # fonte usa até limite_fonte (prazo do lote menos a
            # reserva do fallback); busca tem o teto próprio acima.
            _avisar_fonte("Apple", prazo_apple)
            url, origem, motivo_apple = _capa_apple_com_prazo(
                settings, faixa, faixas_album, total_album, upc, record_type, prazo_apple
            )
        else:
            _avisar_fonte("Deezer", max(0.0, limite_fonte - inicio_fonte))
            # Primeira URL não vazia do grupo: faixa inicial sem
            # capa não descarta a arte que a seguinte fornece
            # (devin PR #40), uma transferência só.
            url = next((f.capa_url for f in faixas_album if f.capa_url), "")
            origem = "Deezer"
            if motivo_apple:
                origem = f"Deezer (Apple: {_motivo_curto(motivo_apple)})"
        if not url:
            continue
        restante_fonte = limite_fonte - time.monotonic()
        if restante_fonte <= 0:
            if fonte == "apple" and not motivo_apple:
                motivo_apple = "download da capa Apple demorou"
            continue  # reserva intacta p/ próxima fonte
        # Viva: mesma fonte, teto estendido da busca p/ busca +
        # transferência (o relógio da fonte não reinicia).
        _avisar_fonte(
            "Apple" if fonte == "apple" else "Deezer",
            (time.monotonic() - inicio_fonte) + restante_fonte,
        )
        tamanho_embutida = getattr(settings, "embedded_art_size", "org")
        tamanho_salva = getattr(settings, "saved_art_size", "org")
        evento, parar = _evento_prazo(cancelar, restante_fonte)
        try:
            with vigiar("baixando capa", servico=origem, item=faixa.album):
                conteudo = _baixar_capa_com_prazo(
                    cliente,
                    url_capa_tamanho(url, tamanho_embutida),
                    evento,
                    max(0.0, limite_fonte - time.monotonic()),
                )
                salva = conteudo
                if (
                    conteudo
                    and settings.save_cover_file
                    and str(tamanho_salva).lower() != str(tamanho_embutida).lower()
                    and limite_fonte - time.monotonic() > 0
                    and not evento.is_set()
                ):
                    # Variante do cover.jpg é extra: vencida/falha,
                    # os bytes já baixados p/ as tags ficam (devin
                    # PR #47) -- mesma política de quando ela nem
                    # começa por falta de tempo.
                    try:
                        salva = (
                            _baixar_capa_com_prazo(
                                cliente,
                                url_capa_tamanho(url, tamanho_salva),
                                evento,
                                max(0.0, limite_fonte - time.monotonic()),
                            )
                            or conteudo
                        )
                    except Exception:
                        salva = conteudo
        except Exception as exc:
            if fonte == "apple" and not motivo_apple:
                motivo_apple = (
                    "download da capa Apple demorou"
                    if isinstance(exc, TimeoutError)
                    or evento.is_set()
                    and not (cancelar is not None and cancelar.is_set())
                    else "download da capa Apple falhou"
                )
            continue  # próxima fonte da prioridade (Deezer por último)
        finally:
            parar.set()
        if conteudo:
            return conteudo, salva, origem
        if fonte == "apple" and not motivo_apple:
            motivo_apple = "download da capa Apple veio vazio"
    return None, None, ""


def buscar_capas_album(
    settings: Settings,
    cliente: Any,
    faixas_album: list[Faixa],
    *,
    cancelar: threading.Event | None = None,
    prazo_s: float = PRAZO_ESPERA_CAPA_S,
    ao_trocar_fonte: Any = None,
    reserva_externa: bool = False,
) -> tuple[bytes | None, bytes | None, str]:
    """Capas de um álbum com teto de parede p/ quem chama.

    Roda a busca em fio daemon e devolve o controle no prazo
    absoluto (``prazo_s`` + folga curta de escalonamento), mesmo
    com leitura HTTP bloqueada: o retroativo ``tags --covers-only``
    esperava além dos 60 s porque o evento de prazo não interrompe
    chamada síncrona (devin PR #47). Resultado tardio é descartado;
    fio daemon não prende a saída do processo. A orquestração fica
    em fio próprio, fora do pool ``rede``: ela espera as buscas do
    pool, e esperar de dentro dele travaria a fila limitada -- as
    buscas em si (Apple/enriquecer/bytes) já rodam no pool.
    """
    if not faixas_album or not (settings.embed_art or settings.save_cover_file):
        return None, None, ""
    if cancelar is not None and cancelar.is_set():
        return None, None, ""
    abandono = threading.Event()
    resultado: dict[str, Any] = {}

    def _rodar() -> None:
        try:
            resultado["capas"] = _buscar_capas_album_interno(
                settings,
                cliente,
                faixas_album,
                cancelar=abandono,
                prazo_s=prazo_s,
                ao_trocar_fonte=ao_trocar_fonte,
                reserva_externa=reserva_externa,
            )
        except BaseException as exc:  # repassado a quem chama
            resultado["erro"] = exc

    fio = thread_isolada(_rodar, nome="dzdl-capa-album", daemon=True)
    fio.start()
    fim = time.monotonic() + max(0.0, float(prazo_s)) + 0.2
    while fio.is_alive():
        if cancelar is not None and cancelar.is_set():
            abandono.set()
            return None, None, ""
        restante = fim - time.monotonic()
        if restante <= 0:
            abandono.set()
            return None, None, ""
        fio.join(min(0.05, restante))
    if "erro" in resultado:
        raise resultado["erro"]
    return resultado.get("capas") or (None, None, "")


def buscar_capa_album(
    settings: Settings,
    cliente: Any,
    faixas_album: list[Faixa],
) -> tuple[bytes | None, str]:
    """Capa embutida de um álbum (bytes, origem); ver ``buscar_capas_album``."""
    conteudo, _salva, origem = buscar_capas_album(settings, cliente, faixas_album)
    return conteudo, origem


def _buscar_capas_album(
    settings: Settings,
    cliente: Any,
    grupo: list[Faixa],
    cancelar: threading.Event | None,
    prazo_s: float = PRAZO_ESPERA_CAPA_S,
    ao_trocar_fonte: Any = None,
    reserva_externa: bool = False,
) -> tuple[bytes | None, bytes | None, str]:
    try:
        parametros: dict[str, inspect.Parameter] = dict(inspect.signature(buscar_capas_album).parameters)
    except (TypeError, ValueError):
        parametros = {}
    kwargs: dict[str, Any] = {}
    if "cancelar" in parametros:
        kwargs["cancelar"] = cancelar
    if "prazo_s" in parametros:
        kwargs["prazo_s"] = prazo_s
    if "ao_trocar_fonte" in parametros:
        kwargs["ao_trocar_fonte"] = ao_trocar_fonte
    if "reserva_externa" in parametros:
        kwargs["reserva_externa"] = reserva_externa
    return buscar_capas_album(settings, cliente, grupo, **kwargs)


def capas_do_plano(
    settings: Settings,
    cliente: Any,
    faixas: list[Faixa],
    *,
    trabalhadores: int = 4,
    salvas: dict[str, bytes] | None = None,
    cancelar: threading.Event | None = None,
    prazo_s: float = PRAZO_ESPERA_CAPA_S,
    avisos: list[str] | None = None,
    ao_trocar_fonte: Any = None,
    reserva_externa: bool = False,
) -> dict[str, tuple[bytes, str]]:
    """Uma capa por álbum presente no lote (playlist agrupada).

    Álbuns distintos buscam em paralelo com limite (``trabalhadores``,
    teto 4: capa é extra e não disputa banda com o áudio); a ordem do
    dict segue a primeira aparição de cada álbum no lote. Quem chama
    pode rodar isto em thread/tarefa sobreposta ao download: a capa só
    é necessária na hora de gravar as tags.

    Prazo total ``prazo_s`` (o mesmo teto de espera do lote): vencido
    ou cancelado, devolve o que já chegou e abandona o resto em fios
    daemon -- capa pendurada nunca segura o lote nem a saída do
    processo. Os trabalhadores do lote são fios daemon próprios
    pelo mesmo motivo da orquestração de ``buscar_capas_album``:
    esperam buscas do pool ``rede`` e não podem morar nele. O
    abandono avisa em ``avisos``, uma
    vez, conciso; silêncio não é opção.
    """
    por_album: dict[str, list[Faixa]] = {}
    for faixa in faixas:
        por_album.setdefault(chave_capa(faixa), []).append(faixa)
    # Faixa sem URL de capa (chave só nome) junta no grupo com
    # arte do mesmo nome quando ele é único: a busca é uma só e
    # o resultado também vale p/ a chave dela (alias no retorno).
    aliases: dict[str, str] = {}
    for chave in list(por_album):
        if "|capa:" in chave or not chave.startswith("nome:"):
            continue
        com_arte = [c for c in por_album if c.startswith(chave + "|capa:")]
        if len(com_arte) == 1:
            por_album[com_arte[0]].extend(por_album.pop(chave))
            aliases[chave] = com_arte[0]
    if not por_album:
        return {}
    if cancelar is not None and cancelar.is_set():
        return {}
    limite = max(1, min(4, int(trabalhadores or 1), len(por_album)))
    prazo = time.monotonic() + max(0.0, float(prazo_s))
    resultados: dict[str, tuple[bytes | None, bytes | None, str]] = {}
    trava = threading.Lock()
    restantes = list(por_album.items())

    def _trabalhar() -> None:
        while True:
            with trava:
                if not restantes:
                    return
                aid, grupo = restantes.pop(0)
            if cancelar is not None and cancelar.is_set():
                return  # Ctrl+C: álbum pendente nem inicia
            if time.monotonic() >= prazo:
                return  # prazo vencido: não inicia busca nova
            # Cota justa por álbum: transferência Apple longa de um
            # álbum não consome o saldo dos seguintes (playlist
            # sequencial embutia a capa do primeiro nas faixas do
            # segundo -- devin PR #63). Cada álbum recebe o saldo
            # dividido pelas rodadas que faltam.
            with trava:
                faltam = len(restantes) + 1
            rodadas = max(1, -(-faltam // limite))
            cota = max(0.0, (prazo - time.monotonic()) / rodadas)
            try:
                achada = _buscar_capas_album(
                    settings,
                    cliente,
                    grupo,
                    cancelar,
                    prazo_s=cota,
                    ao_trocar_fonte=ao_trocar_fonte,
                    reserva_externa=reserva_externa,
                )
            except Exception:
                achada = (None, None, "")  # capa é extra
            with trava:
                resultados[aid] = achada

    fios = [thread_isolada(_trabalhar, nome=f"dzdl-capa-{i}", daemon=True) for i in range(limite)]
    for fio in fios:
        fio.start()
    abandonou = False
    while any(fio.is_alive() for fio in fios):
        if cancelar is not None and cancelar.is_set():
            abandonou = True
            break
        restante = prazo - time.monotonic()
        if restante <= 0:
            abandonou = True
            break
        for fio in fios:
            fio.join(timeout=min(0.5, restante))
    # Ordem da primeira faixa de cada grupo (alias resolvido):
    # fusão sem-URL não empurra o álbum p/ trás do intermediário
    # no cover.jpg da playlist (devin PR #42).
    primeira_posicao: dict[str, int] = {}
    for posicao, faixa in enumerate(faixas):
        chave = chave_capa(faixa)
        chave = aliases.get(chave, chave)
        primeira_posicao.setdefault(chave, posicao)
    with trava:
        ordenados = {
            aid: resultados[aid]
            for aid in sorted(resultados, key=lambda aid: primeira_posicao.get(aid, len(faixas)))
        }
    if salvas is not None:
        salvas.update({aid: salva for aid, (_c, salva, _o) in ordenados.items() if salva})
    retorno = {aid: (conteudo, origem) for aid, (conteudo, _salva, origem) in ordenados.items() if conteudo}
    for alias, destino in aliases.items():
        if destino in retorno:
            retorno.setdefault(alias, retorno[destino])
            if salvas is not None and destino in salvas:
                salvas.setdefault(alias, salvas[destino])
    # Busca que consome o prazo inteiro e volta vazia também é
    # abandono por demora, mesmo se o fio termina no teto antes
    # do vigia declarar (corrida vista no CI): aviso uma vez.
    if (
        avisos is not None
        and (abandonou or time.monotonic() >= prazo - 0.05)
        and len(retorno) < len(por_album)
    ):
        avisos.append(
            "Capa: busca abandonada "
            + ("por cancelamento" if cancelar is not None and cancelar.is_set() else "por demora")
        )
    return retorno
