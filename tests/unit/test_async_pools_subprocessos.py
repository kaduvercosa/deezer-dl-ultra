"""Infra async compartilhada: pools por categoria, grupo e subprocesso.

Sem rede: clientes falsos, processos locais curtos e arquivos em
tmp. Os pools são globais do processo -- cada teste libera o que
bloqueia, para não envenenar os seguintes (ordem aleatória).
"""

from __future__ import annotations

import asyncio
import builtins
import contextvars
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from deezer_dl import automacao
from deezer_dl.biblioteca import catalogo, inspect_detalhe
from deezer_dl.biblioteca.local import _paralelo
from deezer_dl.cli.atalho import Emissor
from deezer_dl.cli.login import abrir_login_deezer_async
from deezer_dl.downloads import capa as capa_mod
from deezer_dl.downloads import verificacao
from deezer_dl.nucleo import executores
from deezer_dl.nucleo.executores import (
    GrupoDeErros,
    _GrupoManual,
    agrupar,
    categoria_canonica,
    esta_no_pool,
    executar_sync,
    executor,
    grupo_tarefas,
    mapear,
    rodar,
    submeter,
    tetos,
)
from deezer_dl.nucleo.processos import executar_processo, executar_processo_sync, executar_shell

pytestmark = pytest.mark.unit

_VAR = contextvars.ContextVar("teste_pool", default="padrao")


