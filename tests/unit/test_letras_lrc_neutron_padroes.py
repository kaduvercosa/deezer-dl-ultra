"""LRC/Neutron e padrões: save_lrc, conversão local e bilíngue.

Padrão ``lyrics_format=lrc``/``lyrics_location=embutida``/
``lyrics_word_sync=false``/``save_lrc=false`` em Settings, tabela
(completar) e config de exemplo, preservando config existente
(``save_lrc=true`` legado sem local = ambos; ttml/ambos explícito
fica). Existente monolíngue sobe p/ bilíngue intercalada mesmo
timestamp da fonte local (sidecar .lrc, TTML, campo separado com
tempos diferentes) sem rede e sem rebaixar; ``--force`` converte
localmente quando a candidata nova não serve, alinhando tempos
diferentes do par. Fora da matriz nada é apagado.
"""

from __future__ import annotations

import os

from deezer_dl.biblioteca.local import _tags, letra_embutida
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import CHAVES_EXTRAS, Settings
from deezer_dl.letras import servico
from deezer_dl.tags.escrita import gravar_valores
from tests.unit.test_letras_so_sincronizadas_padrao import _arquivo, _faixa

_BUSCAR_E_GRAVAR_REAL = servico.buscar_e_gravar

MONO = "[00:01.00]Hello world\n[00:05.00]Goodbye world"
BILINGUE = "[00:01.000]Hello world\n[00:01.000]Ola mundo\n[00:05.000]Goodbye world\n[00:05.000]Adeus mundo"
TTML_BILINGUE = (
    "<tt xmlns='http://www.w3.org/ns/ttml' xml:lang='en'><head><metadata>"
    "<translation xml:lang='pt'><text for='l1'>Ola mundo</text>"
    "<text for='l2'>Adeus mundo</text></translation></metadata></head>"
    "<body><div><p xml:id='l1' begin='00:00:01.000'>Hello world</p>"
    "<p xml:id='l2' begin='00:00:05.000'>Goodbye world</p></div></body></tt>"
)


def _sem_rede(monkeypatch):
    class Motor:
        def fetch_and_inject(self, *args, **kwargs):
            return {"success": False, "source": None, "error": "sem rede"}

        def close(self):
            pass

    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (Motor(), None))


def test_padroes_lrc_embutida_sem_save_lrc():
    settings = Settings()
    assert (settings.lyrics_format, settings.lyrics_location) == ("lrc", "embutida")
    assert settings.lyrics_word_sync is False
    assert settings.save_lrc is False
    assert settings.only_synced_lyrics is True
    tabela = settings_mod.cfg_core.tabela_completa(CHAVES_EXTRAS)
    assert tabela["save_lrc"].padrao == "false"
    assert tabela["lyrics_format"].padrao == "lrc"
    assert tabela["lyrics_location"].padrao == "embutida"
    assert tabela["lyrics_word_sync"].padrao == "false"
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(raiz, "docs", "config.example.ini"), encoding="utf-8") as fh:
        exemplo = fh.read()
    assert "save_lrc = false" in exemplo
    assert "save_lrc = true" not in exemplo
    assert "lyrics_format = lrc" in exemplo
    assert "lyrics_location = embutida" in exemplo
    assert "lyrics_word_sync = false" in exemplo


def test_completar_nao_grava_save_lrc_true(tmp_path):
    pasta = str(tmp_path)
    with open(os.path.join(pasta, "config.ini"), "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {pasta}\n")
    settings_mod.completar(pasta)
    with open(os.path.join(pasta, "config.ini"), encoding="utf-8") as fh:
        texto = fh.read()
    assert "save_lrc = false" in texto
    assert "save_lrc = true" not in texto
    carregado = settings_mod.carregar(pasta)
    assert (carregado.lyrics_format, carregado.lyrics_location, carregado.save_lrc) == (
        "lrc",
        "embutida",
        False,
    )


