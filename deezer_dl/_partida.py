# ==============================================================================
# MÓDULO: _partida.py (DEEZER-DL-ULTRA)
# DESCRIÇÃO: Primeiros avisos do modo Atalho do iOS, ANTES de o programa terminar
#            de carregar, entrar na conta e ler o link.
#
# Por quê
#   O iOS cancela o "Execute Long Command" que fica tempo demais sem informar
#   progresso (foto do Eduardo, 2026-12-31: banner em 0% "0 of 1" e timeout
#   com erro desconhecido, sem passo nenhum). O modo completo
#   (`cli/atalho.py`) só nasce quando o plano de faixas existe; a partida
#   (importar o programa, ler o config, entrar na conta, ler o catálogo e
#   indexar os existentes) pode demorar dezenas de segundos no iPhone, sem
#   nenhum `progress`. Este módulo cobre esse buraco, igual qobuz/tidal.
#
# Como
#   * `ligar()` manda o primeiro `progress` assim que o pacote é importado
#     (`deezer_dl/__init__.py`, só com `--atalho`/`--atalho-json` na linha de
#     comando ou `DEEZER_DL_ATALHO=1`).
#   * `fase("entrando na conta")` troca o título nos pontos em que o programa
#     passa de uma etapa para outra.
#   * `iniciar_batimento()` renova o título a cada 2 s com os segundos corridos
#     ("Deezer · entrando na conta · 9 s"), enquanto a partida espera a rede.
#   * Ao nascer a primeira tela do modo completo, `parar()` entrega a barra
#     para ele (o emissor chama isto ao registrar o plano).
#
# Nada de threads nem subprocesso: o ios_system só registra a primeira thread
# do processo; os avisos saem da thread principal (importação, laço
# assíncrono) pelo `os.system`, que é como o comando nativo `progress` do
# a-Shell existe. Sem dependências: importado antes de qualquer outro módulo
# do pacote (por isso mora na raiz, não em `cli/`, cujo `__init__` é pesado).
# ==============================================================================

from __future__ import annotations

import asyncio
import atexit
import os
import re
import shlex
import sys
import time
from collections.abc import Callable
from typing import Any

_relogio: Callable[[], float] = time.monotonic  # trocável nos testes
T0 = _relogio()  # início do processo, para contar os segundos da partida
INTERVALO_S = 2.0  # de quanto em quanto tempo o título é renovado
FASE_INICIAL = "carregando"
# Etapas da partida, na ordem. No iPad o banner do Atalho só mostra o botão de
# parar e o ANEL de progresso (o título não aparece); por isso cada etapa também
# avança o anel (1/7, 2/7...), que nunca fecha: o download assume depois.
ETAPAS = (
    FASE_INICIAL,
    "lendo a configuração",
    "preparando",
    "entrando na conta",
    "indexando a biblioteca",
    "lendo o link",
)

_estado: dict[str, Any] = {
    "executar": None,
    "ligado": False,
    "aberto": False,  # banner aberto e ainda sem --done
    "fase": FASE_INICIAL,
    "ultimo": None,
    "tarefa": None,
    "funcionou": False,  # algum `progress` já deu certo (então uma falha é passageira)
    "ultima_fracao": None,
    "passo": 1,  # último passo conhecido (fase nova não encolhe o anel)
    "piso_anel": 0,
}


ENV_PROGRESSO = "ULTRA_DL_FILA_PROGRESSO"


def arquivo_progresso() -> str:
    """Arquivo do consumidor p/ onde as telas vão quando delegado."""
    return os.environ.get(ENV_PROGRESSO, "").strip()


def eh_ios(plataforma: str | None = None, casa: str | None = None) -> bool:
    """iOS/a-Shell pelo critério leve (igual ultra-core `_partida`).

    ``sys.platform`` é ``ios`` nos builds novos, mas no a-Shell também
    aparece ``darwin`` com o ``HOME`` dentro do container do app
    (``/var/mobile/Containers/Data/Application/<uuid>``). macOS comum
    (``darwin`` com casa fora do container) não é iOS.
    """
    sistema = sys.platform if plataforma is None else plataforma
    if sistema == "ios":
        return True
    if sistema != "darwin":
        return False
    lar = (os.path.expanduser("~") if casa is None else casa).replace("\\", "/")
    return "/Containers/Data/Application/" in lar


