#!/usr/bin/env python3
"""Testa se a tradução da letra do Deezer está realmente vindo.

Uso no a-Shell (dentro da pasta do deezer-dl-ultra, já logado):

    python3 tools/testar-traducoes-deezer.py "LINK_DA_MUSICA"
    python3 tools/testar-traducoes-deezer.py "LINK_DO_ALBUM" --limite 5
    python3 tools/testar-traducoes-deezer.py "LINK1" "LINK2" --mostrar 3
    python3 tools/testar-traducoes-deezer.py "LINK" --lrc-completo

Mostra TODAS as informações úteis por faixa, sem baixar áudio:

- metadados da faixa/álbum/artista (ISRC, UPC, duração, ano, gênero,
  gravadora, explícita, número/disco, rank, BPM, lyrics_id etc.);
- links pro navegador: faixa, álbum, artista e playlist no Deezer;
- config completa de letra da instalação;
- GraphQL cru do player (``pipe.deezer.com``) SEM ``Accept-Language``
  e COM ``Accept-Language: pt-BR``: linhas sincronizadas, traduzidas,
  iguais ao original, vazias, letra plana, primeiro/último timestamp
  e cobertura da duração;
- o caminho do programa (``buscar_letra_detalhada``);
- a cascata completa (``prebuscar_letra``, sem gravar no áudio):
  quem vence e todos os campos seguros do resultado/candidata.
  Prioridade: Deezer traduzido > externo traduzido >
  Deezer sincronizada > outros provedores sincronizada > Google.
  Use ``--sem-cascata`` para pular (mais rápido).

Arquivos gerados (pasta ``testar-traducoes-deezer-saida`` no diretório
atual; mude com ``--saida-dir``, desligue com ``--sem-arquivos``):

- ``Artista - Título.lrc``: LRC bilíngue formado do GraphQL pt-BR,
  original e tradução no MESMO timestamp, um embaixo do outro
  (igual ao que o Neutron lê). Sem tradução, sai só o original.
- ``Artista - Título.vencedor.lrc``: texto da cascata vencedora,
  quando ela entrega LRC (para comparar com o do Deezer).
- ``relatorio.html``: relatório pra abrir no navegador, com links
  clicáveis do Deezer, todas as informações e o LRC bilíngue inteiro.

Segurança: usa a sessão já salva do programa (ARL) só em memória;
nunca imprime/grava ARL, JWT, cookie, token de faixa nem URL assinada.
"""

from __future__ import annotations

import argparse
import html
import inspect
import re
import sys
import time
from pathlib import Path

QUERY = (
    "query GetLyrics($trackId: String!) { track(trackId: $trackId) { "
    "lyrics { text synchronizedLines { line lineTranslated "
    "lrcTimestamp milliseconds duration } } } }"
)
PIPE_URL = "https://pipe.deezer.com/api"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# Campos que nunca podem aparecer no relatório (credencial/assinatura).
_CAMPOS_SECRETOS = (
    "token",
    "arl",
    "jwt",
    "cookie",
    "authorization",
    "md5",
    "preview",
    "capa_url",
    "assinad",
    "signature",
)


def _seguro(chave: str) -> bool:
    nome = str(chave).lower()
    return not any(trecho in nome for trecho in _CAMPOS_SECRETOS)


def _ms_da_linha(item: dict) -> int | None:
    ms = item.get("milliseconds")
    if isinstance(ms, (int, float)) and ms >= 0:
        return int(ms)
    bruto = str(item.get("lrcTimestamp") or "").strip().strip("[]")
    achado = re.match(r"(\d+):(\d{1,2})(?:[.:](\d{1,3}))?$", bruto)
    if not achado:
        return None
    minutos, segundos, fracao = achado.groups()
    centesimos = int((fracao or "0").ljust(3, "0")[:3])
    return (int(minutos) * 60 + int(segundos)) * 1000 + centesimos


