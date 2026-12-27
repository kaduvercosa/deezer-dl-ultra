"""Visual aprovado 2026-12-26: barra sequencial desde o início e
linha viva transitória única só em demora real.

Sequencial: barra tqdm nasce na largada (antes do primeiro byte) e
a etapa demorada vai ao postfix (``Letra Musixmatch 6s de 15s``),
somando com retry/sem-dados. Paralelo: uma linha só p/ o lote
(etapa/provedor/tempo, timeout de fonte nomeado), some ao terminar
e a árvore final continua idêntica ao qobuz (Qualidade, sem Capa).
"""

from __future__ import annotations

import time

from deezer_dl.cli import _BarraSequencial, _LinhaVivaEtapas, _truncar_visivel
from deezer_dl.downloads.transferencia import ProgressoTransferencia
from deezer_dl.letras import servico


class _BarraFalsa:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.total = kwargs.get("total", 0)
        self.n = 0
        self.postfix = None
        self.fechada = False
        self.refreshes = 0

    def update(self, delta):
        self.n += delta

    def set_postfix_str(self, texto, refresh=True):
        self.postfix = texto

    def refresh(self):
        self.refreshes += 1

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


def test_barra_nasce_na_largada_antes_do_primeiro_byte():
    criadas = []
    barra = _BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.iniciar(0)
    assert len(criadas) == 1 and barra.ativa and barra.indice == 0
    assert criadas[0].refreshes >= 1  # desenhada já, sem esperar byte
    barra.iniciar(0)  # mesma faixa: não recria
    assert len(criadas) == 1
    # Sem byte há >= 5s (existente/capa/letra), postfix avisa.
    barra._ultimo_byte = time.monotonic() - 6
    barra.vigiar_sem_dados()
    assert criadas[0].postfix == "sem dados há 6s"
    barra.fechar()
    assert criadas[0].fechada and not barra.ativa


def test_postfix_soma_retry_etapa_e_sem_dados():
    criadas = []
    barra = _BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.iniciar(0)
    barra.atualizar(0, _prog(10, estado="aguardando", motivo="HTTP 429", tentativa=2))
    barra.definir_etapa("Letra Musixmatch 6s de 15s")
    barra._ultimo_byte = time.monotonic() - 7
    barra.vigiar_sem_dados()
    assert criadas[0].postfix == "HTTP 429 · tentativa 2/4 · Letra Musixmatch 6s de 15s · sem dados há 7s"
    # Byte novo limpa sem-dados/retry, etapa demorada continua.
    barra.atualizar(0, _prog(50))
    barra.vigiar_sem_dados()
    assert criadas[0].postfix == "Letra Musixmatch 6s de 15s"
    barra.definir_etapa("")
    assert criadas[0].postfix == ""
    barra.fechar()


def test_linha_viva_so_demora_real_com_etapa_provedor_tempo():
    linha = _LinhaVivaEtapas(total=3)
    linha.provedor(1, "slide", "Musixmatch", 15, agora=100.0)
    assert linha.texto(agora=104.9) == ""  # < 5s: nada aparece
    assert linha.texto(agora=106.0) == "[*] Letra: Musixmatch · 6s de 15s · [01/03] slide"
    assert linha.postfix(1, agora=106.0) == "Letra Musixmatch 6s de 15s"
    linha.limpar(1)
    assert linha.texto(agora=120.0) == ""  # some ao terminar


def test_linha_viva_timeout_nomeado_e_proxima_fonte():
    linha = _LinhaVivaEtapas(total=1)
    linha.provedor(1, "slide", "Musixmatch", 15, agora=0.0)
    linha.timeout(1, "slide", "Musixmatch", 15, agora=15.0)
    linha.provedor(1, "slide", "LRCLIB", 15, agora=15.0)
    # Timeout nomeado fica visível mesmo com a próxima fonte andando.
    assert "Musixmatch tempo esgotado (15s)" in linha.texto(agora=16.0)
    # Depois dos 3s, vale a fonte corrente com o tempo dela.
    assert linha.texto(agora=21.0) == "[*] Letra: LRCLIB · 6s de 15s · [01/01] slide"


