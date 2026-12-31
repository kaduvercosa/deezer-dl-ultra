"""Atalho sem timeout: partida, heartbeat e `progress` da thread do laço.

Regressão da foto de 2026-12-31 (banner em 0% "0 of 1", timeout do
Execute Long Command, nenhum passo): o deezer não tinha a partida dos
irmãos (nenhum `progress` antes do plano existir) e o emissor chamava
`subprocess.run(["progress", ...])` de uma thread separada, que o
ios_system do a-Shell não registra -- o banner nunca andava. Qobuz e
tidal avisam já na importação e emitem do laço, via `os.system`.
"""

import asyncio
import os
import subprocess
import sys
import threading

from deezer_dl import _partida
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli.atalho import Emissor


def test_partida_avisa_ja_no_primeiro_progress(monkeypatch):
    comandos = []
    _partida.reiniciar()
    monkeypatch.delenv("ULTRA_DL_FILA_SESSAO", raising=False)
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    assert comandos[0].startswith("progress --title 'Deezer · carregando · ")
    assert comandos[1] == "progress 1/7"
    titulo = comandos[0].split("'", 2)[1]
    assert len(titulo) <= 32
    _partida.fase("indexando a biblioteca")
    assert comandos[-1] == "progress 5/7"
    assert all(len(c.split("'", 2)[1]) <= 32 for c in comandos if "--title" in c)
    _partida.parar()
    assert not _partida.ligado()
    _partida.reiniciar()


def test_partida_delegada_continua_do_anel_da_rodada(monkeypatch):
    comandos = []
    _partida.reiniciar()
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "2/3")
    monkeypatch.setenv("ULTRA_DL_FILA_ANEL", "20000/30000")
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    # Nunca zera: o a-Shell guarda o maior `done` e rejeitaria menor.
    assert comandos[-1] == "progress 20001/30007"
    _partida.reiniciar()


def test_partida_sem_progress_desiste_sem_barulho():
    _partida.reiniciar()
    assert _partida.ligar(executar=lambda c: 127)
    assert not _partida.ligado()
    _partida.reiniciar()


def test_import_com_atalho_liga_partida_antes_da_cli(tmp_path):
    # Processo novo, iOS simulado como o a-Shell `darwin` real
    # (HOME no container; `sys.platform='ios'` quebra no Python
    # 3.13+ fora do iOS ao importar `uuid`): importar com --atalho já
    # manda o primeiro `progress`, antes de qualquer módulo pesado.
    registro = tmp_path / "progress.txt"
    codigo = (
        "import os, sys\n"
        "sys.platform = 'darwin'\n"
        "def _sistema(c):\n"
        f"    open({str(registro)!r}, 'a', encoding='utf-8').write(c + chr(10))\n"
        "    return 0\n"
        "os.system = _sistema\n"
        "sys.argv = ['dzdl', 'dl', '--atalho', 'https://www.deezer.com/track/1']\n"
        "import deezer_dl\n"
        "assert 'deezer_dl.cli' not in sys.modules\n"
    )
    casa = str(tmp_path / "Containers" / "Data" / "Application" / "ABC-123")
    ambiente = {**os.environ, "HOME": casa, "USERPROFILE": casa}
    ambiente.pop("ULTRA_DL_FILA_PROGRESSO", None)
    ambiente.pop("DEEZER_DL_ATALHO", None)
    resultado = subprocess.run(
        [sys.executable, "-c", codigo],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=ambiente,
    )
    assert resultado.returncode == 0, resultado.stderr
    linhas = registro.read_text(encoding="utf-8").splitlines()
    assert "Deezer · carregando" in linhas[0]
    assert linhas[1].startswith("progress 1/7")


def _ios_falso(monkeypatch):
    chamadas = []

    def sistema_falso(comando):
        chamadas.append((threading.current_thread() is threading.main_thread(), comando))
        return 0

    monkeypatch.setattr(sys, "platform", "ios")
    monkeypatch.setattr(os, "system", sistema_falso)
    _partida.reiniciar()
    return chamadas