def _timestamp_lrc(ms: int) -> str:
    ms = max(0, int(ms))
    minutos, resto = divmod(ms, 60000)
    segundos, milis = divmod(resto, 1000)
    return f"[{minutos:02d}:{segundos:02d}.{milis // 10:02d}]"


def _duracao_texto(segundos: float | None) -> str:
    if not segundos:
        return ""
    total = int(round(segundos))
    horas, resto = divmod(total, 3600)
    minutos, segs = divmod(resto, 60)
    if horas:
        return f"{horas}:{minutos:02d}:{segs:02d}"
    return f"{minutos}:{segs:02d}"


def _normalizar_linhas(linhas: list) -> list[dict]:
    normalizadas = []
    for item in linhas or []:
        if not isinstance(item, dict):
            continue
        original = str(item.get("line") or "").strip()
        traducao = str(item.get("lineTranslated") or "").strip()
        if not original and not traducao:
            continue
        normalizadas.append(
            {
                "ms": _ms_da_linha(item),
                "original": original,
                "traducao": traducao,
                "duracao_ms": item.get("duration"),
            }
        )
    # Ordena por timestamp quando houver; sem timestamp mantém a ordem.
    if any(linha["ms"] is not None for linha in normalizadas):
        normalizadas.sort(key=lambda linha: (linha["ms"] is None, linha["ms"] or 0))
    return normalizadas


def _resumo_linhas(linhas: list) -> dict:
    normalizadas = _normalizar_linhas(linhas)
    traduzidas = sum(
        1 for linha in normalizadas if linha["traducao"] and linha["traducao"] != linha["original"]
    )
    iguais = sum(
        1 for linha in normalizadas if linha["traducao"] and linha["traducao"] == linha["original"]
    )
    vazias = sum(1 for linha in normalizadas if not linha["traducao"])
    com_tempo = [linha["ms"] for linha in normalizadas if linha["ms"] is not None]
    return {
        "total": len(normalizadas),
        "traduzidas": traduzidas,
        "iguais": iguais,
        "traducao_vazia": vazias,
        "exemplos": [
            (linha["original"], linha["traducao"])
            for linha in normalizadas
            if linha["traducao"] and linha["traducao"] != linha["original"]
        ][:10],
        "linhas": normalizadas,
        "primeiro_ms": min(com_tempo) if com_tempo else None,
        "ultimo_ms": max(com_tempo) if com_tempo else None,
    }


def montar_lrc_bilingue(faixa, linhas: list[dict], idioma: str) -> str:
    """LRC bilíngue: original e tradução no mesmo timestamp."""
    cabecalho = [
        f"[ti:{faixa.titulo}]",
        f"[ar:{faixa.artista}]",
    ]
    if getattr(faixa, "album", ""):
        cabecalho.append(f"[al:{faixa.album}]")
    duracao = _duracao_texto(getattr(faixa, "duracao_segundos", None))
    if duracao:
        cabecalho.append(f"[length:{duracao}]")
    cabecalho.append(f"[by:testar-traducoes-deezer · Deezer GraphQL {idioma}]")
    corpo: list[str] = []
    for linha in linhas:
        marca = _timestamp_lrc(linha["ms"]) if linha["ms"] is not None else ""
        if linha["original"]:
            corpo.append(f"{marca}{linha['original']}")
        if linha["traducao"] and linha["traducao"] != linha["original"]:
            corpo.append(f"{marca}{linha['traducao']}")
    return "\n".join(cabecalho + corpo) + "\n"


