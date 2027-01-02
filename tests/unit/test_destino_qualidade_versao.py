"""DESTINO com qualidade, filename com versão, resumo principal.

Foto do Eduardo: o DESTINO do terminal saía sem qualidade mesmo a
pasta final tendo (``[FLAC 16/44.1]``) -- a pasta do plano nasce
sem etiqueta e o painel mostrava ela crua. Agora o DESTINO mostra
a qualidade prevista do catálogo/pedido (``[FLAC]``/``[FLAC 24]``/
``[MP3 320]``, sem teto 24/192 inventado) ou a sondada dos
existentes, igual à pasta final.

Filename: a versão (``VERSION``/``title_version``) vai sempre
depois do título, diferenciando Remix/Live/Acoustic, com o 🅴
como último token -- em álbum, multi-disco, playlist e template
customizado. Resumo: artista principal (sem feat.), igual à pasta.
Painel com exatamente um branco antes/depois e linha viva única
na mesma linha (conferidos aqui junto do DESTINO novo).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from deezer_dl import cli
from deezer_dl.api.cliente import faixa_de, resultado_de, resultado_de_gw
from deezer_dl.api.gateway import faixa_de_gw
from deezer_dl.api.models import Faixa, titulo_com_versao
from deezer_dl.api.referencia import Referencia
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import (
    destino_exibicao,
    nome_arquivo,
    planejar_album,
    planejar_playlist,
)
from deezer_dl.downloads.qualidade import etiqueta_prevista

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _faixa(**kwargs) -> Faixa:
    base = dict(
        id="1",
        titulo="Um",
        artista="Artista feat. Outro",
        artista_album="Artista feat. Outro",
        album="Disco",
        album_id="a1",
        numero=1,
        total_faixas=3,
        ano=2026,
    )
    base.update(kwargs)
    return Faixa(**base)


def _flac(bits: int, taxa: int) -> bytes:
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def _destino(settings, plano) -> str:
    pares = cli._pares_painel(settings, Referencia(tipo="album", id="a1"), [("Álbum", "Disco")], plano)
    return dict(pares)["Destino"]


def test_destino_mostra_qualidade_prevista_igual_pasta(tmp_path):
    casos = [
        (2, dict(filesize_flac=100), "[FLAC]"),
        (3, dict(filesize_flac_24=100), "[FLAC 24]"),  # nunca 24/192 por teto
        (3, dict(filesize_flac=100), "[FLAC]"),
        (1, dict(filesize_mp3_320=100), "[MP3 320]"),
        (0, dict(filesize_mp3_128=100), "[MP3 128]"),
        (2, dict(), "[FLAC]"),  # API pública sem filesize: formato do tier
    ]
    for qualidade, extras, etiqueta in casos:
        settings = Settings(directory=str(tmp_path), quality=qualidade)
        plano = planejar_album(settings, None, [_faixa(**extras)])
        destino = _destino(settings, plano)
        assert destino == f"Album/Artista - Disco (2026) {etiqueta}", destino
        # Só exibição: a pasta do plano continua sem etiqueta.
        assert "[" not in os.path.basename(plano.pasta)


def test_destino_prevista_mista_lista_distintas(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=3)
    faixas = [
        _faixa(id="1", numero=1, filesize_flac_24=100),
        _faixa(id="2", numero=2, filesize_flac=100),
    ]
    plano = planejar_album(settings, None, faixas)
    assert _destino(settings, plano).endswith("[FLAC 24 · FLAC]")
    assert etiqueta_prevista(faixas, 3) == "FLAC 24 · FLAC"


def test_destino_sondada_do_existente_igual_pasta_final(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa(filesize_flac=100)
    plano = planejar_album(settings, None, [faixa])
    os.makedirs(plano.pasta)
    arquivo = os.path.join(plano.pasta, "01. Um.flac")
    with open(arquivo, "wb") as fh:
        fh.write(_flac(16, 44100))
    from mutagen.flac import FLAC

    audio = FLAC(arquivo)
    audio["DEEZER_ID"] = faixa.id
    audio.save()
    # Sondada (16/44.1), não só a prevista ([FLAC]).
    assert (
        _destino(settings, plano) == "Album/Artista - Disco (2026) [FLAC 16／44.1]"
    )  # barra fullwidth, igual ao nome da pasta


def test_destino_playlist_e_template_sem_etiqueta_ficam_reais(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    plano = planejar_playlist(settings, None, "Minha Lista", [_faixa(filesize_flac=100)])
    assert destino_exibicao(settings, plano) == plano.pasta
    settings2 = Settings(
        directory=str(tmp_path), quality=2, folder_format="{album_artist} - {album_title} ({year})"
    )
    plano2 = planejar_album(settings2, None, [_faixa(filesize_flac=100)])
    assert destino_exibicao(settings2, plano2) == plano2.pasta


def test_versao_publica_e_gateway_no_titulo():
    publica = faixa_de(
        {
            "id": 1,
            "title": "Um",
            "title_short": "Um",
            "title_version": "(Remix)",
            "artist": {"name": "Artista"},
            "album": {"title": "Disco"},
        }
    )
    assert publica.titulo == "Um (Remix)" and publica.versao == "(Remix)"
    ja_tem = faixa_de({"id": 1, "title": "Um (Remix)", "title_version": "(Remix)", "artist": {}, "album": {}})
    assert ja_tem.titulo == "Um (Remix)"  # sem duplicar
    busca = resultado_de(
        {"id": 1, "title": "Um", "title_version": "(Live)", "artist": {"name": "A"}, "album": {}},
        "track",
    )
    assert busca.titulo == "Um (Live)" and busca.versao == "(Live)"
    gw = faixa_de_gw(
        {"SNG_ID": "1", "SNG_TITLE": "Um", "VERSION": "(Acoustic)", "ART_NAME": "A", "ALB_TITLE": "D"}
    )
    assert gw.titulo == "Um (Acoustic)" and gw.versao == "(Acoustic)"
    busca_gw = resultado_de_gw(
        {"SNG_ID": "1", "SNG_TITLE": "Um", "VERSION": "(Remix)", "ART_NAME": "A"}, "track"
    )
    assert busca_gw.titulo == "Um (Remix)" and busca_gw.versao == "(Remix)"
    assert titulo_com_versao("Um - Remix", "Remix") == "Um - Remix"
    assert titulo_com_versao("Um", "") == "Um"


def test_filename_versao_apos_titulo_explicito_final(tmp_path):
    settings = Settings(directory=str(tmp_path))
    faixa = _faixa(versao="(Remix)", explicita=True)
    assert nome_arquivo(settings, faixa) == "01. Um (Remix) 🅴"
    # Versões diferentes, nomes diferentes (sem colisão homônima).
    live = _faixa(versao="(Live)", explicita=True)
    assert nome_arquivo(settings, live) == "01. Um (Live) 🅴"
    # Multi-disco idem.
    multi = _faixa(versao="(Remix)", explicita=True, total_discos=2, disco=2)
    assert nome_arquivo(settings, multi).endswith("Um (Remix) 🅴")
    # Template customizado com sufixo: versão depois do título, 🅴 final.
    custom = Settings(directory=str(tmp_path), track_format="{track_title_base} [FLAC] {explicit}")
    assert nome_arquivo(custom, faixa) == "Um (Remix) [FLAC] 🅴"
    # Template customizado preservado: sem título/versão, fica como
    # o usuário escreveu (padrão é que traz a versão); 🅴 final.
    sem_titulo = Settings(directory=str(tmp_path), track_format="{track_number}. {artist}")
    assert nome_arquivo(sem_titulo, faixa) == "01. Artista feat. Outro 🅴"
    # Limpa: versão fica, marcador nenhum.
    limpa = _faixa(versao="(Remix)", explicita=False)
    assert nome_arquivo(settings, limpa) == "01. Um (Remix)"


def test_resumo_artista_principal_sem_feat():
    assert cli._kind_resumo("Álbum", "Artista feat. Outro -- Disco", []) == (
        "DO ÁLBUM",
        "Artista — Disco",
    )
    assert cli._kind_resumo("Faixa", "Artista feat. Outro -- Um (Remix)", []) == (
        "DA FAIXA",
        "Artista — Um (Remix)",
    )
    assert cli._kind_resumo("Playlist", "Minha Lista", []) == ("DA PLAYLIST", "Minha Lista")


def test_painel_um_branco_antes_e_depois(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("NO_COLOR", "1")
    settings = Settings(directory=str(tmp_path), quality=2, check_storage=False)
    plano = planejar_album(settings, None, [_faixa(filesize_flac=100)])
    cli._bloco_emitido = False
    cli._ultimo_branco_final = False
    print("linha anterior", flush=True)
    cli._bloco_emitido = True
    cli._emitir_painel(settings, Referencia(tipo="album", id="a1"), [("Álbum", "Disco")], plano)
    print("[01/03] Baixando: Um", flush=True)
    saida = _ANSI.sub("", capsys.readouterr().out)
    linhas = saida.splitlines()
    # Exatamente um branco entre a linha anterior e o painel, e um
    # entre o painel e o Baixando; DESTINO com a qualidade prevista.
    assert "\n\n\n" not in saida
    assert "linha anterior\n\n╭─" in saida
    assert "╰" in saida and "\n\n[01/03] Baixando: Um" in saida
    junto = " ".join(linhas)
    assert "DESTINO" in junto and "[FLAC]" in junto


def test_linha_viva_mesma_linha_vira_permanente(monkeypatch, capsys):
    # Viva única atualizando no mesmo lugar e a permanente nasce na
    # linha dela, sem branco/salto (contrato da foto 2027-01-01).
    from tests.unit.test_linha_viva_unica_demora import _preparar, _tela

    tela = _preparar(monkeypatch)
    print("[01/03] Baixando: Um", flush=True)
    linha = cli._LinhaVivaEtapas(3, limiar_s=0.0)
    monkeypatch.setattr(cli, "_LINHA_ETAPAS_ATUAL", linha)
    linha.registrar(1, "Um", "Letra", provedor="MusicBrainz", agora=100.0)
    linha.desenhar(agora=105.0)
    linha.desenhar(agora=107.0)  # atualiza na mesma linha, não soma outra
    assert sum("MusicBrainz" in texto for texto in _tela(tela.getvalue())) == 1
    cli._limpar_linha_transitoria()
    print("[01/03] └─ Concluído: Um", flush=True)
    linhas = _tela(tela.getvalue())
    assert linhas == ["[01/03] Baixando: Um", "[01/03] └─ Concluído: Um"], linhas


def test_devin108_template_com_version_nao_duplica(tmp_path):
    settings = Settings(directory=str(tmp_path), track_format="{track_number}. {track_title_base} {version}")
    assert nome_arquivo(settings, _faixa(versao="(Remix)", explicita=True)) == "01. Um (Remix) 🅴"
    # Grafia equivalente no título do catálogo não duplica.
    faixa = _faixa(titulo="Um - Remix", versao="(Remix)", explicita=True)
    # Padrão com {version}: versão do catálogo depois do título, sem duplicar.
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Um (Remix) 🅴"
    assert titulo_com_versao("Um - Remix", "(Remix)") == "Um - Remix"


def test_devin108_destino_sondada_ignora_previa(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa(filesize_flac=100)
    plano = planejar_album(settings, None, [faixa])
    previa = tmp_path / "Album" / "Artista - Disco (2026) [MP3 prévia]"
    previa.mkdir(parents=True)
    arquivo = previa / "01. Um.mp3"
    arquivo.write_bytes(b"ID3")
    from mutagen.id3 import COMM, ID3, TXXX

    tags = ID3()
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=[faixa.id]))
    tags.add(COMM(encoding=3, lang="por", desc="", text=["MP3 prévia 30s · 128 kbps"]))
    tags.save(arquivo)
    # Prévia não etiqueta o DESTINO do pedido completo: prevista FLAC.
    assert _destino(settings, plano) == "Album/Artista - Disco (2026) [FLAC]"


def test_organize_template_customizado_preservado_e_version_sem_duplicar(tmp_path):
    from deezer_dl.biblioteca.local import organizar

    origem = tmp_path / "origem"
    origem.mkdir()
    arquivo = origem / "01. Um (Remix).flac"
    arquivo.write_bytes(_flac(16, 44100))
    from mutagen.flac import FLAC

    audio = FLAC(arquivo)
    audio["TITLE"] = "Um (Remix)"
    audio["ARTIST"] = "Artista"
    audio["ALBUMARTIST"] = "Artista"
    audio["ALBUM"] = "Disco"
    audio["TRACKNUMBER"] = "1"
    audio.save()
    pares, erros = organizar(
        str(origem),
        dry_run=True,
        folder_format="{album_artist} - {album_title}",
        track_format="{track_number}. {artist}",
    )
    assert not erros
    # Customizado preservado: sem título/versão, sem recolocar.
    assert pares and pares[0][1].endswith("01. Artista.flac"), pares
    # {title} {version} sem duplicar a versão inferida do TITLE.
    pares, erros = organizar(
        str(origem),
        dry_run=True,
        folder_format="{album_artist} - {album_title}",
        track_format="{title} {version}",
    )
    assert not erros
    assert pares and pares[0][1].endswith("Um (Remix).flac"), pares


def test_devin108_versao_nao_confunde_artista_nem_feat(tmp_path):
    from deezer_dl.api.models import versao_do_titulo

    settings = Settings(directory=str(tmp_path), track_format="{track_number}. {artist}")
    faixa = _faixa(artista="Olive", versao="(Live)", explicita=False)
    # Customizado preservado; no padrão a versão vem depois do título.
    assert nome_arquivo(settings, faixa) == "01. Olive"
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Um (Live)"
    assert titulo_com_versao("Alive", "(Live)") == "Alive (Live)"
    assert versao_do_titulo("Um (feat. Oliver)") == ""
    assert versao_do_titulo("Re-Entry (Live)") == "(Live)"
    assert versao_do_titulo("Um (Live at AC/DC)") == "(Live at AC/DC)"


def test_devin108_versao_com_ano_entre_parenteses():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Um - Live (2024)") == "- Live (2024)"
    assert versao_do_titulo("Re-Entry (Live)") == "(Live)"
    assert versao_do_titulo("Um (2024)") == ""


def test_devin108_versao_ultimo_travessao():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Medley - Parte 2 - Live") == "- Live"
    assert versao_do_titulo("Um - Live (2024)") == "- Live (2024)"


def test_devin108_versao_composta():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Canção - Live - 2011 Remaster") == "- Live - 2011 Remaster"
    assert versao_do_titulo("Medley - Parte 2 - Live") == "- Live"


def test_devin108_medley_e_karaoke_with_vocals():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Medley - Radio Ga Ga - Live") == "- Live"
    assert versao_do_titulo("Tema - With Vocals Karaoke Version") == "- With Vocals Karaoke Version"
    assert versao_do_titulo("Canção - Live - 2011 Remaster") == "- Live - 2011 Remaster"


def test_devin108_with_credito_e_local_e_numero():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Tema (with The Radio Dept.)") == ""
    assert versao_do_titulo("Tema - With Vocals Karaoke Version") == "- With Vocals Karaoke Version"
    assert versao_do_titulo("Tema - Live at Wembley - 2011 Remaster") == "- Live at Wembley - 2011 Remaster"
    assert versao_do_titulo("Medley - 1999 - Live") == "- Live"
    assert versao_do_titulo("Medley - Radio Ga Ga - Live") == "- Live"


def test_devin108_live_and_let_die_spoken_intro_ano_entre():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Medley - Live and Let Die - Live") == "- Live"
    assert versao_do_titulo("Tema (With Spoken Intro)") == "(With Spoken Intro)"
    assert versao_do_titulo("Tema (with The Radio Dept.)") == ""
    assert versao_do_titulo("Tema - Live - 1986 - 2011 Remaster") == "- Live - 1986 - 2011 Remaster"
    assert versao_do_titulo("Medley - 1999 - Live") == "- Live"


def test_devin108_remix_by_e_with_orquestra():
    from deezer_dl.api.models import versao_do_titulo

    assert (
        versao_do_titulo("Tema - Remix by DJ Shadow - 2011 Remaster")
        == "- Remix by DJ Shadow - 2011 Remaster"
    )
    assert versao_do_titulo("Tema (with the London Acoustic Orchestra)") == ""
    assert versao_do_titulo("Tema (With Spoken Intro)") == "(With Spoken Intro)"
    assert versao_do_titulo("Tema - Acústico - 2011 Remaster") == "- Acústico - 2011 Remaster"


def test_devin108_with_acoustic_guitar_e_radioactive():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Tema (With Acoustic Guitar)") == "(With Acoustic Guitar)"
    assert versao_do_titulo("Tema (with the London Acoustic Orchestra)") == ""
    assert versao_do_titulo("Medley - Radioactive - Live") == "- Live"
    assert versao_do_titulo("Tema - Acústico - 2011 Remaster") == "- Acústico - 2011 Remaster"


def test_devin108_versao_remasterizada_composta():
    from deezer_dl.api.models import versao_do_titulo

    assert versao_do_titulo("Tema - Versão Remasterizada - Ao Vivo") == "- Versão Remasterizada - Ao Vivo"
    assert versao_do_titulo("Medley - Radioactive - Live") == "- Live"


def test_devin108_title_version_mantem_composta(tmp_path):
    settings = Settings(directory=str(tmp_path), track_format="{title} {version}")
    faixa = _faixa(titulo="Tema - Versão Remasterizada - Ao Vivo", versao="(Ao Vivo)", explicita=False)
    assert nome_arquivo(settings, faixa) == "Tema - Versão Remasterizada (Ao Vivo)"


def test_devin108_organize_title_version_travessao_e_barra(tmp_path):
    from mutagen.flac import FLAC

    from deezer_dl.biblioteca.local import organizar

    for titulo, esperado in [
        ("Tema - Live", "Tema - Live.flac"),
        ("Tema (Live at AC/DC)", "Tema (Live at AC／DC).flac"),
        ("Tema - Live - 2011 Remaster", "Tema - Live - 2011 Remaster.flac"),
    ]:
        origem = tmp_path / titulo.replace("/", "_")
        origem.mkdir()
        arquivo = origem / "01.flac"
        arquivo.write_bytes(_flac(16, 44100))
        audio = FLAC(arquivo)
        audio["TITLE"] = titulo
        audio["ARTIST"] = "Artista"
        audio["ALBUMARTIST"] = "Artista"
        audio["ALBUM"] = "Disco"
        audio["TRACKNUMBER"] = "1"
        audio.save()
        pares, erros = organizar(
            str(origem),
            dry_run=True,
            folder_format="{album_artist} - {album_title}",
            track_format="{title} {version}",
        )
        assert not erros
        assert pares and pares[0][1].endswith(esperado), (titulo, pares)


def test_config_padrao_com_version_e_custom_preservado(tmp_path):
    from deezer_dl.configuracao import settings as cfg

    # Padrão/example com {version} explícito depois do título.
    assert "{track_title_base} {version}" in cfg.Settings().track_format
    assert "{track_title_base} {version}" in cfg.Settings().multiple_disc_track_format
    exemplo = (Path(__file__).parents[2] / "docs" / "config.example.ini").read_text()
    assert "track_format = {track_number}. {track_title_base} {version} {explicit}" in exemplo
    faixa = _faixa(versao="(Remix)", explicita=True)
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Um (Remix) 🅴"

    # Custom existente: carregar e salvar não sobrescreve.
    pasta = tmp_path / "cfg"
    pasta.mkdir()
    caminho = pasta / cfg.NOME_CONFIG
    caminho.write_text("[deezer-dl-ultra]\ntrack_format = {track_number}. {artist}\n", encoding="utf-8")
    carregado = cfg.carregar(str(pasta))
    assert carregado.track_format == "{track_number}. {artist}"
    cfg.salvar(carregado, str(pasta))
    assert "track_format = {track_number}. {artist}" in caminho.read_text(encoding="utf-8")


def test_devin108_versao_antes_de_outro_sufixo_nao_repete(tmp_path):
    faixa = _faixa(titulo="Tema (Live) [2011 Remaster]", versao="(Live)", explicita=True)
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Tema (Live) [2011 Remaster] 🅴"
    multi = _faixa(
        titulo="Tema (Live) [2011 Remaster]",
        versao="(Live)",
        explicita=True,
        total_discos=2,
        disco=2,
    )
    assert nome_arquivo(Settings(directory=str(tmp_path)), multi).endswith("Tema (Live) [2011 Remaster] 🅴")


def test_devin108_live_and_let_die_e_template_so_version(tmp_path):
    faixa = _faixa(titulo="Live and Let Die", versao="Live", explicita=False)
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Live and Let Die Live"
    so_versao = _faixa(titulo="Tema (Live) [2011 Remaster]", versao="(Live)", explicita=False)
    settings = Settings(directory=str(tmp_path), track_format="{version}")
    assert nome_arquivo(settings, so_versao) == "(Live)"


def test_devin108_versao_travessao_com_ano_nao_duplica(tmp_path):
    faixa = _faixa(titulo="Tema - Live (2024)", versao="- Live", explicita=False)
    assert nome_arquivo(Settings(directory=str(tmp_path)), faixa) == "01. Tema - Live (2024)"
    solta = _faixa(titulo="Live and Let Die", versao="Live", explicita=False)
    assert nome_arquivo(Settings(directory=str(tmp_path)), solta) == "01. Live and Let Die Live"
