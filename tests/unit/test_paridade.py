"""Paridade deezer x irmãos (2026-12-25): contratos novos, sem rede."""

from __future__ import annotations

import json

import httpx
import pytest

from deezer_dl.api.cliente import ClienteDeezer, _Limitador
from deezer_dl.api.models import Faixa
from deezer_dl.api.referencia import eh_link_curto, parse_referencia
from deezer_dl.biblioteca.local import desfazer_organizar, organizar, retag_agrupado
from deezer_dl.cli.atalho import Emissor, registrar, resumo_texto
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import ResultadoItem, artista_principal, sondar_preview
from deezer_dl.tags.escrita import montar_tags, slots_comentario
from deezer_dl.ui.home import home_texto, logo_texto

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _faixa(**kw):
    base = dict(
        id="111",
        titulo="Um",
        artista="Artista",
        artista_id="9",
        album="Álbum",
        album_id="22",
        artista_album="Artista",
        numero=1,
        total_faixas=2,
        duracao_segundos=213,
        data="2001-03-12",
        isrc="GBDUW0000059",
        upc="123456789012",
    )
    base.update(kw)
    return Faixa(**base)


def test_pin_e_config_nova():
    import pathlib

    pyproject = pathlib.Path("pyproject.toml").read_text(encoding="utf-8")
    assert "ultra-core>=0.10.8,<0.11" in pyproject
    s = Settings()
    assert (s.lyrics_format, s.lyrics_location, s.max_workers) == ("lrc", "embutida", 3)
    with pytest.raises(Exception, match="lyrics_format"):
        Settings(lyrics_format="xml").validate()


def test_comment_oito_categorias_notas_preservadas():
    tags = montar_tags(
        _faixa(),
        qualidade_real="MP3 prévia 30s · 128 kbps",
        comentario_atual="minha nota\nFonte: Qobuz",
        capa_origem="Apple Music HQ",
        letra_origem="LRCLIB · sincronizada",
    )
    comentario = tags["COMMENT"][0]
    for trecho in (
        "Fonte: Deezer",
        "Qualidade: MP3 prévia 30s · 128 kbps",
        "Faixa Deezer: https://www.deezer.com/track/111",
        "Capa embutida: Apple Music HQ",
        "Letra: LRCLIB · sincronizada",
    ):
        assert trecho in comentario
    assert "minha nota" in comentario.splitlines()[-2:]  # categoria 08
    assert slots_comentario(_faixa())["trk_id"] == "111"


def test_referencia_link_curto_e_prefixo():
    assert eh_link_curto("https://link.deezer.com/s/abc")
    assert parse_referencia("deezer://album/123").tipo == "album"
    assert parse_referencia("deezer:456").id == "456"
    assert artista_principal("A feat. B") == "A"
    assert artista_principal("Earth, Wind & Fire") == "Earth, Wind & Fire"


def test_cliente_throttle_e_api_desligada():
    limitador = _Limitador(maximo=2, janela=0.05)
    limitador.esperar()
    limitador.esperar()

    def handler(request):
        return httpx.Response(410, json={})

    cliente = ClienteDeezer(transporte=httpx.MockTransport(handler))
    with pytest.raises(Exception, match="API pública indisponível"):
        cliente.faixa("1")


def test_resolver_link_curto_so_deezer():
    def handler(request):
        return httpx.Response(200, request=request)

    cliente = ClienteDeezer(transporte=httpx.MockTransport(handler))
    with pytest.raises(Exception, match="fora do Deezer"):
        cliente.resolver_link_curto("https://example.com/x")


def test_sondar_preview_qualidade_real(tmp_path):
    caminho = tmp_path / "p.mp3"
    caminho.write_bytes(MP3)
    assert sondar_preview(str(caminho)).startswith("MP3 prévia 30s")


def test_home_logo_versao_cinza():
    assert "█" in logo_texto(72)
    texto = home_texto("", logado=False, pasta="/tmp", qualidade="FLAC", largura=72)
    assert "v0.1.0" in texto and "fila única" in texto


def test_atalho_telas_32_ordenadas_e_resumo():
    from deezer_dl.cli import atalho as atalho_mod

    atalho_mod.reiniciar()
    telas = []
    emissor = Emissor(intervalo=0, executar=telas.append)
    emissor.tela(1, 2, "Artista — Título bem longo mesmo", "baixando")
    emissor.etapa_letra(1, 2, "Artista — Título", "LRCLIB", sincronizada=True)
    emissor.fechar()
    assert len(telas) == 2 and all(len(t) <= 32 for t in telas)
    registrar([ResultadoItem(faixa=_faixa(), caminho="/tmp/x.mp3", qualidade_real="MP3 prévia 30s")])
    assert "1 baixada(s)" in resumo_texto()


