"""Prioridade da letra traduzida (decisão Eduardo 2026-12-28).

Deezer sincronizada com tradução humana primeiro, depois provedor
externo sincronizado com tradução humana, depois Deezer
sincronizada sem tradução, depois os outros sincronizados sem
tradução; Google só por último, sem humana.
Original+tradução no mesmo timestamp/campo LYRICS, COMMENT slot
07 com fonte/tradução, ISRC/UPC na identidade, só sincronizadas,
``--force`` sobrescreve com nível igual/melhor e nunca rebaixa a
existente se o provedor não achar válida. Offline, sem rede.
"""

from __future__ import annotations

import importlib

import httpx
import pytest
from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import letra_embutida
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

DEEZER_BILINGUE = (
    "[00:01.00]Hello deezer\n[00:01.00]Olá deezer\n[00:03.00]World deezer\n[00:03.00]Mundo deezer"
)
LRCRED_BILINGUE = (
    "[00:01.00]Hello lrcred\n[00:01.00]Olá lrcred\n[00:03.00]World lrcred\n[00:03.00]Mundo lrcred"
)
SYNC_SEM = "[00:01.00]Hello sem traducao\n[00:03.00]World sem traducao"


def _faixa() -> Faixa:
    return Faixa(
        id="42",
        titulo="Música",
        artista="Artista",
        album="Álbum",
        album_id="9",
        numero=3,
        duracao_segundos=200,
        isrc="BRXXX2600001",
        upc="123456789012",
    )


def _arquivo(tmp_path, *, letra: str = "", letra_origem: str = "") -> str:
    caminho = str(tmp_path / "03. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        _faixa(),
        qualidade_real="MP3 128kbps",
        letra=letra,
        letra_origem=letra_origem,
    )
    return caminho


def test_adapter_letras_temporarias_mp3_limpa_e_restaura(tmp_path):
    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    texto_ttml = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000">linha antiga</p></div></body></tt>'
    )
    original = _arquivo(
        tmp_path,
        letra=SYNC_SEM,
        letra_origem="LRCLIB · sincronizada · lrc/embutida",
    )
    escrita.gravar_valores(
        original,
        {
            "LYRICS_SOURCE": ["LRCLIB"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
            "LYRICS_TTML": [texto_ttml],
        },
    )
    pasta_temp = tmp_path / "temporario"
    pasta_temp.mkdir()
    temporario = _arquivo(pasta_temp)

    real._limpar_letras_embutidas_temporarias(original, limpar_lrc=False, limpar_ttml=False)
    assert letra_embutida(original) == SYNC_SEM
    real._limpar_letras_embutidas_temporarias(temporario, limpar_lrc=True, limpar_ttml=True)
    assert letra_embutida(temporario) == ""
    assert not _tags(temporario).get("lyrics_ttml")

    real._restaurar_letras_embutidas_temporarias(
        original, temporario, restaurar_lrc=True, restaurar_ttml=True
    )
    tags = _tags(temporario)
    assert letra_embutida(temporario) == SYNC_SEM
    assert tags["lyrics_ttml"] == [texto_ttml]
    assert tags["lyrics_source"] == ["LRCLIB"]
    assert tags["lyrics_bilingual"] == ["1"]
    assert tags["lyrics_lang"] == ["en+pt"]


def test_limpeza_mp3_preserva_letra_plana_de_outro_app(tmp_path):
    from mutagen.id3 import ID3, USLT

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path, letra=SYNC_SEM)
    id3 = ID3(caminho)
    id3.add(USLT(encoding=3, lang="eng", desc="UNSYNCEDLYRICS", text="plain lyrics"))
    id3.add(USLT(encoding=3, lang="fra", desc="UNSYNCEDLYRICS", text="paroles"))
    id3.save(caminho)

    assert letra_embutida(caminho) == SYNC_SEM
    real._corrigir_lang_uslt(caminho, "pt", False)
    quadros = ID3(caminho).getall("USLT")
    assert next(q.lang for q in quadros if q.desc != "UNSYNCEDLYRICS") == "por"
    assert {q.lang for q in quadros if q.desc == "UNSYNCEDLYRICS"} == {"eng", "fra"}

    real._limpar_letras_embutidas_temporarias(caminho, limpar_lrc=True, limpar_ttml=False)
    quadros = ID3(caminho).getall("USLT")
    assert {(q.desc, str(q.text)) for q in quadros} == {
        ("UNSYNCEDLYRICS", "plain lyrics"),
        ("UNSYNCEDLYRICS", "paroles"),
    }

    escrita.gravar_valores(caminho, {"LYRICS": ["[00:02.00]nova sincronizada"]})
    quadros = ID3(caminho).getall("USLT")
    assert {(q.desc, str(q.text)) for q in quadros} == {
        ("UNSYNCEDLYRICS", "plain lyrics"),
        ("UNSYNCEDLYRICS", "paroles"),
        ("", "[00:02.00]nova sincronizada"),
    }
    assert letra_embutida(caminho) == "[00:02.00]nova sincronizada"


def test_adapter_letras_temporarias_outros_formatos_e_falha(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import mutagen

    real = importlib.reload(servico)

    class AudioFake:
        def __init__(self, tags):
            self.tags = tags
            self.salvo = False

        def save(self):
            self.salvo = True

    real._limpar_letras_embutidas_temporarias(
        str(tmp_path / "nao-suportado.wav"), limpar_lrc=True, limpar_ttml=False
    )

    # M4A remove os átomos específicos sem tocar metadados não relacionados.
    tags_mp4 = {
        "\xa9lyr": ["letra"],
        "----:com.apple.iTunes:LYRICS_SOURCE": ["Deezer"],
        "----:com.apple.iTunes:LYRICS_TTML": ["<tt/>"],
        "----:com.apple.iTunes:COMMENT": ["nota"],
    }
    audio_mp4 = AudioFake(tags_mp4)
    monkeypatch.setattr(mutagen, "File", lambda *_a, **_kw: audio_mp4)
    real._limpar_letras_embutidas_temporarias(str(tmp_path / "faixa.m4a"), limpar_lrc=True, limpar_ttml=True)
    assert tags_mp4 == {"----:com.apple.iTunes:COMMENT": ["nota"]}
    assert audio_mp4.salvo

    # FLAC/Vorbis usa chaves textuais e as limpa com a mesma seleção.
    tags_flac = {
        "LYRICS": ["letra"],
        "LYRICS_SOURCE": ["Deezer"],
        "LYRICS_TTML": ["<tt/>"],
        "COMMENT": ["nota"],
    }
    audio_flac = AudioFake(tags_flac)
    monkeypatch.setattr(mutagen, "File", lambda *_a, **_kw: audio_flac)
    real._limpar_letras_embutidas_temporarias(str(tmp_path / "faixa.flac"), limpar_lrc=True, limpar_ttml=True)
    assert tags_flac == {"COMMENT": ["nota"]}
    assert audio_flac.salvo

    # Arquivo vazio/sem tags é ignorado; falha de leitura aborta com segurança.
    monkeypatch.setattr(mutagen, "File", lambda *_a, **_kw: SimpleNamespace(tags=None))
    real._limpar_letras_embutidas_temporarias(str(tmp_path / "vazia.mp3"), limpar_lrc=True, limpar_ttml=False)

    def arquivo_ilegivel(*_args, **_kwargs):
        raise OSError("arquivo ilegível")

    monkeypatch.setattr(mutagen, "File", arquivo_ilegivel)
    with pytest.raises(RuntimeError, match="cópia temporária"):
        real._limpar_letras_embutidas_temporarias(
            str(tmp_path / "ruim.mp3"), limpar_lrc=True, limpar_ttml=False
        )


def _candidata(texto: str, fonte: str, *, bilingue: bool = False, tipo: str = ""):
    return LyricsCandidate(
        texto,
        fonte,
        True,
        language="en+pt" if bilingue else "en",
        bilingual=bilingue,
        translation_kind=tipo,
    )


class _ClienteNativo:
    pode_buscar_letra = True

    def __init__(self, texto: str, bilingue: bool):
        self.texto = texto
        self.bilingue = bilingue

    def buscar_letra_detalhada(self, faixa_id):
        return self.texto, True, self.bilingue, ()

    def buscar_letra(self, faixa_id):
        return self.texto, True


def _motor(real, settings, provedores: dict):
    motor = real.MotorLetras(settings=real.opcoes(settings), session=httpx.Client())
    for nome, candidata in provedores.items():
        setattr(motor, f"_provider_{nome}", lambda query, c=candidata: c)
    return motor


def test_matriz_acao_da_candidata():
    real = importlib.reload(servico)
    motor = object.__new__(real.MotorLetras)
    motor.settings = real.opcoes(Settings())
    deezer_humana = _candidata(DEEZER_BILINGUE, "Deezer", bilingue=True, tipo="humana")
    lrcred_humana = _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")
    sem = _candidata(SYNC_SEM, "LrcRed")
    automatica = _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="automatica")
    # Deezer traduzido primeiro: entrega na hora, sem externo.
    assert motor._acao_da_candidata(deezer_humana, "_provider_deezer", True, False) == "entregar"
    # Deezer sincronizada sem tradução: reserva p/ externo humano,
    # mas vence os outros sincronizados sem tradução.
    deezer_sem = _candidata(SYNC_SEM, "Deezer")
    assert motor._acao_da_candidata(deezer_sem, "_provider_deezer", True, False) == "reserva"
    # Provedor humano vence a reserva sem tradução.
    assert motor._acao_da_candidata(lrcred_humana, "_provider_lrcred", True, True) == "entregar"
    assert motor._acao_da_candidata(lrcred_humana, "_provider_lrcred", True, False) == "entregar"
    # Sem tradução/automática não derruba reserva traduzida.
    assert motor._acao_da_candidata(sem, "_provider_lrcred", True, True) == "seguir"
    assert motor._acao_da_candidata(automatica, "_provider_lrcred", True, True) == "seguir"
    # Sincronizada sem tradução de quem traduz: reserva p/ humana.
    assert motor._acao_da_candidata(sem, "_provider_lrcred", True, False) == "reserva"
    # Sem tradução querida nem automática: config manda, nativa entrega.
    motor.settings = real.opcoes(Settings(lyrics_translation_lang="", lyrics_auto_translation=False))
    assert motor._acao_da_candidata(deezer_humana, "_provider_deezer", False, False) == "entregar"
    # Candidata vazia/ausente nunca entrega nem vira reserva.
    assert motor._acao_da_candidata(None, "_provider_lrcred", True, False) == "seguir"
    assert motor._acao_da_candidata(_candidata("", "LrcRed"), "_provider_lrcred", True, False) == "seguir"


