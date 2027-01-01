"""Visual aprovado em vídeo: linha viva só quando parece travado.

Desenho atual (organização do qobuz): espera curta não polui;
a partir de 5 s (ou já, com motivo conhecido), só a transitória. Os testes do desenho
constroem a viva com ``limiar_s=0`` p/ exercitar forma/quebra sem
esperar o limiar (o limiar em si é testado no preparo).

Sequencial: barra tqdm em linha própria nasce na largada (antes
do primeiro byte) e a viva da etapa fica logo abaixo dela
(``[|] Letra: Musixmatch · 6s de 15s``), sem postfix cortado.
Paralelo: viva agregada única no fim (etapa mais antiga/travada,
pronta acima e viva embaixo), spinner ASCII, ``sem resposta``
aos ~18s, timeout ``trocando de provedor``, quebra pela guia
vertical sem cortar e árvore final idêntica ao qobuz
(Qualidade, sem ramo Capa). Nunca o silêncio do
``[01/14] Baixando: Profondo`` travado sem etapa/motivo.
"""

from __future__ import annotations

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
    barra.fechar()
    assert criadas[0].fechada and not barra.ativa


def test_viva_abaixo_da_barra_sem_postfix(capsys):
    criadas = []
    barra = _BarraSequencial(fabrica=lambda **kw: criadas.append(_BarraFalsa(**kw)) or criadas[-1])
    barra.iniciar(0)
    barra.definir_etapa("[|] Letra: Musixmatch · 6s de 15s")
    barra.atualizar(0, _prog(50))
    err = capsys.readouterr().err
    # Barra em linha própria e a viva colada abaixo dela, dentro
    # do bloco da faixa; cursor volta p/ a barra.
    assert "\r\n[|] Letra: Musixmatch · 6s de 15s\033[1A" in err.replace("\r\r\n", "\r\n")
    assert criadas[0].postfix is None  # nada no postfix cortável
    barra.fechar()
    assert criadas[0].fechada and not barra.ativa


def test_linha_viva_comeca_com_a_etapa_provedor_tempo():
    linha = _LinhaVivaEtapas(total=3, limiar_s=0.0)
    linha.provedor(1, "slide", "Musixmatch", 15, agora=100.0)
    assert linha.texto(agora=100.0) == "[|] Letra: Musixmatch · 0s de 15s"
    assert linha.texto(agora=106.0) == "[|] Letra: Musixmatch · 6s de 15s"
    assert linha.postfix(1, agora=106.0) == "Letra Musixmatch 6s de 15s"
    linha.limpar(1)
    assert linha.texto(agora=120.0) == ""  # some ao terminar


def test_linha_viva_timeout_nomeado_e_proxima_fonte():
    linha = _LinhaVivaEtapas(total=1, limiar_s=0.0)
    linha.provedor(1, "slide", "Musixmatch", 15, agora=0.0)
    linha.timeout(1, "slide", "Musixmatch", 15, agora=15.0)
    linha.provedor(1, "slide", "LRCLIB", 15, agora=15.0)
    # Timeout nomeado fica visível mesmo com a próxima fonte andando.
    assert "Musixmatch · 15s de 15s · trocando de provedor" in linha.texto(agora=16.0)
    # Depois dos 3s, vale a fonte corrente com o tempo dela.
    assert linha.texto(agora=21.0) == "[-] Letra: LRCLIB · 6s de 15s"


def test_linha_viva_paralelo_uma_so_agregada():
    linha = _LinhaVivaEtapas(total=20, limiar_s=0.0)
    linha.provedor(3, "terceira", "Musixmatch", 15, agora=0.0)
    linha.provedor(1, "primeira", "LRCLIB", 15, agora=1.0)
    linha.registrar(2, "segunda", "Capa", agora=2.0)
    texto = linha.texto(agora=10.0)
    assert texto.startswith("[|] Letra: Musixmatch · 10s de 15s")
    assert texto.endswith("· 3 esperas")  # lote inteiro numa linha só
    assert "\n" not in texto


def test_linha_viva_sequencial_nao_rouba_faixa_corrente():
    linha = _LinhaVivaEtapas(total=3, sequencial=True, limiar_s=0.0)
    linha.provedor(2, "futura", "Musixmatch", 15, agora=0.0)  # pré-busca
    assert linha.texto(agora=10.0, indice_atual=1) == ""
    assert linha.texto(agora=10.0, indice_atual=2) == "[|] Letra: Musixmatch · 10s de 15s"


