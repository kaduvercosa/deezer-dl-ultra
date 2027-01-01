"""Login guiado passo a passo, igual no comando e no assistente.

Catálogo público não pede login. Login é só para dados da conta e
usa por padrão uma sessão ARL validada pelo Deezer, sem app_id.
OAuth oficial continua disponível como alternativa. Alternativa:
colar um access_token já obtido (--token), também oculto. A colagem
oculta reutiliza a leitura em modo cru provada no a-Shell pelos
irmãos (prompt no stderr, rajada longa sem eco).
"""

from __future__ import annotations

import codecs
import getpass
import os
import select
import sys
import warnings
from collections.abc import Callable

from deezer_dl.api import auth, oauth
from deezer_dl.nucleo.exceptions import AuthError
from deezer_dl.nucleo.orquestracao import ler_terminal
from deezer_dl.ui.apresentacao import apresentacao, emitir_linha, prompt

Perguntar = Callable[[str], str]
Oculto = Callable[[str], str]


# Teto generoso para a colagem (URL final tem centenas de caracteres;
# cookie, poucos milhares). Acima disso é colagem errada, não segredo.
_LIMITE_COLAGEM = 65536
# Depois de um Enter, quanto esperar por continuação da colagem antes
# de concluir: colar no a-Shell pode entregar a URL em pedaços e até
# com quebra de linha no meio; Enter de verdade não traz nada atrás.
_ESPERA_CONTINUACAO = 0.25


class _TerminalSemModoCru(Exception):
    """O descritor não aceita termios/modo cru (ex.: /dev/tty do a-Shell).

    No aparelho real, abrir ``/dev/tty`` funcionava, mas o
    ``termios.tcgetattr`` nele levantava ``[Errno 9] Bad file
    descriptor`` logo depois de confirmar a região -- erro cru, sem
    fallback, e o login morria antes da colagem. Quem chama tenta o
    próximo candidato (o stdin, onde a pessoa digita) e,
    se nenhum aceitar, degrada com erro claro, nunca com Errno cru.
    """


def _candidatos_tty() -> list[tuple[int, bool]]:
    """Descritores candidatos à leitura oculta, em ordem de preferência.

    Devolve pares (descritor, fechar_depois). O stdin vem primeiro:
    quando ele é um terminal, é nele que a pessoa está digitando.
    No a-Shell o ``/dev/tty`` abriu mas recusou ``tcgetattr`` com
    EBADF no aparelho real, então ele não pode ser a única opção.
    O ``/dev/tty`` continua
    como candidato para stdin redirecionado. Mesmo aparelho dos dois
    lados entra duas vezes de propósito: identidade de dispositivo
    não garante os mesmos direitos de leitura, e descartar o
    segundo pela deduplicação já jogou a colagem longa no getpass
    canônico, que trunca no limite de linha e podia gravar cookie
    cortado. Prompt/pontinhos não pesam mais nessa escolha: vão
    para o stderr, nunca para o descritor de leitura (no a-Shell o
    stdin é pipe somente leitura e escrever nele descartava o
    candidato antes de qualquer byte da colagem).
    """
    candidatos: list[tuple[int, bool]] = []

    def _adicionar(fd: int, fechar: bool) -> None:
        candidatos.append((fd, fechar))

    try:
        fd_stdin = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        fd_stdin = None
    if fd_stdin is not None and os.isatty(fd_stdin):
        _adicionar(fd_stdin, False)
    try:
        fd_tty = os.open("/dev/tty", os.O_RDWR)
    except OSError:
        fd_tty = None
    if fd_tty is not None:
        _adicionar(fd_tty, True)
    return candidatos


def _mostrar(texto: str) -> None:
    """Escreve prompt/pontinhos no stderr, nunca no fd de leitura.

    No a-Shell o stdin é a ponta de leitura de um pipe: escrever nele
    falha com EBADF e era isso que descartava o candidato stdin
    antes de ler qualquer byte da colagem (diagnóstico no fonte do
    a-Shell: sem PTY, ``isatty`` virtual, colagem como uma rajada só
    de bytes, igual nos dois teclados). Falha ao mostrar nunca pode
    derrubar a leitura.
    """
    bruto = texto.encode("utf-8", "replace")
    try:
        os.write(sys.stderr.fileno(), bruto)
        return
    except (AttributeError, OSError, ValueError):
        pass
    try:
        sys.stderr.write(texto)
        sys.stderr.flush()
    except (AttributeError, OSError, ValueError):
        pass


