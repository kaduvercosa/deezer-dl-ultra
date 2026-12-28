"""OAuth oficial do Deezer para desenvolvedores.

Fluxo documentado em developers.deezer.com/api/oauth: o usuário cria
um aplicativo próprio (app_id + secret + redirect_uri), abre a URL de
autorização, aprova no navegador e cola a URL de retorno (ou só o
código); o programa troca o código por ``access_token``. O secret é
usado só na troca, nunca gravado nem exibido.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from deezer_dl.nucleo.exceptions import AuthError

# Só leitura: a CLI lê favoritos/playlists e nunca escreve na conta,
# então nada de manage_library/delete_library no token guardado.
PERMISSOES = "basic_access,offline_access"


def url_autorizacao(app_id: str, redirect_uri: str, perms: str = PERMISSOES) -> str:
    consulta = urlencode({"app_id": app_id, "redirect_uri": redirect_uri, "perms": perms})
    return f"https://connect.deezer.com/oauth/auth.php?{consulta}"


def extrair_codigo(texto: str) -> str:
    """Código de autorização da URL de retorno colada, ou o código pelado."""
    bruto = "".join((texto or "").split())
    if not bruto:
        raise AuthError("nada colado: cole a URL de retorno completa ou só o código")
    if "://" in bruto or "code=" in bruto:
        consulta = parse_qs(urlparse(bruto).query)
        codigos = consulta.get("code") or []
        if not codigos or not codigos[0]:
            raise AuthError(
                "a URL colada não traz code=; copie a URL completa da página de retorno depois de aprovar"
            )
        return codigos[0]
    return bruto


def trocar_codigo(
    app_id: str,
    secret: str,
    codigo: str,
    *,
    transporte: httpx.BaseTransport | None = None,
) -> str:
    """Troca o código por access_token; erro claro, sem ecoar segredo."""
    try:
        with httpx.Client(transport=transporte, timeout=30) as cliente:
            resposta = cliente.get(
                "https://connect.deezer.com/oauth/access_token.php",
                params={
                    "app_id": app_id,
                    "secret": secret,
                    "code": codigo,
                    "output": "json",
                },
            )
    except httpx.HTTPError as exc:
        raise AuthError(f"falha de rede na troca do código OAuth: {type(exc).__name__}") from exc
    token = _token_da_resposta(resposta)
    if not token:
        raise AuthError(
            "o Deezer recusou a troca do código (HTTP "
            f"{resposta.status_code}); confira app_id, secret e "
            "redirect_uri do seu aplicativo e tente o login de novo"
        )
    return token


def _token_da_resposta(resposta: Any) -> str:
    dados: Any = None
    try:
        dados = resposta.json()
    except ValueError:
        dados = None
    token = ""
    if isinstance(dados, dict):
        token = str(dados.get("access_token") or "")
    if not token and "access_token=" in resposta.text:
        token = parse_qs(resposta.text).get("access_token", [""])[0]
    return token


async def trocar_codigo_async(
    app_id: str,
    secret: str,
    codigo: str,
    *,
    transporte: httpx.AsyncBaseTransport | None = None,
) -> str:
    """``trocar_codigo`` com cliente async, sem bloquear o laço.

    Mesmo contrato/erro, sem ecoar segredo; cancelamento propaga.
    """
    try:
        async with httpx.AsyncClient(transport=transporte, timeout=30) as cliente:
            resposta = await cliente.get(
                "https://connect.deezer.com/oauth/access_token.php",
                params={
                    "app_id": app_id,
                    "secret": secret,
                    "code": codigo,
                    "output": "json",
                },
            )
    except httpx.HTTPError as exc:
        raise AuthError(f"falha de rede na troca do código OAuth: {type(exc).__name__}") from exc
    token = _token_da_resposta(resposta)
    if not token:
        raise AuthError(
            "o Deezer recusou a troca do código (HTTP "
            f"{resposta.status_code}); confira app_id, secret e "
            "redirect_uri do seu aplicativo e tente o login de novo"
        )
    return token