def test_linha_viva_paralelo_uma_so_agregada():
    linha = _LinhaVivaEtapas(total=20)
    linha.provedor(3, "terceira", "Musixmatch", 15, agora=0.0)
    linha.provedor(1, "primeira", "LRCLIB", 15, agora=1.0)
    linha.registrar(2, "segunda", "Capa", agora=2.0)
    texto = linha.texto(agora=10.0)
    assert texto.startswith("[*] Letra: Musixmatch · 10s de 15s · [03/20] terceira")
    assert texto.endswith("· 3 esperas")  # lote inteiro numa linha só
    assert "\n" not in texto


def test_linha_viva_sequencial_nao_rouba_faixa_corrente():
    linha = _LinhaVivaEtapas(total=3, sequencial=True)
    linha.provedor(2, "futura", "Musixmatch", 15, agora=0.0)  # pré-busca
    assert linha.texto(agora=10.0, indice_atual=1) == ""
    assert "futura" in linha.texto(agora=10.0, indice_atual=2)


def test_linha_viva_estreita_preserva_provedor_e_tempo():
    linha = _LinhaVivaEtapas(total=20)
    linha.provedor(3, "um título bem longo que não cabe na tela do celular", "Musixmatch", 15, agora=0.0)
    cortada = _truncar_visivel(linha.texto(agora=6.0), 37)
    assert len(cortada.replace("\033[0m", "")) <= 37
    assert "Musixmatch" in cortada and "6s de 15s" in cortada


def test_motor_nomeia_fonte_e_timeout(monkeypatch):
    from ultra_core.letras.engine import LyricsEngine

    motor = object.__new__(servico.MotorLetras)
    etapas: list[str] = []
    motor.definir_etapa(etapas.append)

    monkeypatch.setattr(LyricsEngine, "_consultar_fonte", lambda self, nome, q, b: None)
    # Fonte rápida sem candidata: só o buscando, sem timeout falso.
    assert motor._consultar_fonte("_provider_musixmatch", None, 15.0) is None
    assert etapas == ["letra:buscando:Musixmatch:15"]
    # Orçamento vencido sem candidata: timeout nomeado.
    assert motor._consultar_fonte("_provider_lrclib", None, 0.01) is None
    assert etapas[-1] == "letra:timeout:LRCLIB:0.01"
    # Candidata entregue nunca vira timeout.
    monkeypatch.setattr(LyricsEngine, "_consultar_fonte", lambda self, nome, q, b: object())
    assert motor._consultar_fonte("_provider_unison", None, 0.01) is not None
    assert not etapas[-1].startswith("letra:timeout")


def test_executar_plano_sequencial_barra_desde_inicio_e_postfix(tmp_path, monkeypatch, capsys):
    import argparse

    from deezer_dl import cli
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    faixas = [Faixa(id="1", titulo="Um", artista="Artista", album="Disco", numero=1)]
    settings = Settings(directory=str(tmp_path), max_workers=1, lyrics=True, check_storage=False)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    monkeypatch.setattr(cli._LinhaVivaEtapas, "LIMIAR_S", 0.0)

    async def baixar_fake(settings_, cliente, plano_, **kw):
        faixa = plano_.faixas[0]
        kw["inicio"](0, faixa)  # barra nasce aqui, sem nenhum byte
        kw["etapa"](0, faixa, "letra:buscando:Musixmatch:15")
        kw["tick_progresso"]()
        kw["etapa"](0, faixa, "letra:timeout:Musixmatch:15")
        kw["tick_progresso"]()
        kw["progresso_download"](0, faixa, _prog(100, estado="concluido"))
        kw["etapa"](0, faixa, "letra: LRCLIB|sincronizada")
        resultado = ResultadoItem(
            faixa=faixa, caminho=str(tmp_path / "0.flac"), posicao_lote=1, qualidade_real="FLAC 16/44.1"
        )
        kw["progresso"](resultado)
        kw["concluido"](resultado)
        return [resultado]

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=True, no_m3u=True)
    assert cli._executar_plano(args, settings, object(), plano, titulo="Disco", subtitulo="Artista") == 0
    captura = capsys.readouterr()
    assert "⬇️" in captura.err  # barra desde a largada
    assert "Letra Musixmatch" in captura.err  # etapa no postfix
    assert "tempo esgotado (15s)" in captura.err  # timeout nomeado
    assert "Qualidade" in captura.out and "─ Capa" not in captura.out


