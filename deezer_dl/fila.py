"""Porta leve da fila única: nome do link Deezer p/ udl/irmãos.

Contrato do núcleo: ``buscar_nome(link) -> "Artista — Título" | None``
com prazo curto, motivo sanitizado em ``ultimo_erro()`` e nome nunca
inventado. Com sessão ARL guardada, catálogo pelo gateway primeiro;
sem login, API pública como fallback.

Também responde em texto puro, reserva p/ instalação em ambiente
separado, igual à porta leve dos irmãos::

    python3 -m deezer_dl.fila nome LINK [LINK...]
    python3 -m deezer_dl.fila adicionar LINK [flags de download]
    python3 -m deezer_dl.fila listar|repetir|remover N|limpar
    python3 -m deezer_dl.fila baixar|retry [N] [--atalho] [--simular]

``nome`` não importa a CLI (leve de verdade); as demais ações
delegam tardiamente ao ``dzdl fila`` -- mesma fila única, mesma
ordem global, delegando qobuz/tidal ao programa dono.
"""

from __future__ import annotations

import sys
import threading

from deezer_dl.nucleo.orquestracao import chamar_metodo_async, em_fio, rodar_na_borda

_ULTIMO_ERRO = ""
_TRAVA = threading.Lock()


def _registrar_erro(motivo: str) -> None:
    global _ULTIMO_ERRO
    with _TRAVA:
        _ULTIMO_ERRO = motivo


def ultimo_erro() -> str:
    with _TRAVA:
        return _ULTIMO_ERRO


def buscar_nome(link: str, timeout: float = 4.0, **_kwargs: object) -> str | None:
    """Nome real do link (gateway com ARL; pública fallback); None se não deu."""
    from deezer_dl.api.cliente import ClienteDeezer
    from deezer_dl.api.referencia import eh_link_curto, parse_referencia
    from deezer_dl.nucleo.exceptions import DeezerUltraError

    _registrar_erro("")
    if timeout <= 0:
        _registrar_erro("tempo esgotado ao consultar o Deezer")
        return None
    try:
        from deezer_dl.api.auth import ler_sessao

        sessao = ler_sessao()
        cliente = ClienteDeezer(sessao.access_token, arl=sessao.arl)
    except Exception:
        cliente = ClienteDeezer()
    try:
        alvo = cliente.resolver_link_curto(link) if eh_link_curto(link) else link
        ref = parse_referencia(alvo)
        if ref.tipo == "track" or ref.track_id:
            faixa = cliente.faixa(ref.track_id or ref.id)
            nome = f"{faixa.artista} — {faixa.titulo}".strip(" —")
        elif ref.tipo == "album":
            album = cliente.album(ref.id)
            nome = f"{album.artista} — {album.titulo}".strip(" —")
        elif ref.tipo == "playlist":
            nome = cliente.playlist(ref.id).titulo
        elif ref.tipo == "artist":
            nome = str(cliente.artista(ref.id).get("name") or "")
        else:
            faixa = cliente.faixa(ref.id)
            nome = f"{faixa.artista} — {faixa.titulo}".strip(" —")
    except (DeezerUltraError, Exception) as exc:  # nome é extra: degrada
        _registrar_erro(f"não deu para consultar o Deezer: {exc}"[:160])
        return None
    nome = " ".join(nome.split())
    if not nome or nome.isdecimal():
        _registrar_erro("o Deezer não devolveu nome para este link")
        return None
    return nome


_BUSCAR_NOME_ORIGINAL = buscar_nome


