"""Cliente da API pública oficial do Deezer (api.deezer.com).

Catálogo, busca, charts e gêneros sem login; dados da conta
(favoritos e playlists) com o ``access_token`` do OAuth
oficial. Nenhum endpoint privado, cookie de navegador ou token de
API interna é usado. Erro da API vira erro claro em pt-BR, sem
ecoar token.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx
from ultra_core.demora import vigiar

from deezer_dl.api.models import Album, Faixa, Playlist, ResultadoBusca
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError

BASE = "https://api.deezer.com"


def _texto(valor: object) -> str:
    return str(valor) if valor not in (None, "") else ""


def _dict(valor: object) -> dict[str, Any]:
    return valor if isinstance(valor, dict) else {}


def _inteiro(valor: object) -> int | None:
    try:
        return int(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None


def _ano(data: str) -> int | None:
    return _inteiro(data[:4]) if len(data) >= 4 else None


def faixa_de(dados: dict[str, Any], album: Album | None = None) -> Faixa:
    artista = _dict(dados.get("artist"))
    album_dados = _dict(dados.get("album"))
    contribuidores = dados.get("contributors")
    compositores: list[str] = []
    if isinstance(contribuidores, list):
        compositores = [
            _texto(c.get("name"))
            for c in contribuidores
            if isinstance(c, dict)
            and _texto(c.get("name"))
            and _texto(c.get("role")).lower() in ("composer", "compositor", "")
        ]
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


class ClienteDeezer:
    def __init__(
        self,
        access_token: str = "",
        *,
        proxy: str = "",
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        self.access_token = access_token
        self._proxy = proxy or None
        self._transporte = transporte

    def _get(self, caminho: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        consulta = dict(params or {})
        if self.access_token:
            consulta["access_token"] = self.access_token
        _LIMITADOR.esperar()
        try:
            with (
                vigiar("consultando a API do Deezer", servico="Deezer", item=caminho),
                httpx.Client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=30,
                    follow_redirects=True,
                ) as cliente,
            ):
                resposta = cliente.get(BASE + caminho, params=consulta)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha de rede na API do Deezer: {exc}") from exc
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
    def buscar(self, termo: str, tipo: str = "track", limite: int = 25) -> list[ResultadoBusca]:
        caminho = "/search" if tipo == "track" else f"/search/{tipo}"
        dados = self._get(caminho, {"q": termo, "limit": max(1, limite)})
        saida: list[ResultadoBusca] = []
        for item in dados.get("data") or []:
            if not isinstance(item, dict):
                continue
            artista = _dict(item.get("artist"))
            criador = _dict(item.get("creator"))
            saida.append(
                ResultadoBusca(
                    id=_texto(item.get("id")),
                    tipo=tipo,
                    titulo=_texto(item.get("title")) or _texto(item.get("name")),
                    artista=_texto(artista.get("name")) or _texto(criador.get("name")),
                )
            )
        return saida

    def faixa(self, faixa_id: str) -> Faixa:
        return faixa_de(self._get(f"/track/{faixa_id}"))

    def album(self, album_id: str) -> Album:
        dados = self._get(f"/album/{album_id}")
        artista = _dict(dados.get("artist"))
        generos = dados.get("genres")
        genero = ""
        if isinstance(generos, dict) and isinstance(generos.get("data"), list):
            genero = "; ".join(_texto(g.get("name")) for g in generos["data"] if isinstance(g, dict))
        album = Album(
            id=_texto(dados.get("id")),
            titulo=_texto(dados.get("title")),
            artista=_texto(artista.get("name")),
            artista_id=_texto(artista.get("id")),
            ano=_ano(_texto(dados.get("release_date"))),
            data=_texto(dados.get("release_date")),
            capa_url=_texto(dados.get("cover_xl")) or _texto(dados.get("cover_big")),
            genero=genero,
            gravadora=_texto(dados.get("label")),
            total_faixas=_inteiro(dados.get("nb_tracks")),
            upc=_texto(dados.get("upc")),
            link=_texto(dados.get("link")),
            artista_link=_texto(artista.get("link")),
            duracao_segundos=float(dados["duration"]) if dados.get("duration") else None,
        )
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

    def artista_albuns(self, artista_id: str, limite: int = 100) -> list[ResultadoBusca]:
        return [
            ResultadoBusca(id=_texto(a.get("id")), tipo="album", titulo=_texto(a.get("title")))
            for a in self._paginas(f"/artist/{artista_id}/albums", limite)
        ]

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
        return [
            ResultadoBusca(
                id=_texto(t.get("id")),
                tipo="track",
                titulo=_texto(t.get("title")),
                artista=_texto((t.get("artist") or {}).get("name"))
                if isinstance(t.get("artist"), dict)
                else "",
            )
            for t in dados.get("data") or []
            if isinstance(t, dict)
        ]

    # -- conta (OAuth) ----------------------------------------------------
    def _exigir_login(self) -> None:
        if not self.access_token:
            raise AuthError("sem login: rode `dzdl login` (passo a passo guiado)")

    def usuario(self) -> dict[str, Any]:
        self._exigir_login()
        return self._get("/user/me")

    def favoritos_faixas(self, limite: int = 1000) -> list[Faixa]:
        self._exigir_login()
        return [faixa_de(f) for f in self._paginas("/user/me/tracks", limite)]

    def favoritos_albuns(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()
        return [
            ResultadoBusca(
                id=_texto(a.get("id")),
                tipo="album",
                titulo=_texto(a.get("title")),
                artista=_texto((a.get("artist") or {}).get("name"))
                if isinstance(a.get("artist"), dict)
                else "",
            )
            for a in self._paginas("/user/me/albums", limite)
        ]

    def minhas_playlists(self, limite: int = 500) -> list[ResultadoBusca]:
        self._exigir_login()
        return [
            ResultadoBusca(id=_texto(p.get("id")), tipo="playlist", titulo=_texto(p.get("title")))
            for p in self._paginas("/user/me/playlists", limite)
        ]

    def resolver_link_curto(self, url: str) -> str:
        """``link.deezer.com/...`` -> URL final (redirect), sem baixar corpo.

        Só segue redirect de host Deezer; destino fora do Deezer é
        recusado (link curto não vira oráculo de URL qualquer).
        """
        from urllib.parse import urlparse as _urlparse

        host_inicial = (_urlparse(url).hostname or "").lower()
        if host_inicial != "link.deezer.com":
            raise DeezerUltraError(f"link curto fora do Deezer: {host_inicial or url}")
        _LIMITADOR.esperar()
        try:
            with (
                vigiar("resolvendo link curto do Deezer", servico="Deezer"),
                httpx.Client(
                    transport=self._transporte, proxy=self._proxy, timeout=30, follow_redirects=True
                ) as cliente,
            ):
                resposta = cliente.head(url)
                final = str(resposta.url)
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha ao resolver link curto do Deezer: {exc}") from exc
        from urllib.parse import urlparse

        host = (urlparse(final).hostname or "").lower()
        if host != "deezer.com" and not host.endswith(".deezer.com"):
            raise DeezerUltraError(f"link curto resolveu para fora do Deezer: {host or final}")
        return final

    # -- binários públicos --------------------------------------------------
    def baixar_bytes(self, url: str) -> bytes:
        _LIMITADOR.esperar()
        try:
            with httpx.Client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=60,
                follow_redirects=True,
            ) as cliente:
                resposta = cliente.get(url)
                resposta.raise_for_status()
                return resposta.content
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha ao baixar arquivo público: {exc}") from exc

    def baixar_capa(self, url: str) -> bytes:
        return self.baixar_bytes(url)

    def baixar_preview(self, faixa: Faixa) -> bytes:
        if not faixa.preview_url:
            raise DeezerUltraError(f"faixa {faixa.id} sem prévia oficial na API pública")
        return self.baixar_bytes(faixa.preview_url)