def graphql_cru(cliente, faixa_id: str, idioma: str | None) -> dict:
    """GraphQL direto, com ou sem Accept-Language. Nunca ecoa segredo."""
    import httpx

    gateway = cliente.gateway
    jwt = ""
    metodo = getattr(gateway, "_jwt_do_arl", None)
    if callable(metodo):
        try:
            jwt = metodo() or ""
        except Exception:
            jwt = ""
    if not jwt:
        return {"erro": "sem JWT (sessão ARL inválida/expirada? rode dzdl login)"}
    headers = {
        "User-Agent": UA,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {jwt}",
    }
    if idioma:
        headers["Accept-Language"] = idioma
    inicio = time.monotonic()
    try:
        with httpx.Client(timeout=20, follow_redirects=True, trust_env=False) as http:
            resposta = http.post(
                PIPE_URL,
                headers=headers,
                json={"query": QUERY, "variables": {"trackId": str(faixa_id)}},
            )
    except Exception as exc:  # rede: só o tipo, sem URL/segredo
        return {"erro": f"rede: {type(exc).__name__}"}
    gasto = time.monotonic() - inicio
    if resposta.status_code >= 400:
        return {"erro": f"HTTP {resposta.status_code}", "gasto": gasto}
    try:
        dados = resposta.json()
    except ValueError:
        return {"erro": "resposta não-JSON", "gasto": gasto}
    if isinstance(dados, dict) and dados.get("errors"):
        tipos = sorted(
            {str(e.get("message") or "")[:60] for e in dados["errors"] if isinstance(e, dict)}
        )
        return {"erro": "GraphQL: " + "; ".join(tipos), "gasto": gasto}
    track = ((dados.get("data") or {}).get("track") or {}) if isinstance(dados, dict) else {}
    letra = track.get("lyrics") if isinstance(track, dict) else None
    if not isinstance(letra, dict):
        return {
            "total": 0,
            "traduzidas": 0,
            "iguais": 0,
            "traducao_vazia": 0,
            "exemplos": [],
            "linhas": [],
            "primeiro_ms": None,
            "ultimo_ms": None,
            "gasto": gasto,
            "plana": False,
            "plana_linhas": 0,
            "plana_chars": 0,
        }
    resumo = _resumo_linhas(letra.get("synchronizedLines") or [])
    plana = str(letra.get("text") or "")
    resumo["gasto"] = gasto
    resumo["plana"] = bool(plana.strip())
    resumo["plana_linhas"] = len([linha for linha in plana.splitlines() if linha.strip()])
    resumo["plana_chars"] = len(plana)
    return resumo


def caminho_programa(cliente, faixa_id: str, idioma: str) -> dict:
    """O que a instalação atual entrega (buscar_letra_detalhada)."""
    funcao = getattr(cliente, "buscar_letra_detalhada", None)
    if not callable(funcao):
        return {"erro": "buscar_letra_detalhada ausente nesta versão"}
    kwargs = {}
    try:
        parametros = inspect.signature(funcao).parameters
    except (TypeError, ValueError):
        parametros = {}
    aceita_idioma = "idioma" in parametros
    if aceita_idioma:
        kwargs["idioma"] = idioma
    if "prazo_s" in parametros:
        kwargs["prazo_s"] = 15.0
    inicio = time.monotonic()
    try:
        resultado = funcao(faixa_id, **kwargs)
    except Exception as exc:
        return {"erro": f"{type(exc).__name__}: {exc}"[:120]}
    gasto = time.monotonic() - inicio
    texto, sincronizada, bilingue, pares = (list(resultado) + ["", False, False, ()])[:4]
    pares_traduzidos = sum(
        1 for par in pares or () if len(par) >= 3 and str(par[2]).strip() and par[2] != par[1]
    )
    return {
        "aceita_idioma": aceita_idioma,
        "sincronizada": bool(sincronizada),
        "bilingue": bool(bilingue),
        "pares": len(pares or ()),
        "pares_traduzidos": pares_traduzidos,
        "linhas_texto": len([linha for linha in str(texto or "").splitlines() if linha.strip()]),
        "chars_texto": len(str(texto or "")),
        "gasto": gasto,
    }