def test_linha_viva_estreita_preserva_provedor_e_tempo():
    from deezer_dl.cli import _celulas, _quebrar_viva

    linha = _LinhaVivaEtapas(total=20, limiar_s=0.0)
    titulo = "um título bem longo que não cabe na tela do celular"
    linha.provedor(3, titulo, "Musixmatch", 15, agora=0.0)
    linhas = _quebrar_viva(linha.texto(agora=6.0), 40)
    assert all(sum(_celulas(c) for c in linha_fisica) <= 39 for linha_fisica in linhas)
    junto = " ".join(linha_fisica.replace("  │ ", "") for linha_fisica in linhas)
    assert "Musixmatch" in junto and "6s de 15s" in junto and titulo not in junto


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


def test_executar_plano_sequencial_barra_desde_inicio_e_viva(tmp_path, monkeypatch, capsys):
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
    assert "⬇️" in captura.err  # barra desde a largada, linha própria
    assert "Letra: Musixmatch" in captura.err  # viva da etapa embaixo
    assert "trocando de provedor" in captura.err  # timeout nomeado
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
    linha = _LinhaVivaEtapas(total=2, accent_escape="\033[35m", limiar_s=0.0)
    linha.registrar(1, "Um", "Capa", provedor="Apple", agora=0.0)
    linha.desenhar(agora=6.0)
    err = capsys.readouterr().err
    assert "\033[35m[|] Capa:\033[0m Apple · 6s" in err
    linha.desenhar(agora=6.0)  # mesmo texto: não redesenha
    assert capsys.readouterr().err == ""
    linha.limpar(1)
    linha.desenhar(agora=7.0)  # terminou: some sem pular linha
    assert capsys.readouterr().err == "\r\033[K"
    assert cli._SEPARADOR_PENDENTE is False
    assert cli._TRANSITORIA_SEPARADA is False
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
    candidata = SimpleNamespace(text="[00:01.00]verso", source="LRCLIB", synchronized=True, bilingual=False)
    monkeypatch.setattr(
        LyricsEngine, "_com_traducao_automatica", lambda self, c, b=None: SimpleNamespace(bilingual=False)
    )
    motor._com_traducao_automatica(candidata, 0.01)
    assert etapas == ["letra:buscando:Google Tradutor:0.01", "letra:timeout:Google Tradutor:0.01"]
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
        linha = _LinhaVivaEtapas(total=20, limiar_s=0.0)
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
    cortada = _truncar_visivel("[|] Letra: Musixmatch · 6s de 15s · [01/03] " + "歌" * 40, 39)
    assert sum(_celulas(c) for c in cortada) <= 39 and "Musixmatch" in cortada
    # Com accent: cabeça intacta, provedor não cede p/ título.
    linha = _LinhaVivaEtapas(total=3, accent_escape="\033[35m", limiar_s=0.0)
    linha.provedor(1, titulo, "Musixmatch", 15, agora=0.0)
    cortada = _truncar_visivel(linha.texto(agora=6.0), 39)
    assert cortada.startswith("\033[35m[|] Letra:\033[0m")
    assert "Musixmatch" in cortada and "6s de 15s" in cortada


def test_fim_busca_encerra_espera_mas_mantem_timeout():
    linha = _LinhaVivaEtapas(total=3, limiar_s=0.0)
    linha.provedor(1, "Um", "Musixmatch", 15, agora=0.0)
    linha.encerrar_fonte(1)  # pré-busca terminou antes do áudio
    assert linha.texto(agora=30.0) == ""  # sem espera fantasma
    assert linha.postfix(1, agora=30.0) == ""
    linha.timeout(1, "Um", "Musixmatch", 15, agora=30.0)
    linha.encerrar_fonte(1)
    assert "trocando de provedor" in linha.texto(agora=31.0)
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
    linha = _LinhaVivaEtapas(total=2, limiar_s=0.0)
    linha.provedor(1, "Um", "Musixmatch", 15, agora=0.0)
    linha.desenhar(agora=6.0)
    err = capsys.readouterr().err
    assert err.startswith("\r\033[K[|] Letra: Musixmatch")
    assert "\n" not in err  # viva sem branco próprio, sem permanente
    linha.desenhar(agora=6.0)
    assert capsys.readouterr().err == ""  # mesmo texto: sem spam
    linha.desenhar(agora=7.0)
    assert "7s de 15s" in capsys.readouterr().err


