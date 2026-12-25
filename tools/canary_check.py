"""Canário público da API do Deezer, sem conta nem segredo.

Busca e chart pela API pública oficial; falha com erro claro se a
API mudar/desligar (fim anunciado p/ 2027).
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
        print(f"canário Deezer falhou: {exc}", file=sys.stderr)
        return 1
    if not achados or not chart:
        print("canário Deezer falhou: busca/chart vazios", file=sys.stderr)
        return 1
    print(f"canário Deezer ok: busca={achados[0].titulo!r} chart={chart[0].titulo!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
