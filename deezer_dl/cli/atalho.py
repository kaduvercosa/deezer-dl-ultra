"""Atalho do iOS: texto puro, telas de até 32 caracteres ordenadas.

Mesmo desenho aprovado dos irmãos: durante a execução só o banner do
iOS anda (comando nativo ``progress`` do a-Shell, só no iOS; nunca
vaza p/ o terminal), cada tela cabe em 32 caracteres com nome
``Artista — Título`` e etapa (inclusive provedor da letra), emitidas
na ordem em que aconteceram, no máximo uma por segundo. No fim sai
só o resumo total da rodada, em texto puro (sem JSON/ANSI/caixa),
independente do tipo baixado; a linha JSON interna só com
``--atalho-json`` (delegação da fila única).
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time

from ultra_core.atalho import etapa_letra, tela_etapa_escalonada

INTERVALO_S = 1.0
TITULO_MAX = 32


def ativo() -> bool:
    return os.environ.get("DEEZER_DL_ATALHO", "").strip() == "1"


class Emissor:
    """Fila ordenada de telas do banner (1/s, sem descartar etapa)."""

    def __init__(self, *, intervalo: float = INTERVALO_S, executar=None) -> None:
        self._fila: queue.Queue[str | None] = queue.Queue()
        self._intervalo = intervalo
        self._executar = executar or self._progress
        self._thread: threading.Thread | None = None
        self.telas: list[str] = []

    @staticmethod
    def _progress(tela: str) -> None:
        if sys.platform != "ios":
            return
        try:
            subprocess.run(["progress", "--title", tela], timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    def iniciar(self) -> None:
        if self._thread is not None:
            return

        def _rodar() -> None:
            ultimo = 0.0
            while True:
                tela = self._fila.get()
                if tela is None:
                    return
                espera = self._intervalo - (time.monotonic() - ultimo)
                if espera > 0:
                    time.sleep(espera)
                self.telas.append(tela)
                self._executar(tela)
                ultimo = time.monotonic()

        self._thread = threading.Thread(target=_rodar, daemon=True)
        self._thread.start()

    def tela(self, numero: int, total: int, nome: str, etapa: str) -> None:
        texto = tela_etapa_escalonada(numero, total, nome, etapa, limite=TITULO_MAX)
        self.iniciar()
        self._fila.put(texto[:TITULO_MAX])

    def etapa_letra(self, numero: int, total: int, nome: str, provedor: str, **kwargs: object) -> None:
        self.tela(numero, total, nome, etapa_letra(provedor, **kwargs))  # type: ignore[arg-type]

    def fechar(self) -> None:
        if self._thread is None:
            return
        self._fila.put(None)
        self._thread.join(timeout=10)
        self._thread = None
        if sys.platform == "ios":
            try:
                subprocess.run(["progress", "--done"], timeout=5, check=False)
            except (OSError, subprocess.SubprocessError):
                pass


EMISSOR = Emissor()

# Acumulador da rodada: o resumo final é UM só, total da fila/lote.
_CONTAGEM = {"baixadas": 0, "existentes": 0, "falhas": 0}
_ITENS: list[dict[str, str]] = []


def registrar(resultados: list) -> None:
    itens = _ITENS
    for resultado in resultados:
        nome = f"{resultado.faixa.artista} — {resultado.faixa.titulo}".strip(" —") or resultado.faixa.id
        if resultado.erro:
            _CONTAGEM["falhas"] += 1
            estado = "falha"
        elif resultado.pulada:
            _CONTAGEM["existentes"] += 1
            estado = "existente"
        else:
            _CONTAGEM["baixadas"] += 1
            estado = "baixada"
        itens.append(
            {
                "nome": nome,
                "estado": estado,
                "qualidade_real": resultado.qualidade_real,
                "aviso": getattr(resultado, "aviso", ""),
                "erro": resultado.erro,
            }
        )


def resumo_texto() -> str:
    baixadas = _CONTAGEM["baixadas"]
    existentes = _CONTAGEM["existentes"]
    falhas = _CONTAGEM["falhas"]
    total = baixadas + existentes + falhas
    linhas = [f"Deezer: {baixadas} baixada(s), {existentes} existente(s), {falhas} falha(s) de {total}."]
    itens = _ITENS
    for item in itens:
        if item["estado"] == "falha":
            linhas.append(f"Falha: {item['nome']} — {item['erro']}")
        elif item.get("aviso"):
            linhas.append(f"Aviso: {item['nome']} — {item['aviso']}")
    return "\n".join(linhas)


def resumo_json() -> str:
    return json.dumps(
        {
            "programa": "deezer",
            "baixadas": _CONTAGEM["baixadas"],
            "existentes": _CONTAGEM["existentes"],
            "falhas": _CONTAGEM["falhas"],
            "itens": _ITENS,
            "anel": {
                "feito": _CONTAGEM["baixadas"] + _CONTAGEM["existentes"],
                "total": len(_ITENS),
            },
        },
        ensure_ascii=False,
    )
