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


def test_adaptativo_sem_pipeline_comeca_no_inicial(monkeypatch, tmp_path):
    # Devin PR #64: --adaptive-workers --no-pipeline não abre no teto.
    import threading

    atual = {"n": 0, "maximo": 0}
    trava = threading.Lock()

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        with trava:
            atual["n"] += 1
            atual["maximo"] = max(atual["maximo"], atual["n"])
        await asyncio.sleep(0.05)
        with trava:
            atual["n"] -= 1
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    faixas = [Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="a1") for i in range(1, 17)]
    settings = Settings(max_workers=8, pipeline=False, adaptive_workers=True, lyrics=False, delay=0)
    asyncio.run(baixar_plano(settings, object(), PlanoLote(faixas=faixas, pasta=str(tmp_path))))
    assert atual["maximo"] <= 4  # ceil(sqrt(16)), não o teto 8


def test_throttle_429_recuperado_corta_adaptativo(monkeypatch, tmp_path):
    # Devin PR #64: 429 com retentativa bem-sucedida conta throttle.
    from deezer_dl.downloads.transferencia import ProgressoTransferencia

    avisos = []

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        kw["progresso_download"](
            ProgressoTransferencia(
                baixados=0,
                total=100,
                velocidade_bps=0,
                eta_s=0,
                tentativa=2,
                total_tentativas=4,
                estado="aguardando",
                motivo="HTTP 429",
            )
        )
        await avisar_audio_baixado()
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    faixas = [Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="a1") for i in range(1, 17)]
    settings = Settings(max_workers=8, pipeline=True, adaptive_workers=True, lyrics=False, delay=0)
    asyncio.run(
        baixar_plano(
            settings,
            object(),
            PlanoLote(faixas=faixas, pasta=str(tmp_path)),
            aviso=avisos.append,
        )
    )
    assert any("Reduzindo downloads simultâneos" in a for a in avisos)


def _faixas(n):
    return [Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="a1") for i in range(1, n + 1)]


def test_falha_recuperada_estruturada_corta_adaptativo(monkeypatch, tmp_path):
    # Devin PR #64 (item 8): 429, stall (sem_dados) e timeout
    # (sem_resposta) cortam o limite assim que a tentativa falha,
    # mesmo com a retentativa recuperando e a faixa concluindo.
    from deezer_dl.downloads.transferencia import ProgressoTransferencia

    for falha, status in (("limite", 429), ("sem_dados", None), ("sem_resposta", None)):
        avisos = []

        async def _faixa_fake(settings, cliente, faixa, pasta, _falha=falha, _status=status, **kw):
            kw["progresso_download"](
                ProgressoTransferencia(
                    baixados=0,
                    total=100,
                    velocidade_bps=0,
                    eta_s=0,
                    tentativa=2,
                    total_tentativas=4,
                    estado="aguardando",
                    motivo="nova tentativa",
                    falha=_falha,
                    status_http=_status,
                )
            )
            await avisar_audio_baixado()
            return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

        monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
        settings = Settings(max_workers=8, pipeline=True, adaptive_workers=True, lyrics=False, delay=0)
        resultados = asyncio.run(
            baixar_plano(
                settings,
                object(),
                PlanoLote(faixas=_faixas(16), pasta=str(tmp_path)),
                aviso=avisos.append,
            )
        )
        assert all(not r.erro for r in resultados), falha
        assert any("Reduzindo downloads simultâneos" in a for a in avisos), (falha, avisos)


def test_falha_definitiva_estruturada_corta_adaptativo(monkeypatch, tmp_path):
    # Devin PR #64 (item 8): falha definitiva sem_dados/limite
    # também corta -- categoria estruturada, não texto do motivo.
    from deezer_dl.downloads.transferencia import ErroTransferencia

    for categoria in ("sem_dados", "limite", "sem_resposta"):
        avisos = []

        async def _faixa_fake(settings, cliente, faixa, pasta, _categoria=categoria, **kw):
            raise ErroTransferencia(
                "download falhou; nada foi gravado nesta faixa",
                categoria=_categoria,
                tentativas=4,
            )

        monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
        settings = Settings(max_workers=8, pipeline=True, adaptive_workers=True, lyrics=False, delay=0)
        resultados = asyncio.run(
            baixar_plano(
                settings,
                object(),
                PlanoLote(faixas=_faixas(16), pasta=str(tmp_path)),
                aviso=avisos.append,
            )
        )
        assert all(r.erro for r in resultados), categoria
        assert any("Reduzindo downloads simultâneos" in a for a in avisos), (categoria, avisos)


