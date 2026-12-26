"""Origem da instalação: pip, editável/clone ou a-Shell.

Doctor/update precisam dizer a verdade: ``pip install -U`` não
atualiza clone editável, e clone não se atualiza sobrescrevendo.
Detecção sem rede: ``direct_url.json`` da distribuição (PEP 610),
``pyproject.toml`` ao lado do pacote (clone) e plataforma iOS.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class OrigemInstalacao:
    modo: str  # pip | editavel | clone | ashell | desconhecido
    caminho: str  # pasta do pacote
    raiz: str = ""  # raiz do clone, quando houver
    detalhe: str = ""

    @property
    def editavel_ou_clone(self) -> bool:
        return self.modo in ("editavel", "clone")


def _raiz_clone(pasta_pacote: str) -> str:
    atual = os.path.dirname(os.path.abspath(pasta_pacote))
    for _ in range(4):
        if os.path.isfile(os.path.join(atual, "pyproject.toml")) and os.path.isdir(
            os.path.join(atual, ".git")
        ):
            return atual
        pai = os.path.dirname(atual)
        if pai == atual:
            break
        atual = pai
    return ""


def origem_instalacao(pacote: str = "deezer_dl", distribuicao: str = "deezer-dl-ultra") -> OrigemInstalacao:
    """Origem do pacote importado (ou de ``pacote``/``distribuicao``)."""
    try:
        modulo = __import__(pacote)
        arquivo = str(getattr(modulo, "__file__", "") or "")
    except Exception:
        arquivo = ""
    pasta = os.path.dirname(os.path.abspath(arquivo)) if arquivo else ""
    raiz = _raiz_clone(pasta) if pasta else ""
    # PEP 610: direct_url.json diz editável e a URL de origem.
    try:
        from importlib import metadata

        dist = metadata.distribution(distribuicao)
        texto = dist.read_text("direct_url.json") or ""
        if texto:
            dados = json.loads(texto)
            if (dados.get("dir_info") or {}).get("editable"):
                return OrigemInstalacao("editavel", pasta, raiz, f"editável (pip -e) em {raiz or pasta}")
            url = str(dados.get("url") or "")
            if url.startswith("file:"):
                return OrigemInstalacao("clone", pasta, raiz, f"instalado de pasta local {url[5:]}")
    except Exception:
        pass
    if raiz:
        return OrigemInstalacao("clone", pasta, raiz, f"clone em {raiz} (sem pip)")
    if sys.platform == "ios":
        return OrigemInstalacao("ashell", pasta, "", "a-Shell (iOS)")
    if pasta and ("site-packages" in pasta or "dist-packages" in pasta):
        return OrigemInstalacao("pip", pasta, "", "instalado via pip")
    return OrigemInstalacao("desconhecido", pasta, "", "origem não identificada")


def comando_atualizacao(origem: OrigemInstalacao) -> str:
    """Comando honesto p/ atualizar conforme a origem."""
    if origem.editavel_ou_clone:
        if origem.raiz:
            return f"git -C {origem.raiz} pull --ff-only"
        return "atualize manualmente na pasta do clone (git pull --ff-only)"
    if origem.modo == "ashell":
        return "pip install -U deezer-dl-ultra"
    return "pip install -U deezer-dl-ultra"
