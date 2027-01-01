"""Pipeline de letra igual qobuz/tidal: pré-busca junto do áudio,
motor único do lote, prazo total compatível e métricas do Arquivo.

Offline: cliente/motor falsos, sem rede.
"""

from __future__ import annotations

import asyncio
import os
import time

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, baixar_plano
from deezer_dl.letras import servico
from tests.unit.test_modos import MP3


def _faixas(total=2):
    return [
        Faixa(
            id=str(i), titulo=f"T{i}", artista="A", album="Al", album_id="9", numero=i, duracao_segundos=200
        )
        for i in range(1, total + 1)
    ]


def test_prefetch_sobreposto_e_motor_unico_no_sequencial(tmp_path, monkeypatch):
    """Sequencial 1 worker: pré-busca das faixas larga com o plano
    (junto do áudio), entrega usa a captura e o mesmo motor."""
    import importlib

    import deezer_dl.downloads.downloader as downloader

    # O conftest desliga a pré-busca por padrão; aqui ela é o objeto
    # do teste, então recarrega o serviço real (como os testes acima).
    importlib.reload(servico)

    ordem: list[str] = []
    motores_criados: list[object] = []
    motores_entrega: list[object] = []
    capturas_entrega: list[object] = []

    def criar_motor_fake(settings, cliente=None):
        motor = object()
        motores_criados.append(motor)
        return motor, None

    async def prebuscar_fake(
        settings, faixa, *, engine, etapa=None, tempo_maximo=None, abandonar=None, cliente=None, terminou=None
    ):
        ordem.append(f"prefetch:{faixa.id}")
        if terminou is not None:
            terminou.set()
        assert tempo_maximo and tempo_maximo <= servico.TEMPO_MAXIMO_LETRA_S
        return {"tipo": "entrega", "faixa": faixa.id}

    def letra_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        ordem.append(f"letra:{faixa.id}")
        motores_entrega.append(kw.get("engine"))
        capturas_entrega.append(kw.get("prefetch"))
        return "LRCLIB · sincronizada"

    monkeypatch.setattr(servico, "criar_motor", criar_motor_fake)
    monkeypatch.setattr(servico, "prebuscar_letra_async", prebuscar_fake)
    monkeypatch.setattr(downloader, "_completar_letra", letra_fake)

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            ordem.append(f"audio:{faixa.id}")
            time.sleep(0.05)
            return MP3

    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=_faixas(2), pasta=str(tmp_path / "album"))
    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano))

    assert all(not r.erro for r in resultados)
    assert len(motores_criados) == 1
    assert motores_entrega == [motores_criados[0]] * 2
    assert [c["faixa"] for c in capturas_entrega] == ["1", "2"]
    # Pré-busca da faixa 2 não espera o lote inteiro: larga junto do
    # áudio (antes da entrega da faixa 1 terminar o plano).
    assert ordem.index("prefetch:2") < ordem.index("letra:2")
    assert ordem.index("prefetch:1") < ordem.index("audio:2")


