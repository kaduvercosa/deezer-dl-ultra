"""Regressões dos apontamentos do devin no PR #8 (9 + 5 novos).

Tipo de destino explícito (álbum/playlist/retry) x etiqueta de
qualidade real, repetição Hi-Res sem cópia extra, retag incremental
com catálogo completo, ``cover_priority`` validado antes de gravar,
checkpoint por arquivo/etapa, ReplayGain pendente fora do progresso,
letra incremental por formato/local e logs sem URL assinada/token.
Novos: completo não reaproveita prévia/MP3 de fallback
(``--no-fallback``), retry de álbum parcial dentro da pasta
etiquetada, faixa avulsa sem desmembrar álbum misto, retag
``--tag-only`` encontrando a pasta etiquetada e retag incremental
amarrado às opções efetivas (``--no-replaygain-tag`` remove o
ReplayGain). Tudo offline, cliente falso.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
from types import SimpleNamespace

import pytest

import deezer_dl.cli as cli
from deezer_dl.api.models import Album, Faixa
from deezer_dl.biblioteca import local as local_mod
from deezer_dl.biblioteca.progresso import Progresso
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.nucleo.exceptions import ConfigError
from deezer_dl.tags import escrita, replaygain
from tests.unit.test_hires import _ClienteFlac, _flac
from tests.unit.test_modos import MP3


def _faixa(fid: str, titulo: str, numero: int, **kw) -> Faixa:
    kw.setdefault("total_faixas", 3)
    kw.setdefault("album_id", "9")
    kw.setdefault("ano", 2026)
    kw.setdefault("genero", "Rock")
    return Faixa(id=fid, titulo=titulo, artista="Artista", album="Álbum", numero=numero, **kw)


def _mp3(caminho, faixa: Faixa, **kw) -> str:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), faixa, **kw)
    return str(caminho)


def _config(tmp_path, monkeypatch, destino) -> None:
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["config", "set", "directory", str(destino)]) == 0


# -- 1. álbum inteiro (rota pública) ganha a etiqueta real --------------------


def test_devin_album_cli_quality3_pasta_etiquetada(tmp_path, monkeypatch):
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)
    faixas = [_faixa("1", "Um", 1, total_faixas=2), _faixa("2", "Dois", 2, total_faixas=2)]

    class ClienteFake(_ClienteFlac):
        def album(self, album_id):
            return Album(id=album_id, titulo="Álbum", artista="Artista", ano=2026, faixas=list(faixas))

    monkeypatch.setattr(
        cli, "_cliente", lambda args, settings: ClienteFake({"1": (24, 192000), "2": (24, 192000)})
    )
    codigo = cli.main(["dl", "https://www.deezer.com/album/9", "--quality", "3", "--no-cover", "--no-lyrics"])
    assert codigo == 0
    etiquetada = destino / "Album" / "Artista - Álbum (2026) [FLAC 24／192]"
    assert sorted(p.name for p in etiquetada.glob("*.flac")) == ["01. Um.flac", "02. Dois.flac"]
    assert not (destino / "Album" / "Artista - Álbum (2026)").exists()
    # Tipo explícito: playlist nunca é álbum, ordem_completa à parte.
    settings = Settings(directory=str(destino), quality=3, lyrics=False)
    assert downloader.planejar_album(settings, None, faixas).tipo_destino == "album"
    plano_playlist = downloader.planejar_playlist(settings, None, "Mix", faixas)
    assert plano_playlist.tipo_destino == "playlist" and plano_playlist.ordem_completa is True


# -- 2. retry de playlist não move a coleção ----------------------------------


def test_devin_retry_playlist_quality3_fica_na_pasta_da_sentinela(tmp_path, monkeypatch):
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)
    for chave, valor in (
        ("quality", "3"),
        ("lyrics", "false"),
        ("embed_art", "false"),
        ("save_cover_file", "false"),
    ):
        assert cli.main(["config", "set", chave, valor]) == 0
    pasta = destino / "Mix"
    _mp3(pasta / "01. Um.mp3", _faixa("1", "Um", 1))
    _mp3(pasta / "02. Dois.mp3", _faixa("2", "Dois", 2))
    (pasta / "playlist.m3u").write_text("#EXTM3U\n01. Um.mp3\n02. Dois.mp3\n", encoding="utf-8")
    (pasta / ".missing.txt").write_text(
        "#contexto:playlist-id:99:Mix\n#preview:0\n"
        "#faixa:1|1|3|01. Um.mp3\n#faixa:2|2|3|02. Dois.mp3\n#faixa:3|3|3|03. Tres.flac\n3\n",
        encoding="utf-8",
    )

    class ClienteFake(_ClienteFlac):
        def faixa(self, faixa_id):
            return _faixa(faixa_id, "Tres", 3)

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake({"3": (24, 192000)}))
    assert cli.main(["retry", str(destino)]) == 0
    # A coleção inteira continua na pasta da sentinela, com M3U.
    assert (pasta / "03. Tres.flac").is_file()
    assert (pasta / "01. Um.mp3").is_file() and (pasta / "02. Dois.mp3").is_file()
    assert (pasta / "playlist.m3u").read_text(encoding="utf-8").splitlines() == [
        "#EXTM3U",
        "01. Um.mp3",
        "02. Dois.mp3",
        "03. Tres.flac",
    ]
    assert not list(destino.glob("*[FLAC*"))


# -- 3. repetir Hi-Res não deixa cópia extra ----------------------------------


def test_devin_repetir_hires_reconhece_etiquetada_sem_copia(tmp_path):
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    faixa = _faixa("1", "Um", 1, total_faixas=1)
    cliente = _ClienteFlac({"1": (24, 192000)})
    plano = downloader.planejar_album(settings, None, [faixa])
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    assert cliente.qualidades == [3]
    # Repetição: reconhece a entrega etiquetada por identidade,
    # não baixa outra cópia p/ a pasta sem etiqueta.
    plano2 = downloader.planejar_album(settings, None, [faixa])
    resultados2 = asyncio.run(downloader.baixar_plano(settings, cliente, plano2))
    assert cliente.qualidades == [3]  # nenhum download novo
    assert resultados2[0].pulada is True
    assert resultados2[0].caminho == resultados[0].caminho
    assert plano2.pasta == plano.pasta
    assert len(list((tmp_path / "dl").rglob("*.flac"))) == 1
    assert not (tmp_path / "dl" / "Album" / "Artista - Álbum (2026)").exists()
    # Renomeado à mão na pasta etiquetada: identidade manda, não o nome.
    renomeado = os.path.join(os.path.dirname(resultados[0].caminho), "renomeada.flac")
    os.rename(resultados[0].caminho, renomeado)
    plano3 = downloader.planejar_album(settings, None, [faixa])
    resultados3 = asyncio.run(downloader.baixar_plano(settings, cliente, plano3))
    assert cliente.qualidades == [3]
    assert resultados3[0].caminho == renomeado
    assert len(list((tmp_path / "dl").rglob("*.flac"))) == 1


def test_devin_homonimo_alheio_no_destino_nao_vira_resultado(tmp_path):
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    destino = tmp_path / "dl" / "Artista - Álbum (2026) [FLAC 24／192]"
    destino.mkdir(parents=True)
    homonimo = destino / "01. Um.flac"
    homonimo.write_bytes(_flac(24, 192000))
    escrita.gravar(str(homonimo), _faixa("999", "Um", 1, total_faixas=1))
    faixa = _faixa("1", "Um", 1, total_faixas=1)
    plano = downloader.planejar_album(settings, None, [faixa])
    resultados = asyncio.run(downloader.baixar_plano(settings, _ClienteFlac({"1": (24, 192000)}), plano))
    # Conflito fica na origem e o resultado aponta p/ ela, nunca
    # p/ o homônimo de outra faixa; o homônimo fica intacto.
    assert resultados[0].caminho != str(homonimo)
    assert os.path.isfile(resultados[0].caminho)
    assert downloader.id_da_tag(resultados[0].caminho) == "1"
    assert downloader.id_da_tag(str(homonimo)) == "999"


# -- 4. retag incremental calcula no catálogo completo ------------------------


def test_devin_retag_incremental_nao_corrompe_numeracao_nem_genero(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminhos = [
        _mp3(raiz / f"{n:02d}. Faixa {n}.mp3", _faixa(str(n), f"Faixa {n}", n, total_faixas=10))
        for n in range(1, 11)
    ]
    assert cli.main(["tags", str(raiz), "--offline", "--continuous-track-numbers"]) == 0
    # Edita uma tag da faixa 6: só ela vira candidata do incremental.
    escrita.gravar_valores(caminhos[5], {"GENRE": ["Outro"]})
    assert cli.main(["tags", str(raiz), "--offline", "--incremental", "--continuous-track-numbers"]) == 0
    from mutagen.mp3 import MP3 as MutagenMP3

    assert str(MutagenMP3(caminhos[5]).tags["TRCK"]) == "6/10"  # nunca 1/1
    assert local_mod._tags(caminhos[5])["genre"] == ["Rock"]  # voto do álbum inteiro


# -- 5. cover_priority inválido não grava nem bloqueia a correção -------------


def test_devin_cover_priority_invalido_nao_grava_e_correcao_funciona(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["config", "set", "directory", str(tmp_path / "saida")]) == 0
    assert cli.main(["config", "set", "cover_priority", "apple,apple"]) == 1
    caminho = settings_mod.caminho_config(str(tmp_path / "cfg"))
    assert "apple,apple" not in open(caminho, encoding="utf-8").read()
    assert settings_mod.carregar(str(tmp_path / "cfg")).cover_priority == "apple,deezer"
    # Arquivo já inválido (escrito à mão/versão antiga): o próprio
    # `config set` que corrige não pode falhar ao carregar.
    texto = open(caminho, encoding="utf-8").read()
    texto = texto.replace("cover_priority = apple,deezer", "cover_priority = apple,apple")
    open(caminho, "w", encoding="utf-8").write(texto)
    assert cli.main(["config", "set", "cover_priority", "apple,deezer"]) == 0
    assert settings_mod.carregar(str(tmp_path / "cfg")).cover_priority == "apple,deezer"
    # Normalização compartilhada: espaços/caixa gravam canônico.
    novo = settings_mod.definir("cover_priority", " Deezer , Apple ", str(tmp_path / "cfg"))
    assert novo.cover_priority == "deezer,apple"
    with pytest.raises(ConfigError):
        settings_mod.definir("cover_priority", "spotify", str(tmp_path / "cfg"))
    assert settings_mod.carregar(str(tmp_path / "cfg")).cover_priority == "deezer,apple"


# -- 6. checkpoint por arquivo: interrupção não perde o concluído -------------


def test_devin_tags_interrompido_mantem_checkpoint_dos_concluidos(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminhos = [_mp3(raiz / f"{n:02d}. Faixa {n}.mp3", _faixa(str(n), f"Faixa {n}", n)) for n in (1, 2, 3)]
    original = local_mod._normalizar_arquivo
    chamadas = {"n": 0}

    def interrompe_no_segundo(caminho, **kw):
        chamadas["n"] += 1
        if chamadas["n"] == 2:
            raise KeyboardInterrupt
        return original(caminho, **kw)

    monkeypatch.setattr(local_mod, "_normalizar_arquivo", interrompe_no_segundo)
    assert cli.main(["tags", str(raiz), "--max-workers", "1"]) == 130
    assert chamadas["n"] == 2
    progresso = Progresso.abrir(
        str(tmp_path / "cfg"),
        str(raiz),
        "tags-explicito-unico:single:por-disco:sem-omitir:capa:apple,deezer:embed:sem-mb",
    )
    assert progresso.interrompido
    progresso.ligar_pulo()
    restantes, pulados = progresso.filtrar(caminhos)
    assert pulados == 1 and restantes == caminhos[1:]


def test_devin_lyrics_interrompido_mantem_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    for n in (1, 2, 3):
        _mp3(raiz / f"{n:02d}. Faixa {n}.mp3", _faixa(str(n), f"Faixa {n}", n))
    chamadas: list[str] = []
    interromper = {"sim": True}

    def processa(args, settings, caminho, *, force=False, dry_run=False):
        chamadas.append(os.path.basename(caminho))
        if interromper["sim"] and len(chamadas) == 2:
            interromper["sim"] = False
            raise KeyboardInterrupt
        escrita.gravar_valores(caminho, {"LYRICS": ["[00:01.00]oi"]})
        return "gravada", "fake"

    monkeypatch.setattr(cli, "_processar_letra_arquivo", processa)
    assert cli.main(["lyrics", str(raiz), "--max-workers", "1"]) == 130
    chamadas.clear()
    assert cli.main(["lyrics", str(raiz), "--resume", "--max-workers", "1"]) == 0
    # A concluída antes da interrupção não é reprocessada.
    assert chamadas == ["02. Faixa 2.mp3", "03. Faixa 3.mp3"]


def test_devin_replaygain_checkpoint_por_arquivo(tmp_path):
    caminhos = [_mp3(tmp_path / f"{n}.mp3", _faixa(str(n), f"Faixa {n}", n)) for n in (1, 2)]
    estados: list[tuple[str, str]] = []

    def medir(caminho, *, ffmpeg_location="", tolerante=False):
        if caminho == caminhos[1]:
            raise KeyboardInterrupt
        return SimpleNamespace(ganho_db=-4.0, pico=0.89, medicao_tolerante=False), ""

    with pytest.raises(KeyboardInterrupt):
        replaygain.completar_pasta(
            str(tmp_path), arquivos=caminhos, medir=medir, ao_processar=lambda c, e: estados.append((c, e))
        )
    assert estados == [(caminhos[0], "gravado")]


# -- 7. ReplayGain pendente/erro não vira progresso ---------------------------


def test_devin_replaygain_sem_ffmpeg_nao_pula_no_incremental(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminho = _mp3(raiz / "01. Um.mp3", _faixa("1", "Um", 1))
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (None, "FFmpeg não encontrado"),
    )
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["replaygain_alterados"] == 0
    assert "replaygain_track_gain" not in local_mod._tags(caminho)
    # FFmpeg instalado depois: o incremental mede, não pula.
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (
            SimpleNamespace(ganho_db=-4.0, pico=0.89125094, medicao_tolerante=False),
            "",
        ),
    )
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--incremental", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["replaygain_alterados"] == 1
    assert local_mod._tags(caminho)["replaygain_track_gain"] == ["-4.00 dB"]
    # E agora sim: válido vira checkpoint e o próximo incremental pula.
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--incremental", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["pulados_resume"] == 1 and dados["replaygain_alterados"] == 0


def test_devin_replaygain_com_erro_nao_marca_progresso(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminho = _mp3(raiz / "01. Um.mp3", _faixa("1", "Um", 1))

    def explode(c, *, ffmpeg_location="", tolerante=False):
        raise RuntimeError("medição quebrou")

    monkeypatch.setattr(replaygain, "_medir_padrao", explode)
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--json"]) == 1
    capsys.readouterr()
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (
            SimpleNamespace(ganho_db=-4.0, pico=0.89, medicao_tolerante=False),
            "",
        ),
    )
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--incremental", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["replaygain_alterados"] == 1
    assert local_mod._tags(caminho)["replaygain_track_gain"] == ["-4.00 dB"]


# -- 8. letra incremental por formato/local, saída ausente e --force ----------


def test_devin_lyrics_incremental_respeita_formato_local_e_force(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminho = _mp3(raiz / "01. Um.mp3", _faixa("1", "Um", 1), letra="[00:01.00]oi")
    chamadas: list[tuple[str, str]] = []

    def processa(args, settings, caminho_audio, *, force=False, dry_run=False):
        chamadas.append((settings.lyrics_format, settings.lyrics_location))
        if settings.lyrics_location in ("arquivo", "ambos"):
            base = os.path.splitext(caminho_audio)[0]
            formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
            for formato in formatos:
                with open(base + "." + formato, "w", encoding="utf-8") as fh:
                    fh.write("letra")
        return "gravada", "fake"

    monkeypatch.setattr(cli, "_processar_letra_arquivo", processa)
    assert cli.main(["lyrics", str(raiz), "--formato", "lrc", "--local", "embutida"]) == 0
    # Formato/local novos com --incremental: não pula, cria o .ttml.
    assert cli.main(["lyrics", str(raiz), "--formato", "ttml", "--local", "arquivo", "--incremental"]) == 0
    assert (raiz / "01. Um.ttml").is_file()
    assert chamadas == [("lrc", "embutida"), ("ttml", "arquivo")]
    # Mesmo requisito, saída presente: pula.
    assert cli.main(["lyrics", str(raiz), "--formato", "ttml", "--local", "arquivo", "--incremental"]) == 0
    assert len(chamadas) == 2
    # Saída externa apagada (assinatura do áudio igual): volta.
    os.remove(raiz / "01. Um.ttml")
    assert cli.main(["lyrics", str(raiz), "--formato", "ttml", "--local", "arquivo", "--incremental"]) == 0
    assert len(chamadas) == 3 and (raiz / "01. Um.ttml").is_file()
    # --force ignora o checkpoint mesmo com --incremental.
    assert (
        cli.main(["lyrics", str(raiz), "--formato", "ttml", "--local", "arquivo", "--incremental", "--force"])
        == 0
    )
    assert len(chamadas) == 4
    assert os.path.isfile(caminho)


# -- 9. logs padrão sem URL assinada nem token de webhook ---------------------


def test_devin_logs_padrao_sem_url_assinada_nem_token():
    nomes_http = ("httpx", "httpcore", "urllib3", "requests", "aiohttp", "hpack", "h2")
    nomes = ("deezer_dl", *nomes_http, "httpcore.http2", "hpack.hpack")
    niveis = {nome: logging.getLogger(nome).level for nome in nomes}
    nivel_raiz = logging.getLogger().level
    try:
        cli._configurar_logging([])
        # INFO padrão é do programa; HTTP de terceiros fica fora.
        assert logging.getLogger("deezer_dl").level == logging.INFO
        for nome in nomes_http:
            assert logging.getLogger(nome).getEffectiveLevel() >= logging.WARNING
        assert any(
            isinstance(filtro, cli._FiltroRedacaoLog)
            for manipulador in logging.getLogger().handlers
            for filtro in manipulador.filters
        )
        fluxo = io.StringIO()
        manipulador = logging.StreamHandler(fluxo)
        manipulador.addFilter(cli._FiltroRedacaoLog())
        logger = logging.getLogger("deezer_dl.teste")
        logger.addHandler(manipulador)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        try:
            logger.info("HTTP Request: GET https://cdn.exemplo/audio.flac?sig=segredo-assinado HTTP/1.1 200")
            logger.warning("webhook https://hooks.exemplo/services/T000/B000/token-webhook falhou")
            try:
                raise RuntimeError("GET https://api.exemplo/x?access_token=segredo-token")
            except RuntimeError:
                logger.warning("falha com token=segredo-solto", exc_info=True)
        finally:
            logger.removeHandler(manipulador)
            logger.propagate = True
        saida = fluxo.getvalue()
        assert "segredo" not in saida and "token-webhook" not in saida
        assert "https://cdn.exemplo/<redacted>" in saida
        assert "https://hooks.exemplo/<redacted>" in saida

        cli._configurar_logging(["--log-level", "DEBUG"])
        assert logging.getLogger("deezer_dl").level == logging.DEBUG
        for nome in (*nomes_http, "httpcore.http2", "hpack.hpack"):
            assert logging.getLogger(nome).getEffectiveLevel() >= logging.WARNING
    finally:
        for nome, nivel in niveis.items():
            logging.getLogger(nome).setLevel(nivel)
        logging.getLogger().setLevel(nivel_raiz)


# -- 10. completo não reaproveita prévia nem MP3 de fallback -------------------


def test_devin_completo_nao_reaproveita_preview(tmp_path):
    faixa = _faixa("1", "Um", 1, total_faixas=1)

    class ClientePreview:
        tem_arl = False

        def baixar_preview(self, faixa_preview):
            return MP3

    settings_preview = Settings(directory=str(tmp_path / "dl"), quality=3, preview=True, lyrics=False)
    plano_preview = downloader.planejar_album(settings_preview, None, [faixa])
    resultados_preview = asyncio.run(
        downloader.baixar_plano(settings_preview, ClientePreview(), plano_preview)
    )
    pasta_preview = tmp_path / "dl" / "Album" / "Artista - Álbum (2026) [MP3 prévia]"
    assert resultados_preview[0].caminho == str(pasta_preview / "01. Um.mp3")
    assert "prévia" in downloader.qualidade_da_tag(resultados_preview[0].caminho)

    # Pedir a faixa completa depois: a prévia (mesmo ID) não pula a
    # transferência; o FLAC nasce na pasta etiquetada e a prévia fica.
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    cliente = _ClienteFlac({"1": (24, 192000)})
    plano = downloader.planejar_album(settings, None, [faixa])
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    assert cliente.qualidades == [3]
    assert resultados[0].pulada is False
    assert resultados[0].caminho == str(
        tmp_path / "dl" / "Album" / "Artista - Álbum (2026) [FLAC 24／192]" / "01. Um.flac"
    )
    assert (pasta_preview / "01. Um.mp3").is_file()

    # Prévia identificada pelo COMMENT dentro de pasta etiquetada
    # também não satisfaz o pedido completo.
    destino2 = tmp_path / "dl2"
    etiquetada = destino2 / "Artista - Álbum (2026) [FLAC 24／192]"
    _mp3(etiquetada / "01. Um.mp3", faixa, qualidade_real="MP3 prévia 30s · 128 kbps")
    settings2 = Settings(directory=str(destino2), quality=3, lyrics=False)
    cliente2 = _ClienteFlac({"1": (24, 192000)})
    plano2 = downloader.planejar_album(settings2, None, [faixa])
    resultados2 = asyncio.run(downloader.baixar_plano(settings2, cliente2, plano2))
    assert cliente2.qualidades == [3] and resultados2[0].pulada is False
    assert resultados2[0].caminho == str(etiquetada / "01. Um.flac")
    assert (etiquetada / "01. Um.mp3").is_file()


def test_devin_no_fallback_nao_reaproveita_mp3_de_fallback(tmp_path):
    faixa = _faixa("1", "Um", 1, total_faixas=1)
    etiquetada = tmp_path / "dl" / "Artista - Álbum (2026) [MP3 320]"
    _mp3(etiquetada / "01. Um.mp3", faixa, qualidade_real="MP3 320 kbps")
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False, allow_quality_fallback=False)
    cliente = _ClienteFlac({"1": (24, 192000)})
    plano = downloader.planejar_album(settings, None, [faixa])
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    # --no-fallback: o MP3 anterior não substitui o FLAC pedido.
    assert cliente.qualidades == [3] and resultados[0].pulada is False
    # Caminho exato via tmp_path: separador literal "/" quebra no
    # Windows, onde caminho usa "\" (CI cross-platform do PR #8).
    assert resultados[0].caminho == str(
        tmp_path / "dl" / "Artista - Álbum (2026) [FLAC 24／192]" / "01. Um.flac"
    )
    assert (etiquetada / "01. Um.mp3").is_file()


# -- 11. retry de álbum parcial grava dentro da pasta etiquetada --------------


def test_devin_retry_album_parcial_quality3_fica_na_etiquetada(tmp_path, monkeypatch):
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)
    for chave, valor in (("lyrics", "false"), ("embed_art", "false"), ("save_cover_file", "false")):
        assert cli.main(["config", "set", chave, valor]) == 0
    faixas = [_faixa("1", "Um", 1, total_faixas=2), _faixa("2", "Dois", 2, total_faixas=2)]

    class ClienteParcial(_ClienteFlac):
        def album(self, album_id):
            return Album(id=album_id, titulo="Álbum", artista="Artista", ano=2026, faixas=list(faixas))

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            if faixa.id == "2":
                raise RuntimeError("indisponível agora")
            return super().baixar_stream_completo(faixa, qualidade=qualidade, allow_fallback=allow_fallback)

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteParcial({"1": (24, 192000)}))
    assert cli.main(["dl", "https://www.deezer.com/album/9", "--quality", "3"]) == 1
    etiquetada = destino / "Album" / "Artista - Álbum (2026) [FLAC 24／192]"
    marcada = destino / "Album" / "[INCOMPLETE] Artista - Álbum (2026) [FLAC 24／192]"
    assert (marcada / "01. Um.flac").is_file()
    sentinela = (marcada / ".missing.txt").read_text(encoding="utf-8")
    # Destino pendente remapeado p/ dentro da pasta etiquetada.
    assert "#faixa:2|2|2|02. Dois.flac" in sentinela
    assert ".." not in sentinela

    class ClienteRetry(_ClienteFlac):
        def faixa(self, faixa_id):
            return _faixa(faixa_id, "Dois", 2, total_faixas=2)

    # Retry na qualidade padrão (2): a recuperada entra no álbum.
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteRetry({"2": (16, 44100)}))
    assert cli.main(["retry", str(destino)]) == 0
    assert (etiquetada / "02. Dois.flac").is_file()
    assert not (destino / "Album" / "Artista - Álbum (2026)").exists()
    assert not (etiquetada / ".missing.txt").exists()


# -- 12. faixa avulsa não desmembra álbum misto --------------------------------


def test_devin_faixa_avulsa_nao_desmembra_album_misto(tmp_path, monkeypatch):
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)
    for chave, valor in (("lyrics", "false"), ("embed_art", "false"), ("save_cover_file", "false")):
        assert cli.main(["config", "set", chave, valor]) == 0
    mista = destino / "Artista - Álbum (2026) [FLAC 24／192 · 16／44.1]"
    mista.mkdir(parents=True)
    um = mista / "01. Um.flac"
    um.write_bytes(_flac(24, 192000))
    escrita.gravar(str(um), _faixa("1", "Um", 1, total_faixas=3))
    dois = mista / "02. Dois.flac"
    dois.write_bytes(_flac(16, 44100))
    escrita.gravar(str(dois), _faixa("2", "Dois", 2, total_faixas=3))
    (mista / "01. Um.lrc").write_text("[00:01.00]oi", encoding="utf-8")

    class ClienteFake(_ClienteFlac):
        def faixa(self, faixa_id):
            return _faixa(faixa_id, "Um", 1, total_faixas=3)

    cliente = ClienteFake({"1": (24, 192000)})
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente)
    assert cli.main(["dl", "https://www.deezer.com/track/1", "--quality", "3"]) == 0
    # Reutilizada no lugar: álbum misto intacto, nenhuma pasta nova.
    assert cliente.qualidades == []
    assert um.is_file() and dois.is_file() and (mista / "01. Um.lrc").is_file()
    assert not (destino / "Artista - Álbum (2026) [FLAC 24／192]").exists()

    # Faixa que falta no álbum etiquetado entra na pasta dele.
    settings = Settings(directory=str(destino), quality=3, lyrics=False)
    tres = _faixa("3", "Tres", 3, total_faixas=3)
    plano = downloader.planejar_album(settings, None, [tres], completo=False)
    cliente3 = _ClienteFlac({"3": (24, 192000)})
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente3, plano))
    assert resultados[0].caminho == str(mista / "03. Tres.flac")
    assert plano.pasta == str(mista)


# -- 13. retag encontra álbum etiquetado em qualidade 3 ------------------------


def test_devin_retag_tag_only_encontra_pasta_etiquetada(tmp_path, monkeypatch, capsys):
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)
    faixas = [_faixa("1", "Um", 1, total_faixas=2), _faixa("2", "Dois", 2, total_faixas=2)]
    etiquetada = destino / "Album" / "Artista - Álbum (2026) [FLAC 24／192]"
    etiquetada.mkdir(parents=True)
    caminhos = []
    for faixa in faixas:
        caminho = etiquetada / f"{faixa.numero:02d}. {faixa.titulo}.flac"
        caminho.write_bytes(_flac(24, 192000))
        escrita.gravar(str(caminho), faixa)
        escrita.gravar_valores(str(caminho), {"GENRE": ["Outro"]})
        caminhos.append(str(caminho))

    class ClienteFake(_ClienteFlac):
        def album(self, album_id):
            return Album(id=album_id, titulo="Álbum", artista="Artista", ano=2026, faixas=list(faixas))

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake({}))
    # Dry-run: encontra nas variantes sem gravar nada.
    assert cli.main(["dl", "https://www.deezer.com/album/9", "--tag-only", "--dry-run"]) == 0
    saida = capsys.readouterr().out
    assert "2 arquivo(s) seriam retagados" in saida and "[FLAC 24／192]" in saida
    assert local_mod._tags(caminhos[0])["genre"] == ["Outro"]
    # Qualidade padrão (2): mesmo assim retaga o álbum etiquetado.
    assert cli.main(["dl", "https://www.deezer.com/album/9", "--tag-only"]) == 0
    assert "2 arquivo(s) retagado(s)" in capsys.readouterr().out
    assert [local_mod._tags(c)["genre"] for c in caminhos] == [["Rock"], ["Rock"]]


# -- 14. retag incremental respeita as opções efetivas --------------------------


def test_devin_retag_incremental_remove_replaygain_com_no_replaygain(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminho = _mp3(raiz / "01. Um.mp3", _faixa("1", "Um", 1))
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (
            SimpleNamespace(ganho_db=-4.0, pico=0.89125094, medicao_tolerante=False),
            "",
        ),
    )
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--json"]) == 0
    capsys.readouterr()
    assert local_mod._tags(caminho)["replaygain_track_gain"] == ["-4.00 dB"]
    # Opção nova muda a saída: não pula pelo checkpoint anterior e
    # remove o ReplayGain já calculado.
    assert cli.main(["tags", str(raiz), "--incremental", "--no-replaygain-tag", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["pulados_resume"] == 0
    assert "replaygain_track_gain" not in local_mod._tags(caminho)
    assert "replaygain_track_peak" not in local_mod._tags(caminho)
    # Mesmas opções de novo: pula o inalterado.
    assert cli.main(["tags", str(raiz), "--incremental", "--no-replaygain-tag", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pulados_resume"] == 1
    # Multi também é outra saída: reprocessa uma vez e depois pula.
    assert cli.main(["tags", str(raiz), "--incremental", "--multi-tags", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pulados_resume"] == 0
    assert cli.main(["tags", str(raiz), "--incremental", "--multi-tags", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pulados_resume"] == 1


def test_devin_preview_sem_quality_tag_nao_bloqueia_completo(tmp_path):
    # Template sem {quality_tag}: prévia e completo dividem a pasta;
    # a prévia identificada pelo COMMENT não pula o download.
    faixa = _faixa("1", "Um", 1, total_faixas=1)
    pasta = tmp_path / "dl" / "Artista - Álbum (2026)"
    _mp3(pasta / "01. Um.mp3", faixa, qualidade_real="MP3 prévia 30s · 128 kbps")
    settings = Settings(
        directory=str(tmp_path / "dl"),
        quality=2,
        lyrics=False,
        folder_format="{album_artist} - {album} ({year})",
    )
    cliente = _ClienteFlac({"1": (16, 44100)})
    plano = downloader.planejar_album(settings, None, [faixa])
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    assert cliente.qualidades == [2] and resultados[0].pulada is False
    assert resultados[0].caminho == str(pasta / "01. Um.flac")
    assert (pasta / "01. Um.mp3").is_file()


def test_devin_faixa_avulsa_etiqueta_mista_do_album_todo(tmp_path):
    # Álbum sem etiqueta com outras faixas: pedir uma avulsa em
    # qualidade 3 reutiliza no lugar e a pasta inteira ganha a
    # etiqueta mista sondada do álbum todo (nunca a qualidade de
    # uma faixa só, nunca desmembrando o álbum -- devin PR #105).
    pasta = tmp_path / "dl" / "Artista - Álbum (2026)"
    pasta.mkdir(parents=True)
    um = pasta / "01. Um.flac"
    um.write_bytes(_flac(24, 192000))
    escrita.gravar(str(um), _faixa("1", "Um", 1, total_faixas=2))
    dois = pasta / "02. Dois.flac"
    dois.write_bytes(_flac(16, 44100))
    escrita.gravar(str(dois), _faixa("2", "Dois", 2, total_faixas=2))
    settings = Settings(directory=str(tmp_path / "dl"), quality=3, lyrics=False)
    plano = downloader.planejar_album(settings, None, [_faixa("1", "Um", 1, total_faixas=2)], completo=False)
    cliente = _ClienteFlac({"1": (24, 192000)})
    resultados = asyncio.run(downloader.baixar_plano(settings, cliente, plano))
    mista = tmp_path / "dl" / "Artista - Álbum (2026) [FLAC 24／192 · 16／44.1]"
    assert cliente.qualidades == []
    assert resultados[0].caminho == str(mista / "01. Um.flac")
    assert plano.pasta == str(mista)
    assert (mista / "02. Dois.flac").is_file() and not pasta.exists()


def test_dl_de_faixa_pela_cli_nao_cria_tracklist(tmp_path, monkeypatch, capsys):
    """Single "1 de 1" baixado pelo link da faixa (caso do aparelho)."""
    destino = tmp_path / "saida"
    _config(tmp_path, monkeypatch, destino)

    class ClienteFake(_ClienteFlac):
        def faixa(self, faixa_id):
            return _faixa(faixa_id, "Um", 1, total_faixas=1)

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteFake({"1": (16, 44100)}))
    for link in ("https://www.deezer.com/track/1", "https://www.deezer.com/track/1"):  # novo e existente
        assert cli.main(["dl", link, "--lyrics-location", "ambos"]) == 0
        assert list(destino.rglob("*.flac"))
        assert not list(destino.rglob("*Tracklist*"))
    assert "Booklet" not in capsys.readouterr().out
