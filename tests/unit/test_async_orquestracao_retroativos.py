"""Orquestração async fora do download: fronteira, grupo, mapa,
subprocesso, input e comandos retroativos sem bloquear o laço."""

import argparse
import asyncio
import builtins
import json
import sys
import threading
import time

import pytest

from deezer_dl import cli
from deezer_dl.nucleo.orquestracao import (
    ResultadoSubprocesso,
    chamar,
    executar_shell,
    executar_subprocesso,
    fronteira_comando,
    grupo_tarefas,
    mapa_em_fio,
    mapa_limitado,
    perguntar,
)


def test_fronteira_fora_e_dentro_do_laco_e_seam_sincrono():
    @fronteira_comando
    async def comando(valor):
        return valor * 2

    assert comando(21) == 42  # fora do laço: porta síncrona antiga

    async def dentro():
        aguardavel = comando(10)
        assert asyncio.iscoroutine(aguardavel)
        assert await aguardavel == 20
        # Seam síncrono (monkeypatch antigo) continua valendo.
        assert await chamar(lambda: 7) == 7
        assert await chamar(comando, 3) == 6

    asyncio.run(dentro())


def test_grupo_tarefas_falha_cancela_irmas_sem_orfa():
    canceladas = []

    async def cenario():
        async def lenta(nome):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                canceladas.append(nome)
                raise

        async def falha():
            await asyncio.sleep(0.01)
            raise ValueError("boom")

        with pytest.raises((ValueError, getattr(builtins, "ExceptionGroup", ValueError))):
            async with grupo_tarefas() as grupo:
                grupo.criar_task(lenta("a"))
                grupo.criar_task(lenta("b"))
                grupo.criar_task(falha())

    asyncio.run(cenario())
    assert sorted(canceladas) == ["a", "b"]


def test_grupo_tarefas_cancelamento_externo_sem_orfa():
    canceladas = []

    async def cenario():
        async def lenta():
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                canceladas.append(True)
                raise

        async def corpo():
            async with grupo_tarefas() as grupo:
                grupo.criar_task(lenta())
                grupo.criar_task(lenta())
                await asyncio.sleep(30)

        tarefa = asyncio.create_task(corpo())
        await asyncio.sleep(0.05)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    asyncio.run(cenario())
    assert len(canceladas) == 2


def test_mapa_limitado_ordem_limite_e_checkpoint():
    concluidos = []
    em_voo = 0
    pico = 0

    async def cenario():
        async def trabalho(item):
            nonlocal em_voo, pico
            em_voo += 1
            pico = max(pico, em_voo)
            await asyncio.sleep(0.03 - item * 0.005)  # conclui fora de ordem
            em_voo -= 1
            return item * 10

        return await mapa_limitado(range(5), trabalho, 2, ao_concluir=concluidos.append)

    assert asyncio.run(cenario()) == [0, 10, 20, 30, 40]  # ordem de entrada
    assert sorted(concluidos) == [0, 10, 20, 30, 40]  # checkpoint por item
    assert concluidos != [0, 10, 20, 30, 40]  # na ordem de conclusão
    assert pico <= 2  # limite respeitado


def test_mapa_limitado_excecao_cancela_irmas():
    canceladas = []

    async def cenario():
        async def trabalho(item):
            if item == 0:
                await asyncio.sleep(0.01)
                raise ValueError("falhou")
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                canceladas.append(item)
                raise

        with pytest.raises((ValueError, getattr(builtins, "ExceptionGroup", ValueError))):
            await mapa_limitado(range(4), trabalho, 4)

    asyncio.run(cenario())
    assert canceladas  # irmãs canceladas, nenhuma órfã


def test_mapa_em_fio_fora_da_thread_do_laco_com_checkpoint():
    fio_laco = threading.get_ident()
    fios = []
    concluidos = []

    def sincrono(item):
        fios.append(threading.get_ident())
        time.sleep(0.01)
        return item + 1

    resultado = asyncio.run(mapa_em_fio([1, 2, 3], sincrono, 2, ao_concluir=concluidos.append))
    assert resultado == [2, 3, 4]
    assert fios and all(fio != fio_laco for fio in fios)
    assert sorted(concluidos) == [2, 3, 4]


