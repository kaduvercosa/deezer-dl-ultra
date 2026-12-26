"""Canário do fallback público do Deezer, sem conta nem segredo.

Busca e chart pela API pública; falha avisa que sem login/fallback
quebram. Com ARL o catálogo é gateway primeiro (sem segredo no CI).
"""

from __future__ import annotations

import sys

from deezer_dl.api.cliente import ClienteDeezer
from deezer_dl.nucleo.exceptions import DeezerUltraError


def main() -> int:
    cliente = ClienteDeezer()
    try:
        achados = cliente.buscar("daft punk", "track", 1)
        chart = cliente.chart(1)
    except DeezerUltraError as exc:
        print(f"canário fallback público falhou: {exc}", file=sys.stderr)
        return 1
    if not achados or not chart:
        print("canário fallback público falhou: busca/chart vazios", file=sys.stderr)
        return 1
    print(f"canário fallback público ok: busca={achados[0].titulo!r} chart={chart[0].titulo!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