def _ler_oculto_tty(fd: int, prompt: str) -> str:
    """Lê a colagem em modo cru: sem eco, sem limite de linha.

    O ``getpass`` lê em modo canônico, cujo buffer de linha e cuja
    entrega em pedaços quebram a colagem longa no a-Shell (a URL
    final do OAuth tem centenas de caracteres e chegava cortada ou
    travada). Aqui o terminal vai para modo cru (sem eco, sem
    canônico, Ctrl+C continua valendo), a leitura aceita a colagem
    em rajadas de qualquer tamanho, ignora quebra de linha que venha
    no meio da rajada e os marcadores de colagem do terminal
    (bracketed paste), e só conclui no Enter sem continuação atrás.
    Nada do segredo é ecoado: só um ponto a cada 64 caracteres, para
    a pessoa saber que a colagem chegou.

    No a-Shell não há PTY: o stdin é um pipe somente leitura com
    ``isatty`` virtual e ``termios`` simulado -- ``tcgetattr``
    inventa as flags e liga o modo interativo (bytes direto no
    pipe, sem eco e sem editor de linha), ``tcsetattr`` é no-op.
    Por isso prompt e pontinhos vão para o stderr (``_mostrar``) e
    nunca para ``fd``: escrever no fd de leitura falhava e o
    candidato era descartado antes da colagem, em qualquer teclado.
    """
    import termios

    try:
        anterior = termios.tcgetattr(fd)
        cru = termios.tcgetattr(fd)
    except (OSError, termios.error) as exc:
        # Descritor que não é terminal de verdade (a-Shell: /dev/tty
        # abre, mas tcgetattr dá EBADF): quem chama tenta o próximo
        # candidato em vez de mostrar o Errno cru para a pessoa.
        raise _TerminalSemModoCru(str(exc)) from exc
    # lflag: sem eco, sem canônico e sem sinal — Ctrl+C/Ctrl+D chegam
    # como byte e são tratados aqui, igual em qualquer terminal.
    cru[3] &= ~(termios.ECHO | termios.ICANON | termios.ISIG | termios.IEXTEN)
    cru[6][termios.VMIN] = 1
    cru[6][termios.VTIME] = 0
    caracteres: list[str] = []
    pontos = 0
    em_colagem_sinalizada = False
    decodificador = codecs.getincrementaldecoder("utf-8")("replace")
    pendente = ""
    try:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, cru)
        except (OSError, termios.error) as exc:
            raise _TerminalSemModoCru(str(exc)) from exc
        _mostrar(prompt)
        while True:
            try:
                bruto = os.read(fd, 4096)
            except OSError as exc:
                raise AuthError(
                    "este terminal não aceitou a leitura oculta da "
                    "colagem, então nada foi guardado. Tente de novo "
                    "num terminal interativo ou use a alternativa: "
                    "dzdl login --token"
                ) from exc
            if not bruto:
                raise EOFError
            texto = pendente + decodificador.decode(bruto)
            pendente = ""
            indice = 0
            concluiu = False
            while indice < len(texto):
                char = texto[indice]
                indice += 1
                if char == "\x1b":
                    # Sequência do terminal (colagem sinalizada, setas):
                    # consome a sequência inteira e ignora; o fim da
                    # colagem sinalizada conclui como um Enter. Sequência
                    # partida entre rajadas espera o resto, para o
                    # marcador não vazar para dentro do texto colado.
                    resto = texto[indice:]
                    if resto.startswith("[201~"):
                        em_colagem_sinalizada = False
                        concluiu = True
                        indice += len("[201~")
                        break
                    if resto.startswith("[200~"):
                        em_colagem_sinalizada = True
                        indice += len("[200~")
                        continue
                    if not resto or resto[0] in "[O":
                        # CSI (ESC [ parâmetros final) ou SS3 (ESC O final).
                        fim = 1
                        while fim < len(resto) and "0" <= resto[fim] <= "?":
                            fim += 1
                        while fim < len(resto) and " " <= resto[fim] <= "/":
                            fim += 1
                        if fim >= len(resto):
                            pendente = "\x1b" + resto
                            indice = len(texto)
                            break
                        indice += fim + 1
                        continue
                    # Esc + tecla imprimível é atalho (Alt+letra): consome
                    # os dois, para a letra não entrar no texto colado.
                    # Esc antes de Ctrl+C/Enter não engole a tecla.
                    if resto[0].isprintable():
                        indice += 1
                    continue
                if char in ("\r", "\n"):
                    # Dentro da colagem sinalizada, quebra é do texto
                    # colado, mesmo com pausa depois dela. Fora dela,
                    # quebra no meio da rajada é continuação; Enter de
                    # verdade é o que não traz nada atrás.
                    if em_colagem_sinalizada or indice < len(texto):
                        continue
                    try:
                        prontos, _, _ = select.select([fd], [], [], _ESPERA_CONTINUACAO)
                    except (OSError, ValueError):
                        prontos = []
                    if prontos:
                        continue
                    concluiu = True
                    break
                if char == "\x03":
                    raise KeyboardInterrupt
                if char == "\x04":
                    if not caracteres:
                        raise EOFError
                    concluiu = True
                    break
                if char in ("\x7f", "\x08"):
                    if caracteres:
                        caracteres.pop()
                    continue
                if char < " " and char != "\t":
                    continue
                caracteres.append(char)
                if len(caracteres) > _LIMITE_COLAGEM:
                    raise AuthError(
                        "a colagem passou do tamanho esperado e foi "
                        "descartada sem guardar nada. Cole só a URL "
                        "completa da página final do login"
                    )
                if len(caracteres) // 64 > pontos:
                    pontos = len(caracteres) // 64
                    _mostrar("•")
            if concluiu:
                break
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSANOW, anterior)
        except (OSError, termios.error):
            pass  # restaurar nunca mascara o resultado nem o Ctrl+C
        _mostrar("\n")
    return "".join(caracteres)