def test_config_existente_preservada(tmp_path):
    casos = [
        ("save_lrc = true\n", "lrc", "ambos", True),
        ("lyrics_format = ttml\nlyrics_location = ambos\n", "ttml", "ambos", True),
        ("lyrics_format = ambos\nlyrics_location = arquivo\n", "ambos", "arquivo", True),
        ("lyrics_word_sync = true\n", "lrc", "embutida", False),
    ]
    for indice, (extra, formato, local, save_lrc) in enumerate(casos):
        pasta = tmp_path / str(indice)
        pasta.mkdir()
        with open(pasta / "config.ini", "w", encoding="utf-8") as fh:
            fh.write(f"[deezer-dl-ultra]\ndirectory = {pasta}\n{extra}")
        settings = settings_mod.carregar(str(pasta))
        assert (settings.lyrics_format, settings.lyrics_location, settings.save_lrc) == (
            formato,
            local,
            save_lrc,
        )
    # completar não muda o destino legado save_lrc=true.
    pasta = tmp_path / "legado"
    pasta.mkdir()
    with open(pasta / "config.ini", "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {pasta}\nsave_lrc = true\n")
    settings_mod.completar(str(pasta))
    assert settings_mod.carregar(str(pasta)).lyrics_location == "ambos"


def test_sidecar_bilingue_sobe_embutida_monolingue_sem_rede(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [MONO]})
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write(BILINGUE)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"] and resultado["alterada"] and resultado["bilingual"]
    assert letra_embutida(caminho) == BILINGUE
    # Sidecar fora da matriz (embutida) fica intacto.
    with open(sidecar, encoding="utf-8") as fh:
        assert fh.read() == BILINGUE
    # Idempotente: segunda passada não altera.
    resultado2 = servico.completar_letra(Settings(), _faixa(), caminho)
    assert not resultado2["alterada"]


def test_campo_separado_tempos_diferentes_intercala_mesmo_tempo(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [MONO],
            "LYRICS-PT": ["[00:01.50]Ola mundo\n[00:05.40]Adeus mundo"],
        },
    )
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"] and resultado["bilingual"]
    assert letra_embutida(caminho) == BILINGUE
    # Campo separado preservado.
    assert (_tags(caminho).get("lyrics-pt") or [""])[0].startswith("[00:01.50]")