def _campos_seguros(obj) -> dict:
    """Todos os campos escalares seguros de dict/objeto (sem segredo)."""
    if isinstance(obj, dict):
        itens = obj.items()
    elif obj is None:
        return {}
    else:
        itens = vars(obj).items() if hasattr(obj, "__dict__") else []
    saida = {}
    for chave, valor in itens:
        if str(chave).startswith("_") or not _seguro(str(chave)):
            continue
        if isinstance(valor, (str, int, float, bool)) or valor is None:
            texto = str(valor)
            if "://" in texto and ("token" in texto.lower() or "signature" in texto.lower()):
                continue
            saida[str(chave)] = valor
        elif isinstance(valor, (list, tuple)) and all(
            isinstance(v, (str, int, float, bool)) for v in valor
        ):
            saida[str(chave)] = list(valor)
    return saida


def cascata(settings, cliente, faixa) -> dict:
    """Cascata completa sem gravar: quem vence e se é bilíngue."""
    try:
        from deezer_dl.letras import servico
    except Exception as exc:
        return {"erro": f"import letras: {type(exc).__name__}"}
    motor, sessao = servico.criar_motor(settings, cliente)
    inicio = time.monotonic()
    try:
        captura = servico.prebuscar_letra(settings, faixa, engine=motor, cliente=cliente)
    except Exception as exc:
        return {"erro": f"{type(exc).__name__}: {exc}"[:120]}
    finally:
        servico.fechar_motor(motor, sessao)
    gasto = time.monotonic() - inicio
    if not captura:
        return {"erro": "cascata sem captura (letra desligada no config?)", "gasto": gasto}
    resultado = captura.get("result") or {}
    candidata = captura.get("candidate")
    fonte = (
        resultado.get("source")
        or getattr(candidata, "source", "")
        or getattr(candidata, "provider", "")
        or "?"
    )
    bilingue = resultado.get("bilingual")
    if bilingue is None:
        bilingue = getattr(candidata, "bilingual", None)
    tipo = resultado.get("translation_kind") or getattr(candidata, "translation_kind", "")
    sincronizada = resultado.get("synchronized")
    if sincronizada is None:
        sincronizada = getattr(candidata, "synchronized", None)
    texto = str(getattr(candidata, "text", "") or "")
    return {
        "tipo_captura": captura.get("tipo", "?"),
        "fonte": fonte,
        "bilingue": bilingue,
        "tipo_traducao": tipo or "-",
        "sincronizada": sincronizada,
        "gasto": gasto,
        "resultado": _campos_seguros(resultado),
        "candidata": _campos_seguros(candidata),
        "texto": texto,
        "texto_linhas": len([linha for linha in texto.splitlines() if linha.strip()]),
        "texto_chars": len(texto),
    }


def resolver_faixas(cliente, entradas: list[str], limite: int) -> list:
    faixas = []
    for entrada in entradas:
        texto = entrada.strip().strip('"').strip("'")
        if "link.deezer.com" in texto or "deezer.page.link" in texto:
            texto = cliente.resolver_link_curto(texto)
        achado = re.search(r"/(track|album|playlist)/(\d+)", texto)
        if achado:
            tipo, ident = achado.groups()
        elif texto.isdigit():
            tipo, ident = "track", texto
        else:
            print(f"  ! não reconheci: {entrada}")
            continue
        if tipo == "track":
            faixas.append(cliente.faixa(ident))
        elif tipo == "album":
            faixas.extend(cliente.album(ident).faixas[:limite])
        else:
            faixas.extend(cliente.playlist(ident).faixas[:limite])
    vistos, unicas = set(), []
    for faixa in faixas:
        if faixa.id not in vistos:
            vistos.add(faixa.id)
            unicas.append(faixa)
    return unicas[:limite] if limite else unicas


def links_navegador(faixa) -> dict[str, str]:
    links = {
        "Faixa no Deezer": getattr(faixa, "link", "")
        or f"https://www.deezer.com/track/{faixa.id}",
    }
    if getattr(faixa, "album_id", ""):
        links["Álbum no Deezer"] = getattr(faixa, "album_link", "") or (
            f"https://www.deezer.com/album/{faixa.album_id}"
        )
    if getattr(faixa, "artista_id", ""):
        links["Artista no Deezer"] = getattr(faixa, "artista_link", "") or (
            f"https://www.deezer.com/artist/{faixa.artista_id}"
        )
    if getattr(faixa, "playlist_id", ""):
        links["Playlist no Deezer"] = (
            f"https://www.deezer.com/playlist/{faixa.playlist_id}"
        )
    return links


