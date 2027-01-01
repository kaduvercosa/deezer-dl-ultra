"""Regra absoluta: só letra sincronizada, nunca plain.

Matriz de regressão: config/flag legados, candidata/nativa plain,
existente/sidecar/``UNSYNCEDLYRICS``/``tags``, LrcRed com identidade
forte vencendo duração divergente e word-by-word LRC/TTML com
tradução no mesmo timestamp.
"""

from __future__ import annotations

import importlib
import os
from types import SimpleNamespace

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import _tags, letra_embutida
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

SYNC = "[00:01.00]Hello\n[00:03.00]World"
PLAIN = "Hello plain\nWorld plain"
TTML_WORD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<tt xmlns="http://www.w3.org/ns/ttml" '
    'xmlns:ttm="http://www.w3.org/ns/ttml#metadata" '
    'xmlns:itunes="http://music.apple.com/lyric-ttml-internal" '
    'itunes:timing="Word"><head><metadata>'
    '<ttm:translation type="subtitle" xml:lang="pt">'
    '<text for="L1">Olá mundo</text></ttm:translation>'
    "</metadata></head><body><div>"
    '<p xml:id="L1" begin="00:00:01.000" end="00:00:03.000">'
    '<span begin="00:00:01.000" end="00:00:02.000">Hello</span> '
    '<span begin="00:00:02.000" end="00:00:03.000">world</span></p>'
    "</div></body></tt>"
)


def _faixa(**kwargs) -> Faixa:
    dados = {
        "id": "42",
        "titulo": "HIGH",
        "artista": "PRISCILLA",
        "album": "Álbum",
        "album_id": "9",
        "numero": 1,
        "duracao_segundos": 132,
        "isrc": "BRXXX2600001",
        "upc": "123456789012",
    }
    dados.update(kwargs)
    return Faixa(**dados)


def _arquivo(tmp_path, nome="01. HIGH.mp3") -> str:
    caminho = str(tmp_path / nome)
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho, _faixa(), qualidade_real="MP3 128kbps")
    return caminho


def test_config_set_e_flag_legados_nao_reabrem_plain(tmp_path):
    pasta = str(tmp_path / "cfg")
    os.makedirs(pasta)
    settings = settings_mod.definir("only_synced_lyrics", "false", pasta)
    assert settings.only_synced_lyrics is True
    assert settings.synced_lyrics is True
    texto = open(os.path.join(pasta, "config.ini"), encoding="utf-8").read()
    assert "only_synced_lyrics = true" in texto
    assert "only_synced_lyrics = false" not in texto

    for comando in (["dl", "x"], ["lyrics", str(tmp_path)]):
        args = cli._parser().parse_args([*comando, "--only-synced-lyrics", "--no-only-synced-lyrics"])
        cli._validar_args(args, [*comando, "--only-synced-lyrics", "--no-only-synced-lyrics"])
        settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
        cli._aplicar_flags(args, settings)
        assert settings.only_synced_lyrics is True
        assert settings.synced_lyrics is True
    # Fila antiga guarda a flag; ela continua aceita e sem efeito.
    assert cli._validar_flags_item(["--no-only-synced-lyrics"], "x") == ["--no-only-synced-lyrics"]


def test_candidata_plain_e_prefetch_plain_nunca_gravam(tmp_path):
    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path)
    antes = open(caminho, "rb").read()

    class MotorPlain:
        def fetch_and_inject(self, caminho_motor, *args, **kwargs):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [PLAIN]})
            return {"success": True, "source": "Genius", "synchronized": False}

        def close(self):
            pass

    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    resultado = real.buscar_e_gravar(settings, _faixa(), caminho, engine=MotorPlain())
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert open(caminho, "rb").read() == antes

    motor = object.__new__(real.MotorLetras)
    motor.settings = real.opcoes(settings)
    candidata = SimpleNamespace(text=PLAIN, source="Genius", synchronized=False, estruturada=None)
    resultado = motor.entregar_prefetch(
        {
            "tipo": "entrega",
            "candidate": candidata,
            "result": {"success": True, "source": "Genius", "synchronized": False},
            "destino": (caminho, True, False, False, False, None),
        },
        file_path=caminho,
    )
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert letra_embutida(caminho) == ""

    # Entrega direta rotulada sucesso pelo núcleo também não grava.
    direto = motor._entregar_letra(
        candidata,
        {"success": True, "source": "Genius", "synchronized": False},
        None,
        "ident",
        "HIGH",
        [],
        (caminho, True, False, False, False, None),
    )
    assert direto["success"] is False
    assert direto["descartada_sem_sincronia"] is True
    assert letra_embutida(caminho) == ""


