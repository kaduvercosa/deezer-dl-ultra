"""Sessão Deezer guardada localmente (OAuth oficial).

Catálogo público não pede login. Login só libera dados da conta
(favoritos e playlists privadas) via ``access_token`` do
OAuth oficial de desenvolvedor. O token mora em ``credentials.json``
0600, nunca no config.ini, nunca exibido. Nenhum cookie de navegador
nem token de API privada é usado.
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
    app_id: str = ""
    usuario_id: str = ""
    nome: str = ""
    metodo: str = "oauth"
    guardado_em: int = 0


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
        app_id=str(dados.get("app_id") or ""),
        usuario_id=str(dados.get("usuario_id") or ""),
        nome=str(dados.get("nome") or ""),
        metodo=str(dados.get("metodo") or "oauth"),
        guardado_em=int(dados.get("guardado_em") or 0),
    )


def salvar_sessao(sessao: Sessao, pasta: str | None = None) -> str:
    destino = _caminho(pasta)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    sessao.guardado_em = int(time.time())
    dados = {
        "access_token": sessao.access_token,
        "app_id": sessao.app_id,
        "usuario_id": sessao.usuario_id,
        "nome": sessao.nome,
        "metodo": sessao.metodo,
        "guardado_em": sessao.guardado_em,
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
    return bool(ler_sessao(pasta).access_token)


def estado_login(pasta: str | None = None) -> dict[str, object]:
    sessao = ler_sessao(pasta)
    return {
        "logado": bool(sessao.access_token),
        "metodo": sessao.metodo if sessao.access_token else "",
        "nome": sessao.nome,
        "usuario_id": sessao.usuario_id,
        "app_id": sessao.app_id,
        "guardado_em": sessao.guardado_em or None,
        "origem": "OAuth oficial (developers.deezer.com)" if sessao.access_token else "",
    }


def logout(pasta: str | None = None) -> bool:
    caminho = _caminho(pasta)
    if os.path.isfile(caminho):
        os.remove(caminho)
        return True
    return False