# Comandos que baixam (igual irmãos, sem importar a CLI pesada na
# partida). A importação/main só liga a partida neles: consulta ou
# simulação com `--atalho`/ambiente herdado não emite banner
# enganoso nem `--done` espúrio (devin).
COMANDOS_BAIXA = frozenset(
    {
        "dl",
        "lucky",
        "search",
        "interactive",
        "i",
        "fun",
        "sync-playlist",
        "sp",
        "import-playlist",
        "ip",
        "sync-favorites",
        "sf",
        "retry",
    }
)


# Opções globais (parser principal) p/ o filtro leve não ler o valor
# como subcomando: `--ui compact dl LINK --atalho` suprimia a partida
# porque `compact` virava o "comando" (devin). Com valor pula o valor
# (inclusive `--opt=valor`); sem valor pula só o token; ação global
# terminal (reset/purge/show-config/sync-db/...) nunca baixa; opção
# desconhecida antes do comando é erro de uso e não abre banner.
_FLAGS_COM_VALOR = frozenset(
    {
        "--perfil",
        "--profile",
        "--proxy",
        "--ui",
        "--layout",
        "--interactive-layout",
        "--log-level",
    }
)
_FLAGS_SEM_VALOR = frozenset({"-v", "--verbose", "--quiet", "--no-color"})
_FLAGS_ACAO_GLOBAL = frozenset(
    {
        "-r",
        "--reset",
        "-p",
        "--purge",
        "-sc",
        "--show-config",
        "--sync-db",
        "--find-duplicates",
        "--watch",
    }
)

# A `fila` do deezer é subparser por ação: antes da ação só valem as
# opções globais (`fila -v baixar`); `--force`/`--atalho` antes da
# ação são erro de uso do argparse e não abrem banner.
_FILA_COM_VALOR: frozenset[str] = frozenset()
_FILA_SEM_VALOR: frozenset[str] = frozenset()


def _vetado(argv: list[str]) -> bool:
    """Ajuda/versão/simulação é flag (não dado) neste argv?

    Só antes do `--`: depois dele `--help`/`--dry-run` é
    termo/posicional (`search --atalho -- --dry-run termo`
    baixa; `dl LINK -- --dry-run` é referência inválida e o
    banner fecha no erro inicial).
    """
    antes = argv[: argv.index("--")] if "--" in argv else argv
    return any(a in ("-h", "--help", "--version", "--simular", "--dry-run") for a in antes)


def _primeiro_posicional(
    argv: list[str],
    com_valor_extra: frozenset[str] = frozenset(),
    sem_valor_extra: frozenset[str] = frozenset(),
    proibidas: frozenset[str] = frozenset(),
    separador_ok: bool = False,
) -> tuple[str, int] | None:
    """Primeiro posicional pulando opções válidas; None = não baixa.

    Devolve também o índice (a ação da `fila` vem depois dele).
    `-v`/`-vv`/`-vvv` são o verbose repetido do argparse (e combina
    com `--verbose`/`--quiet`); combinado com ação global (`-vr`
    reset, `-vp` purge, `-sc` show-config) nunca baixa.
    """
    pula = False
    for indice, token in enumerate(argv):
        if pula:
            pula = False
            continue
        if token == "--":
            # `--` antes do subcomando é erro de uso do parser
            # (`-- dl LINK`); antes da ação da `fila` plana
            # (qobuz/tidal) a ação continua sendo o posicional.
            if separador_ok:
                continue
            return None
        if token.startswith("-") and token != "-":
            nome = token.split("=", 1)[0]
            if nome in _FLAGS_ACAO_GLOBAL or nome in proibidas or re.fullmatch(r"-v*[rp]", nome):
                return None
            if nome in _FLAGS_COM_VALOR or nome in com_valor_extra:
                pula = "=" not in token
                continue
            if nome in _FLAGS_SEM_VALOR or nome in sem_valor_extra or re.fullmatch(r"-v+", nome):
                continue
            return None  # opção desconhecida: erro de uso, sem banner
        return token, indice
    return None


