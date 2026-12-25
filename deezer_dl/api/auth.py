"""Sessão Deezer guardada localmente (ARL ou OAuth).

O ARL é uma credencial de sessão altamente sensível. Quando utilizado,
é gravado somente em credentials.json com permissão POSIX 0600; nunca
vai para config.ini, logs ou mensagens de erro.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass

from deezer_dl.configuracao import paths


@dataclass
class Sessao:
    access_token: str = ""
    arl: str = ""
    app_id: str = ""
    usuario_id: str = ""
    nome: str = ""
    metodo: str = "oauth"
    guardado_em: int = 0
    can_stream_hq: bool = False
    can_stream_lossless: bool = False
    country: str = ""


def _caminho(pasta: str | None = None) -> str:
    return paths.caminho_credenciais(pasta)


def ler_sessao(pasta: str | None = None) -> Sessao:
    caminho = _caminho(pasta)
    if not os.path.isfile(caminho):
        return Sessao()
    try:
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError):
        return Sessao()
    if not isinstance(dados, dict):
        return Sessao()
    return Sessao(
        access_token=str(dados.get("access_token") or ""),
        arl=str(dados.get("arl") or ""),
        app_id=str(dados.get("app_id") or ""),
        usuario_id=str(dados.get("usuario_id") or ""),
        nome=str(dados.get("nome") or ""),
        metodo=str(dados.get("metodo") or "oauth"),
        guardado_em=int(dados.get("guardado_em") or 0),
        can_stream_hq=bool(dados.get("can_stream_hq", False)),
        can_stream_lossless=bool(dados.get("can_stream_lossless", False)),
        country=str(dados.get("country") or ""),
    )


def salvar_sessao(sessao: Sessao, pasta: str | None = None) -> str:
    destino = _caminho(pasta)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    sessao.guardado_em = int(time.time())
    dados = {
        "access_token": sessao.access_token,
        "arl": sessao.arl,
        "app_id": sessao.app_id,
        "usuario_id": sessao.usuario_id,
        "nome": sessao.nome,
        "metodo": sessao.metodo,
        "guardado_em": sessao.guardado_em,
        "can_stream_hq": sessao.can_stream_hq,
        "can_stream_lossless": sessao.can_stream_lossless,
        "country": sessao.country,
    }
    fd, temporario = tempfile.mkstemp(dir=os.path.dirname(destino), prefix=".credenciais-", suffix=".tmp")
    try:
        # os.fchmod não existe no Windows: lá a proteção é a do
        # diretório do usuário; no POSIX o arquivo nasce 0600.
        fchmod = getattr(os, "fchmod", None)
        if fchmod is not None:
            fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(dados, fh, ensure_ascii=False, indent=2)
        os.replace(temporario, destino)
        temporario = ""
    finally:
        if temporario and os.path.exists(temporario):
            os.remove(temporario)
    return destino


def tem_login(pasta: str | None = None) -> bool:
    sessao = ler_sessao(pasta)
    return bool(sessao.access_token or sessao.arl)


def _rotulo_origem(sessao: Sessao) -> str:
    if not (sessao.access_token or sessao.arl):
        return ""
    if sessao.arl:
        rotulos = {
            "arl-browser": "Cookie ARL (navegador via Playwright)",
            "arl-cookie": "Cookie ARL (lido do navegador instalado)",
            "arl-web": "Cookie ARL (página local 127.0.0.1)",
        }
        return rotulos.get(sessao.metodo, "Cookie de sessão Deezer (ARL)")
    return "OAuth oficial (developers.deezer.com)"


def estado_login(pasta: str | None = None) -> dict[str, object]:
    sessao = ler_sessao(pasta)
    logado = bool(sessao.access_token or sessao.arl)
    return {
        "logado": logado,
        "metodo": sessao.metodo if logado else "",
        "nome": sessao.nome,
        "usuario_id": sessao.usuario_id,
        "app_id": sessao.app_id,
        "guardado_em": sessao.guardado_em or None,
        "origem": _rotulo_origem(sessao),
        "can_stream_hq": sessao.can_stream_hq if logado else False,
        "can_stream_lossless": sessao.can_stream_lossless if logado else False,
        "country": sessao.country if logado else "",
    }


def logout(pasta: str | None = None) -> bool:
    caminho = _caminho(pasta)
    if os.path.isfile(caminho):
        os.remove(caminho)
        return True
    return False
