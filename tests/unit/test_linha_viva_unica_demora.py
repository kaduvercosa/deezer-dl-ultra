"""Foto 2027-01-01: duas ``Aguardando: MusicBrainz`` ao mesmo tempo.

Download da faixa 10/14 concluída e, embaixo, ``Aguardando:
MusicBrainz · 5s`` e ``· 7s`` simultâneas, com saltos grandes
entre conteúdos como se a tela apagasse quando a viva aparecia/
sumia. Causa: o escritor da demora só reconhecia a atualização
do vigia do núcleo (``\\r\\033[K<linha>``); a primeira aparição
(``\\n\\r\\033[K<linha>``) virava permanente e o apagar
(``\\r\\033[K\\n``) caía no caminho permanente, recursando no
limpar e despejando dezenas de linhas em branco.

Contrato: uma viva só p/ etapa e demora, atualizando no mesmo
lugar, sem clear/salto -- múltiplos vigias (MusicBrainz/demora/
etapas) agregados numa linha só, no a-Shell/iPad igual ao
terminal. A permanente nasce na linha da viva (``Capa salva``
no lugar de ``Capa: Apple``, ``Concluído`` no lugar da etapa),
sem ``\n`` extra; respiro (um branco) só entre blocos/painel,
nunca dentro de Baixando/Concluído.
"""

from __future__ import annotations

import io
import re
import sys

from deezer_dl import cli


class _Tela(io.StringIO):
    """stdout+stderr do a-Shell: um terminal só, cursor compartilhado."""

    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


def _tela(bruto: str) -> list[str]:
    """Tela final interpretando \\r, \\n, apagar linha e subir."""
    linhas = [""]
    linha = 0
    coluna = 0
    indice = 0
    while indice < len(bruto):
        caractere = bruto[indice]
        if caractere == "\x1b":
            casamento = re.match(r"\x1b\[([0-9;]*)([A-Za-z])", bruto[indice:])
            if casamento:
                # Cor truecolor (38;2;r;g;b) no Windows: só A/K
                # mexem no cursor, e o número é o 1º parâmetro.
                numero = int((casamento.group(1) or "1").split(";")[0] or "1")
                if casamento.group(2) == "K":
                    linhas[linha] = linhas[linha][:coluna]
                elif casamento.group(2) == "A":
                    linha = max(0, linha - numero)
                indice += casamento.end()
                continue
            indice += 1
            continue
        if caractere == "\r":
            coluna = 0
        elif caractere == "\n":
            linha += 1
            coluna = 0
            while len(linhas) <= linha:
                linhas.append("")
        else:
            atual = linhas[linha]
            if coluna >= len(atual):
                atual = atual + " " * (coluna - len(atual)) + caractere
            else:
                atual = atual[:coluna] + caractere + atual[coluna + 1 :]
            linhas[linha] = atual
            coluna += 1
        indice += 1
    resultado = [texto.rstrip() for texto in linhas]
    while resultado and not resultado[-1]:
        resultado.pop()  # linha do cursor, ainda sem conteúdo
    return resultado


def _preparar(monkeypatch) -> _Tela:
    tela = _Tela()
    monkeypatch.setattr(sys, "stdout", tela)
    monkeypatch.setattr(sys, "stderr", tela)
    monkeypatch.setattr(cli.paths_mod, "eh_ios", lambda: True)  # a-Shell/iPad
    monkeypatch.setattr(cli, "_largura_terminal", lambda: 80)
    cli._configurar_demora_da_cli(["dl", "LINK"])
    return tela


def _vigia_musicbrainz(idades: list[float]):
    from ultra_core.demora import vigia_padrao, vigiar

    contextos = []
    for idade in idades:
        contexto = vigiar("consultando MusicBrainz", servico="MusicBrainz", item="faixa")
        espera = contexto.__enter__()
        espera._registro.inicio -= idade
        contextos.append((contexto, espera))
    vigia = vigia_padrao()
    vigia._ultima_viva_em = 0.0
    return vigia, contextos


def _envelhecer(contextos, segundos: float) -> None:
    for _contexto, espera in contextos:
        espera._registro.inicio -= segundos


def _fechar(contextos) -> None:
    for contexto, _espera in contextos:
        contexto.__exit__(None, None, None)


