"""Caminhos estáveis no iOS/a-Shell, no desenho dos irmãos.

Config e credenciais moram em ``Documents/.deezer-dl-ultra`` no
a-Shell; fora dele, em ``~/.config/deezer-dl-ultra``.
"""

from __future__ import annotations

import os
import sys

NOME_PASTA_CONFIG = ".deezer-dl-ultra"
NOME_CONFIG = "config.ini"
NOME_CREDENCIAIS = "credentials.json"
ENV_CONFIG_DIR = "DEEZER_DL_ULTRA_CONFIG_DIR"
ENV_DOCUMENTS = "DEEZER_DL_ULTRA_DOCUMENTS"


def eh_ios() -> bool:
    return (
        sys.platform in ("ios", "darwin")
        and os.path.isdir(os.path.expanduser("~/Documents"))
        and "/Containers/Data/Application/" in os.path.expanduser("~")
    )


def pasta_documents() -> str:
    """``~/Documents`` do aparelho (ou o override de ambiente).

    Fora do iOS devolve o mesmo ``~/Documents``: o caminho vale igual no computador.
    """
    env = os.environ.get(ENV_DOCUMENTS, "").strip()
    if env:
        return os.path.normpath(os.path.expanduser(env))
    return os.path.normpath(os.path.expanduser("~/Documents"))


def pasta_config_padrao() -> str:
    env = os.environ.get(ENV_CONFIG_DIR)
    if env:
        return os.path.normpath(os.path.expanduser(env))
    if eh_ios():
        return os.path.join(pasta_documents(), NOME_PASTA_CONFIG)
    return os.path.join(os.path.expanduser("~"), ".config", "deezer-dl-ultra")


def caminho_config(pasta: str | None = None) -> str:
    return os.path.join(pasta or pasta_config_padrao(), NOME_CONFIG)


def caminho_credenciais(pasta: str | None = None) -> str:
    return os.path.join(pasta or pasta_config_padrao(), NOME_CREDENCIAIS)


def default_download_folder() -> str:
    base = pasta_documents() if eh_ios() else os.path.expanduser("~")
    return os.path.join(base, "Deezer Downloads")


def normalizar_caminho_ios(caminho: str) -> str:
    """``~/...``, relativo e absoluto no container sem ``/Documents``
    resolvem para dentro de ``~/Documents``; pasta externa
    (iCloud/Arquivos) fica intacta. Mesma regra dos irmãos
    (2026-12-15), vale para a pasta de download.
    """
    bruto = (caminho or "").strip()
    if bruto == "~" or bruto.startswith("~/"):
        expandido = os.path.join(os.path.expanduser("~"), bruto[2:].lstrip("/"))
    elif "$PWD" in bruto:
        expandido = bruto.replace("$PWD", os.getcwd())
    else:
        expandido = os.path.expandvars(os.path.expanduser(bruto))
    if not os.path.isabs(expandido):
        base = pasta_documents() if eh_ios() else os.getcwd()
        expandido = os.path.join(base, expandido)
    expandido = os.path.normpath(expandido)
    if eh_ios():
        casa = os.path.normpath(os.path.expanduser("~"))
        documentos = os.path.join(casa, "Documents")
        marcador = "/Containers/Data/Application/"
        if marcador in expandido and not (
            expandido == documentos or expandido.startswith(documentos + os.sep)
        ):
            resto = expandido.split(marcador, 1)[1]
            partes = resto.split(os.sep)[1:]
            if partes and partes[0] == "Documents":
                partes = partes[1:]
            expandido = os.path.normpath(os.path.join(documentos, *partes)) if partes else documentos
    return expandido