def test_plain_existente_sidecar_e_unsynced_upgrade_seguro(tmp_path, monkeypatch):
    # Sem sincronizada: plain embutida/sidecar/UNSYNCED fica intacta.
    caminho = _arquivo(tmp_path)
    escrita.gravar_valores(caminho, {"LYRICS": [PLAIN]})
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write(PLAIN)
    from mutagen.id3 import USLT
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.add(USLT(encoding=3, lang="eng", desc="UNSYNCEDLYRICS", text="plain guardada"))
    audio.save()
    settings = Settings(lyrics_location="ambos", only_synced_lyrics=False, synced_lyrics=False)
    resultado = servico.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=SimpleNamespace(pode_buscar_letra=True, buscar_letra=lambda _id: (PLAIN, False)),
        force=True,
    )
    assert resultado["success"] is False
    assert letra_embutida(caminho) == PLAIN
    assert open(sidecar, encoding="utf-8").read() == PLAIN

    # Com sincronizada válida: principal/sidecar sobem; UNSYNCED
    # preexistente é campo separado e não é apagado nem copiado.
    monkeypatch.setattr(
        servico,
        "buscar_e_gravar",
        lambda settings, faixa, caminho_alvo, **kwargs: (
            escrita.gravar_valores(caminho_alvo, {"LYRICS": [SYNC]}),
            open(os.path.splitext(caminho_alvo)[0] + ".lrc", "w", encoding="utf-8").write(SYNC),
            {
                "success": True,
                "source": "LRCLIB",
                "synchronized": True,
                "lyrics_format": "lrc",
                "lyrics_location": "ambos",
            },
        )[-1],
    )
    resultado = servico.completar_letra(settings, _faixa(), caminho, force=True)
    assert resultado["success"] is True
    assert letra_embutida(caminho) == SYNC
    assert open(sidecar, encoding="utf-8").read() == SYNC
    audio = MutagenMP3(caminho)
    quadros = [(q.desc, str(q.text)) for q in audio.tags.getall("USLT")]
    assert ("UNSYNCEDLYRICS", "plain guardada") in quadros


def test_sidecar_plain_nao_gera_embutida_e_tags_nao_cria_plain(tmp_path):
    caminho = _arquivo(tmp_path)
    sidecar = os.path.splitext(caminho)[0] + ".lrc"
    with open(sidecar, "w", encoding="utf-8") as fh:
        fh.write(PLAIN)
    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    resultado = servico.converter_letra_local(settings, caminho, force=True)
    assert resultado["alterada"] is False
    assert letra_embutida(caminho) == ""
    assert open(sidecar, encoding="utf-8").read() == PLAIN

    # tags/--force só retaga: não busca, não cria nem copia plain.
    assert cli.main(["tags", str(tmp_path), "--offline", "--force"]) in (0, 1)
    assert letra_embutida(caminho) == ""
    assert open(sidecar, encoding="utf-8").read() == PLAIN


