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

import asyncio
import contextvars
import random
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
from ultra_core.demora import vigiar, vigiar_async
from ultra_core.http_cliente import make_async_client, make_sync_client

from deezer_dl.api.models import Faixa
from deezer_dl.downloads.transferencia import TransferenciaCancelada, retry_after_segundos
from deezer_dl.nucleo.exceptions import AuthError, DeezerUltraError
from deezer_dl.nucleo.executores import rodar
from deezer_dl.nucleo.explicito import combinar_explicito, explicito_de_status, limpar_marcador

GW_URL = "https://www.deezer.com/ajax/gw-light.php"
# Timeout por fase (antes escalar 30 s p/ tudo): conectar 10 s, ler
# sem dados 20 s -- resolução do stream não fica muda meio minuto.
_TIMEOUT_GATEWAY = httpx.Timeout(20.0, connect=10.0, read=20.0, write=10.0, pool=10.0)
_TENTATIVAS_STREAM_ASYNC: contextvars.ContextVar[list[dict[str, str]] | None] = contextvars.ContextVar(
    "dzdl_tentativas_stream_async", default=None
)
_RESOLUCAO_STREAM_ASYNC: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "dzdl_resolucao_stream_async", default=None
)


def _timeout_no_prazo(prazo_s: float | None) -> httpx.Timeout:
    """Timeout por fase limitado ao orçamento restante da fonte.

    A letra nativa é uma fonte da cascata (15s): JWT + GraphQL +
    fallback gw-light dividem esse teto, sem comer o tempo dos
    provedores externos e do Google dentro dos 45s/faixa. Sem
    prazo, vale o timeout padrão do gateway.
    """
    if prazo_s is None:
        return _TIMEOUT_GATEWAY
    teto = max(0.001, min(20.0, float(prazo_s)))
    fase = min(10.0, teto)
    return httpx.Timeout(teto, connect=fase, read=teto, write=fase, pool=fase)


def _accept_language(idioma: str) -> str:
    """``Accept-Language`` do idioma alvo da tradução.

    Sem ele, o ``lineTranslated`` do GraphQL depende do locale da
    conta/sessão e pode vir vazio mesmo havendo tradução humana.
    Idioma explicitamente vazio devolve ``""`` (tradução não
    pedida: sem header e sem entregar ``lineTranslated``); valor
    fora do formato de idioma cai p/ pt-BR (nunca header
    arbitrário vindo do config).
    """
    valor = str(idioma or "").strip().replace("_", "-")
    if not valor:
        return ""
    if valor.lower() == "pt":
        return "pt-BR"
    if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", valor):
        return valor
    return "pt-BR"


def _executar_no_prazo(funcao: Any, prazo_s: float | None, padrao: Any) -> Any:
    """Executa com prazo absoluto de parede p/ quem chama.

    Timeout por fase do httpx não limita conexão+leitura+redirect
    somados, fila do limitador nem transporte bloqueado. Com
    prazo, a operação roda em fio daemon e o chamador retoma no
    vencimento com ``padrao``; o resultado tardio é descartado.
    """
    if prazo_s is None:
        return funcao()
    if prazo_s <= 0:
        return padrao
    caixa: dict[str, Any] = {}

    def alvo() -> None:
        try:
            caixa["resultado"] = funcao()
        except BaseException as exc:  # repassa no fio chamador
            caixa["erro"] = exc

    fio = threading.Thread(target=alvo, name="dzdl-letra-gateway", daemon=True)
    fio.start()
    fio.join(max(0.0, float(prazo_s)))
    if fio.is_alive():
        return padrao
    if "erro" in caixa:
        raise caixa["erro"]
    return caixa.get("resultado", padrao)


async def _executar_no_prazo_async(funcao: Any, prazo_s: float | None, padrao: Any) -> Any:
    """Prazo absoluto async: cancela a consulta, sem fio órfão."""
    if prazo_s is None:
        return await funcao()
    if prazo_s <= 0:
        return padrao
    try:
        return await asyncio.wait_for(funcao(), timeout=float(prazo_s))
    except TimeoutError:
        return padrao


_STATUS_MEDIA_RETENTAVEIS = frozenset({408, 425, 429, 500, 502, 503, 504})
MEDIA_URL = "https://media.deezer.com/v1/get_url"
# Player web oficial: letra sincronizada + tradução humana da
# conta via GraphQL pipe (JWT curto derivado do ARL, só memória).
PIPE_URL = "https://pipe.deezer.com/api"
AUTH_ARL_URL = "https://auth.deezer.com/login/arl?i=c&jo=p&rto=n"
_QUERY_LETRA = (
    "query GetLyrics($trackId: String!) { track(trackId: $trackId) { "
    "lyrics { text synchronizedLines { line lineTranslated "
    "lrcTimestamp milliseconds duration } } } }"
)
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# Pedido ao CDN igual ao player web oficial: mesmo UA do gateway
# e Accept genérico; sem cookie/credencial (URL assinada basta).
HEADERS_CDN = {"User-Agent": _USER_AGENT, "Accept": "*/*"}

# Ordem de fallback: quality 3=FLAC_24 (provado na conta Premium
# BR em 2026-12-30: 5/7 faixas confirmadas liberaram), 2=FLAC,
# 1=MP3_320, 0=MP3_128. Rótulo é o formato, nunca promessa de
# bits/taxa: quem prova é a sonda do arquivo entregue.
FORMATOS_ORDEM: list[tuple[str, str, str]] = [
    ("FLAC_24", ".flac", "FLAC Hi-Res"),
    ("FLAC", ".flac", "FLAC"),
    ("MP3_320", ".mp3", "MP3 320 kbps"),
    ("MP3_128", ".mp3", "MP3 128 kbps"),
]
FORMATOS_POR_QUALIDADE: dict[int, str] = {0: "MP3_128", 1: "MP3_320", 2: "FLAC", 3: "FLAC_24"}
ROTULOS_QUALIDADE: dict[int, str] = {
    0: "qualidade 0 (MP3_128)",
    1: "qualidade 1 (MP3_320)",
    2: "qualidade 2 (FLAC)",
    3: "qualidade 3 (FLAC Hi-Res, teto 24bit/192kHz; formato API FLAC_24)",
}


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


def _capa_gw(alb_picture: str, tamanho: int = 1200, tipo: str = "cover") -> str:
    if not alb_picture:
        return ""
    if alb_picture.startswith(("http://", "https://")):
        return alb_picture
    return (
        f"https://e-cdns-images.dzcdn.net/images/{tipo}/{alb_picture}/{tamanho}x{tamanho}-000000-80-0-0.jpg"
    )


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
    # Só leitura de campo já presente na resposta (mecanismo
    # ARL/gateway intocado): status da faixa vence o bool legado;
    # ausente/desconhecido degrada p/ None sem marcar.
    explicita = combinar_explicito(
        explicito_de_status(dados.get("EXPLICIT_TRACK_CONTENT")),
        explicito_de_status(dados.get("EXPLICIT_LYRICS")),
    )
    duracao = _float_opc(dados.get("DURATION"))
    compositores: list[str] = []
    creditos: dict[str, list[str]] = {}
    _papeis_credito = {
        "lyricist": "LYRICIST",
        "producer": "PRODUCER",
        "mixer": "MIXER",
        "engineer": "ENGINEER",
        "arranger": "ARRANGER",
        "conductor": "CONDUCTOR",
    }
    contribuidores = dados.get("SNG_CONTRIBUTORS")
    if isinstance(contribuidores, dict):
        for papel, nomes in contribuidores.items():
            if not isinstance(nomes, list):
                continue
            limpos = [_texto(nome) for nome in nomes if _texto(nome)]
            if str(papel).lower() in ("composer", "compositor"):
                compositores.extend(limpos)
            elif str(papel).lower() in _papeis_credito:
                creditos.setdefault(_papeis_credito[str(papel).lower()], []).extend(limpos)
            elif str(papel).lower() in ("main_artist", "featured_artist", "artist"):
                artistas.extend(limpos)
        artistas = list(dict.fromkeys(artistas))
    fallback: dict[str, Any] = dados["FALLBACK"] if isinstance(dados.get("FALLBACK"), dict) else {}
    return Faixa(
        id=_texto(dados.get("SNG_ID")),
        titulo=limpar_marcador(titulo),
        artista=artista,
        artista_id=_texto(dados.get("ART_ID")),
        album=limpar_marcador(_texto(dados.get("ALB_TITLE"))),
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
        compositores=list(dict.fromkeys(compositores)),
        creditos={k: list(dict.fromkeys(v)) for k, v in creditos.items()},
        capa_url=_capa_gw(_texto(dados.get("ALB_PICTURE"))),
        rank=_inteiro(dados.get("SNG_RANK") or dados.get("RANK")),
        link=f"https://www.deezer.com/track/{_texto(dados.get('SNG_ID'))}" if dados.get("SNG_ID") else "",
        album_link=f"https://www.deezer.com/album/{_texto(dados.get('ALB_ID'))}"
        if dados.get("ALB_ID")
        else "",
        artista_link=f"https://www.deezer.com/artist/{_texto(dados.get('ART_ID'))}"
        if dados.get("ART_ID")
        else "",
        track_token=_texto(dados.get("TRACK_TOKEN")),
        fallback_id=_texto(fallback.get("SNG_ID")),
        fallback_token=_texto(fallback.get("TRACK_TOKEN")),
        md5_origin=_texto(dados.get("MD5_ORIGIN")),
        media_version=_texto(dados.get("MEDIA_VERSION")),
        filesize_flac=_inteiro(dados.get("FILESIZE_FLAC")) or 0,
        filesize_flac_24=_inteiro(dados.get("FILESIZE_FLAC_24")) or 0,
        fallback_filesize_flac_24=_inteiro(fallback.get("FILESIZE_FLAC_24")) or 0,
        filesize_mp3_320=_inteiro(dados.get("FILESIZE_MP3_320")) or 0,
        filesize_mp3_128=_inteiro(dados.get("FILESIZE_MP3_128")) or 0,
        gain=_float_opc(dados.get("GAIN")),
        lyrics_id=_texto(dados.get("LYRICS_ID")),
        explicit_content_lyrics=_inteiro(dados.get("EXPLICIT_TRACK_CONTENT")),
    )