def test_niveis_e_origem_registrada():
    real = importlib.reload(servico)
    assert real.nivel_letra("Deezer", True, "humana") == 1
    assert real.nivel_letra("LrcRed", True, "humana") == 2
    assert real.nivel_letra("Deezer", True, "automatica") == 3
    assert real.nivel_letra("LrcRed", True, "automatica") == 4
    assert real.nivel_letra("Deezer", False, "") == 5
    assert real.nivel_letra("LrcRed", False, "") == 6
    origem = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    assert real.nivel_origem_registrada(origem, "lrc", "embutida") == (2, "LrcRed", True)
    # Outra combinação não cria barreira p/ esta saída.
    assert real.nivel_origem_registrada(origem, "ttml", "arquivo") is None
    # Sem sincronia não cria barreira contra sincronizada nova.
    assert (
        real.nivel_origem_registrada("Deezer · sem sincronização · lrc/embutida", "lrc", "embutida") is None
    )
    assert real.nivel_origem_registrada("", "lrc", "embutida") is None
    assert real.nivel_origem_registrada("manual", "lrc", "embutida") is None
    # Ida e volta da automática: núcleo devolve "automatica" sem
    # acento; COMMENT grava "automática" e a releitura é nível 4
    # nas duas grafias (automática nunca bloqueia humana Deezer).
    origem_auto = real.origem_letra(
        {
            "success": True,
            "source": "LrcRed",
            "synchronized": True,
            "language": "en+pt",
            "bilingual": True,
            "translation_kind": "automatica",
            "lyrics_format": "lrc",
            "lyrics_location": "embutida",
        }
    )
    assert "tradução automática" in origem_auto
    assert real.nivel_origem_registrada(origem_auto, "lrc", "embutida") == (4, "LrcRed", True)
    assert real.nivel_origem_registrada(
        origem_auto.replace("automática", "automatica"), "lrc", "embutida"
    ) == (4, "LrcRed", True)


def test_deezer_traduzido_vence_lrcred_sem_consultar_e_sem_google(tmp_path, monkeypatch):
    real = importlib.reload(servico)
    chamadas_google = []
    monkeypatch.setattr(
        LyricsEngine,
        "_com_traducao_automatica",
        lambda self, c, b=None: chamadas_google.append(c) or c,
    )
    settings = Settings(lyrics_providers="deezer,lrcred,betterlyrics")
    consultas = []

    def lrcred(query):
        consultas.append((query.isrc, query.upc))
        return _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")

    motor = real.MotorLetras(settings=real.opcoes(settings), session=httpx.Client())
    motor._provider_lrcred = lrcred
    motor._provider_betterlyrics = lambda query: None
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    # Deezer traduzido primeiro: entrega na hora, LrcRed nem é
    # consultado (ISRC/UPC da cascata externa ficam p/ quando a
    # nativa não traduz; ver integração com todos os provedores).
    assert resultado["success"] and resultado["source"] == "Deezer"
    assert resultado["bilingual"] and resultado["translation_kind"] == "humana"
    assert letra_embutida(caminho) == DEEZER_BILINGUE  # mesmo timestamp/campo
    assert consultas == []
    assert chamadas_google == []  # humana vence: Google nem entra
    # Slot 07: fonte + tradução humana no mesmo campo.
    assert resultado["origem_mesclada"].startswith("Deezer · sincronizada")
    assert "tradução humana no mesmo campo LYRICS, timestamps iguais" in resultado["origem_mesclada"]


def test_deezer_traduzido_vence_sync_sem_e_google(tmp_path, monkeypatch):
    real = importlib.reload(servico)
    chamadas_google = []
    monkeypatch.setattr(
        LyricsEngine,
        "_com_traducao_automatica",
        lambda self, c, b=None: chamadas_google.append(c) or c,
    )
    settings = Settings(lyrics_providers="deezer,lrcred,betterlyrics")
    motor = _motor(
        real,
        settings,
        {
            "lrcred": _candidata(SYNC_SEM, "LrcRed"),
            "betterlyrics": _candidata(SYNC_SEM, "BetterLyrics"),
        },
    )
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    # Deezer traduzido entrega na hora; externo sem tradução nem entra.
    assert resultado["success"] and resultado["source"] == "Deezer"
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert chamadas_google == []


def test_google_so_ultimo_sem_humana(tmp_path, monkeypatch):
    real = importlib.reload(servico)
    chamadas_google = []

    def google_fake(self, candidata, budget=None):
        chamadas_google.append(candidata.source)
        return _candidata(
            "[00:01.00]Hello deezer\n[00:01.00]Olá google",
            candidata.source,
            bilingue=True,
            tipo="automatica",
        )

    monkeypatch.setattr(LyricsEngine, "_com_traducao_automatica", google_fake)
    settings = Settings(lyrics_providers="deezer,lrcred")
    motor = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    # Nenhuma humana: Google traduz a vencedora sincronizada, 1 vez.
    assert chamadas_google == ["Deezer"]
    assert resultado["success"] and resultado["translation_kind"] == "automatica"


