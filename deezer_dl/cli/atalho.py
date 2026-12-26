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
ESCALA_ANEL = 1000  # unidades finas por faixa, igual irmãos


def _base_anel() -> tuple[int, int]:
    """Base cumulativa da sessão (fila única delega com offset)."""
    bruto = os.environ.get("ULTRA_DL_FILA_ANEL", "").strip()
    try:
        feito, total = bruto.split("/", 1)
        return max(0, int(feito)), max(0, int(total))
    except (ValueError, AttributeError):
        return 0, 0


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
        self._anel_feito, self._anel_total = _base_anel()
        self._anel_base = self._anel_feito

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

    def anel(self, feito: int, total: int) -> None:
        """Anel do iOS: ``progress feito/total`` monotônico na sessão.

        Só título deixava o anel em 0% e o iOS fechava com erro
        mesmo com o arquivo baixado. Nunca manda menor que o já
        enviado (a-Shell rejeita e dá timeout).
        """
        if feito == 0 and self._anel_feito > self._anel_base:
            # Novo plano/item da fila: base avança p/ o já feito,
            # senão o total da sessão subconta os planos anteriores.
            self._anel_base = self._anel_feito
        total_unidades = self._anel_base + max(total, 1) * ESCALA_ANEL
        feito_unidades = self._anel_base + min(max(feito, 0), max(total, 1)) * ESCALA_ANEL
        if feito_unidades < self._anel_feito:
            feito_unidades = self._anel_feito
        if total_unidades < feito_unidades:
            total_unidades = feito_unidades
        self._anel_feito, self._anel_total = feito_unidades, total_unidades
        if sys.platform != "ios":
            return
        try:
            subprocess.run(
                ["progress", f"{feito_unidades}/{total_unidades}"],
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def tela(self, numero: int, total: int, nome: str, etapa: str) -> None:
        texto = tela_etapa_escalonada(numero, total, nome, etapa, limite=TITULO_MAX)
        self.iniciar()
        # Etapa em andamento conta parcial; pronta/falha/existente
        # fecha a unidade da faixa.
        feito = numero if etapa in ("pronta", "falha", "existente") else max(numero - 1, 0)
        self.anel(feito, total)
        self._fila.put(texto[:TITULO_MAX])

    def etapa_letra(self, numero: int, total: int, nome: str, provedor: str, **kwargs: object) -> None:
        self.tela(numero, total, nome, etapa_letra(provedor, **kwargs))  # type: ignore[arg-type]

    def fechar(self) -> None:
        if self._thread is None:
            return
        self._fila.put(None)
        self._thread.join(timeout=10)
        self._thread = None
        if self._anel_total:
            # Fecha em 100% antes do --done: sem isso o iOS mostra
            # erro no fim mesmo com tudo baixado.
            self._anel_feito = self._anel_total
            if sys.platform == "ios":
                try:
                    subprocess.run(
                        ["progress", f"{self._anel_total}/{self._anel_total}"],
                        timeout=5,
                        check=False,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
        if sys.platform == "ios":
            try:
                subprocess.run(["progress", "--done"], timeout=5, check=False)
            except (OSError, subprocess.SubprocessError):
                pass


EMISSOR = Emissor()

# Acumulador da rodada: o resumo final é UM só, total da fila/lote.
_CONTAGEM = {"baixadas": 0, "existentes": 0, "falhas": 0, "completados": 0, "incompletos": 0}
_ITENS: list[dict[str, str]] = []


def registrar(resultados: list) -> None:
    itens = _ITENS
    for resultado in resultados:
        nome = f"{resultado.faixa.artista} — {resultado.faixa.titulo}".strip(" —") or resultado.faixa.id
        # Mínimo da fatia E (buffer/fila é outra fatia): existente
        # completado/incompleto/corrompido entra no resumo total com
        # nome e motivo, nunca como sucesso silencioso.
        estado_existente = getattr(resultado, "estado", "") or ""
        if resultado.erro:
            _CONTAGEM["falhas"] += 1
            estado = "falha"
        elif estado_existente in ("existente incompleto", "existente corrompido"):
            _CONTAGEM["incompletos"] += 1
            estado = estado_existente
        elif resultado.pulada:
            _CONTAGEM["existentes"] += 1
            estado = estado_existente or "existente"
        else:
            _CONTAGEM["baixadas"] += 1
            estado = estado_existente or "baixada"
        if estado_existente == "existente completado" and not resultado.erro:
            _CONTAGEM["completados"] += 1
        itens.append(
            {
                "nome": nome,
                "estado": estado,
                "qualidade_real": resultado.qualidade_real,
                "aviso": getattr(resultado, "aviso", ""),
                "erro": resultado.erro,
                "detalhe_estado": getattr(resultado, "detalhe_estado", ""),
            }
        )


def resumo_texto() -> str:
    baixadas = _CONTAGEM["baixadas"]
    existentes = _CONTAGEM["existentes"]
    falhas = _CONTAGEM["falhas"]
    completados = _CONTAGEM.get("completados", 0)
    incompletos = _CONTAGEM.get("incompletos", 0)
    total = baixadas + existentes + incompletos + falhas
    linha = f"Deezer: {baixadas} baixada(s), {existentes} existente(s)"
    if completados:
        linha += f", {completados} completado(s)"
    if incompletos:
        linha += f", {incompletos} incompleto(s)"
    linha += f", {falhas} falha(s) de {total}."
    linhas = [linha]
    rotulos = {
        "existente completado": "Completado",
        "existente incompleto": "Incompleto",
        "existente corrompido": "Corrompido",
    }
    for item in _ITENS:
        if item["estado"] == "falha":
            linhas.append(f"Falha: {item['nome']} — {item['erro']}")
        elif item["estado"] in rotulos and item.get("detalhe_estado"):
            linhas.append(f"{rotulos[item['estado']]}: {item['nome']} — {item['detalhe_estado']}")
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
            "completados": _CONTAGEM.get("completados", 0),
            "incompletos": _CONTAGEM.get("incompletos", 0),
            "itens": _ITENS,
            "anel": {
                "feito": EMISSOR._anel_feito,
                "total": EMISSOR._anel_total,
            },
        },
        ensure_ascii=False,
    )
