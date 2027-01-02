"""Auditoria total DOWNLOAD/TERMINAL: stall, capa, existente, delay.

Cada teste prova um achado corrigido: tick da barra sem
byte novo, dono exclusivo do stderr, restart do zero sem congelar,
tick de demora até o fim da letra, capa abandonada em fio daemon
com aviso e prazos alinhados, capa/letra manual preservada fora do
loop de retry, letra gravada com tags falhando sem falso "sem
letra", quiet/pipe/JSON sem barra nem linha humana misturada,
rótulo de modo com workers efetivos, etapas do existente e final
da letra uma vez só, delay escalonado com vigia e índice do plano
sem ``id(objeto)``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
import time

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, baixar_faixa, baixar_plano
from deezer_dl.downloads.transferencia import PRAZO_ESPERA_CAPA_S, ProgressoTransferencia
from tests.unit.test_existente_incompleto import CAPA_CUSTOM, _Cliente, _existente, _faixa, _settings
from tests.unit.test_modos import MP3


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


class _BarraFalsa:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.total = kwargs.get("total", 0)
        self.n = 0
        self.last_print_n = 0
        self.postfix = None
        self.fechada = False
        self.resets = []
        self.suspensoes = 0
        self.retomadas = 0

    def update(self, delta):
        self.n += delta
        self.last_print_n = self.n

    def reset(self, total=None):
        self.resets.append(total)
        self.n = 0
        self.last_print_n = 0
        if total is not None:
            self.total = total

    def set_postfix_str(self, texto, refresh=True):
        self.postfix = texto

    def clear(self):
        self.suspensoes += 1

    def refresh(self):
        self.retomadas += 1

    def close(self):
        self.fechada = True


def test_barra_restart_do_zero_reseta_e_renova_ultimo_byte():
    criadas = []
    barra = cli._BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.atualizar(0, _prog(80))
    barra._ultimo_byte = time.monotonic() - 30
    # Retry recomeçou do zero e já entregou 10 bytes novos.
    barra.atualizar(0, _prog(0, estado="aguardando", motivo="HTTP 503", tentativa=2))
    assert criadas[0].resets == [100]
    assert criadas[0].n == 0 and criadas[0].last_print_n == 0
    barra.atualizar(0, _prog(10))
    barra._ultimo_desenho = time.monotonic() - 1
    barra.vigiar_sem_dados()  # tick descarrega o pendente do restart
    assert criadas[0].n == 10
    assert time.monotonic() - barra._ultimo_byte < 5
    barra.vigiar_sem_dados()
    assert "sem dados" not in (criadas[0].postfix or "")
    barra.fechar()


def test_barra_dona_do_stderr_e_devolve_ao_vigia(monkeypatch, capsys):
    ticks = []
    monkeypatch.setattr(cli, "_tick_vigia_demora", lambda: ticks.append(1))
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    criadas = []
    barra = cli._BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.atualizar(0, _prog(10))
    assert cli._dono_stderr() == "barra"
    cli._limpar_linha_transitoria()  # não apaga a barra
    assert capsys.readouterr().err == ""
    cli._linha("Aviso: permanente")
    assert criadas[0].suspensoes == 1 and criadas[0].retomadas >= 1
    barra.fechar()
    assert cli._dono_stderr() == ""
    assert ticks  # devolveu a linha ao vigia com tick imediato


def _plano_fake(settings, tmp_path, *, total=1):
    faixas = [
        Faixa(id=str(i + 1), titulo=f"T{i + 1}", artista="Artista", album="Disco", album_id="9", numero=i + 1)
        for i in range(total)
    ]
    return PlanoLote(faixas=faixas, pasta=str(tmp_path))


def _executar_fake(tmp_path, monkeypatch, settings, *, args_extra=None, total=1, donos=None):
    plano = _plano_fake(settings, tmp_path, total=total)

    async def baixar_fake(settings_, cliente, plano_, **kw):
        resultados = []
        for indice, faixa in enumerate(plano_.faixas):
            kw["inicio"](indice, faixa)
            kw["progresso_download"](indice, faixa, _prog(50))
            if donos is not None:
                donos.append(cli._dono_stderr())
            kw["tick_progresso"]()
            kw["progresso_download"](
                indice, faixa, _prog(50, estado="aguardando", motivo="HTTP 429", tentativa=2)
            )
            kw["tick_progresso"]()
            if donos is not None:
                donos.append(cli._dono_stderr())
            kw["etapa"](indice, faixa, "letra:inicio")
            kw["etapa"](indice, faixa, "letra:sem")
            resultado = ResultadoItem(
                faixa=faixa, caminho=str(tmp_path / f"{indice}.flac"), posicao_lote=indice + 1
            )
            kw["progresso"](resultado)
            resultados.append(resultado)
        return resultados

    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    args = argparse.Namespace(
        dry_run=False, atalho=False, no_sentinel=True, no_m3u=True, **(args_extra or {})
    )
    return cli._executar_plano(args, settings, object(), plano, titulo="Disco", subtitulo="Artista")


def test_json_config_sem_barra_nem_linha_humana(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    settings = Settings(directory=str(tmp_path), max_workers=1, progress_json=True, check_storage=False)
    assert _executar_fake(tmp_path, monkeypatch, settings) == 0
    captura = capsys.readouterr()
    assert "⬇️" not in captura.err and "Baixando" not in captura.out
    assert "Buscando letra" not in captura.out and "Sem letra" not in captura.out
    # Eventos JSONL parseáveis, sem linha humana de progresso.
    eventos = [json.loads(linha) for linha in captura.out.splitlines() if linha.startswith("{")]
    assert eventos and eventos[0]["evento"] == "download_progresso"


def test_quiet_e_pipe_sem_barra(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    settings = Settings(directory=str(tmp_path), max_workers=1, check_storage=False)
    assert _executar_fake(tmp_path, monkeypatch, settings, args_extra={"quiet": True}) == 0
    captura = capsys.readouterr()
    assert "⬇️" not in captura.err
    assert "Baixando:" not in captura.out and "Buscando letra" not in captura.out

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: False)
    assert _executar_fake(tmp_path, monkeypatch, settings) == 0
    captura = capsys.readouterr()
    assert "⬇️" not in captura.err and "%|" not in captura.err


def test_paralelo_viva_agregada_stall_nomeado(tmp_path, monkeypatch, capsys):
    """Paralelo: viva agregada única no fim, sem barra.

    Stall/retry aparece nomeado na viva transitória (Áudio/motivo/
    tentativa), nunca linha permanente nem "Aguardando" genérico;
    na tela ficam largadas, bloco atômico de cada faixa e a viva
    embaixo da pronta.
    """
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    settings = Settings(directory=str(tmp_path), max_workers=3, check_storage=False)
    donos: list[str] = []
    assert _executar_fake(tmp_path, monkeypatch, settings, total=3, donos=donos) == 0
    captura = capsys.readouterr()
    assert "[*] Aguardando" not in captura.err
    assert "Áudio: Deezer" in captura.err and "HTTP 429 · tentativa 2/4" in captura.err
    assert cli._dono_stderr() == ""
    assert "[01/03] Baixando: T1" in captura.out
    assert "Concluído: T1" in captura.out
    assert "Buscando letra" not in captura.out


def test_rotulo_modo_workers_efetivos():
    assert cli._rotulo_modo(Settings(max_workers=8), 1) == "Sequencial"
    assert cli._rotulo_modo(Settings(max_workers=8, adaptive_workers=True), 16) == ("Paralelo (4 workers)")
    assert cli._rotulo_modo(Settings(max_workers=8), 3) == "Paralelo (3 workers)"
    assert cli._rotulo_modo(Settings(max_workers=8), None) == "Paralelo (8 workers)"


def test_tick_demora_e_progresso_ate_fim_da_letra(tmp_path, monkeypatch):
    ticks_demora = []
    ticks_progresso = []

    class _Vigia:
        def tick(self):
            ticks_demora.append(time.monotonic())

        async def dormir_async(self, segundos, espera=None):
            await asyncio.sleep(segundos)

    monkeypatch.setattr(downloader, "vigia_padrao", lambda: _Vigia())
    marcas = {}

    def letra_lenta(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        marcas["letra_inicio"] = len(ticks_demora)
        marcas["progresso_inicio"] = len(ticks_progresso)
        time.sleep(1.2)
        marcas["letra_fim"] = len(ticks_demora)
        marcas["progresso_fim"] = len(ticks_progresso)
        return "LRCLIB · sincronizada"

    monkeypatch.setattr(downloader, "_completar_letra", letra_lenta)

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa):
            return MP3

    settings = Settings(
        directory=str(tmp_path), preview=True, max_workers=1, lyrics=True, check_storage=False
    )
    plano = _plano_fake(settings, tmp_path)
    resultados = asyncio.run(
        baixar_plano(
            settings,
            ClientePreview(),
            plano,
            tick_progresso=lambda: ticks_progresso.append(1),
        )
    )
    assert not resultados[0].erro
    # Tick vivo durante o estágio de letra (antes era cancelado).
    assert marcas["letra_fim"] > marcas["letra_inicio"]
    assert marcas["progresso_fim"] > marcas["progresso_inicio"]


def test_capa_abandonada_daemon_aviso_e_prazos(tmp_path):
    from deezer_dl.api import cliente as cliente_mod
    from deezer_dl.downloads.capa import capas_do_plano

    assert cliente_mod.ClienteDeezer()._politica_capa.prazo_total_s < PRAZO_ESPERA_CAPA_S

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa):
            return MP3

    daemon_visto = []

    def buscar_capas_lento(cancelar=None):
        daemon_visto.append(threading.current_thread().daemon)
        time.sleep(2)
        return {"9": (b"capa", "Deezer")}

    settings = Settings(
        directory=str(tmp_path), preview=True, max_workers=1, lyrics=False, check_storage=False
    )
    plano = _plano_fake(settings, tmp_path)
    inicio = time.monotonic()
    resultados = asyncio.run(
        baixar_plano(settings, ClientePreview(), plano, buscar_capas=buscar_capas_lento, prazo_capa_s=0.3)
    )
    assert time.monotonic() - inicio < 1.5
    assert not resultados[0].erro
    assert daemon_visto == [True]
    assert "abandonada" in plano.aviso_capa

    avisos: list[str] = []

    class ClienteCapaLento:
        def baixar_capa(self, url, *, cancelar=None):
            daemon_visto.append(threading.current_thread().daemon)
            time.sleep(2)
            return b"capa"

    faixas = [
        Faixa(id=str(i), titulo="T", artista="A", album="Álbum", album_id=f"a{i}", capa_url="https://x/c.jpg")
        for i in range(3)
    ]
    settings_capa = Settings(directory=str(tmp_path), cover_priority="deezer")
    inicio = time.monotonic()
    assert capas_do_plano(settings_capa, ClienteCapaLento(), faixas, prazo_s=0.3, avisos=avisos) == {}
    assert time.monotonic() - inicio < 1.5
    assert avisos and "abandonada" in avisos[0]
    assert daemon_visto[-1] is True


def test_existente_capa_manual_nao_espera_nem_loop(tmp_path, monkeypatch):
    settings = _settings(tmp_path, save_cover_file=False)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, capa=CAPA_CUSTOM, capa_origem="")
    chamadas = []
    etapas = []
    resultado = baixar_faixa(
        settings,
        _Cliente(erro_stream="não devia rebaixar"),
        faixa,
        str(tmp_path),
        destino_reservado=caminho,
        capa_pendente=lambda: chamadas.append(1) or (b"capa", "Apple"),
        etapa=etapas.append,
    )
    assert chamadas == []  # busca impossível não é esperada
    assert resultado.estado == "existente preservado"
    # Etapas do existente, final da letra uma vez só.
    assert etapas[0] == "capa"
    assert etapas.count("letra:inicio") == 1
    finais = [e for e in etapas if e == "letra:sem" or e.startswith("letra: ")]
    assert len(finais) == 1 and "LRCLIB" in finais[0]
    assert etapas[-1] == "tags"
    # Fora da sentinela/retry: preservado não é pendência.
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path))
    downloader.gravar_capa_e_sentinela(settings, plano, [resultado], None)
    sentinela = tmp_path / ".missing.txt"
    assert not sentinela.exists() or "\n42\n" not in f"\n{sentinela.read_text(encoding='utf-8')}\n"


def test_existente_manual_plano_nao_espera_busca_capa(tmp_path):
    settings = _settings(tmp_path, save_cover_file=False)
    faixa = _faixa()
    _existente(tmp_path, faixa, capa=CAPA_CUSTOM, capa_origem="")
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path))

    def buscar_capas_lento(cancelar=None):
        time.sleep(2)
        return {"9": (b"capa", "Apple")}

    inicio = time.monotonic()
    resultados = asyncio.run(
        baixar_plano(
            settings,
            _Cliente(erro_stream="não devia rebaixar"),
            plano,
            buscar_capas=buscar_capas_lento,
            prazo_capa_s=5,
        )
    )
    assert time.monotonic() - inicio < 1.5
    assert resultados[0].estado == "existente preservado"
    assert plano.aviso_capa == ""


def test_letra_gravada_tags_falham_sem_falso_sem_letra(tmp_path, monkeypatch):
    import deezer_dl.letras.servico as servico

    def completar_fake(settings, faixa, caminho, **kwargs):
        kwargs["etapa"]("letra: LRCLIB|sincronizada")
        return {
            "success": True,
            "source": "LRCLIB",
            "synchronized": True,
            "lyrics_format": "lrc",
            "lyrics_location": "embutida",
        }

    monkeypatch.setattr(servico, "completar_letra", completar_fake)
    monkeypatch.setattr(
        downloader.tags_escrita,
        "completar_tags_faltantes",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("disco")),
    )
    destino = str(tmp_path / "faixa.mp3")
    with open(destino, "wb") as fh:
        fh.write(MP3)
    etapas = []
    origem, erro = downloader._completar_letra(
        _settings(tmp_path), None, _faixa(), destino, "MP3", None, "", "", "", etapas.append
    )
    assert origem.startswith("LRCLIB")
    assert "tags não completaram" in erro
    assert "letra:sem" not in etapas
    assert etapas.count("letra: LRCLIB|sincronizada") == 1
    assert any(e.startswith("tags:erro:") for e in etapas)
    assert etapas[-1] == "tags"


def test_matriz_parcial_etapa_final_uma_vez(tmp_path, monkeypatch):
    import deezer_dl.letras.servico as servico
    from deezer_dl.tags import escrita

    settings = _settings(tmp_path, lyrics_format="ambos", lyrics_location="ambos")
    faixa = _faixa()
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar_valores(caminho, {"LYRICS": ["[00:01.00] verso"]})

    def buscar_fake(settings_, faixa_, caminho_, **kwargs):
        kwargs["etapa"]("letra: LRCLIB|sincronizada")
        return {"success": True, "source": "LRCLIB", "synchronized": True}

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar_fake)
    etapas = []
    resultado = servico.completar_letra(settings, faixa, caminho, etapa=etapas.append)
    assert resultado["success"]
    assert etapas == ["letra: LRCLIB|sincronizada"]


def test_delay_escalonado_com_vigia_e_inicio_depois(tmp_path):
    largadas = []
    inicios = []
    etapas_delay = []

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa):
            largadas.append(time.monotonic())
            return MP3

    settings = Settings(
        directory=str(tmp_path), preview=True, max_workers=3, lyrics=False, delay=0.25, check_storage=False
    )
    plano = _plano_fake(settings, tmp_path, total=3)
    t0 = time.monotonic()
    resultados = asyncio.run(
        baixar_plano(
            settings,
            ClientePreview(),
            plano,
            inicio=lambda indice, faixa: inicios.append((indice, time.monotonic())),
            etapa=lambda indice, faixa, texto: etapas_delay.append((indice, texto)),
        )
    )
    assert all(not r.erro for r in resultados)
    # Sem rajada: largadas espaçadas pelo delay, início só depois.
    ordenadas = sorted(largadas)
    assert ordenadas[0] - t0 >= 0.2
    assert ordenadas[1] - ordenadas[0] >= 0.15
    assert ordenadas[2] - ordenadas[1] >= 0.15
    assert all(instante - t0 >= 0.2 for _indice, instante in inicios)
    assert [texto for _i, texto in etapas_delay if texto.startswith("delay:")]


def test_indice_plano_objeto_repetido_e_sem_baixar_lote(tmp_path):
    assert not hasattr(downloader, "baixar_lote")
    assert not hasattr(downloader, "baixar_lote_sync")

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa):
            return MP3

    mesma = Faixa(id="1", titulo="Um", artista="Artista", album="Disco", album_id="9", numero=1)
    settings = Settings(
        directory=str(tmp_path), preview=True, max_workers=2, lyrics=False, check_storage=False
    )
    plano = PlanoLote(faixas=[mesma, mesma], pasta=str(tmp_path))
    etapas = []
    resultados = asyncio.run(
        baixar_plano(
            settings,
            ClientePreview(),
            plano,
            etapa=lambda indice, faixa, texto: etapas.append((indice, texto)),
        )
    )
    assert [r.posicao_lote for r in resultados] == [1, 2]
    assert sorted(indice for indice, texto in etapas if texto == "download") == [0, 1]


def test_capa_primeiro_antes_do_audio_e_timeout_nao_trava(tmp_path):
    ordem = []

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa):
            ordem.append("audio")
            return MP3

    def buscar_capas(cancelar=None):
        time.sleep(0.05)
        ordem.append("capa")
        return {"9": (b"capa", "Apple")}

    settings = Settings(
        directory=str(tmp_path), preview=True, max_workers=2, lyrics=False, check_storage=False
    )
    plano = _plano_fake(settings, tmp_path, total=3)
    resultados = asyncio.run(baixar_plano(settings, ClientePreview(), plano, buscar_capas=buscar_capas))
    assert not any(r.erro for r in resultados)
    # Capa resolvida (uma vez, álbum) antes do primeiro byte de áudio.
    assert ordem[0] == "capa" and ordem.count("capa") == 1

    # Capa demorada: prazo nomeado vence, áudio começa sem esperar.
    ordem.clear()

    def buscar_capas_lento(cancelar=None):
        time.sleep(2)
        ordem.append("capa")
        return {"9": (b"capa", "Apple")}

    plano2 = _plano_fake(settings, tmp_path / "lento", total=1)
    (tmp_path / "lento").mkdir()
    inicio = time.monotonic()
    resultados = asyncio.run(
        baixar_plano(
            settings,
            ClientePreview(),
            plano2,
            buscar_capas=buscar_capas_lento,
            prazo_capa_s=0.2,
        )
    )
    assert time.monotonic() - inicio < 1.5
    assert not resultados[0].erro
    assert ordem and ordem[0] == "audio"
    # Aviso só no teto total vencido (abandono real), não na
    # espera inicial: presetar ali escondia o motivo do fallback.
    assert plano2.aviso_capa == "Capa: busca abandonada por demora"

    # Falha da capa não derruba o áudio.
    def buscar_capas_falha(cancelar=None):
        raise RuntimeError("sem capa")

    plano3 = _plano_fake(settings, tmp_path / "falha", total=1)
    (tmp_path / "falha").mkdir()
    resultados = asyncio.run(
        baixar_plano(settings, ClientePreview(), plano3, buscar_capas=buscar_capas_falha)
    )
    assert not resultados[0].erro