def test_viva_audio_travado_sem_resposta_e_spinner():
    # Caso do Eduardo: [01/14] Baixando: Profondo travado sem
    # etapa/motivo -- agora Áudio nomeado desde 0s, spinner
    # girando e ``sem resposta`` aos ~18s sem byte.
    linha = _LinhaVivaEtapas(total=14, limiar_s=0.0)
    linha.registrar(1, "Profondo", "Áudio", provedor="Deezer", agora=0.0)
    assert linha.texto(agora=0.0) == "[|] Áudio: Deezer · 0s"  # sem índice/título duplicado
    assert linha.texto(agora=0.5).startswith("[/] Áudio:")
    assert linha.texto(agora=1.0).startswith("[-] Áudio:")
    assert linha.texto(agora=1.5).startswith("[\\] Áudio:")
    assert "sem dados há 7s" in linha.texto(agora=7.0)
    assert "sem resposta" not in linha.texto(agora=17.0)
    assert linha.texto(agora=18.0) == "[|] Áudio: Deezer · 18s · sem resposta"
    # Byte novo limpa o sem-resposta (bytes fluindo não é demora).
    linha.atualizar_audio(1, "Profondo", _prog(50), agora=19.0)
    assert "sem resposta" not in linha.texto(agora=20.0)
    assert "50%" in linha.texto(agora=20.0)


def test_viva_capa_apple_e_letra_google_tradutor_nomeados():
    linha = _LinhaVivaEtapas(total=3, limiar_s=0.0)
    linha.registrar(1, "Um", "Capa", provedor="Apple", teto=30, agora=0.0)
    # Teto visível desde a largada: 12s na Apple sem prazo era o
    # "travou" da foto; agora lê ``12s de 30s`` e o fallback vem.
    assert linha.texto(agora=0.0) == "[|] Capa: Apple · 0s de 30s"
    assert linha.texto(agora=12.0) == "[|] Capa: Apple · 12s de 30s"
    assert "sem resposta" in linha.texto(agora=18.0)
    linha.encerrar_etapa(1, "Capa")
    linha.provedor(1, "Um", "Google Tradutor", 15, agora=20.0)
    assert "Letra: Google Tradutor · 0s de 15s" in linha.texto(agora=20.0)


def test_quebrar_viva_larguras_sem_cortar_nada():
    from deezer_dl.cli import _celulas, _quebrar_viva

    texto = "[|] Letra: Musixmatch · 18s de 45s · sem resposta · 3 esperas"
    for largura in (79, 60, 48, 40, 37):
        linhas = _quebrar_viva(texto, largura)
        assert all(sum(_celulas(c) for c in linha_fisica) <= largura - 1 for linha_fisica in linhas)
        junto = " ".join(linha_fisica.removeprefix("  │ ") for linha_fisica in linhas)
        assert junto == texto  # etapa/provedor/tempo/contagem inteiros
        assert all(linha_fisica.startswith("  │ ") for linha_fisica in linhas[1:])
    # CJK (2 células) e combinante nunca estouram nem abrem linha.
    for titulo_cjk in ("歌" * 30, "é" * 30, "a‍b" * 20):
        linhas = _quebrar_viva(f"[|] Áudio: {titulo_cjk} · 3s", 40)
        assert all(sum(_celulas(c) for c in linha_fisica) <= 39 for linha_fisica in linhas)
        assert titulo_cjk.replace(" ", "") in "".join(
            linha_fisica.replace("  │ ", "").replace(" ", "") for linha_fisica in linhas
        )


def test_viva_multilinha_substituicao_apaga_todas(capsys, monkeypatch):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    monkeypatch.setattr(cli, "_largura_terminal", lambda: 37)
    # O teste verifica só a limpeza da linha; o vigia global é estado externo.
    monkeypatch.setattr(cli, "_tick_vigia_demora", lambda: None)
    linha = _LinhaVivaEtapas(total=14, limiar_s=0.0)
    linha.timeout(1, "Profondo", "Google Tradutor", 15, agora=0.0)
    linha.desenhar(agora=1.0)  # trocando de provedor desce em 37 col
    err = capsys.readouterr().err
    assert "\n  │ " in err  # desceu pela guia vertical
    fisicas = err.count("\n") + 1
    linha.limpar(1)
    linha.desenhar(agora=2.0)  # terminou: apaga TODAS as físicas
    err = capsys.readouterr().err
    assert err.count("\033[K") == fisicas
    assert err.count("\033[A") == fisicas - 1