def test_force_deezer_traduzido_vence_lrcred_existente(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem_deezer = (
        "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=DEEZER_BILINGUE, letra_origem=origem_deezer)
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert resultado["alterada"] and resultado["source"] == "Deezer"
    assert letra_embutida(caminho) == DEEZER_BILINGUE

    # Idempotente sem --force: completa não rebusca nem rebaixa.
    class MotorExplode:
        def fetch_and_inject(self, *a, **k):  # pragma: no cover
            raise AssertionError("não devia buscar")

    resultado = real.completar_letra(settings, _faixa(), caminho, engine=MotorExplode())
    assert resultado["ja_completa"] and not resultado["alterada"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE

    # --force: Deezer traduzido troca a LrcRed humana existente
    # (Deezer primeiro), mesmo sem LrcRed válido na cascata.
    origem_lrcred = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho2 = _arquivo(tmp_path, letra=LRCRED_BILINGUE, letra_origem=origem_lrcred)
    motor2 = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho2,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor2,
        force=True,
    )
    assert resultado["alterada"] and resultado["source"] == "Deezer"
    assert letra_embutida(caminho2) == DEEZER_BILINGUE
    assert resultado["origem_mesclada"].startswith("Deezer · sincronizada")


def test_force_fallback_nativo_sem_traducao_nao_rebaixa(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem_lrcred = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=LRCRED_BILINGUE, letra_origem=origem_lrcred)
    motor = _motor(real, settings, {"lrcred": None})
    # Cascata só acha nativa sem tradução e o fallback idem: preserva.
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    assert resultado["preservada_sem_rebaixar"] and not resultado["alterada"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE


def test_force_preserva_traducao_com_origem_apenas_nas_tags(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    caminho = _arquivo(tmp_path, letra=LRCRED_BILINGUE)
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["LrcRed"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
            "LYRICS_TTML": ['<tt><body><div><p begin="00:00:01.000">letra</p></div></body></tt>'],
        },
    )
    assert escrita.origem_do_comentario(caminho, "letra") == ""
    origem_tags = real.origem_letra_registrada(caminho)
    assert "LrcRed · sincronizada · tradução humana · lrc/embutida" in origem_tags
    assert "LrcRed · sincronizada · tradução humana · ttml/embutida" in origem_tags

    motor = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=motor,
        force=True,
    )
    assert resultado["preservada_sem_rebaixar"] and not resultado["alterada"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE

    sem_letra = tmp_path / "sem-letra"
    sem_letra.mkdir()
    caminho_sem_letra = _arquivo(sem_letra)
    escrita.gravar_valores(
        caminho_sem_letra,
        {"LYRICS_SOURCE": ["LrcRed"], "LYRICS_BILINGUAL": ["1"]},
    )
    assert real.origem_letra_registrada(caminho_sem_letra) == ""


def _arquivo_flac(tmp_path, *, letra: str = "") -> str:
    from tests.unit.test_hires import _flac

    caminho = str(tmp_path / "03. Música.flac")
    with open(caminho, "wb") as fh:
        fh.write(_flac(16, 44100))
    escrita.gravar(caminho, _faixa(), qualidade_real="FLAC 16/44.1", letra=letra)
    return caminho


def _arquivo_m4a(tmp_path, *, letra: str = "", letra_origem: str = "") -> str:
    import struct

    def box(tipo, payload):
        return struct.pack(">I", 8 + len(payload)) + tipo + payload

    caminho = str(tmp_path / "03. Música.m4a")
    with open(caminho, "wb") as fh:
        fh.write(box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b""))
    escrita.gravar(
        caminho,
        _faixa(),
        qualidade_real="AAC 256kbps",
        letra=letra,
        letra_origem=letra_origem,
    )
    return caminho


def test_force_flac_preserva_traducao_humana_so_nas_tags(tmp_path):
    """FLAC bilíngue só nas tags + ``--force`` monolíngue: fica.

    Sem origem no COMMENT, a captura das tags originais antes de
    limpar a cópia é a barreira (devin PR #71); escolha explícita
    de provedor continua sendo ordem do usuário e sobrescreve.
    """
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    caminho = _arquivo_flac(tmp_path, letra=LRCRED_BILINGUE)
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["BetterLyrics"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    assert escrita.origem_do_comentario(caminho, "letra") == ""
    assert real.nivel_origem_registrada(real.origem_letra_registrada(caminho), "lrc", "embutida") == (
        2,
        "BetterLyrics",
        True,
    )
    motor = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=motor,
        force=True,
    )
    assert resultado["preservada_sem_rebaixar"] and not resultado["alterada"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE

    # ``--provedor lrcred`` explícito: a fonte escolhida sobrescreve
    # mesmo a tradução humana identificada só nas tags.
    pasta_explicita = tmp_path / "explicito"
    pasta_explicita.mkdir()
    caminho_explicito = _arquivo_flac(pasta_explicita, letra=LRCRED_BILINGUE)
    escrita.gravar_valores(
        caminho_explicito,
        {"LYRICS_SOURCE": ["BetterLyrics"], "LYRICS_BILINGUAL": ["1"]},
    )
    settings_explicito = Settings(lyrics_providers="lrcred")
    motor_explicito = _motor(real, settings_explicito, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado_explicito = real.completar_letra(
        settings_explicito,
        _faixa(),
        caminho_explicito,
        cliente=_ClienteNativo("", False),
        engine=motor_explicito,
        force=True,
    )
    assert resultado_explicito["alterada"] and resultado_explicito["source"] == "LrcRed"
    assert letra_embutida(caminho_explicito) == SYNC_SEM


def test_mp3_letra_plana_pequena_nao_bloqueia_sincronizada(tmp_path):
    """UNSYNCEDLYRICS pequeno lido primeiro não descarta o LRC novo.

    A leitura prioriza o USLT principal e só usa o plano sem
    principal: a sincronizada publica e o plano de outro app fica
    preservado (devin PR #71).
    """
    from mutagen.id3 import ID3, USLT

    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    caminho = _arquivo(tmp_path)
    id3 = ID3(caminho)
    id3.add(USLT(encoding=3, lang="por", desc="UNSYNCEDLYRICS", text="letra plana"))
    id3.save(caminho)
    assert letra_embutida(caminho) == "letra plana"  # sem principal, vale o plano

    motor = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=motor,
    )
    assert resultado["success"] and resultado["synchronized"] and resultado["alterada"]
    assert letra_embutida(caminho) == SYNC_SEM  # principal sincronizado vence a leitura
    quadros = {(q.desc, str(q.text)) for q in ID3(caminho).getall("USLT")}
    assert ("UNSYNCEDLYRICS", "letra plana") in quadros  # plano preservado
    # Marcador monolíngue do formato entregue fica nas tags.
    assert _tags(caminho)["lyrics_translation_kind_lrc"] == ["nenhuma"]


def test_m4a_lrc_automatico_nao_eleva_ttml_monolingue(tmp_path):
    """M4A: LRC automático bilíngue + TTML sem tradução.

    Sem origem do TTML no COMMENT, o bilinguismo global do LRC não
    eleva o TTML a tradução humana: ``lyrics --force`` do TTML
    aceita a candidata automática e o LRC fica intacto; o COMMENT
    gerenciado do M4A é lido pelo átomo nativo ``©cmt``.
    """
    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    ttml_mono = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000">Hello deezer</p>'
        '<p begin="00:00:03.000">World deezer</p></div></body></tt>'
    )
    ttml_bilingue = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:ttm="http://www.w3.org/ns/ttml#metadata"><head><metadata>'
        '<ttm:translation type="subtitle" xml:lang="pt" automaticallyCreated="true">'
        '<text for="L1">Olá deezer</text></ttm:translation></metadata></head>'
        '<body><div><p begin="00:00:01.000">Hello deezer</p></div></body></tt>'
    )
    caminho = _arquivo_m4a(tmp_path, letra=DEEZER_BILINGUE)
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["Deezer"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
            "LYRICS_TRANSLATION_KIND_LRC": ["automatica"],
            "LYRICS_TTML": [ttml_mono],
        },
    )
    assert escrita.origem_do_comentario(caminho, "letra") == ""
    origem = real.origem_letra_registrada(caminho)
    assert real.nivel_origem_registrada(origem, "lrc", "embutida") == (3, "Deezer", True)
    assert real.nivel_origem_registrada(origem, "ttml", "embutida") == (5, "Deezer", False)

    class EngineTtmlAutomatica:
        def fetch_and_inject(self, file_path, *_args, **_kwargs):
            escrita.gravar_valores(
                file_path,
                {
                    "LYRICS_TTML": [ttml_bilingue],
                    "LYRICS_SOURCE": ["Deezer"],
                    "LYRICS_BILINGUAL": ["1"],
                },
            )
            return {
                "success": True,
                "source": "Deezer",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "automatica",
                "language": "en+pt",
            }

    settings = Settings(
        lyrics_providers="deezer,lrcred",
        lyrics_format="ttml",
        lyrics_location="embutida",
        lyrics_auto_translation=True,
    )
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=EngineTtmlAutomatica(),
        force=True,
    )
    assert resultado["success"] and resultado["alterada"]
    assert not resultado.get("preservada_sem_rebaixar")
    assert "Olá deezer" in (_tags(caminho).get("lyrics_ttml") or [""])[0]
    assert _tags(caminho)["lyrics_translation_kind_ttml"] == ["automatica"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE  # LRC intacto
    origem_depois = real.origem_letra_registrada(caminho)
    assert real.nivel_origem_registrada(origem_depois, "lrc", "embutida")[0] == 3
    assert real.nivel_origem_registrada(origem_depois, "ttml", "embutida")[0] == 3

    # COMMENT gerenciado do M4A pelo átomo nativo ©cmt.
    pasta_comentario = tmp_path / "comentario"
    pasta_comentario.mkdir()
    caminho_comentario = _arquivo_m4a(
        pasta_comentario,
        letra=DEEZER_BILINGUE,
        letra_origem=(
            "Deezer · sincronizada · EN+PT · tradução automática · lrc/embutida; "
            "Deezer · sincronizada · EN · ttml/embutida"
        ),
    )
    escrita.gravar_valores(caminho_comentario, {"LYRICS_TTML": [ttml_mono]})
    assert "tradução automática" in escrita.origem_do_comentario(caminho_comentario, "letra")
    origem_comentario = real.origem_letra_registrada(caminho_comentario)
    assert real.nivel_origem_registrada(origem_comentario, "ttml", "embutida") == (
        5,
        "Deezer",
        False,
    )


def test_dueto_monolingue_nao_vira_traducao_humana(tmp_path):
    """Duas vozes no mesmo horário não provam tradução (devin PR #71).

    LRC do Deezer monolíngue com marcador ``nenhuma`` continua
    nível 5 e alvo de upgrade bilíngue, mesmo com versos distintos
    intercalados no mesmo timestamp.
    """
    real = importlib.reload(servico)
    dueto = (
        "[00:01.00]I sing the first line tonight\n"
        "[00:01.00]You sing the second line tonight\n"
        "[00:03.00]We dance under the bright light\n"
        "[00:03.00]We shine under the bright light\n"
        "[00:05.00]Hold my hand and stay with me\n"
        "[00:05.00]Take my hand and run with me"
    )
    caminho = _arquivo(
        tmp_path,
        letra=dueto,
        letra_origem="Deezer · sincronizada · EN · lrc/embutida",
    )
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["Deezer"],
            "LYRICS_BILINGUAL": ["0"],
            "LYRICS_LANG": ["en"],
            "LYRICS_TRANSLATION_KIND_LRC": ["nenhuma"],
        },
    )
    origem = real.origem_letra_registrada(caminho)
    assert "tradução" not in origem
    assert real.nivel_origem_registrada(origem, "lrc", "embutida") == (5, "Deezer", False)
    settings = Settings(lyrics_providers="deezer,lrcred")
    assert real.alvos_upgrade_bilingue(settings, caminho) == [("lrc", "embutida", 5)]


def test_regravacao_identica_recoloca_tipo_e_restaurado_nao_relabela(tmp_path):
    """Mesmo texto regravado pelo motor não perde o tipo (devin PR #71).

    A limpeza da cópia remove ``LYRICS_TRANSLATION_KIND_*``; com
    prova de regravação (``embedded_lrc``) o tipo volta. Formato
    restaurado (motor só entregou o outro) mantém o tipo antigo.
    """
    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    settings = Settings(lyrics_format="lrc", lyrics_location="embutida")
    caminho = _arquivo(
        tmp_path,
        letra=LRCRED_BILINGUE,
        letra_origem="LrcRed · sincronizada · EN+PT · tradução automática · lrc/embutida",
    )
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["LrcRed"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_TRANSLATION_KIND_LRC": ["automatica"],
        },
    )

    class EngineMesmoTexto:
        def fetch_and_inject(self, file_path, *_args, **_kwargs):
            escrita.gravar_valores(
                file_path,
                {
                    "LYRICS": [LRCRED_BILINGUE],
                    "LYRICS_SOURCE": ["LrcRed"],
                    "LYRICS_BILINGUAL": ["1"],
                },
            )
            return {
                "success": True,
                "source": "LrcRed",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "automatica",
                "language": "en+pt",
                "embedded_lrc": True,
            }

    resultado = real._buscar_e_gravar_uma_vez(
        settings, _faixa(), caminho, engine=EngineMesmoTexto(), limpar_existente=True
    )
    assert resultado["success"]
    assert _tags(caminho)["lyrics_translation_kind_lrc"] == ["automatica"]

    # Motor entrega só o TTML humano: LRC restaurado mantém tipo
    # automática, sem ser relabelado pelo resultado do TTML.
    pasta = tmp_path / "restaurado"
    pasta.mkdir()
    caminho2 = _arquivo(pasta, letra=LRCRED_BILINGUE)
    escrita.gravar_valores(
        caminho2,
        {
            "LYRICS_SOURCE": ["LrcRed"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_TRANSLATION_KIND_LRC": ["automatica"],
            "LYRICS_TTML": ['<tt><body><div><p begin="00:00:01.000">Hello</p></div></body></tt>'],
            "LYRICS_TRANSLATION_KIND_TTML": ["nenhuma"],
        },
    )
    ttml_novo = (
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:ttm="http://www.w3.org/ns/ttml#metadata"><head><metadata>'
        '<ttm:translation type="subtitle" xml:lang="pt" automaticallyCreated="false">'
        '<text for="L1">Olá</text></ttm:translation></metadata></head>'
        '<body><div><p begin="00:00:01.000">Hello</p></div></body></tt>'
    )

    class EngineSoTtml:
        def fetch_and_inject(self, file_path, *_args, **_kwargs):
            escrita.gravar_valores(file_path, {"LYRICS_TTML": [ttml_novo]})
            return {
                "success": True,
                "source": "Deezer",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "humana",
                "language": "en+pt",
                "embedded_ttml": True,
            }

    resultado2 = real._buscar_e_gravar_uma_vez(
        Settings(lyrics_format="ambos", lyrics_location="embutida"),
        _faixa(),
        caminho2,
        engine=EngineSoTtml(),
        limpar_existente=True,
    )
    assert resultado2["success"]
    assert letra_embutida(caminho2) == LRCRED_BILINGUE
    assert _tags(caminho2)["lyrics_translation_kind_lrc"] == ["automatica"]
    assert _tags(caminho2)["lyrics_translation_kind_ttml"] == ["humana"]


def test_traducao_parcial_legada_continua_protegida(tmp_path):
    """LRC parcial do Deezer (8/20 pares) não vira monolíngue.

    COMMENT ``EN+PT`` + ``LYRICS_BILINGUAL=1``/``LYRICS_LANG=en+pt``
    com um só formato embutido provam a tradução humana mesmo sem
    maioria de pares: nível 1, fora dos alvos de upgrade (devin
    PR #71).
    """
    real = importlib.reload(servico)
    linhas = []
    for indice in range(20):
        linhas.append(f"[00:{indice + 1:02d}.00]English line {indice}")
        if indice < 8:
            linhas.append(f"[00:{indice + 1:02d}.00]Linha em português {indice}")
    caminho = _arquivo(
        tmp_path,
        letra="\n".join(linhas),
        letra_origem="Deezer · sincronizada · EN+PT · lrc/embutida",
    )
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_SOURCE": ["Deezer"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_LANG": ["en+pt"],
        },
    )
    origem = real.origem_letra_registrada(caminho)
    assert real.nivel_origem_registrada(origem, "lrc", "embutida") == (1, "Deezer", True)
    settings = Settings(lyrics_providers="deezer,lrcred")
    assert real.alvos_upgrade_bilingue(settings, caminho) == []