# Opções do subparser `fila baixar`/`fila retry` (download completo
# + globais recursivas + atalho/simular), espelhadas de
# `cli._flags_download` sem importar a CLI pesada: valor de opção
# (`--directory Musica`, `--quality 3`, `--delay 1.5`) não é o
# número do item -- ler `Musica` como posicional suprimia a
# partida e o emissor abria sem quem fechasse (devin).
_FILA_BAIXAR_COM_VALOR = (
    frozenset(
        {
            "-d",
            "--directory",
            "-q",
            "--quality",
            "--max-workers",
            "--concurrency",
            "-ff",
            "--folder-format",
            "-tf",
            "--track-format",
            "--lyrics-format",
            "--lyrics-location",
            "--lyrics-provider",
            "--cover-priority",
            "--limit-rate",
            "--delay",
            "--events",
            "--on-complete",
            "--on-error",
            "--on-finish",
            "--webhook",
            "--ntfy",
            "--rescan",
            "-b",
            "--blacklist",
            "--embedded-art-size",
            "--saved-art-size",
            "-fbff",
            "--fallback-folder-format",
            "--playlist-folder-format",
            "--multiple-disc-prefix",
            "--multiple-disc-track-format",
            "--ffmpeg-location",
            "--since",
            "--before",
            "--filter-label",
        }
    )
    | _FLAGS_COM_VALOR
)
_FILA_BAIXAR_SEM_VALOR = (
    frozenset(
        {
            "--dry-run",
            "--force",
            "--multi-tags",
            "--no-multi-tags",
            "--adaptive-workers",
            "--no-pipeline",
            "--check-storage",
            "--no-check-storage",
            "--no-fallback",
            "--preview",
            "--albums-only",
            "--no-m3u",
            "--no-db",
            "--playlist-as-albums",
            "--no-lyrics",
            "--no-lrc-files",
            "--lyrics-word-sync",
            "--lyrics-auto-translation",
            "--no-lyrics-auto-translation",
            "--og-cover",
            "--no-og-cover",
            "--no-cover",
            "--verify-download",
            "-e",
            "--embed-art",
            "--no-embed-art",
            "--multiple-disc-one-dir",
            "--only-synced-lyrics",
            "--no-only-synced-lyrics",
            "--no-embed-lyrics",
            "--no-progress",
            "--progress-json",
            "-s",
            "--smart-discography",
            "--eps",
            "--no-credits",
            "--with-credits",
            "--musicbrainz",
            "--abrir-pasta",
            "--notificar",
            "--simular",
            "--atalho",
            "--atalho-json",
            # toggles --no-*-tag gerados de cli._AJUDA_NO_TAG
            "--no-album-artist-tag",
            "--no-album-title-tag",
            "--no-track-artist-tag",
            "--no-track-title-tag",
            "--no-release-date-tag",
            "--no-media-type-tag",
            "--no-genre-tag",
            "--no-replaygain-tag",
            "--no-album-url-tag",
            "--no-track-number-tag",
            "--no-track-total-tag",
            "--no-disc-number-tag",
            "--no-disc-total-tag",
            "--no-composer-tag",
            "--no-conductor-tag",
            "--no-ensemble-tag",
            "--no-work-tag",
            "--no-credits-tag",
            "--no-release-type-tag",
            "--no-link-tags",
            "--no-explicit-tag",
            "--no-copyright-tag",
            "--no-label-tag",
            "--no-upc-tag",
            "--no-isrc-tag",
        }
    )
    | _FLAGS_SEM_VALOR
)
# Curtas com valor colado/combinadas do argparse: -dMusica, -d=Musica,
# -q3, -edMusica, -eq3 valem; -ff/-tf/-fbff só exatas ou com =
# (-ffX é erro de uso). Flags curtas combinam: -es, -se, -ves.
_CURTAS_COM_VALOR = frozenset({"-d", "-q", "-b"})
_CURTAS_SEM_VALOR = frozenset({"-v", "-e", "-s"})
_CURTAS_MULTI_COM_VALOR = frozenset({"-ff", "-tf", "-fbff"})


def _valor_opcao_valido(token: str) -> bool:
    """Valor seguinte de opção: o argparse recusa flag como valor,
    mas aceita número negativo/sinalizado e `-` solto."""
    if token == "-" or not token.startswith("-"):
        return True
    return re.fullmatch(r"-[0-9][0-9_]*(\.[0-9]*)?([eE][+-]?[0-9]+)?", token) is not None or (
        re.fullmatch(r"-\.[0-9]+", token) is not None
    )