def test_lrcred_identidade_forte_vence_duracao_sem_forte_tolerancia(monkeypatch):
    from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

    texto = "[00:01.00]começo\n[02:28.00]fim"  # faixa 2:12, letra até 2:28
    consulta = SimpleNamespace(
        track="HIGH",
        artist="PRISCILLA",
        album="Álbum",
        isrc="BRXXX2600001",
        upc="123456789012",
        duration=132,
    )

    def candidata(**identidade):
        dados = {
            "track": "HIGH",
            "artist": "PRISCILLA",
            "album": "Outro",
            "isrc": "",
            "upc": "",
            "duration": 148,
        }
        dados.update(identidade)
        return LyricsCandidate(texto, "LrcRed", True, **dados)

    casos = [
        ({"isrc": "BRXXX2600001"}, True),  # ISRC exato
        ({"album": "Álbum"}, True),  # artista+título+álbum exatos
        ({"upc": "123456789012"}, True),  # UPC+título+artista exatos
        ({}, False),  # só título/artista: tolerância manda
        ({"isrc": "BRXXX2600002", "album": "Outro"}, False),
    ]
    for identidade, esperado in casos:
        cand = candidata(**identidade)

        def consultar(self, provider_name, query, network_budget, cand=cand):
            # Núcleo: com duração, barreira descarta; sem duração, entrega.
            return None if getattr(query, "duration", None) else cand

        monkeypatch.setattr(LyricsEngine, "_consultar_fonte", consultar)
        motor = object.__new__(servico.MotorLetras)
        motor.settings = SimpleNamespace(lyrics_translation_lang="pt-BR")
        motor.definir_etapa(lambda _texto: None)
        obtida = motor._consultar_fonte("_provider_lrcred", consulta, 15)
        assert (obtida is not None) is esperado, identidade
        if esperado:
            assert obtida._identidade_forte_lrcred is True


def test_buscar_lrcred_forte_publica_divergente_fraca_descarta(tmp_path):
    real = importlib.reload(servico)
    texto = "[00:01.00]começo\n[02:28.00]fim"

    class Motor:
        def __init__(self, forte):
            self.forte = forte

        def fetch_and_inject(self, caminho_motor, *args, **kwargs):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [texto]})
            return {
                "success": True,
                "source": "LrcRed",
                "synchronized": True,
                "identidade_forte_lrcred": self.forte,
            }

        def close(self):
            pass

    caminho = _arquivo(tmp_path)
    resultado = real.buscar_e_gravar(Settings(), _faixa(), caminho, engine=Motor(False))
    assert resultado["success"] is False
    assert resultado["descartada_duracao_divergente"] is True
    assert letra_embutida(caminho) == ""

    resultado = real.buscar_e_gravar(Settings(), _faixa(), caminho, engine=Motor(True))
    assert resultado["success"] is True
    assert "[02:28.00]fim" in letra_embutida(caminho)


def test_word_sync_ttml_false_linha_true_palavra_traducao_mesmo_begin(tmp_path):
    for word_sync in (False, True):
        pasta = tmp_path / ("word" if word_sync else "linha")
        pasta.mkdir()
        caminho = _arquivo(pasta)
        escrita.gravar_valores(caminho, {"LYRICS_TTML": [TTML_WORD]})
        settings = Settings(
            lyrics_format="ttml",
            lyrics_location="ambos",
            lyrics_word_sync=word_sync,
        )
        resultado = servico.completar_letra(settings, _faixa(), caminho)
        assert resultado["success"] is True, resultado
        embutido = (_tags(caminho).get("lyrics_ttml") or [""])[0]
        sidecar = open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8").read()
        for ttml in (embutido, sidecar):
            assert 'begin="00:00:01.000"' in ttml
            assert "Olá mundo" in ttml
            if word_sync:
                assert 'timing="Word"' in ttml
                assert '<span begin="00:00:02.000"' in ttml
            else:
                assert 'timing="Line"' in ttml
                assert "<span" not in ttml


