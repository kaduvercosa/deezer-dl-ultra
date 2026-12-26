"""Porta leve da fila única: nome do link Deezer p/ udl/irmãos.

Contrato do núcleo: ``buscar_nome(link) -> "Artista — Título" | None``
com prazo curto, motivo sanitizado em ``ultimo_erro()`` e nome nunca
inventado. Com sessão ARL guardada, catálogo pelo gateway primeiro;
sem login, API pública como fallback. Também responde
``python3 -m deezer_dl.fila nome LINK`` em texto puro (reserva p/
instalação em ambiente separado).
"""

from __future__ import annotations

import sys
import threading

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
    if not nome or nome.isdigit():
        _registrar_erro("o Deezer não devolveu nome para este link")
        return None
    return nome


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "nome":
        nome = buscar_nome(args[1])
        if nome:
            print(nome)
            return 0
        print(ultimo_erro() or "sem nome", file=sys.stderr)
        return 1
    print("uso: python3 -m deezer_dl.fila nome LINK", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
