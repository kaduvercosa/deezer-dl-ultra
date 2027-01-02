"""Retomada ``[INCOMPLETE]`` do mesmo álbum (contrato do ultra-core).

Baixar de novo reconhece a pasta marcada como o mesmo álbum
incompleto: completa letra/tags/capa sem rebaixar o áudio já
entregue nem duplicar pasta/faixa, remove o marcador uma vez só
ao fechar, retry só refaz falha/parcial e ``--force`` sobrescreve
no mesmo lugar. Capa após o painel com exatamente um branco e
hooks de letra na assinatura atual do núcleo.
"""

from __future__ import annotations

import asyncio
import inspect
import os
from types import SimpleNamespace

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader as dl
from deezer_dl.downloads.existente import capa_embutida_bytes
from deezer_dl.tags import escrita
from tests.unit.test_existente_incompleto import CAPA_APPLE, _letra_fake
from tests.unit.test_modos import MP3

LETRA_SYNC = "[00:01.00] verso sincronizado"


def _faixas() -> list[Faixa]:
    return [
        Faixa(
            id=str(i),
            titulo=f"Faixa {i}",
            artista="Art",
            album="Disco",
            album_id="a1",
            numero=i,
            total_faixas=2,
            total_faixas_album=2,
            ano=2026,
            data="2026-01-02",
            genero="Pop",
            generos=["Pop"],
        )
        for i in (1, 2)
    ]


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        lyrics_translation_lang="",
        lyrics_auto_translation=False,
    )
    base.update(kwargs)
    return Settings(**base)


def _pasta_marcada(settings: Settings, faixas: list[Faixa], *, etiqueta: str = "") -> tuple[str, str]:
    """``(pasta final planejada, pasta [INCOMPLETE] criada)``."""
    final = dl.pasta_album(settings, faixas[0], quality_tag=etiqueta)
    marcada = os.path.join(os.path.dirname(final), "[INCOMPLETE] " + os.path.basename(final))
    os.makedirs(marcada)
    return final, marcada


def _gravar_existente(settings: Settings, pasta: str, faixa: Faixa, **kwargs) -> str:
    caminho = os.path.join(pasta, dl.nome_arquivo(settings, faixa) + ".mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps", **kwargs)
    return caminho


class _Cliente:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def __init__(self, *, erro_stream: str = ""):
        self.streams = 0
        self.erro_stream = erro_stream

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        self.streams += 1
        if self.erro_stream:
            raise RuntimeError(self.erro_stream)
        return MP3, "MP3", ".mp3", "MP3 128kbps"

    def baixar_capa(self, url):
        return CAPA_APPLE


def test_marcador_reconhecido_em_variantes():
    assert dl.estado_marcador_pasta("[INCOMPLETE] Álbum") == "incomplete"
    assert dl.estado_marcador_pasta("[incomplete]Álbum") == "incomplete"
    assert dl.estado_marcador_pasta("[IN PROGRESS] Álbum") == "in_progress"
    assert dl.estado_marcador_pasta("Álbum [INCOMPLETE]") == "ok"
    assert dl.nome_sem_marcador_estado("[INCOMPLETE] Álbum [FLAC 24／96]") == "Álbum [FLAC 24／96]"