def test_permanente_substitui_viva_e_ela_repoe_embaixo(capsys, monkeypatch):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    linha = _LinhaVivaEtapas(total=2, limiar_s=0.0)
    linha.ao_repor = lambda: linha.desenhar(agora=6.0)
    monkeypatch.setattr(cli, "_LINHA_ETAPAS_ATUAL", linha)
    linha.provedor(1, "Um", "Musixmatch", 15, agora=0.0)
    linha.desenhar(agora=6.0)
    capsys.readouterr()
    cli._aviso("Capa: Deezer · Apple: sem correspondência")
    captura = capsys.readouterr()
    # Aviso permanente acima, viva da etapa de volta embaixo.
    assert "Capa: Deezer" in captura.err
    assert captura.err.index("Capa: Deezer") < captura.err.index("Letra: Musixmatch")


def test_arvore_final_40_colunas_mesma_quebra_sem_cortar(capsys, monkeypatch):
    from deezer_dl import cli
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
    from deezer_dl.ui.apresentacao import terminal

    monkeypatch.setenv("COLUMNS", "40")
    settings = Settings(directory="/tmp", lyrics=True, check_storage=False)
    faixa = Faixa(
        id="1",
        titulo="Profondo Um Título Bem Longo",
        artista="Artista",
        album="Disco",
        numero=1,
    )
    resultado = ResultadoItem(
        faixa=faixa,
        caminho="/tmp/x.flac",
        posicao_lote=1,
        qualidade_real="FLAC 24bit/192kHz",
        tamanho_bytes=25_000_000,
        tempo_download_s=8,
        letra_origem="Musixmatch · sincronizada · tradução",
    )
    cli._emitir_fecho_faixa(
        terminal(""), settings, PlanoLote(faixas=[faixa] * 14, pasta="/tmp"), resultado, total=14
    )
    saida = capsys.readouterr().out
    assert "Profondo Um Título Bem Longo" in saida.replace("\n        ", " ")
    assert "FLAC 24bit/192kHz" in saida  # qualidade inteira
    assert "─ Capa" not in saida  # sem ramo Capa, igual ao qobuz
    assert all(len(linha) <= 40 for linha in saida.splitlines())


def test_quebrar_viva_emoji_vs16_conta_duas_celulas():
    # Devin PR #46: ❤️/⬇️ exibem 2 células; contar 1 quebrava a
    # linha no terminal e a limpeza deixava resíduo.
    from deezer_dl.cli import _largura_texto, _quebrar_viva

    assert _largura_texto("❤️") == 2 and _largura_texto("⬇️") == 2
    assert _largura_texto("歌") == 2 and _largura_texto("é") == 1
    texto = "[|] Áudio: " + "❤️" * 12 + " · 18s · sem resposta"
    linhas = _quebrar_viva(texto, 40)
    assert all(_largura_texto(linha_fisica) <= 39 for linha_fisica in linhas)
    junto = " ".join(linha_fisica.removeprefix("  │ ") for linha_fisica in linhas)
    assert junto == texto


def test_viva_apple_andando_com_laco_do_plano_bloqueado(tmp_path, monkeypatch, capsys):
    # Vídeo do Eduardo (2026-12-27): ``[/] Capa: Apple · 2s de
    # 30s`` congelado no a-Shell. O redesenho dependia só da
    # tarefa assíncrona do plano; laço ocupado/bloqueado (ou o
    # vigia de demora na frente) e spinner/tempo não andavam,
    # mesmo com a busca Apple viva em fio daemon. O relógio
    # próprio da viva ticka fora do laço: aqui o plano bloqueia
    # o laço por >2s sem chamar tick nenhum e a viva avança.
    import argparse
    import re
    import time

    from deezer_dl import cli
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    faixas = [Faixa(id="1", titulo="Um", artista="Artista", album="Disco", numero=1)]
    settings = Settings(directory=str(tmp_path), max_workers=1, lyrics=False, check_storage=False)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))

    async def baixar_fake(settings_, cliente, plano_, **kw):
        faixa = plano_.faixas[0]
        kw["inicio"](0, faixa)
        kw["etapa"](0, faixa, "capa")  # Capa: Apple · 0s de 30s
        time.sleep(2.3)  # laço bloqueado: nenhum tick assíncrono roda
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
    err = capsys.readouterr().err
    tempos = [int(t) for t in re.findall(r"Capa: Apple · (\d+)s de 30s", err)]
    assert tempos and max(tempos) >= 2, tempos  # contador andou, não congelou
    quadros = set(re.findall(r"\[([|/\\-])\] Capa: Apple", err))
    assert len(quadros) >= 3, quadros  # spinner girou


