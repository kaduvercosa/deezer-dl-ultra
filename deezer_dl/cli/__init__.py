"""CLI do deezer-dl-ultra: mesmos comandos/modos dos irmãos.

Catálogo/busca pelo gateway da conta primeiro, com a API pública
só como fallback avisado ou sem login; favoritos e recursos de
conta via ARL ou OAuth oficial. Com ARL baixa a faixa
completa conforme o plano; --preview baixa a prévia oficial de
30s sem login. Modo local executa de verdade. Ctrl+C/EOF 130,
uso 2 pt-BR.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, NoReturn, TypedDict, TypeVar, cast, overload

if TYPE_CHECKING:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

    from deezer_dl.biblioteca.lixeira import ResultadoLimpezaLixeira
    from deezer_dl.biblioteca.progresso import Progresso

from deezer_dl import __version__, _partida
from deezer_dl import automacao as automacao_mod
from deezer_dl import selecao as selecao_mod
from deezer_dl.api import auth
from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.api.models import Album, Faixa, Playlist, ResultadoBusca
from deezer_dl.api.referencia import Referencia, eh_id, resolver_referencia, resolver_referencia_async
from deezer_dl.biblioteca.local import (
    anexar_journal,
    artistas,
    biblioteca_resumo,
    comparar_catalogo,
    desfazer_organizar,
    duplicatas,
    embutir_capa,
    entradas_catalogo_validas,
    gravar_json_atomico,
    indice_local,
    inspecionar,
    ler_journal,
    limpeza,
    listar_audio,
    listar_audio_com_erros,
    mesclar_catalogo,
    nomes_sugeridos,
    organizar,
    pendencias_retry,
    reescrever_journal,
    stats,
    tem_capa,
)
from deezer_dl.cli import assistente
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli import login as login_mod
from deezer_dl.configuracao import paths as paths_mod
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.constants import QUALITY_LABELS, QUALITY_NAMES
from deezer_dl.downloads.downloader import (
    ESTADOS_INCOMPLETOS,
    PlanoLote,
    ResultadoItem,
    artista_principal,
    baixar_plano,
    destino_exibicao,
    gravar_capa_e_sentinela,
    localizar_arquivos_existentes,
    nomes_m3u_colecao,
    planejar_album,
    planejar_playlist,
    trabalhadores_efetivos,
    trabalhadores_iniciais,
    verificar_espaco,
)
from deezer_dl.downloads.transferencia import (
    PRAZO_BUSCA_CAPA_APPLE_S,
    PRAZO_TRANSFERENCIA_CAPA_S,
    ProgressoTransferencia,
)
from deezer_dl.nucleo.exceptions import DeezerUltraError
from deezer_dl.nucleo.orquestracao import (
    chamar,
    chamar_metodo_async,
    em_fio,
    executar_subprocesso,
    fronteira_comando,
    grupo_tarefas,
    mapa_em_fio,
    mapa_limitado,
    perguntar,
    prompt_bloqueado,
    rodar_na_borda,
)
from deezer_dl.ui.apresentacao import (
    Apresentacao,
    abrir_vista_faixa,
    adiar_viva_faixa,
    apresentacao,
    com_vista_faixa,
    definir_antes_permanente,
    definir_quiet,
    destino_curto,
    destino_relativo,
    fechar_vista_faixa,
    padrao,
    quiet_ativo,
    reset_terminal,
    sincronizar_respiro,
    terminal,
)
from deezer_dl.ui.apresentacao import aviso as _aviso_texto
from deezer_dl.ui.apresentacao import comando as _comando_texto
from deezer_dl.ui.apresentacao import linha as _linha_texto
from deezer_dl.ui.apresentacao import prompt as _prompt_texto
from deezer_dl.ui.home import home_texto, probe_update

_T = TypeVar("_T")
_R = TypeVar("_R")

COMANDOS = [
    "dl",
    "search",
    "sync-playlist",
    "sync-favorites",
    "import-playlist",
    "export-playlist",
    "lucky",
    "artists",
    "watch",
    "retry",
    "fila",
    "tags",
    "lyrics",
    "duplicates",
    "cleanup",
    "organize",
    "library",
    "stats",
    "scan",
    "inspect",
    "config",
    "doctor",
    "login",
    "auth",
    "logout",
    "perfil",
    "perfis",
    "completion",
    "update",
    "atalho",
    "adicionar",
    "sync-db",
    "hooks",
]

_ALIASES = {
    "user": "auth",
    "account": "auth",
    "me": "auth",
    "info": "auth",
    "cfg": "config",
    "lib": "library",
    "dups": "duplicates",
    "clean": "cleanup",
    "rename": "organize",
    "check": "doctor",
    "upgrade": "update",
    "sp": "sync-playlist",
    "sf": "sync-favorites",
    "ip": "import-playlist",
    "i": "search",
    "interactive": "search",
    "fun": "search",
    "library-scan": "scan",
    "add": "adicionar",
    "artist-review": "artists",
    "profile": "auth",
    "profiles": "perfis",
}


# Dono exclusivo do bloco transitório do stderr: a barra tqdm do
# sequencial (linha própria, com a viva de etapas logo abaixo) ou
# a linha viva de etapas do paralelo (``[|] Letra: Musixmatch ·
# 6s``). Espera curta não polui; a partir de 5 s (ou já, quando
# há motivo conhecido de aguardando/timeout), a viva transitória
# (capa/letra/áudio nomeados, spinner ASCII, flush)
# atualiza etapa/provedor/tempo
# e só sai substituída pela próxima linha permanente -- que a
# repõe embaixo se a etapa continua. Em tela estreita ela desce
# em várias linhas físicas alinhadas pela guia vertical, sem
# cortar nome/etapa/provedor/tempo; a substituição apaga todas.
# A linha genérica da demora não disputa o bloco (flicker/linha
# grudada). A trava serializa barra/etapa/demora/permanente
# vindas de threads de worker diferentes.
_TRAVA_TERMINAL = threading.RLock()
_DONO_STDERR: dict[str, Any] = {"nome": "", "barra": None}
_LINHA_ETAPAS_ATUAL: Any = None
# Linhas físicas do bloco transitório fora da barra (etapa/demora):
# a substituição sobe e apaga cada uma, nunca deixa resto. O bloco
# é UM só p/ etapa e demora e a viva ocupa uma linha comum do
# bloco corrente: atualizar troca o texto no mesmo lugar e a
# permanente que a substitui (``Capa salva``, ``Concluído``)
# nasce na mesma linha, sem ``\n`` extra. Respiro (um branco) é
# só entre blocos/painel: bloco fechado marca
# ``_SEPARADOR_PENDENTE`` e a próxima viva/permanente emite esse
# branco uma vez; dentro de Baixando/Concluído não há branco.
# ``_TRANSITORIA_SEPARADA`` lembra que já há um branco acima da
# viva (ou da linha que ela deixou), p/ ninguém somar outro.
_TRANSITORIA_LINHAS = 0
_SEPARADOR_PENDENTE = False
_TRANSITORIA_SEPARADA = False
_QUADROS_SPINNER = "|/-\\"


def _definir_dono_stderr(nome: str, barra: Any = None) -> None:
    with _TRAVA_TERMINAL:
        _DONO_STDERR["nome"] = nome
        _DONO_STDERR["barra"] = barra


def _liberar_dono_stderr(nome: str) -> None:
    with _TRAVA_TERMINAL:
        if _DONO_STDERR["nome"] == nome:
            _DONO_STDERR["nome"] = ""
            _DONO_STDERR["barra"] = None


def _dono_stderr() -> str:
    with _TRAVA_TERMINAL:
        return str(_DONO_STDERR["nome"])


def _tick_vigia_demora() -> None:
    """Devolve o bloco ao vigia: redesenha já se há espera devida.

    Com o bloco de outra dona (etapa/barra) ou sem bloco, o
    relógio do núcleo zera antes: o tick que foi bloqueado pela
    etapa contava como desenho e o throttle de ~1s deixava a
    tela só com o branco na entrega etapa -> demora. O apagar
    do núcleo aqui é ignorado pelo escritor (dono não é a
    demora); quem desenha é o tick seguinte, no mesmo bloco.
    Com a demora já dona, o throttle normal evita spam.
    """
    try:
        from ultra_core.demora import limpar_linha_viva, vigia_padrao

        if _dono_stderr() != "demora":
            limpar_linha_viva()
        vigia_padrao().tick()
    except Exception:
        pass


def _definir_linha_etapas_atual(linha: Any) -> None:
    global _LINHA_ETAPAS_ATUAL
    _LINHA_ETAPAS_ATUAL = linha


def _repor_linha_viva() -> bool:
    """Permanente saiu: a viva da etapa em curso volta embaixo."""
    linha = _LINHA_ETAPAS_ATUAL
    if linha is None:
        return False
    try:
        linha.repor()
    except Exception:
        return False
    return bool(getattr(linha, "_visivel", False)) or _dono_stderr() == "etapa"


def _repor_viva_ou_demora() -> None:
    """Após permanente: etapa devida manda; sem ela, a demora volta.

    Sem isto a espera do vigia (MusicBrainz etc.) só voltava no
    tick seguinte do núcleo -- ou nem voltava na tela se o tick
    era o da etapa que acabou de encerrar. Um bloco só: se a
    etapa desenhou, o dono é ela e a demora não disputa.
    """
    if _repor_linha_viva():
        return
    if _dono_stderr() not in ("barra", "etapa"):
        _tick_vigia_demora()


def _spinner(agora: float) -> str:
    """Quadro do spinner ASCII (2 quadros/s, no ritmo do tick)."""
    return _QUADROS_SPINNER[int(max(0.0, agora) * 2) % len(_QUADROS_SPINNER)]


def _linha(texto: Any, *, recuo: int = 0) -> None:
    """Linha informativa no desenho único; no --quiet cala.

    Só avisos/erros falam no quiet. Com a barra sequencial ativa,
    suspende/retoma em vez de disputar a mesma linha do stderr.
    """
    if quiet_ativo():
        return
    with _TRAVA_TERMINAL:
        barra = _DONO_STDERR["barra"] if _DONO_STDERR["nome"] == "barra" else None
        if barra is not None:
            barra.suspender()
        else:
            _limpar_linha_transitoria()
        try:
            print(_linha_texto(texto, recuo=recuo), flush=True)
        finally:
            if barra is not None:
                barra.retomar()
            else:
                _repor_viva_ou_demora()


def _combinar_codigos(*codigos: int) -> int:
    """Código de lote sem OR: falha real vence, 3 só se tudo filtrado.

    ``1 | 3 == 3`` mascarava falha como filtrado e a fila mantinha
    item que falhou. Sucesso + filtrado = 0 (algo baixou); só
    filtrado = 3 (fila mantém o link); falha = o código dela.
    """
    for codigo in codigos:
        if codigo not in (0, 3):
            return codigo
    if codigos and all(codigo == 3 for codigo in codigos):
        return 3
    return 0


def _aviso(texto: Any, *, erro: bool = False) -> None:
    """Aviso/erro conciso no desenho único, sempre no stderr."""
    with _TRAVA_TERMINAL:
        barra = _DONO_STDERR["barra"] if _DONO_STDERR["nome"] == "barra" else None
        if barra is not None:
            barra.suspender()
        else:
            _limpar_linha_transitoria()
        try:
            print(_aviso_texto(texto, erro=erro), file=sys.stderr, flush=True)
        finally:
            if barra is not None:
                barra.retomar()
            else:
                _repor_viva_ou_demora()


_RE_ANSI_CLI = re.compile(r"\x1b\[[0-9;]*m")


def _quiet(args: argparse.Namespace | None = None) -> bool:
    """``--quiet`` da execução (flag ou ambiente), p/ superfícies."""
    if args is not None and getattr(args, "quiet", False):
        return True
    if "--quiet" in sys.argv[1:]:
        return True
    return (os.environ.get("ULTRA_CORE_DEMORA") or "").strip().lower() == "quiet"


def _terminal_vivo(*, demora: bool = True) -> bool:
    """Terminal de verdade p/ linha transitória (nunca Atalho/JSON/pipe).

    A linha vai p/ stderr: stderr redirecionado p/ arquivo/pipe
    (``2>erros.log``) desliga a transitória, senão o log acumula
    todos os redesenhos. No a-Shell stderr não é TTY, mas também
    não é arquivo regular -- a exceção iOS fica, sem o log.
    """
    argv = sys.argv[1:]
    if any(a in argv for a in ("--atalho", "--atalho-json", "--json", "--progress-json", "--quiet")):
        return False
    # ULTRA_CORE_DEMORA manda na linha de etapas: off desliga o
    # vigia e a linha viva, mas NÃO a barra de download (devin
    # PR #36); json/quiet não ganham texto humano nem barra.
    ambiente = (os.environ.get("ULTRA_CORE_DEMORA") or "").strip().lower()
    if ambiente in {"json", "quiet"}:
        return False
    if demora and ambiente in {"off", "0", "nao", "não", "false"}:
        return False
    try:
        import stat as _stat

        modo = os.fstat(sys.stderr.fileno()).st_mode
        if _stat.S_ISREG(modo):
            return False
        if _stat.S_ISFIFO(modo) and not paths_mod.eh_ios():
            return False
    except Exception:
        pass
    return bool(getattr(sys.stdout, "isatty", lambda: False)()) or paths_mod.eh_ios()


def _largura_terminal() -> int:
    import shutil

    try:
        return max(20, shutil.get_terminal_size().columns)
    except Exception:
        return 80


def _celulas(caractere: str) -> int:
    import unicodedata

    if unicodedata.combining(caractere) or unicodedata.category(caractere) in {"Mn", "Me", "Cf"}:
        return 0  # combinante, variation selector, ZWJ: sem célula própria
    return 2 if unicodedata.east_asian_width(caractere) in {"W", "F"} else 1


def _largura_texto(texto: str) -> int:
    """Células do texto, com apresentação emoji (VS16) em 2.

    ``❤️``/``⬇️`` são base de 1 célula + U+FE0F, mas o terminal
    exibe 2: contar 1 fazia a linha quebrar sozinha e a limpeza
    do bloco deixar resíduo (devin PR #46). CJK 2, combinante/
    ZWJ 0, ANSI fora da conta.
    """
    limpo = _RE_ANSI_CLI.sub("", texto)
    total = 0
    for indice, caractere in enumerate(limpo):
        if caractere == "\ufe0f":
            if indice and _celulas(limpo[indice - 1]) == 1:
                total += 1  # apresentação emoji: base 1 -> 2 células
            continue
        total += _celulas(caractere)
    return total


def _truncar_visivel(texto: str, limite: int) -> str:
    """Trunca p/ ``limite`` colunas (células), preservando ANSI.

    Linha transitória nunca ocupa a última coluna: no a-Shell ela
    quebra, o "\r" seguinte cai na linha de baixo e cada redesenho
    vira linha permanente repetida (foto do "Aguardando" 2026-12-26).
    Título CJK conta 2 células. O corte derruba segmentos inteiros
    do meio (``·``), nunca fatia um número: ``646 KiB/s`` não vira
    ``…6 KiB/s``; %/velocidade/contagem do fim ficam intactos.
    """
    if limite <= 0:
        return ""
    if _largura_texto(texto) <= limite:
        return texto
    # Cabeça com ANSI (rótulo em accent) fica intacta; corta o resto.
    corte_reset = texto.find("\033[0m")
    if corte_reset >= 0:
        cabeca, resto = texto[: corte_reset + 4], texto[corte_reset + 4 :]
    else:
        cabeca, resto = "", texto
    resto = _RE_ANSI_CLI.sub("", resto)
    orcamento = limite - _largura_texto(cabeca)
    if orcamento < 8:  # rótulo gigante em tela estreita: corta tudo
        cabeca, resto, orcamento = "", _RE_ANSI_CLI.sub("", texto), limite
    segmentos = resto.split(" · ")

    def _largura(texto_seg: str) -> int:
        return _largura_texto(texto_seg)

    def _prioridade(seg: str) -> int:
        if re.fullmatch(r"\d+s(?: de \d+s)?", seg.strip()) or "tempo esgotado" in seg:
            return 7  # etapa/provedor/tempo da linha viva: nunca cede
        if seg.startswith("aguardando"):
            return 6
        if re.search(r"\d+ (?:faixas?|esperas?)$", seg.strip()):
            return 5  # contagem; "baixando faixa" não é contagem
        if seg.endswith("%"):
            return 4
        if "/s" in seg:
            return 3
        if seg.startswith("restam"):
            return 2
        return 1

    # Segmentos inteiros, nunca número fatiado: o título da faixa
    # (``[01/03] ...``) cede primeiro; etapa/provedor (primeiro
    # segmento da linha viva), tempo, contagem de esperas e % são
    # protegidos e só caem se nem eles couberem sozinhos.
    def _protegido(indice_seg: int, seg: str) -> bool:
        if indice_seg == 0 and _eh_etapa(seg):
            return True  # [*] Letra: Musixmatch
        return _prioridade(seg) >= 4

    def _eh_etapa(seg: str) -> bool:
        # Linha viva: "[|] Letra: Musixmatch" (ou só o provedor após
        # o accent "[|] Letra:"). "[*] Baixando [10/20]: título" e
        # "[*] Aguardando: 2 esperas" são do vigia, não etapa.
        texto_seg = seg.strip()
        if re.search(r"\[[*|/\\-]\] (?:Letra|Capa|Tags|Áudio|Pausa):", cabeca):
            return indice_seg_atual[0] == 0
        return bool(re.match(r"^\[[*|/\\-]\] (?:Letra|Capa|Tags|Áudio|Pausa): ", texto_seg))

    indice_seg_atual = [0]

    def _eh_titulo(seg: str) -> bool:
        texto_seg = seg.strip()
        if _prioridade(texto_seg) >= 4:
            return False  # contagem/%/tempo nunca é título
        return bool(
            re.match(r"^\[\d+/\d+\] ", texto_seg)
            or re.match(r"^\[\*\] (?:\[\d+/\d+\] )?Baixando[^:]*: ", texto_seg)
            or re.match(r"^\[\*\] \[\d+/\d+\] Baixando: ", texto_seg)
        )

    removidos = 0
    while segmentos and _largura(" · ".join(segmentos)) > orcamento:
        titulos = [i for i, seg in enumerate(segmentos) if _eh_titulo(seg)]
        if titulos:
            i = titulos[0]
            outros = _largura(" · ".join(s for j, s in enumerate(segmentos) if j != i))
            cabe = orcamento - outros - (3 if len(segmentos) > 1 else 0)
            if cabe >= 4:
                corte, largura = [], 0
                for caractere in segmentos[i]:
                    if largura + _celulas(caractere) > cabe - 1:
                        break
                    corte.append(caractere)
                    largura += _celulas(caractere)
                segmentos[i] = "".join(corte).rstrip() + "…"
                break
            comuns = []
            for j, seg in enumerate(segmentos):
                indice_seg_atual[0] = j
                if j != i and not _protegido(j, seg):
                    comuns.append(j)
            if comuns:
                pior = min(comuns, key=lambda j: _prioridade(segmentos[j]))
                segmentos.pop(pior)
                removidos += 1
            else:
                segmentos.pop(i)  # título inteiro cai antes do provedor
                removidos += 1
            continue
        candidatos = []
        for i, seg in enumerate(segmentos):
            indice_seg_atual[0] = i
            if not _protegido(i, seg):
                candidatos.append(i)
        if not candidatos:
            break
        pior = min(candidatos, key=lambda i: _prioridade(segmentos[i]))
        segmentos.pop(pior)
        removidos += 1
    resto = " · ".join(segmentos)
    if removidos and "…" not in resto and _largura(resto) + 2 <= orcamento:
        resto += " …"  # segmento omitido fica sinalizado
    if _largura(resto) > orcamento:
        corte = []
        largura = 0
        for caractere in resto:
            if largura + _celulas(caractere) > orcamento - 1:
                break
            corte.append(caractere)
            largura += _celulas(caractere)
        resto = "".join(corte).rstrip() + "…"
    return cabeca + resto + "\033[0m"


# Operação do vigia de demora -> (rótulo, nome curto). O núcleo monta
# ``operação · serviço · item · motivo · há Xs`` (e no agregado
# ``N esperas · mais antiga: ...``): no terminal do deezer isso
# repetia título, provedor e etapa já mostrados na árvore/barra
# (foto 2026-12-27: linha do MusicBrainz com 110+ colunas). Aqui a
# linha vira ``Aguardando: MusicBrainz · 17s`` -- provedor/etapa,
# motivo que importa, tentativa/% e tempo; o resto já está na tela
# ou no detalhe completo (JSON/eventos). Pipe/log/JSON/Atalho não
# passam por aqui: mantêm o texto do núcleo.
_DEMORA_CURTA: dict[str, tuple[str, str]] = {
    "consultando MusicBrainz": ("Aguardando", "MusicBrainz"),
    "baixando faixa": ("Aguardando", "Deezer"),
    "baixando prévia oficial": ("Aguardando", "prévia Deezer"),
    "consultando a API do Deezer": ("Aguardando", "Deezer"),
    "consultando o gateway do Deezer": ("Aguardando", "gateway Deezer"),
    "resolvendo link curto do Deezer": ("Aguardando", "link curto"),
    "aguardando limite da API do Deezer": ("Aguardando", "limite da API"),
    "aguardando a Media API do Deezer": ("Aguardando", "Media API"),
    "pausa entre faixas": ("Aguardando", "pausa"),
    "buscando capa na Apple": ("Capa", "Apple"),
    "baixando capa": ("Capa", ""),
    "buscando dados do álbum no Deezer": ("Capa", "Deezer"),
    "verificando integridade do existente": ("Aguardando", "ffmpeg"),
    "Letra": ("Letra", ""),
    "Letra (tempo esgotado)": ("Letra", "trocando de provedor"),
    "Lixeira": ("Lixeira", "limpeza"),
}
_MOTIVOS_DEMORA_CURTOS = {
    "limite de requisições (429)": "limite 429",
    "servidor instável (503)": "servidor 503",
    "erro do servidor": "erro do servidor",
    "sem resposta": "sem resposta",
    "reconectando": "reconectando",
    "pausa pedida pelo serviço": "pausa do serviço",
    "pausa configurada": "",
    "aguardando trava de arquivo": "trava de arquivo",
    "aguardando banco de dados": "banco de dados",
    "aguardando na fila": "na fila",
    "aguardando você": "você",
    "verificando o programa": "verificando",
    "verificando atualização": "atualização",
    "executando comando configurado": "comando configurado",
    "processando no aparelho": "processando",
}
_MOTIVOS_DEMORA_OMITIDOS = {"aguardando", "aguardando vaga", "aguardando a rede"}


def _encurtar_demora(texto: str) -> str:
    """Linha do vigia de demora curta, accent só no rótulo.

    Aceita os formatos do núcleo (única/agregada, larga/estreita,
    permanente com ``[!]``) e devolve o mesmo marcador com
    ``Rótulo: nome · motivo · tentativa/% · tempo``. Texto fora do
    formato conhecido volta como veio (nunca some aviso).
    """
    bruto = str(texto or "")
    if not bruto.strip():
        return bruto
    # Accent do núcleo: escape + rótulo + reset; reaproveita o escape.
    escape = ""
    casamento = re.match(r"^(\x1b\[[0-9;]*m)(\[[*!]\] [^:]+: )(\x1b\[0m)(.*)$", bruto, re.DOTALL)
    if casamento:
        escape, marcador, _reset, resto = casamento.groups()
        marcador = marcador.strip()
    else:
        casamento = re.match(r"^(\[[*!]\] [^:]+: )(.*)$", bruto, re.DOTALL)
        if casamento:
            marcador, resto = casamento.group(1).strip(), casamento.group(2)
        elif re.match(r"^\[[*!]\] \d+ esperas · ", bruto):
            # Estreita agregada do núcleo, sem ``:`` no rótulo.
            marcador, resto = "[*] Aguardando:", bruto[4:]
        else:
            return bruto
    simbolo = marcador[1] if len(marcador) > 1 else "*"
    rotulo_original = marcador[4:-1].strip() if marcador.endswith(":") else marcador[4:].strip()
    segmentos = [parte.strip() for parte in resto.strip().split(" · ") if parte.strip()]
    # Agregada larga: ``2 esperas`` + ``mais antiga: <detalhe>``.
    if segmentos and re.fullmatch(r"\d+ esperas", segmentos[0]):
        segmentos = segmentos[1:]
    if segmentos and segmentos[0].startswith("mais antiga: "):
        segmentos[0] = segmentos[0][len("mais antiga: ") :]
    # Estreita agregada: ``2 esperas · MusicBrainz há 17s`` (rótulo
    # vira a contagem) e estreita única: ``MusicBrainz: aguardando``.
    if re.fullmatch(r"\d+ esperas", rotulo_original):
        rotulo_original = "Aguardando"
    tempo = ""
    tenta = ""
    tentativa = ""
    percentual = ""
    motivo = ""
    restantes: list[str] = []
    for segmento in segmentos:
        if re.fullmatch(r"há \d+(?:min\d{0,2}s?|s)", segmento):
            tempo = segmento[3:]
        elif re.fullmatch(r"\d+(?:min\d{0,2}s?|s)", segmento):
            tempo = segmento
        elif segmento.startswith(("próxima tentativa em ", "tenta em ")):
            tenta = "tenta em " + segmento.rsplit(" ", 1)[-1]
        elif segmento.startswith("tentativa "):
            tentativa = segmento
        elif re.fullmatch(r"\d+%", segmento):
            percentual = segmento
        elif segmento in _MOTIVOS_DEMORA_OMITIDOS:
            continue
        elif segmento in _MOTIVOS_DEMORA_CURTOS:
            motivo = _MOTIVOS_DEMORA_CURTOS[segmento]
        elif segmento.startswith("válido"):
            tenta = segmento.replace("válido por mais ", "válido ")
        else:
            restantes.append(segmento)
    # ``MusicBrainz há 17s`` da estreita agregada.
    if restantes and not tempo:
        casamento_tempo = re.match(r"^(.+?) há (\d+(?:min\d{0,2}s?|s))$", restantes[0])
        if casamento_tempo:
            restantes[0], tempo = casamento_tempo.group(1), casamento_tempo.group(2)
    operacao = restantes[0] if restantes else ""
    servico = restantes[1] if len(restantes) > 1 else ""
    if rotulo_original != "Aguardando" and not operacao:
        # Estreita: o rótulo já é o serviço (``MusicBrainz: ...``).
        operacao, servico = rotulo_original, ""
    rotulo, nome = _DEMORA_CURTA.get(operacao, ("Aguardando", ""))
    if not nome:
        # Serviço manda (provedor da letra, origem da capa); sem
        # serviço, a operação sem o verbo inicial.
        nome = servico or re.sub(
            r"^(?:consultando|buscando|baixando|aguardando|verificando|resolvendo) (?:a |o |na |no )?",
            "",
            operacao,
        )
    if operacao == "Letra (tempo esgotado)" and servico:
        nome = f"{servico} · trocando de provedor"
    if operacao == "baixando capa":
        nome = nome.split(" (")[0].strip()
    if tenta.startswith("tenta em ") and operacao in (
        "pausa entre faixas",
        "aguardando limite da API do Deezer",
        "aguardando a Media API do Deezer",
    ):
        tenta = "restam " + tenta[len("tenta em ") :]
    if not nome:
        return bruto
    partes = [nome]
    for extra in (motivo, percentual, tentativa, tenta, tempo):
        if extra and extra not in partes:
            partes.append(extra)
    cabeca = f"[{simbolo}] {rotulo}: "
    if escape:
        cabeca = f"{escape}{cabeca}\033[0m"
    return cabeca + " · ".join(partes)


def _quebrar_viva(texto: str, largura: int) -> list[str]:
    """Quebra a viva em linhas físicas sem cortar nada.

    Largura útil é ``largura - 1`` (nunca a última coluna: no
    a-Shell ela quebra sozinha e o redesenho vira permanente
    repetido). A continuação desce alinhada pela guia vertical
    (``  │ ``), igual à árvore final. CJK conta 2 células,
    combinante/ZWJ 0 e nunca abre linha; palavra maior que a tela
    parte entre linhas sem perder caractere. ANSI do rótulo
    (accent só no ``Rótulo:``) fica intacto na primeira linha.
    """
    limite = max(8, int(largura) - 1)
    bruto = str(texto or "")
    if not bruto:
        return []
    guia = "  │ "
    linhas: list[str] = []
    atual = ""
    largura_atual = 0

    def _fechar() -> None:
        nonlocal atual, largura_atual
        linhas.append(atual.rstrip())
        atual = guia
        largura_atual = _largura_texto(guia)

    for palavra in bruto.split(" "):
        if not palavra:
            continue
        celulas = _largura_texto(palavra)
        separador = 1 if atual.strip(" │") else 0
        if largura_atual + separador + celulas <= limite:
            atual += (" " if separador else "") + palavra
            largura_atual += separador + celulas
            continue
        if separador:
            _fechar()
        # Palavra que sozinha não cabe: parte por células, sem
        # começar linha com combinante nem estourar com CJK.
        resto = palavra
        while resto:
            disponivel = limite - largura_atual
            corte = 0
            usadas = 0
            for unidade in re.finditer(r"\x1b\[[0-9;]*m|.", resto, re.DOTALL):
                trecho = unidade.group(0)
                if trecho.startswith("\x1b["):
                    corte = unidade.end()
                    continue
                largura_c = _celulas(trecho)
                if largura_c == 1 and resto[unidade.end() : unidade.end() + 1] == "\ufe0f":
                    largura_c = 2  # apresentação emoji (devin PR #46)
                if usadas + largura_c > disponivel and usadas:
                    break
                if not usadas and largura_c == 0 and linhas:
                    # Combinante/ZWJ cola no fim da linha anterior.
                    linhas[-1] += trecho
                    corte = unidade.end()
                    continue
                usadas += largura_c
                corte = unidade.end()
                if usadas >= disponivel:
                    # Combinantes seguintes ainda colam nesta linha.
                    for seguinte in re.finditer(r"\x1b\[[0-9;]*m|.", resto[corte:], re.DOTALL):
                        if seguinte.group(0).startswith("\x1b[") or _celulas(seguinte.group(0)) == 0:
                            corte += len(seguinte.group(0))
                        else:
                            break
                    break
            atual += resto[:corte]
            largura_atual += usadas
            resto = resto[corte:]
            if resto:
                _fechar()
    if atual.strip(" │"):
        linhas.append(atual.rstrip())
    return linhas or [bruto]


def _apagar_bloco_transitorio() -> bool:
    """Apaga TODAS as linhas físicas da viva, sem avançar.

    O cursor termina na primeira linha da viva: a permanente
    que vem em seguida nasce nessa mesma linha (``Capa salva``
    no lugar de ``Capa: Apple``, ``Concluído`` no lugar da
    etapa), sem pular linha nem somar branco dentro do bloco.
    Sem bloco, nada escreve.
    """
    global _TRANSITORIA_LINHAS
    with _TRAVA_TERMINAL:
        quantidade, _TRANSITORIA_LINHAS = _TRANSITORIA_LINHAS, 0
        if quantidade <= 0:
            return False
        try:
            partes = ["\r\033[K"]
            for _ in range(quantidade - 1):
                partes.append("\033[A\r\033[K")
            sys.stderr.write("".join(partes))
            sys.stderr.flush()
        except Exception:
            pass
        return True


def _marcar_separador() -> None:
    """Bloco fechado: próximo bloco/viva ganha um branco antes."""
    global _SEPARADOR_PENDENTE, _TRANSITORIA_SEPARADA, _bloco_emitido
    with _TRAVA_TERMINAL:
        _SEPARADOR_PENDENTE = True
        _TRANSITORIA_SEPARADA = False
        _bloco_emitido = True


def _escrever_bloco_transitorio(texto: str) -> None:
    """Substitui a viva única no mesmo lugar, sem branco próprio.

    Etapa e demora escrevem aqui: quem chega depois sobrescreve
    a viva inteira, nunca soma uma segunda embaixo. O branco
    antes dela só existe quando o bloco anterior fechou
    (``_SEPARADOR_PENDENTE``: painel/bloco concluído) e é emitido
    uma vez, antes da primeira viva; dentro de Baixando/
    Concluído a viva cola na linha anterior do bloco.
    """
    global _TRANSITORIA_LINHAS, _SEPARADOR_PENDENTE, _TRANSITORIA_SEPARADA
    linhas = _quebrar_viva(str(texto or "").lstrip("\n"), _largura_terminal())
    if not linhas:
        return
    with _TRAVA_TERMINAL:
        substituindo = _apagar_bloco_transitorio()
        separador = ""
        if not substituindo and _SEPARADOR_PENDENTE:
            separador = "\n"  # respiro entre blocos, uma vez só
            _TRANSITORIA_SEPARADA = True
        _SEPARADOR_PENDENTE = False
        try:
            prefixo = "" if substituindo else "\r\033[K"
            sys.stderr.write(separador + prefixo + "\r\n".join(linhas))
            sys.stderr.flush()
            _TRANSITORIA_LINHAS = len(linhas)
        except Exception:
            _TRANSITORIA_LINHAS = 0


def _sumir_bloco_transitorio() -> bool:
    """Viva terminou sem permanente: some sem pular linha.

    O cursor fica na linha dela: a próxima viva volta no mesmo
    lugar e a próxima permanente nasce nessa linha. Se já havia
    respiro acima (``_TRANSITORIA_SEPARADA``), ele continua sendo
    o único branco entre os blocos.
    """
    with _TRAVA_TERMINAL:
        return _apagar_bloco_transitorio()


def _limpar_linha_transitoria() -> bool:
    """Apaga a viva antes de permanente, na mesma linha dela.

    Devolve se já há um branco antes da permanente (respiro
    emitido agora ou acima da viva que sumiu): quem imprime
    painel/bloco com lead próprio não soma outro. Sem viva e
    com separador pendente, emite o respiro entre blocos aqui.
    Dentro do bloco (Baixando -> Concluído) não há branco.
    Com a barra dona, não apaga a barra: quem imprime
    permanente suspende/retoma (_linha/_aviso/hook).
    """
    global _SEPARADOR_PENDENTE, _TRANSITORIA_SEPARADA
    if not _terminal_vivo() or _dono_stderr() == "barra":
        return False
    with _TRAVA_TERMINAL:
        if _LINHA_ETAPAS_ATUAL is not None:
            _LINHA_ETAPAS_ATUAL.marcar_apagada()
        _liberar_dono_stderr("demora")
        branco_antes = _TRANSITORIA_SEPARADA
        if _TRANSITORIA_LINHAS > 0:
            _apagar_bloco_transitorio()
        elif _SEPARADOR_PENDENTE:
            try:
                sys.stderr.write("\n")
                sys.stderr.flush()
            except Exception:
                pass
            branco_antes = True
        _SEPARADOR_PENDENTE = False
        _TRANSITORIA_SEPARADA = False
        try:
            # Zera o relógio/estado do vigia do núcleo p/ a espera
            # redesenhar já embaixo da permanente. O escritor da
            # demora reconhece o apagar do núcleo e ignora aqui
            # (dono já liberado, bloco já apagado): sem recursão
            # nem linhas em branco repetidas (foto 2027-01-01).
            from ultra_core import demora as _demora

            _limpar = getattr(_demora, "limpar_linha_viva", None)
            if _limpar is not None:
                _limpar()
        except Exception:
            pass
        return branco_antes


def _antes_linha_permanente(
    com_respiro: bool, *, bloco: bool = False
) -> tuple[Callable[[], None], bool] | None:
    """Hook das superfícies ``emitir*``: viva vira permanente.

    ``com_respiro`` = bloco que normalmente põe um branco antes
    (retroativos/apresentação). Com viva na tela, a permanente
    nasce na linha dela e o respiro é suprimido (o branco entre
    blocos já está acima da viva, se havia); sem viva, o respiro
    sai uma vez. Devolve ``(repor, respiro)``: ``repor`` roda
    depois da permanente -- bloco fechado marca separador e a
    viva volta embaixo com um branco; linha solta não separa e
    a viva volta colada, dentro do bloco corrente.
    """
    global _SEPARADOR_PENDENTE, _TRANSITORIA_SEPARADA
    if not _terminal_vivo():
        return None
    with _TRAVA_TERMINAL:
        barra = _DONO_STDERR["barra"] if _DONO_STDERR["nome"] == "barra" else None
        if barra is not None:
            barra.suspender()

            def _retomar_barra() -> None:
                with _TRAVA_TERMINAL:
                    if bloco:
                        _marcar_separador()
                    barra.retomar()

            return _retomar_barra, False
        tinha_viva = _TRANSITORIA_LINHAS > 0
        separada = _TRANSITORIA_SEPARADA
        pendente = _SEPARADOR_PENDENTE
        if _LINHA_ETAPAS_ATUAL is not None:
            _LINHA_ETAPAS_ATUAL.marcar_apagada()
        _liberar_dono_stderr("demora")
        if tinha_viva:
            _apagar_bloco_transitorio()
            respiro = False  # permanente na linha da viva
        elif separada:
            respiro = False  # branco entre blocos já está acima
        elif com_respiro:
            respiro = True  # bloco novo: um branco antes, uma vez
        elif pendente:
            try:
                sys.stderr.write("\n")
                sys.stderr.flush()
            except Exception:
                pass
            respiro = False
        else:
            respiro = False
        _SEPARADOR_PENDENTE = False
        _TRANSITORIA_SEPARADA = False
        try:
            from ultra_core import demora as _demora

            _limpar = getattr(_demora, "limpar_linha_viva", None)
            if _limpar is not None:
                _limpar()
        except Exception:
            pass

        def _repor() -> None:
            with _TRAVA_TERMINAL:
                if bloco:
                    _marcar_separador()
                _repor_viva_ou_demora()

        return _repor, respiro


# As superfícies permanentes da UI (emitir/emitir_linha/
# emitir_aviso e os blocos retroativos) passam por este hook:
# nenhuma permanente nasce colada na viva nem a deixa órfã
# virando linha repetida em cima do conteúdo seguinte.
definir_antes_permanente(_antes_linha_permanente)


def _escrever_linha_transitoria(texto: str) -> None:
    """Viva única: sobrescreve tudo no mesmo lugar, flush."""
    if not _terminal_vivo() or _dono_stderr() == "barra":
        return
    with _TRAVA_TERMINAL:
        _escrever_bloco_transitorio(texto)


class _BarraSequencial:
    """Barra tqdm do sequencial em linha própria, viva embaixo.

    Sequencial (1 worker) não é modo básico: ``⬇️: 46%|████▌ |``
    ``12,3M/26,7M [00:08<00:09]`` redesenhando no lugar desde a
    largada da faixa (antes do primeiro byte: existente/capa/letra
    em pré-busca não ficam mudos), fechando sem deixar linha
    (``leave=False``) antes da árvore. A etapa (capa/letra/áudio,
    provedor, tempo, stall/retry) vai na linha viva logo abaixo
    da barra, dentro do bloco da faixa (respiro só entre blocos)
    -- não no postfix, que o tqdm cortava na tela de
    40 colunas do iPhone (``Let`` no lugar de ``Letra
    Musixmatch 6s de 15s``). O paralelo não tem barra: a mesma
    viva agregada fica no fim, abaixo das prontas. Redesenho da
    barra no máximo 10x/s, igual ao qobuz; o fechamento sempre
    descarrega o total. Falha da barra nunca derruba o download.

    Invariante do cursor: com a barra ativa o cursor mora na
    linha da barra; desenhar a viva desce, escreve as linhas
    físicas e sobe de volta; apagar a viva desce apagando cada
    uma e sobe. Permanente suspende (apaga viva+barra) e retoma
    (barra+viva embaixo). Ao fechar, devolve o bloco à viva de
    etapas/vigia. Retry que recomeça do zero usa ``reset`` do
    tqdm (n/last_print/relógio zerados): só baixar ``n`` na mão
    congelava a barra (taxa/ETA negativos) e o ``_ultimo_byte``
    velho mantinha "sem dados" falso.
    """

    def __init__(self, fabrica: Callable[..., Any] | None = None) -> None:
        self._fabrica = fabrica
        self._barra: Any = None
        self._indice: int | None = None
        self._pendente = 0
        self._ultimo_desenho = 0.0
        self._ultimo_byte: float | None = None
        self._viva_texto = ""
        self._viva_linhas = 0
        self._suspensa = False
        self._falhou = False

    @property
    def falhou(self) -> bool:
        return self._falhou

    @property
    def ativa(self) -> bool:
        return self._barra is not None

    @property
    def indice(self) -> int | None:
        return self._indice

    def iniciar(self, indice: int) -> None:
        """Barra desde a largada, antes de qualquer byte chegar."""
        with _TRAVA_TERMINAL:
            if self._falhou:
                return  # viva de etapas assume; não tenta tqdm de novo
            try:
                if self._barra is not None and self._indice != indice:
                    # Troca de faixa: a barra nova nasce já; redesenhar
                    # a demora aqui a deixaria órfã sob a barra nova.
                    self.fechar(redesenhar=False)
                if self._barra is None:
                    self._criar(indice)
                    barra: Any = self._barra
                    if barra is not None and hasattr(barra, "refresh"):
                        barra.refresh()
                    self._desenhar_viva()
            except Exception:
                self._falhou = True
                self.fechar()

    def definir_etapa(self, texto: str) -> None:
        """Texto da viva abaixo da barra (etapa/provedor/tempo)."""
        with _TRAVA_TERMINAL:
            if texto == self._viva_texto:
                return
            self._viva_texto = texto
            if self._barra is not None and not self._suspensa:
                self._apagar_viva()
                self._desenhar_viva()

    def _apagar_viva(self) -> None:
        """Apaga as linhas da viva abaixo; cursor volta à barra."""
        if self._viva_linhas <= 0:
            return
        quantidade, self._viva_linhas = self._viva_linhas, 0
        try:
            partes = []
            for _ in range(quantidade):
                partes.append("\r\n\r\033[K")
            partes.append(f"\033[{quantidade}A\r")
            sys.stderr.write("".join(partes))
            sys.stderr.flush()
        except Exception:
            pass

    def _desenhar_viva(self) -> None:
        """Escreve a viva abaixo da barra; cursor volta à barra."""
        if self._barra is None or self._suspensa or not self._viva_texto:
            return
        linhas = _quebrar_viva(self._viva_texto, _largura_terminal())
        if not linhas:
            return
        try:
            sys.stderr.write("\r\n" + "\r\n".join(linhas) + f"\033[{len(linhas)}A\r")
            sys.stderr.flush()
            self._viva_linhas = len(linhas)
        except Exception:
            self._viva_linhas = 0

    def _criar(self, indice: int) -> None:
        if self._fabrica is None:
            from tqdm import tqdm

            self._fabrica = tqdm
        self._barra = self._fabrica(
            disable=False,
            total=0,
            unit="iB",
            unit_scale=True,
            unit_divisor=1024,
            desc="  ⬇️",
            bar_format=("{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]"),
            dynamic_ncols=True,
            leave=False,
        )
        self._indice = indice
        self._pendente = 0
        self._ultimo_desenho = 0.0
        self._ultimo_byte = time.monotonic()
        self._viva_linhas = 0
        self._suspensa = False
        _definir_dono_stderr("barra", self)

    def _descarregar(self) -> None:
        if self._barra is None:
            return
        if self._pendente:
            self._apagar_viva()
            self._barra.update(self._pendente)
            self._pendente = 0
            self._desenhar_viva()
        self._ultimo_desenho = time.monotonic()

    def atualizar(self, indice: int, prog: ProgressoTransferencia) -> None:
        with _TRAVA_TERMINAL:
            if self._falhou:
                return
            try:
                if self._barra is not None and self._indice != indice:
                    self.fechar(redesenhar=False)
                if self._barra is None:
                    if prog.estado == "concluido":
                        return
                    self._criar(indice)
                barra = self._barra
                if prog.total is not None and barra.total != prog.total:
                    barra.total = prog.total
                efetivo = int(barra.n) + self._pendente
                delta = prog.baixados - efetivo
                if delta > 0:
                    self._pendente += delta
                    self._ultimo_byte = time.monotonic()
                elif delta < 0:
                    # Retry recomeçou do zero: reset de verdade
                    # (n, last_print_n e relógio do tqdm), pendente
                    # descartado e _ultimo_byte renovado -- baixar
                    # só o n congelava taxa/ETA e o postfix.
                    self._pendente = 0
                    self._apagar_viva()
                    if hasattr(barra, "reset"):
                        barra.reset(total=prog.total)
                    else:
                        barra.n = 0
                        if hasattr(barra, "last_print_n"):
                            barra.last_print_n = 0
                    if prog.baixados:
                        self._pendente = prog.baixados
                    self._ultimo_byte = time.monotonic()
                    self._ultimo_desenho = 0.0
                    if hasattr(barra, "refresh"):
                        barra.refresh()
                    self._desenhar_viva()
                if prog.estado == "aguardando":
                    self._descarregar()
                elif prog.estado == "concluido":
                    self.fechar()
                else:
                    agora = time.monotonic()
                    if agora - self._ultimo_desenho >= 0.1 or (
                        prog.total is not None and prog.baixados >= prog.total
                    ):
                        self._descarregar()
            except Exception:
                self._falhou = True
                self.fechar()

    def vigiar_sem_dados(self) -> None:
        """Tick do stall: pendente do restart não fica no throttle.

        O ``sem dados há Xs``/``sem resposta`` vai na viva do
        áudio (``_LinhaVivaEtapas.atualizar_audio`` + tick do
        plano redesenha o tempo), não no postfix cortado.
        """
        with _TRAVA_TERMINAL:
            if self._barra is None or self._ultimo_byte is None:
                return
            if self._pendente and time.monotonic() - self._ultimo_desenho >= 0.1:
                try:
                    self._descarregar()
                except Exception:
                    self.fechar()

    def suspender(self) -> None:
        """Apaga viva+barra p/ linha permanente sair limpa."""
        with _TRAVA_TERMINAL:
            self._apagar_viva()
            self._suspensa = True
            if self._barra is not None and hasattr(self._barra, "clear"):
                try:
                    self._barra.clear()
                except Exception:
                    pass

    def retomar(self) -> None:
        """Redesenha barra+viva abaixo da linha permanente."""
        with _TRAVA_TERMINAL:
            self._suspensa = False
            if self._barra is not None and hasattr(self._barra, "refresh"):
                try:
                    self._barra.refresh()
                except Exception:
                    pass
            self._desenhar_viva()

    def fechar(self, *, redesenhar: bool = True) -> None:
        """Fecha a barra e devolve o bloco à etapa/demora.

        ``redesenhar=False`` quando quem chama já vai imprimir a
        permanente ou nascer outra barra: desenhar a viva só p/
        apagar em seguida é o salto/flicker da foto.
        """
        with _TRAVA_TERMINAL:
            barra, self._barra = self._barra, None
            self._indice = None
            self._suspensa = False
            if barra is None:
                self._viva_linhas = 0
                return
            self._apagar_viva()
            try:
                if self._pendente:
                    barra.update(self._pendente)
                    self._pendente = 0
                barra.close()
            except Exception:
                pass
            # Devolve o bloco à viva de etapas/vigia: etapa ainda
            # ativa redesenha já no lugar da barra, sem esperar o
            # tick; sem etapa devida, a demora assume a mesma
            # linha única, dentro do bloco da faixa.
            _liberar_dono_stderr("barra")
            if redesenhar:
                _repor_viva_ou_demora()


@dataclass
class _EtapaViva:
    indice: int
    titulo: str
    etapa: str = "Letra"
    provedor: str = ""
    inicio_etapa: float = 0.0
    inicio_fonte: float = 0.0
    teto_fonte: float = 0.0
    timeout_provedor: str = ""
    timeout_teto: float = 0.0
    timeout_ate: float = 0.0
    encerrada: bool = False  # busca terminou: só timeout nomeado fica
    # Áudio: progresso real p/ %/stall/motivo na viva.
    baixados: int = 0
    total_bytes: int | None = None
    ultimo_byte: float = 0.0
    motivo: str = ""
    tentativa: int = 1
    total_tentativas: int = 1


@dataclass
class _LinhaVivaEtapas:
    """Linha viva transitória única das etapas do lote, após 5 s.

    Organização do qobuz: espera curta não polui a tela; a
    partir de 5 s, só esta transitória (capa/letra/áudio
    nomeados, provedor e tempo, spinner ASCII, flush)
    atualizando -- travamento nunca fica sem etapa/motivo. Só
    sai substituída pela próxima linha permanente; se a etapa
    continua, ela volta embaixo (pronta acima, viva embaixo) e a
    próxima etapa/faixa já entra com a viva. Sem resposta há
    ~18s ganha ``· sem resposta``; timeout de fonte (15s/fonte,
    45s/faixa na letra, Google Tradutor nomeado) mostra
    ``· trocando de provedor`` por 3s, sem spam permanente. No
    paralelo é uma só p/ o lote (a etapa mais antiga/travada +
    ``N esperas``); no sequencial a mesma viva vai abaixo da
    barra do áudio. Pré-busca de faixa futura não rouba a tela
    da faixa corrente no sequencial (``indice_atual``). Em tela
    estreita desce pela guia vertical sem cortar nada
    Em tela estreita desce pela guia vertical sem cortar nada
    (``_quebrar_viva``) e a substituição apaga todas as linhas.
    Sem índice/título duplicados: a largada/bloco já identificaram
    a faixa; no paralelo só ``N esperas`` marca a ambiguidade.
    """

    total: int
    sequencial: bool = False
    accent_escape: str = ""
    # Limiar desta instância; ``None`` usa o ``LIMIAR_S`` da classe
    # (testes do desenho exercitam com 0 sem patch global, que o
    # reload do módulo nos testes de tags vazava entre classes).
    limiar_s: float | None = None
    ao_repor: Callable[[], None] | None = None
    # Compatível: o respiro antes da viva da capa é o separador
    # do painel (entre blocos), não um branco próprio da viva.
    respiro_capa: bool = False
    # Com a barra do tqdm o áudio não tem viva: barra parada já diz.
    ocultar_audio: bool = False
    _itens: dict[tuple[int, str], _EtapaViva] = field(default_factory=dict)
    _visivel: bool = False
    _ultimo_texto: str = ""
    # Encerrada no fecho do plano: relógio/tick tardio de plano
    # anterior nunca redesenha por cima da tela seguinte (CI
    # Windows 3.10: ``Capa: Deezer · 23s`` vazou p/ o teste
    # seguinte). ``marcar_apagada`` é transitório; ``apagar`` é final.
    _encerrada: bool = False

    LIMIAR_S = 5.0  # demora real aparece; espera curta não polui
    TIMEOUT_VISIVEL_S = 3.0
    SEM_RESPOSTA_S = 18.0

    def _item(self, indice: int, titulo: str, etapa: str, agora: float) -> _EtapaViva:
        chave = (indice, etapa)
        item = self._itens.get(chave)
        if item is None:
            item = _EtapaViva(
                indice=indice, titulo=titulo, etapa=etapa, inicio_etapa=agora, inicio_fonte=agora
            )
            self._itens[chave] = item
        elif titulo:
            item.titulo = titulo
        return item

    def registrar(
        self,
        indice: int,
        titulo: str,
        etapa: str,
        *,
        provedor: str = "",
        teto: float = 0.0,
        agora: float | None = None,
        motivo: str = "",
    ) -> None:
        """Abre etapa nomeada (Capa/Letra/Áudio/Tags/Pausa); visível após o limiar."""
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            novo = (indice, etapa) not in self._itens
            item = self._item(indice, titulo, etapa, momento)
            item.encerrada = False
            if provedor and item.provedor != provedor:
                item.provedor = provedor
                if not novo:
                    item.inicio_fonte = momento
            if teto:
                item.teto_fonte = max(0.0, float(teto))
            if motivo:
                item.motivo = motivo
            if etapa == "Áudio" and not item.ultimo_byte:
                item.ultimo_byte = momento

    def provedor(
        self, indice: int, titulo: str, provedor: str, teto: float, *, agora: float | None = None
    ) -> None:
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            item = self._item(indice, titulo, "Letra", momento)
            if item.provedor != provedor or not item.inicio_fonte:
                item.inicio_fonte = momento
            item.provedor = provedor
            item.encerrada = False
            item.teto_fonte = max(0.0, float(teto or 0.0))

    def timeout(
        self, indice: int, titulo: str, provedor: str, teto: float, *, agora: float | None = None
    ) -> None:
        """Timeout nomeado: ``trocando de provedor`` por 3s na viva."""
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            item = self._item(indice, titulo, "Letra", momento)
            item.timeout_provedor = provedor
            item.timeout_teto = max(0.0, float(teto or 0.0))
            item.timeout_ate = momento + self.TIMEOUT_VISIVEL_S
            if item.provedor == provedor:
                item.provedor = ""

    def atualizar_audio(self, indice: int, titulo: str, prog: Any, *, agora: float | None = None) -> None:
        """Progresso do áudio na viva: %, motivo/retry e stall."""
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            item = self._item(indice, titulo, "Áudio", momento)
            item.provedor = item.provedor or "Deezer"
            item.encerrada = False
            if prog.baixados > item.baixados:
                item.ultimo_byte = momento
            elif not item.ultimo_byte:
                item.ultimo_byte = momento
            item.baixados = max(0, int(prog.baixados or 0))
            item.total_bytes = prog.total
            item.motivo = str(prog.motivo or "") if prog.estado == "aguardando" else ""
            item.tentativa = int(prog.tentativa or 1)
            item.total_tentativas = int(prog.total_tentativas or 1)

    def encerrar_fonte(self, indice: int) -> None:
        """Busca de letra terminou: espera some, timeout fica 3s."""
        with _TRAVA_TERMINAL:
            item = self._itens.get((indice, "Letra"))
            if item is None:
                return
            item.provedor = ""
            item.encerrada = True

    def encerrar_etapa(self, indice: int, etapa: str) -> None:
        with _TRAVA_TERMINAL:
            self._itens.pop((indice, etapa), None)

    def limpar(self, indice: int) -> None:
        with _TRAVA_TERMINAL:
            for chave in [c for c in self._itens if c[0] == indice]:
                del self._itens[chave]

    def limpar_tudo(self) -> None:
        with _TRAVA_TERMINAL:
            self._itens.clear()

    def _devidos(self, agora: float, indice_atual: int | None) -> list[_EtapaViva]:
        devidos = []
        for item in self._itens.values():
            if self.sequencial and indice_atual is not None and item.indice != indice_atual:
                continue
            limiar = self.LIMIAR_S if self.limiar_s is None else self.limiar_s
            if self.ocultar_audio and item.etapa == "Áudio":
                continue
            # Só demora evidente: retry/espera com causa e timeout
            # nomeado aparecem na hora; o resto, após o limiar.
            espera = item.motivo not in ("", "resolvendo stream") and (
                item.motivo != "conectando" or item.tentativa > 1
            )
            if not espera and agora >= item.timeout_ate and agora - item.inicio_etapa < limiar:
                continue
            if agora < item.timeout_ate or not item.encerrada:
                devidos.append(item)
        # Quem manda na viva agregada: timeout trocando de
        # provedor, depois a etapa travada (sem resposta), depois
        # espera externa (letra/capa) mais antiga; áudio fluindo
        # só aparece se nada está esperando -- senão o provedor
        # da letra nunca apareceria atrás do Áudio da largada.
        prioridade = {"Letra": 0, "Capa": 0, "Tags": 1, "Áudio": 2, "Pausa": 3}
        devidos.sort(
            key=lambda i: (
                agora >= i.timeout_ate,
                not self._sem_resposta(i, agora),
                prioridade.get(i.etapa, 1),
                i.inicio_etapa,
                i.indice,
                i.etapa,
            )
        )
        return devidos

    def _sem_resposta(self, item: _EtapaViva, agora: float) -> bool:
        if item.motivo:
            return False
        referencia = (
            item.ultimo_byte
            if item.etapa == "Áudio" and item.ultimo_byte
            else (item.inicio_fonte or item.inicio_etapa)
        )
        return agora - referencia >= self.SEM_RESPOSTA_S

    def _trecho(self, item: _EtapaViva, agora: float) -> str:
        if agora < item.timeout_ate and item.timeout_provedor:
            tempo = f"{item.timeout_teto:g}s de {item.timeout_teto:g}s · " if item.timeout_teto else ""
            return f"{item.timeout_provedor} · {tempo}trocando de provedor"
        decorrido = int(max(0.0, agora - (item.inicio_fonte or item.inicio_etapa)))
        partes: list[str] = []
        if item.provedor:
            partes.append(item.provedor)
        if item.etapa == "Áudio" and item.total_bytes:
            partes.append(f"{min(100, item.baixados * 100 // item.total_bytes)}%")
        partes.append(f"{decorrido}s de {item.teto_fonte:g}s" if item.teto_fonte else f"{decorrido}s")
        if item.motivo:
            partes.append(item.motivo)
            if item.tentativa > 1:
                partes.append(f"tentativa {item.tentativa}/{item.total_tentativas}")
        # Sem resposta: fonte/etapa muda há ~18s (áudio conta do
        # último byte; bytes fluindo não é demora).
        referencia = (
            item.ultimo_byte
            if item.etapa == "Áudio" and item.ultimo_byte
            else (item.inicio_fonte or item.inicio_etapa)
        )
        sem = agora - referencia
        if item.etapa == "Áudio" and not item.motivo and 5 <= sem < self.SEM_RESPOSTA_S:
            partes.append(f"sem dados há {int(sem)}s")
        if self._sem_resposta(item, agora):
            partes.append("sem resposta")
        return " · ".join(partes)

    def texto(self, *, agora: float | None = None, indice_atual: int | None = None) -> str:
        """Viva completa ou ``""`` (sem etapa em curso, nada aparece)."""
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            devidos = self._devidos(momento, indice_atual)
            if not devidos:
                return ""
            item = devidos[0]
            rotulo = f"[{_spinner(momento)}] {item.etapa}:"
            if self.accent_escape:
                rotulo = f"{self.accent_escape}{rotulo}\033[0m"
            # Sem índice/título: a largada/bloco já identificaram
            # (``[01/14] Baixando: Título``); a viva é só
            # etapa/provedor/tempo/sem resposta. No paralelo, o
            # mínimo p/ ambiguidade é a contagem de esperas.
            partes = [f"{rotulo} {self._trecho(item, momento)}"]
            faixas_esperando = len({i.indice for i in devidos})
            if faixas_esperando > 1:
                partes.append(f"{faixas_esperando} esperas")
            # Respiro é entre blocos/painel, nunca dentro do
            # texto da viva: ela ocupa uma linha comum do bloco.
            return " · ".join(partes)

    def postfix(self, indice: int | None, *, agora: float | None = None) -> str:
        """Etapa curta da faixa (compatível; a tela usa ``texto``)."""
        if indice is None:
            return ""
        with _TRAVA_TERMINAL:
            momento = time.monotonic() if agora is None else agora
            devidos = [i for i in self._devidos(momento, indice) if i.indice == indice]
            if not devidos:
                return ""
            item = devidos[0]
            trecho = self._trecho(item, momento).replace(" · ", " ")
            return f"{item.etapa} {trecho}"

    def desenhar(self, *, agora: float | None = None, indice_atual: int | None = None) -> None:
        """Substitui o bloco único; sem etapa, entrega p/ a demora.

        Atualizar é no mesmo lugar: nada de a viva subir/descer
        uma linha entre o primeiro desenho e os ticks seguintes.
        Ao encerrar, a demora devida sobrescreve a mesma linha;
        sem demora, ela some sem pular linha e a permanente
        seguinte nasce ali.
        """
        if self._encerrada or _dono_stderr() == "barra":
            return
        texto = self.texto(agora=agora, indice_atual=indice_atual)
        with _TRAVA_TERMINAL:
            if not texto:
                if self._visivel:
                    self.marcar_apagada()
                    _tick_vigia_demora()
                    if _dono_stderr() != "demora":
                        _sumir_bloco_transitorio()
                return
            if texto == self._ultimo_texto and self._visivel and _dono_stderr() == "etapa":
                return
            _definir_dono_stderr("etapa")
            self._ultimo_texto = texto
            self._visivel = True
            _escrever_linha_transitoria(texto)

    def repor(self) -> None:
        """Volta embaixo da permanente se a etapa continua."""
        with _TRAVA_TERMINAL:
            if self._encerrada or self._visivel or not self._itens or self.ao_repor is None:
                return
            self.ao_repor()

    def marcar_apagada(self) -> None:
        """Permanente substituiu a viva: ela repõe embaixo dela."""
        with _TRAVA_TERMINAL:
            self._visivel = False
            self._ultimo_texto = ""
            _liberar_dono_stderr("etapa")

    def sumir(self) -> None:
        """Some sem encerrar: permanente nasce na linha dela.

        Diferente de ``apagar`` (fecho definitivo), a viva pode
        voltar depois -- ``Capa salva`` substitui ``Capa: Apple``
        e a etapa do áudio desenha de novo no bloco seguinte.
        """
        with _TRAVA_TERMINAL:
            if self._visivel:
                self.marcar_apagada()
                _sumir_bloco_transitorio()

    def apagar(self) -> None:
        """Fecho definitivo: some e nenhum tick tardio redesenha.

        Some sem pular linha: a permanente seguinte (resumo/
        capa) nasce na linha dela, com respiro só se o bloco
        anterior já tinha fechado.
        """
        with _TRAVA_TERMINAL:
            self._encerrada = True
            if self._visivel:
                self.marcar_apagada()
                _sumir_bloco_transitorio()


class _Parser(argparse.ArgumentParser):
    """Erro de uso no desenho único, igual qobuz/tidal, saída 2.

    Sem abreviação de flag: ``watch --limit`` não pode virar
    ``--limit-rate`` em silêncio.

    Uso curto com rótulo em accent, conclusão com símbolo, lista de
    comandos quebrada na largura estreita (não uma linha de centenas
    de colunas em inglês) e comando sugerido em accent.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        import textwrap

        from ultra_core.ui.apresentacao import colorir_rotulo

        ap = apresentacao()
        prog = self.prog.strip()
        if " " not in prog:
            uso = f"{prog} [FLAGS] COMANDO [ARGUMENTOS]..."
        else:
            # Uso curto do subcomando: o format_usage completo despeja
            # dezenas de flags numa linha só (ilegível no estreito).
            uso = f"{prog} [opções]"
        linhas = [_linha_texto(f"Uso: {uso}", largura=ap.largura), ""]
        escolha = re.search(r"^argument comando: invalid choice: '([^']*)' \(choose from (.+)\)$", message)
        if escolha:
            linhas += ap.conclusao(f"Comando desconhecido: '{escolha.group(1)}'.", status="erro")
            nomes: list[str] = []
            for acao in self._actions:
                if isinstance(acao, argparse._SubParsersAction):
                    nomes = [sub.dest for sub in acao._choices_actions]
            if nomes:
                linhas += ["", colorir_rotulo("Comandos:", ap.terminal)]
                for trecho in textwrap.wrap(
                    ", ".join(nomes), width=max(20, ap.largura - 2), break_on_hyphens=False
                ):
                    linhas.append(
                        "  "
                        + " ".join(
                            _comando_texto(nome.strip(",")) + ("," if nome.endswith(",") else "")
                            for nome in trecho.split(" ")
                        )
                    )
        else:
            texto = message
            texto = re.sub(r"^the following arguments are required: (.+)$", r"faltam argumentos: \1", texto)
            texto = re.sub(r"^unrecognized arguments: (.+)$", r"argumentos não reconhecidos: \1", texto)
            texto = re.sub(
                r"^argument (.+?): invalid (.+?) value: (.+)$", r"valor inválido para \1: \3", texto
            )
            texto = re.sub(
                r"^argument (.+?): invalid choice: '([^']*)' \(choose from (.+)\)$",
                r"valor inválido para \1: '\2' (use: \3)",
                texto,
            )
            texto = re.sub(r"^argument (.+?): expected one argument$", r"falta o valor de \1", texto)
            linhas += ap.conclusao(
                texto[:1].upper() + texto[1:] + ("" if texto.endswith(".") else "."),
                status="erro",
            )
        linhas += ["", *ap.comando_sugerido(f"{prog.split()[0]} --help", rotulo="Para ver a ajuda")]
        sys.stderr.write("\n".join(linhas) + "\n")
        raise SystemExit(2)


_AJUDA_NO_TAG: list[tuple[str, str]] = [
    ("no_album_artist_tag", "não adiciona a tag do artista do álbum"),
    ("no_album_title_tag", "não adiciona a tag de título do álbum"),
    ("no_track_artist_tag", "não adiciona a tag do artista da faixa"),
    ("no_track_title_tag", "não adiciona a tag de título da faixa"),
    ("no_release_date_tag", "não adiciona a tag da data de lançamento"),
    ("no_media_type_tag", "não adiciona a tag do tipo de mídia (media type)"),
    ("no_genre_tag", "não adiciona a tag do gênero"),
    ("no_replaygain_tag", "não adiciona tags de ReplayGain nos arquivos de áudio"),
    ("no_album_url_tag", "não adiciona a tag de URL do álbum do Deezer"),
    ("no_track_number_tag", "não adiciona o número da faixa"),
    ("no_track_total_tag", "não adiciona o total de faixas"),
    ("no_disc_number_tag", "não adiciona o número do disco"),
    ("no_disc_total_tag", "não adiciona o total de discos"),
    ("no_composer_tag", "não adiciona a tag do compositor"),
    ("no_conductor_tag", "não adiciona a tag do regente (música clássica)"),
    ("no_ensemble_tag", "não adiciona a tag do conjunto/orquestra/coro (música clássica)"),
    ("no_work_tag", "não adiciona a tag da obra (música clássica)"),
    ("no_credits_tag", "não adiciona as tags de créditos (produtor, mixagem, letrista...)"),
    ("no_release_type_tag", "não adiciona a tag RELEASETYPE (album, single, ep...)"),
    ("no_link_tags", "não grava links em tags próprias, só no COMMENT"),
    ("no_explicit_tag", "não adiciona a tag de conteúdo explícito"),
    ("no_copyright_tag", "não adiciona a tag de copyright"),
    ("no_label_tag", "não adiciona a tag da gravadora/selo"),
    ("no_upc_tag", "não adiciona a tag do UPC/código de barras"),
    ("no_isrc_tag", "não adiciona a tag do ISRC"),
]


def _data_lancamento(texto: str) -> str:
    """``--since``/``--before``: data real YYYY-MM-DD ou YYYY."""
    try:
        return settings_mod.validar_data_lancamento(texto, "data")
    except Exception as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _inteiro_nao_negativo(texto: str) -> int:
    try:
        valor = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"número inválido: {texto!r}") from None
    if valor < 0:
        raise argparse.ArgumentTypeError(f"precisa ser pelo menos 0 (recebido: {valor})")
    return valor


def _workers(texto: str) -> int:
    valor = _inteiro_positivo(texto)
    if valor > 16:
        raise argparse.ArgumentTypeError(f"max-workers precisa ser 1-16 (recebido: {valor})")
    return valor


def _float_positivo(texto: str) -> float:
    try:
        valor = float(texto.replace(",", "."))
    except ValueError:
        raise argparse.ArgumentTypeError(f"número inválido: {texto!r}") from None
    if valor <= 0:
        raise argparse.ArgumentTypeError(f"precisa ser maior que 0 (recebido: {valor:g})")
    return valor


def _float_nao_negativo(texto: str) -> float:
    try:
        valor = float(texto.replace(",", "."))
    except ValueError:
        raise argparse.ArgumentTypeError(f"número inválido: {texto!r}") from None
    if valor < 0:
        raise argparse.ArgumentTypeError(f"precisa ser pelo menos 0 (recebido: {valor:g})")
    return valor


def _porta(texto: str) -> int:
    valor = _inteiro_positivo(texto)
    if valor > 65535:
        raise argparse.ArgumentTypeError(f"porta precisa ser 1-65535 (recebido: {valor})")
    return valor


def _inteiro_positivo(texto: str) -> int:
    """``-n`` do lucky/``--every``: mínimo 1, senão erro de uso (2)."""
    try:
        valor = int(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(f"número inválido: {texto!r}") from None
    if valor < 1:
        raise argparse.ArgumentTypeError(f"precisa ser pelo menos 1 (recebido: {valor})")
    return valor


def _flags_atalho(p: argparse.ArgumentParser) -> None:
    """``--atalho`` igual aos irmãos: banner de 32 + resumo total."""
    p.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro, telas de 32)")
    p.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")


def _flags_globais(p: argparse.ArgumentParser, *, suprimir: bool = False) -> None:
    """Flags globais válidas antes e depois do comando, igual irmãos."""
    padrao = argparse.SUPPRESS if suprimir else None
    p.add_argument("-v", "--verbose", action="store_true", default=padrao, help="log detalhado")
    p.add_argument("--quiet", action="store_true", default=padrao, help="só avisos e erros")
    p.add_argument("--no-color", action="store_true", default=padrao, help="sem cor (equivale a NO_COLOR)")
    p.add_argument("--perfil", "--profile", default=padrao if suprimir else "", help="perfil de configuração")
    p.add_argument("--proxy", default=padrao, help="proxy http(s):// ou socks5://")
    p.add_argument(
        "--ui",
        choices=["auto", "compact", "comfortable", "cartao", "compacto", "tabela"],
        default=padrao,
        help="densidade visual: auto, compact ou comfortable",
    )
    p.add_argument(
        "--layout",
        "--interactive-layout",
        dest="interactive_layout",
        choices=["auto", "cartao", "compacto", "tabela"],
        default=padrao,
        help="layout do seletor: auto, cartao, compacto ou tabela",
    )
    p.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default=padrao,
        help="nível do log (sobrepõe -v/--quiet)",
    )


def _flags_download(p: argparse.ArgumentParser, *, ajuda_force: str = "") -> None:
    p.add_argument("-d", "--directory", default="", help="pasta de download")
    p.add_argument(
        "-q",
        "--quality",
        type=int,
        default=None,
        choices=[0, 1, 2, 3],
        help="qualidade: 0=MP3 128, 1=MP3 320, 2=FLAC, 3=Hi-Res até 24/192",
    )
    p.add_argument("--dry-run", action="store_true", help="simula sem baixar nem gravar")
    p.add_argument(
        "--force",
        action="store_true",
        help=ajuda_force or "rebaixa/sobrescreve pela config atual, sem prompt",
    )
    p.add_argument("--multi-tags", action="store_true", help="uma tag por valor (artista/gênero)")
    p.add_argument("--no-multi-tags", action="store_true", help="valores juntos, separados por vírgula")
    p.add_argument("--max-workers", type=_workers, default=None, help="faixas em paralelo (1-16)")
    p.add_argument("--concurrency", type=_workers, default=None, help="alias de --max-workers")
    # segment-workers/download-parts removidos na fatia 2: stream
    # completo é fronteira e a prévia é arquivo único (sem partes).
    p.add_argument(
        "--adaptive-workers",
        action="store_true",
        help="workers adaptativos ao tamanho do lote (teto: --max-workers)",
    )
    p.add_argument(
        "--no-pipeline",
        action="store_true",
        help="letra dentro do worker (padrão: estágio próprio após o download)",
    )
    p.add_argument("--check-storage", action="store_true", default=None, help="confere espaço livre antes")
    p.add_argument("--no-check-storage", action="store_true", help="não confere espaço livre")
    p.add_argument("--no-fallback", action="store_true", help="não aceitar qualidade menor")
    p.add_argument("--preview", action="store_true", help="baixar a prévia oficial de 30s")
    p.add_argument("--albums-only", action="store_true", help="só álbuns completos (recusa faixa avulsa)")
    p.add_argument("--no-m3u", action="store_true", help="não gera o .m3u da playlist")
    p.add_argument("--no-db", action="store_true", help="não grava no índice local")
    p.add_argument("--playlist-as-albums", action="store_true", help="playlist baixada como álbuns")
    p.add_argument("-ff", "--folder-format", default="", metavar="PADRÃO", help="formato da pasta")
    p.add_argument("-tf", "--track-format", default="", metavar="PADRÃO", help="formato do nome da faixa")
    p.add_argument("--no-lyrics", action="store_true", help="sem letras nesta rodada")
    p.add_argument("--no-lrc-files", action="store_true", help="sem arquivo .lrc ao lado do áudio")
    p.add_argument(
        "--lyrics-format", choices=["lrc", "ttml", "ambos"], default="", help="formato da letra (padrão: lrc)"
    )
    p.add_argument(
        "--lyrics-location",
        choices=["embutida", "arquivo", "ambos"],
        default="",
        help="local da letra (padrão: embutida)",
    )
    p.add_argument("--lyrics-word-sync", action="store_true", help="sincronia por palavra, quando houver")
    p.add_argument(
        "--lyrics-translation-layout",
        choices=["juntas", "separadas"],
        default="",
        help="tradução juntas (padrão) ou separadas em LYRICS-<LANG>",
    )
    p.add_argument(
        "--lyrics-separate-translation",
        action="store_true",
        help="legado de separadas (opt-in, players não leem)",
    )
    p.add_argument(
        "--no-lyrics-separate-translation",
        action="store_true",
        help="legado de juntas (padrão)",
    )
    p.add_argument(
        "--lyrics-auto-translation", action="store_true", help="tradução automática (Google) se faltar humana"
    )
    p.add_argument(
        "--no-lyrics-auto-translation",
        action="store_true",
        help="desliga a tradução automática só nesta rodada",
    )
    p.add_argument(
        "--lyrics-provider",
        action="append",
        default=[],
        metavar="NOME",
        help="só este provedor de letra (repita p/ vários)",
    )
    p.add_argument("--og-cover", action="store_true", default=None, help="capa original em tamanho máximo")
    p.add_argument("--no-og-cover", action="store_true", help="capa em tamanho reduzido")
    p.add_argument(
        "--cover-priority",
        default="",
        metavar="FONTES",
        help="ordem das fontes de capa (padrão: apple,deezer)",
    )
    p.add_argument("--no-cover", action="store_true", help="não salva o cover.jpg")
    p.add_argument("--limit-rate", default="", help="limite de taxa da prévia/capa (ex.: 500K, 5M)")
    p.add_argument(
        "--delay", type=_float_nao_negativo, default=None, help="pausa em segundos antes de cada faixa"
    )
    p.add_argument("--events", default="", help="arquivo NDJSON de eventos")
    p.add_argument("--on-complete", default="", help="comando ao concluir cada lançamento (DEEZER_DL_*)")
    p.add_argument("--on-error", default="", help="comando quando um lançamento termina incompleto")
    p.add_argument("--on-finish", default="", help="comando uma vez, no fim da sessão")
    p.add_argument("--webhook", default="", metavar="URL", help="POST JSON dos eventos para esta URL")
    p.add_argument("--ntfy", default="", metavar="TOPICO_OU_URL", help="notifica no ntfy ao fim da sessão")
    p.add_argument(
        "--rescan",
        default="",
        metavar="SERVIDORES",
        help="reescaneia a biblioteca: navidrome/subsonic/plex/jellyfin",
    )
    p.add_argument(
        "-b",
        "--blacklist",
        default="",
        metavar="ARQUIVO",
        help="arquivo com palavras-chave para ignorar (blacklist)",
    )
    p.add_argument(
        "--verify-download",
        action="store_true",
        help="decodifica cada faixa com ffmpeg após baixar (detecta corrupção real)",
    )
    p.add_argument("-e", "--embed-art", action="store_true", help="embute a capa no arquivo de áudio")
    p.add_argument("--no-embed-art", action="store_true", help="não embute a capa (cover.jpg continua)")
    p.add_argument(
        "--embedded-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default="",
        help="tamanho da capa embutida (padrão: org)",
    )
    p.add_argument(
        "--saved-art-size",
        choices=["50", "100", "150", "300", "600", "max", "org"],
        default="",
        help="tamanho do cover.jpg salvo (padrão: org)",
    )
    p.add_argument(
        "-fbff",
        "--fallback-folder-format",
        default="",
        metavar="PADRÃO",
        help="formato de pasta reserva quando --folder-format falha",
    )
    p.add_argument(
        "--playlist-folder-format",
        default="",
        metavar="PADRÃO",
        help="formato da pasta de playlist (playlist_folder no config.ini)",
    )
    p.add_argument("--multiple-disc-prefix", default="", metavar="PADRÃO", help="prefixo da pasta de disco")
    p.add_argument("--multiple-disc-one-dir", action="store_true", help="discos na mesma pasta")
    p.add_argument(
        "--multiple-disc-track-format", default="", metavar="PADRÃO", help="formato da faixa em vários discos"
    )
    p.add_argument(
        "--only-synced-lyrics",
        action="store_true",
        help="só letra sincronizada (regra absoluta)",
    )
    p.add_argument(
        "--no-only-synced-lyrics",
        action="store_true",
        help="legado sem efeito: só letra sincronizada (regra absoluta)",
    )
    p.add_argument(
        "--no-embed-lyrics",
        action="store_true",
        help="não embute a letra (só .lrc/.ttml)",
    )
    p.add_argument(
        "--ffmpeg-location",
        default="",
        metavar="PASTA_OU_ARQUIVO",
        help="pasta ou arquivo do ffmpeg (também ffmpeg_location no config.ini)",
    )
    p.add_argument("--no-progress", action="store_true", help="sem linhas de progresso (progress_bar=false)")
    p.add_argument(
        "--progress-json",
        action="store_true",
        help="progresso em JSON (uma linha por faixa concluída; progress_json=true)",
    )
    p.add_argument(
        "--since",
        type=_data_lancamento,
        default=None,
        metavar="DATA",
        help="só lançamentos a partir desta data, inclusive (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--before",
        type=_data_lancamento,
        default=None,
        metavar="DATA",
        help="só lançamentos até esta data, inclusive (YYYY-MM-DD ou YYYY)",
    )
    p.add_argument(
        "--filter-label",
        default="",
        metavar="GRAVADORA",
        help="só lançamentos desta gravadora (nome)",
    )
    p.add_argument(
        "-s",
        "--smart-discography",
        action="store_true",
        help="discografia inteligente: filtra tributos/spam e duplicados do artista",
    )
    p.add_argument("--eps", action="store_true", help="discografia: baixar só os EPs")
    p.add_argument("--no-credits", action="store_true", help="não gerar o Tracklist.txt de créditos")
    p.add_argument("--with-credits", action="store_true", help="gerar o Tracklist.txt (sobrescreve o config)")
    p.add_argument(
        "--musicbrainz",
        action="store_true",
        help="grava IDs do MusicBrainz conferidos (~1s/faixa)",
    )
    p.add_argument(
        "--abrir-pasta",
        action="store_true",
        help="ao terminar, abre a pasta de downloads (no iOS/a-Shell nada acontece)",
    )
    p.add_argument(
        "--notificar",
        action="store_true",
        help="notificação do sistema ao fim do download",
    )
    for _toggle, _ajuda in _AJUDA_NO_TAG:
        p.add_argument("--" + _toggle.replace("_", "-"), action="store_true", help=_ajuda)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="dzdl",
        description="Terminal para o Deezer: catálogo gateway/pública, conta ARL/OAuth, downloads completos e prévia oficial.",
        epilog=(
            "Início rápido: dzdl login  |  dzdl dl <url>  |  dzdl doctor\n"
            "Login sem app_id: dzdl login  |  OAuth: dzdl login --oauth"
        ),
    )
    p.add_argument("--version", action="version", version=f"deezer-dl-ultra {__version__}")
    p.add_argument("-r", "--reset", action="store_true", help="assistente de primeira configuração")
    _flags_globais(p)
    p.add_argument(
        "--sync-db", nargs="?", const="", default=None, metavar="PASTA", help="atalho de: sync-db [PASTA]"
    )
    p.add_argument(
        "--find-duplicates",
        nargs="?",
        const="",
        default=None,
        metavar="PASTA",
        help="atalho de: duplicates [PASTA]",
    )
    p.add_argument(
        "--watch", nargs="?", const="", default=None, metavar="PASTA", help="atalho de: watch [PASTA]"
    )
    p.add_argument("-sc", "--show-config", action="store_true", help="atalho de: config show")
    p.add_argument(
        "-p",
        "--purge",
        action="store_true",
        help="apaga o índice local de downloads do perfil",
    )
    sub = p.add_subparsers(dest="comando", metavar="comando")

    dl = sub.add_parser(
        "dl",
        help="baixar faixa, álbum ou playlist",
        epilog="Exemplo: dzdl dl https://www.deezer.com/br/album/302127 --preview",
    )
    dl.add_argument("alvos", nargs="+", help="URL(s) ou ID(s) numérico(s); @arquivo lê uma lista")
    dl.add_argument("--tag-only", action="store_true", help="só retag, sem baixar áudio")
    dl.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro, telas de 32)")
    dl.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")
    dl.add_argument("--no-sentinel", action="store_true", help="não grava a sentinela de incompleto")
    _flags_download(dl)

    busca = sub.add_parser(
        "search",
        aliases=["i", "interactive", "fun"],
        help="buscar no catálogo (sem termo: menu tipo/favoritos)",
    )
    busca.add_argument("termo", nargs="*", help="termo; vazio abre o menu tipo/favoritos")
    busca.add_argument(
        "-t",
        "--tipo",
        "--type",
        default=None,
        choices=["track", "album", "artist", "playlist", "favorites"],
        help="tipo (padrão: track com termo; sem termo e sem -t, menu)",
    )
    busca.add_argument(
        "-n",
        "-l",
        "--limite",
        "--limit",
        type=_inteiro_positivo,
        default=25,
        help="quantos resultados mostrar (padrão: 25)",
    )
    busca.add_argument(
        "--indice", "--index", type=_inteiro_nao_negativo, default=0, help="página inicial (paginação)"
    )
    busca.add_argument("-sd", "--sort-date", action="store_true", help="ordenar por data, mais novo primeiro")
    busca.add_argument(
        "-sq",
        "--skip-quality",
        action="store_true",
        help="não pergunta a qualidade: usa -q/config (interactive_skip_quality)",
    )
    # --layout/--interactive-layout vem de _flags_globais (antes ou
    # depois do comando, fatia 1); duplicar aqui quebra o argparse.
    busca.add_argument("--multiplo", "--multi", action="store_true", help="seleção múltipla com espaço")
    busca.add_argument("--enfileirar", action="store_true", help="selecionados vão para a fila única")
    busca.add_argument("--listar", "--sem-interativo", action="store_true", help="só lista, sem seletor")
    busca.add_argument(
        "--interativo",
        action="store_true",
        help="força o seletor textual mesmo sem TTY (a-Shell/pipe)",
    )
    _flags_atalho(busca)
    _flags_download(busca)

    lucky = sub.add_parser("lucky", help="baixar os N primeiros resultados da busca")
    lucky.add_argument("termo", nargs="+", help="termo de busca")
    lucky.add_argument(
        "-t",
        "--tipo",
        "--type",
        default="track",
        choices=["track", "album", "artist", "playlist"],
        help="tipo do resultado (padrão: track)",
    )
    lucky.add_argument(
        "-n",
        "--number",
        type=_inteiro_positivo,
        default=1,
        help="quantos resultados baixar (padrão 1; mínimo 1, teto de 100)",
    )
    _flags_atalho(lucky)
    _flags_download(lucky)

    for nome, ajuda in [
        ("sync-playlist", "sincronizar playlist com a pasta (diff nominal, órfãs p/ _removidas/)"),
        ("sync-favorites", "sincronizar favoritos com a pasta (diff nominal, órfãs p/ _removidas/)"),
        ("watch", "observar pasta e completar letras de áudios novos/alterados"),
    ]:
        sp = sub.add_parser(
            nome,
            aliases=["sp"] if nome == "sync-playlist" else ["sf"] if nome == "sync-favorites" else [],
            help=ajuda,
        )
        sp.add_argument("alvo", nargs="?", default="", help="URL (sync) ou pasta (watch)")
        sp.add_argument(
            "-y", "--yes", action="store_true", help="não pede confirmação antes de baixar/remover"
        )
        sp.add_argument(
            "--every",
            type=_inteiro_positivo,
            default=None,
            metavar="MIN",
            help="repetir a cada MIN minutos",
        )
        if nome != "watch":
            sp.add_argument(
                "--download-new",
                action="store_true",
                help="só os novos desde a última sincronização (estado guardado)",
            )
            sp.add_argument(
                "--download-missing",
                action="store_true",
                help="só os que faltam na pasta da coleção (diff por DEEZER_ID)",
            )
            _flags_atalho(sp)
        else:
            sp.add_argument(
                "--intervalo",
                type=_float_positivo,
                default=None,
                metavar="SEG",
                help="intervalo da varredura (padrão 5s; --every é o mesmo em minutos)",
            )
            sp.add_argument("--uma-vez", action="store_true", help="uma varredura e sai")
            sp.add_argument("--json", action="store_true", help="JSON puro no stdout (uma varredura)")
            sp.add_argument(
                "--limit", type=_inteiro_positivo, default=None, help="no máximo N arquivos por varredura"
            )
            sp.add_argument("--undo", action="store_true", help="desfaz o último lote de letras do watch")
            sp.add_argument("--journal", default="", help="arquivo diário do undo")
            # --force vem de _flags_download: no watch, refaz a letra;
        # no sync, executa o diff sem prompt (órfãs p/ _removidas/).
        _flags_download(
            sp,
            ajuda_force=(
                "executa o diff sem prompt (órfãs p/ _removidas/); repetir é idempotente"
                if nome != "watch"
                else ""
            ),
        )

    imp = sub.add_parser(
        "import-playlist", aliases=["ip"], help="importar playlist de arquivo (matching ISRC/fuzzy)"
    )
    imp.add_argument("arquivo", help="TXT/CSV/JSON ou manifesto Ultra Playlist v1")
    imp.add_argument("-n", "--name", default="", help="nome da pasta da playlist (padrão: nome no arquivo)")
    imp.add_argument(
        "--auto",
        action="store_true",
        help="aceita automaticamente correspondências duvidosas (>=60%%) e pula o menu",
    )
    _flags_atalho(imp)
    _flags_download(imp, ajuda_force="sem menu/prompt (dúvida 60-75%% só com --auto); repetir é idempotente")

    exp = sub.add_parser("export-playlist", help="exportar manifesto Ultra Playlist v1")
    exp.add_argument("alvo", help="URL da playlist ou pasta local")
    exp.add_argument("-o", "--output", default="", help="arquivo do manifesto (dispensável com --json)")
    exp.add_argument(
        "--force", action="store_true", help="sobrescreve o manifesto atual sem prompt (idempotente)"
    )
    exp.add_argument(
        "--dry-run", action="store_true", help="prévia do manifesto, sem gravar (vale com --force)"
    )
    exp.add_argument("--json", action="store_true", help="só o manifesto em JSON puro na saída")

    hooks_cmd = sub.add_parser("hooks", help="mostra eventos/hooks configurados (sem executar)")
    hooks_cmd.add_argument("--exemplos", action="store_true", help="exemplos prontos p/ copiar")
    hooks_cmd.add_argument("--json", action="store_true", help="JSON puro (segredo redigido)")
    fila = sub.add_parser("fila", help="fila de links para baixar depois")
    fila_sub = fila.add_subparsers(dest="acao")
    fila_add = fila_sub.add_parser("adicionar", aliases=["add"], help="coloca links na fila")
    fila_add.add_argument("links", nargs="+", help="URL(s); @arquivo lê uma lista")
    fila_add.add_argument("--simular", action="store_true", help="só mostra, sem gravar na fila")
    fila_add.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_add.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")
    _flags_download(fila_add)  # flags guardadas no item, valem no baixar
    fila_listar = fila_sub.add_parser("listar", help="mostra a fila única")
    fila_listar.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_repetir = fila_sub.add_parser("repetir", help="devolve à fila os que falharam")
    fila_repetir.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_retry = fila_sub.add_parser("retry", help="baixa de novo só o que falhou")
    fila_retry.add_argument(
        "numero", nargs="?", type=int, default=None, help="só o item N da listagem (falho)"
    )
    _flags_download(fila_retry)
    fila_retry.add_argument("--simular", action="store_true", help="só lista o que tentaria")
    fila_retry.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_retry.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")
    fila_nome = fila_sub.add_parser("nome", help="nome real do link (Artista — Título)")
    fila_nome.add_argument("links", nargs="+", help="URL(s) p/ mostrar o nome real")
    fila_nome.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_remover = fila_sub.add_parser("remover", help="remove item da fila pelo número")
    fila_remover.add_argument("numero", type=int, help="número do item na listagem")
    fila_remover.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_remover.add_argument("-y", "--yes", action="store_true", help="remove sem confirmação")
    fila_remover.add_argument("--force", action="store_true", help="remove sem prompt (idempotente)")
    fila_remover.add_argument("--dry-run", action="store_true", help="prévia: nada é removido")
    fila_limpar = fila_sub.add_parser("limpar", help="apaga links da fila")
    fila_limpar.add_argument("--falhados", action="store_true", help="só os itens que falharam")
    fila_limpar.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_limpar.add_argument("-y", "--yes", action="store_true", help="apaga sem confirmação")
    fila_limpar.add_argument("--force", action="store_true", help="apaga sem prompt (idempotente)")
    fila_limpar.add_argument("--dry-run", action="store_true", help="prévia: nada é apagado")
    fila_baixar = fila_sub.add_parser("baixar", help="baixa o que está na fila única")
    fila_baixar.add_argument(
        "numero", nargs="?", type=int, default=None, help="só o item N da listagem (pendente)"
    )
    _flags_download(fila_baixar)
    fila_baixar.add_argument("--simular", action="store_true", help="só lista o que baixaria")
    fila_baixar.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    fila_baixar.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")

    locais: list[tuple[str, str, list[str]]] = [
        ("tags", "retag retroativo local", []),
        ("lyrics", "letras retroativas", []),
        ("duplicates", "duplicatas por conteúdo", ["dups"]),
        ("cleanup", "limpeza (simula; --apagar remove)", ["clean"]),
        ("organize", "organizar pastas/nomes pelas tags", ["rename"]),
        ("scan", "varrer pasta para o catálogo local", ["library-scan"]),
        ("inspect", "inspecionar arquivo ou pasta", []),
        ("artists", "artistas da biblioteca/conta", ["artist-review"]),
        ("retry", "retomar downloads incompletos", []),
        ("library", "biblioteca local", ["lib"]),
        ("stats", "estatísticas da biblioteca", []),
        ("sync-db", "sincronizar o índice local", []),
    ]
    for nome, ajuda, aliases in locais:
        sp = sub.add_parser(nome, aliases=aliases, help=ajuda)
        if nome == "library":
            sp.add_argument(
                "argumentos",
                nargs="*",
                help="ação [pasta]: listar/resumo/sem-letra/sem-capa/formatos/...",
            )
        else:
            sp.add_argument("pasta", nargs="?", default="", help="pasta da biblioteca (padrão: a do config)")
        sp.add_argument("--dry-run", action="store_true", help="prévia: nada é gravado/movido/apagado")
        sp.add_argument("--json", action="store_true", help="JSON puro no stdout")
        sp.add_argument("--limit", type=_inteiro_positivo, default=None, help="no máximo N arquivos")
        sp.add_argument(
            "--max-workers", "--concurrency", type=_workers, default=None, help="arquivos em paralelo (1-16)"
        )
        ajuda_force_local = {
            "tags": "refaz tags pela config; não rebaixa capa já validada",
            "lyrics": "rebusca/converte letra pela config atual, sem rebaixar (idempotente)",
            "duplicates": "leitura sem prompt; mover sobras é --mover (sozinho não move/apaga)",
            "cleanup": "leitura sem prompt; apagar é --apagar (sozinho não apaga)",
            "organize": "destino ocupado vai p/ quarentena restaurável, sem prompt",
            "scan": "sozinho não grava; corrompido: --gravar --force (backup)",
            "inspect": "equivale a --auditar (leitura, nada é gravado)",
            "artists": "leitura; --checklist sobrescreve só com --force",
            "retry": "baixa de novo o que falhou, sobrescrevendo pela config atual",
            "library": "reconcile grava catálogo; review --report sobrescreve só com --force",
            "stats": "leitura (sem efeito de sobrescrita)",
            "sync-db": "grava catálogo; corrompido recria com backup",
        }[nome]
        sp.add_argument("--force", action="store_true", help=ajuda_force_local)
        if nome == "tags":
            sp.add_argument("--multi-tags", action="store_true", help="uma tag por valor (artista/gênero)")
            sp.add_argument(
                "--no-multi-tags", action="store_true", help="valores juntos, separados por vírgula"
            )
            sp.add_argument("--offline", action="store_true", help="só tags locais, sem rede nem capa")
            sp.add_argument("--suggest-names", action="store_true", help="sugere nomes/pastas pelas tags")
            sp.add_argument(
                "--report",
                nargs="?",
                const="-",
                default="",
                metavar="ARQUIVO",
                help="relatório das tags (sem valor: na tela)",
            )
            sp.add_argument(
                "--continuous-track-numbers", action="store_true", help="numeração contínua entre discos"
            )
            sp.add_argument(
                "--preserve-track-numbers",
                "--preservar-numeracao",
                action="store_true",
                help="não troca posição/total locais (playlist legada sem sentinela)",
            )
            sp.add_argument(
                "--tags-only", action="store_true", help="só tags (capa não é pesquisada nem alterada)"
            )
            sp.add_argument("--covers-only", action="store_true", help="só capas (nenhuma tag é regravada)")
            sp.add_argument(
                "--both", action="store_true", help="tags e capas (padrão; sem flag, pergunta no terminal)"
            )
            sp.add_argument(
                "--force-covers",
                action="store_true",
                help="substitui capa mesmo sem melhoria, só se a Apple validar outra",
            )
            sp.add_argument("--musicbrainz", action="store_true", help="grava IDs do MusicBrainz conferidos")
            sp.add_argument(
                "--ffmpeg-location", default="", metavar="PASTA_OU_ARQUIVO", help="pasta ou arquivo do ffmpeg"
            )
            sp.add_argument(
                "--calcular-replaygain",
                action="store_true",
                help="calcula GAIN/PEAK com FFmpeg (EBU R128, -18 LUFS)",
            )
            sp.add_argument(
                "--replaygain-tolerante",
                action="store_true",
                help="com --calcular-replaygain, repete uma vez ignorando frames danificados",
            )
            for _toggle, _ajuda in _AJUDA_NO_TAG:
                sp.add_argument("--" + _toggle.replace("_", "-"), action="store_true", help=_ajuda)
        if nome == "lyrics":
            sp.add_argument("--no-lyrics", action="store_true", help="desliga letras nesta rodada")
            sp.add_argument(
                "--provedor",
                "--lyrics-provider",
                action="append",
                default=[],
                metavar="NOME",
                help="só este provedor de letra (repita p/ vários)",
            )
            sp.add_argument("--refazer-pausas", action="store_true", help="refaz as pausas ♪ ♪ ♪ já gravadas")
            sp.add_argument(
                "--lyrics-format",
                "--formato",
                dest="formato",
                choices=["lrc", "ttml", "ambos"],
                default="",
                help="formato da letra (padrão: lrc)",
            )
            sp.add_argument(
                "--lyrics-location",
                "--local",
                dest="local",
                choices=["embutida", "arquivo", "ambos"],
                default="",
                help="local da letra (padrão: embutida)",
            )
            sp.add_argument(
                "--lyrics-word-sync",
                "--word-sync",
                dest="word_sync",
                action="store_true",
                help="sincronia por palavra, quando houver",
            )
            sp.add_argument(
                "--lyrics-translation-layout",
                "--layout-traducao",
                dest="layout_traducao",
                choices=["juntas", "separadas"],
                default="",
                help="tradução juntas (padrão) ou separadas em LYRICS-<LANG>",
            )
            sp.add_argument(
                "--lyrics-separate-translation",
                dest="traducao_separada",
                action="store_true",
                help="legado de separadas (opt-in, players não leem)",
            )
            sp.add_argument(
                "--no-lyrics-separate-translation",
                dest="sem_traducao_separada",
                action="store_true",
                help="legado de juntas (padrão)",
            )
            sp.add_argument(
                "--lyrics-auto-translation",
                "--traducao-automatica",
                dest="traducao_automatica",
                action="store_true",
                help="tradução automática (Google) se faltar humana",
            )
            sp.add_argument(
                "--watch",
                dest="lyrics_watch",
                action="store_true",
                help="observa a pasta (mesmo que o comando watch)",
            )
            sp.add_argument("--no-undo", action="store_true", help="não guarda registro p/ desfazer")
            sp.add_argument("--undo-list", action="store_true", help="lista o lote que o --undo desfaz")
            sp.add_argument(
                "--undo-force", action="store_true", help="com --undo: restaura mesmo alterados depois"
            )
            sp.add_argument(
                "--sem-traducao-automatica",
                "--no-lyrics-auto-translation",
                dest="sem_traducao_automatica",
                action="store_true",
                help="desliga a tradução automática só nesta rodada",
            )
            sp.add_argument(
                "--only-synced-lyrics",
                action="store_true",
                help="só letra sincronizada (regra absoluta)",
            )
            sp.add_argument(
                "--no-only-synced-lyrics",
                action="store_true",
                help="legado sem efeito: só letra sincronizada (regra absoluta)",
            )
        if nome in ("tags", "lyrics"):
            sp.add_argument("--undo", action="store_true", help="desfaz o último lote gravado (diário)")
            sp.add_argument("--journal", default="", help="arquivo diário do undo")
            grupo_resume = sp.add_mutually_exclusive_group()
            grupo_resume.add_argument(
                "--resume",
                action="store_true",
                help="continua execução interrompida: pula os arquivos já terminados",
            )
            grupo_resume.add_argument(
                "--incremental",
                action="store_true",
                help="só processa arquivos novos ou alterados desde a última execução",
            )
        if nome == "cleanup":
            sp.add_argument("--apagar", action="store_true", help="remove de verdade")
            sp.add_argument(
                "--idade",
                type=_float_nao_negativo,
                default=None,
                metavar="HORAS",
                help="só temporários mais velhos que HORAS",
            )
        if nome == "organize":
            sp.add_argument("-ff", "--folder-format", default="", metavar="PADRÃO", help="formato da pasta")
            sp.add_argument(
                "-tf", "--track-format", default="", metavar="PADRÃO", help="formato do nome da faixa"
            )
            sp.add_argument("--show-files", action="store_true", help="lista os arquivos movidos")
            sp.add_argument("--undo", action="store_true", help="desfaz pelo diário do organize")
            sp.add_argument("--desfazer", action="store_true", help="alias de --undo")
            sp.add_argument("--journal", default="", help="arquivo diário (undo)")
            sp.add_argument(
                "--include-playlists",
                action="store_true",
                help="inclui a pasta Playlist/ (preservada por padrão)",
            )
        if nome == "inspect":
            sp.add_argument("comparar_com", nargs="?", default="", help="segundo arquivo/pasta p/ --comparar")
            sp.add_argument("--resumo", action="store_true", help="só o resumo, sem detalhe por arquivo")
            sp.add_argument("--completo", action="store_true", help="detalhe completo de cada arquivo")
            sp.add_argument(
                "--auditar",
                action="store_true",
                help="auditoria: faltas + qualidade da pasta/COMMENT contra o áudio real",
            )
            sp.add_argument(
                "--comparar",
                action="store_true",
                help="compara com o 2º arquivo/pasta (ou simula o retag)",
            )
            sp.add_argument(
                "--abrir",
                nargs="?",
                const="pasta",
                default="",
                choices=["pasta", "deezer", "album", "artista", "apple", "apple-album"],
                help="abre pasta ou link: deezer/album/artista/apple",
            )
            grupo_espectro = sp.add_mutually_exclusive_group()
            grupo_espectro.add_argument(
                "--espectro",
                action="store_true",
                help="autenticidade espectral detalhada",
            )
            grupo_espectro.add_argument("--sem-espectro", action="store_true", help="sem análise espectral")
        if nome == "library":
            sp.add_argument("--fix", action="store_true", help="reconcile: grava o catálogo reconciliado")
            sp.add_argument(
                "--report",
                nargs="?",
                const="relatorio_biblioteca.html",
                default="",
                metavar="ARQUIVO",
                help="com review, grava HTML/CSV sem sobrescrever (—force sobrescreve)",
            )
            sp.add_argument(
                "--duplicates",
                action="store_true",
                help="com review, calcula duplicatas locais",
            )
            sp.add_argument(
                "--catalogo",
                "--catalog",
                dest="catalogo",
                default="",
                help="catalogo-local.json do sync-db (padrão: o do perfil)",
            )
        if nome == "stats":
            sp.add_argument("--artistas", action="store_true", help="contagem por artista")
            sp.add_argument("--generos", action="store_true", help="contagem por gênero")
            sp.add_argument("--anos", action="store_true", help="contagem por ano")
        if nome == "artists":
            sp.add_argument(
                "--modo",
                choices=["alfabetica", "sorteio"],
                default="alfabetica",
                help="lista em ordem alfabética ou sorteia um artista p/ conferir",
            )
            sp.add_argument(
                "--sem-sincronizar",
                action="store_true",
                help="só biblioteca local, sem consultar os favoritos da conta",
            )
            sp.add_argument(
                "--ordenar",
                choices=["faixas", "nome"],
                default="faixas",
                help="ordem da lista (padrão: faixas)",
            )
            sp.add_argument(
                "--checklist",
                nargs="?",
                const="artistas-checklist.md",
                default="",
                metavar="ARQUIVO",
                help="exporta a checklist de artistas (espelhável no Apple Notas)",
            )
            sp.add_argument(
                "--sincronizar-checklist",
                default="",
                metavar="ARQUIVO",
                help="traz os [x] da checklist p/ o estado local de conferidos",
            )
            sp.add_argument("--minimo", type=_inteiro_positivo, default=1, help="mínimo de faixas")
        if nome == "duplicates":
            sp.add_argument("--por-isrc", action="store_true", help="agrupar pela mesma gravação (ISRC)")
            sp.add_argument("--mover", action="store_true", help="move as sobras p/ _duplicatas (sem apagar)")
            sp.add_argument("--desfazer", action="store_true", help="devolve o que --mover moveu")
            sp.add_argument("--undo", action="store_true", help="alias de --desfazer")
        if nome == "scan":
            sp.add_argument(
                "--catalogo",
                "--catalog",
                dest="catalogo",
                default="",
                help="catalogo-local.json do sync-db (padrão: o do perfil)",
            )
            sp.add_argument("--gravar", action="store_true", help="grava o catálogo após varrer")
            sp.add_argument("--sem-id", action="store_true", help="lista os sem DEEZER_ID")
        if nome == "sync-db":
            sp.add_argument(
                "--catalogo",
                "--catalog",
                dest="catalogo",
                default="",
                help="catalogo-local.json (padrão: o do perfil)",
            )
        if nome == "retry":
            sp.add_argument("--preview", action="store_true", help="baixar a prévia oficial de 30s")
            sp.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
            sp.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")

    doctor = sub.add_parser("doctor", aliases=["check"], help="diagnóstico do ambiente")
    doctor.add_argument("--json", action="store_true", help="JSON puro; falha sai com código 1")
    doctor.add_argument("--fix", action="store_true", help="cria pasta e completa config")
    doctor.add_argument(
        "--force",
        action="store_true",
        help="aplica correções sem prompt (= --fix sem prompt; --dry-run só lista)",
    )
    doctor.add_argument("--dry-run", action="store_true", help="com --fix: só mostra o que faria")
    doctor.add_argument(
        "--canario-qualidade",
        nargs="?",
        const="",
        default=None,
        metavar="URL_OU_ID_DA_FAIXA",
        help="sonda o formato real entregue numa faixa (opt-in)",
    )

    login = sub.add_parser(
        "login",
        help="entrar com ARL (navegador, cookie local ou colagem) ou OAuth oficial",
        epilog=(
            "Formas de entrar:\n"
            "  dzdl login --browser            desktop: navegador (Playwright) captura o ARL\n"
            "  dzdl login --from-browser       desktop: lê o ARL de navegador já logado\n"
            "  dzdl login --web                desktop: página local 127.0.0.1:11113 mascarada\n"
            "  dzdl login                      cola o ARL oculto (a-Shell abre deezer.com/login)\n"
            "  dzdl login --oauth              OAuth oficial de desenvolvedor\n"
            "Detalhes: docs/LOGIN.md"
        ),
    )
    login.add_argument(
        "--browser",
        "--navegador",
        dest="browser",
        nargs="?",
        const="chromium",
        default="",
        choices=["chromium", "firefox", "webkit"],
        help="desktop: abre o navegador e captura o ARL (Playwright)",
    )
    login.add_argument(
        "--from-browser",
        dest="from_browser",
        nargs="?",
        const="auto",
        default="",
        choices=["auto", "chrome", "chromium", "firefox", "edge", "brave", "opera", "vivaldi", "safari"],
        help="desktop: lê o cookie ARL de navegador já logado",
    )
    login.add_argument(
        "--web",
        action="store_true",
        help="desktop: página local guiada em 127.0.0.1:11113 p/ colar o ARL",
    )
    login.add_argument(
        "--no-browser",
        dest="no_browser",
        action="store_true",
        help="com --web, não abrir o navegador automaticamente",
    )
    login.add_argument(
        "--port",
        type=_porta,
        default=11113,
        help="porta local do --web (padrão: 11113)",
    )
    login.add_argument("--arl", action="store_true", help="colar ARL em entrada oculta no terminal (padrão)")
    login.add_argument(
        "--token", action="store_true", help="alternativa: colar um access_token já obtido (oculto)"
    )
    login.add_argument("--oauth", action="store_true", help="usar OAuth oficial com app_id em vez de ARL")
    login.add_argument("--status", action="store_true", help="só mostrar o estado do login")

    auth_cmd = sub.add_parser(
        "auth", aliases=["user", "account", "me", "info", "profile"], help="estado do login guardado"
    )
    auth_cmd.add_argument("--json", action="store_true", help="JSON puro")

    logout = sub.add_parser("logout", help="apagar a sessão guardada neste aparelho")
    logout.add_argument("-y", "--yes", action="store_true", help="apaga sem confirmar")
    logout.add_argument("--force", action="store_true", help="apaga sem prompt (idempotente)")
    logout.add_argument("--dry-run", action="store_true", help="prévia: sessão não é apagada")

    perfis_cmd = sub.add_parser("perfis", aliases=["profiles"], help="listar perfis")
    perfis_cmd.add_argument("--json", action="store_true", help="JSON puro")
    perfil = sub.add_parser("perfil", help="mostrar ou criar perfil de configuração")
    perfil.add_argument("nome", nargs="?", default="", help="nome do perfil (vazio: mostra o atual)")
    perfil.add_argument("--json", action="store_true", help="JSON puro")
    perfil.add_argument("--force", action="store_true", help="recria a config do perfil (com backup)")
    perfil.add_argument("--dry-run", action="store_true", help="prévia: nada é criado/gravado")

    cfg = sub.add_parser("config", aliases=["cfg"], help="configuração")
    cfg.add_argument(
        "acao",
        nargs="?",
        default="show",
        choices=[
            "show",
            "path",
            "get",
            "set",
            "reset",
            "completar",
            "perfis",
            "preferencias",
            "backup",
            "exportar",
            "importar",
            "validar",
        ],
        help="show/path/get/set/reset/completar/backup/exportar/importar/validar",
    )
    cfg.add_argument(
        "chave", nargs="?", default="", help="chave (get/set) ou arquivo (backup/exportar/importar)"
    )
    cfg.add_argument("valor", nargs="?", default=None, help="valor novo (set)")
    cfg.add_argument("--json", action="store_true", help="JSON puro no stdout")
    cfg.add_argument("--nova", action="store_true", help="criar chave fora da tabela")
    cfg.add_argument("-y", "--yes", action="store_true", help="confirma sem perguntar (reset/importar)")
    cfg.add_argument(
        "--force",
        action="store_true",
        help="reset/importar sem prompt (com backup)",
    )
    cfg.add_argument("--dry-run", action="store_true", help="prévia: nada é gravado")
    cfg.add_argument("-o", "--saida", default="", help="arquivo de saída (backup/exportar)")
    cfg.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")

    comp = sub.add_parser("completion", help="completar comandos no shell (gerado do parser)")
    comp.add_argument(
        "shell",
        nargs="?",
        default="bash",
        choices=["bash", "zsh", "fish", "powershell", "pwsh"],
        help="shell alvo (padrão: bash)",
    )

    update = sub.add_parser("update", aliases=["upgrade"], help="verificar/aplicar versão nova")
    update.add_argument("--check", action="store_true", help="só verifica (código 10 se houver nova)")
    update.add_argument("--json", action="store_true", help="JSON puro")
    update.add_argument("-y", "--yes", action="store_true", help="aplica a atualização sem perguntar")
    update.add_argument("--force", action="store_true", help="clone/editável: git pull --ff-only se limpo")
    update.add_argument("--dry-run", action="store_true", help="prévia do comando, sem executar")

    adicionar = sub.add_parser("adicionar", aliases=["add"], help="coloca links na fila única com nome")
    adicionar.add_argument("links", nargs="+", help="URL(s); @arquivo lê uma lista")
    adicionar.add_argument("--simular", action="store_true", help="só mostra, sem gravar na fila")
    adicionar.add_argument("--atalho", action="store_true", help="modo Atalho do iOS (texto puro)")
    adicionar.add_argument("--atalho-json", action="store_true", help="linha JSON interna p/ fila única")
    _flags_download(adicionar)  # flags guardadas no item, valem no baixar
    sub.add_parser("atalho", help="atalho iOS/a-Shell")
    # Aliases apontam p/ o mesmo parser: deduplica por identidade.
    # Recursivo: fila/config têm subparsers próprios.
    vistos: set[int] = set()

    def _globais_recursivo(parser: argparse.ArgumentParser) -> None:
        for acao in parser._actions:
            escolhas = getattr(acao, "choices", None)
            if isinstance(escolhas, dict):
                for filho in {id(s): s for s in escolhas.values()}.values():
                    if id(filho) not in vistos:
                        vistos.add(id(filho))
                        _flags_globais(filho, suprimir=True)
                        _globais_recursivo(filho)

    _globais_recursivo(p)
    return p


def _pasta_perfil(args: argparse.Namespace) -> str | None:
    nome = getattr(args, "perfil", "") or settings_mod.perfil_do_ambiente()
    if nome:
        return settings_mod.pasta_perfil(nome)
    return None


def _settings(args: argparse.Namespace) -> settings_mod.Settings:
    # --dry-run não grava nada: nem a autocorreção de container
    # iOS antigo regrava o config (vale só em memória).
    somente_leitura = bool(getattr(args, "dry_run", False) or getattr(args, "simular", False))
    settings = settings_mod.carregar(_pasta_perfil(args), persistir=not somente_leitura)
    if getattr(args, "proxy", None):
        settings.proxy = args.proxy
    return settings


def _gatilho_lixeira(
    args: argparse.Namespace,
    *,
    forcar: bool = False,
    dry_run: bool | None = None,
    limite_itens: int | None = None,
    medir_restantes: bool | None = None,
) -> ResultadoLimpezaLixeira:
    """Limpeza automática da lixeira do iOS no início do comando.

    Gatilhos: dl/fila baixar/fila retry/retry (delegado entra por
    essas portas) e doctor/cleanup com força/simulação próprios.
    Dry-run/simulação nunca apaga; quiet/JSON/Atalho/progress_json
    limpam sem linha solta. Nunca levanta nem derruba o comando.
    """
    from deezer_dl.biblioteca import lixeira

    try:
        settings = _settings(args)
    except Exception as exc:
        # Config inválida nunca reativa a limpeza com padrões:
        # trash_auto_clean=false pode estar no arquivo que falhou.
        return lixeira.ResultadoLimpezaLixeira(
            motivo="configuração inválida; lixeira não varrida",
            erros=[str(exc)],
            simulado=bool(dry_run),
        )
    simular = (
        bool(getattr(args, "dry_run", False) or getattr(args, "simular", False))
        if dry_run is None
        else dry_run
    )
    silencioso = (
        _quiet(args)
        or quiet_ativo()
        or bool(getattr(args, "json", False))
        or bool(getattr(args, "atalho", False))
        or atalho_mod.ativo()
        or bool(getattr(settings, "progress_json", False))
        or bool(getattr(args, "progress_json", False))
    )
    return lixeira.executar(
        settings,
        forcar=forcar,
        dry_run=simular,
        mostrar_linha=not silencioso,
        emitir=_linha,
        # Download não espera varredura recursiva dentro do throttle;
        # doctor/cleanup (força/simulação) medem p/ detalhar.
        medir_restantes=(forcar or simular) if medir_restantes is None else medir_restantes,
        limite_itens=limite_itens,
    )


async def _gatilho_lixeira_async(args: argparse.Namespace, **kwargs: Any) -> ResultadoLimpezaLixeira:
    """Varredura da lixeira fora do laço (pode ser recursiva/grande).

    Resolve ``_gatilho_lixeira`` na chamada: seam de teste que o
    substitui continua valendo, rodando em fio.
    """
    return await em_fio(_gatilho_lixeira, args, **kwargs)


def _cliente(args: argparse.Namespace, settings: settings_mod.Settings) -> ClienteDeezer:
    sessao = auth.ler_sessao(_pasta_perfil(args))
    return ClienteDeezer(
        sessao.access_token,
        arl=sessao.arl,
        proxy=settings.proxy,
        limite_taxa_bytes=settings_mod.limite_taxa_bytes(settings.limit_rate),
        catalog_provider=settings.catalog_provider,
        retries=settings.retries,
        requests_per_minute=settings.requests_per_minute,
    )


def _nome_musica_artista(caminho: str, *, marcar_explicito: bool = True) -> str:
    """``Artista - Título`` das tags, sem caminho (igual qobuz).

    Fallback: nome do arquivo sem diretório, extensão nem prefixo
    de faixa; truncado em 54 como o qobuz.
    """
    try:
        from deezer_dl.biblioteca.local import _primeira, _tags
        from deezer_dl.nucleo.explicito import advisory_de_tags, limpar_marcador, tem_marcador

        tags_arquivo = _tags(caminho)
        artista = _primeira(tags_arquivo, "artist", "albumartist")
        titulo_bruto = _primeira(tags_arquivo, "title")
        titulo = limpar_marcador(titulo_bruto)
        # Advisory nativo (rtng incluso) manda; sem ele, marcador
        # no TITLE é a prova. Limpa afirmada não ressuscita marcador.
        advisory = advisory_de_tags(tags_arquivo)
        explicito = advisory if advisory is not None else (tem_marcador(titulo_bruto) or None)
    except Exception:
        artista = titulo = ""
        explicito = None
    if not titulo:
        from deezer_dl.nucleo.explicito import limpar_marcador as _limpar_fb
        from deezer_dl.nucleo.explicito import tem_marcador as _tem_fb

        tronco = os.path.splitext(os.path.basename(caminho))[0]
        tronco = re.sub(r"^\d{1,3}\s*[-_. ]\s*", "", tronco)
        if explicito is None:
            explicito = _tem_fb(tronco)
        titulo = _limpar_fb(tronco)
    nome = f"{artista} - {titulo}" if artista else titulo
    nome = re.sub(r"\s+", " ", nome).strip()
    if explicito and marcar_explicito:
        # Truncar preservando o 🅴 como último token (nunca cortado
        # nem antes das reticências).
        if len(nome) > 50:
            nome = nome[:50].rstrip() + "…"
        nome += " 🅴"
    return nome[:53].rstrip() + "…" if len(nome) > 54 else nome


@fronteira_comando
async def _escolher_modo_tags(args: argparse.Namespace, settings: Any = None) -> None:
    """Pergunta só tags/só capas/ambos igual qobuz/tidal (só terminal).

    Com --tags-only/--covers-only/--both, --offline, --json ou
    --report não pergunta: flag manda, padrão é ambos. Sem terminal
    interativo (script/cron/pipe/Atalho) também não pergunta.
    --force/--force-covers/--musicbrainz/--calcular-replaygain já
    decidem o modo (ambos): a opção contrária da pergunta
    (só tags/só capas) tornaria a flag pedida um no-op silencioso.
    Superfícies limpas (JSON/quiet/Atalho/report/progress-json)
    nunca ganham a pergunta no meio da saída.
    """
    if (
        getattr(args, "tags_only", False)
        or getattr(args, "covers_only", False)
        or getattr(args, "both", False)
        or getattr(args, "force", False)
        or getattr(args, "force_covers", False)
        or getattr(args, "musicbrainz", False)
        or getattr(args, "calcular_replaygain", False)
        or getattr(args, "offline", False)
        or getattr(args, "json", False)
        or getattr(args, "progress_json", False)
        or bool(getattr(settings, "progress_json", False))
        or getattr(args, "report", "")
        or getattr(args, "dry_run", False)
        or getattr(args, "undo", False)
        or getattr(args, "desfazer", False)
        or getattr(args, "suggest_names", False)
        or getattr(args, "quiet", False)
        or getattr(args, "atalho", False)
        or getattr(args, "atalho_json", False)
        or atalho_mod.ativo()
    ):
        return
    try:
        interativo = sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        interativo = False
    # a-Shell: stdin/stdout não são TTY, mas o input() espera o
    # usuário de verdade (Atalho já saiu acima); sem isto a
    # pergunta nunca aparecia no aparelho. Redirecionamento
    # explícito não é o terminal do app: stdout p/ arquivo,
    # stdin de arquivo ou /dev/null seguem no padrão sem ler.
    if not interativo and paths_mod.eh_ios():
        interativo = True
        try:
            import stat as _stat

            modo_saida = os.fstat(sys.stdout.fileno()).st_mode
            modo_entrada = os.fstat(sys.stdin.fileno())
            if _stat.S_ISREG(modo_saida) or _stat.S_ISREG(modo_entrada.st_mode):
                interativo = False
            elif _stat.S_ISCHR(modo_entrada.st_mode) and modo_entrada.st_rdev == os.makedev(1, 3):
                interativo = False  # stdin é /dev/null
        except Exception:
            pass
    if not interativo:
        return
    print()
    _linha("O que atualizar?")
    _linha("1) tags e capas (padrão)", recuo=2)
    _linha("2) só tags (a capa não é pesquisada nem alterada)", recuo=2)
    _linha("3) só capas (nenhuma tag é regravada)", recuo=2)
    # Ctrl+C/EOF cancelam de verdade (CLI retorna 130); Enter é
    # a única resposta vazia que escolhe o padrão.
    resposta = (await perguntar(_prompt_texto("Escolha [1-3, Enter = 1]"))).strip()
    if resposta == "2":
        args.tags_only = True
    elif resposta == "3":
        args.covers_only = True
    elif resposta not in ("", "1"):
        _aviso(f"Opção '{resposta}' não reconhecida: usando tags e capas.")


def _citar_arg(argumento: str) -> str:
    """Argumento pronto p/ colar no shell da plataforma.

    POSIX: aspas simples do shlex. Windows/cmd.exe: aspas duplas
    do list2cmdline -- aspas simples lá não delimitam e o caminho
    com espaços quebrava ao colar (devin PR #15).
    """
    if os.name == "nt":
        import subprocess

        return subprocess.list2cmdline([argumento])
    import shlex

    return shlex.quote(argumento)


def _comando_sem_dry_run() -> str:
    """Comando sugerido = argv original sem --dry-run (devin PR #15).

    Reproduz perfil, pasta real e todas as opções do lote revisado;
    sem argv reconhecível, não sugere comando de gravação.
    """
    import shlex

    argv = list(sys.argv[1:])
    if not {"tags", "cleanup", "clean"} & set(argv):
        return ""
    argv = [a for a in argv if a != "--dry-run"]
    if os.name == "nt":
        import subprocess

        return "dzdl " + subprocess.list2cmdline(argv)
    return "dzdl " + " ".join(shlex.quote(a) for a in argv)


def _apresentacao(settings: settings_mod.Settings) -> Apresentacao:
    """Painel no accent + densidade/layout resolvidos das flags/config."""
    return apresentacao(
        settings.accent_color,
        ui_density=getattr(settings, "ui_density", "auto"),
        layout=getattr(settings, "interactive_layout", "auto"),
    )


def _resolver_ui_layout(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    """--ui é densidade; valor antigo de layout vira --layout (irmãos)."""
    ui_valor = getattr(args, "ui", None) or "auto"
    layout_flag = getattr(args, "interactive_layout", None)
    if ui_valor in ("cartao", "compacto", "tabela"):
        layout_flag = layout_flag or ui_valor
        ui_valor = "auto"
    settings.ui_density = ui_valor
    if layout_flag:
        settings.interactive_layout = layout_flag


def _aplicar_flags(
    args: argparse.Namespace, settings: settings_mod.Settings, *, validar_letra: bool = True
) -> None:
    if getattr(args, "directory", ""):
        settings.directory = args.directory
    if getattr(args, "quality", None) is not None:
        settings.quality = args.quality
    trabalhadores = getattr(args, "max_workers", None) or getattr(args, "concurrency", None)
    if trabalhadores:
        settings.max_workers = trabalhadores
    if getattr(args, "check_storage", None):
        settings.check_storage = True
    if getattr(args, "no_check_storage", False):
        settings.check_storage = False
    if getattr(args, "adaptive_workers", False):
        settings.adaptive_workers = True
    if getattr(args, "no_pipeline", False):
        settings.pipeline = False
    if getattr(args, "limit_rate", ""):
        settings.limit_rate = args.limit_rate
    if getattr(args, "delay", None) is not None:
        settings.delay = float(args.delay)
    if getattr(args, "playlist_as_albums", False):
        settings.playlist_as_albums = True
    if getattr(args, "no_m3u", False):
        settings.no_m3u = True
    if getattr(args, "events", ""):
        settings.events_file = args.events
    if getattr(args, "on_complete", ""):
        settings.on_complete = args.on_complete
    if getattr(args, "on_error", ""):
        settings.on_error = args.on_error
    if getattr(args, "on_finish", ""):
        settings.on_finish = args.on_finish
    if getattr(args, "no_fallback", False):
        settings.allow_quality_fallback = False
    if getattr(args, "preview", False):
        settings.preview = True
    if getattr(args, "multi_tags", False):
        settings.multi_value_tags = True
    if getattr(args, "no_multi_tags", False):
        settings.multi_value_tags = False
    if getattr(args, "folder_format", ""):
        settings.folder_format = args.folder_format
    if getattr(args, "track_format", ""):
        settings.track_format = args.track_format
    if getattr(args, "no_lyrics", False):
        settings.lyrics = False
    if getattr(args, "no_lrc_files", False):
        settings.save_lrc = False
        if settings.lyrics_location in ("arquivo", "ambos"):
            settings.lyrics_location = "embutida"
    if getattr(args, "lyrics_format", ""):
        settings.lyrics_format = args.lyrics_format
    if getattr(args, "lyrics_location", ""):
        settings.lyrics_location = args.lyrics_location
        settings.save_lrc = settings.lyrics_location in ("arquivo", "ambos")
    if getattr(args, "lyrics_word_sync", False):
        settings.lyrics_word_sync = True
    if getattr(args, "lyrics_separate_translation", False):
        settings.lyrics_translation_layout = "separadas"
        settings.lyrics_separate_translation = True
    if getattr(args, "no_lyrics_separate_translation", False):
        settings.lyrics_translation_layout = "juntas"
        settings.lyrics_separate_translation = False
    if getattr(args, "lyrics_translation_layout", ""):
        settings.lyrics_translation_layout = args.lyrics_translation_layout
        settings.lyrics_separate_translation = args.lyrics_translation_layout == "separadas"
    if getattr(args, "lyrics_auto_translation", False):
        settings.lyrics_auto_translation = True
    if getattr(args, "no_lyrics_auto_translation", False):
        settings.lyrics_auto_translation = False
    if getattr(args, "lyrics_provider", None):
        settings.lyrics_providers = ",".join(args.lyrics_provider)
    if validar_letra and settings.lyrics and settings.lyrics_providers:
        _validar_provedores_letra(settings)  # config/flag inválido: erro de uso
    if getattr(args, "cover_priority", ""):
        settings.cover_priority = args.cover_priority
    if getattr(args, "no_og_cover", False):
        settings.og_cover = False
    if getattr(args, "no_cover", False):
        settings.embed_art = False
        settings.save_cover_file = False
    if getattr(args, "proxy", ""):
        settings.proxy = args.proxy
    if getattr(args, "albums_only", False):
        settings.albums_only = True
    if getattr(args, "no_db", False):
        settings.no_database = True
    if getattr(args, "og_cover", False):
        settings.og_cover = True
    # Flags que antes eram aceitas e ignoradas (mortas): agora valem
    # por cima do config.ini, igual aos irmãos.
    if getattr(args, "events", ""):
        settings.events_file = args.events
    for _chave in ("on_complete", "on_error", "on_finish"):
        if getattr(args, _chave, ""):
            setattr(settings, _chave, getattr(args, _chave))
    if getattr(args, "verify_download", False):
        settings.verify_after_download = True
    if getattr(args, "blacklist", ""):
        settings.blacklist = args.blacklist
    for _toggle, _ajuda in _AJUDA_NO_TAG:
        if getattr(args, _toggle, False):
            setattr(settings, _toggle, True)
    if getattr(args, "embed_art", False):
        settings.embed_art = True
    if getattr(args, "no_embed_art", False):
        settings.embed_art = False
    if getattr(args, "embedded_art_size", ""):
        settings.embedded_art_size = args.embedded_art_size
    if getattr(args, "saved_art_size", ""):
        settings.saved_art_size = args.saved_art_size
    if getattr(args, "fallback_folder_format", ""):
        settings.fallback_folder_format = args.fallback_folder_format
    if getattr(args, "playlist_folder_format", ""):
        settings.playlist_folder = args.playlist_folder_format
    if getattr(args, "multiple_disc_prefix", ""):
        settings.multiple_disc_prefix = args.multiple_disc_prefix
    if getattr(args, "multiple_disc_one_dir", False):
        settings.multiple_disc_one_dir = True
    if getattr(args, "multiple_disc_track_format", ""):
        settings.multiple_disc_track_format = args.multiple_disc_track_format
    # Flag legada --no-only-synced-lyrics é aceita p/ fila/comando
    # antigo, mas sem efeito: só sincronizada é regra absoluta.
    settings.only_synced_lyrics = True
    settings.synced_lyrics = True
    if getattr(args, "no_embed_lyrics", False):
        settings.lyrics_location = "arquivo"
        settings.save_lrc = True
    if getattr(args, "ffmpeg_location", ""):
        settings.ffmpeg_location = args.ffmpeg_location
    if getattr(args, "no_progress", False):
        settings.progress_bar = False
    if getattr(args, "progress_json", False):
        settings.progress_json = True
    if getattr(args, "since", None):
        settings.since_date = args.since
    if getattr(args, "before", None):
        settings.before_date = args.before
    if getattr(args, "filter_label", ""):
        settings.filter_label = args.filter_label
    if getattr(args, "smart_discography", False):
        settings.smart_discography = True
    if getattr(args, "eps", False):
        settings.eps = True
    if getattr(args, "no_credits", False):
        settings.no_credits = True
    if getattr(args, "with_credits", False):
        settings.no_credits = False
    if getattr(args, "musicbrainz", False):
        settings.musicbrainz = True
    if getattr(args, "notificar", False):
        settings.notificar = True
    _resolver_ui_layout(args, settings)
    settings.validate()


def _expandir_alvos(alvos: list[str]) -> list[str]:
    saida: list[str] = []
    for alvo in alvos:
        if alvo.startswith("@"):
            caminho = os.path.expanduser(alvo[1:])
            if not os.path.isfile(caminho):
                raise DeezerUltraError(f"lista de alvos não encontrada: {caminho}")
            with open(caminho, encoding="utf-8") as fh:
                saida.extend(linha.strip() for linha in fh if linha.strip())
        else:
            saida.append(alvo)
    return saida


def _contexto_exibicao(titulo: str, playlist: bool, plano: PlanoLote) -> str:
    """Contexto do índice: ``album``/``playlist``/``faixa``/``retry``."""
    if playlist or plano.tipo_destino == "playlist":
        return "playlist"
    if titulo == "Faixa":
        return "faixa"
    if titulo == "Retry" or plano.tipo_destino == "retry":
        return "retry"
    return "album"


def _total_discos_plano(plano: PlanoLote) -> int:
    return max((f.total_discos or f.disco or 1) for f in plano.faixas) if plano.faixas else 1


def _indice_exibicao(
    faixa: Faixa,
    posicao: int,
    total_lote: int,
    *,
    contexto: str = "album",
    total_discos: int | None = None,
) -> str:
    """Índice de exibição igual ao qobuz, via ``format_index`` do núcleo.

    Álbum 1 disco ``[01/03]`` (número/total do álbum), multi-disco
    ``[02.01]`` (disco.faixa), faixa avulsa ``[03/12]`` com o total do
    álbum e ``[03]`` sem total conhecido, playlist ``[01/20]``
    (posição/total da playlist, também no sync/import parcial, onde
    ``numero``/``total_faixas`` são da coleção) e retry pela
    posição/total originais da sentinela. ``posicao_lote`` continua
    interno (JSON/Atalho/fila inalterados): aqui ele só é reserva
    quando o catálogo não deu número/total. Sem sufixo ``(faixa 08
    do álbum)`` no título -- o índice já diz a posição.
    """
    numero = faixa.numero or posicao
    if contexto == "playlist":
        total_playlist = faixa.total_faixas or total_lote
        if faixa.numero and total_playlist and faixa.numero > total_playlist:
            numero, total_playlist = posicao, total_lote
        return f"[{padrao.format_index(numero, total_playlist)}]"
    discos = max(total_discos or 1, faixa.total_discos or 1, faixa.disco or 1)
    if discos > 1 and faixa.disco:
        return f"[{padrao.format_index(numero, None, faixa.disco, discos)}]"
    total_album = faixa.total_faixas_album or faixa.total_faixas
    if contexto == "faixa":
        total = total_album
    elif contexto == "retry":
        total = faixa.total_faixas or total_lote
    else:
        total = total_album or total_lote
    return f"[{padrao.format_index(numero, total)}]"


def _indices_exibicao(plano: PlanoLote, contexto: str) -> list[str]:
    """Índice de exibição de cada faixa do plano, na ordem do lote."""
    discos = _total_discos_plano(plano)
    return [
        _indice_exibicao(faixa, posicao, len(plano.faixas), contexto=contexto, total_discos=discos)
        for posicao, faixa in enumerate(plano.faixas, start=1)
    ]


# Respiro entre blocos do terminal (painel -> etapas -> árvore ->
# resumo -> próximo painel): um bloco novo nunca cola no anterior,
# igual ao juntar_blocos dos irmãos. O Atalho não usa isto (texto
# puro próprio) e o primeiro bloco da execução não leva respiro.
_bloco_emitido = False
# Último bloco já terminou em linha em branco (núcleo publicado
# põe branco depois da caixa; o editável novo, não): respiro/lead
# seguinte não soma outro branco.
_ultimo_branco_final = False
# (comando, ação) do último parse, p/ o resumo do Atalho no main.
_COMANDO_ATUAL: tuple[str, str] = ("", "")


def _lead_bloco(branco_antes: bool = False) -> bool:
    """Lead do painel/resumo: um branco antes, salvo se já há um.

    ``branco_antes`` vem de ``_limpar_linha_transitoria``: viva
    separada do bloco anterior (ou separador já emitido) já é o
    respiro -- o painel nasce na linha da viva, sem somar outro.
    """
    return not branco_antes and not _ultimo_branco_final


def _marcar_bloco_emitido(terminal: Any = None) -> None:
    """Painel/resumo fechou: próximo bloco/viva separado por um branco.

    Se o núcleo já terminou em linha vazia, esse branco é o
    respiro: a próxima viva nasce na linha corrente (separada),
    sem emitir outro.
    """
    global _bloco_emitido, _ultimo_branco_final, _SEPARADOR_PENDENTE, _TRANSITORIA_SEPARADA
    _bloco_emitido = True
    _ultimo_branco_final = bool(getattr(terminal, "_ultima_linha_vazia", False))
    if _ultimo_branco_final:
        _SEPARADOR_PENDENTE = False
        _TRANSITORIA_SEPARADA = True
    else:
        _marcar_separador()


def _respiro() -> None:
    """Um branco entre blocos, sem somar ao que a viva já separou.

    O branco impresso aqui é sincronizado com o renderer único
    (#137): ele é o respiro seção -> ``Baixando`` (Booklet ->
    primeira faixa), então o núcleo não soma um segundo branco.
    """
    global _bloco_emitido, _ultimo_branco_final
    branco_antes = _limpar_linha_transitoria()
    imprimiu = False
    if not branco_antes and _bloco_emitido and not _ultimo_branco_final and not quiet_ativo():
        print(flush=True)
        imprimiu = True
    if branco_antes or imprimiu:
        sincronizar_respiro(branco_impresso=True)
    _bloco_emitido = True
    _ultimo_branco_final = False


def _emitir_linhas(linhas: list[str]) -> None:
    if quiet_ativo():
        return
    if linhas:
        with _TRAVA_TERMINAL:
            _respiro()
            print("\n".join(linhas), flush=True)
            _marcar_separador()  # bloco fechado: viva volta separada
            _repor_viva_ou_demora()


def _nome_item_resumo(resultado: ResultadoItem) -> str:
    """Item do resumo só com o título (fallback: id), igual ao qobuz.

    Sem artista, sem marcador e sem sufixo de posição: o índice de
    exibição e o detalhe do item já dizem posição e estado.
    """
    return resultado.faixa.titulo or resultado.faixa.id


def _titulo_faixa(faixa: Faixa) -> str:
    """Título da faixa na árvore, igual ao qobuz (sem artista)."""
    return faixa.titulo or faixa.id


def _metricas_resultado(terminal: Any, resultado: ResultadoItem) -> str:
    """Métricas reais do ramo Arquivo: ``24,1 MB · 8,0 s · 3,0 MB/s``."""
    if not resultado.tamanho_bytes:
        return ""
    return terminal.stats_text(
        resultado.tamanho_bytes,
        resultado.tempo_download_s if resultado.tempo_download_s > 0 else None,
        transferred=resultado.tamanho_bytes,
    )


def _estado_curto(resultado: ResultadoItem) -> str:
    """Estado do existente curto p/ árvore/resumo (detalhe no COMMENT)."""
    return atalho_mod.detalhe_estado_curto(
        resultado.detalhe_estado,
        estado=resultado.estado,
        capa_origem=resultado.capa_origem,
        letra_origem=resultado.letra_origem,
    )


def _qualidade_ramo(resultado: ResultadoItem) -> str:
    """``FLAC 16bit/44,1kHz · fallback: pedido Hi-Res (teto 24/192)``."""
    from deezer_dl.downloads.qualidade import aviso_curto

    return " · ".join(
        parte
        for parte in (
            resultado.qualidade_real,
            aviso_curto(resultado.aviso, resultado.qualidade_real),
        )
        if parte
    )


def _destino_letra_texto(settings: settings_mod.Settings) -> str:
    """Destino da letra só quando foge do padrão ``lrc`` embutida.

    O padrão não se repete em toda faixa (``só no metadata`` era
    ruído em toda linha); formato/local diferentes aparecem curtos
    (``TTML``, ``.lrc``, ``embutida + .lrc``).
    """
    formato = str(getattr(settings, "lyrics_format", "lrc") or "lrc")
    local = str(getattr(settings, "lyrics_location", "embutida") or "embutida")
    if formato == "lrc" and local == "embutida":
        return ""
    extensao = ".ttml" if formato == "ttml" else ".lrc"
    if local == "arquivo":
        return extensao
    if local == "ambos":
        return f"embutida + {extensao}" if formato != "ambos" else "embutida + arquivo"
    return formato.upper() if formato != "lrc" else ""


def _meta_letra(
    terminal: Any,
    settings: settings_mod.Settings,
    provedor: str,
    sincronizada: bool,
    traducao: bool = False,
) -> str:
    """Meta do ramo Letras, idêntica ao qobuz.

    ``BILINGUAL · sincronizadas · via X`` com tradução;
    ``sincronizadas · via X`` sem. Sem sincronia continua
    ``sem sincronização`` (não é entrega no padrão só-sync).
    """
    return terminal.join_meta(
        "BILINGUAL" if traducao else "",
        "sincronizadas" if sincronizada else "sem sincronização",
        _destino_letra_texto(settings),
        f"via {provedor}" if provedor else "",
    )


def _origem_sem_sincronia(origem: str) -> bool:
    partes = [parte.strip() for parte in str(origem or "").split("; ", 1)[0].split("·")]
    return "sem sincronização" in partes and "sincronizada" not in partes


def _meta_letra_origem(terminal: Any, settings: settings_mod.Settings, origem: str) -> str:
    """Meta do ramo a partir da origem gravada, idêntica ao qobuz.

    Aceita o COMMENT atual (``LrcRed · sincronizada · tradução
    humana ...``) e o legado (``LrcRed (sincronizada, bilíngue
    EN+PT, ...)``/``bilíngue``/``BILINGUAL``): tradução legada
    também vira ``BILINGUAL · sincronizadas · via LrcRed``.
    """
    primeira = origem.split("; ", 1)[0]
    normalizada = primeira.replace("(", "·").replace(")", "·").replace(",", "·")
    partes = [parte.strip() for parte in normalizada.split("·") if parte.strip()]
    if not partes:
        return ""
    provedor = partes[0]
    sincronizada = any(parte in ("sincronizada", "sincronizadas") for parte in partes)
    traducao = any(
        parte.lower().startswith(("tradução", "traducao", "bilíngue", "bilingue", "bilingual"))
        for parte in partes
    )
    return _meta_letra(terminal, settings, provedor, sincronizada, traducao)


def _meta_letra_retroativa(terminal: Any, settings: settings_mod.Settings, fonte: str) -> str:
    """``Agora``/``Atual`` do ``lyrics`` igual ao ramo do download.

    Origem gravada vira ``BILINGUAL · sincronizadas · via X`` (ou
    ``sincronizadas · via X``); texto sem origem (motivo/estado)
    devolve ``""`` p/ quem chama manter o texto original. O terminal
    é o único da execução, recebido de quem chama (sem fábrica nova).
    """
    texto = str(fonte or "").strip()
    if "·" not in texto and "(" not in texto:
        return ""
    return _meta_letra_origem(terminal, settings, texto)


def _meta_letra_arquivo(terminal: Any, settings: settings_mod.Settings, caminho: str, fonte: str) -> str:
    """Rótulo do ``Agora``/watch a partir da origem gravada no arquivo.

    ``fonte`` continua só o nome do provedor (JSON ``arquivos[].fonte``
    estável p/ automação, devin PR #45); o terminal lê o slot LETRA
    do COMMENT e escolhe a parte daquele provedor.
    """
    try:
        from deezer_dl.tags import escrita as _escrita

        origem = _escrita.origem_do_comentario(caminho, "letra")
    except Exception:
        origem = ""
    partes = [parte.strip() for parte in origem.split("; ") if parte.strip()]
    escolhida = next(
        (parte for parte in partes if parte.split("·")[0].split("(")[0].strip() == fonte),
        partes[-1] if partes else "",
    )
    return _meta_letra_retroativa(terminal, settings, escolhida) if escolhida else ""


def _ramos_resultado(
    terminal: Any,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultado: ResultadoItem,
    *,
    dry_run: bool = False,
) -> list[tuple[str, str]]:
    """Ramos da árvore da faixa, idênticos ao qobuz (fonte única).

    ``Arquivo`` (métricas reais, nunca o nome do arquivo), ``Origem``
    (``via <provedor da letra>``), ``Letras``, ``Estado`` (só
    existente completado/preservado/incompleto -- o qobuz não tem
    esse estado; a informação não some) e ``Qualidade`` (real
    entregue + aviso de fallback). Sem ramo ``Capa``: a fonte da capa
    fica no COMMENT/resumo e o reuso avisa uma vez só, fora da árvore.
    Sequencial e paralelo alimentam a vista do núcleo a partir
    daqui, sem remontagem duplicada divergente; o terminal é o único
    da execução, recebido de quem chama.
    """
    ramos: list[tuple[str, str]] = []
    if resultado.caminho and not resultado.pulada and not resultado.erro:
        metricas = _metricas_resultado(terminal, resultado)
        if metricas:
            ramos.append(("Arquivo", metricas))
    if settings.lyrics and not dry_run and not resultado.erro:
        if _origem_sem_sincronia(resultado.letra_origem):
            # Sem sincronia não é entrega: sem Origem/provedor.
            ramos.append(("Letras", "sem sincronizada"))
        elif resultado.letra_origem:
            meta = _meta_letra_origem(terminal, settings, resultado.letra_origem)
            letras = " · ".join(parte for parte in meta.split(" · ") if not parte.startswith("via "))
            origem = " · ".join(parte for parte in meta.split(" · ") if parte.startswith("via "))
            if origem:
                ramos.append(("Origem", origem))
            if letras:
                ramos.append(("Letras", letras))
        elif not resultado.pulada:
            ramos.append(
                (
                    "Letras",
                    "sem sincronizada",
                )
            )
    if resultado.estado:
        ramos.append(("Estado", _estado_curto(resultado)))
    if resultado.qualidade_real or resultado.aviso:
        ramos.append(("Qualidade", _qualidade_ramo(resultado)))
    return ramos


def _alimentar_vista(
    terminal: Any,
    titulo: str,
    ramos: list[tuple[str, str]],
    *,
    avisos_ramo: list[tuple[str, str]] | None = None,
) -> None:
    """Alimenta a vista do núcleo com os ramos (paralelo, bloco atômico).

    ``Arquivo`` vira as métricas do ``done``, ``Origem``+``Letras``
    recompõem a meta da letra (o núcleo separa Origem/Letras no
    bloco) e o resto entra como ramo anotado, na ordem dos ramos.
    """
    origem = dict(ramos).get("Origem", "")
    tem_letras = any(rotulo == "Letras" for rotulo, _ in ramos)
    for rotulo, texto in ramos:
        if rotulo == "Arquivo":
            terminal.done(terminal.tail(f"Concluído: {titulo}", texto))
        elif rotulo == "Origem":
            if not tem_letras:
                # Meta só com provedor: Origem não some do bloco.
                terminal.lyrics(terminal.tail("└─ Letras:", texto))
            continue  # senão entra junto da meta de Letras, abaixo
        elif rotulo == "Letras":
            if texto == "nenhuma encontrada":
                terminal.lyrics("└─ Nenhuma letra encontrada")
            else:
                meta = terminal.join_meta(texto, origem)
                terminal.lyrics(terminal.tail("└─ Letras:", meta))
        elif rotulo == "Qualidade":
            for rotulo_aviso, texto_aviso in avisos_ramo or []:
                terminal.anotar_ramo(rotulo_aviso, texto_aviso)
            terminal.anotar_ramo(rotulo, texto)
        else:
            terminal.anotar_ramo(rotulo, texto)
    if not any(rotulo == "Qualidade" for rotulo, _ in ramos):
        for rotulo_aviso, texto_aviso in avisos_ramo or []:
            terminal.anotar_ramo(rotulo_aviso, texto_aviso)


def _marcar_vista_separada(vista: Any) -> None:
    """Marca a vista como já separada, se o núcleo conhece o campo.

    Núcleo publicado (0.10.8/0.10.9) usa ``__slots__`` sem
    ``separada_do_anterior``: gravar quebraria o fecho da faixa
    (Devin PR #95, jobs Windows com o núcleo do PyPI). Sem o
    campo, o prefixo do núcleo publicado manda e nada quebra;
    com ele (editável/novo), nenhum branco é somado ao respiro.
    """
    if vista is not None and hasattr(vista, "separada_do_anterior"):
        vista.separada_do_anterior = True


def _emitir_fecho_faixa(
    terminal: Any,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultado: ResultadoItem,
    *,
    total: int,
    dry_run: bool = False,
    avisos_ramo: list[tuple[str, str]] | None = None,
    indice: str = "",
    separada: bool = False,
    vista: Any = None,
) -> None:
    """Fecha UMA faixa na árvore, à medida que ela conclui (qobuz).

    Bloco atômico do núcleo: ``Concluído: Título`` + ramos
    Arquivo/Origem/Letras/Qualidade (rótulos caem na tela estreita),
    alimentado de ``_ramos_resultado``. Existente/dry-run é aviso
    amarelo ``Pulando: arquivo (qualidade)`` + ramo ``Estado`` curto
    (``completo · capa Apple · letra LrcRed sincronizada``), sem
    fechar árvore; falha é ``Não concluída`` com o erro no ramo.
    ``indice`` é o de exibição (``[02.01]`` etc.); sem ele, o de
    álbum da faixa. Quem chama segura ``_TRAVA_TERMINAL``.

    ``vista`` é a MESMA aberta na largada (``Baixando``): reusá-la
    é o contrato do renderer #137 -- fecho em vista nova fazia o
    núcleo sintetizar um segundo ``Baixando`` antes do
    ``Concluído``. Sem vista (existente sem largada, caminho
    compatível), abre uma agora com o título, p/ o ``Pulando``
    nascer como bloco de faixa (um branco após seção, colado entre
    faixas) e a espera ser nomeada. A vista usada é fechada aqui.
    Nada ordena nem segura o paralelo: o bloco sai com flush na
    conclusão real, na ordem em que acontecer entre faixas.
    """
    posicao = resultado.posicao_lote or 1
    if not indice:
        indice = _indice_exibicao(resultado.faixa, posicao, total, total_discos=_total_discos_plano(plano))
    indice = indice.strip("[]")
    titulo = _titulo_faixa(resultado.faixa)
    if vista is None:
        vista = abrir_vista_faixa(paralelo=True, titulo=titulo, indice=indice, terminal_ui=terminal)
    if separada:
        # Já há respiro acima (viva separada/separador emitido): o
        # núcleo não prefixa outro branco no bloco atômico nem no
        # ``Baixando`` sintetizado de um fecho sem largada.
        _marcar_vista_separada(vista)
        sincronizar_respiro(branco_impresso=True, terminal_ui=terminal)
    # Quiet cala largada/progresso/resumo, nunca falha nem o Estado
    # acionável do existente: a vista única tem quiet ligado e o
    # bloco do núcleo o respeita, então suspende só neste fecho
    # (devin PR #59). Sucesso continua calado. Direto no atributo:
    # ``configure`` do núcleo zeraria o estado de tela do renderer.
    quiet_anterior = bool(getattr(terminal, "quiet", False))
    if quiet_anterior and (resultado.erro or resultado.pulada):
        terminal.quiet = False
        # A largada foi calada pelo quiet: o núcleo não sintetiza
        # um ``Baixando`` agora só porque o fecho suspendeu o quiet
        # p/ mostrar falha/existente.
        if hasattr(vista, "baixando_emitido"):
            vista.baixando_emitido = True
    try:
        with com_vista_faixa(vista, indice, terminal_ui=terminal):
            if resultado.pulada and not resultado.erro:
                nome_arquivo = os.path.basename(resultado.caminho) or titulo
                if dry_run:
                    terminal.skip(f"Dry-run: {titulo}")
                else:
                    # Igual ao qobuz: existente é aviso amarelo com
                    # "Já existe · qualidade"; Estado vai no ramo.
                    detalhe = terminal.join_meta("Já existe", resultado.qualidade_real)
                    terminal.skip(f"Pulando: {nome_arquivo} ({detalhe})")
                if resultado.estado and not dry_run:
                    recuo = len(indice) + 6
                    terminal.detail(
                        terminal.faint(f"{terminal.tree_last()} Estado  {_estado_curto(resultado)}"),
                        indent=recuo,
                    )
                return
            if resultado.erro:
                terminal.anotar_ramo("Erro", resultado.erro)
            elif resultado.estado in ESTADOS_INCOMPLETOS:
                terminal.anotar_ramo("Estado", _estado_curto(resultado))
                if resultado.qualidade_real:
                    terminal.anotar_ramo("Qualidade", _qualidade_ramo(resultado))
            else:
                _alimentar_vista(
                    terminal,
                    titulo,
                    _ramos_resultado(terminal, settings, plano, resultado, dry_run=dry_run),
                    avisos_ramo=avisos_ramo,
                )
            terminal.finish_track_view(
                titulo, success=not resultado.erro and resultado.estado not in ESTADOS_INCOMPLETOS
            )
    finally:
        fechar_vista_faixa(vista, terminal_ui=terminal)
        if quiet_anterior and (resultado.erro or resultado.pulada):
            terminal.quiet = True


def _resumo_lote(
    ap: Apresentacao,
    titulo: str,
    subtitulo: str,
    pasta: str,
    resultados: list[ResultadoItem],
    *,
    dry_run: bool = False,
    decorrido: float | None = None,
    indices: list[str] | None = None,
    contexto: str = "album",
) -> None:
    """Resumo final idêntico ao qobuz (``RESUMO DO ÁLBUM`` etc.).

    Mesmo painel do núcleo via ``summary_downloads``: contadores
    ``Baixadas n/total``/``Já existentes``/``Falhas`` (sem contadores
    extras de estado -- o estado continua no detalhe do item e no
    ramo ``Estado``), tamanho, velocidade e tempo reais, itens só
    com o título e índice de exibição (falhas/existentes sempre
    todos, baixadas resumidas em 5) e qualidade pelo agrupamento do
    agregado real (uniforme uma linha, misto agrupado sem
    ambiguidade, nunca o teto). Sem ``[+]``.
    """
    if quiet_ativo():
        return
    baixadas = [r for r in resultados if r.caminho and not r.pulada and not r.erro]
    puladas = [r for r in resultados if r.pulada and not r.erro]
    falhas = [r for r in resultados if r.erro]
    from deezer_dl.downloads.qualidade import agregado_resumo, aviso_curto

    # Agregado real igual ao dados_resumo do qobuz: baixada sem
    # qualidade real conta como desconhecida; existente só entra com
    # a real conhecida (não inventa pelas outras).
    qualidade, detalhar_qualidade = agregado_resumo(
        [r.qualidade_real or None for r in baixadas] + [r.qualidade_real for r in puladas if r.qualidade_real]
    )
    itens = []
    ordenados = sorted(
        enumerate(resultados, start=1),
        key=lambda par: par[1].posicao_lote or par[0],
    )
    for ordem, resultado in ordenados:
        posicao = resultado.posicao_lote or ordem
        nome = _nome_item_resumo(resultado)
        if resultado.erro:
            status, detalhe = "falha", resultado.erro
        elif resultado.estado in ESTADOS_INCOMPLETOS:
            # Núcleo novo reconhece parcial como atenção; antigo
            # mostraria desconhecido como ok, então vai como falha.
            from deezer_dl.ui.apresentacao import renderer as _renderer_ui

            status = "parcial" if _renderer_ui() is not None else "falha"
            detalhe = _estado_curto(resultado)
        elif resultado.pulada:
            status = "existente"
            if dry_run:
                detalhe = "dry-run"
            elif resultado.estado == "existente completo":
                # Capa/letra já saíram no ramo Estado da faixa.
                detalhe = "completo"
            elif resultado.estado:
                detalhe = _estado_curto(resultado)
            else:
                detalhe = "já existia"
            if detalhar_qualidade and resultado.qualidade_real:
                detalhe = f"{detalhe} · {resultado.qualidade_real}"
        else:
            status = "ok"
            partes = []
            if resultado.estado:
                partes.append(_estado_curto(resultado))
            if detalhar_qualidade:
                # Misto sem ambiguidade: sem prova é desconhecida.
                partes.append(resultado.qualidade_real or "qualidade desconhecida")
            if resultado.aviso:
                partes.append(aviso_curto(resultado.aviso, resultado.qualidade_real))
            detalhe = " · ".join(partes)
        if indices is not None and 1 <= posicao <= len(indices):
            indice_item = indices[posicao - 1]
        else:
            indice_item = _indice_exibicao(resultado.faixa, posicao, len(resultados), contexto=contexto)
        itens.append((nome, status, indice_item, detalhe))
    kind, nome_resumo = _kind_resumo(titulo, subtitulo, resultados)
    total_bytes = sum(r.tamanho_bytes for r in baixadas) or None
    # Motivo repetido (ex.: fallback FLAC_24) agrega uma vez no
    # diagnóstico, sem repetir verboso em cada faixa do resumo.
    from collections import Counter

    avisos = [aviso_curto(r.aviso, r.qualidade_real) for r in resultados if r.aviso and not r.erro]
    repetidos = {aviso for aviso, n in Counter(avisos).items() if aviso and n >= 2}
    diagnostico = ""
    if repetidos:
        diagnostico = " · ".join(f"{aviso} ({Counter(avisos)[aviso]} faixas)" for aviso in sorted(repetidos))
        itens = [
            (
                nome,
                status,
                indice_item,
                " · ".join(
                    parte
                    for parte in detalhe.split(" · ")
                    if not any(parte in aviso or aviso in parte for aviso in repetidos)
                ),
            )
            for nome, status, indice_item, detalhe in itens
        ]
    terminal = ap.terminal
    with _TRAVA_TERMINAL:
        branco_antes = _limpar_linha_transitoria()
        kwargs_resumo: dict[str, Any] = {
            "existing": len(puladas),
            "failed": len(falhas)
            + sum(1 for r in resultados if r.estado in ESTADOS_INCOMPLETOS and not r.erro),
            "elapsed": decorrido,
            "total_bytes": total_bytes,
            "itens": itens,
            "max_itens": 5,
            "qualidade": qualidade,
            "lead": _lead_bloco(branco_antes),
        }
        if diagnostico:
            import inspect

            if "diagnostico" in inspect.signature(terminal.summary_downloads).parameters:
                kwargs_resumo["diagnostico"] = diagnostico
        # Renderer único do núcleo novo; antigo usa a porta do terminal.
        fabrica_renderer = getattr(terminal, "renderer", None)
        if callable(fabrica_renderer):
            fabrica_renderer().resumo_downloads(
                kind, nome_resumo, len(baixadas), len(resultados), **kwargs_resumo
            )
        else:
            terminal.summary_downloads(kind, nome_resumo, len(baixadas), len(resultados), **kwargs_resumo)
        _marcar_bloco_emitido(terminal)


def _kind_resumo(titulo: str, subtitulo: str, resultados: list[ResultadoItem]) -> tuple[str, str]:
    """(``DO ÁLBUM``/``DA PLAYLIST``/``DA FAIXA``/``DO RETRY``, nome).

    Álbum/faixa: ``Artista principal — Título`` (só o principal,
    sem feat., igual à pasta; título com a versão). Sem artista no
    subtítulo, só o título, como antes.
    """
    if titulo in ("Álbum", "Faixa"):
        artista, separador, nome = (subtitulo or "").partition(" -- ")
        if not separador:
            artista, nome = "", subtitulo or ""
        if not nome and resultados:
            nome = _titulo_faixa(resultados[0].faixa)
            artista = artista or resultados[0].faixa.artista_album or resultados[0].faixa.artista
        principal = artista_principal(artista) if artista else ""
        rotulo = "DO ÁLBUM" if titulo == "Álbum" else "DA FAIXA"
        return rotulo, f"{principal} — {nome}" if principal and nome else nome
    if titulo == "Playlist":
        return "DA PLAYLIST", subtitulo
    if titulo == "Retry":
        return "DO RETRY", subtitulo
    # Sync/import: o título já é o nome da coleção.
    return "DA PLAYLIST", titulo


def _capa_do_lote(
    cliente: ClienteDeezer, url: str, settings: settings_mod.Settings, *, prazo_s: float
) -> bytes | None:
    """Imagem de reserva do lote (playlist), dentro da janela dela.

    Abandonável em fio daemon: leitura bloqueada não segura as
    tags além do prazo do lote (devin PR #47).
    """
    if not url or not (settings.embed_art or settings.save_cover_file):
        return None
    if prazo_s <= 0:
        return None  # janela esgotada: nem inicia a transferência
    resultado: dict[str, bytes | None] = {}

    def _rodar() -> None:
        try:
            resultado["conteudo"] = cliente.baixar_capa(url)
        except Exception:
            resultado["conteudo"] = None  # capa é extra

    fio = threading.Thread(target=_rodar, name="dzdl-capa-lote", daemon=True)
    fio.start()
    fio.join(max(0.0, float(prazo_s)))
    if fio.is_alive():
        return None
    return resultado.get("conteudo")


def _aviso_capa_busca(
    capas: dict[str, tuple[bytes, str]],
    avisos: list[str],
    *,
    reserva_deezer: bool = False,
    apple_tentada: bool = False,
) -> str:
    """Aviso único e conciso da capa: fallback nunca em silêncio.

    Sem ramo Capa na árvore (qobuz): Apple vencida/recusada vira
    ``Capa: Deezer · Apple: <motivo>`` uma vez só, agregando os
    álbuns do lote (playlist com vários fallbacks não avisa só o
    primeiro nem repete linha por álbum). Reserva da playlist
    (imagem Deezer do lote) também é fallback quando a Apple foi
    tentada e nenhuma capa de álbum veio -- antes ela entrava
    muda. Abandono por demora/cancelamento soma ao motivo, sem
    esconder o fallback já entregue.
    """
    motivos: list[str] = []
    for _conteudo, origem in capas.values():
        if origem.startswith("Deezer (Apple:"):
            motivo = origem[len("Deezer (Apple:") :].rstrip(")").strip()
            if motivo and motivo not in motivos:
                motivos.append(motivo)
    fallbacks = sum(1 for _c, origem in capas.values() if origem.startswith("Deezer (Apple:"))
    partes: list[str] = []
    if motivos:
        detalhe = "; ".join(motivos[:2])
        if len(motivos) > 2:
            detalhe += f"; +{len(motivos) - 2} motivos"
        if fallbacks > 1:
            detalhe += f" ({fallbacks} álbuns)"
        partes.append(f"Capa: Deezer · Apple: {detalhe}")
    elif reserva_deezer and apple_tentada:
        partes.append("Capa: Deezer · Apple: sem capa utilizável")
    for aviso in avisos:
        limpo = str(aviso or "").strip()
        if limpo and limpo not in partes:
            # ``Capa: busca abandonada...`` soma sem repetir rótulo.
            partes.append(limpo if not partes else limpo.removeprefix("Capa: "))
    if partes:
        return "; ".join(partes)
    if not capas:
        return "Capa: nenhuma encontrada"
    return ""


@fronteira_comando
async def _executar_plano(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    plano: PlanoLote,
    *,
    titulo: str,
    subtitulo: str,
    capa_url: str = "",
    playlist: bool = False,
    contexto: str = "",
    forcar_download: bool | None = None,
    painel_inicial: bool = False,
) -> int:
    ap = _apresentacao(settings)
    dry_run = bool(getattr(args, "dry_run", False))
    # Índice de exibição de cada faixa (qobuz), uma vez por plano:
    # largada, ramos, fecho, existente, erro e resumo usam o mesmo;
    # posicao_lote segue interno p/ JSON/Atalho/fila. Barra/linha
    # viva aprovadas não repetem índice (a largada já identificou).
    contexto_exibicao = _contexto_exibicao(titulo, playlist, plano)
    indices_exibicao = _indices_exibicao(plano, contexto_exibicao)
    # Sync/import: --force é "sem prompt/menu", nunca ordem de
    # substituir áudio existente (prévia apagaria faixa completa).
    plano.forcar = (
        bool(getattr(args, "force", False)) if forcar_download is None else forcar_download
    ) or plano.forcar
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if painel_inicial and not atalho and not settings.progress_json and not _quiet(args):
        # Retry não passa pelo painel de conteúdo: header próprio,
        # mesmo desenho (nome/faixas/qualidade/modo/destino).
        with _TRAVA_TERMINAL:
            branco_antes = _limpar_linha_transitoria()
            ap.terminal.header(
                "RETRY",
                [
                    ("Nome", subtitulo),
                    ("Faixas", str(len(plano.faixas))),
                    ("Qualidade pedida", QUALITY_LABELS[settings.quality]),
                    ("Modo", _rotulo_modo(settings, len(plano.faixas))),
                    ("Destino", destino_relativo(destino_exibicao(settings, plano), settings.directory)),
                ],
                lead=_lead_bloco(branco_antes),
            )
            _marcar_bloco_emitido(ap.terminal)
    # Capa por álbum em paralelo, sobreposta ao download (pipeline):
    # playlist agrupa por álbum, álbum/faixa uma vez; reuso avisa uma
    # única vez (nunca por faixa). A capa só é esperada nas tags.
    capa = None
    buscar_capas = None
    if not dry_run and plano.faixas and (settings.embed_art or settings.save_cover_file):
        from deezer_dl.downloads.capa import capas_do_plano

        def buscar_capas(cancelar: threading.Event | None = None) -> dict[str, tuple[bytes, str]]:
            avisos_capa: list[str] = []
            inicio_capa = time.monotonic()

            def _fonte_capa(fonte: str, teto_s: float) -> None:
                # Viva acompanha a fonte real com o teto dela:
                # Apple vencida vira ``Capa: Deezer · Xs de Ys``,
                # não fica ``Capa: Apple`` até o fim da busca.
                try:
                    if mostrar_linha_viva and plano.faixas:
                        linha_viva.registrar(
                            1, _titulo_faixa(plano.faixas[0]), "Capa", provedor=fonte, teto=teto_s
                        )
                        _mostrar_viva()
                except Exception:
                    pass

            capas = capas_do_plano(
                settings,
                cliente,
                plano.faixas,
                trabalhadores=settings.max_workers,
                salvas=plano.capas_salvas,
                cancelar=cancelar,
                avisos=avisos_capa,
                ao_trocar_fonte=_fonte_capa,
                # Só playlist: capa_url de faixa/álbum é a própria
                # URL Deezer das faixas, não reserva externa --
                # não cortar a Apple HQ por ela (devin PR #47).
                reserva_externa=playlist and bool(capa_url),
            )
            reserva_deezer = False
            if not capas and capa_url and not (cancelar is not None and cancelar.is_set()):
                from deezer_dl.downloads.transferencia import PRAZO_ESPERA_CAPA_S

                janela = PRAZO_ESPERA_CAPA_S - (time.monotonic() - inicio_capa)
                conteudo = _capa_do_lote(cliente, capa_url, settings, prazo_s=max(0.0, janela))
                if conteudo:
                    from deezer_dl.downloads.capa import chave_capa as _chave_capa_lote

                    capas = {_chave_capa_lote(plano.faixas[0]): (conteudo, "Deezer")}
                    reserva_deezer = True
            if not plano.aviso_capa and not (cancelar is not None and cancelar.is_set()):
                # Sem ramo Capa na árvore (qobuz): fallback da Apple
                # p/ Deezer (álbum ou reserva da playlist), abandono
                # e ausência de capa avisam uma vez só, com motivo.
                from deezer_dl.downloads.capa import ordem_fontes

                plano.aviso_capa = _aviso_capa_busca(
                    capas,
                    avisos_capa,
                    reserva_deezer=reserva_deezer,
                    apple_tentada="apple" in ordem_fontes(settings),
                )
            # Busca da capa acabou: a viva Capa: Apple sai e a
            # próxima etapa (áudio/letra) assume o bloco.
            try:
                if mostrar_linha_viva:
                    linha_viva.encerrar_etapa(1, "Capa")
                    _mostrar_viva()
            except Exception:
                pass
            return capas

    total = len(plano.faixas)
    concluidas = 0
    json_concluidas = 0
    iniciou = False
    comecou = time.monotonic()
    # Sequencial = 1 worker efetivo: barra tqdm em linha própria
    # desde a largada + viva de etapa logo abaixo + ramos ao vivo.
    # Paralelo: largadas + bloco atômico na ordem de conclusão,
    # sem barra -- a viva agregada única fica no fim (etapa mais
    # antiga/travada, pronta acima e viva embaixo). A viva nasce
    # com a etapa (capa/letra/áudio nomeados), atualiza
    # provedor/tempo com spinner e só sai substituída pela
    # próxima permanente; árvore final idêntica ao qobuz.
    sequencial = trabalhadores_efetivos(settings, total) == 1
    barra_sequencial = _BarraSequencial()
    quiet = _quiet(args) or quiet_ativo()
    # Barra só em terminal vivo: quiet/pipe/log/JSON (config ou
    # flag) desligam -- tqdm escrevendo em pipe/log polui a saída
    # e mistura com o JSONL (devin PR #28). --quiet também cala
    # linha de progresso/painel/resumo (avisos/erros continuam);
    # progress_json é saída pedida e fica.
    mostrar_progresso = settings.progress_bar and not quiet
    usar_barra = (
        sequencial
        and not atalho
        and not dry_run
        and mostrar_progresso
        and not settings.progress_json
        and _terminal_vivo(demora=False)
    )
    # Linhas humanas de largada/ramos: nunca misturadas ao JSONL nem
    # no quiet (só avisos/erros e o fecho de existente/falha).
    humano = not atalho and not settings.progress_json and not quiet
    # --no-progress (progress_bar=false) igual ao qobuz: só a
    # barra/viva somem; largada e ramos continuam.
    intermediario = humano
    arvore_ao_vivo = sequencial
    # Linha viva de etapas: só terminal humano com progresso ligado
    # (quiet/JSON/Atalho/pipe ficam com vigia/Atalho/JSON próprios).
    mostrar_linha_viva = intermediario and settings.progress_bar and not dry_run and _terminal_vivo()
    linha_viva = _LinhaVivaEtapas(
        total,
        sequencial=sequencial,
        accent_escape=ap.terminal.accent.escape if getattr(ap.terminal, "cor_ligada", False) else "",
        respiro_capa=True,
    )

    def _indice_atual_seq() -> int | None:
        if not sequencial:
            return None
        for posicao in range(1, total + 1):
            if posicao not in _fechadas:
                return posicao
        return None

    def _desenhar_linha_viva() -> None:
        if mostrar_linha_viva:
            linha_viva.desenhar(indice_atual=_indice_atual_seq())

    def _mostrar_viva() -> None:
        """Viva única no lugar certo: barra, etapa ou demora.

        Etapa devida manda no bloco; sem etapa devida, a demora
        devida (MusicBrainz/capa/letra de outra faixa) assume o
        mesmo bloco -- nunca as duas, nunca nenhuma com espera
        vencida. Com barra ativa, a etapa vai abaixo dela e a
        demora não disputa.
        """
        if not mostrar_linha_viva:
            return
        # A viva de etapas nomeia etapa/provedor/tempo: a vigia de
        # faixa aberta do núcleo (#137) cede a linha única p/ ela
        # (e assume sozinha se esta parar -- display não congela).
        adiar_viva_faixa()
        # Só suprime áudio enquanto a barra realmente está ativa.
        # Se o tqdm falhar ao iniciar, a linha viva é a alternativa.
        linha_viva.ocultar_audio = usar_barra and barra_sequencial.ativa
        if usar_barra and barra_sequencial.ativa:
            barra_sequencial.definir_etapa(linha_viva.texto(indice_atual=_indice_atual_seq()))
        else:
            _desenhar_linha_viva()
            if not linha_viva._visivel and _dono_stderr() not in ("barra", "etapa"):
                _tick_vigia_demora()

    linha_viva.ao_repor = _mostrar_viva
    linha_viva.ocultar_audio = usar_barra

    # Estado da árvore por posição: ramos da letra podem chegar
    # antes do fim do áudio (sem pipeline) e esperam o ramo
    # ``Áudio transferido`` -- a ordem da árvore é a do qobuz.
    _arvore: dict[int, dict[str, Any]] = {}
    # Vista do renderer único por posição, da largada ao fecho
    # (sequencial e paralelo): coerência Baixando -> Concluído e
    # viva de espera nomeando a faixa, sem ordenar entre faixas.
    _vistas: dict[int, Any] = {}
    _fechadas: set[int] = set()
    _letra_etapa: dict[int, tuple[str, bool, bool]] = {}
    _tags_erro: set[int] = set()

    def _estado_arvore(posicao: int) -> dict[str, Any]:
        return _arvore.setdefault(posicao, {"audio": False, "aberto": False, "pendentes": [], "vista": None})

    def _ramo_seq(posicao: int, kind: str, mensagem: str) -> None:
        """Ramo ao vivo do sequencial (``├─``), na vista única da faixa.

        A mesma vista do núcleo acompanha a faixa do primeiro ramo ao
        fecho (``aberto``/áudio/letras persistem entre callbacks, que
        podem vir de fios diferentes -- a trava serializa e a vista é
        reposta no contexto de cada chamada), sem remontar uma vista
        nova por ramo. Índice é o de exibição do plano.
        """
        with _TRAVA_TERMINAL:
            barra_sequencial.fechar(redesenhar=False)
            _limpar_linha_transitoria()
            terminal = ap.terminal
            estado = _estado_arvore(posicao)
            indice = indices_exibicao[posicao - 1] if 1 <= posicao <= len(indices_exibicao) else ""
            vista = _vistas.get(posicao)
            if vista is None:
                # Ramo antes da largada (letra pré-buscada): abre a
                # vista agora; a largada/fecho reusam a mesma.
                vista = abrir_vista_faixa(paralelo=False, indice=indice, terminal_ui=terminal)
                _vistas[posicao] = vista
                # Baixando já abriu/separou o bloco da faixa: ramo
                # cola nele, sem branco interno do núcleo.
                _marcar_vista_separada(vista)
            estado["vista"] = vista
            try:
                with com_vista_faixa(vista, indice, terminal_ui=terminal):
                    if kind == "lyrics":
                        terminal.lyrics(mensagem)
                    elif kind == "done":
                        terminal.done(mensagem)
                    elif kind == "anotar":
                        rotulo, _, texto = mensagem.partition("\x00")
                        terminal.anotar_ramo(rotulo, texto)
                    elif kind == "finish_ok":
                        terminal.finish_track_view(mensagem, success=True)
                    elif kind == "finish_erro":
                        terminal.finish_track_view(mensagem, success=False)
                    else:  # warn/error com ramo
                        for linha in terminal.tagged_lines(kind, mensagem):
                            terminal.emit(linha)
            finally:
                if kind in ("finish_ok", "finish_erro"):
                    # Só o fecho encerra a vista (sai da viva do
                    # núcleo); ramo intermediário mantém a faixa
                    # aberta p/ a espera ser nomeada.
                    fechar_vista_faixa(vista, terminal_ui=terminal)
                    _vistas.pop(posicao, None)
            if kind in ("finish_ok", "finish_erro"):
                estado["vista"] = None
                estado["aberto"] = False
                # Bloco de faixa fechou: nenhum branco entre faixas.
            else:
                estado["aberto"] = True

    def inicio(indice: int, faixa: Faixa) -> None:
        # Largada igual ao qobuz: [01/03] Baixando: título (accent),
        # sem nota de reuso da capa no tail nem sufixo de posição. O
        # índice é o de exibição (álbum [01/03]/[02.01], avulsa
        # [03/12] ou [03], playlist [01/20]); posicao_lote é interno.
        # No paralelo as largadas saem conforme o worker pega a faixa,
        # sem ordenação/fila de exibição entre faixas (#137).
        nonlocal iniciou
        if not intermediario:
            return
        from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

        _marco_debug("terminal-largada-inicio", f"posicao={indice + 1}")
        with _TRAVA_TERMINAL:
            if not iniciou:
                _respiro()
                iniciou = True
                linha_viva.respiro_capa = False
            _limpar_linha_transitoria()
            terminal = ap.terminal
            posicao = indice + 1
            # Vista única da faixa, aberta na largada com título e
            # índice: o fecho reusa a mesma (sem Baixando duplicado
            # sintetizado pelo núcleo) e a espera é nomeada na
            # viva. No paralelo nada segura a largada: sai com
            # flush à medida que o worker pega a faixa.
            vista = _vistas.get(posicao)
            if vista is None:
                vista = abrir_vista_faixa(
                    paralelo=not sequencial,
                    titulo=_titulo_faixa(faixa),
                    indice=indices_exibicao[indice],
                    terminal_ui=terminal,
                )
                _vistas[posicao] = vista
            with com_vista_faixa(vista, indices_exibicao[indice], terminal_ui=terminal):
                terminal.progress(f"{'Simulando' if dry_run else 'Baixando'}: {_titulo_faixa(faixa)}")
            if mostrar_linha_viva:
                # Áudio nomeado desde a largada: travamento antes
                # do primeiro byte (catálogo/existente/capa) nunca
                # é silêncio; capa/letra mais antigas mandam na
                # viva agregada até terminarem.
                linha_viva.registrar(
                    posicao,
                    _titulo_faixa(faixa),
                    "Áudio",
                    provedor="Deezer",
                    motivo="" if settings.preview else "resolvendo stream",
                )
            if usar_barra:
                # Barra desde o início, em linha própria: antes do
                # primeiro byte ela já mostra vida, com a viva da
                # etapa logo abaixo.
                barra_sequencial.iniciar(indice)
            _marco_debug(
                "largada-barra",
                f"faixa={faixa.id} barra={bool(usar_barra)} viva={bool(mostrar_linha_viva)}",
            )
            _mostrar_viva()

    def progresso(resultado: ResultadoItem) -> None:
        nonlocal concluidas
        concluidas += 1
        if atalho or not resultado.posicao_lote:
            return
        linha_viva.encerrar_etapa(resultado.posicao_lote, "Áudio")
        with _TRAVA_TERMINAL:
            barra_sequencial.fechar(redesenhar=False)
        if not humano or not arvore_ao_vivo:
            _mostrar_viva()
            return
        posicao = resultado.posicao_lote
        estado = _estado_arvore(posicao)
        if resultado.caminho and not resultado.pulada and not resultado.erro:
            # Ramo do áudio antes dos ramos da letra já chegados.
            metricas = _metricas_resultado(ap.terminal, resultado)
            _ramo_seq(
                posicao,
                "done",
                ap.terminal.tail(f"Concluído: {_titulo_faixa(resultado.faixa)}", metricas),
            )
            estado["audio"] = True
            pendentes, estado["pendentes"] = estado["pendentes"], []
            for kind, mensagem in pendentes:
                _ramo_seq(posicao, kind, mensagem)
            _mostrar_viva()
        else:
            # Existente/falha: ramos da letra não abrem árvore (o
            # fecho é o aviso de pulada/erro, igual ao qobuz).
            estado["pendentes"] = []

    def concluido(resultado: ResultadoItem) -> None:
        """Fecha a faixa na ordem de conclusão real (pós-letra)."""
        nonlocal json_concluidas
        posicao = resultado.posicao_lote or 0
        if posicao in _fechadas:
            return
        _fechadas.add(posicao)
        linha_viva.limpar(posicao)
        if atalho:
            return
        # Etapa final da letra sem origem gravada (dublê/compatível):
        # o provedor/sincronia reais entram no bloco mesmo assim.
        if not resultado.letra_origem and posicao in _letra_etapa:
            provedor, sincronizada, traducao = _letra_etapa[posicao]
            # Tradução da etapa não some no fecho: sem ela o ramo
            # perdia o ``BILINGUAL`` idêntico ao qobuz.
            resultado.letra_origem = (
                f"{provedor} · {'sincronizada' if sincronizada else 'sem sincronização'}"
                + (" · tradução" if traducao else "")
            )
        if settings.progress_json and not atalho:
            # JSONL puro pós-letra/auditoria: parcial de letra sai
            # como parcial, nunca como baixada (devin PR #104).
            json_concluidas += 1
            print(
                json.dumps(
                    {
                        "evento": "faixa_concluida",
                        "indice": json_concluidas,
                        "posicao": posicao,
                        "total": total,
                        "id": resultado.faixa.id,
                        "titulo": resultado.faixa.titulo,
                        "estado": "falha"
                        if resultado.erro
                        else "parcial"
                        if resultado.estado in ESTADOS_INCOMPLETOS
                        else "existente"
                        if resultado.pulada
                        else "baixada",
                        "qualidade_real": resultado.qualidade_real,
                        "erro": resultado.erro,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return
        if quiet and not (resultado.pulada or resultado.erro):
            return
        titulo = _titulo_faixa(resultado.faixa)
        with _TRAVA_TERMINAL:
            barra_sequencial.fechar(redesenhar=False)
            branco_antes = _limpar_linha_transitoria()
            if not arvore_ao_vivo or resultado.pulada or dry_run:
                _emitir_fecho_faixa(
                    ap.terminal,
                    settings,
                    plano,
                    resultado,
                    total=total,
                    dry_run=dry_run,
                    avisos_ramo=(
                        [("Tags", "não completaram; ação: tags --force")]
                        if posicao in _tags_erro and not resultado.erro
                        else []
                    ),
                    indice=indices_exibicao[posicao - 1] if 1 <= posicao <= total else "",
                    separada=branco_antes,
                    # Mesma vista da largada: fecho sem Baixando
                    # duplicado, à medida que conclui (sem fila).
                    vista=_vistas.pop(posicao, None),
                )
                _mostrar_viva()  # pronta acima, viva da próxima colada
                return
            if resultado.erro:
                terminal = ap.terminal
                # Erro dentro da vista da faixa: bloco de faixa, sem
                # armar respiro de seção p/ o próximo Baixando.
                with com_vista_faixa(
                    _vistas.get(posicao),
                    indices_exibicao[posicao - 1] if 1 <= posicao <= total else "",
                    terminal_ui=terminal,
                ):
                    terminal.error(f"Erro: {resultado.erro}")
                if not _estado_arvore(posicao)["aberto"]:
                    # Sem ramo aberto não há finish: fecha a vista.
                    fechar_vista_faixa(_vistas.pop(posicao, None), terminal_ui=terminal)
                if _estado_arvore(posicao)["aberto"]:
                    _ramo_seq(posicao, "finish_erro", titulo)
                _mostrar_viva()
                return
            # Estado/Qualidade do fecho vêm da mesma fonte única de
            # ramos do paralelo (Arquivo/Letras já saíram ao vivo).
            for rotulo, texto in _ramos_resultado(ap.terminal, settings, plano, resultado):
                if rotulo in ("Estado", "Qualidade"):
                    _ramo_seq(posicao, "anotar", f"{rotulo}\x00{texto}")
            _ramo_seq(
                posicao,
                "finish_erro" if resultado.estado in ESTADOS_INCOMPLETOS else "finish_ok",
                titulo,
            )
            _mostrar_viva()

    # Atalho: plano registrado antes do pool fixa a ordem total;
    # cada etapa real (Download/Capa/Letra/provedor+sincronia/Tags)
    # entra no buffer do seu item, mesmo com workers em paralelo.
    plano_atalho = atalho_mod.EMISSOR.registrar_plano(total) if atalho and total else -1

    def _nome_faixa(faixa: Faixa) -> str:
        return f"{faixa.artista} — {faixa.titulo or faixa.id}".strip(" —")

    def etapa(indice0: int, faixa: Faixa, texto: str) -> None:
        # Índice vem do plano (posição do worker), nunca de
        # id(objeto): playlist que repete o mesmo objeto Faixa
        # marcava todas as repetições na primeira posição.
        indice = indice0 + 1
        if indice < 1 or indice > total:
            return
        nome = _nome_faixa(faixa)
        if texto == "letra:fim-busca":
            if not atalho and mostrar_linha_viva:
                linha_viva.encerrar_fonte(indice)
                _mostrar_viva()
            return
        if texto.startswith(("letra:buscando:", "letra:timeout:")):
            # Transitório do provedor: terminal vira linha viva
            # (etapa/provedor/tempo) já na largada da fonte; Atalho já
            # mostra a etapa Letra e o provedor final, sem tela
            # repetida por fonte da cascata.
            if not atalho and mostrar_linha_viva:
                partes_fonte = texto.split(":")
                rotulo_fonte = partes_fonte[2] if len(partes_fonte) > 2 else "provedor"
                try:
                    teto_fonte = float(partes_fonte[3]) if len(partes_fonte) > 3 else 0.0
                except ValueError:
                    teto_fonte = 0.0
                if texto.startswith("letra:timeout:"):
                    linha_viva.timeout(indice, _titulo_faixa(faixa), rotulo_fonte, teto_fonte)
                else:
                    linha_viva.provedor(indice, _titulo_faixa(faixa), rotulo_fonte, teto_fonte)
                _mostrar_viva()
            return
        if not atalho:
            # Terminal idêntico ao qobuz: no sequencial, ramos ao
            # vivo da árvore (Letras em cinza,
            # dentro da árvore); no paralelo, nada permanente --
            # o resultado entra no bloco atômico do fecho e a
            # demora é a linha viva única de etapas.
            if texto in ("capa", "tags"):
                if mostrar_linha_viva:
                    if texto == "capa":
                        # Capa Apple é a etapa viva (sem ramo Capa
                        # na árvore); Deezer só se ela é a fonte.
                        prioridade = str(getattr(settings, "cover_priority", "apple,deezer"))
                        provedor_capa = (
                            "Apple"
                            if getattr(settings, "og_cover", True)
                            and prioridade.split(",")[0].strip() == "apple"
                            else "Deezer"
                        )
                        linha_viva.registrar(
                            indice,
                            _titulo_faixa(faixa),
                            "Capa",
                            provedor=provedor_capa,
                            teto=(
                                PRAZO_BUSCA_CAPA_APPLE_S
                                if provedor_capa == "Apple"
                                else PRAZO_TRANSFERENCIA_CAPA_S
                            ),
                        )
                    else:
                        linha_viva.encerrar_etapa(indice, "Capa")
                        linha_viva.registrar(indice, _titulo_faixa(faixa), "Tags")
                    _mostrar_viva()
                return
            if texto == "download":
                if mostrar_linha_viva:
                    linha_viva.encerrar_etapa(indice, "Capa")
                    linha_viva.encerrar_etapa(indice, "Pausa")
                    linha_viva.registrar(indice, _titulo_faixa(faixa), "Áudio", provedor="Deezer")
                    _mostrar_viva()
                return
            if texto.startswith("delay:"):
                if mostrar_linha_viva:
                    try:
                        espera = float(texto.split(":", 1)[1])
                    except ValueError:
                        espera = 0.0
                    linha_viva.registrar(indice, _titulo_faixa(faixa), "Pausa", teto=espera)
                    _mostrar_viva()
                return
            if texto.startswith("letra: "):
                linha_viva.encerrar_etapa(indice, "Letra")
                partes = texto.split(":", 1)[1].strip().split("|")
                provedor = partes[0] or "provedor"
                sincronizada = "sincronizada" in partes
                traducao = "traducao" in partes
                _letra_etapa[indice] = (provedor, sincronizada, traducao)
                if humano and arvore_ao_vivo and not dry_run:
                    meta = _meta_letra(ap.terminal, settings, provedor, sincronizada, traducao)
                    mensagem = ap.terminal.tail("└─ Letras:", meta)  # título já saiu no Baixando
                    estado = _estado_arvore(indice)
                    if estado["audio"]:
                        _ramo_seq(indice, "lyrics", mensagem)
                    else:
                        estado["pendentes"].append(("lyrics", mensagem))
                _mostrar_viva()
                return
            if texto in ("letra:sem", "letra:sem-sync"):
                linha_viva.encerrar_etapa(indice, "Letra")
                if humano and arvore_ao_vivo and not dry_run:
                    mensagem = "└─ Letras: sem sincronizada"
                    estado = _estado_arvore(indice)
                    if estado["audio"]:
                        _ramo_seq(indice, "warn", mensagem)
                    else:
                        estado["pendentes"].append(("warn", mensagem))
                _mostrar_viva()
                return
            if texto == "letra:inicio":
                # Sem ramo "Procurando letras": se demorar, a viva
                # mostra e dá lugar à linha "Letras:".
                if mostrar_linha_viva:
                    linha_viva.registrar(indice, _titulo_faixa(faixa), "Letra")
                _mostrar_viva()
                return
            if texto.startswith("tags:erro:"):
                linha_viva.encerrar_etapa(indice, "Tags")
                # Letra gravada, tags falharam: diz a etapa certa,
                # nunca "Sem letra" (falso erro).
                _tags_erro.add(indice)
                if humano and arvore_ao_vivo and not dry_run:
                    mensagem = "├─ Tags: não completaram; ação: tags --force"
                    estado = _estado_arvore(indice)
                    if estado["audio"]:
                        _ramo_seq(indice, "warn", mensagem)
                    else:
                        estado["pendentes"].append(("warn", mensagem))
                _mostrar_viva()
                return
            return

        if plano_atalho < 0:
            return
        if texto == "letra:inicio":
            atalho_mod.EMISSOR.etapa_item(plano_atalho, indice, total, nome, "Letra")
        elif texto in ("letra:sem", "letra:sem-sync"):
            atalho_mod.EMISSOR.etapa_item(plano_atalho, indice, total, nome, "Sem letra", terminal=False)
        elif texto.startswith("letra:"):
            partes = texto.split(":", 1)[1].strip().split("|")
            atalho_mod.EMISSOR.etapa_letra_item(
                plano_atalho,
                indice,
                total,
                nome,
                partes[0],
                sincronizada="sincronizada" in partes,
                traducao="traducao" in partes,
            )
        elif texto in ("download", "capa", "tags"):
            atalho_mod.EMISSOR.etapa_item(
                plano_atalho,
                indice,
                total,
                nome,
                {"download": "Download", "capa": "Capa", "tags": "Tags"}[texto],
            )
        elif texto.startswith("delay:"):
            # Pausa conhecida do --delay também no Atalho: tela de
            # espera com o tempo, nunca silêncio nem heartbeat.
            segundos = texto.split(":", 1)[1].strip()
            atalho_mod.EMISSOR.etapa_item(
                plano_atalho, indice, total, nome, f"aguardando {segundos}s", terminal=False
            )

    # Progresso real da transferência (bytes/velocidade/ETA/tentativa).
    # Terminal sequencial: barra tqdm em linha própria igual ao
    # qobuz, viva da etapa embaixo. Paralelo: sem barra, viva
    # agregada única no fim com Áudio/%/stall/retry da mais
    # antiga. JSON estruturado e Atalho (marcos de 25% e espera
    # de retry) seguem como antes, sem viva.
    marcos_atalho: set[tuple[int, int]] = set()

    def progresso_download(indice: int, faixa: Faixa, prog: ProgressoTransferencia) -> None:
        if settings.progress_json and not atalho:
            print(
                json.dumps(
                    {
                        "evento": "download_progresso",
                        "indice": indice + 1,
                        "total": total,
                        "id": faixa.id,
                        "titulo": faixa.titulo,
                        "baixados": prog.baixados,
                        "total_bytes": prog.total,
                        "velocidade_bps": round(prog.velocidade_bps),
                        "eta_s": round(prog.eta_s, 1) if prog.eta_s is not None else None,
                        "tentativa": prog.tentativa,
                        "total_tentativas": prog.total_tentativas,
                        "estado": prog.estado,
                        "motivo": prog.motivo,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return
        if not atalho:
            if mostrar_linha_viva:
                if prog.estado == "concluido":
                    linha_viva.encerrar_etapa(indice + 1, "Áudio")
                else:
                    linha_viva.atualizar_audio(indice + 1, _titulo_faixa(faixa), prog)
            if usar_barra:
                _mostrar_viva()
                barra_sequencial.atualizar(indice, prog)
            elif prog.estado == "aguardando":
                _mostrar_viva()  # retry/stall nomeado já, sem tick
            return
        nome = f"{faixa.artista} — {faixa.titulo}".strip(" —") or faixa.id
        if prog.estado == "aguardando":
            if prog.motivo in ("resolvendo stream", "conectando"):
                return  # fase inicial: Atalho já mostra Download
            chave = (indice, -prog.tentativa)
            if chave not in marcos_atalho:
                marcos_atalho.add(chave)
                atalho_mod.EMISSOR.tela(
                    indice + 1, total, nome, f"aguardando {prog.tentativa}/{prog.total_tentativas}"
                )
            return
        if prog.fracao is not None:
            marco = int(prog.fracao * 4)  # 25/50/75/100%
            if marco and (indice, marco) not in marcos_atalho:
                marcos_atalho.add((indice, marco))
                atalho_mod.EMISSOR.tela(indice + 1, total, nome, f"baixando {marco * 25}%")

    def tick_progresso() -> None:
        # Tick periódico (2x/s): spinner, tempo, sem-dados/
        # sem-resposta e troca de provedor atualizam na viva
        # (abaixo da barra no sequencial, agregada no fim no
        # paralelo) sem esperar byte/evento novo.
        if usar_barra and barra_sequencial.ativa:
            barra_sequencial.vigiar_sem_dados()
        _mostrar_viva()

    # Relógio próprio da viva, fora do laço do plano: no a-Shell a
    # etapa Apple congelava spinner/tempo (``[/] Capa: Apple · 2s
    # de 15s`` parado no vídeo) porque o redesenho dependia só da
    # tarefa assíncrona do plano -- laço ocupado/bloqueado ou vigia
    # de demora na frente e a viva não andava, mesmo com a busca
    # viva em fio daemon. Um fio daemon curto ticka a mesma viva
    # (deduplicada por texto, trava do terminal serializa) e para
    # antes do fecho, sem redesenhar depois de apagada. Atalho/
    # JSON/quiet/pipe não têm viva: nenhum fio nasce.
    parar_relogio_viva = threading.Event()
    relogio_viva: threading.Thread | None = None
    if mostrar_linha_viva:

        def _relogio_viva() -> None:
            while not parar_relogio_viva.wait(0.5):
                try:
                    tick_progresso()
                except Exception:
                    pass  # tela nunca derruba o download

        relogio_viva = threading.Thread(target=_relogio_viva, name="dzdl-linha-viva", daemon=True)
        relogio_viva.start()

    def _parar_relogio_viva() -> None:
        parar_relogio_viva.set()
        linha_viva.apagar()  # encerrada: tick tardio não redesenha
        if relogio_viva is not None:
            relogio_viva.join(timeout=2)

    def antes_do_audio() -> None:
        from deezer_dl.downloads.downloader import preparar_album
        from deezer_dl.nucleo.debug_etapas import etapa as _etapa_debug

        with _etapa_debug("capa-booklet"):
            origem, booklet = preparar_album(settings, plano)
        if not humano or not (origem or booklet):
            return
        # Capa salva nasce na linha da viva Capa: Apple, sem pular
        # linha -- e sem encerrar a viva das etapas seguintes.
        linha_viva.encerrar_etapa(1, "Capa")
        linha_viva.sumir()
        with _TRAVA_TERMINAL:
            _respiro()
            if origem:
                ap.terminal.ok(f"Capa salva   cover.jpg · {origem}")
            if booklet:
                ap.terminal.step("Gerando Digital Booklet...")
                ap.terminal.ok(f"└─ Concluído: {booklet} (Credits & Review)")
            # Capa/Booklet são seção do renderer (#137): exatamente
            # um branco entre o Concluído do Booklet e o primeiro
            # Baixando, nenhum entre blocos de faixa.

    if atalho and total:
        primeira = plano.faixas[0]
        atalho_mod.EMISSOR.tela(1, total, f"{primeira.artista} — {primeira.titulo}".strip(" —"), "baixando")
    global _LINHA_ETAPAS_ATUAL
    _LINHA_ETAPAS_ATUAL = linha_viva if mostrar_linha_viva else None
    try:
        resultados = await chamar(
            baixar_plano,
            settings,
            cliente,
            plano,
            capa=capa,
            dry_run=dry_run,
            progresso=progresso,
            concluido=concluido,
            etapa=etapa,
            buscar_capas=buscar_capas,
            antes_do_audio=antes_do_audio,
            inicio=inicio,
            progresso_download=progresso_download,
            tick_progresso=tick_progresso,
            aviso=(lambda texto: _aviso(texto)) if humano else None,
        )
    except BaseException:
        _parar_relogio_viva()
        barra_sequencial.fechar(redesenhar=False)
        linha_viva.apagar()
        # Nenhuma vista órfã na viva do núcleo após Ctrl+C/erro.
        for _vista_aberta in list(_vistas.values()):
            fechar_vista_faixa(_vista_aberta, terminal_ui=ap.terminal)
        _vistas.clear()
        _LINHA_ETAPAS_ATUAL = None
        _limpar_linha_transitoria()
        if plano_atalho >= 0:
            atalho_mod.EMISSOR.liberar_plano(plano_atalho)
        raise
    _parar_relogio_viva()
    barra_sequencial.fechar(redesenhar=False)
    linha_viva.apagar()
    _LINHA_ETAPAS_ATUAL = None
    _limpar_linha_transitoria()
    if getattr(plano, "capa_demorou_antes_audio", False) and not plano.aviso_capa:
        # Timeout antes do áudio (30 s, igual qobuz): aviso único
        # no fecho, com a fonte real se a capa chegou tardia.
        origem_tardia = ""
        if plano.capas:
            origem_tardia = next(iter(plano.capas.values()))[1]
        plano.aviso_capa = (
            f"Capa: chegou depois de 30s ({origem_tardia})"
            if origem_tardia
            else "Capa: demorou mais de 30s; seguindo sem esperar"
        )
    if plano.aviso_capa:
        # Abandono de capa nunca silencioso, uma vez, na superfície
        # certa: Atalho texto puro, JSONL estruturado, terminal aviso.
        if atalho:
            # Sem repetir o rótulo: ``Aviso: Capa — Deezer · Apple: ...``.
            atalho_mod.registrar_aviso("Capa", plano.aviso_capa.removeprefix("Capa: "))
        elif settings.progress_json:
            print(
                json.dumps({"evento": "aviso", "mensagem": plano.aviso_capa}, ensure_ascii=False),
                flush=True,
            )
        elif not quiet:
            _aviso(plano.aviso_capa)
    if atalho and plano_atalho >= 0:
        for indice, resultado in enumerate(resultados, start=1):
            terminal = (
                "Falha"
                if resultado.erro
                else (
                    "Incompleto"
                    if resultado.estado in ESTADOS_INCOMPLETOS
                    else ("Simulação" if dry_run else ("Já existia" if resultado.pulada else "Pronta ✓"))
                )
            )
            atalho_mod.EMISSOR.etapa_item(
                plano_atalho,
                indice,
                total,
                _nome_faixa(resultado.faixa),
                terminal,
                terminal=True,
            )
        atalho_mod.EMISSOR.liberar_plano(plano_atalho)
    if plano.capas and capa is None:
        capa, plano.capa_origem = next(iter(plano.capas.values()))
    if not dry_run:
        await em_fio(
            gravar_capa_e_sentinela,
            settings,
            plano,
            resultados,
            capa,
            sentinela=not getattr(args, "no_sentinel", False),
            contexto=contexto or plano.contexto or (f"playlist:{subtitulo}" if playlist else ""),
            preview=settings.preview,
        )
        # Relatórios iguais aos irmãos (.report.json/report.html/
        # collection_index.jsonl) + histórico da biblioteca; extra,
        # nunca muda o resultado (aviso conciso na superfície certa).
        from deezer_dl.biblioteca.catalogo import gravar_relatorios_download, registrar_historico

        aviso_relatorio = await chamar(
            gravar_relatorios_download,
            settings,
            plano,
            resultados,
            titulo=titulo,
            subtitulo=subtitulo,
        )
        if aviso_relatorio and not atalho and not quiet:
            _aviso(aviso_relatorio)
        await em_fio(
            registrar_historico,
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(),
            "download",
            pasta=plano.pasta,
            detalhe=(
                f"{titulo}: "
                f"{sum(1 for r in resultados if not r.erro and getattr(r, 'estado', '') not in ESTADOS_INCOMPLETOS)}"
                f"/{len(resultados)} faixa(s)"
            ),
        )
        if playlist and not getattr(args, "no_m3u", False) and not settings.no_m3u:
            await em_fio(_gravar_m3u, plano, resultados, settings)
        await chamar(_eventos_e_hooks, args, settings, plano, resultados, titulo=titulo, subtitulo=subtitulo)
    if atalho:
        atalho_mod.registrar(resultados)
    else:
        # A árvore já saiu faixa a faixa, na ordem de conclusão
        # (``concluido``); aqui só fecha quem um caminho compatível
        # não avisou, nunca duplicando o bloco.
        for resultado in resultados:
            if resultado.posicao_lote not in _fechadas:
                concluido(resultado)
        if not settings.progress_json and not quiet:
            _resumo_lote(
                ap,
                titulo,
                subtitulo,
                plano.pasta,
                resultados,
                dry_run=dry_run,
                decorrido=time.monotonic() - comecou,
                indices=indices_exibicao,
                contexto=contexto_exibicao,
            )
    if not dry_run and not atalho:
        await chamar(_apos_download, args, settings, plano.pasta)
    # Incompleto/corrompido sem erro de transferência também não é
    # sucesso: código 1 mantém o item na fila p/ retry (devin).
    incompletos = any(getattr(r, "estado", "") in ESTADOS_INCOMPLETOS for r in resultados)
    return 1 if any(r.erro for r in resultados) or (incompletos and not dry_run) else 0


@fronteira_comando
async def _apos_download(args: argparse.Namespace, settings: settings_mod.Settings, pasta: str) -> None:
    """``--abrir-pasta``/``--notificar`` (opt-in) ao fim do download.

    Notificação também liga com ``notificar=true`` no config.ini.
    Falha de qualquer um nunca muda o resultado do download; no
    iOS/a-Shell não há rota e o aviso diz a pasta, conciso.
    """
    if getattr(args, "abrir_pasta", False):
        if not await chamar(_abrir_pasta, pasta):
            _aviso(f"Pasta: não consegui abrir neste sistema; ela é {pasta}")
    if getattr(args, "notificar", False) or settings.notificar:
        try:
            from ultra_core.plataforma import notificar

            await em_fio(notificar, "deezer-dl-ultra", "Download concluído.", habilitado=True)
        except Exception:
            pass


@fronteira_comando
async def _abrir_pasta(pasta: str) -> bool:
    """Abre a pasta no gerenciador do sistema; False sem rota (iOS)."""
    import shutil

    if paths_mod.eh_ios():
        return False
    if sys.platform.startswith("win"):
        comando = ["explorer", pasta]
    elif sys.platform == "darwin":
        comando = ["open", pasta]
    elif shutil.which("xdg-open"):
        comando = ["xdg-open", pasta]
    elif shutil.which("termux-open"):
        comando = ["termux-open", pasta]
    else:
        return False
    try:
        await executar_subprocesso(comando, timeout=10)
        return True
    except (OSError, asyncio.TimeoutError, TimeoutError):
        return False


def _gravar_m3u(
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    settings: settings_mod.Settings | None = None,
) -> None:
    nomes = nomes_m3u_colecao(settings, plano, resultados)
    if not nomes and plano.m3u_ordem:
        # Retry: regenera da ordem completa da playlist, nunca só do
        # subconjunto recuperado (as já baixadas continuam no M3U).
        nomes = [nome for nome in plano.m3u_ordem if os.path.isfile(os.path.join(plano.pasta, nome))]
        for resultado in resultados:
            if resultado.caminho and not resultado.erro:
                nome = os.path.relpath(resultado.caminho, plano.pasta)
                if nome not in nomes:
                    nomes.append(nome)
    elif not nomes:
        nomes = [os.path.relpath(r.caminho, plano.pasta) for r in resultados if r.caminho and not r.erro]
    if not nomes:
        return
    try:
        os.makedirs(plano.pasta, exist_ok=True)
        with open(
            os.path.join(plano.pasta, "playlist.m3u"),
            "w",
            encoding="utf-8",
        ) as fh:
            fh.write("\n".join(["#EXTM3U", *nomes]) + "\n")
    except OSError:
        pass


# Sessão de automação da execução (hooks/webhook/ntfy/rescan):
# criada no primeiro lançamento e fechada uma vez no fim do comando
# (main), para --on-finish/ntfy/rescan rodarem uma vez só, mesmo com
# vários alvos/álbuns. Dry-run nunca cria nem dispara.
_SESSAO_AUTOMACAO: automacao_mod.Sessao | None = None
_SESSAO_OK = True


def _avisar_hook(mensagem: str, *, info: bool = False) -> None:
    # No Atalho o resultado é só o resumo em texto puro: aviso de
    # hook não vaza para a tela de 32 nem para o resumo.
    if atalho_mod.ativo():
        return
    if info:
        _linha(mensagem)
    else:
        _aviso(mensagem)


_AVISOS_AUTOMACAO: set[str] = set()


def _sessao_automacao(
    args: argparse.Namespace, settings: settings_mod.Settings
) -> tuple[automacao_mod.Sessao, automacao_mod.ConfigHooks] | None:
    """Sessão única + config efetiva DESTE lançamento.

    A sessão agrega e fecha uma vez (on_finish/rescan); já
    on_complete/on_error/webhook/ntfy do lançamento usam a config
    do item atual -- dois itens da fila com --on-complete
    diferentes executam cada um o seu, não o do primeiro.
    """
    global _SESSAO_AUTOMACAO
    cfg, avisos = automacao_mod.carregar(
        settings, args, segredos_ini=settings_mod.ler_segredos_automacao(_pasta_perfil(args))
    )
    for aviso in avisos:
        if aviso not in _AVISOS_AUTOMACAO:
            _AVISOS_AUTOMACAO.add(aviso)
            _avisar_hook(aviso)
    if _SESSAO_AUTOMACAO is None:
        if not cfg.algo_ligado():
            return None
        _SESSAO_AUTOMACAO = automacao_mod.Sessao(cfg, avisar=_avisar_hook)
    return _SESSAO_AUTOMACAO, cfg


def _retirar_sessao_automacao() -> tuple[automacao_mod.Sessao | None, bool]:
    global _SESSAO_AUTOMACAO, _SESSAO_OK
    _AVISOS_AUTOMACAO.clear()
    sessao, _SESSAO_AUTOMACAO = _SESSAO_AUTOMACAO, None
    ok_final, _SESSAO_OK = _SESSAO_OK, True
    return sessao, ok_final


def _fechar_sessao_automacao(ok: bool = True) -> None:
    sessao, ok_final = _retirar_sessao_automacao()
    if sessao is not None:
        sessao.finalizar(ok and ok_final)


async def _fechar_sessao_automacao_async(ok: bool = True) -> None:
    """Fecha hooks uma vez, sem bloquear o laço (main async)."""
    sessao, ok_final = _retirar_sessao_automacao()
    if sessao is not None:
        await chamar_metodo_async(sessao, "finalizar", ok and ok_final)


@fronteira_comando
async def _eventos_e_hooks(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    *,
    titulo: str = "",
    subtitulo: str = "",
) -> None:
    """Eventos NDJSON + hooks do lançamento (sessão fecha no main)."""
    global _SESSAO_OK
    arquivo_eventos = getattr(args, "events", "") or settings.events_file
    linhas_eventos = [
        json.dumps(
            {
                "evento": "faixa_concluida",
                "id": resultado.faixa.id,
                "titulo": resultado.faixa.titulo,
                "artista": resultado.faixa.artista,
                "caminho": resultado.caminho,
                "qualidade_real": resultado.qualidade_real,
                "aviso": resultado.aviso,
                "erro": resultado.erro,
                "pulada": resultado.pulada,
                "estado": resultado.estado,
                "detalhe_estado": resultado.detalhe_estado,
                "completo": not resultado.erro and resultado.estado not in ESTADOS_INCOMPLETOS,
            },
            ensure_ascii=False,
        )
        for resultado in resultados
    ]
    if arquivo_eventos and arquivo_eventos != "-":

        def _gravar_eventos() -> None:
            with open(os.path.expanduser(arquivo_eventos), "a", encoding="utf-8") as fh:
                for linha_evento in linhas_eventos:
                    fh.write(linha_evento + "\n")

        try:
            await em_fio(_gravar_eventos)
        except OSError as exc:
            _avisar_hook(f"Eventos NDJSON não gravados em {arquivo_eventos}: {exc}")
    elif arquivo_eventos == "-" and not atalho_mod.ativo():
        # "-" = stderr (irmãos), mesmo payload do arquivo; no Atalho
        # vazaria p/ o resultado em texto puro.
        for linha_evento in linhas_eventos:
            print(linha_evento, file=sys.stderr)
    sessao_cfg = await em_fio(_sessao_automacao, args, settings)
    if sessao_cfg is None:
        return
    sessao, cfg_lancamento = sessao_cfg
    falhas = sum(1 for r in resultados if r.erro)
    incompletos = sum(1 for r in resultados if getattr(r, "estado", "") in ESTADOS_INCOMPLETOS)
    novas = sum(1 for r in resultados if r.caminho and not r.pulada and not r.erro)
    puladas = sum(1 for r in resultados if r.pulada and not r.erro)
    concluidas = len(resultados) - falhas - incompletos
    if falhas or incompletos:
        _SESSAO_OK = False
    primeira = plano.faixas[0] if plano.faixas else None
    qualidades = sorted({r.qualidade_real for r in resultados if r.qualidade_real and not r.erro})
    await chamar_metodo_async(
        sessao,
        "registrar_lancamento",
        cfg=cfg_lancamento,
        ev={
            "evento": "lancamento_concluido",
            "titulo": subtitulo or titulo,
            "artista": (primeira.artista_album or primeira.artista) if primeira else "",
            "pasta": plano.pasta,
            "id": (primeira.album_id or primeira.id) if primeira else "",
            "tipo": titulo.lower() if titulo else "",
            "completo": falhas == 0 and incompletos == 0,
            "ok": falhas == 0 and incompletos == 0,
            "qualidade_real": " · ".join(qualidades),
            "faixas_novas": novas,
            "resumo": {
                "total": len(resultados),
                "concluidas": concluidas,
                "falhas": falhas,
                "incompletos": incompletos,
                "puladas": puladas,
            },
        },
    )


def _palavras_blacklist(
    args: argparse.Namespace, settings: settings_mod.Settings, avisos: list[str] | None = None
) -> list[str]:
    """Blacklist da flag/config; arquivo explícito ausente avisa uma vez."""
    explicita = getattr(args, "blacklist", "")
    caminho = explicita or settings.blacklist
    palavras = selecao_mod.carregar_blacklist(caminho)
    if explicita and not os.path.isfile(os.path.expanduser(explicita)):
        _avisar_hook(f"Blacklist não encontrada: {explicita} (seguindo sem filtro)")
    elif palavras and not getattr(args, "_blacklist_avisada", False):
        args._blacklist_avisada = True
        if not atalho_mod.ativo():
            linha = f"Blacklist: {len(palavras)} palavra(s) de {destino_curto(caminho)}"
            if avisos is None:
                _linha(linha)
            else:
                avisos.append(linha)
    return palavras


def _filtrar_blacklist(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    faixas: list[Faixa],
    avisos: list[str] | None = None,
) -> list[Faixa]:
    """Tira faixas/álbuns na blacklist (pulada não entra na sentinela).

    Com ``avisos``, acumula as linhas p/ quem chama emitir depois
    do painel (ordem visual painel → avisos, plano já definitivo).
    """
    palavras = _palavras_blacklist(args, settings, avisos)
    mantidas, puladas = selecao_mod.filtrar_faixas(faixas, palavras)
    if puladas and not atalho_mod.ativo():
        for faixa, palavra in puladas:
            linha = f"Pulado: {faixa.artista} — {faixa.titulo} (blacklist '{palavra}')".strip(" —")
            if avisos is None:
                _linha(linha)
            else:
                avisos.append(linha)
    return mantidas


def _paralelo_limite(
    itens: list[_T],
    funcao: Callable[[_T], _R],
    trabalhadores: int,
    ao_concluir: Callable[[_R], None] | None = None,
) -> list[_R]:
    """Mapa paralelo limitado preservando ordem (planejamento).

    ``ao_concluir(resultado)``, quando dado, roda assim que cada
    item termina (na thread principal), sem esperar o lote inteiro
    recolher: é o checkpoint por arquivo dos retroativos, p/
    interrupção no meio não perder o já concluído (review devin
    PR #8).
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    limite = max(1, min(int(trabalhadores or 1), 8, len(itens) or 1))
    if limite == 1:
        resultados: list[_R] = []
        for item in itens:
            resultado = funcao(item)
            if ao_concluir is not None:
                ao_concluir(resultado)
            resultados.append(resultado)
        return resultados
    resultados_paralelos: list[Any] = [None] * len(itens)
    with ThreadPoolExecutor(max_workers=limite, thread_name_prefix="dzdl-plano") as pool:
        futuros = {pool.submit(funcao, item): indice for indice, item in enumerate(itens)}
        for futuro in as_completed(futuros):
            resultado = futuro.result()
            if ao_concluir is not None:
                ao_concluir(resultado)
            resultados_paralelos[futuros[futuro]] = resultado
    return resultados_paralelos


async def _paralelo_limite_async(
    itens: list[_T],
    funcao: Callable[[_T], _R],
    trabalhadores: int,
    ao_concluir: Callable[[_R], None] | None = None,
) -> list[_R]:
    """``_paralelo_limite`` no laço: itens em fio, ordem preservada.

    ``ao_concluir`` roda no laço na ordem de conclusão (checkpoint
    dos retroativos), sem esperar o lote inteiro recolher.
    """
    return await mapa_em_fio(itens, funcao, trabalhadores, ao_concluir=ao_concluir)


async def _filtrar_blacklist_async(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    faixas: list[Faixa],
    avisos: list[str] | None = None,
) -> list[Faixa]:
    """Blacklist (arquivo) fora do laço, avisos na mesma ordem."""
    return await em_fio(_filtrar_blacklist, args, settings, faixas, avisos)


def _cache_catalogo(args: argparse.Namespace) -> dict[tuple[str, str], Any]:
    cache: dict[tuple[str, str], Any] | None = getattr(args, "_cache_catalogo", None)
    if cache is None:
        cache = {}
        args._cache_catalogo = cache
    return cache


@overload
def _buscar_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["track"], item_id: str
) -> Faixa: ...


@overload
def _buscar_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["album"], item_id: str
) -> Album: ...


@overload
def _buscar_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["playlist"], item_id: str
) -> Playlist: ...


@overload
def _buscar_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: str, item_id: str
) -> Faixa | Album | Playlist: ...


def _buscar_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: str, item_id: str
) -> Faixa | Album | Playlist:
    """Faixa/álbum/playlist do cache de planejamento ou da API."""
    cache = _cache_catalogo(args)
    chave = (tipo, item_id)
    if chave in cache:
        guardado = cache[chave]
        if isinstance(guardado, Exception):
            raise guardado
        return guardado
    valor: Faixa | Album | Playlist
    if tipo == "track":
        valor = cliente.faixa(item_id)
    elif tipo == "album":
        valor = cliente.album(item_id)
    else:
        valor = cliente.playlist(item_id)
    # Grava p/ painel e download reaproveitarem a mesma busca
    # (painel de conteúdo busca antes; sem isto buscava 2x).
    cache[chave] = valor
    return valor


_BUSCAR_CATALOGO_ORIGINAL = _buscar_catalogo


@overload
async def _buscar_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["track"], item_id: str
) -> Faixa: ...


@overload
async def _buscar_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["album"], item_id: str
) -> Album: ...


@overload
async def _buscar_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: Literal["playlist"], item_id: str
) -> Playlist: ...


@overload
async def _buscar_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: str, item_id: str
) -> Faixa | Album | Playlist: ...


async def _buscar_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, tipo: str, item_id: str
) -> Faixa | Album | Playlist:
    """``_buscar_catalogo`` pelo cliente async, sem bloquear o laço.

    Cache é lido/gravado no laço (sem corrida); a chamada usa o
    ``*_async`` do cliente (sobrescrita sync legada continua
    mandando, fora do laço).
    """
    cache = _cache_catalogo(args)
    chave = (tipo, item_id)
    if chave in cache:
        valor = cache[chave]
        if isinstance(valor, Exception):
            raise valor
        return valor
    if globals().get("_buscar_catalogo") is not _BUSCAR_CATALOGO_ORIGINAL:
        # Seam síncrono substituído (teste/legado) continua mandando.
        valor = await em_fio(_buscar_catalogo, args, cliente, tipo, item_id, categoria="rede")
        cache[chave] = valor
        return valor
    nome = {"track": "faixa", "album": "album"}.get(tipo, "playlist")
    valor = await chamar_metodo_async(cliente, nome, item_id)
    cache[chave] = valor
    return valor


@fronteira_comando
async def _prefetch_alvos(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    alvos: list[str],
) -> None:
    """Planeja alvos em paralelo: resolve e busca metadados de uma vez.

    Só metadados (faixa/álbum/playlist); o download continua no pool
    com ``max_workers`` por plano, na ordem pedida. Erro de um alvo
    fica guardado e é levantado no seu turno (não derruba os demais).
    """
    refs: list[Referencia] = []
    for alvo in alvos:
        try:
            refs.append(await resolver_referencia_async(alvo, proxy=settings.proxy))
        except DeezerUltraError:
            continue  # o loop principal reporta no turno do alvo
    pedidos = list(
        dict.fromkeys(
            (ref.tipo, ref.track_id or ref.id) for ref in refs if ref.tipo in ("track", "album", "playlist")
        )
    )
    if len(pedidos) < 2:
        return
    cache = _cache_catalogo(args)

    async def buscar(pedido: tuple[str, str]) -> tuple[tuple[str, str], object]:
        tipo, item_id = pedido
        try:
            nome = {"track": "faixa", "album": "album"}.get(tipo, "playlist")
            return pedido, await chamar_metodo_async(cliente, nome, item_id)
        except Exception as exc:  # guardado p/ o turno do alvo
            return pedido, exc

    for pedido, valor in await mapa_limitado(pedidos, buscar, settings.max_workers):
        cache.setdefault(pedido, valor)


def _duracao_texto(segundos: float | None) -> str:
    if not segundos:
        return ""
    total = int(round(segundos))
    horas, resto = divmod(total, 3600)
    minutos, segs = divmod(resto, 60)
    return f"{horas}:{minutos:02d}:{segs:02d}" if horas else f"{minutos}:{segs:02d}"


def _ano_texto(ano: int | None, data: str = "") -> str:
    if ano:
        return str(ano)
    trecho = (data or "")[:4]
    return trecho if trecho.isdecimal() else ""


def _rotulo_modo(settings: settings_mod.Settings, total: int | None) -> str:
    """Modo do painel com workers efetivos do lote real.

    Faixa única é sequencial mesmo com ``max_workers`` alto e
    o efetivo do tamanho do lote -- "Paralelo (8 workers)"
    p/ 1 faixa ou lote pequeno era mentira. Formato igual ao
    qobuz: ``Sequencial`` / ``Paralelo (N workers)``.
    """
    if total is not None and total > 0:
        efetivos = trabalhadores_iniciais(settings, total)
        if efetivos <= 1:
            return "Sequencial"
        return f"Paralelo ({efetivos} workers)"
    if max(1, int(settings.max_workers)) <= 1:
        return "Sequencial"
    return f"Paralelo ({settings.max_workers} workers)"


def _pares_do_item(tipo: str, item: Any) -> list[tuple[str, str]]:
    """Pares reais do painel a partir do item já buscado (puro)."""
    pares: list[tuple[str, str]] = []

    def juntar(rotulo: str, valor: object) -> None:
        texto = str(valor or "").strip()
        if texto:
            pares.append((rotulo, texto))

    if tipo == "album":
        juntar("Título", item.titulo)
        juntar("Artista", item.artista)
        juntar("Tipo", {"album": "Álbum", "ep": "EP", "single": "Single"}.get(item.record_type, ""))
        juntar("Ano", _ano_texto(item.ano, item.data))
        juntar("Gravadora", item.gravadora)
        juntar("Gênero", item.genero or ", ".join(item.generos))
        total = item.total_faixas or len(item.faixas)
        discos = max((f.total_discos or 1) for f in item.faixas) if item.faixas else 1
        juntar("Faixas", f"{total} · {discos} discos" if total and discos > 1 else total or "")
        duracao = item.duracao_segundos or sum(f.duracao_segundos or 0 for f in item.faixas)
        juntar("Duração", _duracao_texto(duracao))
    elif tipo == "track":
        juntar("Título", item.titulo)
        juntar("Artista", item.artista)
        juntar("Álbum", item.album)
        if item.numero:
            juntar(
                "Faixa",
                f"{item.numero} de {item.total_faixas}" if item.total_faixas else item.numero,
            )
        juntar("Ano", _ano_texto(item.ano, item.data))
        juntar("Duração", _duracao_texto(item.duracao_segundos))
        juntar("Gênero", item.genero or ", ".join(item.generos))
        juntar("Gravadora", item.gravadora)
        juntar("ISRC", item.isrc)
    else:  # playlist
        juntar("Nome", item.titulo)
        juntar("Criador", item.curador)
        juntar("Faixas", item.total_faixas or len(item.faixas) or "")
        juntar("Duração", _duracao_texto(sum(f.duracao_segundos or 0 for f in item.faixas)))
    return pares


def _tipos_conteudo(ref: Referencia) -> list[str]:
    return (
        [ref.tipo]
        if ref.tipo in ("track", "album", "playlist", "artist")
        else ["track", "album", "playlist", "artist"]
    )


def _pares_artista(bruto: dict, ref_id: str) -> list[tuple[str, str]]:
    nome = str(bruto.get("name") or "")
    if not nome:
        raise DeezerUltraError(f"artista {ref_id}: catálogo não devolveu o nome")
    pares = [("Nome", nome)]
    lancamentos = bruto.get("nb_album")
    if lancamentos:
        pares.append(("Lançamentos", str(lancamentos)))
    return pares


def _conteudo_catalogo(
    args: argparse.Namespace, cliente: ClienteDeezer, ref: Referencia
) -> tuple[Referencia, list[tuple[str, str]], Any]:
    """Item do painel + pares reais (cache reaproveitado no download).

    ID pelado resolve o tipo pela primeira busca que responder,
    mesma ordem do download. Falha levanta: painel só com ID é
    enganoso, o erro sai normal no download.
    """
    ultimo: Exception | None = None
    for tipo in _tipos_conteudo(ref):
        try:
            if tipo == "artist":
                bruto = cliente.artista(ref.id)
                return Referencia(tipo="artist", id=ref.id), _pares_artista(bruto, ref.id), bruto
            item = _buscar_catalogo(args, cliente, tipo, ref.track_id or ref.id)
        except Exception as exc:  # ID pelado tenta o próximo tipo
            ultimo = exc
            if ref.tipo:
                raise
            continue
        return Referencia(tipo=tipo, id=ref.id, track_id=ref.track_id), _pares_do_item(tipo, item), item
    raise DeezerUltraError(f"ID {ref.id} não encontrado no catálogo") from ultimo


async def _conteudo_catalogo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, ref: Referencia
) -> tuple[Referencia, list[tuple[str, str]], Any]:
    """``_conteudo_catalogo`` pelo cliente async, mesma ordem/falha."""
    ultimo: Exception | None = None
    for tipo in _tipos_conteudo(ref):
        try:
            if tipo == "artist":
                bruto = await chamar_metodo_async(cliente, "artista", ref.id)
                return Referencia(tipo="artist", id=ref.id), _pares_artista(bruto, ref.id), bruto
            item = await _buscar_catalogo_async(args, cliente, tipo, ref.track_id or ref.id)
        except Exception as exc:  # ID pelado tenta o próximo tipo
            ultimo = exc
            if ref.tipo:
                raise
            continue
        return Referencia(tipo=tipo, id=ref.id, track_id=ref.track_id), _pares_do_item(tipo, item), item
    raise DeezerUltraError(f"ID {ref.id} não encontrado no catálogo") from ultimo


def _pares_conteudo(
    args: argparse.Namespace, cliente: ClienteDeezer, ref: Referencia
) -> tuple[Referencia, list[tuple[str, str]]]:
    """Conteúdo do painel inicial, igual qobuz/tidal (só os pares)."""
    ref_resolvida, pares, _item = _conteudo_catalogo(args, cliente, ref)
    return ref_resolvida, pares


async def _pares_conteudo_async(
    args: argparse.Namespace, cliente: ClienteDeezer, ref: Referencia
) -> tuple[Referencia, list[tuple[str, str]]]:
    """``_pares_conteudo`` pelo cliente async, mesma ordem/falha."""
    ref_resolvida, pares, _item = await _conteudo_catalogo_async(args, cliente, ref)
    return ref_resolvida, pares


def _pares_painel(
    settings: settings_mod.Settings,
    ref: Referencia,
    pares: list[tuple[str, str]],
    plano: PlanoLote | None = None,
) -> list[tuple[str, str]]:
    """Pares completos do painel, na ordem do qobuz.

    Conteúdo, ``Qualidade pedida`` (rótulo único de
    ``QUALITY_LABELS``, sem duplicar ``FLAC (FLAC)``), ``Modo`` e
    ``Destino`` (pasta final relativa à base, com a qualidade
    prevista/sondada igual à pasta -- ``[FLAC]``/``[FLAC 16/44.1]``;
    fora da base, ``destino_curto``). Não exibe teto de catálogo:
    prevista nunca é 24/192 por teto, e a real sondada aparece após
    o download. Faixa avulsa sem ``Modo``/``Destino`` igual ao qobuz,
    mantendo ``Qualidade pedida`` -- o Deezer ainda não conhece a
    qualidade entregue antes de baixar. Sem ``Espaço livre`` no
    painel; o aviso de espaço baixo continua fora do painel e no
    doctor.
    """
    faixas = plano.faixas if plano is not None else []
    total_conteudo: int | None = len(faixas) or (1 if ref.tipo == "track" else None)
    if not faixas:
        for rotulo_par, valor_par in pares:
            if rotulo_par == "Faixas":
                achado_total = re.match(r"\s*(\d+)", valor_par)
                total_conteudo = int(achado_total.group(1)) if achado_total else None
    completos = [
        *pares,
        ("Qualidade pedida", QUALITY_LABELS[settings.quality]),
    ]
    if ref.tipo != "track":
        completos.append(("Modo", _rotulo_modo(settings, total_conteudo)))
        destino = destino_exibicao(settings, plano) if plano is not None else settings.directory
        completos.append(("Destino", destino_relativo(destino, settings.directory)))
    return completos


def _emitir_painel(
    settings: settings_mod.Settings,
    ref: Referencia,
    pares: list[tuple[str, str]],
    plano: PlanoLote | None = None,
) -> None:
    """Header do núcleo com o tipo na borda, depois de planejar."""
    ap = _apresentacao(settings)
    from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

    _marco_debug("painel", f"tipo={ref.tipo} id={ref.id}")
    with _TRAVA_TERMINAL:
        branco_antes = _limpar_linha_transitoria()
        ap.terminal.header(
            {
                "album": "ÁLBUM",
                "track": "FAIXA",
                "playlist": "PLAYLIST",
                "artist": "ARTISTA",
            }.get(ref.tipo, "DEEZER"),
            _pares_painel(settings, ref, pares, plano),
            lead=_lead_bloco(branco_antes),
        )
        _marcar_bloco_emitido(ap.terminal)


async def _avisar_espaco(settings: settings_mod.Settings) -> None:
    """Aviso de espaço fora do painel, só quando baixo/ilegível.

    ``check_storage`` continua valendo antes de baixar, sem a linha
    ``Espaço livre`` que o painel do qobuz não tem; espaço normal
    não vira linha solta. O doctor segue mostrando o valor.
    """
    aviso = await em_fio(verificar_espaco, settings)
    if not aviso:
        return
    achado = re.match(r"([\d.,]+) GB livres", aviso)
    if achado and float(achado.group(1).replace(",", ".")) >= 0.5:
        return
    _aviso(f"Espaço livre: {aviso}")


async def _resolver_painel(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> tuple[Referencia, list[tuple[str, str]], bool]:
    """Resolve tipo/pares do painel sem emitir (emite após planejar).

    Nunca no Atalho/JSON/quiet/tag-only; mesmo sem emitir, o ID
    pelado precisa do tipo resolvido p/ a rota funcionar. Falha de
    busca não emite painel enganoso: o download reporta o erro.
    """
    emitir = not (
        _eh_atalho(args)
        or settings.progress_json
        or _quiet(args)
        or quiet_ativo()
        or getattr(args, "tag_only", False)
    )
    if not emitir and ref.tipo:
        return ref, [], False
    try:
        ref_resolvida, pares, _item = await _conteudo_catalogo_async(args, cliente, ref)
    except Exception:
        return ref, [], False
    return ref_resolvida, pares, emitir and bool(pares)


async def _painel_apos_planejar(
    settings: settings_mod.Settings,
    ref: Referencia,
    pares: list[tuple[str, str]],
    emitir: bool,
    plano: PlanoLote | None = None,
) -> None:
    """Emite o painel (já planejado) + aviso de espaço, se for o caso."""
    if not emitir:
        return
    _emitir_painel(settings, ref, pares, plano)
    await _avisar_espaco(settings)


@fronteira_comando
async def _emitir_painel_conteudo(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
    plano: PlanoLote | None = None,
) -> Referencia:
    """Painel inicial do download, idêntico ao header do qobuz.

    Em toda rota (direto, fila, busca, artista álbum a álbum), nunca
    no Atalho/JSON/quiet. Sem ``plano`` (chamada direta), planeja do
    item em cache p/ o ``Destino`` ser a pasta do plano, sem buscar
    de novo. Devolve a referência com o tipo resolvido (ID pelado).
    """
    ref, pares, emitir = await _resolver_painel(args, settings, cliente, ref)
    if emitir and plano is None and ref.tipo in ("album", "playlist", "track"):
        if ref.tipo == "playlist":
            playlist_item = await _buscar_catalogo_async(args, cliente, "playlist", ref.track_id or ref.id)
            plano = await em_fio(
                planejar_playlist,
                settings,
                cliente,
                playlist_item.titulo,
                playlist_item.faixas,
                playlist_id=str(playlist_item.id),
            )
        elif ref.tipo == "track":
            faixa_item = await _buscar_catalogo_async(args, cliente, "track", ref.track_id or ref.id)
            plano = await em_fio(planejar_album, settings, cliente, [faixa_item], completo=False)
            plano.faixa_avulsa = True
        else:
            album_item = await _buscar_catalogo_async(args, cliente, "album", ref.track_id or ref.id)
            plano = await em_fio(planejar_album, settings, cliente, album_item.faixas)
    await _painel_apos_planejar(settings, ref, pares, emitir, plano)
    return ref


@fronteira_comando
async def _baixar_ref(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    if settings.albums_only and ref.tipo == "track":
        raise DeezerUltraError("albums_only ligado: faixa avulsa recusada (baixe o álbum inteiro)")
    # Conteúdo resolvido do cache, painel só depois de planejar
    # (Destino = pasta do plano), sem buscar de novo nem mudar a
    # ordem visual: painel antes de filtros/largada, como sempre.
    ref, pares_painel, emitir_painel = await _resolver_painel(args, settings, cliente, ref)
    if settings.albums_only and ref.tipo == "track":
        # ID pelado só vira faixa na resolução: revalidar (devin PR #34).
        raise DeezerUltraError("albums_only ligado: faixa avulsa recusada (baixe o álbum inteiro)")
    if ref.tipo == "artist":
        await _painel_apos_planejar(settings, ref, pares_painel, emitir_painel)
        return await chamar(_baixar_artista, args, settings, cliente, ref)
    if ref.tipo == "playlist":
        playlist = await _buscar_catalogo_async(args, cliente, "playlist", ref.id)
        if getattr(args, "playlist_as_albums", False) or settings.playlist_as_albums:
            plano = await em_fio(
                planejar_playlist,
                settings,
                cliente,
                playlist.titulo,
                playlist.faixas,
                playlist_id=str(playlist.id),
            )
            await _painel_apos_planejar(settings, ref, pares_painel, emitir_painel, plano)
            albuns = sorted({f.album_id for f in playlist.faixas if f.album_id})
            # Planejamento paralelo: álbuns buscados de uma vez,
            # downloads na ordem com o pool de cada plano.
            await chamar(
                _prefetch_alvos,
                args,
                settings,
                cliente,
                [f"https://www.deezer.com/album/{album_id}" for album_id in albuns],
            )
            # Álbuns na ordem, um plano por vez (pool é do plano).
            codigos_albuns = []
            for album_id in albuns:
                codigos_albuns.append(
                    await chamar(_baixar_ref, args, settings, cliente, Referencia(tipo="album", id=album_id))
                )
            return _combinar_codigos(*codigos_albuns)
        # Filtros antes do plano definitivo (pasta/Máx./Modo do lote
        # real); avisos acumulados saem depois do painel, na ordem
        # visual de sempre (devin PR #59).
        avisos_filtro: list[str] = []
        faixas = await _filtrar_blacklist_async(args, settings, playlist.faixas, avisos_filtro)
        if settings.since_date or settings.before_date:
            # A resposta resumida da playlist não traz a data:
            # enriquece quem não tem pela faixa do catálogo antes de
            # filtrar (devin PR #10), em paralelo com limite.
            sem_data = [f for f in faixas if not f.data and not f.ano]
            if sem_data:

                def _enriquecer(faixa: Faixa) -> Faixa:
                    try:
                        completa = cliente.faixa(faixa.id)
                        faixa.data, faixa.ano = completa.data, completa.ano
                    except Exception:
                        pass  # sem prova, o filtro corta e avisa
                    return faixa

                await _paralelo_limite_async(sem_data, _enriquecer, settings.max_workers)
            antes = len(faixas)
            faixas = [f for f in faixas if _data_no_intervalo(f.data, f.ano, settings)]
            if len(faixas) < antes:
                avisos_filtro.append(f"Playlist: {antes - len(faixas)} faixa(s) fora do intervalo de datas")
        plano = await em_fio(
            planejar_playlist,
            settings,
            cliente,
            playlist.titulo,
            faixas or playlist.faixas,
            playlist_id=str(playlist.id),
        )
        await _painel_apos_planejar(settings, ref, pares_painel, emitir_painel, plano)
        for aviso_filtro in avisos_filtro:
            _linha(aviso_filtro)
        if not faixas:
            _linha(f"Playlist: {playlist.titulo} — nada a baixar após os filtros")
            # Bloqueio total é decisão permanente (0); filtro de
            # data é temporário, a fila mantém o link (3).
            return 3 if (settings.since_date or settings.before_date) else 0
        return await chamar(
            _executar_plano,
            args,
            settings,
            cliente,
            plano,
            titulo="Playlist",
            subtitulo=playlist.titulo,
            capa_url=playlist.capa_url,
            playlist=True,
            contexto=f"playlist-id:{playlist.id}:{playlist.titulo}",
        )
    if ref.tipo == "track" or ref.track_id:
        faixa = await _buscar_catalogo_async(args, cliente, "track", ref.track_id or ref.id)
        # Faixa avulsa: pedido parcial, não desmembra álbum etiquetado.
        plano = await em_fio(planejar_album, settings, cliente, [faixa], completo=False)
        plano.faixa_avulsa = True
        await _painel_apos_planejar(settings, ref, pares_painel, emitir_painel, plano)
        if not _data_no_intervalo(faixa.data, faixa.ano, settings):
            _linha(f"Faixa: fora do intervalo de datas ({faixa.data or 'sem data'}); nada a baixar")
            return 3  # filtrado: fila mantém o link
        if settings.filter_label and not faixa.gravadora and faixa.album_id:
            try:
                faixa.gravadora = (await chamar_metodo_async(cliente, "album_info", faixa.album_id)).gravadora
            except Exception:
                pass
        if not _gravadora_confere(faixa.gravadora, settings):
            _linha(f"Faixa: fora da gravadora {settings.filter_label}; nada a baixar")
            return 3  # filtrado: fila mantém o link
        if not await _filtrar_blacklist_async(args, settings, [faixa]):
            return 0
        return await chamar(
            _executar_plano,
            args,
            settings,
            cliente,
            plano,
            titulo="Faixa",
            subtitulo=f"{faixa.artista} -- {faixa.titulo}",
            capa_url=faixa.capa_url,
            contexto=f"track:{faixa.id}",
        )
    if ref.tipo == "album":
        album = await _buscar_catalogo_async(args, cliente, "album", ref.id)
        # Filtros antes do plano definitivo: a pasta usa a primeira
        # faixa mantida (modelo {artist} de coletânea não pode herdar
        # a excluída pela blacklist, devin PR #59); avisos acumulados
        # saem depois do painel, na ordem visual de sempre.
        avisos_filtro = []
        codigo_filtro: int | None = None
        if not _data_no_intervalo(album.data, album.ano, settings):
            avisos_filtro.append(
                f"Álbum: fora do intervalo de datas ({album.data or 'sem data'}); nada a baixar"
            )
            codigo_filtro = 3  # filtrado: fila mantém o link
        elif not _gravadora_confere(album.gravadora, settings):
            avisos_filtro.append(f"Álbum: fora da gravadora {settings.filter_label}; nada a baixar")
            codigo_filtro = 3
        elif settings.eps and album.record_type and album.record_type != "ep":
            avisos_filtro.append(
                f"Álbum: {album.titulo} é {album.record_type}, não EP; nada a baixar (--eps)"
            )
            codigo_filtro = 3
        elif not album.faixas:
            raise DeezerUltraError(f"álbum {ref.id} sem faixas na resposta da Deezer")
        faixas_album = (
            await _filtrar_blacklist_async(args, settings, album.faixas, avisos_filtro)
            if codigo_filtro is None
            else []
        )
        plano = await em_fio(
            planejar_album,
            settings,
            cliente,
            faixas_album or album.faixas,
            completo=len(faixas_album) == len(album.faixas),
            # Créditos listam o álbum inteiro do catálogo mesmo com
            # blacklist filtrando o plano (devin PR #68).
            faixas_catalogo=album.faixas,
        )
        await _painel_apos_planejar(settings, ref, pares_painel, emitir_painel, plano)
        for aviso_filtro in avisos_filtro:
            _linha(aviso_filtro)
        if codigo_filtro is not None:
            return codigo_filtro
        if not faixas_album:
            _linha(f"Álbum: {album.titulo} — todas as faixas na blacklist; nada a baixar")
            return 0
        plano.ordem_completa = True  # álbum inteiro substitui a ordem
        return await chamar(
            _executar_plano,
            args,
            settings,
            cliente,
            plano,
            titulo="Álbum",
            subtitulo=f"{album.artista} -- {album.titulo}",
            capa_url=album.capa_url,
            contexto=f"album:{album.id}",
        )
    # ID pelado: tenta faixa, álbum, playlist e artista, nessa ordem.
    ultimo: Exception | None = None
    for tipo in ("track", "album", "playlist", "artist"):
        try:
            return await chamar(_baixar_ref, args, settings, cliente, Referencia(tipo=tipo, id=ref.id))
        except DeezerUltraError as exc:
            ultimo = exc
    raise DeezerUltraError(f"ID {ref.id} não encontrado no catálogo") from ultimo


def _normalizar_texto(texto: str) -> str:
    import unicodedata

    sem_acento = unicodedata.normalize("NFKD", texto or "")
    return " ".join("".join(c for c in sem_acento if not unicodedata.combining(c)).lower().split())


def _data_no_intervalo(data: str, ano: int | None, settings: settings_mod.Settings) -> bool:
    """``--since``/``--before`` inclusivos; sem data, fora do filtro.

    Ano pelado em ``--since 2020`` vale 2020-01-01 e em
    ``--before 2020`` vale o ano inteiro (2020-12-31), igual ao
    qobuz. Lançamento sem data não prova estar no intervalo: pula
    (o chamador avisa a contagem, nunca em silêncio).
    """
    desde = settings.since_date
    ate = settings.before_date
    if not desde and not ate:
        return True
    valor = (data or "")[:10] or (f"{ano}-01-01" if ano else "")
    if not valor:
        return False
    if desde and valor < (desde if len(desde) > 4 else f"{desde}-01-01"):
        return False
    if ate and valor > (ate if len(ate) > 4 else f"{ate}-12-31"):
        return False
    return True


def _gravadora_confere(gravadora: str, settings: settings_mod.Settings) -> bool:
    """``--filter-label`` por nome (sem caixa/acento); vazio não confere."""
    alvo = _normalizar_texto(settings.filter_label)
    if not alvo:
        return True
    return bool(gravadora) and _normalizar_texto(gravadora) == alvo


def _filtrar_discografia(albuns: list, settings: settings_mod.Settings, nome_artista: str) -> list:
    """Filtros da discografia: eps, datas, gravadora e smart.

    Smart (``--smart-discography``/config): tira tributo/cover/
    karaoke pelo título, lançamento de outro artista (feature) e
    duplicado de mesmo título+ano (fica o de mais faixas). Cada
    filtro que corta avisa uma linha concisa com a contagem.
    """
    total = len(albuns)

    def _cortar(mantidos: list, motivo: str) -> list:
        cortados = total - len(mantidos)
        if cortados:
            _linha(f"Discografia: {cortados} lançamento(s) fora ({motivo})")
        return mantidos

    if settings.eps:
        albuns = _cortar([a for a in albuns if a.record_type == "ep"], "--eps: só EPs")
        total = len(albuns)
    if settings.albums_only:
        albuns = _cortar(
            [a for a in albuns if a.record_type in ("album", "compilation", "")],
            "albums_only: só álbuns",
        )
        total = len(albuns)
    if settings.since_date or settings.before_date:
        albuns = _cortar(
            [a for a in albuns if _data_no_intervalo(a.data, a.ano, settings)],
            f"fora de {settings.since_date or '...'} a {settings.before_date or '...'}",
        )
        total = len(albuns)
    if settings.filter_label:
        albuns = _cortar(
            [a for a in albuns if _gravadora_confere(a.gravadora, settings)],
            f"gravadora != {settings.filter_label}",
        )
        total = len(albuns)
    if settings.smart_discography:
        spam = ("tribute", "tributo", "karaoke", "cover version", "made famous", "in the style of")
        artista_norm = _normalizar_texto(nome_artista)
        mantidos = []
        vistos: dict[tuple[str, int | None], ResultadoBusca] = {}
        for album in albuns:
            titulo_norm = _normalizar_texto(album.titulo)
            if any(palavra in titulo_norm for palavra in spam):
                continue
            if album.artista and _normalizar_texto(album.artista) != artista_norm:
                continue  # feature em lançamento de outro artista
            chave = (titulo_norm, album.ano)
            anterior = vistos.get(chave)
            if anterior is None:
                vistos[chave] = album
                mantidos.append(album)
            elif (album.total_faixas or 0) > (anterior.total_faixas or 0):
                mantidos[mantidos.index(anterior)] = album
                vistos[chave] = album
        albuns = _cortar(mantidos, "smart-discography: tributo/feature/duplicado")
    return albuns


@fronteira_comando
async def _baixar_artista(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    bruto = await chamar_metodo_async(cliente, "artista", ref.id)
    nome = str(bruto.get("name") or "")
    if not nome:
        raise DeezerUltraError(f"artista {ref.id}: catálogo não devolveu o nome")
    # Teto da discografia = default_limit do config (500), não 100
    # fixo: artista com mais de 100 lançamentos perdia o resto em
    # silêncio. A API pagina por dentro (cliente.artista_albuns).
    albuns = await chamar_metodo_async(
        cliente, "artista_albuns", ref.id, max(1, int(settings.default_limit or 500))
    )
    if settings.filter_label and albuns and not any(a.gravadora for a in albuns):
        # A listagem do artista nem sempre traz a gravadora: enriquece
        # uma vez por álbum pela API pública, sem inventar valor.
        def _enriquecer_gravadora(album: ResultadoBusca) -> ResultadoBusca:
            try:
                album.gravadora = cliente.album_info(album.id).gravadora
            except Exception:
                pass  # sem prova, o filtro corta e avisa a contagem
            return album

        await _paralelo_limite_async(albuns, _enriquecer_gravadora, settings.max_workers)
    albuns = _filtrar_discografia(albuns, settings, nome)
    palavras = _palavras_blacklist(args, settings)
    if palavras:
        mantidos = []
        for resultado in albuns:
            palavra = selecao_mod.na_blacklist(resultado.titulo, palavras)
            if palavra:
                if not atalho_mod.ativo():
                    _linha(f"Pulado: {resultado.titulo} (blacklist '{palavra}')")
            else:
                mantidos.append(resultado)
        albuns = mantidos
    if not albuns:
        raise DeezerUltraError(f"nenhum lançamento de {nome} após os filtros da discografia")
    _linha(f"Artista: {nome} — {len(albuns)} álbum(ns)")
    await chamar(
        _prefetch_alvos,
        args,
        settings,
        cliente,
        [f"https://www.deezer.com/album/{resultado.id}" for resultado in albuns],
    )
    codigos_artista = []
    for resultado in albuns:
        codigos_artista.append(
            await chamar(_baixar_ref, args, settings, cliente, Referencia(tipo="album", id=resultado.id))
        )
    return _combinar_codigos(*codigos_artista)


@fronteira_comando
async def _cmd_dl(
    args: argparse.Namespace,
    alvos: list[str] | None = None,
    codigos_por_alvo: dict[str, int] | None = None,
) -> int:
    dry_run = bool(getattr(args, "dry_run", False))

    async def _registrar_item_fila(item: dict[str, object] | None, codigo_item: int) -> None:
        # @fila registra igual a `fila baixar`; dry-run não grava e
        # item legado em memória (sem caminho) não tem onde gravar.
        # Código 3 = filtrado (data/gravadora/eps): não baixou, o
        # link fica pendente p/ baixar sem o filtro (devin PR #10).
        if codigo_item == 3:
            return
        if item is None or dry_run or getattr(args, "tag_only", False) or not item.get("caminho"):
            return
        if codigo_item == 0:
            try:
                await em_fio(os.remove, str(item["caminho"]))
            except OSError:
                pass
        else:
            await em_fio(
                _mover_item_fila, item, "falhou", erro="download não concluído; rode dzdl fila retry"
            )

    brutos = alvos if alvos is not None else args.alvos
    if "@fila" in brutos and alvos is None:
        # @fila consome a fila única inteira na ordem global
        # (deezer nativo, qobuz/tidal delegados), igual a
        # `fila baixar` -- nunca só os itens do Deezer.
        diretos = [b for b in brutos if b != "@fila"]
        codigo_diretos = await chamar(_cmd_dl, args, diretos, codigos_por_alvo) if diretos else 0
        args_fila = argparse.Namespace(**vars(args))
        args_fila.acao = "baixar"
        args_fila.numero = None
        args_fila.simular = False
        codigo_fila = await chamar(_cmd_fila, args_fila)
        codigos = ([codigo_diretos] if diretos else []) + [codigo_fila]
        return _combinar_codigos(*codigos)
    # (alvo, perfil, item): alvo direto usa o perfil do comando; item
    # de @fila usa o perfil gravado nele e carrega o próprio item p/
    # o resultado atualizar o estado no disco, igual a `fila baixar`
    # (review devin: sucesso saía da fila, falha virava .falhou).
    alvos_perfil: list[tuple[str, str, dict[str, object] | None]] = [
        (b, getattr(args, "perfil", "") or "", None) for b in brutos if b != "@fila"
    ]
    if "@fila" in brutos:
        # Simulação não grava nada: nem a migração da fila antiga.
        for item in await em_fio(_itens_fila, migrar=not dry_run):
            if item["estado"] == "pendente" and item["programa"] == "deezer":
                alvos_perfil.append(
                    (
                        str(item["link"]),
                        str(item["perfil"] or ""),
                        item,
                    )
                )
    if atalho_mod.ativo():
        atalho_mod.EMISSOR.fase_sessao("entrando na conta")
    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    ap = _apresentacao(settings)
    cliente = await em_fio(_cliente, args, settings)
    if atalho_mod.ativo():
        atalho_mod.EMISSOR.fase_sessao("lendo o link")
    perfil_atual = getattr(args, "perfil", "") or ""
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if settings.preview and not atalho:
        _linha(
            "Aviso: a prévia oficial de 30s será salva com tags/capa. "
            "Confira os termos do Deezer para o uso que você fará dela; "
            "nesta rodada (--preview) só a prévia de 30s é baixada."
        )
    if len(alvos_perfil) > 1 and not getattr(args, "tag_only", False):
        diretos = [
            bruto for bruto, perfil, item_fila in alvos_perfil if item_fila is None and perfil == perfil_atual
        ]
        expandidos_prefetch: list[str] = []
        for bruto in diretos:
            try:
                expandidos_prefetch.extend(await em_fio(_expandir_alvos, [bruto]))
            except (DeezerUltraError, OSError):
                continue
        if len(expandidos_prefetch) > 1:
            await chamar(_prefetch_alvos, args, settings, cliente, expandidos_prefetch)
    codigos_lote: list[int] = []
    for bruto, perfil, item_fila in alvos_perfil:
        if perfil != perfil_atual:
            args_perfil = argparse.Namespace(**vars(args))
            args_perfil.perfil = perfil
            settings = await em_fio(_settings, args_perfil)
            _aplicar_flags(args, settings)
            ap = _apresentacao(settings)
            cliente = await em_fio(_cliente, args_perfil, settings)
            perfil_atual = perfil
        # Falha de um alvo (link inválido, lista @ ausente) é do item,
        # nunca do lote: a fila registra e os seguintes continuam.
        try:
            expandidos = await em_fio(_expandir_alvos, [bruto])
        except (DeezerUltraError, OSError) as exc:
            if atalho:
                atalho_mod.registrar_falha(bruto, str(exc))
            else:
                _aviso(exc, erro=True)
            if codigos_por_alvo is not None:
                codigos_por_alvo[bruto] = 1
            await _registrar_item_fila(item_fila, 1)
            codigos_lote.append(1)
            continue
        codigos_bruto: list[int] = []
        for alvo in expandidos:
            try:
                ref = await resolver_referencia_async(alvo, proxy=settings.proxy)
            except DeezerUltraError as exc:
                if atalho:
                    atalho_mod.registrar_falha(alvo, str(exc))
                else:
                    _aviso(exc, erro=True)
                codigos_bruto.append(1)
                continue
            if dry_run and not atalho:
                _emitir_linhas(
                    ap.texto(f"Simulação: {ref.tipo or 'id'} {ref.id} -- nada será baixado nem gravado")
                )
            try:
                if getattr(args, "tag_only", False):
                    codigo_alvo = await chamar(_retag_ref, args, settings, cliente, ref)
                else:
                    codigo_alvo = await chamar(_baixar_ref, args, settings, cliente, ref)
            except DeezerUltraError as exc:
                if atalho:
                    # Erro antes do plano (catálogo/login): nome real
                    # quando der, senão o link -- resumo nunca 0 de 0.
                    nome_erro = ""
                    try:
                        nome_erro, _motivo = await em_fio(_nome_link_fila, alvo, "deezer")
                    except Exception:
                        nome_erro = ""
                    atalho_mod.registrar_falha(nome_erro or alvo, str(exc))
                else:
                    _aviso(exc, erro=True)
                codigo_alvo = 1
            codigos_bruto.append(codigo_alvo)
        codigo_bruto = _combinar_codigos(*codigos_bruto)
        if codigos_por_alvo is not None:
            codigos_por_alvo[bruto] = codigo_bruto
        await _registrar_item_fila(item_fila, codigo_bruto)
        codigos_lote.append(codigo_bruto)
    return _combinar_codigos(*codigos_lote)


@fronteira_comando
async def _retag_ref(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    ref: Referencia,
) -> int:
    """--tag-only: metadados do catálogo nas tags do que já está no disco."""
    from deezer_dl.tags import escrita as tags_escrita

    if ref.tipo == "playlist":
        playlist = await chamar_metodo_async(cliente, "playlist", ref.id)
        faixas = playlist.faixas
        plano = await em_fio(
            planejar_playlist, settings, cliente, playlist.titulo, faixas, playlist_id=str(playlist.id)
        )
    elif ref.tipo == "track" or ref.track_id:
        faixas = [await chamar_metodo_async(cliente, "faixa", ref.track_id or ref.id)]
        plano = await em_fio(planejar_album, settings, cliente, faixas, completo=False)
        plano.faixa_avulsa = True
    elif ref.tipo == "album":
        faixas = (await chamar_metodo_async(cliente, "album", ref.id)).faixas
        plano = await em_fio(planejar_album, settings, cliente, faixas)
    else:
        raise DeezerUltraError(
            f"--tag-only pede faixa, álbum ou playlist (veio {ref.tipo or 'id sem tipo'}); "
            "artista não é retagado como álbum"
        )
    # Busca somente leitura também nas variantes etiquetadas
    # ([FLAC 24／192]/mista): álbum baixado em qualidade 3 mora lá,
    # e procurar só na pasta sem etiqueta retagava zero arquivos
    # com sucesso (review devin PR #8). Identidade por DEEZER_ID na
    # variante; nome igual de outra faixa nunca é sobrescrito.
    achados, raizes = await em_fio(localizar_arquivos_existentes, settings, plano)
    alterados = 0
    for faixa in faixas:
        caminho = achados.get(faixa.id, "")
        if not caminho:
            continue
        from deezer_dl.downloads.downloader import ids_musicbrainz_async

        musicbrainz_ids = (
            None if getattr(args, "dry_run", False) else await ids_musicbrainz_async(settings, faixa)
        )
        if await em_fio(
            tags_escrita.gravar,
            caminho,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real="",  # sem download: COMMENT real preservado
            dry_run=bool(getattr(args, "dry_run", False)),
            omitir=tags_escrita.toggles_ligados(settings),
            musicbrainz_ids=musicbrainz_ids,
        ):
            alterados += 1
    verbo = "seriam retagados" if getattr(args, "dry_run", False) else "retagado(s)"
    pastas = sorted(set(raizes.values())) or [plano.pasta]
    _linha(f"Tags: {alterados} arquivo(s) {verbo} em {', '.join(destino_curto(x) for x in pastas)}")
    if not achados:
        _aviso("Tags: nenhum arquivo local correspondente; nada retagado", erro=True)
        return 1
    return 0


@fronteira_comando
async def _perguntar_qualidade(args: argparse.Namespace, settings: settings_mod.Settings) -> None:
    """Qualidade no fim da seleção (``-sq``/config pula a pergunta).

    Sem TTY não pergunta: usa -q/config. Resposta: 0/1/2/3 ou ``p``
    para a prévia oficial; vazio mantém o configurado.
    """
    if getattr(args, "skip_quality", False) or settings.interactive_skip_quality:
        return
    if getattr(args, "quality", None) is not None or getattr(args, "preview", False):
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    _linha(
        "Qualidade: 0=MP3 128 · 1=MP3 320 · 2=FLAC · "
        f"3=FLAC Hi-Res (teto 24/192) · p=prévia 30s [atual: {QUALITY_NAMES[settings.quality]}]"
    )
    try:
        resposta = (await perguntar(_prompt_texto("Escolha"))).strip().lower()
    except EOFError:
        return
    if resposta in ("0", "1", "2", "3"):
        settings.quality = int(resposta)
    elif resposta in ("p", "preview", "previa", "prévia"):
        settings.preview = True
    settings.validate()


def _eh_atalho(args: argparse.Namespace) -> bool:
    return atalho_mod.ativo() or bool(getattr(args, "atalho", False))


def _terminal_interativo() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def _nome_resultado(item: ResultadoBusca) -> str:
    """``Título - Artista 🅴`` (música-artista, sem caminho)."""
    from deezer_dl.cli.colecoes import nome_faixa

    return nome_faixa(item.titulo, item.artista, item.explicita)


@fronteira_comando
async def _menu_texto(titulo: str, opcoes: list[str]) -> int | None:
    """Menu numerado conciso; devolve o índice ou None (cancelar/EOF)."""
    if not quiet_ativo():
        print(titulo)
        for numero, opcao in enumerate(opcoes, 1):
            print(f"  [{numero}] {opcao}")
        print("  [0] Cancelar")
    while True:
        try:
            resposta = (await perguntar(f"Escolha (0-{len(opcoes)}): ")).strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if resposta == "0":
            return None
        if resposta.isdecimal() and 1 <= int(resposta) <= len(opcoes):
            return int(resposta) - 1
        print(f"[!] escolha entre 0 e {len(opcoes)}", file=sys.stderr)


def _favoritos_resultados(
    cliente: ClienteDeezer, subtipo: str, limite: int
) -> tuple[list[ResultadoBusca], str, str]:
    """Favoritos da conta como resultados do seletor (tipo, título)."""
    if subtipo == "track":
        resultados = [
            ResultadoBusca(
                id=faixa.id,
                tipo="track",
                titulo=faixa.titulo,
                artista=faixa.artista,
                artista_id=faixa.artista_id,
                album=faixa.album,
                album_id=faixa.album_id,
                duracao_segundos=faixa.duracao_segundos,
                ano=faixa.ano,
                data=faixa.data,
                explicita=faixa.explicita,
                capa_url=faixa.capa_url,
                link=faixa.link,
                isrc=faixa.isrc,
            )
            for faixa in cliente.favoritos_faixas(limite)
        ]
        return resultados, "track", "Favoritos: faixas"
    if subtipo == "album":
        return cliente.favoritos_albuns(limite), "album", "Favoritos: álbuns"
    if subtipo == "artist":
        return cliente.favoritos_artistas(limite), "artist", "Favoritos: artistas"
    return cliente.minhas_playlists(limite), "playlist", "Minhas playlists"


async def _favoritos_resultados_async(
    cliente: ClienteDeezer, subtipo: str, limite: int
) -> tuple[list[ResultadoBusca], str, str]:
    """``_favoritos_resultados`` pelo cliente async."""
    if subtipo == "track":
        faixas = await chamar_metodo_async(cliente, "favoritos_faixas", limite)
        resultados = [
            ResultadoBusca(
                id=faixa.id,
                tipo="track",
                titulo=faixa.titulo,
                artista=faixa.artista,
                artista_id=faixa.artista_id,
                album=faixa.album,
                album_id=faixa.album_id,
                duracao_segundos=faixa.duracao_segundos,
                ano=faixa.ano,
                data=faixa.data,
                explicita=faixa.explicita,
                capa_url=faixa.capa_url,
                link=faixa.link,
                isrc=faixa.isrc,
            )
            for faixa in faixas
        ]
        return resultados, "track", "Favoritos: faixas"
    if subtipo == "album":
        return (
            await chamar_metodo_async(cliente, "favoritos_albuns", limite),
            "album",
            "Favoritos: álbuns",
        )
    if subtipo == "artist":
        return (
            await chamar_metodo_async(cliente, "favoritos_artistas", limite),
            "artist",
            "Favoritos: artistas",
        )
    return await chamar_metodo_async(cliente, "minhas_playlists", limite), "playlist", "Minhas playlists"


@fronteira_comando
async def _cmd_search(args: argparse.Namespace) -> int:
    """Busca interativa real (seletor do núcleo) com fallback textual.

    Sem termo e sem ``-t`` abre o menu dos irmãos (faixas/álbuns/
    artistas/playlists/favoritos; favoritos abre o submenu da conta).
    Com termo, ``-t`` manda (padrão track). No terminal: TUI
    tabela/cartão/compacto, seleção única/múltipla, drill-down
    artista→álbuns→faixas (e álbum/playlist→faixas), baixar ou
    enfileirar, paginação (``m``), histórico ↑↓ e qualidade no fim
    (``-sq`` pula). Sem TTY lista enriquecido; ``--interativo``
    força o seletor textual (a-Shell/pipe) e ``--listar`` só lista.
    ``--atalho`` não tem seleção possível: baixa o 1º resultado
    (ou enfileira com ``--enfileirar``), banner e resumo total.
    """
    from deezer_dl.cli import busca as busca_mod

    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings, validar_letra=not getattr(args, "listar", False))
    cliente = await em_fio(_cliente, args, settings)
    pasta_config = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    termo = " ".join(getattr(args, "termo", []) or []).strip()
    tipo = getattr(args, "tipo", None) or getattr(args, "type", None)
    atalho = _eh_atalho(args)
    limite = max(1, int(getattr(args, "limite", 25) or 25))
    indice = max(0, int(getattr(args, "indice", 0) or 0))
    dry_run = bool(getattr(args, "dry_run", False))
    resultados: list[ResultadoBusca] | None = None
    titulo_lista = ""
    paginar_raiz: Callable[[Any], int] | None = None

    if atalho and not termo and tipo != "favorites":
        raise DeezerUltraError("uso: dzdl search --atalho <termo> [-t track|album|artist|playlist]")
    if tipo == "favorites" or (not termo and not tipo):
        # Menu tipo/favoritos igual qobuz/tidal. Sem terminal (e sem
        # --interativo textual) não há menu: uso claro, sem travar.
        if tipo != "favorites":
            if not (_terminal_interativo() or getattr(args, "interativo", False)):
                raise DeezerUltraError(
                    "uso: dzdl search <termo> [-t track|album|artist|playlist] "
                    "(sem termo, o menu pede terminal ou --interativo)"
                )
            escolha = await chamar(
                _menu_texto, "O que buscar?", ["Faixas", "Álbuns", "Artistas", "Playlists", "Favoritos"]
            )
            if escolha is None:
                return 0
            tipo = ["track", "album", "artist", "playlist", "favorites"][escolha]
        if tipo == "favorites":
            if atalho:
                subtipo = "track"
            else:
                if not (_terminal_interativo() or getattr(args, "interativo", False)):
                    raise DeezerUltraError("favoritos pedem terminal ou --interativo p/ escolher o tipo")
                escolha_fav = await chamar(
                    _menu_texto,
                    "Quais favoritos?",
                    ["Faixas", "Álbuns", "Artistas", "Minhas playlists"],
                )
                if escolha_fav is None:
                    return 0
                subtipo = ["track", "album", "artist", "playlist"][escolha_fav]
            resultados, tipo, titulo_lista = await _favoritos_resultados_async(cliente, subtipo, limite)
            termo = titulo_lista
    if resultados is None:
        tipo = tipo or "track"
        if not termo:
            if not (busca_mod.eh_interativo() or getattr(args, "interativo", False)):
                raise DeezerUltraError("uso: dzdl search <termo> [-t track|album|artist|playlist]")
            termo = await chamar(
                busca_mod.perguntar_termo_async,
                tipo,
                await chamar(busca_mod.carregar_historico_async, pasta_config),
                settings.accent_color,
            )
            if not termo:
                return 0
        if not dry_run and not atalho:
            # Simulação/Atalho não gravam nada: nem o termo no
            # histórico (review devin PR #7).
            await chamar(busca_mod.salvar_historico_async, pasta_config, termo)
        resultados = await chamar_metodo_async(cliente, "buscar", termo, tipo, limite, indice=indice)
        titulo_lista = f"Busca: {termo}"
        tipo_busca: str = tipo

        def paginar_raiz(estado: Any, _termo: str = termo, _tipo: str = tipo_busca) -> int:
            novos = cliente.buscar(_termo, _tipo, limite, indice=indice + len(estado.itens))
            return estado.acrescentar(novos)

    if getattr(args, "sort_date", False) or settings.interactive_sort_date:
        estado_ordenado = busca_mod.EstadoBusca(
            itens=list(resultados), titulo=titulo_lista, tipo=tipo or "track"
        )
        estado_ordenado.ordenar_data()
        resultados = list(estado_ordenado.itens)
    if not resultados:
        if atalho:
            atalho_mod.registrar_aviso(termo, "nada encontrado")
            return 1
        _linha(f"Busca: nada encontrado para {termo!r} ({tipo})")
        return 1
    if atalho:
        item = resultados[0]
        if getattr(args, "listar", False):
            # --listar é somente leitura também no Atalho: não baixa
            # nem enfileira (review devin PR #21).
            atalho_mod.registrar_aviso(
                _nome_resultado(item),
                f"listar: {len(resultados)} resultado(s); nada baixado",
            )
            return 0
        for atributo in ("tag_only", "no_sentinel", "atalho_json"):
            if not hasattr(args, atributo):
                setattr(args, atributo, False)
        if getattr(args, "enfileirar", False):
            link = item.link or f"https://www.deezer.com/{item.tipo}/{item.id}"
            if dry_run:
                atalho_mod.registrar_aviso(_nome_resultado(item), "dry-run: iria p/ a fila")
                return 0
            await em_fio(
                _gravar_item_deezer,
                link,
                perfil=getattr(args, "perfil", "") or "",
                nome=item.rotulo(),
                flags=_flags_para_guardar(_flags_guardadas(args)),
            )
            atalho_mod.registrar_aviso(_nome_resultado(item), "na fila")
            return 0
        try:
            return await chamar(_baixar_ref, args, settings, cliente, Referencia(tipo=item.tipo, id=item.id))
        except DeezerUltraError as exc:
            atalho_mod.registrar_aviso(_nome_resultado(item), f"falha: {exc}")
            return 1
    tipo = tipo or "track"
    layout = getattr(args, "interactive_layout", "") or settings.interactive_layout
    if layout == "auto" and settings.ui_density == "compact":
        layout = "compacto"  # --ui compact: seletor compacto (fatia 1)
    interativo = bool(getattr(args, "interativo", False)) or (
        busca_mod.eh_interativo() and not getattr(args, "listar", False)
    )
    if not interativo:
        estado_lista = busca_mod.EstadoBusca(itens=resultados, titulo=titulo_lista, tipo=tipo)
        if getattr(args, "sort_date", False) or settings.interactive_sort_date:
            estado_lista.ordenar_data()
        if not quiet_ativo():
            for linha in busca_mod.renderizar(
                estado_lista, largura=busca_mod.largura_terminal(), preferencia=layout, janela=limite
            ):
                print(linha)
        _linha("Baixar: dzdl dl <ID> [--preview] · interativo: dzdl search <termo> --interativo")
        return 0

    multiplo = bool(getattr(args, "multiplo", False))
    # Pilha de drill-down: (estado, buscador de próxima página|None)
    pilha: list[tuple[busca_mod.EstadoBusca, Callable[[busca_mod.EstadoBusca], int] | None]] = []

    def estado_raiz() -> busca_mod.EstadoBusca:
        estado = busca_mod.EstadoBusca(
            itens=list(resultados), titulo=titulo_lista, tipo=tipo, multiplo=multiplo
        )
        if getattr(args, "sort_date", False) or settings.interactive_sort_date:
            estado.ordenar_data()
        return estado

    pilha.append((estado_raiz(), paginar_raiz))
    while pilha:
        estado, paginar = pilha[-1]
        acao, selecionados = await chamar(
            busca_mod.selecionar_async,
            estado,
            preferencia=layout,
            accent=settings.accent_color,
            forcar_textual=bool(getattr(args, "interativo", False)) and not busca_mod.eh_interativo(),
        )
        if acao == "sair":
            return 0
        if acao == "voltar":
            pilha.pop()
            continue
        if acao == "mais":
            if paginar is None or not await em_fio(paginar, estado):
                _linha("Busca: sem mais resultados")
            continue
        if acao == "abrir" and selecionados:
            alvo = selecionados[0]
            if alvo.tipo == "artist":
                albuns = await chamar_metodo_async(cliente, "artista_albuns", alvo.id, limite)
                for album in albuns:
                    if not album.artista:
                        album.artista = alvo.titulo
                artista_id = alvo.id

                def paginar_albuns(est: busca_mod.EstadoBusca, aid: str = artista_id) -> int:
                    return est.acrescentar(cliente.artista_albuns(aid, limite, indice=len(est.itens)))

                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=albuns,
                            titulo=f"Álbuns de {alvo.titulo}",
                            tipo="album",
                            multiplo=multiplo,
                        ),
                        paginar_albuns,
                    )
                )
            elif alvo.tipo == "album":
                from deezer_dl.nucleo.explicito import limpar_marcador as _limpar_cabecalho

                faixas = await chamar_metodo_async(cliente, "album_faixas", alvo.id)
                for faixa in faixas:
                    faixa.album = faixa.album or alvo.titulo
                    faixa.album_id = faixa.album_id or alvo.id
                    faixa.artista = faixa.artista or alvo.artista
                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=faixas,
                            titulo=(
                                f"{alvo.artista} — {_limpar_cabecalho(alvo.titulo)} — faixas"
                                if alvo.artista
                                else f"{_limpar_cabecalho(alvo.titulo)} — faixas"
                            ),
                            tipo="track",
                            multiplo=True,
                        ),
                        None,
                    )
                )
            elif alvo.tipo == "playlist":
                from deezer_dl.nucleo.explicito import limpar_marcador as _limpar_cabecalho

                faixas = await chamar_metodo_async(cliente, "playlist_faixas", alvo.id)
                pilha.append(
                    (
                        busca_mod.EstadoBusca(
                            itens=faixas,
                            titulo=f"{_limpar_cabecalho(alvo.titulo)} — faixas",
                            tipo="track",
                            multiplo=True,
                        ),
                        None,
                    )
                )
            else:
                _linha("Busca: faixa não abre; Enter baixa, f enfileira")
            continue
        if acao in ("baixar", "enfileirar") and selecionados:
            if getattr(args, "enfileirar", False):
                acao = "enfileirar"
            if acao == "enfileirar":
                for item in selecionados:
                    link = item.link or f"https://www.deezer.com/{item.tipo}/{item.id}"
                    if dry_run:
                        _linha(
                            f"Simulação: seria adicionado à fila "
                            f"[ DEEZER · {item.tipo.upper()} ] {_nome_resultado(item)}"
                        )
                        continue
                    await em_fio(
                        _gravar_item_deezer,
                        link,
                        perfil=getattr(args, "perfil", "") or "",
                        nome=item.rotulo(),
                        flags=_flags_para_guardar(_flags_guardadas(args)),
                    )
                    _linha(f"Fila: adicionado [ DEEZER · {item.tipo.upper()} ] {_nome_resultado(item)}")
                return 0
            await chamar(_perguntar_qualidade, args, settings)
            for atributo in ("tag_only", "no_sentinel", "atalho", "atalho_json"):
                if not hasattr(args, atributo):
                    setattr(args, atributo, False)
            codigos_sel: list[int] = []
            total_sel = len(selecionados)
            for posicao, item in enumerate(selecionados, 1):
                from deezer_dl.cli.colecoes import indice_texto

                _linha(f"{indice_texto(posicao, total_sel)} Baixando: {_nome_resultado(item)}")
                try:
                    codigos_sel.append(
                        await chamar(
                            _baixar_ref, args, settings, cliente, Referencia(tipo=item.tipo, id=item.id)
                        )
                    )
                except DeezerUltraError as exc:
                    _aviso(exc, erro=True)
                    codigos_sel.append(1)
            return _combinar_codigos(*codigos_sel)
    return 0


@fronteira_comando
async def _cmd_lucky(args: argparse.Namespace) -> int:
    """Baixa os N primeiros resultados (``-n``), igual aos irmãos.

    Antes baixava o N-ésimo. ``-n`` mínimo 1 (parser), teto de 100
    com aviso; menos resultados que N baixa os que há e avisa. Um
    item que falha não aborta os outros.
    """
    from deezer_dl.cli.colecoes import indice_texto

    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    termo = " ".join(args.termo)
    tipo = getattr(args, "tipo", None) or getattr(args, "type", "track") or "track"
    numero = int(getattr(args, "number", 1) or 1)
    atalho = _eh_atalho(args)
    if numero > 100:
        if atalho:
            atalho_mod.registrar_aviso(termo, f"-n {numero} acima do teto de 100; baixando 100")
        else:
            _linha(f"Lucky: -n {numero} acima do teto de 100; baixando os 100 primeiros")
        numero = 100
    cliente = await em_fio(_cliente, args, settings)
    resultados = await chamar_metodo_async(cliente, "buscar", termo, tipo, numero)
    if not resultados:
        if atalho:
            atalho_mod.registrar_aviso(termo, "nada encontrado")
            return 1
        raise DeezerUltraError(f"lucky: nada encontrado para {termo!r} ({tipo})")
    escolhidos = resultados[:numero]
    if len(escolhidos) < numero:
        if atalho:
            atalho_mod.registrar_aviso(termo, f"só {len(escolhidos)} resultado(s)")
        else:
            _linha(f"Lucky: só {len(escolhidos)} resultado(s) p/ {termo!r} ({tipo})")
    for atributo in ("tag_only", "no_sentinel", "atalho_json"):
        if not hasattr(args, atributo):
            setattr(args, atributo, False)
    codigos_lucky: list[int] = []
    for posicao, item in enumerate(escolhidos, 1):
        if not atalho:
            _linha(f"{indice_texto(posicao, len(escolhidos))} {_nome_resultado(item)}")
        try:
            codigos_lucky.append(
                await chamar(_baixar_ref, args, settings, cliente, Referencia(tipo=tipo, id=item.id))
            )
        except DeezerUltraError as exc:
            if atalho:
                atalho_mod.registrar_aviso(_nome_resultado(item), f"falha: {exc}")
            else:
                _aviso(f"{_nome_resultado(item)}: {exc}", erro=True)
            codigos_lucky.append(1)
    return _combinar_codigos(*codigos_lucky)


def _ler_grupos_retry(raiz: str) -> list[dict[str, object]]:
    """Sentinelas ``.missing.txt`` sob a raiz (disco; roda em fio)."""
    grupos: list[dict[str, object]] = []
    if os.path.isdir(raiz):
        for pasta, _sub, arquivos in os.walk(raiz):
            for nome in sorted(arquivos):
                if not nome.endswith(".missing.txt"):
                    continue
                contexto = ""
                preview: bool | None = None
                cover_priority = ""
                ordem: list[tuple[str, str, str, str]] = []
                ids: list[str] = []
                incompletudes: list[str] = []
                with open(os.path.join(pasta, nome), encoding="utf-8", errors="replace") as fh:
                    for linha in fh:
                        linha = linha.strip()
                        if linha.startswith("#contexto:"):
                            contexto = linha[len("#contexto:") :]
                        elif linha.startswith("#preview:"):
                            preview = linha[len("#preview:") :] == "1"
                        elif linha.startswith("#cover-priority:"):
                            cover_priority = linha[len("#cover-priority:") :]
                        elif linha.startswith("#incompleto:"):
                            incompletudes = [item for item in linha[len("#incompleto:") :].split(",") if item]
                        elif linha.startswith("#faixa:"):
                            partes = linha[len("#faixa:") :].split("|", 3)
                            if len(partes) == 3 and partes[0]:
                                partes = [partes[0], partes[1], "", partes[2]]
                            if len(partes) == 4 and partes[0]:
                                ordem.append((partes[0], partes[1], partes[2], partes[3]))
                        elif eh_id(linha):
                            ids.append(linha)
                if ids:
                    grupos.append(
                        {
                            "pasta": pasta,
                            "contexto": contexto,
                            "preview": preview,
                            "cover_priority": cover_priority,
                            "ordem": ordem,
                            "ids": ids,
                            "incompletudes": incompletudes,
                        }
                    )
    return grupos


@fronteira_comando
async def _cmd_retry(args: argparse.Namespace) -> int:
    """Retoma os .missing.txt na pasta da sentinela, do jeito original.

    Destino é a pasta onde a sentinela mora (não o padrão atual do
    perfil), o modo --preview gravado na sentinela vale de novo, a
    posição/nome de cada faixa é o do lote original e o M3U é
    regenerado da ordem completa. Sentinela antiga, sem metadados,
    retoma na mesma pasta com o preview do perfil/flag.
    """
    import dataclasses

    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    raiz = os.path.expanduser(getattr(args, "pasta", "") or settings.directory)
    grupos = await em_fio(_ler_grupos_retry, raiz)
    if not grupos:
        args.comando = "retry"
        return await chamar(_cmd_local, args)
    for atributo in ("tag_only", "no_sentinel", "playlist_as_albums", "no_m3u", "dry_run"):
        if not hasattr(args, atributo):
            setattr(args, atributo, False)
    cliente = await em_fio(_cliente, args, settings)
    codigos_retry: list[int] = []
    for grupo in grupos:
        pasta = str(grupo["pasta"])
        contexto = str(grupo["contexto"])
        ordem_bruta = grupo["ordem"]
        ordem_grupo: list[tuple[str, str, str, str]] = (
            list(ordem_bruta) if isinstance(ordem_bruta, list) else []
        )
        ids_brutos = grupo["ids"]
        ids_grupo: list[str] = list(ids_brutos) if isinstance(ids_brutos, list) else []
        por_id = {fid: (numero, total, nome) for fid, numero, total, nome in ordem_grupo}
        settings_grupo = settings
        if grupo["preview"] is not None and not getattr(args, "preview", False):
            settings_grupo = dataclasses.replace(settings_grupo, preview=bool(grupo["preview"]))
        # Requisito de capa da sentinela vale no retry (flag
        # explícita da rodada vence).
        if grupo.get("cover_priority") and not getattr(args, "cover_priority", ""):
            settings_grupo = dataclasses.replace(settings_grupo, cover_priority=str(grupo["cover_priority"]))
        faixas: list[Faixa] = []
        destinos: dict[int, str] = {}

        def _faixa_retry(fid: str) -> Faixa | Exception:
            try:
                return cliente.faixa(fid)
            except DeezerUltraError as exc:
                return exc

        # Planejamento do retry em paralelo (ordem da sentinela fica).
        buscadas = await _paralelo_limite_async(ids_grupo, _faixa_retry, settings.max_workers)
        for fid, buscada in zip(ids_grupo, buscadas, strict=True):
            if isinstance(buscada, Exception):
                if atalho_mod.ativo() or getattr(args, "atalho", False):
                    atalho_mod.registrar_falha(fid, str(buscada))
                else:
                    _aviso(f"Retry: faixa {fid} — {buscada}", erro=True)
                codigos_retry.append(1)
                continue
            faixa = buscada
            if not await _filtrar_blacklist_async(args, settings, [faixa]):
                codigos_retry.append(3)  # filtrado: continua pendente
                continue
            numero, total, nome = por_id.get(fid, ("", "", ""))
            if numero.isdecimal():
                faixa.numero = int(numero)
            if total.isdecimal():
                # Total original do lote; sem ele, o da API (pode ser
                # desconhecido) -- nunca o tamanho do subconjunto.
                faixa.total_faixas = int(total)
            if nome:
                destinos[len(faixas)] = os.path.join(pasta, nome)
            faixas.append(faixa)
        if not faixas:
            continue
        m3u_ordem = [nome for _fid, _numero, _total, nome in ordem_grupo]
        m3u_existente = os.path.join(pasta, "playlist.m3u")
        tem_m3u = await em_fio(os.path.isfile, m3u_existente)
        if not m3u_ordem and tem_m3u:

            def _ler_m3u(caminho_m3u: str = m3u_existente) -> list[str]:
                with open(caminho_m3u, encoding="utf-8", errors="replace") as fh:
                    return [linha.strip() for linha in fh if linha.strip() and not linha.startswith("#")]

            m3u_ordem = await em_fio(_ler_m3u)
        eh_playlist = contexto.startswith(("playlist:", "playlist-id:")) or (not contexto and tem_m3u)
        incompletudes_brutas = grupo.get("incompletudes")
        incompletudes_retry = (
            [str(item) for item in incompletudes_brutas] if isinstance(incompletudes_brutas, list) else []
        )
        plano = PlanoLote(
            faixas=faixas,
            pasta=pasta,
            qualidades={f.id: "MP3 prévia 30s" if settings_grupo.preview else "" for f in faixas},
            destinos=destinos,
            m3u_ordem=m3u_ordem,
            contexto=contexto,
            preview=settings_grupo.preview,
            ordem_completa=False,
            # Retry mora na pasta da sentinela (playlist ou álbum,
            # onde ela estiver): nunca renomeia p/ pasta de álbum
            # com etiqueta, mesmo recuperando faixa com quality=3
            # (review devin PR #8).
            tipo_destino="retry",
            incompletudes=incompletudes_retry,
        )
        if contexto.startswith("playlist-id:"):
            subtitulo = contexto.split(":", 2)[2] if contexto.count(":") >= 2 else pasta
        elif ":" in contexto:
            subtitulo = contexto.split(":", 1)[1]
        else:
            subtitulo = pasta
        codigos_retry.append(
            await chamar(
                _executar_plano,
                args,
                settings_grupo,
                cliente,
                plano,
                titulo="Retry",
                subtitulo=subtitulo,
                playlist=eh_playlist,
                contexto=contexto,
                painel_inicial=True,
                capa_url="" if eh_playlist else (faixas[0].capa_url if faixas else ""),
            )
        )
    return _combinar_codigos(*codigos_retry)


@fronteira_comando
async def _cmd_login(args: argparse.Namespace) -> int:
    settings = await em_fio(_settings, args)
    if getattr(args, "status", False):
        return await chamar(_cmd_auth, args)
    navegador = "auto"
    if getattr(args, "browser", ""):
        metodo = "browser"
        navegador = str(args.browser)
    elif getattr(args, "from_browser", ""):
        metodo = "from-browser"
        navegador = str(args.from_browser)
    elif getattr(args, "web", False):
        metodo = "web"
    elif getattr(args, "token", False):
        metodo = "token"
    elif getattr(args, "oauth", False):
        metodo = "oauth"
    else:
        metodo = "arl"
    explicito = bool(
        getattr(args, "browser", "")
        or getattr(args, "from_browser", "")
        or getattr(args, "web", False)
        or getattr(args, "token", False)
        or getattr(args, "oauth", False)
        or getattr(args, "arl", False)
    )
    guardou, app_id = await chamar(
        login_mod.executar_login_async,
        _pasta_perfil(args),
        accent=settings.accent_color,
        app_id_atual=settings.app_id,
        metodo=metodo,
        navegador=navegador,
        porta=int(getattr(args, "port", 11113) or 11113),
        abrir_navegador=not getattr(args, "no_browser", False),
        # Método explícito é a intenção: não pergunta antes se mantém
        # a sessão atual (nem trava sem TTY).
        confirmar_troca=not explicito,
    )
    if app_id and app_id != settings.app_id:
        # Cirúrgico: só app_id muda, comentários/segredos ficam.
        await em_fio(settings_mod.definir, "app_id", app_id, _pasta_perfil(args))
    if explicito and not guardou:
        _aviso("Login: nada foi guardado (sessão anterior mantida)", erro=True)
        return 1
    return 0


def _estado_conta_atualizado(
    pasta: str | None, settings: settings_mod.Settings, *, somente_leitura: bool = False
) -> tuple[dict[str, object], str]:
    """Estado da conta, reconfirmando entitlement ARL na API.

    Sessão antiga/sem campos (ou salva por parsing que não lia os
    campos aninhados) se corrige sozinha: o entitlement recém-provado
    é fundido na sessão guardada sem apagar valor com vazio. Falha de
    rede não inventa plano: mostra o guardado, dizendo que não foi
    possível confirmar agora.
    """
    sessao = auth.ler_sessao(pasta)
    if not sessao.arl:
        return auth.estado_login(pasta), ""
    if (sessao.can_stream_hq or sessao.can_stream_lossless) and sessao.country:
        # HQ/lossless já provado e país guardado: nada a reconfirmar
        # (auth/doctor não viram chamada de rede à toa). O caso do
        # relato -- padrão/desconhecido e país vazio -- reconfirma.
        return auth.estado_login(pasta), ""
    try:
        dados = ClienteDeezer(proxy=settings.proxy).validar_arl_completo(sessao.arl)
    except Exception as exc:  # rede/sessão: nunca ecoar credencial
        detalhe = str(exc) if isinstance(exc, DeezerUltraError) else type(exc).__name__
        return (
            auth.estado_login(pasta),
            f"entitlement guardado; não foi possível confirmar agora ({detalhe})",
        )
    # Logout/troca de conta durante a consulta vence: só grava se a
    # sessão guardada ainda for a mesma que foi consultada.
    atual = auth.ler_sessao(pasta)
    if atual.arl != sessao.arl or atual.metodo != sessao.metodo:
        return auth.estado_login(pasta), "sessão mudou durante a consulta; resposta descartada"
    auth.atualizar_entitlement(atual, dados)
    if somente_leitura:
        # dry-run/JSON confirmam sem regravar a sessão: estado
        # fundido só na resposta.
        estado = auth.estado_login(pasta)
        estado.update(
            {
                "can_stream_hq": atual.can_stream_hq,
                "can_stream_lossless": atual.can_stream_lossless,
                "can_stream_hires": atual.can_stream_hires,
                "country": atual.country,
                "offer_name": atual.offer_name,
                "nome": atual.nome or estado.get("nome"),
                "entitlement_confirmado": bool(atual.can_stream_hq or atual.can_stream_lossless),
            }
        )
        estado["plano"] = auth.rotulo_plano(
            atual.can_stream_hq, atual.can_stream_lossless, atual.can_stream_hires
        )
        return estado, "entitlement confirmado agora na API do Deezer (sem regravar: somente leitura)"
    auth.salvar_sessao(atual, pasta)
    return auth.estado_login(pasta), "entitlement confirmado agora na API do Deezer"


@fronteira_comando
async def _cmd_auth(args: argparse.Namespace) -> int:
    settings = await em_fio(_settings, args)
    # Estado da conta pode reconfirmar entitlement na rede: em fio.
    estado, nota_validacao = await em_fio(
        _estado_conta_atualizado,
        _pasta_perfil(args),
        settings,
        somente_leitura=bool(getattr(args, "json", False)),
    )
    if getattr(args, "json", False):
        if nota_validacao:
            estado = {**estado, "validacao": nota_validacao}
        print(json.dumps(estado, ensure_ascii=False, indent=2))
        return 0 if estado.get("logado") else 1
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    if not estado.get("logado"):
        _retro.emitir(
            ap.painel(
                "CONTA",
                pares=[
                    ("Login", "sem sessão guardada"),
                    ("Catálogo", "API pública; com ARL, gateway primeiro"),
                ],
            ),
            ap.resumo(
                "Resumo",
                [("Sessão", "ausente", "login necessário p/ faixas completas")],
                conclusao="Conta Deezer: sem login",
                status_conclusao="atencao",
                comando="dzdl login" if login_mod.eh_ios_ashell() else "dzdl login --browser",
                rotulo_comando="Para entrar",
                sufixo_comando="(abre deezer.com/login; ARL oculto)"
                if login_mod.eh_ios_ashell()
                else "(ou --from-browser, --web, --arl)",
            ),
        )
        return 1
    guardado = estado.get("guardado_em")
    quando = (
        time.strftime("%d/%m/%Y %H:%M", time.localtime(int(str(guardado)))) if guardado else "não registrado"
    )
    metodo = str(estado.get("metodo") or "")
    pares: list[tuple[str, str]] = [
        ("Login", "sessão guardada neste aparelho (valor nunca exibido)"),
        ("Método", str(estado.get("origem") or metodo or "OAuth oficial")),
        ("Conta", str(estado.get("nome") or estado.get("usuario_id") or "não registrada")),
        ("Guardado em", quando),
    ]
    pares.append(("Plano", str(estado.get("plano") or "não confirmado")))
    if estado.get("offer_name"):
        pares.append(("Oferta", str(estado["offer_name"])))
    pares.append(("País", str(estado.get("country") or "não confirmado")))
    pares.append(
        (
            "Validação",
            nota_validacao or "a API valida o token no uso da conta",
        )
    )
    _retro.emitir(
        ap.painel("CONTA", pares=pares),
        ap.resumo(
            "Resumo",
            [("Sessão", "guardada", "valor nunca exibido")],
            conclusao="Conta Deezer: logado",
            comando="dzdl login",
            rotulo_comando="Trocar de conta",
            sufixo_comando="(sair: dzdl logout)",
        ),
    )
    return 0


@fronteira_comando
async def _cmd_config(args: argparse.Namespace) -> int:
    pasta = _pasta_perfil(args)
    quer_json = bool(getattr(args, "json", False))
    dry = bool(getattr(args, "dry_run", False))
    forcar = bool(getattr(args, "force", False) or getattr(args, "yes", False))
    if args.acao == "reset":
        # Sem TTY nunca trava esperando prompt: -y/--force grava o
        # padrão atual (com backup); sem confirmação e sem terminal,
        # erro conciso nomeando a flag. Com terminal, assistente.
        if dry:
            destino = await em_fio(settings_mod.backup_config, "", pasta, dry_run=True)
            if quer_json:
                print(json.dumps({"acao": "reset", "dry_run": True, "backup": destino}, ensure_ascii=False))
            else:
                _linha(f"Config: reset (simulação), backup em {destino_curto(destino)}; nada gravado")
            return 0
        if forcar:
            destino = await em_fio(settings_mod.backup_config, "", pasta)
            await em_fio(settings_mod.salvar, settings_mod.Settings(), pasta, limpar=True)
            if quer_json:
                print(json.dumps({"acao": "reset", "backup": destino, "gravado": True}, ensure_ascii=False))
            else:
                _linha(f"Config: reset, padrão gravado (backup: {destino_curto(destino)})")
            return 0
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise DeezerUltraError(
                "config reset sem terminal não pergunta: use -y/--force (com backup) ou --dry-run"
            )
        return await chamar(assistente.executar_async, pasta, reiniciar=True)
    if args.acao in ("backup", "exportar", "importar", "validar"):
        if args.acao == "validar":
            faltantes = await em_fio(settings_mod.chaves_faltantes, pasta)
            desconhecidas = await em_fio(settings_mod.chaves_desconhecidas, pasta)
            invalidas: list[str] = []
            try:
                await em_fio(settings_mod.carregar, pasta)
            except Exception as exc:
                invalidas.append(str(exc))
            valido = not (faltantes or desconhecidas or invalidas)
            if quer_json:
                print(
                    json.dumps(
                        {
                            "valido": valido,
                            "faltantes": faltantes,
                            "desconhecidas": desconhecidas,
                            "invalidas": invalidas,
                            "arquivo": settings_mod.caminho_config(pasta),
                        },
                        ensure_ascii=False,
                    )
                )
            elif getattr(args, "atalho", False):
                print(f"Config: {'válida' if valido else 'incompleta/inválida'}")
                for rotulo_v, lista_v in (
                    ("faltante", faltantes),
                    ("desconhecida", desconhecidas),
                    ("inválida", invalidas),
                ):
                    for item_v in lista_v:
                        print(f"{rotulo_v}: {item_v}")
            else:
                _linha(
                    f"Config: {'válida' if valido else 'incompleta/inválida'}; "
                    f"{len(faltantes)} faltante(s), {len(desconhecidas)} desconhecida(s), "
                    f"{len(invalidas)} inválida(s)" + (" (dzdl config completar)" if faltantes else "")
                )
                for item_v in invalidas:
                    _aviso(f"Config inválida: {item_v}", erro=True)
            return 0 if valido else 1
        if args.acao == "backup":
            destino = await em_fio(
                settings_mod.backup_config, getattr(args, "saida", "") or args.chave, pasta, dry_run=dry
            )
            if quer_json:
                print(json.dumps({"backup": destino, "dry_run": dry}, ensure_ascii=False))
            else:
                _linha(f"Config: backup{' (simulação)' if dry else ''} em {destino_curto(destino)}")
            return 0
        if args.acao == "exportar":
            dados_export = await em_fio(settings_mod.exportar_config, pasta)
            destino_export = getattr(args, "saida", "") or args.chave
            if destino_export and not dry:
                caminho_export = os.path.expanduser(destino_export)
                if await em_fio(os.path.exists, caminho_export) and not forcar:
                    raise DeezerUltraError(
                        f"destino já existe: {caminho_export} (use --force p/ sobrescrever)"
                    )

                def _gravar_export() -> None:
                    os.makedirs(os.path.dirname(os.path.abspath(caminho_export)), exist_ok=True)
                    with open(caminho_export, "w", encoding="utf-8") as fh:
                        json.dump(dados_export, fh, ensure_ascii=False, indent=2)
                        fh.write("\n")

                await em_fio(_gravar_export)
                if quer_json:
                    print(json.dumps({"exportado": caminho_export}, ensure_ascii=False))
                else:
                    _linha(f"Config: exportada para {destino_curto(caminho_export)} (sem segredos)")
            elif destino_export and dry:
                if quer_json:
                    print(json.dumps({"exportaria": destino_export, "dry_run": True}, ensure_ascii=False))
                else:
                    _linha(f"Config: exportar (simulação) para {destino_curto(destino_export)}; nada gravado")
            else:
                print(json.dumps(dados_export, ensure_ascii=False, indent=2))
            return 0
        # importar: arquivo posicional; sobrescreve config atual só
        # com -y/--force ou terminal confirmando; dry-run é prévia.
        if not args.chave:
            raise DeezerUltraError("uso: dzdl config importar <arquivo.ini|.json> [-y|--force|--dry-run]")
        if not dry and not forcar:
            if sys.stdin.isatty() and sys.stdout.isatty():
                resposta = await perguntar(
                    _prompt_texto("Importar sobrescreve a config atual (backup antes). Continuar? [s/N]")
                )
                if resposta.strip().lower() not in ("s", "sim", "y", "yes"):
                    _linha("Config: importação cancelada; config mantida")
                    return 0
            else:
                raise DeezerUltraError(
                    "config importar sem terminal não pergunta: use -y/--force ou --dry-run"
                )
        # Prévia valida sem gravar; importação real faz backup antes.
        chaves_import = await em_fio(settings_mod.importar_config, args.chave, pasta, dry_run=True)
        backup_import = ""
        if not dry:
            backup_import = await em_fio(settings_mod.backup_config, "", pasta)
            chaves_import = await em_fio(settings_mod.importar_config, args.chave, pasta)
        if quer_json:
            print(
                json.dumps(
                    {"importadas": chaves_import, "dry_run": dry, "backup": backup_import}, ensure_ascii=False
                )
            )
        else:
            _linha(
                f"Config: importar{' (simulação)' if dry else ''}, "
                f"{len(chaves_import)} chave(s){' entrariam' if dry else ' importada(s)'}"
            )
        return 0
    if args.acao == "path":
        if getattr(args, "atalho", False):
            print(settings_mod.caminho_config(pasta))
            return 0
        if quer_json:
            print(json.dumps({"arquivo": settings_mod.caminho_config(pasta)}, ensure_ascii=False))
            return 0
        settings_path = await em_fio(_settings, args)
        ap_path = _apresentacao(settings_path)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_path.painel("CONFIGURAÇÃO", pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))]),
            ap_path.resumo(
                "Resumo",
                [("Arquivo", settings_mod.caminho_config(pasta), "")],
                conclusao="Config: caminho do arquivo",
            ),
        )
        return 0
    if args.acao == "perfis":
        return await chamar(_cmd_perfis, args)
    if args.acao == "completar":
        # --force idempotente: completar de novo não duplica nada;
        # --dry-run lista as faltantes sem gravar; --json é puro.
        acrescentadas = await em_fio(settings_mod.completar, pasta, dry_run=dry)
        if getattr(args, "atalho", False):
            if not acrescentadas:
                print("Config: completa; nenhuma chave faltante")
            for chave_comp in acrescentadas:
                print(f"{chave_comp}: {'faltaria' if dry else 'acrescentada'}")
            return 0
        if quer_json:
            print(
                json.dumps(
                    {
                        "acrescentadas": acrescentadas,
                        "dry_run": dry,
                        "arquivo": settings_mod.caminho_config(pasta),
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        settings_comp = await em_fio(_settings, args)
        ap_comp = _apresentacao(settings_comp)
        from deezer_dl.ui import retroativos as _retro

        verbo = "faltante(s)" if dry else "acrescentada(s)"
        _retro.emitir(
            ap_comp.painel(
                "CONFIGURAÇÃO",
                pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))],
                linhas=[f"{chave}: {'faltaria' if dry else 'acrescentada'}" for chave in acrescentadas],
            ),
            ap_comp.resumo(
                "Resumo",
                [("Chaves", len(acrescentadas), verbo)],
                conclusao=f"Config completar: {len(acrescentadas)} chave(s) {verbo}",
            ),
        )
        return 0
    if args.acao == "preferencias":
        if dry or quer_json:
            raise DeezerUltraError("config preferencias é interativo: sem --dry-run/--json")
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise DeezerUltraError("config preferencias precisa de terminal (use config set <chave> <valor>)")
        return await chamar(assistente.executar_async, pasta)
    if args.acao == "set":
        # Set não carrega as preferências antes: valor inválido já no
        # arquivo (ex.: cover_priority duplicado) não pode bloquear
        # justamente o comando que o corrige (review devin PR #8).
        # ``definir`` valida o novo valor antes de gravar.
        if not args.chave or args.valor is None:
            raise DeezerUltraError('uso: dzdl config set <chave> <valor> (valor "" limpa chave de texto)')
        chave_set = args.chave.strip().lower()
        args.chave = chave_set
        antigo_valor = ""
        try:
            antigo_valor = str(getattr(await em_fio(_settings, args), chave_set, ""))
        except Exception:
            antigo_valor = str(await em_fio(settings_mod.valor_cru_config, pasta, chave_set) or "")
        if chave_set in ("app_id", "webhook_url", "ntfy_topic"):
            antigo_exibido = "<redacted>" if antigo_valor else ""
            depois_exibido = "<redacted>" if args.valor else ""
        elif chave_set in ("proxy", "subsonic_url", "plex_url", "jellyfin_url"):
            antigo_exibido = settings_mod.redigir_url(antigo_valor)
            depois_exibido = settings_mod.redigir_url(args.valor)
        else:
            antigo_exibido, depois_exibido = antigo_valor, args.valor
        if dry:
            # Prévia valida de verdade (tipo/mínimo/escolha/domínio),
            # sem gravar.
            await em_fio(
                settings_mod.validar_definicao,
                chave_set,
                args.valor,
                pasta,
                nova=bool(getattr(args, "nova", False)),
            )
            if quer_json:
                print(
                    json.dumps(
                        {
                            "chave": chave_set,
                            "antes": antigo_exibido,
                            "depois": depois_exibido,
                            "dry_run": True,
                        },
                        ensure_ascii=False,
                    )
                )
            elif getattr(args, "atalho", False):
                print(f"{chave_set}={depois_exibido} (simulação; nada gravado)")
            else:
                _linha(f"Config: set (simulação), {chave_set} {antigo_exibido!r} -> {depois_exibido!r}")
            return 0
        novo = await em_fio(
            settings_mod.definir, chave_set, args.valor, pasta, nova=bool(getattr(args, "nova", False))
        )
        novo_valor = str(getattr(novo, chave_set, args.valor))
        if chave_set in ("app_id", "webhook_url", "ntfy_topic"):
            novo_exibido = "<redacted>" if novo_valor else ""
        elif chave_set in ("proxy", "subsonic_url", "plex_url", "jellyfin_url"):
            novo_exibido = settings_mod.redigir_url(novo_valor)
        else:
            novo_exibido = novo_valor
        if quer_json:
            print(
                json.dumps(
                    {"chave": chave_set, "antes": antigo_exibido, "depois": novo_exibido},
                    ensure_ascii=False,
                )
            )
            return 0
        if getattr(args, "atalho", False):
            print(f"{chave_set}={novo_exibido}")
            return 0
        ap_set = _apresentacao(novo)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap_set.painel_opcao_alterada(chave_set, antigo_exibido, novo_exibido),
            ap_set.resumo(
                "Resumo",
                [(chave_set, novo_exibido, "valor gravado")],
                conclusao=f"Config: {chave_set} atualizado",
            ),
        )
        return 0
    settings = await em_fio(_settings, args)
    if args.acao == "get":
        if not args.chave:
            raise DeezerUltraError("uso: dzdl config get <chave>")
        from ultra_core import configuracao as _cfg_core

        chave_get = args.chave.strip().lower()
        args.chave = chave_get
        if chave_get == "app_id" or chave_get in _cfg_core.CHAVES_SENSIVEIS:
            presente = bool(
                getattr(settings, chave_get, "")
                or (await em_fio(settings_mod.ler_segredos_automacao, pasta)).get(chave_get)
                or await em_fio(settings_mod.valor_cru_config, pasta, chave_get)
            )
            valor_get = "<redacted>" if presente else ""
        elif hasattr(settings, chave_get):
            valor_get = getattr(settings, chave_get)
            if chave_get in ("proxy", "subsonic_url", "plex_url", "jellyfin_url"):
                valor_get = settings_mod.redigir_url(str(valor_get or ""))
        else:
            cru = await em_fio(settings_mod.valor_cru_config, pasta, chave_get)
            if cru is None:
                raise DeezerUltraError(f"chave desconhecida e ausente no arquivo: {chave_get}")
            sensivel = any(
                parte in chave_get
                for parte in ("token", "secret", "password", "senha", "webhook", "ntfy", "arl")
            )
            valor_get = "<redacted>" if sensivel and cru else settings_mod.redigir_url(cru)
        if quer_json:
            print(json.dumps({"chave": args.chave, "valor": valor_get}, ensure_ascii=False, default=str))
        else:
            print(valor_get)
        return 0
    dados: dict[str, object] = {
        nome: getattr(settings, nome)
        for nome in sorted(vars(settings))
        if nome != "app_id" or not getattr(settings, nome)
    }
    if getattr(settings, "app_id", ""):
        dados["app_id"] = "<redacted>"
    for nome_url in ("proxy", "subsonic_url", "plex_url", "jellyfin_url"):
        if dados.get(nome_url):
            dados[nome_url] = settings_mod.redigir_url(str(dados[nome_url]))
    desconhecidas_show: dict[str, str] = {}
    for nome_desc in await em_fio(settings_mod.chaves_desconhecidas, pasta):
        cru_desc = await em_fio(settings_mod.valor_cru_config, pasta, nome_desc) or ""
        sensivel_desc = any(
            parte in nome_desc for parte in ("token", "secret", "password", "senha", "webhook", "ntfy", "arl")
        )
        desconhecidas_show[nome_desc] = (
            "<redacted>" if sensivel_desc and cru_desc else settings_mod.redigir_url(cru_desc)
        )
    if desconhecidas_show:
        dados["_desconhecidas"] = desconhecidas_show
    if getattr(args, "atalho", False):
        for nome_d, valor_d in dados.items():
            if isinstance(valor_d, dict):
                for sub_nome, sub_valor in valor_d.items():
                    print(f"{sub_nome}={sub_valor} (desconhecida)")
            else:
                print(f"{nome_d}={valor_d}")
        return 0
    if args.json:
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
    else:
        ap = _apresentacao(settings)
        from deezer_dl.ui import retroativos as _retro

        _retro.emitir(
            ap.painel(
                "CONFIGURAÇÃO",
                pares=[("Arquivo", _curto(settings_mod.caminho_config(pasta)))]
                + [
                    (nome, str(valor) if str(valor).strip() else "(vazio)")
                    for nome, valor in dados.items()
                    if not isinstance(valor, dict)
                ]
                + [
                    (f"{nome} (desconhecida)", str(valor) if str(valor).strip() else "(vazio)")
                    for nome, valor in desconhecidas_show.items()
                ],
            ),
            ap.resumo(
                "Resumo",
                [("Chaves", len(dados), "opção(ões)")],
                conclusao="Configuração exibida (credencial não mora aqui)",
                comando="dzdl config set <chave> <valor>",
                rotulo_comando="Para alterar",
            ),
        )
    return 0


def _item_catalogo_doctor(pasta: str | None, settings: settings_mod.Settings) -> tuple[str, str, str]:
    sessao = auth.ler_sessao(pasta)
    ordem = settings.catalog_provider
    if sessao.arl:
        detalhe = {
            "gateway,publica": "gateway (ARL) primeiro; API pública como fallback",
            "publica,gateway": "API pública primeiro; gateway (ARL) como fallback",
            "gateway": "só gateway (ARL); chart/prévia sem rota",
            "publica": "só API pública (fim anunciado p/ 2027)",
        }[ordem]
        return ("ok" if ordem != "publica" else "aviso", "Catálogo", detalhe)
    if sessao.access_token:
        return ("aviso", "Catálogo", "API pública com OAuth; gateway só com ARL (fim anunciado p/ 2027)")
    return ("aviso", "Catálogo", "API pública sem login; com ARL, gateway primeiro (fim anunciado p/ 2027)")


@fronteira_comando
async def _cmd_doctor(args: argparse.Namespace) -> int:
    pasta = _pasta_perfil(args)
    erro_config_doctor = ""
    try:
        settings = await em_fio(_settings, args)
    except Exception as exc:
        # Config inválida vira item do relatório, não exceção antes dele.
        erro_config_doctor = str(exc)
        settings = settings_mod.Settings()
    somente_leitura = bool(getattr(args, "dry_run", False) or getattr(args, "json", False))
    try:
        import ultra_core

        nucleo = ultra_core.__version__
    except ImportError:
        nucleo = ""
    correcoes_doctor: list[str] = []
    if getattr(args, "fix", False) or getattr(args, "force", False):
        # --force = --fix sem prompt (idempotente); --dry-run só lista.
        faltantes_doctor = await em_fio(settings_mod.chaves_faltantes, pasta)
        if not os.path.isdir(settings.directory):
            correcoes_doctor.append(f"criar pasta {settings.directory}")
        if faltantes_doctor:
            correcoes_doctor.append(f"completar {len(faltantes_doctor)} chave(s) do config")
        if not getattr(args, "dry_run", False):
            await em_fio(os.makedirs, settings.directory, exist_ok=True)
            await em_fio(settings_mod.completar, pasta)
    # Lixeira do iOS: automática com throttle; --fix/--force força
    # o throttle (nunca atropela desligada/env=0); --dry-run nunca
    # apaga e reporta o que liberaria, vencendo o --fix. --json
    # limpa igual, sem linha solta, e devolve o objeto trash.
    from deezer_dl.biblioteca import lixeira as lixeira_mod

    # Estado da conta (rede) e varredura da lixeira (disco) são
    # independentes: rodam juntos, resultados na mesma ordem.
    async with grupo_tarefas() as grupo:
        tarefa_estado = grupo.criar_task(
            em_fio(_estado_conta_atualizado, pasta, settings, somente_leitura=somente_leitura)
        )
        tarefa_lixeira = grupo.criar_task(
            _gatilho_lixeira_async(
                args,
                forcar=bool(getattr(args, "fix", False) or getattr(args, "force", False)),
                dry_run=bool(getattr(args, "dry_run", False)),
                medir_restantes=True,  # doctor detalha tamanho/teto sempre
            )
        )
        estado, _nota = await tarefa_estado
        resultado_lixeira = await tarefa_lixeira
    # _gatilho lê settings de novo; detalhe usa o do doctor.
    _hab_lix, _ret_lix, _teto_lix = lixeira_mod._config(settings)
    nivel_lixeira = (
        "aviso"
        if resultado_lixeira.erros
        or (
            _teto_lix
            and resultado_lixeira.bytes_restantes > _teto_lix * 1024**2
            and resultado_lixeira.motivo != "fora do iOS/a-Shell"
        )
        else "ok"
    )
    item_lixeira = (
        nivel_lixeira,
        "Lixeira",
        lixeira_mod.detalhe_doctor(resultado_lixeira, settings),
    )
    from deezer_dl.api import browser_login
    from deezer_dl.downloads import criptografia

    backend_bf = await em_fio(criptografia.backend_disponivel)
    tem_pw = await em_fio(browser_login.playwright_disponivel)
    tem_bc3 = await em_fio(browser_login.browser_cookie3_disponivel)
    itens: list[tuple[str, str, str]] = [
        ("ok", "Versão", f"deezer-dl-ultra {__version__}"),
        ("ok", "Python", f"{platform.python_version()} ({sys.platform})"),
        ("ok" if nucleo else "FALHA", "ultra-core", nucleo or "não instalado"),
        (
            "ok" if estado.get("logado") else "aviso",
            "Login",
            f"sessão guardada ({estado.get('origem') or estado.get('metodo')})"
            if estado.get("logado")
            else "sem login (catálogo pela API pública; com ARL, gateway primeiro)",
        ),
        (
            "ok" if backend_bf else "aviso",
            "Stream / Decrypt",
            f"BF_CBC_STRIPE ativo via {backend_bf}"
            if backend_bf
            else 'sem backend Blowfish -- instale: pip install "deezer-dl-ultra[crypto]"',
        ),
        (
            "ok" if (login_mod.eh_ios_ashell() or tem_pw or tem_bc3) else "aviso",
            "Login navegador",
            "a-Shell: dzdl login abre deezer.com/login (openurl) e cola o ARL oculto"
            if login_mod.eh_ios_ashell()
            else ", ".join(
                parte
                for parte in (
                    "Playwright (--browser)" if tem_pw else "",
                    "browser-cookie3 (--from-browser)" if tem_bc3 else "",
                    "página local (--web, desktop)",
                )
                if parte
            ),
        ),
        (
            "ok" if os.path.isfile(settings_mod.caminho_config(pasta)) else "aviso",
            "Configuração",
            settings_mod.caminho_config(pasta)
            + ("" if os.path.isfile(settings_mod.caminho_config(pasta)) else " (ainda não existe)"),
        ),
        (
            "ok" if os.path.isfile(paths_mod.caminho_credenciais(pasta)) else "aviso",
            "Credenciais",
            paths_mod.caminho_credenciais(pasta)
            + (
                " (sessão guardada, valor nunca exibido)"
                if os.path.isfile(paths_mod.caminho_credenciais(pasta))
                else " (ainda não existe -- rode: dzdl login)"
            ),
        ),
        (
            "ok" if os.path.isdir(settings.directory) else "aviso",
            "Pasta de download",
            settings.directory + ("" if os.path.isdir(settings.directory) else " (ainda não existe)"),
        ),
        ("ok", "Qualidade pedida", QUALITY_LABELS[settings.quality]),
        (
            "ok",
            "Letras",
            (
                f"só sincronizada (regra absoluta) · {settings.lyrics_format}/{settings.lyrics_location}"
                f" · tradução {settings.lyrics_translation_layout or 'juntas'}"
                + (
                    " (campo separado: maioria dos players não lê)"
                    if settings.lyrics_translation_layout == "separadas"
                    else ""
                )
            )
            if settings.lyrics
            else "desligadas (lyrics=false)",
        ),
        await em_fio(_item_catalogo_doctor, pasta, settings),
        item_lixeira,
    ]
    from deezer_dl.configuracao.origem import origem_instalacao

    origem_dzdl = await em_fio(origem_instalacao)
    origem_core = await em_fio(origem_instalacao, "ultra_core", "ultra-core")
    itens.append(("ok", "Instalação", f"{origem_dzdl.modo}: {origem_dzdl.detalhe}"))
    itens.append(
        (
            "ok" if nucleo else "FALHA",
            "Origem ultra-core",
            f"{origem_core.modo}: {origem_core.detalhe}" if nucleo else "não instalado",
        )
    )
    if erro_config_doctor:
        itens.append(("FALHA", "Configuração inválida", erro_config_doctor))
    # Escrita/espaço/permissões/pins: diagnóstico honesto, sem gravar.
    import shutil as _shutil

    pasta_download = settings.directory
    ancestral = pasta_download
    while ancestral and not os.path.isdir(ancestral):
        ancestral = os.path.dirname(ancestral)
    escrevivel = bool(ancestral and os.access(ancestral, os.W_OK))
    itens.append(
        (
            "ok" if escrevivel else "FALHA",
            "Escrita na pasta de download",
            pasta_download if escrevivel else f"sem escrita em {ancestral or pasta_download}",
        )
    )
    try:
        livre = (await em_fio(_shutil.disk_usage, ancestral or ".")).free
        itens.append(
            (
                "ok" if livre >= 500 * 1024 * 1024 else "aviso",
                "Espaço livre",
                f"{livre / (1024**3):.1f} GiB em {ancestral or '.'}",
            )
        )
    except OSError as exc:
        itens.append(("aviso", "Espaço livre", f"não consegui medir: {exc}"))
    for rotulo_perm, caminho_perm in (
        ("Permissões do config", settings_mod.caminho_config(pasta)),
        ("Permissões das credenciais", paths_mod.caminho_credenciais(pasta)),
    ):
        if os.path.isfile(caminho_perm):
            modo_perm = os.stat(caminho_perm).st_mode & 0o777
            itens.append(
                (
                    "aviso" if modo_perm & 0o077 else "ok",
                    rotulo_perm,
                    f"{oct(modo_perm)} em {caminho_perm}"
                    + (" (grupo/outros leem; considere 0600)" if modo_perm & 0o077 else ""),
                )
            )
    try:
        from importlib import metadata as _metadata

        requisitos = _metadata.requires("deezer-dl-ultra") or []
        pins = [r for r in requisitos if r.lower().startswith("ultra-core")]
        itens.append(
            (
                "ok" if pins else "aviso",
                "Pin ultra-core",
                "; ".join(pins) if pins else "metadados sem requisito ultra-core (clone/editável?)",
            )
        )
    except Exception:
        itens.append(("aviso", "Pin ultra-core", "metadados do pacote indisponíveis (clone/editável?)"))
    faltantes_cfg = await em_fio(settings_mod.chaves_faltantes, pasta)
    if faltantes_cfg:
        itens.append(
            (
                "aviso",
                "Config incompleta",
                f"{len(faltantes_cfg)} chave(s) faltante(s); rode: dzdl config completar",
            )
        )
    if correcoes_doctor:
        itens.append(
            (
                "aviso" if getattr(args, "dry_run", False) else "ok",
                "Correções (--fix)",
                ("faria: " if getattr(args, "dry_run", False) else "feito: ") + "; ".join(correcoes_doctor),
            )
        )
    if estado.get("logado"):
        plano = str(estado.get("plano") or "não confirmado")
        pais = str(estado.get("country") or "não confirmado")
        nivel = "ok" if estado.get("entitlement_confirmado") else "aviso"
        itens.append((nivel, "Plano da conta", f"{plano} · país {pais}"))
    try:
        from ultra_core.ffmpeg import descobrir_ffmpeg, sondar_ffmpeg

        descoberta = await em_fio(descobrir_ffmpeg, settings.ffmpeg_location or None)
        sonda = await em_fio(sondar_ffmpeg, descoberta, ffmpeg_location=settings.ffmpeg_location or None)
        detalhe_ffmpeg = (
            f"{descoberta.ffmpeg} ({descoberta.origem})"
            + (f" · versão {sonda.versao}" if getattr(sonda, "versao", "") else "")
            if descoberta.ffmpeg
            else (descoberta.motivo or "não encontrado (opcional p/ prévia; usado em análise/ReplayGain)")
        )
        itens.append(("ok" if descoberta.ffmpeg else "aviso", "FFmpeg", detalhe_ffmpeg))
        if descoberta.avisos:
            itens.append(("aviso", "FFmpeg (avisos)", "; ".join(descoberta.avisos)))
    except Exception as exc:
        itens.append(("aviso", "FFmpeg", f"sonda indisponível: {exc}"))
    # accent_color inválido não bloqueia nada (cai na cor padrão com
    # aviso), mas o doctor aponta; nome válido não é aviso.
    aviso_accent = await em_fio(settings_mod.aviso_accent, pasta)
    if aviso_accent:
        itens.append(("aviso", "accent_color", aviso_accent))
    canario = None
    referencia_canario = getattr(args, "canario_qualidade", None)
    if referencia_canario is not None:
        from deezer_dl.cli import canario as canario_mod

        if getattr(args, "dry_run", False):
            canario = {
                "ok": True,
                "dry_run": True,
                "motivo": "prévia (--dry-run): canário não baixou nada",
            }
        elif not referencia_canario:
            canario = {
                "ok": False,
                "motivo": 'informe a faixa: dzdl doctor --canario-qualidade "<URL ou ID da faixa>"',
            }
        else:
            canario = await em_fio(
                canario_mod.executar_canario,
                await em_fio(_cliente, args, settings),
                estado,
                referencia_canario,
                proxy=settings.proxy,
            )
    if getattr(args, "json", False):
        falhas_json = sum(1 for nivel, _n, _d in itens if nivel == "FALHA")
        dados: dict[str, object] = {
            "itens": [{"nivel": n, "nome": nome, "detalhe": d} for n, nome, d in itens],
            "login": estado,
            "falhas": falhas_json,
            "avisos": sum(1 for nivel, _n, _d in itens if nivel == "aviso"),
            "origem": {"modo": origem_dzdl.modo, "caminho": origem_dzdl.caminho, "raiz": origem_dzdl.raiz},
            "origem_ultra_core": {"modo": origem_core.modo, "caminho": origem_core.caminho},
            "correcoes": correcoes_doctor,
            "dry_run": bool(getattr(args, "dry_run", False)),
            "trash": resultado_lixeira.como_dict(),
        }
        if canario is not None:
            dados["canario_qualidade"] = canario
        print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
        # JSON não mascara falha: mesmo código de saída do terminal.
        if falhas_json or (canario is not None and not canario.get("ok")):
            return 1
        return 0
    from ultra_core.ui.paineis import render_doctor

    from deezer_dl.ui.apresentacao import terminal

    term_doctor = terminal(settings.accent_color)
    painel_doctor = render_doctor(
        "Doctor · saúde do ambiente",
        itens,
        acoes=[
            ("dzdl login --browser", "abrir navegador e capturar ARL automaticamente"),
            ("dzdl login --web", "página local 127.0.0.1:11113 (sem Playwright)"),
            ("dzdl dl <url>", "baixar completo (ARL) ou --preview para 30s"),
        ],
        largura=term_doctor.width(max_width=110),
        terminal=term_doctor,
    )
    ap_doctor = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    falhas_doctor = sum(1 for nivel, _n, _d in itens if nivel == "FALHA")
    avisos_doctor = sum(1 for nivel, _n, _d in itens if nivel == "aviso")
    _retro.emitir(
        painel_doctor,
        ap_doctor.resumo(
            "Resumo",
            [
                ("OK", sum(1 for nivel, _n, _d in itens if nivel == "ok"), "item(ns)"),
                ("Avisos", avisos_doctor, "item(ns)"),
                ("Falhas", falhas_doctor, "item(ns)"),
            ],
            conclusao=f"Doctor: {falhas_doctor} falha(s), {avisos_doctor} aviso(s)",
            status_conclusao="erro" if falhas_doctor else ("atencao" if avisos_doctor else "alterado"),
            comando="dzdl doctor --fix" if avisos_doctor or falhas_doctor else "",
            rotulo_comando="Para corrigir",
        ),
    )
    if canario is not None:
        from deezer_dl.cli import canario as canario_mod

        if not quiet_ativo() or not canario.get("ok"):
            print("\n" + "\n".join(canario_mod.linhas_relatorio(canario)))
        return 0 if canario.get("ok") and not falhas_doctor else 1
    return 1 if falhas_doctor else 0


@fronteira_comando
async def _cmd_perfis(args: argparse.Namespace) -> int:
    nomes = ["padrão", *await em_fio(settings_mod.listar_perfis)]
    atual = getattr(args, "perfil", "") or "padrão"
    if getattr(args, "json", False):
        print(
            json.dumps(
                {"atual": atual, "perfis": nomes, "ambiente": settings_mod.perfil_do_ambiente() or None},
                ensure_ascii=False,
            )
        )
        return 0
    settings = await em_fio(_settings, args)
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    _retro.emitir(
        ap.painel("PERFIS", pares=[("Atual", atual), ("Total", len(nomes))]),
        ap.legenda_cores(),
        *_retro.blocos_itens_simples(
            ap,
            [
                (
                    nome,
                    "alterado" if nome == atual else "inalterado",
                    [("Uso", f"dzdl --perfil {nome} dl <url>" if nome != "padrão" else "sem --perfil")],
                )
                for nome in nomes
            ],
            total_verificados=len(nomes),
        ),
        ap.resumo(
            "Resumo",
            [("Perfis", len(nomes), "perfil(is)")],
            conclusao=f"Perfis: {len(nomes)}",
        ),
    )
    return 0


@fronteira_comando
async def _cmd_perfil(args: argparse.Namespace) -> int:
    if not args.nome:
        return await chamar(_cmd_perfis, args)
    nome = settings_mod.validar_nome_perfil(args.nome)
    pasta = settings_mod.pasta_perfil(nome)
    existe = os.path.isfile(settings_mod.caminho_config(pasta))
    dry = bool(getattr(args, "dry_run", False))
    forcar = bool(getattr(args, "force", False))
    if getattr(args, "json", False) and (existe and not forcar or dry):
        print(
            json.dumps(
                {
                    "perfil": nome,
                    "existe": existe,
                    "dry_run": dry,
                    "criaria": not existe,
                    "recriaria": bool(existe and forcar),
                },
                ensure_ascii=False,
            )
        )
        return 0
    settings = await em_fio(_settings, args)
    ap = _apresentacao(settings)
    from deezer_dl.ui import retroativos as _retro

    if existe and not forcar:
        _retro.emitir(
            ap.painel("PERFIL", pares=[("Nome", nome), ("Estado", "já existe")]),
            ap.resumo(
                "Resumo",
                [("Perfil", nome, "já existe")],
                conclusao=f"Perfil {nome} já existe",
                status_conclusao="atencao",
                comando=f"dzdl --perfil {nome} dl <url>",
                rotulo_comando="Para usar",
            ),
        )
        return 0
    if dry:
        _linha(f"Perfil: {nome} (simulação), {'recriaria' if existe else 'criaria'} a config; nada gravado")
        return 0
    backup_perfil = ""
    if existe and forcar:
        backup_perfil = await em_fio(settings_mod.backup_config, "", pasta)
    # Perfil novo/recriado nasce do padrão limpo, nunca copia a
    # config atual/default (segredo e preferência não vazam).
    await em_fio(settings_mod.salvar, settings_mod.Settings(), pasta, limpar=True)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "perfil": nome,
                    "criado": not existe,
                    "recriado": bool(existe and forcar),
                    "backup": backup_perfil,
                },
                ensure_ascii=False,
            )
        )
        return 0
    _retro.emitir(
        ap.painel("PERFIL", pares=[("Nome", nome), ("Estado", "recriado" if existe else "criado")]),
        ap.resumo(
            "Resumo",
            [("Perfil", nome, "recriado" if existe else "criado")],
            conclusao=f"Perfil {nome} {'recriado' if existe else 'criado'}",
            comando=f"dzdl --perfil {nome} dl <url>",
            rotulo_comando="Para usar",
        ),
    )
    return 0


class _EntradaCompletion(TypedDict):
    aliases: list[str]
    flags: list[str]
    flags_valor: list[str]
    escolhas: dict[str, list[str]]
    posicionais: list[str]


def _mapa_completion() -> dict[str, _EntradaCompletion]:
    """Comandos/aliases/subcomandos/flags/choices do parser real.

    Completion manual desatualizava a cada flag nova; gerado daqui,
    comando, alias, flag com/sem valor e choice novos entram
    sozinhos em bash/zsh/fish/powershell.
    """
    parser = _parser()
    mapa: dict[str, _EntradaCompletion] = {}

    def _detalhes(sub: argparse.ArgumentParser) -> _EntradaCompletion:
        flags: list[str] = []
        com_valor: list[str] = []
        escolhas: dict[str, list[str]] = {}
        posicionais: list[str] = []
        for acao in sub._actions:
            valores = [str(v) for v in (acao.choices or [])] if not isinstance(acao.choices, dict) else []
            if acao.option_strings:
                flags.extend(acao.option_strings)
                if acao.nargs != 0:
                    com_valor.extend(acao.option_strings)
                if valores:
                    for opcao in acao.option_strings:
                        escolhas[opcao] = valores
            elif valores:
                posicionais.extend(valores)
        return {
            "aliases": [],
            "flags": sorted(set(flags)),
            "flags_valor": sorted(set(com_valor)),
            "escolhas": escolhas,
            "posicionais": sorted(set(posicionais)),
        }

    def _coletar(sub: argparse.ArgumentParser, prefixo: str) -> None:
        for acao in sub._actions:
            escolhas = getattr(acao, "choices", None)
            if not isinstance(escolhas, dict):
                continue
            vistos: dict[int, list[str]] = {}
            for nome, filho in escolhas.items():
                vistos.setdefault(id(filho), []).append(nome)
            for nomes in vistos.values():
                principal = nomes[0]
                chave = f"{prefixo} {principal}".strip()
                mapa[chave] = {**_detalhes(escolhas[principal]), "aliases": nomes[1:]}
                _coletar(escolhas[principal], chave)

    _coletar(parser, "")
    mapa[""] = _detalhes(parser)
    return mapa


@fronteira_comando
async def _cmd_completion(args: argparse.Namespace) -> int:
    # Geração do parser é CPU curta e pura: fica no laço.
    mapa = _mapa_completion()
    comandos = sorted(k for k in mapa if k and " " not in k)
    aliases = {a: k for k in comandos for a in mapa[k]["aliases"]}
    todos = comandos + sorted(aliases)

    def _subs(comando: str) -> list[str]:
        subs: list[str] = []
        for chave in sorted(mapa):
            if chave.startswith(comando + " "):
                resto = chave.split(" ", 1)[1]
                subs.append(resto)
                subs.extend(mapa[chave]["aliases"])
        return subs

    def _opcoes(chave: str) -> list[str]:
        entrada = mapa[chave]
        valores = [v for lista in entrada["escolhas"].values() for v in lista]
        return [*_subs(chave), *entrada["posicionais"], *entrada["flags"], *valores]

    if args.shell == "bash":
        print("# gerado do parser do dzdl (comandos, aliases, subcomandos, flags e choices)")
        print("_dzdl() {")
        print(
            '  local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD-1]}" cmd="${COMP_WORDS[1]}" sub="${COMP_WORDS[2]}"'
        )
        print(
            f'  if [[ $COMP_CWORD -eq 1 ]]; then COMPREPLY=( $(compgen -W "{" ".join(todos)}" -- "$cur") ); return; fi'
        )
        for comando in comandos:
            nomes = "|".join([comando, *mapa[comando]["aliases"]])
            print(f'  if [[ "$cmd" =~ ^({nomes})$ ]]; then')
            for chave in [comando, *[k for k in sorted(mapa) if k.startswith(comando + " ")]]:
                escolhas = mapa[chave]["escolhas"]
                for flag, valores in escolhas.items():
                    print(
                        f'    if [[ "$prev" == "{flag}" ]]; then COMPREPLY=( $(compgen -W "{" ".join(valores)}" -- "$cur") ); return; fi'
                    )
            for sub_chave in [k for k in sorted(mapa) if k.startswith(comando + " ")]:
                sub_nomes = "|".join([sub_chave.split(" ", 1)[1], *mapa[sub_chave]["aliases"]])
                print(
                    f'    if [[ "$sub" =~ ^({sub_nomes})$ ]]; then COMPREPLY=( $(compgen -W "{" ".join(_opcoes(sub_chave))}" -- "$cur") ); return; fi'
                )
            print(f'    COMPREPLY=( $(compgen -W "{" ".join(_opcoes(comando))}" -- "$cur") ); return; fi')
        print("}")
        print("complete -F _dzdl dzdl deezer-dl")
    elif args.shell == "zsh":
        print("#compdef dzdl deezer-dl")
        print("_dzdl() {")
        print("  local -a comandos")
        print(f"  comandos=({' '.join(todos)})")
        print("  if (( CURRENT == 2 )); then _describe 'comando' comandos; return; fi")
        print("  case ${words[2]} in")
        for comando in comandos:
            nomes = "|".join([comando, *mapa[comando]["aliases"]])
            specs: list[str] = []
            for chave in [comando, *[k for k in sorted(mapa) if k.startswith(comando + " ")]]:
                entrada = mapa[chave]
                for flag in entrada["flags"]:
                    valores_flag = entrada["escolhas"].get(flag)
                    if valores_flag:
                        specs.append(f"'{flag}[valor]:valor:({' '.join(valores_flag)})'")
                    elif flag in entrada["flags_valor"]:
                        specs.append(f"'{flag}[valor]:valor:_files'")
                    else:
                        specs.append(f"'{flag}'")
                for sub in _subs(chave) + list(entrada["posicionais"]):
                    specs.append(f"'{sub}'")
            print(f"    {nomes}) _arguments {' '.join(sorted(set(specs)))} ;;")
        print("  esac")
        print("}")
        print('_dzdl "$@"')
    elif args.shell == "fish":
        for comando in todos:
            print(f"complete -c dzdl -n '__fish_use_subcommand' -a {comando}")
            print(f"complete -c deezer-dl -n '__fish_use_subcommand' -a {comando}")
        for chave in sorted(k for k in mapa if k):
            entrada = mapa[chave]
            condicao = " ".join(chave.split(" "))
            for sub in _subs(chave) + list(entrada["posicionais"]):
                print(f"complete -c dzdl -n '__fish_seen_subcommand_from {condicao}' -a {sub}")
            for flag in entrada["flags"]:
                if flag.startswith("--"):
                    opcao = f"-l {flag[2:]}"
                elif len(flag) == 2:
                    opcao = f"-s {flag[1]}"
                else:
                    continue
                extra = " -r" if flag in entrada["flags_valor"] else ""
                valores_flag = entrada["escolhas"].get(flag)
                if valores_flag:
                    extra += f" -a '{' '.join(valores_flag)}'"
                print(f"complete -c dzdl -n '__fish_seen_subcommand_from {condicao}' {opcao}{extra}")
    elif args.shell in ("powershell", "pwsh"):
        print("# gerado do parser do dzdl (comandos, aliases, subcomandos, flags e choices)")
        print("$script:DzdlMapa = @{")
        for chave in ["", *sorted(k for k in mapa if k)]:
            opcoes = todos if not chave else _opcoes(chave)
            lista = ",".join(f"'{o}'" for o in opcoes)
            print(f"  '{chave}' = @({lista})")
            for alias in mapa[chave]["aliases"]:
                prefixo = chave.rsplit(" ", 1)[0] if " " in chave else ""
                chave_alias = f"{prefixo} {alias}".strip()
                print(f"  '{chave_alias}' = @({lista})")
        print("}")
        print(
            "Register-ArgumentCompleter -CommandName dzdl,deezer-dl -ScriptBlock { "
            "param($wordToComplete, $commandAst) "
            "$partes = @($commandAst.CommandElements | ForEach-Object { $_.Extent.Text }); "
            "$chave = ''; "
            "if ($partes.Count -gt 2) { $chave = $partes[1] }; "
            'if ($partes.Count -gt 3 -and $script:DzdlMapa.ContainsKey("$($partes[1]) $($partes[2])")) '
            '{ $chave = "$($partes[1]) $($partes[2])" }; '
            "$opcoes = $script:DzdlMapa[$chave]; if (-not $opcoes) { $opcoes = $script:DzdlMapa[''] }; "
            '$opcoes | Where-Object { $_ -like "$wordToComplete*" } | '
            "ForEach-Object { [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) } }"
        )
    else:  # argparse choices já barra; defesa em profundidade
        raise DeezerUltraError(f"shell não suportado: {args.shell} (use bash, zsh, fish ou powershell)")
    return 0


def _fila_compartilhada() -> Any:
    """Fila única do núcleo (udl/Qobuz/Tidal/Deezer, mesmo diretório).

    Com ultra-core que reconhece Deezer, delega tudo a ele. Em
    instalações antigas sem essa rota, usa o mesmo diretório/formato
    de item (``.link``/``.falhou`` JSON com ``programa=deezer``) para
    os itens do Deezer e deixa os dos irmãos intactos com aviso.
    """
    from ultra_core import fila as fila_core

    return fila_core


def _core_reconhece_deezer() -> bool:
    try:
        from ultra_core.orquestrador.referencia import PROGRAMAS

        return "deezer" in PROGRAMAS
    except Exception:
        return False


def _ler_fila_antiga() -> list[tuple[str, str, str, str]]:
    """Itens da fila antiga: (caminho, perfil, link, estado).

    Só leitura: quem decide gravar é ``_migrar_fila_antiga``; a
    simulação (``--dry-run``) usa esta lista em memória, sem tocar
    no disco. Item ``baixado`` não volta: já concluído não é
    pendência (review devin).
    """
    base = settings_mod.pasta_config_padrao()
    candidatos: list[tuple[str, str]] = [(os.path.join(base, "fila.json"), "")]
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        for nome in sorted(os.listdir(pasta_perfis)):
            candidatos.append((os.path.join(pasta_perfis, nome, "fila.json"), nome))
    achados: list[tuple[str, str, str, str]] = []
    for caminho, perfil in candidatos:
        if not os.path.isfile(caminho):
            continue
        try:
            with open(caminho, encoding="utf-8") as fh:
                antigo = json.load(fh)
        except (OSError, ValueError):
            continue
        itens_antigos = antigo if isinstance(antigo, list) else antigo.get("itens", [])
        for item in itens_antigos if isinstance(itens_antigos, list) else []:
            if isinstance(item, str):
                link, estado = item, "pendente"
            elif isinstance(item, dict):
                link = str(item.get("link") or item.get("url") or "")
                estado = str(item.get("estado") or "pendente")
            else:
                continue
            if not link or estado == "baixado":
                continue
            achados.append((caminho, perfil, link, "falhou" if estado == "falhou" else "pendente"))
    return achados


def _migrar_fila_antiga() -> None:
    """Importa a fila antiga (fila.json por perfil) p/ a fila única.

    Idempotente: item já presente (mesmo link+perfil) não duplica, e o
    arquivo antigo é renomeado p/ ``fila.json.migrada`` após importar,
    p/ a migração não rodar de novo a cada comando. Item ``baixado``
    não é importado (não volta à fila).
    """
    existentes: set[tuple[str, str]] = set()
    fila_core = _fila_compartilhada()
    diretorio = fila_core.diretorio_padrao()
    if os.path.isdir(diretorio):
        for entrada in os.listdir(diretorio):
            if entrada.endswith((".link", ".falhou")):
                try:
                    with open(os.path.join(diretorio, entrada), encoding="utf-8") as fh:
                        dados = json.load(fh)
                    existentes.add((str(dados.get("link") or ""), str(dados.get("perfil") or "")))
                except (OSError, ValueError, AttributeError):
                    continue
    caminhos: set[str] = set()
    for caminho, perfil, link, estado in _ler_fila_antiga():
        caminhos.add(caminho)
        if (link, perfil) in existentes:
            continue
        gravado = _gravar_item_deezer(link, perfil=perfil)
        if estado == "falhou":
            os.replace(gravado, gravado[: -len(".link")] + ".falhou")
        existentes.add((link, perfil))
    # Renomeia também arquivo só com baixados (migração concluída).
    base = settings_mod.pasta_config_padrao()
    candidatos = [os.path.join(base, "fila.json")]
    pasta_perfis = os.path.join(base, "perfis")
    if os.path.isdir(pasta_perfis):
        candidatos += [
            os.path.join(pasta_perfis, nome, "fila.json") for nome in sorted(os.listdir(pasta_perfis))
        ]
    for caminho in candidatos:
        if os.path.isfile(caminho):
            try:
                os.replace(caminho, caminho + ".migrada")
            except OSError:
                pass


def _itens_fila(*, migrar: bool = True) -> list[dict[str, object]]:
    """Itens da fila única; ``migrar=False`` é só leitura (dry-run).

    Sem migrar, os itens legados entram em memória (sem gravar item
    nem renomear ``fila.json``), deduplicados por link+perfil.
    """
    if migrar:
        _migrar_fila_antiga()
    fila_core = _fila_compartilhada()
    itens = []
    if not migrar:
        # O todos() do núcleo migra legado ao ler: leitura pura lê o
        # diretório direto, sem gravar item nem renomear fila.json.
        diretorio_leitura = fila_core.diretorio_padrao()
        if os.path.isdir(diretorio_leitura):
            for nome_arquivo in sorted(os.listdir(diretorio_leitura)):
                if not nome_arquivo.endswith((".link", ".falhou", ".andamento")):
                    continue
                caminho_item = os.path.join(diretorio_leitura, nome_arquivo)
                try:
                    with open(caminho_item, encoding="utf-8") as fh:
                        dados_item = json.load(fh)
                except (OSError, ValueError):
                    continue
                if not isinstance(dados_item, dict) or not dados_item.get("link"):
                    continue
                itens.append(
                    {
                        "link": dados_item["link"],
                        "programa": dados_item.get("programa", ""),
                        "estado": "pendente"
                        if nome_arquivo.endswith(".link")
                        else "falhou"
                        if nome_arquivo.endswith(".falhou")
                        else "andamento",
                        "perfil": dados_item.get("perfil", ""),
                        "flags": dados_item.get("flags", []),
                        "erro": dados_item.get("erro", ""),
                        "caminho": caminho_item,
                        "nome": dados_item.get("nome", ""),
                    }
                )
    fila = fila_core.FilaCompartilhada()
    for item in fila.todos() if migrar else []:
        programa = item.programa
        if not programa:
            # Core antigo não conhece deezer e zera o programa ao ler;
            # o JSON gravado continua dizendo o dono.
            try:
                with open(item.caminho, encoding="utf-8") as fh:
                    programa = str(json.load(fh).get("programa") or "")
            except (OSError, ValueError, AttributeError):
                programa = ""
        itens.append(
            {
                "link": item.link,
                "programa": programa,
                "estado": item.estado,
                "perfil": item.perfil,
                "flags": list(item.flags),
                "erro": item.erro,
                "caminho": item.caminho,
                "nome": getattr(item, "nome_aprendido", "") or "",
            }
        )
    # Itens deezer gravados pelo fallback (core antigo não os lista
    # como programa conhecido, mas o arquivo está no mesmo diretório).
    if not _core_reconhece_deezer():
        conhecidos = {str(i["caminho"]) for i in itens}
        diretorio = fila_core.diretorio_padrao()
        if os.path.isdir(diretorio):
            for nome in sorted(os.listdir(diretorio)):
                if not nome.endswith((".link", ".falhou", ".andamento")):
                    continue
                caminho = os.path.join(diretorio, nome)
                if caminho in conhecidos:
                    continue
                try:
                    with open(caminho, encoding="utf-8") as fh:
                        dados = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(dados, dict) and dados.get("programa") == "deezer" and dados.get("link"):
                    estado = (
                        "pendente"
                        if nome.endswith(".link")
                        else "falhou"
                        if nome.endswith(".falhou")
                        else "andamento"
                    )
                    itens.append(
                        {
                            "link": dados["link"],
                            "programa": "deezer",
                            "estado": estado,
                            "perfil": dados.get("perfil", ""),
                            "flags": dados.get("flags", []),
                            "erro": dados.get("erro", ""),
                            "caminho": caminho,
                            "nome": dados.get("nome", ""),
                        }
                    )
        itens.sort(key=lambda i: os.path.basename(str(i["caminho"])))
    # Ordem global da fila única: prefixo crescente do nome do
    # arquivo (mesma regra do núcleo), independente do programa.
    itens.sort(key=lambda i: (not i["caminho"], os.path.basename(str(i["caminho"]))))
    if not migrar:
        conhecidos_legado = {(str(i["link"]), str(i["perfil"] or "")) for i in itens}
        for _caminho, perfil, link, estado in _ler_fila_antiga():
            if (link, perfil) in conhecidos_legado:
                continue
            conhecidos_legado.add((link, perfil))
            itens.append(
                {
                    "link": link,
                    "programa": "deezer",
                    "estado": estado,
                    "perfil": perfil,
                    "flags": [],
                    "erro": "",
                    "caminho": "",
                    "nome": "",
                }
            )
    return itens


def _gravar_item_deezer(
    link: str, *, perfil: str = "", nome: str = "", flags: list[str] | None = None
) -> str:
    """Item deezer no formato da fila única (fallback core 0.10.6)."""
    import time as _time
    import uuid

    fila_core = _fila_compartilhada()
    diretorio = fila_core.diretorio_padrao()
    os.makedirs(diretorio, exist_ok=True)
    # Prefixo estritamente crescente: no Windows o time_ns é grosso
    # e itens da mesma rajada empatavam, com a ordem caindo no uuid.
    maior = 0
    for entrada in os.listdir(diretorio):
        prefixo = entrada.split("-", 1)[0]
        if prefixo.isdecimal():
            maior = max(maior, int(prefixo))
    base = f"{max(_time.time_ns(), maior + 1):020d}-{uuid.uuid4().hex}"
    caminho = os.path.join(diretorio, base + ".link")
    dados = {
        "id": base.rsplit("-", 1)[-1],
        "link": link,
        "programa": "deezer",
        "perfil": perfil,
        "flags": list(flags or []),
        "tentativas": 0,
        "erro": "",
        "criado_em": _time.time(),
    }
    if nome:
        dados["nome"] = nome
    with open(caminho, "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False)
        fh.write("\n")
    return caminho


def _mover_item_fila(item: dict[str, object], estado: str, erro: str = "") -> None:
    caminho = str(item["caminho"])
    sufixo = {"pendente": ".link", "falhou": ".falhou", "andamento": ".andamento"}[estado]
    base = caminho.rsplit(".", 1)[0]
    destino = base + sufixo
    try:
        with open(caminho, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError):
        dados = {"link": item["link"], "programa": item["programa"]}
    if isinstance(dados, dict):
        dados["erro"] = erro
        if estado == "falhou":
            try:
                tentativas = int(dados.get("tentativas") or 0)
            except (TypeError, ValueError):
                tentativas = 0
            dados["tentativas"] = tentativas + 1
        with open(caminho, "w", encoding="utf-8") as fh:
            json.dump(dados, fh, ensure_ascii=False)
            fh.write("\n")
    if destino != caminho:
        os.replace(caminho, destino)


_FLAGS_DOWNLOAD_CACHE: dict[str, bool] | None = None


def _mapa_flags_download() -> dict[str, bool]:
    """Flag de download -> leva valor? (do parser real do ``dl``)."""
    global _FLAGS_DOWNLOAD_CACHE
    if _FLAGS_DOWNLOAD_CACHE is None:
        parser = _parser()
        mapa: dict[str, bool] = {}
        for acao in parser._actions:
            escolhas = getattr(acao, "choices", None)
            if isinstance(escolhas, dict) and "dl" in escolhas:
                for sub_acao in escolhas["dl"]._actions:
                    if sub_acao.dest in (
                        "alvos",
                        "tag_only",
                        "atalho",
                        "atalho_json",
                        "no_sentinel",
                        "perfil",
                        # Globais de apresentação/log não são flag de
                        # download do item nem da rodada delegada.
                        "verbose",
                        "quiet",
                        "no_color",
                        "ui",
                        "interactive_layout",
                        "log_level",
                    ):
                        continue
                    leva_valor = sub_acao.nargs != 0
                    for opcao in sub_acao.option_strings:
                        mapa[opcao] = leva_valor
        _FLAGS_DOWNLOAD_CACHE = mapa
    return _FLAGS_DOWNLOAD_CACHE


def _flags_guardadas(args: argparse.Namespace) -> list[str]:
    """Flags de download como digitadas, p/ guardar no item da fila.

    Reconstruir do namespace perderia forma/ordem (``-q 3``,
    repetidas de append); o argv bruto preserva exatamente o pedido
    e o baixar reaplica no parser do ``dl``.
    """
    bruto = list(getattr(args, "_argv_bruto", []) or [])
    mapa = _mapa_flags_download()
    flags: list[str] = []
    indice = 0
    while indice < len(bruto):
        token = bruto[indice]
        nome, igual, valor = token.partition("=")
        if nome not in mapa and nome.startswith("--") and len(nome) > 2:
            # Abreviação longa que o argparse aceita (--dry-r):
            # canonicaliza p/ a flag real, senão o baixar a perde.
            candidatas = [opcao for opcao in mapa if opcao.startswith(nome)]
            if len(candidatas) == 1:
                nome = candidatas[0]
                token = nome + (f"={valor}" if igual else "")
        if nome in mapa:
            flags.append(token)
            if mapa[nome] and not igual and indice + 1 < len(bruto):
                flags.append(bruto[indice + 1])
                indice += 1
        elif token.startswith("-") and not token.startswith("--") and len(token) > 2:
            # Valor anexado/combinado que o argparse aceita
            # (-q0, -q=0): separa flag e valor p/ guardar fiel.
            curta = token[:2]
            if curta in mapa and mapa[curta]:
                flags += [curta, token[2:].lstrip("=")]
            elif all(f"-{letra}" in mapa and not mapa[f"-{letra}"] for letra in token[1:]):
                flags += [f"-{letra}" for letra in token[1:]]
        indice += 1
    return flags


# Segredo nunca mora na fila (texto puro compartilhado): proxy com
# credencial, webhook e ntfy ficam fora do item guardado; no baixar
# valem config/ambiente/flag da rodada. --dry-run/--simular também
# não guardam: simulação não vira comportamento permanente do item.
_FLAGS_NAO_GUARDAR = ("--proxy", "--webhook", "--ntfy", "--dry-run", "--simular")


def _flags_para_guardar(flags: list[str], *, avisar: bool = True) -> list[str]:
    mapa = _mapa_flags_download()
    limpas: list[str] = []
    removidas: list[str] = []
    indice = 0
    while indice < len(flags):
        nome, igual, _valor = flags[indice].partition("=")
        if nome in _FLAGS_NAO_GUARDAR:
            removidas.append(nome)
            indice += 1 if (igual or not mapa.get(nome)) else 2
            continue
        limpas.append(flags[indice])
        indice += 1
    if removidas and avisar:
        secretas = sorted(set(removidas) - {"--dry-run", "--simular"})
        if secretas:
            _aviso(
                "Fila: flag(s) secreta(s) não guardada(s) no item: "
                + ", ".join(secretas)
                + " (use config/ambiente ou repita no baixar)"
            )
    return limpas


def _dono_e_tipo_link(link: str, args: argparse.Namespace) -> tuple[str, str, str]:
    """(programa dono, tipo, id) do link; Deezer é o padrão local."""
    fila_core = _fila_compartilhada()
    dono = fila_core.programa_do_link(link)
    if dono in ("qobuz", "tidal"):
        chave = fila_core.chave_do_link(link)
        return dono, (chave[1] if chave else ""), (chave[2] if chave else "")
    ref = resolver_referencia(link, proxy=_settings(args).proxy)
    return "deezer", ref.tipo or "track", ref.track_id or ref.id


def _nome_link_fila(link: str, dono: str) -> tuple[str, str]:
    """Nome completo ``Artista — Título`` e motivo quando não deu.

    Deezer pergunta à própria porta leve; qobuz/tidal, ao núcleo
    (cache compartilhado -> módulo do dono, prazo curto). Nome
    nunca é inventado: sem nome, o motivo curto acompanha.
    """
    if dono == "deezer":
        from deezer_dl.fila import buscar_nome, ultimo_erro

        nome = buscar_nome(link) or ""
        return nome, ("" if nome else ultimo_erro())
    fila_core = _fila_compartilhada()
    try:
        nome = fila_core.FilaCompartilhada().nome_do_link(link) or ""
    except Exception:
        nome = ""
    motivo = ""
    if not nome:
        try:
            motivo = fila_core.ultimo_erro() or ""
        except Exception:
            motivo = ""
    return nome, motivo


def _rotulo_link_fila(dono: str, tipo: str, ident: str, nome: str) -> str:
    tipos = {
        "album": "ÁLBUM",
        "track": "FAIXA",
        "playlist": "PLAYLIST",
        "artist": "ARTISTA",
        "mix": "MIX",
    }
    rotulo_tipo = tipos.get(tipo.lower(), tipo.upper() or "LINK")
    return f"[ {dono.upper()} · {rotulo_tipo} ] {nome or ident}"


# Pares liga/desliga com atributos distintos no parser: a opção da
# rodada vence a guardada do mesmo grupo (senão a precedência fixa
# de _aplicar_opcoes ignorava o pedido da rodada).
_GRUPOS_CONFLITANTES: tuple[tuple[str, ...], ...] = (
    ("--multi-tags", "--no-multi-tags"),
    ("--check-storage", "--no-check-storage"),
    ("--og-cover", "--no-og-cover"),
    ("-e", "--embed-art", "--no-embed-art"),
    ("--no-credits", "--with-credits"),
)


def _sem_grupos_da_rodada(flags_item: list[str], flags_rodada: list[str]) -> list[str]:
    """Tira do item os grupos conflitantes definidos na rodada."""
    nomes_rodada = {flag.partition("=")[0] for flag in flags_rodada}
    grupos = [g for g in _GRUPOS_CONFLITANTES if nomes_rodada.intersection(g)]
    proibidas = {flag for grupo in grupos for flag in grupo}
    # --no-cover desliga embutida E arquivo separado: rodada com
    # ele apaga o embed guardado; rodada só de embed preserva o
    # --no-cover guardado (arquivo separado continua desligado).
    if "--no-cover" in nomes_rodada:
        proibidas.update(("-e", "--embed-art", "--no-embed-art"))
    if not proibidas:
        return flags_item
    return [flag for flag in flags_item if flag.partition("=")[0] not in proibidas]


def _flags_do_item(item: dict[str, object]) -> list[str]:
    flags = item.get("flags")
    brutas = [str(flag) for flag in flags] if isinstance(flags, (list, tuple)) else []
    # Perfil não é flag de download: o do item manda, e entrada
    # antiga com --perfil guardado não pode trocar a configuração
    # (item do perfil padrão baixava no perfil da rodada).
    limpas: list[str] = []
    indice = 0
    while indice < len(brutas):
        nome, igual, _valor = brutas[indice].partition("=")
        if nome in ("--perfil", "--profile", *_FLAGS_NAO_GUARDAR):
            leva_valor = nome in ("--perfil", "--profile", "--proxy", "--webhook", "--ntfy")
            indice += 1 if (igual or not leva_valor) else 2
            continue
        limpas.append(brutas[indice])
        indice += 1
    return limpas


def _validar_flags_item(flags: list[str], link: str) -> list[str]:
    """Flag guardada inválida cai sozinha, com aviso nomeado.

    Antes, uma flag que o parser atual não conhece derrubava TODAS
    as guardadas em silêncio. Aqui cada grupo é testado no parser
    do ``dl``; o inválido sai e os demais ficam. Conflito liga/
    desliga guardado: a última ocorrência vence, com aviso.
    """
    import contextlib
    import io

    mapa = _mapa_flags_download()
    grupos: list[list[str]] = []
    indice = 0
    while indice < len(flags):
        token = flags[indice]
        nome, igual, _valor = token.partition("=")
        if nome in mapa and mapa[nome] and not igual and indice + 1 < len(flags):
            grupos.append([token, flags[indice + 1]])
            indice += 2
        elif (
            nome not in mapa
            and token.startswith("-")
            and indice + 1 < len(flags)
            and not flags[indice + 1].startswith("-")
        ):
            grupos.append([token, flags[indice + 1]])  # provável valor da desconhecida
            indice += 2
        else:
            grupos.append([token])
            indice += 1
    validas: list[str] = []
    for grupo in grupos:
        nome = grupo[0].partition("=")[0]
        curta_ok = (
            nome.startswith("-")
            and not nome.startswith("--")
            and len(nome) > 2
            and (nome[:2] in mapa or all(f"-{letra}" in mapa for letra in nome[1:]))
        )
        if nome not in mapa and not curta_ok:
            _aviso(f"Fila: flag guardada desconhecida ignorada: {nome} (item {link})")
            continue
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                _parser().parse_args(["dl", link, *validas, *grupo])
        except SystemExit:
            _aviso(f"Fila: flag guardada inválida ignorada: {nome} (item {link})")
            continue
        validas.extend(grupo)
    # Conflito liga/desliga: última vence.
    for grupo_conflito in _GRUPOS_CONFLITANTES:
        posicoes = [i for i, flag in enumerate(validas) if flag.partition("=")[0] in grupo_conflito]
        nomes = {validas[i].partition("=")[0] for i in posicoes}
        if len(nomes) > 1:
            ultima = posicoes[-1]
            validas = [
                flag
                for i, flag in enumerate(validas)
                if i == ultima or flag.partition("=")[0] not in grupo_conflito
            ]
            _aviso(f"Fila: flags conflitantes guardadas, vale a última: {validas[-1] if validas else ''}")
    return validas


def _args_item_deezer(
    args: argparse.Namespace, item: dict[str, object], flags_rodada: list[str]
) -> argparse.Namespace:
    """Args do ``dl`` de um item: flags guardadas + flags da rodada.

    As da rodada vêm depois (scalar da rodada vence a guardada;
    append acumula). Perfil é o gravado no item. Flag guardada que
    o parser atual não conhece degrada p/ as da rodada, sem travar
    a fila inteira.
    """
    flags_item = _validar_flags_item(
        _sem_grupos_da_rodada(_flags_do_item(item), flags_rodada), str(item["link"])
    )
    args_item = _parser().parse_args(["dl", str(item["link"]), *flags_item, *flags_rodada])
    # Perfil explícito da rodada vence o guardado; sem ele, o do item.
    args_item.perfil = str(item.get("perfil") or "")
    for atributo in ("tag_only", "no_sentinel"):
        if getattr(args, atributo, False):
            setattr(args_item, atributo, True)
    args_item.atalho = bool(getattr(args, "atalho", False)) or atalho_mod.ativo()
    args_item.atalho_json = bool(getattr(args, "atalho_json", False))
    args_item._argv_bruto = list(getattr(args, "_argv_bruto", []) or [])
    return args_item


@fronteira_comando
async def _delegar_item_fila(
    args: argparse.Namespace,
    item: dict[str, object],
    *,
    indice: int,
    total: int,
    atalho: bool,
    flags_rodada: list[str] | None = None,
) -> int:
    """Delega item qobuz/tidal ao programa dono, na ordem global.

    Mesmo contrato do udl: ``<dono> dl LINK [flags do item]
    [--perfil] [--atalho --atalho-json]``, sessão/posição/anel no
    ambiente; o dono emite o banner e devolve o JSON interno, que
    entra no resumo total único. Programa ausente/quebrado vira
    falha nomeada do item e os demais seguem.
    """
    dono = str(item["programa"])
    link = str(item["link"])
    nome_item = str(item.get("nome") or "")
    # Simulação/só-tags decididos antes de resolver o programa:
    # nenhum ramo deles grava estado na fila (nem programa ausente).
    simulacao = "--dry-run" in (flags_rodada or [])
    so_tags = bool(getattr(args, "tag_only", False))

    def _resolver_programa() -> tuple[list[str] | None, str]:
        comando_local: list[str] | None = None
        motivo_local = ""
        try:
            from ultra_core.orquestrador import programas
            from ultra_core.orquestrador.config import ler_config

            config = ler_config(str(item.get("perfil") or ""))
            comando_local = programas.resolver(dono, config)
            if comando_local is None:
                motivo_local = programas.motivo_ausente(dono, config)
        except Exception:
            comando_local = None
        if comando_local is None:
            import shutil

            for candidato in {"qobuz": ("qdl", "qobuz-dl"), "tidal": ("tdl", "tidal-dl")}.get(dono, ()):
                achado = shutil.which(candidato)
                if achado:
                    comando_local = [achado]
                    break
        return comando_local, motivo_local

    comando, motivo_ausente = await em_fio(_resolver_programa)
    if comando is None:
        motivo = motivo_ausente or f"{dono}-dl-ultra não instalado neste dispositivo"
        if atalho:
            atalho_mod.registrar_falha(nome_item or link, motivo, programa=dono)
        else:
            _aviso(f"Fila: {nome_item or link} — {motivo}", erro=True)
        if not simulacao and not so_tags:
            await em_fio(_mover_item_fila, item, "falhou", erro=motivo)
        return 1
    argv = [
        *comando,
        "dl",
        link,
        *_validar_flags_item(_sem_grupos_da_rodada(_flags_do_item(item), flags_rodada or []), link),
        *(flags_rodada or []),
    ]
    # Restrições da rodada valem também p/ o dono: --tag-only nunca
    # vira download normal no programa delegado.
    if so_tags:
        argv.append("--tag-only")
    if getattr(args, "no_sentinel", False):
        argv.append("--no-sentinel")
    perfil = str(item.get("perfil") or "")
    if perfil:
        argv += ["--perfil", perfil]
    if atalho:
        argv += ["--atalho", "--atalho-json"]
    if atalho:
        # Banner é do delegado enquanto ele roda: drena as telas
        # nossas e pausa o heartbeat p/ não brigar com as dele.
        if _partida.eh_ios():
            # Fora do iOS não há banner: esperar o dreno só atrasaria
            # o delegado por telas que ninguém vê.
            await atalho_mod.EMISSOR.drenar()
        atalho_mod.EMISSOR.pausar()
    ambiente = dict(os.environ)
    ambiente["ULTRA_DL_FILA_SESSAO"] = "1"
    # Em modo Atalho quem fecha o banner é este consumidor, só no
    # fim da rodada: o delegado não manda `--done` no meio. No
    # terminal o filho fecha o banner que ele mesmo abriu.
    if atalho:
        ambiente["ULTRA_DL_FILA_SEM_DONE"] = "1"
    else:
        ambiente.pop("ULTRA_DL_FILA_SEM_DONE", None)
    ambiente["ULTRA_DL_FILA_POSICAO"] = f"{indice}/{total}"
    # indice/total são os alvos desta rodada (retry N roda 1/1):
    # dono novo decide o `--done` pelos executados, sem canal.
    ambiente["ULTRA_DL_FILA_EXECUTADOS"] = f"{indice}/{total}"
    ambiente["ULTRA_DL_FILA_MODO"] = "fila"
    ambiente["ULTRA_DL_FILA_ANEL"] = f"{atalho_mod.EMISSOR._anel_feito}/{atalho_mod.EMISSOR._anel_total}"
    try:
        # Atalho captura p/ o resumo único; terminal herda as telas
        # do dono ao vivo. Cancelar mata o filho delegado.
        processo = await executar_subprocesso(argv, env=ambiente, capturar=atalho)
        codigo = processo.returncode
        saida = processo.stdout.decode("utf-8", "replace") if atalho else ""
        erro_texto = processo.stderr.decode("utf-8", "replace") if atalho else ""
    except OSError as exc:
        if atalho:
            atalho_mod.EMISSOR.retomar()
        motivo = f"não consegui executar o {dono}-dl-ultra: {exc}"
        if atalho:
            atalho_mod.registrar_falha(nome_item or link, motivo, programa=dono)
        else:
            _aviso(f"Fila: {nome_item or link} — {motivo}", erro=True)
        if not simulacao and not so_tags:
            await em_fio(_mover_item_fila, item, "falhou", erro=motivo)
        return 1
    if atalho:
        _registrar_delegado_atalho(dono, item, saida, erro_texto, codigo)
        atalho_mod.EMISSOR.retomar()
    if simulacao or so_tags:
        return codigo
    if codigo == 0:
        try:
            await em_fio(os.remove, str(item["caminho"]))
        except OSError:
            pass
    elif codigo != 3:  # filtrado: continua pendente
        await em_fio(_mover_item_fila, item, "falhou", erro="download não concluído; rode dzdl fila retry")
    return codigo


def _registrar_delegado_atalho(
    dono: str, item: dict[str, object], saida: str, erro_texto: str, codigo: int
) -> None:
    """JSON do delegado -> itens do resumo total (nomes reais)."""
    dados: dict[str, object] | None = None
    for linha in reversed(saida.splitlines()):
        linha = linha.strip()
        if linha.startswith("{") and linha.endswith("}"):
            try:
                candidato = json.loads(linha)
            except ValueError:
                continue
            if isinstance(candidato, dict):
                dados = candidato
                break
    nome_item = str(item.get("nome") or item["link"])
    if dados is None:
        if codigo == 0:
            atalho_mod.registrar_externo(dono, [{"nome": nome_item, "estado": "baixada"}])
        else:
            motivo = (erro_texto.strip().splitlines() or ["download não concluído"])[-1][:160]
            atalho_mod.registrar_falha(nome_item, motivo, programa=dono)
        return
    anel = dados.get("anel")
    if isinstance(anel, dict):
        try:
            atalho_mod.EMISSOR.absorver_anel(int(anel.get("feito") or 0), int(anel.get("total") or 0))
        except (TypeError, ValueError):
            pass
    itens_json = dados.get("itens")
    if isinstance(itens_json, list) and itens_json:
        atalho_mod.registrar_externo(
            dono, [dict(entrada) for entrada in itens_json if isinstance(entrada, dict)]
        )
        return
    # Formato dos irmãos sem itens: detalhe normalizado do núcleo.
    try:
        detalhe = _fila_compartilhada().detalhe_do_resultado(dados)
    except Exception:
        detalhe = {}
    nomes = [str(nome) for nome in detalhe.get("nomes") or [] if str(nome)]
    faltaram = detalhe.get("faltaram") or []
    nomes_falha = {str(falta.get("nome") or "") for falta in faltaram if isinstance(falta, dict)}
    prontas = int(detalhe.get("prontas") or 0)
    registrados = 0
    for nome in nomes:
        if nome in nomes_falha:
            continue
        if prontas and registrados >= prontas:
            break
        atalho_mod.registrar_externo(dono, [{"nome": nome, "estado": "baixada"}])
        registrados += 1
    for falta in faltaram:
        if isinstance(falta, dict):
            atalho_mod.registrar_falha(
                str(falta.get("nome") or nome_item),
                str(falta.get("motivo") or "não baixou"),
                programa=dono,
            )
    if not nomes and not faltaram:
        if codigo == 0:
            atalho_mod.registrar_externo(dono, [{"nome": nome_item, "estado": "baixada"}])
        else:
            atalho_mod.registrar_falha(nome_item, "download não concluído", programa=dono)


@fronteira_comando
async def _confirmar_destrutivo(args: argparse.Namespace, pergunta: str) -> bool:
    """Confirmação de ação destrutiva: -y/--force, terminal, ou recusa.

    Sem TTY (script/cron/Atalho) nunca executa em silêncio: nomeia a
    flag. ``--force`` é idempotente e sem prompt, como decidido.
    """
    if getattr(args, "yes", False) or getattr(args, "force", False):
        return True
    if _terminal_interativo():
        try:
            resposta = (await perguntar(_prompt_texto(pergunta + " [s/N]"))).strip().lower()
        except (EOFError, KeyboardInterrupt):
            resposta = ""
        return resposta in ("s", "sim", "y", "yes")
    _aviso(f"{pergunta} Sem terminal não confirmo: use -y/--force.", erro=True)
    return False


@fronteira_comando
async def _cmd_fila(args: argparse.Namespace) -> int:
    acao = getattr(args, "acao", None) or "listar"
    atalho = atalho_mod.ativo() or bool(getattr(args, "atalho", False))
    if acao == "nome":
        links_nome = getattr(args, "links", None) or [getattr(args, "link", "")]
        try:
            links_nome = await em_fio(_expandir_alvos, list(links_nome))
        except (DeezerUltraError, OSError) as exc:
            _aviso(exc, erro=True)
            return 1
        codigo_nome = 0
        for link in links_nome:
            try:
                dono, tipo, ident = await em_fio(_dono_e_tipo_link, link, args)
            except DeezerUltraError as exc:
                _aviso(exc, erro=True)
                codigo_nome = 1
                continue
            nome, motivo = await em_fio(_nome_link_fila, link, dono)
            if not nome:
                codigo_nome = 1
            rotulo_nome = _rotulo_link_fila(dono, tipo, ident, nome)
            if atalho:
                # Atalho: nome em texto puro, uma linha, sem ANSI.
                print(rotulo_nome)
                if not nome and motivo:
                    print(f"Sem o nome: {motivo}")
            else:
                _linha(rotulo_nome)
                if not nome and motivo:
                    _linha(f"Sem o nome: {motivo}")
        return codigo_nome
    if acao == "adicionar":
        try:
            links = await em_fio(_expandir_alvos, list(args.links))
        except (DeezerUltraError, OSError) as exc:
            _aviso(exc, erro=True)
            return 1
        flags = _flags_para_guardar(_flags_guardadas(args))
        # --dry-run é simulação de verdade: não grava item nem flag.
        simular = bool(getattr(args, "simular", False) or getattr(args, "dry_run", False))
        perfil = getattr(args, "perfil", "") or ""
        adicionados = 0
        falhas_adicao = 0
        for link in links:
            try:
                # Link curto compartilhado resolve antes do parse,
                # igual ao dl; o item guarda o link como veio e o
                # download resolve de novo.
                dono, tipo, ident = await em_fio(_dono_e_tipo_link, link, args)
            except DeezerUltraError as exc:
                _aviso(exc, erro=True)
                falhas_adicao += 1
                continue
            nome, motivo = await em_fio(_nome_link_fila, link, dono)
            rotulo = _rotulo_link_fila(dono, tipo, ident, nome)
            if simular:
                _linha(f"Simulação: entraria na fila única: {rotulo}")
                if flags:
                    _linha("com flags guardadas", recuo=2)
                if not nome and motivo:
                    _linha(f"Sem o nome: {motivo}")
                adicionados += 1
                continue
            repetido = False
            if dono == "deezer" and not _core_reconhece_deezer():
                # Fallback core 0.10.6: mesmo diretório/formato,
                # identidade = link+perfil+flags (pedido distinto
                # com outras flags não mescla).
                existentes = {
                    (
                        str(i["link"]),
                        str(i["perfil"] or ""),
                        tuple(_flags_do_item(i)),
                    )
                    for i in await em_fio(_itens_fila, migrar=not simular)
                    if i["estado"] == "pendente" and i["programa"] == "deezer"
                }
                if (link, perfil, tuple(flags)) in existentes:
                    repetido = True
                else:
                    await em_fio(_gravar_item_deezer, link, perfil=perfil, nome=nome, flags=flags)
            else:
                fila_core = _fila_compartilhada()
                resultado = await em_fio(
                    fila_core.FilaCompartilhada().adicionar,
                    link,
                    programa=dono,
                    perfil=perfil,
                    flags=flags,
                    dados_extra={"nome": nome} if nome else None,
                )
                estado_adicao = getattr(resultado, "resultado", getattr(resultado, "estado", ""))
                if estado_adicao == "invalido":
                    _aviso(f"Fila: link não aceito na fila única: {link}", erro=True)
                    falhas_adicao += 1
                    continue
                repetido = estado_adicao in ("repetido", "andamento")
                if nome:
                    chave = fila_core.chave_do_link(link)
                    if chave:
                        try:
                            await em_fio(
                                fila_core.FilaCompartilhada().guardar_nome,
                                f"{chave[0]}:{chave[1]}:{chave[2]}",
                                nome,
                            )
                        except Exception:
                            pass
            adicionados += 1
            if repetido:
                print(rotulo) if atalho else _linha(f"Fila: já estava pendente: {rotulo}")
            else:
                print(rotulo) if atalho else _linha(f"Fila: adicionado {rotulo}")
            if not nome and motivo:
                print(f"Sem o nome: {motivo}") if atalho else _linha(f"Sem o nome: {motivo}")
        # Adição parcial não é sucesso: quem falhou sai nomeado e o
        # código é 1 mesmo com os demais na fila.
        return 1 if falhas_adicao or not adicionados else 0
    # Leitura/simulação não gravam nada: nem a migração da fila
    # antiga roda (itens legados entram em memória).
    somente_leitura = (
        acao == "listar"
        or (
            acao in ("baixar", "retry")
            and (getattr(args, "dry_run", False) or getattr(args, "simular", False))
        )
        or (acao in ("remover", "limpar") and getattr(args, "dry_run", False))
    )
    itens = await em_fio(_itens_fila, migrar=not somente_leitura)
    if acao == "limpar":
        alvos_limpar = [
            item
            for item in itens
            if item["estado"] != "andamento"
            and not (getattr(args, "falhados", False) and item["estado"] != "falhou")
        ]
        if getattr(args, "dry_run", False):
            print(f"fila: {len(alvos_limpar)} link(s) seriam removido(s) (dry-run)") if atalho else _linha(
                f"Fila: {len(alvos_limpar)} link(s) seriam removido(s) (dry-run, nada apagado)"
            )
            return 0
        if alvos_limpar and not await chamar(
            _confirmar_destrutivo, args, f"Apagar {len(alvos_limpar)} link(s) da fila?"
        ):
            return 1
        removidos = 0
        falhas_remover = 0
        for item in alvos_limpar:
            try:
                await em_fio(os.remove, str(item["caminho"]))
                removidos += 1
            except OSError as exc:
                falhas_remover += 1
                _aviso(f"Fila: não consegui remover {item['link']}: {exc}", erro=True)
        if atalho:
            print(f"fila: {removidos} link(s) removido(s)")
        else:
            ap_limpar = _apresentacao(await em_fio(_settings, args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_limpar.resumo(
                    "Resumo",
                    [("Removidos", removidos, "link(s)")],
                    conclusao=f"Fila: {removidos} link(s) removido(s)",
                )
            )
        return 1 if falhas_remover else 0
    if acao == "remover":
        if not 1 <= args.numero <= len(itens):
            _aviso(f"Fila: número fora da lista: {args.numero}", erro=True)
            return 2
        item_remover = itens[args.numero - 1]
        if item_remover["estado"] == "andamento":
            raise DeezerUltraError("fila: item em andamento não é removido (espere o download acabar)")
        if getattr(args, "dry_run", False):
            print(f"fila: item {args.numero} seria removido (dry-run)") if atalho else _linha(
                f"Fila: item {args.numero} seria removido (dry-run, nada apagado)"
            )
            return 0
        if not await chamar(_confirmar_destrutivo, args, f"Remover o item {args.numero} da fila?"):
            return 1
        await em_fio(os.remove, str(item_remover["caminho"]))
        if atalho:
            print(f"fila: item {args.numero} removido")
        else:
            ap_remover = _apresentacao(await em_fio(_settings, args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_remover.resumo(
                    "Resumo",
                    [("Removido", args.numero, "item da fila")],
                    conclusao=f"Fila: item {args.numero} removido",
                )
            )
        return 0
    if acao == "repetir":
        voltaram = 0
        for item in itens:
            if item["estado"] == "falhou":
                await em_fio(_mover_item_fila, item, "pendente")
                voltaram += 1
        if atalho:
            print(f"fila: {voltaram} falho(s) de volta a pendente (baixar: dzdl fila baixar)")
        else:
            ap_repetir = _apresentacao(await em_fio(_settings, args))
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_repetir.resumo(
                    "Resumo",
                    [("Pendentes de novo", voltaram, "falho(s)")],
                    conclusao=f"Fila: {voltaram} falho(s) de volta a pendente",
                    comando="dzdl fila baixar",
                    rotulo_comando="Para baixar",
                )
            )
        return 0
    if acao in ("baixar", "retry"):
        alvo_estado = "falhou" if acao == "retry" else "pendente"
        # Ordem global da fila única: deezer nativo e qobuz/tidal
        # delegados intercalados na ordem em que entraram, nunca
        # "só Deezer primeiro" nem alheio esquecido na fila.
        alvos = [i for i in itens if i["estado"] == alvo_estado]
        numero = getattr(args, "numero", None)
        if numero is not None:
            # Número é o da listagem (global, igual remover): copiar
            # o número exibido nunca seleciona outro item, e 0/-1
            # explícito é erro, não "todos".
            if not 1 <= numero <= len(itens):
                _aviso(f"Fila: {acao} {numero} não existe: {len(itens)} item(ns) na fila", erro=True)
                return 2
            escolhido = itens[numero - 1]
            if escolhido["estado"] != alvo_estado:
                _aviso(
                    f"Fila: item {numero} está {escolhido['estado']}, "
                    f"não {'falho' if acao == 'retry' else 'pendente'}",
                    erro=True,
                )
                return 2
            alvos = [escolhido]
        # --simular só lista; --dry-run simula o plano de verdade
        # (comportamento anterior, item legado inclusive).
        simular = bool(getattr(args, "simular", False))
        if not alvos:
            mensagem = (
                "Fila: nada para baixar." if acao == "baixar" else "Fila: nenhum item falho para repetir."
            )
            print(mensagem) if atalho else _linha(mensagem)
            return 0
        if simular:
            for posicao, item in enumerate(alvos, start=1):
                nome = str(item.get("nome") or "")
                if not nome:
                    try:
                        nome = await em_fio(
                            _fila_compartilhada().FilaCompartilhada().nome_cache,
                            str(item["link"]),
                            str(item["programa"]),
                        )
                    except Exception:
                        nome = ""
                rotulo = nome or str(item["link"])
                destino = (
                    "baixaria aqui (Deezer)"
                    if item["programa"] == "deezer"
                    else f"delegaria ao {item['programa']}-dl-ultra"
                )
                _linha(
                    f"Simulação: {posicao}/{len(alvos)} · [{str(item['programa']).upper()}] "
                    f"{rotulo} · {destino} (simulação)"
                )
            return 0
        for atributo in ("tag_only", "no_sentinel", "playlist_as_albums", "no_m3u", "dry_run"):
            if not hasattr(args, atributo):
                setattr(args, atributo, False)
        flags_rodada = _flags_guardadas(args)
        codigos_fila: list[int] = []
        for indice, item in enumerate(alvos, start=1):
            if item["programa"] != "deezer":
                codigo_item = await chamar(
                    _delegar_item_fila,
                    args,
                    item,
                    indice=indice,
                    total=len(alvos),
                    atalho=atalho,
                    flags_rodada=flags_rodada,
                )
                codigos_fila.append(codigo_item)
                continue
            link = str(item["link"])
            codigos: dict[str, int] = {}
            # Cada item baixa com perfil e flags gravados nele;
            # flags da rodada vêm depois e vencem as guardadas.
            args_item = _args_item_deezer(args, item, flags_rodada)
            codigo_item = await chamar(_cmd_dl, args_item, [link], codigos)
            # --tag-only não baixa: item continua pendente/falho.
            # Código 3 = filtrado: continua pendente, sem virar
            # falha nem apagar falhas anteriores do lote.
            if codigo_item == 3:
                pass
            elif not getattr(args_item, "dry_run", False) and not getattr(args_item, "tag_only", False):
                if codigo_item == 0:
                    try:
                        await em_fio(os.remove, str(item["caminho"]))
                    except OSError:
                        pass
                else:
                    await em_fio(
                        _mover_item_fila,
                        item,
                        "falhou",
                        erro="download não concluído; rode dzdl fila retry",
                    )
            codigos_fila.append(codigo_item)
        return _combinar_codigos(*codigos_fila)
    if atalho:
        if not itens:
            print("Fila vazia.")
            return 0
        for numero_fila, item in enumerate(itens, start=1):
            nome_fila = str(item.get("nome") or "")
            if not nome_fila:
                try:
                    nome_fila = await em_fio(
                        _fila_compartilhada().FilaCompartilhada().nome_cache,
                        str(item["link"]),
                        str(item["programa"]),
                    )
                except Exception:
                    nome_fila = ""
            estado = "falhou" if item["estado"] == "falhou" else "pendente"
            print(f"{numero_fila}. [{str(item['programa']).upper()}] {nome_fila or item['link']} · {estado}")
        return 0
    settings_fila = await em_fio(_settings, args)
    ap_fila = _apresentacao(settings_fila)
    from deezer_dl.ui import retroativos as _retro

    if not itens:
        _retro.emitir(
            ap_fila.resumo(
                "Resumo",
                [("Itens", 0, "na fila única")],
                conclusao="Fila vazia",
                comando="dzdl fila adicionar <url>",
                rotulo_comando="Para adicionar",
            )
        )
        return 0
    blocos_fila: list = [
        ap_fila.painel(
            "FILA ÚNICA",
            pares=[
                ("Itens", len(itens)),
                ("Pendentes", sum(1 for i in itens if i["estado"] == "pendente")),
                ("Falharam", sum(1 for i in itens if i["estado"] == "falhou")),
            ],
        ),
        ap_fila.legenda_cores(),
    ]
    for estado_fila, titulo_fila in (("pendente", "ESPERANDO"), ("falhou", "FALHARAM")):
        grupo_fila = [(i, item) for i, item in enumerate(itens, 1) if item["estado"] == estado_fila]
        if not grupo_fila:
            continue
        blocos_fila.append(ap_fila.painel(titulo_fila, pares=[("Itens", len(grupo_fila))]))
        for numero_fila, item in grupo_fila:
            nome_fila = str(item["nome"] or item["link"])
            detalhes_fila = [
                ("Programa", str(item["programa"]).upper()),
                ("Estado", str(item["estado"])),
            ]
            if item.get("perfil"):
                detalhes_fila.append(("Perfil", str(item["perfil"])))
            if nome_fila != str(item["link"]):
                detalhes_fila.append(("Link", str(item["link"])))
            blocos_fila.extend(
                _retro.blocos_itens_simples(
                    ap_fila,
                    [(nome_fila, "atencao" if estado_fila == "falhou" else "info", detalhes_fila)],
                    total_verificados=len(itens),
                    inicio=numero_fila,
                )
            )
    blocos_fila.append(
        ap_fila.resumo(
            "Resumo",
            [
                ("Pendentes", sum(1 for i in itens if i["estado"] == "pendente"), "item(ns)"),
                ("Falharam", sum(1 for i in itens if i["estado"] == "falhou"), "item(ns)"),
            ],
            conclusao=f"Fila: {len(itens)} item(ns)",
            comando="dzdl fila baixar",
            rotulo_comando="Para baixar",
        )
    )
    _retro.emitir(*blocos_fila)
    return 0


def _caminho_estado_sync(args: argparse.Namespace) -> str:
    pasta = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    return os.path.join(pasta, "sync-estado.json")


def _ler_estado_sync_bruto(args: argparse.Namespace) -> dict[str, Any]:
    try:
        with open(_caminho_estado_sync(args), encoding="utf-8") as fh:
            dados = json.load(fh)
        if isinstance(dados, dict):
            return dados
    except (OSError, ValueError):
        pass
    return {}


def _ler_estado_sync(args: argparse.Namespace) -> dict[str, list[str]]:
    """IDs por coleção; aceita o formato antigo (lista) e o novo.

    Novo: ``{"ids": [...], "pasta": "..."}`` — a pasta associada à
    identidade estável impede duas playlists homônimas de moverem
    faixas uma da outra (review devin PR #21).
    """
    saida: dict[str, list[str]] = {}
    for chave, valor in _ler_estado_sync_bruto(args).items():
        if isinstance(valor, list):
            saida[str(chave)] = [str(i) for i in valor]
        elif isinstance(valor, dict) and isinstance(valor.get("ids"), list):
            saida[str(chave)] = [str(i) for i in valor["ids"]]
    return saida


def _pastas_estado_sync(args: argparse.Namespace) -> dict[str, str]:
    return {
        str(chave): os.path.abspath(str(valor["pasta"]))
        for chave, valor in _ler_estado_sync_bruto(args).items()
        if isinstance(valor, dict) and valor.get("pasta")
    }


def _gravar_estado_sync(args: argparse.Namespace, chave: str, ids: list[str], pasta: str = "") -> None:
    caminho = _caminho_estado_sync(args)
    estado = _ler_estado_sync_bruto(args)
    anterior = estado.get(chave)
    pasta_final = pasta or (anterior.get("pasta", "") if isinstance(anterior, dict) else "")
    pasta_abs = os.path.abspath(pasta_final) if pasta_final else ""
    if pasta_abs:
        # Nova dona comprovada da pasta: vínculo antigo com o mesmo
        # caminho sai (histórico de IDs fica), senão ele bloqueia a
        # nova e libera a antiga p/ mover faixas dela (devin #21).
        for outra_chave, valor in estado.items():
            if (
                outra_chave != chave
                and isinstance(valor, dict)
                and valor.get("pasta")
                and os.path.abspath(str(valor["pasta"])) == pasta_abs
            ):
                valor["pasta"] = ""
    estado[chave] = {"ids": ids, "pasta": pasta_abs}
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as fh:
        json.dump(estado, fh, ensure_ascii=False, indent=2)


def _dono_pasta_sync(pasta: str, args: argparse.Namespace) -> str:
    """Identidade dona da pasta: sentinela, senão estado do sync."""
    if not os.path.isdir(pasta):
        return ""  # pasta apagada não bloqueia homônima nova
    try:
        with open(os.path.join(pasta, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
            for linha in fh:
                if linha.startswith("#contexto:playlist-id:"):
                    resto = linha[len("#contexto:playlist-id:") :].strip()
                    identidade = resto.split(":", 1)[0]
                    return "favoritos" if identidade == "favoritos" else f"playlist:{identidade}"
    except OSError:
        pass
    alvo = os.path.abspath(pasta)
    for chave, pasta_estado in _pastas_estado_sync(args).items():
        if pasta_estado == alvo:
            return chave
    return ""


@fronteira_comando
async def _sync_colecao(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    *,
    nome: str,
    colecao_bruta: list[Faixa],
    chave_estado: str,
    rotulo: str,
    contexto: str,
    capa_url: str = "",
    lista_completa: bool = True,
) -> int:
    """Espelha a coleção da conta na pasta dela, igual aos irmãos.

    Diff nominal antes de agir: a baixar e a remover com
    ``[03/16] Título - Artista 🅴`` (posição real, sem caminho,
    sem ``[+]``), já sincronizadas contadas. Confirmação no
    terminal salvo ``-y``/``--force``/``--atalho``/``--every``/
    ``--dry-run`` (script/cron/Atalho nunca travam em prompt).
    Órfã com ``DEEZER_ID`` fora da conta vai p/ ``_removidas/``
    (com ``.lrc``/``.ttml``), só depois de todos os downloads
    darem certo; arquivo sem ID nunca é removido e conta como
    sincronizado quando reconhecido por ISRC ou título+artista.
    ``--download-new``/``--download-missing`` filtram o a baixar;
    repetir sem mudança é idempotente (diff zero, sem prompt).
    """
    from deezer_dl.cli import colecoes as col
    from deezer_dl.ui import retroativos as _retro

    # ID repetido na coleção conta uma vez p/ download/diff; a
    # posição real é a da primeira ocorrência.
    colecao: list[Faixa] = []
    vistos: set[str] = set()
    for faixa in colecao_bruta:
        if faixa.id and faixa.id in vistos:
            continue
        vistos.add(faixa.id)
        colecao.append(faixa)
    for posicao, faixa in enumerate(colecao, 1):
        faixa.numero = posicao
        faixa.total_faixas = len(colecao)
    _pid = contexto.split(":", 2)[1] if contexto.startswith("playlist-id:") else ""
    plano_vazio = await em_fio(
        planejar_playlist, settings, cliente, nome, [], colecao_completa=colecao, playlist_id=_pid
    )
    pasta = plano_vazio.pasta
    from deezer_dl.downloads.downloader import _reutilizavel

    locais = await chamar(col.escanear_pasta_async, pasta)
    # Diff lê tags/disco via _reutilizavel: corpo em fio.
    diff = await em_fio(
        col.diff_sync, colecao, locais, satisfaz=lambda caminho: _reutilizavel(settings, caminho)
    )
    estado_sync = await em_fio(_ler_estado_sync, args)
    anteriores = estado_sync.get(chave_estado, [])
    # Pasta homônima de outra coleção nunca é mexida; pasta legada
    # sem dono comprovado preserva órfãs na 1ª sync (adota e grava
    # a associação; da 2ª em diante move). Lista truncada idem.
    dono = await em_fio(_dono_pasta_sync, pasta, args)
    colisao = bool(dono and dono != chave_estado)
    dono_desconhecido = bool(not dono and locais and diff.orfas and chave_estado not in estado_sync)
    orfas_bloqueadas = bool(diff.orfas and (colisao or dono_desconhecido or not lista_completa))
    motivo_orfas = (
        "pasta de outra coleção homônima"
        if colisao
        else "pasta sem dono comprovado (1ª sync preserva)"
        if dono_desconhecido
        else "lista da conta pode estar truncada"
        if not lista_completa
        else ""
    )
    orfas_a_mover = [] if orfas_bloqueadas else list(diff.orfas)
    removidos_conta = [i for i in anteriores if i not in vistos]
    quer_new = bool(getattr(args, "download_new", False))
    quer_missing = bool(getattr(args, "download_missing", False))
    # Blacklist só tira do download: faixa ignorada continua na
    # coleção (arquivo local dela nunca vira órfã).
    selecionadas = await _filtrar_blacklist_async(args, settings, list(diff.a_baixar))
    filtradas_blacklist = len(diff.a_baixar) - len(selecionadas)
    if quer_new and not quer_missing:
        selecionadas = [f for f in selecionadas if f.id not in anteriores]
    atalho = _eh_atalho(args)
    dry_run = bool(getattr(args, "dry_run", False))
    if not atalho:
        _resolver_ui_layout(args, settings)
        ap = _apresentacao(settings)
        pares: list[tuple[str, Any]] = [
            ("Coleção", nome),
            ("Faixas", len(colecao)),
            ("Pasta", destino_curto(pasta)),
            ("A baixar", len(selecionadas)),
            ("A remover", f"{len(orfas_a_mover)} p/ {col.PASTA_REMOVIDAS}/"),
            ("Já sincronizadas", len(diff.sincronizadas)),
        ]
        if quer_new or quer_missing:
            escopo = (
                "novos + faltantes (união = tudo que falta)"
                if quer_new and quer_missing
                else "só novos desde a última sync"
                if quer_new
                else "só faltantes na pasta"
            )
            pares.append(("Escopo", escopo))
        if quer_new:
            pares.append(("Novos desde a última sync", sum(1 for f in colecao if f.id not in anteriores)))
        if removidos_conta:
            pares.append(("Removidos da conta", len(removidos_conta)))
        if diff.sem_id:
            pares.append(("Sem DEEZER_ID (nunca removidos)", len(diff.sem_id)))
        if diff.reconhecidas:
            pares.append(("Reconhecidos sem ID", len(diff.reconhecidas)))
        if orfas_bloqueadas:
            pares.append(("Órfãs preservadas", f"{len(diff.orfas)} ({motivo_orfas})"))
        blocos: list[Any] = [ap.painel("SINCRONIZAÇÃO", pares=pares)]
        if selecionadas:
            blocos.append(ap.titulo_secao("Faixas a baixar"))
            blocos.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [
                        (
                            col.nome_faixa(f.titulo, f.artista, f.explicita),
                            "info",
                            [("Resultado", "baixar")],
                        )
                        for f in selecionadas
                    ],
                    total_verificados=len(colecao),
                    indices=[f.numero or 0 for f in selecionadas],
                )
            )
        if diff.orfas:
            titulo_orfas = (
                "Órfãs preservadas (sem mover)"
                if orfas_bloqueadas
                else f"Órfãs a remover (p/ {col.PASTA_REMOVIDAS}/, sem apagar)"
            )
            blocos.append(ap.titulo_secao(titulo_orfas))
            blocos.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [
                        (
                            orfa.nome(),
                            "atencao",
                            [
                                (
                                    "Resultado",
                                    "preservada: " + motivo_orfas
                                    if orfas_bloqueadas
                                    else f"mover p/ {col.PASTA_REMOVIDAS}/",
                                )
                            ],
                        )
                        for orfa in diff.orfas
                    ],
                    total_verificados=len(diff.orfas),
                )
            )
        _retro.emitir(*blocos)
    if dry_run:
        if not atalho:
            _linha(f"{rotulo}: prévia (--dry-run); nada baixado, movido ou gravado")
        else:
            atalho_mod.registrar_aviso(nome, "prévia: nada baixado ou movido")
        return 0
    if colisao:
        # Baixar misturaria as coleções e sobrescreveria M3U/sentinela
        # da outra: recusa concisa, nada mexido.
        if atalho:
            atalho_mod.registrar_aviso(nome, "pasta de outra coleção homônima; nada mexido")
        else:
            print(
                f"{rotulo}: pasta já é de outra coleção homônima; nada baixado ou movido",
                file=sys.stderr,
            )
        return 1
    # Mudança sem confirmação não executa: -y/--force valem em
    # qualquer superfície (script/cron/Atalho/--every); sem eles,
    # terminal pergunta e sem terminal recusa nomeando a flag.
    # Diff zero não pede nada (idempotente).
    if (selecionadas or orfas_a_mover) and not (getattr(args, "yes", False) or getattr(args, "force", False)):
        if not _terminal_interativo() or atalho:
            mensagem = (
                f"{rotulo}: há mudança a aplicar ({len(selecionadas)} a baixar, "
                f"{len(orfas_a_mover)} órfã(s) a mover); sem terminal/Atalho "
                "confirme com -y/--force"
            )
            if atalho:
                atalho_mod.registrar_aviso(nome, "confirme com -y/--force p/ sincronizar")
            else:
                _aviso(mensagem, erro=True)
            return 1
        try:
            resposta = (
                (await perguntar(_prompt_texto("Prosseguir com a sincronização? [s/N]"))).strip().lower()
            )
        except (EOFError, KeyboardInterrupt):
            resposta = ""
        if resposta not in ("s", "sim", "y", "yes"):
            _linha(f"{rotulo}: sincronização cancelada; nada baixado ou movido")
            return 0
        args.yes = True  # --every não repergunta a cada rodada
    codigo = 0
    if selecionadas:
        plano = await em_fio(
            planejar_playlist,
            settings,
            cliente,
            nome,
            selecionadas,
            colecao_completa=colecao,
            playlist_id=_pid,
        )
        plano.pasta = pasta  # pasta resolvida uma vez na sync
        plano.caminhos_colecao = {
            faixa_id: os.path.relpath(caminho, pasta) for faixa_id, caminho in diff.reconhecidas.items()
        }
        codigo = await chamar(
            _executar_plano,
            args,
            settings,
            cliente,
            plano,
            titulo=nome,
            subtitulo=f"{len(colecao)} faixa(s)",
            capa_url=capa_url,
            playlist=True,
            contexto=contexto,
            forcar_download=False,
        )
        if plano.pasta != pasta:
            # Fecho removeu o [INCOMPLETE]: órfãs/reconhecidas e o
            # estado do sync acompanham a pasta final, senão a
            # remoção usa o caminho antigo, não move nada e recria
            # a marcada (review devin PR #102).
            def _remap(caminho: str, _antes: str = pasta, _depois: str = plano.pasta) -> str:
                relativo = os.path.relpath(caminho, _antes)
                if relativo == ".." or relativo.startswith(".." + os.sep):
                    return caminho
                return os.path.join(_depois, relativo)

            for orfa in orfas_a_mover:
                orfa.caminho = _remap(orfa.caminho)
            diff.reconhecidas = {faixa_id: _remap(caminho) for faixa_id, caminho in diff.reconhecidas.items()}
            pasta = plano.pasta
    removidas = 0
    if orfas_bloqueadas and codigo == 0:
        if atalho:
            atalho_mod.registrar_aviso(nome, f"órfãs preservadas: {motivo_orfas}")
        else:
            _linha(f"{rotulo}: órfãs preservadas ({motivo_orfas})")
    if orfas_a_mover and codigo != 0:
        if atalho:
            atalho_mod.registrar_aviso(nome, "remoções canceladas: download incompleto")
        else:
            _linha(f"{rotulo}: remoções canceladas (download incompleto); órfãs intactas")
    elif orfas_a_mover:
        ocupados = await em_fio(col.ocupados_removidas, pasta)
        for orfa in orfas_a_mover:
            if await chamar(col.mover_orfa_async, pasta, orfa.caminho, ocupados):
                removidas += 1
                if atalho:
                    atalho_mod.registrar_aviso(orfa.nome(), f"movida p/ {col.PASTA_REMOVIDAS}/")
            else:
                codigo = 1
                if atalho:
                    atalho_mod.registrar_aviso(orfa.nome(), "falha ao mover órfã")
                else:
                    print(f"[!] {rotulo}: falha ao mover órfã {orfa.nome()}", file=sys.stderr)
        await chamar(col.limpar_pastas_vazias_async, pasta)
    if not selecionadas or removidas:
        # M3U/sentinela reconciliam com a coleção final (órfã fora,
        # reconhecida dentro), mesmo sem lote novo. A reconciliação
        # pode remover o [INCOMPLETE]: a pasta final volta p/ o
        # estado do sync não apontar p/ a marcada que sumiu.
        pasta = await em_fio(
            _reconciliar_colecao_sync,
            args,
            settings,
            cliente,
            nome,
            colecao,
            contexto,
            reconhecidas=diff.reconhecidas,
            pasta=pasta,
        )
    if codigo == 0:
        await em_fio(_gravar_estado_sync, args, chave_estado, [f.id for f in colecao], pasta)
        if not selecionadas and not orfas_a_mover:
            if atalho:
                atalho_mod.registrar_aviso(nome, "já sincronizada")
            else:
                _linha(f"{rotulo}: já sincronizada ({len(diff.sincronizadas)} faixa(s))")
        elif removidas and not atalho:
            _linha(f"{rotulo}: {removidas} órfã(s) movida(s) p/ {col.PASTA_REMOVIDAS}/")
    if codigo == 0 and filtradas_blacklist and not selecionadas and not removidas:
        return 3
    return codigo


@fronteira_comando
async def _repetir_every(args: argparse.Namespace, rotulo: str, executar: Callable[[], Any]) -> int:
    """``--every MIN`` honrado: repete até Ctrl+C (130 no main).

    Espera com ``asyncio.sleep`` (cancelável, laço livre); a rodada
    pode ser síncrona (teste) ou corrotina (comando dual).
    """
    minutos = getattr(args, "every", None)
    codigo = await chamar(executar)
    if not minutos or getattr(args, "dry_run", False):
        # Prévia é uma varredura só: repetir --dry-run p/ sempre
        # não mostra nada novo e prende o terminal.
        return codigo
    _linha(f"{rotulo}: repetindo a cada {minutos} min (Ctrl+C para parar)")
    while True:
        await asyncio.sleep(max(1, int(minutos)) * 60)
        # Rodada nova busca catálogo novo: cache da rodada anterior
        # escondia faixa adicionada/removida da playlist (devin).
        args._cache_catalogo = {}
        codigo = await chamar(executar)


def _reconciliar_colecao_sync(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    cliente: ClienteDeezer,
    nome: str,
    colecao: list[Faixa],
    contexto: str,
    reconhecidas: dict[str, str] | None = None,
    pasta: str = "",
) -> str:
    """Sync sem lote: M3U/sentinela ainda reconciliam com a coleção.

    Faixa que saiu da playlist/favoritos perde a pendência e sai do
    M3U mesmo quando nada novo foi baixado; dry-run não grava nada.
    Devolve a pasta final (o fecho pode remover o [INCOMPLETE]).
    """
    if getattr(args, "dry_run", False):
        return pasta
    _pid = contexto.split(":", 2)[1] if contexto.startswith("playlist-id:") else ""
    plano = planejar_playlist(settings, cliente, nome, [], colecao_completa=colecao, playlist_id=_pid)
    if pasta:
        plano.pasta = pasta  # mesma pasta resolvida na sync
    plano.caminhos_colecao = {
        faixa_id: os.path.relpath(caminho, plano.pasta) for faixa_id, caminho in (reconhecidas or {}).items()
    }
    gravar_capa_e_sentinela(
        settings,
        plano,
        [],
        None,
        sentinela=not getattr(args, "no_sentinel", False),
        contexto=contexto,
        # Sem lote novo, o modo das pendências é o da sentinela:
        # preview=False da rodada trocava prévia por completo no
        # retry (devin PR #7).
        preview=None,
    )
    if not getattr(args, "no_m3u", False) and not settings.no_m3u:
        _gravar_m3u(plano, [], settings)
    return plano.pasta


@fronteira_comando
async def _sync_favoritos_uma_vez(args: argparse.Namespace) -> int:
    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    cliente = await em_fio(_cliente, args, settings)
    # Sync decide remoção pela lista: pede a completa (gateway já
    # aceita 100 mil), não o teto de exibição de 1.000. Se vier
    # exatamente o teto, pode estar truncada e órfã não move.
    limite_favoritos = 100000
    faixas = await chamar_metodo_async(cliente, "favoritos_faixas", limite_favoritos)
    # Vazio também espelha: órfã local move p/ _removidas/ com a
    # mesma confirmação/proteções de qualquer sync.
    return await chamar(
        _sync_colecao,
        args,
        settings,
        cliente,
        nome="Favoritos",
        colecao_bruta=faixas,
        chave_estado="favoritos",
        rotulo="sync-favorites",
        contexto="playlist-id:favoritos:Favoritos",
        lista_completa=len(faixas) < limite_favoritos,
    )


@fronteira_comando
async def _cmd_favoritos(args: argparse.Namespace) -> int:
    return await chamar(_repetir_every, args, "Favoritos", lambda: _sync_favoritos_uma_vez(args))


@fronteira_comando
async def _sync_playlist_uma_vez(args: argparse.Namespace) -> int:
    if not getattr(args, "alvo", ""):
        raise DeezerUltraError("uso: dzdl sync-playlist <url da playlist>")
    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    cliente = await em_fio(_cliente, args, settings)
    ref = await resolver_referencia_async(args.alvo, proxy=settings.proxy)
    if ref.tipo != "playlist":
        raise DeezerUltraError(f"sync-playlist pede URL de playlist (veio {ref.tipo or 'id sem tipo'})")
    # Sync sempre consulta a playlist atual, nunca o cache de
    # planejamento (rodada --every precisa ver mudança na conta).
    playlist = await chamar_metodo_async(cliente, "playlist", ref.id)
    # Vazia também espelha, com confirmação/proteções do sync.
    return await chamar(
        _sync_colecao,
        args,
        settings,
        cliente,
        nome=playlist.titulo,
        colecao_bruta=playlist.faixas,
        chave_estado=f"playlist:{playlist.id}",
        rotulo="sync-playlist",
        contexto=f"playlist-id:{playlist.id}:{playlist.titulo}",
        capa_url=playlist.capa_url,
    )


@fronteira_comando
async def _cmd_sync_playlist(args: argparse.Namespace) -> int:
    return await chamar(_repetir_every, args, "Playlist", lambda: _sync_playlist_uma_vez(args))


@fronteira_comando
async def _cmd_watch(args: argparse.Namespace) -> int:
    """Observa a pasta e completa letras de áudios novos/alterados.

    Varre a pasta (``alvo`` ou a de download), processa quem está
    sem letra e, sem ``--uma-vez``, continua observando mudanças
    (mtime/tamanho) a cada ``--intervalo`` segundos ou ``--every``
    minutos. Falha volta em varredura seguinte com backoff (teto),
    exceção de um arquivo não derruba a observação, cada rodada
    grava lote de undo e ``--undo`` desfaz o último. Ctrl+C 130.
    """
    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    pasta = os.path.abspath(os.path.expanduser(getattr(args, "alvo", "") or settings.directory))
    if not os.path.isdir(pasta):
        raise DeezerUltraError(f"watch: pasta não encontrada: {pasta}")
    if getattr(args, "undo", False):
        return await em_fio(_desfazer_retroativo, args, pasta, "lyrics", settings)
    _validar_provedores_letra(settings)
    intervalo = float(getattr(args, "intervalo", 5.0) or 5.0)
    if getattr(args, "every", None):
        intervalo = max(1, int(args.every)) * 60.0
    trabalhadores = getattr(args, "max_workers", None) or settings.max_workers
    dry_watch = bool(getattr(args, "dry_run", False))
    quer_json_watch = bool(getattr(args, "json", False))
    limite_watch = getattr(args, "limit", None)
    continuo = not getattr(args, "uma_vez", False) and not dry_watch
    if continuo and not (getattr(args, "yes", False) or getattr(args, "force", False)):
        if not _terminal_interativo():
            _aviso(
                "watch: observação contínua grava letras; sem terminal confirme com -y/--force "
                "(ou use --uma-vez/--dry-run)",
                erro=True,
            )
            return 1
        try:
            resposta = (
                (await perguntar(_prompt_texto(f"Observar {destino_curto(pasta)} e gravar letras? [s/N]")))
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            resposta = ""
        if resposta not in ("s", "sim", "y", "yes"):
            _linha("Watch: cancelado; nada gravado")
            return 0
    if settings.lyrics_auto_translation and not dry_watch and not quer_json_watch:
        _aviso(
            "Letras: tradução automática ligada; linhas da letra podem ser enviadas "
            "ao Google Tradutor (desligue com --no-lyrics-auto-translation)."
        )
    vistos: dict[str, tuple[float, int]] = {}
    tentativas: dict[str, int] = {}
    proxima_tentativa: dict[str, float] = {}
    codigo_watch = 0
    primeira = True
    while True:
        todos_watch, erros_varredura_watch = await em_fio(listar_audio_com_erros, pasta)

        def _assinaturas(
            caminhos: list[str] = todos_watch,
        ) -> dict[str, tuple[float, int]]:
            atuais_local: dict[str, tuple[float, int]] = {}
            for caminho in caminhos:
                try:
                    info = os.stat(caminho)
                except OSError:
                    continue
                atuais_local[caminho] = (info.st_mtime, info.st_size)
            return atuais_local

        atuais = await em_fio(_assinaturas)
        agora = time.monotonic()
        candidatos = [
            caminho
            for caminho, assinatura in atuais.items()
            if primeira
            or vistos.get(caminho) != assinatura
            or (tentativas.get(caminho, 0) > 0 and proxima_tentativa.get(caminho, 0.0) <= agora)
        ]
        # Não marca visto antes de processar: falha transitória
        # volta (backoff), sucesso/existente marca.
        alvos = candidatos[:limite_watch] if limite_watch is not None else candidatos
        pendentes_watch = len(candidatos) - len(alvos)
        resultados: list[tuple[str, str, str]] = []
        undo_watch = 0
        if alvos:
            snapshot_watch = {}
            fechar_watch = None
            if not dry_watch:
                from deezer_dl.biblioteca import desfazer as _desfazer_watch

                snapshot_watch = await em_fio(_desfazer_watch.snapshot_arquivos, alvos)
                fechar_watch = await em_fio(
                    _desfazer_watch.registrar_fechamento,
                    _diario_undo(args, "lyrics"),
                    pasta,
                    snapshot_watch,
                )
            resultados = await _paralelo_limite_async(
                alvos,
                lambda caminho: (
                    caminho,
                    *_processar_letra_arquivo(
                        args,
                        settings,
                        caminho,
                        force=bool(getattr(args, "force", False)),
                        dry_run=dry_watch,
                    ),
                ),
                trabalhadores,
            )
            if fechar_watch is not None:
                # Parcial também gravou: entra no diário p/ --undo (devin #45).
                undo_watch = await em_fio(
                    fechar_watch,
                    apenas={c for c, estado, _f in resultados if estado in ("gravada", "parcial")},
                )
            posicoes_watch = {c: i + 1 for i, c in enumerate(todos_watch)}
            largura_watch = max(2, len(str(len(todos_watch) or 1)))
            for caminho, estado, fonte in resultados:
                if estado in ("gravada", "existente", "dry-run"):
                    vistos[caminho] = atuais[caminho]
                    tentativas.pop(caminho, None)
                    proxima_tentativa.pop(caminho, None)
                else:
                    # Backoff com teto: 1, 2, 4... varreduras, máx. 16.
                    tentativas[caminho] = tentativas.get(caminho, 0) + 1
                    espera = intervalo * min(16, 2 ** (tentativas[caminho] - 1))
                    proxima_tentativa[caminho] = time.monotonic() + espera
                    vistos[caminho] = atuais[caminho]
                if not quer_json_watch:
                    # Gravada/existente: mesmo rótulo do qobuz
                    # (``BILINGUAL · sincronizadas · via X``), não a
                    # origem longa do COMMENT nem só o provedor.
                    detalhe = (
                        await em_fio(
                            _meta_letra_arquivo, terminal(settings.accent_color), settings, caminho, fonte
                        )
                        or _meta_letra_retroativa(terminal(settings.accent_color), settings, fonte)
                        or fonte
                        if estado in ("gravada", "existente")
                        else fonte
                    )
                    _linha(
                        f"[{posicoes_watch.get(caminho, 1):0{largura_watch}d}/"
                        f"{len(todos_watch):0{largura_watch}d}] "
                        f"{_nome_musica_artista(caminho)} — {estado}" + (f" ({detalhe})" if detalhe else "")
                    )
            if any(estado not in ("gravada", "existente", "dry-run") for _c, estado, _f in resultados):
                codigo_watch = 1
            gravadas = sum(1 for _c, estado, _f in resultados if estado == "gravada")
            if quer_json_watch:
                print(
                    json.dumps(
                        {
                            "arquivos": [{"caminho": c, "estado": e, "fonte": f} for c, e, f in resultados],
                            "gravadas": gravadas,
                            "total_arquivos": len(todos_watch),
                            "examinados": len(alvos),
                            "pendentes": pendentes_watch,
                            "limite": limite_watch,
                            "truncado": bool(pendentes_watch),
                            "erros_varredura": erros_varredura_watch,
                            "dry_run": dry_watch,
                            "undo_arquivos": undo_watch,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                _linha(
                    f"Watch: {len(alvos)} arquivo(s) conferido(s) de {len(todos_watch)}, "
                    f"{gravadas} letra(s) gravada(s)"
                    + (f", {pendentes_watch} pendente(s) p/ próxima varredura" if pendentes_watch else "")
                    + f" em {destino_curto(pasta)}"
                )
                if undo_watch:
                    _linha(f"Para desfazer: {_comando_undo(args, pasta, 'lyrics')}")
        elif quer_json_watch:
            print(
                json.dumps(
                    {
                        "arquivos": [],
                        "gravadas": 0,
                        "total_arquivos": len(todos_watch),
                        "examinados": 0,
                        "pendentes": 0,
                        "limite": limite_watch,
                        "truncado": False,
                        "erros_varredura": erros_varredura_watch,
                        "dry_run": dry_watch,
                        "undo_arquivos": 0,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        if erros_varredura_watch:
            codigo_watch = 1
            if not quer_json_watch:
                for erro_varredura in erros_varredura_watch:
                    _aviso(f"Watch: {erro_varredura}", erro=True)
        primeira = False
        if getattr(args, "uma_vez", False) or dry_watch:
            return codigo_watch
        _linha(f"Watch: observando {destino_curto(pasta)} a cada {intervalo:g}s (Ctrl+C para parar)")
        await asyncio.sleep(max(0.1, intervalo))


@fronteira_comando
async def _filtrar_importacao(
    cliente: ClienteDeezer, settings: settings_mod.Settings, faixas: list[Faixa]
) -> tuple[list[Faixa], int]:
    """Filtros do perfil na importação, igual ao ``dl`` de faixa.

    ``albums_only`` recusa faixa avulsa; data/gravadora cortam com
    enriquecimento quando a faixa casada não traz o dado (sem prova,
    fora do filtro). Devolve (mantidas, cortadas) — nunca ignora a
    preferência em silêncio (review devin PR #21).
    """
    if settings.albums_only:
        return [], len(faixas)
    if settings.since_date or settings.before_date:
        sem_data = [f for f in faixas if not f.data and not f.ano]
        if sem_data:

            def _enriquecer_data(faixa: Faixa) -> Faixa:
                try:
                    completa = cliente.faixa(faixa.id)
                    faixa.data, faixa.ano = completa.data, completa.ano
                except Exception:
                    pass
                return faixa

            await _paralelo_limite_async(sem_data, _enriquecer_data, settings.max_workers)
        mantidas = [f for f in faixas if _data_no_intervalo(f.data, f.ano, settings)]
    else:
        mantidas = list(faixas)
    if settings.filter_label:
        sem_gravadora = [f for f in mantidas if not f.gravadora and f.album_id]
        if sem_gravadora:

            def _enriquecer_gravadora(faixa: Faixa) -> Faixa:
                try:
                    faixa.gravadora = cliente.album_info(faixa.album_id).gravadora
                except Exception:
                    pass
                return faixa

            await _paralelo_limite_async(sem_gravadora, _enriquecer_gravadora, settings.max_workers)
        mantidas = [f for f in mantidas if _gravadora_confere(f.gravadora, settings)]
    return mantidas, len(faixas) - len(mantidas)


@fronteira_comando
async def _cmd_import_playlist(args: argparse.Namespace) -> int:
    """Importa TXT/CSV/JSON/manifesto v1 p/ a pasta da playlist.

    Matching igual aos irmãos: ID do Deezer direto, ISRC exato,
    depois fuzzy ``artista título`` (75% aceita, 60-75% pergunta no
    terminal ou aceita com ``--auto``, abaixo pula). Menu no
    terminal ([1] baixar p/ a pasta, [0] cancelar) salvo
    ``--auto``/``--force``/``--atalho``/sem TTY; ``--dry-run`` só
    mostra o matching. ``--name`` nomeia a pasta da playlist.
    Criar a playlist na conta Deezer não tem rota verificada neste
    cliente (só lê conta), então o destino é a pasta local + M3U,
    como a opção 1 do qobuz/tidal.
    """
    from deezer_dl.cli import colecoes as col
    from deezer_dl.ui import retroativos as _retro

    caminho = os.path.expanduser(args.arquivo)
    leitura = await chamar(col.ler_playlist_import_async, caminho)
    nome = (getattr(args, "name", "") or "").strip() or leitura.nome
    settings = await em_fio(_settings, args)
    _aplicar_flags(args, settings)
    cliente = await em_fio(_cliente, args, settings)
    atalho = _eh_atalho(args)
    dry_run = bool(getattr(args, "dry_run", False))
    auto = bool(getattr(args, "auto", False))
    plano_previa = await em_fio(planejar_playlist, settings, cliente, nome, [], colecao_completa=[])
    if not atalho:
        _resolver_ui_layout(args, settings)
        ap = _apresentacao(settings)
        linhas_menu: list[str] = []
        if not dry_run and not auto and not getattr(args, "force", False) and _terminal_interativo():
            linhas_menu = [
                "O que deseja fazer?",
                "[1] Baixar faixas (matching no Deezer → pasta da playlist)",
                "[0] Cancelar",
                "Conta Deezer: sem rota verificada p/ criar playlist; destino é a pasta local.",
            ]
        _retro.emitir(
            ap.painel(
                "IMPORTAR PLAYLIST",
                pares=[
                    ("Playlist", nome),
                    ("Origem", leitura.origem),
                    ("Faixas", len(leitura.entradas)),
                    ("Pasta", destino_curto(plano_previa.pasta)),
                ],
                linhas=linhas_menu,
            )
        )
        if linhas_menu:
            while True:
                try:
                    escolha = (await perguntar("Escolha (0-1): ")).strip()
                except (EOFError, KeyboardInterrupt):
                    escolha = "0"
                if escolha in ("0", "1"):
                    break
                print("[!] escolha entre 0 e 1", file=sys.stderr)
            if escolha == "0":
                _linha("import-playlist: cancelado; nada baixado")
                return 0
    # Matching em paralelo limitado (rede síncrona em fio), ordem
    # da origem preservada; dúvida pergunta depois, na ordem.
    matches = await mapa_limitado(
        list(enumerate(leitura.entradas, 1)),
        lambda par: chamar(col.casar_entrada_async, cliente, par[1], par[0]),
        settings.max_workers,
    )
    for posicao, entrada in enumerate(leitura.entradas, 1):
        match = matches[posicao - 1]
        if match.via == "duvida":
            if auto:
                match.via = "fuzzy"
            elif not dry_run and not atalho and not getattr(args, "force", False) and _terminal_interativo():
                print(
                    f"{col.indice_texto(posicao, len(leitura.entradas))} "
                    f"Dúvida ({match.score * 100:.0f}%): {entrada.nome()} → {match.nome_resultado()}"
                )
                try:
                    resposta = (await perguntar("Baixar esta faixa mesmo assim? [s/N]: ")).strip().lower()
                except (EOFError, KeyboardInterrupt):
                    resposta = ""
                match.via = "fuzzy" if resposta in ("s", "sim", "y", "yes") else "sem-match"
                if match.via == "sem-match":
                    match.resultado = None
            else:
                # Sem terminal/Atalho/dry-run: dúvida não baixa em
                # silêncio; --auto é quem aceita 60-75%.
                match.via = "duvida"
    casadas = [m for m in matches if m.casada and m.via != "duvida"]
    duvidas = [m for m in matches if m.via == "duvida"]
    sem_match = [m for m in matches if not m.casada]
    if not atalho:
        ap = _apresentacao(settings)
        blocos: list[Any] = []
        for match in matches:
            if match.casada and match.via != "duvida":
                detalhe = {"id": "ID direto", "isrc": "ISRC exato"}.get(
                    match.via, f"fuzzy {match.score * 100:.0f}%"
                )
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [(match.nome_resultado(), "alterado", [("Resultado", detalhe)])],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
            elif match.via == "duvida":
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                match.entrada.nome(),
                                "atencao",
                                [
                                    (
                                        "Resultado",
                                        f"dúvida {match.score * 100:.0f}%: {match.nome_resultado()} "
                                        "(--auto aceita)",
                                    )
                                ],
                            )
                        ],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
            else:
                motivo = match.erro or f"sem correspondência (melhor {match.score * 100:.0f}%)"
                blocos.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [(match.entrada.nome(), "erro", [("Resultado", motivo)])],
                        total_verificados=len(matches),
                        indices=[match.posicao],
                    )
                )
        blocos.append(
            ap.painel(
                "PRÉVIA DA IMPORTAÇÃO" if dry_run else "MATCHING",
                pares=[
                    ("Playlist", nome),
                    ("Encontradas", f"{len(casadas)} de {len(matches)}"),
                    ("Dúvidas 60-75%", len(duvidas)),
                    ("Sem correspondência", len(sem_match)),
                ],
                linhas=["Prévia: nada baixado nem gravado."] if dry_run else [],
            )
        )
        _retro.emitir(*blocos)
    if dry_run:
        # Prévia honesta: blacklist/filtros do perfil entram na
        # conta e dúvida/sem-match não viram sucesso.
        def _faixa_previa(match: col.MatchImport) -> Faixa | None:
            if match.faixa is not None:
                return match.faixa
            try:
                return cliente.faixa(match.deezer_id())
            except Exception:
                return None

        buscadas_previa = await _paralelo_limite_async(casadas, _faixa_previa, settings.max_workers)
        faixas_previa = [f for f in buscadas_previa if f is not None]
        indisponiveis_previa = len(buscadas_previa) - len(faixas_previa)
        mantidas_previa = await _filtrar_blacklist_async(args, settings, faixas_previa)
        mantidas_previa, _cortadas = await chamar(_filtrar_importacao, cliente, settings, mantidas_previa)
        filtradas_previa = len(faixas_previa) - len(mantidas_previa)
        mantidas_total = len(mantidas_previa) + indisponiveis_previa
        if filtradas_previa:
            _linha(f"import-playlist: {filtradas_previa} casada(s) fora por filtro/blacklist")
        if duvidas or sem_match:
            return 1
        if casadas and not mantidas_total:
            return 3
        return 0 if mantidas_total else 1
    if atalho:
        # No Atalho não há lista/painel: dúvida e sem-match entram
        # nomeados no resumo total, sem inflar as contagens.
        for match in duvidas:
            atalho_mod.registrar_aviso(
                match.entrada.nome(),
                f"dúvida {match.score * 100:.0f}% não baixada (--auto aceita)",
            )
        for match in sem_match:
            atalho_mod.registrar_aviso(match.entrada.nome(), match.erro or "sem correspondência")
    if not casadas:
        if atalho and not (duvidas or sem_match):
            atalho_mod.registrar_aviso(nome, "nenhuma faixa encontrada no Deezer")
        return 1

    # Faixas completas em paralelo; posição/total são os da origem
    # ([03/16] real), mesmo quando alguma entrada não casou.
    def _faixa_import(match: col.MatchImport) -> Faixa | Exception:
        if match.faixa is not None:
            return match.faixa
        try:
            return cliente.faixa(match.deezer_id())
        except Exception as exc:
            return exc

    buscadas = await _paralelo_limite_async(casadas, _faixa_import, settings.max_workers)
    faixas: list[Faixa] = []
    ids_vistos: set[str] = set()
    codigos_import: list[int] = []
    for match, buscada in zip(casadas, buscadas, strict=True):
        if isinstance(buscada, Exception):
            codigos_import.append(1)
            if atalho:
                atalho_mod.registrar_aviso(match.nome_resultado(), f"falha: {buscada}")
            else:
                print(f"[!] {match.nome_resultado()}: {buscada}", file=sys.stderr)
            continue
        if buscada.id in ids_vistos:
            continue  # duplicada na origem: baixa uma vez, na 1ª posição
        ids_vistos.add(buscada.id)
        buscada.numero = match.posicao
        buscada.total_faixas = len(matches)
        # Origem de coleção gravada na tag: importação concluída
        # sem sentinela não perde a numeração no retag (devin #41).
        buscada.playlist_id = f"import:{nome}"
        buscada.playlist_titulo = nome
        faixas.append(buscada)
    if not faixas:
        return 1
    faixas, cortadas_filtro = await chamar(_filtrar_importacao, cliente, settings, faixas)
    if cortadas_filtro:
        motivo_filtro = (
            "albums_only ligado: faixa avulsa recusada"
            if settings.albums_only
            else "fora dos filtros de data/gravadora do perfil"
        )
        if atalho:
            atalho_mod.registrar_aviso(nome, f"{cortadas_filtro} faixa(s) {motivo_filtro}")
        else:
            _linha(f"import-playlist: {cortadas_filtro} faixa(s) {motivo_filtro}")
        codigos_import.append(3)
    if not faixas:
        return _combinar_codigos(*codigos_import) or 3
    antes_blacklist = len(faixas)
    faixas = await _filtrar_blacklist_async(args, settings, faixas)
    if len(faixas) < antes_blacklist:
        codigos_import.append(3)
    if not faixas:
        if atalho:
            atalho_mod.registrar_aviso(nome, "todas as faixas na blacklist")
        return _combinar_codigos(*codigos_import) or 3
    plano = await em_fio(planejar_playlist, settings, cliente, nome, faixas, colecao_completa=faixas)
    codigos_import.append(
        await chamar(
            _executar_plano,
            args,
            settings,
            cliente,
            plano,
            titulo=nome,
            subtitulo=f"{len(faixas)} de {len(matches)} faixa(s) importada(s)",
            playlist=True,
            contexto=f"playlist:{nome}",
            forcar_download=False,
        )
    )
    if sem_match or duvidas:
        codigos_import.append(1)
    return _combinar_codigos(*codigos_import)


@fronteira_comando
async def _cmd_export_playlist(args: argparse.Namespace) -> int:
    """Manifesto Ultra Playlist v1 (igual qobuz/tidal), só metadados.

    ``--force`` sobrescreve o manifesto atual sem prompt e repetir
    gera os mesmos bytes; ``--force --dry-run`` é só prévia;
    ``--json`` imprime só o manifesto em JSON puro.
    """
    from deezer_dl.cli import colecoes as col

    destino = os.path.expanduser(getattr(args, "output", "") or "")
    if not destino and not getattr(args, "json", False):
        raise DeezerUltraError("uso: dzdl export-playlist <playlist|pasta> -o <arquivo> (ou --json)")
    alvo_local = os.path.expanduser(args.alvo)

    def _estado_alvo_local() -> tuple[bool, bool]:
        return os.path.exists(alvo_local), os.path.isdir(alvo_local)

    existe_alvo, alvo_e_pasta = await em_fio(_estado_alvo_local)
    if existe_alvo and not alvo_e_pasta:
        raise DeezerUltraError("export-playlist: alvo local precisa ser pasta da playlist")
    if alvo_e_pasta:
        pasta = alvo_local
        nome = os.path.basename(os.path.normpath(pasta)) or "Playlist"

        def _arquivada(item: dict[str, object]) -> bool:
            # _removidas/_duplicatas dentro da pasta são arquivo, não
            # coleção atual; apontar direto p/ elas exporta o arquivo.
            if nome in (col.PASTA_REMOVIDAS, "_duplicatas"):
                return False
            relativo = os.path.relpath(str(item.get("caminho") or ""), pasta)
            return any(parte in (col.PASTA_REMOVIDAS, "_duplicatas") for parte in relativo.split(os.sep)[:-1])

        faixas = [
            {
                "title": str(item.get("titulo") or "")
                or os.path.splitext(os.path.basename(str(item.get("caminho") or "")))[0],
                "artist": str(item.get("artista") or ""),
                "album": str(item.get("album") or ""),
                "isrc": str(item.get("isrc") or ""),
            }
            for item in await em_fio(indice_local, pasta)
            if not _arquivada(item)
        ]
    else:
        settings = await em_fio(_settings, args)
        ref = await resolver_referencia_async(args.alvo, proxy=settings.proxy)
        if ref.tipo != "playlist":
            raise DeezerUltraError(
                f"export-playlist pede URL de playlist ou pasta local (veio {ref.tipo or 'id sem tipo'})"
            )
        cliente_export = await em_fio(_cliente, args, settings)
        playlist = await em_fio(cliente_export.playlist, ref.id)
        nome = playlist.titulo
        faixas = [
            {"title": f.titulo, "artist": f.artista, "album": f.album, "isrc": f.isrc}
            for f in playlist.faixas
        ]
    payload = col.manifesto_v1(nome, faixas)
    if not payload["tracks"]:
        raise DeezerUltraError("playlist vazia: nenhum manifesto gravado")
    if getattr(args, "json", False):
        # JSON puro no stdout e nenhum arquivo gravado, mesmo com -o.
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if getattr(args, "dry_run", False):
        _linha(
            f"export-playlist: prévia de '{nome}' ({len(payload['tracks'])} faixa(s)) "
            f"p/ {destino}; nada gravado"
        )
        return 0
    await chamar(col.gravar_manifesto_async, destino, payload, force=bool(getattr(args, "force", False)))
    _linha(f"export-playlist: {len(payload['tracks'])} faixa(s) em {destino}")
    return 0


@fronteira_comando
async def _cmd_hooks(args: argparse.Namespace) -> int:
    """Eventos/hooks configurados, sem executar nada (paridade irmãos).

    Segredo nunca aparece: webhook/ntfy mostram só ligado/desligado
    (o tópico/URL pode carregar token).
    """
    settings = await em_fio(_settings, args)
    _resolver_ui_layout(args, settings)
    cfg, avisos = await em_fio(
        lambda: automacao_mod.carregar(
            settings,
            args,
            segredos_ini=settings_mod.ler_segredos_automacao(_pasta_perfil(args)),
        )
    )
    ap = _apresentacao(settings)
    pares = [
        ("events_file", cfg.eventos_arquivo or "(desligado)"),
        ("on_complete", cfg.on_complete or "(desligado)"),
        ("on_error", cfg.on_error or "(desligado)"),
        ("on_finish", cfg.on_finish or "(desligado)"),
        ("hook_timeout", f"{cfg.timeout_comando:g}s"),
        ("hook_http_timeout", f"{cfg.timeout_http:g}s"),
        ("webhook", "ligado (URL não exibida)" if cfg.webhook_url else "(desligado)"),
        ("webhook_events", ", ".join(cfg.webhook_eventos)),
        ("ntfy", "ligado (tópico não exibido)" if cfg.ntfy else "(desligado)"),
        ("ntfy_events", ", ".join(cfg.ntfy_eventos)),
        ("rescan", ", ".join(cfg.rescan) if cfg.rescan else "(desligado)"),
        ("subsonic_url", settings_mod.redigir_url(cfg.subsonic_url) or "(desligado)"),
        ("plex_url", settings_mod.redigir_url(cfg.plex_url) or "(desligado)"),
        ("jellyfin_url", settings_mod.redigir_url(cfg.jellyfin_url) or "(desligado)"),
        ("blacklist", settings.blacklist),
    ]
    exemplos_hooks = [
        "dzdl config set on_complete 'echo $DEEZER_DL_TITULO >> ~/downloads.log'",
        "dzdl config set events_file ~/deezer-eventos.ndjson",
        "dzdl config set rescan navidrome",
        "# webhook/ntfy: DEEZER_DL_WEBHOOK_URL / DEEZER_DL_NTFY no ambiente (segredo fora do config)",
        "# variáveis: DEEZER_DL_EVENTO, DEEZER_DL_TITULO, DEEZER_DL_ARTISTA, DEEZER_DL_PASTA",
    ]
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "hooks": dict(pares),
                    "avisos": avisos,
                    "exemplos": exemplos_hooks if getattr(args, "exemplos", False) else [],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    from deezer_dl.ui import retroativos as _retro

    blocos_hooks: list = [ap.painel("HOOKS", pares=pares, linhas=avisos)]
    if getattr(args, "exemplos", False):
        blocos_hooks.append(ap.painel("EXEMPLOS", linhas=exemplos_hooks))
    _retro.emitir(
        *blocos_hooks,
        ap.resumo(
            "Resumo",
            [("Hooks", sum(1 for _n, v in pares if v != "(desligado)"), "ligado(s)")],
            conclusao="Hooks exibidos (segredo nunca aparece)",
            comando="dzdl config set on_complete <comando>",
            rotulo_comando="Para configurar",
            sufixo_comando="(idem on_error/on_finish/events_file/rescan)",
        ),
    )
    return 0


@fronteira_comando
async def _cmd_update(args: argparse.Namespace) -> int:
    """Verifica/aplica conforme a origem; --force aplica sem prompt.

    pip: ``pip install -U`` quando há versão nova. Clone/editável:
    ``git pull --ff-only`` com árvore limpa, mesmo sem PyPI (404) ou
    sem versão nova no PyPI -- o clone anda pelo git. ``--check`` só
    verifica (10 se houver nova); ``--dry-run`` é prévia do comando.
    """
    import urllib.error
    import urllib.request

    from deezer_dl.configuracao.origem import comando_atualizacao, origem_instalacao
    from deezer_dl.ui.home import _versao_maior

    origem = await em_fio(origem_instalacao)
    comando = comando_atualizacao(origem)
    aplicar = bool(getattr(args, "yes", False) or getattr(args, "force", False))
    dry = bool(getattr(args, "dry_run", False))
    verificar = bool(getattr(args, "check", False))

    async def _aplicar_clone() -> tuple[int, str]:
        if not origem.raiz:
            raise DeezerUltraError(
                "clone/editável sem raiz identificada: update não roda git no diretório atual; "
                "atualize manualmente na pasta do clone"
            )
        sujo = await executar_subprocesso(["git", "-C", origem.raiz, "status", "--porcelain"], timeout=30)
        if sujo.stdout.decode("utf-8", "replace").strip():
            raise DeezerUltraError("clone com alterações locais: git pull não executado")
        processo = await executar_subprocesso(["git", "-C", origem.raiz, "pull", "--ff-only"], timeout=300)
        saida = processo.stdout.decode("utf-8", "replace") or processo.stderr.decode("utf-8", "replace")
        return processo.returncode, saida.strip()[-300:]

    async def _emitir(ultima: str | None, nova: bool, estado: str, codigo: int, resultado: str) -> int:
        if args.json:
            print(
                json.dumps(
                    {
                        "atual": __version__,
                        "ultima": ultima,
                        "nova": nova,
                        "estado": estado,
                        "origem": origem.modo,
                        "origem_detalhe": origem.detalhe,
                        "comando": comando,
                        "dry_run": dry,
                        "aplicado": bool(resultado) and codigo == 0,
                        "resultado": resultado,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            settings_up = await em_fio(_settings, args)
            ap_up = _apresentacao(settings_up)
            from deezer_dl.ui import retroativos as _retro

            _retro.emitir(
                ap_up.painel(
                    "ATUALIZAÇÃO",
                    pares=[
                        ("Atual", __version__),
                        ("Última", ultima or "desconhecida"),
                        ("Origem", f"{origem.modo}: {origem.detalhe}"),
                        (
                            "Modo",
                            "simulação" if dry else ("aplicando" if aplicar else "só verificação"),
                        ),
                        ("Estado", estado),
                    ],
                ),
                ap_up.resumo(
                    "Resumo",
                    [("Nova versão", "sim" if nova else "não", "")],
                    conclusao=f"Update: atual {__version__}, última {ultima or 'desconhecida'}",
                    status_conclusao="atencao" if nova else "alterado",
                    comando=comando if (nova or origem.editavel_ou_clone) else "",
                    rotulo_comando="Para atualizar",
                ),
            )
            if resultado:
                _linha(resultado)
        if codigo:
            return codigo
        return 10 if (verificar and nova) else 0

    ultima: str | None = ""
    estado = ""

    def _consultar_pypi() -> str:
        with urllib.request.urlopen("https://pypi.org/pypi/deezer-dl-ultra/json", timeout=5) as resposta:
            dados = json.load(resposta)
        return str(dados.get("info", {}).get("version", ""))

    try:
        ultima = await em_fio(_consultar_pypi)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise DeezerUltraError(f"não foi possível verificar atualização: HTTP {exc.code}") from exc
        ultima = None
        estado = "ainda não publicado no PyPI (primeira release pendente)"
    except OSError as exc:
        if not (origem.editavel_ou_clone and aplicar and not dry and not verificar):
            raise DeezerUltraError(f"não foi possível verificar atualização: {exc}") from exc
        ultima = None
        estado = "PyPI inacessível; clone atualiza pelo git"
    nova = bool(ultima) and _versao_maior(str(ultima), __version__)
    if not estado:
        estado = "versão nova disponível" if nova else "já está na última versão"
    codigo_aplicacao = 0
    resultado_aplicacao = ""
    if aplicar and not dry and not verificar:
        if origem.editavel_ou_clone:
            codigo_aplicacao, resultado_aplicacao = await _aplicar_clone()
            estado = "clone atualizado pelo git" if codigo_aplicacao == 0 else "git pull falhou"
        elif nova:
            processo = await executar_subprocesso(
                [sys.executable, "-m", "pip", "install", "-U", "deezer-dl-ultra"],
                timeout=600,
            )
            codigo_aplicacao = processo.returncode
            resultado_aplicacao = (
                processo.stdout.decode("utf-8", "replace") or processo.stderr.decode("utf-8", "replace")
            ).strip()[-300:]
            estado = "atualizado pelo pip" if codigo_aplicacao == 0 else "pip falhou"
        elif ultima is None:
            estado = "ainda não publicado no PyPI; nada p/ aplicar pelo pip"
            return await _emitir(ultima, nova, estado, 1, "")
    return await _emitir(ultima, nova, estado, codigo_aplicacao, resultado_aplicacao)


_ACOES_LIBRARY = (
    "listar",
    "list",
    "resumo",
    "status",
    "missing",
    "history",
    "review",
    "reconcile",
    "artistas",
    "albuns",
    "sem-letra",
    "sem-tags",
    "sem-capa",
    "sem-id",
    "sem-isrc",
    "formatos",
    "generos",
    "anos",
)


def _pasta_local(args: argparse.Namespace, settings: settings_mod.Settings) -> str:
    if getattr(args, "comando", "") == "library":
        argumentos = list(getattr(args, "argumentos", []) or [])
        args.acao_library = "resumo"
        if argumentos and argumentos[0] in _ACOES_LIBRARY:
            # Aliases do qobuz: status=resumo, list=listar.
            acao_bruta = argumentos.pop(0)
            args.acao_library = {"status": "resumo", "list": "listar"}.get(acao_bruta, acao_bruta)
        elif argumentos and not os.path.exists(os.path.expanduser(argumentos[0])):
            raise DeezerUltraError(
                f"ação de library desconhecida: {argumentos[0]!r} (use {'|'.join(_ACOES_LIBRARY)} [pasta])"
            )
        if len(argumentos) > 1:
            raise DeezerUltraError("library aceita uma pasta só (argumentos extras não são ignorados)")
        args.pasta = argumentos[0] if argumentos else ""
    pasta = getattr(args, "pasta", "") or settings.directory
    # Absoluta desde já: diário/checkpoint gravados com caminho
    # relativo quebravam o undo de outro cwd.
    pasta = os.path.abspath(os.path.expanduser(pasta))
    if args.comando == "inspect":
        if not os.path.exists(pasta):
            raise DeezerUltraError(f"Inspect: arquivo ou pasta não encontrado: {destino_curto(pasta)}")
    elif not os.path.isdir(pasta):
        raise DeezerUltraError(
            f"pasta não encontrada: {pasta} (configure com "
            "dzdl config set directory <pasta> ou passe a pasta no comando)"
        )
    return pasta


def _saidas_letra_faltantes(
    settings: settings_mod.Settings, caminho: str, tags_arquivo: dict[str, list[str]]
) -> list[tuple[str, str]]:
    """Saídas (local, formato) pedidas que ainda faltam p/ a faixa.

    Local e formato são independentes: ``.lrc`` existente não impede
    gerar o ``.ttml`` nem a letra embutida que faltam (review devin).
    Embutida reconhece o quadro nativo (USLT no MP3, ©lyr no M4A)
    via ``letra_embutida``, não só a tag simplificada.
    """
    from deezer_dl.biblioteca.local import _primeira, letra_embutida, sidecars_letra

    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    extensoes_presentes = {os.path.splitext(c)[1].casefold() for c in sidecars_letra(caminho)}
    faltantes: list[tuple[str, str]] = []
    for local in locais:
        for formato in formatos:
            if local == "arquivo":
                existe = ("." + formato) in extensoes_presentes
            elif formato == "ttml":
                existe = bool(_primeira(tags_arquivo, "lyrics_ttml"))
            else:
                existe = bool(letra_embutida(caminho))
            if not existe:
                faltantes.append((local, formato))
    return faltantes


def _letra_ja_existe(
    settings: settings_mod.Settings, caminho: str, tags_arquivo: dict[str, list[str]]
) -> bool:
    """Todas as saídas pedidas já preenchidas?"""
    return not _saidas_letra_faltantes(settings, caminho, tags_arquivo)


def _atualizar_slot_comentario(caminho: str, slot: str, origem: str) -> None:
    """Grava só um slot do COMMENT, deduplicado, notas 08 mantidas.

    FLAC/Opus/Ogg (Vorbis), MP3 (quadro COMM) e M4A (átomo ©cmt):
    nota adicional distinta fica, duplicata do gerenciado sai.
    """
    from ultra_core.comentario import mesclar_comentario

    from deezer_dl.tags.escrita import (
        comentarios_sem_duplicata,
        deduplicar_comentario,
        ler_comentario,
        ler_comentarios,
    )

    novo = deduplicar_comentario(mesclar_comentario(ler_comentario(caminho), {slot: origem}))
    comentarios = ler_comentarios(caminho)
    valores_finais = comentarios_sem_duplicata(comentarios or [novo], novo)
    minusculo = caminho.lower()
    if minusculo.endswith((".flac", ".opus", ".ogg")):
        audio: Any
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            audio = FLAC(caminho)
        elif minusculo.endswith(".opus"):
            from mutagen.oggopus import OggOpus

            audio = OggOpus(caminho)
        else:
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(caminho)
        chave = "COMMENT" if "COMMENT" in audio or "DESCRIPTION" not in audio else "DESCRIPTION"
        audio[chave] = valores_finais
        audio.save()
    elif minusculo.endswith(".mp3"):
        from mutagen.id3 import COMM
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        # O mutagen infere tags=None; em runtime é ID3/MP4Tags ou None.
        tags_mp3: ID3 | None = audio_mp3.tags
        if tags_mp3 is None:
            audio_mp3.add_tags()
            tags_mp3 = audio_mp3.tags
        assert tags_mp3 is not None
        quadros = [q for q in tags_mp3.getall("COMM") if q.text]
        quadros.sort(key=lambda q: bool(getattr(q, "desc", "")))
        if quadros:
            alvo = quadros[0]
            extras = [str(v) for v in alvo.text[1:] if str(v) not in (str(alvo.text[0]), novo)]
            alvo.text = [novo, *extras]
            for quadro in quadros[1:]:
                texto_quadro = str(quadro.text[0])
                if texto_quadro == novo or deduplicar_comentario(texto_quadro) == novo:
                    extras_distintos = [
                        str(v)
                        for v in quadro.text[1:]
                        if str(v) not in (texto_quadro, novo) and str(v) not in [str(x) for x in alvo.text]
                    ]
                    if extras_distintos:
                        alvo.text = [*[str(v) for v in alvo.text], *extras_distintos]
                    del tags_mp3[quadro.HashKey]
        else:
            tags_mp3.add(COMM(encoding=3, lang="por", desc="", text=novo))
        audio_mp3.save()
    elif minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4

        audio_mp4 = MP4(caminho)
        tags_mp4: MP4Tags | None = audio_mp4.tags
        if tags_mp4 is None:
            audio_mp4.add_tags()
            tags_mp4 = audio_mp4.tags
        assert tags_mp4 is not None
        tags_mp4["\xa9cmt"] = valores_finais
        audio_mp4.save()


def _atualizar_origem_letra(caminho: str, origem: str) -> None:
    """Grava só o slot LETRA do COMMENT (ver ``_atualizar_slot_comentario``)."""
    _atualizar_slot_comentario(caminho, "letra", origem)


def _texto_letra_atual(caminho: str) -> str:
    """Letra LRC atual (embutida ou sidecar) p/ --refazer-pausas."""
    from deezer_dl.biblioteca.local import letra_embutida, sidecars_letra

    embutida = letra_embutida(caminho)
    if embutida:
        return embutida
    for sidecar in sidecars_letra(caminho):
        if sidecar.lower().endswith(".lrc"):
            try:
                with open(sidecar, encoding="utf-8", errors="replace") as fh:
                    return fh.read()
            except OSError:
                return ""
    return ""


def _processar_letra_arquivo(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    caminho: str,
    *,
    force: bool = False,
    dry_run: bool = False,
    refazer_pausas: bool = False,
) -> tuple[str, str]:
    """Letra retroativa de um arquivo: (estado, fonte/motivo).

    Estado: ``gravada``/``existente``/``sem-letra``/``sem-sincronia``/
    ``sem-tags``/``dry-run``/``desligada``/``parcial``/``erro``.
    Mesma matriz formato x local e mesmas regras do download:
    faltante completa, provedor sem sincronia sobe p/ sincronizada,
    sincronizada nunca regride, letra sem origem registrada (manual)
    só troca com ``force``. Dry-run classifica sem rede (existente x
    faltante x sem sincronia). ``refazer_pausas`` só toca em letra
    que já tem ``♪ ♪ ♪`` e só mantém a gravação se apenas os tempos
    das pausas mudarem -- letra diferente além das pausas volta ao
    snapshot. Exceção de um arquivo vira estado ``erro``, nunca
    derruba o lote/watch inteiro.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags
    from deezer_dl.downloads.existente import auditar_letra
    from deezer_dl.letras.servico import alvos_upgrade_bilingue, completar_letra, origem_letra

    try:
        tags_arquivo = _tags(caminho)
        faixa_local = Faixa(
            id=_primeira(tags_arquivo, "deezer_id"),
            titulo=_primeira(tags_arquivo, "title"),
            artista=_primeira(tags_arquivo, "artist", "albumartist"),
            album=_primeira(tags_arquivo, "album"),
            isrc=_primeira(tags_arquivo, "isrc"),
            upc=_primeira(tags_arquivo, "upc"),
        )
        if not faixa_local.titulo or not faixa_local.artista:
            return "sem-tags", "sem título/artista nas tags p/ buscar"
        if not settings.lyrics:
            return "desligada", "letras desligadas na configuração (lyrics=false/--no-lyrics)"
        if refazer_pausas and "♪ ♪ ♪" not in _texto_letra_atual(caminho):
            return "existente", "sem pausa ♪ ♪ ♪ gravada (fora do --refazer-pausas)"
        if dry_run:
            auditoria = auditar_letra(settings, caminho)
            faltantes = _saidas_letra_faltantes(settings, caminho, tags_arquivo)
            if refazer_pausas:
                return "dry-run", "pausas seriam refeitas pela regra atual"
            if force:
                from deezer_dl.letras.servico import aplicar_layout_traducao, layout_traducao

                if aplicar_layout_traducao(settings, caminho, force=True, simular=True):
                    return (
                        "dry-run",
                        f"tradução migraria p/ {layout_traducao(settings)} com --force",
                    )
                return "dry-run", "letra seria rebuscada com --force (nível igual/melhor, sem rebaixar)"
            from deezer_dl.letras.servico import converter_letra_local

            if converter_letra_local(settings, caminho, somente_melhor=True, simular=True).get("alterada"):
                return "dry-run", "letra local (TTML/campo separado/sidecar) completaria a matriz"
            if not faltantes and auditoria.estado == "sincronizada":
                if alvos_upgrade_bilingue(settings, caminho):
                    return "dry-run", "letra sincronizada sem tradução seria buscada bilíngue"
                return "existente", auditoria.origem or "já sincronizada"
            if not faltantes and auditoria.estado == "sem_sincronia":
                return "dry-run", "letra sem sincronia seria buscada sincronizada"
            if faltantes:
                rotulos = ", ".join(f"{local}/{formato}" for local, formato in faltantes)
                return "dry-run", f"faltam saídas: {rotulos}"
            return "dry-run", "seria processada"
        cliente = None
        if faixa_local.id:
            try:
                cliente = _cliente(args, settings)
            except Exception:
                cliente = None
        snapshot_pausas = None
        texto_antes = ""
        if refazer_pausas:
            from deezer_dl.biblioteca import desfazer as _desfazer_pausas

            texto_antes = _texto_letra_atual(caminho)
            snapshot_pausas = _desfazer_pausas.snapshot_arquivos([caminho])
        resultado_letra = completar_letra(
            settings,
            faixa_local,
            caminho,
            cliente=cliente,
            force=force or refazer_pausas,
        )
        if resultado_letra.get("alterada"):
            if refazer_pausas and snapshot_pausas is not None:
                from ultra_core.letras.engine import pause_marks

                texto_depois = _texto_letra_atual(caminho)

                def _sem_pausas(texto: str) -> list[str]:
                    return [
                        linha.strip()
                        for linha in texto.splitlines()
                        if linha.strip() and "♪ ♪ ♪" not in linha
                    ]

                if _sem_pausas(texto_antes) != _sem_pausas(texto_depois) or pause_marks(
                    texto_antes
                ) == pause_marks(texto_depois):
                    # Só pausas podem mudar: qualquer outra diferença
                    # (ou pausa igual) volta ao estado anterior.
                    from deezer_dl.biblioteca import desfazer as _desfazer_pausas

                    estado = next(iter(snapshot_pausas.values()))
                    if estado.get("bruto"):
                        _desfazer_pausas._restaurar_bruto(caminho, estado["bruto"])
                    return "existente", "pausas já corretas ou letra nova difere além das pausas"
            origem = resultado_letra.get("origem_mesclada") or origem_letra(resultado_letra)
            if origem:
                try:
                    _atualizar_origem_letra(caminho, origem)
                except Exception:
                    pass
            # Só o nome do provedor: JSON ``fonte`` estável; o
            # bloco ``Agora`` lê a origem do COMMENT p/ o rótulo
            # do qobuz (``BILINGUAL · sincronizadas · via LrcRed``).
            fonte_gravada = str(resultado_letra.get("source") or "provedor")
            if resultado_letra.get("ausente_restante"):
                # Sucesso parcial não vira sucesso total: saída
                # pedida continua faltando (devin PR #45).
                return "parcial", f"letra gravada ({fonte_gravada}), mas faltam saídas pedidas"
            return "gravada", fonte_gravada
        auditoria = auditar_letra(settings, caminho)
        estado_letra = auditoria.estado
        origem_registrada = auditoria.origem
        faltantes = _saidas_letra_faltantes(settings, caminho, _tags(caminho))
        if faltantes and estado_letra in ("sincronizada", "sem_sincronia"):
            rotulos = ", ".join(f"{local}/{formato}" for local, formato in faltantes)
            return "parcial", f"letra presente, mas faltam saídas: {rotulos}"
        if estado_letra == "sincronizada":
            return "existente", origem_registrada or "já sincronizada"
        if resultado_letra.get("ja_completa") and estado_letra != "sem_sincronia":
            return "existente", origem_registrada or "já completa"
        if estado_letra == "sem_sincronia":
            return (
                "sem-sincronia",
                "sem sincronizada · mantida",
            )
        if resultado_letra.get("descartada_sem_sincronia"):
            return (
                "sem-sincronia",
                "sem sincronizada · descartada",
            )
        if str(resultado_letra.get("error") or "") == "letras desligadas":
            return "desligada", "letras desligadas na configuração (lyrics=false/--no-lyrics)"
        return "sem-letra", "nenhuma encontrada"
    except Exception as exc:  # um arquivo ruim não derruba o lote
        return "erro", f"falha ao processar a letra: {exc}"


def _force_covers_explicito(args: argparse.Namespace) -> bool:
    """`--force` recalcula tags; só `--force-covers` ignora qualidade da capa."""
    return bool(getattr(args, "force_covers", False))


def _capas_retroativas(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    *,
    limite: int | None,
    trabalhadores: int,
    forcar: bool,
    dry_run: bool,
    ao_processar: Callable[[str], None] | None = None,
    arquivos: list[str] | None = None,
    permitir_sem_embed: bool = False,
    estado: dict[str, Any] | None = None,
    etapa: Callable[[str, str, float], None] | None = None,
    detalhes: dict[str, list[tuple[str, list[str]]]] | None = None,
) -> tuple[int, list[str]]:
    """Capas do catálogo embutidas retroativamente (``--covers-only``).

    Arquivo com DEEZER_ID sem capa ou com capa Deezer provada
    (Apple HQ troca); ``forcar`` (só ``--force-covers``) refaz
    todas pela config e pode substituir a existente, mas exige Apple validada.
    Origem real gravada no COMMENT (deduplicado, notas 08 ficam).
    ``estado`` compartilhado (pipeline por arquivo do ``tags``)
    reaproveita cliente e cache de capa por álbum entre chamadas
    de um arquivo só: a capa continua buscada uma vez por álbum.
    ``etapa(nome, provedor, teto)`` alimenta a linha viva e
    ``detalhes`` recebe o diff ``COVER``/slot p/ o bloco do arquivo.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags

    if not settings.embed_art and not permitir_sem_embed:
        return 0, ["capa não embutida: embed_art=false na configuração (use --force-covers p/ forçar)"]
    if arquivos is None:
        arquivos = listar_audio(pasta)
        if limite is not None:
            arquivos = arquivos[: max(0, limite)]
    from deezer_dl.downloads.existente import auditar_capa

    candidatos: list[tuple[str, str]] = []
    for caminho in arquivos:
        faixa_id = _primeira(_tags(caminho), "deezer_id")
        if faixa_id and (
            forcar or not tem_capa(caminho) or auditar_capa(settings, caminho).estado == "deezer"
        ):
            candidatos.append((caminho, faixa_id))
    if not candidatos:
        return 0, []
    import threading

    if estado is None:
        estado = {}
    cliente = estado.get("cliente") or _cliente(args, settings)
    estado["cliente"] = cliente
    capas_por_album = estado.setdefault("capas_por_album", {})
    travas_capas = estado.setdefault("travas_capas", {})
    trava_capas = estado.setdefault("trava_capas", threading.Lock())

    def buscar(candidato: tuple[str, str]) -> tuple[str, bytes | None, str, str]:
        caminho, faixa_id = candidato
        try:
            if etapa is not None:
                etapa("Tags", "Deezer", 0.0)
            faixa = cliente.faixa(faixa_id)
            if etapa is not None:
                etapa("Capa", "Apple", 30.0)
            import dataclasses

            from deezer_dl.downloads.capa import buscar_capa_album, buscar_uma_vez, chave_capa

            def buscar_capa_album_cacheavel() -> tuple[bytes | None, str]:
                try:
                    return buscar_capa_album(dataclasses.replace(settings, embed_art=True), cliente, [faixa])
                except Exception:
                    # Falha transitória também vira miss memoizado: não
                    # repete a espera longa para cada faixa do mesmo álbum.
                    logging.getLogger(__name__).debug("Falha na busca Apple da capa do álbum", exc_info=True)
                    return None, ""

            # Álbum busca uma vez e reaproveita em todas as faixas,
            # mesmo em paralelo (single-flight por álbum).
            capa, origem = buscar_uma_vez(
                capas_por_album,
                travas_capas,
                trava_capas,
                chave_capa(faixa),
                buscar_capa_album_cacheavel,
            )
            if not capa:
                return (
                    caminho,
                    None,
                    "",
                    f"{os.path.basename(caminho)}: capa não corrigida (nenhuma capa encontrada)",
                )
            return caminho, capa, origem, ""
        except Exception as exc:
            return caminho, None, "", f"{os.path.basename(caminho)}: capa não corrigida ({exc})"

    gravadas = 0
    erros: list[str] = []
    for caminho, capa, origem, erro in _paralelo_limite(candidatos, buscar, trabalhadores):
        if erro or not capa:
            erros.append(erro or f"{os.path.basename(caminho)}: capa vazia")
            continue
        from deezer_dl.downloads.existente import capa_embutida_bytes as _bytes_capa
        from deezer_dl.tags import escrita as _escrita_capa

        origem_antes = _escrita_capa.origem_do_comentario(caminho, "capa")
        estado_antes = auditar_capa(settings, caminho).estado
        diffs_capa: list[str] = []
        if capa == _bytes_capa(caminho) and not dry_run:
            if origem:
                _atualizar_slot_comentario(caminho, "capa_embutida", origem)
                if origem != origem_antes:
                    diffs_capa.append(
                        f"COMMENT 06.1 (Capa embutida): {origem_antes or '(vazio)'} -> {origem}"
                    )
            if diffs_capa and detalhes is not None:
                tags_capa = _tags(caminho)
                grupo_capa = (
                    f"{_primeira(tags_capa, 'albumartist', 'artist')} — {_primeira(tags_capa, 'album')}"
                ).strip(" —")
                detalhes.setdefault(grupo_capa or "Capas", []).append((_curto(caminho, pasta), diffs_capa))
            if ao_processar is not None:
                ao_processar(caminho)
            continue
        try:
            if embutir_capa(caminho, capa, dry_run=dry_run, forcar=True):
                gravadas += 1
                diffs_capa.append(f"COVER: {estado_antes} -> {origem or 'embutida'}")
                if origem and origem != origem_antes:
                    diffs_capa.append(
                        f"COMMENT 06.1 (Capa embutida): {origem_antes or '(vazio)'} -> {origem}"
                    )
                if origem and not dry_run:
                    _atualizar_slot_comentario(caminho, "capa_embutida", origem)
        except Exception as exc:
            erros.append(f"{os.path.basename(caminho)}: capa não corrigida ({exc})")
            continue
        if diffs_capa and detalhes is not None:
            tags_capa = _tags(caminho)
            grupo_capa = (
                f"{_primeira(tags_capa, 'albumartist', 'artist')} — {_primeira(tags_capa, 'album')}"
            ).strip(" —")
            detalhes.setdefault(grupo_capa or "Capas", []).append((_curto(caminho, pasta), diffs_capa))
        # Embutir muda a assinatura do arquivo: quem chamou renova
        # o checkpoint da etapa anterior já, por arquivo (review
        # devin PR #8).
        if ao_processar is not None and not dry_run:
            ao_processar(caminho)
    return gravadas, erros


def _curto(caminho: str, pasta: str = "") -> str:
    """Caminho curto p/ painel/lista retroativa (JSON segue completo)."""
    from deezer_dl.cli.navegador import caminho_curto

    if pasta and os.path.isdir(pasta):
        relativo = os.path.relpath(caminho, pasta)
        if not relativo.startswith(".." + os.sep):
            return relativo
    return caminho_curto(caminho)


def _tags_catalogo_retroativas(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    arquivos: list[str],
    *,
    multi: bool,
    dry_run: bool,
    omitir: tuple[str, ...],
    trabalhadores: int,
    detalhes: dict[str, list[tuple[str, list[str]]]],
    cliente: ClienteDeezer | None = None,
    ao_processar: Callable[[str], None] | None = None,
    ao_falhar: Callable[[str], None] | None = None,
    continuo: bool = False,
    preservar_numeracao: bool = False,
    atualizar_capas: bool = True,
    forcar_capas: bool = False,
    estado: dict[str, Any] | None = None,
    etapa: Callable[[str, str, float], None] | None = None,
) -> tuple[int, list[str], dict[str, int]]:
    """Retag completo pelo catálogo Deezer, igual qobuz/tidal.

    Só arquivo com DEEZER_ID; uma busca por faixa e álbum
    reaproveitado (1 consulta/álbum). Grava o conjunto completo
    via ``montar_tags``/``gravar`` (título, artistas, álbum,
    número/disco, gênero, data, gravadora, copyright, tipo,
    créditos, ISRC, UPC, BPM, explícita, IDs/links, COMMENT
    mesclado preservando qualidade/capa/letra/notas) e capa
    ausente ou Deezer provada (Apple primeiro, Deezer último;
    ``forcar_capas`` refaz todas, sem rebaixar Apple provada).
    Valor ausente nunca apaga existente; segunda passada sem
    diff não regrava nada (idempotente). Diff por arquivo em
    ``detalhes`` (COMMENT por slots), nome uma vez por arquivo no
    painel. ``estado`` compartilhado (pipeline por arquivo do
    ``tags``) reaproveita cliente/cache de álbum/capa entre
    chamadas de um arquivo só e recebe ``falhas``/``incompletos``
    crus: a agregação do erro fica com quem coordena o lote.
    ``etapa(nome, provedor, teto)`` alimenta a linha viva.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags, tem_capa
    from deezer_dl.tags import escrita as _escrita

    candidatos: list[tuple[str, str]] = []
    for caminho in arquivos:
        faixa_id = _primeira(_tags(caminho), "deezer_id")
        if faixa_id:
            candidatos.append((caminho, faixa_id))
    if not candidatos:
        return 0, [], {}
    import threading

    if estado is None:
        estado = {}
    cliente_real: Any = cliente or estado.get("cliente") or _cliente(args, settings)
    estado["cliente"] = cliente_real
    trava_album = estado.setdefault("trava_album", threading.Lock())
    albuns_cache = estado.setdefault("albuns_cache", {})
    # Cache por pasta: (marcador de coleção, nomes do M3U). A
    # consulta ao M3U é por arquivo -- reusar a resposta da
    # primeira faixa p/ pasta inteira protegia/expunha a errada
    # conforme a ordem (devin PR #41).
    pastas_playlist = estado.setdefault("pastas_playlist", {})

    def _pasta_e_playlist(pasta_arquivo: str, caminho_arquivo: str = "") -> bool:
        with trava_album:
            guardado = pastas_playlist.get(pasta_arquivo)
        if guardado is None:
            marcador = os.path.isfile(os.path.join(pasta_arquivo, ".deezer-playlist-id"))
            if not marcador:
                try:
                    with open(
                        os.path.join(pasta_arquivo, ".missing.txt"),
                        encoding="utf-8",
                        errors="replace",
                    ) as fh:
                        marcador = any(linha.startswith("#contexto:playlist") for linha in fh)
                except OSError:
                    marcador = False
            try:
                with open(
                    os.path.join(pasta_arquivo, "playlist.m3u"), encoding="utf-8", errors="replace"
                ) as fh:
                    nomes = frozenset(linha.strip() for linha in fh if linha.strip())
            except OSError:
                nomes = frozenset()
            guardado = (marcador, nomes)
            with trava_album:
                pastas_playlist[pasta_arquivo] = guardado
        marcador, nomes_m3u = guardado
        if marcador:
            return True
        # Importação legada concluída: sem sentinela/marcador, o
        # playlist.m3u listando este arquivo é a evidência.
        return bool(caminho_arquivo) and (
            os.path.basename(caminho_arquivo) in nomes_m3u
            or os.path.relpath(caminho_arquivo, pasta_arquivo) in nomes_m3u
        )

    capas_cache = estado.setdefault("capas_cache", {})
    travas_capas_cache = estado.setdefault("travas_capas_cache", {})

    def _album_info(album_id: str) -> tuple[object, str]:
        """``(info, erro)``: falha de consulta ≠ álbum sem metadados.

        Sem essa distinção, faixa incompleta ganhava checkpoint e
        nunca era retomada (review devin PR #13).
        """
        with trava_album:
            if album_id in albuns_cache:
                return albuns_cache[album_id]
        info: object = None
        erro = ""
        buscar_info = getattr(cliente_real, "album_info", None)
        if album_id and callable(buscar_info):
            try:
                info = buscar_info(album_id)
            except Exception as exc:
                erro = str(exc)
        with trava_album:
            albuns_cache[album_id] = (info, erro)
        return info, erro

    def _capa_album(faixa: Faixa) -> tuple[bytes | None, str]:
        import dataclasses

        from deezer_dl.downloads.capa import buscar_capa_album, buscar_uma_vez, chave_capa

        def _buscar() -> tuple[bytes | None, str]:
            try:
                return buscar_capa_album(
                    dataclasses.replace(settings, embed_art=True),
                    cliente_real,
                    [faixa],
                )
            except Exception:
                return None, ""

        # Uma busca por álbum mesmo em paralelo (single-flight).
        return buscar_uma_vez(
            capas_cache,
            travas_capas_cache,
            trava_album,
            chave_capa(faixa),
            _buscar,
        )

    def buscar(candidato: tuple[str, str]) -> tuple[str, Faixa | None, str, str, str]:
        caminho, faixa_id = candidato
        try:
            if etapa is not None:
                etapa("Tags", "Deezer", 0.0)
            faixa = cliente_real.faixa(faixa_id)
        except Exception as exc:
            return caminho, None, "", f"{caminho}: catálogo: {exc}", ""
        # Completa pelo álbum (1 consulta reaproveitada): título,
        # artista do álbum, gênero, data, gravadora, UPC, total,
        # copyright, tipo e capa. Só preenche o que falta.
        incompleto = ""
        info, erro_album = _album_info(str(faixa.album_id or ""))
        if erro_album and not (faixa.genero and faixa.gravadora and faixa.upc):
            incompleto = f"{caminho}: catálogo (álbum): {erro_album}"
        if info is not None:
            faixa.album = faixa.album or str(getattr(info, "titulo", "") or "")
            faixa.artista_album = faixa.artista_album or str(getattr(info, "artista", "") or "")
            if not faixa.artistas_album:
                faixa.artistas_album = list(getattr(info, "artistas", []) or [])
            faixa.genero = faixa.genero or str(getattr(info, "genero", "") or "")
            if not faixa.generos:
                faixa.generos = list(getattr(info, "generos", []) or [])
            faixa.gravadora = faixa.gravadora or str(getattr(info, "gravadora", "") or "")
            faixa.copyright = faixa.copyright or str(getattr(info, "copyright", "") or "")
            faixa.upc = faixa.upc or str(getattr(info, "upc", "") or "")
            faixa.data = faixa.data or str(getattr(info, "data", "") or "")
            faixa.ano = faixa.ano or getattr(info, "ano", None)
            faixa.record_type = faixa.record_type or str(getattr(info, "record_type", "") or "")
            faixa.capa_url = faixa.capa_url or str(getattr(info, "capa_url", "") or "")
            total_album = getattr(info, "total_faixas", None)
            if total_album:
                faixa.total_faixas_album = faixa.total_faixas_album or total_album
                faixa.total_faixas = faixa.total_faixas or total_album
        if continuo or preservar_numeracao:
            # Numeração contínua/preservada é local; catálogo não
            # briga com ela (oscilava a cada execução).
            faixa.numero = None
            faixa.total_faixas = None
        tags_locais = _tags(caminho)
        # Legado sem DEEZER_PLAYLIST_ID: a evidência é a sentinela
        # da pasta com contexto de playlist, nunca o total local
        # maior que o do álbum -- total desatualizado (edição
        # trocada) também é maior e impedia a correção (devin
        # PR #14); playlist legada 8/9 de álbum de 10 sobrescrevia.
        if _pasta_e_playlist(os.path.dirname(caminho), caminho):
            faixa.numero = None
            faixa.total_faixas = None
        playlist_id_local = _primeira(tags_locais, "deezer_playlist_id")
        if playlist_id_local:
            # Playlist baixada: posição/total são da coleção,
            # não do álbum; retag preserva e regrava a origem.
            faixa.numero = None
            faixa.total_faixas = None
            faixa.playlist_id = playlist_id_local
            faixa.playlist_titulo = _primeira(tags_locais, "deezer_playlist_title")
        grupo = f"{faixa.artista_album or faixa.artista} — {faixa.album}".strip(" —")
        return caminho, faixa, grupo, "", incompleto

    alterados = 0
    erros: list[str] = []
    falhas_catalogo: list[str] = []
    incompletos_catalogo: list[str] = []
    por_grupo: dict[str, int] = {}
    for caminho, faixa, grupo, erro, incompleto in _paralelo_limite(candidatos, buscar, trabalhadores):
        if erro or faixa is None:
            falhas_catalogo.append(erro)
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)
            continue
        if incompleto:
            # Grava o que veio, mas sem checkpoint: a retomada
            # tenta completar pelo álbum.
            incompletos_catalogo.append(incompleto)
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)
        antes = _tags(caminho)
        antes_comentario = _escrita.ler_comentario(caminho)
        # Capa só quando ausente: existente nunca é refeita no
        # retag comum (--force-covers é o caminho p/ refazer).
        capa: bytes | None = None
        capa_origem = _escrita.origem_do_comentario(caminho, "capa")
        from deezer_dl.downloads.existente import auditar_capa as _auditar_capa

        estado_capa = _auditar_capa(settings, caminho).estado
        if (
            atualizar_capas
            and settings.embed_art
            and callable(getattr(cliente_real, "baixar_capa", None))
            and (forcar_capas or not tem_capa(caminho) or estado_capa == "deezer")
        ):
            if etapa is not None:
                etapa("Capa", "Apple", 30.0)
            capa_buscada, origem_capa = _capa_album(faixa)
            if etapa is not None:
                etapa("Tags", "Deezer", 0.0)
            from deezer_dl.downloads.existente import capa_embutida_bytes as _capa_bytes

            if capa_buscada and origem_capa and capa_buscada == _capa_bytes(caminho):
                # Mesma capa já embutida: idempotente, sem regarvar
                # nem contar alteração (origem/motivo já no COMMENT).
                capa_origem = origem_capa
            elif capa_buscada and origem_capa:
                if estado_capa == "apple" and not origem_capa.startswith("Apple"):
                    # Force não rebaixa Apple provada p/ Deezer.
                    erros.append(
                        f"{os.path.basename(caminho)}: capa Apple mantida (busca só trouxe {origem_capa})"
                    )
                else:
                    capa = capa_buscada
                    capa_origem = origem_capa
            elif forcar_capas and estado_capa != "apple":
                erros.append(f"{os.path.basename(caminho)}: capa não corrigida (nenhuma capa encontrada)")
        try:
            mudancas = _escrita.gravar(
                caminho,
                faixa,
                multi=multi,
                qualidade_real=_escrita.origem_do_comentario(caminho, "qualidade"),
                capa=capa,
                capa_origem=capa_origem,
                letra_origem=_escrita.origem_do_comentario(caminho, "letra"),
                forcar_ordem_comentario=True,
                dry_run=dry_run,
                omitir=omitir,
                criar_comentario=True,
            )
        except Exception as exc:
            erros.append(f"{caminho}: {exc}")
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)
            continue
        # Online reconcilia e renomeia só o marcador do nome
        # (legado/sem -> 🅴 último token se explícita; limpa perde), com
        # proteções: destino existente nunca é sobrescrito, sidecars
        # acompanham e desconhecido não mexe nem rebaixa.
        from deezer_dl.nucleo.explicito import renomear_so_marcador as _renomear_marcador

        caminho_original = caminho
        diff_renomeio = ""
        explicita_efetiva = faixa.explicita
        if explicita_efetiva is None:
            explicita_efetiva = _escrita.explicita_do_arquivo(caminho)
        caminho_novo, erro_renomeio = _renomear_marcador(caminho, explicita_efetiva, dry_run=dry_run)
        if erro_renomeio:
            erros.append(f"{os.path.basename(caminho)}: {erro_renomeio}")
            if ao_falhar is not None and not dry_run:
                ao_falhar(caminho)
        if caminho_novo != caminho:
            # Renomeio feito mesmo com aviso (ex.: playlist não
            # sincronizada): diff e mapa acompanham o nome novo.
            diff_renomeio = f"ARQUIVO: {os.path.basename(caminho)} -> {os.path.basename(caminho_novo)}"
            caminho = caminho_novo
            estado.setdefault("renomeados", {})[caminho_original] = caminho
        if not mudancas and not diff_renomeio:
            # Renomeio bloqueado deixa pendente p/ retomada: o
            # ao_falhar já marcou, concluir aqui apagaria a marca.
            if ao_processar is not None and not dry_run and not incompleto and not erro_renomeio:
                ao_processar(caminho_original)
            continue
        alterados += 1
        por_grupo[grupo] = por_grupo.get(grupo, 0) + 1
        depois = _tags(caminho) if not dry_run else antes
        # Plano igual ao da escrita, inclusive sort derivado do
        # TITLE/ALBUM local quando o catálogo não traz o campo:
        # a simulação mostra o valor que realmente entraria.
        valores = _escrita.completar_sort_fonte_local(
            _escrita.montar_tags(
                faixa,
                multi=multi,
                omitir=omitir,
            ),
            caminho,
            omitir,
        )
        diffs = []
        for chave in mudancas:
            if chave == "COVER":
                diffs.append(f"COVER: {estado_capa} -> {capa_origem or 'embutida'}")
                continue
            antigo = "; ".join(antes.get(chave.lower(), [])) or "(vazio)"
            novo = "; ".join(valores.get(chave) or depois.get(chave.lower(), [])) or "(vazio)"
            if chave in _escrita.chaves_removidas(omitir):
                novo = "(removida)"
            if chave == "COMMENT":
                # Por slot, igual qobuz: só os slots que mudaram,
                # notas 08 mantidas; reordenação pura, uma linha.
                # No dry-run o arquivo não mudou: o depois é o
                # COMMENT planejado (mescla sobre o atual).
                if dry_run:
                    planejado = _escrita.montar_tags(
                        faixa,
                        multi=multi,
                        omitir=omitir,
                        comentario_atual=antes_comentario,
                        qualidade_real=_escrita.origem_do_comentario(caminho, "qualidade"),
                        capa_origem=capa_origem,
                        letra_origem=_escrita.origem_do_comentario(caminho, "letra"),
                        forcar_ordem_comentario=True,
                        criar_comentario=True,
                    )
                    depois_comentario = (planejado.get("COMMENT") or [antes_comentario])[0]
                else:
                    depois_comentario = _escrita.ler_comentario(caminho)
                diffs.extend(
                    _escrita.diffs_comentario_slots(antes_comentario, depois_comentario)
                    or ["COMMENT: ordem canônica aplicada (categorias 01–08)"]
                )
            else:
                diffs.append(f"{chave}: {antigo} -> {novo}")
        if diff_renomeio:
            diffs.append(diff_renomeio)
        detalhes.setdefault(grupo, []).append((_curto(caminho, pasta), diffs))
        if ao_processar is not None and not dry_run and not incompleto and not erro_renomeio:
            ao_processar(caminho_original)
    if estado.get("pipeline"):
        # Pipeline por arquivo: quem coordena agrega falhas e
        # incompletos do lote inteiro uma vez só, igual ao lote.
        estado.setdefault("falhas", []).extend(falhas_catalogo)
        estado.setdefault("incompletos", []).extend(incompletos_catalogo)
        return alterados, erros, por_grupo
    if incompletos_catalogo:
        # Álbum não enriqueceu, mas a faixa gravou: pendência
        # visível p/ retomada, sem falso erro do lote inteiro.
        primeiro_inc = incompletos_catalogo[0].split(": catálogo (álbum): ", 1)[-1]
        erros.append(
            f"aviso: catálogo: {len(incompletos_catalogo)} arquivo(s) sem "
            f"enriquecimento do álbum, retag incompleto (retomada tenta de novo); primeiro: {primeiro_inc}"
        )
    if falhas_catalogo:
        primeiro = falhas_catalogo[0]
        for marcador in (": catálogo (álbum): ", ": catálogo: "):
            if marcador in primeiro:
                primeiro = primeiro.split(marcador, 1)[-1]
                break
        erros.append(
            f"catálogo: {len(falhas_catalogo)} arquivo(s) com retag de catálogo "
            f"incompleto (retomada tenta de novo); primeiro erro: {primeiro}"
        )
    return alterados, erros, por_grupo


def _progresso_retroativo(
    args: argparse.Namespace, pasta: str, modo: str, arquivos: list[str], *, dry: bool, forcar: bool = False
) -> tuple[Progresso, list[str], int]:
    """Abre o progresso do retroativo e filtra resume/incremental.

    ``--incremental`` pula o já feito com a mesma assinatura;
    ``--resume`` só pula se a execução anterior ficou interrompida
    (depois de execução completa, resume processa tudo de novo --
    são contratos diferentes). ``forcar`` ignora o pulo na seleção
    mas preserva os feitos; falha posterior invalida a marca via
    ``marcar_tentado``. Dry-run lê o estado e não grava nada.
    """
    from deezer_dl.biblioteca.progresso import Progresso

    base = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    progresso = Progresso.abrir(base, pasta, modo)
    incremental = bool(getattr(args, "incremental", False)) and not forcar
    retomar = bool(getattr(args, "resume", False)) and not forcar and progresso.interrompido
    if incremental or retomar:
        progresso.ligar_pulo()
    a_processar, pulados = progresso.filtrar(arquivos)
    if not dry:
        progresso.comecar(manter_feitos=incremental or retomar or forcar)
    return progresso, a_processar, pulados


def _pontuacao_mantido(caminho: str) -> tuple:
    """Qualidade p/ escolher a cópia que fica nas duplicatas.

    Formato lossless primeiro, depois bit depth/taxa/bitrate,
    duração, capa/letra/ID e caminho mais curto -- prévia MP3 nunca
    vence FLAC completo só por ordem alfabética.
    """
    from deezer_dl.biblioteca.local import _primeira, _tags, tem_letra

    ext = os.path.splitext(caminho)[1].lower()
    posto_formato = {".flac": 5, ".m4a": 4, ".opus": 3, ".ogg": 2, ".mp3": 1}.get(ext, 0)
    bit_depth = sample_rate = bitrate = duracao = 0.0
    try:
        dados = inspecionar(caminho)
        bit_depth = float(cast(Any, dados.get("bit_depth")) or 0)
        sample_rate = float(cast(Any, dados.get("sample_rate")) or 0)
        bitrate = float(cast(Any, dados.get("bitrate")) or 0)
        duracao = float(cast(Any, dados.get("duracao")) or 0)
    except Exception:
        pass
    tags = _tags(caminho)
    return (
        posto_formato,
        bit_depth,
        sample_rate,
        bitrate,
        duracao,
        1 if tem_capa(caminho) else 0,
        1 if tem_letra(caminho, tags) else 0,
        1 if _primeira(tags, "deezer_id") else 0,
        os.path.getsize(caminho) if os.path.isfile(caminho) else 0,
        -len(caminho),
    )


def _mover_duplicatas(
    pasta: str,
    dups: dict[str, list[str]],
    diario: str,
    *,
    dry_run: bool,
    detalhes: dict[str, object] | None = None,
) -> int:
    """Move as sobras p/ ``_duplicatas`` com diário write-ahead.

    A cópia que fica é a de maior qualidade (não a primeira
    alfabética); relacionados ``.lrc``/``.ttml`` acompanham a sobra
    e voltam no undo. Nunca apaga nem sobrescreve: destino ocupado
    ganha sufixo. Erro por arquivo não derruba o lote.
    """
    import shutil

    from deezer_dl.biblioteca.local import _relacionados_faixa

    destino_base = os.path.join(pasta, "_duplicatas")
    movidos = 0
    erros: list[str] = []
    for caminhos in dups.values():
        fora = [
            c
            for c in caminhos
            if os.path.commonpath([os.path.abspath(c), os.path.abspath(destino_base)])
            != os.path.abspath(destino_base)
        ]
        if len(fora) < 2:
            continue
        mantido = max(fora, key=_pontuacao_mantido)
        for origem in sorted(c for c in fora if c != mantido):
            pares = [(origem, os.path.join(destino_base, os.path.relpath(origem, pasta)))]
            for rel in _relacionados_faixa(origem):
                pares.append((rel, os.path.join(destino_base, os.path.relpath(rel, pasta))))
            for origem_par, destino in pares:
                if os.path.abspath(destino) == os.path.abspath(origem_par):
                    continue
                base, ext = os.path.splitext(destino)
                contador = 1
                while os.path.lexists(destino):
                    contador += 1
                    destino = f"{base} ({contador}){ext}"
                if dry_run:
                    if origem_par == origem:
                        movidos += 1
                    continue
                try:
                    # Write-ahead: registro antes de mover; queda no
                    # meio não deixa sobra sem caminho de volta.
                    anexar_journal(
                        diario,
                        {
                            "origem": os.path.abspath(origem_par),
                            "destino": os.path.abspath(destino),
                            "relacionado": origem_par != origem,
                        },
                    )
                    os.makedirs(os.path.dirname(destino), exist_ok=True)
                    shutil.move(origem_par, destino)
                    if origem_par == origem:
                        movidos += 1
                except OSError as exc:
                    erros.append(f"{origem_par}: não deu para mover a duplicata: {exc}")
    if detalhes is not None:
        detalhes["erros"] = erros
    return movidos


def _desfazer_duplicatas(diario: str, *, dry_run: bool, limite: int | None = None) -> tuple[int, list[str]]:
    """Devolve o que ``--mover`` moveu; bloqueado vira erro nomeado."""
    import shutil

    if not os.path.isfile(diario):
        return 0, []
    entradas = [
        e
        for e in ler_journal(diario)
        if isinstance(e.get("origem"), str) and isinstance(e.get("destino"), str)
    ]
    devolvidos = 0
    erros: list[str] = []
    restantes: list[dict[str, object]] = []
    escolhidas = list(reversed(entradas))
    if limite is not None:
        restantes.extend(reversed(escolhidas[max(0, limite) :]))
        escolhidas = escolhidas[: max(0, limite)]
    for entrada in escolhidas:
        origem, destino = str(entrada["origem"]), str(entrada["destino"])
        if not os.path.lexists(destino) and os.path.lexists(origem):
            continue  # nunca moveu (write-ahead) ou já devolvido
        if not os.path.lexists(destino):
            erros.append(f"{destino}: duplicata não está mais lá (undo pulado)")
            restantes.append(entrada)
            continue
        if os.path.lexists(origem):
            erros.append(f"{origem}: já existe algo no destino do undo (nada sobrescrito)")
            restantes.append(entrada)
            continue
        if dry_run:
            devolvidos += 1
            restantes.append(entrada)
            continue
        try:
            os.makedirs(os.path.dirname(origem) or ".", exist_ok=True)
            shutil.move(destino, origem)
            devolvidos += 1
        except OSError as exc:
            erros.append(f"{destino}: não deu para devolver a duplicata: {exc}")
            restantes.append(entrada)
    if not dry_run:
        try:
            reescrever_journal(diario, list(reversed(restantes)))
        except OSError as exc:
            erros.append(f"diário de duplicatas não atualizado ({diario}): {exc}")
    return devolvidos, erros


def _diario_undo(args: argparse.Namespace, modo: str) -> str:
    return getattr(args, "journal", "") or os.path.join(
        _pasta_perfil(args) or settings_mod.pasta_config_padrao(), f"{modo}-undo.jsonl"
    )


def _rotulo_provedor_letra(nome: str) -> str:
    return {
        "deezer": "Deezer",
        "lrcred": "LrcRed",
        "betterlyrics": "BetterLyrics",
        "binilyrics": "BiniLyrics",
        "musixmatch": "Musixmatch",
        "unison": "Unison",
        "lyricsplus": "LyricsPlus",
        "simpmusic": "SimpMusic",
        "lrclib": "LRCLIB",
        "kugou": "KuGou",
        "megalobiz": "Megalobiz",
    }.get(nome, nome)


def _listar_undo_retroativo(
    args: argparse.Namespace, pasta: str, modo: str, settings: settings_mod.Settings
) -> int:
    """``lyrics --undo-list``: lote guardado que o ``--undo`` desfaz."""
    from deezer_dl.biblioteca import desfazer as desfazer_mod
    from deezer_dl.ui import retroativos as _retro

    diario = _diario_undo(args, modo)
    lote = desfazer_mod.ler_lote(diario, pasta)
    if getattr(args, "json", False):
        print(json.dumps({"diario": diario, "arquivos": list(lote or [])}, ensure_ascii=False))
        return 0
    ap = _apresentacao(settings)
    if not lote:
        _retro.emitir(
            ap.painel("DESFAZER", pares=[("Modo", modo), ("Pasta", _curto(pasta))]),
            ap.conclusao("Nenhum lote guardado p/ desfazer.", status="atencao"),
        )
        return 0
    _retro.emitir(
        ap.painel(
            "DESFAZER",
            pares=[("Modo", modo), ("Pasta", _curto(pasta)), ("Arquivos", str(len(lote)))],
        ),
        ap.legenda_cores(),
        *_retro.blocos_itens_simples(
            ap,
            [(_nome_musica_artista(c), "inalterado", [("Resultado", "no lote do --undo")]) for c in lote],
            total_verificados=len(lote),
            indices=list(range(1, len(lote) + 1)),
        ),
    )
    return 0


def _desfazer_retroativo(
    args: argparse.Namespace, pasta: str, modo: str, settings: settings_mod.Settings
) -> int:
    """``tags/lyrics --undo``: restaura o último lote (resumo por último)."""
    from deezer_dl.biblioteca import desfazer as desfazer_mod
    from deezer_dl.ui import retroativos as _retro

    diario = _diario_undo(args, modo)
    restaurados, erros = desfazer_mod.desfazer(
        diario,
        pasta,
        dry_run=bool(getattr(args, "dry_run", False)),
        forcar=bool(getattr(args, "force", False)),
        limite=getattr(args, "limit", None),
    )
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "restaurados": restaurados,
                    "erros": erros,
                    "dry_run": bool(getattr(args, "dry_run", False)),
                },
                ensure_ascii=False,
            )
        )
        return 1 if erros else 0
    ap = _apresentacao(settings)
    posicoes = {c: i + 1 for i, c in enumerate(listar_audio(pasta))}
    blocos: list = [
        ap.painel("DESFAZER", pares=[("Modo", modo), ("Pasta", _curto(pasta))]),
        ap.legenda_cores(),
    ]
    if restaurados:
        blocos.extend(
            _retro.blocos_itens_simples(
                ap,
                [(_nome_musica_artista(c), "alterado", [("Resultado", "restaurado")]) for c in restaurados],
                total_verificados=len(posicoes) or len(restaurados),
                indices=[posicoes.get(c, i + 1) for i, c in enumerate(restaurados)],
            )
        )
    if erros:
        blocos.extend(
            _retro.blocos_itens_simples(
                ap,
                [("Erro", "erro", [erro]) for erro in erros],
                total_verificados=len(restaurados) + len(erros),
                indices=[len(restaurados) + i + 1 for i in range(len(erros))],
            )
        )
    blocos.append(
        ap.resumo(
            "Resumo",
            [("Restaurados", len(restaurados), "arquivo(s)"), ("Erros", len(erros), "arquivo(s)")],
            conclusao=f"Undo {modo}: {len(restaurados)} arquivo(s) restaurado(s)",
            status_conclusao="atencao" if erros else "alterado",
        )
    )
    _retro.emitir(*blocos)
    return 1 if erros else 0


def _comando_undo(args: argparse.Namespace, pasta: str, modo: str) -> str:
    """Comando de undo completo: perfil, pasta e diário usados."""
    partes = ["dzdl"]
    if getattr(args, "perfil", ""):
        partes.extend(["--perfil", _citar_arg(str(args.perfil))])
    partes.extend([modo, _citar_arg(pasta), "--undo"])
    if getattr(args, "journal", ""):
        partes.extend(["--journal", _citar_arg(str(args.journal))])
    return " ".join(partes)


def _validar_provedores_letra(settings: settings_mod.Settings) -> tuple[str, ...]:
    """Normaliza provedores antes do lote; inválido é erro de uso."""
    from deezer_dl.letras.servico import normalizar_provedores_deezer

    try:
        provedores = normalizar_provedores_deezer(settings.lyrics_providers)
    except ValueError as exc:
        raise _ErroUso(f"uso: {exc}") from exc
    settings.lyrics_providers = ",".join(provedores)
    return provedores


def _ler_catalogo_local(caminho: str) -> tuple[list[dict[str, object]] | None, str]:
    """``(entradas|None, erro_malformado)`` sem esconder corrupção."""
    if not os.path.isfile(caminho):
        return None, ""
    try:
        with open(caminho, encoding="utf-8") as fh:
            bruto = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, f"catálogo local malformado em {caminho}: {exc}"
    validas, invalidas = entradas_catalogo_validas(bruto)
    if invalidas:
        return validas, (f"catálogo local malformado em {caminho}: {invalidas} entrada(s) inválida(s)")
    return validas, ""


def _gravar_catalogo_local(
    pasta: str,
    caminho: str,
    entradas: list[dict[str, object]],
    *,
    limite: int | None,
    erros_varredura: list[str] | None = None,
    existente: list[dict[str, object]] | None = None,
    malformado: str = "",
    forcar: bool = False,
) -> tuple[list[dict[str, object]], str]:
    """Mescla e grava atomicamente; corrompido só com force+backup."""
    backup = ""
    if malformado:
        if not forcar:
            raise DeezerUltraError(
                malformado + "; nada gravado (confira o arquivo ou repita com --force e a flag de gravar "
                "p/ preservar backup e recriar)"
            )
        if os.path.isfile(caminho):
            backup = caminho + ".malformado.bak"
            contador = 1
            while os.path.exists(backup):
                contador += 1
                backup = f"{caminho}.malformado-{contador}.bak"
            os.replace(caminho, backup)
    mesclado = mesclar_catalogo(
        existente or [],
        entradas,
        pasta,
        completo=limite is None and not erros_varredura,
    )
    gravar_json_atomico(caminho, mesclado)
    return mesclado, backup


def _rotulo_truncado(total: int, examinados: int, limite: int | None) -> str:
    if limite is not None and total > examinados:
        return f"{examinados} de {total} (--limit {limite}; vista parcial)"
    return f"{examinados} de {total}"


def _cmd_library_catalogo_corpo(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    ap: Apresentacao,
    *,
    trabalhadores: int,
    limite_local: int | None,
) -> int:
    """``library missing|history|review|reconcile`` igual ao qobuz.

    missing: pendências das sentinelas + sumidos do catálogo.
    history: sincronizações registradas (sync-db/reconcile/download).
    review: auditoria só leitura (+ ``--report`` HTML/CSV, ``--duplicates``).
    reconcile: sentinelas/disco x catálogo; ``--fix``/``--force``
    grava o catálogo reconciliado (dry-run só reporta), idempotente.
    """
    from deezer_dl.biblioteca import catalogo as catalogo_mod
    from deezer_dl.ui import retroativos as _retro

    acao = getattr(args, "acao_library", "resumo")
    quer_json = bool(getattr(args, "json", False))
    dry = bool(getattr(args, "dry_run", False))
    pasta_perfil = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
    catalogo_caminho = os.path.expanduser(getattr(args, "catalogo", "") or "") or os.path.join(
        pasta_perfil, "catalogo-local.json"
    )
    catalogo, malformado = _ler_catalogo_local(catalogo_caminho)

    def emitir(dados: dict[str, Any], titulo: str, itens: list, conclusao: str, codigo: int = 0) -> int:
        if quer_json:
            print(json.dumps(dados, ensure_ascii=False, indent=2, default=str))
            return codigo
        _retro.emitir(
            ap.painel(titulo, pares=[("Pasta", _curto(pasta)), ("Ação", acao)]),
            ap.legenda_cores(),
            *_retro.blocos_itens_simples(ap, itens),
            ap.resumo(
                "Resumo",
                [(titulo.title(), len(itens), "item(ns)")],
                conclusao=conclusao,
                status_conclusao="atencao" if codigo else "inalterado",
            ),
        )
        return codigo

    if acao == "history":
        eventos = catalogo_mod.ler_historico(pasta_perfil, limite_local)
        itens = [
            (
                f"{e.get('quando', '')} · {e.get('evento', '')}",
                "inalterado",
                [("Detalhe", str(e.get("detalhe") or e.get("pasta") or ""))],
            )
            for e in eventos
        ]
        return emitir(
            {"acao": acao, "eventos": eventos},
            "HISTÓRICO",
            itens,
            f"Histórico: {len(eventos)} evento(s)",
        )
    if acao == "missing":
        pendentes = catalogo_mod.sentinelas(pasta)
        comparacao = comparar_catalogo(pasta, catalogo, workers=trabalhadores, limite=limite_local)
        sumidos: list[Any] = list(comparacao["sumidos_do_disco"])
        itens = [
            (
                f"{os.path.basename(p['pasta'])} · {len(p['ids'])} pendente(s)",
                "atencao",
                [("IDs", ", ".join(p["ids"][:10])), ("Ação", "dzdl retry")],
            )
            for p in pendentes
        ] + [(str(c), "atencao", [("Estado", "sumiu do disco (catálogo)")]) for c in sumidos]
        total = sum(len(p["ids"]) for p in pendentes)
        return emitir(
            {
                "acao": acao,
                "pendencias_sentinela": pendentes,
                "total_pendencias": total,
                "sumidos_do_disco": sumidos,
                "catalogo_malformado": malformado or None,
            },
            "FALTANTES",
            itens,
            f"Faltantes: {total} pendência(s), {len(sumidos)} sumido(s)",
            codigo=1 if (total or sumidos or malformado) else 0,
        )
    if acao == "review":
        dados = catalogo_mod.dados_review(
            pasta,
            catalogo,
            workers=trabalhadores,
            limite=limite_local,
            com_duplicatas=bool(getattr(args, "duplicates", False)),
        )
        dados["acao"] = acao
        dados["catalogo_malformado"] = malformado or None
        relatorio = getattr(args, "report", "") or ""
        gravado = ""
        if relatorio and not dry:
            destino = os.path.abspath(os.path.expanduser(relatorio))
            if os.path.exists(destino) and not getattr(args, "force", False):
                raise DeezerUltraError(f"relatório já existe: {destino} (use --force p/ sobrescrever)")
            conteudo = (
                catalogo_mod.relatorio_review_csv(dados)
                if destino.lower().endswith(".csv")
                else catalogo_mod.relatorio_review_html(dados)
            )
            with open(destino, "w", encoding="utf-8") as fh:
                fh.write(conteudo)
            gravado = destino
        dados["relatorio_gravado"] = gravado or None
        resumo = dados["resumo"]
        itens = [
            (
                "Sem letra",
                "atencao" if resumo["sem_letra"] else "inalterado",
                [("Total", str(len(resumo["sem_letra"])))],
            ),
            (
                "Sem tags",
                "atencao" if resumo["sem_tags"] else "inalterado",
                [("Total", str(len(resumo["sem_tags"])))],
            ),
            (
                "Sem capa",
                "atencao" if resumo["sem_capa"] else "inalterado",
                [("Total", str(len(resumo["sem_capa"])))],
            ),
            (
                "Pendências",
                "atencao" if dados["total_pendencias"] else "inalterado",
                [("Total", str(dados["total_pendencias"]))],
            ),
        ]
        if dados.get("duplicatas"):
            grupos = (
                list(dados["duplicatas"].values())
                if isinstance(dados["duplicatas"], dict)
                else dados["duplicatas"]
            )
            itens.append(
                (
                    "Duplicatas",
                    "atencao",
                    [("Grupos", str(len(grupos)))]
                    + [
                        (
                            f"Grupo {i}",
                            "; ".join(
                                str(c)
                                for c in (
                                    g.get("caminhos") or g.get("arquivos") or [] if isinstance(g, dict) else g
                                )
                            ),
                        )
                        for i, g in enumerate(grupos[:10], 1)
                    ],
                )
            )
        if gravado:
            itens.append(("Relatório", "alterado", [("Arquivo", _curto(gravado))]))
        return emitir(dados, "REVISÃO", itens, f"Revisão: {resumo['arquivos']} arquivo(s) auditados")
    # reconcile
    comparacao = comparar_catalogo(pasta, catalogo, workers=trabalhadores, limite=limite_local)
    pendentes = catalogo_mod.sentinelas(pasta)
    corrigir = bool(getattr(args, "fix", False) or getattr(args, "force", False)) and not dry
    gravado_reconcile = False
    if corrigir:
        entradas = indice_local(pasta, workers=trabalhadores, limite=limite_local)
        _gravar_catalogo_local(
            pasta,
            catalogo_caminho,
            entradas,
            limite=limite_local,
            erros_varredura=list(comparacao["erros_varredura"]),
            existente=catalogo,
            malformado=malformado,
            forcar=bool(getattr(args, "force", False)),
        )
        gravado_reconcile = True
        catalogo_mod.registrar_historico(
            pasta_perfil, "reconcile", pasta=pasta, detalhe=f"{len(entradas)} entrada(s)"
        )
    novos_reconcile: list[Any] = list(comparacao["novos_no_disco"])
    sumidos_reconcile: list[Any] = list(comparacao["sumidos_do_disco"])
    itens = [
        ("Novos no disco", "info", [("Total", str(len(novos_reconcile)))]),
        (
            "Sumidos do disco",
            "atencao" if sumidos_reconcile else "inalterado",
            [("Total", str(len(sumidos_reconcile)))],
        ),
        (
            "Pendências de sentinela",
            "atencao" if pendentes else "inalterado",
            [("Total", str(sum(len(p["ids"]) for p in pendentes)))],
        ),
        (
            "Catálogo",
            "alterado" if gravado_reconcile else "inalterado",
            [
                (
                    "Estado",
                    "reconciliado e gravado" if gravado_reconcile else "só leitura (use --fix p/ gravar)",
                )
            ],
        ),
    ]
    return emitir(
        {
            "acao": acao,
            "novos_no_disco": comparacao["novos_no_disco"],
            "sumidos_do_disco": comparacao["sumidos_do_disco"],
            "pendencias_sentinela": pendentes,
            "gravado": gravado_reconcile,
            "dry_run": dry,
            "catalogo": catalogo_caminho,
            "catalogo_malformado": malformado or None,
        },
        "RECONCILIAR",
        itens,
        "Reconciliar: catálogo gravado" if gravado_reconcile else "Reconciliar: só leitura",
    )


@fronteira_comando
async def _cmd_library_catalogo(
    args: argparse.Namespace,
    settings: settings_mod.Settings,
    pasta: str,
    ap: Apresentacao,
    *,
    trabalhadores: int,
    limite_local: int | None,
) -> int:
    """Fronteira async do catálogo local: corpo (disco/scan) em fio."""
    return await em_fio(
        _cmd_library_catalogo_corpo,
        args,
        settings,
        pasta,
        ap,
        trabalhadores=trabalhadores,
        limite_local=limite_local,
    )


def _cmd_local_corpo(args: argparse.Namespace) -> int:
    if args.comando == "tags" and (getattr(args, "suggest_names", False) or getattr(args, "report", "")):
        # Só leitura desde o início: nem config/checkpoint grava.
        args.dry_run = True
    settings = _settings(args)
    _resolver_ui_layout(args, settings)
    if (
        args.comando == "inspect"
        and not getattr(args, "json", False)
        and not getattr(args, "resumo", False)
        and not getattr(args, "auditar", False)
        and not getattr(args, "comparar", False)
        and not getattr(args, "abrir", "")
        and not getattr(args, "comparar_com", "")
    ):
        from deezer_dl.cli.busca import eh_interativo

        alvo_inspect = os.path.expanduser(getattr(args, "pasta", "") or "")
        if eh_interativo() and (not alvo_inspect or os.path.isdir(alvo_inspect)):
            # Igual qobuz: sem caminho ou com pasta abre o navegador
            # prompt_toolkit p/ escolher a faixa (arquivo inspeciona
            # direto; --resumo/--json/--auditar resumem a pasta).
            # --completo/--espectro valem p/ o arquivo escolhido.
            from deezer_dl.cli.navegador import navegar, pasta_inicial_inspect

            inicial = alvo_inspect or pasta_inicial_inspect(settings.directory)
            escolhido = navegar(inicial, accent=settings.accent_color)
            if not escolhido:
                _linha("Inspect: cancelado")
                return 0
            args.pasta = escolhido
    pasta = _pasta_local(args, settings)
    dry = bool(getattr(args, "dry_run", False))
    quer_json = bool(getattr(args, "json", False))
    limite_local = getattr(args, "limit", None)
    trabalhadores = getattr(args, "max_workers", None) or settings.max_workers
    ap = _apresentacao(settings)
    if args.comando == "library":
        from deezer_dl.ui import retroativos as _retro

        acao = getattr(args, "acao_library", "resumo")
        if acao in ("missing", "history", "review", "reconcile"):
            return _cmd_library_catalogo(
                args, settings, pasta, ap, trabalhadores=trabalhadores, limite_local=limite_local
            )
        resumo_bib = biblioteca_resumo(pasta, workers=trabalhadores, limite=limite_local)
        if quer_json:
            print(
                json.dumps(
                    {"acao": acao, "force": bool(getattr(args, "force", False)), **resumo_bib},
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
            return 1 if resumo_bib.get("erros_varredura") else 0
        if acao in ("formatos", "generos", "anos"):
            fonte_dim = {
                "formatos": sorted(resumo_bib["formatos"].items()),
                "generos": resumo_bib["generos"],
                "anos": resumo_bib["anos"],
            }[acao]
            titulo_dim = {"formatos": "FORMATOS", "generos": "GÊNEROS", "anos": "ANOS"}[acao]
            _retro.emitir(
                ap.painel(
                    titulo_dim,
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Total", len(fonte_dim)),
                        (
                            "Arquivos",
                            _rotulo_truncado(
                                int(resumo_bib["total_arquivos"]), int(resumo_bib["arquivos"]), limite_local
                            ),
                        ),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap,
                    [
                        (str(nome), "inalterado", [("Faixas", f"{total} faixa(s)")])
                        for nome, total in fonte_dim
                    ],
                ),
                ap.resumo(
                    "Resumo",
                    [(titulo_dim.title(), len(fonte_dim), "na biblioteca")],
                    conclusao=f"{titulo_dim.title()}: {len(fonte_dim)}",
                    status_conclusao="alterado",
                ),
            )
            return 1 if resumo_bib.get("erros_varredura") else 0
        if acao == "listar":
            itens_bib = []
            for entrada in indice_local(pasta, workers=trabalhadores, limite=limite_local):
                nome = " — ".join(x for x in (str(entrada["artista"]), str(entrada["titulo"])) if x)
                itens_bib.append(
                    (
                        nome or _nome_musica_artista(str(entrada["caminho"])),
                        "inalterado",
                        [("Arquivo", os.path.basename(str(entrada["caminho"])))],
                    )
                )
            _retro.emitir(
                ap.painel(
                    "BIBLIOTECA",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        (
                            "Arquivos",
                            _rotulo_truncado(int(resumo_bib["total_arquivos"]), len(itens_bib), limite_local),
                        ),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap, itens_bib, total_verificados=int(resumo_bib["total_arquivos"]) or len(itens_bib)
                ),
                ap.resumo(
                    "Resumo",
                    [("Arquivos", len(itens_bib), "faixa(s) na biblioteca")],
                    conclusao=f"Biblioteca: {len(itens_bib)} arquivo(s)",
                    status_conclusao="alterado",
                ),
            )
            return 1 if resumo_bib.get("erros_varredura") else 0
        if acao in ("artistas", "albuns"):
            fonte = resumo_bib["artistas"] if acao == "artistas" else resumo_bib["albuns"]
            titulo_bib = "ARTISTAS" if acao == "artistas" else "ÁLBUNS"
            _retro.emitir(
                ap.painel(
                    titulo_bib,
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Total", len(fonte)),
                        (
                            "Arquivos",
                            _rotulo_truncado(
                                int(resumo_bib["total_arquivos"]), int(resumo_bib["arquivos"]), limite_local
                            ),
                        ),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap,
                    [(nome, "inalterado", [("Faixas", f"{total} faixa(s)")]) for nome, total in fonte],
                ),
                ap.resumo(
                    "Resumo",
                    [(titulo_bib.title(), len(fonte), "na biblioteca")],
                    conclusao=f"{titulo_bib.title()}: {len(fonte)}",
                    status_conclusao="alterado",
                ),
            )
            return 1 if resumo_bib.get("erros_varredura") else 0
        if acao in ("sem-letra", "sem-tags", "sem-capa", "sem-id", "sem-isrc"):
            chave_sem = {
                "sem-letra": "sem_letra",
                "sem-tags": "sem_tags",
                "sem-capa": "sem_capa",
                "sem-id": "sem_id",
                "sem-isrc": "sem_isrc",
            }[acao]
            listas_sem: dict[str, list[str]] = {
                "sem_letra": resumo_bib["sem_letra"],
                "sem_tags": resumo_bib["sem_tags"],
                "sem_capa": resumo_bib["sem_capa"],
                "sem_id": resumo_bib["sem_id"],
                "sem_isrc": resumo_bib["sem_isrc"],
            }
            lista_sem = listas_sem[chave_sem]
            titulo_sem = {
                "sem-letra": "SEM LETRA",
                "sem-tags": "SEM TAGS COMPLETAS",
                "sem-capa": "SEM CAPA",
                "sem-id": "SEM DEEZER_ID",
                "sem-isrc": "SEM ISRC",
            }[acao]
            posicoes_sem = {c: i + 1 for i, c in enumerate(listar_audio(pasta))}
            _retro.emitir(
                ap.painel(
                    titulo_sem,
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Arquivos", len(lista_sem)),
                        (
                            "Examinados",
                            _rotulo_truncado(
                                int(resumo_bib["total_arquivos"]), int(resumo_bib["arquivos"]), limite_local
                            ),
                        ),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(
                    ap,
                    [
                        (_nome_musica_artista(caminho), "atencao", [("Resultado", titulo_sem.lower())])
                        for caminho in lista_sem
                    ],
                    total_verificados=int(resumo_bib["total_arquivos"]) or len(lista_sem),
                    indices=[posicoes_sem.get(c, i + 1) for i, c in enumerate(lista_sem)],
                ),
                ap.resumo(
                    "Resumo",
                    [("Arquivos", len(lista_sem), titulo_sem.lower())],
                    conclusao=f"{titulo_sem.title()}: {len(lista_sem)} arquivo(s)",
                    status_conclusao="atencao" if lista_sem else "inalterado",
                    comando=(
                        "dzdl "
                        + (f"--perfil {_citar_arg(args.perfil)} " if getattr(args, "perfil", "") else "")
                        + f"{'lyrics' if acao == 'sem-letra' else 'tags'} {_citar_arg(pasta)}"
                    )
                    if lista_sem
                    else "",
                    rotulo_comando="Para corrigir",
                ),
            )
            return 1 if resumo_bib.get("erros_varredura") else 0
        dados_bib = resumo_bib
        _retro.emitir(
            ap.painel(
                "BIBLIOTECA",
                pares=[
                    ("Pasta", _curto(pasta)),
                    (
                        "Arquivos",
                        _rotulo_truncado(
                            int(cast(Any, dados_bib["total_arquivos"])),
                            int(cast(Any, dados_bib["arquivos"])),
                            limite_local,
                        ),
                    ),
                    ("Tamanho", f"{int(str(dados_bib['bytes'])) / 1e9:.2f} GB".replace(".", ",")),
                    ("Álbuns", str(len(resumo_bib["albuns"]))),
                    ("Artistas", str(len(resumo_bib["artistas"]))),
                    ("Formatos", ", ".join(f"{k} ×{v}" for k, v in resumo_bib["formatos"].items()) or "-"),
                    ("Explícitas", str(resumo_bib["explicitas"])),
                ],
            ),
            ap.resumo(
                "Resumo",
                [
                    ("Sem letra", len(resumo_bib["sem_letra"]), "arquivo(s)"),
                    ("Sem tags", len(resumo_bib["sem_tags"]), "arquivo(s)"),
                    ("Sem capa", len(resumo_bib["sem_capa"]), "arquivo(s)"),
                    ("Sem DEEZER_ID", len(resumo_bib["sem_id"]), "arquivo(s)"),
                ],
                conclusao=f"Biblioteca: {dados_bib['arquivos']} arquivo(s)",
                status_conclusao="alterado",
                comando=(
                    "dzdl library [listar|artistas|albuns|sem-letra|sem-tags|sem-capa|"
                    "sem-id|sem-isrc|formatos|generos|anos]"
                ),
                rotulo_comando="Ações",
            ),
        )
    elif args.comando == "stats":
        from deezer_dl.ui import retroativos as _retro

        dados_stats = stats(pasta, limite=limite_local, workers=trabalhadores)
        formatos_stats: dict[str, int] = dados_stats["formatos"]
        if quer_json:
            print(json.dumps(dados_stats, ensure_ascii=False, indent=2))
            return 1 if dados_stats.get("erros_varredura") else 0
        else:
            blocos_stats: list = [
                ap.painel(
                    "ESTATÍSTICAS",
                    pares=[
                        ("Pasta", _curto(str(dados_stats["pasta"]))),
                        (
                            "Arquivos",
                            _rotulo_truncado(
                                int(cast(Any, dados_stats["total_arquivos"])),
                                int(cast(Any, dados_stats["arquivos"])),
                                limite_local,
                            ),
                        ),
                        ("Tamanho", f"{int(str(dados_stats['bytes'])) / 1e9:.2f} GB".replace(".", ",")),
                        ("Formatos", ", ".join(f"{k} ×{v}" for k, v in formatos_stats.items()) or "-"),
                    ],
                )
            ]
            fontes_stats: list[tuple[str, Any]] = [
                ("artistas", dados_stats["artistas_lista"]),
                ("generos", dados_stats["generos"]),
                ("anos", dados_stats["anos"]),
            ]
            for flag_stats, fonte_stats in fontes_stats:
                if not getattr(args, flag_stats, False):
                    continue
                blocos_stats.append(ap.legenda_cores())
                itens_stats = [
                    (str(nome), "inalterado", [("Faixas", f"{total} faixa(s)")])
                    for nome, total in fonte_stats[:20]
                ]
                if len(fonte_stats) > 20:
                    itens_stats.append(
                        (f"e mais {len(fonte_stats) - 20}", "info", [("Resultado", "lista cortada em 20")])
                    )
                blocos_stats.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        itens_stats,
                        total_verificados=len(fonte_stats),
                        indices=[*range(1, min(20, len(fonte_stats)) + 1), len(fonte_stats)]
                        if len(fonte_stats) > 20
                        else None,
                    )
                )
            blocos_stats.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Arquivos", dados_stats["arquivos"], "na biblioteca"),
                        ("Álbuns", dados_stats["albuns"], "álbum(ns)"),
                        ("Artistas", dados_stats["artistas"], "artista(s)"),
                        ("Sem capa", dados_stats["sem_capa"], "arquivo(s)"),
                        ("Sem letra", dados_stats["sem_letra"], "arquivo(s)"),
                    ],
                    conclusao=f"Estatísticas: {dados_stats['arquivos']} arquivo(s)",
                    status_conclusao="alterado",
                )
            )
            _retro.emitir(*blocos_stats)
            return 1 if dados_stats.get("erros_varredura") else 0
    elif args.comando == "scan":
        from deezer_dl.ui import retroativos as _retro

        catalogo_caminho = os.path.expanduser(getattr(args, "catalogo", "") or "") or os.path.join(
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "catalogo-local.json"
        )
        catalogo, catalogo_malformado = _ler_catalogo_local(catalogo_caminho)
        gravar_scan = bool(getattr(args, "gravar", False))
        if catalogo_malformado and not (gravar_scan and getattr(args, "force", False) and not dry):
            raise DeezerUltraError(
                catalogo_malformado
                + "; nada gravado (confira o arquivo ou use scan --gravar --force p/ backup e recriar)"
            )
        comparacao = comparar_catalogo(pasta, catalogo, workers=trabalhadores, limite=limite_local)
        gravado_scan = False
        backup_scan = ""
        total_catalogo_scan = len(catalogo or [])
        if gravar_scan and not dry:
            mesclado_scan, backup_scan = _gravar_catalogo_local(
                pasta,
                catalogo_caminho,
                comparacao["entradas"],
                limite=limite_local,
                erros_varredura=comparacao.get("erros_varredura"),
                existente=catalogo,
                malformado=catalogo_malformado,
                forcar=bool(getattr(args, "force", False)),
            )
            total_catalogo_scan = len(mesclado_scan)
            gravado_scan = True
        if quer_json:
            saida_scan = {k: v for k, v in comparacao.items() if k != "entradas"}
            saida_scan["arquivos_lista"] = [str(e["caminho"]) for e in comparacao["entradas"]]
            saida_scan["catalogo_caminho"] = catalogo_caminho
            saida_scan["gravado"] = gravado_scan
            saida_scan["dry_run"] = dry
            saida_scan["catalogo_total"] = total_catalogo_scan
            saida_scan["catalogo_malformado"] = catalogo_malformado or None
            saida_scan["catalogo_backup"] = backup_scan or None
            print(json.dumps(saida_scan, ensure_ascii=False, indent=2))
            return 1 if comparacao.get("erros_varredura") else 0
        else:
            blocos_scan: list = [
                ap.painel(
                    "SCAN DISCO X CATÁLOGO",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        (
                            "Áudios",
                            _rotulo_truncado(
                                int(comparacao["total_arquivos"]),
                                int(comparacao["arquivos"]),
                                limite_local,
                            ),
                        ),
                        (
                            "Formatos",
                            ", ".join(f"{k} ×{v}" for k, v in comparacao["formatos"].items()) or "-",
                        ),
                        (
                            "Catálogo",
                            f"{total_catalogo_scan} entrada(s) em {_curto(catalogo_caminho)}",
                        ),
                    ],
                ),
                ap.legenda_cores(),
            ]
            if getattr(args, "sem_id", False) and comparacao["sem_id"]:
                pos_sem = {c: i + 1 for i, c in enumerate(listar_audio(pasta))}
                blocos_scan.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (_nome_musica_artista(str(c)), "atencao", [("Resultado", "sem DEEZER_ID")])
                            for c in comparacao["sem_id"]
                        ],
                        total_verificados=int(comparacao["total_arquivos"]) or len(comparacao["sem_id"]),
                        indices=[pos_sem.get(str(c), i + 1) for i, c in enumerate(comparacao["sem_id"])],
                    )
                )
            if catalogo is None:
                blocos_scan.append(
                    ap.resumo(
                        "Resumo",
                        [
                            ("Catálogo", 0, "sem catálogo local"),
                            ("Sem DEEZER_ID", len(comparacao["sem_id"]), "arquivo(s)"),
                        ],
                        conclusao="Scan: sem catálogo local p/ comparar",
                        status_conclusao="atencao",
                        comando=(f"dzdl scan {_citar_arg(pasta)} --gravar" if not gravado_scan else ""),
                        rotulo_comando="Para criar",
                    )
                )
            else:
                catalogo_por_caminho = {str(e.get("caminho") or ""): e for e in catalogo or []}
                for titulo_scan, caminhos_scan in (
                    ("NOVOS NO DISCO", comparacao["novos_no_disco"]),
                    ("SUMIDOS DO DISCO", comparacao["sumidos_do_disco"]),
                ):
                    if caminhos_scan:
                        blocos_scan.append(ap.painel(titulo_scan, pares=[("Arquivos", len(caminhos_scan))]))
                        itens_scan = []
                        posicoes_scan = {c: i + 1 for i, c in enumerate(listar_audio(pasta))}
                        for c in caminhos_scan:
                            entrada_cat = catalogo_por_caminho.get(str(c), {})
                            nome_cat = " - ".join(
                                x
                                for x in (
                                    str(entrada_cat.get("artista") or ""),
                                    str(entrada_cat.get("titulo") or ""),
                                )
                                if x
                            )
                            itens_scan.append(
                                (
                                    nome_cat or _nome_musica_artista(str(c)),
                                    "atencao",
                                    [
                                        ("Resultado", titulo_scan.lower()),
                                        ("Pasta", _curto(os.path.dirname(str(c)), pasta) or "."),
                                    ],
                                )
                            )
                        blocos_scan.extend(
                            _retro.blocos_itens_simples(
                                ap,
                                itens_scan,
                                total_verificados=(
                                    len(caminhos_scan)
                                    if titulo_scan == "SUMIDOS DO DISCO"
                                    else int(comparacao["total_arquivos"]) or len(caminhos_scan)
                                ),
                                indices=(
                                    list(range(1, len(caminhos_scan) + 1))
                                    if titulo_scan == "SUMIDOS DO DISCO"
                                    else [
                                        posicoes_scan.get(str(c), i + 1) for i, c in enumerate(caminhos_scan)
                                    ]
                                ),
                            )
                        )
                blocos_scan.append(
                    ap.resumo(
                        "Resumo",
                        [
                            ("Novos", len(comparacao["novos_no_disco"]), "no disco"),
                            ("Sumidos", len(comparacao["sumidos_do_disco"]), "do disco"),
                            ("Sem DEEZER_ID", len(comparacao["sem_id"]), "arquivo(s)"),
                            ("Sem ISRC", len(comparacao["sem_isrc"]), "arquivo(s)"),
                        ],
                        conclusao=f"Scan: {comparacao['arquivos']} áudio(s) conferido(s)",
                        status_conclusao="atencao"
                        if comparacao["novos_no_disco"] or comparacao["sumidos_do_disco"]
                        else "alterado",
                    )
                )
            _retro.emitir(*blocos_scan)
            return 1 if comparacao.get("erros_varredura") else 0
    elif args.comando == "duplicates":
        por_isrc = bool(getattr(args, "por_isrc", False))
        diario_dup = os.path.join(pasta, "_duplicatas", ".diario.jsonl")
        from deezer_dl.ui import retroativos as _retro

        if getattr(args, "desfazer", False) or getattr(args, "undo", False):
            devolvidos_dup, erros_dup = _desfazer_duplicatas(diario_dup, dry_run=dry, limite=limite_local)
            if quer_json:
                print(
                    json.dumps(
                        {
                            "devolvidos": devolvidos_dup,
                            "erros": erros_dup,
                            "limite": limite_local,
                            "dry_run": dry,
                        },
                        ensure_ascii=False,
                    )
                )
                return 1 if erros_dup else 0
            blocos_undo_dup: list = []
            if erros_dup:
                blocos_undo_dup.append(ap.legenda_cores())
                blocos_undo_dup.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [("Erro", "erro", [erro]) for erro in erros_dup],
                        total_verificados=len(erros_dup),
                    )
                )
            blocos_undo_dup.append(
                ap.resumo(
                    "Resumo",
                    [("Devolvidos", devolvidos_dup, "arquivo(s)"), ("Erros", len(erros_dup), "arquivo(s)")],
                    conclusao=f"Duplicatas: {devolvidos_dup} arquivo(s) {'seriam devolvidos' if dry else 'devolvido(s)'}",
                    status_conclusao="atencao" if erros_dup else "alterado",
                )
            )
            _retro.emitir(*blocos_undo_dup)
            return 1 if erros_dup else 0
        todos_dup, erros_varredura_dup = listar_audio_com_erros(pasta)
        dups = duplicatas(pasta, por_isrc=por_isrc, workers=trabalhadores, limite=limite_local)
        movidos_dup = 0
        detalhes_dup: dict[str, object] = {}
        if getattr(args, "mover", False):
            # Só --mover move; --force sozinho é leitura sem prompt.
            movidos_dup = _mover_duplicatas(pasta, dups, diario_dup, dry_run=dry, detalhes=detalhes_dup)
        erros_dup = [str(e) for e in cast(Any, detalhes_dup.get("erros", []))]
        # Mantido é a cópia fora de _duplicatas (mesma escolha do
        # --mover): cópia já movida nunca é a mantida e a da
        # biblioteca nunca vira sobra no relatório (devin PR #15).
        mantidos_dup = {}
        for chave, caminhos in dups.items():
            fora_dup = [c for c in caminhos if "_duplicatas" not in c.split(os.sep)]
            mantidos_dup[chave] = max(fora_dup, key=_pontuacao_mantido) if fora_dup else ""

        if quer_json:
            print(
                json.dumps(
                    {
                        "grupos": dups,
                        "total_grupos": len(dups),
                        "mantidos": mantidos_dup,
                        "movidas": movidos_dup,
                        "erros": erros_dup,
                        "erros_varredura": erros_varredura_dup,
                        "examinados": min(len(todos_dup), limite_local)
                        if limite_local is not None
                        else len(todos_dup),
                        "total_arquivos": len(todos_dup),
                        "truncado": bool(limite_local is not None and len(todos_dup) > limite_local),
                        "limite": limite_local,
                        "dry_run": dry,
                        "por_isrc": por_isrc,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if erros_dup or erros_varredura_dup else 0
        else:
            blocos_dup: list = [
                ap.painel(
                    "DUPLICATAS",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Critério", "ISRC" if por_isrc else "conteúdo"),
                        ("Grupos", f"{len(dups)} grupo(s)"),
                        (
                            "Arquivos",
                            _rotulo_truncado(
                                len(todos_dup),
                                min(len(todos_dup), limite_local)
                                if limite_local is not None
                                else len(todos_dup),
                                limite_local,
                            ),
                        ),
                        ("Modo", "simulação (nada movido)" if dry else "conferência"),
                    ],
                ),
                ap.legenda_cores(),
            ]
            posicoes_dup = {c: i + 1 for i, c in enumerate(listar_audio(pasta))}
            for chave, caminhos in sorted(dups.items()):
                blocos_dup.append(ap.painel("GRUPO", pares=[("Chave", chave), ("Arquivos", len(caminhos))]))
                mantido = mantidos_dup.get(chave, "")
                itens_dup = []
                for caminho in caminhos:
                    if "_duplicatas" in caminho.split(os.sep):
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "inalterado",
                                [
                                    ("Resultado", "já em _duplicatas"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                    elif caminho == mantido:
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "inalterado",
                                [
                                    ("Resultado", "mantido"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                    else:
                        itens_dup.append(
                            (
                                _nome_musica_artista(caminho),
                                "atencao",
                                [
                                    ("Resultado", "sobra"),
                                    ("Pasta", _curto(os.path.dirname(caminho), pasta) or "."),
                                ],
                            )
                        )
                blocos_dup.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        itens_dup,
                        total_verificados=len(todos_dup) or len(caminhos),
                        indices=[posicoes_dup.get(c, i + 1) for i, c in enumerate(caminhos)],
                    )
                )
            if erros_dup:
                blocos_dup.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [("Erro", "erro", [erro]) for erro in erros_dup],
                        total_verificados=len(erros_dup),
                    )
                )
            blocos_dup.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Grupos", len(dups), "grupo(s) de duplicatas"),
                        (
                            "Sobras",
                            sum(max(0, len(c) - 1) for c in dups.values()),
                            "arquivo(s) além do mantido",
                        ),
                        ("Movidas", movidos_dup, "sobra(s) p/ _duplicatas"),
                    ],
                    conclusao=f"Duplicatas: {len(dups)} grupo(s) encontrado(s)",
                    comando=(
                        "dzdl "
                        + (f"--perfil {_citar_arg(args.perfil)} " if getattr(args, "perfil", "") else "")
                        + f"duplicates {_citar_arg(pasta)} --desfazer"
                    )
                    if movidos_dup and not dry
                    else "",
                    rotulo_comando="Para desfazer",
                )
            )
            _retro.emitir(*blocos_dup)
            return 1 if erros_dup or erros_varredura_dup else 0
    elif args.comando == "artists":
        from deezer_dl.ui import retroativos as _retro

        todos_artistas, erros_varredura_art = listar_audio_com_erros(pasta)
        lista = artistas(pasta, workers=trabalhadores, limite=limite_local)
        minimo_art = int(getattr(args, "minimo", 1) or 1)
        lista_sem_minimo = lista
        lista = [(nome, total) for nome, total in lista if total >= minimo_art]
        examinados_art = (
            min(len(todos_artistas), limite_local) if limite_local is not None else len(todos_artistas)
        )
        truncado_art = limite_local is not None and len(todos_artistas) > limite_local
        if getattr(args, "ordenar", "faixas") == "nome":
            lista = sorted(lista, key=lambda item: item[0].lower())
        conta: list[str] = []
        aviso_conta = ""
        # Leitura: --force é no-op documentado e nunca vence
        # --sem-sincronizar (force não substitui flag explícita).
        if truncado_art:
            aviso_conta = (
                f"vista parcial (--limit {limite_local} de {len(todos_artistas)} arquivo(s)); "
                "--minimo pode esconder artista fora do recorte"
            )
        if not getattr(args, "sem_sincronizar", False) and auth.tem_login(_pasta_perfil(args)):
            try:
                conta = [a.titulo for a in _cliente(args, settings).favoritos_artistas() if a.titulo]
            except Exception as exc:
                conta = []
                aviso_conta = f"favoritos da conta indisponíveis: {exc}"
            if not conta and not aviso_conta:
                aviso_conta = "favoritos da conta indisponíveis nesta sessão; só biblioteca local"
        # Conta sem duplicar caixa: "ARTISTA" favorito = "Artista" local.
        _vistos_conta: set[str] = set()
        conta_unica: list[str] = []
        for nome_conta in conta:
            chave_conta = nome_conta.casefold()
            if chave_conta not in _vistos_conta:
                _vistos_conta.add(chave_conta)
                conta_unica.append(nome_conta)
        conta = conta_unica
        # Checklist sincronizado igual ao qobuz: importar os [x] p/ o
        # estado local e/ou exportar a lista atual refletindo o estado.
        from deezer_dl.biblioteca import catalogo as _catalogo_art

        _perfil_art = _pasta_perfil(args) or settings_mod.pasta_config_padrao()
        if getattr(args, "sincronizar_checklist", "") and not dry:
            _arquivo_checklist = os.path.expanduser(args.sincronizar_checklist)
            try:
                with open(_arquivo_checklist, encoding="utf-8") as _fh_checklist:
                    _catalogo_art.sincronizar_checklist(_perfil_art, _fh_checklist.read())
            except OSError as exc:
                raise DeezerUltraError(f"checklist não lida: {_arquivo_checklist}: {exc}") from exc
        _estado_checklist = _catalogo_art.estado_checklist(_perfil_art)
        if getattr(args, "checklist", "") and not dry:
            _nomes_checklist = sorted({nome for nome, _t in lista} | set(conta), key=str.lower)
            _destino_checklist = os.path.abspath(os.path.expanduser(args.checklist))
            if os.path.exists(_destino_checklist) and not getattr(args, "force", False):
                raise DeezerUltraError(
                    f"checklist já existe: {_destino_checklist} (use --force p/ sobrescrever)"
                )
            with open(_destino_checklist, "w", encoding="utf-8") as _fh_saida:
                _fh_saida.write(_catalogo_art.exportar_checklist(_nomes_checklist, _estado_checklist))
            if quer_json:
                print(
                    json.dumps(
                        {
                            "checklist": _destino_checklist,
                            "artistas": len(_nomes_checklist),
                            "conferidos": sum(
                                1 for n in _nomes_checklist if _estado_checklist.get(n.casefold())
                            ),
                        },
                        ensure_ascii=False,
                    )
                )
                return 1 if erros_varredura_art else 0
            _linha(f"Checklist: {_destino_checklist} ({len(_nomes_checklist)} artista(s))")
            return 1 if erros_varredura_art else 0
        if getattr(args, "modo", "alfabetica") == "sorteio":
            import random

            _por_chave = {nome.casefold(): nome for nome, _t in lista}
            for nome_conta in conta:
                _por_chave.setdefault(nome_conta.casefold(), nome_conta)
            nomes = sorted(_por_chave.values(), key=str.lower)
            if quer_json:
                print(
                    json.dumps(
                        {
                            "sorteado": random.choice(nomes) if nomes else None,
                            "aviso": aviso_conta or None,
                            "total_arquivos": len(todos_artistas),
                            "examinados": examinados_art,
                            "truncado": truncado_art,
                            "limite": limite_local,
                            "minimo": minimo_art,
                            "erros_varredura": erros_varredura_art,
                        },
                        ensure_ascii=False,
                    )
                )
            elif nomes:
                sorteado = random.choice(nomes)
                _retro.emitir(
                    ap.painel("ARTISTA SORTEADO", pares=[("Artista", sorteado)]),
                    ap.resumo(
                        "Resumo",
                        [("Candidatos", len(nomes), "artista(s)")],
                        conclusao=f"Artista sorteado p/ conferir: {sorteado}",
                        status_conclusao="alterado",
                    ),
                )
            else:
                _retro.emitir(
                    ap.resumo(
                        "Resumo",
                        [("Candidatos", 0, "artista(s)")],
                        conclusao="Artists: nenhum artista na biblioteca/conta p/ sortear",
                        status_conclusao="atencao",
                    )
                )
            return 1 if erros_varredura_art else 0
        if quer_json:
            print(
                json.dumps(
                    {
                        "biblioteca": lista,
                        "conta": conta,
                        "conferidos": sorted(
                            nome for nome, _t in lista if _estado_checklist.get(nome.casefold())
                        ),
                        "aviso": aviso_conta or None,
                        "total_arquivos": len(todos_artistas),
                        "examinados": examinados_art,
                        "truncado": truncado_art,
                        "limite": limite_local,
                        "minimo": minimo_art,
                        "artistas_antes_minimo": len(lista_sem_minimo),
                        "erros_varredura": erros_varredura_art,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if erros_varredura_art else 0
        else:
            _locais_chave = {nome.casefold() for nome, _t in lista}
            itens_artistas = [
                (nome, "inalterado", [("Faixas", f"{total} faixa(s)")]) for nome, total in lista
            ] + [
                (nome, "info", [("Origem", "favorito da conta")])
                for nome in conta
                if nome.casefold() not in _locais_chave
            ]
            blocos_artistas: list = [
                ap.painel(
                    "ARTISTAS",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Arquivos", _rotulo_truncado(len(todos_artistas), examinados_art, limite_local)),
                        ("Biblioteca", len(lista)),
                        ("Conta", len(conta)),
                        ("Mínimo", minimo_art),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(ap, itens_artistas),
            ]
            if aviso_conta:
                # Erro/aviso antes do resumo: resumo é sempre o fim.
                blocos_artistas.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [("Conta Deezer", "atencao", [aviso_conta])],
                        total_verificados=len(itens_artistas) + 1,
                        indices=[len(itens_artistas) + 1],
                    )
                )
            blocos_artistas.append(
                ap.resumo(
                    "Resumo",
                    [("Artistas", len(itens_artistas), "na biblioteca/conta")],
                    conclusao=f"Artistas: {len(itens_artistas)}",
                    status_conclusao="atencao" if aviso_conta else "inalterado",
                )
            )
            _retro.emitir(*blocos_artistas)
            return 1 if erros_varredura_art else 0
    elif args.comando == "inspect":
        from deezer_dl.biblioteca.inspect_detalhe import (
            detalhe_arquivo,
            espectro_detalhado,
            grafico_espectro_html,
            integridade_volume,
            link_destino,
            qualidade_real,
        )
        from deezer_dl.biblioteca.local import _primeira, _tags, auditar_arquivo
        from deezer_dl.cli.navegador import caminho_curto
        from deezer_dl.ui import retroativos as _retro

        # --abrir: pasta (legado) ou link gravado; JSON continua puro
        # (resultado vai em campo, aviso humano no stderr).
        abrir_destino = str(getattr(args, "abrir", "") or "")
        resultado_abrir: dict[str, object] | None = None
        erro_abrir = ""
        if abrir_destino:
            alvo_abrir = ""
            if abrir_destino == "pasta":
                alvo_abrir = pasta if os.path.isdir(pasta) else os.path.dirname(os.path.abspath(pasta))
            elif os.path.isfile(pasta):
                alvo_abrir = link_destino(pasta, abrir_destino)
                if not alvo_abrir:
                    erro_abrir = (
                        f"este arquivo não tem o link '{abrir_destino}'; "
                        "rode dzdl tags nele p/ gravar os links"
                    )
            else:
                erro_abrir = f"--abrir {abrir_destino} precisa de um arquivo, não de uma pasta"
            if alvo_abrir and not dry:
                try:
                    import shutil
                    import subprocess

                    if paths_mod.eh_ios() and abrir_destino == "pasta":
                        resultado_abrir = {
                            "destino": abrir_destino,
                            "alvo": alvo_abrir,
                            "aberto": False,
                            "motivo": "iOS/a-Shell: a pasta já está no aparelho",
                        }
                    elif os.name == "nt":
                        # startfile só existe no Windows (ramo os.name == "nt").
                        cast(Any, os).startfile(alvo_abrir)
                        resultado_abrir = {"destino": abrir_destino, "alvo": alvo_abrir, "aberto": True}
                    else:
                        abridor = (
                            "open"
                            if sys.platform == "darwin" or paths_mod.eh_ios()
                            else "termux-open"
                            if shutil.which("termux-open")
                            else "xdg-open"
                        )
                        subprocess.Popen([abridor, alvo_abrir])
                        resultado_abrir = {"destino": abrir_destino, "alvo": alvo_abrir, "aberto": True}
                except OSError as exc:
                    erro_abrir = f"não consegui abrir {alvo_abrir}: {exc}"
            elif alvo_abrir:
                resultado_abrir = {
                    "destino": abrir_destino,
                    "alvo": alvo_abrir,
                    "aberto": False,
                    "motivo": "dry-run: nada aberto",
                }
            if erro_abrir and not quer_json:
                _aviso(f"Inspect: {erro_abrir}", erro=True)
            elif resultado_abrir and resultado_abrir.get("aberto") and not quer_json:
                _linha(f"Inspect: aberto: {resultado_abrir['alvo']}")

        unico = os.path.isfile(pasta)
        todos_inspect, erros_varredura_inspect = listar_audio_com_erros(pasta)
        if unico and not todos_inspect:
            todos_inspect = [pasta]
        total_inspect = len(todos_inspect)
        alvos = todos_inspect[:limite_local] if limite_local is not None else todos_inspect
        truncado_inspect = limite_local is not None and total_inspect > limite_local
        if not alvos:
            if quer_json:
                print(
                    json.dumps(
                        {
                            "arquivos": [],
                            "erros": [],
                            "comparacao": [],
                            "total_arquivos": 0,
                            "examinados": 0,
                            "truncado": False,
                            "limite": limite_local,
                            "erros_varredura": erros_varredura_inspect,
                            "abrir": resultado_abrir,
                            "erro_abrir": erro_abrir or None,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                _retro.emitir(
                    ap.resumo(
                        "Resumo",
                        [("Arquivos", 0, "áudio(s) na pasta")],
                        conclusao=f"Inspect: 0 arquivo(s) de áudio em {caminho_curto(pasta)}",
                        status_conclusao="atencao",
                    )
                )
            return 1 if erro_abrir or erros_varredura_inspect else 0
        quer_auditar = bool(getattr(args, "auditar", False) or getattr(args, "force", False))
        quer_completo = bool(getattr(args, "completo", False))
        # Igual qobuz: arquivo (ou escolhido no navegador) detalhado
        # por padrão, espectro incluído; pasta resume/audita e só
        # faz espectro de todos com --espectro explícito (custo).
        detalhado = unico or quer_completo
        quer_espectro = not getattr(args, "sem_espectro", False) and (
            unico or bool(getattr(args, "espectro", False))
        )

        def _inspecionar_um(caminho: str) -> tuple[str, dict[str, object] | None, str]:
            try:
                dados_um = inspecionar(caminho)
                tags_um = _tags(caminho)
                from deezer_dl.nucleo.explicito import advisory_de_tags as _advisory_um

                dados_um["explicita"] = _advisory_um(tags_um)
                dados_um["deezer_id"] = _primeira(tags_um, "deezer_id")
                dados_um["isrc"] = _primeira(tags_um, "isrc")
                dados_um["problemas"] = auditar_arquivo(caminho, dados_um)
                if detalhado or quer_auditar:
                    detalhe = detalhe_arquivo(caminho, dados_um)
                    if detalhado:
                        dados_um["detalhe"] = detalhe
                    dados_um["auditoria_qualidade"] = detalhe["auditoria_qualidade"]
                if quer_completo:
                    dados_um["integridade"] = integridade_volume(
                        caminho, ffmpeg_location=settings.ffmpeg_location
                    )
                if quer_espectro:
                    dados_um["espectro"] = espectro_detalhado(
                        caminho, dados_um, ffmpeg_location=settings.ffmpeg_location
                    )
                return caminho, dados_um, ""
            except Exception as exc:  # um arquivo ruim não derruba o resumo
                return caminho, None, str(exc)

        inspecionados = _paralelo_limite(alvos, _inspecionar_um, trabalhadores)
        erros_inspect: list[tuple[str, str]] = []
        resultados: list[dict[str, object]] = []
        for caminho, dados, erro in inspecionados:
            if dados is None:
                exibido_erro = (
                    os.path.relpath(caminho, pasta) if os.path.isdir(pasta) else os.path.basename(caminho)
                )
                erros_inspect.append((exibido_erro, erro))
            else:
                resultados.append(dados)

        # Comparação: segundo arquivo/pasta por caminho relativo
        # (basename repetido em subpastas não colide); sem segundo,
        # simula o retag do catálogo igual ao qobuz (só leitura).
        comparacao_inspect: list[dict[str, Any]] = []
        erros_comparacao: list[str] = []
        if getattr(args, "comparar", False):
            outro = os.path.expanduser(getattr(args, "comparar_com", "") or "")
            if outro:
                if not os.path.exists(outro):
                    raise DeezerUltraError("inspect --comparar: segundo arquivo/pasta não encontrado")
                outro_abs = os.path.abspath(outro)
                alvos_outro, erros_outro = listar_audio_com_erros(outro_abs)
                if os.path.isfile(outro_abs) and not alvos_outro:
                    alvos_outro = [outro_abs]
                erros_comparacao.extend(erros_outro)
                raiz_outro = outro_abs if os.path.isdir(outro_abs) else os.path.dirname(outro_abs)
                raiz_local = pasta if os.path.isdir(pasta) else os.path.dirname(pasta)

                def _chave_rel(caminho: str, raiz: str) -> str:
                    import unicodedata

                    return unicodedata.normalize("NFC", os.path.relpath(caminho, raiz)).casefold()

                dados_outro: dict[str, dict[str, object]] = {}
                for caminho_outro in alvos_outro:
                    try:
                        dados_par = inspecionar(caminho_outro)
                        tags_par = _tags(caminho_outro)
                        dados_par["deezer_id"] = _primeira(tags_par, "deezer_id")
                        dados_par["isrc"] = _primeira(tags_par, "isrc")
                        dados_outro[_chave_rel(caminho_outro, raiz_outro)] = dados_par
                    except Exception as exc:
                        erros_comparacao.append(f"{caminho_outro}: {exc}")
                for caminho, dados, _erro in inspecionados:
                    if dados is None:
                        continue
                    par = dados_outro.get(_chave_rel(caminho, raiz_local))
                    if par is None and len(alvos) == 1 and len(alvos_outro) == 1:
                        par = next(iter(dados_outro.values()), None)
                    if par is None:
                        comparacao_inspect.append({"arquivo": caminho, "diff": ["sem par no outro lado"]})
                        continue
                    diffs = [
                        f"{campo}: {dados.get(campo)!r} != {par.get(campo)!r}"
                        for campo in (
                            "formato",
                            "artista",
                            "sample_rate",
                            "bit_depth",
                            "bitrate",
                            "canais",
                            "tem_capa",
                            "tem_letra",
                            "deezer_id",
                            "isrc",
                        )
                        if dados.get(campo) != par.get(campo)
                    ]
                    # Título/álbum comparam a tag GRAVADA: a exibição
                    # normalizada (🅴 último token, nunca [E]) não
                    # pode esconder diferença real de marcador
                    # (devin PR #101); o diff não reproduz [E].
                    tags_local = _tags(caminho)
                    tags_outro = _tags(str(par.get("caminho") or ""))
                    for campo, chave in (("titulo", "title"), ("album", "album")):
                        if dados.get(campo) != par.get(campo):
                            diffs.append(f"{campo}: {dados.get(campo)!r} != {par.get(campo)!r}")
                        elif _primeira(tags_local, chave) != _primeira(tags_outro, chave):
                            diffs.append(
                                f"{campo}: marcador gravado difere "
                                f"(exibição normalizada igual: {dados.get(campo)!r})"
                            )
                    comparacao_inspect.append({"arquivo": caminho, "diff": diffs})
            else:
                detalhes_sim: dict[str, list[tuple[str, list[str]]]] = {}
                com_id = [c for c in alvos if _primeira(_tags(c), "deezer_id")]
                sem_id = [c for c in alvos if c not in set(com_id)]
                for caminho_sem in sem_id:
                    comparacao_inspect.append(
                        {
                            "arquivo": caminho_sem,
                            "diff": ["sem DEEZER_ID: catálogo não casa este arquivo"],
                        }
                    )
                if com_id:
                    _alt, erros_sim, _grupos = _tags_catalogo_retroativas(
                        args,
                        settings,
                        pasta if os.path.isdir(pasta) else os.path.dirname(pasta),
                        com_id,
                        multi=settings.multi_value_tags,
                        dry_run=True,
                        omitir=(),
                        trabalhadores=trabalhadores,
                        detalhes=detalhes_sim,
                    )
                    erros_comparacao.extend(erros_sim)
                    diffs_por_rel = {rel: diffs for itens in detalhes_sim.values() for rel, diffs in itens}
                    for caminho_id in com_id:
                        rel = (
                            _curto(caminho_id, pasta)
                            if os.path.isdir(pasta)
                            else os.path.basename(caminho_id)
                        )
                        comparacao_inspect.append({"arquivo": caminho_id, "diff": diffs_por_rel.get(rel, [])})
        elif getattr(args, "comparar_com", ""):
            raise DeezerUltraError("inspect: segundo caminho só com --comparar (nada foi ignorado)")

        # Gráfico do espectro: só arquivo único no terminal (não em
        # JSON/dry-run), ao lado do áudio, caminho no relatório.
        grafico = ""
        if unico and quer_espectro and not quer_json and not dry and resultados:
            espectro_um = resultados[0].get("espectro")
            if isinstance(espectro_um, dict) and espectro_um.get("disponivel"):
                try:
                    grafico = grafico_espectro_html(pasta, espectro_um)
                except OSError as exc:
                    erros_inspect.append((os.path.basename(pasta), f"gráfico não gravado: {exc}"))

        formatos_inspect: dict[str, int] = {}
        for dados in resultados:
            formatos_inspect[str(dados["formato"])] = formatos_inspect.get(str(dados["formato"]), 0) + 1
        com_letra = sum(1 for dados in resultados if dados["tem_letra"])
        com_capa = sum(1 for dados in resultados if dados.get("tem_capa"))
        com_problemas = sum(1 for dados in resultados if dados.get("problemas"))
        duracao_total = sum(float(str(d.get("duracao") or 0)) for d in resultados)
        tamanho_total = sum(int(str(d.get("tamanho_bytes") or 0)) for d in resultados)
        auditoria_resumo: dict[str, Any] | None = None
        if quer_auditar:
            pastas_erradas: list[dict[str, Any]] = []
            comentarios_errados: list[dict[str, Any]] = []
            for dados in resultados:
                aud = dados.get("auditoria_qualidade")
                if not isinstance(aud, dict):
                    continue
                if aud.get("pasta_ok") is False:
                    pastas_erradas.append(
                        {
                            "arquivo": dados["caminho"],
                            "pasta": aud.get("pasta"),
                            "pasta_diz": aud.get("pasta_diz"),
                            "real": aud.get("real"),
                        }
                    )
                if aud.get("comentario_ok") is False:
                    comentarios_errados.append(
                        {
                            "arquivo": dados["caminho"],
                            "comentario": aud.get("comentario_diz"),
                            "real": aud.get("real"),
                        }
                    )
            auditoria_resumo = {
                "conferidas": len(resultados),
                "pastas_erradas": pastas_erradas,
                "comentarios_errados": comentarios_errados,
            }
        corrompidos = sum(
            1
            for dados in resultados
            if isinstance(dados.get("integridade"), dict)
            and cast(dict[str, Any], dados["integridade"]).get("ok") is False
        )

        if quer_json:
            arquivos_json = []
            for dados in resultados:
                copia = dict(dados)
                espectro_json = copia.get("espectro")
                if isinstance(espectro_json, dict):
                    # JSON sem arrays brutos da curva (igual qobuz).
                    copia["espectro"] = {k: v for k, v in espectro_json.items() if k != "curva"}
                arquivos_json.append(copia)
            print(
                json.dumps(
                    {
                        "arquivos": arquivos_json,
                        "erros": [{"arquivo": nome, "erro": erro} for nome, erro in erros_inspect],
                        "comparacao": comparacao_inspect,
                        "erros_comparacao": erros_comparacao,
                        "total_arquivos": total_inspect,
                        "examinados": len(alvos),
                        "truncado": truncado_inspect,
                        "limite": limite_local,
                        "erros_varredura": erros_varredura_inspect,
                        "totais": {
                            "duracao_s": round(duracao_total),
                            "tamanho_bytes": tamanho_total,
                            "formatos": formatos_inspect,
                            "com_capa": com_capa,
                            "com_letra": com_letra,
                            "com_problemas": com_problemas,
                            "corrompidos": corrompidos,
                        },
                        "auditoria": auditoria_resumo,
                        "abrir": resultado_abrir,
                        "erro_abrir": erro_abrir or None,
                    },
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )
            return (
                1
                if erros_inspect or erros_varredura_inspect or erros_comparacao or erro_abrir or corrompidos
                else 0
            )

        blocos_inspect: list = [
            ap.painel(
                "INSPECT",
                pares=[
                    ("Pasta" if os.path.isdir(pasta) else "Arquivo", _curto(pasta)),
                    (
                        "Arquivos",
                        _rotulo_truncado(total_inspect, len(alvos), limite_local),
                    ),
                    (
                        "Modo",
                        "detalhado + completo"
                        if detalhado and quer_completo
                        else "detalhado"
                        if detalhado
                        else "resumo por arquivo",
                    ),
                    ("Auditoria", "sim" if quer_auditar else "não (--auditar)"),
                    (
                        "Espectro",
                        "sim (autenticidade)"
                        if quer_espectro
                        else "não (--sem-espectro)"
                        if getattr(args, "sem_espectro", False)
                        else "não na pasta (--espectro p/ todos)",
                    ),
                ],
            ),
            ap.legenda_cores(),
        ]
        for posicao, (caminho, dados, erro) in enumerate(inspecionados, 1):
            exibido = os.path.relpath(caminho, pasta) if os.path.isdir(pasta) else os.path.basename(caminho)
            if exibido.startswith(".." + os.sep):
                exibido = caminho_curto(caminho)
            if dados is None:
                blocos_inspect.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [(_nome_musica_artista(caminho), "erro", [erro])],
                        total_verificados=total_inspect or len(alvos),
                        indices=[posicao],
                    )
                )
                continue
            from deezer_dl.nucleo.explicito import limpar_marcador as _limpar_marcador_inspect
            from deezer_dl.nucleo.explicito import tem_marcador as _tem_marcador_inspect

            nome = " - ".join(
                x for x in (str(dados["artista"]), _limpar_marcador_inspect(str(dados["titulo"]))) if x
            )
            # 🅴 último token; limpa afirmada perde marcador legado
            # do título, sem prova o marcador do título prova.
            _explicita_inspect = dados.get("explicita")
            if _explicita_inspect is True or (
                _explicita_inspect is None and _tem_marcador_inspect(str(dados["titulo"]))
            ):
                nome += " 🅴"
            detalhe = dados.get("detalhe") if isinstance(dados.get("detalhe"), dict) else {}
            letras_det = detalhe.get("letras") if isinstance(detalhe, dict) else None
            onde_letra = (
                str(letras_det.get("onde"))
                if isinstance(letras_det, dict)
                else "embutida"
                if dados.get("letra_embutida")
                else "arquivo"
                if dados.get("letra_externa")
                else "ausente"
            )
            detalhes_item: list = [
                ("Faixa", nome or "-"),
                ("Álbum", str(dados["album"]) or "-"),
                ("Qualidade", qualidade_real(dados)),
                ("Capa", "embutida" if dados.get("tem_capa") else "ausente"),
                ("Letra", onde_letra),
                ("Tags", f"{dados.get('total_tags', 0)} campo(s)"),
            ]
            problemas = [str(x) for x in cast(Any, dados.get("problemas") or [])]
            if problemas:
                detalhes_item.append(("Problemas", "; ".join(problemas)))
            espectro = dados.get("espectro")
            if isinstance(espectro, dict):
                if espectro.get("disponivel"):
                    detalhes_item.append(
                        (
                            "Espectro",
                            f"{espectro.get('veredito')} · corte {espectro.get('corte_hz')}Hz "
                            f"de {espectro.get('nyquist_hz')}Hz "
                            f"({espectro.get('banda_utilizada_pct')}%)",
                        )
                    )
                else:
                    detalhes_item.append(("Espectro", f"indisponível: {espectro.get('motivo')}"))
            blocos_inspect.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [
                        (
                            nome or exibido,
                            "atencao"
                            if problemas or not dados.get("tem_capa") or not dados["tem_letra"]
                            else "inalterado",
                            detalhes_item,
                        )
                    ],
                    total_verificados=total_inspect or len(alvos),
                    indices=[posicao],
                )
            )
            if not detalhado or not isinstance(detalhe, dict) or not detalhe:
                continue
            blocos_inspect.append(
                ap.painel(
                    "TÉCNICO",
                    pares=[(str(k), str(v)) for k, v in cast(Any, detalhe.get("tecnico", []))],
                )
            )
            grupos_tags = detalhe.get("grupos_tags") or {}
            total_campos = sum(len(v) for v in cast(Any, grupos_tags).values()) + len(
                cast(Any, detalhe.get("outras_tags") or [])
            )
            for nome_grupo, pares_grupo in cast(Any, grupos_tags).items():
                blocos_inspect.append(
                    ap.painel(
                        f"TAGS — {str(nome_grupo).upper()}",
                        pares=[(str(k), str(v)) for k, v in pares_grupo],
                    )
                )
            if detalhe.get("outras_tags"):
                blocos_inspect.append(
                    ap.painel(
                        f"OUTRAS TAGS ({total_campos} campos no total)",
                        pares=[(str(k), str(v)) for k, v in cast(Any, detalhe["outras_tags"])],
                    )
                )
            comentarios = detalhe.get("comment") or []
            if comentarios:
                blocos_inspect.append(
                    ap.painel("COMMENT", linhas=ap.linhas_comentario(comentarios, servico="Deezer"))
                )
            links = detalhe.get("links") or []
            if links:
                blocos_inspect.append(ap.painel("LINKS", pares=[("Links", str(len(links)))]))
                blocos_inspect.append(ap.painel_links([(str(k), str(v)) for k, v in links], titulo="LINKS"))
            capas_det = detalhe.get("capas") or []
            pares_capas: list[tuple[str, str]] = []
            for indice_capa, capa in enumerate(cast(Any, capas_det), 1):
                dimensoes = (
                    f"{capa.get('largura')}×{capa.get('altura')}"
                    if capa.get("largura") and capa.get("altura")
                    else "dimensões ?"
                )
                avisos_capa = ", ".join(capa.get("avisos") or [])
                pares_capas.append(
                    (
                        f"Capa {indice_capa}",
                        f"{capa.get('tipo')} · {capa.get('mime')} · {dimensoes} · "
                        f"{round(int(str(capa.get('bytes') or 0)) / 1000)} KB"
                        + (f" · ⚠ {avisos_capa}" if avisos_capa else ""),
                    )
                )
            if not pares_capas:
                pares_capas = [("Capa embutida", "não")]
            blocos_inspect.append(ap.painel("CAPAS", pares=pares_capas))
            pares_letras: list[tuple[str, str]] = [("Onde", onde_letra)]
            if isinstance(letras_det, dict):
                for rotulo_letra, chave_letra in (
                    ("Embutida", "embutida"),
                    ("Embutida TTML", "embutida_ttml"),
                ):
                    resumo_letra = letras_det.get(chave_letra)
                    if isinstance(resumo_letra, dict):
                        pares_letras.append(
                            (
                                rotulo_letra,
                                f"{resumo_letra.get('formato')} · "
                                f"{'sincronizada' if resumo_letra.get('sincronizada') else 'sem sincronia'} · "
                                f"{resumo_letra.get('linhas')} linha(s)",
                            )
                        )
                        for linha_previa in resumo_letra.get("previa") or []:
                            pares_letras.append(("Prévia", str(linha_previa)))
                for externa in letras_det.get("externas") or []:
                    if isinstance(externa, dict):
                        pares_letras.append(
                            (
                                str(externa.get("arquivo")),
                                f"{externa.get('formato')} · "
                                f"{'sincronizada' if externa.get('sincronizada') else 'sem sincronia'} · "
                                f"{externa.get('linhas')} linha(s)",
                            )
                        )
            blocos_inspect.append(ap.painel("LETRAS", pares=pares_letras))
            diagnostico = detalhe.get("diagnostico") or []
            if diagnostico:
                blocos_inspect.append(
                    ap.painel(
                        "DIAGNÓSTICO",
                        linhas=[
                            f"{item.get('problema')}" + (f" — {item.get('dica')}" if item.get("dica") else "")
                            for item in cast(Any, diagnostico)
                            if isinstance(item, dict)
                        ],
                    )
                )
            aud_qual = detalhe.get("auditoria_qualidade") or {}
            if isinstance(aud_qual, dict):
                blocos_inspect.append(
                    ap.painel(
                        "AUDITORIA DE QUALIDADE",
                        pares=[
                            ("Áudio real", str(aud_qual.get("real") or "-")),
                            (
                                "Pasta diz",
                                f"{aud_qual.get('pasta_diz') or 'nada'}"
                                + (
                                    ""
                                    if aud_qual.get("pasta_ok") is None
                                    else " ✓"
                                    if aud_qual.get("pasta_ok")
                                    else " ✗ diferente do áudio"
                                ),
                            ),
                            (
                                "COMMENT diz",
                                f"{aud_qual.get('comentario_diz') or 'nada'}"
                                + (
                                    ""
                                    if aud_qual.get("comentario_ok") is None
                                    else " ✓"
                                    if aud_qual.get("comentario_ok")
                                    else " ✗ diferente do áudio"
                                ),
                            ),
                        ],
                    )
                )
            integridade = dados.get("integridade")
            if isinstance(integridade, dict):
                if integridade.get("disponivel") and integridade.get("ok"):
                    pares_int = [
                        ("Decode inteiro", "sem erro"),
                        (
                            "Volume integrado",
                            f"{integridade.get('lufs_integrado')} LUFS"
                            if integridade.get("lufs_integrado") is not None
                            else "-",
                        ),
                        (
                            "True peak",
                            f"{integridade.get('true_peak_dbfs')} dBFS"
                            if integridade.get("true_peak_dbfs") is not None
                            else "-",
                        ),
                    ]
                    if integridade.get("clipping"):
                        pares_int.append(("Aviso", "pico perto de 0 dBFS (risco de clipping)"))
                else:
                    pares_int = [("Integridade", str(integridade.get("motivo") or "indisponível"))]
                blocos_inspect.append(ap.painel("INTEGRIDADE E VOLUME", pares=pares_int))
            if isinstance(espectro, dict):
                if espectro.get("disponivel"):
                    bandas = espectro.get("bandas_pct") or {}
                    pares_esp = [
                        ("Veredito", str(espectro.get("veredito"))),
                        ("Corte detectado", f"{espectro.get('corte_hz')} Hz"),
                        ("Nyquist esperado", f"{espectro.get('nyquist_hz')} Hz"),
                        ("Banda utilizada", f"{espectro.get('banda_utilizada_pct')}%"),
                        (
                            "Bandas",
                            " ".join(f"{k} {v}%" for k, v in dict(bandas).items()),
                        ),
                        ("Mensagem", str(espectro.get("mensagem") or "")),
                    ]
                    if grafico and unico:
                        pares_esp.append(("Gráfico", caminho_curto(grafico)))
                    blocos_inspect.append(ap.painel("ESPECTRO / AUTENTICIDADE", pares=pares_esp))
                else:
                    blocos_inspect.append(
                        ap.painel(
                            "ESPECTRO / AUTENTICIDADE",
                            pares=[("Indisponível", str(espectro.get("motivo") or ""))],
                        )
                    )
        if comparacao_inspect or erros_comparacao:
            linhas_comp = [
                f"{_nome_musica_artista(str(item['arquivo']))}: "
                + ("; ".join(str(d) for d in item["diff"]) if item["diff"] else "igual")
                for item in comparacao_inspect
            ] + [f"erro: {erro}" for erro in erros_comparacao]
            blocos_inspect.append(ap.painel("COMPARAÇÃO", linhas=linhas_comp))
        if auditoria_resumo is not None and not unico:
            blocos_inspect.append(
                ap.painel(
                    "AUDITORIA DE QUALIDADE",
                    pares=[
                        ("Faixas conferidas", str(auditoria_resumo["conferidas"])),
                        (
                            "Pasta com qualidade errada",
                            str(len(auditoria_resumo["pastas_erradas"])),
                        ),
                        (
                            "COMMENT diferente do áudio",
                            str(len(auditoria_resumo["comentarios_errados"])),
                        ),
                    ],
                    linhas=[
                        f"pasta diz {item['pasta_diz']} · real {item['real']} ({_nome_musica_artista(str(item['arquivo']))})"
                        for item in cast(Any, auditoria_resumo["pastas_erradas"])
                    ]
                    + [
                        f"COMMENT diz {item['comentario']} · real {item['real']} ({_nome_musica_artista(str(item['arquivo']))})"
                        for item in cast(Any, auditoria_resumo["comentarios_errados"])
                    ],
                )
            )
        blocos_inspect.append(
            ap.painel(
                "TOTAIS",
                pares=[
                    ("Faixas lidas", f"{len(resultados)} de {total_inspect}"),
                    ("Duração total", f"{int(duracao_total // 60)}:{int(duracao_total % 60):02d}"),
                    ("Tamanho total", f"{tamanho_total / 1e6:.2f} MB".replace(".", ",")),
                    (
                        "Formatos",
                        ", ".join(f"{k.upper()} ×{v}" for k, v in sorted(formatos_inspect.items())) or "-",
                    ),
                ],
            )
        )
        blocos_inspect.append(
            ap.resumo(
                "Resumo",
                [
                    ("Arquivos", len(resultados), "inspecionado(s)"),
                    ("Com capa", com_capa, "arquivo(s)"),
                    ("Com letra", com_letra, "arquivo(s)"),
                    ("Com problemas", com_problemas, "arquivo(s)"),
                    ("Corrompidos", corrompidos, "arquivo(s)"),
                    ("Erros", len(erros_inspect) + len(erros_varredura_inspect), "arquivo(s) ilegível(is)"),
                ],
                conclusao=f"Inspect: {len(resultados)} arquivo(s), {len(erros_inspect)} erro(s)",
                status_conclusao="atencao"
                if erros_inspect or com_problemas or corrompidos or erro_abrir
                else "inalterado",
            )
        )
        _retro.emitir(*blocos_inspect)
        return (
            1
            if erros_inspect or erros_varredura_inspect or erros_comparacao or erro_abrir or corrompidos
            else 0
        )
    elif args.comando == "tags":
        if getattr(args, "undo", False):
            return _desfazer_retroativo(args, pasta, "tags", settings)
        forcar_tags = bool(getattr(args, "force", False))
        force_covers = _force_covers_explicito(args)
        if forcar_tags:
            # Config atual relida na hora; sem prompt, vence resume.
            # A troca de capa sem melhoria exige --force-covers separado.
            settings = _settings(args)
            _resolver_ui_layout(args, settings)
        if getattr(args, "tags_only", False) and getattr(args, "covers_only", False):
            raise DeezerUltraError(
                "tags: --tags-only e --covers-only juntos não fazem sentido (nada foi alterado)"
            )
        if getattr(args, "suggest_names", False) or getattr(args, "report", ""):
            # Igual qobuz: só olhar, nunca gravar nem perguntar.
            # A pergunta tags/capas/ambos roda na fronteira async
            # (_cmd_local, com await) antes deste corpo em fio.
            args.dry_run = True
        # Padrão igual qobuz/tidal: tags e capas. --tags-only não
        # pesquisa capa; --covers-only não regrava tag; --offline
        # fica só no retag local (capa preservada).
        forcar_tags = bool(getattr(args, "force", False))
        capas_explicitas = bool(
            getattr(args, "covers_only", False) or getattr(args, "both", False) or force_covers
        )
        # --force refaz tags pela config e completa capa ausente/
        # Deezer sem rebaixar Apple validada; troca sem melhoria
        # exige --force-covers. --offline fica só no retag local.
        quer_capas = (
            bool(not getattr(args, "tags_only", False))
            and (capas_explicitas or forcar_tags or not getattr(args, "offline", False))
            and not (getattr(args, "offline", False) and forcar_tags and not capas_explicitas)
        )
        if quer_capas and getattr(args, "offline", False):
            raise DeezerUltraError(
                "tags --offline não busca capa no catálogo; "
                "tire --offline ou use só o retag local (nada foi alterado)"
            )
        if getattr(args, "musicbrainz", False):
            settings.musicbrainz = True
        if getattr(args, "ffmpeg_location", ""):
            settings.ffmpeg_location = args.ffmpeg_location
        multi = settings.multi_value_tags
        if getattr(args, "multi_tags", False):
            multi = True
        if getattr(args, "no_multi_tags", False):
            multi = False
        for _toggle, _ajuda in _AJUDA_NO_TAG:
            if getattr(args, _toggle, False):
                setattr(settings, _toggle, True)
        from deezer_dl.tags import escrita as _tags_escrita

        omitir = _tags_escrita.toggles_ligados(settings)
        # Só capas: nenhuma tag regravada, ReplayGain incluso
        # (só a capa e o slot dela no COMMENT mudam).
        calcular_rg = bool(getattr(args, "calcular_replaygain", False)) and not getattr(
            args, "covers_only", False
        )
        if getattr(args, "replaygain_tolerante", False) and not calcular_rg:
            _aviso("ReplayGain: --replaygain-tolerante exige --calcular-replaygain; opção ignorada.")
        if calcular_rg and settings.no_replaygain_tag:
            _aviso("ReplayGain: --calcular-replaygain com no_replaygain_tag ligado; nada será calculado.")
            calcular_rg = False
        # Progresso resume/incremental com checkpoint SEPARADO por
        # etapa (tags x replaygain), marcado por arquivo assim que
        # a etapa conclui -- não no fim do lote inteiro (review
        # devin PR #8): interrupção não perde o já gravado, e
        # ReplayGain pendente (sem FFmpeg) ou com erro nunca vira
        # "feito" só porque o retag deu certo. --covers-only
        # sozinho não zera estado nenhum.
        catalogo_tags, erros_varredura_tags = listar_audio_com_erros(pasta)
        quer_retag = not getattr(args, "covers_only", False)
        preservar_numeracao = bool(getattr(args, "preserve_track_numbers", False))
        # Preservação explícita vence a preferência persistida de
        # numeração contínua (devin PR #14).
        continuo = bool(
            (getattr(args, "continuous_track_numbers", False) or settings.continuous_track_numbers)
            and not preservar_numeracao
        )
        # Chave do retag amarrada às opções efetivas que mudam a
        # saída (multi, numeração contínua, toggles omitir): com a
        # chave única, `tags --calcular-replaygain` renovava o
        # checkpoint e o `--incremental --no-replaygain-tag`
        # seguinte pulava as faixas, mantendo o ReplayGain que
        # devia remover (review devin PR #8). Opções iguais
        # continuam pulando o inalterado; o checkpoint de
        # ReplayGain segue separado. O sufixo de versão invalida o
        # checkpoint anterior ao TITLESORT/ALBUMSORT exato: sem ele
        # o --incremental pulava arquivo já feito e o código de
        # ordenação errado nunca era corrigido. A versão atual
        # invalida também o anterior ao marcador 🅴 único/advisory:
        # faixa explícita já feita sem 🅴 no título precisa voltar.
        modo_tags = ":".join(
            [
                "tags-explicito-unico",
                "multi" if multi else "single",
                "preservar" if preservar_numeracao else ("continuo" if continuo else "por-disco"),
                "omitir:" + ",".join(sorted(omitir)) if omitir else "sem-omitir",
                "capa:" + str(settings.cover_priority),
                "embed" if settings.embed_art else "sem-embed",
                "mb" if settings.musicbrainz else "sem-mb",
            ]
        )
        progresso_tags = None
        progresso_rg = None
        progresso_catalogo = None
        arquivos_tags: list[str] = []
        arquivos_rg: list[str] = []
        arquivos_catalogo: list[str] = []
        progresso_capas = None
        capas_concluidas: set[str] = set()
        progresso_mb = None
        arquivos_mb: list[str] = []
        quer_mb = bool(settings.musicbrainz and quer_retag and not getattr(args, "covers_only", False))
        if quer_mb and getattr(args, "offline", False) and not getattr(args, "musicbrainz", False):
            _aviso("MusicBrainz: --offline pula a consulta.")
            quer_mb = False
        quer_catalogo = quer_retag and not getattr(args, "offline", False)
        if quer_retag:
            progresso_tags, arquivos_tags, _pulados_tags = _progresso_retroativo(
                args, pasta, modo_tags, catalogo_tags, dry=dry, forcar=forcar_tags
            )
        if quer_catalogo:
            # Progresso de catálogo separado do local (igual
            # ReplayGain): --offline feito não pula o online.
            progresso_catalogo, arquivos_catalogo, _pulados_cat = _progresso_retroativo(
                args, pasta, modo_tags + ":catalogo", catalogo_tags, dry=dry, forcar=forcar_tags
            )
            # Sem DEEZER_ID não há retag de catálogo: fora da
            # união antes do --limit, senão ocupa a vaga do lote
            # em toda execução e bloqueia quem tem ID (devin
            # PR #13). O retag local segue independente.
            from deezer_dl.biblioteca.local import _primeira as _primeira_tag
            from deezer_dl.biblioteca.local import _tags as _tags_arquivo

            arquivos_catalogo = [c for c in arquivos_catalogo if _primeira_tag(_tags_arquivo(c), "deezer_id")]
        if calcular_rg:
            progresso_rg, arquivos_rg, _pulados_rg = _progresso_retroativo(
                args, pasta, "replaygain", catalogo_tags, dry=dry, forcar=forcar_tags
            )
        if quer_mb:
            progresso_mb, arquivos_mb, _pulados_mb = _progresso_retroativo(
                args, pasta, modo_tags + ":musicbrainz", catalogo_tags, dry=dry, forcar=forcar_tags
            )
            from deezer_dl.biblioteca.local import _primeira as _primeira_mb
            from deezer_dl.biblioteca.local import _tags as _tags_mb_filtro

            arquivos_mb = [c for c in arquivos_mb if _primeira_mb(_tags_mb_filtro(c), "isrc")]
        # Pulado = nenhuma etapa pedida precisa dele. --limit corta
        # os arquivos tocados pelo comando (união das etapas, na
        # ordem do catálogo); o cálculo do retag continua no
        # catálogo inteiro (numeração/gênero, review devin PR #8).
        arquivos_capas = []
        if quer_capas:
            from deezer_dl.biblioteca.local import _primeira as _primeira_capa
            from deezer_dl.biblioteca.local import _tags as _tags_capa
            from deezer_dl.downloads.existente import auditar_capa as _auditar_capa_tags

            for caminho_capa in catalogo_tags:
                if _primeira_capa(_tags_capa(caminho_capa), "deezer_id") and (
                    force_covers
                    or forcar_tags
                    or not tem_capa(caminho_capa)
                    or _auditar_capa_tags(settings, caminho_capa).estado == "deezer"
                ):
                    arquivos_capas.append(caminho_capa)
            if forcar_tags and quer_catalogo:
                # Catálogo já refaz a capa destes no mesmo passo;
                # retroativa fica p/ quem não entrou no catálogo.
                arquivos_capas = [c for c in arquivos_capas if c not in set(arquivos_catalogo)]
            if force_covers and not forcar_tags:
                # Capa forçada tem progresso próprio: retomada não
                # recoloca no lote quem já teve a capa substituída
                # nesta sequência (review devin PR #17).
                _antes_capas = set(arquivos_capas)
                progresso_capas, arquivos_capas, _pulados_capas = _progresso_retroativo(
                    args, pasta, modo_tags + ":capas-forcadas", arquivos_capas, dry=dry, forcar=forcar_tags
                )
                capas_concluidas = _antes_capas - set(arquivos_capas)
        candidatos = (
            set(arquivos_tags)
            | set(arquivos_rg)
            | set(arquivos_catalogo)
            | set(arquivos_capas)
            | set(arquivos_mb)
        )
        candidatos_retag = set(arquivos_tags) | set(arquivos_rg) | set(arquivos_catalogo) | set(arquivos_mb)
        pulados = len(catalogo_tags) - len(candidatos_retag) if (quer_retag or calcular_rg) else 0
        # Quem o filtro pulou já tinha o retag feito: etapa posterior
        # que regrava o arquivo (capa/ReplayGain) renova a assinatura
        # do checkpoint dele sem refazer o retag. Candidato que
        # falhou ou ficou fora do --limit nunca entra aqui (fora do
        # limite continua candidato, só não é tocado agora).
        snapshot_tags = {}
        _fechar_undo_tags = None
        tags_prontos = set(catalogo_tags) - set(arquivos_tags) if quer_retag else set()
        catalogo_prontos = set(catalogo_tags) - set(arquivos_catalogo) if quer_catalogo else set()
        if limite_local is not None:
            # Quem já tentou alguma etapa e ficou pendente vai
            # p/ o fim da fila do lote: continua elegível, mas
            # não bloqueia os demais (review devin PR #13).
            # Sem retomada, a execução real descarta tentativas
            # anteriores (comecar limpa): a simulação idem, p/
            # prever o mesmo lote. Ordem de caminho dentro de
            # cada grupo (ordenação estável).
            usa_tentados = bool(
                (getattr(args, "resume", False) or getattr(args, "incremental", False)) and not forcar_tags
            )
            progressos = [
                p
                for p in (progresso_tags, progresso_catalogo, progresso_rg, progresso_capas, progresso_mb)
                if p is not None
            ]

            def _prioridade_lote(caminho: str) -> int:
                if usa_tentados and any(p.ja_tentado(caminho) for p in progressos):
                    return 1
                return 0

            ordenados = sorted((c for c in catalogo_tags if c in candidatos), key=_prioridade_lote)
            tocados = set(ordenados[: max(0, limite_local)])
            arquivos_tags = [c for c in arquivos_tags if c in tocados]
            arquivos_rg = [c for c in arquivos_rg if c in tocados]
            arquivos_catalogo = [c for c in arquivos_catalogo if c in tocados]
            arquivos_capas = [c for c in arquivos_capas if c in tocados]
            arquivos_mb = [c for c in arquivos_mb if c in tocados]
        tocados_tags = (
            set(arquivos_tags)
            | set(arquivos_rg)
            | set(arquivos_catalogo)
            | set(arquivos_capas)
            | set(arquivos_mb)
        )
        fora_do_lote_tags = len(candidatos - tocados_tags)
        # Snapshot só dos tocados depois do --limit (não de todos os
        # candidatos); lote só guarda quem mudar.
        if not dry and tocados_tags:
            from deezer_dl.biblioteca import desfazer as _desfazer_mod

            snapshot_tags = _desfazer_mod.snapshot_arquivos(sorted(tocados_tags))
            _fechar_undo_tags = _desfazer_mod.registrar_fechamento(
                _diario_undo(args, "tags"), pasta, snapshot_tags
            )
        import threading

        trava_prontos = threading.Lock()

        def _renovar_tags(caminho: str) -> None:
            if dry:
                return
            with trava_prontos:
                pronto = caminho in tags_prontos
                pronto_cat = caminho in catalogo_prontos
            if pronto and progresso_tags is not None:
                progresso_tags.marcar(caminho)
            if pronto_cat and progresso_catalogo is not None:
                progresso_catalogo.marcar(caminho)
            # Só renova capa já concluída; quem conclui é
            # _ao_gravar_capa (review devin PR #17).
            if progresso_capas is not None and caminho in capas_concluidas:
                progresso_capas.marcar(caminho)

        def _ao_gravar_capa(caminho: str) -> None:
            if dry:
                return
            if progresso_capas is not None:
                progresso_capas.marcar(caminho)
            capas_concluidas.add(caminho)
            _renovar_tags(caminho)

        def _ao_processar_catalogo(caminho: str) -> None:
            if dry:
                return
            with trava_prontos:
                catalogo_prontos.add(caminho)
                tags_prontos.add(caminho)
            if progresso_catalogo is not None:
                progresso_catalogo.marcar(caminho)
            if progresso_tags is not None:
                progresso_tags.marcar(caminho)

        falhos_catalogo: set[str] = set()

        def _ao_falhar_catalogo(caminho: str) -> None:
            falhos_catalogo.add(caminho)
            if dry:
                return
            if progresso_catalogo is not None:
                progresso_catalogo.marcar_tentado(caminho)
            # A gravação parcial mudou a assinatura: renova só o
            # checkpoint local já pronto, senão o arquivo volta
            # como pendente local e fura a fila do lote.
            with trava_prontos:
                pronto_local = caminho in tags_prontos
            if pronto_local and progresso_tags is not None:
                progresso_tags.marcar(caminho)

        def _ao_processar(caminho: str, erro: bool) -> None:
            if dry:
                return
            if erro:
                if progresso_tags is not None:
                    progresso_tags.marcar_tentado(caminho)
                return
            with trava_prontos:
                tags_prontos.add(caminho)
            if progresso_tags is not None:
                progresso_tags.marcar(caminho)

        # --- Tags streaming (desenho aprovado, igual aos irmãos) ---
        # Cabeçalho no início (respiro 1/1), pipeline por arquivo
        # (local -> catálogo -> MusicBrainz -> capa -> ReplayGain)
        # com ``max_workers`` reais e bloco de cada arquivo
        # concluído emitido com flush mesmo em pipe, agrupado por
        # álbum (álbuns na ordem da varredura, faixas na ordem do
        # álbum): concluído posterior bufferiza até o anterior
        # sair; índice [03/16] é o da ordem de emissão.
        # Linha viva só após 5 s sem bloco (etapa/provedor/tempo/
        # teto), some no bloco e nunca vira linha permanente.
        # Quiet/Atalho/JSON/report não ganham painel/bloco/viva.
        from deezer_dl.ui import retroativos as _retro

        ap = _apresentacao(settings)
        atalho_tags = bool(getattr(args, "atalho", False)) or atalho_mod.ativo()
        humano_tags = (
            not quer_json
            and not getattr(args, "report", "")
            and not quiet_ativo()
            and not _quiet(args)
            and not atalho_tags
            and not getattr(settings, "progress_json", False)
        )
        trabalhadores_tags = max(1, min(int(trabalhadores or 1), 8))
        if humano_tags:
            modo_rotulo = (
                "só capas (nenhuma tag é regravada)"
                if getattr(args, "covers_only", False)
                else "só tags (a capa não é pesquisada nem alterada)"
                if getattr(args, "tags_only", False) or getattr(args, "offline", False)
                else "tags e capas"
            )
            pares_cabecalho: list[tuple[str, Any]] = [
                ("Pasta", _curto(pasta)),
                (
                    "Examinados",
                    _rotulo_truncado(len(catalogo_tags), len(tocados_tags), limite_local),
                ),
            ]
            if quer_retag:
                pares_cabecalho.append(("Multi-tags", "sim" if multi else "não"))
            pares_cabecalho.extend(
                [
                    (
                        "Fonte",
                        "local (--offline)" if getattr(args, "offline", False) else "catálogo + local",
                    ),
                    ("Modo", f"{modo_rotulo} · {'simulação (nada gravado)' if dry else 'gravação'}"),
                    (
                        "Capas",
                        "Apple primeiro, Deezer por último" if quer_capas else "não pesquisadas neste modo",
                    ),
                    (
                        "Paralelismo",
                        f"{trabalhadores_tags} arquivo(s) por vez"
                        if trabalhadores_tags > 1
                        else "1 arquivo por vez",
                    ),
                ]
            )
            _retro.emitir(
                ap.painel("TAGS RETROATIVAS", pares=pares_cabecalho),
                ap.legenda_cores(),
                sem_simbolo=True,
            )
        mostrar_viva_tags = bool(humano_tags and getattr(settings, "progress_bar", True) and _terminal_vivo())
        linha_viva_tags = _LinhaVivaEtapas(
            len(catalogo_tags),
            accent_escape=ap.terminal.accent.escape if getattr(ap.terminal, "cor_ligada", False) else "",
        )
        if mostrar_viva_tags:
            linha_viva_tags.ao_repor = linha_viva_tags.desenhar
            _definir_linha_etapas_atual(linha_viva_tags)
        parar_relogio_tags = threading.Event()
        relogio_tags: threading.Thread | None = None
        if mostrar_viva_tags:

            def _relogio_tags() -> None:
                while not parar_relogio_tags.wait(0.5):
                    try:
                        linha_viva_tags.desenhar()
                    except Exception:
                        pass  # tela nunca derruba o tags

            relogio_tags = threading.Thread(target=_relogio_tags, name="dzdl-tags-viva", daemon=True)
            relogio_tags.start()

        def _parar_viva_tags() -> None:
            parar_relogio_tags.set()
            linha_viva_tags.apagar()
            if _LINHA_ETAPAS_ATUAL is linha_viva_tags:
                _definir_linha_etapas_atual(None)
            _limpar_linha_transitoria()
            if relogio_tags is not None:
                relogio_tags.join(timeout=2)

        # Tarefas do retag local preparadas uma vez (voto de gênero
        # e numeração do catálogo inteiro); executar é por arquivo.
        from deezer_dl.biblioteca.local import executar_retag_tarefa, preparar_retag_agrupado

        tarefas_retag: dict[str, tuple] = {}
        tarefas_voto: dict[str, tuple] = {}
        if quer_retag and arquivos_tags:
            for tarefa_retag in preparar_retag_agrupado(
                pasta,
                multi=multi,
                workers=trabalhadores_tags,
                continuo=continuo,
                arquivos=arquivos_tags,
                omitir=omitir,
                catalogo=catalogo_tags,
                arquivos_sem_voto=set(arquivos_catalogo) if quer_catalogo else None,
            ):
                tarefas_retag[tarefa_retag[1]] = tarefa_retag
            if quer_catalogo and arquivos_catalogo:
                # Fallback se o catálogo falhar: voto local volta.
                for tarefa_voto in preparar_retag_agrupado(
                    pasta,
                    multi=multi,
                    workers=trabalhadores_tags,
                    continuo=continuo,
                    arquivos=arquivos_catalogo,
                    omitir=omitir,
                    catalogo=catalogo_tags,
                ):
                    tarefas_voto[tarefa_voto[1]] = tarefa_voto

        # Ctrl+C real cancela a corrotina da fronteira, não este
        # fio: o evento compartilhado é quem para o lote (arquivo
        # novo não começa, etapa nova não começa, bloco/resumo não
        # saem depois da interrupção; escrita já em andamento
        # termina com seu checkpoint).
        evento_cancelar = getattr(args, "_cancelar_tags", None)
        evento_parar_trabalho = threading.Event()

        def _cancelado() -> bool:
            return evento_cancelar is not None and evento_cancelar.is_set()

        def _parar_trabalho() -> bool:
            return _cancelado() or evento_parar_trabalho.is_set()

        # Ordem de emissão por álbum/edição: tags lidas uma vez em
        # pool com teto, cancelável (pendente não abre arquivo após
        # Ctrl+C); identidade/numeração normalizada do retag.
        def _tags_album_tags(caminho: str) -> dict[str, list[str]]:
            if _cancelado():
                return {}
            from deezer_dl.biblioteca.local import _tags as _tags_album

            try:
                return _tags_album(caminho)
            except Exception:
                return {}

        info_album_tags: dict[str, tuple[str, str, int, int]] = {}
        if catalogo_tags:
            from concurrent.futures import ThreadPoolExecutor as _PoolAlbum

            from deezer_dl.biblioteca.local import ordem_emissao_album

            pool_album = _PoolAlbum(
                max_workers=min(trabalhadores_tags, len(catalogo_tags)),
                thread_name_prefix="dzdl-tags-album",
            )
            futuros_album = {
                pool_album.submit(_tags_album_tags, caminho): caminho for caminho in catalogo_tags
            }
            tags_album_por_arquivo: dict[str, dict[str, list[str]]] = {}
            try:
                for futuro_album, caminho_album in futuros_album.items():
                    if _cancelado():
                        raise KeyboardInterrupt
                    tags_album_por_arquivo[caminho_album] = futuro_album.result()
                if _cancelado():
                    raise KeyboardInterrupt
            except BaseException:
                for futuro_album in futuros_album:
                    futuro_album.cancel()
                pool_album.shutdown(wait=False, cancel_futures=True)
                raise
            pool_album.shutdown(wait=True)
            info_album_tags = ordem_emissao_album(catalogo_tags, tags_album_por_arquivo)
        primeira_aparicao: dict[str, int] = {}
        for posicao_varredura, caminho_varredura in enumerate(catalogo_tags):
            primeira_aparicao.setdefault(info_album_tags[caminho_varredura][0], posicao_varredura)
        ordem_emissao_tags = sorted(
            catalogo_tags,
            key=lambda c: (
                primeira_aparicao[info_album_tags[c][0]],
                info_album_tags[c][2],
                info_album_tags[c][3],
                c,
            ),
        )
        estado_catalogo: dict[str, Any] = {"pipeline": True, "falhas": [], "incompletos": []}
        estado_capas: dict[str, Any] = {}
        conjunto_catalogo = set(arquivos_catalogo)
        conjunto_capas = set(arquivos_capas)
        conjunto_mb = set(arquivos_mb)
        conjunto_rg = set(arquivos_rg)
        # embed_art desligado: erro uma vez, não por arquivo.
        capas_bloqueadas = bool(quer_capas and not settings.embed_art and not force_covers)

        def _ao_processar_rg(caminho: str, estado_rg: str) -> None:
            # Só válido/gravado vira checkpoint; pendente/erro
            # ficam p/ a próxima execução (review devin PR #8).
            if dry:
                return
            if estado_rg not in ("valido", "gravado"):
                if progresso_rg is not None:
                    progresso_rg.marcar_tentado(caminho)
                return
            if progresso_rg is not None:
                progresso_rg.marcar(caminho)
            _renovar_tags(caminho)

        def _processar_arquivo_tags(posicao: int, caminho: str) -> dict[str, Any] | None:
            """Todas as etapas DESTE arquivo, na ordem dos irmãos."""
            if _parar_trabalho():
                return None
            detalhes_local: dict[str, list[tuple[str, list[str]]]] = {}
            erros_local: list[str] = []
            avisos_local: list[str] = []
            por_grupo_local: dict[str, int] = {}
            capas_local = 0
            rg_alterados = 0
            rg_detalhes: list[str] = []
            rels_retag: set[str] = set()
            capas_catalogo = 0
            caminho_original_pipeline = caminho
            nome_viva = _nome_musica_artista(caminho, marcar_explicito=False)

            def etapa(nome_etapa: str, provedor: str, teto: float) -> None:
                if mostrar_viva_tags:
                    linha_viva_tags.registrar(posicao, nome_viva, nome_etapa, provedor=provedor, teto=teto)
                    linha_viva_tags.desenhar()

            def registrar_diffs(grupo: str, diffs: list[str]) -> None:
                if diffs:
                    detalhes_local.setdefault(grupo, []).append((_curto(caminho, pasta), list(diffs)))

            try:
                if not _parar_trabalho() and caminho in tarefas_retag:
                    etapa("Tags", "local", 0.0)
                    grupo_local, _c, mudou_local, erro_local, diffs_local = executar_retag_tarefa(
                        tarefas_retag[caminho],
                        dry_run=dry,
                        multi=multi,
                        omitir=omitir,
                        ao_processar=_ao_processar,
                    )
                    if erro_local:
                        erros_local.append(erro_local)
                    if mudou_local:
                        registrar_diffs(grupo_local, diffs_local)
                        por_grupo_local[grupo_local] = 1
                if not _parar_trabalho() and quer_catalogo and caminho in conjunto_catalogo:
                    # Retag completo pelo catálogo (todas as tags +
                    # capa ausente + COMMENT por slots), capa Apple
                    # primeiro e Deezer por último, como no lote.
                    _alt_cat, erros_cat, grupos_cat = _tags_catalogo_retroativas(
                        args,
                        settings,
                        pasta,
                        [caminho],
                        multi=multi,
                        dry_run=dry,
                        omitir=omitir,
                        trabalhadores=1,
                        detalhes=detalhes_local,
                        ao_processar=_ao_processar_catalogo,
                        ao_falhar=_ao_falhar_catalogo,
                        continuo=continuo,
                        preservar_numeracao=preservar_numeracao,
                        atualizar_capas=quer_capas,
                        forcar_capas=force_covers,
                        estado=estado_catalogo,
                        etapa=etapa,
                    )
                    erros_local.extend(e for e in erros_cat if not e.startswith("aviso:"))
                    avisos_local.extend(
                        e.removeprefix("aviso: ") for e in erros_cat if e.startswith("aviso:")
                    )
                    for grupo_cat, total_cat in grupos_cat.items():
                        por_grupo_local[grupo_cat] = max(por_grupo_local.get(grupo_cat, 0), total_cat)
                    # Rename só-marcador do catálogo: etapas seguintes
                    # (MusicBrainz/capas/ReplayGain) seguem o nome novo;
                    # a pertinência aos conjuntos é pelo nome original.
                    caminho = estado_catalogo.get("renomeados", {}).get(caminho, caminho)
                    if (
                        not _parar_trabalho()
                        and caminho in falhos_catalogo
                        and not dry
                        and caminho in tarefas_voto
                    ):
                        # Catálogo falhou: voto local de gênero volta
                        # a valer como fallback, neste arquivo já.
                        etapa("Tags", "local", 0.0)
                        grupo_voto, _cv, mudou_voto, erro_voto, diffs_voto = executar_retag_tarefa(
                            tarefas_voto[caminho],
                            dry_run=dry,
                            multi=multi,
                            omitir=omitir,
                            ao_processar=_ao_processar,
                        )
                        if erro_voto:
                            erros_local.append(erro_voto)
                        if mudou_voto:
                            registrar_diffs(grupo_voto, diffs_voto)
                            por_grupo_local[grupo_voto] = max(por_grupo_local.get(grupo_voto, 0), 1)
                # Alterado/capas do retag (JSON/resumo) antes da
                # etapa de capas retroativas, como no lote antigo.
                rels_retag = {
                    rel for itens in detalhes_local.values() for rel, diffs_rel in itens if diffs_rel
                }
                capas_catalogo = sum(
                    1
                    for itens in detalhes_local.values()
                    for _rel, diffs_rel in itens
                    for diff_rel in diffs_rel
                    if diff_rel.startswith("COVER:")
                )
                if not _parar_trabalho() and quer_mb and caminho_original_pipeline in conjunto_mb:
                    etapa("Tags", "MusicBrainz", 0.0)
                    from deezer_dl.biblioteca.local import _tags as _tags_mb
                    from deezer_dl.downloads.downloader import ids_musicbrainz

                    tags_mb = _tags_mb(caminho)
                    faixa_mb = Faixa(
                        id="",
                        titulo=(tags_mb.get("title") or [""])[0],
                        artista=(tags_mb.get("artist") or [""])[0],
                        album=(tags_mb.get("album") or [""])[0],
                        isrc=(tags_mb.get("isrc") or [""])[0],
                        upc=(tags_mb.get("upc") or tags_mb.get("barcode") or [""])[0],
                    )
                    try:
                        ids = ids_musicbrainz(settings, faixa_mb)
                    except Exception as exc:
                        erros_local.append(f"{caminho}: MusicBrainz falhou: {exc}")
                        if not dry and progresso_mb is not None:
                            progresso_mb.marcar_tentado(caminho)
                        ids = None
                    if ids:
                        valores_mb: dict[str, list[str]] = {}
                        if ids.get("track"):
                            valores_mb["MUSICBRAINZ_TRACKID"] = [str(ids["track"])]
                        if ids.get("album"):
                            valores_mb["MUSICBRAINZ_ALBUMID"] = [str(ids["album"])]
                        if ids.get("artists"):
                            artistas_mb = [str(a) for a in ids["artists"]]
                            valores_mb["MUSICBRAINZ_ARTISTID"] = (
                                artistas_mb if multi else [", ".join(artistas_mb)]
                            )
                        diffs_mb = [
                            f"{chave}: {', '.join(tags_mb.get(chave.lower(), [])) or '-'}"
                            f" -> {', '.join(valores)}"
                            for chave, valores in valores_mb.items()
                            if [v.strip() for v in tags_mb.get(chave.lower(), [])] != valores
                        ]
                        mb_gravou = True
                        if diffs_mb:
                            grupo_mb = (
                                " — ".join(x for x in (faixa_mb.artista, faixa_mb.album) if x)
                                or "MusicBrainz"
                            )
                            registrar_diffs(grupo_mb, diffs_mb)
                            rels_retag.add(_curto(caminho, pasta))
                            if not dry:
                                try:
                                    _tags_escrita.gravar_valores(caminho, valores_mb)
                                except Exception as exc:
                                    mb_gravou = False
                                    erros_local.append(f"{caminho}: MusicBrainz não gravou: {exc}")
                                    if progresso_mb is not None:
                                        progresso_mb.marcar_tentado(caminho)
                        if mb_gravou and not dry and progresso_mb is not None:
                            progresso_mb.marcar(caminho)
                            _renovar_tags(caminho)
                    elif not dry and progresso_mb is not None:
                        # Sem correspondência (ids None) também é
                        # tentado: senão a faixa ocupa a vaga do
                        # --limit incremental em toda execução.
                        progresso_mb.marcar_tentado(caminho)
                if (
                    not _parar_trabalho()
                    and quer_capas
                    and caminho_original_pipeline in conjunto_capas
                    and not capas_bloqueadas
                ):
                    etapa("Capa", "Apple", 30.0)
                    capas_retro, erros_capas = _capas_retroativas(
                        args,
                        settings,
                        pasta,
                        limite=None,
                        trabalhadores=1,
                        forcar=force_covers,
                        dry_run=dry,
                        ao_processar=_ao_gravar_capa,
                        arquivos=[caminho],
                        permitir_sem_embed=force_covers,
                        estado=estado_capas,
                        etapa=etapa,
                        detalhes=detalhes_local,
                    )
                    capas_local += capas_retro
                    erros_local.extend(erros_capas)
                if not _parar_trabalho() and calcular_rg and caminho_original_pipeline in conjunto_rg:
                    etapa("Tags", "ReplayGain", 0.0)
                    from deezer_dl.tags import replaygain as _rg

                    rg_alterados, erros_rg, rg_detalhes = _rg.completar_pasta(
                        pasta,
                        dry_run=dry,
                        tolerante=bool(getattr(args, "replaygain_tolerante", False)),
                        ffmpeg_location=settings.ffmpeg_location,
                        arquivos=[caminho],
                        ao_processar=_ao_processar_rg,
                    )
                    erros_local.extend(erros_rg)
            except Exception as exc:  # um arquivo não derruba o lote
                erros_local.append(f"{caminho}: {exc}")
            finally:
                if mostrar_viva_tags:
                    linha_viva_tags.limpar(posicao)
            # tags não mexe na letra, mas sinaliza bilíngue fora
            # do idioma alvo (ex.: es+en com alvo pt-BR): upgrade
            # p/ PT é do `lyrics`, sem loop nem gravação aqui.
            letra_upgrade = ""
            try:
                from deezer_dl.letras.servico import (
                    alvos_upgrade_bilingue as _alvos_upgrade,
                )
                from deezer_dl.letras.servico import idioma_alvo as _idioma_alvo
                from deezer_dl.letras.servico import (
                    origem_letra_registrada as _origem_letra,
                )

                if any(nivel == 5 for _f, _l, nivel in _alvos_upgrade(settings, caminho)):
                    origem_sinal = _origem_letra(caminho)
                    par = next(
                        (
                            parte.strip()
                            for parte in origem_sinal.split("·")
                            if "+" in parte and len(parte.strip()) <= 9
                        ),
                        "",
                    )
                    alvo_sinal = _idioma_alvo(settings).upper()
                    letra_upgrade = (
                        f"tradução {par.upper() + ' ' if par else ''}fora do alvo "
                        f"{alvo_sinal}; rode dzdl lyrics p/ buscar {alvo_sinal}"
                    )
            except Exception:
                letra_upgrade = ""
            return {
                "posicao": posicao,
                "caminho": caminho,
                "nome": _nome_musica_artista(caminho, marcar_explicito=False),
                "detalhes": detalhes_local,
                "erros": erros_local,
                "avisos": avisos_local,
                "por_grupo": por_grupo_local,
                "alterado": bool(rels_retag),
                "capas": capas_catalogo + capas_local,
                "rg_alterados": rg_alterados,
                "rg_detalhes": rg_detalhes,
                "letra_upgrade": letra_upgrade,
            }

        def _processar_arquivo_tags_seguro(
            posicao: int, caminho: str
        ) -> dict[str, Any] | BaseException | None:
            try:
                return _processar_arquivo_tags(posicao, caminho)
            except BaseException as exc:
                # Pare novos arquivos antes de esta tarefa liberar o
                # worker para buscar o próximo future.
                evento_parar_trabalho.set()
                return exc

        alterados = 0
        erros_tags: list[str] = []
        avisos_tags: list[str] = []
        por_grupo: dict[str, int] = {}
        detalhes_tags: dict[str, list[tuple[str, list[str]]]] = {}
        capas_gravadas = 0
        alterados_rg = 0
        detalhes_rg: list[str] = []
        letras_upgrade: list[str] = []
        if capas_bloqueadas and conjunto_capas:
            erros_tags.append(
                "capa não embutida: embed_art=false na configuração (use --force-covers p/ forçar)"
            )
        grupos_emitidos: set[str] = set()

        def _emitir_resultado_tags(resultado: dict[str, Any]) -> None:
            """Merge serializado + bloco já, na ordem do álbum."""
            if _cancelado():
                return
            nonlocal alterados, capas_gravadas, alterados_rg
            caminho = str(resultado["caminho"])
            detalhes_local = resultado["detalhes"]
            for grupo_res, itens_res in detalhes_local.items():
                destino = detalhes_tags.setdefault(grupo_res, [])
                for rel_res, diffs_res in itens_res:
                    existente_res = next((d for r, d in destino if r == rel_res), None)
                    if existente_res is None:
                        destino.append((rel_res, list(diffs_res)))
                    else:
                        existente_res.extend(d for d in diffs_res if d not in existente_res)
            erros_tags.extend(resultado["erros"])
            avisos_tags.extend(resultado["avisos"])
            for grupo_res, total_res in resultado["por_grupo"].items():
                # Soma entre arquivos (dentro do arquivo já é no
                # máximo 1 por grupo): álbum com N faixas = N.
                por_grupo[grupo_res] = por_grupo.get(grupo_res, 0) + total_res
            if resultado["alterado"]:
                alterados += 1
            capas_gravadas += int(resultado["capas"])
            alterados_rg += int(resultado["rg_alterados"])
            for detalhe_rg in resultado["rg_detalhes"]:
                if detalhe_rg not in detalhes_rg:
                    detalhes_rg.append(detalhe_rg)
            if resultado.get("letra_upgrade"):
                letras_upgrade.append(_curto(caminho, pasta))
            if not humano_tags:
                return
            diffs_bloco: list[str] = []
            grupo_bloco = ""
            for grupo_res, itens_res in detalhes_local.items():
                for _rel_res, diffs_res in itens_res:
                    if diffs_res and not grupo_bloco:
                        grupo_bloco = grupo_res
                    for diff_res in diffs_res:
                        if diff_res not in diffs_bloco:
                            diffs_bloco.append(diff_res)
            chave_grupo, rotulo_grupo = info_album_tags.get(caminho, ("", ""))[:2]
            if chave_grupo and chave_grupo not in grupos_emitidos:
                # Painel uma vez, no início do grupo do álbum.
                grupos_emitidos.add(chave_grupo)
                if mostrar_viva_tags:
                    linha_viva_tags.marcar_apagada()
                    _sumir_bloco_transitorio()
                _retro.emitir(
                    _retro.painel_album_tags(ap, grupo_bloco or rotulo_grupo),
                    sem_simbolo=True,
                )
            erros_bloco = [
                str(erro_res).removeprefix(f"{caminho}: ").removeprefix(f"{os.path.basename(caminho)}: ")
                for erro_res in resultado["erros"]
            ]
            if diffs_bloco and erros_bloco:
                status_bloco = "atencao"
            elif erros_bloco:
                status_bloco = "erro"
            elif diffs_bloco:
                status_bloco = "alterado"
            elif caminho in tocados_tags:
                status_bloco = "inalterado"
            else:
                status_bloco = "atencao"
            detalhes_bloco: list[Any] = [("Erro", erro_bloco) for erro_bloco in erros_bloco]
            if resultado.get("letra_upgrade"):
                detalhes_bloco.append(("Letra", str(resultado["letra_upgrade"])))
                if status_bloco == "inalterado":
                    status_bloco = "atencao"
            if not diffs_bloco and not erros_bloco:
                resultado_texto = (
                    "sem alteração"
                    if caminho in tocados_tags
                    else "fora do lote (--limit)"
                    if caminho in candidatos
                    else "pulado (resume/incremental)"
                )
                detalhes_bloco.append(("Resultado", resultado_texto))
            # A viva some no bloco, sem linha permanente; se outra
            # etapa continua, ela volta embaixo do bloco.
            if mostrar_viva_tags:
                linha_viva_tags.marcar_apagada()
                _sumir_bloco_transitorio()
            _retro.emitir(
                _retro.bloco_arquivo_tags(
                    ap,
                    str(resultado["nome"]),
                    status=status_bloco,
                    indice=int(resultado["posicao"]),
                    total=len(catalogo_tags),
                    diffs=diffs_bloco,
                    detalhes=detalhes_bloco,
                ),
                sem_simbolo=True,
            )
            if mostrar_viva_tags:
                linha_viva_tags.desenhar()

        try:
            if catalogo_tags:
                from concurrent.futures import ThreadPoolExecutor, as_completed

                pool_tags = ThreadPoolExecutor(
                    max_workers=min(trabalhadores_tags, len(catalogo_tags)),
                    thread_name_prefix="dzdl-tags",
                )
                futuros_tags = {
                    pool_tags.submit(_processar_arquivo_tags_seguro, posicao, caminho): posicao
                    for posicao, caminho in enumerate(ordem_emissao_tags, 1)
                }
                # Paralelo continua; emissão é contígua na ordem do
                # álbum (bufferiza concluído posterior). Ctrl+C:
                # bloco já emitido fica, bufferizado não vira
                # fantasma e nenhum resumo sai depois.
                prontos_tags: dict[int, Any] = {}
                proxima_emissao = 1
                try:
                    for futuro_tags in as_completed(futuros_tags):
                        if _cancelado():
                            raise KeyboardInterrupt
                        prontos_tags[futuros_tags[futuro_tags]] = futuro_tags.result()
                        while proxima_emissao in prontos_tags:
                            if _cancelado():
                                raise KeyboardInterrupt
                            resultado_tags = prontos_tags.pop(proxima_emissao)
                            proxima_emissao += 1
                            if isinstance(resultado_tags, BaseException):
                                raise resultado_tags
                            if resultado_tags is not None:
                                _emitir_resultado_tags(resultado_tags)
                    if _cancelado():
                        raise KeyboardInterrupt
                except BaseException:
                    # Ctrl+C/pipe fechado: pendentes cancelam, viva
                    # some, checkpoint do já concluído fica; nenhum
                    # resumo falso depois da interrupção.
                    evento_parar_trabalho.set()
                    for futuro_tags in futuros_tags:
                        futuro_tags.cancel()
                    pool_tags.shutdown(wait=False, cancel_futures=True)
                    raise
                pool_tags.shutdown(wait=True)
        finally:
            _parar_viva_tags()
        # Agregação do catálogo uma vez só, igual ao lote antigo:
        # falha é erro; álbum sem enriquecimento é aviso visível.
        incompletos_cat = list(estado_catalogo.get("incompletos") or [])
        falhas_cat = list(estado_catalogo.get("falhas") or [])
        if incompletos_cat:
            primeiro_inc = incompletos_cat[0].split(": catálogo (álbum): ", 1)[-1]
            avisos_tags.append(
                f"catálogo: {len(incompletos_cat)} arquivo(s) sem "
                f"enriquecimento do álbum, retag incompleto (retomada tenta de novo); "
                f"primeiro: {primeiro_inc}"
            )
        if falhas_cat:
            primeiro_falha = falhas_cat[0]
            for marcador_falha in (": catálogo (álbum): ", ": catálogo: "):
                if marcador_falha in primeiro_falha:
                    primeiro_falha = primeiro_falha.split(marcador_falha, 1)[-1]
                    break
            erros_tags.append(
                f"catálogo: {len(falhas_cat)} arquivo(s) com retag de catálogo "
                f"incompleto (retomada tenta de novo); primeiro erro: {primeiro_falha}"
            )
        sugestoes: list[tuple[str, str]] = []
        if getattr(args, "suggest_names", False):
            sugestoes = nomes_sugeridos(pasta, limite=limite_local, workers=trabalhadores_tags)
        if not dry:
            for progresso_fim in (
                progresso_tags,
                progresso_catalogo,
                progresso_rg,
                progresso_capas,
                progresso_mb,
            ):
                if progresso_fim is not None:
                    progresso_fim.terminar()
        undo_gravados = 0
        if _fechar_undo_tags is not None and snapshot_tags:
            undo_gravados = _fechar_undo_tags(
                apenas=tocados_tags, renomeados=estado_catalogo.get("renomeados") or {}
            )
        tocados_retag = set(arquivos_tags) | set(arquivos_catalogo) | set(arquivos_mb)
        relatorio = {
            "pasta": pasta,
            "undo_arquivos": undo_gravados,
            "total_arquivos": len(catalogo_tags),
            "examinados": len(tocados_tags),
            "tocados": len(tocados_tags),
            "fora_do_lote": fora_do_lote_tags,
            "limite": limite_local,
            "truncado": bool(limite_local is not None and fora_do_lote_tags),
            "alterados": alterados,
            "sem_alteracao": max(0, len(tocados_retag) - alterados) if quer_retag else 0,
            "detalhes": {
                grupo: [{"arquivo": rel, "diff": diffs} for rel, diffs in itens]
                for grupo, itens in sorted(detalhes_tags.items())
            },
            "capas": capas_gravadas,
            "erros": erros_tags,
            "avisos": avisos_tags,
            "dry_run": dry,
            "multi_tags": multi,
            "offline": bool(getattr(args, "offline", False)),
            "grupos": por_grupo,
            "sugestoes": [{"caminho": c, "sugerido": n} for c, n in sugestoes],
            "pulados_resume": pulados,
            "pulados_capas": len(capas_concluidas),
            "erros_varredura": erros_varredura_tags,
            "replaygain_alterados": alterados_rg,
            "replaygain_detalhes": detalhes_rg,
            "letra_upgrade_alvo": letras_upgrade,
        }
        if getattr(args, "report", ""):
            texto_relatorio = json.dumps(relatorio, ensure_ascii=False, indent=2)
            if args.report == "-":
                print(texto_relatorio, flush=True)
            else:
                with open(os.path.expanduser(args.report), "w", encoding="utf-8") as fh:
                    fh.write(texto_relatorio + "\n")
                _linha(f"Tags: relatório em {destino_curto(args.report)}")
        elif quer_json:
            print(json.dumps(relatorio, ensure_ascii=False, indent=2), flush=True)
        elif atalho_tags:
            # Atalho limpo: só o resumo total, texto puro.
            extras_atalho = ""
            if capas_gravadas:
                extras_atalho += f" · {capas_gravadas} capa(s) {'seriam embutidas' if dry else 'embutida(s)'}"
            if alterados_rg:
                extras_atalho += f" · {alterados_rg} ReplayGain"
            print(
                f"Tags: {alterados} arquivo(s) {'seriam alterados' if dry else 'alterado(s)'}"
                f"{extras_atalho}"
                f" · {relatorio['sem_alteracao']} sem alteração"
                f" · {len(erros_tags)} erro(s)",
                flush=True,
            )
        elif humano_tags:
            if sugestoes:
                _retro.emitir(
                    ap.painel(
                        "NOMES SUGERIDOS",
                        linhas=[f"{_curto(c, pasta)} -> {n}" for c, n in sugestoes],
                    ),
                    sem_simbolo=True,
                )
            if detalhes_rg:
                _retro.emitir(ap.painel("REPLAYGAIN", linhas=detalhes_rg), sem_simbolo=True)
            campos: dict[str, int] = {}
            for itens_campos in detalhes_tags.values():
                for _rel_campos, diffs_campos in itens_campos:
                    for diff_campos in diffs_campos:
                        campo_nome = diff_campos.split(":", 1)[0].split(" (", 1)[0].strip()
                        campos[campo_nome] = campos.get(campo_nome, 0) + 1
            # Resumo igual ao qobuz: analisados/atualizados/já
            # corretos/pulados/capas/erros, título da simulação.
            linhas_resumo: list[tuple[str, Any, str]] = [
                ("Arquivos analisados", len(catalogo_tags), "arquivo(s) de áudio na pasta"),
                (
                    "Seriam atualizados" if dry else "Atualizados",
                    alterados,
                    "arquivo(s) com tags e/ou capa alteradas",
                ),
                (
                    "Já corretos",
                    max(0, len(tocados_retag) - alterados)
                    if quer_retag
                    else max(0, len(tocados_tags) - capas_gravadas),
                    "arquivo(s) tocados já corretos",
                ),
            ]
            if pulados:
                linhas_resumo.append(
                    ("Pulados (já feitos)", pulados, "processados antes (--incremental/--resume)")
                )
            if fora_do_lote_tags:
                linhas_resumo.append(("Fora do lote", fora_do_lote_tags, "aguardando próximo --limit"))
            if quer_capas:
                linhas_resumo.append(
                    (
                        "Capas que seriam embutidas" if dry else "Capas embutidas",
                        capas_gravadas,
                        "capa(s) Apple primeiro, Deezer por último",
                    )
                )
            if campos:
                top_campos = ", ".join(
                    f"{c} ({n})" for c, n in sorted(campos.items(), key=lambda kv: -kv[1])[:10]
                )
                linhas_resumo.append(("Campos", top_campos, "mais alterados"))
            if avisos_tags:
                linhas_resumo.append(("Avisos", "; ".join(avisos_tags), "pendência p/ retomada"))
            if letras_upgrade:
                linhas_resumo.append(
                    (
                        "Letra p/ upgrade",
                        len(letras_upgrade),
                        "tradução fora do idioma alvo; rode dzdl lyrics",
                    )
                )
            linhas_resumo.append(("Erros", len(erros_tags), "falhas ao consultar o Deezer ou gravar tags"))
            comando_tags = _comando_sem_dry_run() if dry and alterados else ""
            rotulo_tags = "Para aplicar de verdade"
            if not comando_tags and undo_gravados and not dry:
                comando_tags = _comando_undo(args, pasta, "tags")
                rotulo_tags = "Para desfazer"
            _retro.emitir(
                ap.resumo(
                    f"Resumo{' da simulação' if dry else ''}",
                    linhas_resumo,
                    conclusao=(
                        "Simulação concluída -- nenhum arquivo foi alterado."
                        if dry
                        else "Correção de tags concluída."
                    ),
                    status_conclusao="atencao" if erros_tags else "alterado",
                    comando=comando_tags,
                    rotulo_comando=rotulo_tags,
                ),
                sem_simbolo=True,
            )
        return 1 if erros_tags or erros_varredura_tags else 0
    elif args.comando == "cleanup":
        # --force sozinho nunca apaga: só --apagar remove. Lixeira
        # do iOS acompanha: simulação reporta o que liberaria,
        # --apagar força o throttle (sem atropelar desligada/env).
        apagar = bool(getattr(args, "apagar", False)) and not dry
        from deezer_dl.biblioteca import lixeira as lixeira_mod

        resultado_lixeira = _gatilho_lixeira(
            args, forcar=apagar, dry_run=not apagar, limite_itens=limite_local
        )
        resultado = limpeza(
            pasta, apagar=apagar, idade_horas=getattr(args, "idade", None), limite=limite_local
        )
        temporarios_limpeza = [str(c) for c in cast(Any, resultado.get("temporarios", []))]
        pastas_limpeza = [str(c) for c in cast(Any, resultado.get("pastas_vazias", []))]
        erros_limpeza = [str(e) for e in cast(Any, resultado.get("erros", []))]
        total = len(temporarios_limpeza) + len(pastas_limpeza)
        if quer_json:
            print(
                json.dumps(
                    {
                        **resultado,
                        "apagado": apagar,
                        "dry_run": dry,
                        "total": total,
                        "trash": resultado_lixeira.como_dict(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if erros_limpeza else 0
        else:
            from deezer_dl.ui import retroativos as _retro

            itens_limpeza = [
                (_curto(c, pasta), "alterado" if apagar else "atencao", [("Tipo", "temporário")])
                for c in temporarios_limpeza
            ] + [
                (_curto(c, pasta), "alterado" if apagar else "atencao", [("Tipo", "pasta vazia")])
                for c in pastas_limpeza
            ]
            blocos_limpeza: list = [
                ap.painel(
                    "CLEANUP",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        ("Modo", "apagando" if apagar else "simulação (nada apagado; --apagar remove)"),
                        (
                            "Candidatos",
                            _rotulo_truncado(
                                int(str(resultado.get("total_candidatos") or total)), total, limite_local
                            ),
                        ),
                        ("Lixeira", lixeira_mod.detalhe_curto(resultado_lixeira)),
                    ],
                ),
                ap.legenda_cores(),
                *_retro.blocos_itens_simples(ap, itens_limpeza),
            ]
            if erros_limpeza:
                blocos_limpeza.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [("Erro", "erro", [erro]) for erro in erros_limpeza],
                        total_verificados=total + len(erros_limpeza),
                        indices=[total + i + 1 for i in range(len(erros_limpeza))],
                    )
                )
            comando_limpeza = ""
            if not apagar and (total or resultado_lixeira.bytes_liberados):
                comando_limpeza = "dzdl "
                if getattr(args, "perfil", ""):
                    comando_limpeza += f"--perfil {_citar_arg(args.perfil)} "
                comando_limpeza += f"cleanup {_citar_arg(pasta)} --apagar"
                if limite_local is not None:
                    comando_limpeza += f" --limit {limite_local}"
                if getattr(args, "idade", None) is not None:
                    comando_limpeza += f" --idade {args.idade:g}"
            blocos_limpeza.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Temporários", len(temporarios_limpeza), "arquivo(s)"),
                        ("Pastas vazias", len(pastas_limpeza), "pasta(s)"),
                        ("Erros", len(erros_limpeza), "item(ns)"),
                    ],
                    conclusao=(
                        f"Cleanup: {total} item(ns) {'removido(s)' if apagar else 'seriam removidos'}"
                        + (
                            f" · lixeira {'liberou' if apagar else 'liberaria'} "
                            f"{lixeira_mod.formatar_bytes(resultado_lixeira.bytes_liberados)}"
                            if resultado_lixeira.bytes_liberados
                            else ""
                        )
                    ),
                    status_conclusao="atencao" if erros_limpeza else "alterado",
                    comando=comando_limpeza,
                    rotulo_comando="Para apagar",
                )
            )
            _retro.emitir(*blocos_limpeza)
            return 1 if erros_limpeza else 0
    elif args.comando == "organize":
        journal = getattr(args, "journal", "") or os.path.join(
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "organize-journal.jsonl"
        )
        detalhes_org: dict[str, Any] = {}
        todos_antes_org, erros_varredura_org = listar_audio_com_erros(pasta)
        if getattr(args, "undo", False) or getattr(args, "desfazer", False):
            movidos, erros_organize = desfazer_organizar(
                journal, dry_run=dry, raiz=pasta, limite=limite_local, detalhes=detalhes_org
            )
            verbo = "seriam devolvidos" if dry else "devolvido(s)"
        else:
            movidos, erros_organize = organizar(
                pasta,
                dry_run=dry,
                folder_format=getattr(args, "folder_format", "") or settings.folder_format,
                track_format=getattr(args, "track_format", "") or settings.track_format,
                journal="" if dry else journal,
                workers=trabalhadores,
                limite=limite_local,
                forcar=bool(getattr(args, "force", False)),
                detalhes=detalhes_org,
                include_playlists=bool(getattr(args, "include_playlists", False)),
            )
            verbo = "seriam movidos" if dry else "movido(s)"
        erros_organize = [*erros_varredura_org, *erros_organize]
        if quer_json:
            saida_org: dict[str, object] = {
                "movidos": movidos,
                "erros": erros_organize,
                "dry_run": dry,
                "undo": bool(getattr(args, "undo", False) or getattr(args, "desfazer", False)),
                "total_arquivos": detalhes_org.get("total_arquivos", len(todos_antes_org)),
                "examinados": detalhes_org.get("examinados", len(todos_antes_org)),
                "truncado": detalhes_org.get("truncado", False),
                "limite": limite_local,
                "substituidos": detalhes_org.get("substituidos", []),
                "avisos": detalhes_org.get("avisos", []),
                "pendentes": detalhes_org.get("pendentes", 0),
            }
            if getattr(args, "show_files", False):
                origens_org = {origem for origem, _d in movidos}
                saida_org["arquivos"] = [{"caminho": c, "move": c in origens_org} for c in todos_antes_org]
            print(json.dumps(saida_org, ensure_ascii=False, indent=2))
        else:
            from deezer_dl.ui import retroativos as _retro

            por_destino: dict[str, list[tuple[str, str]]] = {}
            for origem, destino in movidos:
                por_destino.setdefault(os.path.dirname(destino), []).append((origem, destino))
            blocos_org: list = [
                ap.painel(
                    "ORGANIZAÇÃO DA BIBLIOTECA",
                    pares=[
                        ("Pasta", _curto(pasta)),
                        (
                            "Modo",
                            "simulação (nada movido)"
                            if dry
                            else ("desfazer" if getattr(args, "undo", False) else "organizando"),
                        ),
                        ("Arquivos", f"{len(movidos)} {verbo}"),
                        (
                            "Biblioteca",
                            _rotulo_truncado(
                                int(str(detalhes_org.get("total_arquivos") or len(todos_antes_org))),
                                int(str(detalhes_org.get("examinados") or len(todos_antes_org))),
                                limite_local,
                            ),
                        ),
                    ],
                ),
                ap.legenda_cores(),
            ]
            todos_org = todos_antes_org
            posicoes_org = {c: i + 1 for i, c in enumerate(todos_org)}
            for destino_movido in (d for _o, d in movidos):
                posicoes_org.setdefault(destino_movido, len(posicoes_org) + 1)
            for destino_pasta in sorted(por_destino):
                blocos_org.append(
                    ap.painel(
                        "DESTINO",
                        pares=[("Pasta", _curto(destino_pasta, pasta) or ".")],
                    )
                )
                pares_destino = por_destino[destino_pasta]
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _nome_musica_artista(origem if dry else destino),
                                "atencao" if dry else "alterado",
                                [("Destino", os.path.basename(destino))],
                            )
                            for origem, destino in pares_destino
                        ],
                        total_verificados=len(todos_org) or len(movidos),
                        indices=[
                            posicoes_org.get(origem, posicoes_org.get(destino, i + 1))
                            for i, (origem, destino) in enumerate(pares_destino)
                        ],
                    )
                )
            if getattr(args, "show_files", False):
                movidos_origem = {origem for origem, _destino in movidos}
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _nome_musica_artista(caminho),
                                "atencao" if caminho in movidos_origem else "inalterado",
                                [("Resultado", "move" if caminho in movidos_origem else "fica")],
                            )
                            for caminho in todos_antes_org
                        ],
                        total_verificados=len(todos_antes_org),
                    )
                )
            if erros_organize:
                # Erros antes do resumo: resumo é sempre o fim.
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [
                            (
                                _nome_musica_artista(e.split(": ", 1)[0])
                                if os.path.isfile(e.split(": ", 1)[0])
                                else "Erro",
                                "erro",
                                [e.split(": ", 1)[-1]],
                            )
                            for e in erros_organize
                        ],
                        total_verificados=len(todos_org) or len(erros_organize),
                        indices=[
                            posicoes_org.get(e.split(": ", 1)[0], len(todos_org) or 1) for e in erros_organize
                        ],
                    )
                )
            avisos_org = [str(a) for a in cast(Any, detalhes_org.get("avisos", []))]
            if avisos_org:
                blocos_org.extend(
                    _retro.blocos_itens_simples(
                        ap,
                        [("Aviso", "atencao", [aviso]) for aviso in avisos_org],
                        total_verificados=len(todos_org) or len(avisos_org),
                        indices=[len(todos_org) or 1] * len(avisos_org),
                    )
                )
            comando_undo = ""
            if not dry and movidos and not getattr(args, "undo", False):
                comando_undo = _comando_undo(args, pasta, "organize")
            blocos_org.append(
                ap.resumo(
                    "Resumo",
                    [
                        ("Movidos", len(movidos), f"arquivo(s) {verbo}"),
                        ("Destinos", len(por_destino), "pasta(s) de destino"),
                        ("Erros", len(erros_organize), "arquivo(s) com falha"),
                        (
                            "Substituídos",
                            len(detalhes_org.get("substituidos", [])),
                            "p/ quarentena (undo devolve)",
                        ),
                        ("Pendentes", int(str(detalhes_org.get("pendentes") or 0)), "no diário"),
                    ],
                    conclusao=f"Organize: {len(movidos)} arquivo(s) {verbo}",
                    status_conclusao="atencao" if erros_organize else "alterado",
                    comando=comando_undo,
                    rotulo_comando="Para desfazer",
                    sufixo_comando=f"(diário: {_curto(journal)})" if comando_undo else "",
                )
            )
            _retro.emitir(*blocos_org)
        return 1 if erros_organize else 0
    elif args.comando == "lyrics":
        if getattr(args, "lyrics_watch", False):
            args.alvo = pasta
            return _cmd_watch(args)
        if getattr(args, "undo_list", False):
            return _listar_undo_retroativo(args, pasta, "lyrics", settings)
        if getattr(args, "undo", False):
            if getattr(args, "undo_force", False):
                args.force = True
            return _desfazer_retroativo(args, pasta, "lyrics", settings)
        # Config atual relida na hora: --force sobrescreve com o
        # desenho vigente (formato/local/tradução), não o do início
        # de uma sessão longa nem padrão desatualizado.
        settings = _settings(args)
        # Retroativo pelo motor do núcleo, com workers reais
        # (--max-workers): cada arquivo é independente.
        if getattr(args, "formato", ""):
            settings.lyrics_format = args.formato
        if getattr(args, "local", ""):
            settings.lyrics_location = args.local
        if getattr(args, "word_sync", False):
            settings.lyrics_word_sync = True
        if getattr(args, "traducao_separada", False):
            settings.lyrics_translation_layout = "separadas"
            settings.lyrics_separate_translation = True
        if getattr(args, "sem_traducao_separada", False):
            settings.lyrics_translation_layout = "juntas"
            settings.lyrics_separate_translation = False
        if getattr(args, "layout_traducao", ""):
            settings.lyrics_translation_layout = args.layout_traducao
            settings.lyrics_separate_translation = args.layout_traducao == "separadas"
        if getattr(args, "traducao_automatica", False):
            settings.lyrics_auto_translation = True
        if getattr(args, "sem_traducao_automatica", False):
            settings.lyrics_auto_translation = False
        # --no-only-synced-lyrics legado: aceito, sem efeito.
        settings.only_synced_lyrics = True
        settings.synced_lyrics = True
        if getattr(args, "no_lyrics", False):
            settings.lyrics = False
        if getattr(args, "provedor", None):
            settings.lyrics_providers = ",".join(args.provedor)
        provedores_letra = _validar_provedores_letra(settings)
        todos_letra, erros_varredura_letra = listar_audio_com_erros(pasta)
        arquivos = todos_letra
        posicoes_letra = {c: i + 1 for i, c in enumerate(todos_letra)}
        # Progresso amarrado aos requisitos de saída (review devin
        # PR #8): formato/local (e sincronia/tradução/provedores)
        # diferentes são outro trabalho -- LRC embutido feito não
        # pula o TTML externo pedido depois com --incremental.
        modo_letra = ":".join(
            [
                "lyrics",
                settings.lyrics_format,
                settings.lyrics_location,
                "word" if settings.lyrics_word_sync else "linha",
                "layout:" + (settings.lyrics_translation_layout or "juntas"),
                "trad:" + settings.lyrics_translation_lang
                if settings.lyrics_auto_translation
                else "sem-trad",
                "sync",
                "so-sync",
                "ttml-legado" if settings.lyrics_ttml else "sem-ttml-legado",
                ",".join(provedores_letra) or "padrao",
            ]
        )
        forcar_letra = bool(getattr(args, "force", False))
        refazer_pausas = bool(getattr(args, "refazer_pausas", False))
        progresso_letra, a_processar_letra, pulados_letra = _progresso_retroativo(
            args, pasta, modo_letra, arquivos, dry=dry, forcar=forcar_letra
        )
        if pulados_letra:
            # Saída externa apagada não muda a assinatura do áudio:
            # quem o progresso pularia mas está sem a saída pedida
            # volta p/ a fila (review devin PR #8).
            from deezer_dl.biblioteca.local import _tags as _tags_letra

            na_fila = set(a_processar_letra)
            for caminho in arquivos:
                if caminho not in na_fila and _saidas_letra_faltantes(
                    settings, caminho, _tags_letra(caminho)
                ):
                    na_fila.add(caminho)
            a_processar_letra = [c for c in arquivos if c in na_fila]
            pulados_letra = len(arquivos) - len(a_processar_letra)
        if refazer_pausas:
            # Só candidatos com pausa gravada ocupam o lote/rede.
            a_processar_letra = [c for c in a_processar_letra if "♪ ♪ ♪" in _texto_letra_atual(c)]
            pulados_letra = len(arquivos) - len(a_processar_letra)
        # --limit depois de resume/incremental/refazer, tentados p/
        # o fim: sem-letra não bloqueia a fila p/ sempre.
        usa_tentados_letra = bool(
            (getattr(args, "resume", False) or getattr(args, "incremental", False)) and not forcar_letra
        )
        ordenados_letra = sorted(
            a_processar_letra,
            key=lambda c: (
                1 if usa_tentados_letra and progresso_letra.ja_tentado(c) else 0,
                posicoes_letra.get(c, 0),
            ),
        )
        fora_do_lote_letra = 0
        if limite_local is not None:
            fora_do_lote_letra = max(0, len(ordenados_letra) - limite_local)
            a_processar_letra = ordenados_letra[:limite_local]
        else:
            a_processar_letra = ordenados_letra
        arquivos = a_processar_letra
        trabalhadores = getattr(args, "max_workers", None) or settings.max_workers
        snapshot_letra = {}
        _fechar_undo_letra = None
        if not dry and a_processar_letra and not getattr(args, "no_undo", False):
            from deezer_dl.biblioteca import desfazer as _desfazer_letra

            snapshot_letra = _desfazer_letra.snapshot_arquivos(a_processar_letra)
            _fechar_undo_letra = _desfazer_letra.registrar_fechamento(
                _diario_undo(args, "lyrics"), pasta, snapshot_letra
            )
        if not quer_json:
            from deezer_dl.ui import retroativos as _retro_ini

            _destino_letra = {
                ("lrc", "embutida"): "LRC embutida",
                ("lrc", "arquivo"): "arquivo .lrc",
                ("lrc", "ambos"): "LRC embutida + arquivo .lrc",
                ("ttml", "embutida"): "TTML embutida",
                ("ttml", "arquivo"): "arquivo .ttml",
                ("ttml", "ambos"): "TTML embutida + arquivo .ttml",
                ("ambos", "embutida"): "LRC + TTML embutidas",
                ("ambos", "arquivo"): "arquivos .lrc + .ttml",
                ("ambos", "ambos"): "LRC + TTML embutidas e em arquivo",
            }.get((settings.lyrics_format, settings.lyrics_location), "letra")
            _pares_letra = [
                ("Pasta", _curto(pasta)),
                (
                    "Idioma alvo",
                    (str(settings.lyrics_translation_lang or "").strip() or "nenhum").upper(),
                ),
                ("Gravação", _destino_letra),
            ]
            if provedores_letra:
                _pares_letra.append(
                    ("Provedor", "só " + ", ".join(_rotulo_provedor_letra(n) for n in provedores_letra))
                )
            else:
                _pares_letra.append(
                    (
                        "Prioridade",
                        "humana no alvo > automática no alvo (opt-in) > humana fora do alvo > monolíngue",
                    )
                )
            _pares_letra.append(
                (
                    "Sincronia",
                    "só letra sincronizada (regra absoluta)",
                )
            )
            _pares_letra.append(
                (
                    "Tradução nas tags",
                    "separadas: LYRICS só original + LYRICS-<LANG> só tradução "
                    "(opt-in; maioria dos players não lê o campo separado)"
                    if settings.lyrics_translation_layout == "separadas"
                    else "juntas: original e tradução intercalados no LYRICS, mesmo timestamp",
                )
            )
            if settings.lyrics_auto_translation:
                _pares_letra.append(
                    (
                        "Tradução automática",
                        "ligada: Google p/ o alvo sem humana no alvo, vence humana fora do alvo (linhas ao Google; "
                        "desligue com --sem-traducao-automatica)",
                    )
                )
            else:
                # Nunca silêncio: desligada diz o motivo e o efeito
                # (sem idioma alvo, nem a humana é buscada).
                _pares_letra.append(
                    (
                        "Tradução automática",
                        "desligada no config: Google não entra"
                        + (
                            " e sem idioma alvo a tradução humana também não é buscada"
                            if not str(settings.lyrics_translation_lang or "").strip()
                            else " (tradução humana ainda é buscada)"
                        )
                        + "; ligue com --traducao-automatica",
                    )
                )
            _pares_letra.append(
                (
                    "Paralelismo",
                    f"{trabalhadores} faixas por vez" if trabalhadores > 1 else "1 faixa por vez",
                )
            )
            if refazer_pausas:
                _pares_letra.append(("Refazer pausas", "só letras com ♪ ♪ ♪ gravadas"))
            if forcar_letra and not refazer_pausas:
                _pares_letra.append(("Forçado", "letras existentes serão refeitas (--force)"))
            if dry:
                _pares_letra.append(("Simulação", "nada será gravado (--dry-run)"))
            _retro_ini.emitir(
                ap.painel("LETRAS RETROATIVAS", pares=_pares_letra),
                ap.legenda_cores(
                    [
                        ("verde", "letra inserida ou alterada"),
                        ("amarelo", "atenção: letra não encontrada ou falha ao gravar"),
                        ("cinza", "nada a alterar"),
                        ("vermelho", "erro"),
                    ]
                ),
            )
            if a_processar_letra:
                _nota_pulados = f" ({pulados_letra} já em dia, pulados)" if pulados_letra else ""
                _retro_ini.emitir(
                    ap.texto(f"{len(a_processar_letra)} arquivo(s) para verificar{_nota_pulados}.")
                )
        concluidas_letra = [0]

        def _item_letra(caminho: str, estado: str, fonte: str) -> tuple[str, str, list[tuple[str, str]]]:
            """Bloco de uma faixa, mesmo desenho do qobuz."""
            if estado == "gravada":
                return (
                    _nome_musica_artista(caminho),
                    "alterado",
                    [
                        ("Resultado", "Alterada -- letra inserida"),
                        (
                            "Agora",
                            _meta_letra_arquivo(terminal(settings.accent_color), settings, caminho, fonte)
                            or fonte
                            or "-",
                        ),
                    ],
                )
            if estado in ("sem-letra", "sem-tags", "sem-sincronia", "parcial", "erro", "desligada"):
                return (
                    _nome_musica_artista(caminho),
                    "erro" if estado == "erro" else "atencao",
                    [
                        (
                            "Resultado",
                            "Erro -- falha ao gravar a letra"
                            if estado == "erro"
                            else "Atenção -- sem letra sincronizada"
                            if estado == "sem-sincronia"
                            else "Atenção -- nenhuma letra encontrada"
                            if estado == "sem-letra"
                            else f"Atenção -- {estado}",
                        ),
                        ("Motivo", fonte or estado),
                    ],
                )
            if estado == "existente":
                return (
                    _nome_musica_artista(caminho),
                    "inalterado",
                    [
                        ("Resultado", "Sem alterações"),
                        (
                            "Atual",
                            _meta_letra_retroativa(terminal(settings.accent_color), settings, fonte)
                            or fonte
                            or "já completa",
                        ),
                    ],
                )
            if estado == "dry-run":
                return (
                    _nome_musica_artista(caminho),
                    "atencao",
                    [("Resultado", "Seria alterada"), ("Motivo", fonte or "seria processada")],
                )
            return (
                _nome_musica_artista(caminho),
                "inalterado",
                [("Resultado", "Sem alterações"), ("Atual", "pulado (resume)")],
            )

        # Bloco sai ao concluir, na ordem da leva (igual qobuz):
        # sem linha prévia "[01/17] nome — estado" sem cor repetindo
        # o bloco depois (foto 2026-12-27). Paralelo fora de ordem
        # espera o anterior p/ o índice nunca andar p/ trás.
        _blocos_pendentes: dict[str, tuple[str, str]] = {}
        _proximo_bloco = [0]

        def _emitir_blocos_prontos() -> None:
            if quer_json:
                return
            from deezer_dl.ui import retroativos as _retro_bloco

            while _proximo_bloco[0] < len(a_processar_letra):
                caminho_b = a_processar_letra[_proximo_bloco[0]]
                if caminho_b not in _blocos_pendentes:
                    return
                estado_b, fonte_b = _blocos_pendentes.pop(caminho_b)
                _proximo_bloco[0] += 1
                _retro_bloco.emitir(
                    *_retro_bloco.blocos_itens_simples(
                        ap,
                        [_item_letra(caminho_b, estado_b, fonte_b)],
                        total_verificados=len(todos_letra),
                        indices=[posicoes_letra.get(caminho_b, _proximo_bloco[0])],
                    )
                )

        def _checkpoint_letra(resultado: tuple[str, str, str]) -> None:
            concluidas_letra[0] += 1
            caminho, estado, _fonte = resultado
            try:
                _blocos_pendentes[caminho] = (estado, _fonte)
                _emitir_blocos_prontos()
            except (BrokenPipeError, OSError, UnicodeEncodeError):
                pass  # progresso nunca derruba a gravação
            if not dry:
                if estado in ("gravada", "existente"):
                    progresso_letra.marcar(caminho)
                elif estado in (
                    "sem-letra",
                    "sem-tags",
                    "sem-sincronia",
                    "parcial",
                    "erro",
                    "desligada",
                ):
                    # Tentado invalida feito antigo e vai p/ o fim
                    # da fila no próximo lote com --limit.
                    progresso_letra.marcar_tentado(caminho)

        resultados_letra = _paralelo_limite(
            a_processar_letra,
            lambda caminho: (
                caminho,
                *_processar_letra_arquivo(
                    args,
                    settings,
                    caminho,
                    force=forcar_letra,
                    dry_run=dry,
                    **({"refazer_pausas": True} if refazer_pausas else {}),
                ),
            ),
            trabalhadores,
            ao_concluir=_checkpoint_letra,
        )
        gravados = sum(1 for _c, estado, _f in resultados_letra if estado == "gravada")
        sem_letra = [
            caminho
            for caminho, estado, _f in resultados_letra
            if estado in ("sem-letra", "sem-tags", "sem-sincronia", "parcial", "erro", "desligada")
        ]
        provedores_usados: dict[str, int] = {}
        for _c, estado, fonte_letra in resultados_letra:
            if estado == "gravada" and fonte_letra:
                provedores_usados[fonte_letra] = provedores_usados.get(fonte_letra, 0) + 1
        if not dry:
            progresso_letra.terminar()
        undo_letra = 0
        if _fechar_undo_letra is not None and snapshot_letra:
            undo_letra = _fechar_undo_letra(
                apenas={c for c, estado, _f in resultados_letra if estado in ("gravada", "parcial")}
            )
        if quer_json:
            print(
                json.dumps(
                    {
                        "arquivos": [{"caminho": c, "estado": e, "fonte": f} for c, e, f in resultados_letra],
                        "gravadas": gravados,
                        "sem_letra": sem_letra,
                        "pulados": pulados_letra,
                        "total_arquivos": len(todos_letra),
                        "examinados": len(a_processar_letra),
                        "fora_do_lote": fora_do_lote_letra,
                        "limite": limite_local,
                        "truncado": bool(fora_do_lote_letra),
                        "erros_varredura": erros_varredura_letra,
                        "provedores": provedores_usados,
                        "dry_run": dry,
                        "undo_arquivos": undo_letra,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if (sem_letra and not dry) or erros_varredura_letra else 0
        from deezer_dl.ui import retroativos as _retro

        _sem_alteracao = sum(1 for _c, e, _f in resultados_letra if e == "existente")
        _erros_letra = sum(1 for _c, e, _f in resultados_letra if e == "erro")
        if not a_processar_letra:
            _retro.emitir(
                ap.conclusao(
                    f"Nada a fazer: os {pulados_letra} arquivo(s) já estavam em dia. "
                    "Rode sem --resume/--incremental para refazer tudo."
                    if pulados_letra
                    else "Nenhum arquivo de áudio encontrado na pasta.",
                    status="inalterado" if pulados_letra else "atencao",
                )
            )
            return 1 if erros_varredura_letra else 0
        _retro.emitir(
            ap.resumo(
                "Resumo",
                [
                    ("Arquivos analisados", len(a_processar_letra), "faixas encontradas na pasta"),
                    ("Atualizados", gravados, "faixas com letra inserida ou alterada"),
                    ("Sem alterações", _sem_alteracao, "faixas cuja letra já estava como deveria"),
                    (
                        "Sem letra / com falha",
                        len(sem_letra) - _erros_letra,
                        "nenhuma fonte tinha letra sincronizada",
                    ),
                    ("Erros", _erros_letra, "falhas ao processar a faixa"),
                    *(
                        [("Pulados", pulados_letra, "já feitos (--resume/--incremental)")]
                        if pulados_letra
                        else []
                    ),
                    *(
                        [("Fora do lote", fora_do_lote_letra, "aguardando próximo --limit")]
                        if fora_do_lote_letra
                        else []
                    ),
                ],
                conclusao=(
                    "Simulação concluída: nada foi gravado." if dry else "Verificação de letras concluída."
                ),
                status_conclusao="atencao" if sem_letra and not dry else "alterado",
                comando=_comando_undo(args, pasta, "lyrics") if undo_letra and not dry else "",
                rotulo_comando="Para desfazer",
                sufixo_comando=f"(diário: {_curto(_diario_undo(args, 'lyrics'))})"
                if undo_letra and not dry
                else "",
            ),
        )
        # Sem erro depois do resumo: código 1, resumo já diz o motivo.
        return 1 if (sem_letra and not dry) or erros_varredura_letra else 0
    elif args.comando == "sync-db":
        from deezer_dl.ui import retroativos as _retro

        destino = os.path.expanduser(getattr(args, "catalogo", "") or "") or os.path.join(
            _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "catalogo-local.json"
        )
        if settings.no_database and not dry and not getattr(args, "force", False):
            if quer_json:
                print(
                    json.dumps(
                        {"gravado": False, "motivo": "no_database", "destino": destino},
                        ensure_ascii=False,
                    )
                )
            else:
                _retro.emitir(
                    ap.resumo(
                        "Resumo",
                        [("Índice", "não gravado", "no_database ligado")],
                        conclusao="Sync-db: índice não gravado (no_database; --force grava)",
                        status_conclusao="atencao",
                    )
                )
            return 0
        todos_sync, erros_varredura_sync = listar_audio_com_erros(pasta)
        entradas = indice_local(pasta, workers=trabalhadores, limite=limite_local)
        existente_sync, malformado_sync = _ler_catalogo_local(destino)
        gravado_sync = False
        catalogo_total_sync = len(existente_sync or [])
        backup_sync = ""
        if not dry:
            mesclado_sync, backup_sync = _gravar_catalogo_local(
                pasta,
                destino,
                entradas,
                limite=limite_local,
                erros_varredura=erros_varredura_sync,
                existente=existente_sync,
                malformado=malformado_sync,
                forcar=bool(getattr(args, "force", False)),
            )
            catalogo_total_sync = len(mesclado_sync)
            gravado_sync = True
            from deezer_dl.biblioteca.catalogo import registrar_historico as _registrar_sync

            _registrar_sync(
                _pasta_perfil(args) or settings_mod.pasta_config_padrao(),
                "sync-db",
                pasta=pasta,
                detalhe=f"{len(entradas)} entrada(s) examinadas",
            )
        elif malformado_sync:
            # Prévia avisa o corrompido sem tocar nele.
            erros_varredura_sync = [*erros_varredura_sync, malformado_sync]
        truncado_sync = limite_local is not None and len(todos_sync) > limite_local
        if quer_json:
            print(
                json.dumps(
                    {
                        "indexadas": len(entradas),
                        "examinadas": len(entradas),
                        "total_arquivos": len(todos_sync),
                        "catalogo_total": catalogo_total_sync,
                        "truncado": truncado_sync,
                        "limite": limite_local,
                        "destino": destino,
                        "dry_run": dry,
                        "gravado": gravado_sync,
                        "catalogo_malformado": malformado_sync or None,
                        "catalogo_backup": backup_sync or None,
                        "erros_varredura": erros_varredura_sync,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if erros_varredura_sync else 0
        blocos_sync: list = [
            ap.painel(
                "SYNC-DB",
                pares=[
                    ("Pasta", _curto(pasta)),
                    ("Faixas", _rotulo_truncado(len(todos_sync), len(entradas), limite_local)),
                    ("Catálogo", f"{catalogo_total_sync} entrada(s) no total"),
                    ("Modo", "simulação" if dry else "gravação (mescla, sem truncar)"),
                    ("Destino", _curto(destino)),
                ],
            )
        ]
        if erros_varredura_sync:
            blocos_sync.extend(
                _retro.blocos_itens_simples(
                    ap,
                    [("Erro", "erro", [erro]) for erro in erros_varredura_sync],
                    total_verificados=len(todos_sync) or len(erros_varredura_sync),
                    indices=[len(todos_sync) or 1] * len(erros_varredura_sync),
                )
            )
        blocos_sync.append(
            ap.resumo(
                "Resumo",
                [
                    ("Indexadas", len(entradas), "faixa(s) examinada(s)"),
                    ("Catálogo", catalogo_total_sync, "entrada(s) após mescla"),
                ],
                conclusao=(f"Sync-db: {len(entradas)} faixa(s) {'seriam indexadas' if dry else 'indexadas'}"),
                status_conclusao="atencao" if erros_varredura_sync else "alterado",
            )
        )
        _retro.emitir(*blocos_sync)
        return 1 if erros_varredura_sync else 0
    elif args.comando == "retry":
        from deezer_dl.ui import retroativos as _retro

        # --force sem grupo da sentinela: nada a rebaixar, lista
        # pendências sem erro (idempotente); com grupo, _cmd_retry
        # baixa sobrescrevendo pela config atual.
        pendencias = pendencias_retry(pasta)
        if quer_json:
            print(json.dumps({"pendencias": pendencias}, ensure_ascii=False, indent=2))
            return 1 if pendencias else 0
        if atalho_mod.ativo() or getattr(args, "atalho", False):
            if not pendencias:
                return 0
            for pendencia in pendencias:
                atalho_mod.registrar_falha(str(pendencia), "pendente na sentinela")
            return 1
        if not pendencias:
            _retro.emitir(
                ap.resumo(
                    "Resumo",
                    [("Pendências", 0, "na sentinela")],
                    conclusao=f"Retry: nada pendente em {_curto(pasta)}",
                )
            )
            return 0
        _retro.emitir(
            ap.painel("RETRY", pares=[("Pasta", _curto(pasta)), ("Pendências", len(pendencias))]),
            ap.legenda_cores(),
            *_retro.blocos_itens_simples(
                ap,
                [
                    (
                        _nome_musica_artista(str(p)) if os.path.isfile(str(p)) else str(p),
                        "atencao",
                        [("Resultado", "pendente na sentinela")],
                    )
                    for p in pendencias
                ],
                total_verificados=len(pendencias),
            ),
            ap.resumo(
                "Resumo",
                [("Pendências", len(pendencias), "na sentinela")],
                conclusao=f"Retry: {len(pendencias)} pendência(s)",
                status_conclusao="atencao",
                comando="dzdl fila retry",
                rotulo_comando="Para baixar",
            ),
        )
        return 1
    return 0


_GRUPOS_AJUDA: list[tuple[str, tuple[str, ...]]] = [
    (
        "Busca e seleção",
        (
            "--type",
            "--tipo",
            "--number",
            "--limit",
            "--limite",
            "--sort-date",
            "--filter-label",
            "--since",
            "--before",
            "--albums-only",
            "--blacklist",
            "--smart-discography",
            "--eps",
            "--playlist-as-albums",
            "--indice",
            "--index",
            "--multiplo",
            "--multi",
            "--enfileirar",
            "--listar",
            "--sem-interativo",
            "--interativo",
            "--skip-quality",
        ),
    ),
    (
        "Qualidade e execução",
        (
            "--quality",
            "--no-fallback",
            "--verify-download",
            "--dry-run",
            "--preview",
            "--max-workers",
            "--concurrency",
            "--adaptive-workers",
            "--no-pipeline",
            "--check-storage",
            "--no-check-storage",
            "--delay",
            "--limit-rate",
            "--proxy",
            "--no-progress",
            "--progress-json",
            "--abrir-pasta",
            "--notificar",
            "--tag-only",
            "--no-sentinel",
            "--atalho",
            "--atalho-json",
        ),
    ),
    (
        "Pasta e nomes",
        (
            "--directory",
            "--folder-format",
            "--fallback-folder-format",
            "--track-format",
            "--playlist-folder-format",
            "--multiple-disc-prefix",
            "--multiple-disc-one-dir",
            "--multiple-disc-track-format",
        ),
    ),
    (
        "Capa",
        (
            "--embed-art",
            "--no-embed-art",
            "--og-cover",
            "--no-og-cover",
            "--cover-priority",
            "--no-cover",
            "--embedded-art-size",
            "--saved-art-size",
        ),
    ),
    (
        "Letras",
        (
            "--no-lyrics",
            "--no-lrc-files",
            "--no-embed-lyrics",
            "--only-synced-lyrics",
            "--lyrics-format",
            "--lyrics-location",
            "--lyrics-word-sync",
            "--lyrics-translation-layout",
            "--lyrics-separate-translation",
            "--no-lyrics-separate-translation",
            "--layout-traducao",
            "--lyrics-auto-translation",
            "--lyrics-provider",
            "--provedor",
            "--formato",
            "--local",
            "--word-sync",
            "--traducao-automatica",
            "--force",
            "--undo",
            "--no-undo",
            "--undo-list",
            "--undo-force",
            "--journal",
            "--watch",
            "--refazer-pausas",
        ),
    ),
    (
        "Tags e créditos",
        (
            "--multi-tags",
            "--no-multi-tags",
            "--musicbrainz",
            "--no-credits",
            "--with-credits",
            "--ffmpeg-location",
        ),
    ),
    (
        "Biblioteca e retroativos",
        (
            "--dry-run",
            "--json",
            "--force",
            "--undo",
            "--desfazer",
            "--mover",
            "--por-isrc",
            "--auditar",
            "--comparar",
            "--abrir",
            "--espectro",
            "--sem-espectro",
            "--completo",
            "--resumo",
            "--gravar",
            "--sem-id",
            "--catalogo",
            "--ordenar",
            "--minimo",
            "--modo",
            "--sem-sincronizar",
            "--artistas",
            "--generos",
            "--anos",
            "--apagar",
            "--idade",
            "--show-files",
            "--offline",
            "--suggest-names",
            "--report",
            "--resume",
            "--incremental",
            "--tags-only",
            "--covers-only",
            "--both",
            "--force-covers",
            "--calcular-replaygain",
            "--exemplos",
        ),
    ),
    (
        "Automação",
        (
            "--events",
            "--on-complete",
            "--on-error",
            "--on-finish",
            "--webhook",
            "--ntfy",
            "--rescan",
            "--no-m3u",
            "--no-db",
        ),
    ),
]


def _ajuda_comando_texto(
    parser: argparse.ArgumentParser, comando: str, subacao: str = "", perfil: str = ""
) -> str | None:
    """Ajuda de um comando em painéis (``render_ajuda_comando`` do núcleo).

    Montada do parser real: comando/flag novo aparece sozinho.
    Devolve ``None`` se o comando não existe (argparse decide o erro).
    """
    from ultra_core.ui.paineis import render_ajuda_comando

    sub_action = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
    if sub_action is None:
        return None
    nome = _ALIASES.get(comando, comando)
    alvo = sub_action.choices.get(nome) or sub_action.choices.get(comando)
    if alvo is None:
        return None
    rotulo = nome
    if subacao:
        fila_action = next((a for a in alvo._actions if isinstance(a, argparse._SubParsersAction)), None)
        if fila_action is not None:
            sub = fila_action.choices.get(_ALIASES.get(subacao, subacao)) or fila_action.choices.get(subacao)
            if sub is not None:
                alvo, rotulo = sub, f"{nome} {subacao}"
    descricao = ""
    for escolha in sub_action._choices_actions:
        if escolha.dest == nome:
            descricao = escolha.help or ""
    # Uso curto curado (COMANDOS_HOME), não o usage gigante do
    # argparse com dezenas de flags -- as opções vão nos painéis.
    from deezer_dl.ui.home import COMANDOS_HOME

    uso_curado = next((u for n, _a, _d, u, _e in COMANDOS_HOME if n == nome), "")
    # Descrição igual à da home (mesma frase nos dois lugares).
    descricao = next((d for n, _a, d, _u, _e in COMANDOS_HOME if n == nome), descricao)
    uso = f"dzdl {uso_curado}" if uso_curado and not subacao else f"dzdl {rotulo} [opções]"
    grupos: dict[str, list[tuple[str, str]]] = {}
    resto: list[tuple[str, str]] = []
    for acao in alvo._actions:
        if isinstance(acao, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if acao.option_strings:
            rotulo_op = ", ".join(acao.option_strings)
            if acao.metavar:
                rotulo_op += f" {acao.metavar}"
            elif acao.nargs not in (0, None) and acao.choices:
                rotulo_op += " {" + ",".join(str(c) for c in acao.choices) + "}"
            elif acao.nargs not in (0, None) and acao.dest:
                rotulo_op += f" {acao.dest.upper()}"
            item = (rotulo_op, acao.help or "")
            grupo = next(
                (titulo for titulo, flags in _GRUPOS_AJUDA if any(f in acao.option_strings for f in flags)),
                None,
            )
            if grupo is None and any(
                f.startswith("--no-") and f.endswith("-tag") for f in acao.option_strings
            ):
                grupo = "Tags e créditos"
            if grupo:
                grupos.setdefault(grupo, []).append(item)
            else:
                resto.append(item)
        else:
            grupos.setdefault("Argumentos", []).append((acao.metavar or acao.dest, acao.help or ""))
    ordenados = [(titulo, grupos[titulo]) for titulo, _f in _GRUPOS_AJUDA if titulo in grupos]
    if "Argumentos" in grupos:
        ordenados.insert(0, ("Argumentos", grupos["Argumentos"]))
    if resto:
        ordenados.append(("Opções", resto))
    exemplo = next((e for n, _a, _d, _u, e in COMANDOS_HOME if n == nome and not subacao), "")
    try:
        pasta_ajuda = settings_mod.pasta_perfil(perfil) if perfil else None
        settings = settings_mod.carregar(pasta_ajuda, persistir=False)
        accent = settings.accent_color
    except Exception:
        accent = ""
    return render_ajuda_comando(
        "dzdl",
        uso,
        descricao,
        ordenados,
        exemplo=exemplo,
        terminal=terminal(accent),
    )


def _interceptar_ajuda(bruto: list[str]) -> int | None:
    """``-h``/``--help``/``help`` em painéis; ``None`` = segue o parser.

    Global com valor (``--perfil Casa``, ``--proxy URL``) não vira
    comando; ``--`` encerra flags (``search -- --help`` busca o
    termo); ``--perfil``/``--no-color`` valem na ajuda.
    """
    if not bruto:
        return None
    globais_valor = {
        "--perfil",
        "--profile",
        "--proxy",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
    }
    perfil_ajuda = ""
    sem_cor = "--no-color" in bruto
    tokens = list(bruto)
    quer_ajuda = False
    if tokens and tokens[0] == "help":
        quer_ajuda = True
        tokens = tokens[1:] or ["--help"]
    comandos: list[str] = []
    indice = 0
    while indice < len(tokens):
        token = tokens[indice]
        if token == "--":
            break
        nome, igual, valor = token.partition("=")
        if nome in globais_valor and not comandos:
            if nome in ("--perfil", "--profile"):
                perfil_ajuda = valor if igual else (tokens[indice + 1] if indice + 1 < len(tokens) else "")
            indice += 1 if igual else 2
            continue
        if token in ("-h", "--help"):
            quer_ajuda = True
        elif not token.startswith("-"):
            comandos.append(token)
        indice += 1
    if not quer_ajuda:
        return None
    anterior_no_color = os.environ.get("NO_COLOR")
    if sem_cor:
        os.environ["NO_COLOR"] = "1"
    try:
        parser = _parser()
        if comandos:
            texto = _ajuda_comando_texto(
                parser,
                comandos[0],
                comandos[1] if len(comandos) > 1 else "",
                perfil=perfil_ajuda,
            )
            if texto is not None:
                print("\n" + texto, flush=True)
                return 0
            return None  # comando desconhecido: erro do argparse, como antes
        try:
            pasta_ajuda = settings_mod.pasta_perfil(perfil_ajuda) if perfil_ajuda else None
            settings = settings_mod.carregar(pasta_ajuda, persistir=False)
            accent, pasta = settings.accent_color, settings.directory
            qualidade = QUALITY_LABELS[settings.quality]
            logado: bool | None = auth.tem_login(pasta_ajuda)
        except Exception:
            accent, pasta, qualidade, logado = "", "", "", None
        print(
            "\n"
            + home_texto(
                accent, logado=logado, pasta=pasta, qualidade=qualidade, nova_versao=probe_update()()
            ),
            flush=True,
        )
        return 0
    finally:
        if sem_cor:
            if anterior_no_color is None:
                os.environ.pop("NO_COLOR", None)
            else:
                os.environ["NO_COLOR"] = anterior_no_color


class _ErroUso(DeezerUltraError):
    """Erro de uso (conflito/argumento ignorado): código 2."""


def _validar_args(args: argparse.Namespace, bruto: list[str]) -> None:
    """Conflitos e argumentos que seriam ignorados viram erro de uso.

    Vencedor fixo silencioso escondia pedido contraditório; aqui o
    par conflitante é nomeado e nada executa.
    """
    comando = _ALIASES.get(getattr(args, "comando", "") or "", getattr(args, "comando", "") or "")

    def _erro(mensagem: str) -> None:
        raise _ErroUso(mensagem)

    def _presente(*nomes: str) -> bool:
        return any(token.partition("=")[0] in nomes for token in bruto)

    pares = [
        ("multi_tags", "no_multi_tags", "--multi-tags", "--no-multi-tags"),
        ("check_storage", "no_check_storage", "--check-storage", "--no-check-storage"),
        ("og_cover", "no_og_cover", "--og-cover", "--no-og-cover"),
        ("embed_art", "no_embed_art", "--embed-art/-e", "--no-embed-art"),
        ("no_credits", "with_credits", "--no-credits", "--with-credits"),
        ("verbose", "quiet", "--verbose/-v", "--quiet"),
        (
            "lyrics_auto_translation",
            "no_lyrics_auto_translation",
            "--lyrics-auto-translation",
            "--no-lyrics-auto-translation",
        ),
        (
            "lyrics_separate_translation",
            "no_lyrics_separate_translation",
            "--lyrics-separate-translation",
            "--no-lyrics-separate-translation",
        ),
        (
            "traducao_separada",
            "sem_traducao_separada",
            "--lyrics-separate-translation",
            "--no-lyrics-separate-translation",
        ),
        (
            "traducao_automatica",
            "sem_traducao_automatica",
            "--traducao-automatica",
            "--sem-traducao-automatica",
        ),
    ]
    for dest_a, dest_b, nome_a, nome_b in pares:
        if getattr(args, dest_a, False) and getattr(args, dest_b, False):
            _erro(f"uso: {nome_a} e {nome_b} são conflitantes; escolha um")
    if (
        _presente("--max-workers")
        and _presente("--concurrency")
        and getattr(args, "max_workers", None) != getattr(args, "concurrency", None)
    ):
        _erro("uso: --max-workers e --concurrency com valores diferentes; escolha um")
    if getattr(args, "json", False) and (getattr(args, "atalho", False) and comando == "config"):
        _erro("uso: config --json e --atalho são conflitantes; escolha um")
    if comando == "tags":
        modos = [
            nome
            for nome, ativo in (
                ("--tags-only", getattr(args, "tags_only", False)),
                ("--covers-only", getattr(args, "covers_only", False)),
                ("--both", getattr(args, "both", False)),
            )
            if ativo
        ]
        if len(modos) > 1:
            _erro(f"uso: {' e '.join(modos)} são conflitantes; escolha um")
    if comando == "search":
        if getattr(args, "listar", False) and (
            getattr(args, "enfileirar", False) or getattr(args, "interativo", False)
        ):
            _erro("uso: search --listar não combina com --enfileirar/--interativo")
        if getattr(args, "favoritos", False) and (getattr(args, "termo", None) or []):
            _erro("uso: search --favoritos não aceita termo de busca")
    if comando == "login":
        metodos = [
            nome
            for nome, ativo in (
                ("--browser", bool(getattr(args, "browser", ""))),
                ("--from-browser", bool(getattr(args, "from_browser", ""))),
                ("--web", getattr(args, "web", False)),
                ("--arl", getattr(args, "arl", False)),
                ("--token", getattr(args, "token", False)),
                ("--oauth", getattr(args, "oauth", False)),
            )
            if ativo
        ]
        if len(metodos) > 1:
            _erro(f"uso: métodos de login conflitantes: {', '.join(metodos)}; escolha um")
        if getattr(args, "status", False) and metodos:
            _erro("uso: login --status não combina com método de login")
        if _presente("--port") and not getattr(args, "web", False):
            _erro("uso: login --port só vale com --web")
        if getattr(args, "no_browser", False) and not getattr(args, "web", False):
            _erro("uso: login --no-browser só vale com --web")
    if comando == "watch" and getattr(args, "every", None) and getattr(args, "intervalo", None):
        _erro("uso: watch --every e --intervalo são o mesmo ajuste; escolha um")
    if (
        comando == "watch"
        and getattr(args, "json", False)
        and not (
            getattr(args, "uma_vez", False) or getattr(args, "dry_run", False) or getattr(args, "undo", False)
        )
    ):
        _erro("uso: watch --json pede --uma-vez/--dry-run/--undo (observação contínua é texto)")
    if comando in ("tags", "lyrics", "organize", "duplicates") and (
        getattr(args, "undo", False) or getattr(args, "desfazer", False)
    ):
        if getattr(args, "resume", False) or getattr(args, "incremental", False):
            _erro(f"uso: {comando} --undo não combina com --resume/--incremental")
    if (
        comando == "lyrics"
        and getattr(args, "refazer_pausas", False)
        and (getattr(args, "resume", False) or getattr(args, "incremental", False))
    ):
        _erro("uso: lyrics --refazer-pausas não usa --resume/--incremental (filtro local próprio)")
    if comando == "tags" and getattr(args, "musicbrainz", False) and getattr(args, "offline", False):
        _erro("uso: tags --musicbrainz consulta a rede e não combina com --offline")
    if comando == "tags" and getattr(args, "musicbrainz", False) and getattr(args, "covers_only", False):
        _erro("uso: tags --covers-only não grava tags; --musicbrainz pede retag (--both/--tags-only)")
    if (
        comando == "tags"
        and getattr(args, "calcular_replaygain", False)
        and getattr(args, "covers_only", False)
    ):
        _erro(
            "uso: tags --covers-only não grava tags nem ReplayGain; "
            "--calcular-replaygain pede retag (--both/--tags-only)"
        )
    if comando == "tags" and getattr(args, "force_covers", False) and getattr(args, "tags_only", False):
        _erro("uso: tags --tags-only não pesquisa capa; --force-covers pede capas (--both/--covers-only)")
    if (
        comando == "tags"
        and getattr(args, "offline", False)
        and (
            getattr(args, "covers_only", False)
            or getattr(args, "both", False)
            or getattr(args, "force_covers", False)
        )
    ):
        _erro("uso: tags --offline não busca capa no catálogo; tire --offline ou use só o retag local")
    if comando == "duplicates" and getattr(args, "mover", False) and getattr(args, "limit", None) is not None:
        _erro("uso: duplicates --mover não aceita --limit (a cópia mantida exige a vista completa)")
    if (
        comando == "watch"
        and getattr(args, "undo", False)
        and (
            getattr(args, "uma_vez", False)
            or getattr(args, "every", None)
            or getattr(args, "intervalo", None)
        )
    ):
        _erro("uso: watch --undo só desfaz o último lote; não combina com observação/intervalo")
    if (
        comando == "update"
        and getattr(args, "check", False)
        and (getattr(args, "yes", False) or getattr(args, "force", False) or getattr(args, "dry_run", False))
    ):
        _erro("uso: update --check só verifica; não combina com -y/--force/--dry-run")
    if comando == "sync-favorites" and getattr(args, "alvo", ""):
        _erro("uso: sync-favorites não aceita alvo (sincroniza os favoritos da conta)")
    if (
        comando == "perfil"
        and not getattr(args, "nome", "")
        and (getattr(args, "force", False) or getattr(args, "dry_run", False))
    ):
        _erro("uso: perfil --force/--dry-run pede o nome do perfil (sem nome, só lista)")
    if comando == "config":
        acao = getattr(args, "acao", "show") or "show"
        chave = getattr(args, "chave", "") or ""
        valor = getattr(args, "valor", None)
        if getattr(args, "nova", False) and acao != "set":
            _erro("uso: config --nova só vale em config set")
        if getattr(args, "saida", "") and acao not in ("backup", "exportar"):
            _erro("uso: config -o/--saida só vale em backup/exportar")
        if acao in ("backup", "exportar") and chave and getattr(args, "saida", ""):
            _erro(f"uso: config {acao} aceita arquivo posicional OU -o, não os dois")
        if acao in ("show", "path", "perfis", "preferencias", "validar", "completar", "reset"):
            if chave or valor is not None:
                _erro(f"uso: config {acao} não aceita argumentos posicionais")
        elif acao == "get" and valor is not None:
            _erro("uso: config get aceita uma chave só")
        elif acao == "importar" and valor is not None:
            _erro("uso: config importar aceita um arquivo só")
        elif acao in ("backup", "exportar") and valor is not None:
            _erro(f"uso: config {acao} aceita um destino só")


@fronteira_comando
async def _cmd_local(args: argparse.Namespace) -> int:
    """Comandos locais/retroativos na fronteira async.

    O corpo retroativo é sequencial por desenho (ordem, índices
    ``[03/16]``, progresso/checkpoint, resumo/JSON/quiet) e já
    paraleliza por arquivo com ``workers``/``_paralelo_limite``
    dentro das operações; ele roda em fio p/ não bloquear o laço,
    sem mudar tela nem ordem. O navegador do ``inspect``
    interativo (prompt_toolkit, laço próprio) roda fora do laço
    antes, e o cancelamento mantém ``Inspect: cancelado``/0.
    """
    if (
        args.comando == "inspect"
        and not getattr(args, "json", False)
        and not getattr(args, "resumo", False)
        and not getattr(args, "auditar", False)
        and not getattr(args, "comparar", False)
        and not getattr(args, "abrir", "")
        and not getattr(args, "comparar_com", "")
    ):
        from deezer_dl.cli.busca import eh_interativo

        alvo_inspect = os.path.expanduser(getattr(args, "pasta", "") or "")
        if eh_interativo() and (not alvo_inspect or os.path.isdir(alvo_inspect)):
            from deezer_dl.cli import navegador as navegador_mod

            settings = await em_fio(_settings, args)
            _resolver_ui_layout(args, settings)
            inicial = alvo_inspect or navegador_mod.pasta_inicial_inspect(settings.directory)
            escolhido = await chamar(navegador_mod.navegar_async, inicial, accent=settings.accent_color)
            if not escolhido:
                _linha("Inspect: cancelado")
                return 0
            args.pasta = escolhido
    if (
        args.comando == "tags"
        and not getattr(args, "undo", False)
        and not getattr(args, "suggest_names", False)
        and not getattr(args, "report", "")
    ):
        # Pergunta tags/capas/ambos com await de verdade (antes o
        # corpo síncrono chamava a corrotina sem await e a escolha
        # nunca acontecia). Ctrl+C/EOF sobem p/ o main: 130.
        # Validar antes de perguntar: config/pasta inválida erra
        # sem o usuário responder uma pergunta à toa.
        def _validar_tags() -> Any:
            settings_validacao = _settings(args)
            _pasta_local(args, settings_validacao)
            return settings_validacao

        settings_tags = await em_fio(_validar_tags)
        await _escolher_modo_tags(args, settings_tags)
    if args.comando == "tags":
        # Sinal compartilhado com o coordenador do lote: Ctrl+C
        # cancela esta corrotina; o evento para arquivos/etapas
        # novos no fio do lote (ver _processar_arquivo_tags).
        evento_cancelar = threading.Event()
        args._cancelar_tags = evento_cancelar
        try:
            return await em_fio(_cmd_local_corpo, args)
        except (asyncio.CancelledError, KeyboardInterrupt):
            evento_cancelar.set()
            raise
    return await em_fio(_cmd_local_corpo, args)


@fronteira_comando
async def _main_interno(argv: list[str] | None = None) -> int:
    bruto = list(sys.argv[1:] if argv is None else argv)
    atalho_json = "--atalho-json" in bruto
    if "--atalho" in bruto or atalho_json:
        os.environ["DEEZER_DL_ATALHO"] = "1"
    ajuda = await em_fio(_interceptar_ajuda, bruto)  # disco/probe fora do laço
    if ajuda is not None:
        return ajuda
    parser = _parser()
    args = parser.parse_args(bruto)
    if not getattr(args, "perfil", ""):
        try:
            args.perfil = settings_mod.perfil_do_ambiente()
        except Exception as exc:
            _aviso(exc, erro=True)
            return 2
    elif getattr(args, "perfil", ""):
        try:
            args.perfil = settings_mod.validar_nome_perfil(args.perfil)
        except Exception as exc:
            _aviso(exc, erro=True)
            return 2
    args._argv_bruto = bruto
    definir_quiet(bool(getattr(args, "quiet", False)))
    args.atalho = bool(getattr(args, "atalho", False)) or atalho_mod.ativo()
    args.atalho_json = atalho_json
    if getattr(args, "no_color", False):
        os.environ["NO_COLOR"] = "1"
    comando = _ALIASES.get(args.comando or "", args.comando or "")
    args.comando = comando or None
    try:
        _validar_args(args, bruto)
    except _ErroUso as exc:
        _aviso(exc, erro=True)
        return 2
    global _COMANDO_ATUAL
    _COMANDO_ATUAL = (comando, str(getattr(args, "acao", "") or ""))
    legadas = [
        nome
        for nome, ativo in (
            ("--reset", bool(getattr(args, "reset", False))),
            ("--purge", bool(getattr(args, "purge", False))),
            ("--show-config/-sc", bool(getattr(args, "show_config", False))),
            ("--sync-db", getattr(args, "sync_db", None) is not None),
            ("--find-duplicates", getattr(args, "find_duplicates", None) is not None),
            ("--watch", getattr(args, "watch", None) is not None),
        )
        if ativo
    ]
    if legadas and (comando or len(legadas) > 1):
        _aviso(
            f"uso: flag legada {', '.join(legadas)} não combina com comando/outra legada; "
            "use o comando equivalente",
            erro=True,
        )
        return 2
    try:
        if args.reset:
            return await chamar(assistente.executar_async, _pasta_perfil(args), reiniciar=True)
        if getattr(args, "purge", False):
            destino = os.path.join(
                _pasta_perfil(args) or settings_mod.pasta_config_padrao(), "catalogo-local.json"
            )
            if os.path.isfile(destino):
                await em_fio(os.remove, destino)
                _linha(
                    f"Purge: índice local apagado ({destino_curto(destino)}); rode dzdl sync-db p/ recriar"
                )
            else:
                _linha("Purge: nenhum índice local para apagar")
            return 0
        if args.show_config:
            args.acao, args.chave, args.valor, args.json = "show", "", "", False
            return await chamar(_cmd_config, args)
        if args.sync_db is not None:
            args.comando, args.pasta = "sync-db", args.sync_db
            args.dry_run, args.json = False, False
            return await chamar(_cmd_local, args)
        if args.find_duplicates is not None:
            args.comando, args.pasta = "duplicates", args.find_duplicates
            args.dry_run, args.json, args.por_isrc = False, False, False
            return await chamar(_cmd_local, args)
        if args.watch is not None:
            args.comando, args.alvo = "watch", args.watch
            args.every, args.intervalo, args.uma_vez, args.force = None, 5.0, False, False
            args.yes = False
            comando = "watch"
        if not args.comando:
            config_existe = os.path.isfile(settings_mod.caminho_config(_pasta_perfil(args)))
            incompleto = bool(config_existe and (await em_fio(_settings, args)).assistente_incompleto)
            if (not config_existe or incompleto) and sys.stdin.isatty() and sys.stdout.isatty():
                return await chamar(assistente.executar_async, _pasta_perfil(args))
            settings = await em_fio(_settings, args)
            _resolver_ui_layout(args, settings)
            esperar_update = probe_update()
            if quiet_ativo():
                return 0
            print(
                "\n"
                + home_texto(
                    settings.accent_color,
                    ui_density=settings.ui_density,
                    layout=settings.interactive_layout,
                    logado=await em_fio(auth.tem_login, _pasta_perfil(args)),
                    pasta=settings.directory,
                    qualidade=QUALITY_LABELS[settings.quality],
                    nova_versao=await em_fio(esperar_update),
                ),
                flush=True,
            )
            return 0
        if comando == "dl":
            await _gatilho_lixeira_async(args)
            return await chamar(_cmd_dl, args)
        if comando == "config":
            return await chamar(_cmd_config, args)
        if comando == "doctor":
            return await chamar(_cmd_doctor, args)
        if comando == "login":
            return await chamar(_cmd_login, args)
        if comando == "auth":
            return await chamar(_cmd_auth, args)
        if comando == "logout":
            if getattr(args, "dry_run", False):
                _linha(
                    "Logout: sessão seria removida (dry-run, nada apagado)"
                    if await em_fio(auth.tem_login, _pasta_perfil(args))
                    else "Logout: sem sessão guardada (dry-run)"
                )
                return 0
            if await em_fio(auth.tem_login, _pasta_perfil(args)) and not (
                getattr(args, "yes", False) or getattr(args, "force", False)
            ):
                if not _terminal_interativo():
                    _aviso(
                        "Logout: sem terminal não confirmo apagar a sessão: use -y/--force",
                        erro=True,
                    )
                    return 1
                resposta = (await perguntar(_prompt_texto("Apagar a sessão guardada? [s/N]"))).strip().lower()
                if resposta not in ("s", "sim", "y", "yes"):
                    _linha("Logout: cancelado; sessão mantida")
                    return 0
            _linha(
                "Logout: sessão removida"
                if await em_fio(auth.logout, _pasta_perfil(args))
                else "Logout: sem sessão guardada"
            )
            return 0
        if comando == "retry":
            await _gatilho_lixeira_async(args)
            return await chamar(_cmd_retry, args)
        if comando in (
            "stats",
            "library",
            "scan",
            "duplicates",
            "lyrics",
            "tags",
            "cleanup",
            "organize",
            "inspect",
            "artists",
            "retry",
            "sync-db",
        ):
            return await chamar(_cmd_local, args)
        if comando == "fila":
            if getattr(args, "acao", "") in ("baixar", "retry"):
                await _gatilho_lixeira_async(args)
            return await chamar(_cmd_fila, args)
        if comando == "import-playlist":
            return await chamar(_cmd_import_playlist, args)
        if comando == "export-playlist":
            return await chamar(_cmd_export_playlist, args)
        if comando == "hooks":
            return await chamar(_cmd_hooks, args)
        if comando == "update":
            return await chamar(_cmd_update, args)
        if comando == "search":
            return await chamar(_cmd_search, args)
        if comando == "lucky":
            return await chamar(_cmd_lucky, args)
        if comando == "sync-playlist":
            return await chamar(_cmd_sync_playlist, args)
        if comando == "sync-favorites":
            return await chamar(_cmd_favoritos, args)
        if comando == "watch":
            return await chamar(_cmd_watch, args)
        if comando == "completion":
            return await chamar(_cmd_completion, args)
        if comando == "adicionar":
            args.acao = "adicionar"
            return await chamar(_cmd_fila, args)
        if comando == "atalho":
            _linha("Atalho: iOS (a-Shell, Long Command)")
            _linha("dzdl adicionar --atalho <url> (confirma com Artista — Título)", recuo=2)
            _linha("dzdl dl --atalho @fila (baixa a fila única; telas de 32)", recuo=2)
            _linha("dzdl dl --atalho <url> --preview", recuo=2)
            _linha("dzdl fila baixar --atalho (ordem global, delega qobuz/tidal)", recuo=2)
            _linha("dzdl fila retry --atalho (só o que falhou)", recuo=2)
            _linha("Resumo: no fim sai só o total, em texto puro.")
            return 0
        if comando == "perfis":
            return await chamar(_cmd_perfis, args)
        if comando == "perfil":
            return await chamar(_cmd_perfil, args)
        raise DeezerUltraError(f"comando desconhecido: {comando}")
    except KeyboardInterrupt:
        return 130
    except EOFError:
        return 130
    except _ErroUso as exc:
        _aviso(exc, erro=True)
        return 2
    except (DeezerUltraError, ValueError, OSError) as exc:
        _aviso(exc, erro=True)
        return 1


def _configurar_demora_da_cli(argv: list[str]) -> None:
    """Linha viva da demora: atualiza com flush, sem spam.

    Sem isto o vigia padrão no a-Shell (stderr sem TTY) só emitia
    linhas permanentes repetidas de "Aguardando". Terminal de
    verdade (stdout TTY ou a-Shell/iOS) ganha bloco transitório
    sobrescritível com flush e spinner ASCII, que desce pela
    guia vertical sem cortar etapa/provedor/tempo e só sai
    substituído pela próxima permanente: sem linha permanente
    repetida nem fechamento (regra de Eduardo). Pipe/log/JSON/
    Atalho mantêm o aviso permanente do núcleo.
    """
    try:
        from ultra_core.demora import configurar_demora

        modo_env = (os.environ.get("ULTRA_CORE_DEMORA") or "").strip().lower()
        atalho = "--atalho" in argv or "--atalho-json" in argv
        json_modo = modo_env == "json" or "--json" in argv or "--progress-json" in argv
        terminal = bool(getattr(sys.stdout, "isatty", lambda: False)()) or paths_mod.eh_ios()
        quiet = modo_env == "quiet" or "--quiet" in argv
        viva = terminal and not atalho and not json_modo
        try:
            accent_demora = settings_mod.carregar(persistir=False).accent_color
        except Exception:
            accent_demora = ""

        def _escrever_demora(texto: str) -> None:
            # Protocolo do vigia do núcleo, traduzido p/ o bloco
            # único daqui (sempre no mesmo lugar, sem branco próprio):
            #   1ª aparição: "\n\r\033[K<linha>" (branco + viva)
            #   atualização: "\r\033[K<linha>" (mesmo lugar)
            #   apagar:      "\r\033[K\n" (espera terminou)
            #   permanente:  "[!] ...\n" (pipe/quiet)
            # Reconhecer só a atualização (como antes) fazia a 1ª
            # aparição virar permanente de 5s com a viva de 7s
            # embaixo, e o apagar cair no caminho permanente,
            # recursando no limpar e despejando dezenas de linhas
            # em branco -- a tela "apagava" a cada viva (foto
            # 2027-01-01, faixa 10/14, duas Aguardando MusicBrainz).
            bruto = str(texto or "")
            with _TRAVA_TERMINAL:
                dono = _DONO_STDERR["nome"]
                if bruto in ("\r\033[K\n", "\r\033[K"):
                    # Apagar só apaga o que é da demora: bloco de
                    # etapa/barra continua, e bloco já apagado por
                    # permanente (_limpar/hook) não apaga de novo.
                    if dono == "demora":
                        _sumir_bloco_transitorio()
                        _liberar_dono_stderr("demora")
                    return
                corpo = bruto.removeprefix("\n")
                transitoria = corpo.startswith("\r") and not corpo.endswith("\n")
                if transitoria:
                    # Barra/etapa donas do bloco: a demora não
                    # disputa (stall/etapa já estão na viva única).
                    if dono in ("barra", "etapa"):
                        return
                    corpo = corpo.removeprefix("\r\033[K").removeprefix("\r")
                    if not corpo.strip():
                        if dono == "demora":
                            _sumir_bloco_transitorio()
                            _liberar_dono_stderr("demora")
                        return
                    # Curta e com spinner: provedor/etapa, motivo
                    # e tempo, sem repetir título nem o agregado
                    # do núcleo; quebra pela guia sem cortar nada.
                    # Múltiplos vigias já chegam agregados do
                    # núcleo (mais antiga); aqui é um bloco só.
                    curta = _encurtar_demora(corpo)
                    curta = re.sub(r"\[\*\]", f"[{_spinner(time.monotonic())}]", curta, count=1)
                    _definir_dono_stderr("demora")
                    _escrever_bloco_transitorio(curta)
                    return
                if not bruto.strip():
                    return
                # Permanente (pipe/log/quiet): nasce na linha da
                # viva, sem pular linha, e a reposição volta
                # separada (bloco fechado); com barra, suspende.
                barra = _DONO_STDERR["barra"] if dono == "barra" else None
                repor = None
                if barra is not None:
                    barra.suspender()
                else:
                    preparo = _antes_linha_permanente(False, bloco=True)
                    repor = preparo[0] if preparo is not None else None
                try:
                    permanente = _encurtar_demora(bruto.strip("\n\r"))
                    linhas = _quebrar_viva(permanente, _largura_terminal())
                    sys.stderr.write("\n".join(linhas) + "\n")
                    sys.stderr.flush()
                finally:
                    if barra is not None:
                        barra.retomar()
                    elif repor is not None:
                        repor()

        configurar_demora(
            # Pipe/log também passa pelo escritor do programa: a
            # permanente do núcleo estourava a largura estreita
            # ("[!] Demora encerrada: ..." com 44 colunas em tela
            # de 40); aqui ela encurta e quebra pela guia. JSON/
            # Atalho o núcleo nem chama o escritor.
            escrever=_escrever_demora,
            accent=accent_demora or None,
            quiet=quiet,
            ativo=modo_env not in {"off", "0", "nao", "não", "false"},
            json_modo=json_modo,
            atalho=atalho,
            tty=viva,
            # Terminal: só a linha viva transitória (flush, some
            # depois); permanente/fechamento nunca. Quiet e pipe
            # mantêm os limiares do núcleo.
            limiar_permanente=float("inf") if viva and not quiet else 30.0,
            # Espera curta não polui; demora real aparece aos 5 s
            # (30 s escondia a fase antes do primeiro byte e parecia
            # travamento). Pausa conhecida não antecipa pelo total
            # previsto (--delay 40): só o tempo decorrido conta.
            limiar_viva=5.0,
            limiar_conhecida=float("inf"),
            cor=False if ("--no-color" in argv or "NO_COLOR" in os.environ) else None,
        )
    except Exception:
        pass  # aviso de demora nunca derruba o comando


_RE_URL_LOG = re.compile(r"(?i)\b(https?://)([^\s/'\"<>@]+@)?([^\s/'\"<>?#]+)(?:[^\s'\"<>]*)")
_RE_SEGREDO_LOG = re.compile(
    r"(?i)\b(access_token|refresh_token|api[_-]?key|arl|authorization|cookie|password|passwd|secret|"
    r"sig|signature|token|x-plex-token)\b(\s*[:=]\s*|\s+)([^\s&;,'\"<>]+)"
)
_RE_BEARER_LOG = re.compile(r"(?i)\bBearer\s+[^\s'\"<>]+")


def _redigir_log(texto: str) -> str:
    """URL vira só esquema+host; segredo nomeado vira ``<redacted>``.

    URL assinada de download e URL de webhook com token no caminho/
    query nunca vão ao stderr capturado (review devin PR #8).
    """
    texto = _RE_URL_LOG.sub(lambda m: f"{m.group(1)}{m.group(3)}/<redacted>", texto)
    texto = _RE_BEARER_LOG.sub("Bearer <redacted>", texto)
    return _RE_SEGREDO_LOG.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", texto)


class _FiltroRedacaoLog(logging.Filter):
    """Redige mensagem e traceback de todo registro que passa."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = _redigir_log(record.getMessage())
            record.args = ()
        except Exception:
            pass  # log nunca derruba o comando
        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = _redigir_log(
                    "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                )
            except Exception:
                record.exc_text = "<traceback redigido>"
        return True


def _configurar_logging(argv: list[str]) -> None:
    """--log-level manda; senão -v=DEBUG, --quiet=WARNING, padrão INFO.

    Log vai para o stderr e nunca polui o resultado do Atalho
    (lá o nível sobe para WARNING, salvo --log-level explícito).
    HTTP de terceiros (httpx/httpcore/...) fica em WARNING mesmo
    no DEBUG: rastros de transporte podem incluir cabeçalhos de
    sessão e URLs assinadas. O logger deezer_dl continua em DEBUG
    para manter marcos úteis da aplicação; seus registros passam
    pelo filtro de redação de URL/segredo.
    """
    nivel = None
    for i, item in enumerate(argv):
        if item == "--log-level" and i + 1 < len(argv):
            nivel = argv[i + 1].upper()
        elif item.startswith("--log-level="):
            nivel = item.split("=", 1)[1].upper()
    if nivel not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        if "-v" in argv or "--verbose" in argv:
            nivel = "DEBUG"
        elif "--quiet" in argv or "--atalho" in argv or "--atalho-json" in argv:
            nivel = "WARNING"
        else:
            nivel = "INFO"
    logging.basicConfig(level=getattr(logging, nivel), format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("deezer_dl").setLevel(getattr(logging, nivel))
    nivel_http = max(getattr(logging, nivel), logging.WARNING)
    for nome_http in ("httpx", "httpcore", "urllib3", "requests", "aiohttp", "hpack", "h2"):
        logging.getLogger(nome_http).setLevel(nivel_http)
    raiz = logging.getLogger()
    if not raiz.handlers:
        novo_manipulador = logging.StreamHandler()
        novo_manipulador.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        raiz.addHandler(novo_manipulador)
    for manipulador in raiz.handlers:
        if not any(isinstance(filtro, _FiltroRedacaoLog) for filtro in manipulador.filters):
            manipulador.addFilter(_FiltroRedacaoLog())


def main(argv: list[str] | None = None) -> int:
    """Porta única: no Atalho, resumo total em texto puro no fim."""
    global _bloco_emitido, _COMANDO_ATUAL, _ultimo_branco_final
    _bloco_emitido = False
    _ultimo_branco_final = False
    _COMANDO_ATUAL = ("", "")
    bruto = list(sys.argv[1:] if argv is None else argv)
    # Vista única do comando: accent/densidade/layout/quiet do
    # comando anterior no mesmo processo nunca vazam p/ este.
    reset_terminal()
    _configurar_demora_da_cli(bruto)
    _configurar_logging(bruto)
    atalho = (
        "--atalho" in bruto
        or "--atalho-json" in bruto
        or os.environ.get("DEEZER_DL_ATALHO", "").strip().lower() in ("1", "true", "sim")
    )
    # Banner (partida/sessão/`--done`) só em comando que baixa e não
    # é simulação: `fila retry --simular --atalho`/consulta com a
    # flag não abre banner enganoso nem fecha o que não abriu.
    # Dry-run/simulação antes do `--`: emissor silenciado (sem
    # telas/heartbeat/done), resumo preservado.
    atalho_banner = atalho and _partida.comando_baixa(bruto)
    antes_separador = bruto[: bruto.index("--")] if "--" in bruto else bruto
    simulando = any(a in ("--simular", "--dry-run") for a in antes_separador)
    atalho_env_anterior = os.environ.get("DEEZER_DL_ATALHO")
    if atalho:
        # Resumo/anel são da rodada deste comando, nunca de comando
        # anterior no mesmo processo (testes, delegação).
        atalho_mod.reiniciar()
        if simulando:
            atalho_mod.EMISSOR.silenciar()
        # Partida: avisar o iOS já (importação pode ter ligado; aqui
        # cobre `main(argv)` programático e o env). Sem `progress`
        # desde o início, o Long Command dá timeout em 0% sem passo.
        if atalho_banner:
            _partida.ligar()
            _partida.fase("lendo a configuração")

    async def _na_borda() -> int:
        if atalho_banner:
            # Heartbeat da sessão na thread do laço, cobrindo
            # login/catálogo/indexação antes do plano existir.
            atalho_mod.EMISSOR.iniciar_sessao(fase="Preparando")
        try:
            return await chamar(_main_interno, bruto)
        finally:
            # --on-finish/ntfy/rescan: uma vez só, no fim da sessão,
            # ainda dentro do laço (hooks async sem bloquear).
            await asyncio.shield(_fechar_sessao_automacao_async(True))

    # Único asyncio.run do caminho principal: a borda da CLI.
    # Qualquer saída fecha o banner exatamente uma vez: erro de
    # sintaxe do parser (SystemExit), validação, dry-run, exceção
    # e ajuda tardia não penduram o Long Command. A exceção volta
    # a subir depois do fechamento/resumo/restauração do ambiente.
    erro_saida: BaseException | None = None
    interrompido_real = False
    try:
        codigo = rodar_na_borda(_na_borda())
    except (KeyboardInterrupt, asyncio.CancelledError):
        # Ctrl+C real (SIGINT cancela a tarefa da borda; o input()
        # do prompt roda em fio daemon): 130 limpo, sem traceback
        # nem resumo falso -- nada foi gravado pelo prompt.
        codigo = 130
        interrompido_real = True
    except BaseException as exc:  # SystemExit do argparse incluso
        erro_saida = exc
        codigo = exc.code if isinstance(exc, SystemExit) and isinstance(exc.code, int) else 1
    if atalho:
        # Resumo total só em comando de download; adicionar/listar/
        # config já imprimiram a confirmação em texto puro e um
        # resumo 0 de 0 por cima só confundia o Atalho.
        # Comando/ação já interpretados pelo parser: opção global
        # com valor (--perfil Casa) não desloca a classificação.
        comando, acao = _COMANDO_ATUAL
        eh_download = "--simular" not in antes_separador and (
            comando
            in (
                "dl",
                "retry",
                "search",
                "lucky",
                "sync-playlist",
                "sync-favorites",
                "import-playlist",
            )
            or (comando == "fila" and acao in ("baixar", "retry"))
        )
        # Fecha emissor E partida, nesta ordem, independente do
        # filtro inicial: opção com valor na fila (`--directory
        # Musica`) ou erro tardio não deixam o emissor aberto.
        # Ambos idempotentes e respeitando canal/SEM_DONE; o
        # silenciado (dry-run) cai no fechamento da partida.
        # Ctrl+C/cancelamento (130/143 ou exceção): fecha rápido,
        # sem drenar telas pendentes a 1 s cada nem anel em 100%
        # (devin) -- resumo abaixo diz não concluído, sem sucesso.
        interrompido = codigo in (130, 143) or isinstance(
            erro_saida, (KeyboardInterrupt, asyncio.CancelledError)
        )
        if atalho_banner or _partida.aberto():
            atalho_mod.EMISSOR.fechar(interrompido=interrompido)
        _partida.fechar()
        if eh_download:
            if (
                codigo not in (0, 3)
                and atalho_mod._CONTAGEM["falhas"] == 0
                and atalho_mod._CONTAGEM.get("incompletos", 0) == 0
            ):
                # Código de erro sem falha registrada (ex.: busca
                # sem resultado só com aviso): JSON nunca diz ok.
                atalho_mod.registrar_falha("Download Deezer", "não concluído")
            if codigo == 0 and atalho_mod.contagem_total() == 0 and not atalho_mod._ITENS:
                print("Deezer: nada para baixar.")
            else:
                print(atalho_mod.resumo_texto())
            if "--atalho-json" in bruto:
                print(atalho_mod.resumo_json())
    # DEEZER_DL_ATALHO é do comando, não do processo: sem restaurar,
    # o próximo comando no mesmo processo herdava o modo Atalho.
    if atalho_env_anterior is None:
        os.environ.pop("DEEZER_DL_ATALHO", None)
    else:
        os.environ["DEEZER_DL_ATALHO"] = atalho_env_anterior
    if erro_saida is not None:
        raise erro_saida
    if interrompido_real and prompt_bloqueado() and not paths_mod.eh_ios():
        # Só com prompt ainda bloqueado: Ctrl+C no lote espera a
        # gravação em curso e o fechamento do diário terminarem
        # (saída forçada corromperia a faixa em escrita).
        # O fio do input() continua preso no stdin e segura o lock
        # dele: o shutdown do interpretador pendurava esperando
        # esse lock (Ctrl+C no prompt nunca saía). Limpeza e
        # resumo já rodaram acima; sair direto com 130. No
        # a-Shell o processo é o app: só retorna o código.
        for fluxo in (sys.stdout, sys.stderr):
            try:
                fluxo.flush()
            except Exception:
                pass
        os._exit(130)
    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
