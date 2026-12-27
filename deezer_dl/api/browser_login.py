"""Captura assistida do cookie ``arl`` via login no navegador.

Mesmo desenho do ``qobuz-dl-ultra`` (porta ``11111``) e do ``tidal-dl-ultra``
(porta ``11112``): o ``deezer-dl-ultra`` usa a porta local ``11113`` (somente
``127.0.0.1``) e separa a lógica de navegador/servidor da CLI.

Importante (política de mesma origem / Same-Origin Policy):
O Deezer não redireciona de volta para ``http://localhost`` com o cookie
``arl``, e uma página local não consegue ler cookies de ``deezer.com``. Por
isso há três caminhos claros:

1. **``capturar_arl_playwright``** (``dzdl login --browser``): abre uma janela
   real do navegador em ``https://www.deezer.com/login``. Você faz login
   normalmente (incluindo Google/Apple/2FA/CAPTCHA); assim que o cookie ``arl``
   aparece e passa na validação, o programa captura, fecha a janela e salva em
   ``credentials.json`` (0600). Requer extra opcional ``[browser]``.
2. **``capturar_arl_navegador_instalado``** (``dzdl login --from-browser``):
   lê o cookie ``arl`` de um navegador onde você já está logado, usando o
   extra opcional ``browser-cookie3``.
3. **``executar_login_web``** (``dzdl login --web``): sobe uma página local
   em ``http://127.0.0.1:11113/`` com botão para abrir o login do Deezer,
   passo a passo curto e campo mascarado (``type="password"`` + nonce CSRF)
   que valida e grava a sessão localmente — desktop, sem Playwright.
   No iOS/a-Shell não é caminho (localhost/F12 inviáveis): lá o
   ``dzdl login`` abre deezer.com/login via ``openurl`` e cola o
   ARL oculto no terminal.

Nenhum método automa/preenche senhas, contorna CAPTCHA ou ecoa o ARL.
"""

from __future__ import annotations

import html
import secrets
import threading
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

from deezer_dl.nucleo.exceptions import AuthError

URL_LOGIN_DEEZER = "https://www.deezer.com/login"
# Ao lado da 11111 (qobuz-dl-ultra) e 11112 (tidal-dl-ultra), sem colidir.
PORTA_SERVIDOR_LOGIN = 11113
NAVEGADORES_COOKIES = (
    "chrome",
    "chromium",
    "firefox",
    "edge",
    "brave",
    "opera",
    "vivaldi",
    "safari",
)

ValidadorArl = Callable[[str], dict[str, Any]]
OnStatus = Callable[[str], None]


def playwright_disponivel() -> bool:
    try:
        import playwright.sync_api  # noqa: F401

        return True
    except ImportError:
        return False


def browser_cookie3_disponivel() -> bool:
    try:
        import browser_cookie3  # noqa: F401

        return True
    except ImportError:
        return False


def _validar_candidato(arl: str, validador: ValidadorArl | None) -> dict[str, Any] | None:
    valor = (arl or "").strip()
    if not valor or any(ch.isspace() for ch in valor):
        return None
    if validador is None:
        return {"id": "", "name": ""}
    try:
        info = validador(valor)
        if isinstance(info, dict) and str(info.get("id") or ""):
            return info
    except AuthError:
        return None
    return None