def test_aviso_capa_agrega_fallback_e_reserva_playlist():
    from deezer_dl import cli
    from deezer_dl.cli.atalho import _letra_curta

    # Playlist com vários álbuns: um aviso só, motivos e contagem
    # -- antes só o primeiro fallback aparecia, o resto era mudo.
    capas = {
        "a": (b"x", "Deezer (Apple: sem resposta em 15s)"),
        "b": (b"y", "Deezer (Apple: sem correspondência)"),
        "c": (b"z", "Apple Music HQ"),
    }
    aviso = cli._aviso_capa_busca(capas, [])
    assert aviso == "Capa: Deezer · Apple: sem resposta em 15s; sem correspondência (2 álbuns)"
    # Reserva Deezer da playlist após Apple tentada também avisa.
    assert (
        cli._aviso_capa_busca({"a": (b"x", "Deezer")}, [], reserva_deezer=True, apple_tentada=True)
        == "Capa: Deezer · Apple: sem capa utilizável"
    )
    # Deezer como fonte escolhida: reserva não é fallback, sem aviso.
    assert cli._aviso_capa_busca({"a": (b"x", "Deezer")}, [], reserva_deezer=True) == ""
    # Abandono soma ao fallback entregue, sem esconder o motivo.
    assert cli._aviso_capa_busca(capas, ["Capa: busca abandonada por demora"]).endswith(
        "; busca abandonada por demora"
    )
    assert cli._aviso_capa_busca({}, []) == "Capa: nenhuma encontrada"
    # Letra Deezer bilíngue curta no Atalho/resumo, qualquer grafia.
    assert _letra_curta("Deezer · sincronizada · tradução humana no mesmo campo LYRICS") == (
        "Deezer sincronizada bilíngue"
    )
    assert _letra_curta("Deezer · sincronizadas · BILINGUAL") == "Deezer sincronizada bilíngue"


def test_linha_viva_encerrada_nao_redesenha_tick_tardio(capsys, monkeypatch):
    # CI Windows 3.10 (main pós-#63): relógio de plano anterior
    # redesenhou ``Capa: Deezer · 23s`` por cima da tela seguinte.
    # Apagar é fecho definitivo: desenhar/repor tardios são no-op.
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    linha = _LinhaVivaEtapas(total=2, accent_escape="\033[35m", limiar_s=0.0)
    linha.registrar(1, "Um", "Capa", provedor="Deezer", agora=0.0)
    linha.desenhar(agora=23.0)
    assert "Capa:" in capsys.readouterr().err
    linha.apagar()
    capsys.readouterr()
    linha.desenhar(agora=24.0)  # tick tardio do relógio vazado
    linha.repor()
    assert capsys.readouterr().err == ""


def test_espera_de_demora_de_teste_anterior_nao_redesenha_ao_limpar(capsys, monkeypatch):
    """CI py3.13: ``Aguardando: Deezer · 24s`` vazava p/ este desenho.

    O vigia padrão é global: um teste anterior configurou
    escritor/``tty=True`` (``main`` no iOS simulado) e deixou uma
    espera ``baixando faixa`` aberta; ao limpar a linha viva,
    ``desenhar`` ticka o vigia e a espera velha redesenhava no
    stderr do teste seguinte. O isolamento do conftest
    (``demora_isolada``, igual ultra/tidal/qobuz) zera vigia e
    dono do bloco antes/depois de cada teste.
    """
    import sys
    from pathlib import Path

    from ultra_core import demora

    from deezer_dl import cli

    caminho = Path(__file__).resolve().parent.parent / "conftest.py"
    conftest = next(
        modulo
        for modulo in list(sys.modules.values())
        if getattr(modulo, "__file__", None)
        and Path(modulo.__file__).resolve() == caminho
        and hasattr(modulo, "demora_isolada")
    )

    # O "teste anterior": superfície iOS + espera aberta há 24 s.
    saida_velha: list[str] = []
    demora.configurar_demora(escrever=saida_velha.append, tty=True, limiar_viva=5.0)
    espera = demora.vigia_padrao().iniciar("baixando faixa", servico="Deezer", item="slide")
    espera._registro.inicio -= 24.0
    cli._definir_dono_stderr("demora")

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    with conftest.demora_isolada():
        linha = _LinhaVivaEtapas(total=2, accent_escape="\033[35m", limiar_s=0.0)
        linha.registrar(1, "Um", "Capa", provedor="Apple", agora=0.0)
        linha.desenhar(agora=6.0)
        assert "\033[35m[|] Capa:\033[0m Apple · 6s" in capsys.readouterr().err
        linha.limpar(1)
        linha.desenhar(agora=7.0)  # tick do vigia: nada velho redesenha
        assert capsys.readouterr().err == "\r\033[K"
    assert saida_velha == []
