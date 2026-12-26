"""Cliente unificado do Deezer: API pública (``api.deezer.com``) + Gateway (ARL).

Catálogo, busca, charts e gêneros usam a API pública oficial sem login.
Quando há sessão ARL, o ``ClienteGateway`` (``gw-light.php`` +
``media.deezer.com/v1/get_url``) é acionado para recursos da conta, letras
e download do stream completo autorizado pelo plano. Erros nunca ecoam
credenciais.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx
from ultra_core.demora import vigiar
from ultra_core.http_cliente import make_sync_client

from deezer_dl.api.gateway import ClienteGateway, classificar_erro_stream, faixa_de_gw
from deezer_dl.api.models import Album, Faixa, Playlist, ResultadoBusca
from deezer_dl.downloads import criptografia
from deezer_dl.downloads.qualidade import (
    assinatura_audio,
    detectar_drm,
    formato_entregue_confere,
    sanitizar_headers,
)
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError

BASE = "https://api.deezer.com"
_LIMITE_BINARIO = 25 * 1024 * 1024  # capas/prévias: teto defensivo de 25 MiB
_LIMITE_AUDIO = 300 * 1024 * 1024  # FLAC longo: teto defensivo de 300 MiB
_TAMANHO_BLOCO = 64 * 1024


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
    return ResultadoBusca(
        id=_texto(item.get("id")),
        tipo=tipo,
        titulo=_texto(item.get("title")) or _texto(item.get("name")),
        artista=_texto(artista.get("name")) or _texto(criador.get("name")),
        artista_id=_texto(artista.get("id")),
        album=_texto(album.get("title")),
        album_id=_texto(album.get("id")),
        duracao_segundos=float(duracao) if isinstance(duracao, (int, float)) and duracao else None,
        ano=_ano(data),
        data=data,
        explicita=bool(item["explicit_lyrics"]) if "explicit_lyrics" in item else None,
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
    if isinstance(contribuidores, list):
        for c in contribuidores:
            if not isinstance(c, dict) or not _texto(c.get("name")):
                continue
            papel = _texto(c.get("role")).lower()
            if papel in ("composer", "compositor"):
                compositores.append(_texto(c.get("name")))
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
    return Faixa(
        id=_texto(dados.get("id")),
        titulo=_texto(dados.get("title")),
        artista=_texto(artista.get("name")),
        artista_id=_texto(artista.get("id")),
        album=_texto(album_dados.get("title")) or (album.titulo if album else ""),
        album_id=_texto(album_dados.get("id")) or (album.id if album else ""),
        artista_album=(album.artista if album else _texto(artista.get("name"))),
        numero=_inteiro(dados.get("track_position")),
        total_faixas=album.total_faixas if album else None,
        disco=_inteiro(dados.get("disk_number")),
        duracao_segundos=float(dados["duration"]) if dados.get("duration") else None,
        ano=_ano(data),
        data=data,
        isrc=_texto(dados.get("isrc")),
        explicita=bool(dados["explicit_lyrics"]) if "explicit_lyrics" in dados else None,
        capa_url=capa,
        compositores=compositores,
        artistas=artistas,
        generos=list(album.generos) if album else [],
        genero=album.genero if album else "",
        gravadora=album.gravadora if album else "",
        preview_url=_texto(dados.get("preview")),
        bpm=float(bpm) if bpm else None,
        upc=_texto(dados.get("upc")) or (album.upc if album else ""),
        link=_texto(dados.get("link")),
        album_link=_texto(album_dados.get("link")) or (album.link if album else ""),
        artista_link=_texto(artista.get("link")) or (album.artista_link if album else ""),
        explicit_content_lyrics=_inteiro(dados.get("explicit_content_lyrics")),
        rank=_inteiro(dados.get("rank")),
    )


class _Limitador:
    """50 requisições / 5 s por processo (limite público documentado).

    Janela deslizante simples com trava: workers paralelos dividem o
    mesmo orçamento em vez de cada um estourar o limite sozinho.
    Espera conhecida longa avisa pela vigia de demora do núcleo.
    """

    def __init__(self, maximo: int = 50, janela: float = 5.0) -> None:
        self._maximo = maximo
        self._janela = janela
        self._instantes: list[float] = []
        self._trava = threading.Lock()

    def esperar(self) -> None:
        while True:
            with self._trava:
                agora = time.monotonic()
                self._instantes = [i for i in self._instantes if agora - i < self._janela]
                if len(self._instantes) < self._maximo:
                    self._instantes.append(agora)
                    return
                espera = self._janela - (agora - self._instantes[0])
            if espera > 0:
                with vigiar(
                    "aguardando limite da API do Deezer",
                    servico="Deezer",
                    espera_conhecida=espera,
                    motivo="limite de 50 requisições em 5 s",
                ):
                    time.sleep(min(espera, self._janela))


_LIMITADOR = _Limitador()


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
        _LIMITADOR.esperar()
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

    # -- catálogo público -------------------------------------------------
    def buscar(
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

    def faixa(self, faixa_id: str) -> Faixa:
        return faixa_de(self._get(f"/track/{faixa_id}"))

    def album_info(self, album_id: str) -> Album:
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
            titulo=_texto(dados.get("title")),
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
        )
        return album

    def album(self, album_id: str) -> Album:
        album = self.album_info(album_id)
        faixas_brutas = self._paginas(f"/album/{album_id}/tracks", 1000)
        album.faixas = [faixa_de(f, album) for f in faixas_brutas]
        for i, faixa in enumerate(album.faixas, 1):
            if faixa.numero is None:
                faixa.numero = i
            if faixa.total_faixas is None:
                faixa.total_faixas = len(album.faixas)
        return album

    def artista(self, artista_id: str) -> dict[str, Any]:
        return self._get(f"/artist/{artista_id}")

    def artista_albuns(self, artista_id: str, limite: int = 100, *, indice: int = 0) -> list[ResultadoBusca]:
        itens = self._paginas(f"/artist/{artista_id}/albums", indice + limite)[indice:]
        return [resultado_de(a, "album") for a in itens]

    def album_faixas(self, album_id: str, limite: int = 1000) -> list[ResultadoBusca]:
        """Faixas do álbum p/ drill-down (sem baixar o álbum inteiro)."""
        return [resultado_de(f, "track") for f in self._paginas(f"/album/{album_id}/tracks", limite)]

    def playlist_faixas(self, playlist_id: str, limite: int = 2000) -> list[ResultadoBusca]:
        return [resultado_de(f, "track") for f in self._paginas(f"/playlist/{playlist_id}/tracks", limite)]

    def playlist(self, playlist_id: str) -> Playlist:
        dados = self._get(f"/playlist/{playlist_id}")
        criador = _dict(dados.get("creator"))
        faixas = [faixa_de(f) for f in self._paginas(f"/playlist/{playlist_id}/tracks", 2000)]
        for i, faixa in enumerate(faixas, 1):
            faixa.numero = i
            faixa.total_faixas = len(faixas)
        return Playlist(
            id=_texto(dados.get("id")),
            titulo=_texto(dados.get("title")),
            faixas=faixas,
            capa_url=_texto(dados.get("picture_xl")) or _texto(dados.get("picture_big")),
            curador=_texto(criador.get("name")),
            link=_texto(dados.get("link")),
            descricao=_texto(dados.get("description")),
            total_faixas=_inteiro(dados.get("nb_tracks")),
        )

    def chart(self, limite: int = 25) -> list[ResultadoBusca]:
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
        return [resultado_de(a, "album") for a in self._paginas("/user/me/albums", limite)]

    def favoritos_artistas(self, limite: int = 500) -> list[ResultadoBusca]:
        """Artistas favoritos da conta (OAuth); ARL não expõe a lista.

        Sem access_token devolve ``[]`` -- quem chama avisa e mostra a
        biblioteca local, sem inventar rota de gateway não provada.
        """
        self._exigir_login()
        if not self.access_token:
            return []
        return [resultado_de(a, "artist") for a in self._paginas("/user/me/artists", limite)]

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
        _LIMITADOR.esperar()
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

    def buscar_letra(self, faixa_id: str) -> tuple[str, bool]:
        """Obtém letra pelo gateway autenticado (ARL), ou ``("", False)``."""
        if not self._arl or not faixa_id:
            return "", False
        try:
            return self.gateway.get_lyrics(faixa_id)
        except DeezerUltraError:
            return "", False

    # -- binários públicos e stream completo -------------------------------
    def baixar_bytes(self, url: str, *, limite: int = _LIMITE_BINARIO) -> bytes:
        """Baixa arquivo em blocos com teto defensivo, no cliente
        reutilizado (keep-alive) e com --limit-rate quando ligado."""
        partes: list[bytes] = []
        total = 0
        inicio = time.monotonic()
        try:
            with self._cliente_http(60).stream("GET", url) as resposta:
                resposta.raise_for_status()
                declarado = resposta.headers.get("content-length")
                if declarado:
                    try:
                        tamanho = int(declarado)
                    except ValueError:
                        tamanho = -1
                    if tamanho > limite:
                        raise DeezerUltraError(f"arquivo excede o limite de {limite // (1024 * 1024)} MiB")
                for bloco in resposta.iter_bytes(_TAMANHO_BLOCO):
                    if not bloco:
                        continue
                    total += len(bloco)
                    if total > limite:
                        raise DeezerUltraError(f"arquivo excede o limite de {limite // (1024 * 1024)} MiB")
                    partes.append(bloco)
                    if self.limite_taxa_bytes:
                        # Ritmo médio desde o início <= taxa pedida.
                        esperado = total / self.limite_taxa_bytes
                        decorrido = time.monotonic() - inicio
                        if esperado > decorrido:
                            time.sleep(esperado - decorrido)
            return b"".join(partes)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha ao baixar arquivo: {_erro_http_sem_url(exc)}") from exc

    def baixar_capa(self, url: str) -> bytes:
        return self.baixar_bytes(url)

    def baixar_preview(self, faixa: Faixa) -> bytes:
        if not faixa.preview_url:
            raise DeezerUltraError(f"faixa {faixa.id} sem prévia oficial na API pública")
        return self.baixar_bytes(faixa.preview_url)

    def baixar_stream_completo(
        self,
        faixa: Faixa,
        *,
        qualidade: int = 2,
        allow_fallback: bool = True,
    ) -> tuple[bytes, str, str, str]:
        """Baixa e descriptografa o stream completo autorizado pelo plano.

        Devolve ``(audio_bytes, qualidade_real, extensao, codec)``.
        """
        if qualidade not in (0, 1, 2, 3):
            raise DeezerUltraError(f"qualidade inválida: {qualidade} (use 0, 1, 2 ou 3)")
        criptografia.exigir_backend()
        gw = self.gateway
        if faixa.track_token:
            track_data: dict[str, Any] = {
                "SNG_ID": faixa.id,
                "TRACK_TOKEN": faixa.track_token,
            }
        else:
            track_data = gw.get_track(faixa.id)

        url, formato_api, extensao, rotulo, track_id_efetivo = gw.resolve_stream_url(
            track_data,
            qualidade,
            allow_fallback=allow_fallback,
        )
        with self._entregas_trava:
            self.ultimas_entregas_stream[faixa.id] = {
                **gw.ultima_resolucao_stream,
                "qualidade_pedida": qualidade,
                "allow_fallback": allow_fallback,
            }
        # Se a faixa tiver caído para FALLBACK, a chave Blowfish usa o ID efetivo!
        chave = criptografia.gerar_chave_blowfish(track_id_efetivo)
        bruto = bytearray()
        total = 0
        try:
            with make_sync_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=120,
                follow_redirects=True,
            ) as cliente:
                with cliente.stream("GET", url) as resposta:
                    resposta.raise_for_status()
                    self.ultimos_headers_stream = sanitizar_headers(dict(resposta.headers))
                    declarado = resposta.headers.get("content-length")
                    if declarado:
                        try:
                            tamanho = int(declarado)
                        except ValueError:
                            tamanho = -1
                        if tamanho > _LIMITE_AUDIO:
                            raise DeezerUltraError(
                                f"stream excede o limite de {_LIMITE_AUDIO // (1024 * 1024)} MiB"
                            )
                    for bloco in resposta.iter_bytes(_TAMANHO_BLOCO):
                        if not bloco:
                            continue
                        total += len(bloco)
                        if total > _LIMITE_AUDIO:
                            raise DeezerUltraError(
                                f"stream excede o limite de {_LIMITE_AUDIO // (1024 * 1024)} MiB"
                            )
                        bruto.extend(bloco)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(
                f"falha ao baixar stream de áudio da faixa {faixa.id}: "
                f"{_erro_http_sem_url(exc)}; nada foi gravado nesta faixa"
            ) from exc

        if not bruto:
            raise DeezerUltraError(f"stream vazio recebido para a faixa {faixa.id}")

        cifrado = (
            "/mobile/" in url
            or "/media/" in url
            or "dzcdn.net" in url
            or formato_api in ("FLAC", "MP3_320", "MP3_128")
        )
        if cifrado:
            audio = b"".join(criptografia.descriptografar_stream([bytes(bruto)], chave))
        else:
            audio = bytes(bruto)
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