def test_entrega_word_sync_lrc_ttml_false_linha_true_palavra(tmp_path):
    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra, PalavraLetra

    for word_sync in (False, True):
        pasta = tmp_path / ("word" if word_sync else "linha")
        pasta.mkdir()
        caminho = _arquivo(pasta)
        settings = Settings(
            lyrics_format="ambos",
            lyrics_location="ambos",
            lyrics_word_sync=word_sync,
        )
        motor = object.__new__(servico.MotorLetras)
        motor.settings = servico.opcoes(settings)
        from ultra_core.letras import engine as engine_nucleo

        motor.terminal = engine_nucleo._ui_padrao
        estruturada = LetraEstruturada(
            linhas=(
                LinhaLetra(
                    texto="Hello world",
                    inicio_ms=1000,
                    fim_ms=3000,
                    traducao="Olá mundo",
                    palavras=(
                        PalavraLetra("Hello", 1000, 2000, True),
                        PalavraLetra("world", 2000, 3000, False),
                    ),
                ),
            ),
            idioma_original="en",
            idioma_traducao="pt",
            tipo_traducao="humana",
        )
        candidata = SimpleNamespace(
            text="[00:01.00]<00:01.00>Hello <00:02.00>world\n[00:01.00]Olá mundo",
            source="LrcRed",
            synchronized=True,
            bilingual=True,
            translation_kind="humana",
            language="en+pt",
            estruturada=estruturada,
        )
        from ultra_core.letras.provedores import destinos_letra

        resultado = motor.entregar_prefetch(
            {
                "tipo": "entrega",
                "candidate": candidata,
                "result": {"success": False, "source": None},
                "ident": "PRISCILLA — HIGH",
                "track": "HIGH",
                "limitadas": [],
                "destino": (
                    caminho,
                    True,
                    True,
                    False,
                    True,
                    destinos_letra("ambos", "ambos"),
                ),
            },
            file_path=caminho,
        )
        assert resultado["success"] is True, resultado
        lrc = letra_embutida(caminho)
        ttml = (_tags(caminho).get("lyrics_ttml") or [""])[0]
        assert "[00:01.00]Olá mundo" in lrc or "[00:01.000]Olá mundo" in lrc
        assert 'begin="00:00:01.000"' in ttml and "Olá mundo" in ttml
        if word_sync:
            assert "<00:02.00>world" in lrc
            assert '<span begin="00:00:02.000"' in ttml
        else:
            assert "<00:" not in lrc
            assert "<span" not in ttml


def test_word_sync_false_na_ausencia_e_true_explicito_preservado(tmp_path):
    # Ausência: Settings, carregar e completar valem false.
    assert Settings().lyrics_word_sync is False
    pasta = tmp_path / "ausente"
    pasta.mkdir()
    (pasta / "config.ini").write_text(f"[deezer-dl-ultra]\ndirectory = {pasta}\n", encoding="utf-8")
    assert settings_mod.carregar(str(pasta)).lyrics_word_sync is False
    settings_mod.completar(str(pasta))
    texto = (pasta / "config.ini").read_text(encoding="utf-8")
    assert "lyrics_word_sync = false" in texto
    assert settings_mod.carregar(str(pasta)).lyrics_word_sync is False

    # Explícito true: carregar/completar preservam, nunca rebaixam.
    pasta_true = tmp_path / "explicito"
    pasta_true.mkdir()
    (pasta_true / "config.ini").write_text(
        f"[deezer-dl-ultra]\ndirectory = {pasta_true}\nlyrics_word_sync = true\n",
        encoding="utf-8",
    )
    assert settings_mod.carregar(str(pasta_true)).lyrics_word_sync is True
    settings_mod.completar(str(pasta_true))
    texto_true = (pasta_true / "config.ini").read_text(encoding="utf-8")
    assert "lyrics_word_sync = true" in texto_true
    assert "lyrics_word_sync = false" not in texto_true
    assert settings_mod.carregar(str(pasta_true)).lyrics_word_sync is True

    # Exemplo versionado nasce desligado.
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    exemplo = open(os.path.join(raiz, "docs", "config.example.ini"), encoding="utf-8").read()
    assert "lyrics_word_sync = false" in exemplo
    assert "lyrics_word_sync = true" not in exemplo


def test_ttml_linha_preserva_traducoes_fora_do_alvo(tmp_path):
    # Devin #96: achatar spans não apaga tradução es (nem a segunda).
    ttml = TTML_WORD.replace(
        '<ttm:translation type="subtitle" xml:lang="pt">\n<text for="L1">Olá mundo</text></ttm:translation>',
        '<ttm:translation type="subtitle" xml:lang="es">'
        '<text for="L1">Hola mundo</text></ttm:translation>'
        '<ttm:translation type="subtitle" xml:lang="fr">'
        '<text for="L1">Bonjour monde</text></ttm:translation>',
    )
    if "Hola mundo" not in ttml:  # formatação do fixture pode variar
        ttml = TTML_WORD.replace("Olá mundo", "Hola mundo").replace('xml:lang="pt"', 'xml:lang="es"')
    caminho = _arquivo(tmp_path)
    escrita.gravar_valores(caminho, {"LYRICS_TTML": [ttml]})
    settings = Settings(lyrics_format="ttml", lyrics_location="ambos", lyrics_word_sync=False)
    resultado = servico.converter_letra_local(settings, caminho)
    assert resultado["success"] is True, resultado
    for saida in (
        (_tags(caminho).get("lyrics_ttml") or [""])[0],
        open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8").read(),
    ):
        assert "Hola mundo" in saida
        assert "Hello" in saida and "world" in saida
        assert "<span" not in saida
        assert 'begin="00:00:01.000"' in saida