def _rodar_coro(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- pools


def test_tetos_categorias_e_apelidos():
    assert tetos() == {
        "escrita": 8,
        "disco": 4,
        "scan": 4,
        "cpu": 2,
        "letras": 3,
        "rede": 4,
    }
    assert categoria_canonica("pos") == "escrita"
    assert categoria_canonica("heavy") == "cpu"
    assert executor("pos") is executor("escrita")
    with pytest.raises(ValueError, match="executor desconhecido"):
        executor("inexistente")


def test_pool_limita_concorrencia_e_rede_e_daemon():
    executores.encerrar_pools(esperar=False)  # isola de abandonos anteriores
    trava = threading.Lock()
    estado = {"atual": 0, "maximo": 0, "daemon": set()}
    liberar = threading.Event()

    def trabalho():
        with trava:
            estado["atual"] += 1
            estado["maximo"] = max(estado["maximo"], estado["atual"])
            estado["daemon"].add(threading.current_thread().daemon)
        liberar.wait(timeout=5)
        with trava:
            estado["atual"] -= 1
        return True

    futuros = [submeter("rede", trabalho) for _ in range(10)]
    prazo = time.monotonic() + 5
    while estado["atual"] < 4 and time.monotonic() < prazo:
        time.sleep(0.01)
    assert estado["atual"] == 4  # teto da categoria, resto na fila
    liberar.set()
    assert [f.result(timeout=5) for f in futuros] == [True] * 10
    assert estado["maximo"] == 4
    assert estado["daemon"] == {True}  # abandonável: não prende a saída


def test_pool_escrita_nao_e_daemon():
    # Escrita entregue termina antes de o processo sair (irmãos).
    assert submeter("escrita", lambda: threading.current_thread().daemon).result(timeout=5) is False


def test_submit_isola_contexto_e_rodar_preserva():
    _VAR.set("de-quem-chama")
    try:
        # submit direto: contexto vazio explícito.
        assert submeter("scan", _VAR.get).result(timeout=5) == "padrao"

        def _muda_e_le():
            _VAR.set("vazou")
            return _VAR.get()

        assert submeter("scan", _muda_e_le).result(timeout=5) == "vazou"
        # Tarefa seguinte no mesmo fio não herda o vazamento.
        assert submeter("scan", _VAR.get).result(timeout=5) == "padrao"

        async def _via_rodar():
            _VAR.set("contexto-do-laco")
            return await rodar("scan", _VAR.get)

        assert _rodar_coro(_via_rodar()) == "contexto-do-laco"
        # E o contexto de quem chamou não foi alterado pelo fio.
        assert _VAR.get() == "de-quem-chama"
    finally:
        _VAR.set("padrao")


def test_rodar_cancelado_na_fila_nem_comeca():
    liberar = threading.Event()
    comecou = threading.Event()

    def _bloqueia():
        liberar.wait(timeout=5)

    bloqueadores = [submeter("rede", _bloqueia) for _ in range(4)]

    async def _cenario():
        tarefa = asyncio.ensure_future(rodar("rede", comecou.set))
        await asyncio.sleep(0.1)  # entra na fila atrás dos bloqueadores
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    try:
        _rodar_coro(_cenario())
    finally:
        liberar.set()
        for futuro in bloqueadores:
            futuro.result(timeout=5)
    time.sleep(0.1)
    assert not comecou.is_set()


def test_mapear_ordem_limite_e_erro():
    async def _cenario():
        assert await mapear("cpu", lambda i: i * i, range(6)) == [0, 1, 4, 9, 16, 25]
        assert await mapear("cpu", lambda i: i, []) == []

        def _falha(i):
            if i == 2:
                raise ValueError("item 2")
            return i

        with pytest.raises(ValueError, match="item 2"):
            await mapear("cpu", _falha, range(6))

    _rodar_coro(_cenario())


def test_esta_no_pool_e_paralelo_aninhado_sequencial():
    def _dentro():
        assert esta_no_pool("scan")
        # Aninhado no mesmo pool: sequencial, sem travar a fila.
        return _paralelo([1, 2, 3], lambda i: i + 1, workers=4, categoria="scan")

    assert submeter("scan", _dentro).result(timeout=5) == [2, 3, 4]
    assert not esta_no_pool("scan")


# ---------------------------------------------------------------- grupo


def test_grupo_tarefas_sucesso_e_agrupar():
    async def _dobro(i):
        await asyncio.sleep(0.01)
        return i * 2

    async def _cenario():
        async with grupo_tarefas() as grupo:
            tarefa = grupo.create_task(_dobro(3))
        assert tarefa.result() == 6
        assert await agrupar(_dobro(1), _dobro(2)) == [2, 4]

    _rodar_coro(_cenario())


def test_grupo_tarefas_erro_cancela_as_outras():
    cancelada = []

    async def _lenta():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelada.append(True)
            raise

    async def _falha():
        await asyncio.sleep(0.05)  # lenta já entrou no sleep dela
        raise ValueError("quebrou")

    async def _cenario():
        grupo_erros = getattr(builtins, "BaseExceptionGroup", ValueError)
        with pytest.raises((ValueError, grupo_erros)):
            async with grupo_tarefas() as grupo:
                grupo.create_task(_lenta())
                grupo.create_task(_falha())
        assert cancelada

    _rodar_coro(_cenario())


def test_grupo_manual_reserva_310():
    """A reserva do 3.10 exercitada direto, mesmo rodando no 3.11+."""

    async def _ok(i):
        return i

    async def _falha(mensagem):
        raise ValueError(mensagem)

    async def _cenario():
        async with _GrupoManual() as grupo:
            tarefa = grupo.create_task(_ok(7))
        assert tarefa.result() == 7

        # Erro único propaga como ele mesmo.
        with pytest.raises(ValueError, match="sozinha"):
            async with _GrupoManual() as grupo:
                grupo.create_task(_falha("sozinha"))

        # Corpo falhando cancela as filhas e propaga o do corpo.
        cancelada = []

        async def _lenta():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelada.append(True)
                raise

        with pytest.raises(RuntimeError, match="corpo"):
            async with _GrupoManual() as grupo:
                grupo.create_task(_lenta())
                await asyncio.sleep(0.05)  # filha já entrou no sleep
                raise RuntimeError("corpo")
        assert cancelada

    _rodar_coro(_cenario())


def test_grupo_manual_varios_erros_e_cancelamento():
    async def _falha(mensagem, atraso=0):
        await asyncio.sleep(atraso)
        raise ValueError(mensagem)

    async def _cenario():
        # Duas falhas antes do cancelamento assentar: grupo de erros.
        with pytest.raises(GrupoDeErros) as info:
            async with _GrupoManual() as grupo:
                grupo.create_task(_falha("um"))
                grupo.create_task(_falha("dois"))
        assert len(info.value.exceptions) == 2

        # Cancelamento de quem espera cancela as filhas.
        cancelada = []

        async def _lenta():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelada.append(True)
                raise

        async def _espera():
            async with _GrupoManual() as grupo:
                grupo.create_task(_lenta())

        tarefa = asyncio.ensure_future(_espera())
        await asyncio.sleep(0.05)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        assert cancelada

    _rodar_coro(_cenario())


# ---------------------------------------------------------------- ponte sync


def test_executar_sync_sem_e_com_laco_e_contexto():
    async def _valor():
        return _VAR.get()

    _VAR.set("ponte")
    try:
        assert executar_sync(_valor) == "ponte"

        async def _dentro_do_laco():
            # Chamador async chamando API síncrona: fio próprio,
            # sem reentrar nem bloquear o laço atual.
            return executar_sync(_valor)

        assert _rodar_coro(_dentro_do_laco()) == "ponte"
    finally:
        _VAR.set("padrao")


def test_executar_sync_prazo_e_excecao():
    async def _lenta():
        await asyncio.sleep(30)

    with pytest.raises(TimeoutError, match="prazo"):
        executar_sync(_lenta, prazo_s=0.1)

    async def _falha():
        raise ValueError("original")

    with pytest.raises(ValueError, match="original"):
        executar_sync(_falha)


# ---------------------------------------------------------------- subprocesso


def test_executar_processo_entrada_saida_e_codigo():
    async def _cenario():
        resultado = await executar_processo(
            [sys.executable, "-c", "import sys; print(sys.stdin.read().strip().upper()); sys.exit(3)"],
            entrada=b"oi\n",
            prazo_s=10,
        )
        assert resultado.returncode == 3
        assert resultado.texto_stdout().strip() == "OI"

    _rodar_coro(_cenario())
    sincrono = executar_processo_sync([sys.executable, "-c", "print('sync')"], prazo_s=10)
    assert sincrono.texto_stdout().strip() == "sync"


def test_executar_shell_e_erros_de_criacao():
    async def _cenario():
        resultado = await executar_shell("printf shell-ok", prazo_s=10)
        assert resultado.texto_stdout() == "shell-ok"
        with pytest.raises(OSError):
            await executar_processo(["/nao/existe/dzdl-teste"], prazo_s=5)
        with pytest.raises(ValueError, match="argv vazio"):
            await executar_processo([], prazo_s=5)

    _rodar_coro(_cenario())


def test_executar_processo_prazo_mata_e_nao_espera():
    async def _cenario():
        inicio = time.monotonic()
        with pytest.raises(TimeoutError, match="prazo"):
            await executar_processo([sys.executable, "-c", "import time; time.sleep(30)"], prazo_s=0.2)
        assert time.monotonic() - inicio < 5

    _rodar_coro(_cenario())


def test_executar_processo_cancelamento_mata_o_filho(tmp_path, monkeypatch):
    pid_arquivo = tmp_path / "pid.txt"
    script = (
        "import os, time, pathlib; "
        f"pathlib.Path({str(pid_arquivo)!r}).write_text(str(os.getpid())); "
        "time.sleep(30)"
    )
    processos = []
    criar_processo_original = asyncio.create_subprocess_exec

    async def capturar_processo(*args, **kwargs):
        processo = await criar_processo_original(*args, **kwargs)
        processos.append(processo)
        return processo

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capturar_processo)

    async def _cenario():
        tarefa = asyncio.ensure_future(executar_processo([sys.executable, "-c", script], prazo_s=30))
        for _ in range(100):
            if pid_arquivo.exists():
                break
            await asyncio.sleep(0.05)
        pid = int(pid_arquivo.read_text())
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa
        return pid

    pid = _rodar_coro(_cenario())
    # O handle do subprocesso é a prova portátil: os.kill(pid, 0) não tem
    # semântica de "existe?" consistente entre POSIX e Windows.
    assert len(processos) == 1 and processos[0].pid == pid
    assert processos[0].returncode is not None


