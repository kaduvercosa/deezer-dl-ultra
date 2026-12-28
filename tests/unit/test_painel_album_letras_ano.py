"""Painel de conteúdo, teto de letra, vigia transitória e ano vazio.

Foto de Eduardo (2026-12-26): painel ÁLBUM só com ID, letra
travada por minutos com "Aguardando" permanente repetido e pasta
com ano vazio ``()``.
"""

from __future__ import annotations

import argparse
import os
import time

import pytest

from deezer_dl import cli
from deezer_dl.api.models import Album, Faixa, Playlist
from deezer_dl.api.referencia import Referencia
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import nome_arquivo, pasta_album


def _faixa(**kw) -> Faixa:
    base = dict(
        id="1",
        titulo="tão bem",
        artista="Delacruz",
        album="Álbum Teste",
        album_id="9",
        numero=3,
        total_faixas=7,
        duracao_segundos=185,
        ano=2026,
        genero="MPB",
        gravadora="Gravadora X",
        isrc="BRXXX2600001",
    )
    base.update(kw)
    return Faixa(**base)


class _Cliente:
    def __init__(self):
        self.chamadas = []

    def album(self, album_id):
        self.chamadas.append(("album", album_id))
        return Album(
            id=album_id,
            titulo="Álbum Teste",
            artista="Delacruz",
            ano=2026,
            data="2026-01-10",
            faixas=[_faixa(id=str(i), numero=i) for i in range(1, 8)],
            genero="MPB",
            gravadora="Gravadora X",
            total_faixas=7,
            record_type="album",
        )

    def faixa(self, faixa_id):
        self.chamadas.append(("track", faixa_id))
        return _faixa(id=faixa_id)

    def playlist(self, playlist_id):
        self.chamadas.append(("playlist", playlist_id))
        return Playlist(
            id=playlist_id,
            titulo="Minha Playlist",
            faixas=[_faixa(id="1"), _faixa(id="2")],
            curador="Eduardo",
            total_faixas=2,
        )

    def artista(self, artista_id):
        self.chamadas.append(("artist", artista_id))
        return {"name": "Delacruz", "nb_album": 12}


def test_pares_conteudo_album_igual_qobuz_e_cache():
    args = argparse.Namespace()
    cliente = _Cliente()
    ref, pares = cli._pares_conteudo(args, cliente, Referencia(tipo="album", id="9"))
    assert ref.tipo == "album"
    assert pares == [
        ("Título", "Álbum Teste"),
        ("Artista", "Delacruz"),
        ("Tipo", "Álbum"),
        ("Ano", "2026"),
        ("Gravadora", "Gravadora X"),
        ("Gênero", "MPB"),
        ("Faixas", "7"),
        ("Duração", "21:35"),
    ]
    # Download reaproveita a busca do painel (sem buscar 2x).
    album = cli._buscar_catalogo(args, cliente, "album", "9")
    assert album.titulo == "Álbum Teste"
    assert cliente.chamadas == [("album", "9")]


def test_pares_conteudo_faixa_playlist_artista_sem_vazio():
    cliente = _Cliente()
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="track", id="1"))
    assert ("Faixa", "3 de 7") in pares
    assert ("ISRC", "BRXXX2600001") in pares
    assert all(valor for _, valor in pares)
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="playlist", id="5"))
    assert pares[:3] == [("Nome", "Minha Playlist"), ("Criador", "Eduardo"), ("Faixas", "2")]
    _, pares = cli._pares_conteudo(argparse.Namespace(), cliente, Referencia(tipo="artist", id="7"))
    assert pares == [("Nome", "Delacruz"), ("Lançamentos", "12")]


def test_pares_conteudo_id_pelado_resolve_tipo():
    class Cliente(_Cliente):
        def faixa(self, faixa_id):
            raise cli.DeezerUltraError("não é faixa")

    ref, pares = cli._pares_conteudo(argparse.Namespace(), Cliente(), Referencia(tipo="", id="9"))
    assert ref.tipo == "album"
    assert pares[0] == ("Título", "Álbum Teste")