def test_perguntar_fora_do_laco_e_eof_propaga(monkeypatch):
    fio_laco = threading.get_ident()
    fios = []

    def ler(prompt):
        fios.append(threading.get_ident())
        assert prompt == "Nome? "
        return "Eduardo"

    assert asyncio.run(perguntar("Nome? ", ler=ler)) == "Eduardo"
    assert fios and fios[0] != fio_laco

    def ler_eof(_prompt):
        raise EOFError

    with pytest.raises(EOFError):
        asyncio.run(perguntar("Nome? ", ler=ler_eof))

    # Monkeypatch de builtins.input continua valendo (resolvido na chamada).
    monkeypatch.setattr("builtins.input", lambda _p="": "s")
    assert asyncio.run(perguntar("Prosseguir? [s/N]")) == "s"


def test_executar_subprocesso_captura_codigo_e_saida():
    resultado = asyncio.run(
        executar_subprocesso(
            [sys.executable, "-c", "import sys; print('oi'); print('erro', file=sys.stderr); sys.exit(3)"]
        )
    )
    assert resultado.returncode == 3
    assert resultado.stdout.decode().strip() == "oi"
    assert resultado.stderr.decode().strip() == "erro"


def test_executar_subprocesso_timeout_e_cancelamento_matam_filho():
    dorme = [sys.executable, "-c", "import time; time.sleep(30)"]
    inicio = time.monotonic()
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        asyncio.run(executar_subprocesso(dorme, timeout=0.2))
    assert time.monotonic() - inicio < 5  # filho morto, não esperou 30s

    async def cancelar():
        tarefa = asyncio.create_task(executar_subprocesso(dorme))
        await asyncio.sleep(0.2)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    inicio = time.monotonic()
    asyncio.run(cancelar())
    assert time.monotonic() - inicio < 5


def test_executar_shell_hook_recebe_json_e_ambiente(tmp_path, monkeypatch):
    from deezer_dl import automacao

    monkeypatch.setenv("DEEZER_DL_TESTE_HOOK", "valor")
    resultado = asyncio.run(
        executar_shell(
            f"{sys.executable} -c \"import os,sys; print(os.environ['DEEZER_DL_TESTE_HOOK']); print(sys.stdin.read())\"",
            entrada=b'{"evento": "teste"}',
        )
    )
    assert resultado.returncode == 0
    assert b"valor" in resultado.stdout
    assert b'{"evento": "teste"}' in resultado.stdout

    # Hook async do módulo de automação: mesmo contrato, sem bloquear.
    codigo = asyncio.run(
        automacao.executar_comando_async(
            f"{sys.executable} -c \"import os; print(os.environ['DEEZER_DL_EVENTO'])\"",
            {"evento": "concluido"},
            timeout=10,
        )
    )
    assert codigo is True


def test_login_assistente_busca_navegador_async_fora_do_laco(monkeypatch):
    from deezer_dl.cli import assistente, busca, login, navegador

    fio_laco = threading.get_ident()
    fios = {}

    def registrar(nome, retorno):
        def falso(*_args, **_kwargs):
            fios[nome] = threading.get_ident()
            return retorno

        return falso

    monkeypatch.setattr(login, "executar_login", registrar("login", 0))
    monkeypatch.setattr(assistente, "executar", registrar("assistente", 0))
    monkeypatch.setattr(busca, "perguntar_termo", registrar("busca", "amor"))
    monkeypatch.setattr(navegador, "navegar", registrar("navegador", "/tmp/x.mp3"))

    assert asyncio.run(login.executar_login_async()) == 0
    assert asyncio.run(assistente.executar_async(None)) == 0
    assert asyncio.run(busca.perguntar_termo_async("track", [])) == "amor"
    assert asyncio.run(navegador.navegar_async("/tmp")) == "/tmp/x.mp3"
    assert set(fios) == {"login", "assistente", "busca", "navegador"}
    assert all(fio != fio_laco for fio in fios.values())