# ---------------------------------------------------------------- biblioteca


def test_paralelo_ordem_limite_e_erro_assenta_o_lote():
    trava = threading.Lock()
    estado = {"atual": 0, "maximo": 0, "feitos": []}

    def trabalho(i):
        with trava:
            estado["atual"] += 1
            estado["maximo"] = max(estado["maximo"], estado["atual"])
        time.sleep(0.02)
        with trava:
            estado["atual"] -= 1
            estado["feitos"].append(i)
        return i * 10

    assert _paralelo(list(range(8)), trabalho, workers=2, categoria="scan") == [i * 10 for i in range(8)]
    assert estado["maximo"] <= 2  # workers pedido manda na janela

    feitos = []

    def _com_erro(i):
        feitos.append(i)
        if i == 1:
            raise ValueError("item 1")
        return i

    with pytest.raises(ValueError, match="item 1"):
        _paralelo([0, 1, 2, 3], _com_erro, workers=4, categoria="scan")
    assert sorted(feitos) == [0, 1, 2, 3]  # lote assentou antes do erro


def test_paralelo_workers_um_e_sequencial_no_mesmo_fio():
    fio_principal = threading.get_ident()
    fios = _paralelo([1, 2], lambda _i: threading.get_ident(), workers=1)
    assert fios == [fio_principal, fio_principal]