def test_letra_orcamento_por_fonte_e_teto_total(tmp_path):
    import importlib

    import deezer_dl.letras.servico as servico

    importlib.reload(servico)  # desfaz o mock autouse do conftest
    vistos = {}

    class MotorLento:
        fechado = False

        def fetch_and_inject(self, caminho, artista, titulo, album, **kw):
            vistos.update(kw)
            time.sleep(5)
            return {"success": True, "source": "LRCLIB"}

        def close(self):
            MotorLento.fechado = True

    inicio = time.monotonic()
    resultado = servico.buscar_e_gravar(
        Settings(), _faixa(), str(tmp_path / "x.mp3"), engine=MotorLento(), tempo_maximo=0.2
    )
    assert time.monotonic() - inicio < 2
    assert resultado["success"] is False
    assert "tempo esgotado" in resultado["error"]
    # Orçamento por fonte limitado ao teto restante da faixa e
    # motor injetado/compartilhado nunca fecha no timeout (fechar
    # derrubaria a busca das outras faixas do lote).
    # Epsilon de relógio (Windows): orçamento é o teto, não acima dele.
    assert 0 < vistos["network_budget"] <= 0.2 + 1e-6
    assert MotorLento.fechado is False


def test_vigia_terminal_so_transitoria(monkeypatch):
    chamadas = {}

    class FakePaths:
        @staticmethod
        def eh_ios():
            return True

    monkeypatch.setattr(cli, "paths_mod", FakePaths)
    import ultra_core.demora as demora

    monkeypatch.setattr(demora, "configurar_demora", lambda **kw: chamadas.update(kw))
    cli._configurar_demora_da_cli(["dl", "x"])
    assert chamadas["tty"] is True
    assert chamadas["limiar_permanente"] == float("inf")
    cli._configurar_demora_da_cli(["dl", "--atalho"])
    assert chamadas["tty"] is False
    assert chamadas["limiar_permanente"] == 30.0


def test_ano_vazio_sem_parenteses_na_pasta_e_nome(tmp_path):
    settings = Settings(directory=str(tmp_path))
    faixa = _faixa(ano=None, data="")
    pasta = pasta_album(settings, faixa, quality_tag="FLAC 16/44.1")
    assert os.path.basename(pasta) == "Delacruz - Álbum Teste [FLAC 16／44.1]"
    assert "()" not in pasta
    settings.track_format = "{track_number}. {title} ({year})"
    assert nome_arquivo(settings, faixa) == "03. tão bem"
    # Ano derivado da data quando o campo ano não veio.
    faixa_data = _faixa(ano=None, data="2024-05-01")
    assert os.path.basename(pasta_album(settings, faixa_data)) == "Delacruz - Álbum Teste (2024)"


@pytest.mark.parametrize("largura", [40, 72])
def test_painel_album_renderizado_com_conteudo(monkeypatch, capsys, largura):
    monkeypatch.setenv("COLUMNS", str(largura))
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False
    settings = Settings(check_storage=False)
    ap = cli._apresentacao(settings)
    _, pares = cli._pares_conteudo(argparse.Namespace(), _Cliente(), Referencia(tipo="album", id="9"))
    cli._emitir_linhas(ap.painel("ÁLBUM", pares=pares))
    saida = capsys.readouterr().out
    assert "Álbum Teste" in saida
    assert "Delacruz" in saida
    assert "7" in saida
    assert "ID" not in saida


def test_gateway_enriquece_genero_data_ano_gravadora_upc_na_publica():
    import httpx

    from deezer_dl.api.cliente import ClienteDeezer

    track_gw = {
        "SNG_ID": "1",
        "SNG_TITLE": "tão bem",
        "ART_NAME": "Delacruz",
        "ALB_TITLE": "Álbum Teste",
        "ALB_ID": "9",
        "DURATION": "185",
        "TRACK_NUMBER": "3",
    }

    def handler(request):
        if request.url.host == "api.deezer.com":
            assert request.url.path == "/album/9"
            return httpx.Response(
                200,
                json={
                    "id": 9,
                    "title": "Álbum Teste",
                    "artist": {"id": 7, "name": "Delacruz"},
                    "release_date": "2026-01-10",
                    "genres": {"data": [{"name": "MPB"}]},
                    "label": "Gravadora X",
                    "nb_tracks": 7,
                    "upc": "123456789012",
                    "record_type": "album",
                    "duration": 1295,
                },
            )
        metodo = request.url.params.get("method", "")
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "token-teste",
                        "USER": {"USER_ID": "42", "BLOG_NAME": "Teste", "OPTIONS": {}},
                    },
                },
            )
        if metodo == "deezer.pageAlbum":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "DATA": {
                            "ALB_ID": "9",
                            "ALB_TITLE": "Álbum Teste",
                            "ART_NAME": "Delacruz",
                            "NB_SONG": 1,
                            # Data do gateway vence: enriquecer não apaga.
                            "DIGITAL_RELEASE_DATE": "2025-12-01",
                        },
                        "SONGS": {"data": [track_gw], "total": 1},
                    },
                },
            )
        return httpx.Response(200, json={"error": {"GATEWAY_ERROR": "inesperado"}, "results": {}})

    cliente = ClienteDeezer(arl="arl-teste", transporte=httpx.MockTransport(handler))
    album = cliente.album("9")
    assert album.genero == "MPB"
    assert album.gravadora == "Gravadora X"
    assert album.upc == "123456789012"
    assert album.record_type == "album"
    assert album.data == "2025-12-01"  # gateway preservado
    assert album.ano == 2025
    faixa = album.faixas[0]
    assert faixa.genero == "MPB"
    assert faixa.data == "2025-12-01"
    assert faixa.ano == 2025
    assert faixa.gravadora == "Gravadora X"
    assert faixa.upc == "123456789012"
    assert cliente.ultimo_fallback_catalogo == "metadados: API pública"


