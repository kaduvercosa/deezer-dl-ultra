"""Explícito 🅴 único igual ao qobuz (fatia 🅴).

Filename/TITLE/TITLESORT com exatamente um 🅴 como último token
(álbum, faixa, playlist, multi-disco, template customizado),
limpa sem marcador mesmo com símbolo da API, busca/tracklist/
booklet com 🅴 (nunca ``[E]`` novo), advisory completo
(EXPLICIT/ITUNESADVISORY/RATING + ``rtng`` nativo no M4A), campos
do gateway/pública lidos sem inventar, enriquecimento quando o
gateway omite, existente/organize/retroativos idempotentes com
prova de identidade e ``--force`` sem rebaixar.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib

from deezer_dl import cli
from deezer_dl.api.cliente import ClienteDeezer, faixa_de, resultado_de, resultado_de_gw
from deezer_dl.api.gateway import faixa_de_gw
from deezer_dl.api.models import Album, Faixa
from deezer_dl.biblioteca.local import _tags, organizar, retag_agrupado
from deezer_dl.cli.colecoes import nome_faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import _existente, nome_arquivo, pasta_album
from deezer_dl.nucleo.explicito import (
    advisory_de_tags,
    explicito_de_status,
    limpar_marcador,
    renomear_so_marcador,
    titulo_com_marcador,
    variantes_nome,
)
from deezer_dl.tags import escrita
from tests.unit.test_devin_pr3 import _m4a_minimo
from tests.unit.test_titlesort_albumsort_exatos import _flac, _mp3


def _faixa(**kw) -> Faixa:
    base = {
        "id": "42",
        "titulo": "Um",
        "artista": "Artista",
        "artista_album": "Artista",
        "album": "Álbum",
        "album_id": "9",
        "numero": 1,
        "total_faixas": 3,
        "isrc": "BRXXX2600001",
    }
    base.update(kw)
    return Faixa(**base)


def test_helper_marcador_unico_e_status():
    assert limpar_marcador("Um 🅴 [E] 🅴") == "Um"
    assert titulo_com_marcador("Um [E]", True) == "Um 🅴"
    assert titulo_com_marcador("Um 🅴", False) == "Um"
    assert titulo_com_marcador("Um 🅴", None) == "Um"
    variantes = variantes_nome("01. Um 🅴")
    assert variantes[:3] == ["01. Um 🅴", "01. Um", "01. Um [E]"]
    assert "01. 🅴 Um" in variantes and "01. [E] Um" in variantes
    # Enum documentado: 1 explícito, 0/3 limpo, 2/6 desconhecido.
    assert explicito_de_status(1) is True
    assert explicito_de_status(3) is False
    assert explicito_de_status(2) is None
    assert explicito_de_status({"EXPLICIT_LYRICS_STATUS": 1}) is True
    assert explicito_de_status("qualquer") is None
    # Advisory nativo de outro programa é prova; limpo explícito também.
    assert advisory_de_tags({"itunesadvisory": ["1"]}) is True
    assert advisory_de_tags({"RATING": ["Explicit"]}) is True
    assert advisory_de_tags({"itunesadvisory": ["2"]}) is False
    assert advisory_de_tags({}) is None


def test_filename_album_playlist_multidisco_e_limpa(tmp_path):
    settings = Settings(directory=str(tmp_path))
    assert nome_arquivo(settings, _faixa(explicita=True)) == "01. Um 🅴"
    # Símbolo final da API não duplica nem fica na limpa.
    assert nome_arquivo(settings, _faixa(titulo="Um 🅴 [E]", explicita=True)) == "01. Um 🅴"
    assert nome_arquivo(settings, _faixa(titulo="Um 🅴", explicita=False)) == "01. Um"
    assert nome_arquivo(settings, _faixa(titulo="Um [E]", explicita=None)) == "01. Um"
    # Playlist usa o mesmo nome de faixa (marcador incluso).
    playlist = _faixa(explicita=True, playlist_id="55", playlist_titulo="Mix")
    assert nome_arquivo(settings, playlist) == "01. Um 🅴"
    # Multi-disco padrão não perde mais o marcador.
    multi = _faixa(explicita=True, disco=2, total_discos=2)
    assert nome_arquivo(settings, multi) == "2.01 - Um 🅴"
    assert nome_arquivo(settings, _faixa(explicita=False, disco=2, total_discos=2)) == "2.01 - Um"
    # Pasta com {explicit} também é 🅴, nunca [E].
    settings_pasta = Settings(directory=str(tmp_path), folder_format="{album_title} {explicit}")
    assert pasta_album(settings_pasta, _faixa(explicita=True)).endswith("Álbum 🅴")


def test_busca_tracklist_mantem_e_sem_duplicar():
    # Nome antigo do teste: a saída agora é 🅴 último token, nunca [E].
    assert nome_faixa("Um 🅴", "Artista", True) == "Um - Artista 🅴"
    assert nome_faixa("Um [E]", "Artista", None) == "Um - Artista 🅴"
    assert nome_faixa("Um", "Artista", False) == "Um - Artista"


def test_montar_tags_titulo_advisory_completo():
    tags = escrita.montar_tags(_faixa(titulo="Um [E]", explicita=True))
    assert tags["TITLE"] == ["Um 🅴"] and tags["TITLESORT"] == ["Um 🅴"]
    assert tags["EXPLICIT"] == ["1"]
    assert tags["ITUNESADVISORY"] == ["1"]
    assert tags["RATING"] == ["Explicit"]
    limpa = escrita.montar_tags(_faixa(titulo="Um 🅴", explicita=False))
    assert limpa["TITLE"] == ["Um"] and "EXPLICIT" not in limpa
    desconhecida = escrita.montar_tags(_faixa(explicita=None))
    assert desconhecida["TITLE"] == ["Um"] and "ITUNESADVISORY" not in desconhecida
    sem_toggle = escrita.montar_tags(_faixa(explicita=True), omitir=("no_explicit_tag",))
    assert "EXPLICIT" not in sem_toggle and sem_toggle["TITLE"] == ["Um 🅴"]


def test_gravar_m4a_rtng_nativo_e_leitura(tmp_path):
    caminho = _m4a_minimo(tmp_path / "a.m4a")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    from mutagen.mp4 import MP4

    audio = MP4(str(caminho))
    assert list(audio.tags["rtng"]) == [1]
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um 🅴"] and tags["titlesort"] == ["Um 🅴"]
    assert tags["itunesadvisory"] == ["1"] and tags["explicit"] == ["1"]
    assert tags["rating"] == ["Explicit"]
    assert escrita.explicita_do_arquivo(str(caminho)) is True
    # Limpa afirmada remove o rtng e o marcador.
    escrita.gravar(str(caminho), _faixa(explicita=False))
    audio = MP4(str(caminho))
    assert "rtng" not in audio.tags
    assert _tags(str(caminho))["title"] == ["Um"]


def test_so_rtng_de_outro_programa_e_prova(tmp_path):
    caminho = _m4a_minimo(tmp_path / "a.m4a")
    from mutagen.mp4 import MP4

    audio = MP4(str(caminho))
    audio.add_tags()
    audio.tags["\xa9nam"] = ["Um"]
    audio.tags["rtng"] = [1]
    audio.save()
    assert escrita.explicita_do_arquivo(str(caminho)) is True
    # Offline reconcilia do arquivo: trio completo + 🅴, idempotente.
    alterados, erros, _g = retag_agrupado(str(tmp_path))
    assert alterados == 1 and not erros
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um 🅴"] and tags["titlesort"] == ["Um 🅴"]
    assert tags["explicit"] == ["1"] and tags["rating"] == ["Explicit"]
    alterados2, erros2, _g2 = retag_agrupado(str(tmp_path))
    assert alterados2 == 0 and not erros2


def test_offline_so_rating_completa_e_limpa_remove(tmp_path):
    caminho = _flac(tmp_path / "a.flac")
    escrita.gravar_valores(
        str(caminho),
        {"TITLE": ["Um"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"], "RATING": ["Explicit"]},
    )
    alterados, erros, _g = retag_agrupado(str(tmp_path))
    assert alterados == 1 and not erros
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um 🅴"] and tags["explicit"] == ["1"]
    assert tags["itunesadvisory"] == ["1"]
    # Limpa provada (advisory limpo consistente) tira marcador e
    # resíduo; prova positiva conflitante venceria (sem rebaixar).
    escrita.gravar_valores(
        str(caminho),
        {"EXPLICIT": ["0"], "ITUNESADVISORY": ["2"], "RATING": ["Clean"]},
    )
    retag_agrupado(str(tmp_path))
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um"] and "explicit" not in tags and "rating" not in tags


def test_campos_publica_e_gateway():
    faixa = faixa_de(
        {
            "id": 1,
            "title": "Um 🅴",
            "explicit_lyrics": False,
            "explicit_content_lyrics": 1,
            "artist": {"name": "Artista"},
            "album": {"title": "Álbum [E]"},
        }
    )
    assert faixa.titulo == "Um" and faixa.album == "Álbum" and faixa.explicita is True
    editada = faixa_de({"id": 2, "title": "Um", "explicit_content_lyrics": 3})
    assert editada.explicita is False
    desconhecida = faixa_de({"id": 3, "title": "Um", "explicit_content_lyrics": 2})
    assert desconhecida.explicita is None
    album_busca = resultado_de(
        {"id": 9, "title": "Álbum", "explicit_lyrics": True, "explicit_content_lyrics": 4},
        "album",
    )
    assert album_busca.explicita is True
    gw = faixa_de_gw({"SNG_ID": "1", "SNG_TITLE": "Um [E]", "EXPLICIT_TRACK_CONTENT": 1})
    assert gw.titulo == "Um" and gw.explicita is True
    gw_dict = faixa_de_gw(
        {"SNG_ID": "1", "SNG_TITLE": "Um", "EXPLICIT_TRACK_CONTENT": {"EXPLICIT_LYRICS_STATUS": 0}}
    )
    assert gw_dict.explicita is False
    gw_sem = faixa_de_gw({"SNG_ID": "1", "SNG_TITLE": "Um"})
    assert gw_sem.explicita is None
    album_gw = resultado_de_gw({"ALB_ID": "9", "ALB_TITLE": "Álbum 🅴", "EXPLICIT_LYRICS": "1"}, "album")
    assert album_gw.titulo == "Álbum" and album_gw.explicita is True


def test_enriquecimento_gateway_omite_explicito(monkeypatch):
    cliente = ClienteDeezer(arl="arl-fake", catalog_provider="gateway,publica")
    cliente.ultima_fonte_catalogo = "gateway"
    publico = Album(
        id="9",
        titulo="Álbum",
        explicita=True,
        faixas=[_faixa(explicita=True), _faixa(id="43", explicita=False)],
    )
    monkeypatch.setattr(cliente, "_album_publico", lambda album_id: publico)
    monkeypatch.setattr(cliente, "_album_info_publica", lambda album_id: publico)
    album = Album(id="9", titulo="Álbum", faixas=[_faixa(explicita=None), _faixa(id="43")])
    enriquecido = cliente._enriquecer_album(album)
    assert enriquecido.explicita is True
    assert [f.explicita for f in enriquecido.faixas] == [True, False]
    # Faixa/playlist: explícito por ID, álbum parcial não marca todos.
    faixas = [_faixa(explicita=None), _faixa(id="43", explicita=None)]
    cliente._enriquecer_faixas(faixas)
    assert [f.explicita for f in faixas] == [True, False]

    async def _publico_async(album_id):
        return publico

    monkeypatch.setattr(cliente, "_album_publico_async", _publico_async)
    faixas_async = [_faixa(explicita=None)]
    asyncio.run(cliente._enriquecer_faixas_async(faixas_async))
    assert faixas_async[0].explicita is True


def test_existente_variantes_com_prova(tmp_path):
    caminho = _mp3(tmp_path / "01. Um [E].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    for esperado in ("01. Um 🅴", "01. Um", "01. Um [E]"):
        assert _existente(str(tmp_path), esperado, "42").endswith("01. Um [E].mp3")
    # Sem DEEZER_ID, ISRC igual prova a variante; homônimo não.
    sem_id = _mp3(tmp_path / "02. Dois.mp3")
    escrita.gravar_valores(str(sem_id), {"TITLE": ["Dois"], "ISRC": ["BRXXX2600001"]})
    assert _existente(str(tmp_path), "02. Dois 🅴", "42", faixa_isrc="BRXXX2600001")
    assert _existente(str(tmp_path), "02. Dois 🅴", "42", faixa_isrc="OUTRO") == ""
    assert _existente(str(tmp_path), "02. Dois 🅴", "42") == ""


def test_organize_marcador_do_advisory(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _flac(raiz / "01. Um [E].flac")
    escrita.gravar(
        str(caminho),
        _faixa(explicita=True, numero=1),
    )
    planejados, erros = organizar(
        str(raiz),
        dry_run=True,
        folder_format="{album_artist} - {album_title}",
        track_format="{track_number}. {track_title_base} {explicit}",
    )
    assert not erros
    destinos = [destino for _origem, destino in planejados]
    assert any(destino.endswith("01. Um 🅴.flac") for destino in destinos)
    assert not any("[E]" in destino for destino in destinos)


def test_renomear_so_marcador_protecoes(tmp_path):
    caminho = tmp_path / "01. Um [E].mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "01. Um [E].lrc").write_text("[00:01] oi", encoding="utf-8")
    (tmp_path / "playlist.m3u").write_text("01. Um [E].mp3\n", encoding="utf-8")
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and novo.endswith("01. Um 🅴.mp3")
    assert (tmp_path / "01. Um 🅴.lrc").exists()
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "01. Um 🅴.mp3\n"
    # Idempotente e desconhecido não mexe.
    assert renomear_so_marcador(novo, True) == (novo, "")
    assert renomear_so_marcador(novo, None) == (novo, "")
    # Destino existente bloqueia sem sobrescrever.
    outro = tmp_path / "02. Dois [E].mp3"
    outro.write_bytes(b"original")
    (tmp_path / "02. Dois 🅴.mp3").write_bytes(b"ocupante")
    mesmo, erro2 = renomear_so_marcador(str(outro), True)
    assert mesmo == str(outro) and "já existe" in erro2
    assert outro.read_bytes() == b"original"


class _ClienteExplicito:
    def faixa(self, faixa_id):
        return _faixa(id=faixa_id, explicita=True)


def test_tags_online_renomeia_so_marcador_idempotente(tmp_path):
    importlib.reload(cli)
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um [E].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    detalhes: dict = {}

    def _retag(alvo):
        return cli._tags_catalogo_retroativas(
            argparse.Namespace(),
            Settings(),
            str(raiz),
            [str(alvo)],
            multi=False,
            dry_run=False,
            omitir=(),
            trabalhadores=1,
            detalhes=detalhes,
            cliente=_ClienteExplicito(),
        )

    alterados, erros, _g = _retag(caminho)
    assert alterados == 1 and not erros
    novo = raiz / "01. Um 🅴.mp3"
    assert novo.exists() and not caminho.exists()
    assert any("ARQUIVO:" in diff for itens in detalhes.values() for _rel, diffs in itens for diff in diffs)
    alterados2, erros2, _g2 = _retag(novo)
    assert alterados2 == 0 and not erros2


def test_force_desconhecido_nao_rebaixa_explicito(tmp_path):
    caminho = _flac(tmp_path / "a.flac")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    # Catálogo desconhecido (None) completando/gravando não apaga.
    assert escrita.completar_tags_faltantes(str(caminho), _faixa(explicita=None)) == []
    escrita.gravar(str(caminho), _faixa(explicita=None))
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um 🅴"] and tags["explicit"] == ["1"]
    # Helper do --force de download preserva a prova antiga.
    efetiva = escrita.faixa_sem_rebaixar_explicito(_faixa(explicita=None), {"ITUNESADVISORY": ["1"]})
    assert efetiva.explicita is True


def test_undo_restaura_renomeio_tags_sidecar_e_m3u(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um [E].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    (raiz / "01. Um [E].lrc").write_text("[00:01] oi", encoding="utf-8")
    (raiz / "playlist.m3u").write_text("01. Um [E].mp3\n", encoding="utf-8")
    diario = str(tmp_path / "undo-tags.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and novo.endswith("01. Um 🅴.mp3")
    assert fechar(renomeados={str(caminho): novo}) == 1
    restaurados, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert not erros and restaurados == [str(caminho)]
    assert caminho.exists() and not (raiz / "01. Um 🅴.mp3").exists()
    assert (raiz / "01. Um [E].lrc").exists()
    assert (raiz / "playlist.m3u").read_text(encoding="utf-8") == "01. Um [E].mp3\n"
    assert _tags(str(caminho))["title"] == ["Um"]


def test_undo_pendente_recupera_renomeio_sem_mapa(tmp_path):
    # Queda dura entre renomear e fechar: pendente só tem o nome
    # antigo; a variante irmã única é reconhecida na recuperação.
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    diario = str(tmp_path / "undo-tags.jsonl")
    desfazer_mod.registrar_fechamento(diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)]))
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro
    restaurados, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert not erros and restaurados == [str(caminho)]
    assert caminho.exists() and _tags(str(caminho))["title"] == ["Um"]


def test_devin_rating_estrela_nao_e_advisory(tmp_path):
    assert advisory_de_tags({"rating": ["1"]}) is None
    assert advisory_de_tags({"rating": ["5"]}) is None
    caminho = _flac(tmp_path / "a.flac")
    escrita.gravar_valores(
        str(caminho),
        {"TITLE": ["Um"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"], "RATING": ["1"]},
    )
    alterados, erros, _g = retag_agrupado(str(tmp_path))
    assert not erros
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um"] and tags["rating"] == ["1"]


def test_devin_omitir_titulo_nao_recria(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    escrita.completar_tags_faltantes(str(caminho), _faixa(explicita=True), omitir=("no_track_title_tag",))
    # Toggle remove e o plano não recria na mesma passada nem na próxima.
    assert "title" not in _tags(str(caminho))
    assert (
        escrita.completar_tags_faltantes(str(caminho), _faixa(explicita=True), omitir=("no_track_title_tag",))
        == []
    )


def test_devin_undo_nao_apaga_sidecar_preexistente(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    (raiz / "01. Um 🅴.lrc").write_text("[00:01] preexistente", encoding="utf-8")
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro
    assert fechar(renomeados={str(caminho): novo}) == 1
    _r, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert not erros
    assert (raiz / "01. Um 🅴.lrc").read_text(encoding="utf-8") == "[00:01] preexistente"


def test_devin_recuperacao_exige_identidade(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    diario = str(tmp_path / "undo.jsonl")
    desfazer_mod.registrar_fechamento(diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)]))
    caminho.unlink()  # original sumiu; vizinha é outra gravação
    vizinha = _mp3(raiz / "01. Um 🅴.mp3")
    escrita.gravar(str(vizinha), _faixa(id="99", isrc="OUTRO0000001", explicita=True))
    restaurados, _erros = desfazer_mod.desfazer(diario, str(raiz))
    assert restaurados == [] and vizinha.exists()
    assert _tags(str(vizinha))["deezer_id"] == ["99"]


def test_devin_undo_force_nao_sobrescreve_original(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and fechar(renomeados={str(caminho): novo}) == 1
    caminho.write_bytes(b"outro audio")
    restaurados, erros = desfazer_mod.desfazer(diario, str(raiz), forcar=True)
    assert restaurados == [] and erros
    assert caminho.read_bytes() == b"outro audio"


def test_devin_upgrade_flac_nao_sobrescreve_outro_isrc(tmp_path):
    from deezer_dl.downloads.downloader import _ajustar_extensao

    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa(explicita=True)
    mp3 = _mp3(tmp_path / "01. Um.mp3")
    escrita.gravar_valores(str(mp3), {"TITLE": ["Um"], "ISRC": ["BRXXX2600001"]})
    flac_outro = _flac(tmp_path / "01. Um.flac")
    escrita.gravar_valores(str(flac_outro), {"TITLE": ["Um"], "ISRC": ["OUTRO0000001"]})
    destino = _ajustar_extensao(str(mp3), ".flac", str(tmp_path), settings, faixa)
    # Nem o FLAC de outra gravação nem o MP3 de origem como alvo.
    assert destino != str(flac_outro) and destino != str(mp3)
    assert destino.endswith(".flac")


def test_devin_destino_livre_ultimo_recurso_nao_sobrescreve(tmp_path):
    from deezer_dl.downloads.downloader import _destino_livre

    faixa = _faixa(explicita=True)
    for nome in ("01. Um 🅴", "01. Um 🅴 [42]", "01. Um 🅴 [42] (2)", "01. Um 🅴 [42] (3)", "01. Um 🅴 [42] 0"):
        arquivo = _flac(tmp_path / f"{nome}.flac")
        escrita.gravar_valores(str(arquivo), {"TITLE": ["Um"], "DEEZER_ID": ["99"]})
    destino = _destino_livre(
        str(tmp_path), "01. Um 🅴", faixa.id, set(), extensao=".flac", faixa_isrc=faixa.isrc
    )
    assert destino.endswith("01. Um [42] 1 🅴.flac")


def test_devin_destino_numerado_isrc_divergente_pula(tmp_path):
    from deezer_dl.downloads.downloader import _destino_livre

    faixa = _faixa(explicita=True)
    for nome in ("01. Um 🅴", "01. Um 🅴 [42]", "01. Um 🅴 [42] (2)", "01. Um 🅴 [42] (3)"):
        arquivo = _flac(tmp_path / f"{nome}.flac")
        escrita.gravar_valores(str(arquivo), {"TITLE": ["Um"], "DEEZER_ID": ["99"]})
    numerado = _flac(tmp_path / "01. Um 🅴 [42] 0.flac")
    escrita.gravar_valores(str(numerado), {"TITLE": ["Um"], "ISRC": ["OUTRO0000001"]})
    destino = _destino_livre(
        str(tmp_path), "01. Um 🅴", faixa.id, set(), extensao=".flac", faixa_isrc=faixa.isrc
    )
    assert destino.endswith("01. Um [42] 1 🅴.flac")


def test_devin99_renomeio_paralelo_nao_sobrescreve(tmp_path):
    import threading

    a = tmp_path / "Faixa.flac"
    b = tmp_path / "Faixa [E].flac"
    a.write_bytes(b"gravacao-a")
    b.write_bytes(b"gravacao-b")
    resultados: list[tuple[str, str]] = []
    fios = [
        threading.Thread(target=lambda p=p: resultados.append(renomear_so_marcador(str(p), True)))
        for p in (a, b)
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()
    # Um chega ao destino, o outro bloqueia: nenhuma gravação some.
    assert sorted(erro == "" for _novo, erro in resultados) == [False, True]
    conteudos = sorted(p.read_bytes() for p in tmp_path.glob("*.flac"))
    assert conteudos == [b"gravacao-a", b"gravacao-b"]
    assert (tmp_path / "Faixa 🅴.flac").exists()


def test_devin99_m3u_subpasta_acompanha_renomeio_e_undo(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "album"
    disco = raiz / "Disc 1"
    disco.mkdir(parents=True)
    caminho = _mp3(disco / "01. Um [E].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    (raiz / "playlist.m3u").write_text("Disc 1/01. Um [E].mp3\nDisc 2/01. Um [E].mp3\n", encoding="utf-8")
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and fechar(renomeados={str(caminho): novo}) == 1
    # Só a entrada que resolve p/ esta faixa muda; homônima fica.
    assert (raiz / "playlist.m3u").read_text(encoding="utf-8") == (
        "Disc 1/01. Um 🅴.mp3\nDisc 2/01. Um [E].mp3\n"
    )
    _r, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert not erros
    assert (raiz / "playlist.m3u").read_text(encoding="utf-8") == (
        "Disc 1/01. Um [E].mp3\nDisc 2/01. Um [E].mp3\n"
    )


def test_devin99_undo_nao_sobrescreve_sidecar_criado_no_original(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    (raiz / "01. Um.lrc").write_text("[00:01] original", encoding="utf-8")
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and fechar(renomeados={str(caminho): novo}) == 1
    # Edição nova do usuário no nome original do sidecar.
    (raiz / "01. Um.lrc").write_text("[00:02] edicao nova", encoding="utf-8")
    restaurados, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert restaurados == [] and erros
    assert (raiz / "01. Um.lrc").read_text(encoding="utf-8") == "[00:02] edicao nova"
    assert (raiz / "01. Um 🅴.mp3").exists()


def test_devin99_rating_estrelas_preservado(tmp_path):
    # Offline explícita: trio sem pisar na avaliação.
    caminho = _flac(tmp_path / "a.flac")
    escrita.gravar_valores(str(caminho), {"TITLE": ["Um"], "EXPLICIT": ["1"], "RATING": ["5"]})
    escrita.reconciliar_explicito_local(str(caminho))
    tags = _tags(str(caminho))
    assert tags["rating"] == ["5"] and tags["explicit"] == ["1"]
    assert tags["itunesadvisory"] == ["1"] and tags["title"] == ["Um 🅴"]
    # Offline limpa: resíduo advisory sai, avaliação fica.
    caminho2 = _flac(tmp_path / "b.flac")
    escrita.gravar_valores(
        str(caminho2),
        {"TITLE": ["Dois 🅴"], "EXPLICIT": ["0"], "RATING": ["4"]},
    )
    escrita.reconciliar_explicito_local(str(caminho2))
    tags2 = _tags(str(caminho2))
    assert tags2["rating"] == ["4"] and "explicit" not in tags2
    assert tags2["title"] == ["Dois"]
    # Catálogo explícita e limpa idem.
    caminho3 = _flac(tmp_path / "c.flac")
    escrita.gravar_valores(str(caminho3), {"RATING": ["5"]})
    escrita.gravar(str(caminho3), _faixa(explicita=True))
    assert _tags(str(caminho3))["rating"] == ["5"]
    escrita.gravar(str(caminho3), _faixa(explicita=False))
    tags3 = _tags(str(caminho3))
    assert tags3["rating"] == ["5"] and "explicit" not in tags3
    # Completar faltantes também não troca nem apaga a avaliação.
    caminho4 = _flac(tmp_path / "d.flac")
    escrita.gravar_valores(str(caminho4), {"RATING": ["3"]})
    escrita.completar_tags_faltantes(str(caminho4), _faixa(explicita=True))
    assert _tags(str(caminho4))["rating"] == ["3"]
    escrita.completar_tags_faltantes(str(caminho4), _faixa(explicita=False))
    assert _tags(str(caminho4))["rating"] == ["3"]


def test_devin99_renomeio_bloqueado_nao_conclui_checkpoint(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _mp3(raiz / "01. Um [E].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    (raiz / "01. Um 🅴.mp3").write_bytes(b"ocupante")
    concluidos: list[str] = []
    falhos: list[str] = []
    _alterados, erros, _g = cli._tags_catalogo_retroativas(
        argparse.Namespace(force=True),  # catálogo real c/ cliente falso
        Settings(),
        str(raiz),
        [str(caminho)],
        multi=False,
        dry_run=False,
        omitir=(),
        trabalhadores=1,
        detalhes={},
        cliente=_ClienteExplicito(),
        ao_processar=concluidos.append,
        ao_falhar=falhos.append,
    )
    assert erros and falhos == [str(caminho)] and concluidos == []


def test_devin99_chave_incremental_invalida_pre_explicito():
    import inspect

    fonte = inspect.getsource(cli)
    assert '"tags-explicito-unico"' in fonte
    assert '"tags-sort-exato"' not in fonte


def test_devin99_m3u_cp1252_renomeio_e_undo(tmp_path):
    from deezer_dl.biblioteca import desfazer as desfazer_mod

    raiz = tmp_path / "album"
    disco = raiz / "Disc 1"
    disco.mkdir(parents=True)
    caminho = _mp3(disco / "Canção.mp3")
    escrita.gravar(str(caminho), _faixa(explicita=False))
    (raiz / "playlist.m3u").write_bytes("Disc 1/Canção.mp3\n".encode("cp1252"))
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer_mod.registrar_fechamento(
        diario, str(raiz), desfazer_mod.snapshot_arquivos([str(caminho)])
    )
    escrita.gravar(str(caminho), _faixa(explicita=True))
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and fechar(renomeados={str(caminho): novo}) == 1
    assert (raiz / "playlist.m3u").read_text(encoding="utf-8") == "Disc 1/Canção 🅴.mp3\n"
    _r, erros = desfazer_mod.desfazer(diario, str(raiz))
    assert not erros
    assert (raiz / "playlist.m3u").read_text(encoding="utf-8") == "Disc 1/Canção.mp3\n"


def test_devin99_reversao_nao_sobrescreve_origem_recriada(tmp_path, monkeypatch):
    import os as _os

    caminho = tmp_path / "Faixa.mp3"
    caminho.write_bytes(b"audio")
    (tmp_path / "Faixa.lrc").write_text("[00:01] oi", encoding="utf-8")
    replace_real = _os.replace

    def replace_falha_sidecar(origem, alvo):
        if str(alvo).endswith(".lrc"):
            # Sincronizador recria a origem antes da falha da letra.
            caminho.write_bytes(b"recriado")
            raise PermissionError("letra aberta no editor")
        return replace_real(origem, alvo)

    monkeypatch.setattr(_os, "replace", replace_falha_sidecar)
    _novo, erro = renomear_so_marcador(str(caminho), True)
    assert "reversão incompleta" in erro
    assert caminho.read_bytes() == b"recriado"
    assert (tmp_path / "Faixa 🅴.mp3").read_bytes() == b"audio"


def test_devin99_m3u_cp932_outras_entradas_intactas(tmp_path):
    caminho = tmp_path / "Faixa.mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "ブルー.mp3").write_bytes(b"y")
    original = "Faixa.mp3\nブルー.mp3\n".encode("cp932")
    (tmp_path / "playlist.m3u").write_bytes(original)
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and novo.endswith("Faixa 🅴.mp3")
    # CP932 identificada pelas entradas em disco: arquivo inteiro
    # transcodifica p/ UTF-8, sem mojibake nem híbrido.
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "Faixa 🅴.mp3\nブルー.mp3\n"


def test_devin99_m3u_cp1252_transcodifica_inteira(tmp_path):
    caminho = tmp_path / "Faixa.mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "Canção.mp3").write_bytes(b"y")
    (tmp_path / "playlist.m3u").write_bytes("Faixa.mp3\nCanção.mp3\n".encode("cp1252"))
    _novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro
    # Um leitor só resolve as duas: arquivo inteiro em UTF-8.
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "Faixa 🅴.mp3\nCanção.mp3\n"


def test_devin99_m3u_utf8_nao_confunde_candidato_cp1252(tmp_path):
    caminho = tmp_path / "CafÃ©.mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "Café.mp3").write_bytes(b"y")
    (tmp_path / "playlist.m3u").write_text("Café.mp3\nCafÃ©.mp3\n", encoding="utf-8")
    _novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "Café.mp3\nCafÃ© 🅴.mp3\n"


def test_devin99_m3u_quebras_cr(tmp_path):
    caminho = tmp_path / "Faixa.mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "playlist.m3u").write_bytes(b"#EXTM3U\rFaixa.mp3\rOutra.mp3\r")
    _novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro
    assert (tmp_path / "playlist.m3u").read_bytes() == "#EXTM3U\rFaixa 🅴.mp3\rOutra.mp3\r".encode()


def test_devin99_retomada_nao_rouba_entrada_da_versao_limpa(tmp_path):
    limpa = tmp_path / "Faixa.mp3"
    limpa.write_bytes(b"limpa")
    explicita = tmp_path / "Faixa 🅴.mp3"
    explicita.write_bytes(b"explicita")
    (tmp_path / "playlist.m3u").write_text("Faixa.mp3\nFaixa 🅴.mp3\n", encoding="utf-8")
    novo, erro = renomear_so_marcador(str(explicita), True)
    assert not erro and novo == str(explicita)
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "Faixa.mp3\nFaixa 🅴.mp3\n"
    # Variante ausente em disco = entrada atrasada: retomada cura.
    limpa.unlink()
    (tmp_path / "playlist.m3u").write_text("Faixa.mp3\n", encoding="utf-8")
    _novo, erro2 = renomear_so_marcador(str(explicita), True)
    assert not erro2
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "Faixa 🅴.mp3\n"


# ------------------------------------------------------------------
# 🅴 sempre último token, nunca [E] novo (fatia pós-#99)


def test_helper_marcador_qualquer_posicao():
    from deezer_dl.nucleo.explicito import tem_marcador, titulo_com_marcador

    assert limpar_marcador("Um 🅴 (Remix)") == "Um (Remix)"
    assert limpar_marcador("Um [E] - Live") == "Um - Live"
    assert limpar_marcador("Um 🅴-[ISRC]") == "Um-[ISRC]"
    assert limpar_marcador("(🅴) Um") == "Um"
    assert limpar_marcador("[Encore] Um") == "[Encore] Um"
    assert not tem_marcador("X🅴Y")
    assert titulo_com_marcador("Um [E] (Remix)", True) == "Um (Remix) 🅴"
    assert titulo_com_marcador("Um 🅴 (Remix)", False) == "Um (Remix)"
    assert titulo_com_marcador("Um 🅴 (Remix)", None) == "Um (Remix)"
    assert titulo_com_marcador("🅴", True) == "🅴"


def test_filename_template_customizado_sufixo_e_sem_placeholder(tmp_path):
    faixa = _faixa(titulo="Um 🅴 (Remix)", explicita=True)
    for formato, esperado in (
        ("{track_number}. {track_title_base} {explicit} [FLAC]", "01. Um (Remix) [FLAC] 🅴"),
        ("{explicit} {track_title_base} ({year})", "Um (Remix) (2026) 🅴"),
        ("{track_title_base} [{id}]", "Um (Remix) [42] 🅴"),
        ("{track_title_base} [E] [FLAC]", "Um (Remix) [FLAC] 🅴"),
        ("{track_title_base} {explicit} {explicit} - {artist}", "Um (Remix) - Artista 🅴"),
    ):
        settings = Settings(directory=str(tmp_path), track_format=formato)
        faixa_ano = _faixa(titulo="Um 🅴 (Remix)", explicita=True, ano=2026)
        assert nome_arquivo(settings, faixa_ano) == esperado, formato
    # Limpa: marcador do título/template sai de qualquer posição.
    limpa = _faixa(titulo="Um [E] (Remix)", explicita=False)
    settings = Settings(directory=str(tmp_path), track_format="{track_title_base} [E] [FLAC]")
    assert nome_arquivo(settings, limpa) == "Um (Remix) [FLAC]"
    # Multi-disco customizado idem.
    multi = _faixa(titulo="Um", explicita=True, disco=2, total_discos=2)
    settings_multi = Settings(
        directory=str(tmp_path),
        multiple_disc_track_format="{disc_number}.{track_number} {explicit} {track_title_base} [CD]",
    )
    assert nome_arquivo(settings_multi, multi) == "2.01 Um [CD] 🅴"
    assert faixa.explicita is True


def test_title_titlesort_marcador_antes_da_versao():
    tags = escrita.montar_tags(_faixa(titulo="Um [E] (Remix)", explicita=True))
    assert tags["TITLE"] == ["Um (Remix) 🅴"] and tags["TITLESORT"] == ["Um (Remix) 🅴"]
    limpa = escrita.montar_tags(_faixa(titulo="Um 🅴 (Remix)", explicita=False))
    assert limpa["TITLE"] == ["Um (Remix)"] and limpa["TITLESORT"] == ["Um (Remix)"]


def test_busca_layouts_explicito_ultimo_token():
    from deezer_dl.api.models import ResultadoBusca
    from deezer_dl.cli.busca import EstadoBusca, renderizar

    item = ResultadoBusca(
        id="1", tipo="track", titulo="Um [E] (Remix)", artista="Artista", album="Álbum [E]", explicita=True
    )
    limpa = ResultadoBusca(id="2", tipo="track", titulo="Dois 🅴", artista="Artista", explicita=False)
    for largura in (120, 80, 50, 37):
        texto = "\n".join(renderizar(EstadoBusca(itens=[item, limpa], tipo="track"), largura=largura))
        assert "[E]" not in texto, largura
        assert "🅴" in texto, largura
    album = ResultadoBusca(id="9", tipo="album", titulo="Álbum [E]", artista="Artista", explicita=True)
    texto_album = "\n".join(renderizar(EstadoBusca(itens=[album], tipo="album"), largura=120))
    assert "Álbum 🅴" in texto_album and "[E]" not in texto_album
    assert item.rotulo() == "Artista — Um (Remix) 🅴"
    assert limpa.rotulo() == "Artista — Dois"


def test_colecoes_nome_chave_manifesto_sem_e():
    from deezer_dl.cli.colecoes import chave_texto, manifesto_v1, nome_faixa

    assert nome_faixa("Um [E] (Remix)", "Artista", True) == "Um (Remix) - Artista 🅴"
    assert nome_faixa("Um 🅴 (Remix)", "Artista", False) == "Um (Remix) - Artista"
    assert chave_texto("Um [E] (Remix)") == chave_texto("Um (Remix) 🅴")
    payload = manifesto_v1("Mix", [{"title": "Um [E] (Remix)", "artist": "Artista", "album": "Álbum 🅴"}])
    assert payload["tracks"] == [{"title": "Um (Remix)", "artist": "Artista", "album": "Álbum"}]


def test_booklet_tracklist_explicito_sem_e(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, _gerar_booklet

    faixa = _faixa(titulo="Um [E] (Remix)", explicita=True, album="Álbum")
    limpa = _faixa(id="43", titulo="Dois 🅴", explicita=False, numero=2, album="Álbum")
    plano = PlanoLote(pasta=str(tmp_path), faixas=[faixa, limpa], tipo_destino="album")
    resultados = [
        ResultadoItem(faixa=faixa, caminho=str(tmp_path / "01. Um (Remix) 🅴.flac"), qualidade_real="FLAC"),
        ResultadoItem(faixa=limpa, caminho=str(tmp_path / "02. Dois.flac"), qualidade_real="FLAC"),
    ]
    caminho = _gerar_booklet(Settings(directory=str(tmp_path)), plano, resultados)
    assert caminho and caminho.endswith("Álbum - Tracklist.txt")
    texto = (tmp_path / "Álbum - Tracklist.txt").read_text(encoding="utf-8")
    assert "ÁLBUM : Álbum 🅴" in texto
    assert "[01] Um (Remix) 🅴" in texto
    assert "[02] Dois" in texto and "Dois 🅴" not in texto
    assert "[E]" not in texto
    # Existente legado: conteúdo e nome do arquivo normalizam.
    legado = tmp_path / "Outro [E] - Tracklist.txt"
    legado.write_text(
        "ÁLBUM : Outro [E]\nQUALIDADE : pedida FLAC\n\n[01] Um [E] (Remix)            [03:00]\n  Artista\n",
        encoding="utf-8",
    )
    faixa2 = _faixa(titulo="Um", explicita=True, album="Outro")
    plano2 = PlanoLote(pasta=str(tmp_path), faixas=[faixa2], tipo_destino="album")
    _gerar_booklet(
        Settings(directory=str(tmp_path)),
        plano2,
        [ResultadoItem(faixa=faixa2, caminho=str(tmp_path / "01. Um 🅴.flac"), qualidade_real="FLAC")],
    )
    assert not legado.exists()
    texto2 = (tmp_path / "Outro - Tracklist.txt").read_text(encoding="utf-8")
    assert "ÁLBUM : Outro 🅴" in texto2 and "[01] Um (Remix) 🅴" in texto2 and "[E]" not in texto2


def test_organize_template_customizado_e_sem_placeholder(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = _flac(raiz / "01. Um [E] [FLAC].flac")
    escrita.gravar(str(caminho), _faixa(titulo="Um (Remix)", explicita=True))
    for formato, esperado in (
        ("{track_number}. {track_title_base} {explicit} [FLAC]", "01. Um (Remix) [FLAC] 🅴.flac"),
        ("{track_number}. {track_title_base} [FLAC]", "01. Um (Remix) [FLAC] 🅴.flac"),
    ):
        planejados, erros = organizar(
            str(raiz),
            dry_run=True,
            folder_format="{album_artist} - {album_title}",
            track_format=formato,
        )
        assert not erros
        assert any(destino.endswith(esperado) for _o, destino in planejados), planejados
        assert not any("[E]" in destino for _o, destino in planejados)


def test_renomear_marcador_no_meio_e_limpa(tmp_path):
    caminho = tmp_path / "01. Um [E] [FLAC].mp3"
    caminho.write_bytes(b"x")
    (tmp_path / "01. Um [E] [FLAC].lrc").write_text("[00:01] oi", encoding="utf-8")
    (tmp_path / "playlist.m3u").write_text("01. Um [E] [FLAC].mp3\n", encoding="utf-8")
    novo, erro = renomear_so_marcador(str(caminho), True)
    assert not erro and novo.endswith("01. Um [FLAC] 🅴.mp3")
    assert (tmp_path / "01. Um [FLAC] 🅴.lrc").exists()
    assert (tmp_path / "playlist.m3u").read_text(encoding="utf-8") == "01. Um [FLAC] 🅴.mp3\n"
    limpa = tmp_path / "02. Dois 🅴 (Live).mp3"
    limpa.write_bytes(b"y")
    novo2, erro2 = renomear_so_marcador(str(limpa), False)
    assert not erro2 and novo2.endswith("02. Dois (Live).mp3")


def test_existente_legado_marcador_antes_do_sufixo(tmp_path):
    caminho = _mp3(tmp_path / "01. Um [E] [FLAC].mp3")
    escrita.gravar(str(caminho), _faixa(explicita=True))
    achado = _existente(str(tmp_path), "01. Um [FLAC] 🅴", "42")
    assert achado.endswith("01. Um [E] [FLAC].mp3")
    # Sem identidade provada, variante legada não rouba homônimo.
    outro = _mp3(tmp_path / "02. Dois [E] [FLAC].mp3")
    escrita.gravar_valores(str(outro), {"TITLE": ["Dois"]})
    assert _existente(str(tmp_path), "02. Dois [FLAC] 🅴", "42") == ""


def test_retroativo_offline_titulo_marcador_no_meio(tmp_path):
    caminho = _flac(tmp_path / "01. Um [E] (Remix).flac")
    escrita.gravar_valores(
        str(caminho),
        {"TITLE": ["Um [E] (Remix)"], "TITLESORT": ["Um [E] (Remix)"], "ARTIST": ["Artista"]},
    )
    diffs = escrita.reconciliar_explicito_local(str(caminho))
    assert diffs
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um (Remix) 🅴"] and tags["titlesort"] == ["Um (Remix) 🅴"]
    assert tags["explicit"] == ["1"]
    # Limpa provada: advisory limpo vence marcador legado.
    limpa = _flac(tmp_path / "02. Dois 🅴 (Live).flac")
    escrita.gravar_valores(
        str(limpa),
        {"TITLE": ["Dois 🅴 (Live)"], "EXPLICIT": ["0"], "ITUNESADVISORY": ["2"], "RATING": ["Clean"]},
    )
    escrita.reconciliar_explicito_local(str(limpa))
    tags_limpa = _tags(str(limpa))
    assert tags_limpa["title"] == ["Dois (Live)"]
    assert "explicit" not in tags_limpa


def test_inspect_e_nome_retroativo_sem_e(tmp_path):
    from deezer_dl.biblioteca.inspect_detalhe import detalhe_arquivo
    from deezer_dl.biblioteca.local import inspecionar

    caminho = _flac(tmp_path / "01. Um [E] (Remix).flac")
    escrita.gravar_valores(
        str(caminho),
        {"TITLE": ["Um [E] (Remix)"], "ARTIST": ["Artista"], "ALBUM": ["Álbum [E]"]},
    )
    dados = inspecionar(str(caminho))
    assert dados["titulo"] == "Um (Remix) 🅴" and dados["album"] == "Álbum"
    assert dados["explicita"] is True
    detalhe = detalhe_arquivo(str(caminho), dados)
    texto = str(detalhe)
    assert "[E]" not in texto and "Um (Remix) 🅴" in texto
    assert cli._nome_musica_artista(str(caminho)) == "Artista - Um (Remix) 🅴"
    # Limpa afirmada com marcador legado: nome sem marcador.
    limpa = _flac(tmp_path / "02. Dois 🅴.flac")
    escrita.gravar_valores(
        str(limpa),
        {"TITLE": ["Dois 🅴"], "ARTIST": ["Artista"], "EXPLICIT": ["0"]},
    )
    assert cli._nome_musica_artista(str(limpa)) == "Artista - Dois"
    assert inspecionar(str(limpa))["explicita"] is False


def test_devin101_slot_legado_sem_prova_nao_reutiliza(tmp_path):
    from deezer_dl.downloads.downloader import _destino_livre

    principal = _flac(tmp_path / "Um 🅴.flac")
    escrita.gravar_valores(str(principal), {"TITLE": ["Um"], "DEEZER_ID": ["99"]})
    legado = _flac(tmp_path / "Um [E] [42].flac")
    escrita.gravar_valores(str(legado), {"TITLE": ["Um"]})
    destino = _destino_livre(str(tmp_path), "Um 🅴", "42", set(), extensao=".flac")
    assert destino.endswith("Um [42] (2) 🅴.flac"), destino
    # Com ISRC provado (sem ID), o legado é o próprio arquivo.
    escrita.gravar_valores(str(legado), {"ISRC": ["BRXYZ2600042"]})
    destino2 = _destino_livre(str(tmp_path), "Um 🅴", "42", set(), extensao=".flac", faixa_isrc="BRXYZ2600042")
    assert destino2.endswith("Um [E] [42].flac"), destino2


def test_devin101_booklet_do_usuario_intacto(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, _gerar_booklet

    manual = tmp_path / "Álbum - Tracklist.txt"
    conteudo = "ÁLBUM : Álbum [E]\nminha edição manual\n"
    manual.write_text(conteudo, encoding="utf-8")
    faixa = _faixa(titulo="Um", explicita=True, album="Álbum")
    plano = PlanoLote(pasta=str(tmp_path), faixas=[faixa], tipo_destino="album")
    _gerar_booklet(
        Settings(directory=str(tmp_path)),
        plano,
        [ResultadoItem(faixa=faixa, caminho=str(tmp_path / "01. Um 🅴.flac"), qualidade_real="FLAC")],
    )
    assert manual.read_text(encoding="utf-8") == conteudo


def test_devin101_retag_offline_marcador_so_no_titlesort(tmp_path):
    from deezer_dl.biblioteca.local import executar_retag_tarefa

    caminho = _flac(tmp_path / "01. Um.flac")
    escrita.gravar_valores(
        str(caminho),
        {"TITLE": ["Um"], "TITLESORT": ["Um [E]"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"]},
    )
    _grupo, _c, mudou, erro, _diffs = executar_retag_tarefa(("Artista — Álbum", str(caminho), [], None, None))
    assert mudou and not erro
    tags = _tags(str(caminho))
    assert tags["title"] == ["Um 🅴"] and tags["titlesort"] == ["Um 🅴"]
    assert tags["explicit"] == ["1"]


def test_devin101_inspect_comparar_marcador_gravado(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    outro = tmp_path / "outra"
    raiz.mkdir()
    outro.mkdir()
    um = _flac(raiz / "01. Um.flac")
    escrita.gravar_valores(str(um), {"TITLE": ["Um [E] (Live)"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"]})
    dois = _flac(outro / "01. Um.flac")
    escrita.gravar_valores(str(dois), {"TITLE": ["Um (Live) 🅴"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"]})
    assert cli.main(["inspect", str(raiz), str(outro), "--comparar", "--sem-espectro", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    diffs = dados["comparacao"][0]["diff"]
    assert any("marcador gravado difere" in d for d in diffs), diffs
    assert "[E]" not in json.dumps(dados, ensure_ascii=False)


def test_cobertura_variantes_e_fallbacks(tmp_path):
    assert variantes_nome("") == []
    assert variantes_nome("🅴") == ["🅴"]
    variantes = variantes_nome("Um-[ISRC] 🅴")
    assert "Um 🅴-[ISRC]" in variantes and "Um🅴-[ISRC]" in variantes
    # Template inválido cai p/ nome padrão com 🅴 último token.
    settings = Settings(directory=str(tmp_path), track_format="{inexistente}")
    assert nome_arquivo(settings, _faixa(titulo="Um [E]", explicita=True)) == "01. Um 🅴"
    # Nome retroativo: fallback pelo arquivo, truncamento com 🅴 final.
    longo = tmp_path / ("01. " + "Título Muito Longo " * 4 + "[E].flac")
    nome = cli._nome_musica_artista(str(longo))
    assert nome.endswith("🅴") and "[E]" not in nome
    ilegivel = tmp_path / "02. Outra [E].flac"
    ilegivel.write_bytes(b"lixo")
    assert cli._nome_musica_artista(str(ilegivel)).endswith("🅴")


def test_cobertura_colecoes_e_busca_compacta(tmp_path):
    from deezer_dl.api.models import ResultadoBusca
    from deezer_dl.cli.busca import EstadoBusca, renderizar
    from deezer_dl.cli.colecoes import ArquivoLocal, _info_local

    assert ArquivoLocal(caminho="/x/01. Um [E] (Live).flac").nome() == "01. Um (Live) 🅴"
    caminho = _flac(tmp_path / "01. Um.flac")
    escrita.gravar_valores(str(caminho), {"TITLE": ["Um [E]"], "ARTIST": ["Artista"]})
    info = _info_local(str(caminho))
    assert info.explicita is True and info.nome() == "Um - Artista 🅴"
    playlist = ResultadoBusca(id="9", tipo="playlist", titulo="Mix [E]", artista="Artista")
    for largura in (80, 50, 37):
        texto = "\n".join(renderizar(EstadoBusca(itens=[playlist], tipo="playlist"), largura=largura))
        assert "[E]" not in texto


def test_cobertura_slot_legado_prova_e_recusa(tmp_path):
    from deezer_dl.downloads.downloader import _destino_livre

    principal = _flac(tmp_path / "Um 🅴.flac")
    escrita.gravar_valores(str(principal), {"TITLE": ["Um"], "DEEZER_ID": ["99"]})
    legado = _flac(tmp_path / "Um [E] [42].flac")
    escrita.gravar_valores(str(legado), {"TITLE": ["Um"], "DEEZER_ID": ["42"]})
    destino = _destino_livre(str(tmp_path), "Um 🅴", "42", set(), extensao=".flac")
    assert destino.endswith("Um [E] [42].flac")
    # Provado mas não reutilizável: slot bloqueia, próximo sufixo.
    destino2 = _destino_livre(
        str(tmp_path), "Um 🅴", "42", set(), extensao=".flac", reutilizavel=lambda _p: False
    )
    assert destino2.endswith("Um [42] (2) 🅴.flac"), destino2


def test_devin101_inspect_comparar_advisory_difere(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    outro = tmp_path / "outra"
    raiz.mkdir()
    outro.mkdir()
    um = _flac(raiz / "01. Um.flac")
    escrita.gravar_valores(
        str(um), {"TITLE": ["Um"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"], "EXPLICIT": ["1"]}
    )
    dois = _flac(outro / "01. Um.flac")
    escrita.gravar_valores(
        str(dois), {"TITLE": ["Um"], "ARTIST": ["Artista"], "ALBUM": ["Álbum"], "EXPLICIT": ["0"]}
    )
    assert cli.main(["inspect", str(raiz), str(outro), "--comparar", "--sem-espectro", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    diffs = dados["comparacao"][0]["diff"]
    assert any("titulo" in d and "🅴" in d for d in diffs), diffs