def oculto_padrao(prompt: str) -> str:
    """Colagem oculta de verdade; sem caminho oculto, recusa.

    Segredo (código da URL, secret, token) nunca é aceito com eco:
    quem acompanha ou grava a sessão veria a credencial. Com terminal
    POSIX, lê em modo cru (``_ler_oculto_tty``), que aceita a colagem
    longa do a-Shell, tentando cada descritor candidato: um que
    recuse termios (o ``/dev/tty`` do a-Shell dá EBADF) não derruba o
    login -- o próximo candidato assume. Sem terminal ou sem
    ``termios`` (Windows), cai para o ``getpass``; se ele não
    conseguir desligar o eco, o login é recusado com erro claro e
    nada é guardado, em vez de degradar para leitura visível.
    """
    try:
        import termios  # noqa: F401
    except ImportError:
        candidatos: list[tuple[int, bool]] = []
    else:
        candidatos = _candidatos_tty()
    try:
        for fd, _fechar in candidatos:
            try:
                return _ler_oculto_tty(fd, prompt)
            except _TerminalSemModoCru:
                continue  # próximo candidato; nada foi lido ainda
    finally:
        for fd, fechar in candidatos:
            if fechar:
                os.close(fd)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, OSError) as exc:
            raise AuthError(
                "este terminal não aceitou a leitura oculta, então "
                "nada foi guardado: segredo não é aceito com eco na "
                "tela. Rode o login num terminal interativo (no "
                "a-Shell, direto na aba do terminal)"
            ) from exc


URL_LOGIN_DEEZER = "https://www.deezer.com/login"

# Rotas que não existem no iOS/a-Shell: Playwright e cookie de
# navegador instalado são desktop; página local com F12 também
# não é caminho no iPhone. Prometer o impossível só trava o login.
_METODOS_DESKTOP = {
    "browser": "--browser (Playwright)",
    "from-browser": "--from-browser (cookie do navegador)",
    "web": "--web (página local/F12)",
}


def eh_ios_ashell() -> bool:
    """iPhone/iPad no a-Shell (sem Playwright, sem cookie local)."""
    if sys.platform == "ios":
        return True
    try:
        from deezer_dl.configuracao.paths import eh_ios

        return bool(eh_ios())
    except Exception:
        return False


def abrir_login_deezer() -> bool:
    """Abre deezer.com/login: ``openurl`` no a-Shell, navegador fora.

    No a-Shell, ``openurl <url>`` abre o navegador padrão do iOS
    (docs holzschu/a-shell); sem servidor local/localhost. Falha
    devolve False e quem chama mostra a URL p/ abrir à mão.
    """
    import subprocess

    try:
        if eh_ios_ashell():
            resultado = subprocess.run(
                ["openurl", URL_LOGIN_DEEZER], check=False, capture_output=True, timeout=15
            )
            return resultado.returncode == 0
        import webbrowser

        return bool(webbrowser.open(URL_LOGIN_DEEZER))
    except Exception:
        return False