def test_every_limpa_cache_catalogo_entre_rodadas(monkeypatch):
    args = argparse.Namespace(every=1, _cache_catalogo={("playlist", "5"): "antiga"})
    vistos = []

    def executar():
        vistos.append(dict(args._cache_catalogo))
        args._cache_catalogo[("playlist", "5")] = "nova"
        return 0

    dormidas = {"n": 0}

    async def dormir(segundos):
        dormidas["n"] += 1
        if dormidas["n"] > 1:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.asyncio, "sleep", dormir)
    try:
        cli._repetir_every(args, "sync-playlist", executar)
    except KeyboardInterrupt:
        pass
    assert vistos[0] == {("playlist", "5"): "antiga"}
    assert vistos[1] == {}


def test_letra_tardia_nao_sobrescreve_fallback(tmp_path):
    import importlib

    import deezer_dl.letras.servico as servico

    importlib.reload(servico)
    caminho = tmp_path / "faixa.mp3"
    caminho.write_bytes(b"audio")

    class MotorTardio:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            time.sleep(0.6)
            # Grava onde o motor recebeu: tem que ser a cópia isolada.
            with open(os.path.splitext(caminho_motor)[0] + ".lrc", "w", encoding="utf-8") as fh:
                fh.write("letra tardia")
            return {"success": True, "source": "LRCLIB"}

        def close(self):
            pass

    resultado = servico.buscar_e_gravar(
        Settings(), _faixa(), str(caminho), engine=MotorTardio(), tempo_maximo=0.1
    )
    assert resultado["success"] is False
    # Fallback grava depois do timeout; a tardia não pode trocar.
    (tmp_path / "faixa.lrc").write_text("letra nativa", encoding="utf-8")
    time.sleep(0.8)
    assert (tmp_path / "faixa.lrc").read_text(encoding="utf-8") == "letra nativa"
    assert caminho.read_bytes() == b"audio"


def test_pasta_legada_ano_vazio_reconhecida(tmp_path):
    from deezer_dl.downloads.downloader import (
        localizar_arquivos_existentes,
        planejar_album,
        reservar_destinos,
    )
    from deezer_dl.tags import escrita as tags_escrita

    settings = Settings(directory=str(tmp_path))
    faixa = _faixa(ano=None, data="")
    legada = tmp_path / "Delacruz - Álbum Teste ()"
    legada.mkdir()
    arquivo = legada / "03. tão bem.mp3"
    # MP3 mínimo com DEEZER_ID p/ identidade provada.
    from mutagen.id3 import ID3, TIT2, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text="tão bem"))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text="1"))
    arquivo.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 200)
    tags.save(str(arquivo))
    plano = planejar_album(settings, object(), [faixa])
    achados, raizes = localizar_arquivos_existentes(settings, plano)
    assert achados["1"] == str(arquivo)
    assert raizes["1"] == str(legada)
    destinos = reservar_destinos(settings, plano)
    assert destinos[0] == str(arquivo)
    assert tags_escrita is not None


def test_capa_playlist_total_album_separado(monkeypatch):
    import deezer_dl.downloads.capa as capa_mod

    faixa = _faixa(total_faixas=20, total_faixas_album=None, upc="123456789012")
    cliente = _Cliente()

    def album_info(album_id):
        from deezer_dl.api.models import Album

        return Album(id=album_id, titulo="Álbum Teste", total_faixas=13, upc="123456789012")

    cliente.album_info = album_info
    total, upc, _ = capa_mod._enriquecer_album(cliente, [faixa], None, faixa.upc)
    assert total == 13
    assert faixa.total_faixas == 20  # numeração da playlist intacta
    assert faixa.total_faixas_album == 13