async def buscar_nome_async(link: str, timeout: float | None = None, **kwargs: object) -> str | None:
    """``buscar_nome`` pelo cliente async, mesmo contrato e prazo.

    ``timeout`` é teto de parede da consulta inteira (padrão da
    porta síncrona: 4 s); vencido, degrada com motivo como lá.
    """
    import asyncio

    if globals().get("buscar_nome") is not _BUSCAR_NOME_ORIGINAL:
        # Seam síncrono substituído (teste/legado) continua mandando.
        if timeout is None:
            return await em_fio(buscar_nome, link, categoria="rede", **kwargs)
        return await em_fio(buscar_nome, link, timeout, categoria="rede", **kwargs)
    prazo = 4.0 if timeout is None else float(timeout)
    _registrar_erro("")
    if prazo <= 0:
        _registrar_erro("tempo esgotado ao consultar o Deezer")
        return None
    from deezer_dl.api.cliente import ClienteDeezer
    from deezer_dl.api.referencia import eh_link_curto, parse_referencia

    try:
        from deezer_dl.api.auth import ler_sessao

        sessao = await em_fio(ler_sessao, categoria="scan")
        cliente = ClienteDeezer(sessao.access_token, arl=sessao.arl)
    except Exception:
        cliente = ClienteDeezer()

    async def _consultar() -> str:
        alvo = (
            await chamar_metodo_async(cliente, "resolver_link_curto", link) if eh_link_curto(link) else link
        )
        ref = parse_referencia(alvo)
        if ref.tipo == "track" or ref.track_id:
            faixa = await chamar_metodo_async(cliente, "faixa", ref.track_id or ref.id)
            return f"{faixa.artista} — {faixa.titulo}".strip(" —")
        if ref.tipo == "album":
            album = await chamar_metodo_async(cliente, "album", ref.id)
            return f"{album.artista} — {album.titulo}".strip(" —")
        if ref.tipo == "playlist":
            return (await chamar_metodo_async(cliente, "playlist", ref.id)).titulo
        if ref.tipo == "artist":
            bruto = await chamar_metodo_async(cliente, "artista", ref.id)
            return str(bruto.get("name") or "")
        faixa = await chamar_metodo_async(cliente, "faixa", ref.id)
        return f"{faixa.artista} — {faixa.titulo}".strip(" —")

    try:
        nome = await asyncio.wait_for(_consultar(), timeout=prazo)
    except (asyncio.TimeoutError, TimeoutError):
        _registrar_erro("tempo esgotado ao consultar o Deezer")
        return None
    except Exception as exc:  # nome é extra: degrada
        _registrar_erro(f"não deu para consultar o Deezer: {exc}"[:160])
        return None
    finally:
        fechar = getattr(cliente, "fechar_async", None)
        if fechar is not None:
            try:
                await fechar()
            except Exception:
                pass
    nome = " ".join(nome.split())
    if not nome or nome.isdecimal():
        _registrar_erro("o Deezer não devolveu nome para este link")
        return None
    return nome


ACOES = ("adicionar", "add", "listar", "nome", "repetir", "retry", "baixar", "limpar", "remover")


async def _comando_nome_async(links: list[str]) -> int:
    """``[ DEEZER · ÁLBUM ] Artista — Título`` por link, texto puro.

    Sem nome degrada p/ tipo+id com ``Sem o nome: <motivo>`` e
    código 0 (contrato da porta leve dos irmãos); link não
    reconhecido é erro de uso do item, código 1.
    """
    from deezer_dl.api.referencia import eh_link_curto, parse_referencia

    tipos = {"album": "ÁLBUM", "track": "FAIXA", "playlist": "PLAYLIST", "artist": "ARTISTA"}
    codigo = 0
    for link in links:
        alvo = link
        if eh_link_curto(link):
            # Link curto compartilhado: resolve o destino antes de
            # interpretar (buscar_nome já resolvia; o rótulo também).
            try:
                from deezer_dl.api.cliente import ClienteDeezer

                alvo = await chamar_metodo_async(ClienteDeezer(), "resolver_link_curto", link)
            except Exception as exc:
                print(f"Link não reconhecido: {link} ({exc})", file=sys.stderr)
                codigo = 1
                continue
        try:
            ref = parse_referencia(alvo)
        except Exception as exc:
            print(f"Link não reconhecido: {link} ({exc})", file=sys.stderr)
            codigo = 1
            continue
        nome = await buscar_nome_async(alvo)
        rotulo = tipos.get(ref.tipo, ref.tipo.upper() or "LINK")
        print(f"[ DEEZER · {rotulo} ] {nome or ref.track_id or ref.id}")
        if not nome and ultimo_erro():
            print(f"Sem o nome: {ultimo_erro()}")
    return codigo


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    # --dir PASTA: fila em outro lugar (ULTRA_DL_FILA_DIR do núcleo).
    if len(args) >= 2 and args[0] == "--dir":
        import os

        os.environ["ULTRA_DL_FILA_DIR"] = args[1]
        args = args[2:]
    if len(args) >= 2 and args[0] == "nome":
        links = [arg for arg in args[1:] if arg != "--atalho"]
        if links:
            return rodar_na_borda(_comando_nome_async(links))
    if args and args[0] in ACOES and args[0] != "nome":
        # Import tardio: adicionar/listar/baixar são o próprio
        # `dzdl fila` (mesma ordem global e delegação), sem duplicar
        # regra aqui; o `nome` acima continua leve sem a CLI.
        from deezer_dl.cli import main as cli_main

        acao = "adicionar" if args[0] == "add" else args[0]
        return cli_main(["fila", acao, *args[1:]])
    from deezer_dl.ui.apresentacao import linha as _linha

    print(
        _linha(
            "Uso: python3 -m deezer_dl.fila nome|adicionar|listar|baixar|retry|repetir|remover|limpar ..."
        ),
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