def test_emissor_sessao_heartbeat_e_telas_da_thread_principal(monkeypatch):
    chamadas = _ios_falso(monkeypatch)

    async def cenario():
        emissor = Emissor(intervalo=0, batida_s=0.05)
        emissor.iniciar_sessao()
        await asyncio.sleep(0.16)  # login/catálogo: heartbeat sem plano
        assert chamadas, "sem heartbeat antes do plano o iOS dá timeout"
        assert all("Deezer · carregando" in c for _main, c in chamadas if "--title" in c)
        plano = emissor.registrar_plano(1)
        emissor.etapa_item(plano, 1, 1, "Artista — Título", "Download")
        emissor.etapa_item(plano, 1, 1, "Artista — Título", "Pronta ✓", terminal=True)
        emissor.liberar_plano(plano)
        await emissor.drenar()
        return emissor

    emissor = asyncio.run(cenario())
    emissor.fechar()
    assert emissor.telas == [
        "[01/1] Artista…Título - Download",
        "[01/1] Artista…Título - Pronta ✓",
    ]
    assert all(len(tela) <= 32 for tela in emissor.telas)
    assert all(principal for principal, _c in chamadas), "progress fora da thread principal"
    comandos = [c for _main, c in chamadas]
    assert any("progress 1000/1000" in c for c in comandos)
    assert comandos[-1].startswith("progress --done")
    _partida.reiniciar()


def test_progress_de_worker_nunca_sai(monkeypatch):
    chamadas = _ios_falso(monkeypatch)
    fio = threading.Thread(target=Emissor._executar_progress, args=(["--title", "não pode sair"],))
    fio.start()
    fio.join()
    assert chamadas == []
    _partida.reiniciar()


def test_pausar_entrega_banner_ao_delegado_e_retomar_renova(monkeypatch):
    chamadas = _ios_falso(monkeypatch)

    async def cenario():
        emissor = Emissor(intervalo=0, batida_s=0.05)
        emissor.iniciar_sessao()
        emissor.pausar()
        chamadas.clear()
        await asyncio.sleep(0.16)
        assert chamadas == [], "heartbeat nosso brigando com o banner do delegado"
        emissor.absorver_anel(20000, 30000)
        emissor.retomar()
        assert any("progress 20000/30000" in c for _main, c in chamadas)
        return emissor

    emissor = asyncio.run(cenario())
    emissor.fechar()
    _partida.reiniciar()


def test_fechar_drena_telas_que_o_laco_nao_exibiu(monkeypatch):
    chamadas = _ios_falso(monkeypatch)

    async def cenario():
        emissor = Emissor(intervalo=0.2, batida_s=0.05)
        emissor.iniciar_sessao()
        plano = emissor.registrar_plano(1)
        emissor.etapa_item(plano, 1, 1, "A — Um", "Download")
        emissor.etapa_item(plano, 1, 1, "A — Um", "Pronta ✓", terminal=True)
        emissor.liberar_plano(plano)
        return emissor  # laço encerra sem drenar (fim do comando)

    emissor = asyncio.run(cenario())
    emissor.fechar()
    assert emissor.telas == ["[01/1] A — Um - Download", "[01/1] A — Um - Pronta ✓"]
    assert all(principal for principal, _c in chamadas)
    assert chamadas[-1][1].startswith("progress --done")
    _partida.reiniciar()


def test_sem_subprocess_no_caminho_do_progress():
    # Trava da armadilha: `progress` só via os.system da thread
    # principal, igual qobuz/tidal; subprocess/thread não volta.
    fonte = atalho_mod.__file__
    texto = open(fonte, encoding="utf-8").read()
    assert "subprocess" not in texto
    assert "os.system" in texto