async def abrir_login_deezer_async() -> bool:
    """``abrir_login_deezer`` sem bloquear o laço.

    No a-Shell, ``openurl`` é comando nativo que só existe pelo
    ``subprocess.run`` interceptado (não há exec no iOS): roda o
    mesmo caminho síncrono no pool ``disco``. Fora do iOS,
    ``webbrowser.open`` também vai para o pool -- abrir navegador
    pode demorar e não é trabalho do laço.
    """
    from deezer_dl.nucleo.executores import rodar

    return bool(await rodar("disco", abrir_login_deezer))


def instrucoes_oauth(ashell: bool = False) -> list[str]:
    if ashell:
        return [
            "1. Entre na conta na página do Deezer que vai abrir.",
            "2. Copie o valor do cookie arl do navegador logado.",
            "3. Volte aqui e cole: entrada oculta, nunca exibida.",
            "",
            "ARL validado antes de gravar (credentials.json, 0600).",
            "Nunca cole o ARL em chat ou log.",
            "Sem login: catálogo público e prévias (--preview).",
        ]
    return [
        "Formas de entrar no Deezer:",
        "• dzdl login --browser       desktop: navegador (Playwright) pega o ARL",
        "• dzdl login --from-browser  desktop: lê o ARL de navegador já logado",
        "• dzdl login --web           desktop: página local em 127.0.0.1:11113",
        "• dzdl login                 cola o ARL oculto (iOS/a-Shell: abre o login)",
        "• dzdl login --oauth         OAuth oficial (developers.deezer.com)",
        "",
        "O ARL é uma credencial sensível: nunca é exibido, vai só para",
        "credentials.json com permissão 0600.",
        "Catálogo público, busca e prévias oficiais (--preview) funcionam sem login.",
    ]


def _validar_e_guardar(token: str, app_id: str, pasta: str | None, metodo: str) -> auth.Sessao:
    from deezer_dl.api.cliente import ClienteDeezer

    usuario = ClienteDeezer(token).usuario()
    sessao = auth.Sessao(
        access_token=token,
        app_id=app_id,
        usuario_id=str(usuario.get("id") or ""),
        nome=str(usuario.get("name") or ""),
        metodo=metodo,
        # A API pública/OAuth não prova HQ/lossless: ficam None
        # (não confirmado), nunca False disfarçado de plano padrão.
        country=str(usuario.get("country") or ""),
    )
    auth.salvar_sessao(sessao, pasta)
    return sessao


def _salvar_sessao_arl(
    arl_valor: str,
    usuario: dict[str, object],
    pasta: str | None,
    metodo: str = "arl",
) -> auth.Sessao:
    sessao = auth.Sessao(
        arl=arl_valor,
        usuario_id=str(usuario.get("id") or ""),
        nome=str(usuario.get("name") or ""),
        metodo=metodo,
        can_stream_hq=auth.bool_guardado(usuario.get("can_stream_hq")),
        can_stream_lossless=auth.bool_guardado(usuario.get("can_stream_lossless")),
        can_stream_hires=auth.bool_guardado(usuario.get("can_stream_hires")),
        country=str(usuario.get("country") or ""),
        offer_name=str(usuario.get("offer_name") or ""),
    )
    auth.salvar_sessao(sessao, pasta)
    return sessao


def _validar_e_guardar_arl(arl_valor: str, pasta: str | None, *, metodo: str = "arl") -> auth.Sessao:
    from deezer_dl.api.cliente import ClienteDeezer

    usuario = ClienteDeezer().validar_arl_completo(arl_valor)
    return _salvar_sessao_arl(arl_valor, usuario, pasta, metodo=metodo)


def _resumo_plano(sessao: auth.Sessao) -> str:
    return auth.rotulo_plano(sessao.can_stream_hq, sessao.can_stream_lossless, sessao.can_stream_hires)