def test_total_budget_e_on_provider_so_se_nucleo_aceita(tmp_path):
    """Núcleo novo: prazo total; provedor nomeado pelo wrapper do
    motor (definir_etapa), sem on_provider duplicado; antigo: sem erro."""
    import importlib

    real = importlib.reload(servico)
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    from deezer_dl.tags import escrita

    faixa = _faixas(1)[0]
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    recebido: dict = {}
    etapas: list[str] = []

    class MotorNovo:
        def definir_etapa(self, etapa):
            self._etapa = etapa

        def fetch_and_inject(
            self, caminho_motor, artista, titulo, album, *, total_budget=None, on_provider=None, **kw
        ):
            recebido["total_budget"] = total_budget
            recebido["network_budget"] = kw.get("network_budget")
            assert on_provider is None  # wrapper nomeia, sem duplicar
            self._etapa("letra:buscando:LRCLIB:15")
            escrita.gravar_valores(caminho_motor, {"LYRICS": ["[00:01.00]verso"]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(
        Settings(), faixa, caminho, engine=MotorNovo(), etapa=etapas.append, tempo_maximo=20
    )
    assert resultado["success"] is True
    assert 19 < recebido["total_budget"] <= 20
    assert recebido["network_budget"] <= 15
    assert any(e.startswith("letra:buscando:LRCLIB:") for e in etapas)

    class MotorAntigo:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            assert "total_budget" not in kw and "on_provider" not in kw
            escrita.gravar_valores(caminho_motor, {"LYRICS": ["[00:01.00]verso"]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    caminho_antigo = str(tmp_path / "faixa-antiga.mp3")
    with open(caminho_antigo, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho_antigo, faixa, qualidade_real="MP3 128kbps")
    resultado2 = real.buscar_e_gravar(
        Settings(), faixa, caminho_antigo, engine=MotorAntigo(), tempo_maximo=20
    )
    assert resultado2["success"] is True


def test_timeout_nao_fecha_motor_compartilhado(tmp_path):
    """Teto vencido descarta o tardio sem fechar o motor do lote."""
    import importlib

    real = importlib.reload(servico)
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    from deezer_dl.tags import escrita

    faixa = _faixas(1)[0]
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    fechado: list[bool] = []

    class MotorLento:
        def fetch_and_inject(self, *args, **kw):
            time.sleep(2)
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            fechado.append(True)

    resultado = real.buscar_e_gravar(Settings(), faixa, caminho, engine=MotorLento(), tempo_maximo=0.2)
    assert resultado["success"] is False
    assert "tempo esgotado" in resultado["error"]
    assert fechado == []


def test_ramo_arquivo_com_metricas_reais(tmp_path):
    from deezer_dl.cli import _ramos_resultado, padrao

    settings = Settings(directory=str(tmp_path), lyrics=False, embed_art=False, save_cover_file=False)
    plano = PlanoLote(faixas=_faixas(1), pasta=str(tmp_path))
    resultado = ResultadoItem(
        faixa=_faixas(1)[0],
        caminho=os.path.join(str(tmp_path), "01. T1.flac"),
        qualidade_real="FLAC 16/44,1",
        tamanho_bytes=24_100_000,
        tempo_download_s=8.0,
    )
    ramos = dict(_ramos_resultado(padrao, settings, plano, resultado))
    # Ramo Arquivo idêntico ao qobuz: só métricas reais, sem nome do arquivo.
    assert ramos["Arquivo"] == "23,0 MB · 8,0 s · 2,9 MB/s"
    assert "Capa" not in ramos
    assert ramos["Qualidade"] == "FLAC 16/44,1"


def test_prefetch_expirada_nao_reabre_cascata(tmp_path):
    """Devin #31: prazo gasto na pré-busca não dobra na entrega."""
    import importlib
    import threading

    real = importlib.reload(servico)

    class MotorLento:
        def buscar_prefetch(self, **kw):
            time.sleep(1)
            return {"tipo": "entrega"}

        def fetch_and_inject(self, **kw):  # pragma: no cover
            raise AssertionError("cascata não pode reabrir")

    faixa = _faixas(1)[0]
    captura = asyncio.run(
        real.prebuscar_letra_async(Settings(), faixa, engine=MotorLento(), tempo_maximo=0.1)
    )
    assert captura == {"tipo": "expirada", "gasto_s": 0.1}
    # Abandono solta a espera na hora (áudio falhou).
    abandonar = threading.Event()
    abandonar.set()
    inicio = time.monotonic()
    captura2 = asyncio.run(
        real.prebuscar_letra_async(
            Settings(), faixa, engine=MotorLento(), tempo_maximo=5, abandonar=abandonar
        )
    )
    assert captura2 == {"tipo": "abandonada"}
    assert time.monotonic() - inicio < 0.5
    # Entrega expirada: sem cascata nova e sem rede nativa nova
    # (prazo total já gasto; só cache local valeria).
    caminho = tmp_path / "01. T1.mp3"
    caminho.write_bytes(MP3)

    class ClienteNativo:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            return "[00:01.00]linha", True

    resultado = real.completar_letra(
        Settings(),
        faixa,
        str(caminho),
        cliente=ClienteNativo(),
        engine=MotorLento(),
        prefetch=captura,
    )
    assert resultado["success"] is False
    assert resultado["letra_tempo_esgotado"] is True


def test_cancelamento_impede_letra_nativa(tmp_path):
    """Devin #31: Ctrl+C durante a nativa não grava depois."""
    import importlib
    import threading

    real = importlib.reload(servico)
    faixa = _faixas(1)[0]
    caminho = tmp_path / "01. T1.mp3"
    caminho.write_bytes(MP3)
    cancelar = threading.Event()
    cancelar.set()

    class ClienteNativo:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):  # pragma: no cover
            raise AssertionError("nativa não pode buscar após cancelar")

    resultado = real.completar_letra(
        Settings(),
        faixa,
        str(caminho),
        cliente=ClienteNativo(),
        prefetch={"tipo": "expirada", "gasto_s": 35.0},
        cancelar=cancelar,
    )
    assert resultado["success"] is False


def test_motor_captura_e_entrega_prefetch(tmp_path, monkeypatch):
    """Captura por thread + entrega sem rede (cobertura do motor)."""
    import importlib

    real = importlib.reload(servico)
    motor = object.__new__(real.MotorLetras)

    def fetch_fake(**kw):
        captura = motor._captura_local().atual
        from types import SimpleNamespace

        motor._entregar_letra(
            SimpleNamespace(text="[00:01.00]verso", source="LRCLIB", synchronized=True, estruturada=None),
            {"success": True, "source": "LRCLIB", "synchronized": True},
            None,
            "ident",
            "T1",
            [],
            ("prefetch.flac", True, False, False, False, []),
        )
        assert captura["tipo"] == "entrega"
        return {"success": True}

    motor.fetch_and_inject = fetch_fake  # type: ignore[method-assign]
    captura = motor.buscar_prefetch(file_path="prefetch.flac")
    assert captura["tipo"] == "entrega"

    entregas = []
    monkeypatch.setattr(
        real.LyricsEngine,
        "_entregar_letra",
        lambda self, cand, result, tw, ident, track, lim, destino: entregas.append(destino) or result,
    )
    resultado = motor.entregar_prefetch(
        captura, file_path=str(tmp_path / "01. T1.flac"), formato="lrc", local="embutida"
    )
    assert resultado["success"] is True
    assert entregas and entregas[0][0].endswith("01. T1.flac")

    # Sem letra: captura nomeia erro, entrega devolve sem gravar.
    def fetch_sem(**kw):
        motor._avisar_sem_letra({"success": False}, None, "ident", "sem fonte", [])
        return {"success": False}

    motor.fetch_and_inject = fetch_sem  # type: ignore[method-assign]
    captura_sem = motor.buscar_prefetch(file_path="prefetch.flac")
    assert captura_sem["tipo"] == "sem_letra"
    resultado_sem = motor.entregar_prefetch(captura_sem, file_path="x.flac")
    assert resultado_sem["success"] is False
    assert resultado_sem["error"] == "sem fonte"

    # Timeout direto do núcleo novo (sem ganchos) é preservado.
    motor.fetch_and_inject = lambda **kw: {  # type: ignore[method-assign]
        "success": False,
        "deadline_exceeded": True,
    }
    captura_timeout = motor.buscar_prefetch(file_path="prefetch.flac")
    assert captura_timeout["result"]["deadline_exceeded"] is True


def test_kwargs_prazo_e_motor_do_lote(monkeypatch):
    import importlib

    real = importlib.reload(servico)

    class MotorNovo:
        def fetch_and_inject(self, total_budget=None, on_provider=None):
            return {}

    # Provedor é nomeado pelo wrapper do MotorLetras (núcleo novo e
    # publicado): _kwargs_prazo só repassa o teto total, sem duplicar
    # o evento via on_provider.
    extras = real._kwargs_prazo(MotorNovo(), 35.0)
    assert extras == {"total_budget": 35.0}

    class MotorAntigo:
        def fetch_and_inject(self, network_budget=None):
            return {}

    assert real._kwargs_prazo(MotorAntigo(), 35.0) == {}
    motor, sessao = real.criar_motor(Settings())
    real.fechar_motor(motor, sessao)
    real.fechar_motor(None, None)


def test_deadline_exceeded_sem_letra_limita_nativa_a_reserva(tmp_path, monkeypatch):
    """Devin #31: cascata esgotada não dá 45s novos à nativa."""
    import importlib

    real = importlib.reload(servico)
    monkeypatch.setattr(real, "RESERVA_NATIVA_S", 0.2)
    faixa = _faixas(1)[0]
    caminho = tmp_path / "01. T1.mp3"
    caminho.write_bytes(MP3)

    class ClienteNativoLento:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            time.sleep(2)
            return "[00:01.00]linha", True

    inicio = time.monotonic()
    resultado = real.completar_letra(
        Settings(),
        faixa,
        str(caminho),
        cliente=ClienteNativoLento(),
        prefetch={
            "tipo": "sem_letra",
            "result": {"success": False, "deadline_exceeded": True},
        },
    )
    assert time.monotonic() - inicio < 1.0
    assert resultado["success"] is False


def test_ordem_cascata_igual_qobuz_tidal():
    """Fonte da casa primeiro, restante na ordem do núcleo."""
    import importlib

    real = importlib.reload(servico)
    assert real.PROVEDORES_DEEZER == (
        "deezer",
        "lrcred",
        "betterlyrics",
        "binilyrics",
        "musixmatch",
        "unison",
        "lyricsplus",
        "simpmusic",
        "lrclib",
        "kugou",
        "megalobiz",
    )
    # Ordem escrita não manda; apelidos dos irmãos = fonte da casa.
    assert real.normalizar_provedores_deezer("lrclib, qobuz, musixmatch") == (
        "deezer",
        "musixmatch",
        "lrclib",
    )
    assert real.normalizar_provedores_deezer("tidal") == ("deezer",)
    assert real.normalizar_provedores_deezer("") == ()
    try:
        real.normalizar_provedores_deezer("inexistente")
        raise AssertionError("devia recusar")
    except ValueError as exc:
        assert "deezer" in str(exc)
    motor = object.__new__(real.MotorLetras)
    assert motor.PROVIDERS[0] == "_provider_deezer"
    assert "_provider_qobuz" not in motor.PROVIDERS
    assert motor.PROVIDER_RANKS["_provider_deezer"] == 2
    assert motor.PROVIDER_LABELS["_provider_deezer"] == "Deezer"
    assert motor.TRANSLATION_SEEKERS[0] == "_provider_deezer"
    # Restrição do usuário filtra mantendo a ordem da cascata.
    motor.settings = real.opcoes(Settings(lyrics_providers="lrclib,deezer"))
    assert motor._provedores_ativos() == ("_provider_deezer", "_provider_lrclib")


def test_provedor_deezer_primeiro_sincronizada_e_cache():
    import importlib

    real = importlib.reload(servico)
    motor = object.__new__(real.MotorLetras)
    chamadas = []

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            chamadas.append(faixa_id)
            return "[00:01.00]linha", True

    motor.definir_nativa(Cliente(), "42")
    candidata = motor._provider_deezer(None)
    assert candidata.source == "Deezer" and candidata.synchronized is True
    assert motor._provider_deezer(None) is not None
    assert chamadas == ["42"]  # cache: uma chamada por faixa no lote
    assert motor.nativa_em_cache("42") == ("[00:01.00]linha", True)

    class ClientePlano:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            return "linha plana", False

    motor.definir_nativa(ClientePlano(), "43")
    assert motor._provider_deezer(None) is None  # plana só na reserva
    motor.definir_nativa(None, "44")
    assert motor._provider_deezer(None) is None  # sem login: cascata segue


def test_orcamento_e_ranks_iguais_irmaos():
    import importlib

    real = importlib.reload(servico)
    # Orçamento nomeado: 15s/fonte dentro de 45s total/faixa.
    assert real.LYRICS_NETWORK_BUDGET == 15.0
    assert real.TEMPO_MAXIMO_LETRA_S == 45.0
    motor = object.__new__(real.MotorLetras)
    ranks = motor.PROVIDER_RANKS
    assert ranks["_provider_deezer"] == 2
    for nome in ("lrcred", "betterlyrics", "binilyrics", "lyricsplus", "simpmusic", "unison"):
        assert ranks[f"_provider_{nome}"] == 3, nome
    assert ranks["_provider_musixmatch"] == 4
    for nome in ("lrclib", "kugou", "megalobiz"):
        assert ranks[f"_provider_{nome}"] == 5, nome
    # Nativa busca tradução (reserva) e traduz: GraphQL traz
    # lineTranslated humana (provedor primeiro, Google último).
    assert "_provider_deezer" in motor.TRANSLATION_SEEKERS
    assert "_provider_deezer" in motor.TRANSLATING_PROVIDERS
    assert Settings().only_synced_lyrics is True


def test_origem_desconhecida_nao_e_rank_inferior():
    # Fonte ausente/vazia também não é nível inferior: sem rank.
    assert servico.nivel_letra("", False) is None
    assert servico.nivel_letra(None, True, "humana") is None
    assert servico.nivel_letra("  ", False) is None
    assert servico.nivel_letra("Manual", False) is None
    assert servico.nivel_origem_registrada("Manual · sincronizada (lrc/embutida)", "lrc", "embutida") is None
    assert servico.nivel_letra("Deezer", False) == 6
    assert servico.nivel_letra("KuGou", False) == 7
    assert servico.nivel_letra("Megalobiz", False) == 7


def test_letra_sincronizada_sem_origem_nao_e_trocada(tmp_path):
    import importlib

    real = importlib.reload(servico)
    caminho = str(tmp_path / "faixa.mp3")
    with open(caminho, "wb") as handle:
        handle.write(MP3)
    faixa = _faixas(1)[0]
    from deezer_dl.tags import escrita

    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    escrita.gravar_valores(caminho, {"LYRICS": ["[00:01.00] manual"]})

    chamadas: list[str] = []

    class Motor:
        def fetch_and_inject(self, path, *_args, **_kwargs):
            chamadas.append(path)
            escrita.gravar_valores(path, {"LYRICS": ["[00:02.00] candidata"]})
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            pass

    settings = Settings()
    settings.lyrics = True
    settings.lyrics_format = "lrc"
    settings.lyrics_location = "embutida"
    resultado = real.buscar_e_gravar(settings, faixa, caminho, engine=Motor(), tempo_maximo=20)
    assert chamadas, resultado
    assert resultado["success"] is False
    assert resultado.get("origem_desconhecida") is True, resultado
    from deezer_dl.biblioteca.local import letra_embutida

    assert letra_embutida(caminho) == "[00:01.00] manual"


def test_aliases_antigos_de_provedores():
    import importlib

    real = importlib.reload(servico)
    assert real.normalizar_provedores_deezer("all") == ()
    assert real.normalizar_provedores_deezer("todos") == ()
    assert real.normalizar_provedores_deezer("mxm") == ("musixmatch",)
    assert real.normalizar_provedores_deezer("lrc.red,better-lyrics") == (
        "lrcred",
        "betterlyrics",
    )


def test_heartbreaker_provedor_pendurado_nao_trava_album(tmp_path, monkeypatch):
    """Regressão "terminal trava baixar Heartbreaker": provedor de
    letra pendurado na faixa 1 segurava o semáforo de pré-busca para
    sempre; a pré-busca da faixa 2 nunca largava e a entrega dela
    esperava a captura sem etapa/motivo. Com teto+folga, a vaga
    solta, as seguintes pré-buscam e o álbum fecha."""
    import importlib

    import deezer_dl.downloads.downloader as downloader

    # O conftest desliga a pré-busca por padrão; aqui ela é o objeto
    # do teste, então recarrega o serviço real (como os testes acima).
    importlib.reload(servico)

    ordem: list[str] = []
    entregas: list[tuple[str, object]] = []

    class MotorPendurado:
        def buscar_prefetch(self, **kw):
            ordem.append(f"prefetch:{kw.get('track')}")
            if kw.get("track") == "Heartbreaker":
                time.sleep(3)  # provedor pendurado além do teto
            return {"tipo": "entrega", "titulo": kw.get("track")}

        def fetch_and_inject(self, *args, **kw):
            return {"success": False}

        def close(self):
            pass

    def letra_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        entregas.append((faixa.titulo, kw.get("prefetch")))
        return "LRCLIB · sincronizada"

    monkeypatch.setattr(servico, "TEMPO_MAXIMO_LETRA_S", 0.3)
    monkeypatch.setattr(downloader, "FOLGA_CONSULTA_PREFETCH_S", 0.2)
    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (MotorPendurado(), None))
    monkeypatch.setattr(downloader, "_completar_letra", letra_fake)

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            time.sleep(0.02)
            return MP3

    faixas = [
        Faixa(
            id=str(i),
            titulo=titulo,
            artista="Artista",
            album="Heartbreaker",
            album_id="9",
            numero=i,
            duracao_segundos=200,
        )
        for i, titulo in enumerate(["Heartbreaker", "Segunda", "Terceira"], 1)
    ]
    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path / "album"))
    inicio = time.monotonic()
    resultados = asyncio.run(asyncio.wait_for(baixar_plano(settings, ClienteFake(), plano), timeout=10))
    decorrido = time.monotonic() - inicio

    assert all(not r.erro for r in resultados)
    # Teto da letra (0,3s) + folga da vaga (0,2s) por faixa, nunca os
    # 60s de espera da captura nem o provedor pendurado (3s+).
    assert decorrido < 2.5
    assert ordem == ["prefetch:Heartbreaker", "prefetch:Segunda", "prefetch:Terceira"]
    assert [titulo for titulo, _captura in entregas] == ["Heartbreaker", "Segunda", "Terceira"]
    assert entregas[0][1] == {"tipo": "expirada", "gasto_s": 0.3}