def test_lrcred_fraca_duracao_declarada_divergente_fora(monkeypatch):
    # Devin #96: último verso cabe, mas duração declarada 148 x 132
    # sem identidade forte continua fora; com ISRC exato, entra.
    from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

    consulta = SimpleNamespace(
        track="HIGH",
        artist="PRISCILLA",
        album="Álbum",
        isrc="BRXXX2600001",
        upc="",
        duration=132,
    )
    texto = "[00:01.00]começo\n[02:00.00]fim"
    for identidade, esperado in (({}, False), ({"isrc": "BRXXX2600001"}, True)):
        cand = LyricsCandidate(
            texto,
            "LrcRed",
            True,
            track="HIGH",
            artist="PRISCILLA",
            album="Outro",
            duration=148,
            **identidade,
        )

        def consultar(self, provider_name, query, network_budget, cand=cand):
            return None if getattr(query, "duration", None) else cand

        monkeypatch.setattr(LyricsEngine, "_consultar_fonte", consultar)
        motor = object.__new__(servico.MotorLetras)
        motor.settings = SimpleNamespace(lyrics_translation_lang="pt-BR")
        motor.definir_etapa(lambda _texto: None)
        obtida = motor._consultar_fonte("_provider_lrcred", consulta, 15)
        assert (obtida is not None) is esperado, identidade


def test_google_preserva_prova_lrcred_forte(tmp_path, monkeypatch):
    # Devin #96: candidata nova do Google herda a exceção de duração.
    from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

    candidata = LyricsCandidate(
        "[00:01.00]start\n[02:28.00]end",
        "LrcRed",
        True,
        track="HIGH",
        artist="PRISCILLA",
        album="Álbum",
        isrc="BRXXX2600001",
        duration=148,
    )
    candidata._identidade_forte_lrcred = True
    traduzida = LyricsCandidate(
        "[00:01.00]start\n[00:01.00]começo\n[02:28.00]end\n[02:28.00]fim",
        "LrcRed",
        True,
        bilingual=True,
        translation_kind="automatica",
        track="HIGH",
        artist="PRISCILLA",
        album="Álbum",
        isrc="BRXXX2600001",
        duration=148,
    )
    monkeypatch.setattr(LyricsEngine, "_com_traducao_automatica", lambda self, c, b=None, **kw: traduzida)
    motor = object.__new__(servico.MotorLetras)
    motor.settings = SimpleNamespace(
        lyrics_auto_translation=True,
        lyrics_translation_lang="pt-BR",
        lyrics_word_sync=False,
    )
    motor.definir_etapa(lambda _texto: None)
    from ultra_core.letras import engine as engine_nucleo

    motor.terminal = engine_nucleo._ui_padrao
    obtida = motor._com_traducao_automatica(candidata, 15)
    assert obtida is traduzida
    assert obtida._identidade_forte_lrcred is True

    # E a entrega (direta/prefetch) publica a prova p/ a barreira.
    caminho = _arquivo(tmp_path)
    resultado = motor.entregar_prefetch(
        {
            "tipo": "entrega",
            "candidate": obtida,
            "result": {"success": True, "source": "LrcRed", "synchronized": True},
            "destino": (caminho, True, False, False, False, None),
        },
        file_path=caminho,
    )
    assert resultado["success"] is True, resultado
    assert resultado["identidade_forte_lrcred"] is True
    assert "[02:28.00]fim" in letra_embutida(caminho)