def _sanitizar_erro_servidor(texto: object) -> str:
    """Erro do servidor pronto p/ tela: sem URL/token, curto.

    Só código/mensagem/tipo da resposta entram; URL assinada,
    ``license_token``/``track_token``/ARL e sequências longas que
    pareçam credencial são removidos, nunca ecoados.
    """
    limpo = " ".join(str(texto or "").split())
    limpo = re.sub(r"https?://\S+", "<url omitida>", limpo)
    limpo = re.sub(
        r"(?i)\b(license_token|track_token|access_token|api_token|arl|token|secret|signature|sig)"
        r"\s*[:=]\s*\S+",
        r"\1=<omitido>",
        limpo,
    )
    limpo = re.sub(r"\b[A-Za-z0-9_\-]{40,}\b", "<omitido>", limpo)
    return limpo[:200].strip()


def classificar_erro_stream(texto: object, *, http_status: int | None = None) -> str:
    """Categoria do erro **pelo que a resposta diz**, sem inventar causa.

    Entitlement, formato, DRM, região/direitos e sessão só são
    afirmados quando a mensagem do Deezer (ou o status, quando ele
    é inequívoco) diz isso; código pelado/desconhecido fica
    "causa não classificada" -- nunca vira "plano sem lossless"
    por chute. HTTP 403 sozinho é ambíguo (entitlement, região ou
    URL/licença expirada) e é dito como ambíguo.
    """
    bruto = str(texto or "").lower()
    if http_status == 429 or "rate limit" in bruto or "too many" in bruto:
        return "limite de requisições"
    if any(
        termo in bruto
        for termo in ("drm", "widevine", "playready", "fairplay", "protected content", "conteúdo protegido")
    ):
        return "DRM/proteção"
    if any(
        termo in bruto
        for termo in (
            "territor",
            "country",
            "region",
            "região",
            "geo",
            "rights",
            "direitos",
            "not available in your",
            "unavailable in your",
        )
    ):
        return "região/direitos territoriais"
    if (
        any(
            termo in bruto
            for termo in (
                "license_token",
                "track_token",
                "invalid token",
                "token expired",
                "expired token",
                "unauthorized",
                "not logged",
                "invalid user",
                "session",
                "sessão",
                "login",
            )
        )
        or http_status == 401
    ):
        return "sessão/token"
    if any(
        termo in bruto
        for termo in (
            "subscription",
            "premium",
            "entitlement",
            "not entitled",
            "upgrade",
            "plan",
            "plano",
            "assinatura",
            "license",
            "licença",
            "not allowed",
            "forbidden",
        )
    ):
        return "entitlement/plano da conta"
    if http_status == 403:
        return "acesso negado (entitlement, região ou licença/URL expirada; HTTP 403 não distingue)"
    if http_status in (404, 410) or any(
        termo in bruto
        for termo in (
            "format",
            "formato",
            "not available",
            "unavailable",
            "indisponível",
            "no media",
            "no source",
            "unsupported",
            "not found",
        )
    ):
        return "formato indisponível para a faixa"
    if http_status is not None and http_status >= 500:
        return "servidor do Deezer"
    if any(termo in bruto for termo in ("timeout", "timed out", "connection", "network", "rede")):
        return "rede"
    return "causa não classificada pela resposta do Deezer"


def _extrair_erros_midia(item: dict[str, Any]) -> list[str]:
    """Mensagens de ``errors`` da Media API, sanitizadas (código+texto)."""
    erros = item.get("errors")
    if not isinstance(erros, list):
        return []
    mensagens: list[str] = []
    for erro in erros:
        if isinstance(erro, dict):
            partes = []
            codigo = erro.get("code")
            if codigo not in (None, ""):
                partes.append(f"código {_sanitizar_erro_servidor(codigo)}")
            for chave in ("message", "msg", "type", "name", "error"):
                valor = erro.get(chave)
                if valor not in (None, ""):
                    partes.append(_sanitizar_erro_servidor(valor))
                    break
            mensagens.append(": ".join(partes) if partes else "erro sem código/mensagem")
        elif erro not in (None, ""):
            mensagens.append(_sanitizar_erro_servidor(erro))
    return [m for m in mensagens if m]


def _formatos_candidatos(qualidade: int, *, allow_fallback: bool) -> list[tuple[str, str, str]]:
    if qualidade not in FORMATOS_POR_QUALIDADE:
        raise DeezerUltraError(f"qualidade inválida: {qualidade} (use 0, 1, 2 ou 3)")
    desejado = FORMATOS_POR_QUALIDADE[qualidade]
    indice = next((i for i, f in enumerate(FORMATOS_ORDEM) if f[0] == desejado), 0)
    if allow_fallback:
        return FORMATOS_ORDEM[indice:]
    return [FORMATOS_ORDEM[indice]]