def _mp3_com_tags(caminho, *, genero="Rock", comentario="Qualidade: MP3 prévia 30s\nFonte: Deezer"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    from mutagen.id3 import COMM, TALB, TCON, TIT2, TPE1, TPE2, TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=caminho.stem))
    audio.tags.add(TPE1(encoding=3, text="Artista"))
    audio.tags.add(TPE2(encoding=3, text="Artista"))
    audio.tags.add(TALB(encoding=3, text="Álbum"))
    audio.tags.add(TRCK(encoding=3, text="1"))
    audio.tags.add(TCON(encoding=3, text=genero))
    audio.tags.add(COMM(encoding=3, lang="por", desc="", text=comentario))
    audio.save()


def test_organize_relacionados_journal_undo(tmp_path):
    raiz = tmp_path / "musica"
    origem = raiz / "bagunca" / "Um.mp3"
    _mp3_com_tags(origem)
    (origem.with_suffix(".lrc")).write_text("[00:01.00]oi\n", encoding="utf-8")
    (origem.parent / "cover.jpg").write_bytes(b"jpg")
    journal = str(tmp_path / "journal.jsonl")
    movidos, erros = organizar(
        str(raiz),
        folder_format="{album_artist} - {album}",
        track_format="{track_number}. {title}",
        journal=journal,
    )
    assert not erros
    destino = raiz / "Artista - Álbum" / "01. Um.mp3"
    assert destino.is_file() and destino.with_suffix(".lrc").is_file()
    assert (destino.parent / "cover.jpg").is_file()
    assert not origem.parent.exists()  # pasta vazia removida
    devolvidos, erros_undo = desfazer_organizar(journal)
    assert devolvidos and not erros_undo and origem.is_file()


def test_tags_agrupado_genero_unifica_e_comment_canonico(tmp_path):
    raiz = tmp_path / "musica"
    _mp3_com_tags(raiz / "a.mp3", genero="Rock")
    _mp3_com_tags(raiz / "b.mp3", genero="Pop")
    alterados, erros, grupos = retag_agrupado(str(raiz), multi=True)
    assert alterados >= 1 and not erros and grupos
    from mutagen.id3 import ID3

    for nome in ("a.mp3", "b.mp3"):
        comentario = str(ID3(str(raiz / nome)).getall("COMM")[0])
        assert comentario.startswith("Fonte: Deezer")


def test_fila_unica_adicionar_listar_retry(tmp_path, monkeypatch):
    import deezer_dl.cli as cli

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("deezer_dl.fila.buscar_nome", lambda link, **kw: "Artista — Álbum")
    assert cli.main(["fila", "adicionar", "https://www.deezer.com/album/302127"]) == 0
    itens = cli._itens_fila()
    assert len(itens) == 1 and itens[0]["programa"] == "deezer"
    assert cli.main(["fila", "listar"]) == 0
    assert cli.main(["adicionar", "--simular", "https://www.deezer.com/track/1"]) == 0


def test_letras_servico_opcoes_e_origem():
    from deezer_dl.letras.servico import opcoes, origem_letra

    s = Settings(lyrics_format="ambos", lyrics_location="ambos", lyrics_word_sync=True)
    assert opcoes(s).destinos.ttml_arquivo
    assert "LRCLIB" in origem_letra(
        {"success": True, "source": "LRCLIB", "synchronized": True, "lyrics_format": "ambos"}
    )