def test_tipo_de_traducao_automatica_persistido_e_reconhecido(tmp_path):
    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    settings = Settings(lyrics_format="lrc", lyrics_location="embutida")
    caminho = _arquivo(tmp_path)

    class EngineFake:
        def fetch_and_inject(self, file_path, *_args, **_kwargs):
            escrita.gravar_valores(
                file_path,
                {
                    "LYRICS": [LRCRED_BILINGUE],
                    "LYRICS_SOURCE": ["Deezer"],
                    "LYRICS_BILINGUAL": ["1"],
                    "LYRICS_LANG": ["en+pt"],
                },
            )
            return {
                "success": True,
                "source": "Deezer",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "automatica",
                "language": "en+pt",
            }

    resultado = real._buscar_e_gravar_uma_vez(
        settings, _faixa(), caminho, engine=EngineFake(), limpar_existente=True
    )
    assert resultado["success"]
    assert _tags(caminho)["lyrics_translation_kind_lrc"] == ["automatica"]
    origem = real.origem_letra_registrada(caminho)
    assert "Deezer · sincronizada · tradução automática" in origem
    assert real.nivel_origem_registrada(origem, "lrc", "embutida")[0] == 3

    pasta_ttml = tmp_path / "atualizacao-ttml"
    pasta_ttml.mkdir()
    caminho_ttml = _arquivo(
        pasta_ttml,
        letra=LRCRED_BILINGUE,
        letra_origem="Deezer · sincronizada · tradução humana · lrc/embutida",
    )
    escrita.gravar_valores(caminho_ttml, {"LYRICS_TRANSLATION_KIND_LRC": ["humana"]})

    class EngineTtmlFake:
        def fetch_and_inject(self, file_path, *_args, **_kwargs):
            escrita.gravar_valores(
                file_path,
                {
                    "LYRICS_TTML": ['<tt><body><div><p begin="00:00:01.000">letra</p></div></body></tt>'],
                    "LYRICS_SOURCE": ["Deezer"],
                    "LYRICS_BILINGUAL": ["1"],
                },
            )
            return {
                "success": True,
                "source": "Deezer",
                "synchronized": True,
                "bilingual": True,
                "translation_kind": "automatica",
                "language": "en+pt",
            }

    resultado_ttml = real._buscar_e_gravar_uma_vez(
        Settings(lyrics_format="ttml", lyrics_location="embutida"),
        _faixa(),
        caminho_ttml,
        engine=EngineTtmlFake(),
        limpar_existente=True,
    )
    assert resultado_ttml["success"]
    assert _tags(caminho_ttml)["lyrics_translation_kind_lrc"] == ["humana"]
    assert _tags(caminho_ttml)["lyrics_translation_kind_ttml"] == ["automatica"]

    pasta_comentario = tmp_path / "comentario"
    pasta_comentario.mkdir()
    caminho_comentario = _arquivo(
        pasta_comentario,
        letra=LRCRED_BILINGUE,
        letra_origem="Deezer · sincronizada · EN+PT · lrc/embutida",
    )
    escrita.gravar_valores(
        caminho_comentario,
        {
            "LYRICS_SOURCE": ["Deezer"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_TRANSLATION_KIND_LRC": ["automatica"],
        },
    )
    origem_comentario = real.origem_letra_registrada(caminho_comentario)
    assert "tradução automática" in origem_comentario
    assert real.nivel_origem_registrada(origem_comentario, "lrc", "embutida")[0] == 3

    pasta_mista = tmp_path / "mista"
    pasta_mista.mkdir()
    caminho_misto = _arquivo(
        pasta_mista,
        letra=LRCRED_BILINGUE,
        letra_origem=(
            "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo LYRICS, timestamps iguais · "
            "lrc/embutida; Deezer · sincronizada · EN+PT · ttml/embutida"
        ),
    )
    escrita.gravar_valores(
        caminho_misto,
        {
            "LYRICS_SOURCE": ["Deezer"],
            "LYRICS_BILINGUAL": ["1"],
            "LYRICS_TRANSLATION_KIND_TTML": ["automatica"],
            "LYRICS_TTML": ['<tt><body><div><p begin="00:00:01.000">letra</p></div></body></tt>'],
        },
    )
    origem_mista = real.origem_letra_registrada(caminho_misto)
    assert "tradução automática" not in origem_mista.split("; ")[0]
    assert "tradução automática" in origem_mista.split("; ")[1]
    assert real.nivel_origem_registrada(origem_mista, "lrc", "embutida")[0] == 1
    assert real.nivel_origem_registrada(origem_mista, "ttml", "embutida")[0] == 3


def test_lrc_apagado_recria_sem_barreira_da_origem(tmp_path):
    """Origem registrada de .lrc apagado não bloqueia recriar."""
    import os

    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_location="arquivo")
    origem_lrcred = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/arquivo"
    )
    caminho = _arquivo(tmp_path, letra_origem=origem_lrcred)
    assert not os.path.exists(os.path.splitext(caminho)[0] + ".lrc")
    motor = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert resultado["success"] and resultado["source"] == "Deezer"
    with open(os.path.splitext(caminho)[0] + ".lrc", encoding="utf-8") as fh:
        assert "Hello deezer" in fh.read()


def test_force_ambos_locais_deezer_traduzido_vence_nas_duas(tmp_path):
    """Deezer traduzido primeiro: embutida e .lrc sobem p/ Deezer."""
    import os

    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_location="ambos")
    origem = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida; "
        "Deezer · sincronizada · EN · lrc/arquivo"
    )
    caminho = _arquivo(tmp_path, letra=LRCRED_BILINGUE, letra_origem=origem)
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(SYNC_SEM)
    motor = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE  # Deezer primeiro
    with open(os.path.splitext(caminho)[0] + ".lrc", encoding="utf-8") as fh:
        assert "Hello deezer" in fh.read()  # outra saída também Deezer
    assert "Deezer" in resultado["origem_mesclada"]
    assert "LrcRed" not in resultado["origem_mesclada"]


def test_fallback_ttml_traducao_nao_vira_verso_original(tmp_path):
    """Prazo vencido: pares em cache marcam tradução no TTML."""
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_format="ttml", lyrics_location="arquivo")
    pares = tuple(
        (1000 + i * 2000, f"Hello world again {i}", f"Olá mundo outra vez eu e você {i}") for i in range(8)
    )
    texto = "\n".join(
        f"[00:{1 + i * 2:02d}.00]{original}\n[00:{1 + i * 2:02d}.00]{traducao}"
        for i, (_ms, original, traducao) in enumerate(pares)
    )

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra_detalhada(self, faixa_id):
            return texto, True, True, pares

        def buscar_letra(self, faixa_id):
            return texto, True

    motor = _motor(real, settings, {"lrcred": None})
    motor.definir_nativa(Cliente(), "42")
    assert motor._provider_deezer(None) is not None  # popula o cache
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=Cliente(),
        engine=motor,
        prefetch={"tipo": "expirada"},
    )
    assert resultado["success"] and resultado["bilingual"]
    assert resultado["translation_kind"] == "humana"
    import os

    with open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8") as fh:
        ttml = fh.read()
    assert "translat" in ttml.lower() and "Olá mundo" in ttml


def test_fallback_ttml_sem_idioma_detectado_preserva_traducao(tmp_path):
    """Tradução curta sem evidência de idioma não some do TTML."""
    import os

    real = importlib.reload(servico)
    settings = Settings(lyrics_format="ttml", lyrics_location="arquivo")
    pares = ((1000, "Hello", "Olá"), (3000, "World", "Mundo"))
    texto = "[00:01.00]Hello\n[00:01.00]Olá\n[00:03.00]World\n[00:03.00]Mundo"
    caminho = _arquivo(tmp_path)
    resultado = real.gravar_letra_nativa(settings, _faixa(), caminho, texto, True, bilingue=True, pares=pares)
    assert resultado["success"] and resultado["bilingual"]
    with open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8") as fh:
        ttml = fh.read()
    assert "<ttm:translation" in ttml and "Olá" in ttml and "Mundo" in ttml


def test_origem_cascata_e_fallback_em_saidas_diferentes(tmp_path, monkeypatch):
    """Cascata embutida + fallback arquivo: COMMENT guarda as duas."""
    real = importlib.reload(servico)
    settings = Settings(lyrics_location="ambos")

    def cascata_fake(settings_, faixa, caminho, **kwargs):
        escrita.gravar_valores(caminho, {"LYRICS": [LRCRED_BILINGUE]})
        return {
            "success": True,
            "source": "LrcRed",
            "synchronized": True,
            "bilingual": True,
            "translation_kind": "humana",
            "language": "en+pt",
            "lyrics_format": "lrc",
            "lyrics_location": "embutida",
        }

    monkeypatch.setattr(real, "buscar_e_gravar", cascata_fake)
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
    )
    assert resultado["success"]
    assert "LrcRed" in resultado["origem_mesclada"]
    assert "lrc/embutida" in resultado["origem_mesclada"]
    assert "Deezer" in resultado["origem_mesclada"]
    assert "lrc/arquivo" in resultado["origem_mesclada"]
    assert "tradução humana" in resultado["origem_mesclada"]