def metadados(faixa) -> list[tuple[str, str]]:
    def g(nome, padrao=""):
        return getattr(faixa, nome, padrao)

    def lista(valor) -> str:
        return ", ".join(str(v) for v in valor or [])

    numero = ""
    if g("numero"):
        numero = str(g("numero"))
        total = g("total_faixas_album") or g("total_faixas")
        if total:
            numero += f"/{total}"
    disco = ""
    if g("disco"):
        disco = str(g("disco")) + (f"/{g('total_discos')}" if g("total_discos") else "")
    creditos = "; ".join(
        f"{papel}: {', '.join(nomes)}"
        for papel, nomes in (g("creditos") or {}).items()
        if nomes
    )
    explicita = g("explicita", None)
    campos = [
        ("ID da faixa", g("id")),
        ("Título", g("titulo")),
        ("Artista", g("artista")),
        ("Artistas (todos)", lista(g("artistas"))),
        ("ID do artista", g("artista_id")),
        ("Álbum", g("album")),
        ("Artista do álbum", g("artista_album")),
        ("Artistas do álbum", lista(g("artistas_album"))),
        ("ID do álbum", g("album_id")),
        ("Tipo de lançamento", g("record_type")),
        ("Faixa nº", numero),
        ("Disco", disco),
        ("Duração", _duracao_texto(g("duracao_segundos", None))),
        ("Ano", str(g("ano", "") or "")),
        ("Data", g("data")),
        ("ISRC", g("isrc")),
        ("UPC", g("upc")),
        ("Explícita", "" if explicita is None else ("sim" if explicita else "não")),
        ("Gêneros", lista(g("generos")) or g("genero")),
        ("Gravadora", g("gravadora")),
        ("Copyright", g("copyright")),
        ("Compositores", lista(g("compositores"))),
        ("Créditos", creditos),
        ("BPM", "" if g("bpm", None) is None else str(g("bpm"))),
        ("Rank", "" if g("rank", None) is None else str(g("rank"))),
        ("Lyrics ID", g("lyrics_id")),
        ("Playlist de origem", g("playlist_titulo")),
        ("ID da playlist", g("playlist_id")),
    ]
    return [(rotulo, str(valor)) for rotulo, valor in campos if str(valor).strip()]


def _linha(rotulo: str, valor: str) -> None:
    print(f"  {rotulo:<28} {valor}")


def _nome_arquivo(texto: str) -> str:
    limpo = re.sub(r'[\\/:*?"<>|]+', "-", texto).strip(" .")
    return limpo[:120] or "faixa"


def _secao_html(titulo: str, linhas: list[tuple[str, str]]) -> str:
    if not linhas:
        return ""
    itens = "".join(
        f"<tr><th>{html.escape(r)}</th><td>{html.escape(v)}</td></tr>" for r, v in linhas
    )
    return f"<h3>{html.escape(titulo)}</h3><table>{itens}</table>"