def test_sucesso_limpo_sobe_limite_adaptativo(monkeypatch, tmp_path):
    # Item 8: sem falha nenhuma, sucessos seguidos sobem o limite
    # pela regra AIMD (inicial ceil(sqrt(16))=4 -> 5).
    avisos = []

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        await avisar_audio_baixado()
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    settings = Settings(max_workers=8, pipeline=True, adaptive_workers=True, lyrics=False, delay=0)
    asyncio.run(
        baixar_plano(
            settings,
            object(),
            PlanoLote(faixas=_faixas(16), pasta=str(tmp_path)),
            aviso=avisos.append,
        )
    )
    assert any("Aumentando downloads simultâneos: 4 -> 5" in a for a in avisos), avisos
    assert not any("Reduzindo" in a for a in avisos), avisos


def test_delay_pausa_adicional_sem_vaga_respeita_corte(monkeypatch, tmp_path):
    # Devin PR #64 (item 9): faixas aguardando o espaçamento
    # adicional do delay não seguram vaga de rede e reconfirmam o
    # limite vigente ao largar. Corte 2->1 durante a pausa: a 4ª
    # faixa só larga depois de a 3ª liberar a rede, nunca junto.
    import time

    from deezer_dl.downloads.transferencia import ProgressoTransferencia

    eventos: list[tuple[str, float]] = []

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        eventos.append((f"inicio:{faixa.id}", time.monotonic()))
        if faixa.id == "1":
            await asyncio.sleep(0.65)
        elif faixa.id == "2":
            await asyncio.sleep(0.45)
        elif faixa.id == "3":
            await asyncio.sleep(0.05)
            kw["progresso_download"](
                ProgressoTransferencia(
                    baixados=0,
                    total=100,
                    velocidade_bps=0,
                    eta_s=0,
                    tentativa=2,
                    total_tentativas=4,
                    estado="aguardando",
                    motivo="nova tentativa",
                    falha="limite",
                    status_http=429,
                )
            )
            await asyncio.sleep(0.55)
        eventos.append((f"fim-audio:{faixa.id}", time.monotonic()))
        await avisar_audio_baixado()
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    avisos = []
    settings = Settings(max_workers=4, pipeline=True, adaptive_workers=True, lyrics=False, delay=0.2)
    resultados = asyncio.run(
        baixar_plano(
            settings,
            object(),
            PlanoLote(faixas=_faixas(4), pasta=str(tmp_path)),
            aviso=avisos.append,
        )
    )
    assert all(not r.erro for r in resultados)
    assert any("Reduzindo downloads simultâneos: 2 -> 1" in a for a in avisos), avisos
    instantes = dict(eventos)
    # Espaçamento entre largadas reais respeitado.
    largadas = sorted(instantes[f"inicio:{i}"] for i in range(1, 5))
    assert all(b - a >= 0.19 for a, b in zip(largadas, largadas[1:], strict=False)), largadas
    # A 4ª esperou a vaga sob o novo limite (1), sem largar junto
    # da 3ª durante a pausa adicional.
    assert instantes["inicio:4"] >= instantes["fim-audio:3"] - 0.01, eventos


def test_recuperada_nao_conta_como_sucesso_limpo(monkeypatch, tmp_path):
    # Devin PR #72: timeout recuperado corta 4->2 e a própria faixa
    # não conta p/ subir; só o 4º sucesso limpo seguinte sobe 2->3.
    from deezer_dl.downloads.transferencia import ProgressoTransferencia

    concluidas: list[str] = []
    subidas: list[int] = []

    def _aviso(texto: str) -> None:
        if "Aumentando downloads simultâneos: 2 -> 3" in texto:
            subidas.append(len(concluidas))

    async def _faixa_fake(settings, cliente, faixa, pasta, **kw):
        if faixa.id == "1":
            kw["progresso_download"](
                ProgressoTransferencia(
                    baixados=0,
                    total=100,
                    velocidade_bps=0,
                    eta_s=0,
                    tentativa=2,
                    total_tentativas=4,
                    estado="aguardando",
                    motivo="nova tentativa",
                    falha="sem_resposta",
                )
            )
        else:
            await asyncio.sleep(0.05)
        concluidas.append(faixa.id)
        await avisar_audio_baixado()
        return ResultadoItem(faixa=faixa, caminho=str(tmp_path / f"{faixa.id}.flac"))

    monkeypatch.setattr(downloader, "baixar_faixa_async", _faixa_fake)
    settings = Settings(max_workers=8, pipeline=True, adaptive_workers=True, lyrics=False, delay=0)
    asyncio.run(
        baixar_plano(
            settings,
            object(),
            PlanoLote(faixas=_faixas(16), pasta=str(tmp_path)),
            aviso=_aviso,
        )
    )
    # Recuperada (1) + 4 limpas = 5 conclusões até subir; contando a
    # recuperada como limpa, subiria já na 4ª conclusão.
    assert subidas and subidas[0] >= 5, subidas