def test_dois_vigias_musicbrainz_uma_linha_no_mesmo_lugar(monkeypatch):
    tela = _preparar(monkeypatch)
    print("[10/14] Baixando: faixa dez", flush=True)
    vigia, contextos = _vigia_musicbrainz([5.0, 3.0])
    try:
        vigia.tick()  # 5s: primeira aparição, colada no bloco
        linhas = _tela(tela.getvalue())
        assert len(linhas) == 2
        assert linhas[1].endswith("Aguardando: MusicBrainz · 5s")
        _envelhecer(contextos, 2.0)
        vigia._ultima_viva_em = 0.0
        vigia.tick()  # 7s: atualiza no mesmo lugar, nunca soma outra
        linhas = _tela(tela.getvalue())
        assert linhas[0] == "[10/14] Baixando: faixa dez"
        assert len(linhas) == 2  # sem branco interno Baixando/viva
        assert linhas[1].endswith("Aguardando: MusicBrainz · 7s")
        assert sum("Aguardando" in linha for linha in linhas) == 1

        # Faixa 10 conclui: Concluído nasce na linha da viva, sem
        # branco entre Baixando e Concluído, sem recursão nem
        # despejo de brancos; bloco fechado, a espera que continua
        # volta separada por exatamente um branco.
        antes = len(tela.getvalue())
        cli._limpar_linha_transitoria()
        print("Concluído: faixa dez", flush=True)
        cli._marcar_separador()
        cli._repor_viva_ou_demora()
        assert tela.getvalue()[antes:].count("\n") <= 4
        linhas = _tela(tela.getvalue())
        assert linhas[1] == "Concluído: faixa dez"
        assert linhas[2] == ""
        assert len(linhas) == 4
        assert linhas[3].endswith("Aguardando: MusicBrainz · 7s")
    finally:
        _fechar(contextos)


def test_capa_salva_na_linha_da_viva_e_baixando_sem_branco_interno(monkeypatch):
    tela = _preparar(monkeypatch)
    print("╭─ ÁLBUM ─╮", flush=True)
    cli._marcar_bloco_emitido()  # painel fechou: respiro entre blocos
    linha = cli._LinhaVivaEtapas(14, limiar_s=0.0)
    monkeypatch.setattr(cli, "_LINHA_ETAPAS_ATUAL", linha)
    linha.registrar(1, "capa", "Capa", provedor="Apple", agora=100.0)
    linha.desenhar(agora=106.0)
    linhas = _tela(tela.getvalue())
    assert linhas[1] == ""  # um branco depois do painel
    assert linhas[2].endswith("Capa: Apple · 6s")

    # Capa salva vira permanente na mesma linha da viva, sem pular.
    linha.encerrar_etapa(1, "Capa")
    linha.sumir()
    with cli._TRAVA_TERMINAL:
        cli._respiro()
        print("Capa salva   cover.jpg · Apple", flush=True)
        cli._marcar_separador()
    linhas = _tela(tela.getvalue())
    assert linhas[2] == "Capa salva   cover.jpg · Apple"
    assert len(linhas) == 3

    # Um branco entre blocos e Baixando; viva colada embaixo dele;
    # Concluído na linha da viva, sem branco interno.
    cli._limpar_linha_transitoria()
    print("[01/14] Baixando: faixa um", flush=True)
    linha.registrar(1, "faixa um", "Áudio", provedor="Deezer", agora=200.0)
    linha.desenhar(agora=206.0)
    linhas = _tela(tela.getvalue())
    assert linhas[3] == ""
    assert linhas[4] == "[01/14] Baixando: faixa um"
    assert "Áudio: Deezer · 6s" in linhas[5]
    cli._limpar_linha_transitoria()
    print("Concluído: faixa um", flush=True)
    linhas = _tela(tela.getvalue())
    assert linhas[4] == "[01/14] Baixando: faixa um"
    assert linhas[5] == "Concluído: faixa um"
    assert len(linhas) == 6


def test_demora_some_e_volta_no_mesmo_lugar_sem_salto(monkeypatch):
    tela = _preparar(monkeypatch)
    print("[01/14] Baixando: faixa um", flush=True)
    vigia, contextos = _vigia_musicbrainz([6.0])
    vigia.tick()
    assert len(_tela(tela.getvalue())) == 2
    _fechar(contextos)  # espera terminou: viva some sem pular linha
    assert _tela(tela.getvalue()) == ["[01/14] Baixando: faixa um"]
    assert cli._SEPARADOR_PENDENTE is False
    assert cli._TRANSITORIA_SEPARADA is False

    vigia, contextos = _vigia_musicbrainz([6.0])
    try:
        vigia.tick()  # volta no mesmo lugar, sem somar branco
        linhas = _tela(tela.getvalue())
        assert len(linhas) == 2
        assert linhas[1].endswith("Aguardando: MusicBrainz · 6s")
    finally:
        _fechar(contextos)
    # Permanente nasce na linha que a viva deixou.
    cli._limpar_linha_transitoria()
    print("Concluído: faixa um", flush=True)
    assert _tela(tela.getvalue()) == ["[01/14] Baixando: faixa um", "Concluído: faixa um"]


