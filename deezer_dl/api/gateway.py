"""Cliente da API interna Gateway (``gw-light.php``) e Media API do Deezer.

Organização inspirada em ``jojo8356/Deezer-dl`` (``src/api.rs``) e nos
clientes de plataforma do ``tidal-dl-ultra`` / ``qobuz-dl-ultra``:

- Usa exclusivamente a sessão ARL do próprio usuário e o ``license_token``
  devolvido por ``deezer.getUserData``.
- Consulta URLs de stream somente via ``https://media.deezer.com/v1/get_url``,
  respeitando o plano e as restrições da conta (sem forjar URLs legadas para
  contornar limites de assinatura).
- Nunca registra nem ecoa ``arl`` ou ``license_token`` em logs, erros ou ``repr``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

import httpx
from ultra_core.http_cliente import make_sync_client

from deezer_dl.api.models import Faixa
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError

GW_URL = "https://www.deezer.com/ajax/gw-light.php"
MEDIA_URL = "https://media.deezer.com/v1/get_url"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Ordem de fallback alinhada ao Deezer-dl (quality 2=FLAC, 1=MP3_320, 0=MP3_128)
FORMATOS_ORDEM: list[tuple[str, str, str]] = [
    ("FLAC", ".flac", "FLAC"),
    ("MP3_320", ".mp3", "MP3 320 kbps"),
    ("MP3_128", ".mp3", "MP3 128 kbps"),
]
FORMATOS_POR_QUALIDADE: dict[int, str] = {0: "MP3_128", 1: "MP3_320", 2: "FLAC"}


def _texto(valor: object) -> str:
    return str(valor) if valor not in (None, "") else ""


def _inteiro(valor: object) -> int | None:
    try:
        return int(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None


def _float_opc(valor: object) -> float | None:
    try:
        return float(str(valor)) if valor not in (None, "") else None
    except ValueError:
        return None


def _ano(data: str) -> int | None:
    return _inteiro(data[:4]) if len(data) >= 4 else None


def _bool_opc(valor: object) -> bool | None:
    """Booleano da resposta, ou ``None`` se ausente/ilegível (nunca inventa)."""
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)) and valor in (0, 1):
        return bool(valor)
    if isinstance(valor, str) and valor.strip().lower() in ("true", "1", "false", "0"):
        return valor.strip().lower() in ("true", "1")
    return None


def _entitlement(opcoes: dict[str, Any], plano: str, aninhado: str) -> bool | None:
    """Entitlement provado pela resposta de ``deezer.getUserData``.

    A resposta real traz o mesmo direito em dois lugares de
    ``USER.OPTIONS``: plano (``web_hq``/``mobile_hq``,
    ``web_lossless``/``mobile_lossless``) e aninhado
    (``web_sound_quality.high``/``mobile_sound_quality.high``,
    ``...lossless``). Qualquer fonte ``true`` prova o direito;
    ``false`` só é fato quando web **e** mobile estão provados
    ``false``; campo ausente/renomeado vira ``None`` (não confirmado),
    nunca o default falso de "plano padrão".
    """
    fontes: dict[str, list[bool | None]] = {"web": [], "mobile": []}
    for superficie in ("web", "mobile", "tablet"):
        fontes.setdefault(superficie, []).append(_bool_opc(opcoes.get(f"{superficie}_{plano}")))
        qualidade = opcoes.get(f"{superficie}_sound_quality")
        if isinstance(qualidade, dict):
            fontes[superficie].append(_bool_opc(qualidade.get(aninhado)))
    if any(valor is True for valores in fontes.values() for valor in valores):
        return True
    if all(any(valor is False for valor in fontes[s]) for s in ("web", "mobile")):
        return False
    return None


@dataclass
class UsuarioGateway:
    id: str
    name: str
    license_token: str = ""
    # Tri-state: True/False provados pela resposta; None = a resposta
    # não provou (campo ausente/renomeado) -- exibir "não confirmado",
    # nunca "Padrão (MP3 128)" como fato.
    can_stream_hq: bool | None = None
    can_stream_lossless: bool | None = None
    country: str = ""
    loved_tracks_id: str = ""
    offer_id: str = ""
    offer_name: str = ""

    def __repr__(self) -> str:
        return (
            f"UsuarioGateway(id={self.id!r}, name={self.name!r}, "
            f"can_stream_hq={self.can_stream_hq!r}, "
            f"can_stream_lossless={self.can_stream_lossless!r}, "
            f"country={self.country!r})"
        )


def _capa_gw(alb_picture: str, tamanho: int = 1200) -> str:
    if not alb_picture:
        return ""
    return f"https://e-cdns-images.dzcdn.net/images/cover/{alb_picture}/{tamanho}x{tamanho}-000000-80-0-0.jpg"


def faixa_de_gw(dados: dict[str, Any]) -> Faixa:
    """Converte um dicionário ``SNG_*`` do gateway para o modelo ``Faixa``."""
    titulo = _texto(dados.get("SNG_TITLE"))
    versao = _texto(dados.get("VERSION"))
    if versao and versao.lower() not in titulo.lower():
        titulo = f"{titulo} {versao}".strip()
    data = _texto(dados.get("PHYSICAL_RELEASE_DATE")) or _texto(dados.get("DIGITAL_RELEASE_DATE"))
    artistas_brutos = dados.get("ARTISTS")
    artista = _texto(dados.get("ART_NAME"))
    artistas: list[str] = []
    if isinstance(artistas_brutos, list):
        artistas = list(
            dict.fromkeys(
                _texto(a.get("ART_NAME"))
                for a in artistas_brutos
                if isinstance(a, dict) and _texto(a.get("ART_NAME"))
            )
        )
    if not artista and artistas:
        artista = artistas[0]
    if artista:
        artistas = list(dict.fromkeys([artista, *artistas]))
    explicit_raw = _texto(dados.get("EXPLICIT_LYRICS"))
    explicita: bool | None = None
    if explicit_raw in ("1", "True", "true"):
        explicita = True
    elif explicit_raw in ("0", "False", "false"):
        explicita = False
    duracao = _float_opc(dados.get("DURATION"))
    return Faixa(
        id=_texto(dados.get("SNG_ID")),
        titulo=titulo,
        artista=artista,
        artista_id=_texto(dados.get("ART_ID")),
        album=_texto(dados.get("ALB_TITLE")),
        album_id=_texto(dados.get("ALB_ID")),
        artista_album=_texto(dados.get("ALB_ART_NAME")) or artista,
        numero=_inteiro(dados.get("TRACK_NUMBER")),
        disco=_inteiro(dados.get("DISK_NUMBER")),
        duracao_segundos=duracao,
        ano=_ano(data),
        data=data,
        isrc=_texto(dados.get("ISRC")),
        explicita=explicita,
        artistas=artistas,
        capa_url=_capa_gw(_texto(dados.get("ALB_PICTURE"))),
        track_token=_texto(dados.get("TRACK_TOKEN")),
        md5_origin=_texto(dados.get("MD5_ORIGIN")),
        media_version=_texto(dados.get("MEDIA_VERSION")),
        filesize_flac=_inteiro(dados.get("FILESIZE_FLAC")) or 0,
        filesize_mp3_320=_inteiro(dados.get("FILESIZE_MP3_320")) or 0,
        filesize_mp3_128=_inteiro(dados.get("FILESIZE_MP3_128")) or 0,
        gain=_float_opc(dados.get("GAIN")),
        lyrics_id=_texto(dados.get("LYRICS_ID")),
    )


def _formatos_candidatos(qualidade: int, *, allow_fallback: bool) -> list[tuple[str, str, str]]:
    desejado = FORMATOS_POR_QUALIDADE.get(qualidade, "FLAC")
    indice = next((i for i, f in enumerate(FORMATOS_ORDEM) if f[0] == desejado), 0)
    if allow_fallback:
        return FORMATOS_ORDEM[indice:]
    return [FORMATOS_ORDEM[indice]]


def _erro_gateway(erro: object) -> str:
    if isinstance(erro, dict) and erro:
        chaves = [f"{k}: {v}" for k, v in erro.items()]
        return "; ".join(chaves)
    if isinstance(erro, list) and erro:
        return "; ".join(str(x) for x in erro)
    return ""


class ClienteGateway:
    """Cliente autenticado para ``gw-light.php`` e ``media.deezer.com``."""

    def __init__(
        self,
        arl: str,
        *,
        proxy: str = "",
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        valor = (arl or "").strip()
        if not valor or any(ch.isspace() for ch in valor):
            raise AuthError("ARL vazio ou em formato inválido")
        self._arl = valor
        self._proxy = proxy or None
        self._transporte = transporte
        self._api_token: str | None = None
        self._usuario: UsuarioGateway | None = None
        self._lock = threading.RLock()
        self._cookies: dict[str, str] = {"arl": valor}

    def __repr__(self) -> str:
        logado = self._usuario is not None
        return f"ClienteGateway(autenticado={logado!r})"

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": _USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _gw_call(
        self,
        metodo: str,
        payload: dict[str, Any] | None = None,
        *,
        permitir_renovar_token: bool = True,
    ) -> Any:
        with self._lock:
            token_usado = self._api_token
            token = token_usado if (metodo != "deezer.getUserData" and token_usado) else "null"
            cookies_snapshot = dict(self._cookies)
        try:
            with make_sync_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=30,
                follow_redirects=True,
                cookies=cookies_snapshot,
            ) as cliente:
                resposta = cliente.post(
                    GW_URL,
                    params={
                        "api_version": "1.0",
                        "api_token": token,
                        "input": "3",
                        "method": metodo,
                    },
                    headers=self._headers(),
                    json=payload if payload is not None else {},
                )
                resposta.raise_for_status()
                dados = resposta.json()
                with self._lock:
                    for cookie in cliente.cookies.jar:
                        if cookie.name != "arl" and cookie.value:
                            self._cookies[cookie.name] = cookie.value
                    self._cookies["arl"] = self._arl
        except httpx.HTTPError as exc:
            raise AuthError(
                f"falha de rede na API Gateway do Deezer ({metodo}): {type(exc).__name__}"
            ) from exc
        except ValueError as exc:
            raise DeezerUltraError(f"resposta JSON inválida do Deezer ({metodo})") from exc

        if not isinstance(dados, dict):
            raise DeezerUltraError(f"resposta inesperada do Deezer ({metodo})")

        erro_raw = dados.get("error")
        erro_msg = _erro_gateway(erro_raw)
        if erro_msg:
            if (
                permitir_renovar_token
                and metodo != "deezer.getUserData"
                and ("VALID_TOKEN_REQUIRED" in erro_msg or "TOKEN" in erro_msg.upper())
            ):
                with self._lock:
                    if self._api_token == token_usado:
                        self._api_token = None
                        self._cookies = {"arl": self._arl}
                        self.get_user_data()
                return self._gw_call(metodo, payload, permitir_renovar_token=False)
            if "NOT_LOGGED" in erro_msg.upper() or "INVALID_USER" in erro_msg.upper():
                raise AuthError("sessão ARL inválida ou expirada; rode `dzdl login` de novo")
            raise DeezerUltraError(f"API Gateway Deezer ({metodo}): {erro_msg}")

        return dados.get("results")

    # -- autenticação -------------------------------------------------------
    def get_user_data(self) -> UsuarioGateway:
        resultados = self._gw_call("deezer.getUserData", {})
        if not isinstance(resultados, dict):
            raise AuthError("resposta inesperada ao validar sessão Deezer")
        check_form = resultados.get("checkForm")
        if check_form not in (None, ""):
            self._api_token = str(check_form)
        usuario = resultados.get("USER")
        if not isinstance(usuario, dict):
            raise AuthError("o Deezer não reconheceu a sessão ARL")
        usuario_id = _texto(usuario.get("USER_ID"))
        if not usuario_id or usuario_id == "0":
            raise AuthError("sessão ARL inválida ou expirada")
        opcoes_raw = usuario.get("OPTIONS")
        opcoes: dict[str, Any] = opcoes_raw if isinstance(opcoes_raw, dict) else {}
        info = UsuarioGateway(
            id=usuario_id,
            name=_texto(usuario.get("BLOG_NAME")) or _texto(usuario.get("NAME")) or usuario_id,
            license_token=_texto(opcoes.get("license_token")),
            can_stream_hq=_entitlement(opcoes, "hq", "high"),
            can_stream_lossless=_entitlement(opcoes, "lossless", "lossless"),
            country=_texto(opcoes.get("license_country")),
            loved_tracks_id=_texto(usuario.get("LOVEDTRACKS_ID")),
            # OFFER_ID/OFFER_NAME vêm no nível de results (e em algumas
            # respostas dentro de USER); nome da oferta não prova tier.
            offer_id=_texto(resultados.get("OFFER_ID")) or _texto(usuario.get("OFFER_ID")),
            offer_name=_texto(resultados.get("OFFER_NAME")) or _texto(usuario.get("OFFER_NAME")),
        )
        self._usuario = info
        return info

    def _garantir_usuario(self) -> UsuarioGateway:
        if self._usuario is None or not self._api_token:
            return self.get_user_data()
        return self._usuario

    # -- catálogo / metadados -----------------------------------------------
    def get_track(self, sng_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call("song.getData", {"SNG_ID": str(sng_id)})
        if not isinstance(res, dict):
            raise DeezerUltraError(f"faixa {sng_id} não retornada pelo gateway Deezer")
        return res

    def get_tracks_by_ids(self, ids: list[str], *, lote: int = 50) -> list[dict[str, Any]]:
        self._garantir_usuario()
        saida: list[dict[str, Any]] = []
        for i in range(0, len(ids), max(1, lote)):
            fatia = [int(x) if str(x).isdigit() else x for x in ids[i : i + lote]]
            res = self._gw_call("song.getListData", {"SNG_IDS": fatia})
            if isinstance(res, dict) and isinstance(res.get("data"), list):
                saida.extend(item for item in res["data"] if isinstance(item, dict))
        return saida

    def get_album_tracks(self, alb_id: str) -> list[dict[str, Any]]:
        self._garantir_usuario()
        res = self._gw_call("song.getListByAlbum", {"ALB_ID": str(alb_id), "nb": -1})
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return [item for item in res["data"] if isinstance(item, dict)]
        return []

    def get_playlist_info(self, playlist_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call(
            "deezer.pagePlaylist",
            {"PLAYLIST_ID": str(playlist_id), "lang": "en", "header": True, "tab": 0},
        )
        return res if isinstance(res, dict) else {}

    def get_playlist_tracks(self, playlist_id: str) -> list[dict[str, Any]]:
        self._garantir_usuario()
        res = self._gw_call("playlist.getSongs", {"PLAYLIST_ID": str(playlist_id), "nb": -1})
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return [item for item in res["data"] if isinstance(item, dict)]
        return []

    def get_user_playlists(self, user_id: str | None = None, *, limite: int = 100) -> list[dict[str, Any]]:
        usuario = self._garantir_usuario()
        alvo = str(user_id or usuario.id)
        res = self._gw_call(
            "deezer.pageProfile",
            {"USER_ID": int(alvo) if alvo.isdigit() else alvo, "tab": "playlists", "nb": limite},
        )
        if not isinstance(res, dict):
            return []
        tab = res.get("TAB")
        playlists = tab.get("playlists") if isinstance(tab, dict) else None
        dados = playlists.get("data") if isinstance(playlists, dict) else None
        return [p for p in dados if isinstance(p, dict)] if isinstance(dados, list) else []

    def get_favorite_track_ids(self, *, limite: int = 100000) -> list[str]:
        self._garantir_usuario()
        res = self._gw_call("song.getFavoriteIds", {"nb": limite, "start": 0})
        if not isinstance(res, dict) or not isinstance(res.get("data"), list):
            return []
        return [
            _texto(item.get("SNG_ID"))
            for item in res["data"]
            if isinstance(item, dict) and item.get("SNG_ID")
        ]

    def get_artist_info(self, art_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call("artist.getData", {"ART_ID": str(art_id)})
        return res if isinstance(res, dict) else {}

    def get_artist_discography(self, art_id: str, *, limite_pagina: int = 100) -> list[dict[str, Any]]:
        self._garantir_usuario()
        albuns: list[dict[str, Any]] = []
        inicio = 0
        while True:
            res = self._gw_call(
                "album.getDiscography",
                {
                    "ART_ID": str(art_id),
                    "discography_mode": "all",
                    "nb": limite_pagina,
                    "nb_songs": 0,
                    "start": inicio,
                },
            )
            if not isinstance(res, dict):
                break
            pagina = res.get("data")
            if not isinstance(pagina, list) or not pagina:
                break
            albuns.extend(item for item in pagina if isinstance(item, dict))
            total = _inteiro(res.get("total")) or 0
            inicio += len(pagina)
            if inicio >= total:
                break
        return albuns

    def get_lyrics(self, sng_id: str) -> tuple[str, bool]:
        """Retorna ``(texto_letra, eh_sincronizada)`` do gateway, ou ``("", False)``."""
        self._garantir_usuario()
        res = self._gw_call("song.getLyrics", {"SNG_ID": str(sng_id)})
        if not isinstance(res, dict):
            return "", False
        sincronizadas = res.get("LYRICS_SYNC_JSON")
        if isinstance(sincronizadas, list):
            linhas: list[str] = []
            for item in sincronizadas:
                if not isinstance(item, dict):
                    continue
                lrc_ts = _texto(item.get("lrc_timestamp"))
                texto = _texto(item.get("line"))
                if lrc_ts:
                    linhas.append(f"{lrc_ts}{texto}")
            if linhas:
                return "\n".join(linhas), True
        texto_plano = _texto(res.get("LYRICS_TEXT"))
        if texto_plano:
            return texto_plano, False
        return "", False

    # -- mídia --------------------------------------------------------------
    def get_track_url(self, track_token: str, formato: str) -> str | None:
        """Obtém URL de stream assinada via ``media.deezer.com/v1/get_url``."""
        usuario = self._garantir_usuario()
        if not usuario.license_token:
            raise AuthError("conta sem license_token no Deezer; faça login novamente com `dzdl login`")
        if not track_token:
            return None
        try:
            with make_sync_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=30,
                follow_redirects=True,
            ) as cliente:
                resposta = cliente.post(
                    MEDIA_URL,
                    headers={"User-Agent": _USER_AGENT},
                    json={
                        "license_token": usuario.license_token,
                        "media": [
                            {
                                "type": "FULL",
                                "formats": [{"cipher": "BF_CBC_STRIPE", "format": formato}],
                            }
                        ],
                        "track_tokens": [track_token],
                    },
                )
                resposta.raise_for_status()
                corpo = resposta.json()
        except httpx.HTTPError as exc:
            raise DeezerUltraError(f"falha de rede na Media API do Deezer: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise DeezerUltraError("resposta JSON inválida da Media API do Deezer") from exc

        if not isinstance(corpo, dict):
            return None
        dados = corpo.get("data")
        if not isinstance(dados, list):
            return None
        for item in dados:
            if not isinstance(item, dict) or item.get("errors"):
                continue
            midias = item.get("media")
            if not isinstance(midias, list) or not midias:
                continue
            fontes = midias[0].get("sources") if isinstance(midias[0], dict) else None
            if not isinstance(fontes, list) or not fontes:
                continue
            url = _texto(fontes[0].get("url")) if isinstance(fontes[0], dict) else ""
            if url:
                return url
        return None

    def resolve_stream_url(
        self,
        track_data: dict[str, Any],
        qualidade: int,
        *,
        allow_fallback: bool = True,
    ) -> tuple[str, str, str, str, str]:
        """Resolve ``(url, formato_api, extensao, rotulo_qualidade, track_id_efetivo)``.

        Tenta o formato pedido e, se ``allow_fallback=True``, degrada até
        ``MP3_128`` conforme o plano da conta. Se a faixa principal não
        estiver disponível e houver ``FALLBACK.TRACK_TOKEN``, tenta a faixa
        substituta indicada pelo próprio Deezer.
        """
        sng_id = _texto(track_data.get("SNG_ID"))
        candidatos_faixa: list[tuple[str, str]] = []
        token_principal = _texto(track_data.get("TRACK_TOKEN"))
        if token_principal:
            candidatos_faixa.append((sng_id, token_principal))
        fallback = track_data.get("FALLBACK")
        if isinstance(fallback, dict):
            fb_id = _texto(fallback.get("SNG_ID")) or sng_id
            fb_token = _texto(fallback.get("TRACK_TOKEN"))
            if fb_token and fb_id != sng_id:
                candidatos_faixa.append((fb_id, fb_token))

        formatos = _formatos_candidatos(qualidade, allow_fallback=allow_fallback)
        for id_faixa, track_token in candidatos_faixa:
            for formato_api, extensao, rotulo in formatos:
                url = self.get_track_url(track_token, formato_api)
                if url:
                    return url, formato_api, extensao, rotulo, id_faixa

        usuario = self._garantir_usuario()
        desejado = FORMATOS_POR_QUALIDADE.get(qualidade, "FLAC")
        dica = ""
        if desejado == "FLAC" and usuario.can_stream_lossless is False:
            dica = " (a conta não tem lossless confirmado no media.deezer.com)"
        elif desejado == "FLAC" and usuario.can_stream_lossless is None:
            dica = " (lossless não confirmado na sessão; confira com `dzdl auth`)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is False:
            dica = " (a conta não tem HQ confirmado no media.deezer.com)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is None:
            dica = " (HQ não confirmado na sessão; confira com `dzdl auth`)"
        raise DeezerUltraError(
            f"o Deezer não liberou stream para a faixa {sng_id or '?'} em {desejado}{dica}"
        )
