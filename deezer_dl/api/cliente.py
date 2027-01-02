"""Cliente unificado do Deezer: catálogo substituível + Gateway (ARL).

Com login ARL, catálogo/busca pelo gateway do player primeiro; a API
pública (``api.deezer.com``, fim anunciado p/ 2027) é só fallback e a
rota sem login. Chart e prévia seguem na pública (sem rota de gateway
provada). A ordem é configurável (``catalog_provider``). Erros nunca
ecoam credenciais.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import httpx
from ultra_core.demora import vigiar, vigiar_async
from ultra_core.http_cliente import make_async_client, make_sync_client

from deezer_dl.api.gateway import HEADERS_CDN, ClienteGateway, _capa_gw, classificar_erro_stream, faixa_de_gw
from deezer_dl.api.models import Album, Faixa, Playlist, ResultadoBusca, titulo_com_versao
from deezer_dl.downloads import criptografia
from deezer_dl.downloads.qualidade import (
    assinatura_audio,
    detectar_drm,
    formato_entregue_confere,
    sanitizar_headers,
)
from deezer_dl.downloads.transferencia import (
    PRAZO_TRANSFERENCIA_CAPA_S,
    PoliticaTransferencia,
    ProgressoTransferencia,
    baixar_url_controlado,
    baixar_url_controlado_async,
    formatar_progresso,
)
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError
from deezer_dl.nucleo.executores import rodar
from deezer_dl.nucleo.explicito import combinar_explicito, explicito_de_status, limpar_marcador

_T = TypeVar("_T")

BASE = "https://api.deezer.com"
_LIMITE_BINARIO = 25 * 1024 * 1024  # capas/prévias: teto defensivo de 25 MiB
_LIMITE_AUDIO = 300 * 1024 * 1024  # FLAC longo: teto defensivo de 300 MiB
# Políticas de transferência: stream completo tem prazo generoso;
# binário público (prévia) é pequeno e não segura o lote. A capa
# tem prazo menor que o teto de espera do lote (180 s): quem espera
# a capa nunca abandona uma transferência ainda dentro do prazo.


def _chamar_gateway_letra(funcao: Any, faixa_id: str, **kwargs: Any) -> Any:
    """Chama o gateway da letra só com os kwargs que ele aceita.

    Dublês/gateway antigo sem ``idioma``/``prazo_s`` seguem
    funcionando; o gateway real recebe idioma alvo e teto.
    """
    import inspect

    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        return funcao(faixa_id)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()):
        return funcao(faixa_id, **kwargs)
    return funcao(faixa_id, **{k: v for k, v in kwargs.items() if k in parametros})


async def _chamar_gateway_letra_async(funcao: Any, faixa_id: str, **kwargs: Any) -> Any:
    import inspect

    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        return await funcao(faixa_id)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()):
        return await funcao(faixa_id, **kwargs)
    return await funcao(faixa_id, **{k: v for k, v in kwargs.items() if k in parametros})


def _sem_traducao_nativa(resultado: Any) -> Any:
    """Remove tradução nativa quando o idioma alvo é vazio.

    Gateway antigo/dublê que ignora ``idioma=""`` pode devolver
    bilíngue: mantém só a primeira linha de cada timestamp e
    pares sem tradução, respeitando a config sem tradução.
    """
    import re

    texto, sincronizada, bilingue, *resto = resultado
    pares = resto[0] if resto else ()
    if not bilingue and not any(tr for _ms, _linha, tr in pares or ()):
        return resultado
    vistos: set[str] = set()
    linhas: list[str] = []
    for bruta in str(texto or "").splitlines():
        achado = re.match(r"^(\[\d+:\d{2}(?:\.\d{1,3})?\])", bruta.strip())
        if achado:
            if achado.group(1) in vistos:
                continue
            vistos.add(achado.group(1))
        linhas.append(bruta)
    pares_limpos = tuple((ms, linha, "") for ms, linha, _tr in pares or ())
    return "\n".join(linhas), sincronizada, False, pares_limpos


def _texto(valor: object) -> str:
    return str(valor) if valor not in (None, "") else ""


def _dict(valor: object) -> dict[str, Any]:
    return valor if isinstance(valor, dict) else {}


def _inteiro(valor: object) -> int | None:
    try:
        return int(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None


def _bool_ou_none(valor: object) -> bool | None:
    return valor if isinstance(valor, bool) else None


def _explicita_publica(dados: dict[str, Any]) -> bool | None:
    """``explicit_content_lyrics`` (status) + ``explicit_lyrics`` (bool).

    Status granular vence (editado=3 é limpo mesmo com bool velho);
    campo ausente/desconhecido degrada p/ ``None`` sem marcar.
    """
    bool_bruto = dados.get("explicit_lyrics")
    return combinar_explicito(
        explicito_de_status(dados.get("explicit_content_lyrics")),
        bool_bruto if isinstance(bool_bruto, bool) else explicito_de_status(bool_bruto),
    )


def _explicita_gw(item: dict[str, Any]) -> bool | None:
    """Gateway: ``EXPLICIT_TRACK_CONTENT`` + ``EXPLICIT_LYRICS`` já na resposta."""
    return combinar_explicito(
        explicito_de_status(item.get("EXPLICIT_TRACK_CONTENT")),
        explicito_de_status(item.get("EXPLICIT_LYRICS")),
    )


def _ano(data: str) -> int | None:
    return _inteiro(data[:4]) if len(data) >= 4 else None


def resultado_de(item: dict[str, Any], tipo: str) -> ResultadoBusca:
    """Item bruto da API pública -> ResultadoBusca enriquecido.

    Só campo que a resposta traz: track traz álbum/duração/explícito/
    rank; album traz ano/nº de faixas; playlist traz criador/nº de
    faixas/duração; artist traz nº de álbuns quando vem (``nb_album``).
    """
    artista = _dict(item.get("artist"))
    criador = _dict(item.get("creator"))
    album = _dict(item.get("album"))
    data = _texto(item.get("release_date"))
    duracao = item.get("duration")
    total = _inteiro(item.get("nb_tracks"))
    if total is None and tipo == "artist":
        total = _inteiro(item.get("nb_album"))
    capa = (
        _texto(item.get("cover_xl"))
        or _texto(item.get("cover_big"))
        or _texto(item.get("picture_xl"))
        or _texto(item.get("picture_big"))
        or _texto(album.get("cover_xl"))
        or _texto(album.get("cover_big"))
    )
    # A pública separa a versão (``title_version``) do título e nem
    # sempre a repete em ``title``: sem recolocar, versões da mesma
    # faixa colidiam no filename/tela (``Um`` remix = ``Um`` live).
    versao_publica = _texto(item.get("title_version")) if tipo == "track" else ""
    return ResultadoBusca(
        id=_texto(item.get("id")),
        tipo=tipo,
        titulo=limpar_marcador(
            titulo_com_versao(_texto(item.get("title")) or _texto(item.get("name")), versao_publica)
        ),
        versao=versao_publica,
        artista=_texto(artista.get("name")) or _texto(criador.get("name")),
        artista_id=_texto(artista.get("id")),
        album=limpar_marcador(_texto(album.get("title"))),
        album_id=_texto(album.get("id")),
        duracao_segundos=float(duracao) if isinstance(duracao, (int, float)) and duracao else None,
        ano=_ano(data),
        data=data,
        explicita=_explicita_publica(item),
        rank=_inteiro(item.get("rank")),
        total_faixas=total,
        capa_url=capa,
        link=_texto(item.get("link")),
        isrc=_texto(item.get("isrc")),
        record_type=_texto(item.get("record_type")).lower(),
        gravadora=_texto(_dict(item.get("label")).get("name")),
    )


def faixa_de(dados: dict[str, Any], album: Album | None = None) -> Faixa:
    artista = _dict(dados.get("artist"))
    album_dados = _dict(dados.get("album"))
    contribuidores = dados.get("contributors")
    compositores: list[str] = []
    artistas: list[str] = []
    creditos: dict[str, list[str]] = {}
    _papeis_credito = {
        "lyricist": "LYRICIST",
        "producer": "PRODUCER",
        "mixer": "MIXER",
        "engineer": "ENGINEER",
        "arranger": "ARRANGER",
        "conductor": "CONDUCTOR",
    }
    if isinstance(contribuidores, list):
        for c in contribuidores:
            if not isinstance(c, dict) or not _texto(c.get("name")):
                continue
            papel = _texto(c.get("role")).lower()
            if papel in ("composer", "compositor"):
                compositores.append(_texto(c.get("name")))
            elif papel in _papeis_credito:
                creditos.setdefault(_papeis_credito[papel], []).append(_texto(c.get("name")))
            elif papel in ("main", "featured", "artist", ""):
                artistas.append(_texto(c.get("name")))
    principal = _texto(artista.get("name"))
    artistas = list(dict.fromkeys([principal, *artistas])) if principal else list(dict.fromkeys(artistas))
    data = _texto(dados.get("release_date")) or (album.data if album else "")
    capa = (
        _texto(album_dados.get("cover_xl"))
        or _texto(album_dados.get("cover_big"))
        or _texto(album_dados.get("cover_medium"))
        or (album.capa_url if album else "")
    )
    bpm = dados.get("bpm")
    versao_publica = _texto(dados.get("title_version"))
    return Faixa(
        id=_texto(dados.get("id")),
        titulo=limpar_marcador(titulo_com_versao(_texto(dados.get("title")), versao_publica)),
        versao=versao_publica,
        artista=_texto(artista.get("name")),
        artista_id=_texto(artista.get("id")),
        album=limpar_marcador(_texto(album_dados.get("title")) or (album.titulo if album else "")),
        album_id=_texto(album_dados.get("id")) or (album.id if album else ""),
        artista_album=(album.artista if album else _texto(artista.get("name"))),
        numero=_inteiro(dados.get("track_position")),
        total_faixas=album.total_faixas if album else None,
        total_faixas_album=album.total_faixas if album else None,
        disco=_inteiro(dados.get("disk_number")),
        duracao_segundos=float(dados["duration"]) if dados.get("duration") else None,
        ano=_ano(data),
        data=data,
        isrc=_texto(dados.get("isrc")),
        explicita=_explicita_publica(dados),
        capa_url=capa,
        compositores=compositores,
        creditos={k: list(dict.fromkeys(v)) for k, v in creditos.items()},
        artistas=artistas,
        artistas_album=list(album.artistas) if album and album.artistas else [],
        record_type=album.record_type if album else "",
        generos=list(album.generos) if album else [],
        genero=album.genero if album else "",
        gravadora=album.gravadora if album else "",
        preview_url=_texto(dados.get("preview")),
        bpm=float(bpm) if bpm else None,
        upc=_texto(dados.get("upc")) or _texto(album_dados.get("upc")) or (album.upc if album else ""),
        link=_texto(dados.get("link")),
        album_link=_texto(album_dados.get("link")) or (album.link if album else ""),
        artista_link=_texto(artista.get("link")) or (album.artista_link if album else ""),
        explicit_content_lyrics=_inteiro(dados.get("explicit_content_lyrics")),
        rank=_inteiro(dados.get("rank")),
    )


def resultado_de_gw(item: dict[str, Any], tipo: str) -> ResultadoBusca:
    """Item ``SNG_/ALB_/ART_/PLAYLIST_`` do gateway -> ResultadoBusca."""
    data = _texto(item.get("DIGITAL_RELEASE_DATE")) or _texto(item.get("PHYSICAL_RELEASE_DATE"))
    duracao = item.get("DURATION")
    explicita = _explicita_gw(item)
    if tipo == "track":
        titulo = _texto(item.get("SNG_TITLE"))
        versao = _texto(item.get("VERSION"))
        titulo = titulo_com_versao(titulo, versao)
        return ResultadoBusca(
            id=_texto(item.get("SNG_ID")),
            tipo=tipo,
            titulo=limpar_marcador(titulo),
            versao=versao,
            artista=_texto(item.get("ART_NAME")),
            artista_id=_texto(item.get("ART_ID")),
            album=limpar_marcador(_texto(item.get("ALB_TITLE"))),
            album_id=_texto(item.get("ALB_ID")),
            duracao_segundos=float(duracao)
            if isinstance(duracao, (int, float)) and duracao
            else _float_texto(duracao),
            ano=_ano(data),
            data=data,
            explicita=explicita,
            rank=_inteiro(item.get("SNG_RANK") or item.get("RANK")),
            capa_url=_capa_gw(_texto(item.get("ALB_PICTURE"))),
            link=f"https://www.deezer.com/track/{item.get('SNG_ID')}" if item.get("SNG_ID") else "",
            isrc=_texto(item.get("ISRC")),
        )
    if tipo == "album":
        total = _inteiro(item.get("NB_SONG") or item.get("NB_TRACKS"))
        return ResultadoBusca(
            id=_texto(item.get("ALB_ID")),
            tipo=tipo,
            titulo=limpar_marcador(_texto(item.get("ALB_TITLE"))),
            artista=_texto(item.get("ART_NAME")),
            artista_id=_texto(item.get("ART_ID")),
            explicita=explicita,
            duracao_segundos=_float_texto(duracao),
            ano=_ano(data),
            data=data,
            total_faixas=total,
            capa_url=_capa_gw(_texto(item.get("ALB_PICTURE"))),
            link=f"https://www.deezer.com/album/{item.get('ALB_ID')}" if item.get("ALB_ID") else "",
            record_type="single" if _texto(item.get("TYPE")) == "0" else "",
            gravadora=_texto(item.get("LABEL_NAME") or item.get("LABEL")),
        )
    if tipo == "artist":
        return ResultadoBusca(
            id=_texto(item.get("ART_ID")),
            tipo=tipo,
            titulo=_texto(item.get("ART_NAME")),
            total_faixas=_inteiro(item.get("NB_ALBUM") or item.get("NB_ALBUNS")),
            capa_url=_capa_gw(_texto(item.get("ART_PICTURE")), tipo="artist"),
            link=f"https://www.deezer.com/artist/{item.get('ART_ID')}" if item.get("ART_ID") else "",
        )
    return ResultadoBusca(
        id=_texto(item.get("PLAYLIST_ID")),
        tipo="playlist",
        titulo=_texto(item.get("TITLE")),
        artista=_texto(item.get("PARENT_USERNAME") or item.get("USER_NAME")),
        duracao_segundos=_float_texto(duracao),
        total_faixas=_inteiro(item.get("NB_SONG") or item.get("NB_TRACKS")),
        capa_url=_capa_gw(_texto(item.get("PLAYLIST_PICTURE")), tipo="playlist"),
        link=f"https://www.deezer.com/playlist/{item.get('PLAYLIST_ID')}" if item.get("PLAYLIST_ID") else "",
    )


def _float_texto(valor: object) -> float | None:
    try:
        numero = float(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None
    return numero or None


def normalizar_catalog_provider(valor: object) -> str:
    """``gateway,publica`` (padrão) | ``publica,gateway`` | um só."""
    aliases = {
        "gateway": "gateway",
        "gw": "gateway",
        "publica": "publica",
        "public": "publica",
        "api-publica": "publica",
        "api_publica": "publica",
    }
    fontes = [aliases.get(f.strip().lower(), "") for f in str(valor or "").split(",") if f.strip()]
    if not fontes or "" in fontes or len(set(fontes)) != len(fontes):
        raise DeezerUltraError(
            f"catalog_provider inválido: {valor!r} (use gateway,publica | publica,gateway | gateway | publica)"
        )
    return ",".join(fontes)


_INSTANTES_API: list[float] = []
_TRAVA_API = threading.Lock()


class _Limitador:
    """50 requisições / 5 s por processo (limite público documentado).

    Janela deslizante simples com trava: workers paralelos dividem o
    mesmo orçamento em vez de cada um estourar o limite sozinho.
    Espera conhecida longa avisa pela vigia de demora do núcleo.
    """

    def __init__(self, maximo: int = 50, janela: float = 5.0, por_minuto: int = 0) -> None:
        # Janela curta documentada (50/5s) E teto configurado
        # ``requests_per_minute`` (janela de 60s): vale o mais
        # restritivo, nunca só um deles.
        self._janelas = [(maximo, janela)]
        if por_minuto and por_minuto > 0:
            self._janelas.append((int(por_minuto), 60.0))
        # Histórico compartilhado no processo: cliente novo por item
        # da fila não reinicia a janela (50/5s nem requests/min).
        self._instantes = _INSTANTES_API
        self._trava = _TRAVA_API

    def _tentar_reservar(self) -> tuple[float, str]:
        with self._trava:
            agora = time.monotonic()
            maior_janela = max(janela for _m, janela in self._janelas)
            self._instantes[:] = [i for i in self._instantes if agora - i < maior_janela]
            espera = 0.0
            motivo = ""
            for maximo, janela in self._janelas:
                recentes = [i for i in self._instantes if agora - i < janela]
                if len(recentes) >= maximo:
                    candidata = janela - (agora - recentes[0])
                    if candidata > espera:
                        espera = candidata
                        motivo = f"limite de {maximo} requisições em {janela:.0f} s"
            if espera <= 0:
                self._instantes.append(agora)
            return espera, motivo

    def esperar(self) -> None:
        while True:
            espera, motivo = self._tentar_reservar()
            if espera <= 0:
                return
            with vigiar(
                "aguardando limite da API do Deezer",
                servico="Deezer",
                espera_conhecida=espera,
                motivo=motivo,
            ):
                time.sleep(min(espera, 60.0))

    async def esperar_async(self) -> None:
        while True:
            espera, motivo = self._tentar_reservar()
            if espera <= 0:
                return
            async with vigiar_async(
                "aguardando limite da API do Deezer",
                servico="Deezer",
                espera_conhecida=espera,
                motivo=motivo,
            ):
                await asyncio.sleep(min(espera, 60.0))


def _erro_http_sem_url(exc: httpx.HTTPError) -> str:
    """Status/tipo do erro HTTP, nunca a URL (pode ter token/assinatura)."""
    resposta = getattr(exc, "response", None)
    status = getattr(resposta, "status_code", None)
    if status:
        return f"HTTP {status} [{classificar_erro_stream('', http_status=int(status))}]"
    return type(exc).__name__


class ClienteDeezer:
    def __init__(
        self,
        access_token: str = "",
        *,
        arl: str = "",
        proxy: str = "",
        transporte: httpx.BaseTransport | None = None,
        limite_taxa_bytes: int = 0,
        catalog_provider: str = "gateway,publica",
        retries: int = 5,
        requests_per_minute: int = 240,
    ) -> None:
        self.access_token = access_token
        self._arl = (arl or "").strip()
        self._proxy = proxy or None
        self._transporte = transporte
        self._gateway: ClienteGateway | None = None
        # Cliente HTTP único reutilizado (keep-alive): catálogo, capas
        # e prévias dividem o mesmo pool em vez de abrir conexão por
        # chamada. Criado sob demanda e fechável (fechar/contexto).
        self._http: httpx.Client | None = None
        self._http_trava = threading.Lock()
        self._http_async: httpx.AsyncClient | None = None
        self._http_async_loop: asyncio.AbstractEventLoop | None = None
        # --limit-rate honrado nos bytes que este cliente baixa
        # (prévia/capa); o stream completo é fronteira e não muda aqui.
        self.limite_taxa_bytes = max(0, int(limite_taxa_bytes or 0))
        # Headers do último stream, já sanitizados (allowlist sem
        # credencial/URL assinada) p/ o canário do doctor.
        self.ultimos_headers_stream: dict[str, str] = {}
        # Resolução de cada entrega por ID da faixa (formato pedido/
        # entregue, faixa substituta, tentativas recusadas com
        # categoria): o aviso mostra o motivo real sem misturar
        # faixas do download paralelo.
        self.ultimas_entregas_stream: dict[str, dict[str, Any]] = {}
        self._entregas_trava = threading.Lock()
        self.catalog_provider = normalizar_catalog_provider(catalog_provider)
        # Config honrada (antes morta): ``retries`` é o teto de
        # tentativas da transferência de áudio/prévia (capa/binário
        # limitam a 3) e ``requests_per_minute`` o teto da API.
        self.retries = max(1, int(retries or 5))
        self.requests_per_minute = max(0, int(requests_per_minute or 0))
        self._limitador = _Limitador(por_minuto=self.requests_per_minute)
        self._politica_stream = PoliticaTransferencia(tentativas=self.retries)
        self._politica_binario = PoliticaTransferencia(
            tentativas=max(1, min(3, self.retries)), prazo_total_s=300.0
        )
        self._politica_capa = PoliticaTransferencia(
            tentativas=max(1, min(3, self.retries)),
            prazo_total_s=PRAZO_TRANSFERENCIA_CAPA_S,
        )
        # Último fallback de catálogo (fonte que falhou + motivo curto);
        # vazio = a primeira fonte respondeu. Doctor/testes leem daqui.
        self.ultimo_fallback_catalogo: str = ""
        self.ultima_fonte_catalogo: str = ""

    def _cliente_http(self, timeout: float = 30) -> httpx.Client:
        with self._http_trava:
            if self._http is None or self._http.is_closed:
                self._http = make_sync_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=timeout,
                    follow_redirects=True,
                    limits=httpx.Limits(
                        max_connections=16,
                        max_keepalive_connections=8,
                        keepalive_expiry=30.0,
                    ),
                )
            return self._http

    def fechar(self) -> None:
        with self._http_trava:
            if self._http is not None:
                self._http.close()
                self._http = None

    def __enter__(self) -> ClienteDeezer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.fechar()

    def _cliente_http_async(self, timeout: float = 30) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        with self._http_trava:
            if self._http_async is None or self._http_async.is_closed or self._http_async_loop is not loop:
                self._http_async = make_async_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=timeout,
                    follow_redirects=True,
                    limits=httpx.Limits(
                        max_connections=16,
                        max_keepalive_connections=8,
                        keepalive_expiry=30.0,
                    ),
                )
                self._http_async_loop = loop
            return self._http_async

    async def fechar_async(self) -> None:
        with self._http_trava:
            cliente, self._http_async = self._http_async, None
            self._http_async_loop = None
        if cliente is not None:
            await cliente.aclose()

    async def __aenter__(self) -> ClienteDeezer:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.fechar_async()

    @property
    def tem_arl(self) -> bool:
        return bool(self._arl)

    @property
    def gateway(self) -> ClienteGateway:
        if not self._arl:
            raise AuthError("sem login ARL: rode `dzdl login` para baixar faixas completas")
        if self._gateway is None:
            self._gateway = ClienteGateway(
                self._arl,
                proxy=self._proxy or "",
                transporte=self._transporte,
                limitador=self._limitador,
            )
        return self._gateway

    def validar_arl(self, arl: str) -> dict[str, Any]:
        """Valida uma sessão ARL via ``deezer.getUserData`` sem ecoar a credencial."""
        info = self.validar_arl_completo(arl)
        return {"id": info["id"], "name": info["name"]}

    def validar_arl_completo(self, arl: str) -> dict[str, Any]:
        """Valida uma sessão ARL e devolve dados da conta + capacidades de stream."""
        gw = ClienteGateway(arl, proxy=self._proxy or "", transporte=self._transporte)
        usuario = gw.get_user_data()
        return {
            "id": usuario.id,
            "name": usuario.name,
            "can_stream_hq": usuario.can_stream_hq,
            "can_stream_lossless": usuario.can_stream_lossless,
            # Sem campo inventado: só lê se o gateway um dia expuser.
            "can_stream_hires": _bool_ou_none(getattr(usuario, "can_stream_hires", None)),
            "country": usuario.country,
            "offer_name": usuario.offer_name,
            "loved_tracks_id": usuario.loved_tracks_id,
        }

    def _get(self, caminho: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        consulta = dict(params or {})
        if self.access_token:
            consulta["access_token"] = self.access_token
        self._limitador.esperar()
        try:
            with vigiar("consultando a API do Deezer", servico="Deezer", item=caminho):
                resposta = self._cliente_http(30).get(BASE + caminho, params=consulta)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha de rede na API do Deezer: {_erro_http_sem_url(exc)}") from exc
        try:
            dados = resposta.json()
        except ValueError:
            dados = None
        if not isinstance(dados, dict):
            raise DeezerUltraError(f"resposta inesperada da API do Deezer (HTTP {resposta.status_code})")
        erro = dados.get("error")
        if isinstance(erro, dict) and erro:
            mensagem = _texto(erro.get("message")) or _texto(erro.get("type"))
            if "token" in mensagem.lower() or _texto(erro.get("code")) in ("300", "200"):
                raise AuthError("sessão recusada pelo Deezer; rode `dzdl login` de novo")
            raise DeezerUltraError(f"API do Deezer: {mensagem or 'erro sem mensagem'}")
        if resposta.status_code in (404, 410) and caminho not in ("/user/me",):
            # A Deezer anunciou o fim da API pública para 2027: 404/410
            # em rota conhecida pode ser item ausente OU API desligada;
            # a mensagem cobre os dois sem inventar diagnóstico.
            raise DeezerUltraError(
                f"API do Deezer: HTTP {resposta.status_code} em {caminho} "
                "(item não encontrado ou API pública indisponível/desligada; "
                "confira o link e tente de novo mais tarde)"
            )
        if resposta.status_code == 429:
            raise DeezerUltraError(
                "API do Deezer: limite de requisições atingido (HTTP 429); aguarde e tente de novo"
            )
        if resposta.status_code >= 400:
            raise DeezerUltraError(f"API do Deezer: HTTP {resposta.status_code}")
        return dados

    def _paginas(self, caminho: str, limite: int) -> list[dict[str, Any]]:
        itens: list[dict[str, Any]] = []
        indice = 0
        while len(itens) < limite:
            dados = self._get(caminho, {"index": indice, "limit": min(100, limite - len(itens))})
            pagina = dados.get("data")
            if not isinstance(pagina, list) or not pagina:
                break
            novos = [i for i in pagina if isinstance(i, dict)]
            if not novos:
                break
            itens.extend(novos)
            indice += len(pagina)
            if not dados.get("next"):
                break
        return itens[:limite]

    def _catalogo(self, operacao: str, via_gateway: Callable[[], _T], via_publica: Callable[[], _T]) -> _T:
        """Roteia catálogo pela ordem configurada, com fallback claro.

        Gateway exige ARL (sem login é pulado com motivo registrado);
        se a primeira fonte falhar e houver outra, usa a outra e
        registra ``ultimo_fallback_catalogo``. Fonte única que falha
        levanta o erro dela, sem mascarar.
        """
        fontes: dict[str, Callable[[], _T]] = {"gateway": via_gateway, "publica": via_publica}
        ordem = self.catalog_provider.split(",")
        motivos: list[str] = []
        for indice, fonte in enumerate(ordem):
            if fonte == "gateway" and not self._arl:
                motivos.append("gateway: sem login ARL")
                continue
            try:
                resultado = fontes[fonte]()
            except DeezerUltraError as exc:
                motivos.append(f"{fonte}: {exc}")
                if indice == len(ordem) - 1:
                    if len(motivos) > 1:
                        raise DeezerUltraError(
                            f"catálogo ({operacao}) falhou nas fontes tentadas: " + "; ".join(motivos)
                        ) from exc
                    raise
                continue
            self.ultima_fonte_catalogo = fonte
            self.ultimo_fallback_catalogo = "; ".join(motivos)
            return resultado
        raise DeezerUltraError(
            f"catálogo ({operacao}) indisponível: " + "; ".join(motivos or ["sem fonte configurada"])
        )

    def _pode_enriquecer_publica(self) -> bool:
        return self.ultima_fonte_catalogo == "gateway" and "publica" in self.catalog_provider.split(",")

    @staticmethod
    def _album_incompleto(album: Album) -> bool:
        return not (
            album.genero
            and album.data
            and album.ano
            and album.gravadora
            and album.upc
            and album.record_type
            and album.explicita is not None
            and all(faixa.explicita is not None for faixa in album.faixas)
        )

    @staticmethod
    def _completar_explicita(album: Album, publico: Album) -> None:
        """Explícito que o gateway omitiu completa na pública, por ID.

        Álbum parcialmente explícito não marca faixa nenhuma: só o
        campo da própria faixa (mesmo ID) preenche ``explicita``.
        """
        if album.explicita is None:
            album.explicita = publico.explicita
        por_id = {faixa.id: faixa for faixa in publico.faixas if faixa.id}
        for faixa in album.faixas:
            correspondente = por_id.get(faixa.id)
            if correspondente is None:
                continue
            if faixa.explicita is None:
                faixa.explicita = correspondente.explicita
            if faixa.explicit_content_lyrics is None:
                faixa.explicit_content_lyrics = correspondente.explicit_content_lyrics

    @staticmethod
    def _completar_faixa(faixa: Faixa, album: Album) -> None:
        """Só preenche o que falta; valor existente nunca é apagado."""
        faixa.generos = faixa.generos or list(album.generos)
        faixa.genero = faixa.genero or album.genero
        faixa.gravadora = faixa.gravadora or album.gravadora
        faixa.upc = faixa.upc or album.upc
        faixa.data = faixa.data or album.data
        faixa.ano = faixa.ano or album.ano
        faixa.total_faixas = faixa.total_faixas or album.total_faixas
        faixa.total_faixas_album = faixa.total_faixas_album or album.total_faixas
        faixa.capa_url = faixa.capa_url or album.capa_url
        faixa.album = faixa.album or album.titulo
        faixa.artista_album = faixa.artista_album or album.artista

    def _enriquecer_album(self, album: Album) -> Album:
        """Gateway sem gênero/data/gravadora/UPC completa na pública.

        Uma requisição por álbum; tracklist/tags/painel/pasta param
        de mostrar Unknown Genre/Unknown Date e ano vazio. Falha da
        pública mantém o que o gateway deu, sem apagar nada.
        """
        if not self._pode_enriquecer_publica() or not album.id or not self._album_incompleto(album):
            return album
        try:
            publico = self._album_info_publica(album.id)
        except Exception:
            return album
        # Explícito omitido pelo gateway só a tracklist pública
        # prova por faixa; falha dela não perde os metadados.
        if any(faixa.explicita is None for faixa in album.faixas):
            try:
                publico.faixas = self._album_publico(album.id).faixas
            except Exception:
                pass
        album.generos = album.generos or list(publico.generos)
        album.genero = album.genero or publico.genero
        album.data = album.data or publico.data
        album.ano = album.ano or publico.ano
        album.gravadora = album.gravadora or publico.gravadora
        album.upc = album.upc or publico.upc
        album.record_type = album.record_type or publico.record_type
        album.total_faixas = album.total_faixas or publico.total_faixas
        album.capa_url = album.capa_url or publico.capa_url
        album.duracao_segundos = album.duracao_segundos or publico.duracao_segundos
        self._completar_explicita(album, publico)
        for faixa in album.faixas:
            self._completar_faixa(faixa, album)
        self.ultimo_fallback_catalogo = "metadados: API pública"
        return album

    def _enriquecer_faixas(self, faixas: list[Faixa]) -> list[Faixa]:
        """Faixa/playlist do gateway: completa por álbum, 1 req/álbum."""
        if not self._pode_enriquecer_publica():
            return faixas
        por_album: dict[str, list[Faixa]] = {}
        for faixa in faixas:
            if faixa.album_id and not (
                faixa.genero
                and faixa.data
                and faixa.ano
                and faixa.gravadora
                and faixa.upc
                and faixa.explicita is not None
            ):
                por_album.setdefault(faixa.album_id, []).append(faixa)
        completou = False
        for album_id, grupo in por_album.items():
            try:
                if any(faixa.explicita is None for faixa in grupo):
                    publico = self._album_publico(album_id)
                else:
                    publico = self._album_info_publica(album_id)
            except Exception:
                continue
            # Explícito por ID da própria faixa, nunca pelo álbum.
            por_id = {f.id: f for f in publico.faixas if f.id}
            for faixa in grupo:
                self._completar_faixa(faixa, publico)
                correspondente = por_id.get(faixa.id)
                if correspondente is not None and faixa.explicita is None:
                    faixa.explicita = correspondente.explicita
                    if faixa.explicit_content_lyrics is None:
                        faixa.explicit_content_lyrics = correspondente.explicit_content_lyrics
            completou = True
        # Faixa avulsa sem álbum: explícito omitido completa na faixa pública.
        for faixa in faixas:
            if faixa.explicita is None and not faixa.album_id and faixa.id:
                try:
                    publica = self._faixa_publica(faixa.id)
                except Exception:
                    continue
                faixa.explicita = publica.explicita
                if faixa.explicit_content_lyrics is None:
                    faixa.explicit_content_lyrics = publica.explicit_content_lyrics
                completou = True
        if completou:
            self.ultimo_fallback_catalogo = "metadados: API pública"
        return faixas

    # -- catálogo (gateway primeiro com ARL; pública fallback/sem login) --
    def _buscar_publica(
        self, termo: str, tipo: str = "track", limite: int = 25, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        """Busca paginada (``index``/``limit`` da API pública).

        ``limite`` é o total desejado a partir de ``indice``; páginas
        de até 100 são pedidas até juntar o total, a API acabar
        (sem ``next``/página vazia) ou repetir item já visto.
        """
        caminho = "/search" if tipo == "track" else f"/search/{tipo}"
        total = max(1, int(limite))
        saida: list[ResultadoBusca] = []
        vistos: set[str] = set()
        posicao = max(0, int(indice))
        while len(saida) < total:
            dados = self._get(caminho, {"q": termo, "index": posicao, "limit": min(100, total - len(saida))})
            pagina = [i for i in dados.get("data") or [] if isinstance(i, dict)]
            if not pagina:
                break
            novos = 0
            for item in pagina:
                resultado = resultado_de(item, tipo)
                if resultado.id and resultado.id in vistos:
                    continue
                vistos.add(resultado.id)
                saida.append(resultado)
                novos += 1
            posicao += len(pagina)
            if not dados.get("next") or novos == 0:
                break
        return saida[:total]

    def _faixa_publica(self, faixa_id: str) -> Faixa:
        return faixa_de(self._get(f"/track/{faixa_id}"))

    def _album_info_publica(self, album_id: str) -> Album:
        """Metadados do álbum (sem faixas): total/UPC p/ capa Apple.

        Uma requisição só; ``album()`` completa com as faixas.
        """
        dados = self._get(f"/album/{album_id}")
        artista = _dict(dados.get("artist"))
        generos = dados.get("genres")
        lista_generos: list[str] = []
        if isinstance(generos, dict) and isinstance(generos.get("data"), list):
            lista_generos = list(
                dict.fromkeys(
                    _texto(g.get("name"))
                    for g in generos["data"]
                    if isinstance(g, dict) and _texto(g.get("name"))
                )
            )
        genero = ", ".join(lista_generos)
        album = Album(
            id=_texto(dados.get("id")),
            titulo=limpar_marcador(_texto(dados.get("title"))),
            artista=_texto(artista.get("name")),
            artista_id=_texto(artista.get("id")),
            ano=_ano(_texto(dados.get("release_date"))),
            data=_texto(dados.get("release_date")),
            capa_url=_texto(dados.get("cover_xl")) or _texto(dados.get("cover_big")),
            generos=lista_generos,
            genero=genero,
            gravadora=_texto(dados.get("label")),
            total_faixas=_inteiro(dados.get("nb_tracks")),
            upc=_texto(dados.get("upc")),
            link=_texto(dados.get("link")),
            artista_link=_texto(artista.get("link")),
            duracao_segundos=float(dados["duration"]) if dados.get("duration") else None,
            record_type=_texto(dados.get("record_type")).lower(),
            explicita=_explicita_publica(dados),
        )
        return album

    def _album_publico(self, album_id: str) -> Album:
        album = self._album_info_publica(album_id)
        faixas_brutas = self._paginas(f"/album/{album_id}/tracks", 1000)
        if album.total_faixas and len(faixas_brutas) < album.total_faixas:
            raise DeezerUltraError(
                f"álbum parcial na API pública ({len(faixas_brutas)}/{album.total_faixas} faixas)"
            )
        album.faixas = [faixa_de(f, album) for f in faixas_brutas]
        for i, faixa in enumerate(album.faixas, 1):
            if faixa.numero is None:
                faixa.numero = i
            if faixa.total_faixas is None:
                faixa.total_faixas = len(album.faixas)
        return album

    def _artista_publico(self, artista_id: str) -> dict[str, Any]:
        return self._get(f"/artist/{artista_id}")

    def _artista_albuns_publico(
        self, artista_id: str, limite: int = 100, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        itens = self._paginas(f"/artist/{artista_id}/albums", indice + limite)[indice:]
        return [resultado_de(a, "album") for a in itens]

    def _album_faixas_publico(self, album_id: str, limite: int = 1000) -> list[ResultadoBusca]:
        """Faixas do álbum p/ drill-down (sem baixar o álbum inteiro)."""
        return [resultado_de(f, "track") for f in self._paginas(f"/album/{album_id}/tracks", limite)]

    def _playlist_faixas_publico(self, playlist_id: str, limite: int = 2000) -> list[ResultadoBusca]:
        return [resultado_de(f, "track") for f in self._paginas(f"/playlist/{playlist_id}/tracks", limite)]

    def _playlist_publica(self, playlist_id: str) -> Playlist:
        dados = self._get(f"/playlist/{playlist_id}")
        criador = _dict(dados.get("creator"))
        total = _inteiro(dados.get("nb_tracks"))
        faixas = [faixa_de(f) for f in self._paginas(f"/playlist/{playlist_id}/tracks", 2000)]
        if total and len(faixas) < total:
            raise DeezerUltraError(f"playlist parcial na API pública ({len(faixas)}/{total} faixas)")
        for i, faixa in enumerate(faixas, 1):
            faixa.numero = i
            faixa.total_faixas = len(faixas)
            faixa.playlist_id = _texto(dados.get("id"))
            faixa.playlist_titulo = _texto(dados.get("title"))
        return Playlist(
            id=_texto(dados.get("id")),
            titulo=limpar_marcador(_texto(dados.get("title"))),
            faixas=faixas,
            capa_url=_texto(dados.get("picture_xl")) or _texto(dados.get("picture_big")),
            curador=_texto(criador.get("name")),
            link=_texto(dados.get("link")),
            descricao=_texto(dados.get("description")),
            total_faixas=total,
        )

    # -- catálogo via gateway ---------------------------------------------
    def _buscar_gateway(self, termo: str, tipo: str, limite: int, indice: int) -> list[ResultadoBusca]:
        chave = {"track": "TRACK", "album": "ALBUM", "artist": "ARTIST", "playlist": "PLAYLIST"}.get(tipo)
        if chave is None:
            raise DeezerUltraError(f"tipo de busca sem rota no gateway: {tipo}")
        total = max(1, int(limite))
        saida: list[ResultadoBusca] = []
        vistos: set[str] = set()
        posicao = max(0, int(indice))
        while len(saida) < total:
            dados = self.gateway.search(termo, start=posicao, nb=min(100, total - len(saida)))
            secao = dados.get(chave)
            pagina = secao.get("data") if isinstance(secao, dict) else None
            itens = [i for i in pagina if isinstance(i, dict)] if isinstance(pagina, list) else []
            if not itens:
                break
            novos = 0
            for item in itens:
                resultado = resultado_de_gw(item, tipo)
                if resultado.id and resultado.id in vistos:
                    continue
                vistos.add(resultado.id)
                saida.append(resultado)
                novos += 1
            posicao += len(itens)
            if novos == 0:
                break
        return saida[:total]

    def buscar(
        self, termo: str, tipo: str = "track", limite: int = 25, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        return self._catalogo(
            "busca",
            lambda: self._buscar_gateway(termo, tipo, limite, indice),
            lambda: self._buscar_publica(termo, tipo, limite, indice=indice),
        )

    def faixa(self, faixa_id: str) -> Faixa:
        faixa = self._catalogo(
            "faixa",
            lambda: faixa_de_gw(self.gateway.get_track(faixa_id)),
            lambda: self._faixa_publica(faixa_id),
        )
        return self._enriquecer_faixas([faixa])[0]

    def _album_de_pagina_gw(self, album_id: str, *, com_faixas: bool) -> Album:
        pagina = self.gateway.get_album_page(album_id)
        dados = _dict(pagina.get("DATA"))
        if not dados:
            raise DeezerUltraError(f"álbum {album_id} não retornado pelo gateway Deezer")
        songs = _dict(pagina.get("SONGS"))
        brutas = (
            [i for i in songs.get("data") or [] if isinstance(i, dict)]
            if isinstance(songs.get("data"), list)
            else []
        )
        data = _texto(dados.get("DIGITAL_RELEASE_DATE")) or _texto(dados.get("PHYSICAL_RELEASE_DATE"))
        generos_brutos = dados.get("GENRES") or dados.get("GENRE")
        generos: list[str] = []
        if isinstance(generos_brutos, list):
            generos = [
                _texto(g.get("NAME") or g.get("name")) if isinstance(g, dict) else _texto(g)
                for g in generos_brutos
            ]
            generos = [g for g in generos if g]
        album = Album(
            id=_texto(dados.get("ALB_ID")) or str(album_id),
            titulo=limpar_marcador(_texto(dados.get("ALB_TITLE"))),
            artista=_texto(dados.get("ART_NAME")),
            artista_id=_texto(dados.get("ART_ID")),
            ano=_ano(data),
            data=data,
            capa_url=_capa_gw(_texto(dados.get("ALB_PICTURE"))),
            generos=generos,
            genero=", ".join(generos),
            gravadora=_texto(dados.get("LABEL_NAME") or dados.get("LABEL")),
            total_faixas=_inteiro(dados.get("NB_SONG") or dados.get("NB_TRACKS") or songs.get("total")),
            upc=_texto(dados.get("UPC") or dados.get("ALB_UPC") or dados.get("EAN")),
            link=f"https://www.deezer.com/album/{album_id}",
            artista_link=f"https://www.deezer.com/artist/{dados.get('ART_ID')}"
            if dados.get("ART_ID")
            else "",
            duracao_segundos=_float_texto(dados.get("DURATION")),
            record_type="single" if _texto(dados.get("TYPE")) == "0" else "",
            explicita=_explicita_gw(dados),
        )
        if com_faixas:
            if album.total_faixas and len(brutas) < album.total_faixas:
                completas = self.gateway.get_album_tracks(album_id)
                if len(completas) > len(brutas):
                    brutas = completas
            if album.total_faixas and len(brutas) < album.total_faixas:
                raise DeezerUltraError(
                    f"álbum parcial no gateway ({len(brutas)}/{album.total_faixas} faixas)"
                )
            album.faixas = [faixa_de_gw(item) for item in brutas]
            for i, faixa in enumerate(album.faixas, 1):
                if faixa.numero is None:
                    faixa.numero = i
                faixa.total_faixas = album.total_faixas or len(album.faixas)
                faixa.total_faixas_album = album.total_faixas or len(album.faixas)
                faixa.artista_album = faixa.artista_album or album.artista
                faixa.generos = faixa.generos or list(album.generos)
                faixa.genero = faixa.genero or album.genero
                faixa.gravadora = faixa.gravadora or album.gravadora
                faixa.upc = faixa.upc or album.upc
                faixa.data = faixa.data or album.data
                faixa.ano = faixa.ano or album.ano
                faixa.capa_url = faixa.capa_url or album.capa_url
            if album.total_faixas is None:
                album.total_faixas = len(album.faixas)
        return album

    def album_info(self, album_id: str) -> Album:
        return self._enriquecer_album(
            self._catalogo(
                "álbum",
                lambda: self._album_de_pagina_gw(album_id, com_faixas=False),
                lambda: self._album_info_publica(album_id),
            )
        )

    def album(self, album_id: str) -> Album:
        return self._enriquecer_album(
            self._catalogo(
                "álbum",
                lambda: self._album_de_pagina_gw(album_id, com_faixas=True),
                lambda: self._album_publico(album_id),
            )
        )

    def _artista_gateway(self, artista_id: str) -> dict[str, Any]:
        pagina = self.gateway.get_artist_page(artista_id)
        dados = _dict(pagina.get("DATA"))
        if not dados:
            dados = self.gateway.get_artist_info(artista_id)
        nome = _texto(dados.get("ART_NAME") or dados.get("NAME"))
        if not nome:
            raise DeezerUltraError(f"artista {artista_id} não retornado pelo gateway Deezer")
        albuns = _dict(pagina.get("ALBUMS"))
        return {
            "id": _texto(dados.get("ART_ID")) or str(artista_id),
            "name": nome,
            "picture_xl": _capa_gw(_texto(dados.get("ART_PICTURE")), tipo="artist"),
            "nb_album": _inteiro(albuns.get("total") or dados.get("NB_ALBUM")),
            "link": f"https://www.deezer.com/artist/{artista_id}",
        }

    def artista(self, artista_id: str) -> dict[str, Any]:
        return self._catalogo(
            "artista",
            lambda: self._artista_gateway(artista_id),
            lambda: self._artista_publico(artista_id),
        )

    def _artista_albuns_gateway(self, artista_id: str, limite: int, indice: int) -> list[ResultadoBusca]:
        itens = self.gateway.get_artist_discography(artista_id)
        return [resultado_de_gw(a, "album") for a in itens[indice : indice + limite]]

    def artista_albuns(self, artista_id: str, limite: int = 100, *, indice: int = 0) -> list[ResultadoBusca]:
        albuns = self._catalogo(
            "discografia",
            lambda: self._artista_albuns_gateway(artista_id, limite, indice),
            lambda: self._artista_albuns_publico(artista_id, limite, indice=indice),
        )
        # Gateway não distingue EP: completa só a classificação que
        # falta na pública (filtro --eps não descarta tudo).
        if (
            self.ultima_fonte_catalogo == "gateway"
            and "publica" in self.catalog_provider.split(",")
            and any(not a.record_type for a in albuns)
        ):
            try:
                publicos = {a.id: a for a in self._artista_albuns_publico(artista_id, limite, indice=indice)}
            except DeezerUltraError:
                publicos = {}
            for album in albuns:
                publico = publicos.get(album.id)
                if publico is not None:
                    album.record_type = album.record_type or publico.record_type
                    album.total_faixas = album.total_faixas or publico.total_faixas
            if publicos:
                self.ultimo_fallback_catalogo = "record_type: API pública"
        return albuns

    def album_faixas(self, album_id: str, limite: int = 1000) -> list[ResultadoBusca]:
        return self._catalogo(
            "faixas do álbum",
            lambda: [resultado_de_gw(f, "track") for f in self.gateway.get_album_tracks(album_id)[:limite]],
            lambda: self._album_faixas_publico(album_id, limite),
        )

    def playlist_faixas(self, playlist_id: str, limite: int = 2000) -> list[ResultadoBusca]:
        return self._catalogo(
            "faixas da playlist",
            lambda: [
                resultado_de_gw(f, "track") for f in self.gateway.get_playlist_tracks(playlist_id)[:limite]
            ],
            lambda: self._playlist_faixas_publico(playlist_id, limite),
        )

    def _playlist_gateway(self, playlist_id: str) -> Playlist:
        pagina = self.gateway.get_playlist_info(playlist_id)
        dados = _dict(pagina.get("DATA"))
        songs = _dict(pagina.get("SONGS"))
        brutas = (
            [i for i in songs.get("data") or [] if isinstance(i, dict)]
            if isinstance(songs.get("data"), list)
            else []
        )
        total = _inteiro(dados.get("NB_SONG") or songs.get("total"))
        if total and len(brutas) < total:
            completas = self.gateway.get_playlist_tracks(playlist_id)
            if len(completas) > len(brutas):
                brutas = completas
        if not dados and not brutas:
            raise DeezerUltraError(f"playlist {playlist_id} não retornada pelo gateway Deezer")
        if total and len(brutas) < total:
            raise DeezerUltraError(f"playlist parcial no gateway ({len(brutas)}/{total} faixas)")
        faixas = [faixa_de_gw(item) for item in brutas]
        for i, faixa in enumerate(faixas, 1):
            faixa.numero = i
            faixa.total_faixas = len(faixas)
            faixa.playlist_id = _texto(dados.get("PLAYLIST_ID")) or str(playlist_id)
            faixa.playlist_titulo = _texto(dados.get("TITLE"))
        return Playlist(
            id=_texto(dados.get("PLAYLIST_ID")) or str(playlist_id),
            titulo=_texto(dados.get("TITLE")),
            faixas=faixas,
            capa_url=_capa_gw(_texto(dados.get("PLAYLIST_PICTURE")), tipo="playlist"),
            curador=_texto(dados.get("PARENT_USERNAME") or dados.get("USER_NAME")),
            link=f"https://www.deezer.com/playlist/{playlist_id}",
            descricao=_texto(dados.get("DESCRIPTION")),
            total_faixas=total if total is not None else len(faixas),
        )

    def playlist(self, playlist_id: str) -> Playlist:
        playlist = self._catalogo(
            "playlist",
            lambda: self._playlist_gateway(playlist_id),
            lambda: self._playlist_publica(playlist_id),
        )
        self._enriquecer_faixas(playlist.faixas)
        return playlist

    def chart(self, limite: int = 25) -> list[ResultadoBusca]:
        # Sem rota de chart provada no gateway: pública é a fonte, e
        # catalog_provider=gateway (só) falha claro em vez de inventar.
        if self.catalog_provider == "gateway":
            raise DeezerUltraError("chart sem rota no gateway; use catalog_provider com publica")
        self.ultima_fonte_catalogo = "publica"
        dados = self._get("/chart/0/tracks", {"limit": limite})
        return [resultado_de(t, "track") for t in dados.get("data") or [] if isinstance(t, dict)]

    # -- conta (OAuth ou ARL/Gateway) ---------------------------------------
    def _exigir_login(self) -> None:
        if not self.access_token and not self._arl:
            raise AuthError("sem login: rode `dzdl login` (passo a passo guiado)")

    def usuario(self) -> dict[str, Any]:
        self._exigir_login()
        if self.access_token:
            return self._get("/user/me")
        info = self.gateway.get_user_data()
        return {
            "id": info.id,
            "name": info.name,
            "country": info.country,
            "can_stream_hq": info.can_stream_hq,
            "can_stream_lossless": info.can_stream_lossless,
            "can_stream_hires": _bool_ou_none(getattr(info, "can_stream_hires", None)),
            "offer_name": info.offer_name,
        }

    def favoritos_faixas(self, limite: int = 1000) -> list[Faixa]:
        self._exigir_login()
        if self.access_token:
            return [faixa_de(f) for f in self._paginas("/user/me/tracks", limite)]
        ids = self.gateway.get_favorite_track_ids(limite=limite)
        if not ids:
            return []
        brutas = self.gateway.get_tracks_by_ids(ids[:limite])
        return [faixa_de_gw(item) for item in brutas]

    def favoritos_albuns(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()

        def via_publica() -> list[ResultadoBusca]:
            if not self.access_token:
                raise AuthError("favoritos pela API pública pedem OAuth; com ARL use o gateway")
            return [resultado_de(a, "album") for a in self._paginas("/user/me/albums", limite)]

        return self._catalogo(
            "álbuns favoritos",
            lambda: [
                resultado_de_gw(a, "album") for a in self.gateway.get_profile_tab("albums", limite=limite)
            ],
            via_publica,
        )

    def favoritos_artistas(self, limite: int = 500) -> list[ResultadoBusca]:
        """Artistas favoritos: gateway (perfil) primeiro, OAuth fallback."""
        self._exigir_login()

        def via_publica() -> list[ResultadoBusca]:
            if not self.access_token:
                raise AuthError("favoritos pela API pública pedem OAuth; com ARL use o gateway")
            return [resultado_de(a, "artist") for a in self._paginas("/user/me/artists", limite)]

        return self._catalogo(
            "artistas favoritos",
            lambda: [
                resultado_de_gw(a, "artist") for a in self.gateway.get_profile_tab("artists", limite=limite)
            ],
            via_publica,
        )

    def minhas_playlists(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()
        if self.access_token:
            return [resultado_de(p, "playlist") for p in self._paginas("/user/me/playlists", limite)]
        playlists = self.gateway.get_user_playlists(limite=limite)
        return [
            ResultadoBusca(
                id=_texto(p.get("PLAYLIST_ID")),
                tipo="playlist",
                titulo=_texto(p.get("TITLE")),
                artista=_texto(p.get("PARENT_USERNAME")),
            )
            for p in playlists
        ]

    def resolver_link_curto(self, url: str) -> str:
        """``link.deezer.com/...`` -> URL final (redirect), sem baixar corpo.

        Só segue redirect dos hosts curtos conhecidos (link.deezer.com,
        deezer.page.link, dzr.page.link, conferidos antes de qualquer
        requisição); destino fora do Deezer é recusado (link curto não
        vira oráculo de URL qualquer).
        """
        from urllib.parse import urlparse as _urlparse

        from deezer_dl.api.referencia import eh_link_curto

        host_inicial = (_urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
        if not eh_link_curto(url):
            raise DeezerUltraError(f"link curto fora do Deezer: {host_inicial or url}")
        alvo = url if "://" in url else f"https://{url}"
        self._limitador.esperar()
        try:
            with vigiar("resolvendo link curto do Deezer", servico="Deezer"):
                resposta = self._cliente_http(30).head(alvo)
                final = str(resposta.url)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(
                f"falha ao resolver link curto do Deezer: {_erro_http_sem_url(exc)}"
            ) from exc
        from urllib.parse import urlparse

        host = (urlparse(final).hostname or "").lower()
        if host != "deezer.com" and not host.endswith(".deezer.com"):
            raise DeezerUltraError(f"link curto resolveu para fora do Deezer: {host or final}")
        return final

    @property
    def pode_buscar_letra(self) -> bool:
        """Nativa exige ARL: sem login não reserva tempo do teto."""
        return bool(self._arl)

    def buscar_letra(self, faixa_id: str) -> tuple[str, bool]:
        texto, sincronizada, _bilingue, _pares = self.buscar_letra_detalhada(faixa_id)
        return texto, sincronizada

    def buscar_letra_detalhada(
        self, faixa_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """Prazo absoluto: retoma no vencimento, tardio descartado."""
        if prazo_s is None:
            return self._buscar_letra_detalhada(faixa_id, idioma=idioma, prazo_s=None)
        if prazo_s <= 0:
            return "", False, False, ()
        caixa: dict[str, Any] = {}

        def alvo() -> None:
            try:
                caixa["resultado"] = self._buscar_letra_detalhada(faixa_id, idioma=idioma, prazo_s=prazo_s)
            except BaseException as exc:  # repassa no fio chamador
                caixa["erro"] = exc

        fio = threading.Thread(target=alvo, name="dzdl-letra-cliente", daemon=True)
        fio.start()
        fio.join(max(0.0, float(prazo_s)))
        if fio.is_alive():
            return "", False, False, ()
        if "erro" in caixa:
            raise caixa["erro"]
        return caixa.get("resultado", ("", False, False, ()))

    def _buscar_letra_detalhada(
        self, faixa_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """Letra Deezer: GraphQL sincronizada traduzida, gw fallback.

        Identidade exata pelo ID da faixa (ISRC/UPC da cascata
        identificam as demais fontes). ``idioma`` é o alvo da
        tradução (``Accept-Language`` do GraphQL); ``prazo_s`` é o
        teto da fonte na cascata: GraphQL e fallback gw-light
        dividem o mesmo orçamento, sem comer o tempo dos
        provedores externos/Google. Sem ARL/sem resultado:
        ``("", False, False)``; segredo nunca sai daqui.
        """
        if not self._arl or not faixa_id:
            return "", False, False, ()
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        reserva_plana: tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]] = (
            "",
            False,
            False,
            (),
        )
        try:
            resultado = _chamar_gateway_letra(
                self.gateway.get_lyrics_graphql, faixa_id, idioma=idioma, prazo_s=_restante()
            )
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            if not str(idioma or "").strip():
                resultado = _sem_traducao_nativa(resultado)
            if resultado[0] and resultado[1]:
                return resultado
            if resultado[0]:
                # Plana do GraphQL não bloqueia sincronizada do
                # gateway (devin PR #42): reserva e consulta.
                reserva_plana = resultado
        except Exception:
            pass  # GraphQL é extra: gw-light segue como antes
        if prazo_s is not None and (_restante() or 0.0) <= 0:
            return reserva_plana  # teto da fonte gasto: sem nova rede
        try:
            texto, sincronizada = _chamar_gateway_letra(
                self.gateway.get_lyrics, faixa_id, prazo_s=_restante()
            )
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return reserva_plana
            if texto and (sincronizada or not reserva_plana[0]):
                return texto, sincronizada, False, ()
        except Exception:
            pass  # fallback é extra: prazo/erro não derruba a letra
        return reserva_plana

    # -- binários públicos e stream completo -------------------------------
    def baixar_bytes(
        self,
        url: str,
        *,
        limite: int = _LIMITE_BINARIO,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | None = None,
        politica: PoliticaTransferencia | None = None,
    ) -> bytes:
        """Baixa arquivo com controle de transferência (timeout por
        fase, stall, retry com Range, progresso), no cliente
        reutilizado (keep-alive) e com --limit-rate quando ligado."""
        return baixar_url_controlado(
            self._cliente_http(),
            url,
            limite_bytes=limite,
            politica=politica or self._politica_binario,
            progresso=progresso,
            cancelar=cancelar,
            limite_taxa_bytes=self.limite_taxa_bytes,
        )

    def baixar_capa(
        self,
        url: str,
        *,
        cancelar: threading.Event | None = None,
    ) -> bytes:
        return self.baixar_bytes(url, cancelar=cancelar, politica=self._politica_capa)

    def baixar_preview(
        self,
        faixa: Faixa,
        *,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | None = None,
    ) -> bytes:
        if not faixa.preview_url and "publica" in self.catalog_provider.split(","):
            # Prévia só existe na pública: completa só esse campo,
            # sem trocar os metadados que vieram do gateway.
            publica = self._faixa_publica(faixa.id)
            faixa.preview_url = publica.preview_url
            self.ultimo_fallback_catalogo = "prévia: URL da API pública"
        if not faixa.preview_url:
            raise DeezerUltraError(f"faixa {faixa.id} sem prévia oficial (URL só da API pública)")
        if progresso is None and cancelar is None:
            return self.baixar_bytes(faixa.preview_url)
        return self.baixar_bytes(faixa.preview_url, progresso=progresso, cancelar=cancelar)

    def baixar_stream_completo(
        self,
        faixa: Faixa,
        *,
        qualidade: int = 2,
        allow_fallback: bool = True,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | None = None,
    ) -> tuple[bytes, str, str, str]:
        """Baixa e descriptografa o stream completo autorizado pelo plano.

        Devolve ``(audio_bytes, qualidade_real, extensao, codec)``.
        A transferência é controlada (timeout por fase, stall, retry
        com retomada Range, progresso real, cancelamento) e vigiada:
        demora aparece na linha viva com bytes/velocidade/tentativa,
        nunca "Baixando" mudo. URL assinada expirada (401/403/410) é
        resolvida de novo entre tentativas.
        """
        if qualidade not in (0, 1, 2, 3):
            raise DeezerUltraError(f"qualidade inválida: {qualidade} (use 0, 1, 2 ou 3)")
        criptografia.exigir_backend()
        gw = self.gateway
        item = f"{faixa.artista} — {faixa.titulo}".strip(" —") or faixa.id
        with vigiar("baixando faixa", servico="Deezer", item=item) as espera:
            bytes_vistos = 0

            def _progresso(prog: ProgressoTransferencia) -> None:
                nonlocal bytes_vistos
                if prog.baixados > 0 and not bytes_vistos:
                    from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

                    _marco_debug("primeiro-byte", f"faixa={faixa.id}")
                # Bytes fluindo não é demora (igual qobuz/tidal: a
                # árvore/progresso já mostra vida); "Aguardando" só
                # em stall/retry real, sem byte novo.
                if prog.estado == "baixando" and prog.baixados > bytes_vistos:
                    espera.registrar_bytes()
                bytes_vistos = max(bytes_vistos, prog.baixados)
                motivo = {
                    "aguardando": "reconectando",
                    "baixando": "rede",
                    "concluido": "rede",
                }.get(prog.estado, "rede")
                if "HTTP 429" in prog.motivo:
                    motivo = "limite"
                elif "HTTP 5" in prog.motivo:
                    motivo = "servidor_instavel"
                espera.atualizar(
                    item=f"{item} · {formatar_progresso(prog)}",
                    motivo=motivo,
                    tentativa=prog.tentativa,
                    total_tentativas=prog.total_tentativas,
                )
                if progresso is not None:
                    progresso(prog)

            def _resolver() -> tuple[str, str, str, str, str]:
                # Fase antes do primeiro byte nomeada já: token/
                # Media API demorando não é ``Baixando`` mudo.
                _progresso(
                    ProgressoTransferencia(
                        0, None, 0.0, None, 1, self.retries, "aguardando", "resolvendo stream"
                    )
                )
                if qualidade == 3:
                    # Token fresco principal+FALLBACK: foi assim que o
                    # FLAC_24 liberou no teste real; token de catálogo
                    # pode estar velho p/ o formato Hi-Res.
                    track_data = gw.get_track(faixa.id)
                elif faixa.track_token:
                    track_data = {
                        "SNG_ID": faixa.id,
                        "TRACK_TOKEN": faixa.track_token,
                        "FILESIZE_FLAC_24": faixa.filesize_flac_24,
                    }
                    if faixa.fallback_token:
                        track_data["FALLBACK"] = {
                            "SNG_ID": faixa.fallback_id or faixa.id,
                            "TRACK_TOKEN": faixa.fallback_token,
                            "FILESIZE_FLAC_24": faixa.fallback_filesize_flac_24,
                        }
                else:
                    track_data = gw.get_track(faixa.id)
                resolvido = gw.resolve_stream_url(
                    track_data,
                    qualidade,
                    allow_fallback=allow_fallback,
                    cancelar=cancelar,
                )
                with self._entregas_trava:
                    self.ultimas_entregas_stream[faixa.id] = {
                        **gw.ultima_resolucao_stream,
                        "qualidade_pedida": qualidade,
                        "allow_fallback": allow_fallback,
                    }
                return resolvido

            url, formato_api, extensao, rotulo, track_id_efetivo = _resolver()

            def _renovar(_tentativa: int, categoria: str) -> tuple[str, str] | None:
                # Só URL expirada/recusada resolve de novo; falha de
                # rede retoma na mesma URL com Range.
                nonlocal url, formato_api, extensao, rotulo, track_id_efetivo
                if categoria != "acesso":
                    return None
                url, formato_api, extensao, rotulo, track_id_efetivo = _resolver()
                # Chave do conteúdo: formato/faixa diferentes descartam
                # o parcial cifrado (emenda corromperia o áudio).
                return url, f"{formato_api}:{track_id_efetivo}"

            with make_sync_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=self._politica_stream.timeout_httpx(),
                follow_redirects=True,
            ) as cliente:
                bruto = baixar_url_controlado(
                    cliente,
                    url,
                    limite_bytes=_LIMITE_AUDIO,
                    politica=self._politica_stream,
                    progresso=_progresso,
                    cancelar=cancelar,
                    renovar_url=_renovar,
                    headers_extra=HEADERS_CDN,
                    range_inicial=True,
                    chave_conteudo_inicial=f"{formato_api}:{track_id_efetivo}",
                    ao_responder=lambda headers: setattr(
                        self, "ultimos_headers_stream", sanitizar_headers(headers)
                    ),
                )
        if not bruto:
            raise DeezerUltraError(f"stream vazio recebido para a faixa {faixa.id}")
        # Se a faixa tiver caído para FALLBACK, a chave Blowfish usa o ID efetivo!
        chave = criptografia.gerar_chave_blowfish(track_id_efetivo)
        cifrado = (
            "/mobile/" in url
            or "/media/" in url
            or "dzcdn.net" in url
            or formato_api in ("FLAC_24", "FLAC", "MP3_320", "MP3_128")
        )
        if cifrado:
            audio = b"".join(criptografia.descriptografar_stream([bruto], chave))
        else:
            audio = bruto
        audio = criptografia.remover_padding_inicial(audio)
        # DRM novo/estranho: detecta e para, sem bypass nem gravar
        # lixo como se fosse áudio (descriptografia atual intocada).
        marcadores_drm = detectar_drm(audio, self.ultimos_headers_stream)
        if marcadores_drm:
            raise DeezerUltraError(
                "DRM/proteção: stream entregue com DRM detectado ("
                + ", ".join(marcadores_drm)
                + "); nada foi gravado e nenhum contorno é tentado"
            )
        if not formato_entregue_confere(audio, formato_api):
            tipo_conteudo = self.ultimos_headers_stream.get("content-type", "")
            raise DeezerUltraError(
                f"formato entregue não confere: a Media API liberou {formato_api}, "
                f"mas a assinatura do conteúdo é {assinatura_audio(audio)}"
                + (f" (Content-Type: {tipo_conteudo})" if tipo_conteudo else "")
                + "; nada foi gravado e a entrega não conta como sucesso"
            )
        codec = "FLAC" if extensao == ".flac" else "MP3"
        return audio, rotulo, extensao, codec

    async def _faixa_gateway_async(self, faixa_id: str) -> Faixa:
        return faixa_de_gw(await self.gateway.get_track_async(faixa_id))

    async def _album_faixas_gateway_async(self, album_id: str, limite: int) -> list[ResultadoBusca]:
        return [
            resultado_de_gw(f, "track")
            for f in (await self.gateway.get_album_tracks_async(album_id))[:limite]
        ]

    async def _playlist_faixas_gateway_async(self, playlist_id: str, limite: int) -> list[ResultadoBusca]:
        return [
            resultado_de_gw(f, "track")
            for f in (await self.gateway.get_playlist_tracks_async(playlist_id))[:limite]
        ]

    async def _favoritos_gateway_async(self, tab: str, tipo: str, limite: int) -> list[ResultadoBusca]:
        return [
            resultado_de_gw(a, tipo) for a in (await self.gateway.get_profile_tab_async(tab, limite=limite))
        ]

    async def validar_arl_async(self, arl: str) -> dict[str, Any]:
        """Valida uma sessão ARL via ``deezer.getUserData`` sem ecoar a credencial."""
        info = await self.validar_arl_completo_async(arl)
        return {"id": info["id"], "name": info["name"]}

    async def validar_arl_completo_async(self, arl: str) -> dict[str, Any]:
        """Valida uma sessão ARL e devolve dados da conta + capacidades de stream."""
        gw = ClienteGateway(arl, proxy=self._proxy or "", transporte=self._transporte)
        usuario = await gw.get_user_data_async()
        return {
            "id": usuario.id,
            "name": usuario.name,
            "can_stream_hq": usuario.can_stream_hq,
            "can_stream_lossless": usuario.can_stream_lossless,
            # Sem campo inventado: só lê se o gateway um dia expuser.
            "can_stream_hires": _bool_ou_none(getattr(usuario, "can_stream_hires", None)),
            "country": usuario.country,
            "offer_name": usuario.offer_name,
            "loved_tracks_id": usuario.loved_tracks_id,
        }

    async def _get_async(self, caminho: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        consulta = dict(params or {})
        if self.access_token:
            consulta["access_token"] = self.access_token
        await self._limitador.esperar_async()
        try:
            from deezer_dl.nucleo.debug_etapas import etapa_async as _etapa_debug_async

            async with (
                vigiar_async("consultando a API do Deezer", servico="Deezer", item=caminho),
                _etapa_debug_async(f"api-publica {caminho}"),
            ):
                resposta = await self._cliente_http_async(30).get(BASE + caminho, params=consulta)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha de rede na API do Deezer: {_erro_http_sem_url(exc)}") from exc
        try:
            dados = resposta.json()
        except ValueError:
            dados = None
        if not isinstance(dados, dict):
            raise DeezerUltraError(f"resposta inesperada da API do Deezer (HTTP {resposta.status_code})")
        erro = dados.get("error")
        if isinstance(erro, dict) and erro:
            mensagem = _texto(erro.get("message")) or _texto(erro.get("type"))
            if "token" in mensagem.lower() or _texto(erro.get("code")) in ("300", "200"):
                raise AuthError("sessão recusada pelo Deezer; rode `dzdl login` de novo")
            raise DeezerUltraError(f"API do Deezer: {mensagem or 'erro sem mensagem'}")
        if resposta.status_code in (404, 410) and caminho not in ("/user/me",):
            # A Deezer anunciou o fim da API pública para 2027: 404/410
            # em rota conhecida pode ser item ausente OU API desligada;
            # a mensagem cobre os dois sem inventar diagnóstico.
            raise DeezerUltraError(
                f"API do Deezer: HTTP {resposta.status_code} em {caminho} "
                "(item não encontrado ou API pública indisponível/desligada; "
                "confira o link e tente de novo mais tarde)"
            )
        if resposta.status_code == 429:
            raise DeezerUltraError(
                "API do Deezer: limite de requisições atingido (HTTP 429); aguarde e tente de novo"
            )
        if resposta.status_code >= 400:
            raise DeezerUltraError(f"API do Deezer: HTTP {resposta.status_code}")
        return dados

    async def _paginas_async(self, caminho: str, limite: int) -> list[dict[str, Any]]:
        itens: list[dict[str, Any]] = []
        indice = 0
        while len(itens) < limite:
            dados = await self._get_async(caminho, {"index": indice, "limit": min(100, limite - len(itens))})
            pagina = dados.get("data")
            if not isinstance(pagina, list) or not pagina:
                break
            novos = [i for i in pagina if isinstance(i, dict)]
            if not novos:
                break
            itens.extend(novos)
            indice += len(pagina)
            if not dados.get("next"):
                break
        return itens[:limite]

    async def _catalogo_async(
        self,
        operacao: str,
        via_gateway: Callable[[], Awaitable[_T]],
        via_publica: Callable[[], Awaitable[_T]],
    ) -> _T:
        """Roteia catálogo pela ordem configurada, com fallback claro.

        Gateway exige ARL (sem login é pulado com motivo registrado);
        se a primeira fonte falhar e houver outra, usa a outra e
        registra ``ultimo_fallback_catalogo``. Fonte única que falha
        levanta o erro dela, sem mascarar.
        """
        fontes: dict[str, Callable[[], Awaitable[_T]]] = {
            "gateway": via_gateway,
            "publica": via_publica,
        }
        ordem = self.catalog_provider.split(",")
        motivos: list[str] = []
        for indice, fonte in enumerate(ordem):
            if fonte == "gateway" and not self._arl:
                motivos.append("gateway: sem login ARL")
                continue
            try:
                # Seam síncrono legado também vale: só aguarda corrotina.
                bruto: Any = fontes[fonte]()
                resultado = await bruto if asyncio.iscoroutine(bruto) else bruto
            except DeezerUltraError as exc:
                motivos.append(f"{fonte}: {exc}")
                if indice == len(ordem) - 1:
                    if len(motivos) > 1:
                        raise DeezerUltraError(
                            f"catálogo ({operacao}) falhou nas fontes tentadas: " + "; ".join(motivos)
                        ) from exc
                    raise
                continue
            self.ultima_fonte_catalogo = fonte
            self.ultimo_fallback_catalogo = "; ".join(motivos)
            return resultado
        raise DeezerUltraError(
            f"catálogo ({operacao}) indisponível: " + "; ".join(motivos or ["sem fonte configurada"])
        )

    async def _enriquecer_album_async(self, album: Album) -> Album:
        """Gateway sem gênero/data/gravadora/UPC completa na pública.

        Uma requisição por álbum; tracklist/tags/painel/pasta param
        de mostrar Unknown Genre/Unknown Date e ano vazio. Falha da
        pública mantém o que o gateway deu, sem apagar nada.
        """
        if not self._pode_enriquecer_publica() or not album.id or not self._album_incompleto(album):
            return album
        try:
            publico = await self._album_info_publica_async(album.id)
        except Exception:
            return album
        if any(faixa.explicita is None for faixa in album.faixas):
            try:
                publico.faixas = (await self._album_publico_async(album.id)).faixas
            except Exception:
                pass
        album.generos = album.generos or list(publico.generos)
        album.genero = album.genero or publico.genero
        album.data = album.data or publico.data
        album.ano = album.ano or publico.ano
        album.gravadora = album.gravadora or publico.gravadora
        album.upc = album.upc or publico.upc
        album.record_type = album.record_type or publico.record_type
        album.total_faixas = album.total_faixas or publico.total_faixas
        album.capa_url = album.capa_url or publico.capa_url
        album.duracao_segundos = album.duracao_segundos or publico.duracao_segundos
        self._completar_explicita(album, publico)
        for faixa in album.faixas:
            self._completar_faixa(faixa, album)
        self.ultimo_fallback_catalogo = "metadados: API pública"
        return album

    async def _enriquecer_faixas_async(self, faixas: list[Faixa]) -> list[Faixa]:
        """Faixa/playlist do gateway: completa por álbum, 1 req/álbum."""
        if not self._pode_enriquecer_publica():
            return faixas
        por_album: dict[str, list[Faixa]] = {}
        for faixa in faixas:
            if faixa.album_id and not (
                faixa.genero
                and faixa.data
                and faixa.ano
                and faixa.gravadora
                and faixa.upc
                and faixa.explicita is not None
            ):
                por_album.setdefault(faixa.album_id, []).append(faixa)
        completou = False
        for album_id, grupo in por_album.items():
            try:
                if any(faixa.explicita is None for faixa in grupo):
                    publico = await self._album_publico_async(album_id)
                else:
                    publico = await self._album_info_publica_async(album_id)
            except Exception:
                continue
            por_id = {f.id: f for f in publico.faixas if f.id}
            for faixa in grupo:
                self._completar_faixa(faixa, publico)
                correspondente = por_id.get(faixa.id)
                if correspondente is not None and faixa.explicita is None:
                    faixa.explicita = correspondente.explicita
                    if faixa.explicit_content_lyrics is None:
                        faixa.explicit_content_lyrics = correspondente.explicit_content_lyrics
            completou = True
        for faixa in faixas:
            if faixa.explicita is None and not faixa.album_id and faixa.id:
                try:
                    publica = await self._faixa_publica_async(faixa.id)
                except Exception:
                    continue
                faixa.explicita = publica.explicita
                if faixa.explicit_content_lyrics is None:
                    faixa.explicit_content_lyrics = publica.explicit_content_lyrics
                completou = True
        if completou:
            self.ultimo_fallback_catalogo = "metadados: API pública"
        return faixas

    # -- catálogo (gateway primeiro com ARL; pública fallback/sem login) --
    async def _buscar_publica_async(
        self, termo: str, tipo: str = "track", limite: int = 25, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        """Busca paginada (``index``/``limit`` da API pública).

        ``limite`` é o total desejado a partir de ``indice``; páginas
        de até 100 são pedidas até juntar o total, a API acabar
        (sem ``next``/página vazia) ou repetir item já visto.
        """
        caminho = "/search" if tipo == "track" else f"/search/{tipo}"
        total = max(1, int(limite))
        saida: list[ResultadoBusca] = []
        vistos: set[str] = set()
        posicao = max(0, int(indice))
        while len(saida) < total:
            dados = await self._get_async(
                caminho, {"q": termo, "index": posicao, "limit": min(100, total - len(saida))}
            )
            pagina = [i for i in dados.get("data") or [] if isinstance(i, dict)]
            if not pagina:
                break
            novos = 0
            for item in pagina:
                resultado = resultado_de(item, tipo)
                if resultado.id and resultado.id in vistos:
                    continue
                vistos.add(resultado.id)
                saida.append(resultado)
                novos += 1
            posicao += len(pagina)
            if not dados.get("next") or novos == 0:
                break
        return saida[:total]

    async def _faixa_publica_async(self, faixa_id: str) -> Faixa:
        return faixa_de(await self._get_async(f"/track/{faixa_id}"))

    async def _album_info_publica_async(self, album_id: str) -> Album:
        """Metadados do álbum (sem faixas): total/UPC p/ capa Apple.

        Uma requisição só; ``album()`` completa com as faixas.
        """
        dados = await self._get_async(f"/album/{album_id}")
        artista = _dict(dados.get("artist"))
        generos = dados.get("genres")
        lista_generos: list[str] = []
        if isinstance(generos, dict) and isinstance(generos.get("data"), list):
            lista_generos = list(
                dict.fromkeys(
                    _texto(g.get("name"))
                    for g in generos["data"]
                    if isinstance(g, dict) and _texto(g.get("name"))
                )
            )
        genero = ", ".join(lista_generos)
        album = Album(
            id=_texto(dados.get("id")),
            titulo=limpar_marcador(_texto(dados.get("title"))),
            artista=_texto(artista.get("name")),
            artista_id=_texto(artista.get("id")),
            ano=_ano(_texto(dados.get("release_date"))),
            data=_texto(dados.get("release_date")),
            capa_url=_texto(dados.get("cover_xl")) or _texto(dados.get("cover_big")),
            generos=lista_generos,
            genero=genero,
            gravadora=_texto(dados.get("label")),
            total_faixas=_inteiro(dados.get("nb_tracks")),
            upc=_texto(dados.get("upc")),
            link=_texto(dados.get("link")),
            artista_link=_texto(artista.get("link")),
            duracao_segundos=float(dados["duration"]) if dados.get("duration") else None,
            record_type=_texto(dados.get("record_type")).lower(),
            explicita=_explicita_publica(dados),
        )
        return album

    async def _album_publico_async(self, album_id: str) -> Album:
        album = await self._album_info_publica_async(album_id)
        faixas_brutas = await self._paginas_async(f"/album/{album_id}/tracks", 1000)
        if album.total_faixas and len(faixas_brutas) < album.total_faixas:
            raise DeezerUltraError(
                f"álbum parcial na API pública ({len(faixas_brutas)}/{album.total_faixas} faixas)"
            )
        album.faixas = [faixa_de(f, album) for f in faixas_brutas]
        for i, faixa in enumerate(album.faixas, 1):
            if faixa.numero is None:
                faixa.numero = i
            if faixa.total_faixas is None:
                faixa.total_faixas = len(album.faixas)
        return album

    async def _artista_publico_async(self, artista_id: str) -> dict[str, Any]:
        return await self._get_async(f"/artist/{artista_id}")

    async def _artista_albuns_publico_async(
        self, artista_id: str, limite: int = 100, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        itens = (await self._paginas_async(f"/artist/{artista_id}/albums", indice + limite))[indice:]
        return [resultado_de(a, "album") for a in itens]

    async def _album_faixas_publico_async(self, album_id: str, limite: int = 1000) -> list[ResultadoBusca]:
        """Faixas do álbum p/ drill-down (sem baixar o álbum inteiro)."""
        return [
            resultado_de(f, "track") for f in (await self._paginas_async(f"/album/{album_id}/tracks", limite))
        ]

    async def _playlist_faixas_publico_async(
        self, playlist_id: str, limite: int = 2000
    ) -> list[ResultadoBusca]:
        return [
            resultado_de(f, "track")
            for f in (await self._paginas_async(f"/playlist/{playlist_id}/tracks", limite))
        ]

    async def _playlist_publica_async(self, playlist_id: str) -> Playlist:
        dados = await self._get_async(f"/playlist/{playlist_id}")
        criador = _dict(dados.get("creator"))
        total = _inteiro(dados.get("nb_tracks"))
        faixas = [faixa_de(f) for f in (await self._paginas_async(f"/playlist/{playlist_id}/tracks", 2000))]
        if total and len(faixas) < total:
            raise DeezerUltraError(f"playlist parcial na API pública ({len(faixas)}/{total} faixas)")
        for i, faixa in enumerate(faixas, 1):
            faixa.numero = i
            faixa.total_faixas = len(faixas)
            faixa.playlist_id = _texto(dados.get("id"))
            faixa.playlist_titulo = _texto(dados.get("title"))
        return Playlist(
            id=_texto(dados.get("id")),
            titulo=limpar_marcador(_texto(dados.get("title"))),
            faixas=faixas,
            capa_url=_texto(dados.get("picture_xl")) or _texto(dados.get("picture_big")),
            curador=_texto(criador.get("name")),
            link=_texto(dados.get("link")),
            descricao=_texto(dados.get("description")),
            total_faixas=total,
        )

    # -- catálogo via gateway ---------------------------------------------
    async def _buscar_gateway_async(
        self, termo: str, tipo: str, limite: int, indice: int
    ) -> list[ResultadoBusca]:
        chave = {"track": "TRACK", "album": "ALBUM", "artist": "ARTIST", "playlist": "PLAYLIST"}.get(tipo)
        if chave is None:
            raise DeezerUltraError(f"tipo de busca sem rota no gateway: {tipo}")
        total = max(1, int(limite))
        saida: list[ResultadoBusca] = []
        vistos: set[str] = set()
        posicao = max(0, int(indice))
        while len(saida) < total:
            dados = await self.gateway.search_async(termo, start=posicao, nb=min(100, total - len(saida)))
            secao = dados.get(chave)
            pagina = secao.get("data") if isinstance(secao, dict) else None
            itens = [i for i in pagina if isinstance(i, dict)] if isinstance(pagina, list) else []
            if not itens:
                break
            novos = 0
            for item in itens:
                resultado = resultado_de_gw(item, tipo)
                if resultado.id and resultado.id in vistos:
                    continue
                vistos.add(resultado.id)
                saida.append(resultado)
                novos += 1
            posicao += len(itens)
            if novos == 0:
                break
        return saida[:total]

    async def buscar_async(
        self, termo: str, tipo: str = "track", limite: int = 25, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        return await self._catalogo_async(
            "busca",
            lambda: self._buscar_gateway_async(termo, tipo, limite, indice),
            lambda: self._buscar_publica_async(termo, tipo, limite, indice=indice),
        )

    async def faixa_async(self, faixa_id: str) -> Faixa:
        faixa = await self._catalogo_async(
            "faixa",
            lambda: self._faixa_gateway_async(faixa_id),
            lambda: self._faixa_publica_async(faixa_id),
        )
        return (await self._enriquecer_faixas_async([faixa]))[0]

    async def _album_de_pagina_gw_async(self, album_id: str, *, com_faixas: bool) -> Album:
        pagina = await self.gateway.get_album_page_async(album_id)
        dados = _dict(pagina.get("DATA"))
        if not dados:
            raise DeezerUltraError(f"álbum {album_id} não retornado pelo gateway Deezer")
        songs = _dict(pagina.get("SONGS"))
        brutas = (
            [i for i in songs.get("data") or [] if isinstance(i, dict)]
            if isinstance(songs.get("data"), list)
            else []
        )
        data = _texto(dados.get("DIGITAL_RELEASE_DATE")) or _texto(dados.get("PHYSICAL_RELEASE_DATE"))
        generos_brutos = dados.get("GENRES") or dados.get("GENRE")
        generos: list[str] = []
        if isinstance(generos_brutos, list):
            generos = [
                _texto(g.get("NAME") or g.get("name")) if isinstance(g, dict) else _texto(g)
                for g in generos_brutos
            ]
            generos = [g for g in generos if g]
        album = Album(
            id=_texto(dados.get("ALB_ID")) or str(album_id),
            titulo=limpar_marcador(_texto(dados.get("ALB_TITLE"))),
            artista=_texto(dados.get("ART_NAME")),
            artista_id=_texto(dados.get("ART_ID")),
            ano=_ano(data),
            data=data,
            capa_url=_capa_gw(_texto(dados.get("ALB_PICTURE"))),
            generos=generos,
            genero=", ".join(generos),
            gravadora=_texto(dados.get("LABEL_NAME") or dados.get("LABEL")),
            total_faixas=_inteiro(dados.get("NB_SONG") or dados.get("NB_TRACKS") or songs.get("total")),
            upc=_texto(dados.get("UPC") or dados.get("ALB_UPC") or dados.get("EAN")),
            link=f"https://www.deezer.com/album/{album_id}",
            artista_link=f"https://www.deezer.com/artist/{dados.get('ART_ID')}"
            if dados.get("ART_ID")
            else "",
            duracao_segundos=_float_texto(dados.get("DURATION")),
            record_type="single" if _texto(dados.get("TYPE")) == "0" else "",
            explicita=_explicita_gw(dados),
        )
        if com_faixas:
            if album.total_faixas and len(brutas) < album.total_faixas:
                completas = await self.gateway.get_album_tracks_async(album_id)
                if len(completas) > len(brutas):
                    brutas = completas
            if album.total_faixas and len(brutas) < album.total_faixas:
                raise DeezerUltraError(
                    f"álbum parcial no gateway ({len(brutas)}/{album.total_faixas} faixas)"
                )
            album.faixas = [faixa_de_gw(item) for item in brutas]
            for i, faixa in enumerate(album.faixas, 1):
                if faixa.numero is None:
                    faixa.numero = i
                faixa.total_faixas = album.total_faixas or len(album.faixas)
                faixa.total_faixas_album = album.total_faixas or len(album.faixas)
                faixa.artista_album = faixa.artista_album or album.artista
                faixa.generos = faixa.generos or list(album.generos)
                faixa.genero = faixa.genero or album.genero
                faixa.gravadora = faixa.gravadora or album.gravadora
                faixa.upc = faixa.upc or album.upc
                faixa.data = faixa.data or album.data
                faixa.ano = faixa.ano or album.ano
                faixa.capa_url = faixa.capa_url or album.capa_url
            if album.total_faixas is None:
                album.total_faixas = len(album.faixas)
        return album

    async def album_info_async(self, album_id: str) -> Album:
        return await self._enriquecer_album_async(
            await self._catalogo_async(
                "álbum",
                lambda: self._album_de_pagina_gw_async(album_id, com_faixas=False),
                lambda: self._album_info_publica_async(album_id),
            )
        )

    async def album_async(self, album_id: str) -> Album:
        return await self._enriquecer_album_async(
            await self._catalogo_async(
                "álbum",
                lambda: self._album_de_pagina_gw_async(album_id, com_faixas=True),
                lambda: self._album_publico_async(album_id),
            )
        )

    async def _artista_gateway_async(self, artista_id: str) -> dict[str, Any]:
        pagina = await self.gateway.get_artist_page_async(artista_id)
        dados = _dict(pagina.get("DATA"))
        if not dados:
            dados = await self.gateway.get_artist_info_async(artista_id)
        nome = _texto(dados.get("ART_NAME") or dados.get("NAME"))
        if not nome:
            raise DeezerUltraError(f"artista {artista_id} não retornado pelo gateway Deezer")
        albuns = _dict(pagina.get("ALBUMS"))
        return {
            "id": _texto(dados.get("ART_ID")) or str(artista_id),
            "name": nome,
            "picture_xl": _capa_gw(_texto(dados.get("ART_PICTURE")), tipo="artist"),
            "nb_album": _inteiro(albuns.get("total") or dados.get("NB_ALBUM")),
            "link": f"https://www.deezer.com/artist/{artista_id}",
        }

    async def artista_async(self, artista_id: str) -> dict[str, Any]:
        return await self._catalogo_async(
            "artista",
            lambda: self._artista_gateway_async(artista_id),
            lambda: self._artista_publico_async(artista_id),
        )

    async def _artista_albuns_gateway_async(
        self, artista_id: str, limite: int, indice: int
    ) -> list[ResultadoBusca]:
        itens = await self.gateway.get_artist_discography_async(artista_id)
        return [resultado_de_gw(a, "album") for a in itens[indice : indice + limite]]

    async def artista_albuns_async(
        self, artista_id: str, limite: int = 100, *, indice: int = 0
    ) -> list[ResultadoBusca]:
        albuns = await self._catalogo_async(
            "discografia",
            lambda: self._artista_albuns_gateway_async(artista_id, limite, indice),
            lambda: self._artista_albuns_publico_async(artista_id, limite, indice=indice),
        )
        # Gateway não distingue EP: completa só a classificação que
        # falta na pública (filtro --eps não descarta tudo).
        if (
            self.ultima_fonte_catalogo == "gateway"
            and "publica" in self.catalog_provider.split(",")
            and any(not a.record_type for a in albuns)
        ):
            try:
                publicos = {
                    a.id: a
                    for a in await self._artista_albuns_publico_async(artista_id, limite, indice=indice)
                }
            except DeezerUltraError:
                publicos = {}
            for album in albuns:
                publico = publicos.get(album.id)
                if publico is not None:
                    album.record_type = album.record_type or publico.record_type
                    album.total_faixas = album.total_faixas or publico.total_faixas
            if publicos:
                self.ultimo_fallback_catalogo = "record_type: API pública"
        return albuns

    async def album_faixas_async(self, album_id: str, limite: int = 1000) -> list[ResultadoBusca]:
        return await self._catalogo_async(
            "faixas do álbum",
            lambda: self._album_faixas_gateway_async(album_id, limite),
            lambda: self._album_faixas_publico_async(album_id, limite),
        )

    async def playlist_faixas_async(self, playlist_id: str, limite: int = 2000) -> list[ResultadoBusca]:
        return await self._catalogo_async(
            "faixas da playlist",
            lambda: self._playlist_faixas_gateway_async(playlist_id, limite),
            lambda: self._playlist_faixas_publico_async(playlist_id, limite),
        )

    async def _playlist_gateway_async(self, playlist_id: str) -> Playlist:
        pagina = await self.gateway.get_playlist_info_async(playlist_id)
        dados = _dict(pagina.get("DATA"))
        songs = _dict(pagina.get("SONGS"))
        brutas = (
            [i for i in songs.get("data") or [] if isinstance(i, dict)]
            if isinstance(songs.get("data"), list)
            else []
        )
        total = _inteiro(dados.get("NB_SONG") or songs.get("total"))
        if total and len(brutas) < total:
            completas = await self.gateway.get_playlist_tracks_async(playlist_id)
            if len(completas) > len(brutas):
                brutas = completas
        if not dados and not brutas:
            raise DeezerUltraError(f"playlist {playlist_id} não retornada pelo gateway Deezer")
        if total and len(brutas) < total:
            raise DeezerUltraError(f"playlist parcial no gateway ({len(brutas)}/{total} faixas)")
        faixas = [faixa_de_gw(item) for item in brutas]
        for i, faixa in enumerate(faixas, 1):
            faixa.numero = i
            faixa.total_faixas = len(faixas)
            faixa.playlist_id = _texto(dados.get("PLAYLIST_ID")) or str(playlist_id)
            faixa.playlist_titulo = _texto(dados.get("TITLE"))
        return Playlist(
            id=_texto(dados.get("PLAYLIST_ID")) or str(playlist_id),
            titulo=_texto(dados.get("TITLE")),
            faixas=faixas,
            capa_url=_capa_gw(_texto(dados.get("PLAYLIST_PICTURE")), tipo="playlist"),
            curador=_texto(dados.get("PARENT_USERNAME") or dados.get("USER_NAME")),
            link=f"https://www.deezer.com/playlist/{playlist_id}",
            descricao=_texto(dados.get("DESCRIPTION")),
            total_faixas=total if total is not None else len(faixas),
        )

    async def playlist_async(self, playlist_id: str) -> Playlist:
        playlist = await self._catalogo_async(
            "playlist",
            lambda: self._playlist_gateway_async(playlist_id),
            lambda: self._playlist_publica_async(playlist_id),
        )
        await self._enriquecer_faixas_async(playlist.faixas)
        return playlist

    async def chart_async(self, limite: int = 25) -> list[ResultadoBusca]:
        # Sem rota de chart provada no gateway: pública é a fonte, e
        # catalog_provider=gateway (só) falha claro em vez de inventar.
        if self.catalog_provider == "gateway":
            raise DeezerUltraError("chart sem rota no gateway; use catalog_provider com publica")
        self.ultima_fonte_catalogo = "publica"
        dados = await self._get_async("/chart/0/tracks", {"limit": limite})
        return [resultado_de(t, "track") for t in dados.get("data") or [] if isinstance(t, dict)]

    # -- conta (OAuth ou ARL/Gateway) ---------------------------------------

    async def usuario_async(self) -> dict[str, Any]:
        self._exigir_login()
        if self.access_token:
            return await self._get_async("/user/me")
        info = await self.gateway.get_user_data_async()
        return {
            "id": info.id,
            "name": info.name,
            "country": info.country,
            "can_stream_hq": info.can_stream_hq,
            "can_stream_lossless": info.can_stream_lossless,
            "can_stream_hires": _bool_ou_none(getattr(info, "can_stream_hires", None)),
            "offer_name": info.offer_name,
        }

    async def favoritos_faixas_async(self, limite: int = 1000) -> list[Faixa]:
        self._exigir_login()
        if self.access_token:
            return [faixa_de(f) for f in (await self._paginas_async("/user/me/tracks", limite))]
        ids = await self.gateway.get_favorite_track_ids_async(limite=limite)
        if not ids:
            return []
        brutas = await self.gateway.get_tracks_by_ids_async(ids[:limite])
        return [faixa_de_gw(item) for item in brutas]

    async def favoritos_albuns_async(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()

        async def via_publica() -> list[ResultadoBusca]:
            if not self.access_token:
                raise AuthError("favoritos pela API pública pedem OAuth; com ARL use o gateway")
            return [resultado_de(a, "album") for a in (await self._paginas_async("/user/me/albums", limite))]

        return await self._catalogo_async(
            "álbuns favoritos",
            lambda: self._favoritos_gateway_async("albums", "album", limite),
            via_publica,
        )

    async def favoritos_artistas_async(self, limite: int = 500) -> list[ResultadoBusca]:
        """Artistas favoritos: gateway (perfil) primeiro, OAuth fallback."""
        self._exigir_login()

        async def via_publica() -> list[ResultadoBusca]:
            if not self.access_token:
                raise AuthError("favoritos pela API pública pedem OAuth; com ARL use o gateway")
            return [
                resultado_de(a, "artist") for a in (await self._paginas_async("/user/me/artists", limite))
            ]

        return await self._catalogo_async(
            "artistas favoritos",
            lambda: self._favoritos_gateway_async("artists", "artist", limite),
            via_publica,
        )

    async def minhas_playlists_async(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()
        if self.access_token:
            return [
                resultado_de(p, "playlist") for p in (await self._paginas_async("/user/me/playlists", limite))
            ]
        playlists = await self.gateway.get_user_playlists_async(limite=limite)
        return [
            ResultadoBusca(
                id=_texto(p.get("PLAYLIST_ID")),
                tipo="playlist",
                titulo=_texto(p.get("TITLE")),
                artista=_texto(p.get("PARENT_USERNAME")),
            )
            for p in playlists
        ]

    async def resolver_link_curto_async(self, url: str) -> str:
        """``link.deezer.com/...`` -> URL final (redirect), sem baixar corpo.

        Só segue redirect dos hosts curtos conhecidos (link.deezer.com,
        deezer.page.link, dzr.page.link, conferidos antes de qualquer
        requisição); destino fora do Deezer é recusado (link curto não
        vira oráculo de URL qualquer).
        """
        from urllib.parse import urlparse as _urlparse

        from deezer_dl.api.referencia import eh_link_curto

        host_inicial = (_urlparse(url if "://" in url else f"https://{url}").hostname or "").lower()
        if not eh_link_curto(url):
            raise DeezerUltraError(f"link curto fora do Deezer: {host_inicial or url}")
        alvo = url if "://" in url else f"https://{url}"
        await self._limitador.esperar_async()
        try:
            async with vigiar_async("resolvendo link curto do Deezer", servico="Deezer"):
                resposta = await self._cliente_http_async(30).head(alvo)
                final = str(resposta.url)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(
                f"falha ao resolver link curto do Deezer: {_erro_http_sem_url(exc)}"
            ) from exc
        from urllib.parse import urlparse

        host = (urlparse(final).hostname or "").lower()
        if host != "deezer.com" and not host.endswith(".deezer.com"):
            raise DeezerUltraError(f"link curto resolveu para fora do Deezer: {host or final}")
        return final

    async def buscar_letra_async(self, faixa_id: str) -> tuple[str, bool]:
        texto, sincronizada, _bilingue, _pares = await self.buscar_letra_detalhada_async(faixa_id)
        return texto, sincronizada

    async def buscar_letra_detalhada_async(
        self, faixa_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """Prazo absoluto async: cancela a consulta no vencimento."""
        if prazo_s is None:
            return await self._buscar_letra_detalhada_async(faixa_id, idioma=idioma, prazo_s=None)
        if prazo_s <= 0:
            return "", False, False, ()
        try:
            return await asyncio.wait_for(
                self._buscar_letra_detalhada_async(faixa_id, idioma=idioma, prazo_s=prazo_s),
                timeout=float(prazo_s),
            )
        except TimeoutError:
            return "", False, False, ()

    async def _buscar_letra_detalhada_async(
        self, faixa_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """Letra Deezer: GraphQL sincronizada traduzida, gw fallback.

        Identidade exata pelo ID da faixa (ISRC/UPC da cascata
        identificam as demais fontes). ``idioma`` é o alvo da
        tradução (``Accept-Language`` do GraphQL); ``prazo_s`` é o
        teto da fonte na cascata: GraphQL e fallback gw-light
        dividem o mesmo orçamento, sem comer o tempo dos
        provedores externos/Google. Sem ARL/sem resultado:
        ``("", False, False)``; segredo nunca sai daqui.
        """
        if not self._arl or not faixa_id:
            return "", False, False, ()
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        reserva_plana: tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]] = (
            "",
            False,
            False,
            (),
        )
        try:
            resultado = await _chamar_gateway_letra_async(
                self.gateway.get_lyrics_graphql_async, faixa_id, idioma=idioma, prazo_s=_restante()
            )
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            if not str(idioma or "").strip():
                resultado = _sem_traducao_nativa(resultado)
            if resultado[0] and resultado[1]:
                return resultado
            if resultado[0]:
                # Plana do GraphQL não bloqueia sincronizada do
                # gateway (devin PR #42): reserva e consulta.
                reserva_plana = resultado
        except Exception:
            pass  # GraphQL é extra: gw-light segue como antes
        if prazo_s is not None and (_restante() or 0.0) <= 0:
            return reserva_plana  # teto da fonte gasto: sem nova rede
        try:
            texto, sincronizada = await _chamar_gateway_letra_async(
                self.gateway.get_lyrics_async, faixa_id, prazo_s=_restante()
            )
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return reserva_plana
            if texto and (sincronizada or not reserva_plana[0]):
                return texto, sincronizada, False, ()
        except Exception:
            pass  # fallback é extra: prazo/erro não derruba a letra
        return reserva_plana

    # -- binários públicos e stream completo -------------------------------
    async def baixar_bytes_async(
        self,
        url: str,
        *,
        limite: int = _LIMITE_BINARIO,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | asyncio.Event | None = None,
        politica: PoliticaTransferencia | None = None,
    ) -> bytes:
        """Baixa arquivo com controle de transferência (timeout por
        fase, stall, retry com Range, progresso), no cliente
        reutilizado (keep-alive) e com --limit-rate quando ligado."""
        return await baixar_url_controlado_async(
            self._cliente_http_async(),
            url,
            limite_bytes=limite,
            politica=politica or self._politica_binario,
            progresso=progresso,
            cancelar=cancelar,
            limite_taxa_bytes=self.limite_taxa_bytes,
        )

    async def baixar_capa_async(
        self,
        url: str,
        *,
        cancelar: threading.Event | asyncio.Event | None = None,
    ) -> bytes:
        return await self.baixar_bytes_async(url, cancelar=cancelar, politica=self._politica_capa)

    async def baixar_preview_async(
        self,
        faixa: Faixa,
        *,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | asyncio.Event | None = None,
    ) -> bytes:
        if not faixa.preview_url and "publica" in self.catalog_provider.split(","):
            # Prévia só existe na pública: completa só esse campo,
            # sem trocar os metadados que vieram do gateway.
            publica = await self._faixa_publica_async(faixa.id)
            faixa.preview_url = publica.preview_url
            self.ultimo_fallback_catalogo = "prévia: URL da API pública"
        if not faixa.preview_url:
            raise DeezerUltraError(f"faixa {faixa.id} sem prévia oficial (URL só da API pública)")
        if progresso is None and cancelar is None:
            return await self.baixar_bytes_async(faixa.preview_url)
        return await self.baixar_bytes_async(faixa.preview_url, progresso=progresso, cancelar=cancelar)

    async def baixar_stream_completo_async(
        self,
        faixa: Faixa,
        *,
        qualidade: int = 2,
        allow_fallback: bool = True,
        progresso: Callable[[ProgressoTransferencia], None] | None = None,
        cancelar: threading.Event | asyncio.Event | None = None,
    ) -> tuple[bytes, str, str, str]:
        """Baixa e descriptografa o stream completo autorizado pelo plano.

        Devolve ``(audio_bytes, qualidade_real, extensao, codec)``.
        A transferência é controlada (timeout por fase, stall, retry
        com retomada Range, progresso real, cancelamento) e vigiada:
        demora aparece na linha viva com bytes/velocidade/tentativa,
        nunca "Baixando" mudo. URL assinada expirada (401/403/410) é
        resolvida de novo entre tentativas.
        """
        if qualidade not in (0, 1, 2, 3):
            raise DeezerUltraError(f"qualidade inválida: {qualidade} (use 0, 1, 2 ou 3)")
        criptografia.exigir_backend()
        gw = self.gateway
        item = f"{faixa.artista} — {faixa.titulo}".strip(" —") or faixa.id
        async with vigiar_async("baixando faixa", servico="Deezer", item=item) as espera:
            bytes_vistos = 0

            def _progresso(prog: ProgressoTransferencia) -> None:
                nonlocal bytes_vistos
                # Bytes fluindo não é demora (igual qobuz/tidal: a
                # árvore/progresso já mostra vida); "Aguardando" só
                # em stall/retry real, sem byte novo.
                if prog.estado == "baixando" and prog.baixados > bytes_vistos:
                    espera.registrar_bytes()
                bytes_vistos = max(bytes_vistos, prog.baixados)
                motivo = {
                    "aguardando": "reconectando",
                    "baixando": "rede",
                    "concluido": "rede",
                }.get(prog.estado, "rede")
                if "HTTP 429" in prog.motivo:
                    motivo = "limite"
                elif "HTTP 5" in prog.motivo:
                    motivo = "servidor_instavel"
                espera.atualizar(
                    item=f"{item} · {formatar_progresso(prog)}",
                    motivo=motivo,
                    tentativa=prog.tentativa,
                    total_tentativas=prog.total_tentativas,
                )
                if progresso is not None:
                    progresso(prog)

            async def _resolver() -> tuple[str, str, str, str, str]:
                from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

                _marco_debug("stream-resolver", f"faixa={faixa.id}")
                _progresso(
                    ProgressoTransferencia(
                        0, None, 0.0, None, 1, self.retries, "aguardando", "resolvendo stream"
                    )
                )
                if qualidade == 3:
                    # Token fresco principal+FALLBACK (idem sync).
                    track_data = await gw.get_track_async(faixa.id)
                elif faixa.track_token:
                    track_data = {
                        "SNG_ID": faixa.id,
                        "TRACK_TOKEN": faixa.track_token,
                        "FILESIZE_FLAC_24": faixa.filesize_flac_24,
                    }
                    if faixa.fallback_token:
                        track_data["FALLBACK"] = {
                            "SNG_ID": faixa.fallback_id or faixa.id,
                            "TRACK_TOKEN": faixa.fallback_token,
                            "FILESIZE_FLAC_24": faixa.fallback_filesize_flac_24,
                        }
                else:
                    track_data = await gw.get_track_async(faixa.id)
                resolvido = await gw.resolve_stream_url_async(
                    track_data,
                    qualidade,
                    allow_fallback=allow_fallback,
                    cancelar=cancelar,
                )
                resolucao = await gw.ultima_resolucao_stream_async()
                with self._entregas_trava:
                    self.ultimas_entregas_stream[faixa.id] = {
                        **resolucao,
                        "qualidade_pedida": qualidade,
                        "allow_fallback": allow_fallback,
                    }
                return resolvido

            url, formato_api, extensao, rotulo, track_id_efetivo = await _resolver()

            async def _renovar(_tentativa: int, categoria: str) -> tuple[str, str] | None:
                # Só URL expirada/recusada resolve de novo; falha de
                # rede retoma na mesma URL com Range.
                nonlocal url, formato_api, extensao, rotulo, track_id_efetivo
                if categoria != "acesso":
                    return None
                url, formato_api, extensao, rotulo, track_id_efetivo = await _resolver()
                # Chave do conteúdo: formato/faixa diferentes descartam
                # o parcial cifrado (emenda corromperia o áudio).
                return url, f"{formato_api}:{track_id_efetivo}"

            async with make_async_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=self._politica_stream.timeout_httpx(),
                follow_redirects=True,
            ) as cliente:
                bruto = await baixar_url_controlado_async(
                    cliente,
                    url,
                    limite_bytes=_LIMITE_AUDIO,
                    politica=self._politica_stream,
                    progresso=_progresso,
                    cancelar=cancelar,
                    renovar_url=_renovar,
                    headers_extra=HEADERS_CDN,
                    range_inicial=True,
                    chave_conteudo_inicial=f"{formato_api}:{track_id_efetivo}",
                    ao_responder=lambda headers: setattr(
                        self, "ultimos_headers_stream", sanitizar_headers(headers)
                    ),
                )
        if not bruto:
            raise DeezerUltraError(f"stream vazio recebido para a faixa {faixa.id}")
        # Se a faixa tiver caído para FALLBACK, a chave Blowfish usa o ID efetivo!
        chave = criptografia.gerar_chave_blowfish(track_id_efetivo)
        cifrado = (
            "/mobile/" in url
            or "/media/" in url
            or "dzcdn.net" in url
            or formato_api in ("FLAC_24", "FLAC", "MP3_320", "MP3_128")
        )
        if cifrado:
            audio = await rodar("cpu", lambda: b"".join(criptografia.descriptografar_stream([bruto], chave)))
        else:
            audio = bruto
        audio = criptografia.remover_padding_inicial(audio)
        # DRM novo/estranho: detecta e para, sem bypass nem gravar
        # lixo como se fosse áudio (descriptografia atual intocada).
        marcadores_drm = detectar_drm(audio, self.ultimos_headers_stream)
        if marcadores_drm:
            raise DeezerUltraError(
                "DRM/proteção: stream entregue com DRM detectado ("
                + ", ".join(marcadores_drm)
                + "); nada foi gravado e nenhum contorno é tentado"
            )
        if not formato_entregue_confere(audio, formato_api):
            tipo_conteudo = self.ultimos_headers_stream.get("content-type", "")
            raise DeezerUltraError(
                f"formato entregue não confere: a Media API liberou {formato_api}, "
                f"mas a assinatura do conteúdo é {assinatura_audio(audio)}"
                + (f" (Content-Type: {tipo_conteudo})" if tipo_conteudo else "")
                + "; nada foi gravado e a entrega não conta como sucesso"
            )
        codec = "FLAC" if extensao == ".flac" else "MP3"
        return audio, rotulo, extensao, codec
