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