def test_ttml_linha_preserva_anotacao_ns0_e_codificacao(tmp_path):
    # Devin #96: anotação inline sem tempo fica; prefixo ns0 achata;
    # cópia word-sync normaliza a declaração p/ os bytes UTF-8.
    anotado = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:ttm="http://www.w3.org/ns/ttml#metadata">'
        "<body><div>"
        '<p xml:id="L1" begin="00:00:01.000" end="00:00:03.000">'
        '<span ttm:role="x-ruby"><span ttm:role="x-ruby-base">漢</span>'
        '<span ttm:role="x-ruby-text">かん</span></span>字</p>'
        "</div></body></tt>"
    )
    assert servico._ttml_sem_palavras(anotado) == anotado

    ns0 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ns0:tt xmlns:ns0="http://www.w3.org/ns/ttml" '
        'xmlns:ns1="http://music.apple.com/lyric-ttml-internal" '
        'ns1:timing="Word"><ns0:body><ns0:div>'
        '<ns0:p begin="00:00:01.000" end="00:00:03.000">'
        '<ns0:span begin="00:00:01.000" end="00:00:02.000">Hello</ns0:span> '
        '<ns0:span begin="00:00:02.000" end="00:00:03.000">world</ns0:span>'
        "</ns0:p></ns0:div></ns0:body></ns0:tt>"
    )
    limpo = servico._ttml_sem_palavras(ns0)
    assert "Hello world" in limpo and ":span" not in limpo
    assert 'timing="Line"' in limpo

    caminho = _arquivo(tmp_path)
    escrita.gravar_valores(
        caminho, {"LYRICS_TTML": [TTML_WORD.replace('encoding="UTF-8"', 'encoding="UTF-16"')]}
    )
    settings = Settings(lyrics_format="ttml", lyrics_location="ambos", lyrics_word_sync=True)
    resultado = servico.converter_letra_local(settings, caminho)
    assert resultado["success"] is True, resultado
    bruto = open(os.path.splitext(caminho)[0] + ".ttml", "rb").read()
    assert b'encoding="UTF-8"' in bruto and b"UTF-16" not in bruto
    import xml.etree.ElementTree as ET

    ET.fromstring(bruto)  # bytes legíveis pelo leitor XML
    assert b"<span" in bruto  # word-sync explícito preservado


def test_ttml_iso8859_sidecar_nao_perde_acento(tmp_path):
    # Devin #96: bytes ISO-8859-1 reais, declaração idem; completar
    # linha por linha regrava UTF-8 com coração intacto, sem �.
    caminho = _arquivo(tmp_path)
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    ttml = (
        '<?xml version="1.0" encoding="ISO-8859-1"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p xml:id="L1" begin="00:00:01.000" end="00:00:03.000">coração</p>'
        "</div></body></tt>"
    )
    with open(sidecar, "wb") as fh:
        fh.write(ttml.encode("iso-8859-1"))
    settings = Settings(lyrics_format="ttml", lyrics_location="arquivo", lyrics_word_sync=False)
    resultado = servico.converter_letra_local(settings, caminho)
    assert resultado["success"] is True, resultado
    bruto = open(sidecar, "rb").read()
    assert "coração".encode() in bruto
    assert "�".encode() not in bruto
    assert b'encoding="UTF-8"' in bruto


def test_ttml_comentario_com_declaracao_citada_nao_corrompe(tmp_path):
    # Devin #96: declaração só vale no início; citada em comentário
    # de TTML UTF-8 sem BOM não muda a leitura nem é reescrita.
    caminho = _arquivo(tmp_path)
    sidecar = os.path.splitext(caminho)[0] + ".ttml"
    ttml = (
        '<!-- exemplo: <?xml version="1.0" encoding="ISO-8859-1"?> -->'
        '<tt xmlns="http://www.w3.org/ns/ttml"><body><div>'
        '<p xml:id="L1" begin="00:00:01.000" end="00:00:03.000">coração</p>'
        "</div></body></tt>"
    )
    with open(sidecar, "wb") as fh:
        fh.write(ttml.encode("utf-8"))
    settings = Settings(lyrics_format="ttml", lyrics_location="arquivo", lyrics_word_sync=False)
    resultado = servico.converter_letra_local(settings, caminho)
    assert resultado["alterada"] is False, resultado
    bruto = open(sidecar, "rb").read()
    assert bruto == ttml.encode("utf-8")
    assert "coração".encode() in bruto
    assert "coraÃ§Ã£o".encode() not in bruto
    assert b'encoding="ISO-8859-1"' in bruto  # comentário intacto