def test_planejar_adota_incomplete_sem_duplicar(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    for faixa in faixas:
        _gravar_existente(settings, marcada, faixa)
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta == marcada
    destinos = dl.reservar_destinos(settings, plano)
    assert all(destino.startswith(marcada + os.sep) for destino in destinos.values())
    assert all(os.path.isfile(destino) for destino in destinos.values())
    assert not os.path.exists(final)


def test_multidisco_marcada_destinos_na_subpasta(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    for faixa in faixas:
        faixa.total_discos = 2
    faixas[1].disco = 2
    _final, marcada = _pasta_marcada(settings, faixas)
    for faixa in faixas:
        subpasta = os.path.join(marcada, f"CD 0{faixa.disco or 1}")
        os.makedirs(subpasta)
        _gravar_existente(settings, subpasta, faixa)
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta == marcada
    destinos = dl.reservar_destinos(settings, plano)
    assert all(os.path.isfile(destino) for destino in destinos.values())
    assert all(destino.startswith(marcada + os.sep + "CD ") for destino in destinos.values())


def test_final_com_conteudo_nao_mescla_com_marcada(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    os.makedirs(final)
    _gravar_existente(settings, final, faixas[0])
    _gravar_existente(settings, marcada, faixas[1])
    plano = dl.planejar_album(settings, None, faixas)
    # Final ocupada vence; marcada fica intocada, nada mesclado.
    assert plano.pasta == final
    assert os.path.isdir(marcada)


def test_marcada_de_outro_album_nao_adota(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    _final, marcada = _pasta_marcada(settings, faixas)
    outra = Faixa(id="999", titulo="Outra", artista="Art", album="Disco", album_id="x", numero=1)
    _gravar_existente(settings, marcada, outra)
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta != marcada


def test_marcada_etiquetada_com_id_adota_e_preview_nao(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    _final, marcada = _pasta_marcada(settings, faixas, etiqueta="FLAC 24／96")
    for faixa in faixas:
        _gravar_existente(settings, marcada, faixa)
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta == marcada
    # Prévia não mora na pasta completa etiquetada marcada.
    previa = _settings(tmp_path, preview=True)
    plano_previa = dl.planejar_album(previa, None, faixas)
    assert plano_previa.pasta != marcada
    assert "[MP3 prévia]" in plano_previa.pasta


def test_retomada_completa_sem_rebaixar_e_remove_marcador(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    # Existentes sem capa nem letra: completar, sem tocar no áudio.
    caminhos = [_gravar_existente(settings, marcada, faixa) for faixa in faixas]
    audio_antes = [open(caminho, "rb").read() for caminho in caminhos]
    plano = dl.planejar_album(settings, None, faixas)
    plano.capas = {"album:a1": (CAPA_APPLE, "Apple HQ 3000×3000")}
    cliente = _Cliente(erro_stream="não devia rebaixar")
    resultados = asyncio.run(dl.baixar_plano(settings, cliente, plano, capa=CAPA_APPLE))
    assert cliente.streams == 0
    assert [r.erro for r in resultados] == ["", ""]
    # Desmarcar só no fecho final, com cover/booklet auditados.
    dl.gravar_capa_e_sentinela(settings, plano, resultados, CAPA_APPLE)
    # Pasta final com a qualidade real sondada ([MP3 128] em
    # qualquer qualidade), marcador removido uma vez só.
    final = final + " [MP3 128]"
    assert plano.pasta == final and os.path.isdir(final) and not os.path.exists(marcada)
    entregues = sorted(os.path.basename(r.caminho) for r in resultados)
    assert entregues == ["01. Faixa 1.mp3", "02. Faixa 2.mp3"]
    for resultado, antes in zip(resultados, audio_antes, strict=True):
        assert resultado.caminho.startswith(final + os.sep)
        assert capa_embutida_bytes(resultado.caminho) == CAPA_APPLE
        assert "Capa embutida: Apple HQ" in escrita.ler_comentario(resultado.caminho)
        from mutagen.mp3 import MP3 as _MP3

        letras = [str(q.text) for q in (_MP3(resultado.caminho).tags or {}).getall("USLT")]
        assert any(LETRA_SYNC in letra for letra in letras)
        # Áudio entregue continua o mesmo arquivo (tags à parte,
        # o stream não foi rebaixado: streams == 0 acima).
        assert len(open(resultado.caminho, "rb").read()) >= len(antes) - 4096
    # De novo, já completo: o plano nasce sem etiqueta (qualidade
    # só se prova sondando) e adota a variante etiquetada completa
    # sem duplicar.
    plano2 = dl.planejar_album(settings, None, faixas)
    resultados2 = asyncio.run(dl.baixar_plano(settings, cliente, plano2, capa=CAPA_APPLE))
    assert plano2.pasta == final
    assert cliente.streams == 0
    assert all(r.estado == "existente completo" for r in resultados2), [
        (r.estado, r.detalhe_estado) for r in resultados2
    ]
    assert sorted(os.listdir(os.path.dirname(final))) == [os.path.basename(final)]


def test_falha_parcial_mantem_marcador_e_retry_fecha(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    _gravar_existente(
        settings,
        marcada,
        faixas[0],
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        letra=LETRA_SYNC,
        letra_origem="LRCLIB · sincronizada · lrc/embutida",
    )
    plano = dl.planejar_album(settings, None, faixas)
    cliente = _Cliente(erro_stream="sem rede")
    resultados = asyncio.run(dl.baixar_plano(settings, cliente, plano, capa=CAPA_APPLE))
    assert resultados[1].erro
    # Marcada ganha a etiqueta real sondada e mantém o marcador.
    marcada = marcada + " [MP3 128]"
    final = final + " [MP3 128]"
    assert plano.pasta == marcada and os.path.isdir(marcada) and not os.path.exists(final)
    dl.gravar_capa_e_sentinela(settings, plano, resultados, CAPA_APPLE)
    assert os.path.isfile(os.path.join(marcada, ".missing.txt"))
    assert plano.pasta == marcada

    # Retry da sentinela: só a faixa que faltou, na pasta marcada;
    # resolvida, sentinela some e o marcador sai uma vez só.
    destino_retry = os.path.join(marcada, dl.nome_arquivo(settings, faixas[1]) + ".mp3")
    plano_retry = dl.PlanoLote(
        faixas=[faixas[1]],
        pasta=marcada,
        destinos={0: destino_retry},
        tipo_destino="retry",
        album_completo=False,
    )
    cliente_ok = _Cliente()
    resultados_retry = asyncio.run(dl.baixar_plano(settings, cliente_ok, plano_retry, capa=CAPA_APPLE))
    assert cliente_ok.streams == 1 and not resultados_retry[0].erro
    dl.gravar_capa_e_sentinela(settings, plano_retry, resultados_retry, CAPA_APPLE)
    assert plano_retry.pasta == final and os.path.isdir(final) and not os.path.exists(marcada)
    assert not os.path.isfile(os.path.join(final, ".missing.txt"))
    assert sorted(nome for nome in os.listdir(final) if nome.endswith(".mp3")) == [
        "01. Faixa 1.mp3",
        "02. Faixa 2.mp3",
    ]


def test_force_sobrescreve_no_mesmo_lugar_e_remove_marcador(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    existentes = [
        _gravar_existente(
            settings,
            marcada,
            faixa,
            capa=CAPA_APPLE,
            capa_origem="Apple HQ 3000×3000",
            letra=LETRA_SYNC,
            letra_origem="LRCLIB · sincronizada · lrc/embutida",
        )
        for faixa in faixas
    ]
    plano = dl.planejar_album(settings, None, faixas)
    plano.forcar = True
    destinos = dl.reservar_destinos(settings, plano)
    # Force mira o existente na pasta marcada: sem cópia ao lado.
    assert [destinos[i] for i in (0, 1)] == existentes
    resultados = [dl.ResultadoItem(faixa=faixa, caminho=destinos[i]) for i, faixa in enumerate(faixas)]
    dl.gravar_capa_e_sentinela(settings, plano, resultados, CAPA_APPLE)
    assert plano.pasta == final and not os.path.exists(marcada)
    assert [r.caminho for r in resultados] == [
        os.path.join(final, os.path.basename(caminho)) for caminho in existentes
    ]


def test_renomear_nao_mescla_destino_com_conteudo(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    _gravar_existente(settings, marcada, faixas[0])
    os.makedirs(final)
    _gravar_existente(settings, final, faixas[0])
    plano = dl.PlanoLote(faixas=faixas, pasta=marcada)
    assert dl._renomear_sem_marcador(plano, []) is False
    assert plano.pasta == marcada and os.path.isdir(final) and os.path.isdir(marcada)


def test_playlist_homonima_com_dono_divergente_nao_adota(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final = dl.pasta_playlist(settings, "Viagem")
    marcada = os.path.join(os.path.dirname(final), "[INCOMPLETE] " + os.path.basename(final))
    os.makedirs(marcada)
    _gravar_existente(settings, marcada, faixas[0])  # faixa em comum
    with open(os.path.join(marcada, ".deezer-playlist-id"), "w", encoding="utf-8") as fh:
        fh.write("123\n")
    plano = dl.planejar_playlist(settings, None, "Viagem", faixas, playlist_id="456")
    assert plano.pasta == final
    plano_dono = dl.planejar_playlist(settings, None, "Viagem", faixas, playlist_id="123")
    assert plano_dono.pasta == marcada


def test_legada_ano_vazio_marcada_e_destino_do_plano(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    for faixa in faixas:
        faixa.ano = 0
        faixa.data = ""
    final = dl.pasta_album(settings, faixas[0])
    marcada = os.path.join(os.path.dirname(final), "[INCOMPLETE] " + os.path.basename(final) + " ()")
    os.makedirs(marcada)
    _gravar_existente(settings, marcada, faixas[0])
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta == marcada
    destinos = dl.reservar_destinos(settings, plano)
    assert all(destino.startswith(marcada + os.sep) for destino in destinos.values())


def test_hires_nao_mescla_com_final_ocupada(tmp_path):
    from tests.unit.test_preparo_antes_do_audio import _flac_minimo

    settings = _settings(tmp_path, quality=3)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    caminho = os.path.join(marcada, dl.nome_arquivo(settings, faixas[0]) + ".flac")
    with open(caminho, "wb") as fh:
        fh.write(_flac_minimo(16, 44100))
    destino_final = final + " [FLAC 16／44.1]"
    os.makedirs(destino_final)
    with open(os.path.join(destino_final, "outro.txt"), "w", encoding="utf-8") as fh:
        fh.write("de outra entrega")
    plano = dl.PlanoLote(faixas=faixas, pasta=marcada, destinos={0: caminho})
    resultado = dl.ResultadoItem(faixa=faixas[0], caminho=caminho)
    dl._pasta_qualidade_real(settings, plano, [resultado])
    # Nada mesclado na final ocupada; álbum fica na marcada etiquetada.
    assert os.listdir(destino_final) == ["outro.txt"]
    assert os.path.basename(plano.pasta).startswith("[INCOMPLETE] ")
    assert os.path.isfile(resultado.caminho)
    assert resultado.caminho.startswith(plano.pasta + os.sep)


def test_playlist_dono_so_na_sentinela_e_homonima_na_final(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final = dl.pasta_playlist(settings, "Viagem")
    marcada = os.path.join(os.path.dirname(final), "[INCOMPLETE] " + os.path.basename(final))
    os.makedirs(marcada)
    _gravar_existente(settings, marcada, faixas[0])
    with open(os.path.join(marcada, ".missing.txt"), "w", encoding="utf-8") as fh:
        fh.write("#contexto:playlist-id:123:Viagem\n2\n")
    # Só a sentinela registra o dono: a própria playlist retoma.
    plano = dl.planejar_playlist(settings, None, "Viagem", faixas, playlist_id="123")
    assert plano.pasta == marcada
    # Homônima sincronizada na final não esconde a marcada original.
    os.makedirs(final)
    with open(os.path.join(final, ".deezer-playlist-id"), "w", encoding="utf-8") as fh:
        fh.write("456\n")
    plano2 = dl.planejar_playlist(settings, None, "Viagem", faixas, playlist_id="123")
    assert plano2.pasta == marcada
    plano_homonima = dl.planejar_playlist(settings, None, "Viagem", faixas, playlist_id="456")
    assert plano_homonima.pasta == final


def test_legada_final_ocupada_reserva_reaproveita(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    for faixa in faixas:
        faixa.ano = 0
        faixa.data = ""
    final = dl.pasta_album(settings, faixas[0])
    legada_final = os.path.join(os.path.dirname(final), os.path.basename(final) + " ()")
    marcada = os.path.join(os.path.dirname(final), "[INCOMPLETE] " + os.path.basename(final) + " ()")
    os.makedirs(legada_final)
    os.makedirs(marcada)
    caminho_final = _gravar_existente(settings, legada_final, faixas[0])
    caminho_marcada = _gravar_existente(settings, marcada, faixas[1])
    terceira = Faixa(
        id="3",
        titulo="Faixa 3",
        artista="Art",
        album="Disco",
        album_id="a1",
        numero=3,
        total_faixas=3,
        total_faixas_album=3,
    )
    faixas = [*faixas, terceira]
    plano = dl.planejar_album(settings, None, faixas)
    # Final legada provada é o destino; marcada só reaproveita.
    assert plano.pasta == legada_final
    destinos = dl.reservar_destinos(settings, plano)
    assert destinos[0] == caminho_final
    assert destinos[1] == caminho_marcada
    assert destinos[2].startswith(legada_final + os.sep)
    assert not os.path.exists(final)


def test_legada_etiquetada_dividida_e_prioridade_da_final(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    for faixa in faixas:
        faixa.ano = 0
        faixa.data = ""
    final = dl.pasta_album(settings, faixas[0])
    legada_final = os.path.join(os.path.dirname(final), os.path.basename(final) + " () [FLAC 16／44.1]")
    marcada = os.path.join(
        os.path.dirname(final),
        "[INCOMPLETE] " + os.path.basename(final) + " () [FLAC 16／44.1]",
    )
    os.makedirs(legada_final)
    os.makedirs(marcada)
    caminho_final = _gravar_existente(settings, legada_final, faixas[0])
    # Renomeada à mão na final: ID prova, e ela vence a marcada.
    renomeada = os.path.join(legada_final, "Minha primeira faixa.mp3")
    os.rename(caminho_final, renomeada)
    caminho_final = renomeada
    caminho_marcada = _gravar_existente(settings, marcada, faixas[1])
    # Mesma faixa nas duas: a cópia da final vence a marcada.
    _gravar_existente(settings, marcada, faixas[0])
    plano = dl.planejar_album(settings, None, faixas)
    assert plano.pasta == legada_final
    destinos = dl.reservar_destinos(settings, plano)
    assert destinos[0] == caminho_final
    assert destinos[1] == caminho_marcada


def test_hires_entregue_na_final_ocupada_nao_move(tmp_path):
    from tests.unit.test_preparo_antes_do_audio import _flac_minimo

    settings = _settings(tmp_path, quality=3)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    destino_final = final + " [FLAC 16／44.1]"
    os.makedirs(destino_final)
    caminhos = []
    for pasta, faixa in ((marcada, faixas[0]), (destino_final, faixas[1])):
        caminho = os.path.join(pasta, dl.nome_arquivo(settings, faixa) + ".flac")
        with open(caminho, "wb") as fh:
            fh.write(_flac_minimo(16, 44100))
        caminhos.append(caminho)
    plano = dl.PlanoLote(faixas=faixas, pasta=marcada)
    resultados = [
        dl.ResultadoItem(faixa=faixa, caminho=caminho)
        for faixa, caminho in zip(faixas, caminhos, strict=True)
    ]
    dl._pasta_qualidade_real(settings, plano, resultados)
    assert plano.pasta == marcada
    assert all(os.path.isfile(caminho) for caminho in caminhos)
    assert [r.caminho for r in resultados] == caminhos


def test_localizar_existentes_enxerga_marcada(tmp_path):
    settings = _settings(tmp_path)
    faixas = _faixas()
    final, marcada = _pasta_marcada(settings, faixas)
    caminho = _gravar_existente(settings, marcada, faixas[0])
    plano = dl.PlanoLote(faixas=faixas, pasta=final, tipo_destino="album")
    achados, raizes = dl.localizar_arquivos_existentes(settings, plano)
    assert achados[faixas[0].id] == caminho
    assert raizes[faixas[0].id] == marcada


def test_capa_apos_painel_um_branco_exato(monkeypatch, capsys):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: False)
    monkeypatch.setattr(cli, "_TRANSITORIA_LINHAS", 0)
    monkeypatch.setattr(cli, "_SEPARADOR_PENDENTE", False)
    monkeypatch.setattr(cli, "_TRANSITORIA_SEPARADA", False)
    for branco_final in (True, False):
        # Painel do núcleo novo termina em branco; o publicado, não.
        # Nos dois, Capa salva sai com exatamente um branco antes.
        monkeypatch.setattr(cli, "_bloco_emitido", False)
        monkeypatch.setattr(cli, "_ultimo_branco_final", False)
        cli._marcar_bloco_emitido(SimpleNamespace(_ultima_linha_vazia=branco_final))
        cli._respiro()
        print("Capa salva   cover.jpg · Apple", flush=True)
        saida = capsys.readouterr().out
        esperado = (
            "Capa salva   cover.jpg · Apple\n" if branco_final else "\nCapa salva   cover.jpg · Apple\n"
        )
        assert saida == esperado


def test_hooks_letras_assinatura_atual_do_nucleo():
    from ultra_core.letras.engine import LyricsEngine

    from deezer_dl.letras.servico import MotorLetras

    # Sem override legado dos hooks que ganharam parâmetro no
    # núcleo (classe_atual / lyrics_separate_translation / forcar):
    # quem decide é o núcleo, sem TypeError de assinatura velha.
    for nome in ("_provedor_pode_melhorar", "_candidata_melhor", "_candidata_final_melhor", "_deliver"):
        assert nome not in MotorLetras.__dict__, nome
    # Overrides que existem aceitam todos os parâmetros do núcleo.
    for nome, metodo in MotorLetras.__dict__.items():
        if not callable(metodo) or not hasattr(LyricsEngine, nome):
            continue
        parametros = [
            p
            for p in inspect.signature(getattr(LyricsEngine, nome)).parameters.values()
            if p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        ]
        assinatura = inspect.signature(metodo)
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in assinatura.parameters.values()):
            continue  # *args/**kwargs (ex.: _inject_metadata) aceita o contrato novo
        for parametro in parametros:
            assert parametro.name in assinatura.parameters, (nome, parametro.name)