def _fila_valida(tokens: list[str]) -> bool:
    """Depois da ação da `fila` (subparser): opções + número opcional?

    Espelha o subparser `baixar`/`retry`: opção com valor pula o
    valor (separado, `=`, colado em curta, sinalizado), flag sem
    valor com `=valor` e opção desconhecida são erro de uso sem
    banner; número é `type=int` (`1`, `+1`, `-1`, `001`, `1_0`),
    no máximo um; depois do `--` só o número (`-- --atalho` é
    erro de uso). Sem abreviação longa (`allow_abbrev=False`).
    """
    numeros = 0
    depois_separador = False
    pula = False
    for token in tokens:
        if pula:
            if not _valor_opcao_valido(token):
                return False
            pula = False
            continue
        if token == "--" and not depois_separador:
            depois_separador = True
            continue
        if not depois_separador and token.startswith("-") and token != "-":
            nome, igual, _valor = token.partition("=")
            if nome in _FILA_BAIXAR_COM_VALOR:
                pula = not igual
                continue
            if nome in _FILA_BAIXAR_SEM_VALOR:
                if igual:
                    return False
                continue
            if nome in _CURTAS_MULTI_COM_VALOR:
                pula = not igual
                continue
            # Curta combinada/colada: flags -v/-e/-s e, por último,
            # curta com valor (-d/-q/-b) colada ou com valor seguinte.
            corpo = nome[1:]
            if corpo and all(f"-{letra}" in _CURTAS_SEM_VALOR for letra in corpo):
                if igual:
                    return False
                continue
            for corte in range(len(corpo)):
                prefixo, resto = corpo[:corte], corpo[corte:]
                if all(f"-{letra}" in _CURTAS_SEM_VALOR for letra in prefixo) and (
                    f"-{resto[:1]}" in _CURTAS_COM_VALOR
                ):
                    # -edMusica/-eq3: valor colado; -ed/-eq: seguinte.
                    pula = len(resto) == 1 and not igual
                    break
            else:
                # Número negativo solto é o posicional type=int.
                try:
                    int(token)
                except ValueError:
                    return False
                numeros += 1
                continue
            continue
        try:
            int(token)
        except ValueError:
            return False
        numeros += 1
    return not pula and numeros <= 1


def comando_baixa(argv: list[str]) -> bool:
    """O argv é de um comando que baixa? (filtro leve, pré-argparse).

    O primeiro posicional decide, pulando opções globais com/sem
    valor (`--ui compact dl`, `--ui=compact dl`, `--perfil casa
    dl`, `-vv dl`): comando de download baixa; `fila` só com
    ação `baixar`/`retry` (antes da ação só globais; `--` antes
    da ação é erro de uso do subparser). Referência pelada sem
    subcomando (URL com/sem esquema, ID numérico `3135556`,
    prefixo `deezer:<id>`, app link, `@fila`) é erro de uso do
    parser -- quem aceita forma sem `dl` é o udl -- e não abre
    banner. `--atalho`/`--` antes do subcomando também não.
    Simulação (`--simular`/`--dry-run`) é só leitura: não liga
    partida, banner nem grava andamento falso, mesmo com
    `DEEZER_DL_ATALHO=1` herdado.
    """
    if _vetado(argv):
        return False
    achado = _primeiro_posicional(argv)
    if achado is None:
        return False  # sem comando é a home, não baixa
    token, indice = achado
    if token in COMANDOS_BAIXA:
        return True
    if token == "fila":
        acao = _primeiro_posicional(argv[indice + 1 :], proibidas=frozenset({"--atalho", "--atalho-json"}))
        return (
            acao is not None
            and acao[0] in ("baixar", "retry")
            and _fila_valida(argv[indice + 1 + acao[1] + 1 :])
        )
    return False


def _executar_padrao(comando: str) -> int:
    # Delegado pelo udl/irmão: o banner é do pai (primeira thread do
    # processo no a-Shell; a deste filho não é registrada pelo
    # ios_system e o `progress` nativo se perderia). Anexa o comando
    # no arquivo do consumidor, que reemite na thread principal.
    caminho = arquivo_progresso()
    if caminho:
        try:
            with open(caminho, "a", encoding="utf-8") as arquivo:
                arquivo.write(comando + "\n")
                arquivo.flush()
        except OSError:
            return 1
        return 0
    return int(os.system(f"{comando} >/dev/null 2>&1") or 0)


def segundos(agora: float | None = None) -> int:
    """Segundos desde o início do processo, de 2 em 2 (o título muda a cada 2 s)."""
    total = int((_relogio() if agora is None else agora) - T0)
    return total - total % 2