def test_rotulo_letra_identico_qobuz_e_legado_bilingue():
    """Ramo/Agora: ``BILINGUAL · sincronizadas · via X`` (qobuz)."""
    from deezer_dl import cli
    from deezer_dl.ui.apresentacao import terminal

    settings = Settings()
    term = terminal(settings.accent_color)
    assert cli._meta_letra(term, settings, "LrcRed", True, True) == ("BILINGUAL · sincronizadas · via LrcRed")
    assert cli._meta_letra(term, settings, "LrcRed", True, False) == "sincronizadas · via LrcRed"
    assert cli._meta_letra(term, settings, "Deezer", False, False) == ("sem sincronização · via Deezer")
    # Origem atual e legada bilíngue viram o mesmo rótulo.
    for origem in (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida",
        "LrcRed · sincronizada · bilíngue EN+PT · lrc/embutida",
        "LrcRed (sincronizada, bilíngue EN+PT, lrc/embutida)",
        "LrcRed · sincronizadas · BILINGUAL · lrc/embutida",
    ):
        assert cli._meta_letra_origem(term, settings, origem) == ("BILINGUAL · sincronizadas · via LrcRed"), (
            origem
        )
        assert cli._meta_letra_retroativa(term, settings, origem) == (
            "BILINGUAL · sincronizadas · via LrcRed"
        ), origem
    assert cli._meta_letra_retroativa(term, settings, "nenhuma encontrada") == ""
    # Legado bilíngue também conta como humana na barreira de nível.
    real = importlib.reload(servico)
    assert real.nivel_origem_registrada(
        "LrcRed (sincronizada, bilíngue EN+PT, lrc/embutida)", "lrc", "embutida"
    ) == (2, "LrcRed", True)
    assert real.nivel_origem_registrada(
        "Deezer · sincronizada · bilíngue automática · lrc/embutida", "lrc", "embutida"
    ) == (3, "Deezer", True)


def test_provedor_lrcred_respeitado_e_force_sobrescreve(tmp_path):
    """``--provedor lrcred``: só LrcRed; nativa não entra por fora."""
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="lrcred")
    origem_deezer = (
        "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=DEEZER_BILINGUE, letra_origem=origem_deezer)
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    # A nativa nem é consultada na cascata com a escolha restrita.
    motor.definir_nativa(_ClienteNativo(DEEZER_BILINGUE, True), "42")
    assert motor._provider_deezer(None) is None
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert resultado["alterada"] and resultado["source"] == "LrcRed"
    assert letra_embutida(caminho) == LRCRED_BILINGUE

    # Sem LrcRed válido, o fallback nativo não entrega por fora da
    # escolha e a existente boa fica preservada (sem rebaixar).
    caminho2 = _arquivo(tmp_path, letra=DEEZER_BILINGUE, letra_origem=origem_deezer)
    motor2 = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho2,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor2,
        force=True,
    )
    assert not resultado["alterada"]
    assert letra_embutida(caminho2) == DEEZER_BILINGUE

    # Arquivo sem letra + só LrcRed sem válida: nativa não grava.
    caminho3 = _arquivo(tmp_path)
    motor3 = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho3,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor3,
        force=True,
    )
    assert not resultado.get("success")
    assert letra_embutida(caminho3) == ""


def test_force_lrc_ttml_embutidos_deezer_traduzido_vence_nos_dois(tmp_path):
    """Deezer traduzido primeiro: LRC e TTML sobem p/ Deezer."""
    from deezer_dl.biblioteca.local import _tags

    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_format="ambos")
    origem = (
        "Deezer · sincronizada · EN · lrc/embutida; "
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · ttml/embutida"
    )
    caminho = _arquivo(tmp_path, letra=SYNC_SEM, letra_origem=origem)
    ttml_lrcred = (
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p begin="00:00:01.000">Hello lrcred</p>'
        '<p begin="00:00:03.000">World lrcred</p>'
        "</div></body></tt>"
    )
    escrita.gravar_valores(caminho, {"LYRICS_TTML": [ttml_lrcred]})
    motor = _motor(real, settings, {"lrcred": None})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE  # LRC melhorou
    ttml_novo = _tags(caminho)["lyrics_ttml"][0]
    assert ttml_novo != ttml_lrcred and "Hello deezer" in ttml_novo  # TTML Deezer
    assert "Deezer" in resultado["origem_mesclada"]
    assert "ttml/embutida" in resultado["origem_mesclada"]


def test_force_origem_arquivo_apagado_nao_bloqueia_recriacao(tmp_path):
    """Devin #45: manual embutida + origem de .lrc apagado, --force."""
    import os

    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="lrclib", lyrics_location="ambos")
    origem = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/arquivo"
    )
    caminho = _arquivo(tmp_path, letra=SYNC_SEM, letra_origem=origem)
    motor = _motor(real, settings, {"lrclib": _candidata(SYNC_SEM, "LRCLIB")})
    resultado = real.completar_letra(settings, _faixa(), caminho, engine=motor, force=True)
    assert resultado["success"] and resultado["alterada"]
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    assert os.path.isfile(sidecar)  # .lrc recriado, sem barreira fantasma


def test_fallback_nativo_humano_melhora_automatica(tmp_path):
    """Devin #45: cache nativo humano troca automática com --force."""
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem_auto = (
        "LrcRed · sincronizada · EN+PT · tradução automática no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=LRCRED_BILINGUE, letra_origem=origem_auto)
    cliente = _ClienteNativo(DEEZER_BILINGUE, True)
    motor = _motor(real, settings, {"lrcred": None})
    motor.definir_nativa(cliente, "42")
    assert motor._provider_deezer(None) is not None  # popula o cache
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=cliente,
        engine=motor,
        prefetch={"tipo": "expirada"},
        force=True,
    )
    assert resultado["success"] and resultado["alterada"]
    assert resultado["source"] == "Deezer" and resultado["bilingual"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE


def test_json_fonte_so_nome_e_agora_rotulo_qobuz(tmp_path, monkeypatch):
    """Devin #45: ``fonte`` JSON é o nome; terminal mostra o rótulo."""
    import argparse

    from deezer_dl import cli

    caminho = _arquivo(tmp_path, letra=SYNC_SEM)
    origem = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    monkeypatch.setattr(
        servico,
        "completar_letra",
        lambda *a, **k: {"alterada": True, "source": "LrcRed", "origem_mesclada": origem},
    )
    estado, fonte = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho)
    assert (estado, fonte) == ("gravada", "LrcRed")
    assert cli._meta_letra_arquivo(cli.padrao, Settings(), caminho, fonte) == (
        "BILINGUAL · sincronizadas · via LrcRed"
    )


def test_force_ambos_formatos_orcamento_dividido(tmp_path, monkeypatch):
    """Devin #45: 1ª combinação não consome o prazo das outras."""
    real = importlib.reload(servico)
    settings = Settings(lyrics_format="ambos")
    tempos = []

    def cascata_fake(settings_, faixa, caminho, **kwargs):
        tempos.append(kwargs.get("tempo_maximo") or 0)
        return {
            "success": True,
            "source": "Deezer",
            "synchronized": True,
            "bilingual": True,
            "translation_kind": "humana",
            "language": "en+pt",
            "lyrics_format": settings_.lyrics_format,
            "lyrics_location": settings_.lyrics_location,
        }

    monkeypatch.setattr(real, "buscar_e_gravar", cascata_fake)
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(settings, _faixa(), caminho, force=True)
    assert resultado["success"]
    assert len(tempos) == 2  # LRC e TTML, nenhuma pulada por prazo
    assert tempos[0] <= real.TEMPO_MAXIMO_LETRA_S / 2 + 1
    assert tempos[1] > 0


def test_lyrics_parcial_quando_saida_pedida_falta(tmp_path, monkeypatch):
    """Devin #45: gravada parcial não informa sucesso total."""
    import argparse

    from deezer_dl import cli

    caminho = _arquivo(tmp_path, letra=SYNC_SEM)
    monkeypatch.setattr(
        servico,
        "completar_letra",
        lambda *a, **k: {
            "alterada": True,
            "source": "Deezer",
            "origem_mesclada": "Deezer · sincronizada · lrc/embutida",
            "ausente_restante": True,
        },
    )
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho)
    assert estado == "parcial" and "faltam saídas" in motivo


def test_lyrics_parcial_entra_no_undo(tmp_path, monkeypatch, capsys):
    """Devin #45: parcial sinaliza falta e --undo restaura a antiga."""
    from deezer_dl import cli

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("DEEZER_DL_PERFIL", raising=False)
    raiz = tmp_path / "musica"
    raiz.mkdir()
    caminho = str(raiz / "03. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        _faixa(),
        qualidade_real="MP3 128kbps",
        letra=SYNC_SEM,
        letra_origem="Deezer · sincronizada · EN · lrc/embutida",
    )

    def completar_fake(settings, faixa, destino, **kwargs):
        escrita.gravar_valores(destino, {"LYRICS": [DEEZER_BILINGUE]})
        return {
            "alterada": True,
            "source": "Deezer",
            "origem_mesclada": "Deezer · sincronizada · EN+PT · tradução humana "
            "no mesmo campo LYRICS, timestamps iguais · lrc/embutida",
            "ausente_restante": True,
        }

    monkeypatch.setattr(servico, "completar_letra", completar_fake)
    assert cli.main(["lyrics", str(raiz), "--force"]) == 1  # parcial: atenção
    saida = capsys.readouterr().out
    assert "faltam saídas" in saida
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert cli.main(["lyrics", str(raiz), "--undo"]) == 0
    assert letra_embutida(caminho) == SYNC_SEM


# -- Integração laço real do núcleo, config padrão (2026-12-27) ----
# Regressão do aparelho: ``lyrics --force`` gravava sempre a nativa
# Deezer sem tradução. Provedores vazios = todos, como no uso real.


def _motor_todos(real, settings, lrcred):
    """Motor real com todos os provedores; externos sem rede."""
    motor = real.MotorLetras(settings=real.opcoes(settings), session=httpx.Client(trust_env=False))
    for nome in real.PROVEDORES_DEEZER:
        if nome != "deezer":
            setattr(motor, f"_provider_{nome}", lambda query: None)
    motor._provider_lrcred = lrcred if callable(lrcred) else (lambda query: lrcred)
    return motor


@pytest.mark.parametrize(("nome", "fonte"), [("kugou", "KuGou"), ("megalobiz", "Megalobiz")])
def test_provedor_sincronizado_kugou_e_megalobiz_nao_e_descartado(tmp_path, nome, fonte):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers=nome)
    candidata = _candidata(SYNC_SEM, fonte)
    motor = _motor_todos(real, settings, None)
    setattr(motor, f"_provider_{nome}", lambda _query: candidata)
    caminho = _arquivo(tmp_path, letra="", letra_origem="")

    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=motor,
    )

    assert resultado["success"] and resultado["alterada"]
    assert resultado["source"] == fonte
    assert letra_embutida(caminho) == SYNC_SEM