def test_etapa_e_demora_entregam_a_mesma_linha(monkeypatch):
    tela = _preparar(monkeypatch)
    print("[03/14] Baixando: faixa três", flush=True)
    linha = cli._LinhaVivaEtapas(14, limiar_s=0.0)
    linha.ao_repor = linha.desenhar
    monkeypatch.setattr(cli, "_LINHA_ETAPAS_ATUAL", linha)
    linha.registrar(3, "faixa três", "Tags", provedor="MusicBrainz", agora=100.0)
    linha.desenhar(agora=106.0)
    linha.desenhar(agora=108.0)  # tick seguinte: mesmo lugar/forma
    linhas = _tela(tela.getvalue())
    assert len(linhas) == 2
    assert linhas[1].endswith("Tags: MusicBrainz · 8s")

    # Vigia de demora devido não disputa com a etapa dona...
    vigia, contextos = _vigia_musicbrainz([9.0])
    try:
        vigia.tick()
        linhas = _tela(tela.getvalue())
        assert len(linhas) == 2 and "Tags:" in linhas[1]
        # ...e ao encerrar a etapa, assume a mesma linha no lugar.
        linha.limpar(3)
        linha.desenhar(agora=109.0)
        linhas = _tela(tela.getvalue())
        assert len(linhas) == 2
        assert linhas[1].endswith("Aguardando: MusicBrainz · 9s")
        # Aviso permanente na linha da viva; ela volta colada embaixo.
        cli._aviso("Capa: Deezer · Apple: sem correspondência")
        linhas = _tela(tela.getvalue())
        assert "Capa: Deezer" in linhas[1]
        assert len(linhas) == 3
        assert linhas[2].endswith("Aguardando: MusicBrainz · 9s")
    finally:
        _fechar(contextos)


def test_apagar_da_demora_nao_apaga_etapa(monkeypatch):
    tela = _preparar(monkeypatch)
    print("[02/14] Baixando: faixa dois", flush=True)
    vigia, contextos = _vigia_musicbrainz([6.0])
    vigia.tick()
    linha = cli._LinhaVivaEtapas(14, limiar_s=0.0)
    monkeypatch.setattr(cli, "_LINHA_ETAPAS_ATUAL", linha)
    linha.registrar(2, "faixa dois", "Letra", provedor="Musixmatch", agora=100.0)
    linha.desenhar(agora=106.0)  # etapa sobrescreve a linha da demora
    _fechar(contextos)  # apagar do núcleo: linha é da etapa, fica
    linhas = _tela(tela.getvalue())
    assert len(linhas) == 2
    assert linhas[1].endswith("Letra: Musixmatch · 6s")


def test_permanente_retroativa_nao_deixa_viva_orfa(monkeypatch):
    tela = _preparar(monkeypatch)
    print("[04/14] Baixando: faixa quatro", flush=True)
    vigia, contextos = _vigia_musicbrainz([6.0])
    try:
        vigia.tick()
        from deezer_dl.ui import retroativos

        retroativos.emitir("Bloco do arquivo", sem_simbolo=True)
        linhas = _tela(tela.getvalue())
        assert linhas[1] == "Bloco do arquivo"  # na linha da viva
        assert linhas[2] == ""  # bloco fechado separa a reposição
        assert len(linhas) == 4
        assert linhas[3].endswith("Aguardando: MusicBrainz · 6s")
        assert sum("Aguardando" in linha for linha in linhas) == 1
    finally:
        _fechar(contextos)


def test_vista_do_nucleo_publicado_sem_campo_nao_quebra():
    """ultra-core 0.10.8/0.10.9: vista __slots__ sem o campo novo."""

    class VistaPublicada:
        __slots__ = ("linhas",)

    class VistaNova:
        separada_do_anterior = False

    cli._marcar_vista_separada(VistaPublicada())  # não levanta
    cli._marcar_vista_separada(None)
    nova = VistaNova()
    cli._marcar_vista_separada(nova)
    assert nova.separada_do_anterior is True