def test_force_converte_ttml_quando_candidata_nao_serve(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS_TTML": [TTML_BILINGUE]})
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"] and resultado["bilingual"]
    assert letra_embutida(caminho) == BILINGUE
    # TTML fora da matriz LRC não é apagado.
    assert (_tags(caminho).get("lyrics_ttml") or [""])[0] == TTML_BILINGUE


def test_force_alinha_tempos_diferentes_do_par(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [
                "[00:01.00]Hello world\n[00:01.50]Ola mundo\n[00:05.00]Goodbye world\n[00:05.40]Adeus mundo"
            ],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == BILINGUE


def test_embutida_bilingue_completa_sidecar_ambos(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS_BILINGUAL": ["1"]})
    resultado = servico.completar_letra(Settings(lyrics_location="ambos"), _faixa(), caminho)
    assert resultado["success"] and resultado["alterada"]
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, encoding="utf-8") as fh:
        assert fh.read().strip() == BILINGUE
    assert letra_embutida(caminho) == BILINGUE


def test_sidecar_monolingue_completa_embutida_no_force_sem_rede(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write(MONO)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == MONO.replace(".00]", ".000]")
    with open(sidecar, encoding="utf-8") as fh:
        assert fh.read() == MONO


def test_ttml_explicito_completa_do_lrc_bilingue(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS_BILINGUAL": ["1"]})
    settings = Settings(lyrics_format="ttml", lyrics_location="embutida")
    resultado = servico.completar_letra(settings, _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"]
    ttml = (_tags(caminho).get("lyrics_ttml") or [""])[0]
    assert "Hello world" in ttml and "Ola mundo" in ttml
    # LRC fora da matriz ttml fica intacta.
    assert letra_embutida(caminho) == BILINGUE


def test_fonte_sem_sincronia_nao_gera_saida_sob_padrao(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write("verso plano\noutro verso")
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert not resultado["alterada"]
    assert letra_embutida(caminho) == ""
    with open(sidecar, encoding="utf-8") as fh:
        assert fh.read() == "verso plano\noutro verso"


WORD_SYNC = (
    "[00:01.00]<00:01.00>Hel<00:01.20>lo <00:01.40>world\n"
    "[00:01.00]<00:01.00>Ola <00:01.30>mundo\n"
    "[00:05.00]<00:05.00>Good<00:05.20>bye <00:05.40>world\n"
    "[00:05.00]<00:05.00>Adeus <00:05.30>mundo"
)


def test_force_remove_word_sync_existente_neutron_linha(tmp_path, monkeypatch):
    # Neutron não funciona letra a letra/palavra: só LRC linha por
    # linha, original/tradução no mesmo timestamp.
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [WORD_SYNC], "LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["en+pt"]},
    )
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == BILINGUE.replace(".000]", ".00]")
    assert "<00:" not in letra_embutida(caminho)


def test_conversao_sidecar_word_sync_vira_linha(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [MONO]})
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write(WORD_SYNC)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"] and resultado["bilingual"]
    assert letra_embutida(caminho) == BILINGUE


def test_word_sync_explicito_preservado(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [WORD_SYNC], "LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["en+pt"]},
    )
    settings = Settings(lyrics_word_sync=True)
    resultado = servico.completar_letra(settings, _faixa(), caminho, force=True)
    assert not resultado["alterada"]
    assert letra_embutida(caminho) == WORD_SYNC


def test_candidata_word_sync_entrega_linha_por_linha(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)

    class Motor:
        def fetch_and_inject(self, caminho_tmp, *args, **kwargs):
            gravar_valores(caminho_tmp, {"LYRICS": [WORD_SYNC]})
            return {
                "success": True,
                "source": "BiniLyrics",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "humana",
            }

        def close(self):
            pass

    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (Motor(), None))
    # conftest troca buscar_e_gravar por fake sem rede; religa o real.
    monkeypatch.setattr(servico, "buscar_e_gravar", _BUSCAR_E_GRAVAR_REAL)
    faixa = _faixa()
    faixa.duracao_segundos = 180
    resultado = servico.completar_letra(Settings(), faixa, caminho, force=True)
    assert resultado["success"], resultado
    # Marcas por palavra saem; tempos de linha da candidata ficam.
    assert letra_embutida(caminho) == BILINGUE.replace(".000]", ".00]")


def test_ttml_bilingue_nao_classifica_lrc_mono(tmp_path, monkeypatch):
    # Devin PR #84: tipo nenhuma no LRC + TTML bilíngue: conversão
    # importa a tradução do TTML, não pareia versos originais.
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [MONO],
            "LYRICS_TTML": [TTML_BILINGUE],
            "LYRICS_TRANSLATION_KIND_LRC": ["nenhuma"],
            "LYRICS_TRANSLATION_KIND_TTML": ["humana"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"], resultado
    assert letra_embutida(caminho) == BILINGUE


def test_parcial_nao_realinha_verso_sem_traducao(tmp_path, monkeypatch):
    # Devin PR #84: pares mesmo tempo + versos soltos: force não
    # antecipa o verso sem tradução p/ junto do anterior.
    caminho = _arquivo(tmp_path)
    parcial = (
        "[00:01.00]Hello world\n[00:01.00]Ola mundo\n"
        "[00:02.00]Second line\n[00:03.00]Third line\n"
        "[00:04.00]Goodbye world\n[00:04.00]Adeus mundo"
    )
    gravar_valores(caminho, {"LYRICS": [parcial], "LYRICS_BILINGUAL": ["1"]})
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert letra_embutida(caminho) == parcial


def test_sidecar_offset_e_pausa_preservados(tmp_path, monkeypatch):
    # Devin PR #84: [offset:] e pausa sem texto sobrevivem à
    # conversão sidecar -> embutida.
    caminho = _arquivo(tmp_path)
    sidecar = tmp_path / "03. Música.lrc"
    sidecar.write_text(
        "[offset:750]\n[00:01.00]Hello world\n[00:03.00]\n[00:05.00]Goodbye world",
        encoding="utf-8",
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    embutida = letra_embutida(caminho)
    assert "[offset:750]" in embutida
    assert "[00:03.000]" in embutida


def test_pausa_word_sync_nao_bloqueia_limpeza(tmp_path, monkeypatch):
    # Devin PR #84: pausa só com marca por palavra não impede
    # entregar linha por linha; a pausa fica.
    caminho = _arquivo(tmp_path)
    com_pausa = (
        "[00:01.00]<00:01.00>Hel<00:01.20>lo world\n[00:03.00]<00:03.00>\n[00:05.00]<00:05.00>Goodbye world"
    )
    gravar_valores(caminho, {"LYRICS": [com_pausa]})
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    embutida = letra_embutida(caminho)
    assert "<00:" not in embutida
    assert "[00:03.00]" in embutida


def test_download_existente_converte_bilingue_local(tmp_path, monkeypatch):
    # Devin PR #84: baixar de novo existente manual monolíngue com
    # .lrc bilíngue ao lado sobe a embutida sem rede.
    from deezer_dl.downloads import downloader

    caminho = _arquivo(tmp_path, letra=MONO)
    (tmp_path / "03. Música.lrc").write_text(BILINGUE, encoding="utf-8")
    _sem_rede(monkeypatch)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
    )
    resultado, motivo = downloader._completar_existente(
        settings,
        None,
        _faixa(),
        caminho,
        capa=None,
        capa_origem="",
        capa_pendente=None,
        apple_faixa="",
        apple_album="",
        etapa=None,
    )
    assert resultado is not None, motivo
    assert letra_embutida(caminho) == BILINGUE


def test_misto_alinha_traducao_deslocada_sem_quebrar_parcial(tmp_path, monkeypatch):
    # Devin PR #84: par alinhado + tradução deslocada com idioma
    # provado alinha; proximidade sozinha não prova tradução.
    caminho = _arquivo(tmp_path)
    misto = (
        "[00:01.00]Hello world\n[00:01.00]Ola mundo\n"
        "[00:03.00]Goodbye cruel world, I am leaving this town forever\n"
        "[00:03.30]Adeus mundo cruel, vou embora desta cidade para sempre\n"
        "[00:08.00]Final line here\n[00:08.00]Linha final aqui"
    )
    gravar_valores(caminho, {"LYRICS": [misto], "LYRICS_BILINGUAL": ["1"]})
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    embutida = letra_embutida(caminho)
    assert "[00:03.000]Goodbye cruel" in embutida
    assert "[00:03.000]Adeus mundo cruel" in embutida


def test_versos_proximos_sem_traducao_mantem_tempos(tmp_path, monkeypatch):
    # Devin PR #84: dois versos originais a 300ms entre pares
    # alinhados não viram par falso pela proximidade.
    caminho = _arquivo(tmp_path)
    parcial = (
        "[00:01.00]Hello world\n[00:01.00]Ola mundo\n"
        "[00:02.00]Second line\n[00:02.30]Third line\n"
        "[00:04.00]Goodbye world\n[00:04.00]Adeus mundo"
    )
    gravar_valores(caminho, {"LYRICS": [parcial], "LYRICS_BILINGUAL": ["1"]})
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert letra_embutida(caminho) == parcial


def test_intercalada_com_campo_separado_alinha_no_force(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    intercalada = "[00:01.00]Hello world\n[00:01.50]Ola mundo\n[00:05.00]Goodbye world\n[00:05.40]Adeus mundo"
    gravar_valores(
        caminho,
        {"LYRICS": [intercalada], "LYRICS-PT": ["[00:01.50]Ola mundo\n[00:05.40]Adeus mundo"]},
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    assert letra_embutida(caminho) == BILINGUE


def test_campo_separado_parcial_casa_por_tempo(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [MONO], "LYRICS-PT": ["[00:01.20]Ola mundo"]},
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"], resultado
    embutida = letra_embutida(caminho)
    assert "[00:01.000]Ola mundo" in embutida
    assert "Goodbye world" in embutida


def test_candidata_word_sync_arquivo_limpa_sidecar(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    sidecar = tmp_path / "03. Música.lrc"
    sidecar.write_text(WORD_SYNC, encoding="utf-8")
    settings = Settings(lyrics_location="arquivo")
    servico._remover_sincronia_palavra_entregue(settings, caminho)
    assert "<00:" not in sidecar.read_text(encoding="utf-8")


def test_intercalar_preserva_cabecalho(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": ["[ti:Musica]\n" + MONO],
            "LYRICS-PT": ["[00:01.00]Ola mundo\n[00:05.00]Adeus mundo"],
        },
    )
    assert servico.intercalar_traducao_no_campo_principal(caminho)
    assert letra_embutida(caminho).startswith("[ti:Musica]")


def test_converter_sem_arquivo_ou_desligada(tmp_path):
    assert servico.converter_letra_local(Settings(), str(tmp_path / "nada.mp3"))["alterada"] is False
    caminho = _arquivo(tmp_path, letra=MONO)
    assert servico.converter_letra_local(Settings(lyrics=False), caminho)["alterada"] is False


def test_dry_run_lyrics_anuncia_conversao_local(tmp_path):
    import argparse

    from deezer_dl import cli

    caminho = _arquivo(tmp_path, letra=MONO)
    (tmp_path / "03. Música.lrc").write_text(BILINGUE, encoding="utf-8")
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho, dry_run=True)
    assert estado == "dry-run"
    assert "letra local" in motivo


def test_vocalizacao_nao_vira_traducao_deslocada(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    parcial = (
        "[00:01.00]Hello world\n[00:01.00]Ola mundo\n"
        "[00:03.00]I am coming home\n[00:04.00]Na na\n"
        "[00:07.00]Goodbye world\n[00:07.00]Adeus mundo"
    )
    gravar_valores(caminho, {"LYRICS": [parcial], "LYRICS_BILINGUAL": ["1"]})
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert letra_embutida(caminho) == parcial


def test_idioma_gravado_alinha_mesmo_com_preferencia_outra(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    misto = (
        "[00:01.00]Hello world\n[00:01.00]Yo no quiero estar aqui porque tu no estas conmigo\n"
        "[00:03.00]Goodbye cruel world, I am leaving this town forever\n"
        "[00:03.30]Cuando el sol sale en la manana yo pienso en ti y en lo que fue\n"
        "[00:08.00]Final line here\n[00:08.00]Esta es la historia de un amor que no se puede olvidar"
    )
    gravar_valores(
        caminho,
        {"LYRICS": [misto], "LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["en+es"]},
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    assert "[00:03.000]Cuando el sol" in letra_embutida(caminho)


def test_idioma_embutida_nao_contamina_sidecar(tmp_path, monkeypatch):
    # Devin PR #84: tag en+es da embutida não rotula sidecar pt.
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [MONO], "LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["en+es"]},
    )
    (tmp_path / "03. Música.lrc").write_text(BILINGUE, encoding="utf-8")
    _sem_rede(monkeypatch)
    settings = Settings(lyrics_format="ttml")
    resultado = servico.completar_letra(settings, _faixa(), caminho)
    assert resultado["success"], resultado
    ttml = (_tags(caminho).get("lyrics_ttml") or [""])[0]
    assert "Ola mundo" in ttml
    assert 'xml:lang="pt-BR"' in ttml


def test_sidecar_espanhol_sem_origem_nao_vira_portugues(tmp_path, monkeypatch):
    caminho = _arquivo(
        tmp_path,
        letra="[00:01.00]Hello world\n[00:03.00]Goodbye cruel world, I am leaving this town forever\n[00:08.00]Final line here",
    )
    sidecar = (
        "[00:01.00]Hello world\n"
        "[00:01.00]Yo no quiero estar aqui porque tu no estas conmigo\n"
        "[00:03.00]Goodbye cruel world, I am leaving this town forever\n"
        "[00:03.30]Cuando el sol sale en la manana yo pienso en ti y en lo que fue\n"
        "[00:08.00]Final line here\n"
        "[00:08.00]Esta es la historia de un amor que no se puede olvidar"
    )
    (tmp_path / "03. Música.lrc").write_text(sidecar, encoding="utf-8")
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"], resultado
    assert resultado["language"].endswith("+es"), resultado
    assert "[00:03.000]Cuando el sol" in letra_embutida(caminho)


def test_dueto_monolingue_nao_vira_traducao(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path, letra=MONO)
    dueto = (
        "[00:01.00]Run!\n[00:01.00]I know what you did last night\n"
        "[00:03.00]Run!\n[00:04.00]You are never going to find me\n"
        "[00:05.00]Run!\n[00:05.00]I will be waiting for you all tonight"
    )
    (tmp_path / "03. Música.lrc").write_text(dueto, encoding="utf-8")
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho)
    assert letra_embutida(caminho) == MONO


def test_idioma_declarado_es_pt_nao_vira_en(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    letra = "[00:01.00]La luz\n[00:01.00]A luz\n[00:03.00]La vida\n[00:03.00]A vida"
    gravar_valores(
        caminho,
        {"LYRICS": [letra], "LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["es+pt"]},
    )
    _sem_rede(monkeypatch)
    settings = Settings(lyrics_location="ambos")
    resultado = servico.completar_letra(settings, _faixa(), caminho)
    assert resultado["success"], resultado
    tags = _tags(caminho)
    assert "lyrics-en" not in tags
    # Juntas (padrão): tradução intercalada na principal, sem
    # campo LYRICS-PT duplicado.
    assert "lyrics-pt" not in tags
    assert "A luz" in letra_embutida(caminho)


def test_dueto_refrao_repetido_sem_outra_versao_nao_promove(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    dueto = (
        "[00:01.00]Run!\n[00:01.00]I know what you did last night\n"
        "[00:03.00]Run!\n[00:04.00]You are never going to find me\n"
        "[00:05.00]Run!\n[00:05.00]I will be waiting for you all tonight"
    )
    (tmp_path / "03. Música.lrc").write_text(dueto, encoding="utf-8")
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho)
    assert letra_embutida(caminho) == ""


def test_campo_embutido_nao_sobrescreve_sidecar_outro_idioma(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [BILINGUE],
            "LYRICS-PT": ["[00:01.00]Ola mundo\n[00:05.00]Adeus mundo"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    sidecar_es = (
        "[00:01.00]Hello world\n"
        "[00:01.00]Yo no quiero estar aqui porque tu no estas conmigo\n"
        "[00:05.00]Goodbye world\n"
        "[00:05.00]Cuando el sol sale en la manana yo pienso en ti"
    )
    destino = tmp_path / "03. Música.lrc"
    destino.write_text(sidecar_es, encoding="utf-8")
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(lyrics_location="ambos"), _faixa(), caminho)
    assert destino.read_text(encoding="utf-8") == sidecar_es


def test_refrao_agrupado_confirma_traducao_cronologica(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": ["[00:01.00][00:09.00]Run away now\n[00:05.00]Stay with me"]})
    (tmp_path / "03. Música.lrc").write_text(
        "[00:01.00]Run away now\n[00:01.00]Corre para longe agora\n"
        "[00:05.00]Stay with me\n[00:05.00]Fica comigo aqui\n"
        "[00:09.00]Run away now\n[00:09.00]Corre para longe agora",
        encoding="utf-8",
    )
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho)
    assert "Corre para longe agora" in letra_embutida(caminho)


def test_dueto_ambiguo_nao_bloqueia_ttml_monolingue(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    (tmp_path / "03. Música.lrc").write_text(
        "[00:01.00]Run!\n[00:01.00]I know what you did last night\n"
        "[00:05.00]Run!\n[00:05.00]I will be waiting for you all tonight",
        encoding="utf-8",
    )
    (tmp_path / "03. Música.ttml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000" end="00:00:04.000">Hello world</p>'
        '<p begin="00:00:05.000" end="00:00:08.000">Goodbye world</p>'
        "</div></body></tt>",
        encoding="utf-8",
    )
    _sem_rede(monkeypatch)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["success"] is True
    assert "Hello world" in letra_embutida(caminho)


def test_limpeza_word_sync_preserva_tempos_com_ttml_divergente(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": ["[offset:+120]\n[00:02.00]<00:02.00>Hello <00:02.50>world\n[00:06.00]Goodbye world"]},
    )
    (tmp_path / "03. Música.ttml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000" end="00:00:04.000">Hello world</p>'
        '<p begin="00:00:05.000" end="00:00:08.000">Goodbye world</p>'
        "</div></body></tt>",
        encoding="utf-8",
    )
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho)
    embutida = letra_embutida(caminho)
    assert "[offset:+120]" in embutida and "[00:02.00]Hello world" in embutida
    assert "<00:" not in embutida


def test_force_word_sync_e_traducao_deslocada_alinha(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [
                "[offset:+100]\n[00:01.00]<00:01.00>Hello world\n[00:01.50]Olá mundo\n"
                "[00:05.00]Goodbye world\n[00:05.40]Adeus mundo"
            ],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    embutida = letra_embutida(caminho)
    assert "[offset:+100]" in embutida
    assert "[00:01.000]Hello world" in embutida and "[00:01.000]Olá mundo" in embutida
    assert "<00:" not in embutida


def test_force_sidecar_alinhado_nao_herda_tempos_embutida(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [
                "[00:01.50]Hello world\n[00:01.50]Olá mundo\n[00:05.50]Goodbye world\n[00:05.50]Adeus mundo"
            ],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    destino = tmp_path / "03. Música.lrc"
    destino.write_text(
        "[offset:+500]\n[00:01.00]<00:01.00>Hello world\n[00:01.00]Olá mundo\n"
        "[00:05.00]Goodbye world\n[00:05.00]Adeus mundo",
        encoding="utf-8",
    )
    _sem_rede(monkeypatch)
    servico.completar_letra(Settings(lyrics_location="arquivo"), _faixa(), caminho, force=True)
    texto = destino.read_text(encoding="utf-8")
    assert "[offset:+500]" in texto and "[00:01.00]Hello world" in texto
    assert "01.50" not in texto and "<00:" not in texto
