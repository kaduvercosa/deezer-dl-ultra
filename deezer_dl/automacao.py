"""Ações automáticas depois dos downloads (paridade com os irmãos).

Comandos (``--on-complete``/``--on-error``/``--on-finish``), webhook,
ntfy e reescaneamento do servidor de música (Navidrome/Subsonic,
Plex, Jellyfin). Tudo opcional e desligado por padrão; nada aqui
pode quebrar ou travar um download: toda falha vira aviso e todo
comando/requisição tem prazo.

Quando cada coisa roda:
  --on-complete CMD   a cada lançamento concluído por inteiro
  --on-error CMD      a cada lançamento que terminou incompleto
  --on-finish CMD     UMA vez, no fim da sessão (se algo processou)
  --webhook URL       POST JSON (padrão: lançamento e sessão)
  --ntfy TOPICO       notificação (padrão: só no fim da sessão)
  --rescan SERVIDOR   UMA vez no fim, só se baixou arquivo novo

Segurança: o comando roda no shell do usuário, mas os dados do
download (título, artista, pasta) vão em variáveis ``DEEZER_DL_*``
e no stdin (JSON do evento), nunca colados no texto do comando.
Segredos (webhook_url/secret, ntfy/token, senhas dos servidores)
vêm de variável de ambiente ``DEEZER_DL_*`` ou do config.ini escrito
à mão; nunca são exibidos (avisos mostram só o host).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import logging
import os
import secrets
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlparse

from deezer_dl.nucleo.executores import agrupar
from deezer_dl.nucleo.processos import executar_shell, sem_subprocesso

logger = logging.getLogger(__name__)

SERVIDORES = ("subsonic", "plex", "jellyfin")
_APELIDOS = {"navidrome": "subsonic", "gonic": "subsonic"}
EVENTOS_CONHECIDOS = ("lancamento_concluido", "sessao_concluida")
_EVENTOS_WEBHOOK_PADRAO = ("lancamento_concluido", "sessao_concluida")
_EVENTOS_NTFY_PADRAO = ("sessao_concluida",)
_NTFY_PADRAO = "https://ntfy.sh"
_AGENTE = "deezer-dl-ultra"


@dataclass
class ConfigHooks:
    """Tudo que a automação precisa. Vazio = desligado."""

    eventos_arquivo: str = ""
    on_complete: str = ""
    on_error: str = ""
    on_finish: str = ""
    timeout_comando: float = 60.0
    timeout_http: float = 10.0
    webhook_url: str = ""
    webhook_segredo: str = ""
    webhook_eventos: tuple[str, ...] = _EVENTOS_WEBHOOK_PADRAO
    ntfy: str = ""
    ntfy_token: str = ""
    ntfy_eventos: tuple[str, ...] = _EVENTOS_NTFY_PADRAO
    rescan: tuple[str, ...] = ()
    subsonic_url: str = ""
    subsonic_user: str = ""
    subsonic_password: str = ""
    plex_url: str = ""
    plex_token: str = ""
    plex_section: str = ""
    jellyfin_url: str = ""
    jellyfin_api_key: str = ""

    def tem_hooks(self) -> bool:
        return bool(
            self.on_complete
            or self.on_error
            or self.on_finish
            or self.webhook_url
            or self.ntfy
            or self.rescan
        )

    def algo_ligado(self) -> bool:
        return bool(self.eventos_arquivo) or self.tem_hooks()


def _lista(valor: str) -> tuple[str, ...]:
    partes = [p.strip().lower() for p in str(valor or "").replace(";", ",").split(",")]
    return tuple(p for p in partes if p)


def _eventos_validos(texto: str, padrao: tuple[str, ...], quem: str, avisos: list[str]) -> tuple[str, ...]:
    escolhidos = _lista(texto)
    if not escolhidos:
        return padrao
    validos = tuple(e for e in escolhidos if e in EVENTOS_CONHECIDOS)
    for desconhecido in (e for e in escolhidos if e not in EVENTOS_CONHECIDOS):
        avisos.append(
            f"{quem}: evento desconhecido '{desconhecido}' ignorado "
            f"(valores: {', '.join(EVENTOS_CONHECIDOS)})."
        )
    # Só desconhecidos = nenhum evento (não reativa o padrão em silêncio).
    return validos


def carregar(
    settings: Any,
    args: Any = None,
    *,
    segredos_ini: Mapping[str, str] | None = None,
    ambiente: Mapping[str, str] | None = None,
) -> tuple[ConfigHooks, list[str]]:
    """Monta a config: flag > ambiente ``DEEZER_DL_*`` > config.ini.

    Devolve também os avisos (servidor/evento desconhecido) para quem
    chama exibir uma vez, fora do Atalho.
    """
    amb = os.environ if ambiente is None else ambiente
    segredos = dict(segredos_ini or {})
    avisos: list[str] = []

    def ler(chave: str, argumento: str | None = None) -> str:
        if argumento and args is not None:
            valor = getattr(args, argumento, None)
            if valor not in (None, ""):
                return str(valor).strip()
        valor = amb.get(f"DEEZER_DL_{chave.upper()}", "")
        if valor.strip():
            return valor.strip()
        if chave in segredos:
            return segredos[chave].strip()
        return str(getattr(settings, chave, "") or "").strip()

    servidores: list[str] = []
    for nome in _lista(ler("rescan", "rescan")):
        nome = _APELIDOS.get(nome, nome)
        if nome in SERVIDORES:
            if nome not in servidores:
                servidores.append(nome)
        else:
            avisos.append(
                f"--rescan: servidor desconhecido '{nome}' (use: navidrome, subsonic, plex, jellyfin)."
            )
    cfg = ConfigHooks(
        eventos_arquivo=ler("events_file", "events"),
        on_complete=ler("on_complete", "on_complete"),
        on_error=ler("on_error", "on_error"),
        on_finish=ler("on_finish", "on_finish"),
        timeout_comando=float(getattr(settings, "hook_timeout", 60) or 60),
        timeout_http=float(getattr(settings, "hook_http_timeout", 10) or 10),
        webhook_url=ler("webhook_url", "webhook"),
        webhook_segredo=ler("webhook_secret"),
        webhook_eventos=_eventos_validos(
            ler("webhook_events"), _EVENTOS_WEBHOOK_PADRAO, "webhook_events", avisos
        ),
        ntfy=ler("ntfy", "ntfy"),
        ntfy_token=ler("ntfy_token"),
        ntfy_eventos=_eventos_validos(ler("ntfy_events"), _EVENTOS_NTFY_PADRAO, "ntfy_events", avisos),
        rescan=tuple(servidores),
        subsonic_url=ler("subsonic_url"),
        subsonic_user=ler("subsonic_user"),
        subsonic_password=ler("subsonic_password"),
        plex_url=ler("plex_url"),
        plex_token=ler("plex_token"),
        plex_section=ler("plex_section"),
        jellyfin_url=ler("jellyfin_url"),
        jellyfin_api_key=ler("jellyfin_api_key"),
    )
    return cfg, avisos


def _host(url: str) -> str:
    """Só o host, para mensagens: a URL inteira pode carregar token."""
    try:
        partes = urlparse(url)
        porta, hostname = partes.port, partes.hostname
    except ValueError:
        return "<host inválido>"
    if not hostname:
        return "<host inválido>"
    return f"{hostname}:{porta}" if porta is not None else hostname


def variaveis_de_ambiente(ev: Mapping[str, Any]) -> dict[str, str]:
    """As variáveis ``DEEZER_DL_*`` que o comando do usuário recebe."""
    resumo = ev.get("resumo") or {}

    def texto(valor: Any) -> str:
        return "" if valor is None else str(valor)

    dados = {
        "EVENTO": ev.get("evento"),
        "TITULO": ev.get("titulo"),
        "ARTISTA": ev.get("artista"),
        "PASTA": ev.get("pasta"),
        "ID": ev.get("id"),
        "TIPO": ev.get("tipo"),
        "URL": ev.get("url"),
        "COMPLETO": "1" if ev.get("completo") else "0",
        "OK": "1" if ev.get("ok") else "0",
        "QUALIDADE": ev.get("qualidade_real"),
        "FAIXAS_TOTAL": resumo.get("total"),
        "FAIXAS_OK": resumo.get("concluidas"),
        "FAIXAS_FALHAS": resumo.get("falhas", ev.get("faixas_falhas")),
        "FAIXAS_PULADAS": resumo.get("puladas", ev.get("faixas_puladas")),
        "FAIXAS_NOVAS": ev.get("faixas_novas"),
        "LANCAMENTOS": ev.get("lancamentos"),
        "DURACAO_S": ev.get("duracao_s"),
        "JSON": json.dumps(ev, ensure_ascii=False, separators=(",", ":"), default=str),
    }
    return {f"DEEZER_DL_{k}": texto(v) for k, v in dados.items()}


def texto_evento(ev: Mapping[str, Any]) -> tuple[str, str, bool]:
    """(título, mensagem, deu_problema) para notificações."""
    nome = ev.get("evento")
    if nome == "lancamento_concluido":
        resumo = ev.get("resumo") or {}
        total, ok = resumo.get("total", 0), resumo.get("concluidas", 0)
        completo = bool(ev.get("completo"))
        titulo = f"{'Concluído' if completo else 'Incompleto'}: {ev.get('titulo') or '?'}"
        partes = [str(ev.get("artista") or "").strip(), f"{ok}/{total} faixas"]
        if ev.get("qualidade_real"):
            partes.append(str(ev["qualidade_real"]))
        return titulo, " · ".join(p for p in partes if p), not completo
    if nome == "sessao_concluida":
        falhas = int(ev.get("faixas_falhas") or 0)
        inc = int(ev.get("lancamentos_incompletos") or 0)
        problema = falhas > 0 or inc > 0 or not ev.get("ok", True)
        titulo = "Deezer-DL: sessão concluída" + (" com falhas" if problema else "")
        partes = [
            f"{ev.get('lancamentos', 0)} lançamento(s)",
            f"{ev.get('faixas_novas', 0)} faixa(s) nova(s)",
        ]
        if falhas:
            partes.append(f"{falhas} falha(s)")
        if inc:
            partes.append(f"{inc} incompleto(s)")
        return titulo, " · ".join(partes), problema
    return str(nome or "evento"), json.dumps(ev, ensure_ascii=False, default=str), False


_AVISOU_SEM_SUBPROCESSO = False


def _avisar_sem_subprocesso(avisar: Any, detalhe: str = "") -> None:
    """Aviso único de ambiente sem subprocesso (sync e async)."""
    global _AVISOU_SEM_SUBPROCESSO
    if _AVISOU_SEM_SUBPROCESSO:
        return
    _AVISOU_SEM_SUBPROCESSO = True
    if avisar is not None:
        avisar(
            "Não consegui rodar o comando do hook neste ambiente "
            f"({detalhe or 'o iOS não abre processos'}). Use --webhook ou --ntfy no lugar."
        )


def _ambiente_comando(ev: Mapping[str, Any]) -> tuple[dict[str, str], str, str | None]:
    """(ambiente, entrada JSON, pasta) do comando do usuário."""
    ambiente = dict(os.environ)
    ambiente["PYTHONIOENCODING"] = "utf-8"
    ambiente.update(variaveis_de_ambiente(ev))
    pasta = str(ev.get("pasta") or "")
    entrada = json.dumps(ev, ensure_ascii=False, separators=(",", ":"), default=str) + "\n"
    return ambiente, entrada, pasta if pasta and os.path.isdir(pasta) else None


def _concluir_comando(codigo: int, stderr: str, comando: str, avisar: Any) -> bool:
    if codigo == 0:
        return True
    detalhe = (stderr or "").strip().splitlines()
    if avisar is not None:
        avisar(
            f"Hook terminou com código {codigo}: {comando[:60]}"
            + (f" ({detalhe[-1][:120]})" if detalhe else "")
        )
    return False


def executar_comando(
    comando: str, ev: Mapping[str, Any], timeout: float = 60.0, *, avisar: Any = None
) -> bool:
    """Roda ``comando`` no shell com ``DEEZER_DL_*`` e o JSON no stdin.

    Devolve True se saiu com código 0. Nunca levanta erro. No
    iOS/a-Shell abrir processo pode encerrar o app: nem tenta.
    """
    if not str(comando or "").strip():
        return False
    if sem_subprocesso():
        _avisar_sem_subprocesso(avisar)
        return False
    ambiente, entrada, pasta = _ambiente_comando(ev)
    try:
        processo = subprocess.run(
            comando,
            shell=True,
            input=entrada,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=ambiente,
            cwd=pasta,
            check=False,
        )
    except subprocess.TimeoutExpired:
        if avisar is not None:
            avisar(f"Hook passou de {timeout:g}s e foi interrompido: {comando[:60]}")
        return False
    except (OSError, ValueError) as exc:
        _avisar_sem_subprocesso(avisar, type(exc).__name__)
        logger.debug("subprocess indisponível: %s", exc)
        return False
    return _concluir_comando(processo.returncode, processo.stderr or "", comando, avisar)


async def executar_comando_async(
    comando: str, ev: Mapping[str, Any], timeout: float = 60.0, *, avisar: Any = None
) -> bool:
    """``executar_comando`` sem bloquear o laço (subprocesso async).

    Mesmo contrato e avisos; prazo vencido mata o processo e
    cancelar quem espera também mata antes de propagar
    ``CancelledError``. No iOS/a-Shell nem tenta, como o síncrono.
    """
    if not str(comando or "").strip():
        return False
    if sem_subprocesso():
        _avisar_sem_subprocesso(avisar)
        return False
    ambiente, entrada, pasta = _ambiente_comando(ev)
    try:
        processo = await executar_shell(
            comando,
            entrada=entrada.encode("utf-8"),
            prazo_s=timeout,
            env=ambiente,
            cwd=pasta,
        )
    except TimeoutError:
        if avisar is not None:
            avisar(f"Hook passou de {timeout:g}s e foi interrompido: {comando[:60]}")
        return False
    except (OSError, NotImplementedError, ValueError) as exc:
        # Laço sem suporte a subprocesso (Windows/Selector) degrada
        # igual ao ambiente sem processo, uma vez só.
        _avisar_sem_subprocesso(avisar, type(exc).__name__)
        logger.debug("subprocess indisponível: %s", exc)
        return False
    return _concluir_comando(processo.returncode, processo.texto_stderr(), comando, avisar)


def criar_cliente_http(timeout: float = 10.0) -> Any:
    """Cliente HTTP síncrono (httpx é dependência do projeto)."""
    import httpx

    return httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": _AGENTE})


def criar_cliente_http_async(timeout: float = 10.0) -> Any:
    """Cliente HTTP assíncrono (mesmo contrato do síncrono)."""
    import httpx

    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": _AGENTE})


def _requisitar(cliente: Any, metodo: str, url: str, **kwargs: Any) -> tuple[bool, str, Any]:
    """(ok, detalhe, resposta). O detalhe nunca leva a URL (pode ter token)."""
    try:
        resposta = getattr(cliente, metodo)(url, **kwargs)
    except Exception as exc:
        logger.debug("Falha HTTP em %s: %s", _host(url), exc, exc_info=True)
        return False, type(exc).__name__, None
    status = int(getattr(resposta, "status_code", 0) or 0)
    return status < 400, f"HTTP {status}", resposta


async def _requisitar_async(cliente: Any, metodo: str, url: str, **kwargs: Any) -> tuple[bool, str, Any]:
    """``_requisitar`` aguardando o cliente async (fake síncrono vale).

    Cancelamento propaga: hook cancelado não vira "falha HTTP".
    """
    try:
        resposta = getattr(cliente, metodo)(url, **kwargs)
        if inspect.isawaitable(resposta):
            resposta = await resposta
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("Falha HTTP em %s: %s", _host(url), exc, exc_info=True)
        return False, type(exc).__name__, None
    status = int(getattr(resposta, "status_code", 0) or 0)
    return status < 400, f"HTTP {status}", resposta


def _carga_webhook(ev: Mapping[str, Any], segredo: str) -> tuple[bytes, dict[str, str]]:
    corpo = json.dumps(ev, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    cabecalhos = {"Content-Type": "application/json", "X-Deezer-DL-Event": str(ev.get("evento"))}
    if segredo:
        assinatura = hmac.new(segredo.encode("utf-8"), corpo, hashlib.sha256).hexdigest()
        cabecalhos["X-Deezer-DL-Signature"] = f"sha256={assinatura}"
    return corpo, cabecalhos


def enviar_webhook(
    cliente: Any, url: str, ev: Mapping[str, Any], segredo: str = "", *, avisar: Any = None
) -> bool:
    """POST do evento em JSON; com segredo, assina (HMAC-SHA256)."""
    corpo, cabecalhos = _carga_webhook(ev, segredo)
    ok, detalhe, _ = _requisitar(cliente, "post", url, content=corpo, headers=cabecalhos)
    if not ok and avisar is not None:
        avisar(f"Webhook falhou ({_host(url)}): {detalhe}")
    return ok


async def enviar_webhook_async(
    cliente: Any, url: str, ev: Mapping[str, Any], segredo: str = "", *, avisar: Any = None
) -> bool:
    """``enviar_webhook`` com cliente async, sem bloquear o laço."""
    corpo, cabecalhos = _carga_webhook(ev, segredo)
    ok, detalhe, _ = await _requisitar_async(cliente, "post", url, content=corpo, headers=cabecalhos)
    if not ok and avisar is not None:
        avisar(f"Webhook falhou ({_host(url)}): {detalhe}")
    return ok


def separar_ntfy(destino: str) -> tuple[str, str]:
    """(servidor, tópico): ``meutopico`` -> ntfy.sh; URL -> servidor próprio."""
    destino = str(destino or "").strip()
    if not destino:
        return _NTFY_PADRAO, ""
    if "://" not in destino:
        return _NTFY_PADRAO, destino.strip("/")
    try:
        partes = urlparse(destino)
        _ = partes.port
        _ = partes.hostname
    except ValueError:
        return _NTFY_PADRAO, ""
    caminho = partes.path.rstrip("/")
    prefixo, _, topico = caminho.rpartition("/")
    return f"{partes.scheme}://{partes.netloc}{prefixo}", topico


def enviar_ntfy(
    cliente: Any, destino: str, ev: Mapping[str, Any], token: str = "", *, avisar: Any = None
) -> bool:
    """Notificação pelo formato JSON do ntfy (aceita acentos no título)."""
    servidor, topico = separar_ntfy(destino)
    if not topico:
        if avisar is not None:
            avisar("ntfy: informe o tópico (ex.: --ntfy meu-topico).")
        return False
    carga, cabecalhos = _carga_ntfy(topico, ev, token)
    ok, detalhe, _ = _requisitar(cliente, "post", servidor, json=carga, headers=cabecalhos)
    if not ok and avisar is not None:
        avisar(f"ntfy falhou ({_host(servidor)}): {detalhe}")
    return ok


def _carga_ntfy(topico: str, ev: Mapping[str, Any], token: str) -> tuple[dict[str, Any], dict[str, str]]:
    titulo, mensagem, problema = texto_evento(ev)
    carga = {
        "topic": topico,
        "title": titulo,
        "message": mensagem or titulo,
        "priority": 4 if problema else 3,
        "tags": ["warning"] if problema else ["white_check_mark"],
    }
    cabecalhos = {"Authorization": f"Bearer {token}"} if token else {}
    return carga, cabecalhos


async def enviar_ntfy_async(
    cliente: Any, destino: str, ev: Mapping[str, Any], token: str = "", *, avisar: Any = None
) -> bool:
    """``enviar_ntfy`` com cliente async, sem bloquear o laço."""
    servidor, topico = separar_ntfy(destino)
    if not topico:
        if avisar is not None:
            avisar("ntfy: informe o tópico (ex.: --ntfy meu-topico).")
        return False
    carga, cabecalhos = _carga_ntfy(topico, ev, token)
    ok, detalhe, _ = await _requisitar_async(cliente, "post", servidor, json=carga, headers=cabecalhos)
    if not ok and avisar is not None:
        avisar(f"ntfy falhou ({_host(servidor)}): {detalhe}")
    return ok


def _base(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _rescan_subsonic(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    """Navidrome/Gonic/Subsonic: ``/rest/startScan`` (token MD5 do protocolo)."""
    if not (cfg.subsonic_url and cfg.subsonic_user and cfg.subsonic_password):
        return False, "faltam subsonic_url, subsonic_user ou subsonic_password"
    sal = secrets.token_hex(4)
    token = hashlib.md5((cfg.subsonic_password + sal).encode("utf-8"), usedforsecurity=False).hexdigest()
    params = {"u": cfg.subsonic_user, "t": token, "s": sal, "v": "1.16.1", "c": _AGENTE, "f": "json"}
    ok, detalhe, resposta = _requisitar(
        cliente, "get", f"{_base(cfg.subsonic_url)}/rest/startScan", params=params
    )
    if not ok:
        return False, detalhe
    try:
        corpo = resposta.json().get("subsonic-response", {})
    except (ValueError, AttributeError):
        return True, detalhe
    if corpo.get("status") == "ok":
        return True, "varredura iniciada"
    erro = (corpo.get("error") or {}).get("message", "resposta de erro")
    return False, str(erro)


def _rescan_plex(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    secoes = [s.strip() for s in cfg.plex_section.split(",") if s.strip()]
    if not (cfg.plex_url and cfg.plex_token and secoes):
        return False, (
            "faltam plex_url, plex_token ou plex_section (o número da biblioteca: "
            "veja /library/sections no seu servidor)"
        )
    falhas = []
    for secao in secoes:
        ok, detalhe, _ = _requisitar(
            cliente,
            "get",
            f"{_base(cfg.plex_url)}/library/sections/{secao}/refresh",
            headers={"X-Plex-Token": cfg.plex_token},
        )
        if not ok:
            falhas.append(f"seção {secao}: {detalhe}")
    return (not falhas), ("; ".join(falhas) or f"{len(secoes)} seção(ões) em varredura")


def _rescan_jellyfin(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    if not (cfg.jellyfin_url and cfg.jellyfin_api_key):
        return False, "faltam jellyfin_url ou jellyfin_api_key"
    chave = cfg.jellyfin_api_key
    ok, detalhe, _ = _requisitar(
        cliente,
        "post",
        f"{_base(cfg.jellyfin_url)}/Library/Refresh",
        headers={"Authorization": f'MediaBrowser Token="{chave}"', "X-Emby-Token": chave},
    )
    return ok, ("varredura iniciada" if ok else detalhe)


_RESCAN = {"subsonic": _rescan_subsonic, "plex": _rescan_plex, "jellyfin": _rescan_jellyfin}
_NOMES_AMIGAVEIS = {"subsonic": "Navidrome/Subsonic", "plex": "Plex", "jellyfin": "Jellyfin"}


def reescanear(cliente: Any, cfg: ConfigHooks) -> dict[str, tuple[bool, str]]:
    """Pede o reescaneamento a cada servidor; cada um falha sozinho."""
    resultados: dict[str, tuple[bool, str]] = {}
    for nome in cfg.rescan:
        try:
            resultados[nome] = _RESCAN[nome](cliente, cfg)
        except Exception as exc:
            logger.debug("Rescan %s falhou: %s", nome, exc, exc_info=True)
            resultados[nome] = (False, type(exc).__name__)
    return resultados


async def _rescan_subsonic_async(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    if not (cfg.subsonic_url and cfg.subsonic_user and cfg.subsonic_password):
        return False, "faltam subsonic_url, subsonic_user ou subsonic_password"
    sal = secrets.token_hex(4)
    token = hashlib.md5((cfg.subsonic_password + sal).encode("utf-8"), usedforsecurity=False).hexdigest()
    params = {"u": cfg.subsonic_user, "t": token, "s": sal, "v": "1.16.1", "c": _AGENTE, "f": "json"}
    ok, detalhe, resposta = await _requisitar_async(
        cliente, "get", f"{_base(cfg.subsonic_url)}/rest/startScan", params=params
    )
    if not ok:
        return False, detalhe
    try:
        corpo = resposta.json().get("subsonic-response", {})
    except (ValueError, AttributeError):
        return True, detalhe
    if corpo.get("status") == "ok":
        return True, "varredura iniciada"
    erro = (corpo.get("error") or {}).get("message", "resposta de erro")
    return False, str(erro)


async def _rescan_plex_async(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    secoes = [s.strip() for s in cfg.plex_section.split(",") if s.strip()]
    if not (cfg.plex_url and cfg.plex_token and secoes):
        return False, (
            "faltam plex_url, plex_token ou plex_section (o número da biblioteca: "
            "veja /library/sections no seu servidor)"
        )

    async def _secao(secao: str) -> tuple[bool, str]:
        ok, detalhe, _ = await _requisitar_async(
            cliente,
            "get",
            f"{_base(cfg.plex_url)}/library/sections/{secao}/refresh",
            headers={"X-Plex-Token": cfg.plex_token},
        )
        return ok, detalhe

    # Seções em paralelo no grupo; falhas na ordem das seções.
    respostas = await agrupar(*(_secao(secao) for secao in secoes))
    falhas = [
        f"seção {secao}: {detalhe}" for secao, (ok, detalhe) in zip(secoes, respostas, strict=True) if not ok
    ]
    return (not falhas), ("; ".join(falhas) or f"{len(secoes)} seção(ões) em varredura")


async def _rescan_jellyfin_async(cliente: Any, cfg: ConfigHooks) -> tuple[bool, str]:
    if not (cfg.jellyfin_url and cfg.jellyfin_api_key):
        return False, "faltam jellyfin_url ou jellyfin_api_key"
    chave = cfg.jellyfin_api_key
    ok, detalhe, _ = await _requisitar_async(
        cliente,
        "post",
        f"{_base(cfg.jellyfin_url)}/Library/Refresh",
        headers={"Authorization": f'MediaBrowser Token="{chave}"', "X-Emby-Token": chave},
    )
    return ok, ("varredura iniciada" if ok else detalhe)


_RESCAN_ASYNC = {
    "subsonic": _rescan_subsonic_async,
    "plex": _rescan_plex_async,
    "jellyfin": _rescan_jellyfin_async,
}


async def reescanear_async(cliente: Any, cfg: ConfigHooks) -> dict[str, tuple[bool, str]]:
    """``reescanear`` com cliente async; servidores em paralelo.

    Cada servidor falha sozinho (resultado na ordem de
    ``cfg.rescan``); cancelamento propaga pelo grupo.
    """

    async def _um(nome: str) -> tuple[str, tuple[bool, str]]:
        try:
            return nome, await _RESCAN_ASYNC[nome](cliente, cfg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Rescan %s falhou: %s", nome, exc, exc_info=True)
            return nome, (False, type(exc).__name__)

    return dict(await agrupar(*(_um(nome) for nome in cfg.rescan)))


@dataclass
class _PlanoFinalizacao:
    """O que o fechamento da sessão dispara, já deduplicado."""

    ev: dict[str, Any]
    destinos_rescan: list[tuple[str, ConfigHooks]]
    comandos_finish: list[tuple[str, float]]
    webhooks: list[tuple[str, str, float]]
    ntfys: list[tuple[str, str, float]]


@dataclass
class Sessao:
    """Agrega os lançamentos da execução e dispara o que é uma vez só.

    Dois caminhos com o mesmo plano/contagem: síncrono (API legada
    do CLI) e assíncrono (``*_async``, cliente ``AsyncClient`` e
    hook em subprocesso async, sem bloquear o laço). Não misturar
    os dois na mesma sessão: clientes sync/async fecham no
    fechamento do caminho usado.
    """

    cfg: ConfigHooks
    avisar: Any = None
    cliente_factory: Any = None
    cliente_factory_async: Any = None
    lancamentos: int = 0
    incompletos: int = 0
    faixas_novas: int = 0
    faixas_falhas: int = 0
    _inicio: float = field(default_factory=time.monotonic)
    _clientes: dict[float, Any] = field(default_factory=dict)
    _clientes_async: dict[float, Any] = field(default_factory=dict)
    _finalizada: bool = False
    _cfgs: list[ConfigHooks] = field(default_factory=list)

    def _http(self, timeout: float | None = None) -> Any:
        """Cliente HTTP com o prazo do lançamento (perfil do item)."""
        prazo = self.cfg.timeout_http if timeout is None else timeout
        if prazo not in self._clientes:
            self._clientes[prazo] = (self.cliente_factory or criar_cliente_http)(prazo)
        return self._clientes[prazo]

    def _http_async(self, timeout: float | None = None) -> Any:
        """Cliente HTTP async com o prazo do lançamento."""
        prazo = self.cfg.timeout_http if timeout is None else timeout
        if prazo not in self._clientes_async:
            fabrica = self.cliente_factory_async or self.cliente_factory or criar_cliente_http_async
            self._clientes_async[prazo] = fabrica(prazo)
        return self._clientes_async[prazo]

    def _fechar_http(self) -> None:
        clientes, self._clientes = self._clientes, {}
        for cliente in clientes.values():
            if cliente is not None and hasattr(cliente, "close"):
                try:
                    cliente.close()
                except Exception as exc:
                    logger.debug("Falha ao fechar o cliente HTTP: %s", exc)

    async def _fechar_http_async(self) -> None:
        clientes, self._clientes_async = self._clientes_async, {}
        for cliente in clientes.values():
            if cliente is None:
                continue
            try:
                fechar = getattr(cliente, "aclose", None) or getattr(cliente, "close", None)
                if fechar is not None:
                    resultado = fechar()
                    if inspect.isawaitable(resultado):
                        await resultado
            except Exception as exc:
                logger.debug("Falha ao fechar o cliente HTTP: %s", exc)

    def _contabilizar(self, ev: dict[str, Any], cfg: ConfigHooks) -> None:
        if cfg not in self._cfgs:
            self._cfgs.append(cfg)
        self.lancamentos += 1
        resumo = ev.get("resumo") or {}
        self.faixas_novas += int(ev.get("faixas_novas") or 0)
        self.faixas_falhas += int(resumo.get("falhas") or 0)
        if not ev.get("completo"):
            self.incompletos += 1

    def registrar_lancamento(
        self, ev: dict[str, Any] | None = None, *, cfg: ConfigHooks | None = None
    ) -> None:
        """Um lançamento terminou: on_complete/on_error + webhook/ntfy dele.

        ``cfg`` é a config efetiva deste lançamento (item da fila
        com flags próprias); sem ela vale a da sessão.
        """
        ev = ev or {}
        cfg = cfg or self.cfg
        self._contabilizar(ev, cfg)
        try:
            comando = cfg.on_complete if ev.get("completo") else cfg.on_error
            if comando:
                executar_comando(comando, ev, timeout=cfg.timeout_comando, avisar=self.avisar)
            if cfg.webhook_url and "lancamento_concluido" in cfg.webhook_eventos:
                enviar_webhook(
                    self._http(cfg.timeout_http), cfg.webhook_url, ev, cfg.webhook_segredo, avisar=self.avisar
                )
            if cfg.ntfy and "lancamento_concluido" in cfg.ntfy_eventos:
                enviar_ntfy(self._http(cfg.timeout_http), cfg.ntfy, ev, cfg.ntfy_token, avisar=self.avisar)
        except Exception as exc:  # hook com defeito não derruba o download
            logger.warning("Hook falhou: %s", exc, exc_info=True)

    async def registrar_lancamento_async(
        self, ev: dict[str, Any] | None = None, *, cfg: ConfigHooks | None = None
    ) -> None:
        """``registrar_lancamento`` sem bloquear o laço.

        Hook em subprocesso async e webhook/ntfy no cliente async;
        falha de hook continua aviso, cancelamento propaga.
        """
        ev = ev or {}
        cfg = cfg or self.cfg
        self._contabilizar(ev, cfg)
        try:
            comando = cfg.on_complete if ev.get("completo") else cfg.on_error
            if comando:
                await executar_comando_async(comando, ev, timeout=cfg.timeout_comando, avisar=self.avisar)
            if cfg.webhook_url and "lancamento_concluido" in cfg.webhook_eventos:
                await enviar_webhook_async(
                    self._http_async(cfg.timeout_http),
                    cfg.webhook_url,
                    ev,
                    cfg.webhook_segredo,
                    avisar=self.avisar,
                )
            if cfg.ntfy and "lancamento_concluido" in cfg.ntfy_eventos:
                await enviar_ntfy_async(
                    self._http_async(cfg.timeout_http), cfg.ntfy, ev, cfg.ntfy_token, avisar=self.avisar
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # hook com defeito não derruba o download
            logger.warning("Hook falhou: %s", exc, exc_info=True)

    def _plano_finalizacao(self, ok: bool) -> _PlanoFinalizacao | None:
        """Evento da sessão + disparos deduplicados (sync e async)."""
        if not self.lancamentos:
            return None
        ev: dict[str, Any] = {
            "evento": "sessao_concluida",
            "ok": bool(ok) and not self.faixas_falhas,
            "lancamentos": self.lancamentos,
            "lancamentos_incompletos": self.incompletos,
            "faixas_novas": self.faixas_novas,
            "faixas_falhas": self.faixas_falhas,
            "duracao_s": round(time.monotonic() - self._inicio, 3),
        }
        # Config de cada lançamento (item da fila/perfil) vale no
        # fechamento: on_finish/webhook/ntfy/rescan distintos
        # rodam uma vez cada, não só os do primeiro item.
        cfgs = self._cfgs or [self.cfg]
        destinos: list[tuple[str, ConfigHooks]] = []
        if self.faixas_novas > 0:
            # Dedupe pelo destino efetivo, não só pelo tipo: dois
            # perfis podem apontar p/ bibliotecas/seções distintas
            # do mesmo servidor e ambas precisam do rescan.
            vistos: set[tuple[str, ...]] = set()
            for cfg in cfgs:
                for nome in cfg.rescan:
                    if nome == "plex":
                        chave_destino: tuple[str, ...] = (
                            nome,
                            cfg.plex_url,
                            cfg.plex_section,
                            cfg.plex_token,
                        )
                    elif nome == "jellyfin":
                        chave_destino = (nome, cfg.jellyfin_url, cfg.jellyfin_api_key)
                    else:
                        chave_destino = (
                            nome,
                            cfg.subsonic_url,
                            cfg.subsonic_user,
                            cfg.subsonic_password,
                        )
                    if chave_destino not in vistos:
                        vistos.add(chave_destino)
                        destinos.append((nome, cfg))
        comandos_finish: list[tuple[str, float]] = []
        for cfg in cfgs:
            if cfg.on_finish and (cfg.on_finish, cfg.timeout_comando) not in comandos_finish:
                comandos_finish.append((cfg.on_finish, cfg.timeout_comando))
        webhooks: list[tuple[str, str, float]] = []
        for cfg in cfgs:
            if cfg.webhook_url and "sessao_concluida" in cfg.webhook_eventos:
                chave = (cfg.webhook_url, cfg.webhook_segredo, cfg.timeout_http)
                if chave not in webhooks:
                    webhooks.append(chave)
        ntfys: list[tuple[str, str, float]] = []
        for cfg in cfgs:
            if cfg.ntfy and "sessao_concluida" in cfg.ntfy_eventos:
                chave_ntfy = (cfg.ntfy, cfg.ntfy_token, cfg.timeout_http)
                if chave_ntfy not in ntfys:
                    ntfys.append(chave_ntfy)
        return _PlanoFinalizacao(ev, destinos, comandos_finish, webhooks, ntfys)

    @staticmethod
    def _cfg_rescan(nome: str, cfg: ConfigHooks) -> ConfigHooks:
        return ConfigHooks(
            rescan=(nome,),
            subsonic_url=cfg.subsonic_url,
            subsonic_user=cfg.subsonic_user,
            subsonic_password=cfg.subsonic_password,
            plex_url=cfg.plex_url,
            plex_token=cfg.plex_token,
            plex_section=cfg.plex_section,
            jellyfin_url=cfg.jellyfin_url,
            jellyfin_api_key=cfg.jellyfin_api_key,
        )

    def _avisar_rescan(self, nome: str, deu: bool, detalhe: str) -> None:
        rotulo = _NOMES_AMIGAVEIS.get(nome, nome)
        if self.avisar is not None:
            if deu:
                self.avisar(f"{rotulo}: {detalhe}", info=True)
            else:
                self.avisar(f"{rotulo}: reescaneamento falhou ({detalhe})")

    def finalizar(self, ok: bool = True) -> dict[str, Any] | None:
        """Fim da sessão: rescan, on_finish, webhook e ntfy (uma vez só).

        Nada processado = nada dispara. Cada passo falha sozinho.
        """
        if self._finalizada:
            return None
        self._finalizada = True
        try:
            plano = self._plano_finalizacao(ok)
            if plano is None:
                return None
            for nome, cfg_rescan in plano.destinos_rescan:
                deu, detalhe = reescanear(
                    self._http(cfg_rescan.timeout_http), self._cfg_rescan(nome, cfg_rescan)
                )[nome]
                self._avisar_rescan(nome, deu, detalhe)
            for comando, prazo in plano.comandos_finish:
                executar_comando(comando, plano.ev, timeout=prazo, avisar=self.avisar)
            for url, segredo, prazo in plano.webhooks:
                enviar_webhook(self._http(prazo), url, plano.ev, segredo, avisar=self.avisar)
            for destino, token, prazo in plano.ntfys:
                enviar_ntfy(self._http(prazo), destino, plano.ev, token, avisar=self.avisar)
            return plano.ev
        except Exception as exc:
            logger.warning("Falha ao encerrar os hooks: %s", exc, exc_info=True)
            return None
        finally:
            self._fechar_http()

    async def finalizar_async(self, ok: bool = True) -> dict[str, Any] | None:
        """``finalizar`` sem bloquear o laço (rescan em paralelo).

        Mesmo plano/dedupe do síncrono; destinos de rescan rodam
        juntos no grupo e os avisos saem na ordem dos destinos.
        Comandos/webhooks/ntfy seguem em sequência, como antes.
        Cancelamento propaga (clientes async fecham no caminho).
        """
        if self._finalizada:
            return None
        self._finalizada = True
        try:
            plano = self._plano_finalizacao(ok)
            if plano is None:
                return None

            async def _rescan(nome: str, cfg_rescan: ConfigHooks) -> tuple[bool, str]:
                resultado = await reescanear_async(
                    self._http_async(cfg_rescan.timeout_http), self._cfg_rescan(nome, cfg_rescan)
                )
                return resultado[nome]

            respostas = await agrupar(
                *(_rescan(nome, cfg_rescan) for nome, cfg_rescan in plano.destinos_rescan)
            )
            for (nome, _cfg), (deu, detalhe) in zip(plano.destinos_rescan, respostas, strict=True):
                self._avisar_rescan(nome, deu, detalhe)
            for comando, prazo in plano.comandos_finish:
                await executar_comando_async(comando, plano.ev, timeout=prazo, avisar=self.avisar)
            for url, segredo, prazo in plano.webhooks:
                await enviar_webhook_async(
                    self._http_async(prazo), url, plano.ev, segredo, avisar=self.avisar
                )
            for destino, token, prazo in plano.ntfys:
                await enviar_ntfy_async(self._http_async(prazo), destino, plano.ev, token, avisar=self.avisar)
            return plano.ev
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Falha ao encerrar os hooks: %s", exc, exc_info=True)
            return None
        finally:
            await self._fechar_http_async()
