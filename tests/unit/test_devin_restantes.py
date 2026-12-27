"""Devin restantes (#7/#8/#14/#15/#16/#18/#36): regressões offline."""

from __future__ import annotations

import os

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _tags, comparar_catalogo, retag_agrupado
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _faixa(fid="1", titulo="Um", numero=1, **kw):
    kw.setdefault("artista", "Artista")
    kw.setdefault("album", "Álbum")
    kw.setdefault("album_id", "9")
    return Faixa(id=fid, titulo=titulo, numero=numero, **kw)


def _mp3(caminho, faixa, **kw):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), faixa, **kw)
    return str(caminho)


def test_demora_off_nao_desliga_barra(monkeypatch):
    # devin #36: off cala linha viva/vigia, barra continua.
    monkeypatch.setenv("ULTRA_CORE_DEMORA", "off")
    monkeypatch.setattr(cli.sys, "argv", ["dzdl", "dl", "x"])
    monkeypatch.setattr(cli.paths_mod, "eh_ios", lambda: True)
    leitura, escrita_fd = os.pipe()
    monkeypatch.setattr(cli.sys.stderr, "fileno", lambda: leitura)
    assert cli._terminal_vivo() is False
    assert cli._terminal_vivo(demora=False) is True
    monkeypatch.setenv("ULTRA_CORE_DEMORA", "quiet")
    assert cli._terminal_vivo(demora=False) is False


def test_total_unicode_nao_quebra_retag(tmp_path):
    # devin #14: "8/²" isdigit mas int() falha; não derruba o lote.
    caminho = _mp3(tmp_path / "a.mp3", _faixa())
    from mutagen.id3 import TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TRCK(encoding=3, text="8/²"))
    audio.save()
    alterados, erros, _g = retag_agrupado(str(tmp_path), continuo=True)
    assert not erros
    assert _tags(caminho)["tracknumber"] == ["1/1"]


def test_continua_parcial_nao_renumera_ao_repetir(tmp_path):
    # devin #7: CD2 faixa1 já 3/4, CD2 faixa2 local 2/2; repetir
    # mantém 3/4 e fecha 4/4 (escalas não se misturam).
    faixas = [
        _faixa("1", "Um", 1, disco=1, total_discos=2, total_faixas=2),
        _faixa("2", "Dois", 2, disco=1, total_discos=2, total_faixas=2),
        _faixa("3", "Tres", 3, disco=2, total_discos=2, total_faixas=4),
        _faixa("4", "Quatro", 2, disco=2, total_discos=2, total_faixas=2),
    ]
    caminhos = [_mp3(tmp_path / f"{i}.mp3", f) for i, f in enumerate(faixas, 1)]
    # gravar() pode normalizar; força tracknumber/discnumber exatos.
    from mutagen.id3 import TPOS, TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    for caminho, numero, disco in zip(
        caminhos, ["1/4", "2/4", "3/4", "2/2"], ["1/2", "1/2", "2/2", "2/2"], strict=True
    ):
        audio = MutagenMP3(caminho)
        audio.tags.add(TRCK(encoding=3, text=numero))
        audio.tags.add(TPOS(encoding=3, text=disco))
        audio.save()
    _a, erros, _g = retag_agrupado(str(tmp_path), continuo=True)
    assert not erros
    numeros = [_tags(c)["tracknumber"] for c in caminhos]
    assert numeros == [["1/4"], ["2/4"], ["3/4"], ["4/4"]]


def test_m3u_repetida_e_previa_nao_substitui_completa(tmp_path):
    # devin #7/#8: A B A entra 3x; prévia .mp3 não vence .flac.
    settings = Settings(directory=str(tmp_path))
    a, b = _faixa("1", "Um", 1), _faixa("2", "Dois", 2)
    a2 = _faixa("1", "Um", 3)
    pasta = tmp_path / "Mix"
    pasta.mkdir()
    for nome in ("01. Um.flac", "02. Dois.flac", "03. Um.flac"):
        (pasta / nome).write_bytes(b"x")
    _mp3(pasta / "01. Um.mp3", a, qualidade_real="MP3 prévia 30s · 128 kbps")
    plano = PlanoLote(faixas=[a, b, a2], pasta=str(pasta), ordem_completa=True)
    resultados = [
        ResultadoItem(faixa=f, caminho=str(pasta / nome), posicao_lote=i)
        for i, (f, nome) in enumerate([(a, "01. Um.flac"), (b, "02. Dois.flac"), (a2, "03. Um.flac")], 1)
    ]
    nomes = downloader.nomes_m3u_colecao(settings, plano, resultados)
    assert nomes == ["01. Um.flac", "02. Dois.flac", "03. Um.flac"]
    # Sem resultados: esperado resolve completa, nunca a prévia.
    nomes2 = downloader.nomes_m3u_colecao(settings, plano, [])
    assert "01. Um.mp3" not in nomes2
    assert nomes2[0] == "01. Um.flac"


def test_scan_raiz_volume_sumidos(monkeypatch):
    # devin #7: raiz "/" não vira "//" no prefixo (varredura
    # mockada: nunca varrer o volume real no teste).
    import deezer_dl.biblioteca.local as local

    monkeypatch.setattr(local, "indice_local", lambda raiz, **kw: [])
    monkeypatch.setattr(local, "listar_audio_com_erros", lambda raiz: ([], []))
    catalogo = [{"caminho": "/musica/sumida.mp3", "deezer_id": "1"}]
    resultado = comparar_catalogo("/", catalogo=catalogo)
    assert "/musica/sumida.mp3" in resultado["sumidos_do_disco"]


