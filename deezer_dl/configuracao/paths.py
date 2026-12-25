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
        and "/Containers/Data/Application/" in os.path.expanduser("~").replace(os.sep, "/")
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


def caminho_portatil_container_antigo(caminho: str) -> str | None:
    """Valor portátil p/ caminho gravado de container iOS antigo.

    Reinstalar/atualizar o a-Shell troca o UUID do container
    (``.../Containers/Data/Application/<UUID>/Documents/...``) e o
    ``config.ini`` restaurado fica com o UUID velho: o caminho gravado
    não existe mais, embora a pasta seja a mesma em ``~/Documents``.
    Quando o sufixo é ``Documents/...`` de outro container, devolve
    ``~/Documents/...`` com o mesmo sufixo, para o config ser
    regravado uma vez e o aviso de destino indisponível sumir.

    Devolve ``None`` (nada a corrigir, valor preservado como está)
    para: container atual, ``~/...``/relativo/``$PWD``, caminho de
    container sem o sufixo ``Documents`` e destino externo
    (iCloud/Arquivos, volume) mesmo indisponível -- externo não é
    remapeado nem regravado por cima da escolha da pessoa.
    """
    if not eh_ios():
        return None
    bruto = (caminho or "").strip()
    if not (os.path.isabs(bruto) or bruto.startswith("/")):
        return None
    normalizado = os.path.normpath(bruto)
    documentos = os.path.join(os.path.normpath(os.path.expanduser("~")), "Documents")
    if normalizado == documentos or normalizado.startswith(documentos + os.sep):
        return None  # container atual: já vale como está
    marcador = "/Containers/Data/Application/"
    # Separador do SO normalizado p/ barra: o marcador é do iOS,
    # mas a simulação dele roda também no Windows (CI cross).
    com_barras = normalizado.replace(os.sep, "/")
    if marcador not in com_barras:
        return None  # externo (iCloud/Arquivos/volume): preservado
    # Última ocorrência: vale também p/ container aninhado (testes
    # simulando um container dentro de outro caminho).
    resto = com_barras.rsplit(marcador, 1)[1]
    partes = resto.split("/")
    if len(partes) < 2 or partes[1] != "Documents":
        return None  # container sem sufixo Documents/...: preservado
    sufixo = partes[2:]
    return "~/Documents" + ("/" + "/".join(sufixo) if sufixo else "")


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
        com_barras = expandido.replace(os.sep, "/")
        if marcador in com_barras and not (
            expandido == documentos or expandido.startswith(documentos + os.sep)
        ):
            resto = com_barras.split(marcador, 1)[1]
            partes = resto.split("/")[1:]
            if partes and partes[0] == "Documents":
                partes = partes[1:]
            expandido = os.path.normpath(os.path.join(documentos, *partes)) if partes else documentos
    return expandido