def test_prebuscar_teto_zero_solta_quem_espera_consulta():
    """Teto zero devolve None mas marca a consulta terminada: quem
    espera o evento não fica sem teto de parede."""
    import importlib
    import threading

    importlib.reload(servico)  # conftest desliga a pré-busca
    terminou = threading.Event()

    class MotorComPrefetch:
        def buscar_prefetch(self, **kw):  # pragma: no cover
            raise AssertionError("teto zero não consulta")

    captura = asyncio.run(
        servico.prebuscar_letra_async(
            Settings(),
            _faixas(1)[0],
            engine=MotorComPrefetch(),
            tempo_maximo=0,
            terminou=terminou,
        )
    )
    assert captura is None
    assert terminou.is_set()


def test_heartbreaker_orfas_de_letra_tem_teto(tmp_path, monkeypatch):
    """Soltar a vaga não acumula thread pendurada por faixa: no
    teto de órfãs, a pré-busca nem abre (captura expirada encerra
    a letra sem fallback) e o áudio do lote inteiro fecha."""
    import importlib

    import deezer_dl.downloads.downloader as downloader

    importlib.reload(servico)  # conftest desliga a pré-busca
    ordem: list[str] = []
    entregas: list[tuple[str, object]] = []

    class MotorSemprePendurado:
        def buscar_prefetch(self, **kw):
            ordem.append(kw.get("track"))
            time.sleep(3)
            return {"tipo": "entrega"}

        def fetch_and_inject(self, *args, **kw):
            return {"success": False}

        def close(self):
            pass

    def letra_fake(settings, cliente, faixa, destino, qualidade, capa, origem, af, aa, etapa, **kw):
        entregas.append((faixa.titulo, kw.get("prefetch")))
        return ""

    monkeypatch.setattr(servico, "TEMPO_MAXIMO_LETRA_S", 0.2)
    monkeypatch.setattr(downloader, "FOLGA_CONSULTA_PREFETCH_S", 0.1)
    monkeypatch.setattr(downloader, "LIMITE_CONSULTAS_LETRA_ORFAS", 2)
    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (MotorSemprePendurado(), None))
    monkeypatch.setattr(downloader, "_completar_letra", letra_fake)

    class ClienteFake:
        tem_arl = False

        def baixar_preview(self, faixa):
            time.sleep(0.01)
            return MP3

    faixas = [
        Faixa(
            id=str(i),
            titulo=f"Heartbreaker {i}",
            artista="Artista",
            album="Heartbreaker",
            album_id="9",
            numero=i,
            duracao_segundos=200,
        )
        for i in range(1, 7)
    ]
    settings = Settings(directory=str(tmp_path), preview=True, max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path / "album"))
    inicio = time.monotonic()
    resultados = asyncio.run(asyncio.wait_for(baixar_plano(settings, ClienteFake(), plano), timeout=10))
    assert time.monotonic() - inicio < 2.5
    assert all(not r.erro for r in resultados)
    # Só as 2 consultas do teto abriram; as demais nem tentaram.
    assert ordem == ["Heartbreaker 1", "Heartbreaker 2"]
    assert len(entregas) == 6
    assert all(captura and captura.get("tipo") == "expirada" for _t, captura in entregas)