def capturar_arl_playwright(
    *,
    timeout: int = 300,
    navegador: str = "chromium",
    headless: bool = False,
    validador: ValidadorArl | None = None,
    on_status: OnStatus | None = None,
) -> tuple[str, dict[str, Any]]:
    """Abre um navegador visível para login manual e captura o cookie ``arl``.

    Não automatiza credenciais nem CAPTCHAs: o usuário conclui o login na
    página oficial do Deezer enquanto o programa apenas observa a aparição do
    cookie ``arl`` naquele contexto isolado.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise AuthError(
            "Playwright não está instalado. Para capturar o ARL direto do login no navegador, "
            'instale: pip install "deezer-dl-ultra[browser]" && playwright install chromium. '
            "Alternativas sem Playwright: `dzdl login --web` ou `dzdl login --from-browser`."
        ) from exc

    motor = (navegador or "chromium").strip().lower()
    if motor not in ("chromium", "firefox", "webkit"):
        raise AuthError(f"navegador Playwright inválido: {navegador!r} (use chromium, firefox ou webkit)")

    avisar = on_status or (lambda _msg: None)
    avisar(f"Abrindo {motor} em {URL_LOGIN_DEEZER}… faça login na sua conta Deezer.")

    limite = time.monotonic() + max(10, timeout)
    ultimo_rejeitado = ""

    with sync_playwright() as p:
        launcher = getattr(p, motor)
        try:
            browser = launcher.launch(headless=headless)
        except Exception as exc:
            raise AuthError(
                f"não foi possível abrir o navegador {motor} ({type(exc).__name__}). "
                f"Tente rodar: playwright install {motor} — ou use `dzdl login --web`."
            ) from exc
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto(URL_LOGIN_DEEZER, wait_until="domcontentloaded", timeout=60000)

            while time.monotonic() < limite:
                if not browser.is_connected() or page.is_closed():
                    raise AuthError("janela do navegador fechada antes de concluir o login")
                try:
                    cookies = context.cookies(["https://www.deezer.com", "https://deezer.com"])
                except Exception:
                    cookies = []
                for cookie in cookies:
                    if cookie.get("name") != "arl":
                        continue
                    dominio = str(cookie.get("domain") or "").lower().lstrip(".")
                    if dominio and dominio != "deezer.com" and not dominio.endswith(".deezer.com"):
                        continue
                    expira = cookie.get("expires")
                    if isinstance(expira, (int, float)) and 0 < expira < time.time():
                        continue  # cookie expirado/transitório não é sessão
                    candidato = str(cookie.get("value") or "").strip()
                    if not candidato or candidato == ultimo_rejeitado:
                        continue
                    info = _validar_candidato(candidato, validador)
                    if info is not None:
                        avisar("Cookie ARL capturado e validado!")
                        return candidato, info
                    ultimo_rejeitado = candidato
                time.sleep(1.0)
        finally:
            try:
                browser.close()
            except Exception:
                pass

    raise AuthError(
        f"tempo esgotado ({timeout}s) aguardando login no Deezer. "
        "Tente novamente com `dzdl login --browser` ou use `dzdl login --web`."
    )


def capturar_arl_navegador_instalado(
    navegador: str = "auto",
    *,
    validador: ValidadorArl | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """Lê o cookie ``arl`` de um navegador já logado (requer ``browser-cookie3``).

    Devolve ``(arl, nome_navegador, info_usuario)``. Nunca exibe o cookie.
    """
    try:
        import browser_cookie3
    except ImportError as exc:
        raise AuthError(
            "O pacote opcional browser-cookie3 não está instalado. "
            'Instale: pip install "deezer-dl-ultra[cookies]" (ou `pip install browser-cookie3`). '
            "Alternativas: `dzdl login --browser` ou `dzdl login --web`."
        ) from exc

    pedido = (navegador or "auto").strip().lower()
    if pedido == "auto":
        candidatos = list(NAVEGADORES_COOKIES)
    elif pedido in NAVEGADORES_COOKIES:
        candidatos = [pedido]
    else:
        opcoes = ", ".join(("auto", *NAVEGADORES_COOKIES))
        raise AuthError(f"navegador não suportado: {navegador!r} (opções: {opcoes})")

    for nome in candidatos:
        funcao = getattr(browser_cookie3, nome, None)
        if funcao is None:
            continue
        try:
            jar = funcao(domain_name="deezer.com")
        except Exception:
            continue
        for cookie in jar:
            if getattr(cookie, "name", "") != "arl":
                continue
            dominio = str(getattr(cookie, "domain", "")).lower().lstrip(".")
            # Sufixo de verdade: notdeezer.com/deezer.com.evil não passam.
            if dominio and dominio != "deezer.com" and not dominio.endswith(".deezer.com"):
                continue
            expira = getattr(cookie, "expires", None)
            if isinstance(expira, (int, float)) and 0 < expira < time.time():
                continue
            candidato = str(getattr(cookie, "value", "") or "").strip()
            if not candidato:
                continue
            info = _validar_candidato(candidato, validador)
            if info is not None:
                return candidato, nome, info

    alvo = "nos navegadores instalados" if pedido == "auto" else f"no navegador {pedido}"
    raise AuthError(
        f"não encontrei cookie ARL válido do Deezer {alvo}. "
        "Verifique se você está logado em deezer.com nesse navegador "
        "ou use `dzdl login --browser`."
    )


def _pagina_login(csrf: str, *, erro: str = "", sucesso_conta: str = "") -> bytes:
    bloco_erro = f'<div class="msg err">{html.escape(erro)}</div>' if erro else ""
    if sucesso_conta:
        conteudo = (
            f'<div class="msg ok">Login validado para '
            f"<strong>{html.escape(sucesso_conta)}</strong>.</div>"
            '<p class="hint">Volte ao terminal: é lá que a sessão é salva (confirme a mensagem de guardado).</p>'
        )
    else:
        conteudo = f"""
        <p>O Deezer não redireciona para <code>localhost</code> com o cookie
        <code>arl</code>, então o navegador não entrega esse cookie
        automaticamente para uma página local.</p>
        <ol>
          <li>Abra o login oficial do Deezer no botão abaixo e entre na sua conta.</li>
          <li>Pressione <code>F12</code> → <strong>Application</strong> (Chrome/Edge) ou
              <strong>Armazenamento</strong> (Firefox) → <strong>Cookies</strong> →
              <code>https://www.deezer.com</code>.</li>
          <li>Copie o valor do cookie <code>arl</code> e cole no campo oculto abaixo.</li>
        </ol>
        <p><a class="btn sec" href="{URL_LOGIN_DEEZER}" target="_blank" rel="noopener noreferrer">
          Abrir deezer.com/login ↗</a></p>
        {bloco_erro}
        <form method="POST" action="/salvar" autocomplete="off">
          <input type="hidden" name="csrf" value="{html.escape(csrf)}">
          <label for="arl">Cookie ARL (campo mascarado, nunca exibido):</label>
          <input id="arl" name="arl" type="password" required autofocus placeholder="Cole o valor do cookie arl">
          <button class="btn" type="submit">Validar e salvar login</button>
        </form>
        <p class="hint">Dica: no desktop, <code>dzdl login --browser</code> captura o
        <code>arl</code> automaticamente após o login via Playwright.</p>
        """
    documento = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>deezer-dl-ultra — Login ARL</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background:#0f1117; color:#e6e9ef;
         margin:0; padding:2rem 1rem; display:flex; justify-content:center; }}
  main {{ max-width:560px; width:100%; background:#171a23; border:1px solid #2b3040;
          border-radius:12px; padding:1.75rem; box-shadow:0 12px 32px rgba(0,0,0,.35); }}
  h1 {{ margin:0 0 1rem; font-size:1.3rem; color:#a855f7; }}
  p, li {{ line-height:1.5; font-size:.95rem; color:#c8cdd8; }}
  ol {{ padding-left:1.3rem; }}
  code {{ background:#222634; padding:.1rem .35rem; border-radius:4px; color:#e6e9ef; }}
  label {{ display:block; margin:1rem 0 .4rem; font-weight:600; font-size:.9rem; }}
  input[type=password] {{ width:100%; box-sizing:border-box; padding:.7rem .8rem;
         background:#0f1117; color:#e6e9ef; border:1px solid #353b50; border-radius:8px; }}
  .btn {{ display:inline-block; margin-top:.9rem; background:#9333ea; color:#fff; border:none;
          border-radius:8px; padding:.68rem 1.15rem; font-weight:600; font-size:.95rem;
          text-decoration:none; cursor:pointer; }}
  .btn.sec {{ background:#272c3d; margin-top:.3rem; }}
  .msg {{ margin:.9rem 0; padding:.75rem .9rem; border-radius:8px; font-size:.92rem; }}
  .msg.err {{ background:#3b1a22; border:1px solid #9e354d; color:#ffb4c4; }}
  .msg.ok {{ background:#143326; border:1px solid #2f855a; color:#b7f4d2; }}
  .hint {{ font-size:.82rem; color:#8b93a7; margin-top:1.1rem; }}
</style>
</head>
<body><main><h1>deezer-dl-ultra — Login no navegador</h1>{conteudo}</main></body>
</html>"""
    return documento.encode("utf-8")