def _terminal_interativo() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def executar_login(
    pasta: str | None = None,
    *,
    accent: str = "",
    app_id_atual: str = "",
    permitir_pular: bool = False,
    confirmar_troca: bool = True,
    metodo: str = "arl",
    navegador: str = "auto",
    porta: int = 11113,
    abrir_navegador: bool = True,
    perguntar: Perguntar | None = None,
    oculto: Oculto | None = None,
    abrir_url: Callable[[], bool] | None = None,
) -> tuple[bool, str]:
    """Fluxo guiado; devolve (guardou, app_id usado)."""
    perguntar_padrao = perguntar is None
    perguntar = perguntar or ler_terminal
    oculto = oculto or oculto_padrao
    ap = apresentacao(accent)
    if auth.tem_login(pasta) and confirmar_troca:
        # Método explícito (--browser/--web/--arl/...) é a intenção de
        # trocar: quem chama passa confirmar_troca=False e não há
        # pergunta antes. Sem terminal também não pergunta (script
        # não trava nem cancela por EOF): mantém e avisa.
        estado = auth.estado_login(pasta)
        origem = str(estado.get("origem") or estado.get("metodo") or "sessão")
        print(
            "\n".join(
                ap.painel(
                    "Login",
                    pares=[
                        ("Conta", str(estado.get("nome") or "sessão guardada")),
                        ("Método", origem),
                    ],
                    linhas=["Enter mantém; digite trocar para entrar de novo."],
                )
            )
        )
        if perguntar_padrao and not _terminal_interativo():
            emitir_linha(
                "Login: sessão atual mantida (sem terminal p/ confirmar troca; "
                "use um método explícito, ex.: dzdl login --web).",
                accent,
            )
            return False, auth.ler_sessao(pasta).app_id or app_id_atual
        resposta = (
            perguntar(prompt("Manter login atual? [Enter/trocar]", accent_color=accent)).strip().lower()
        )
        if resposta not in ("trocar", "t", "sim", "s"):
            return False, auth.ler_sessao(pasta).app_id or app_id_atual
    ashell = eh_ios_ashell()
    if ashell and metodo in _METODOS_DESKTOP:
        raise AuthError(
            f"Login: {_METODOS_DESKTOP[metodo]} não existe no iOS/a-Shell. "
            "Use dzdl login: abre deezer.com/login e cola o ARL oculto."
        )
    titulos = {
        "arl": "Login Deezer (a-Shell)" if ashell else "Login Deezer (ARL, sem app_id)",
        "browser": "Login Deezer (navegador via Playwright)",
        "from-browser": "Login Deezer (cookie do navegador instalado)",
        "web": f"Login Deezer (página local 127.0.0.1:{porta})",
        "token": "Login Deezer (access_token)",
        "oauth": "Login Deezer (OAuth oficial)",
    }
    print("\n".join(ap.painel(titulos.get(metodo, "Login Deezer"), linhas=instrucoes_oauth(ashell))))
    if permitir_pular:
        resposta = perguntar(prompt("Entrar agora? [S/n]", accent_color=accent)).strip().lower()
        if resposta in ("n", "nao", "não", "no"):
            emitir_linha("Login: pulado; catálogo público funciona sem login.", accent)
            return False, app_id_atual
    if metodo == "token":
        token = oculto(prompt("Cole o access_token (oculto)", accent_color=accent)).strip()
        if not token:
            raise AuthError("nenhum token colado; nada foi guardado")
        sessao = _validar_e_guardar(token, app_id_atual, pasta, "token")
        emitir_linha(f"Login: guardado para {sessao.nome or sessao.usuario_id}", accent)
        return True, app_id_atual
    if metodo == "browser":
        from deezer_dl.api import browser_login
        from deezer_dl.api.cliente import ClienteDeezer

        motor = "chromium" if navegador in ("", "auto") else navegador
        arl_valor, usuario = browser_login.capturar_arl_playwright(
            navegador=motor,
            validador=ClienteDeezer().validar_arl_completo,
            on_status=lambda texto: emitir_linha(texto, accent),
        )
        sessao = _salvar_sessao_arl(arl_valor, usuario, pasta, metodo="arl-browser")
        emitir_linha(
            f"Login: validado para {sessao.nome or sessao.usuario_id} ({_resumo_plano(sessao)})", accent
        )
        return True, ""
    if metodo == "from-browser":
        from deezer_dl.api import browser_login
        from deezer_dl.api.cliente import ClienteDeezer

        arl_valor, encontrado, usuario = browser_login.capturar_arl_navegador_instalado(
            navegador=navegador or "auto",
            validador=ClienteDeezer().validar_arl_completo,
        )
        sessao = _salvar_sessao_arl(arl_valor, usuario, pasta, metodo="arl-cookie")
        emitir_linha(
            f"Login: capturado de {encontrado} para "
            f"{sessao.nome or sessao.usuario_id} ({_resumo_plano(sessao)})",
            accent,
        )
        return True, ""
    if metodo == "web":
        from deezer_dl.api import browser_login
        from deezer_dl.api.cliente import ClienteDeezer

        arl_valor, usuario = browser_login.executar_login_web(
            porta=porta,
            abrir_navegador=abrir_navegador,
            validador=ClienteDeezer().validar_arl_completo,
            on_status=lambda texto: emitir_linha(texto, accent, funcional=not abrir_navegador),
        )
        sessao = _salvar_sessao_arl(arl_valor, usuario, pasta, metodo="arl-web")
        emitir_linha(
            f"Login: validado para {sessao.nome or sessao.usuario_id} ({_resumo_plano(sessao)})", accent
        )
        return True, ""
    if metodo == "arl":
        if ashell and abrir_navegador:
            abrir = abrir_url or abrir_login_deezer
            if not abrir():
                emitir_linha(f"Login: abra {URL_LOGIN_DEEZER} e entre na conta.", accent, funcional=True)
        arl_valor = oculto(prompt("Cole sua credencial ARL (entrada oculta)", accent_color=accent)).strip()
        if not arl_valor:
            raise AuthError("nenhuma credencial ARL informada; nada foi guardado")
        if any(ch.isspace() for ch in arl_valor):
            # Sem ecoar o valor: colagem com espaço é outro texto.
            raise AuthError("ARL com espaços: cole só o valor do cookie arl; nada foi guardado")
        sessao = _validar_e_guardar_arl(arl_valor, pasta, metodo="arl")
        emitir_linha(
            f"Login: validado para {sessao.nome or sessao.usuario_id} ({_resumo_plano(sessao)})", accent
        )
        return True, ""
    app_id = perguntar(prompt("app_id do seu aplicativo", app_id_atual, accent)).strip() or app_id_atual
    if not app_id:
        raise AuthError("app_id vazio: crie o aplicativo em developers.deezer.com/myapps")
    redirect = (
        perguntar(prompt("redirect_uri do aplicativo", "https://localhost/callback", accent)).strip()
        or "https://localhost/callback"
    )
    url = oauth.url_autorizacao(app_id, redirect)
    print()
    emitir_linha("Abra esta URL no navegador:", accent)
    print(url)
    print()
    colado = oculto(prompt("Cole a URL de retorno completa ou só o código (oculto)", accent_color=accent))
    codigo = oauth.extrair_codigo(colado)
    secret = oculto(prompt("Secret do aplicativo (oculto, não é gravado)", accent_color=accent)).strip()
    if not secret:
        raise AuthError("secret vazio; nada foi guardado")
    token = oauth.trocar_codigo(app_id, secret, codigo)
    sessao = _validar_e_guardar(token, app_id, pasta, "oauth")
    emitir_linha(f"Login: guardado para {sessao.nome or sessao.usuario_id}", accent)
    return True, app_id