def test_citar_arg_windows_e_posix(monkeypatch):
    # devin #15: cmd.exe recebe aspas duplas, POSIX simples.
    monkeypatch.setattr(cli.os, "name", "nt")
    assert cli._citar_arg(r"C:\Music Library\Downloads") == r'"C:\Music Library\Downloads"'
    monkeypatch.setattr(cli.os, "name", "posix")
    assert cli._citar_arg("/tmp/Minha Biblioteca") == "'/tmp/Minha Biblioteca'"


def test_duplicates_mantido_fora_de_duplicatas(tmp_path, monkeypatch, capsys):
    # devin #15: relatório JSON mantido é a cópia da biblioteca.
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    _mp3(raiz / "z.mp3", _faixa())
    _mp3(raiz / "y.mp3", _faixa())
    _mp3(raiz / "_duplicatas" / "z.mp3", _faixa())
    codigo = cli.main(["duplicates", str(raiz), "--json"])
    assert codigo == 0
    import json

    dados = json.loads(capsys.readouterr().out)
    mantidos = list(dados["mantidos"].values())
    assert mantidos and all("_duplicatas" not in m.split(os.sep) for m in mantidos)


def _forcar_numero(caminho, numero, disco):
    from mutagen.id3 import TPOS, TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(TRCK(encoding=3, text=numero))
    audio.tags.add(TPOS(encoding=3, text=disco))
    audio.save()


def test_continua_discos_desiguais_e_lacunas(tmp_path):
    # devin #41: discos 2+5, global 3/7 cabe no disco 2; lacuna
    # no disco 1 não intercala com disco 2.
    casos = [
        ("1", "1/7", "1/2"),
        ("2", "2/7", "1/2"),
        ("3", "3/7", "2/2"),
        ("4", "2/5", "2/2"),
        ("5", "3/5", "2/2"),
        ("6", "4/5", "2/2"),
        ("7", "5/5", "2/2"),
    ]
    caminhos = []
    for fid, numero, disco in casos:
        caminho = _mp3(tmp_path / f"{fid}.mp3", _faixa(fid, f"T{fid}", 1))
        _forcar_numero(caminho, numero, disco)
        caminhos.append(caminho)
    _a, erros, _g = retag_agrupado(str(tmp_path), continuo=True)
    assert not erros
    assert [_tags(c)["tracknumber"] for c in caminhos] == [[f"{i}/7"] for i in range(1, 8)]

    lacuna = tmp_path / "lacuna"
    casos2 = [("1", "1/4", "1/2"), ("2", "4/4", "1/2"), ("3", "1/1", "2/2")]
    caminhos2 = []
    for fid, numero, disco in casos2:
        caminho = _mp3(lacuna / f"{fid}.mp3", _faixa(fid, f"T{fid}", 1))
        _forcar_numero(caminho, numero, disco)
        caminhos2.append(caminho)
    _a, erros, _g = retag_agrupado(str(lacuna), continuo=True)
    assert not erros
    assert [_tags(c)["tracknumber"] for c in caminhos2] == [["1/3"], ["2/3"], ["3/3"]]


def test_montar_tags_grava_origem_playlist():
    faixa = _faixa(playlist_id="import:Mix", playlist_titulo="Mix")
    tags = escrita.montar_tags(faixa)
    assert tags["DEEZER_PLAYLIST_ID"] == ["import:Mix"]
    assert tags["DEEZER_PLAYLIST_TITLE"] == ["Mix"]


def test_album_completo_quality2_nao_divide_pasta_etiquetada(tmp_path):
    # devin #41: álbum inteiro q2 não reaproveita 1 faixa da
    # variante etiquetada; avulsa q2 reconhece.
    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa("1", "Um", 1, total_faixas=2)
    outra = _faixa("2", "Dois", 2, total_faixas=2)
    from deezer_dl.downloads.downloader import pasta_album

    base = pasta_album(settings, faixa)
    variante = pasta_album(settings, faixa, quality_tag="FLAC 24/192")
    _mp3(__import__("pathlib").Path(variante) / "01. Um.mp3", faixa)
    plano = PlanoLote(faixas=[faixa, outra], pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert all(d.startswith(base + os.sep) for d in destinos.values())
    plano_avulsa = PlanoLote(faixas=[faixa], pasta=base, album_completo=False)
    destino_avulsa = downloader.reservar_destinos(settings, plano_avulsa)[0]
    assert destino_avulsa.startswith(variante + os.sep)


def test_cdn_range_inicial_e_headers_app_web():
    # Pedido FLAC ao CDN igual ao player oficial: Range bytes=0-,
    # UA do gateway, Accept */*, identity; sem credencial.
    import httpx

    from deezer_dl.api.gateway import HEADERS_CDN
    from deezer_dl.downloads.transferencia import baixar_url_controlado

    vistos = []
    corpo = b"fLaC" + b"x" * 1000

    def handler(request):
        vistos.append(dict(request.headers))
        return httpx.Response(
            206,
            headers={
                "content-range": f"bytes 0-{len(corpo) - 1}/{len(corpo)}",
                "content-length": str(len(corpo)),
                "content-type": "audio/flac",
            },
            content=corpo,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as cliente:
        dados = baixar_url_controlado(
            cliente,
            "https://cdn.exemplo/audio.flac",
            limite_bytes=10 * 1024 * 1024,
            headers_extra=HEADERS_CDN,
            range_inicial=True,
        )
    assert dados == corpo
    assert vistos[0]["range"] == "bytes=0-"
    assert vistos[0]["user-agent"] == HEADERS_CDN["User-Agent"]
    assert "Mozilla" in vistos[0]["user-agent"]
    assert vistos[0]["accept"] == "*/*"
    assert vistos[0]["accept-encoding"] == "identity"
    assert "cookie" not in vistos[0] and "authorization" not in vistos[0]
