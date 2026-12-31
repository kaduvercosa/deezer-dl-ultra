"""deezer-dl-ultra: terminal para o Deezer, irmão da família ultra.

Mesma organização, comandos/modos, terminal e complexidade do
qobuz-dl-ultra, tidal-dl-ultra e amazon-music-ultra, sobre o
ultra-core. Com sessão ARL (via navegador, cookie local ou colagem) e
backend Blowfish opcional baixa faixas completas conforme o plano da
conta (FLAC/320/128); sem login, oferece catálogo público e prévia
oficial de 30s com --preview.
"""

import os as _os
import sys as _sys

if (
    "--atalho" in _sys.argv
    or "--atalho-json" in _sys.argv
    or _os.environ.get("DEEZER_DL_ATALHO", "").strip() == "1"
):  # modo Atalho do iOS: avisar o iOS já na partida, igual qobuz/tidal
    from . import _partida

    # Só comando que baixa liga: consulta/simulação com o ambiente
    # herdado não emite banner enganoso (igual irmãos).
    if _partida.comando_baixa(_sys.argv[1:]):
        _partida.ligar()

__version__ = "0.1.0"