def test_integracao_padrao_todos_lrcred_vence_nativa_sem_traducao(tmp_path):
    real = importlib.reload(servico)
    settings = Settings()  # padrão: provedores vazios = todos
    assert settings.lyrics_providers == ""
    origem_deezer = "Deezer · sincronizada · EN · lrc/embutida"
    caminho = _arquivo(tmp_path, letra=SYNC_SEM, letra_origem=origem_deezer)
    consultas = []

    def lrcred(query):
        consultas.append((query.isrc, query.upc))
        return _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")

    motor = _motor_todos(real, settings, lrcred)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    # --force sobrescreve a Deezer sem tradução pela humana externa,
    # com ISRC/UPC na identidade da consulta.
    assert consultas == [("BRXXX2600001", "123456789012")]
    assert resultado["alterada"] and resultado["source"] == "LrcRed"
    assert resultado["bilingual"] and resultado["translation_kind"] == "humana"
    assert letra_embutida(caminho) == LRCRED_BILINGUE


def test_integracao_lang_vazio_auto_ligada_google_por_ultimo(tmp_path, monkeypatch):
    """Config antiga (lang vazio, automática ligada): Google entra.

    Sem o idioma alvo efetivo ``pt`` o núcleo nem chamava o Google
    (destino vazio) e a nativa sem tradução entregava em silêncio.
    """
    real = importlib.reload(servico)
    chamadas = []

    def google_fake(self, candidata, budget=None):
        chamadas.append((candidata.source, self.settings.lyrics_translation_lang))
        if not self.settings.lyrics_auto_translation or not self.settings.lyrics_translation_lang:
            return candidata  # mesmo portão do núcleo real
        return _candidata(
            "[00:01.00]Hello sem traducao\n[00:01.00]Olá google",
            candidata.source,
            bilingue=True,
            tipo="automatica",
        )

    monkeypatch.setattr(LyricsEngine, "_com_traducao_automatica", google_fake)
    settings = Settings(lyrics_translation_lang="", lyrics_auto_translation=True)
    assert real.idioma_alvo(settings) == "pt"
    assert real.opcoes(settings).lyrics_translation_lang == "pt"
    # Automática desligada + vazio segue vazio (config manda).
    desligada = Settings(lyrics_translation_lang="", lyrics_auto_translation=False)
    assert real.idioma_alvo(desligada) == ""
    caminho = _arquivo(tmp_path, letra=SYNC_SEM, letra_origem="Deezer · sincronizada · EN · lrc/embutida")
    motor = _motor_todos(real, settings, _candidata(SYNC_SEM, "LrcRed"))
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    assert chamadas and chamadas[0][1] == "pt"  # Google chamado c/ destino
    assert resultado["success"] and resultado["bilingual"]
    assert resultado["translation_kind"] == "automatica"
    assert "Olá google" in letra_embutida(caminho)


def test_integracao_lrcred_bilingue_sem_marca_vence_reserva(tmp_path, monkeypatch):
    """Bilíngue intercalada sem marca ``bilingual`` não perde p/ reserva."""
    real = importlib.reload(servico)
    chamadas_google = []
    monkeypatch.setattr(
        LyricsEngine,
        "_com_traducao_automatica",
        lambda self, c, b=None: chamadas_google.append(c.source) or c,
    )
    texto = "\n".join(
        f"[00:{i:02d}.00]I love you and I need you tonight {i}\n"
        f"[00:{i:02d}.00]Eu te amo e eu preciso de você esta noite {i}"
        for i in range(1, 9)
    )
    settings = Settings()
    caminho = _arquivo(tmp_path, letra=SYNC_SEM, letra_origem="Deezer · sincronizada · EN · lrc/embutida")
    motor = _motor_todos(real, settings, _candidata(texto, "LrcRed"))  # sem marca
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    assert resultado["source"] == "LrcRed" and resultado["bilingual"]
    assert resultado["translation_kind"] == "humana"
    assert letra_embutida(caminho) == texto
    assert chamadas_google == []  # humana reconhecida: Google fora


def test_integracao_force_nunca_rebaixa_existente_melhor(tmp_path):
    real = importlib.reload(servico)
    settings = Settings()
    origem_lrcred = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=LRCRED_BILINGUE, letra_origem=origem_lrcred)
    motor = _motor_todos(real, settings, None)  # nenhum externo válido
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    assert resultado["preservada_sem_rebaixar"] and not resultado["alterada"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE


def test_nativa_recebe_idioma_alvo_e_teto_da_fonte(tmp_path):
    """GraphQL da nativa: idioma alvo + orçamento 15s/fonte."""
    real = importlib.reload(servico)
    chamadas = []

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra_detalhada(self, faixa_id, idioma=None, prazo_s=None):
            chamadas.append((faixa_id, idioma, prazo_s))
            return SYNC_SEM, True, False, ()

        def buscar_letra(self, faixa_id):
            return SYNC_SEM, True

    settings = Settings()
    caminho = _arquivo(tmp_path)
    motor = _motor_todos(real, settings, None)
    real.completar_letra(settings, _faixa(), caminho, cliente=Cliente(), engine=motor, force=True)
    assert chamadas, "nativa não consultada"
    _fid, idioma, prazo = chamadas[0]
    assert idioma == "pt"  # lyrics_translation_lang padrão
    assert prazo is not None and 0 < prazo <= 15.0  # teto da fonte


def test_graphql_accept_language_e_prazo_no_timeout():
    """``lineTranslated`` pede o idioma alvo; timeout cabe no prazo."""
    from deezer_dl.api.gateway import ClienteGateway

    pedidos = []

    def handler(request):
        pedidos.append(request)
        if "auth.deezer.com" in str(request.url):
            return httpx.Response(200, json={"jwt": "jwt-falso"})
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "text": "",
                            "synchronizedLines": [
                                {
                                    "line": "Hello",
                                    "lineTranslated": "Olá",
                                    "lrcTimestamp": "[00:01.00]",
                                    "milliseconds": 1000,
                                    "duration": 2000,
                                }
                            ],
                        }
                    }
                }
            },
        )

    gw = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler))
    texto, sincronizada, bilingue, _pares = gw.get_lyrics_graphql("123", idioma="pt", prazo_s=5.0)
    assert sincronizada and bilingue and "Olá" in texto
    pipe = [r for r in pedidos if "pipe.deezer.com" in str(r.url)][0]
    assert pipe.headers["accept-language"] == "pt-BR"
    timeout = pipe.extensions.get("timeout") or {}
    assert timeout and max(v for v in timeout.values() if v) <= 5.0
    # Idioma inválido do config não vira header arbitrário.
    gw2 = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler))
    gw2.get_lyrics_graphql("123", idioma="pt-BR\r\nX-Evil: 1", prazo_s=5.0)
    pipe2 = [r for r in pedidos if "pipe.deezer.com" in str(r.url)][-1]
    assert pipe2.headers["accept-language"] == "pt-BR"


def test_dueto_monolingue_sem_marca_nao_sobrescreve_deezer_traduzido(tmp_path, monkeypatch):
    """Horário repetido não é prova de tradução (devin PR #50)."""
    real = importlib.reload(servico)
    monkeypatch.setattr(
        LyricsEngine,
        "_com_traducao_automatica",
        lambda self, c, b=None: c,
    )
    texto = "\n".join(
        f"[00:{i:02d}.00]We are the ones who will stay with you {i}\n"
        f"[00:{i:02d}.00]You are the light in the dark for me {i}"
        for i in range(1, 9)
    )
    settings = Settings()
    caminho = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        letra_origem="Deezer · tradução humana no mesmo campo LYRICS, timestamps iguais · lrc/embutida",
    )
    motor = _motor_todos(real, settings, _candidata(texto, "LrcRed"))  # dueto, sem marca
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=True,
    )
    assert str(resultado["source"]).startswith("Deezer")
    assert letra_embutida(caminho) == DEEZER_BILINGUE


def test_dl_force_preserva_letra_local_bilingue_sem_origem_conhecida(tmp_path):
    from deezer_dl.downloads.downloader import _restaurar_letra_antiga

    caminho = _arquivo(
        tmp_path,
        letra=SYNC_SEM,
        letra_origem="Deezer · sincronizada · lrc/embutida",
    )
    antiga = {
        "saidas": [{"formato": "lrc", "local": "embutida", "existe": True, "sincronizada": True}],
        "origem": ("local · tradução humana no mesmo campo LYRICS, timestamps iguais · lrc/embutida"),
        "lyrics": [DEEZER_BILINGUE],
        "tags_letra": {
            "lyrics_source": ["local"],
            "lyrics_bilingual": ["1"],
            "lyrics_lang": ["en+pt"],
        },
    }

    restaurou, _origem = _restaurar_letra_antiga(
        Settings(), caminho, antiga, "Deezer · sincronizada · lrc/embutida"
    )

    assert restaurou
    assert letra_embutida(caminho) == DEEZER_BILINGUE


def test_dl_force_repetido_nao_atribui_origem_nova_a_letra_manual(tmp_path):
    from deezer_dl.biblioteca.local import _tags
    from deezer_dl.downloads.downloader import _restaurar_letra_antiga

    caminho = _arquivo(
        tmp_path,
        letra=SYNC_SEM,
        letra_origem="Deezer · sincronizada · lrc/embutida",
    )
    escrita.gravar_valores(
        caminho,
        {"LYRICS_SOURCE": ["Deezer"], "LYRICS_BILINGUAL": ["0"], "LYRICS_LANG": ["pt"]},
    )
    antiga = {
        "saidas": [{"formato": "lrc", "local": "embutida", "existe": True, "sincronizada": True}],
        "origem": "",
        "lyrics": [DEEZER_BILINGUE],
        "tags_letra": {},
    }

    for _ in range(2):
        restaurou, origem = _restaurar_letra_antiga(
            Settings(), caminho, antiga, "Deezer · sincronizada · lrc/embutida"
        )
        assert restaurou
        assert "Deezer" not in origem
        assert "origem não registrada" in origem
        assert letra_embutida(caminho) == DEEZER_BILINGUE
        tags = _tags(caminho)
        assert not tags.get("lyrics_source")
        assert not tags.get("lyrics_bilingual")
        assert "Deezer" not in servico.origem_letra_registrada(caminho)


