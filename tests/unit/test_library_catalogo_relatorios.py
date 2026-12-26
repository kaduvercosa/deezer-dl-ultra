"""Library missing/history/review/reconcile, checklist e relatórios.

Offline: biblioteca sintética em tmp, sem rede.
"""

from __future__ import annotations

import json
import os

from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca import catalogo
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _biblioteca(tmp_path):
    pasta = tmp_path / "musica" / "Artista - Album"
    pasta.mkdir(parents=True)
    caminho = str(pasta / "01. Um.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    faixa = Faixa(id="1", titulo="Um", artista="Artista", album="Album", album_id="9", numero=1)
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    (pasta / ".missing.txt").write_text("#contexto:album:9\n2\n#faixa:2|2|2|02. Dois.mp3\n", encoding="utf-8")
    return str(tmp_path / "musica"), faixa


def test_sentinelas_e_missing(tmp_path):
    raiz, _faixa = _biblioteca(tmp_path)
    pendentes = catalogo.sentinelas(raiz)
    assert len(pendentes) == 1
    assert pendentes[0]["ids"] == ["2"]
    assert pendentes[0]["contexto"] == "album:9"


def test_historico_registra_e_le(tmp_path):
    perfil = str(tmp_path / "perfil")
    catalogo.registrar_historico(perfil, "sync-db", pasta="/x", detalhe="3 entradas")
    catalogo.registrar_historico(perfil, "download", pasta="/y", detalhe="Album: 2/2")
    eventos = catalogo.ler_historico(perfil)
    assert [e["evento"] for e in eventos] == ["download", "sync-db"]
    assert catalogo.ler_historico(perfil, limite=1)[0]["evento"] == "download"


def test_checklist_exporta_importa_sincroniza(tmp_path):
    perfil = str(tmp_path / "perfil")
    texto = catalogo.exportar_checklist(["Earth, Wind & Fire", "Artista"], {})
    assert "- [ ] Earth, Wind & Fire [DEEZER_ARTISTA:Earth, Wind & Fire]" in texto
    marcado = texto.replace("- [ ] Artista", "- [x] Artista")
    estado = catalogo.sincronizar_checklist(perfil, marcado)
    assert estado["artista"] is True
    assert estado["earth, wind & fire"] is False
    # Idempotente e exportação reflete o estado.
    assert catalogo.sincronizar_checklist(perfil, marcado) == estado
    assert "- [x] Artista" in catalogo.exportar_checklist(["Artista"], estado)


def test_review_dados_e_relatorios(tmp_path):
    raiz, _faixa = _biblioteca(tmp_path)
    dados = catalogo.dados_review(raiz, None, com_duplicatas=True)
    assert dados["resumo"]["arquivos"] == 1
    assert dados["total_pendencias"] == 1
    assert "duplicatas" in dados
    assert "Revisão da biblioteca" in catalogo.relatorio_review_html(dados)
    assert "pendencias_sentinela;1" in catalogo.relatorio_review_csv(dados)


def test_relatorios_download_gerados(tmp_path):
    raiz, faixa = _biblioteca(tmp_path)
    pasta_album = os.path.join(raiz, "Artista - Album")
    settings = Settings(directory=raiz)
    plano = PlanoLote(faixas=[faixa], pasta=pasta_album)
    resultado = ResultadoItem(
        faixa=faixa,
        caminho=os.path.join(pasta_album, "01. Um.mp3"),
        qualidade_real="MP3 128kbps",
        letra_origem="LRCLIB · sincronizada · lrc/embutida",
        posicao_lote=1,
    )
    aviso = catalogo.gravar_relatorios_download(
        settings, plano, [resultado], titulo="Album", subtitulo="Artista"
    )
    assert aviso == ""
    report = json.loads(open(os.path.join(pasta_album, ".report.json"), encoding="utf-8").read())
    assert report
    assert os.path.isfile(os.path.join(pasta_album, "report.html"))
    indice = open(os.path.join(raiz, "collection_index.jsonl"), encoding="utf-8").read()
    assert "Album" in indice
    # no_database desliga só o índice.
    os.remove(os.path.join(raiz, "collection_index.jsonl"))
    settings.no_database = True
    assert catalogo.gravar_relatorios_download(settings, plano, [resultado], titulo="Album") == ""
    assert not os.path.exists(os.path.join(raiz, "collection_index.jsonl"))


def test_relatorio_sem_fantasma_e_titulo_canonico(tmp_path):
    """Devin #32: id nas previstas, título/artista reais, incompleto
    não é completo e retry de playlist não vira álbum no índice."""
    raiz, faixa = _biblioteca(tmp_path)
    pasta_album = os.path.join(raiz, "Artista - Album")
    settings = Settings(directory=raiz)
    plano = PlanoLote(faixas=[faixa], pasta=pasta_album)
    resultado = ResultadoItem(
        faixa=faixa,
        caminho=os.path.join(pasta_album, "01. Um.mp3"),
        qualidade_real="MP3 128kbps",
        posicao_lote=1,
    )
    assert (
        catalogo.gravar_relatorios_download(
            settings, plano, [resultado], titulo="Álbum", subtitulo="Artista -- Album"
        )
        == ""
    )
    report = json.loads(open(os.path.join(pasta_album, ".report.json"), encoding="utf-8").read())
    faixas_report = report.get("faixas") or report.get("tracks") or []
    assert len(faixas_report) == 1
    assert str(faixas_report[0].get("id")) == faixa.id
    texto_report = json.dumps(report, ensure_ascii=False)
    assert "Artista -- Album" not in texto_report
    indice = open(os.path.join(raiz, "collection_index.jsonl"), encoding="utf-8").read()
    assert "Artista -- Album" not in indice

    # Existente incompleto sem erro de transferência: não completo.
    resultado.estado = "existente incompleto"
    assert catalogo.gravar_relatorios_download(settings, plano, [resultado], titulo="Álbum") == ""
    report2 = json.loads(open(os.path.join(pasta_album, ".report.json"), encoding="utf-8").read())
    assert report2.get("completo") is not True

    # Retry de playlist: contexto manda, índice não ganha álbum.
    pasta_mix = os.path.join(raiz, "Mix")
    os.makedirs(pasta_mix, exist_ok=True)
    plano_retry = PlanoLote(
        faixas=[faixa], pasta=pasta_mix, tipo_destino="retry", contexto="playlist-id:99:Mix"
    )
    resultado.estado = ""
    assert (
        catalogo.gravar_relatorios_download(
            settings, plano_retry, [resultado], titulo="Playlist", subtitulo="Mix"
        )
        == ""
    )
    indice2 = open(os.path.join(raiz, "collection_index.jsonl"), encoding="utf-8").read()
    assert "Mix" not in indice2


def test_review_duplicatas_visiveis_e_symlink(tmp_path):
    raiz, faixa = _biblioteca(tmp_path)
    dados = catalogo.dados_review(raiz, None, com_duplicatas=True)
    dados["duplicatas"] = {"hash": ["/a/01.mp3", "/b/01.mp3"]}
    assert "/a/01.mp3" in catalogo.relatorio_review_html(dados)
    assert "/b/01.mp3" in catalogo.relatorio_review_csv(dados)
    # Sentinela atrás de symlink de pasta aparece.
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / ".missing.txt").write_text("#contexto:album:9\n7\n", encoding="utf-8")
    link = tmp_path / "raiz2"
    link.mkdir()
    try:
        os.symlink(fora, link / "Disco")
    except OSError:
        return
    achadas = catalogo.sentinelas(str(link))
    assert achadas and achadas[0]["ids"] == ["7"]