def test_executar_plano_paralelo_linha_unica_e_some(tmp_path, monkeypatch, capsys):
    import argparse

    from deezer_dl import cli
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    faixas = [
        Faixa(id=str(i), titulo=f"Faixa{i}", artista="Artista", album="Disco", numero=i) for i in (1, 2)
    ]
    settings = Settings(directory=str(tmp_path), max_workers=3, lyrics=True, check_storage=False)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    monkeypatch.setattr(cli._LinhaVivaEtapas, "LIMIAR_S", 0.0)

    async def baixar_fake(settings_, cliente, plano_, **kw):
        resultados = []
        for indice, faixa in enumerate(plano_.faixas):
            kw["inicio"](indice, faixa)
            kw["etapa"](indice, faixa, "letra:buscando:Musixmatch:15")
        kw["tick_progresso"]()
        for indice, faixa in enumerate(plano_.faixas):
            kw["etapa"](indice, faixa, "letra: LRCLIB|sincronizada")
            resultado = ResultadoItem(
                faixa=faixa,
                caminho=str(tmp_path / f"{indice}.flac"),
                posicao_lote=indice + 1,
                qualidade_real="FLAC 16/44.1",
            )
            kw["progresso"](resultado)
            kw["concluido"](resultado)
            resultados.append(resultado)
        kw["tick_progresso"]()
        return resultados

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    args = argparse.Namespace(dry_run=False, atalho=False, no_sentinel=True, no_m3u=True)
    assert cli._executar_plano(args, settings, object(), plano, titulo="Disco", subtitulo="Artista") == 0
    captura = capsys.readouterr()
    assert "Letra:" in captura.err and "Musixmatch" in captura.err and "2 esperas" in captura.err
    assert "⬇️" not in captura.err  # paralelo sem barra
    # Linha viva some: última escrita transitória é o apagar.
    assert captura.err.rstrip().endswith("\r\033[K") or "\r\033[K" in captura.err
    assert "Qualidade" in captura.out and "─ Capa" not in captura.out


def test_linha_viva_desenha_some_e_accent_so_no_rotulo(capsys, monkeypatch):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    linha = _LinhaVivaEtapas(total=2, accent_escape="\033[35m")
    linha.registrar(1, "Um", "Capa", agora=0.0)
    linha.desenhar(agora=6.0)
    err = capsys.readouterr().err
    assert "\033[35m[*] Capa:\033[0m 6s · [01/02] Um" in err
    linha.desenhar(agora=6.0)  # mesmo texto: não redesenha
    assert capsys.readouterr().err == ""
    linha.limpar(1)
    linha.desenhar(agora=7.0)  # terminou: linha some
    assert capsys.readouterr().err == "\r\033[K"
    linha.apagar()  # já apagada: nada
    assert capsys.readouterr().err == ""


def test_etapa_motor_atualiza_vigia_com_provedor_e_timeout():
    from deezer_dl.api.models import Faixa

    faixa = Faixa(id="1", titulo="Um", artista="Artista")
    atualizacoes = []

    class Espera:
        def atualizar(self, **kw):
            atualizacoes.append(kw)

    etapas: list[str] = []
    emitir = servico._etapa_motor(etapas.append, faixa, [Espera()])
    emitir("letra:buscando:Musixmatch:15")
    emitir("letra:timeout:Musixmatch:15")
    assert etapas == ["letra:buscando:Musixmatch:15", "letra:timeout:Musixmatch:15"]
    assert atualizacoes[0] == {"operacao": "Letra", "servico": "Musixmatch", "item": "Um · de 15s"}
    assert atualizacoes[1]["operacao"] == "Letra (tempo esgotado)"
    # Retroativo sem etapa do plano: vigia nomeado mesmo assim.
    servico._etapa_motor(None, faixa, [Espera()])("letra:buscando:LRCLIB:15")
    assert atualizacoes[-1]["servico"] == "LRCLIB"


def test_motor_traducao_google_nomeada_e_excecao_timeout(monkeypatch):
    from types import SimpleNamespace

    from ultra_core.letras.engine import LyricsEngine

    motor = object.__new__(servico.MotorLetras)
    motor.settings = SimpleNamespace(lyrics_auto_translation=True)
    etapas: list[str] = []
    motor.definir_etapa(etapas.append)
    candidata = SimpleNamespace(bilingual=False)
    monkeypatch.setattr(
        LyricsEngine, "_com_traducao_automatica", lambda self, c, b=None: SimpleNamespace(bilingual=False)
    )
    motor._com_traducao_automatica(candidata, 0.01)
    assert etapas == ["letra:buscando:Google (tradução):0.01", "letra:timeout:Google (tradução):0.01"]
    # Tradução desligada: sem evento (nada está esperando).
    motor.settings = SimpleNamespace(lyrics_auto_translation=False)
    motor._com_traducao_automatica(candidata, 0.01)
    assert len(etapas) == 2

    def explode(self, nome, q, b):
        raise TimeoutError("fonte estourou")

    monkeypatch.setattr(LyricsEngine, "_consultar_fonte", explode)
    try:
        motor._consultar_fonte("_provider_musixmatch", None, 0.01)
    except TimeoutError:
        pass
    assert etapas[-1] == "letra:timeout:Musixmatch:0.01"