# ---------------------------------------------------------------- automação async


class _ClienteAsyncFalso:
    def __init__(self):
        self.chamadas = []
        self.fechado = False

    async def post(self, url, **kw):
        self.chamadas.append(("post", url, kw))
        return SimpleNamespace(status_code=200, json=lambda: {})

    async def get(self, url, **kw):
        self.chamadas.append(("get", url, kw))
        return SimpleNamespace(status_code=200, json=lambda: {"subsonic-response": {"status": "ok"}})

    async def aclose(self):
        self.fechado = True


def test_automacao_webhook_ntfy_rescan_async():
    cliente = _ClienteAsyncFalso()
    ev = {"evento": "sessao_concluida", "lancamentos": 1, "faixas_novas": 2}

    async def _cenario():
        assert await automacao.enviar_webhook_async(cliente, "https://exemplo.test/hook", ev, "chave")
        assert await automacao.enviar_ntfy_async(cliente, "meu-topico", ev)
        cfg = automacao.ConfigHooks(
            rescan=("subsonic", "plex", "jellyfin"),
            subsonic_url="https://navi.test",
            subsonic_user="edu",
            subsonic_password="x",
            plex_url="https://plex.test",
            plex_token="t",
            plex_section="3,4",
            jellyfin_url="https://jelly.test",
            jellyfin_api_key="k",
        )
        resultados = await automacao.reescanear_async(cliente, cfg)
        assert all(deu for deu, _detalhe in resultados.values())
        assert list(resultados) == ["subsonic", "plex", "jellyfin"]

    _rodar_coro(_cenario())
    webhook = next(kw for _m, url, kw in cliente.chamadas if "exemplo" in url)
    assert webhook["headers"]["X-Deezer-DL-Signature"].startswith("sha256=")
    # Plex: as duas seções foram pedidas.
    assert sum(1 for _m, url, _kw in cliente.chamadas if "/library/sections/" in url) == 2


def test_automacao_comando_async_env_stdin_e_prazo(tmp_path):
    avisos = []
    ev = {"evento": "lancamento_concluido", "titulo": "Álbum", "pasta": str(tmp_path)}
    comando = (
        f'"{sys.executable}" -c "import os,sys; '
        "dados=sys.stdin.read(); "
        "print(os.environ['DEEZER_DL_TITULO'], 'lancamento' in dados)\""
    )

    async def _cenario():
        assert await automacao.executar_comando_async(comando, ev, timeout=10, avisar=avisos.append)
        lento = f'"{sys.executable}" -c "import time; time.sleep(30)"'
        assert not await automacao.executar_comando_async(lento, ev, timeout=0.2, avisar=avisos.append)

    _rodar_coro(_cenario())
    assert any("passou de" in aviso for aviso in avisos)


