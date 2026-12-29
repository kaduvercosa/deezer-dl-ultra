"""Sonda fase 3, fatia B: renomeado por ID e variante completa.

Renomeado à mão na pasta do plano (DEEZER_ID certo) não duplica
download; álbum inteiro já entregue numa variante etiquetada é
adotado inteiro em qualquer qualidade, parcial nunca (devin #41).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, nome_arquivo, pasta_album
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _flac(bits: int = 24, taxa: int = 96000) -> bytes:
    """FLAC mínimo com STREAMINFO válido p/ o probe (mutagen)."""
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def _faixa(fid="1", titulo="Um", numero=1, **kw):
    kw.setdefault("artista", "Artista")
    kw.setdefault("album", "Álbum")
    kw.setdefault("album_id", "9")
    kw.setdefault("ano", 2026)
    return Faixa(id=fid, titulo=titulo, numero=numero, **kw)


def _gravar(caminho: Path, faixa: Faixa, qualidade_real: str = "MP3 320 kbps") -> str:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(_flac() if caminho.suffix == ".flac" else MP3)
    escrita.gravar(str(caminho), faixa, qualidade_real=qualidade_real)
    return str(caminho)


def _settings(tmp_path, **kw) -> Settings:
    kw.setdefault("quality", 2)
    return Settings(directory=str(tmp_path), **kw)


def _album(tmp_path, settings=None):
    settings = settings or _settings(tmp_path)
    faixas = [_faixa("1", "Um", 1, total_faixas=2), _faixa("2", "Dois", 2, total_faixas=2)]
    base = pasta_album(settings, faixas[0])
    variante = pasta_album(settings, faixas[0], quality_tag="FLAC 24/96")
    return settings, faixas, base, variante


def _esperado(settings, faixa, pasta: str, extensao: str = ".mp3") -> Path:
    return Path(pasta) / (nome_arquivo(settings, faixa) + extensao)


# --- Item 1: renomeado por ID na pasta do plano -----------------------


def test_album_renomeado_por_id_nao_duplica(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    esperado = _gravar(_esperado(settings, faixas[0], base), faixas[0])
    renomeado = _gravar(Path(base) / "meu nome.mp3", faixas[1])
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: esperado, 1: renomeado}
    assert plano.pasta == base


def test_avulsa_renomeada_por_id_nao_duplica(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    renomeado = _gravar(Path(base) / "qualquer.flac", faixas[0], "FLAC 24bit/96kHz")
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    assert downloader.reservar_destinos(settings, plano)[0] == renomeado


def test_playlist_renomeada_e_repetida_nao_reusa(tmp_path):
    settings = _settings(tmp_path)
    pasta = tmp_path / "Mix"
    renomeado = _gravar(pasta / "renomeada.mp3", _faixa("1", "Um", 1))
    faixas = [_faixa("1", "Um", 1), _faixa("1", "Um", 2)]
    plano = PlanoLote(faixas=faixas, pasta=str(pasta), tipo_destino="playlist", ordem_completa=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos[0] == renomeado
    # Repetida não reusa o mesmo arquivo: reserva o nome dela.
    assert destinos[1] != renomeado
    assert destinos[1] == str(pasta / "02. Um.flac")
    assert not os.path.exists(destinos[1])


def test_multidisco_renomeado_no_cd02(tmp_path):
    settings = _settings(tmp_path)
    faixas = [
        _faixa("1", "Um", 1, disco=1, total_discos=2),
        _faixa("2", "Dois", 1, disco=2, total_discos=2),
    ]
    base = pasta_album(settings, faixas[0])
    cd01 = _gravar(_esperado(settings, faixas[0], os.path.join(base, "CD 01")), faixas[0])
    renomeado = _gravar(Path(base) / "CD 02" / "renomeada.mp3", faixas[1])
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    assert downloader.reservar_destinos(settings, plano) == {0: cd01, 1: renomeado}


def test_homonimo_de_outra_faixa_nao_esconde_renomeado(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    _gravar(_esperado(settings, faixas[0], base), _faixa("99", "Um", 1))
    renomeado = _gravar(Path(base) / "certo.mp3", faixas[0])
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    assert downloader.reservar_destinos(settings, plano)[0] == renomeado


def test_esperado_vence_renomeado_quando_coexistem(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    esperado = _gravar(_esperado(settings, faixas[0], base), faixas[0])
    _gravar(Path(base) / "renomeada.mp3", faixas[0])
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    assert downloader.reservar_destinos(settings, plano)[0] == esperado


def test_previa_renomeada_nao_satisfaz_completo(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    previa = _gravar(Path(base) / "previa.mp3", faixas[0], "MP3 prévia 30s · 128 kbps")
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    destino = downloader.reservar_destinos(settings, plano)[0]
    assert destino == str(_esperado(settings, faixas[0], base, ".flac"))
    assert not os.path.exists(destino)
    assert os.path.isfile(previa)


def test_mp3_renomeado_no_fallback_nao_satisfaz_flac(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    _gravar(Path(base) / "renomeada.mp3", faixas[0])
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    destino = downloader.reservar_destinos(settings, plano)[0]
    assert destino == str(_esperado(settings, faixas[0], base, ".flac"))
    assert not os.path.exists(destino)


def test_force_adota_renomeado_como_alvo(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    renomeado = _gravar(Path(base) / "renomeada.mp3", faixas[0])
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False, forcar=True)
    assert downloader.reservar_destinos(settings, plano)[0] == renomeado


def test_retry_destino_salvo_inexistente_acha_renomeado_e_atualiza_m3u(tmp_path):
    settings = _settings(tmp_path)
    pasta = tmp_path / "Mix"
    renomeado = _gravar(pasta / "CD 02" / "meu nome.mp3", _faixa("2", "Dois", 1, disco=2, total_discos=2))
    faixa = _faixa("2", "Dois", 1, disco=2, total_discos=2)
    plano = PlanoLote(
        faixas=[faixa],
        pasta=str(pasta),
        destinos={0: str(pasta / "CD 02" / "2.01 - Dois.mp3")},
        m3u_ordem=["01. Um.mp3", os.path.join("CD 02", "2.01 - Dois.mp3")],
        tipo_destino="retry",
    )
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos[0] == renomeado
    assert plano.m3u_ordem == ["01. Um.mp3", os.path.join("CD 02", "meu nome.mp3")]


def test_retry_destino_salvo_inexistente_sem_renomeado_mantem_salvo(tmp_path):
    settings = _settings(tmp_path)
    pasta = tmp_path / "Mix"
    pasta.mkdir()
    salvo = str(pasta / "01. Um.mp3")
    plano = PlanoLote(
        faixas=[_faixa("1", "Um", 1)],
        pasta=str(pasta),
        destinos={0: salvo},
        m3u_ordem=["01. Um.mp3"],
        tipo_destino="retry",
    )
    assert downloader.reservar_destinos(settings, plano)[0] == salvo
    assert plano.m3u_ordem == ["01. Um.mp3"]


def test_retry_destino_salvo_ocupado_acha_renomeado(tmp_path):
    settings = _settings(tmp_path)
    pasta = tmp_path / "Mix"
    _gravar(pasta / "01. Um.mp3", _faixa("99", "Um", 1))
    renomeado = _gravar(pasta / "certo.mp3", _faixa("1", "Um", 1))
    plano = PlanoLote(
        faixas=[_faixa("1", "Um", 1)],
        pasta=str(pasta),
        destinos={0: str(pasta / "01. Um.mp3")},
        m3u_ordem=["01. Um.mp3"],
        tipo_destino="retry",
    )
    assert downloader.reservar_destinos(settings, plano)[0] == renomeado
    assert plano.m3u_ordem == ["certo.mp3"]


def test_scan_preguicoso_e_cache_unico(tmp_path, monkeypatch):
    settings, faixas, base, _variante = _album(tmp_path)
    chamadas: list[str] = []
    original = downloader.os.walk

    def contando(pasta, *args, **kw):
        chamadas.append(pasta)
        return original(pasta, *args, **kw)

    monkeypatch.setattr(downloader.os, "walk", contando)
    # Nome esperado resolve as duas: nenhuma varredura (a-Shell).
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, base), faixa)
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    downloader.reservar_destinos(settings, plano)
    assert chamadas == []
    # As duas renomeadas: uma varredura só, do cache.
    for faixa in faixas:
        _esperado(settings, faixa, base).unlink()
        _gravar(Path(base) / f"renomeada {faixa.id}.mp3", faixa)
    plano2 = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano2)
    assert chamadas == [base]
    assert all("renomeada" in destino for destino in destinos.values())


def test_avulsa_renomeada_na_base_vence_variante_sem_ela(tmp_path):
    # Variante tem a outra faixa; a avulsa já mora renomeada na
    # base -- entrar na variante duplicaria.
    settings, faixas, base, variante = _album(tmp_path)
    _gravar(_esperado(settings, faixas[1], variante, ".flac"), faixas[1], "FLAC 24bit/96kHz")
    renomeado = _gravar(Path(base) / "renomeada.mp3", faixas[0])
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    assert downloader.reservar_destinos(settings, plano)[0] == renomeado


# --- Item 2: variante etiquetada de álbum inteiro ----------------------


def test_variante_completa_q2_adota_album_inteiro(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    arquivos = [
        _gravar(_esperado(settings, faixa, variante, ".flac"), faixa, "FLAC 24bit/96kHz") for faixa in faixas
    ]
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: arquivos[0], 1: arquivos[1]}
    assert plano.pasta == variante
    assert not os.path.exists(base)


def test_variante_parcial_q2_mantem_base(tmp_path):
    # devin #41 continua: 1/2 na variante não divide o álbum.
    settings, faixas, base, variante = _album(tmp_path)
    _gravar(_esperado(settings, faixas[0], variante, ".flac"), faixas[0], "FLAC 24bit/96kHz")
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == base
    assert all(destino.startswith(base + os.sep) for destino in destinos.values())


def test_variante_completa_com_um_renomeado(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    esperado = _gravar(_esperado(settings, faixas[0], variante, ".flac"), faixas[0], "FLAC 24bit/96kHz")
    renomeado = _gravar(Path(variante) / "renomeada.flac", faixas[1], "FLAC 24bit/96kHz")
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: esperado, 1: renomeado}
    assert plano.pasta == variante
    assert not os.path.exists(base)


def test_variante_de_previas_nao_adota(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path)
    previas = pasta_album(settings, faixas[0], quality_tag="MP3 prévia")
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, previas), faixa, "MP3 prévia 30s · 128 kbps")
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == base
    assert all(destino.startswith(base + os.sep) for destino in destinos.values())


def test_variante_com_previas_dentro_nao_adota(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, variante), faixa, "MP3 prévia 30s · 128 kbps")
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == base
    assert all(destino.startswith(base + os.sep) for destino in destinos.values())


def test_variante_mp3_no_fallback_nao_adota(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    variante = pasta_album(settings, faixas[0], quality_tag="MP3 320")
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, variante), faixa)
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == base
    assert all(destino.startswith(base + os.sep) for destino in destinos.values())


def test_variante_completa_multidisco(tmp_path):
    settings = _settings(tmp_path)
    faixas = [
        _faixa("1", "Um", 1, disco=1, total_discos=2),
        _faixa("2", "Dois", 1, disco=2, total_discos=2),
    ]
    base = pasta_album(settings, faixas[0])
    variante = pasta_album(settings, faixas[0], quality_tag="FLAC 24/96")
    cd01 = _gravar(Path(variante) / "CD 01" / "renomeada.flac", faixas[0], "FLAC 24bit/96kHz")
    cd02 = _gravar(
        _esperado(settings, faixas[1], os.path.join(variante, "CD 02"), ".flac"),
        faixas[1],
        "FLAC 24bit/96kHz",
    )
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: cd01, 1: cd02}
    assert plano.pasta == variante
    assert not os.path.exists(base)


@pytest.mark.parametrize("qualidade", [0, 1])
def test_variante_completa_q0_q1_tambem_adota(tmp_path, qualidade):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, quality=qualidade))
    variante = pasta_album(settings, faixas[0], quality_tag="MP3 320")
    arquivos = [_gravar(_esperado(settings, faixa, variante), faixa) for faixa in faixas]
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: arquivos[0], 1: arquivos[1]}
    assert plano.pasta == variante
    assert not os.path.exists(base)


def test_variante_completa_vence_base_parcial(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    parcial = _gravar(_esperado(settings, faixas[0], base), faixas[0])
    arquivos = [
        _gravar(_esperado(settings, faixa, variante, ".flac"), faixa, "FLAC 24bit/96kHz") for faixa in faixas
    ]
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: arquivos[0], 1: arquivos[1]}
    assert plano.pasta == variante
    assert os.path.isfile(parcial)  # base parcial fica como está


def test_base_completa_vence_variante_completa_fora_hires(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    arquivos_base = [_gravar(_esperado(settings, faixa, base), faixa) for faixa in faixas]
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, variante, ".flac"), faixa, "FLAC 24bit/96kHz")
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: arquivos_base[0], 1: arquivos_base[1]}
    assert plano.pasta == base


def test_varias_variantes_completas_desempate(tmp_path):
    settings, faixas, base, variante = _album(tmp_path)
    outra = pasta_album(settings, faixas[0], quality_tag="FLAC 16/44,1")
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, outra, ".flac"), faixa, "FLAC 16bit/44,1kHz")
        _gravar(_esperado(settings, faixa, variante, ".flac"), faixa, "FLAC 24bit/96kHz")
    # Empate de áudios: nome decide, sem misturar variantes.
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == outra
    assert all(destino.startswith(outra + os.sep) for destino in destinos.values())
    # Mais áudios vence o nome.
    _gravar(Path(variante) / "extra.flac", _faixa("7", "Extra", 3), "FLAC 24bit/96kHz")
    plano2 = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos2 = downloader.reservar_destinos(settings, plano2)
    assert plano2.pasta == variante
    assert all(destino.startswith(variante + os.sep) for destino in destinos2.values())


def test_force_sobrescreve_dentro_da_variante(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    variante = pasta_album(settings, faixas[0], quality_tag="MP3 320")
    arquivos = [_gravar(_esperado(settings, faixa, variante), faixa) for faixa in faixas]
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True, forcar=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: arquivos[0], 1: arquivos[1]}
    assert plano.pasta == variante
    assert not os.path.exists(base)


def test_variante_sem_id_na_tag_nao_adota(tmp_path):
    # Nome esperado na variante sem DEEZER_ID não prova identidade.
    settings, faixas, base, variante = _album(tmp_path)
    for faixa in faixas:
        caminho = _esperado(settings, faixa, variante, ".flac")
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(_flac())
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert plano.pasta == base
    assert all(destino.startswith(base + os.sep) for destino in destinos.values())


def test_etiqueta_nao_renomeia_fora_do_hires(tmp_path):
    # Adotar a variante em q2 não reabre o gate de renomear pasta
    # pela qualidade real (só q3, _pasta_qualidade_real).
    settings, faixas, base, variante = _album(tmp_path)
    arquivos = [
        _gravar(_esperado(settings, faixa, variante, ".flac"), faixa, "FLAC 24bit/96kHz") for faixa in faixas
    ]
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    downloader.reservar_destinos(settings, plano)
    resultados = [
        ResultadoItem(faixa=faixa, caminho=caminho, qualidade_real="FLAC 24bit/96kHz")
        for faixa, caminho in zip(faixas, arquivos, strict=True)
    ]
    downloader._pasta_qualidade_real(settings, plano, resultados)
    assert plano.pasta == variante
    assert not os.path.exists(base)


# --- Devin PR #60 -------------------------------------------------------


def test_previa_forcada_nao_apaga_completa_renomeada(tmp_path):
    # Playlist: prévia e completa moram na mesma pasta; --preview
    # --force só mira prévia existente, nunca a completa.
    settings = _settings(tmp_path, preview=True)
    pasta = tmp_path / "Mix"
    completa = _gravar(pasta / "meu nome.mp3", _faixa("1", "Um", 1))
    plano = PlanoLote(faixas=[_faixa("1", "Um", 1)], pasta=str(pasta), tipo_destino="playlist", forcar=True)
    destino = downloader.reservar_destinos(settings, plano)[0]
    assert destino != completa
    assert destino == str(pasta / "01. Um.mp3")
    assert not os.path.exists(destino)
    assert os.path.isfile(completa)
    # Completa no nome esperado também não é alvo: sufixo novo.
    esperada = _gravar(pasta / "01. Um.mp3", _faixa("1", "Um", 1))
    plano2 = PlanoLote(faixas=[_faixa("1", "Um", 1)], pasta=str(pasta), tipo_destino="playlist", forcar=True)
    destino2 = downloader.reservar_destinos(settings, plano2)[0]
    assert destino2 == str(pasta / "01. Um [1].mp3")
    assert os.path.isfile(esperada)
    # Prévia renomeada é o alvo legítimo do --force.
    previa = _gravar(pasta / "previa minha.mp3", _faixa("2", "Dois", 2), "MP3 prévia 30s · 128 kbps")
    plano3 = PlanoLote(
        faixas=[_faixa("2", "Dois", 2)], pasta=str(pasta), tipo_destino="playlist", forcar=True
    )
    assert downloader.reservar_destinos(settings, plano3)[0] == previa


def test_ajuste_extensao_previa_nao_aponta_completa(tmp_path):
    settings = _settings(tmp_path, preview=True)
    pasta = tmp_path / "Mix"
    completa = _gravar(pasta / "renomeada.mp3", _faixa("1", "Um", 1))
    destino = downloader._ajustar_extensao(
        str(pasta / "renomeada.flac"), ".mp3", str(pasta), settings, _faixa("1", "Um", 1)
    )
    assert destino != completa
    assert os.path.isfile(completa)


def test_mp3_fallback_nao_esconde_flac_renomeado(tmp_path):
    settings, faixas, base, _variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    _gravar(_esperado(settings, faixas[0], base), faixas[0])
    flac = _gravar(Path(base) / "renomeada.flac", faixas[0], "FLAC 16bit/44,1kHz")
    plano = PlanoLote(faixas=[faixas[0]], pasta=base, album_completo=False)
    assert downloader.reservar_destinos(settings, plano)[0] == flac


def test_variante_completa_mp3_fallback_e_flac_renomeado(tmp_path):
    settings, faixas, base, variante = _album(tmp_path, _settings(tmp_path, allow_quality_fallback=False))
    flacs = []
    for faixa in faixas:
        _gravar(_esperado(settings, faixa, variante), faixa)
        flacs.append(_gravar(Path(variante) / f"renomeada {faixa.id}.flac", faixa, "FLAC 24bit/96kHz"))
    plano = PlanoLote(faixas=faixas, pasta=base, album_completo=True)
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos == {0: flacs[0], 1: flacs[1]}
    assert plano.pasta == variante


def test_repetida_faltante_nao_toma_arquivo_da_outra(tmp_path):
    settings = _settings(tmp_path)
    pasta = tmp_path / "Mix"
    segunda = _gravar(pasta / "02. Um.mp3", _faixa("1", "Um", 2))
    faixas = [_faixa("1", "Um", 1), _faixa("1", "Um", 2)]
    plano = PlanoLote(
        faixas=faixas,
        pasta=str(pasta),
        tipo_destino="playlist",
        ordem_completa=True,
        colecao_completa=list(faixas),
    )
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos[0] == str(pasta / "01. Um.flac")
    assert not os.path.exists(destinos[0])
    assert destinos[1] == segunda
    # Entrega da 1ª em MP3 (fallback): M3U com caminhos distintos.
    entregue = _gravar(pasta / "01. Um.mp3", faixas[0])
    resultados = [
        ResultadoItem(faixa=faixas[0], caminho=entregue, posicao_lote=1),
        ResultadoItem(faixa=faixas[1], caminho=segunda, posicao_lote=2),
    ]
    assert downloader.nomes_m3u_colecao(settings, plano, resultados) == ["01. Um.mp3", "02. Um.mp3"]


def test_repetida_faltante_nao_toma_alias_caixa_da_outra(tmp_path):
    # Devin #60: 03. Um.MP3 é o esperado da 3ª posição (alias de
    # caixa que _existente reconhece); a 2ª faltante não o toma
    # nem depois de o 1º candidato já estar ocupado.
    settings = _settings(tmp_path, quality=1)
    pasta = tmp_path / "Mix"
    primeira = _gravar(pasta / "01. Um.mp3", _faixa("1", "Um", 1))
    terceira = _gravar(pasta / "03. Um.MP3", _faixa("1", "Um", 3))
    faixas = [_faixa("1", "Um", numero) for numero in (1, 2, 3)]
    plano = PlanoLote(
        faixas=faixas,
        pasta=str(pasta),
        tipo_destino="playlist",
        ordem_completa=True,
        colecao_completa=list(faixas),
    )
    destinos = downloader.reservar_destinos(settings, plano)
    assert destinos[0] == primeira
    assert destinos[1] == str(pasta / "02. Um.mp3")
    assert not os.path.exists(destinos[1])
    # Windows/macOS sem distinção de caixa devolvem o literal
    # .mp3 p/ o mesmo arquivo .MP3: compara sem caixa.
    assert destinos[2].casefold() == terceira.casefold()
    assert os.path.isfile(destinos[2])
