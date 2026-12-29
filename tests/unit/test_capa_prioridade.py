"""Prioridade da capa: Apple HQ primeiro, Deezer por último.

``cover_priority``/``--cover-priority`` configuram a ordem
(padrão ``apple,deezer``); ``og_cover=false`` desliga a Apple.
Vale no download e no retroativo (``--covers-only``).
"""

from __future__ import annotations

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import capa as capa_mod
from deezer_dl.nucleo.exceptions import ConfigError

_CAPA_APPLE_REAL = capa_mod._capa_apple  # conftest troca por fake sem rede


class _Cliente:
    def __init__(self, falhas=()):
        self.baixadas: list[str] = []
        self.falhas = set(falhas)

    def baixar_capa(self, url):
        self.baixadas.append(url)
        if url in self.falhas:
            raise RuntimeError("rede")
        return b"capa:" + url.encode()


def _faixa() -> Faixa:
    return Faixa(
        id="1",
        titulo="Faixa",
        artista="Artista",
        album="Álbum",
        album_id="a1",
        capa_url="https://deezer/capa.jpg",
    )


@pytest.fixture()
def _apple(monkeypatch):
    async def _com_prova(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ (teste)", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _com_prova)


def test_padrao_apple_primeiro_deezer_nem_tenta(_apple):
    cliente = _Cliente()
    conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    assert origem.startswith("Apple Music HQ")
    assert cliente.baixadas == ["https://apple/capa.jpg"]


def test_deezer_ultima_opcao_se_apple_nao_encontrar(monkeypatch):
    async def _sem_prova(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "", "", "número de faixas do álbum diferente (Deezer 1, Apple 13)"

    monkeypatch.setattr(capa_mod, "_capa_apple", _sem_prova)
    cliente = _Cliente()
    conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    # Motivo da Apple vai junto: fallback silencioso escondia o veto.
    assert conteudo == b"capa:https://deezer/capa.jpg"
    assert origem == "Deezer (Apple: contagem de faixas diferente)"


def test_deezer_ultima_opcao_se_download_apple_falhar(_apple):
    cliente = _Cliente(falhas={"https://apple/capa.jpg"})
    _conteudo, origem = capa_mod.buscar_capa_album(Settings(), cliente, [_faixa()])
    assert origem == "Deezer (Apple: download da capa Apple falhou)"
    assert cliente.baixadas == ["https://apple/capa.jpg", "https://deezer/capa.jpg"]


def test_prioridade_invertida_e_fonte_unica(_apple):
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(cover_priority="deezer,apple"), cliente, [_faixa()])
    assert origem == "Deezer"
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(cover_priority="apple"), cliente, [_faixa()])
    assert origem.startswith("Apple")
    assert cliente.baixadas == ["https://apple/capa.jpg"]


def test_no_og_cover_so_deezer(_apple):
    cliente = _Cliente()
    _c, origem = capa_mod.buscar_capa_album(Settings(og_cover=False), cliente, [_faixa()])
    assert origem == "Deezer"
    assert cliente.baixadas == ["https://deezer/capa.jpg"]


def test_ordem_fontes_e_validacao():
    assert capa_mod.ordem_fontes(Settings()) == ("apple", "deezer")
    assert capa_mod.ordem_fontes(Settings(og_cover=False)) == ("deezer",)
    Settings(cover_priority=" Deezer , Apple ").validate()
    with pytest.raises(ConfigError):
        Settings(cover_priority="spotify").validate()
    with pytest.raises(ConfigError):
        Settings(cover_priority="apple,apple").validate()


def test_flag_cover_priority():
    from deezer_dl.cli import _aplicar_flags, _parser

    args = _parser().parse_args(["dl", "123", "--cover-priority", "deezer,apple"])
    settings = Settings()
    _aplicar_flags(args, settings)
    assert settings.cover_priority == "deezer,apple"
    args = _parser().parse_args(["dl", "123", "--cover-priority", "spotify"])
    with pytest.raises(ConfigError):
        _aplicar_flags(args, Settings())