def test_sessao_herda_piso_do_anel_da_partida(monkeypatch):
    # Direto: partida publicou 2/7; o heartbeat da sessão renova
    # 2/7 (não silêncio de anel, não regressão).
    chamadas = _ios_falso(monkeypatch)
    _partida.ligar(executar=lambda c: 0)
    _partida.fase("lendo a configuração")
    assert _partida.ultimo_anel() == (2, 7)

    async def cenario():
        emissor = Emissor(intervalo=0, batida_s=0.05)
        emissor.iniciar_sessao()
        await asyncio.sleep(0.12)
        return emissor

    emissor = asyncio.run(cenario())
    assert any("progress 2/7" in c for _main, c in chamadas)
    assert not any("progress 1/7" in c or "progress 0/" in c for _main, c in chamadas)
    emissor.fechar()
    # Sem plano (erro antes), o piso da partida não vira 100%.
    assert not any("progress 7/7" in c for _main, c in chamadas)
    _partida.reiniciar()


def test_sessao_delegada_nao_regride_anel_da_partida(monkeypatch):
    chamadas = _ios_falso(monkeypatch)
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_ANEL", "20000/30000")
    _partida.ligar(executar=lambda c: 0)
    _partida.fase("lendo a configuração")
    assert _partida.ultimo_anel() == (20002, 30007)

    async def cenario():
        emissor = Emissor(intervalo=0, batida_s=0.05)
        emissor.iniciar_sessao()
        await asyncio.sleep(0.12)
        return emissor

    emissor = asyncio.run(cenario())
    comandos = [c for _main, c in chamadas if "progress 2" in c]
    assert comandos and all("20002/30007" in c for c in comandos)
    emissor.fechar()
    _partida.reiniciar()


def test_delegado_escreve_telas_no_arquivo_do_pai(tmp_path, monkeypatch):
    # Rota udl -> deezer: o banner é do pai (primeira thread); partida
    # e emissor anexam cada `progress` no arquivo do consumidor, que
    # reemite na thread principal. Sem arquivo, o nativo da thread do
    # filho se perdia e o banner ficava em 0% até o timeout.
    arquivo = tmp_path / "progresso.log"
    monkeypatch.setenv("ULTRA_DL_FILA_PROGRESSO", str(arquivo))
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    _partida.reiniciar()
    assert _partida.ligar()  # arquivo herdado liga mesmo fora do iOS
    emissor = Emissor(intervalo=0)
    emissor.iniciar_sessao()
    emissor.fechar()
    linhas = arquivo.read_text(encoding="utf-8").splitlines()
    assert linhas[0].startswith("progress --title 'Deezer · carregando")
    assert "progress 1/7" in linhas
    # --done é do consumidor no fim da rodada, não do dono do link.
    assert "progress --done" not in linhas
    _partida.reiniciar()


def test_partida_darwin_do_ashell_liga_e_macos_comum_nao(monkeypatch):
    # a-Shell `darwin` com HOME no container é iOS (critério leve
    # igual ultra-core); macOS comum não liga.
    comandos = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.setattr(_partida, "_executar_padrao", lambda c: comandos.append(c) or 0)
    _partida.reiniciar()
    casa_ios = "/var/mobile/Containers/Data/Application/ABC-123"
    assert _partida.ligar(plataforma="darwin", casa=casa_ios)
    assert comandos and "Deezer · carregando" in comandos[0]
    _partida.reiniciar()
    comandos.clear()
    assert not _partida.ligar(plataforma="darwin", casa="/Users/eduardo")
    assert comandos == []
    _partida.reiniciar()


def test_done_vinculado_ao_canal_nao_so_a_sessao(monkeypatch):
    # Protocolo do arquivo é do ultra-core novo ainda não publicado
    # (PR coordenado): sessão delegada SEM canal = consumidor
    # antigo, que não fecha o banner -- o dono manda o `--done`
    # como antes. Com canal, quem fecha é o pai (teste acima).
    chamadas = _ios_falso(monkeypatch)
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    emissor = Emissor(intervalo=0)
    emissor.iniciar_sessao()
    emissor.fechar()
    assert chamadas[-1][1].startswith("progress --done")
    _partida.reiniciar()

    # Consumidor real (ultra-core com o protocolo): o ambiente vem
    # dele, sem injetar a variável na mão. Núcleo publicado antigo
    # não tem a ponta consumidora -- pula até publicar/coordenar.
    import pytest

    programas = pytest.importorskip("ultra_core.orquestrador.programas")
    arquivo_progresso = getattr(programas, "arquivo_progresso", None)
    if arquivo_progresso is None:
        pytest.skip("ultra-core publicado sem o canal de progresso (PR coordenado)")
    with arquivo_progresso("deezer") as ambiente:
        for chave, valor in ambiente.items():
            monkeypatch.setenv(chave, valor)
        emissor = Emissor(intervalo=0)
        emissor.iniciar_sessao()
        emissor.fechar()
        caminho = ambiente["ULTRA_DL_FILA_PROGRESSO"]
        linhas = open(caminho, encoding="utf-8").read().splitlines()
        assert linhas and "progress --done" not in linhas
    _partida.reiniciar()