def _candidatos_faixa(track_data: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """``(id, token, substituta)`` principal e FALLBACK, sem duplicar token.

    Substituta com o mesmo ID e token diferente entra: no teste
    real o Hi-Res às vezes só liberou pelo token do FALLBACK.
    Token idêntico ao principal não é tentado duas vezes.
    """
    sng_id = _texto(track_data.get("SNG_ID"))
    candidatos: list[tuple[str, str, bool]] = []
    token_principal = _texto(track_data.get("TRACK_TOKEN"))
    if token_principal:
        candidatos.append((sng_id, token_principal, False))
    fallback = track_data.get("FALLBACK")
    if isinstance(fallback, dict):
        fb_id = _texto(fallback.get("SNG_ID")) or sng_id
        fb_token = _texto(fallback.get("TRACK_TOKEN"))
        if fb_token and fb_token != token_principal:
            candidatos.append((fb_id, fb_token, True))
    return candidatos


def _ordem_tentativas(
    formatos: list[tuple[str, str, str]],
    candidatos: list[tuple[str, str, bool]],
    qualidade: int,
) -> list[tuple[tuple[str, str, str], tuple[str, str, bool]]]:
    """Hi-Res prioriza formato; demais, a faixa pedida (comportamento atual)."""
    if qualidade >= 3:
        return [(formato, candidato) for formato in formatos for candidato in candidatos]
    return [(formato, candidato) for candidato in candidatos for formato in formatos]


def _extrair_url_midia(corpo: dict[str, Any], formato: str) -> tuple[str, list[tuple[str, str]]]:
    """URL só se o ``format`` devolvido for o pedido.

    Rebaixamento silencioso da Media API (pediu FLAC_24, devolveu
    FLAC) é recusa daquele formato, registrada com motivo -- nunca
    sucesso fingindo o formato pedido. Formato ausente também não
    prova nada e é recusado. Devolve ``(url, [(erro, categoria)])``.
    """
    mensagens: list[tuple[str, str]] = []
    for item in corpo.get("data") or []:
        if not isinstance(item, dict):
            continue
        erros = _extrair_erros_midia(item)
        if erros:
            mensagens.extend((erro, "") for erro in erros)
            continue
        midias = item.get("media")
        if not isinstance(midias, list):
            continue
        for midia in midias:
            if not isinstance(midia, dict):
                continue
            fontes = midia.get("sources")
            if not isinstance(fontes, list) or not fontes:
                continue
            url = _texto(fontes[0].get("url")) if isinstance(fontes[0], dict) else ""
            if not url:
                continue
            formato_resposta = _texto(midia.get("format")).upper()
            if formato_resposta == formato:
                return url, mensagens
            mensagens.append(
                (
                    f"Media API devolveu {formato_resposta or 'formato não informado'} "
                    f"quando {formato} foi pedido; fonte recusada",
                    "formato indisponível para a faixa",
                )
            )
    return "", mensagens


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
        limitador: Any = None,
    ) -> None:
        valor = (arl or "").strip()
        if not valor or any(ch.isspace() for ch in valor):
            raise AuthError("ARL vazio ou em formato inválido")
        self._arl = valor
        self._proxy = proxy or None
        self._transporte = transporte
        self._limitador = limitador
        self._api_token: str | None = None
        self._usuario: UsuarioGateway | None = None
        self._lock = threading.RLock()
        # Renovação de sessão single-flight sem segurar a trava de
        # estado durante a rede: segurar ``_lock`` no await/rede
        # congelava o laço async (snapshot da próxima faixa) e os
        # fios sync de letra/capa atrás da renovação.
        self._renovacao_em_curso = False
        self._renovacao_cond = threading.Condition(self._lock)
        # Tentativas/resolução do stream por thread: downloads em
        # paralelo compartilham o cliente e o motivo de uma faixa
        # nunca pode colar no aviso de outra.
        self._local_stream = threading.local()
        # Cooldown da Media API (Retry-After) vale p/ a próxima
        # requisição, inclusive outro formato/faixa (devin PR #22).
        self._media_cooldown_ate = 0.0
        self._media_cooldown_trava = threading.Lock()
        self._cookies: dict[str, str] = {"arl": valor}
        self._jwt_pipe = ""
        self._jwt_pipe_expira = 0.0
        self._jwt_trava = threading.Lock()
        self._jwt_em_curso = False
        self._jwt_cond = threading.Condition(self._jwt_trava)

    def __repr__(self) -> str:
        logado = self._usuario is not None
        return f"ClienteGateway(autenticado={logado!r})"

    def _sessao_pronta(self, token_usado: str | None) -> bool:
        if token_usado is not None:
            return bool(self._api_token and self._api_token != token_usado)
        return self._usuario is not None and bool(self._api_token)

    def _reservar_renovacao_sync(self, token_usado: str | None, prazo_s: float | None) -> bool:
        limite = None if prazo_s is None else time.monotonic() + max(0.0, prazo_s)
        with self._renovacao_cond:
            while not self._sessao_pronta(token_usado):
                if not self._renovacao_em_curso:
                    self._renovacao_em_curso = True
                    return True
                restante = None if limite is None else limite - time.monotonic()
                if restante is not None and restante <= 0:
                    raise TimeoutError("prazo esgotado aguardando renovação da sessão")
                self._renovacao_cond.wait(timeout=restante)
            return False

    async def _reservar_renovacao_async(self, token_usado: str | None, prazo_s: float | None) -> bool:
        limite = None if prazo_s is None else time.monotonic() + max(0.0, prazo_s)
        while True:
            with self._lock:
                if self._sessao_pronta(token_usado):
                    return False
                if not self._renovacao_em_curso:
                    self._renovacao_em_curso = True
                    return True
            restante = None if limite is None else limite - time.monotonic()
            if restante is not None and restante <= 0:
                raise TimeoutError("prazo esgotado aguardando renovação da sessão")
            await asyncio.sleep(0.05 if restante is None else min(0.05, restante))

    def _liberar_renovacao(self) -> None:
        with self._renovacao_cond:
            self._renovacao_em_curso = False
            self._renovacao_cond.notify_all()

    def _renovar_sessao_sync(self, token_usado: str | None, prazo_s: float | None) -> None:
        if not self._reservar_renovacao_sync(token_usado, prazo_s):
            return
        try:
            with self._lock:
                self._api_token = ""
                if token_usado is not None:
                    self._cookies = {"arl": self._arl}
            self.get_user_data(prazo_s=prazo_s)
        finally:
            self._liberar_renovacao()

    async def _renovar_sessao_async(self, token_usado: str | None, prazo_s: float | None) -> None:
        if not await self._reservar_renovacao_async(token_usado, prazo_s):
            return
        try:
            with self._lock:
                self._api_token = ""
                if token_usado is not None:
                    self._cookies = {"arl": self._arl}
            await self.get_user_data_async(prazo_s=prazo_s)
        finally:
            self._liberar_renovacao()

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
        prazo_s: float | None = None,
    ) -> Any:
        # Catálogo padrão com ARL passa por aqui: sem vigia, gateway/
        # token lento era espera muda antes do painel (qobuz vigia
        # toda chamada da API). Item é só o método, nunca token.
        from deezer_dl.nucleo.debug_etapas import etapa as _etapa_debug

        with (
            vigiar("consultando o gateway do Deezer", servico="Deezer", item=metodo),
            _etapa_debug(f"gateway {metodo}"),
        ):
            return self._gw_call_sem_vigia(
                metodo,
                payload,
                permitir_renovar_token=permitir_renovar_token,
                prazo_s=prazo_s,
            )

    def _gw_call_sem_vigia(
        self,
        metodo: str,
        payload: dict[str, Any] | None = None,
        *,
        permitir_renovar_token: bool = True,
        prazo_s: float | None = None,
    ) -> Any:
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        with self._lock:
            token_usado = self._api_token
            token = token_usado if (metodo != "deezer.getUserData" and token_usado) else "null"
            cookies_snapshot = dict(self._cookies)
        if self._limitador is not None:
            self._limitador.esperar()
        if prazo_s is not None and (_restante() or 0.0) <= 0:
            raise TimeoutError("prazo da fonte esgotado antes da chamada ao gateway")

        try:
            with make_sync_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=_timeout_no_prazo(_restante()),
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
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                raise TimeoutError("prazo da fonte esgotado durante a chamada ao gateway")
        except TimeoutError:
            raise
        except httpx.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status:
                categoria = classificar_erro_stream("", http_status=int(status))
                raise DeezerUltraError(
                    f"API Gateway do Deezer ({metodo}) respondeu HTTP {status} [{categoria}]"
                ) from exc
            raise DeezerUltraError(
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
                if prazo_s is not None and (_restante() or 0.0) <= 0:
                    raise TimeoutError("prazo da fonte esgotado antes de renovar a sessão")
                self._renovar_sessao_sync(token_usado, _restante())
                return self._gw_call(metodo, payload, permitir_renovar_token=False, prazo_s=_restante())
            if "NOT_LOGGED" in erro_msg.upper() or "INVALID_USER" in erro_msg.upper():
                raise AuthError("sessão/token: sessão ARL inválida ou expirada; rode `dzdl login` de novo")
            categoria = classificar_erro_stream(erro_msg)
            raise DeezerUltraError(
                f"API Gateway Deezer ({metodo}) [{categoria}]: {_sanitizar_erro_servidor(erro_msg)}"
            )

        return dados.get("results")

    # -- autenticação -------------------------------------------------------
    def get_user_data(self, *, prazo_s: float | None = None) -> UsuarioGateway:
        resultados = self._gw_call("deezer.getUserData", {}, prazo_s=prazo_s)
        if not isinstance(resultados, dict):
            raise AuthError("resposta inesperada ao validar sessão Deezer")
        check_form = resultados.get("checkForm")
        if check_form not in (None, ""):
            with self._lock:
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
        with self._lock:
            self._usuario = info
        return info

    def _garantir_usuario(self, *, prazo_s: float | None = None) -> UsuarioGateway:
        if self._usuario is None or not self._api_token:
            self._renovar_sessao_sync(None, prazo_s)
        if self._usuario is None:
            return self.get_user_data(prazo_s=prazo_s)
        return self._usuario

    # -- catálogo / metadados -----------------------------------------------
    def get_track(self, sng_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call("song.getData", {"SNG_ID": str(sng_id)})
        if not isinstance(res, dict):
            raise DeezerUltraError(f"faixa {sng_id} não retornada pelo gateway Deezer")
        return res

    def search(self, query: str, *, start: int = 0, nb: int = 50) -> dict[str, Any]:
        """Busca do player web (``deezer.pageSearch``), por tipo."""
        self._garantir_usuario()
        res = self._gw_call(
            "deezer.pageSearch",
            {"query": str(query), "start": max(0, int(start)), "nb": max(1, int(nb))},
        )
        return res if isinstance(res, dict) else {}

    def get_album_page(self, alb_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call(
            "deezer.pageAlbum",
            {"alb_id": str(alb_id), "header": True, "lang": "en"},
        )
        return res if isinstance(res, dict) else {}

    def get_artist_page(self, art_id: str) -> dict[str, Any]:
        self._garantir_usuario()
        res = self._gw_call("deezer.pageArtist", {"art_id": str(art_id), "lang": "en"})
        return res if isinstance(res, dict) else {}

    def get_profile_tab(self, tab: str, *, limite: int = 100) -> list[dict[str, Any]]:
        usuario = self._garantir_usuario()
        res = self._gw_call(
            "deezer.pageProfile",
            {
                "USER_ID": int(usuario.id) if usuario.id.isdecimal() else usuario.id,
                "tab": str(tab),
                "nb": max(1, int(limite)),
            },
        )
        if not isinstance(res, dict):
            return []
        pagina = res.get("TAB")
        secao = pagina.get(tab) if isinstance(pagina, dict) else None
        dados = secao.get("data") if isinstance(secao, dict) else None
        return [item for item in dados if isinstance(item, dict)] if isinstance(dados, list) else []

    def get_tracks_by_ids(self, ids: list[str], *, lote: int = 50) -> list[dict[str, Any]]:
        self._garantir_usuario()
        saida: list[dict[str, Any]] = []
        for i in range(0, len(ids), max(1, lote)):
            fatia = [int(x) if str(x).isdecimal() else x for x in ids[i : i + lote]]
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
            {"USER_ID": int(alvo) if alvo.isdecimal() else alvo, "tab": "playlists", "nb": limite},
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

    def _jwt_do_arl(self, *, forcar: bool = False, prazo_s: float | None = None) -> str:
        """JWT curto do pipe derivado do ARL; só memória, nunca log/disco.

        Single-flight sem segurar a trava durante a rede: quem
        espera divide o prazo da fonte e recebe o JWT renovado;
        antes, a trava segurada no POST bloqueava os outros fios
        de letra atrás desta consulta.
        """
        inicio = time.monotonic()
        with self._jwt_cond:
            while self._jwt_em_curso:
                restante = None if prazo_s is None else prazo_s - (time.monotonic() - inicio)
                if restante is not None and restante <= 0:
                    return ""
                self._jwt_cond.wait(timeout=restante)
            restante = None if prazo_s is None else prazo_s - (time.monotonic() - inicio)
            if restante is not None and restante <= 0:
                return ""
            if self._jwt_pipe and not forcar and time.monotonic() < self._jwt_pipe_expira:
                return self._jwt_pipe
            self._jwt_em_curso = True
        try:
            with self._lock:
                cookies_snapshot = dict(self._cookies)
            try:
                with make_sync_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_timeout_no_prazo(restante),
                    follow_redirects=True,
                    cookies=cookies_snapshot,
                ) as cliente:
                    resposta = cliente.post(AUTH_ARL_URL, headers={"User-Agent": _USER_AGENT})
                dados = resposta.json() if resposta.status_code < 400 else {}
            except (httpx.HTTPError, ValueError):
                dados = {}
            jwt = _texto(dados.get("jwt")) if isinstance(dados, dict) else ""
            if prazo_s is not None and time.monotonic() - inicio >= prazo_s:
                return ""
            with self._jwt_trava:
                self._jwt_pipe = jwt
                self._jwt_pipe_expira = time.monotonic() + 25 * 60 if jwt else 0.0
            return jwt
        finally:
            with self._jwt_cond:
                self._jwt_em_curso = False
                self._jwt_cond.notify_all()

    def get_lyrics_graphql(
        self, sng_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        return _executar_no_prazo(
            lambda: self._get_lyrics_graphql(sng_id, idioma=idioma, prazo_s=prazo_s),
            prazo_s,
            ("", False, False, ()),
        )

    def _get_lyrics_graphql(
        self, sng_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """(LRC intercalado, sincronizada, bilíngue, pares) do pipe.

        Pares ``(inicio_ms, original, tradução)`` preservam a
        separação p/ TTML/campo de tradução (devin PR #42).

        ``lineTranslated`` é a tradução humana da conta: entra no
        mesmo timestamp da linha original (formato bilíngue dos
        irmãos), provedor primeiro -- Google só traduz vencedora
        sem humana, no motor. O ``Accept-Language`` leva o idioma
        alvo (``lyrics_translation_lang``, padrão pt-BR): sem ele
        a tradução dependia do locale da conta/sessão e vinha
        vazia. JWT + consulta dividem ``prazo_s`` (teto da fonte).
        Falha/401 renovado sem sucesso devolve vazio p/ o fallback
        gw-light, sem ecoar segredo.
        """
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        for tentativa in (1, 2):
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            jwt = self._jwt_do_arl(forcar=tentativa == 2, prazo_s=_restante())
            if not jwt:
                return "", False, False, ()
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            try:
                with make_sync_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_timeout_no_prazo(_restante()),
                    follow_redirects=True,
                ) as cliente:
                    cabecalhos = {
                        "User-Agent": _USER_AGENT,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "Authorization": f"Bearer {jwt}",
                    }
                    aceito = _accept_language(idioma)
                    if aceito:
                        cabecalhos["Accept-Language"] = aceito
                    resposta = cliente.post(
                        PIPE_URL,
                        headers=cabecalhos,
                        json={"query": _QUERY_LETRA, "variables": {"trackId": str(sng_id)}},
                    )
            except httpx.HTTPError:
                return "", False, False, ()
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            if resposta.status_code == 401 and tentativa == 1:
                continue
            if resposta.status_code >= 400:
                return "", False, False, ()
            try:
                dados = resposta.json()
            except ValueError:
                return "", False, False, ()
            break
        else:
            return "", False, False, ()
        track = ((dados.get("data") or {}).get("track") or {}) if isinstance(dados, dict) else {}
        letra = track.get("lyrics") if isinstance(track, dict) else None
        if not isinstance(letra, dict):
            return "", False, False, ()
        linhas: list[str] = []
        pares: list[tuple[int | None, str, str]] = []
        bilingue = False
        sincronizadas = letra.get("synchronizedLines")
        if isinstance(sincronizadas, list):
            for item in sincronizadas:
                if not isinstance(item, dict):
                    continue
                ts = _texto(item.get("lrcTimestamp"))
                if not ts:
                    ms = item.get("milliseconds")
                    if isinstance(ms, (int, float)) and ms >= 0:
                        total_s = int(ms) // 1000
                        ts = f"[{total_s // 60:02d}:{total_s % 60:02d}.{int(ms) % 1000 // 10:02d}]"
                if not ts:
                    continue
                if not ts.startswith("["):
                    ts = f"[{ts}]"
                linha = _texto(item.get("line"))
                # Idioma vazio = tradução não pedida: nem entrega
                # lineTranslated se o servidor mandar mesmo assim.
                traduzida = _texto(item.get("lineTranslated")) if str(idioma or "").strip() else ""
                ms_item = item.get("milliseconds")
                if not (isinstance(ms_item, (int, float)) and ms_item >= 0):
                    # Tempo só no lrcTimestamp também vira ms do
                    # par estruturado (TTML/campo tradução).
                    marcador = re.match(r"\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]", ts)
                    if marcador:
                        frac = (marcador.group(3) or "0").ljust(3, "0")
                        ms_item = int(marcador.group(1)) * 60000 + int(marcador.group(2)) * 1000 + int(frac)
                pares.append(
                    (
                        int(ms_item) if isinstance(ms_item, (int, float)) and ms_item >= 0 else None,
                        linha,
                        traduzida if traduzida != linha else "",
                    )
                )
                linhas.append(f"{ts}{linha}")
                if traduzida and traduzida != linha:
                    linhas.append(f"{ts}{traduzida}")
                    bilingue = True
        if linhas:
            return "\n".join(linhas), True, bilingue, tuple(pares)
        texto = _texto(letra.get("text"))
        return (texto, False, False, ()) if texto else ("", False, False, ())

    def get_lyrics(self, sng_id: str, *, prazo_s: float | None = None) -> tuple[str, bool]:
        return _executar_no_prazo(lambda: self._get_lyrics(sng_id, prazo_s=prazo_s), prazo_s, ("", False))

    def _get_lyrics(self, sng_id: str, *, prazo_s: float | None = None) -> tuple[str, bool]:
        """Retorna ``(texto_letra, eh_sincronizada)`` do gateway, ou ``("", False)``.

        Fallback sincronizado SEM tradução: só entra quando o
        GraphQL não entrega, dentro do mesmo teto da fonte.
        """
        inicio = time.monotonic()
        self._garantir_usuario(prazo_s=prazo_s)
        restante = None if prazo_s is None else max(0.0, prazo_s - (time.monotonic() - inicio))
        if restante is not None and restante <= 0:
            return "", False
        res = self._gw_call("song.getLyrics", {"SNG_ID": str(sng_id)}, prazo_s=restante)
        if prazo_s is not None and time.monotonic() - inicio >= prazo_s:
            return "", False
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
    # -- tentativas do stream (motivo real, por thread) --------------------
    @property
    def ultimas_tentativas_stream(self) -> list[dict[str, str]]:
        """Tentativas recusadas da resolução nesta thread (cópia)."""
        return [dict(item) for item in getattr(self._local_stream, "tentativas", [])]

    @property
    def ultima_resolucao_stream(self) -> dict[str, Any]:
        """Resolução que deu certo nesta thread (formato/faixa/motivos)."""
        resolucao = getattr(self._local_stream, "resolucao", None)
        return dict(resolucao) if isinstance(resolucao, dict) else {}

    def _registrar_tentativa(
        self, formato: str, erro: str, *, categoria: str = "", faixa_id: str = ""
    ) -> None:
        tentativas = getattr(self._local_stream, "tentativas", None)
        if tentativas is None:
            tentativas = []
            self._local_stream.tentativas = tentativas
        tentativas.append(
            {
                "formato": formato,
                "faixa_id": faixa_id,
                "categoria": categoria or classificar_erro_stream(erro),
                "erro": _sanitizar_erro_servidor(erro),
            }
        )

    def _esperar_cooldown_media(self, cancelar: threading.Event | None) -> None:
        # Relê o prazo compartilhado após cada espera: outra faixa em
        # paralelo pode estender o cooldown enquanto esta aguarda
        # (devin PR #22); só sai quando o prazo vigente passou.
        while True:
            with self._media_cooldown_trava:
                espera = self._media_cooldown_ate - time.monotonic()
            if espera <= 0:
                return
            espera = min(espera, 30.0)
            if espera >= 4:
                with vigiar(
                    "aguardando a Media API do Deezer",
                    servico="Deezer",
                    espera_conhecida=espera,
                    motivo="cooldown",
                ):
                    self._dormir_cancelavel(espera, cancelar)
            else:
                self._dormir_cancelavel(espera, cancelar)

    @staticmethod
    def _dormir_cancelavel(segundos: float, cancelar: threading.Event | None) -> None:
        restante = max(0.0, segundos)
        while restante > 0:
            if cancelar is not None and cancelar.is_set():
                raise TransferenciaCancelada(
                    "download cancelado; nada foi gravado nesta faixa",
                    categoria="cancelado",
                )
            fatia = min(restante, 0.25)
            time.sleep(fatia)
            restante -= fatia
        if cancelar is not None and cancelar.is_set():
            raise TransferenciaCancelada(
                "download cancelado; nada foi gravado nesta faixa",
                categoria="cancelado",
            )

    def get_track_url(
        self,
        track_token: str,
        formato: str,
        *,
        faixa_id: str = "",
        cancelar: threading.Event | None = None,
    ) -> str | None:
        """Obtém URL de stream assinada via ``media.deezer.com/v1/get_url``.

        Recusa da Media API (``errors`` no corpo, HTTP de erro, rede)
        não some: fica registrada em ``ultimas_tentativas_stream``
        com categoria (entitlement/formato/DRM/região/sessão/...) e
        devolve ``None`` p/ o fallback tentar o próximo formato.
        Só sessão sem ``license_token`` levanta de imediato.
        """
        usuario = self._garantir_usuario()
        if not usuario.license_token:
            raise AuthError(
                "entitlement/sessão: conta sem license_token no Deezer; faça login novamente com `dzdl login`"
            )
        if not track_token:
            self._registrar_tentativa(
                formato,
                "catálogo não devolveu TRACK_TOKEN para esta faixa "
                "(pode ser região/direitos ou catálogo; a resposta não diz)",
                categoria="formato indisponível para a faixa",
                faixa_id=faixa_id,
            )
            return None
        # Transitório (rede/429/5xx) repete o MESMO formato com
        # backoff + Retry-After antes de degradar p/ o formato menor:
        # um 503 passageiro não vira fallback silencioso de qualidade.
        corpo: Any = None
        for tentativa in range(3):
            espera: float | None = None
            self._esperar_cooldown_media(cancelar)
            if cancelar is not None and cancelar.is_set():
                raise TransferenciaCancelada(
                    "download cancelado; nada foi gravado nesta faixa",
                    categoria="cancelado",
                )
            try:
                with make_sync_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_TIMEOUT_GATEWAY,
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
                    status = resposta.status_code
                    if status in _STATUS_MEDIA_RETENTAVEIS:
                        # Retry-After (segundos ou data) vira cooldown
                        # da próxima requisição, mesmo se este formato
                        # esgotar e o seguinte for consultado.
                        pausa = retry_after_segundos(resposta.headers, 30.0)
                        if pausa is not None:
                            with self._media_cooldown_trava:
                                self._media_cooldown_ate = max(
                                    self._media_cooldown_ate, time.monotonic() + pausa
                                )
                            espera = pausa
                    if status in _STATUS_MEDIA_RETENTAVEIS and tentativa < 2:
                        pass  # espera/cooldown tratados abaixo
                    elif status >= 400:
                        self._registrar_tentativa(
                            formato,
                            f"Media API respondeu HTTP {status} para {formato}",
                            categoria=classificar_erro_stream("", http_status=status),
                            faixa_id=faixa_id,
                        )
                        return None
                    else:
                        corpo = resposta.json()
            except httpx.HTTPError as exc:
                if tentativa < 2 and isinstance(
                    exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
                ):
                    espera = None
                else:
                    self._registrar_tentativa(
                        formato,
                        f"falha de rede na Media API do Deezer ({type(exc).__name__})",
                        categoria="rede",
                        faixa_id=faixa_id,
                    )
                    return None
            except ValueError:
                self._registrar_tentativa(
                    formato,
                    "resposta JSON inválida da Media API do Deezer",
                    categoria="resposta inválida do Deezer",
                    faixa_id=faixa_id,
                )
                return None
            if corpo is not None:
                break
            if espera is None:
                # Sem Retry-After: backoff próprio, cancelável. Com
                # Retry-After o cooldown registrado é esperado no
                # topo da próxima tentativa (ou do próximo formato).
                base = min(8.0, 0.5 * (2**tentativa))
                self._dormir_cancelavel(base + random.uniform(0.0, base * 0.2), cancelar)

        if not isinstance(corpo, dict) or not isinstance(corpo.get("data"), list):
            self._registrar_tentativa(
                formato,
                "resposta da Media API sem lista de mídias",
                categoria="resposta inválida do Deezer",
                faixa_id=faixa_id,
            )
            return None
        url, mensagens = _extrair_url_midia(corpo, formato)
        for erro, categoria in mensagens:
            self._registrar_tentativa(formato, erro, categoria=categoria, faixa_id=faixa_id)
        if url:
            return url
        if not any(
            tentativa["formato"] == formato and tentativa["faixa_id"] == faixa_id
            for tentativa in self.ultimas_tentativas_stream
        ):
            self._registrar_tentativa(
                formato,
                "Media API não devolveu fonte de stream nem erro explicativo",
                categoria="causa não classificada pela resposta do Deezer",
                faixa_id=faixa_id,
            )
        return None

    def resolve_stream_url(
        self,
        track_data: dict[str, Any],
        qualidade: int,
        *,
        allow_fallback: bool = True,
        cancelar: threading.Event | None = None,
    ) -> tuple[str, str, str, str, str]:
        """Resolve ``(url, formato_api, extensao, rotulo_qualidade, track_id_efetivo)``.

        Tenta o formato pedido e, se ``allow_fallback=True``, degrada até
        ``MP3_128`` conforme o plano da conta. Se a faixa principal não
        estiver disponível e houver ``FALLBACK.TRACK_TOKEN``, tenta a faixa
        substituta indicada pelo próprio Deezer -- e registra a troca em
        ``ultima_resolucao_stream`` p/ o aviso nunca fingir que veio a
        faixa original. Falha total levanta com cada tentativa recusada
        e sua categoria; entitlement só é afirmado com prova/resposta.
        """
        formatos = _formatos_candidatos(qualidade, allow_fallback=allow_fallback)
        self._local_stream.tentativas = []
        self._local_stream.resolucao = {}
        sng_id = _texto(track_data.get("SNG_ID"))
        candidatos_faixa = _candidatos_faixa(track_data)
        if not candidatos_faixa:
            self._registrar_tentativa(
                formatos[0][0],
                "catálogo não devolveu TRACK_TOKEN nem faixa substituta "
                "(pode ser região/direitos ou catálogo; a resposta não diz)",
                categoria="formato indisponível para a faixa",
                faixa_id=sng_id,
            )

        # Qualidade 3: formato por fora (FLAC_24 da substituta vence
        # FLAC da principal). Demais: faixa pedida primeiro, como antes.
        for (formato_api, extensao, rotulo), (id_faixa, track_token, substituta) in _ordem_tentativas(
            formatos, candidatos_faixa, qualidade
        ):
            url = self.get_track_url(track_token, formato_api, faixa_id=id_faixa, cancelar=cancelar)
            if url:
                fallback = track_data.get("FALLBACK")
                self._local_stream.resolucao = {
                    "qualidade_pedida": qualidade,
                    "formato_pedido": formatos[0][0],
                    "formato_entregue": formato_api,
                    "faixa_original": sng_id,
                    "faixa_efetiva": id_faixa,
                    "faixa_substituta": substituta and id_faixa != sng_id,
                    "token_alternativo": substituta,
                    "allow_fallback": allow_fallback,
                    # Só dica de canário/debug, nunca promessa/portão.
                    "filesize_flac_24": _inteiro(track_data.get("FILESIZE_FLAC_24")) or 0,
                    "fallback_filesize_flac_24": (
                        _inteiro(fallback.get("FILESIZE_FLAC_24")) or 0 if isinstance(fallback, dict) else 0
                    ),
                    "tentativas_recusadas": self.ultimas_tentativas_stream,
                }
                return url, formato_api, extensao, rotulo, id_faixa

        usuario = self._garantir_usuario()
        desejado = FORMATOS_POR_QUALIDADE[qualidade]
        pedido = ROTULOS_QUALIDADE[qualidade]
        tentativas = self.ultimas_tentativas_stream
        resumo_tentativas = "; ".join(
            dict.fromkeys(f"{t['formato']} [{t['categoria']}] {t['erro']}".strip() for t in tentativas)
        )
        # Contexto de entitlement: prova ou ausência de prova, nunca
        # causa afirmada sem a resposta dizer isso.
        if desejado in ("FLAC", "FLAC_24") and usuario.can_stream_lossless is False:
            contexto = "entitlement provado: a conta não tem lossless confirmado (can_stream_lossless=false)"
        elif desejado in ("FLAC", "FLAC_24") and usuario.can_stream_lossless is None:
            contexto = "entitlement: lossless não confirmado na sessão (confira com `dzdl auth`)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is False:
            contexto = "entitlement provado: a conta não tem HQ confirmado (can_stream_hq=false)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is None:
            contexto = "entitlement: HQ não confirmado na sessão (confira com `dzdl auth`)"
        else:
            contexto = ""
        if usuario.country:
            contexto = f"{contexto}; país da licença: {usuario.country}".strip("; ")
        if allow_fallback and len(formatos) > 1:
            ordem = " -> ".join(f[0] for f in formatos)
            fallback_txt = f"Fallback permitido foi tentado ({ordem}) e também recusado."
        elif not allow_fallback:
            fallback_txt = "Fallback desligado (--no-fallback): formato menor não foi tentado."
        else:
            fallback_txt = "Sem formato menor para tentar nesta qualidade."
        partes = [f"{pedido}: o Deezer não liberou stream para a faixa {sng_id or '?'} em {desejado}."]
        if resumo_tentativas:
            partes.append(f"Tentativas recusadas: {resumo_tentativas}.")
        partes.append(fallback_txt)
        if contexto:
            partes.append(contexto + ".")
        partes.append("Nada foi baixado nem gravado nesta faixa.")
        raise DeezerUltraError(" ".join(partes))

    async def _esperar_limitador_async(self) -> None:
        if self._limitador is None:
            return
        esperar_async = getattr(self._limitador, "esperar_async", None)
        if esperar_async is not None:
            await esperar_async()
        else:
            await rodar("rede", self._limitador.esperar)

    async def _gw_call_async(
        self,
        metodo: str,
        payload: dict[str, Any] | None = None,
        *,
        permitir_renovar_token: bool = True,
        prazo_s: float | None = None,
    ) -> Any:
        # Idem sync, com vigiar_async: a tarefa de tick do laço
        # redesenha a viva aos 5 s mesmo sem baixar_plano tickando
        # (fase pré-painel). Item é só o método, nunca token.
        from deezer_dl.nucleo.debug_etapas import etapa_async as _etapa_debug_async

        async with (
            vigiar_async("consultando o gateway do Deezer", servico="Deezer", item=metodo),
            _etapa_debug_async(f"gateway {metodo}"),
        ):
            return await self._gw_call_sem_vigia_async(
                metodo,
                payload,
                permitir_renovar_token=permitir_renovar_token,
                prazo_s=prazo_s,
            )

    async def _gw_call_sem_vigia_async(
        self,
        metodo: str,
        payload: dict[str, Any] | None = None,
        *,
        permitir_renovar_token: bool = True,
        prazo_s: float | None = None,
    ) -> Any:
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        with self._lock:
            token_usado = self._api_token
            token = token_usado if (metodo != "deezer.getUserData" and token_usado) else "null"
            cookies_snapshot = dict(self._cookies)
        if self._limitador is not None:
            await self._esperar_limitador_async()
        if prazo_s is not None and (_restante() or 0.0) <= 0:
            raise TimeoutError("prazo da fonte esgotado antes da chamada ao gateway")

        try:
            async with make_async_client(
                transport=self._transporte,
                proxy=self._proxy,
                timeout=_timeout_no_prazo(_restante()),
                follow_redirects=True,
                cookies=cookies_snapshot,
            ) as cliente:
                resposta = await cliente.post(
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
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                raise TimeoutError("prazo da fonte esgotado durante a chamada ao gateway")
        except TimeoutError:
            raise
        except httpx.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status:
                categoria = classificar_erro_stream("", http_status=int(status))
                raise DeezerUltraError(
                    f"API Gateway do Deezer ({metodo}) respondeu HTTP {status} [{categoria}]"
                ) from exc
            raise DeezerUltraError(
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
                if prazo_s is not None and (_restante() or 0.0) <= 0:
                    raise TimeoutError("prazo da fonte esgotado antes de renovar a sessão")
                await self._renovar_sessao_async(token_usado, _restante())
                return await self._gw_call_async(
                    metodo, payload, permitir_renovar_token=False, prazo_s=_restante()
                )
            if "NOT_LOGGED" in erro_msg.upper() or "INVALID_USER" in erro_msg.upper():
                raise AuthError("sessão/token: sessão ARL inválida ou expirada; rode `dzdl login` de novo")
            categoria = classificar_erro_stream(erro_msg)
            raise DeezerUltraError(
                f"API Gateway Deezer ({metodo}) [{categoria}]: {_sanitizar_erro_servidor(erro_msg)}"
            )

        return dados.get("results")

    # -- autenticação -------------------------------------------------------
    async def get_user_data_async(self, *, prazo_s: float | None = None) -> UsuarioGateway:
        resultados = await self._gw_call_async("deezer.getUserData", {}, prazo_s=prazo_s)
        if not isinstance(resultados, dict):
            raise AuthError("resposta inesperada ao validar sessão Deezer")
        check_form = resultados.get("checkForm")
        if check_form not in (None, ""):
            with self._lock:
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
        with self._lock:
            self._usuario = info
        return info

    async def _garantir_usuario_async(self, *, prazo_s: float | None = None) -> UsuarioGateway:
        if self._usuario is None or not self._api_token:
            await self._renovar_sessao_async(None, prazo_s)
        if self._usuario is None:
            return await self.get_user_data_async(prazo_s=prazo_s)
        return self._usuario

    # -- catálogo / metadados -----------------------------------------------
    async def get_track_async(self, sng_id: str) -> dict[str, Any]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("song.getData", {"SNG_ID": str(sng_id)})
        if not isinstance(res, dict):
            raise DeezerUltraError(f"faixa {sng_id} não retornada pelo gateway Deezer")
        return res

    async def search_async(self, query: str, *, start: int = 0, nb: int = 50) -> dict[str, Any]:
        """Busca do player web (``deezer.pageSearch``), por tipo."""
        await self._garantir_usuario_async()
        res = await self._gw_call_async(
            "deezer.pageSearch",
            {"query": str(query), "start": max(0, int(start)), "nb": max(1, int(nb))},
        )
        return res if isinstance(res, dict) else {}

    async def get_album_page_async(self, alb_id: str) -> dict[str, Any]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async(
            "deezer.pageAlbum",
            {"alb_id": str(alb_id), "header": True, "lang": "en"},
        )
        return res if isinstance(res, dict) else {}

    async def get_artist_page_async(self, art_id: str) -> dict[str, Any]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("deezer.pageArtist", {"art_id": str(art_id), "lang": "en"})
        return res if isinstance(res, dict) else {}

    async def get_profile_tab_async(self, tab: str, *, limite: int = 100) -> list[dict[str, Any]]:
        usuario = await self._garantir_usuario_async()
        res = await self._gw_call_async(
            "deezer.pageProfile",
            {
                "USER_ID": int(usuario.id) if usuario.id.isdecimal() else usuario.id,
                "tab": str(tab),
                "nb": max(1, int(limite)),
            },
        )
        if not isinstance(res, dict):
            return []
        pagina = res.get("TAB")
        secao = pagina.get(tab) if isinstance(pagina, dict) else None
        dados = secao.get("data") if isinstance(secao, dict) else None
        return [item for item in dados if isinstance(item, dict)] if isinstance(dados, list) else []

    async def get_tracks_by_ids_async(self, ids: list[str], *, lote: int = 50) -> list[dict[str, Any]]:
        await self._garantir_usuario_async()
        saida: list[dict[str, Any]] = []
        for i in range(0, len(ids), max(1, lote)):
            fatia = [int(x) if str(x).isdecimal() else x for x in ids[i : i + lote]]
            res = await self._gw_call_async("song.getListData", {"SNG_IDS": fatia})
            if isinstance(res, dict) and isinstance(res.get("data"), list):
                saida.extend(item for item in res["data"] if isinstance(item, dict))
        return saida

    async def get_album_tracks_async(self, alb_id: str) -> list[dict[str, Any]]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("song.getListByAlbum", {"ALB_ID": str(alb_id), "nb": -1})
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return [item for item in res["data"] if isinstance(item, dict)]
        return []

    async def get_playlist_info_async(self, playlist_id: str) -> dict[str, Any]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async(
            "deezer.pagePlaylist",
            {"PLAYLIST_ID": str(playlist_id), "lang": "en", "header": True, "tab": 0},
        )
        return res if isinstance(res, dict) else {}

    async def get_playlist_tracks_async(self, playlist_id: str) -> list[dict[str, Any]]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("playlist.getSongs", {"PLAYLIST_ID": str(playlist_id), "nb": -1})
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return [item for item in res["data"] if isinstance(item, dict)]
        return []

    async def get_user_playlists_async(
        self, user_id: str | None = None, *, limite: int = 100
    ) -> list[dict[str, Any]]:
        usuario = await self._garantir_usuario_async()
        alvo = str(user_id or usuario.id)
        res = await self._gw_call_async(
            "deezer.pageProfile",
            {"USER_ID": int(alvo) if alvo.isdecimal() else alvo, "tab": "playlists", "nb": limite},
        )
        if not isinstance(res, dict):
            return []
        tab = res.get("TAB")
        playlists = tab.get("playlists") if isinstance(tab, dict) else None
        dados = playlists.get("data") if isinstance(playlists, dict) else None
        return [p for p in dados if isinstance(p, dict)] if isinstance(dados, list) else []

    async def get_favorite_track_ids_async(self, *, limite: int = 100000) -> list[str]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("song.getFavoriteIds", {"nb": limite, "start": 0})
        if not isinstance(res, dict) or not isinstance(res.get("data"), list):
            return []
        return [
            _texto(item.get("SNG_ID"))
            for item in res["data"]
            if isinstance(item, dict) and item.get("SNG_ID")
        ]

    async def get_artist_info_async(self, art_id: str) -> dict[str, Any]:
        await self._garantir_usuario_async()
        res = await self._gw_call_async("artist.getData", {"ART_ID": str(art_id)})
        return res if isinstance(res, dict) else {}

    async def get_artist_discography_async(
        self, art_id: str, *, limite_pagina: int = 100
    ) -> list[dict[str, Any]]:
        await self._garantir_usuario_async()
        albuns: list[dict[str, Any]] = []
        inicio = 0
        while True:
            res = await self._gw_call_async(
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

    async def _jwt_do_arl_async(self, *, forcar: bool = False, prazo_s: float | None = None) -> str:
        """JWT curto do pipe; single-flight com o caminho sync.

        Espera por renovação sync/async é polling curto no laço
        (nunca trava de thread segurada no await), dentro do
        prazo da fonte.
        """
        inicio = time.monotonic()
        while True:
            with self._jwt_trava:
                restante = None if prazo_s is None else prazo_s - (time.monotonic() - inicio)
                if restante is not None and restante <= 0:
                    return ""
                if not self._jwt_em_curso:
                    if self._jwt_pipe and not forcar and time.monotonic() < self._jwt_pipe_expira:
                        return self._jwt_pipe
                    self._jwt_em_curso = True
                    break
            await asyncio.sleep(0.05 if restante is None else min(0.05, restante))
        try:
            with self._lock:
                cookies_snapshot = dict(self._cookies)
            try:
                async with make_async_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_timeout_no_prazo(restante),
                    follow_redirects=True,
                    cookies=cookies_snapshot,
                ) as cliente:
                    resposta = await cliente.post(AUTH_ARL_URL, headers={"User-Agent": _USER_AGENT})
                dados = resposta.json() if resposta.status_code < 400 else {}
            except (httpx.HTTPError, ValueError):
                dados = {}
            jwt = _texto(dados.get("jwt")) if isinstance(dados, dict) else ""
            if prazo_s is not None and time.monotonic() - inicio >= prazo_s:
                return ""
            with self._jwt_trava:
                self._jwt_pipe = jwt
                self._jwt_pipe_expira = time.monotonic() + 25 * 60 if jwt else 0.0
            return jwt
        finally:
            with self._jwt_cond:
                self._jwt_em_curso = False
                self._jwt_cond.notify_all()

    async def get_lyrics_graphql_async(
        self, sng_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        return await _executar_no_prazo_async(
            lambda: self._get_lyrics_graphql_async(sng_id, idioma=idioma, prazo_s=prazo_s),
            prazo_s,
            ("", False, False, ()),
        )

    async def _get_lyrics_graphql_async(
        self, sng_id: str, *, idioma: str = "pt-BR", prazo_s: float | None = None
    ) -> tuple[str, bool, bool, tuple[tuple[int | None, str, str], ...]]:
        """(LRC intercalado, sincronizada, bilíngue, pares) do pipe.

        Pares ``(inicio_ms, original, tradução)`` preservam a
        separação p/ TTML/campo de tradução (devin PR #42).

        ``lineTranslated`` é a tradução humana da conta: entra no
        mesmo timestamp da linha original (formato bilíngue dos
        irmãos), provedor primeiro -- Google só traduz vencedora
        sem humana, no motor. O ``Accept-Language`` leva o idioma
        alvo (``lyrics_translation_lang``, padrão pt-BR): sem ele
        a tradução dependia do locale da conta/sessão e vinha
        vazia. JWT + consulta dividem ``prazo_s`` (teto da fonte).
        Falha/401 renovado sem sucesso devolve vazio p/ o fallback
        gw-light, sem ecoar segredo.
        """
        inicio = time.monotonic()

        def _restante() -> float | None:
            if prazo_s is None:
                return None
            return max(0.0, prazo_s - (time.monotonic() - inicio))

        for tentativa in (1, 2):
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            jwt = await self._jwt_do_arl_async(forcar=tentativa == 2, prazo_s=_restante())
            if not jwt:
                return "", False, False, ()
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            try:
                async with make_async_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_timeout_no_prazo(_restante()),
                    follow_redirects=True,
                ) as cliente:
                    cabecalhos = {
                        "User-Agent": _USER_AGENT,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "Authorization": f"Bearer {jwt}",
                    }
                    aceito = _accept_language(idioma)
                    if aceito:
                        cabecalhos["Accept-Language"] = aceito
                    resposta = await cliente.post(
                        PIPE_URL,
                        headers=cabecalhos,
                        json={"query": _QUERY_LETRA, "variables": {"trackId": str(sng_id)}},
                    )
            except httpx.HTTPError:
                return "", False, False, ()
            if prazo_s is not None and (_restante() or 0.0) <= 0:
                return "", False, False, ()
            if resposta.status_code == 401 and tentativa == 1:
                continue
            if resposta.status_code >= 400:
                return "", False, False, ()
            try:
                dados = resposta.json()
            except ValueError:
                return "", False, False, ()
            break
        else:
            return "", False, False, ()
        track = ((dados.get("data") or {}).get("track") or {}) if isinstance(dados, dict) else {}
        letra = track.get("lyrics") if isinstance(track, dict) else None
        if not isinstance(letra, dict):
            return "", False, False, ()
        linhas: list[str] = []
        pares: list[tuple[int | None, str, str]] = []
        bilingue = False
        sincronizadas = letra.get("synchronizedLines")
        if isinstance(sincronizadas, list):
            for item in sincronizadas:
                if not isinstance(item, dict):
                    continue
                ts = _texto(item.get("lrcTimestamp"))
                if not ts:
                    ms = item.get("milliseconds")
                    if isinstance(ms, (int, float)) and ms >= 0:
                        total_s = int(ms) // 1000
                        ts = f"[{total_s // 60:02d}:{total_s % 60:02d}.{int(ms) % 1000 // 10:02d}]"
                if not ts:
                    continue
                if not ts.startswith("["):
                    ts = f"[{ts}]"
                linha = _texto(item.get("line"))
                # Idioma vazio = tradução não pedida: nem entrega
                # lineTranslated se o servidor mandar mesmo assim.
                traduzida = _texto(item.get("lineTranslated")) if str(idioma or "").strip() else ""
                ms_item = item.get("milliseconds")
                if not (isinstance(ms_item, (int, float)) and ms_item >= 0):
                    # Tempo só no lrcTimestamp também vira ms do
                    # par estruturado (TTML/campo tradução).
                    marcador = re.match(r"\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]", ts)
                    if marcador:
                        frac = (marcador.group(3) or "0").ljust(3, "0")
                        ms_item = int(marcador.group(1)) * 60000 + int(marcador.group(2)) * 1000 + int(frac)
                pares.append(
                    (
                        int(ms_item) if isinstance(ms_item, (int, float)) and ms_item >= 0 else None,
                        linha,
                        traduzida if traduzida != linha else "",
                    )
                )
                linhas.append(f"{ts}{linha}")
                if traduzida and traduzida != linha:
                    linhas.append(f"{ts}{traduzida}")
                    bilingue = True
        if linhas:
            return "\n".join(linhas), True, bilingue, tuple(pares)
        texto = _texto(letra.get("text"))
        return (texto, False, False, ()) if texto else ("", False, False, ())

    async def get_lyrics_async(self, sng_id: str, *, prazo_s: float | None = None) -> tuple[str, bool]:
        return await _executar_no_prazo_async(
            lambda: self._get_lyrics_async(sng_id, prazo_s=prazo_s), prazo_s, ("", False)
        )

    async def _get_lyrics_async(self, sng_id: str, *, prazo_s: float | None = None) -> tuple[str, bool]:
        """Retorna ``(texto_letra, eh_sincronizada)`` do gateway, ou ``("", False)``.

        Fallback sincronizado SEM tradução: só entra quando o
        GraphQL não entrega, dentro do mesmo teto da fonte.
        """
        inicio = time.monotonic()
        await self._garantir_usuario_async(prazo_s=prazo_s)
        restante = None if prazo_s is None else max(0.0, prazo_s - (time.monotonic() - inicio))
        if restante is not None and restante <= 0:
            return "", False
        res = await self._gw_call_async("song.getLyrics", {"SNG_ID": str(sng_id)}, prazo_s=restante)
        if prazo_s is not None and time.monotonic() - inicio >= prazo_s:
            return "", False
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
    # -- tentativas do stream (motivo real, por thread) --------------------
    async def ultimas_tentativas_stream_async(self) -> list[dict[str, str]]:
        """Tentativas recusadas da resolução nesta thread (cópia)."""
        return [dict(item) for item in (_TENTATIVAS_STREAM_ASYNC.get() or [])]

    async def ultima_resolucao_stream_async(self) -> dict[str, Any]:
        """Resolução que deu certo nesta thread (formato/faixa/motivos)."""
        resolucao = _RESOLUCAO_STREAM_ASYNC.get()
        return dict(resolucao) if isinstance(resolucao, dict) else {}

    async def _registrar_tentativa_async(
        self, formato: str, erro: str, *, categoria: str = "", faixa_id: str = ""
    ) -> None:
        tentativas = _TENTATIVAS_STREAM_ASYNC.get()
        if tentativas is None:
            tentativas = []
            _TENTATIVAS_STREAM_ASYNC.set(tentativas)
        tentativas.append(
            {
                "formato": formato,
                "faixa_id": faixa_id,
                "categoria": categoria or classificar_erro_stream(erro),
                "erro": _sanitizar_erro_servidor(erro),
            }
        )

    async def _esperar_cooldown_media_async(self, cancelar: threading.Event | asyncio.Event | None) -> None:
        # Relê o prazo compartilhado após cada espera: outra faixa em
        # paralelo pode estender o cooldown enquanto esta aguarda
        # (devin PR #22); só sai quando o prazo vigente passou.
        while True:
            with self._media_cooldown_trava:
                espera = self._media_cooldown_ate - time.monotonic()
            if espera <= 0:
                return
            espera = min(espera, 30.0)
            if espera >= 4:
                async with vigiar_async(
                    "aguardando a Media API do Deezer",
                    servico="Deezer",
                    espera_conhecida=espera,
                    motivo="cooldown",
                ):
                    await self._dormir_cancelavel_async(espera, cancelar)
            else:
                await self._dormir_cancelavel_async(espera, cancelar)

    @staticmethod
    async def _dormir_cancelavel_async(
        segundos: float, cancelar: threading.Event | asyncio.Event | None
    ) -> None:
        restante = max(0.0, segundos)
        while restante > 0:
            if cancelar is not None and cancelar.is_set():
                raise TransferenciaCancelada(
                    "download cancelado; nada foi gravado nesta faixa",
                    categoria="cancelado",
                )
            fatia = min(restante, 0.25)
            await asyncio.sleep(fatia)
            restante -= fatia
        if cancelar is not None and cancelar.is_set():
            raise TransferenciaCancelada(
                "download cancelado; nada foi gravado nesta faixa",
                categoria="cancelado",
            )

    async def get_track_url_async(
        self,
        track_token: str,
        formato: str,
        *,
        faixa_id: str = "",
        cancelar: threading.Event | asyncio.Event | None = None,
    ) -> str | None:
        """Obtém URL de stream assinada via ``media.deezer.com/v1/get_url``.

        Recusa da Media API (``errors`` no corpo, HTTP de erro, rede)
        não some: fica registrada em ``ultimas_tentativas_stream``
        com categoria (entitlement/formato/DRM/região/sessão/...) e
        devolve ``None`` p/ o fallback tentar o próximo formato.
        Só sessão sem ``license_token`` levanta de imediato.
        """
        usuario = await self._garantir_usuario_async()
        if not usuario.license_token:
            raise AuthError(
                "entitlement/sessão: conta sem license_token no Deezer; faça login novamente com `dzdl login`"
            )
        if not track_token:
            await self._registrar_tentativa_async(
                formato,
                "catálogo não devolveu TRACK_TOKEN para esta faixa "
                "(pode ser região/direitos ou catálogo; a resposta não diz)",
                categoria="formato indisponível para a faixa",
                faixa_id=faixa_id,
            )
            return None
        # Transitório (rede/429/5xx) repete o MESMO formato com
        # backoff + Retry-After antes de degradar p/ o formato menor:
        # um 503 passageiro não vira fallback silencioso de qualidade.
        corpo: Any = None
        for tentativa in range(3):
            espera: float | None = None
            await self._esperar_cooldown_media_async(cancelar)
            if cancelar is not None and cancelar.is_set():
                raise TransferenciaCancelada(
                    "download cancelado; nada foi gravado nesta faixa",
                    categoria="cancelado",
                )
            try:
                async with make_async_client(
                    transport=self._transporte,
                    proxy=self._proxy,
                    timeout=_TIMEOUT_GATEWAY,
                    follow_redirects=True,
                ) as cliente:
                    resposta = await cliente.post(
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
                    status = resposta.status_code
                    if status in _STATUS_MEDIA_RETENTAVEIS:
                        # Retry-After (segundos ou data) vira cooldown
                        # da próxima requisição, mesmo se este formato
                        # esgotar e o seguinte for consultado.
                        pausa = retry_after_segundos(resposta.headers, 30.0)
                        if pausa is not None:
                            with self._media_cooldown_trava:
                                self._media_cooldown_ate = max(
                                    self._media_cooldown_ate, time.monotonic() + pausa
                                )
                            espera = pausa
                    if status in _STATUS_MEDIA_RETENTAVEIS and tentativa < 2:
                        pass  # espera/cooldown tratados abaixo
                    elif status >= 400:
                        await self._registrar_tentativa_async(
                            formato,
                            f"Media API respondeu HTTP {status} para {formato}",
                            categoria=classificar_erro_stream("", http_status=status),
                            faixa_id=faixa_id,
                        )
                        return None
                    else:
                        corpo = resposta.json()
            except httpx.HTTPError as exc:
                if tentativa < 2 and isinstance(
                    exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
                ):
                    espera = None
                else:
                    await self._registrar_tentativa_async(
                        formato,
                        f"falha de rede na Media API do Deezer ({type(exc).__name__})",
                        categoria="rede",
                        faixa_id=faixa_id,
                    )
                    return None
            except ValueError:
                await self._registrar_tentativa_async(
                    formato,
                    "resposta JSON inválida da Media API do Deezer",
                    categoria="resposta inválida do Deezer",
                    faixa_id=faixa_id,
                )
                return None
            if corpo is not None:
                break
            if espera is None:
                # Sem Retry-After: backoff próprio, cancelável. Com
                # Retry-After o cooldown registrado é esperado no
                # topo da próxima tentativa (ou do próximo formato).
                base = min(8.0, 0.5 * (2**tentativa))
                await self._dormir_cancelavel_async(base + random.uniform(0.0, base * 0.2), cancelar)

        if not isinstance(corpo, dict) or not isinstance(corpo.get("data"), list):
            await self._registrar_tentativa_async(
                formato,
                "resposta da Media API sem lista de mídias",
                categoria="resposta inválida do Deezer",
                faixa_id=faixa_id,
            )
            return None
        url, mensagens = _extrair_url_midia(corpo, formato)
        for erro, categoria in mensagens:
            await self._registrar_tentativa_async(formato, erro, categoria=categoria, faixa_id=faixa_id)
        if url:
            return url
        if not any(
            tentativa["formato"] == formato and tentativa["faixa_id"] == faixa_id
            for tentativa in await self.ultimas_tentativas_stream_async()
        ):
            await self._registrar_tentativa_async(
                formato,
                "Media API não devolveu fonte de stream nem erro explicativo",
                categoria="causa não classificada pela resposta do Deezer",
                faixa_id=faixa_id,
            )
        return None

    async def resolve_stream_url_async(
        self,
        track_data: dict[str, Any],
        qualidade: int,
        *,
        allow_fallback: bool = True,
        cancelar: threading.Event | asyncio.Event | None = None,
    ) -> tuple[str, str, str, str, str]:
        """Resolve ``(url, formato_api, extensao, rotulo_qualidade, track_id_efetivo)``.

        Tenta o formato pedido e, se ``allow_fallback=True``, degrada até
        ``MP3_128`` conforme o plano da conta. Se a faixa principal não
        estiver disponível e houver ``FALLBACK.TRACK_TOKEN``, tenta a faixa
        substituta indicada pelo próprio Deezer -- e registra a troca em
        ``ultima_resolucao_stream`` p/ o aviso nunca fingir que veio a
        faixa original. Falha total levanta com cada tentativa recusada
        e sua categoria; entitlement só é afirmado com prova/resposta.
        """
        formatos = _formatos_candidatos(qualidade, allow_fallback=allow_fallback)
        _TENTATIVAS_STREAM_ASYNC.set([])
        _RESOLUCAO_STREAM_ASYNC.set({})
        sng_id = _texto(track_data.get("SNG_ID"))
        candidatos_faixa = _candidatos_faixa(track_data)
        if not candidatos_faixa:
            await self._registrar_tentativa_async(
                formatos[0][0],
                "catálogo não devolveu TRACK_TOKEN nem faixa substituta "
                "(pode ser região/direitos ou catálogo; a resposta não diz)",
                categoria="formato indisponível para a faixa",
                faixa_id=sng_id,
            )

        # Ordem por qualidade (idem sync).
        for (formato_api, extensao, rotulo), (id_faixa, track_token, substituta) in _ordem_tentativas(
            formatos, candidatos_faixa, qualidade
        ):
            url = await self.get_track_url_async(
                track_token, formato_api, faixa_id=id_faixa, cancelar=cancelar
            )
            if url:
                fallback = track_data.get("FALLBACK")
                _RESOLUCAO_STREAM_ASYNC.set(
                    {
                        "qualidade_pedida": qualidade,
                        "formato_pedido": formatos[0][0],
                        "formato_entregue": formato_api,
                        "faixa_original": sng_id,
                        "faixa_efetiva": id_faixa,
                        "faixa_substituta": substituta and id_faixa != sng_id,
                        "token_alternativo": substituta,
                        "allow_fallback": allow_fallback,
                        "filesize_flac_24": _inteiro(track_data.get("FILESIZE_FLAC_24")) or 0,
                        "fallback_filesize_flac_24": (
                            _inteiro(fallback.get("FILESIZE_FLAC_24")) or 0
                            if isinstance(fallback, dict)
                            else 0
                        ),
                        "tentativas_recusadas": await self.ultimas_tentativas_stream_async(),
                    }
                )
                return url, formato_api, extensao, rotulo, id_faixa

        usuario = await self._garantir_usuario_async()
        desejado = FORMATOS_POR_QUALIDADE[qualidade]
        pedido = ROTULOS_QUALIDADE[qualidade]
        tentativas = await self.ultimas_tentativas_stream_async()
        resumo_tentativas = "; ".join(
            dict.fromkeys(f"{t['formato']} [{t['categoria']}] {t['erro']}".strip() for t in tentativas)
        )
        # Contexto de entitlement: prova ou ausência de prova, nunca
        # causa afirmada sem a resposta dizer isso.
        if desejado in ("FLAC", "FLAC_24") and usuario.can_stream_lossless is False:
            contexto = "entitlement provado: a conta não tem lossless confirmado (can_stream_lossless=false)"
        elif desejado in ("FLAC", "FLAC_24") and usuario.can_stream_lossless is None:
            contexto = "entitlement: lossless não confirmado na sessão (confira com `dzdl auth`)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is False:
            contexto = "entitlement provado: a conta não tem HQ confirmado (can_stream_hq=false)"
        elif desejado == "MP3_320" and usuario.can_stream_hq is None:
            contexto = "entitlement: HQ não confirmado na sessão (confira com `dzdl auth`)"
        else:
            contexto = ""
        if usuario.country:
            contexto = f"{contexto}; país da licença: {usuario.country}".strip("; ")
        if allow_fallback and len(formatos) > 1:
            ordem = " -> ".join(f[0] for f in formatos)
            fallback_txt = f"Fallback permitido foi tentado ({ordem}) e também recusado."
        elif not allow_fallback:
            fallback_txt = "Fallback desligado (--no-fallback): formato menor não foi tentado."
        else:
            fallback_txt = "Sem formato menor para tentar nesta qualidade."
        partes = [f"{pedido}: o Deezer não liberou stream para a faixa {sng_id or '?'} em {desejado}."]
        if resumo_tentativas:
            partes.append(f"Tentativas recusadas: {resumo_tentativas}.")
        partes.append(fallback_txt)
        if contexto:
            partes.append(contexto + ".")
        partes.append("Nada foi baixado nem gravado nesta faixa.")
        raise DeezerUltraError(" ".join(partes))
