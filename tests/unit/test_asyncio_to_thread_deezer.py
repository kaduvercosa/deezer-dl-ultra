"""``asyncio.to_thread`` no deezer: nenhum bloqueio no laço do plano.

O deezer é majoritariamente síncrono com fios próprios (capa e
letra com prazo/abandono), mas o laço de ``baixar_plano`` ainda
executava disco/tags em série: reserva de destinos, criação do
motor de letras, conferência de existente na pré-busca, qualidade
da tag na entrega, preparação do álbum, pasta pela qualidade real
e fechamento do motor. Cada um congelava o tick da linha viva.
Este teste prova, pela thread de cada chamada, que todos rodam
fora da thread do laço -- igual aos irmãos.
"""

from __future__ import annotations

import asyncio
import threading

import deezer_dl.downloads.downloader as downloader
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, baixar_plano
from deezer_dl.letras import servico
from tests.unit.test_modos import MP3


def test_bloqueios_do_plano_fora_do_laco(tmp_path, monkeypatch):
    fio_laco = threading.get_ident()
    fios: dict[str, list[int]] = {}

    def registrar(nome: str) -> None:
        fios.setdefault(nome, []).append(threading.get_ident())

    reservar_real = downloader.reservar_destinos

    def reservar_fake(settings, plano):
        registrar("reservar_destinos")
        return reservar_real(settings, plano)

    def criar_motor_fake(settings, cliente=None):
        registrar("criar_motor")
        return object(), None

    def fechar_motor_fake(motor, sessao=None):
        registrar("fechar_motor")

    def prebuscar_fake(settings, faixa, **kw):
        registrar("prebuscar_letra")
        if kw.get("terminou") is not None:
            kw["terminou"].set()
        return {"tipo": "entrega", "faixa": faixa.id}

    def id_da_tag_fake(caminho):
        registrar("id_da_tag")
        return ""

    def saidas_fake(settings, caminho):
        registrar("saidas_letra")
        return [{"existe": False, "sincronizada": False}]

    def qualidade_fake(caminho):
        registrar("qualidade_da_tag")
        return "FLAC 16/44.1"

    qualidades_entrega: list[str] = []

    def completar_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        registrar("completar_letra")
        qualidades_entrega.append(qualidade)
        return "Deezer sincronizada bilíngue"

    def pasta_fake(settings, plano, resultados):
        registrar("pasta_qualidade_real")

    def antes_do_audio():
        registrar("antes_do_audio")

    monkeypatch.setattr(downloader, "reservar_destinos", reservar_fake)
    monkeypatch.setattr(downloader, "id_da_tag", id_da_tag_fake)
    monkeypatch.setattr(downloader, "qualidade_da_tag", qualidade_fake)
    monkeypatch.setattr(downloader, "_completar_letra", completar_fake)
    monkeypatch.setattr(downloader, "_pasta_qualidade_real", pasta_fake)

    def baixar_faixa_fake(settings, cliente, faixa, pasta, **kw):
        # Existente pulado: a auditoria do arquivo é de outra fatia;
        # aqui o objeto é a thread de cada bloqueio da orquestração.
        registrar("baixar_faixa")
        return ResultadoItem(faixa=faixa, caminho=kw["destino_reservado"], pulada=True)

    monkeypatch.setattr(downloader, "baixar_faixa", baixar_faixa_fake)
    monkeypatch.setattr(servico, "criar_motor", criar_motor_fake)
    monkeypatch.setattr(servico, "fechar_motor", fechar_motor_fake)
    monkeypatch.setattr(servico, "prebuscar_letra", prebuscar_fake)
    monkeypatch.setattr(servico, "saidas_letra", saidas_fake)

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            return MP3

    pasta = tmp_path / "album"
    pasta.mkdir()
    faixas = [
        Faixa(
            id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="9", numero=i, duracao_segundos=200
        )
        for i in (1, 2)
    ]
    destinos = {}
    for indice, faixa in enumerate(faixas):
        destino = pasta / f"{faixa.numero:02d}. {faixa.titulo}.mp3"
        destino.write_bytes(MP3)
        destinos[indice] = str(destino)

    settings = Settings(directory=str(tmp_path), preview=True, max_workers=2, lyrics=True)
    plano = PlanoLote(faixas=faixas, pasta=str(pasta), destinos=destinos)
    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano, antes_do_audio=antes_do_audio))

    assert all(not r.erro for r in resultados), [r.erro for r in resultados]
    # Existente pulado entrega a letra com a qualidade lida da tag
    # (na thread da entrega, não como argumento no laço).
    assert qualidades_entrega == ["FLAC 16/44.1"] * 2
    for nome in (
        "reservar_destinos",
        "criar_motor",
        "fechar_motor",
        "prebuscar_letra",
        "id_da_tag",
        "saidas_letra",
        "qualidade_da_tag",
        "completar_letra",
        "pasta_qualidade_real",
        "antes_do_audio",
    ):
        assert fios.get(nome), f"{nome} nunca foi chamado"
        assert all(fio != fio_laco for fio in fios[nome]), f"{nome} rodou no laço de eventos"


def test_ctrl_c_no_fechamento_do_motor_propaga(tmp_path, monkeypatch):
    """Ctrl+C enquanto a sessão de letras fecha não é engolido.

    O fechamento blindado com ``suppress(CancelledError)`` devolvia
    os resultados do lote e o CLI gravava relatórios/rodava hooks
    pós-download com código 0 (devin PR #53). A thread termina o
    fechamento, mas quem chama recebe o cancelamento.
    """
    import pytest

    fechar_iniciou = threading.Event()
    liberar_fechar = threading.Event()
    fechar_terminou = threading.Event()

    def fechar_fake(motor, sessao=None):
        fechar_iniciou.set()
        liberar_fechar.wait(timeout=10)
        fechar_terminou.set()

    def prebuscar_fake(settings, faixa, **kw):
        if kw.get("terminou") is not None:
            kw["terminou"].set()
        return {"tipo": "entrega", "faixa": faixa.id}

    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (object(), None))
    monkeypatch.setattr(servico, "fechar_motor", fechar_fake)
    monkeypatch.setattr(servico, "prebuscar_letra", prebuscar_fake)
    monkeypatch.setattr(
        downloader,
        "_completar_letra",
        lambda *a, **kw: "Deezer sincronizada bilíngue",
    )
    monkeypatch.setattr(
        downloader,
        "baixar_faixa",
        lambda settings, cliente, faixa, pasta, **kw: ResultadoItem(
            faixa=faixa, caminho=kw["destino_reservado"], pulada=True
        ),
    )

    class ClienteFake:
        tem_arl = False

    faixa = Faixa(id="1", titulo="T1", artista="A", album="Al", album_id="9", numero=1, duracao_segundos=200)
    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path / "album"))

    async def cenario():
        tarefa = asyncio.ensure_future(baixar_plano(settings, ClienteFake(), plano))
        while not fechar_iniciou.is_set():
            await asyncio.sleep(0.01)
        tarefa.cancel()
        liberar_fechar.set()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    asyncio.run(asyncio.wait_for(cenario(), timeout=15))
    # A thread blindada termina o fechamento mesmo com o laço fora.
    assert fechar_terminou.wait(timeout=5)
