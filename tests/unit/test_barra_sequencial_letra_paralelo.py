"""Foto 2026-12-26: sequencial básico e paralelo mudo na letra.

Sequencial ganha a barra tqdm do qobuz (⬇️, %, bytes, tempo,
postfix de stall/retry, ``leave=False``); paralelo não fica mudo
após "Buscando letra": quem espera o fio da letra ticka o vigia de
demora, então a linha viva aparece aos 5s e some no fim.
"""

from __future__ import annotations

import threading
import time

from deezer_dl.cli import _BarraSequencial
from deezer_dl.downloads.transferencia import ProgressoTransferencia
from deezer_dl.letras import servico


class _BarraFalsa:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.total = kwargs.get("total", 0)
        self.n = 0
        self.postfix = None
        self.fechada = False
        self.atualizacoes = []

    def update(self, delta):
        self.n += delta
        self.atualizacoes.append(delta)

    def set_postfix_str(self, texto, refresh=True):
        self.postfix = texto

    def refresh(self):
        pass

    def close(self):
        self.fechada = True


def _prog(baixados, total=100, estado="baixando", **kw):
    return ProgressoTransferencia(
        baixados=baixados,
        total=total,
        velocidade_bps=1024,
        eta_s=5,
        tentativa=kw.get("tentativa", 1),
        total_tentativas=kw.get("total_tentativas", 4),
        estado=estado,
        motivo=kw.get("motivo", ""),
    )


def test_barra_sequencial_desenho_qobuz_e_fechamento():
    criadas = []

    def fabrica(**kwargs):
        barra = _BarraFalsa(**kwargs)
        criadas.append(barra)
        return barra

    barra = _BarraSequencial(fabrica=fabrica)
    barra.atualizar(0, _prog(40))
    barra.atualizar(0, _prog(100))
    barra.atualizar(0, _prog(100, estado="concluido"))
    assert len(criadas) == 1
    falsa = criadas[0]
    assert falsa.kwargs["desc"] == "  ⬇️"
    assert falsa.kwargs["unit"] == "iB" and falsa.kwargs["unit_divisor"] == 1024
    assert "{percentage:3.0f}%|{bar}|" in falsa.kwargs["bar_format"]
    assert falsa.kwargs["leave"] is False and falsa.kwargs["dynamic_ncols"] is True
    assert falsa.total == 100 and falsa.n == 100 and falsa.fechada
    assert not barra.ativa


def test_barra_sequencial_postfix_stall_retry_e_sem_dados():
    criadas = []
    barra = _BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.atualizar(0, _prog(10))
    barra.atualizar(0, _prog(10, estado="aguardando", motivo="HTTP 429", tentativa=2))
    assert criadas[0].postfix == "HTTP 429 · tentativa 2/4"
    barra._ultimo_byte = time.monotonic() - 7
    barra.vigiar_sem_dados()
    assert criadas[0].postfix == "sem dados há 7s"
    barra.fechar()
    assert criadas[0].fechada


def test_barra_sequencial_troca_de_faixa_fecha_anterior():
    criadas = []
    barra = _BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.atualizar(0, _prog(50))
    barra.atualizar(1, _prog(10))
    assert len(criadas) == 2 and criadas[0].fechada and not criadas[1].fechada
    barra.fechar()


def test_aguardar_fio_ticka_vigia(monkeypatch):
    ticks = []

    class _Vigia:
        def tick(self):
            ticks.append(1)

    monkeypatch.setattr(servico, "vigia_padrao", lambda: _Vigia())
    fio = threading.Thread(target=time.sleep, args=(1.2,), daemon=True)
    fio.start()
    servico._aguardar_fio(fio, 5)
    assert not fio.is_alive()
    assert len(ticks) >= 2  # redesenha durante a espera, não só no fim


def test_aguardar_fio_respeita_teto(monkeypatch):
    monkeypatch.setattr(servico, "vigia_padrao", lambda: type("V", (), {"tick": lambda self: None})())
    fio = threading.Thread(target=time.sleep, args=(5,), daemon=True)
    fio.start()
    inicio = time.monotonic()
    servico._aguardar_fio(fio, 0.3)
    assert time.monotonic() - inicio < 1.5
    assert fio.is_alive()  # teto vence: segue sem esperar o tardio
