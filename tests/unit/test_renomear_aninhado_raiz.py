"""Renomeio aninhado/raiz: classe do qobuz #176 no deezer.

Antes: destino descendente varria arquivo por arquivo incluindo
conteúdo alheio da origem p/ dentro do destino; template aninhado
na raiz (``{album_title}/[{quality_tag}]``) era achatado p/ a raiz
como se fosse legado e renomeava a pasta inteira p/ ``[FLAC ...]``;
``_renomear_sem_marcador`` sem guarda renomeava a raiz marcada.
Agora: contrato único do núcleo no aninhado, recusando só as
entregues mudam de pasta e a raiz nunca renomeia.
"""

import os

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import (
    PlanoLote,
    ResultadoItem,
    _pasta_qualidade_real,
    _renomear_sem_marcador,
    pasta_album,
)


def _flac(bits, taxa):
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def _faixa():
    return Faixa(
        id="1",
        titulo="Um",
        artista="Artista",
        album="Disco",
        album_id="a1",
        numero=1,
        total_faixas=1,
        ano=2026,
    )


def _plano_com_entregue(settings, faixa):
    plano = PlanoLote(faixas=[faixa], pasta=pasta_album(settings, faixa))
    os.makedirs(plano.pasta, exist_ok=True)
    caminho = os.path.join(plano.pasta, "01.flac")
    with open(caminho, "wb") as fh:
        fh.write(_flac(16, 44100))
    resultados = [ResultadoItem(faixa=faixa, caminho=caminho, posicao_lote=1)]
    return plano, resultados


def test_descendente_nao_desloca_conteudo_alheio(tmp_path):
    settings = Settings(
        directory=str(tmp_path), folder_format="Album/{album_title}/[{quality_tag}]", quality=2
    )
    faixa = _faixa()
    plano, resultados = _plano_com_entregue(settings, faixa)
    alheia = os.path.join(plano.pasta, "OutraEdicao")
    os.makedirs(alheia)
    with open(os.path.join(alheia, "alheia.flac"), "wb") as fh:
        fh.write(_flac(16, 44100))
    _pasta_qualidade_real(settings, plano, resultados)
    # Núcleo recusa a troca inteira com subpasta alheia na origem;
    # só a entregue desce p/ a subpasta de etiqueta e a alheia fica.
    assert plano.pasta.endswith(os.path.join("Disco", "[FLAC 16／44.1]"))
    assert os.path.isfile(resultados[0].caminho)
    assert os.path.isfile(os.path.join(alheia, "alheia.flac"))
    assert not os.path.exists(os.path.join(plano.pasta, "OutraEdicao"))


def test_template_aninhado_na_raiz_nao_achata(tmp_path):
    settings = Settings(directory=str(tmp_path), folder_format="{album_title}/[{quality_tag}]", quality=2)
    faixa = _faixa()
    plano, resultados = _plano_com_entregue(settings, faixa)
    assert plano.pasta == os.path.join(str(tmp_path), "Disco")
    _pasta_qualidade_real(settings, plano, resultados)
    assert plano.pasta == os.path.join(str(tmp_path), "Disco", "[FLAC 16／44.1]")
    assert os.path.isfile(resultados[0].caminho)
    assert not os.path.exists(os.path.join(str(tmp_path), "[FLAC 16／44.1]"))


def test_legado_na_raiz_continua_no_mesmo_pai(tmp_path):
    settings = Settings(directory=str(tmp_path), quality=2)
    faixa = _faixa()
    plano = PlanoLote(faixas=[faixa], pasta=os.path.join(str(tmp_path), "Disco"))
    os.makedirs(plano.pasta)
    caminho = os.path.join(plano.pasta, "01.flac")
    with open(caminho, "wb") as fh:
        fh.write(_flac(16, 44100))
    resultados = [ResultadoItem(faixa=faixa, caminho=caminho, posicao_lote=1)]
    _pasta_qualidade_real(settings, plano, resultados)
    assert os.path.dirname(plano.pasta) == str(tmp_path)
    assert os.path.basename(plano.pasta).endswith("[FLAC 16／44.1]")
    assert os.path.isfile(resultados[0].caminho)


def test_variante_marcada_qualidade_antes_do_titulo(tmp_path):
    from deezer_dl.downloads.downloader import _pastas_variantes_etiqueta

    settings = Settings(directory=str(tmp_path), folder_format="[{quality_tag}]/{album_title}", quality=2)
    faixa = _faixa()
    parcial = tmp_path / "[FLAC 16／44.1]" / "[INCOMPLETE] Disco"
    parcial.mkdir(parents=True)
    variantes = _pastas_variantes_etiqueta(settings, pasta_album(settings, faixa), faixa)
    assert str(parcial) in variantes


def test_destino_outro_ramo_nao_desloca_alheio(tmp_path):
    settings = Settings(directory=str(tmp_path), folder_format="[{quality_tag}]/{album_title}", quality=2)
    faixa = _faixa()
    plano, resultados = _plano_com_entregue(settings, faixa)
    alheia = os.path.join(plano.pasta, "OutraEdicao")
    os.makedirs(alheia)
    with open(os.path.join(alheia, "alheia.flac"), "wb") as fh:
        fh.write(_flac(16, 44100))
    _pasta_qualidade_real(settings, plano, resultados)
    assert plano.pasta.endswith(os.path.join("[FLAC 16／44.1]", "Disco"))
    assert os.path.isfile(resultados[0].caminho)
    assert os.path.isfile(os.path.join(alheia, "alheia.flac"))
    assert not os.path.exists(os.path.join(plano.pasta, "OutraEdicao"))


def test_restrito_leva_capa_e_sentinela(tmp_path):
    settings = Settings(directory=str(tmp_path), folder_format="[{quality_tag}]/{album_title}", quality=2)
    faixa = _faixa()
    plano, resultados = _plano_com_entregue(settings, faixa)
    alheia = os.path.join(plano.pasta, "OutraEdicao")
    os.makedirs(alheia)
    with open(os.path.join(plano.pasta, "cover.jpg"), "wb") as fh:
        fh.write(b"x")
    with open(os.path.join(plano.pasta, ".missing.txt"), "w", encoding="utf-8") as fh:
        fh.write(faixa.id + "\n")
    _pasta_qualidade_real(settings, plano, resultados)
    assert os.path.isfile(os.path.join(plano.pasta, "cover.jpg"))
    assert os.path.isfile(os.path.join(plano.pasta, ".missing.txt"))
    assert os.path.isdir(alheia)


def test_sem_marcador_raiz_nunca_renomeia(tmp_path):
    raiz = tmp_path / "[INCOMPLETE] Biblioteca"
    raiz.mkdir()
    (raiz / "outro.flac").write_bytes(_flac(16, 44100))
    settings = Settings(directory=str(raiz))
    plano = PlanoLote(faixas=[_faixa()], pasta=str(raiz))
    assert _renomear_sem_marcador(plano, [], settings) is False
    assert (raiz / "outro.flac").is_file()
    assert not (tmp_path / "Biblioteca").exists()