def executar_login_web(
    *,
    porta: int = PORTA_SERVIDOR_LOGIN,
    timeout: int = 300,
    abrir_navegador: bool = True,
    validador: ValidadorArl | None = None,
    on_status: OnStatus | None = None,
) -> tuple[str, dict[str, Any]]:
    """Sobe servidor local em ``127.0.0.1`` (porta 11113) para colar e validar o ARL."""
    avisar = on_status or (lambda _msg: None)
    csrf = secrets.token_urlsafe(32)
    concluido = threading.Event()
    resultado: dict[str, Any] = {"arl": "", "info": {}}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return  # nunca logar requisições HTTP de login

        def _responder(self, status: int, corpo: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self) -> None:  # noqa: N802
            if self.path not in ("/", "/index.html"):
                self._responder(404, b"Not found")
                return
            self._responder(200, _pagina_login(csrf))

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/salvar":
                self._responder(404, b"Not found")
                return
            try:
                tamanho = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                tamanho = 0
            if tamanho <= 0 or tamanho > 65536:
                self._responder(400, _pagina_login(csrf, erro="Requisição inválida ou vazia."))
                return
            corpo = self.rfile.read(tamanho).decode("utf-8", "replace")
            campos = parse_qs(corpo)
            token_enviado = (campos.get("csrf") or [""])[0]
            if not secrets.compare_digest(token_enviado, csrf):
                self._responder(
                    403, _pagina_login(csrf, erro="Token de segurança inválido; recarregue a página.")
                )
                return
            candidato = (campos.get("arl") or [""])[0].strip()
            if not candidato or any(ch.isspace() for ch in candidato):
                self._responder(400, _pagina_login(csrf, erro="ARL vazio ou com espaços inválidos."))
                return
            try:
                info = validador(candidato) if validador is not None else {"id": "", "name": ""}
            except AuthError as exc:
                self._responder(401, _pagina_login(csrf, erro=str(exc)))
                return
            resultado["arl"] = candidato
            resultado["info"] = info
            nome = str(info.get("name") or info.get("id") or "sua conta")
            self._responder(200, _pagina_login(csrf, sucesso_conta=nome))
            concluido.set()

    try:
        servidor = ThreadingHTTPServer(("127.0.0.1", int(porta)), _Handler)
    except OSError as exc:
        # Porta ocupada não vira outra em silêncio: quem abriu a URL
        # anunciada iria parar em outro programa.
        raise AuthError(
            f"porta local {porta} ocupada ou indisponível ({exc.strerror or exc}); "
            "feche o que a usa ou rode com --port <outra porta>"
        ) from exc

    porta_real = servidor.server_address[1]
    url_local = f"http://127.0.0.1:{porta_real}/"
    thread = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    avisar(f"Página local de login aberta em: {url_local}")
    if abrir_navegador:
        try:
            webbrowser.open(url_local)
        except Exception:
            pass
    try:
        if not concluido.wait(timeout=max(5, timeout)):
            raise AuthError(f"tempo esgotado ({timeout}s) aguardando envio do ARL na página local")
    finally:
        servidor.shutdown()
        servidor.server_close()
        thread.join(timeout=2)

    return str(resultado["arl"]), dict(resultado["info"])
