"""Caminhos estáveis por plataforma, no desenho dos irmãos.

Config e credenciais: iOS/a-Shell em ``Documents/.deezer-dl-ultra``;
Windows ``%APPDATA%\\deezer-dl-ultra``; macOS ``~/Library/Application
Support/deezer-dl-ultra``; Linux ``$XDG_CONFIG_HOME/deezer-dl-ultra``
ou ``~/.config/deezer-dl-ultra``; Termux ``~/.config/deezer-dl-ultra``
(pasta nativa do ultra-core, mesma matriz do tidal). Instalação
antiga em ``~/.config/deezer-dl-ultra`` continua descoberta quando a
pasta nativa ainda não tem config/credenciais -- nada some nem muda
de lugar sozinho. Downloads padrão: base do núcleo (Documents no
iOS, ``storage/shared/Download`` no Termux com storage, Downloads
do sistema no desktop) + ``Deezer Downloads``.
"""

from __future__ import annotations

import os
import re
import sys

NOME_PASTA_CONFIG = ".deezer-dl-ultra"
NOME_CONFIG = "config.ini"
NOME_CREDENCIAIS = "credentials.json"
ENV_CONFIG_DIR = "DEEZER_DL_ULTRA_CONFIG_DIR"
ENV_DOCUMENTS = "DEEZER_DL_ULTRA_DOCUMENTS"
ENV_ICLOUD = "DEEZER_DL_ICLOUD"
CONTAINER_ICLOUD = "iCloud~AsheKube~app~a-Shell"
_ATALHO_ICLOUD = re.compile(r"^(?:icloud:|~icloud(?=$|[/\\]))[/\\]*(.*)$", re.IGNORECASE)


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


def _pasta_config_legada() -> str:
    return os.path.join(os.path.expanduser("~"), ".config", "deezer-dl-ultra")


def pasta_config_padrao() -> str:
    env = os.environ.get(ENV_CONFIG_DIR)
    if env:
        return os.path.normpath(os.path.expanduser(env))
    if eh_ios():
        return os.path.join(pasta_documents(), NOME_PASTA_CONFIG)
    try:
        from ultra_core.plataforma import pasta_config_nativa

        nativa = pasta_config_nativa("deezer-dl-ultra")
    except Exception:  # núcleo antigo sem a matriz: legado vale
        return _pasta_config_legada()
    legada = _pasta_config_legada()
    if os.path.abspath(nativa) != os.path.abspath(legada):
        # Descoberta do legado: config/credenciais já gravados em
        # ~/.config continuam valendo até a pasta nativa ter os
        # seus -- atualizar não perde login nem configuração.
        tem_nativa = any(
            os.path.isfile(os.path.join(nativa, nome)) for nome in (NOME_CONFIG, NOME_CREDENCIAIS)
        )
        tem_legada = any(
            os.path.isfile(os.path.join(legada, nome)) for nome in (NOME_CONFIG, NOME_CREDENCIAIS)
        )
        if tem_legada and not tem_nativa:
            return legada
    return nativa


def caminho_config(pasta: str | None = None) -> str:
    return os.path.join(pasta or pasta_config_padrao(), NOME_CONFIG)


def caminho_credenciais(pasta: str | None = None) -> str:
    return os.path.join(pasta or pasta_config_padrao(), NOME_CREDENCIAIS)


def default_download_folder() -> str:
    if eh_ios():
        return os.path.join(pasta_documents(), "Deezer Downloads")
    try:
        from ultra_core.plataforma import pasta_downloads_padrao

        base = pasta_downloads_padrao()
    except Exception:  # núcleo antigo: casa do usuário, como antes
        base = os.path.expanduser("~")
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


def _pasta_icloud() -> str:
    """iCloud do a-Shell neste aparelho, "" se não houver."""
    env = os.environ.get(ENV_ICLOUD, "").strip()
    if env:
        expandido = os.path.expanduser(env)
        return expandido if os.path.isdir(expandido) else ""
    marca = os.path.expanduser("~iCloud")
    if marca != "~iCloud" and os.path.isdir(marca):
        return marca
    for candidato in (
        os.path.join("/private/var/mobile/Library/Mobile Documents", CONTAINER_ICLOUD, "Documents"),
        os.path.join("/var/mobile/Library/Mobile Documents", CONTAINER_ICLOUD, "Documents"),
        os.path.join(os.path.expanduser("~"), "Library", "Mobile Documents", CONTAINER_ICLOUD, "Documents"),
    ):
        if os.path.isdir(candidato):
            return candidato
    return ""


def normalizar_caminho_ios(caminho: str) -> str:
    """``~/...``, relativo e absoluto no container sem ``/Documents``
    resolvem para dentro de ``~/Documents``; pasta externa
    (iCloud/Arquivos) fica intacta. Mesma regra dos irmãos
    (2026-12-15), vale para a pasta de download.
    """
    bruto = (caminho or "").strip()
    achou_icloud = _ATALHO_ICLOUD.match(bruto)
    if achou_icloud:
        # Atalho do a-Shell igual ao qobuz: icloud:Pasta / ~iCloud/Pasta.
        base_icloud = _pasta_icloud()
        if base_icloud:
            resto = achou_icloud.group(1).strip().replace("\\", "/")
            return os.path.normpath(os.path.join(base_icloud, resto)) if resto else base_icloud
        return bruto  # sem iCloud neste aparelho: literal, erro claro no uso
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