def test_navegador_inspect_nomes_curtos_e_teclas(tmp_path):
    from deezer_dl.cli.navegador import EstadoNavegador, caminho_curto, renderizar

    album = tmp_path / "Artista - Álbum (2026)"
    album.mkdir()
    (album / "01. Faixa.mp3").write_bytes(b"x")
    (tmp_path / "solto.flac").write_bytes(b"x")
    (tmp_path / ".oculta").mkdir()
    (tmp_path / "leia.txt").write_text("x")
    estado = EstadoNavegador(str(tmp_path))
    assert [e.rotulo for e in estado.entradas] == [
        "📁 Artista - Álbum (2026)/",
        "🎵 solto.flac",
    ]
    texto = "\n".join(renderizar(estado, largura=60))
    assert str(tmp_path) not in texto  # nada de caminho absoluto gigante
    assert "📂" in texto
    # Enter entra na pasta; Enter no arquivo escolhe; voltar funciona.
    assert estado.tecla("enter") is None
    assert estado.diretorio == str(album)
    assert estado.tecla("enter") == str(album / "01. Faixa.mp3")
    estado.tecla("left")
    assert estado.diretorio == str(tmp_path)
    assert estado.tecla("escape") == "cancelar"
    longo = "/a/b/c/d/e/f/g/h/i/Artista - Álbum (2026)/01. Faixa.mp3"
    curto = caminho_curto(longo)
    assert curto.startswith("…/") and len(curto) <= 48
    assert curto.endswith("01. Faixa.mp3")


def test_letra_publica_no_alvo_do_link_e_so_arquivo_nao_toca(tmp_path):
    import importlib

    import deezer_dl.letras.servico as servico

    importlib.reload(servico)

    real = tmp_path / "real.mp3"
    real.write_bytes(b"original")
    link = tmp_path / "link.mp3"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlink sem privilégio (Windows)")

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            with open(caminho_motor, "wb") as fh:
                fh.write(b"com letra")
            # Sincronizada: sob o padrão only_synced, sem sincronia
            # declarada o resultado seria descartado sem publicar.
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            pass

    resultado = servico.buscar_e_gravar(Settings(), _faixa(), str(link), engine=Motor())
    assert resultado["success"] is True
    assert link.is_symlink()
    assert real.read_bytes() == b"com letra"
    # Só sidecar: áudio (e link) intocados.
    resultado = servico.buscar_e_gravar(
        Settings(lyrics_location="arquivo"), _faixa(), str(link), engine=Motor()
    )
    assert resultado["success"] is True
    assert link.is_symlink()
    assert real.read_bytes() == b"com letra"


def test_navegador_voltar_na_raiz_fica(tmp_path):
    from deezer_dl.cli.navegador import EstadoNavegador

    raiz = os.path.abspath(os.sep)
    estado = EstadoNavegador(raiz)
    estado.tecla("left")
    assert estado.diretorio == raiz


def test_preview_nao_rebaixa_sentinela_completa(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    (tmp_path / ".missing.txt").write_text("#contexto:album:9\n#preview:0\n2\n", encoding="utf-8")
    faixa = _faixa(id="1")
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path), destinos={0: str(tmp_path / "01.mp3")})
    resultado = ResultadoItem(faixa=faixa, caminho=str(tmp_path / "01.mp3"))
    gravar_capa_e_sentinela(Settings(preview=True), plano, [resultado], None, preview=True)
    texto = (tmp_path / ".missing.txt").read_text(encoding="utf-8")
    assert "#preview:0" in texto
    assert "\n2" in texto


def test_preview_falha_nova_nao_herda_modo_completo(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    (tmp_path / ".missing.txt").write_text("#contexto:playlist-id:5:Fav\n#preview:0\nA\n", encoding="utf-8")
    faixa_b = _faixa(id="B")
    plano = PlanoLote(
        faixas=[faixa_b],
        pasta=str(tmp_path),
        destinos={0: str(tmp_path / "B.mp3")},
        contexto="playlist-id:5:Fav",
        colecao_completa=[faixa_b],
    )
    resultado = ResultadoItem(faixa=faixa_b, erro="sem prévia")
    gravar_capa_e_sentinela(Settings(preview=True), plano, [resultado], None, preview=True)
    texto = (tmp_path / ".missing.txt").read_text(encoding="utf-8")
    assert "#preview:1" in texto
    assert "\nB" in texto
    assert "\nA" not in texto