def test_prefetch_cancelada_na_fila_libera_espera_e_nao_consulta():
    """Teto de fios ocupado: abandono na fila não deixa ``terminou`` preso."""
    import importlib
    import threading

    from deezer_dl.nucleo import executores

    real = importlib.reload(servico)
    liberar = threading.Event()
    terminou = threading.Event()
    abandonar = threading.Event()

    class Motor:
        def buscar_prefetch(self, **kw):  # pragma: no cover
            raise AssertionError("abandonada na fila não consulta")

        def fetch_and_inject(self, **kw):  # pragma: no cover
            raise AssertionError

    async def cenario():
        ocupados = [
            executores.submeter("letras", liberar.wait, 5) for _ in range(executores.tetos()["letras"])
        ]
        try:
            tarefa = asyncio.ensure_future(
                real.prebuscar_letra_async(
                    Settings(), _faixas(1)[0], engine=Motor(), abandonar=abandonar, terminou=terminou
                )
            )
            await asyncio.sleep(0.1)
            assert not tarefa.done()  # fila não gasta o prazo da faixa
            abandonar.set()
            return await asyncio.wait_for(tarefa, 2)
        finally:
            liberar.set()
            for futuro in ocupados:
                futuro.result(timeout=5)

    assert asyncio.run(cenario()) == {"tipo": "abandonada"}
    assert terminou.is_set()


def test_prefetch_consulta_no_pool_letras_sem_fio_extra_e_sem_etapa_residual():
    """Orquestra no laço; só a consulta bloqueante ocupa o pool."""
    import importlib
    import threading

    real = importlib.reload(servico)
    fios: list[str] = []
    etapas: list[object] = []

    class Motor:
        def definir_etapa(self, etapa):
            etapas.append(etapa)

        def buscar_prefetch(self, **kw):
            fios.append(threading.current_thread().name)
            return {"tipo": "entrega"}

        def fetch_and_inject(self, **kw):  # pragma: no cover
            raise AssertionError

    captura = asyncio.run(real.prebuscar_letra_async(Settings(), _faixas(1)[0], engine=Motor()))
    assert captura == {"tipo": "entrega"}
    assert fios[0].startswith("dzdl-letras-")
    assert etapas[-1] is None
