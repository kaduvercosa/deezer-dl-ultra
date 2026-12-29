"""Pipeline rede/pós + adaptativo AIMD + diário (paridade qobuz).

Eduardo 2026-12-29: pós-processamento (tags/capa/letra/organizar)
não segura a vaga de rede da próxima faixa; adaptativo reage a
stall/429 sem espera muda; diário de erros do ultra-core #100
adotado com shim p/ núcleo antigo.
"""

from __future__ import annotations

import asyncio

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, baixar_plano
from deezer_dl.downloads.pipeline import AdaptiveLimiter, avisar_audio_baixado
from deezer_dl.nucleo import diario as diario_mod


def test_proxima_transferencia_comeca_enquanto_pos_roda(monkeypatch, tmp_path):
    # 2 workers de rede, 4 faixas: pós lento da 1ª não pode segurar
    # a largada da 3ª (vaga de rede liberada ao fim do áudio).
    eventos: list[str] = []

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        eventos.append(f"rede-inicio:{faixa.id}")
        await asyncio.sleep(0.01)
        await avisar_audio_baixado()  # fim do áudio -> pós
        eventos.append(f"pos-inicio:{faixa.id}")
        await asyncio.sleep(0.2)  # tags/capa/letra lentos
        eventos.append(f"pos-fim:{faixa.id}")
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    faixas = [Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="a1") for i in range(1, 5)]
    settings = Settings(max_workers=2, pipeline=True, lyrics=False, delay=0)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    resultados = asyncio.run(baixar_plano(settings, object(), plano))
    assert [r.faixa.id for r in resultados] == ["1", "2", "3", "4"]
    # A 3ª transferência começa antes do pós da 1ª terminar.
    assert eventos.index("rede-inicio:3") < eventos.index("pos-fim:1")
    assert eventos.index("rede-inicio:4") < eventos.index("pos-fim:2")


def test_adaptativo_aimd_sobe_e_corta_com_aviso():
    mudancas = []
    limiter = AdaptiveLimiter(
        8,
        initial_limit=2,
        grow_after=2,
        cooldown=0,
        on_change=lambda a, n, m: mudancas.append((a, n, m)),
    )
    limiter.on_success()
    limiter.on_success()
    assert limiter.limit == 3  # rede estável: +1
    limiter.on_throttle("limite do servidor ou rede instável")
    assert limiter.limit == 1  # throttle: metade
    assert mudancas[0][:2] == (2, 3) and mudancas[1][:2] == (3, 1)


def test_diario_shim_registra_e_decide(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRA_DIARIO_ERROS", str(tmp_path / "diario.json"))
    diario_mod.reiniciar()
    d = diario_mod.diario()
    chave = diario_mod.chave("album1", "Álbum")
    assert not d.decisao("capa", "apple", chave).pular
    d.registrar_falha("capa", "apple", chave, tipo="timeout", motivo="sem resposta")
    d.registrar_falha("capa", "apple", chave, tipo="timeout", motivo="sem resposta")
    # Núcleo novo: falha repetida pula no backoff. Núcleo antigo
    # (shim nulo): nunca pula, mas também nunca quebra.
    decisao = d.decisao("capa", "apple", chave)
    assert decisao.pular or type(d).__name__ == "_DiarioNulo"
    d.registrar_sucesso("capa", "apple", chave)
    assert not d.decisao("capa", "apple", chave).pular
    diario_mod.reiniciar()