def test_automacao_sessao_async_registra_finaliza_e_fecha():
    cliente = _ClienteAsyncFalso()
    cfg = automacao.ConfigHooks(
        webhook_url="https://exemplo.test/hook",
        ntfy="topico",
        rescan=("jellyfin",),
        jellyfin_url="https://jelly.test",
        jellyfin_api_key="k",
    )
    sessao = automacao.Sessao(cfg, cliente_factory_async=lambda timeout: cliente)
    avisos = []
    sessao.avisar = lambda mensagem, info=False: avisos.append(mensagem)

    async def _cenario():
        await sessao.registrar_lancamento_async(
            {
                "evento": "lancamento_concluido",
                "completo": True,
                "faixas_novas": 1,
                "resumo": {"total": 1, "concluidas": 1, "falhas": 0},
            }
        )
        ev = await sessao.finalizar_async(True)
        assert ev and ev["faixas_novas"] == 1
        assert await sessao.finalizar_async(True) is None  # uma vez só

    _rodar_coro(_cenario())
    urls = [url for _m, url, _kw in cliente.chamadas]
    assert urls.count("https://exemplo.test/hook") == 2  # lançamento + sessão
    assert any(url.endswith("/Library/Refresh") for url in urls)
    assert cliente.fechado


# ---------------------------------------------------------------- capa / catálogo


def test_capa_bytes_no_pool_com_prazo_e_abandono():
    class _ClienteLento:
        def baixar_capa(self, url, cancelar=None):
            time.sleep(2)
            return b"tarde"

    cancelar = threading.Event()
    inicio = time.monotonic()
    with pytest.raises(TimeoutError, match="capa"):
        capa_mod._baixar_capa_com_prazo(_ClienteLento(), "https://x/capa.jpg", cancelar, 0.1)
    assert time.monotonic() - inicio < 1
    assert cancelar.is_set()  # sinaliza antes de abandonar

    class _ClienteRapido:
        def baixar_capa(self, url):
            return b"bytes"

    assert capa_mod._baixar_capa_com_prazo(_ClienteRapido(), "https://x/c.jpg", None, 5) == b"bytes"


def test_catalogo_relatorio_async_e_ponte_dentro_do_laco(tmp_path):
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    pasta = tmp_path / "Artista - Album"
    pasta.mkdir()
    faixa = Faixa(id="1", titulo="Um", artista="Artista", album="Album", album_id="9", numero=1)
    plano = PlanoLote(faixas=[faixa], pasta=str(pasta))
    resultado = ResultadoItem(faixa=faixa, caminho=str(pasta / "01. Um.mp3"), posicao_lote=1)
    settings = Settings(directory=str(tmp_path))

    async def _cenario():
        aviso = await catalogo.gravar_relatorios_download_async(settings, plano, [resultado], titulo="Album")
        assert aviso == ""
        # Ponte síncrona chamada de dentro do laço também funciona.
        assert catalogo.gravar_relatorios_download(settings, plano, [resultado], titulo="Album") == ""

    _rodar_coro(_cenario())
    assert (pasta / ".report.json").is_file()
    assert (pasta / "report.html").is_file()


# ---------------------------------------------------------------- inspect/ffprobe


def test_ffprobe_e_decode_async_com_ffmpeg_real(tmp_path):
    if not verificacao.descobrir_ffmpeg(None).ffmpeg:
        pytest.skip("sem ffmpeg neste ambiente")
    wav = tmp_path / "tom.wav"
    # WAV PCM mínimo gerado pelo próprio ffmpeg do ambiente.
    sincrono = executar_processo_sync(
        [
            verificacao.descobrir_ffmpeg(None).ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-ar",
            "44100",
            str(wav),
        ],
        prazo_s=30,
    )
    assert sincrono.returncode == 0

    async def _cenario():
        dados, motivo = await verificacao.sondar_ffprobe_async(str(wav))
        assert motivo == "" and dados and dados["taxa_hz"] == 44100
        ok, _motivo = await verificacao.decodificar_audio_async(str(wav))
        assert ok is True
        ok2, _motivo2 = await verificacao.verificar_audio_async(str(wav))
        assert ok2 is True
        integridade = await inspect_detalhe.integridade_volume_async(str(wav))
        assert integridade["ok"] is True
        espectro = await inspect_detalhe.espectro_detalhado_async(
            str(wav),
            {"sample_rate": 44100, "duracao": 1.0, "formato": "wav"},
        )
        assert espectro["disponivel"] is True

    _rodar_coro(_cenario())