def gerar_html(relatorios: list[dict], config: list[tuple[str, str]]) -> str:
    partes = [
        "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>Teste de traduções do Deezer</title>",
        "<style>body{font-family:-apple-system,system-ui,sans-serif;margin:16px;"
        "line-height:1.45}table{border-collapse:collapse;margin:8px 0 16px}"
        "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left;vertical-align:top}"
        "th{background:#f3f0ff;white-space:nowrap}pre{background:#111;color:#eee;"
        "padding:12px;overflow:auto;border-radius:8px}a{color:#6c2bd9}</style>",
        "</head><body><h1>Teste de traduções do Deezer</h1>",
        _secao_html("Config de letra", config),
    ]
    for rel in relatorios:
        faixa = rel["faixa"]
        partes.append(f"<h2>{html.escape(faixa.artista)} — {html.escape(faixa.titulo)}</h2>")
        links = "".join(
            f"<li><a href='{html.escape(url, quote=True)}'>{html.escape(rotulo)}</a>: "
            f"{html.escape(url)}</li>"
            for rotulo, url in rel["links"].items()
        )
        partes.append(f"<h3>Links pro navegador</h3><ul>{links}</ul>")
        partes.append(_secao_html("Metadados", rel["metadados"]))
        partes.append(_secao_html("Resultado", rel["resultado"]))
        if rel.get("lrc"):
            partes.append(
                "<h3>LRC bilíngue formado (Deezer GraphQL)</h3>"
                f"<pre>{html.escape(rel['lrc'])}</pre>"
            )
        if rel.get("lrc_vencedor"):
            partes.append(
                "<h3>LRC da cascata vencedora</h3>"
                f"<pre>{html.escape(rel['lrc_vencedor'])}</pre>"
            )
    partes.append("</body></html>")
    return "\n".join(partes)