def test_truncar_estreito_preserva_etapa_provedor_tempo_contagem():
    from deezer_dl.cli import _celulas

    titulo = "Um Título Extremamente Longo Que Não Cabe No iPhone De Jeito Nenhum"
    for largura in (79, 60, 48, 40, 37):
        linha = _LinhaVivaEtapas(total=20)
        linha.provedor(3, titulo, "Musixmatch", 15, agora=0.0)
        linha.provedor(4, titulo, "LRCLIB", 15, agora=0.0)
        cortada = _truncar_visivel(linha.texto(agora=6.0), largura - 1)
        visivel = cortada.replace("\033[0m", "")
        assert sum(_celulas(c) for c in visivel) <= largura - 1  # nunca última coluna
        assert "Letra:" in cortada and "Musixmatch" in cortada
        assert "6s de 15s" in cortada
        if largura >= 48:  # em 32 etapa+tempo já ocupam a linha
            assert "2 esperas" in cortada
        assert "\n" not in cortada
    # CJK conta 2 células; combinante/ZWJ não contam.
    assert _celulas("歌") == 2 and _celulas("́") == 0 and _celulas("‍") == 0
    cortada = _truncar_visivel("[*] Letra: Musixmatch · 6s de 15s · [01/03] " + "歌" * 40, 39)
    assert sum(_celulas(c) for c in cortada) <= 39 and "Musixmatch" in cortada
    # Com accent: cabeça intacta, provedor não cede p/ título.
    linha = _LinhaVivaEtapas(total=3, accent_escape="\033[35m")
    linha.provedor(1, titulo, "Musixmatch", 15, agora=0.0)
    cortada = _truncar_visivel(linha.texto(agora=6.0), 39)
    assert cortada.startswith("\033[35m[*] Letra:\033[0m")
    assert "Musixmatch" in cortada and "6s de 15s" in cortada


def test_fim_busca_encerra_espera_mas_mantem_timeout():
    linha = _LinhaVivaEtapas(total=3)
    linha.provedor(1, "Um", "Musixmatch", 15, agora=0.0)
    linha.encerrar_fonte(1)  # pré-busca terminou antes do áudio
    assert linha.texto(agora=30.0) == ""  # sem espera fantasma
    assert linha.postfix(1, agora=30.0) == ""
    linha.timeout(1, "Um", "Musixmatch", 15, agora=30.0)
    linha.encerrar_fonte(1)
    assert "tempo esgotado (15s)" in linha.texto(agora=31.0)
    assert linha.texto(agora=34.0) == ""  # timeout expira, nada volta


def test_modo_demora_off_json_quiet_desliga_linha_viva(monkeypatch):
    import io
    import sys

    from deezer_dl import cli

    monkeypatch.setattr(cli.paths_mod, "eh_ios", lambda **kw: True)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    for modo in ("off", "json", "quiet", "0"):
        monkeypatch.setenv("ULTRA_CORE_DEMORA", modo)
        assert cli._terminal_vivo() is False
    monkeypatch.delenv("ULTRA_CORE_DEMORA")
    assert cli._terminal_vivo() is True


def test_linha_viva_flush_imediato_e_sem_spam(capsys, monkeypatch):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    linha = _LinhaVivaEtapas(total=2)
    linha.provedor(1, "Um", "Musixmatch", 15, agora=0.0)
    linha.desenhar(agora=6.0)
    err = capsys.readouterr().err
    assert err.startswith("\r\033[K[*] Letra: Musixmatch")
    assert "\n" not in err  # transitória, sem linha permanente
    linha.desenhar(agora=6.0)
    assert capsys.readouterr().err == ""  # mesmo texto: sem spam
    linha.desenhar(agora=7.0)
    assert "7s de 15s" in capsys.readouterr().err
