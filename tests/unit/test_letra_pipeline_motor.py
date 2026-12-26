"""Pipeline de letra igual qobuz/tidal: pré-busca junto do áudio,
motor único do lote, prazo total compatível e métricas do Arquivo.

Offline: cliente/motor falsos, sem rede.
"""

from __future__ import annotations

import asyncio
import os
import time

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, baixar_plano
from deezer_dl.letras import servico
from tests.unit.test_modos import MP3


def _faixas(total=2):
    return [
        Faixa(
            id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="9", numero=i, duracao_segundos=200
        )
        for i in range(1, total + 1)
    ]


def test_prefetch_sobreposto_e_motor_unico_no_sequencial(tmp_path, monkeypatch):
    """Sequencial 1 worker: pré-busca das faixas larga com o plano
    (junto do áudio), entrega usa a captura e o mesmo motor."""
    import deezer_dl.downloads.downloader as downloader

    ordem: list[str] = []
    motores_criados: list[object] = []
    motores_entrega: list[object] = []
    capturas_entrega: list[object] = []

    def criar_motor_fake(settings):
        motor = object()
        motores_criados.append(motor)
        return motor, None

    def prebuscar_fake(settings, faixa, *, engine, etapa=None, tempo_maximo=None):
        ordem.append(f"prefetch:{faixa.id}")
        assert tempo_maximo and tempo_maximo <= servico.TEMPO_MAXIMO_LETRA_S
        return {"tipo": "entrega", "faixa": faixa.id}

    def letra_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        ordem.append(f"letra:{faixa.id}")
        motores_entrega.append(kw.get("engine"))
        capturas_entrega.append(kw.get("prefetch"))
        return "LRCLIB · sincronizada"

    monkeypatch.setattr(servico, "criar_motor", criar_motor_fake)
    monkeypatch.setattr(servico, "prebuscar_letra", prebuscar_fake)
    monkeypatch.setattr(downloader, "_completar_letra", letra_fake)

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            ordem.append(f"audio:{faixa.id}")
            time.sleep(0.05)
            return MP3

    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=_faixas(2), pasta=str(tmp_path / "album"))
    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano))

    assert all(not r.erro for r in resultados)
    assert len(motores_criados) == 1
    assert motores_entrega == [motores_criados[0]] * 2
    assert [c["faixa"] for c in capturas_entrega] == ["1", "2"]
    # Pré-busca da faixa 2 não espera o lote inteiro: larga junto do
    # áudio (antes da entrega da faixa 1 terminar o plano).
    assert ordem.index("prefetch:2") < ordem.index("letra:2")
    assert ordem.index("prefetch:1") < ordem.index("audio:2")


def test_total_budget_e_on_provider_so_se_nucleo_aceita(tmp_path):
    """Núcleo novo: prazo total + evento de provedor; antigo: sem erro."""
    import importlib

    real = importlib.reload(servico)
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    from deezer_dl.tags import escrita

    faixa = _faixas(1)[0]
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    recebido: dict = {}
    etapas: list[str] = []

    class MotorNovo:
        def fetch_and_inject(
            self, caminho_motor, artista, titulo, album, *, total_budget=None, on_provider=None, **kw
        ):
            recebido["total_budget"] = total_budget
            recebido["network_budget"] = kw.get("network_budget")
            if on_provider is not None:
                on_provider("LRCLIB")
            escrita.gravar_valores(caminho_motor, {"LYRICS": ["[00:01.00]verso"]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(
        Settings(), faixa, caminho, engine=MotorNovo(), etapa=etapas.append, tempo_maximo=20
    )
    assert resultado["success"] is True
    assert 19 < recebido["total_budget"] <= 20
    assert recebido["network_budget"] <= 15
    assert any(e.startswith("letra:buscando:LRCLIB:") for e in etapas)

    class MotorAntigo:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            assert "total_budget" not in kw and "on_provider" not in kw
            escrita.gravar_valores(caminho_motor, {"LYRICS": ["[00:01.00]verso"]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    resultado2 = real.buscar_e_gravar(Settings(), faixa, caminho, engine=MotorAntigo(), tempo_maximo=20)
    assert resultado2["success"] is True


def test_timeout_nao_fecha_motor_compartilhado(tmp_path):
    """Teto vencido descarta o tardio sem fechar o motor do lote."""
    import importlib

    real = importlib.reload(servico)
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    from deezer_dl.tags import escrita

    faixa = _faixas(1)[0]
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    fechado: list[bool] = []

    class MotorLento:
        def fetch_and_inject(self, *args, **kw):
            time.sleep(2)
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            fechado.append(True)

    resultado = real.buscar_e_gravar(Settings(), faixa, caminho, engine=MotorLento(), tempo_maximo=0.2)
    assert resultado["success"] is False
    assert "tempo esgotado" in resultado["error"]
    assert fechado == []


def test_ramo_arquivo_com_metricas_reais(tmp_path):
    from deezer_dl.cli import _ramos_resultado

    settings = Settings(directory=str(tmp_path), lyrics=False, embed_art=False, save_cover_file=False)
    plano = PlanoLote(faixas=_faixas(1), pasta=str(tmp_path))
    resultado = ResultadoItem(
        faixa=_faixas(1)[0],
        caminho=os.path.join(str(tmp_path), "01. T1.flac"),
        qualidade_real="FLAC 16/44,1",
        tamanho_bytes=24_100_000,
        tempo_download_s=8.0,
    )
    ramos = dict(_ramos_resultado(settings, plano, resultado))
    assert ramos["Arquivo"] == "01. T1.flac · 24,1 MB · 8s · 3,0 MB/s"
    assert ramos["Qualidade"] == "FLAC 16/44,1"
