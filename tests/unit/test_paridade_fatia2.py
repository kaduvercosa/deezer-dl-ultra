"""Fatia 2 de paridade: busca interativa, pipeline e retroativos.

Offline: transporte falso, cliente falso e arquivos sintéticos.
Fronteira intocada: descriptografia/ARL/gateway/stream completo e
resume ``.part`` não são exercitados aqui.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
import time

import httpx
import pytest

from deezer_dl.api.cliente import ClienteDeezer, resultado_de
from deezer_dl.api.models import Faixa, ResultadoBusca
from deezer_dl.cli import busca as busca_mod
from deezer_dl.configuracao.settings import Settings, limite_taxa_bytes
from tests.unit.test_devin_pr3 import _m4a_minimo, _opus_minimo
from tests.unit.test_modos import MP3

FAIXA_BUSCA = {
    "id": 3135556,
    "title": "One More Time",
    "duration": 320,
    "explicit_lyrics": True,
    "rank": 900000,
    "isrc": "GBDUW0000059",
    "release_date": "2001-03-12",
    "artist": {"id": 27, "name": "Daft Punk"},
    "album": {"id": 302127, "title": "Discovery", "cover_xl": "https://cdn.example/xl.jpg"},
    "link": "https://www.deezer.com/track/3135556",
    "preview": "https://cdn.example/p.mp3",
}


def _cliente_rotas(rotas, **kwargs):
    def handler(request: httpx.Request) -> httpx.Response:
        valor = rotas.get(request.url.path)
        if callable(valor):
            valor = valor(request)
        if isinstance(valor, bytes):
            return httpx.Response(200, content=valor)
        if valor is None:
            return httpx.Response(
                200, json={"error": {"type": "DataException", "message": "no data", "code": 800}}
            )
        return httpx.Response(200, json=valor)

    return ClienteDeezer("", transporte=httpx.MockTransport(handler), **kwargs)


# -- ResultadoBusca / cliente -------------------------------------------------


def test_resultado_busca_enriquecido():
    resultado = resultado_de(FAIXA_BUSCA, "track")
    assert resultado.album == "Discovery" and resultado.album_id == "302127"
    assert resultado.duracao_texto == "5:20" and resultado.ano == 2001
    assert resultado.explicita is True and resultado.rank == 900000
    assert "explícita" in resultado.detalhe() and "Discovery" in resultado.detalhe()
    assert resultado.rotulo() == "Daft Punk — One More Time 🅴"
    assert resultado.meta()["album"] == "Discovery"
    album = resultado_de({"id": 1, "title": "A", "nb_tracks": 14, "release_date": "2001-01-01"}, "album")
    assert album.total_faixas == 14 and album.ano == 2001


def test_buscar_paginacao_e_indice():
    pedidos = []

    def pagina(request):
        indice = int(request.url.params.get("index", 0))
        limite = int(request.url.params.get("limit", 25))
        pedidos.append((indice, limite))
        itens = [{**FAIXA_BUSCA, "id": indice + i, "title": f"Faixa {indice + i}"} for i in range(limite)]
        return {"data": itens, "total": 250, "next": "proxima"}

    cliente = _cliente_rotas({"/search": pagina})
    resultados = cliente.buscar("x", "track", 150)
    assert len(resultados) == 150
    assert pedidos == [(0, 100), (100, 50)]
    assert cliente.buscar("x", "track", 5, indice=200)[0].id == "200"


def test_cliente_http_reutilizado_e_limit_rate():
    cliente = _cliente_rotas({"/arquivo.bin": b"x" * 2048}, limite_taxa_bytes=4096)
    primeiro = cliente._cliente_http()
    assert cliente._cliente_http() is primeiro  # keep-alive, mesmo pool
    inicio = time.monotonic()
    assert cliente.baixar_bytes("https://cdn.example/arquivo.bin") == b"x" * 2048
    assert time.monotonic() - inicio >= 0.4  # 2048 bytes a 4096 B/s
    cliente.fechar()
    assert cliente._http is None
    assert limite_taxa_bytes("5M") == 5 * 1024 * 1024
    with pytest.raises(Exception, match="limit_rate"):
        limite_taxa_bytes("rapido")


def test_drill_down_cliente_album_playlist_artista():
    cliente = _cliente_rotas(
        {
            "/artist/27/albums": {
                "data": [{"id": 302127, "title": "Discovery", "nb_tracks": 14}],
                "total": 1,
            },
            "/album/302127/tracks": {"data": [FAIXA_BUSCA], "total": 1},
            "/playlist/9/tracks": {"data": [FAIXA_BUSCA], "total": 1},
        }
    )
    assert cliente.artista_albuns("27")[0].total_faixas == 14
    assert cliente.album_faixas("302127")[0].titulo == "One More Time"
    assert cliente.playlist_faixas("9")[0].album == "Discovery"


# -- seletor puro ---------------------------------------------------------------


def _itens(tipo="track", total=5):
    return [
        ResultadoBusca(
            id=str(i),
            tipo=tipo,
            titulo=f"Item {i}",
            artista="Artista",
            album="Álbum",
            ano=2000 + i,
            duracao_segundos=200,
            total_faixas=10,
        )
        for i in range(1, total + 1)
    ]


def test_estado_busca_teclas_multiplo_e_paginacao():
    estado = busca_mod.EstadoBusca(itens=_itens(), tipo="track", multiplo=True)
    assert estado.tecla("down") is None and estado.foco == 1
    estado.tecla("space")  # marca e avança
    estado.tecla("space")
    assert [i.id for i in estado.selecionados()] == ["2", "3"]
    estado.tecla("a")
    assert len(estado.selecionados()) == 5
    estado.tecla("n")
    assert estado.selecionados()[0].id == "4"  # foco quando nada marcado
    assert estado.tecla("enter") == "baixar"
    assert estado.tecla("f") == "enfileirar"
    assert estado.tecla("right") == "abrir"
    assert estado.tecla("left") == "voltar"
    assert estado.tecla("m") == "mais"
    assert estado.acrescentar(_itens(total=3)) == 0  # duplicados fora
    assert estado.acrescentar([ResultadoBusca(id="9", tipo="track", titulo="Novo")]) == 1
    estado.tecla("s")
    assert estado.itens[0].ano == max(i.ano or 0 for i in estado.itens)


def test_renderizar_layouts_e_fallback_estreito():
    estado = busca_mod.EstadoBusca(itens=_itens(), titulo="Busca: x", tipo="track", multiplo=True)
    tabela = busca_mod.renderizar(estado, largura=130)
    assert any("DURAÇÃO" in linha for linha in tabela)
    assert any("┌" in linha for linha in tabela)
    cartao = busca_mod.renderizar(estado, largura=80, preferencia="cartao")
    assert any("[01/05] Item 1 - Artista" in linha for linha in cartao)
    compacto = busca_mod.renderizar(estado, largura=40)  # a-Shell estreito
    assert "[compacto]" in compacto[0]
    assert all(len(linha) <= 41 for linha in compacto)
    assert busca_mod.layout_efetivo("tabela", "track", 40, False) == "compacto"


def test_selecionar_textual_e_interpretar():
    assert busca_mod.interpretar_selecao("1,3-5,3,99", 5) == [0, 2, 3, 4]
    estado = busca_mod.EstadoBusca(itens=_itens(), tipo="artist")
    acao, itens = busca_mod.selecionar_textual(estado, ler=lambda _p: "o 2", imprimir=lambda _x: None)
    assert acao == "abrir" and itens[0].id == "2"
    acao, itens = busca_mod.selecionar_textual(estado, ler=lambda _p: "f 1,3", imprimir=lambda _x: None)
    assert acao == "enfileirar" and [i.id for i in itens] == ["1", "3"]


def test_historico_busca_persistido(tmp_path):
    pasta = str(tmp_path / "cfg")
    busca_mod.salvar_historico(pasta, "daft punk")
    busca_mod.salvar_historico(pasta, "daft punk")  # não repete
    busca_mod.salvar_historico(pasta, "air")
    historico = busca_mod.carregar_historico(pasta)
    assert len(historico) == 2
    assert historico.anterior() == "air"
    assert historico.anterior() == "daft punk"


# -- busca CLI ------------------------------------------------------------------


@pytest.fixture()
def cli_busca(tmp_path, monkeypatch):
    import deezer_dl.cli as cli

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    rotas = {
        "/search/artist": {
            "data": [{"id": 27, "title": "Daft Punk", "nb_album": 4}],
            "total": 1,
        },
        "/artist/27/albums": {
            "data": [
                {
                    "id": 302127,
                    "title": "Discovery",
                    "nb_tracks": 1,
                    "release_date": "2001-03-12",
                    "artist": {"id": 27, "name": "Daft Punk"},
                }
            ],
            "total": 1,
        },
        "/album/302127/tracks": {"data": [FAIXA_BUSCA], "total": 1},
        "/album/302127": {
            "id": 302127,
            "title": "Discovery",
            "artist": {"id": 27, "name": "Daft Punk"},
            "release_date": "2001-03-12",
            "nb_tracks": 1,
            "cover_xl": "https://cdn.example/xl.jpg",
        },
        "/track/3135556": FAIXA_BUSCA,
        "/p.mp3": MP3,
        "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
    }
    # preview_url da faixa aponta p/ cdn.example/p.mp3
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: _cliente_rotas(rotas))
    destino = tmp_path / "saida"
    assert cli.main(["config", "set", "directory", str(destino)]) == 0
    return cli, tmp_path, destino


def test_search_listar_enriquecido_sem_tty(cli_busca, capsys):
    cli, _tmp, _destino = cli_busca
    assert cli.main(["search", "daft", "-t", "artist", "--listar"]) == 0
    saida = capsys.readouterr().out
    assert "Daft Punk" in saida and "4 lanç." in saida


def test_search_interativo_drilldown_e_baixar(cli_busca, monkeypatch, capsys):
    cli, _tmp, destino = cli_busca
    respostas = iter(["o 1", "o 1", "1"])
    monkeypatch.setattr("builtins.input", lambda _p="": next(respostas))
    codigo = cli.main(["search", "daft", "-t", "artist", "--interativo", "--preview", "-sq"])
    assert codigo == 0
    achados = [os.path.join(r, f) for r, _d, fs in os.walk(destino) for f in fs]
    assert any(f.endswith(".mp3") for f in achados)
    assert "Baixando:" in capsys.readouterr().out


def test_search_interativo_enfileirar(cli_busca, monkeypatch, capsys):
    cli, tmp_path, _destino = cli_busca
    monkeypatch.setattr("builtins.input", lambda _p="": "f 1")
    assert cli.main(["search", "daft", "-t", "artist", "--interativo"]) == 0
    fila = tmp_path / "fila-unica"
    itens = [json.loads(p.read_text()) for p in fila.glob("*.link")]
    assert itens and itens[0]["programa"] == "deezer"
    assert itens[0]["nome"] == "Daft Punk"
    assert "Fila: adicionado" in capsys.readouterr().out


# -- pipeline -------------------------------------------------------------------


def test_trabalhadores_adaptativos_e_delay():
    from deezer_dl.downloads.downloader import (
        trabalhadores_efetivos,
        trabalhadores_iniciais,
    )

    settings = Settings(max_workers=8, adaptive_workers=True)
    # AIMD: efetivo é o teto; largada em ceil(sqrt(total)).
    assert trabalhadores_efetivos(settings, 1) == 1
    assert trabalhadores_efetivos(settings, 16) == 8
    assert trabalhadores_iniciais(settings, 16) == 4
    assert trabalhadores_efetivos(settings, 500) == 8
    settings.adaptive_workers = False
    assert trabalhadores_efetivos(settings, 2) == 2


def test_pipeline_letra_fora_do_worker_e_capas_sobrepostas(tmp_path, monkeypatch):
    import deezer_dl.downloads.downloader as downloader
    from deezer_dl.downloads.downloader import PlanoLote, baixar_plano

    ordem = []

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            ordem.append(f"audio:{faixa.id}")
            return MP3

    def letra_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        ordem.append(f"letra:{faixa.id}")

    monkeypatch.setattr(downloader, "_completar_letra", letra_fake)
    settings = Settings(directory=str(tmp_path), preview=True, max_workers=2, lyrics=True)
    faixas = [
        Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="9", numero=i) for i in (1, 2)
    ]
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path / "album"))

    def buscar_capas():
        ordem.append("capas")
        return {"9": (b"\xff\xd8\xff" + b"\x00" * 50, "Deezer")}

    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano, buscar_capas=buscar_capas))
    assert all(not r.erro for r in resultados)
    assert plano.capas["9"][1] == "Deezer"
    # Letra sobreposta: entrega fora do worker de áudio, sem
    # serializar o lote (não espera todos os áudios p/ começar).
    assert ordem.index("letra:1") > ordem.index("audio:1")
    assert ordem.index("letra:2") > ordem.index("audio:2")


def test_no_pipeline_letra_no_worker(tmp_path, monkeypatch):
    import deezer_dl.downloads.downloader as downloader
    from deezer_dl.downloads.downloader import PlanoLote, baixar_plano

    ordem = []

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            ordem.append(f"audio:{faixa.id}")
            return MP3

    monkeypatch.setattr(
        downloader,
        "_completar_letra",
        lambda *a, **k: ordem.append(f"letra:{a[2].id}"),
    )
    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True, pipeline=False)
    faixas = [
        Faixa(id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="9", numero=i) for i in (1, 2)
    ]
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path / "album"))
    asyncio.run(baixar_plano(settings, ClienteFake(), plano))
    assert ordem == ["audio:1", "letra:1", "audio:2", "letra:2"]


def test_capas_paralelas_limitadas(monkeypatch):
    import deezer_dl.downloads.capa as capa_mod

    simultaneas = 0
    pico = 0

    def capa_fake(settings, cliente, grupo):
        nonlocal simultaneas, pico
        simultaneas += 1
        pico = max(pico, simultaneas)
        time.sleep(0.05)
        simultaneas -= 1
        return b"jpg", b"jpg", "Deezer"

    monkeypatch.setattr(capa_mod, "buscar_capas_album", capa_fake)
    faixas = [Faixa(id=str(i), titulo="T", artista="A", album=f"Al{i}", album_id=str(i)) for i in range(8)]
    capas = capa_mod.capas_do_plano(Settings(), object(), faixas, trabalhadores=8)
    assert len(capas) == 8
    assert 1 < pico <= 4  # paralelo, mas limitado


def test_flags_mortas_removidas_e_honradas():
    import deezer_dl.cli as cli

    parser = cli._parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "123", "--segment-workers", "2"])
    with pytest.raises(SystemExit):
        parser.parse_args(["dl", "123", "--download-parts", "2"])
    args = parser.parse_args(
        ["dl", "123", "--adaptive-workers", "--no-pipeline", "--limit-rate", "5M", "--delay", "1.5"]
    )
    settings = Settings()
    cli._aplicar_flags(args, settings)
    assert settings.adaptive_workers and not settings.pipeline
    assert settings.limit_rate == "5M" and settings.delay == 1.5
    assert not hasattr(settings, "segment_workers")


# -- retroativos ------------------------------------------------------------------


def _ogg_minimo(caminho):
    poli = 0x04C11DB7
    tabela = []
    for i in range(256):
        resto = i << 24
        for _ in range(8):
            resto = ((resto << 1) ^ poli) & 0xFFFFFFFF if resto & 0x80000000 else (resto << 1) & 0xFFFFFFFF
        tabela.append(resto)

    def crc(dados):
        resto = 0
        for byte in dados:
            resto = ((resto << 8) & 0xFFFFFFFF) ^ tabela[((resto >> 24) ^ byte) & 0xFF]
        return resto

    def pagina(payload, sequencia, bos=False):
        segmentos = []
        restante = len(payload)
        while restante >= 255:
            segmentos.append(255)
            restante -= 255
        segmentos.append(restante)
        cabecalho = struct.pack(
            "<4sBBqIIIB", b"OggS", 0, 2 if bos else 0, 0, 1234, sequencia, 0, len(segmentos)
        ) + bytes(segmentos)
        dados = bytearray(cabecalho + payload)
        dados[22:26] = struct.pack("<I", crc(bytes(dados)))
        return bytes(dados)

    id_header = b"\x01vorbis" + struct.pack("<IBIiiiBB", 0, 2, 44100, 0, 128000, 0, 0xB8, 1)
    comentario = b"TITLE=Teste"
    comment = (
        b"\x03vorbis"
        + struct.pack("<I", 0)
        + struct.pack("<I", 1)
        + struct.pack("<I", len(comentario))
        + comentario
        + b"\x01"
    )
    setup = b"\x05vorbis" + b"\x00" * 10
    caminho.write_bytes(pagina(id_header, 0, bos=True) + pagina(comment + setup, 1))
    return caminho


def test_retag_m4a_opus_ogg(tmp_path):
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    from deezer_dl.biblioteca.local import retag_agrupado

    m4a = _m4a_minimo(tmp_path / "a.m4a")
    audio = MP4(str(m4a))
    audio.add_tags()
    audio.tags["\xa9nam"] = ["Um"]
    audio.tags["\xa9ART"] = ["Artista; Convidado"]
    audio.tags["aART"] = ["Artista"]
    audio.tags["\xa9alb"] = ["Álbum"]
    audio.tags["\xa9gen"] = ["Rock; Pop"]
    audio.save()

    opus = _opus_minimo(tmp_path / "b.opus")
    audio_opus = OggOpus(str(opus))
    audio_opus["TITLE"] = ["Dois"]
    audio_opus["ARTIST"] = ["Artista; Convidado"]
    audio_opus["ALBUMARTIST"] = ["Artista"]
    audio_opus["ALBUM"] = ["Álbum"]
    audio_opus["GENRE"] = ["Rock; Pop"]
    audio_opus.save()

    ogg = _ogg_minimo(tmp_path / "c.ogg")
    audio_ogg = OggVorbis(str(ogg))
    audio_ogg["ARTIST"] = ["Artista; Convidado"]
    audio_ogg["ALBUMARTIST"] = ["Artista"]
    audio_ogg["ALBUM"] = ["Álbum"]
    audio_ogg["GENRE"] = ["Jazz"]
    audio_ogg.save()

    alterados, erros, _grupos = retag_agrupado(str(tmp_path), multi=True, workers=3)
    assert not erros and alterados == 3
    assert MP4(str(m4a)).tags["\xa9ART"] == ["Artista", "Convidado"]
    assert OggOpus(str(opus))["artist"] == ["Artista", "Convidado"]
    # Gênero do álbum unifica (Rock;Pop vence 2x1) nos três formatos.
    assert MP4(str(m4a)).tags["\xa9gen"] == ["Rock", "Pop"]
    assert OggVorbis(str(ogg))["genre"] == ["Rock", "Pop"]
    # Segunda passada: diff real, nada regrava.
    alterados2, erros2, _ = retag_agrupado(str(tmp_path), multi=True, workers=3)
    assert alterados2 == 0 and not erros2


def test_duplicates_por_isrc_e_workers(tmp_path):
    from deezer_dl.api.models import Faixa as _Faixa
    from deezer_dl.biblioteca.local import duplicatas
    from deezer_dl.tags import escrita

    for nome, faixa_id in (("a.mp3", "1"), ("b.mp3", "2"), ("c.mp3", "3")):
        caminho = tmp_path / nome
        caminho.write_bytes(MP3 + nome.encode())  # conteúdo distinto
        escrita.gravar(
            str(caminho),
            _Faixa(
                id=faixa_id,
                titulo=nome,
                artista="A",
                album="Al",
                isrc="GBDUW0000059" if nome != "c.mp3" else "OUTRO0000001",
            ),
        )
    por_isrc = duplicatas(str(tmp_path), por_isrc=True, workers=2)
    assert list(por_isrc) == ["isrc:GBDUW0000059"]
    assert len(por_isrc["isrc:GBDUW0000059"]) == 2
    assert duplicatas(str(tmp_path), workers=2) == {}


def test_scan_dispara_comparacao_e_library_acoes(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa as _Faixa
    from deezer_dl.tags import escrita

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = raiz / "01. Um.mp3"
    caminho.write_bytes(MP3)
    escrita.gravar(
        str(caminho),
        _Faixa(id="1", titulo="Um", artista="Artista", album="Álbum", isrc="GBDUW0000059"),
    )
    assert cli.main(["sync-db", str(raiz), "--max-workers", "2"]) == 0
    capsys.readouterr()
    novo = raiz / "02. Dois.mp3"
    novo.write_bytes(MP3)
    assert cli.main(["scan", str(raiz), "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["novos_no_disco"] == [str(novo)]
    assert dados["sem_id"] == [str(novo)]
    assert cli.main(["library", "albuns", str(raiz)]) == 0
    assert "Artista — Álbum" in capsys.readouterr().out
    assert cli.main(["library", "sem-tags", str(raiz)]) == 0
    assert "[02/02] ⚠ Dois" in capsys.readouterr().out  # posição real no total verificado
    assert cli.main(["library", str(raiz)]) == 0  # forma antiga segue valendo


def test_tags_flags_offline_suggest_continuous_covers(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa as _Faixa
    from deezer_dl.tags import escrita

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    for numero, disco in ((1, 1), (1, 2)):
        caminho = raiz / f"disco{disco}.mp3"
        caminho.write_bytes(MP3)
        escrita.gravar(
            str(caminho),
            _Faixa(
                id=str(disco),
                titulo=f"Faixa disco {disco}",
                artista="Artista",
                album="Álbum",
                numero=numero,
                total_faixas=1,
                disco=disco,
                total_discos=2,
            ),
        )
    assert cli.main(["tags", str(raiz), "--offline", "--covers-only"]) == 2  # erro de uso
    assert "offline" in capsys.readouterr().err
    assert (
        cli.main(
            [
                "tags",
                str(raiz),
                "--offline",
                "--continuous-track-numbers",
                "--suggest-names",
                "--max-workers",
                "2",
            ]
        )
        == 0
    )
    saida = capsys.readouterr().out
    assert "NOMES SUGERIDOS" in saida
    from mutagen.mp3 import MP3 as MutagenMP3

    # --suggest-names é só leitura igual qobuz: nada gravado.
    assert str(MutagenMP3(str(raiz / "disco2.mp3")).tags["TRCK"]) == "1/1"
    assert cli.main(["tags", str(raiz), "--offline", "--continuous-track-numbers"]) == 0
    assert str(MutagenMP3(str(raiz / "disco2.mp3")).tags["TRCK"]) == "2/2"


def test_sync_favorites_diff_e_every(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    destino = tmp_path / "saida"
    assert cli.main(["config", "set", "directory", str(destino)]) == 0
    faixas = [
        Faixa(id="1", titulo="Um", artista="A", album="Al", album_id="9", numero=1),
        Faixa(id="2", titulo="Dois", artista="A", album="Al", album_id="9", numero=2),
    ]

    class ClienteFake:
        tem_arl = False

        def favoritos_faixas(self, limite=1000):
            return list(faixas)

        def baixar_preview(self, faixa):
            return MP3

        def baixar_capa(self, url):
            return b"\xff\xd8\xff" + b"\x00" * 50

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake())
    # Primeira sync --download-new: todos novos; estado gravado.
    assert cli.main(["sync-favorites", "--preview", "--download-new", "-y"]) == 0
    saida = capsys.readouterr().out
    assert "[01/02] • Um - A" in saida and "[02/02] • Dois - A" in saida
    # Segunda: nada novo, nada baixa.
    assert cli.main(["sync-favorites", "--preview", "--download-new", "-y"]) == 0
    assert "já sincronizada (2 faixa(s))" in capsys.readouterr().out
    # --download-missing com tudo no disco: nada faltante.
    assert cli.main(["sync-favorites", "--preview", "--download-missing", "-y"]) == 0
    assert "já sincronizada (2 faixa(s))" in capsys.readouterr().out
    # --every repete (sono falso interrompe na 2ª volta).
    dormidas = []

    dormir_real = cli.asyncio.sleep

    async def dormir(segundos):
        # Polling da linha viva (ms) não é o sono do --every.
        if segundos < 60:
            await dormir_real(segundos)
            return
        dormidas.append(segundos)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.asyncio, "sleep", dormir)
    assert cli.main(["sync-favorites", "--preview", "--every", "5", "-y"]) == 130
    assert dormidas == [300]


def test_watch_observa_pasta_para_letras(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa as _Faixa
    from deezer_dl.tags import escrita

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = raiz / "01. Um.mp3"
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), _Faixa(id="1", titulo="Um", artista="Artista", album="Álbum"))

    def letra_fake(settings, faixa, destino, **kwargs):
        escrita.gravar_valores(destino, {"LYRICS": ["[00:01.00] Um"]})
        return {"success": True, "source": "teste"}

    monkeypatch.setattr("deezer_dl.letras.servico.buscar_e_gravar", letra_fake)
    assert cli.main(["watch", str(raiz), "--uma-vez"]) == 0
    saida = capsys.readouterr().out
    assert "gravada (sem sincronização · via teste)" in saida and "[01/01]" in saida
    from deezer_dl.biblioteca.local import letra_embutida

    assert "Um" in letra_embutida(str(caminho))
    # Watch não é favoritos: sem login não pede conta.
    assert "login" not in saida.lower()


def test_tags_covers_only_embute_capa(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa as _Faixa
    from deezer_dl.biblioteca.local import tem_capa
    from deezer_dl.tags import escrita

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = raiz / "01. Um.mp3"
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), _Faixa(id="3135556", titulo="Um", artista="Artista", album="Álbum"))
    assert not tem_capa(str(caminho))
    rotas = {
        "/track/3135556": FAIXA_BUSCA,
        "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
    }
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: _cliente_rotas(rotas))
    assert cli.main(["tags", str(raiz), "--covers-only", "--max-workers", "2"]) == 0
    assert tem_capa(str(caminho))
    assert "Capas" in capsys.readouterr().out
    # Sem --force-covers, segunda passada não refaz.
    assert cli.main(["tags", str(raiz), "--covers-only"]) == 0