def test_bilingue_sem_marca_estruturada_vira_traducao_no_ttml(tmp_path):
    """Pares promovidos vinculam tradução no TTML (devin PR #50)."""
    import os

    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

    real = importlib.reload(servico)
    originais = [f"I love you and I need you tonight {i}" for i in range(1, 9)]
    traducoes = [f"Eu te amo e eu preciso de você esta noite {i}" for i in range(1, 9)]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{traducao}"
        for i, (original, traducao) in enumerate(zip(originais, traducoes, strict=True), 1)
    )
    candidata = _candidata(texto, "Unison")  # sem marca, estruturada só original
    candidata.estruturada = LetraEstruturada(
        linhas=tuple(
            LinhaLetra(texto=linha, inicio_ms=i * 1000)
            for i, par in enumerate(zip(originais, traducoes, strict=True), 1)
            for linha in par
        ),
        idioma_original="en",
    )
    settings = Settings(lyrics_format="ttml", lyrics_location="arquivo")
    caminho = _arquivo(tmp_path)
    motor = _motor_todos(real, settings, candidata)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(SYNC_SEM, False),
        engine=motor,
        force=True,
    )
    assert resultado["source"] == "Unison" and resultado["bilingual"]
    with open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8") as fh:
        ttml = fh.read()
    assert "<ttm:translation" in ttml and 'for="L1"' in ttml
    assert traducoes[0] in ttml
    # Tradução não aparece como verso original duplicado no corpo.
    corpo = ttml.split("</metadata>", 1)[-1]
    assert traducoes[0] not in corpo


def test_idioma_vazio_auto_desligada_nao_pede_traducao_nativa(tmp_path):
    """Vazio + automática desligada: nativa só original (devin #50)."""
    real = importlib.reload(servico)
    chamadas = []

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra_detalhada(self, faixa_id, idioma=None, prazo_s=None):
            chamadas.append(idioma)
            return SYNC_SEM, True, False, ()

        def buscar_letra(self, faixa_id):
            return SYNC_SEM, True

    settings = Settings(lyrics_translation_lang="", lyrics_auto_translation=False)
    caminho = _arquivo(tmp_path)
    motor = _motor_todos(real, settings, None)
    resultado = real.completar_letra(settings, _faixa(), caminho, cliente=Cliente(), engine=motor, force=True)
    assert chamadas and chamadas[0] == ""
    assert resultado["success"] and not resultado["bilingual"]


def test_graphql_idioma_vazio_sem_header_e_sem_line_translated():
    from deezer_dl.api.gateway import ClienteGateway

    pedidos = []

    def handler(request):
        pedidos.append(request)
        if "auth.deezer.com" in str(request.url):
            return httpx.Response(200, json={"jwt": "jwt-falso"})
        return httpx.Response(
            200,
            json={
                "data": {
                    "track": {
                        "lyrics": {
                            "text": "",
                            "synchronizedLines": [
                                {
                                    "line": "Hello",
                                    "lineTranslated": "Olá",
                                    "lrcTimestamp": "[00:01.00]",
                                    "milliseconds": 1000,
                                    "duration": 2000,
                                }
                            ],
                        }
                    }
                }
            },
        )

    gw = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler))
    texto, sincronizada, bilingue, pares = gw.get_lyrics_graphql("123", idioma="", prazo_s=5.0)
    assert sincronizada and not bilingue and texto == "[00:01.00]Hello"
    assert pares == ((1000, "Hello", ""),)
    pipe = [r for r in pedidos if "pipe.deezer.com" in str(r.url)][0]
    assert "accept-language" not in pipe.headers


def test_prazo_absoluto_nativa_e_gateway_bloqueados():
    """Transporte/limitador bloqueado não segura a cascata (devin #50)."""
    import time

    from deezer_dl.api.gateway import ClienteGateway

    real = importlib.reload(servico)

    class ClienteLento:
        pode_buscar_letra = True

        def buscar_letra_detalhada(self, faixa_id, idioma=None, prazo_s=None):
            time.sleep(0.3)
            return SYNC_SEM, True, False, ()

    inicio = time.monotonic()
    assert real._chamar_nativa(ClienteLento(), "42", idioma="pt", prazo_s=0.05) == (
        "",
        False,
        False,
        (),
    )
    assert time.monotonic() - inicio < 0.2

    def handler_lento(request):
        time.sleep(0.3)
        return httpx.Response(200, json={"jwt": "jwt-falso"})

    gw = ClienteGateway("arl-falso", transporte=httpx.MockTransport(handler_lento))
    inicio = time.monotonic()
    assert gw.get_lyrics_graphql("123", idioma="pt", prazo_s=0.05) == ("", False, False, ())
    assert time.monotonic() - inicio < 0.2

    class LimitadorLento:
        def esperar(self):
            time.sleep(0.3)

    gw2 = ClienteGateway(
        "arl-falso",
        transporte=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        limitador=LimitadorLento(),
    )
    inicio = time.monotonic()
    assert gw2.get_lyrics("123", prazo_s=0.05) == ("", False)
    assert time.monotonic() - inicio < 0.2


def test_cliente_nativa_prazo_absoluto_e_idioma_vazio_remove_traducao():
    """Cliente respeita prazo e idioma vazio mesmo com gateway antigo."""
    import time

    from deezer_dl.api.cliente import ClienteDeezer

    cliente = ClienteDeezer(arl="arl-teste")

    class GatewayAntigo:
        def get_lyrics_graphql(self, faixa_id):
            return DEEZER_BILINGUE, True, True, ((1000, "Hello deezer", "Olá deezer"),)

        def get_lyrics(self, faixa_id):
            return SYNC_SEM, True

    cliente._gateway = GatewayAntigo()  # type: ignore[assignment]
    texto, sincronizada, bilingue, pares = cliente.buscar_letra_detalhada("42", idioma="", prazo_s=5.0)
    assert sincronizada and not bilingue and "Olá" not in texto
    assert pares == ((1000, "Hello deezer", ""),)
    assert cliente.buscar_letra_detalhada("42", idioma="pt", prazo_s=0) == (
        "",
        False,
        False,
        (),
    )

    class GatewayLento:
        def get_lyrics_graphql(self, faixa_id, idioma=None, prazo_s=None):
            time.sleep(0.3)
            return SYNC_SEM, True, False, ()

        def get_lyrics(self, faixa_id, prazo_s=None):
            return SYNC_SEM, True

    cliente._gateway = GatewayLento()  # type: ignore[assignment]
    inicio = time.monotonic()
    assert cliente.buscar_letra_detalhada("42", idioma="pt", prazo_s=0.05) == (
        "",
        False,
        False,
        (),
    )
    assert time.monotonic() - inicio < 0.2


def test_chamar_nativa_prazo_zero_erro_e_cliente_antigo():
    real = importlib.reload(servico)
    assert real._chamar_nativa(object(), "42", idioma="pt", prazo_s=0) == (
        "",
        False,
        False,
        (),
    )

    class Antigo:
        def buscar_letra(self, faixa_id):
            return SYNC_SEM, True

    assert real._chamar_nativa(Antigo(), "42", idioma="", prazo_s=5.0) == (
        SYNC_SEM,
        True,
        False,
    )

    class Quebrado:
        def buscar_letra_detalhada(self, faixa_id, idioma=None, prazo_s=None):
            raise RuntimeError("falha")

    try:
        real._chamar_nativa(Quebrado(), "42", idioma="pt", prazo_s=5.0)
    except RuntimeError:
        pass
    else:  # pragma: no cover - o assert abaixo nomeia a falha
        raise AssertionError("erro da nativa deveria propagar")


def test_bilingue_intercalado_offset_pausa_e_japones():
    """Devin PR #50: offset não sintetiza, pausa fica, kana prova."""
    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

    real = importlib.reload(servico)
    originais = [f"I love you and I need you tonight {i}" for i in range(1, 9)]
    traducoes = [f"Eu te amo e eu preciso de você esta noite {i}" for i in range(1, 9)]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{traducao}"
        for i, (original, traducao) in enumerate(zip(originais, traducoes, strict=True), 1)
    )
    com_offset = _candidata(f"[offset:+750]\n{texto}", "Unison")
    assert not real._promover_bilingue_intercalado(com_offset, "pt")
    assert not com_offset.bilingual and com_offset.estruturada is None

    com_pausa = _candidata(f"{texto}\n[00:09.00]", "Unison")
    com_pausa.estruturada = LetraEstruturada(
        linhas=tuple(
            [
                LinhaLetra(texto=linha, inicio_ms=i * 1000)
                for i, par in enumerate(zip(originais, traducoes, strict=True), 1)
                for linha in par
            ]
            + [LinhaLetra(texto="", inicio_ms=9000)]
        ),
        idioma_original="en",
    )
    assert real._promover_bilingue_intercalado(com_pausa, "pt")
    assert com_pausa.bilingual and com_pausa.estruturada is not None
    assert any(not linha.texto and linha.inicio_ms == 9000 for linha in com_pausa.estruturada.linhas)
    assert com_pausa.estruturada.linhas[0].traducao == traducoes[0]

    japones = "\n".join(
        f"[00:{i:02d}.00]きみをあいしているよ こんやもずっと {i}\n"
        f"[00:{i:02d}.00]Eu te amo e eu preciso de você esta noite {i}"
        for i in range(1, 9)
    )
    candidata_jp = _candidata(japones, "Unison")
    assert real._promover_bilingue_intercalado(candidata_jp, "pt")
    assert candidata_jp.bilingual and candidata_jp.language == "ja+pt"
    assert candidata_jp.estruturada is not None
    assert candidata_jp.estruturada.idioma_original == "ja"


def test_deezer_sincronizada_vence_outros_sincronizados(tmp_path):
    """Prioridade 2026-12-28: Deezer sem tradução > outros sem."""
    real = importlib.reload(servico)
    deezer_sync = "[00:01.00]Hello deezer\n[00:03.00]World deezer"
    settings = Settings(
        lyrics_providers="deezer,lrcred,betterlyrics",
        lyrics_auto_translation=False,
    )
    motor = _motor(
        real,
        settings,
        {
            "lrcred": _candidata(SYNC_SEM, "LrcRed"),
            "betterlyrics": _candidata(SYNC_SEM, "BetterLyrics"),
        },
    )
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(deezer_sync, False),
        engine=motor,
        force=True,
    )
    assert resultado["success"] and resultado["source"] == "Deezer"
    assert not resultado["bilingual"]
    assert letra_embutida(caminho) == deezer_sync