def test_doctor_ffmpeg(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["doctor", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    nomes = [i["nome"] for i in dados["itens"]]
    assert "FFmpeg" in nomes and "Catálogo" in nomes


def test_fila_dono_nome_e_erro(monkeypatch):
    import deezer_dl.api.cliente as cliente_mod
    import deezer_dl.fila as fila

    class Cliente:
        def album(self, _id):
            from deezer_dl.api.models import Album

            return Album(
                id="22",
                titulo="Álbum",
                artista="Artista",
                artista_id="9",
                total_faixas=2,
                capa_url="",
            )

    monkeypatch.setattr(cliente_mod, "ClienteDeezer", Cliente)
    assert fila.buscar_nome("https://www.deezer.com/album/22") == "Artista — Álbum"
    assert fila.main(["nome", "https://www.deezer.com/album/22"]) == 0
    assert fila.buscar_nome("não é link") is None and fila.ultimo_erro()


def test_capa_playlist_agrupa_por_album(monkeypatch):
    from deezer_dl.downloads import capa as capa_mod

    chamadas = []
    monkeypatch.setattr(
        capa_mod,
        "buscar_capas_album",
        lambda settings, cliente, grupo: chamadas.append(grupo[0].album_id) or (b"x", b"x", "Deezer"),
    )
    faixas = [
        _faixa(id="1", album_id="a"),
        _faixa(id="2", album_id="a"),
        _faixa(id="3", album_id="b"),
    ]
    capas = capa_mod.capas_do_plano(Settings(), object(), faixas)
    assert sorted(chamadas) == ["a", "b"] and set(capas) == {"album:a", "album:b"}


def test_capa_fallback_deezer(monkeypatch):
    from deezer_dl.downloads import capa as capa_mod

    # conftest troca a busca Apple por fake sem rede com motivo;
    # o fallback Deezer exibe esse motivo em vez de escondê-lo.
    class Cliente:
        def baixar_capa(self, url, **kw):
            return b"jpg"

    faixa = _faixa(capa_url="https://x/y.jpg")
    dados, origem = capa_mod.buscar_capa_album(Settings(og_cover=True), Cliente(), [faixa])
    assert dados == b"jpg"
    assert origem == "Deezer (Apple: sem rede nos testes)"


def test_letra_servico_motor_falso(tmp_path):
    import importlib

    import deezer_dl.letras.servico as servico

    importlib.reload(servico)  # desfaz o mock autouse do conftest
    buscar_e_gravar = servico.buscar_e_gravar

    class Motor:
        def fetch_and_inject(self, caminho, artista, titulo, album, **kw):
            assert kw["isrc"] == "GBDUW0000059"
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            pass

    etapas = []
    resultado = buscar_e_gravar(
        Settings(), _faixa(), str(tmp_path / "x.mp3"), engine=Motor(), etapa=etapas.append
    )
    # Provedor + sincronia real na etapa (tela única do Atalho).
    assert resultado["success"] and etapas == ["letra:fim-busca", "letra: LRCLIB|sincronizada"]


def test_devin_genero_lista_e_outras_notas(tmp_path):
    from mutagen.id3 import COMM, ID3

    raiz = tmp_path / "musica"
    _mp3_com_tags(raiz / "a.mp3", genero="Rock")
    audio = ID3(str(raiz / "a.mp3"))
    audio.get("TCON").text = ["Rock", "Progressivo"]
    audio.add(COMM(encoding=3, lang="por", desc="Revisão", text="nota separada"))
    audio.save()
    retag_agrupado(str(raiz), multi=True)
    depois = ID3(str(raiz / "a.mp3"))
    assert list(depois.get("TCON").text) == ["Rock", "Progressivo"]
    assert any(str(q.text[0]) == "nota separada" for q in depois.getall("COMM"))


def test_devin_link_curto_host_exato():
    assert eh_link_curto("https://link.deezer.com/s/abc")
    assert not eh_link_curto("https://example.com/link.deezer.com/s/abc")
    assert not eh_link_curto("https://link.deezer.com.evil.com/s/abc")


def test_devin_migracao_fila_antiga(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from deezer_dl.configuracao import settings as settings_mod

    base = tmp_path / "cfg"
    base.mkdir()
    (base / "fila.json").write_text(
        json.dumps([{"link": "https://www.deezer.com/album/1", "estado": "falhou"}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_mod, "pasta_config_padrao", lambda: str(base))
    itens = cli._itens_fila()
    assert any(i["link"].endswith("/album/1") and i["estado"] == "falhou" for i in itens)
    assert not (base / "fila.json").exists()  # idempotente
    assert len(cli._itens_fila()) == len(itens)


def test_devin_undo_so_da_raiz(tmp_path):
    journal = tmp_path / "j.jsonl"
    journal.write_text(
        json.dumps({"raiz": "/outra", "movidos": [["/outra/a.mp3", "/outra/b.mp3"]]}) + "\n",
        encoding="utf-8",
    )
    movidos, erros = desfazer_organizar(str(journal), raiz="/minha")
    assert movidos == [] and erros == []