# --- fronteira async: leitura oculta/fluxo fora do laço -----------
# ARL/OAuth/Playwright/página local são fluxos bloqueantes por
# desenho (termios cru, sync API, servidor local): a corrotina
# espera em fio isolado, sem tocar no mecanismo do dono nem
# ocupar pool limitado com espera de gente.


async def oculto_padrao_async(prompt: str) -> str:
    """Leitura oculta fora do laço (termios/getpass em fio)."""
    from deezer_dl.nucleo.executores import rodar_isolado

    return await rodar_isolado(oculto_padrao, prompt)


async def executar_login_async(
    pasta: str | None = None,
    *,
    accent: str = "",
    app_id_atual: str = "",
    permitir_pular: bool = False,
    confirmar_troca: bool = True,
    metodo: str = "arl",
    navegador: str = "auto",
    porta: int = 11113,
    abrir_navegador: bool = True,
    perguntar: Perguntar | None = None,
    oculto: Oculto | None = None,
    abrir_url: Callable[[], bool] | None = None,
) -> tuple[bool, str]:
    """``executar_login`` fora do laço, fluxo e telas idênticos."""
    from deezer_dl.nucleo.executores import rodar_isolado

    return await rodar_isolado(
        executar_login,
        pasta,
        accent=accent,
        app_id_atual=app_id_atual,
        permitir_pular=permitir_pular,
        confirmar_troca=confirmar_troca,
        metodo=metodo,
        navegador=navegador,
        porta=porta,
        abrir_navegador=abrir_navegador,
        perguntar=perguntar,
        oculto=oculto,
        abrir_url=abrir_url,
    )