def test_force_deezer_sincronizada_nao_rebaixa_pra_outro(tmp_path):
    """Existente Deezer sincronizada fica; externa sincronizada sobe."""
    real = importlib.reload(servico)
    deezer_sync = "[00:01.00]Hello deezer\n[00:03.00]World deezer"
    settings = Settings(
        lyrics_providers="deezer,lrcred",
        lyrics_auto_translation=False,
    )
    # Existente Deezer sem tradução + cascata só acha LrcRed sem
    # tradução (nativa ausente): preserva a Deezer (nível melhor).
    caminho = _arquivo(
        tmp_path,
        letra=deezer_sync,
        letra_origem="Deezer · sincronizada · EN · lrc/embutida",
    )
    motor = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo("", False),
        engine=motor,
        force=True,
    )
    assert resultado["preservada_sem_rebaixar"] and not resultado["alterada"]
    assert letra_embutida(caminho) == deezer_sync

    # Existente LrcRed sem tradução + Deezer sincronizada: sobe.
    caminho2 = _arquivo(
        tmp_path,
        letra=SYNC_SEM,
        letra_origem="LrcRed · sincronizada · EN · lrc/embutida",
    )
    motor2 = _motor(real, settings, {"lrcred": _candidata(SYNC_SEM, "LrcRed")})
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho2,
        cliente=_ClienteNativo(deezer_sync, False),
        engine=motor2,
        force=True,
    )
    assert resultado["alterada"] and resultado["source"] == "Deezer"
    assert letra_embutida(caminho2) == deezer_sync


def test_romanizado_japones_nao_vira_traducao_ingles():
    """Devin PR #50: kimi to boku no ai não é tradução humana."""
    real = importlib.reload(servico)
    originais = ["きみとぼくのあい", "きみとぼくのゆめ", "きみとぼくのみらい"] * 3
    romanizado = ["kimi to boku no ai", "kimi to boku no yume", "kimi to boku no mirai"] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(zip(originais, romanizado, strict=True), 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual

    ingles = ["I love you and my heart is yours tonight"] * 8
    japones = ["きみをあいしているよ こんやもずっと"] * 8
    texto_en = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(zip(japones, ingles, strict=True), 1)
    )
    candidata_en = _candidata(texto_en, "Unison")
    assert real._promover_bilingue_intercalado(candidata_en, "en")
    assert candidata_en.bilingual and candidata_en.language == "ja+en"


def test_retentativa_duracao_nao_apaga_traducao_melhor(tmp_path):
    """Devin PR #50: filtro interno da retentativa não é --provedor."""
    real = importlib.reload(servico)
    faixa = _faixa()
    faixa.duracao_segundos = 180
    origem_deezer = (
        "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=DEEZER_BILINGUE, letra_origem=origem_deezer)
    longa = "[00:01.00]Hello deezer\n[00:01.00]Olá deezer\n[03:20.00]Late deezer\n[03:20.00]Tarde deezer"
    chamadas = []

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            chamadas.append(1)
            if len(chamadas) == 1:
                escrita.gravar_valores(caminho_motor, {"LYRICS": [longa]})
                return {
                    "success": True,
                    "source": "Deezer",
                    "synchronized": True,
                    "bilingual": True,
                    "translation_kind": "humana",
                    "language": "en+pt",
                }
            escrita.gravar_valores(caminho_motor, {"LYRICS": [SYNC_SEM]})
            return {"success": True, "source": "LrcRed", "synchronized": True, "language": "en"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(
        Settings(),  # todos os provedores: sem escolha explícita
        faixa,
        caminho,
        engine=Motor(),
        origem_registrada=origem_deezer,
    )
    assert len(chamadas) == 2  # retentativa sem o Deezer divergente
    assert resultado["preservada_sem_rebaixar"] and not resultado["success"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE


def test_provedor_betterlyrics_qq_sobrescreve_existente(tmp_path):
    """Devin PR #50: source BetterLyrics (QQ) é a escolha do usuário."""
    real = importlib.reload(servico)
    origem_deezer = (
        "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=DEEZER_BILINGUE, letra_origem=origem_deezer)

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [SYNC_SEM]})
            return {
                "success": True,
                "source": "BetterLyrics (QQ)",
                "synchronized": True,
                "language": "en",
            }

        def close(self):
            pass

    resultado = real.buscar_e_gravar(
        Settings(lyrics_providers="betterlyrics"),
        _faixa(),
        caminho,
        engine=Motor(),
        origem_registrada=origem_deezer,
    )
    assert resultado["success"] and resultado["source"] == "BetterLyrics (QQ)"
    assert letra_embutida(caminho) == SYNC_SEM


def test_traducao_vocabulario_repetido_promove():
    """Devin PR #50: "eu" recorrente em vários versos é tradução."""
    real = importlib.reload(servico)
    japones = ["きみをあいしているよ こんやもずっと"] * 6
    portugues = [
        "Eu vim de longe",
        "Eu fugi de casa",
        "Eu voltei de madrugada",
        "Eu vim de longe",
        "Eu fugi de casa",
        "Eu voltei de madrugada",
    ]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(zip(japones, portugues, strict=True), 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "pt")
    assert candidata.bilingual and candidata.language == "ja+pt"


def test_romanizado_you_nao_vira_traducao_ingles():
    """Devin PR #50: よう romanizado "you" não é tradução inglesa."""
    real = importlib.reload(servico)
    pares = [
        ("もういちどあえるよう", "mou ichido aeru you"),
        ("こころがとどくよう", "kokoro ga todoku you"),
        ("きみがわらえるよう", "kimi ga waraeru you"),
    ] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_inglesa_curta_you_promove():
    """Devin PR #50: You smile/shine/glow é tradução, não romaji."""
    real = importlib.reload(servico)
    japones = ["きみがわらう", "きみがひかる", "きみがかがやく"] * 3
    ingles = ["You smile", "You shine", "You glow"] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(zip(japones, ingles, strict=True), 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual and candidata.language == "ja+en"


def test_romanizado_geminado_kitto_nao_vira_traducao():
    """Devin PR #50: kitto ... you é romaji, não tradução inglesa."""
    real = importlib.reload(servico)
    pares = [
        ("きっとまたあえるよう", "kitto mata aeru you"),
        ("こころがとどくよう", "kokoro ga todoku you"),
        ("きみがわらえるよう", "kimi ga waraeru you"),
    ] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_inglesa_you_gotta_promove():
    """Devin PR #50: You gotta go/run/hide é inglês, não romaji."""
    real = importlib.reload(servico)
    pares = [
        ("もういかなきゃ", "You gotta go"),
        ("はしらなきゃ", "You gotta run"),
        ("かくれなきゃ", "You gotta hide"),
    ] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual and candidata.language == "ja+en"


def test_romanizado_com_gotta_copiado_nao_vira_traducao():
    """Devin PR #50: gotta num par só, copiado, não desativa filtro."""
    real = importlib.reload(servico)
    pares = [
        ("きっとまたあえるよう", "kitto mata aeru you"),
        ("こころがとどくよう", "kokoro ga todoku you"),
        ("きみがわらえるよう", "kimi ga waraeru you"),
    ] * 2 + [
        ("きっとまたあえるよう", "kitto mata aeru you"),
        ("こころがとどくよう", "kokoro ga todoku you"),
        ("You gotta go", "You gotta go"),
    ]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_inglesa_curta_dois_gotta_promove():
    """Devin PR #50: 7x You hide + 2x You gotta hide é tradução."""
    real = importlib.reload(servico)
    pares = [("かくれなきゃ", "You hide")] * 7 + [("かくれなきゃ", "You gotta hide")] * 2
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual and candidata.language == "ja+en"


def test_romanizado_gotta_maze_nao_vira_traducao():
    """Devin PR #50: gotta maze no you é leitura de ごったまぜのよう."""
    real = importlib.reload(servico)
    assert real._romaji_de_kana("ごったまぜのよう") == "gottamazeno" + "you"
    pares = [("もういちどあえるよう", "mou ichido aeru you")] * 7 + [
        ("ごったまぜのよう", "gotta maze no you")
    ] * 2
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_you_amaze_me_nao_e_romanizacao():
    """Devin PR #50: z em amaze não faz da tradução inglesa romaji."""
    real = importlib.reload(servico)
    pares = [("きみはすごい", "You amaze me")] * 6 + [("きみはたのしい", "You amuse me")] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual


def test_romanizado_com_kanji_nao_vira_traducao():
    """Devin PR #50: kaze/mizu no you é leitura de 風/水のよう."""
    real = importlib.reload(servico)
    pares = [("もういちどあえるよう", "mou ichido aeru you")] * 7 + [
        ("風のよう", "kaze no you"),
        ("水のよう", "mizu no you"),
    ]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_refrao_kanji_uma_letra_nao_e_romanizacao():
    """Devin PR #50: 君、凄え -> You amaze me não é leitura."""
    real = importlib.reload(servico)
    pares = [("君、凄え", "You amaze me")] * 6 + [("きみはたのしい", "You amuse me")] * 3
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual


def test_romanizado_kanji_no_palavra_inteira_nao_vira_traducao():
    """Devin PR #50: 風の様 -> kaze no you, の casa como palavra."""
    real = importlib.reload(servico)
    pares = [("もういちどあえるよう", "mou ichido aeru you")] * 7 + [
        ("風の様", "kaze no you"),
        ("水の様", "mizu no you"),
    ]
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual


def test_traducao_you_gotta_go_kanji_nao_e_romanizacao():
    """Devin PR #50: go de ご退場 não anula gotta inglês."""
    real = importlib.reload(servico)
    pares = [("かくれなきゃ", "You hide")] * 7 + [("ご退場", "You gotta go")] * 2
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert real._promover_bilingue_intercalado(candidata, "en")
    assert candidata.bilingual


def test_romanizado_gotta_maze_kanji_nao_vira_traducao():
    """Devin PR #50: ごった explica gotta em gotta maze no you."""
    real = importlib.reload(servico)
    pares = [("もういちどあえるよう", "mou ichido aeru you")] * 7 + [
        ("ごったまぜの様", "gotta maze no you")
    ] * 2
    texto = "\n".join(
        f"[00:{i:02d}.00]{original}\n[00:{i:02d}.00]{segunda}"
        for i, (original, segunda) in enumerate(pares, 1)
    )
    candidata = _candidata(texto, "Unison")
    assert not real._promover_bilingue_intercalado(candidata, "en")
    assert not candidata.bilingual
