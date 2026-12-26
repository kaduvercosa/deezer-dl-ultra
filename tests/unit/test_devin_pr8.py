"""Regressões dos 9 apontamentos do devin no PR #8.

Tipo de destino explícito (álbum/playlist/retry) x etiqueta de
qualidade real, repetição Hi-Res sem cópia extra, retag incremental
com catálogo completo, ``cover_priority`` validado antes de gravar,
checkpoint por arquivo/etapa, ReplayGain pendente fora do progresso,
letra incremental por formato/local e logs sem URL assinada/token.
Tudo offline, cliente falso.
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
    etiquetada = destino / "Artista - Álbum (2026) [FLAC 24／192]"
    assert sorted(p.name for p in etiquetada.glob("*.flac")) == ["01. Um.flac", "02. Dois.flac"]
    assert not (destino / "Artista - Álbum (2026)").exists()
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
    assert not (tmp_path / "dl" / "Artista - Álbum (2026)").exists()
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
    assert cli.main(["tags", str(raiz), "--continuous-track-numbers"]) == 0
    # Edita uma tag da faixa 6: só ela vira candidata do incremental.
    escrita.gravar_valores(caminhos[5], {"GENRE": ["Outro"]})
    assert cli.main(["tags", str(raiz), "--incremental", "--continuous-track-numbers"]) == 0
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
    progresso = Progresso.abrir(str(tmp_path / "cfg"), str(raiz), "tags")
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
    niveis = {nome: logging.getLogger(nome).level for nome in ("deezer_dl", "httpx", "httpcore", "urllib3")}
    try:
        cli._configurar_logging([])
        # INFO padrão é do programa; HTTP de terceiros fica fora.
        assert logging.getLogger("deezer_dl").level == logging.INFO
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("httpcore").level == logging.WARNING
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
    finally:
        for nome, nivel in niveis.items():
            logging.getLogger(nome).setLevel(nivel)