def _prefixo_fila() -> str:
    """`Fila i/N · ` na sessão externa delegada (env do consumidor)."""
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip() not in ("1", "true", "sim"):
        return ""
    posicao = os.environ.get("ULTRA_DL_FILA_POSICAO", "").strip()
    partes = posicao.split("/")
    if len(partes) == 2 and all(parte.isdigit() for parte in partes):
        return f"Fila {partes[0]}/{partes[1]} · "
    return "Fila 1/1 · "


def titulo(agora: float | None = None) -> str:
    # Tela do banner em até 32 caracteres, segundos sempre inteiros:
    # o prefixo da fila só entra se couber, a fase corta com "…".
    sufixo = f" · {segundos(agora)} s"
    base = f"Deezer · {_estado['fase']}"
    prefixo = _prefixo_fila()
    if prefixo and len(prefixo) + len(base) + len(sufixo) <= 32:
        base = prefixo + base
    if len(base) + len(sufixo) > 32:
        base = base[: 32 - len(sufixo) - 1].rstrip() + "…"
    return base + sufixo


def _base_anel() -> tuple[int, int]:
    """Base cumulativa da rodada na sessão externa delegada (0 sem ela).

    O consumidor passa `ULTRA_DL_FILA_ANEL=n/m`: a partida do delegado
    continua acima do maior `done` já enviado na rodada -- zerada, o
    a-Shell rejeitaria o `progress` e o anel nunca avançaria.
    """
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip() not in (
        "1",
        "true",
        "sim",
    ):
        return (0, 0)
    partes = os.environ.get("ULTRA_DL_FILA_ANEL", "").strip().split("/")
    if len(partes) != 2 or not all(parte.isdigit() for parte in partes):
        return (0, 0)
    feito, total = int(partes[0]), int(partes[1])
    return feito, max(total, feito)


def fracao() -> tuple[int, int]:
    """(etapa atual, total) do anel; fase desconhecida mantém o passo.

    Recalcular fase fora do mapa como etapa 1 inflava o denominador só
    naquele envio (piso) e ele encolhia na fase seguinte. Na sessão
    externa delegada, soma a base cumulativa da rodada.
    """
    fase_atual = str(_estado["fase"])
    if fase_atual in ETAPAS:
        _estado["passo"] = ETAPAS.index(fase_atual) + 1
    passo = int(_estado.get("passo") or 1)
    base_n, base_m = _base_anel()
    return base_n + passo, base_m + len(ETAPAS) + 1


def ultimo_anel() -> tuple[int, int]:
    """Última fração que a partida já mandou ao `progress` (piso).

    O emissor da sessão herda este piso ao assumir o banner: sem
    isto ele reenviava a fração anterior à partida (menor que a já
    exibida, rejeitada pelo a-Shell) ou, no direto, não renovava
    anel nenhum antes do plano.
    """
    fracao_atual = _estado.get("ultima_fracao")
    if isinstance(fracao_atual, tuple) and len(fracao_atual) == 2:
        return int(fracao_atual[0]), int(fracao_atual[1])
    return (0, 0)


def ligado() -> bool:
    return bool(_estado["ligado"])


def aberto() -> bool:
    """Banner aberto e ainda sem ``--done`` (quem fecha pode ser o pai)."""
    return bool(_estado.get("aberto"))


def ligar(
    executar: Callable[[str], int] | None = None,
    plataforma: str | None = None,
    casa: str | None = None,
) -> bool:
    """Começa a avisar o iOS. Só age no iOS (ou com `executar` injetado)."""
    if _estado["ligado"]:
        return True
    if executar is None:
        if not arquivo_progresso() and not eh_ios(plataforma, casa):
            return False
        executar = _executar_padrao
    _estado["executar"] = executar
    _estado["ligado"] = True
    _estado["aberto"] = True
    # Rede sistêmica: qualquer saída (erro de sintaxe/validação,
    # dry-run tardio, exceção, ajuda tardia, SystemExit) fecha o
    # banner exatamente uma vez; delegado/SEM_DONE fecha o pai.
    atexit.register(fechar)
    _estado["ultimo"] = None
    _estado["ultima_fracao"] = None
    _estado["passo"] = 1
    _enviar()
    return True