def test_comando_baixa_opcoes_globais_e_simulacao():
    assert _partida.comando_baixa(["--ui", "compact", "dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["--ui=compact", "dl", "LINK"])
    assert _partida.comando_baixa(["--perfil", "stats", "fila", "baixar"])
    assert not _partida.comando_baixa(["--ui", "compact", "stats"])
    assert not _partida.comando_baixa(["fila", "listar"])
    assert not _partida.comando_baixa(["retry", "--simular"])
    # Ajuda/versão global antes do comando: terminal, sem banner
    # (igual ao repasse do udl; --he/--vers aqui é erro de uso).
    assert not _partida.comando_baixa(["--help", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["--version", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["--he", "dl", "--atalho", "LINK"])
    assert not _partida.comando_baixa(["fila", "retry", "--simular", "--atalho"])
    assert not _partida.comando_baixa(["--sync-db", "pasta"])
    assert not _partida.comando_baixa([])
    # Verbose repetido/combinado do argparse; com ação global não.
    assert _partida.comando_baixa(["-vv", "dl", "LINK", "--atalho"])
    assert _partida.comando_baixa(["-vvv", "--verbose", "-v", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vr", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vp", "dl", "LINK"])
    assert not _partida.comando_baixa(["-vsc"])
    assert not _partida.comando_baixa(["dl", "LINK", "--dry-run", "--atalho"])
    # Referência pelada sem subcomando é erro de uso do parser
    # (quem aceita forma sem `dl` é o udl): sem banner (devin).
    for ref in (
        "tidal.com/browse/track/9",
        "open.tidal.com/track/9",
        "play.qobuz.com/track/1",
        "open.qobuz.com/track/1",
        "qobuz.com/track/1",
        "open.deezer.com/track/3135556",
        "deezer.page.link/abc",
        "deezer://track/3135556",
        "tidal://track/9",
        "qobuz:123",
        "tidal:9",
        "deezer:3135556",
        "@fila",
    ):
        assert not _partida.comando_baixa([ref, "--atalho"]), ref
    assert not _partida.comando_baixa(["https://example.com/track/1", "--atalho"])
    assert not _partida.comando_baixa(["3135556", "--atalho"])  # ID exige `dl`
    # `--` conforme o parser: antes do comando/ação é erro de uso;
    # depois da ação só o número; termo de search depois do `--`.
    assert _partida.comando_baixa(["dl", "--atalho", "--", "LINK"])
    assert not _partida.comando_baixa(["--", "dl", "LINK", "--atalho"])
    assert not _partida.comando_baixa(["--atalho", "dl", "LINK"])
    assert not _partida.comando_baixa(["fila", "--", "baixar", "--atalho"])
    assert _partida.comando_baixa(["fila", "baixar", "--atalho", "--", "1"])
    assert _partida.comando_baixa(["fila", "retry", "--atalho", "--", "1"])
    assert not _partida.comando_baixa(["fila", "retry", "--", "1", "--atalho"])
    assert _partida.comando_baixa(["search", "--atalho", "--", "--dry-run", "termo"])
    assert not _partida.comando_baixa(["dl", "LINK", "--simular", "--atalho"])
    # Fila é subparser por ação: antes da ação só globais; opção da
    # ação vale depois dela.
    assert _partida.comando_baixa(["fila", "-vv", "baixar", "--atalho"])
    assert _partida.comando_baixa(["fila", "--perfil", "casa", "baixar"])
    assert _partida.comando_baixa(["fila", "baixar", "--force", "--atalho"])
    assert not _partida.comando_baixa(["fila", "--force", "baixar", "--atalho"])
    assert not _partida.comando_baixa(["fila", "--atalho", "baixar"])
    assert not _partida.comando_baixa(["fila", "baixar", "--dry-run", "--atalho"])


def test_emissor_darwin_do_ashell_emite_e_macos_comum_nao(monkeypatch):
    # Mesmo critério da partida: darwin+container emite, macOS
    # comum não -- banner não congela depois da partida (devin).
    chamadas = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "system", lambda c: chamadas.append(c) or 0)
    casa = "/var/mobile/Containers/Data/Application/ABC-123"
    monkeypatch.setenv("HOME", casa)
    monkeypatch.setenv("USERPROFILE", casa)
    Emissor._executar_progress(["--title", "Deezer · teste"])
    assert chamadas and "Deezer · teste" in chamadas[0]
    monkeypatch.setenv("HOME", "/Users/eduardo")
    monkeypatch.setenv("USERPROFILE", "/Users/eduardo")
    Emissor._executar_progress(["--title", "não sai"])
    assert len(chamadas) == 1


def test_fechar_sem_done_e_posicao_nao_fecha_banner(monkeypatch):
    # Consumidor dono do banner (SEM_DONE) ou EXECUTADOS i<N:
    # fechar aqui encerraria o banner no meio da rodada. Posição
    # i<N sozinha é ambígua (retry 1 com 2 falhas manda 1/2
    # executando um) e pai antigo não fecha: sem canal/sem-done/
    # sinal, fecha aqui p/ o banner não pendurar.
    chamadas = _ios_falso(monkeypatch)
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.setenv("ULTRA_DL_FILA_SESSAO", "1")
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/3")
    monkeypatch.setenv("ULTRA_DL_FILA_EXECUTADOS", "1/3")
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    Emissor(intervalo=0).fechar()
    assert not any("--done" in c for _m, c in chamadas)
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "1/2")
    monkeypatch.setenv("ULTRA_DL_FILA_EXECUTADOS", "1/1")
    Emissor(intervalo=0).fechar()
    assert any("--done" in c for _m, c in chamadas)  # retry único fecha
    chamadas.clear()
    monkeypatch.delenv("ULTRA_DL_FILA_EXECUTADOS", raising=False)
    Emissor(intervalo=0).fechar()
    assert any("--done" in c for _m, c in chamadas)  # pai antigo, sem sinal
    # Multi-item antigo: fecha entre itens e o próximo reabre com
    # as telas dele (sequência de comandos; reabertura no aparelho
    # só o iPhone/a-Shell real prova).
    chamadas.clear()
    _partida.reiniciar()
    assert _partida.ligar()
    textos = [c for _m, c in chamadas]
    assert any("--title" in c for c in textos)
    monkeypatch.setenv("ULTRA_DL_FILA_POSICAO", "3/3")
    monkeypatch.setenv("ULTRA_DL_FILA_SEM_DONE", "1")
    Emissor(intervalo=0).fechar()
    assert not any("--done" in c for _m, c in chamadas)
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    Emissor(intervalo=0).fechar()
    assert any("--done" in c for _m, c in chamadas)
    _partida.reiniciar()


def test_fechar_partida_erro_inicial_e_dry_silenciado(monkeypatch):
    # Erro inicial depois da partida: fechar manda --done uma vez;
    # delegado (SEM_DONE) não fecha no meio da rodada.
    _partida.reiniciar()
    comandos = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.fechar()
    _partida.fechar()
    assert comandos.count("progress --done") == 1
    monkeypatch.setenv("ULTRA_DL_FILA_SEM_DONE", "1")
    comandos.clear()
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.fechar()
    assert "progress --done" not in comandos
    _partida.reiniciar()
    # Dry-run: emissor silenciado não registra plano nem emite tela.
    emissor = Emissor(intervalo=0)
    emissor.silenciar()
    assert emissor.registrar_plano(1) == -1
    emissor.tela(1, 1, "Artista — Faixa", "baixando")
    emissor.fechar()
    assert emissor.telas == []


def test_fila_baixar_opcoes_com_valor_nao_viram_item():
    # Subparser completo da fila: valor de opção não é o número do
    # item (`--directory Musica` suprimia a partida e o emissor
    # abria sem quem fechasse). Formas =/colada/combinada/sinal.
    for argv in (
        ["fila", "baixar", "--directory", "Musica", "--atalho"],
        ["fila", "baixar", "-dMusica", "--atalho"],
        ["fila", "baixar", "-d=Musica", "--atalho"],
        ["fila", "baixar", "--directory=Musica", "--atalho"],
        ["fila", "baixar", "-q3", "--atalho"],
        ["fila", "baixar", "-q", "+3", "--atalho"],
        ["fila", "baixar", "--quality=+3", "--atalho"],
        ["fila", "baixar", "-es", "--atalho"],
        ["fila", "baixar", "-edMusica", "--atalho"],
        ["fila", "baixar", "-ed", "Musica", "--atalho"],
        ["fila", "baixar", "--max-workers", "+2", "--atalho"],
        ["fila", "baixar", "--quality", "3", "1", "--atalho"],
        ["fila", "baixar", "--delay", "-0.5", "--atalho"],
        ["fila", "baixar", "--lyrics-provider", "lrclib", "--atalho"],
        ["fila", "baixar", "--perfil", "casa", "--atalho"],
        ["fila", "baixar", "-ff", "{album}", "--atalho"],
        ["fila", "baixar", "-ff={album}", "--atalho"],
        ["fila", "baixar", "+1", "--atalho"],
        ["fila", "retry", "--directory", "Musica", "--atalho"],
        ["dl", "ID", "--atalho", "--", "--dry-run"],
    ):
        assert _partida.comando_baixa(argv), argv
    for argv in (
        ["fila", "baixar", "-ffX", "--atalho"],
        ["fila", "baixar", "--directory", "--atalho"],
        ["fila", "baixar", "--force=x", "--atalho"],
        ["fila", "baixar", "--desconhecida", "x", "--atalho"],
        ["fila", "baixar", "--dry-run", "--atalho"],
    ):
        assert not _partida.comando_baixa(argv), argv


def test_banner_aberto_fecha_uma_vez_apos_parar(monkeypatch):
    # parar() transfere a barra, não apaga o banner aberto: erro do
    # parser depois do --/dry-run tardio fecha no fim, uma vez só.
    _partida.reiniciar()
    comandos = []
    monkeypatch.delenv("ULTRA_DL_FILA_PROGRESSO", raising=False)
    monkeypatch.delenv("ULTRA_DL_FILA_SEM_DONE", raising=False)
    assert _partida.ligar(executar=lambda c: comandos.append(c) or 0)
    _partida.parar()
    assert _partida.aberto()
    emissor = Emissor(intervalo=0)
    emissor.silenciar()  # dry-run tardio: sem telas/done do emissor
    emissor.fechar()
    emissor.fechar()
    assert "progress --done" not in comandos
    _partida.fechar()
    _partida.fechar()
    assert comandos.count("progress --done") == 1
    _partida.reiniciar()


def test_main_erro_parser_apos_separador_fecha_banner_uma_vez(monkeypatch):
    # `dl ID --atalho -- --dry-run`: banner abre, o parser rejeita
    # o posicional final com SystemExit -- o main fecha emissor/
    # partida exatamente uma vez e restaura o ambiente, em qualquer
    # ordem/ambiente herdado: sem isolar TODAS as variáveis da fila
    # (SESSAO/EXECUTADOS i<N vazados de outro teste), o fechamento
    # lia "consumidor fecha" e o --done não saía aqui (CI); e o
    # comando real leva o sufixo `>/dev/null 2>&1` do os.system,
    # então contar a string exata dava 0 com o --done presente.
    from deezer_dl.cli import main

    chamadas = _ios_falso(monkeypatch)
    for chave in list(os.environ):
        if chave.startswith("ULTRA_DL_FILA"):
            monkeypatch.delenv(chave, raising=False)
    monkeypatch.delenv("DEEZER_DL_ATALHO", raising=False)
    atalho_mod.reiniciar()
    try:
        try:
            main(["dl", "3135556", "--atalho", "--", "--dry-run"])
        except SystemExit:
            pass
        else:  # pragma: no cover - o parser tem de rejeitar
            raise AssertionError("parser aceitou posicional final inválido")
        comandos = [c for _main, c in chamadas]
        dones = [c for c in comandos if c.startswith("progress --done")]
        assert len(dones) == 1, comandos
        assert comandos[-1].startswith("progress --done")
        assert "DEEZER_DL_ATALHO" not in os.environ
    finally:
        _partida.reiniciar()
        atalho_mod.reiniciar()


def test_fechar_interrompido_rapido_sem_drenar_nem_100(monkeypatch):
    # Ctrl+C (devin): fechar não exibe as telas pendentes a 1 s
    # cada nem fecha o anel em 100% fingindo sucesso; --done uma
    # vez só. O caminho normal continua drenando e fechando 100%.
    import time

    chamadas = _ios_falso(monkeypatch)
    for chave in list(os.environ):
        if chave.startswith("ULTRA_DL_FILA"):
            monkeypatch.delenv(chave, raising=False)
    emissor = Emissor(intervalo=1.0, batida_s=60.0)
    plano = emissor.registrar_plano(3)
    for indice in (1, 2, 3):
        emissor.etapa_item(plano, indice, 3, f"Artista — Faixa {indice}", "Download")
        emissor.etapa_item(plano, indice, 3, f"Artista — Faixa {indice}", "Pronta ✓", terminal=True)
    emissor.liberar_plano(plano)
    inicio = time.monotonic()
    emissor.fechar(interrompido=True)
    emissor.fechar(interrompido=True)  # idempotente
    decorrido = time.monotonic() - inicio
    assert decorrido < 2.0, f"fechamento interrompido demorou {decorrido:.1f}s"
    comandos = [c for _main, c in chamadas]
    dones = [c for c in comandos if c.startswith("progress --done")]
    assert len(dones) == 1, comandos
    assert not any("3000/3000" in c for c in comandos), comandos
    assert emissor._anel_feito < emissor._anel_total
    # Nenhuma tela pendente exibida depois do cancelamento.
    assert len(emissor.telas) < 6
    _partida.reiniciar()


def test_main_ctrl_c_fecha_rapido_sem_100(monkeypatch, capsys):
    # Main com código 130 (Ctrl+C tratado): emissor fecha
    # interrompido -- sem drenar, sem 100%, resumo sem sucesso.
    import deezer_dl.cli as cli_mod

    chamadas = _ios_falso(monkeypatch)
    for chave in list(os.environ):
        if chave.startswith("ULTRA_DL_FILA"):
            monkeypatch.delenv(chave, raising=False)
    monkeypatch.delenv("DEEZER_DL_ATALHO", raising=False)

    async def _interrompe(_argv):
        cli_mod._COMANDO_ATUAL = ("dl", "")
        plano = atalho_mod.EMISSOR.registrar_plano(2)
        for indice in (1, 2):
            atalho_mod.EMISSOR.etapa_item(plano, indice, 2, f"Artista — Faixa {indice}", "Download")
            atalho_mod.EMISSOR.etapa_item(
                plano, indice, 2, f"Artista — Faixa {indice}", "Pronta ✓", terminal=True
            )
        atalho_mod.EMISSOR.liberar_plano(plano)
        return 130

    monkeypatch.setattr(cli_mod, "_main_interno", _interrompe)
    try:
        assert cli_mod.main(["dl", "3135556", "--atalho"]) == 130
        comandos = [c for _main, c in chamadas]
        dones = [c for c in comandos if c.startswith("progress --done")]
        assert len(dones) == 1, comandos
        assert not any("2000/2000" in c for c in comandos), comandos
        saida = capsys.readouterr().out
        assert "não concluído" in saida or "falha" in saida
    finally:
        _partida.reiniciar()
        atalho_mod.reiniciar()