# -- Prova Apple: total real do álbum, nunca o tamanho do grupo ------
# Regressão da foto do Eduardo: faixa avulsa de álbum de 13 passava
# album_track_count=1 e todo candidato Apple era vetado.


def _capturar_apple(monkeypatch, resultado=("https://apple/capa.jpg", "upc", None)):
    import ultra_core.apple.capa as apple_capa

    pedidos = []

    async def _fake(**kwargs):
        pedidos.append(kwargs)
        return resultado

    monkeypatch.setattr(apple_capa, "get_apple_hq_cover", _fake)
    monkeypatch.setattr(capa_mod, "_capa_apple", _CAPA_APPLE_REAL)
    return pedidos


def test_faixa_avulsa_usa_total_real_do_album(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixa = _faixa()
    faixa.total_faixas_album = 13
    faixa.upc = "00602400000000"
    _c, origem = capa_mod.buscar_capa_album(Settings(), _Cliente(), [faixa])
    assert origem.startswith("Apple Music HQ")
    (pedido,) = pedidos
    assert pedido["album_track_count"] == 13
    assert pedido["album_tracks"] is None  # grupo parcial não é o álbum
    assert pedido["release_kind"] == "full"
    assert pedido["deep_album_search"] is False
    assert pedido["fallback_countries"] is True
    assert pedido["strict_edition"] is True
    assert pedido["upc"] == "00602400000000"


def test_album_inteiro_lista_faixas_e_busca_profunda(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixas = []
    for numero in range(1, 14):
        faixa = _faixa()
        faixa.id = str(numero)
        faixa.titulo = f"Faixa {numero}"
        faixa.numero = numero
        faixa.total_faixas_album = 13
        faixa.upc = "00602400000000"
        faixas.append(faixa)
    capa_mod.buscar_capa_album(Settings(), _Cliente(), faixas)
    (pedido,) = pedidos
    assert pedido["album_track_count"] == 13
    assert pedido["album_tracks"] == [f"Faixa {n}" for n in range(1, 14)]
    assert pedido["deep_album_search"] is True
    # Modo álbum: sem faixa representativa, senão o núcleo não
    # confirma pela lista (verify_mode exige track_title vazio).
    assert pedido["track_title"] is None
    assert pedido["duration"] is None
    assert pedido["track_number"] is None
    assert pedido["disc_number"] is None


def test_single_release_kind_single(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixa = _faixa()
    faixa.total_faixas_album = 1
    faixa.upc = "00602400000000"
    capa_mod.buscar_capa_album(Settings(), _Cliente(), [faixa])
    assert pedidos[0]["release_kind"] == "single"
    assert pedidos[0]["album_track_count"] == 1


def test_sem_total_e_upc_enriquece_pela_api_publica(monkeypatch):
    from deezer_dl.api.models import Album

    pedidos = _capturar_apple(monkeypatch)

    class _ClienteAlbum(_Cliente):
        def album_info(self, album_id):
            assert album_id == "a1"
            return Album(id="a1", titulo="Álbum", total_faixas=13, upc="00602400000000")

    faixa = _faixa()  # gateway/avulsa: sem total, sem UPC
    capa_mod.buscar_capa_album(Settings(), _ClienteAlbum(), [faixa])
    (pedido,) = pedidos
    assert pedido["album_track_count"] == 13
    assert pedido["upc"] == "00602400000000"
    # Campos vazios preenchidos p/ as tags; nada existente apagado.
    assert faixa.total_faixas == 13
    assert faixa.upc == "00602400000000"


def test_playlist_parcial_total_da_playlist_nao_veta(monkeypatch):
    from deezer_dl.api.models import Album

    pedidos = _capturar_apple(monkeypatch)

    class _ClienteAlbum(_Cliente):
        def album_info(self, album_id):
            return Album(id="a1", titulo="Álbum", total_faixas=13, upc="00602400000000")

    faixa = _faixa()
    faixa.total_faixas = 20  # tamanho da playlist, não do álbum
    capa_mod.buscar_capa_album(Settings(), _ClienteAlbum(), [faixa])
    assert pedidos[0]["album_track_count"] == 13
    assert faixa.total_faixas == 20  # existente não é trocado na faixa


def test_erro_na_busca_apple_vira_motivo_exibido(monkeypatch):
    import ultra_core.apple.capa as apple_capa

    async def _explode(**kwargs):
        raise RuntimeError("rede caiu")

    monkeypatch.setattr(apple_capa, "get_apple_hq_cover", _explode)
    monkeypatch.setattr(capa_mod, "_capa_apple", _CAPA_APPLE_REAL)
    faixa = _faixa()
    faixa.total_faixas_album = 13
    faixa.upc = "00602400000000"
    _c, origem = capa_mod.buscar_capa_album(Settings(), _Cliente(), [faixa])
    assert origem == "Deezer (Apple: erro na busca Apple (RuntimeError))"


def test_album_curto_record_type_manda(monkeypatch):
    from deezer_dl.api.models import Album

    pedidos = _capturar_apple(monkeypatch)

    class _ClienteAlbum(_Cliente):
        def album_info(self, album_id):
            return Album(id="a1", titulo="Álbum", total_faixas=2, upc="00602400000000", record_type="album")

    faixa = _faixa()
    faixa.total_faixas_album = 2
    faixa.upc = "00602400000000"
    capa_mod.buscar_capa_album(Settings(), _ClienteAlbum(), [faixa])
    assert pedidos[0]["release_kind"] == "full"  # 2 faixas != single


def test_album_curto_sem_record_type_nao_veta(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixa = _faixa()
    faixa.total_faixas_album = 3
    faixa.upc = "00602400000000"
    capa_mod.buscar_capa_album(Settings(), _Cliente(), [faixa])
    assert pedidos[0]["release_kind"] is None


def test_enriquecimento_preenche_grupo_inteiro(monkeypatch):
    from deezer_dl.api.models import Album

    _capturar_apple(monkeypatch)

    class _ClienteAlbum(_Cliente):
        def album_info(self, album_id):
            return Album(id="a1", titulo="Álbum", total_faixas=13, upc="00602400000000", record_type="album")

    faixas = [_faixa(), _faixa(), _faixa()]
    for numero, faixa in enumerate(faixas, 1):
        faixa.id = str(numero)
        faixa.numero = numero
    capa_mod.buscar_capa_album(Settings(), _ClienteAlbum(), faixas)
    assert all(f.total_faixas == 13 and f.upc == "00602400000000" for f in faixas)


def test_playlist_repetida_nao_e_album_completo(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixas = [_faixa(), _faixa()]  # mesma faixa 2x, álbum de 2
    for faixa in faixas:
        faixa.total_faixas_album = 2
        faixa.upc = "00602400000000"
    capa_mod.buscar_capa_album(Settings(), _Cliente(), faixas)
    assert pedidos[0]["album_tracks"] is None
    assert pedidos[0]["track_title"] == "Faixa"  # modo faixa


def test_ep_de_uma_faixa_nao_e_single(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixa = _faixa()
    faixa.album = "Meu EP"
    faixa.total_faixas_album = 1
    faixa.upc = "00602400000000"
    capa_mod.buscar_capa_album(Settings(), _Cliente(), [faixa])
    assert pedidos[0]["release_kind"] == "full"


def test_homonimas_distintas_contam_na_lista(monkeypatch):
    pedidos = _capturar_apple(monkeypatch)
    faixas = []
    for numero, titulo in enumerate(["Intro", "Tema", "Tema"], 1):
        faixa = _faixa()
        faixa.id = str(numero)
        faixa.titulo = titulo
        faixa.numero = numero
        faixa.total_faixas_album = 3
        faixa.upc = "00602400000000"
        faixas.append(faixa)
    capa_mod.buscar_capa_album(Settings(), _Cliente(), faixas)
    assert pedidos[0]["album_tracks"] == ["Intro", "Tema", "Tema"]


# -- Timeout da Apple: teto total, fallback Deezer, sem travamento --
# Regressão da foto do Eduardo (2026-12-27): ``Capa: Apple · 12s``
# sem prazo visível nem fallback -- cada consulta do núcleo leva
# até 8 s e a cascata somava minutos; a espera do lote era 180 s.


def test_apple_lenta_vence_teto_e_cai_para_deezer(monkeypatch):
    import asyncio
    import time

    async def _apple_lenta(settings, faixa, faixas_album, total_album, upc, record_type=""):
        await asyncio.sleep(30)  # cascata Apple pendurada
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _apple_lenta)
    fontes = []
    cliente = _Cliente()
    faixa = _faixa()
    faixa.total_faixas_album = 5
    faixa.upc = "00602400000000"
    inicio = time.monotonic()
    conteudo, _salva, origem = capa_mod.buscar_capas_album(
        Settings(),
        cliente,
        [faixa],
        prazo_s=1.0,
        ao_trocar_fonte=lambda fonte, teto: fontes.append((fonte, teto)),
    )
    assert time.monotonic() - inicio < 5  # teto, não os 30 s da Apple
    assert conteudo == b"capa:https://deezer/capa.jpg"
    assert origem.startswith("Deezer (Apple: Apple sem resposta em ")
    assert cliente.baixadas == ["https://deezer/capa.jpg"]
    # Viva acompanha a fonte: Apple com teto, depois Deezer.
    # Busca e transferência avisam a mesma fonte (teto estendido
    # sem reiniciar o relógio); depois o fallback.
    assert list(dict.fromkeys(f for f, _t in fontes)) == ["Apple", "Deezer"]
    assert 0 < fontes[0][1] <= capa_mod.PRAZO_BUSCA_CAPA_APPLE_S


def test_enriquecer_lento_nao_segura_a_capa(monkeypatch):
    import time

    from deezer_dl.api.models import Album

    pedidos = _capturar_apple(monkeypatch)

    class _ClienteAlbumLento(_Cliente):
        def album_info(self, album_id):
            time.sleep(30)  # API pública pendurada
            return Album(id="a1", titulo="Álbum", total_faixas=13, upc="00602400000000")

    monkeypatch.setattr(capa_mod, "PRAZO_ENRIQUECER_CAPA_S", 0.2)
    inicio = time.monotonic()
    _c, origem = capa_mod.buscar_capa_album(Settings(), _ClienteAlbumLento(), [_faixa()])
    assert time.monotonic() - inicio < 5
    assert origem.startswith("Apple Music HQ")  # seguiu sem enriquecer
    assert pedidos[0]["upc"] is None


def test_prazos_da_capa_curtos_e_coerentes():
    from deezer_dl.downloads.transferencia import (
        PRAZO_BUSCA_CAPA_APPLE_S,
        PRAZO_CAPA_ANTES_AUDIO_S,
        PRAZO_ESPERA_CAPA_S,
        PRAZO_TRANSFERENCIA_CAPA_S,
    )

    # Busca 30 s igual à espera do qobuz (15 s era pouco);
    # transferência 30 s, lote 60 s, sem teto infinito.
    assert PRAZO_BUSCA_CAPA_APPLE_S == 30.0
    assert PRAZO_TRANSFERENCIA_CAPA_S == 30.0
    assert PRAZO_ESPERA_CAPA_S == 60.0
    # Áudio espera a capa por 30 s com aviso, nem mais.
    assert PRAZO_CAPA_ANTES_AUDIO_S == 30.0
    assert PRAZO_ESPERA_CAPA_S >= PRAZO_BUSCA_CAPA_APPLE_S + PRAZO_TRANSFERENCIA_CAPA_S


def test_transferencia_apple_pendurada_reserva_fallback_deezer(monkeypatch):
    # Devin PR #47: reserva vale p/ busca + transferência. URL
    # Apple achada rápido, download pendurado sem cancelar: o
    # Deezer ainda baixa dentro do prazo total.
    import time

    async def _apple_rapida(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _apple_rapida)

    class _ClientePendurado(_Cliente):
        def baixar_capa(self, url):  # sem cancelar: leitura bloqueada
            self.baixadas.append(url)
            if "apple" in url:
                time.sleep(30)
            return b"capa:" + url.encode()

    cliente = _ClientePendurado()
    faixa = _faixa()
    faixa.total_faixas_album = 5
    faixa.upc = "00602400000000"
    inicio = time.monotonic()
    conteudo, _salva, origem = capa_mod.buscar_capas_album(Settings(), cliente, [faixa], prazo_s=2.0)
    assert time.monotonic() - inicio < 5
    assert conteudo == b"capa:https://deezer/capa.jpg"
    assert origem.startswith("Deezer (Apple: download da capa Apple demorou")
    assert cliente.baixadas == ["https://apple/capa.jpg", "https://deezer/capa.jpg"]


def test_buscar_capas_devolve_controle_no_prazo_absoluto(monkeypatch):
    # Devin PR #47: tags --covers-only esperava além do teto com
    # leitura bloqueada; o chamador recupera o controle no prazo.
    import time

    def _interno_pendurado(*args, **kwargs):
        time.sleep(30)
        return b"tarde", b"tarde", "Deezer"

    monkeypatch.setattr(capa_mod, "_buscar_capas_album_interno", _interno_pendurado)
    inicio = time.monotonic()
    assert capa_mod.buscar_capas_album(Settings(), _Cliente(), [_faixa()], prazo_s=1.0) == (
        None,
        None,
        "",
    )
    assert time.monotonic() - inicio < 3


def test_variante_cover_vencida_preserva_capa_das_tags(monkeypatch):
    # Devin PR #47: cover.jpg (tamanho distinto) vencendo o prazo
    # não descarta os bytes já baixados p/ embutir nas tags.
    import time

    async def _apple_rapida(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _apple_rapida)

    class _ClienteSegundaPendurada(_Cliente):
        def baixar_capa(self, url):
            self.baixadas.append(url)
            if len(self.baixadas) > 1:
                time.sleep(30)  # variante do cover.jpg pendurada
            return b"capa-embutida"

    cliente = _ClienteSegundaPendurada()
    faixa = _faixa()
    faixa.total_faixas_album = 5
    faixa.upc = "00602400000000"
    inicio = time.monotonic()
    conteudo, salva, origem = capa_mod.buscar_capas_album(
        Settings(embedded_art_size="500", saved_art_size="org"),
        cliente,
        [faixa],
        prazo_s=2.0,
    )
    assert time.monotonic() - inicio < 5
    assert conteudo == b"capa-embutida"
    assert salva == conteudo
    assert origem.startswith("Apple Music HQ")


def test_sem_url_deezer_apple_usa_prazo_total(monkeypatch):
    # Devin PR #47: sem URL Deezer não há fallback de verdade;
    # a reserva não pode descartar capa Apple que cabe no total.
    import time

    async def _apple_rapida(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _apple_rapida)

    class _ClienteLento(_Cliente):
        def baixar_capa(self, url):
            self.baixadas.append(url)
            time.sleep(0.8)  # cabe em 1 s, não nos 0,75 s com reserva
            return b"capa-apple"

    faixa = _faixa()
    faixa.capa_url = ""
    faixa.total_faixas_album = 5
    faixa.upc = "00602400000000"
    conteudo, _salva, origem = capa_mod.buscar_capas_album(Settings(), _ClienteLento(), [faixa], prazo_s=1.0)
    assert conteudo == b"capa-apple"
    assert origem.startswith("Apple Music HQ")


def test_abandono_sinaliza_cancelamento_da_transferencia():
    # Devin PR #47: ao vencer o prazo, o evento é sinalizado p/
    # a leitura descartada parar no próximo bloco/retentativa.
    import threading
    import time

    eventos = []

    class _ClienteBloqueado:
        def baixar_capa(self, url, *, cancelar=None):
            eventos.append(cancelar)
            time.sleep(5)
            return b"tarde"

    faixa = _faixa()
    inicio = time.monotonic()
    conteudo, _salva, _origem = capa_mod.buscar_capas_album(
        Settings(cover_priority="deezer"), _ClienteBloqueado(), [faixa], prazo_s=0.5
    )
    assert time.monotonic() - inicio < 3
    assert conteudo is None
    assert eventos and eventos[0] is not None and eventos[0].is_set()
    assert isinstance(eventos[0], threading.Event)


def test_reserva_externa_playlist_limita_operacao_apple(monkeypatch):
    # Devin PR #47: imagem da playlist fora das faixas é reserva
    # de verdade -- a Apple não ocupa o prazo todo do lote.
    import time

    async def _apple_rapida(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://apple/capa.jpg", "Apple Music HQ", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _apple_rapida)

    class _ClientePendurado(_Cliente):
        def baixar_capa(self, url):
            self.baixadas.append(url)
            time.sleep(30)
            return b"tarde"

    faixa = _faixa()
    faixa.capa_url = ""  # só a playlist tem imagem Deezer
    faixa.total_faixas_album = 5
    faixa.upc = "00602400000000"
    inicio = time.monotonic()
    conteudo, _salva, _origem = capa_mod.buscar_capas_album(
        Settings(), _ClientePendurado(), [faixa], prazo_s=2.0, reserva_externa=True
    )
    # Volta com janela sobrando p/ baixar a imagem da playlist.
    assert time.monotonic() - inicio < 1.9
    assert conteudo is None


def test_capa_do_lote_respeita_janela():
    import time

    from deezer_dl.cli import _capa_do_lote

    class _ClienteLento:
        def baixar_capa(self, url):
            time.sleep(5)
            return b"tarde"

    inicio = time.monotonic()
    assert _capa_do_lote(_ClienteLento(), "https://x/c.jpg", Settings(), prazo_s=0.3) is None
    assert time.monotonic() - inicio < 2


def test_capa_do_lote_prazo_esgotado_nem_chama():
    # Devin PR #47: janela zero é prazo vencido, não espera livre.
    from deezer_dl.cli import _capa_do_lote

    chamadas = []

    class _Cliente:
        def baixar_capa(self, url):
            chamadas.append(url)
            return b"capa"

    assert _capa_do_lote(_Cliente(), "https://x/c.jpg", Settings(), prazo_s=0.0) is None
    assert chamadas == []


def test_capas_do_plano_cota_justa_por_album(monkeypatch):
    # Devin PR #63: playlist sequencial -- transferência Apple longa
    # do primeiro álbum não consome o saldo do segundo (que acabava
    # com a capa do primeiro embutida). Cota = saldo / rodadas.
    cotas = []

    def _buscar(settings, cliente, grupo, cancelar=None, prazo_s=None, **kw):
        cotas.append(prazo_s)
        return (b"capa:" + grupo[0].album_id.encode(), None, "Deezer")

    monkeypatch.setattr(capa_mod, "buscar_capas_album", _buscar)
    faixas = [
        Faixa(id="1", titulo="A", artista="X", album="Um", album_id="a1", capa_url="https://d/1.jpg"),
        Faixa(id="2", titulo="B", artista="Y", album="Dois", album_id="a2", capa_url="https://d/2.jpg"),
    ]
    capas = capa_mod.capas_do_plano(Settings(), object(), faixas, trabalhadores=1, prazo_s=2.0)
    assert len(capas) == 2
    assert cotas[0] <= 1.05  # metade do saldo, não o saldo inteiro
    assert cotas[1] >= 0.9  # segundo álbum mantém a sua janela