def main() -> int:
    parser = argparse.ArgumentParser(description="Testa tradução de letra do Deezer por faixa.")
    parser.add_argument("links", nargs="+", help="link/ID de música, álbum ou playlist")
    parser.add_argument("--idioma", default="pt-BR", help="idioma alvo (padrão pt-BR)")
    parser.add_argument("--limite", type=int, default=10, help="máx. de faixas (álbum/playlist)")
    parser.add_argument("--mostrar", type=int, default=2, help="exemplos original→tradução")
    parser.add_argument("--sem-cascata", action="store_true", help="pula provedores/Google")
    parser.add_argument(
        "--mostrar-lrc",
        type=int,
        default=12,
        help="linhas do LRC bilíngue no terminal (0 = nenhuma)",
    )
    parser.add_argument(
        "--lrc-completo",
        action="store_true",
        help="mostra o LRC bilíngue inteiro no terminal",
    )
    parser.add_argument(
        "--saida-dir",
        default="testar-traducoes-deezer-saida",
        help="pasta dos .lrc e do relatorio.html",
    )
    parser.add_argument(
        "--sem-arquivos",
        action="store_true",
        help="não grava .lrc nem relatorio.html (só terminal)",
    )
    args = parser.parse_args()

    try:
        from deezer_dl.api import auth
        from deezer_dl.api.cliente import ClienteDeezer
        from deezer_dl.configuracao import settings as settings_mod
    except ImportError as exc:
        print(f"Não achei o deezer_dl instalado/editável: {exc}")
        print("Rode dentro da pasta do deezer-dl-ultra no a-Shell.")
        return 2

    settings = settings_mod.carregar(persistir=False)
    sessao = auth.ler_sessao()
    if not sessao.arl:
        print("Sem sessão ARL salva: rode `python3 -m deezer_dl login` primeiro.")
        return 2
    cliente = ClienteDeezer(
        sessao.access_token,
        arl=sessao.arl,
        proxy=settings.proxy,
        catalog_provider=settings.catalog_provider,
    )

    config = [
        ("lyrics (ligada)", str(getattr(settings, "lyrics", "?"))),
        ("synced_lyrics", str(getattr(settings, "synced_lyrics", "?"))),
        ("only_synced_lyrics", str(getattr(settings, "only_synced_lyrics", "?"))),
        ("lyrics_providers", repr(settings.lyrics_providers) + "  (vazio = todos)"),
        ("lyrics_auto_translation", str(settings.lyrics_auto_translation)),
        ("lyrics_translation_lang", repr(settings.lyrics_translation_lang)),
        ("lyrics_format", str(getattr(settings, "lyrics_format", "?"))),
        ("lyrics_location", str(getattr(settings, "lyrics_location", "?"))),
        ("lyrics_word_sync", str(getattr(settings, "lyrics_word_sync", "?"))),
        ("lyrics_ttml", str(getattr(settings, "lyrics_ttml", "?"))),
        (
            "prioridade",
            "Deezer traduzido > externo traduzido > Deezer sincronizada "
            "> outros sincronizada > Google",
        ),
    ]
    print("Config de letra na sua instalação:")
    for rotulo, valor in config:
        _linha(rotulo, valor)

    faixas = resolver_faixas(cliente, args.links, args.limite)
    if not faixas:
        print("Nenhuma faixa resolvida.")
        cliente.fechar()
        return 1

    saida = Path(args.saida_dir)
    if not args.sem_arquivos:
        saida.mkdir(parents=True, exist_ok=True)

    relatorios: list[dict] = []
    vereditos = []
    for indice, faixa in enumerate(faixas, 1):
        print(f"\n[{indice:02d}/{len(faixas):02d}] {faixa.artista} — {faixa.titulo}  (id {faixa.id})")
        links = links_navegador(faixa)
        meta = metadados(faixa)
        resultado_linhas: list[tuple[str, str]] = []

        print("  Links pro navegador:")
        for rotulo, url in links.items():
            print(f"    {rotulo}: {url}")
        print("  Metadados:")
        for rotulo, valor in meta:
            _linha(rotulo, valor)

        sem = graphql_cru(cliente, faixa.id, None)
        com = graphql_cru(cliente, faixa.id, args.idioma)
        for rotulo, res in (("GraphQL sem idioma", sem), (f"GraphQL {args.idioma}", com)):
            if "erro" in res:
                valor = f"ERRO {res['erro']}"
            else:
                cobertura = ""
                if res.get("ultimo_ms") is not None and faixa.duracao_segundos:
                    pct = res["ultimo_ms"] / 10 / faixa.duracao_segundos
                    cobertura = f" · último {_timestamp_lrc(res['ultimo_ms'])} ({pct:.0f}% da faixa)"
                primeiro = (
                    f" · primeiro {_timestamp_lrc(res['primeiro_ms'])}"
                    if res.get("primeiro_ms") is not None
                    else ""
                )
                valor = (
                    f"{res['traduzidas']}/{res['total']} traduzidas · "
                    f"{res['iguais']} iguais · {res['traducao_vazia']} sem tradução · "
                    f"plana {'sim' if res['plana'] else 'não'} "
                    f"({res['plana_linhas']} linhas/{res['plana_chars']} chars)"
                    f"{primeiro}{cobertura}  ({res['gasto']:.1f}s)"
                )
            _linha(rotulo, valor)
            resultado_linhas.append((rotulo, valor))
        for original, traducao in (com.get("exemplos") or [])[: args.mostrar]:
            print(f"      {original}")
            print(f"   →  {traducao}")

        prog = caminho_programa(cliente, faixa.id, args.idioma)
        if "erro" in prog:
            valor = f"ERRO {prog['erro']}"
        else:
            valor = (
                f"sincronizada={prog['sincronizada']} bilíngue={prog['bilingue']} "
                f"pares traduzidos={prog['pares_traduzidos']}/{prog['pares']} "
                f"texto {prog['linhas_texto']} linhas/{prog['chars_texto']} chars "
                f"aceita idioma={prog['aceita_idioma']} ({prog['gasto']:.1f}s)"
            )
        _linha("Programa (nativa)", valor)
        resultado_linhas.append(("Programa (nativa)", valor))

        casc = None
        lrc_vencedor = ""
        if not args.sem_cascata:
            casc = cascata(settings, cliente, faixa)
            if "erro" in casc:
                valor = f"ERRO {casc['erro']}"
            else:
                valor = (
                    f"{casc['fonte']} · bilíngue={casc['bilingue']} · "
                    f"tradução={casc['tipo_traducao']} · sincronizada={casc['sincronizada']} · "
                    f"captura={casc['tipo_captura']} · texto {casc['texto_linhas']} linhas/"
                    f"{casc['texto_chars']} chars ({casc['gasto']:.1f}s)"
                )
                lrc_vencedor = casc["texto"] if "[" in casc["texto"][:200] else ""
            _linha("Cascata (vencedor)", valor)
            resultado_linhas.append(("Cascata (vencedor)", valor))
            if casc and "erro" not in casc:
                for origem in ("resultado", "candidata"):
                    for chave, valor_campo in sorted(casc[origem].items()):
                        rotulo = f"Cascata {origem}.{chave}"
                        _linha(rotulo, repr(valor_campo))
                        resultado_linhas.append((rotulo, repr(valor_campo)))

        # LRC bilíngue formado do GraphQL com idioma.
        lrc = ""
        if com.get("linhas"):
            lrc = montar_lrc_bilingue(faixa, com["linhas"], args.idioma)
            total_lrc = len([linha for linha in lrc.splitlines() if linha.strip()])
            _linha(
                "LRC bilíngue formado",
                f"{total_lrc} linhas · {com['traduzidas']} traduções no mesmo timestamp",
            )
            mostrar = total_lrc if args.lrc_completo else max(0, args.mostrar_lrc)
            if mostrar:
                print("  ----- LRC bilíngue -----")
                for linha_lrc in lrc.splitlines()[:mostrar]:
                    print(f"  {linha_lrc}")
                if mostrar < total_lrc:
                    print(f"  ... (+{total_lrc - mostrar} linhas; --lrc-completo mostra tudo)")
                print("  ----- fim do LRC -----")
        else:
            _linha("LRC bilíngue formado", "sem linhas sincronizadas no GraphQL")

        arquivos = []
        if not args.sem_arquivos:
            base = _nome_arquivo(f"{faixa.artista} - {faixa.titulo}")
            if lrc:
                caminho_lrc = saida / f"{base}.lrc"
                caminho_lrc.write_text(lrc, encoding="utf-8")
                arquivos.append(str(caminho_lrc))
            if lrc_vencedor:
                caminho_vencedor = saida / f"{base}.vencedor.lrc"
                caminho_vencedor.write_text(
                    lrc_vencedor if lrc_vencedor.endswith("\n") else lrc_vencedor + "\n",
                    encoding="utf-8",
                )
                arquivos.append(str(caminho_vencedor))
            for arquivo in arquivos:
                _linha("Arquivo gerado", arquivo)
                resultado_linhas.append(("Arquivo gerado", arquivo))

        tem_traducao_deezer = bool(com.get("traduzidas"))
        if tem_traducao_deezer and not prog.get("bilingue"):
            veredito = "tradução EXISTE no Deezer, mas o programa não entrega bilíngue (instalação sem a correção?)"
        elif tem_traducao_deezer:
            veredito = "tradução do Deezer vindo e entregue bilíngue ✓"
        elif casc and casc.get("bilingue"):
            veredito = f"Deezer sem tradução; cascata salva via {casc['fonte']} bilíngue ✓"
        elif casc:
            veredito = "ninguém entregou tradução (Deezer sem lineTranslated e cascata sem bilíngue)"
        else:
            veredito = "Deezer sem tradução nesta faixa/conta (rode sem --sem-cascata p/ ver provedores)"
        _linha("Veredito", veredito)
        resultado_linhas.append(("Veredito", veredito))
        vereditos.append((faixa, veredito, links))
        relatorios.append(
            {
                "faixa": faixa,
                "links": links,
                "metadados": meta,
                "resultado": resultado_linhas,
                "lrc": lrc,
                "lrc_vencedor": lrc_vencedor,
            }
        )

    if not args.sem_arquivos:
        caminho_html = saida / "relatorio.html"
        caminho_html.write_text(gerar_html(relatorios, config), encoding="utf-8")
        print(f"\nRelatório pro navegador: {caminho_html}")
        print("  (abra esse arquivo no navegador; os links do Deezer são clicáveis)")

    print("\nResumo:")
    for faixa, veredito, links in vereditos:
        print(f"  {faixa.artista} — {faixa.titulo}: {veredito}")
        print(f"    {links['Faixa no Deezer']}")
    cliente.fechar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