def _enviar() -> None:
    executar = _estado["executar"]
    if not _estado["ligado"] or executar is None:
        return
    texto = titulo()
    anel = fracao()
    # Piso: nunca mandar `done` menor que o maior já enviado nesta
    # partida (o a-Shell rejeita e o anel congela).
    piso = int(_estado.get("piso_anel") or 0)
    if anel[0] < piso:
        anel = (piso + 1, anel[1] + piso + 1 - anel[0])
    comandos = []
    if texto != _estado["ultimo"]:
        comandos.append(f"progress --title {shlex.quote(texto)}")
    if anel != _estado["ultima_fracao"]:
        comandos.append(f"progress {anel[0]}/{anel[1]}")
    if not comandos:
        return
    try:
        for comando in comandos:
            if executar(comando) != 0:
                # Sem `progress` nenhum (nunca funcionou): desiste, sem barulho.
                # Se já funcionou, a falha é passageira: tenta de novo no próximo
                # aviso em vez de deixar o banner parado em "carregando".
                if not _estado["funcionou"]:
                    _estado["ligado"] = False
                    _estado["aberto"] = False
                return
            _estado["funcionou"] = True
    except Exception:
        if not _estado["funcionou"]:
            _estado["ligado"] = False
            _estado["aberto"] = False
        return
    _estado["ultimo"] = texto
    _estado["ultima_fracao"] = anel
    _estado["piso_anel"] = max(int(_estado.get("piso_anel") or 0), anel[0])


def fase(nome: str) -> None:
    """Troca a etapa mostrada no título (ex.: `entrando na conta`)."""
    _estado["fase"] = nome
    _enviar()


def iniciar_batimento() -> None:
    """Renova o título a cada `INTERVALO_S` até `parar()`. Precisa de laço ativo."""
    if not _estado["ligado"] or _estado["tarefa"] is not None:
        return

    async def _laco() -> None:
        while True:
            await asyncio.sleep(INTERVALO_S)
            _enviar()

    try:
        _estado["tarefa"] = asyncio.get_running_loop().create_task(_laco())
    except RuntimeError:
        _estado["tarefa"] = None


def parar() -> None:
    """Encerra os avisos da partida (o modo completo assume a barra).

    Não apaga o banner aberto: se o emissor não mandar o --done
    (silenciado no dry-run, erro, exceção), `fechar()` no fim do
    `main`/`atexit` ainda fecha exatamente uma vez.
    """
    tarefa = _estado["tarefa"]
    if tarefa is not None:
        tarefa.cancel()
    _estado["tarefa"] = None
    _estado["ligado"] = False


def _consumidor_fecha_banner() -> bool:
    """O consumidor fecha o banner só no fim da rodada?

    Mesmo contrato do emissor completo: canal de progresso ou
    `ULTRA_DL_FILA_SEM_DONE=1` (pai dono do banner) e sessão com
    `ULTRA_DL_FILA_EXECUTADOS=i/N`, `i < N` (ainda tem item).
    Sem sinal é direto/consumidor antigo: quem fecha é aqui.
    """
    if arquivo_progresso():
        return True
    if os.environ.get("ULTRA_DL_FILA_SEM_DONE", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        return True
    if os.environ.get("ULTRA_DL_FILA_SESSAO", "").strip().lower() in {
        "1",
        "true",
        "sim",
    }:
        indice, _, total = os.environ.get("ULTRA_DL_FILA_EXECUTADOS", "").strip().partition("/")
        return indice.isdigit() and total.isdigit() and int(indice) < int(total)
    return False


def dono_banner() -> bool:
    """Banner aberto e o ``--done`` é deste processo (não do pai)."""
    return aberto() and not _consumidor_fecha_banner()


def fechar() -> None:
    """Fecha o banner aberto, exatamente uma vez (só o dono manda --done).

    Qualquer saída depois da partida -- erro de sintaxe/validação,
    dry-run/simulação, exceção, ajuda tardia -- fecha aqui: o
    `main` chama no fim e o `atexit` de `ligar()` cobre a saída
    sem `finally`. Delegado com canal/SEM_DONE não fecha no meio
    da rodada (o consumidor/pai fecha no fim).
    """
    executar = _estado["executar"]
    if aberto() and executar is not None and not _consumidor_fecha_banner():
        try:
            executar("progress --done")
        except Exception:
            pass
    _estado["aberto"] = False
    parar()


def confirmar_fechado() -> None:
    """O emissor completo já mandou o --done (ou o pai vai mandar)."""
    _estado["aberto"] = False
    parar()


def reiniciar() -> None:
    """Zera o estado (testes e comando seguinte no mesmo processo)."""
    parar()
    _estado.update(
        executar=None,
        aberto=False,
        fase=FASE_INICIAL,
        ultimo=None,
        funcionou=False,
        ultima_fracao=None,
        passo=1,
        piso_anel=0,
    )
