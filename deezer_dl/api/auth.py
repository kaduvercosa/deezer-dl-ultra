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
    # Tri-state: True/False provados pela API; None = não confirmado
    # (sessão antiga sem os campos, login OAuth, campo ausente na
    # resposta). None nunca vira "Padrão (MP3 128)" na exibição.
    can_stream_hq: bool | None = None
    can_stream_lossless: bool | None = None
    # Hi-Res também tri-state e sem campo inventado: só vira
    # True/False se uma resposta futura provar; hoje o gateway não
    # expõe o campo, então fica None (não confirmado), nunca False.
    can_stream_hires: bool | None = None
    country: str = ""
    offer_name: str = ""


def bool_guardado(valor: object) -> bool | None:
    return valor if isinstance(valor, bool) else None


def rotulo_plano(
    can_stream_hq: bool | None,
    can_stream_lossless: bool | None,
    can_stream_hires: bool | None = None,
) -> str:
    """Plano exibido: só afirma tier que a API provou."""
    if can_stream_hires:
        return "Hi-Res (FLAC até 24bit/192kHz; entregue sondado)"
    if can_stream_lossless:
        return "Lossless (FLAC)"
    if can_stream_hq:
        return "HQ (MP3 320 kbps)"
    if can_stream_hq is False and can_stream_lossless is False:
        return "Padrão (MP3 128 kbps)"
    return "não confirmado (a API não provou HQ/lossless nesta sessão)"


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
    # Sessão gravada antes do tri-state não tem o marcador: o
    # ``false`` dela pode ser só o default antigo (OAuth/sessão sem
    # entitlement), não negação provada pela API -- vira None.
    # ``true`` antigo continua prova.
    # Presença do marcador (true ou false) identifica o formato novo:
    # confirmação parcial (False num campo, None no outro) preserva a
    # negativa provada ao reler.
    confirmado = isinstance(dados.get("entitlement_confirmado"), bool)

    def _entitlement(valor: object) -> bool | None:
        lido = bool_guardado(valor)
        return lido if confirmado or lido is not False else None

    try:
        guardado = int(float(dados.get("guardado_em")))  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        guardado = 0  # arquivo editado à mão não derruba a leitura
    return Sessao(
        access_token=str(dados.get("access_token") or ""),
        arl=str(dados.get("arl") or ""),
        app_id="" if str(dados.get("app_id") or "") == "<redacted>" else str(dados.get("app_id") or ""),
        usuario_id=str(dados.get("usuario_id") or ""),
        nome=str(dados.get("nome") or ""),
        metodo=str(dados.get("metodo") or "oauth"),
        guardado_em=max(0, guardado),
        can_stream_hq=_entitlement(dados.get("can_stream_hq")),
        can_stream_lossless=_entitlement(dados.get("can_stream_lossless")),
        # Campo novo: ausente/ilegível é None; bool gravado por esta
        # versão é prova (não passa pela regra do arquivo antigo).
        can_stream_hires=bool_guardado(dados.get("can_stream_hires")),
        country=str(dados.get("country") or ""),
        offer_name=str(dados.get("offer_name") or ""),
    )


def salvar_sessao(sessao: Sessao, pasta: str | None = None) -> str:
    destino = _caminho(pasta)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    sessao.guardado_em = int(time.time())
    dados = {
        "access_token": sessao.access_token,
        "arl": sessao.arl,
        # Arquivo protegido (0600): app_id real fica p/ manter a
        # sessão sem perder o ID; máscara só no estado exibido/JSON.
        "app_id": sessao.app_id,
        "usuario_id": sessao.usuario_id,
        "nome": sessao.nome,
        "metodo": sessao.metodo,
        "guardado_em": sessao.guardado_em,
        "can_stream_hq": sessao.can_stream_hq,
        "can_stream_lossless": sessao.can_stream_lossless,
        "can_stream_hires": sessao.can_stream_hires,
        # Marcador do tri-state: false gravado daqui em diante é
        # negação provada; sem ele (arquivo antigo), false é default.
        "entitlement_confirmado": sessao.can_stream_hq is not None and sessao.can_stream_lossless is not None,
        "country": sessao.country,
        "offer_name": sessao.offer_name,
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
        # app_id nunca sai no estado exibido/JSON: só presença.
        "app_id": "<redacted>" if sessao.app_id else "",
        "guardado_em": sessao.guardado_em or None,
        "origem": _rotulo_origem(sessao),
        "can_stream_hq": sessao.can_stream_hq if logado else None,
        "can_stream_lossless": sessao.can_stream_lossless if logado else None,
        "can_stream_hires": sessao.can_stream_hires if logado else None,
        "country": sessao.country if logado else "",
        "offer_name": sessao.offer_name if logado else "",
        "plano": (
            rotulo_plano(sessao.can_stream_hq, sessao.can_stream_lossless, sessao.can_stream_hires)
            if logado
            else ""
        ),
        "hires_confirmado": bool(logado and sessao.can_stream_hires is not None),
        "entitlement_confirmado": bool(
            logado and sessao.can_stream_hq is not None and sessao.can_stream_lossless is not None
        ),
    }


def atualizar_entitlement(sessao: Sessao, dados: dict[str, object]) -> Sessao:
    """Funde entitlement recém-confirmado sem apagar valor com vazio."""
    for campo in ("can_stream_hq", "can_stream_lossless", "can_stream_hires"):
        valor = dados.get(campo)
        if isinstance(valor, bool):
            setattr(sessao, campo, valor)
    for campo in ("country", "offer_name", "nome", "usuario_id"):
        chave_api = {"nome": "name", "usuario_id": "id"}.get(campo, campo)
        valor = str(dados.get(campo) or dados.get(chave_api) or "")
        if valor:
            setattr(sessao, campo, valor)
    return sessao


def logout(pasta: str | None = None) -> bool:
    caminho = _caminho(pasta)
    if os.path.isfile(caminho):
        os.remove(caminho)
        return True
    return False