def test_inspect_async_sem_ffmpeg_degrada(monkeypatch, tmp_path):
    arquivo = tmp_path / "x.flac"
    arquivo.write_bytes(b"lixo")
    monkeypatch.setattr(
        verificacao,
        "descobrir_ffmpeg",
        lambda _loc=None: SimpleNamespace(ffmpeg="", ffprobe="", motivo="sem ffmpeg"),
    )
    monkeypatch.setattr(
        "ultra_core.ffmpeg.descobrir_ffmpeg",
        lambda _loc=None: SimpleNamespace(ffmpeg="", ffprobe="", motivo="sem ffmpeg"),
    )

    async def _cenario():
        dados, motivo = await verificacao.sondar_ffprobe_async(str(arquivo))
        assert dados is None and "sem ffmpeg" in motivo
        integridade = await inspect_detalhe.integridade_volume_async(str(arquivo))
        assert integridade["disponivel"] is False
        espectro = await inspect_detalhe.espectro_detalhado_async(
            str(arquivo), {"sample_rate": 44100, "duracao": 1.0, "formato": "flac"}
        )
        assert espectro["disponivel"] is False

    _rodar_coro(_cenario())


# ---------------------------------------------------------------- pontuais


def test_atalho_progress_async_fora_do_ios_e_noop():
    # Fora do iOS não chama progress nenhum; no aparelho, o mesmo
    # subprocess.run interceptado roda no pool (ver atalho.py).
    async def _cenario():
        await Emissor.executar_progress_async(["--title", "teste"])

    _rodar_coro(_cenario())


def test_login_abrir_async_usa_pool(monkeypatch):
    import deezer_dl.cli.login as login_mod

    monkeypatch.setattr(login_mod, "abrir_login_deezer", lambda: True)
    assert _rodar_coro(abrir_login_deezer_async()) is True


def test_oauth_trocar_codigo_async():
    import httpx

    from deezer_dl.api import oauth

    def _manipulador(pedido):
        assert "secret=" in str(pedido.url)
        return httpx.Response(200, json={"access_token": "tok-async"})

    async def _cenario():
        token = await oauth.trocar_codigo_async(
            "app", "segredo", "codigo", transporte=httpx.MockTransport(_manipulador)
        )
        assert token == "tok-async"

    _rodar_coro(_cenario())


def test_executores_encerrar_e_recriar():
    assert submeter("disco", lambda: 1).result(timeout=5) == 1
    executores.encerrar_pools(esperar=True)
    # Próximo uso recria os pools, sem estado quebrado.
    assert submeter("disco", lambda: 2).result(timeout=5) == 2
    assert _rodar_coro(rodar("rede", lambda: 3)) == 3


def test_abandonar_repos_a_capacidade_do_pool_rede():
    """Pendurada abandonada não consome o pool pelo resto do processo."""
    executores.encerrar_pools(esperar=False)  # isola de abandonos anteriores
    liberar = threading.Event()
    comecaram = []
    trava = threading.Lock()

    def _pendura():
        with trava:
            comecaram.append(1)
        liberar.wait(timeout=10)
        return "tarde"

    futuros = [submeter("rede", _pendura) for _ in range(4)]
    prazo = time.monotonic() + 5
    while len(comecaram) < 4 and time.monotonic() < prazo:
        time.sleep(0.01)
    assert len(comecaram) == 4
    try:
        for futuro in futuros:
            assert executores.abandonar("rede", futuro)
        # Capacidade reposta: trabalho novo roda mesmo com as
        # quatro penduradas ainda vivas nos fios aposentados.
        assert submeter("rede", lambda: "novo").result(timeout=5) == "novo"
    finally:
        liberar.set()
        for futuro in futuros:
            futuro.result(timeout=5)