def test_delegacao_fila_subprocesso_async_atalho_e_terminal(tmp_path, monkeypatch):
    caminho = tmp_path / "000001-qobuz.json"
    caminho.write_text(json.dumps({"link": "https://www.qobuz.com/album/x"}), encoding="utf-8")
    item = {
        "programa": "qobuz",
        "link": "https://www.qobuz.com/album/x",
        "nome": "A — B",
        "perfil": "",
        "flags": [],
        "caminho": str(caminho),
    }
    chamadas = []

    async def subprocesso_fake(argv, *, env=None, capturar=True, **_kwargs):
        chamadas.append((list(argv), dict(env or {}), capturar))
        return ResultadoSubprocesso(returncode=0, stdout=b"{}", stderr=b"")

    monkeypatch.setattr(cli, "executar_subprocesso", subprocesso_fake)
    monkeypatch.setattr("shutil.which", lambda nome: f"/usr/bin/{nome}")
    args = argparse.Namespace(tag_only=False, no_sentinel=False)

    # Terminal: herda as telas do dono (capturar=False), item some.
    assert cli._delegar_item_fila(args, dict(item), indice=1, total=2, atalho=False) == 0
    argv, ambiente, capturar = chamadas[-1]
    assert argv[1:3] == ["dl", "https://www.qobuz.com/album/x"]
    assert ambiente["ULTRA_DL_FILA_POSICAO"] == "1/2"
    assert capturar is False
    assert not caminho.exists()

    # Atalho: captura p/ o resumo único e pede o JSON interno.
    caminho.write_text("{}", encoding="utf-8")
    assert cli._delegar_item_fila(args, dict(item), indice=2, total=2, atalho=True) == 0
    argv, ambiente, capturar = chamadas[-1]
    assert "--atalho" in argv and "--atalho-json" in argv
    assert ambiente["ULTRA_DL_FILA_POSICAO"] == "2/2"
    assert capturar is True


def _mp3(caminho, titulo="Faixa", artista="Artista", deezer_id="1"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import ID3, TALB, TIT2, TPE1, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text=artista))
    tags.add(TALB(encoding=3, text="Álbum"))
    if deezer_id:
        tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    tags.save(str(caminho))


def test_retroativos_async_json_e_corpo_fora_do_laco(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("DEEZER_DL_PERFIL", raising=False)
    monkeypatch.delenv("DEEZER_DL_PROFILE", raising=False)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    _mp3(raiz / "02. Outra.mp3", titulo="Outra", deezer_id="2")

    # Comandos retroativos pela borda única (main -> corrotina).
    assert cli.main(["scan", str(raiz), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)
    assert cli.main(["duplicates", str(raiz), "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["organize", str(raiz), "--dry-run", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["inspect", str(raiz), "--auditar", "--sem-espectro", "--json"]) == 0
    capsys.readouterr()

    # Dentro do laço, _cmd_local é aguardável e o corpo (scan/tags)
    # roda fora da thread do laço, preservando ordem/resumo.
    fio_laco = threading.get_ident()
    fios_corpo = []
    corpo_original = cli._cmd_local_corpo

    def corpo_registrado(args):
        fios_corpo.append(threading.get_ident())
        return corpo_original(args)

    monkeypatch.setattr(cli, "_cmd_local_corpo", corpo_registrado)

    async def dentro():
        args = cli._parser().parse_args(["scan", str(raiz), "--json"])
        aguardavel = cli._cmd_local(args)
        assert asyncio.iscoroutine(aguardavel)
        return await aguardavel

    assert asyncio.run(dentro()) == 0
    capsys.readouterr()
    assert fios_corpo and fios_corpo[0] != fio_laco


def test_comandos_principais_entram_por_corrotina():
    # Fronteira dual em todos os comandos principais: dentro do laço
    # devolvem corrotina (nada de asyncio.run aninhado/bloqueio).
    comandos = [
        cli._cmd_dl,
        cli._cmd_search,
        cli._cmd_lucky,
        cli._cmd_retry,
        cli._cmd_login,
        cli._cmd_auth,
        cli._cmd_config,
        cli._cmd_doctor,
        cli._cmd_fila,
        cli._cmd_favoritos,
        cli._cmd_sync_playlist,
        cli._cmd_watch,
        cli._cmd_import_playlist,
        cli._cmd_export_playlist,
        cli._cmd_hooks,
        cli._cmd_update,
        cli._cmd_local,
        cli._main_interno,
    ]
    for comando in comandos:
        assert hasattr(comando, "__async_original__"), comando.__name__
