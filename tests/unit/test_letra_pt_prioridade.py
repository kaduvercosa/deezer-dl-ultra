"""Prioridade PT da letra: padrão pt-BR, hierarquia e upgrade.

Ausente no INI vale pt-BR (nativa pede Accept-Language pt-BR);
explícito/vazio preservados. Hierarquia: PT humana > PT
automática opt-in > EN humana > monolíngue; EN de detecção fraca
é reserva e não bloqueia LrcRed PT; existente es+en sobe sem
force; force nunca rebaixa; tags sinaliza o upgrade pendente.
"""

from __future__ import annotations

import importlib
import json
import os

import httpx
from ultra_core.letras.engine import LyricsCandidate, LyricsEngine

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import letra_embutida
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

PT_HUMANA = "\n".join(
    f"[00:{i:02d}.00]I love you and I need you tonight {i}\n"
    f"[00:{i:02d}.00]Eu te amo e eu preciso de você esta noite {i}"
    for i in range(1, 9)
)
EN_HUMANA = "\n".join(
    f"[00:{i:02d}.00]Te quiero y te necesito esta noche {i}\n"
    f"[00:{i:02d}.00]I love you and I need you tonight {i}"
    for i in range(1, 9)
)
MONO = "[00:01.00]Hello sem traducao\n[00:03.00]World sem traducao"


def _faixa() -> Faixa:
    return Faixa(id="42", titulo="Música", artista="Artista", album="Álbum", duracao_segundos=200)


def _arquivo(tmp_path, *, letra="", origem=""):
    caminho = str(tmp_path / "03. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho, _faixa(), qualidade_real="MP3 128kbps", letra=letra, letra_origem=origem)
    return caminho


def _candidata(texto, fonte, *, idioma, bilingue=True, tipo="humana"):
    return LyricsCandidate(texto, fonte, True, language=idioma, bilingual=bilingue, translation_kind=tipo)


def _motor(real, settings, provedores):
    motor = real.MotorLetras(settings=real.opcoes(settings), session=httpx.Client())
    for nome, candidata in provedores.items():
        setattr(motor, f"_provider_{nome}", lambda query, c=candidata: c)
    return motor


class _Nativo:
    pode_buscar_letra = True

    def __init__(self, texto, bilingue):
        self.texto, self.bilingue = texto, bilingue

    def buscar_letra_detalhada(self, faixa_id, idioma=None, prazo_s=None):
        self.idioma = idioma
        return self.texto, True, self.bilingue, ()

    def buscar_letra(self, faixa_id):
        return self.texto, True


def test_padrao_ausente_ptbr_explicita_e_vazio_preservados(tmp_path):
    pasta = str(tmp_path / "cfg")
    os.makedirs(pasta)
    # Ausente: padrão pt-BR.
    assert settings_mod.carregar(pasta, persistir=False).lyrics_translation_lang == "pt-BR"
    caminho = settings_mod.caminho_config(pasta)
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("[deezer-dl-ultra]\nlyrics_translation_lang = es\n")
    assert settings_mod.carregar(pasta, persistir=False).lyrics_translation_lang == "es"
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write("[deezer-dl-ultra]\nlyrics_translation_lang =\nlyrics_auto_translation = true\n")
    carregada = settings_mod.carregar(pasta, persistir=False)
    assert carregada.lyrics_translation_lang == ""  # vazio explícito preservado
    assert servico.idioma_alvo(carregada) == ""


def test_nativa_accept_language_ptbr_padrao():
    from deezer_dl.api.gateway import _accept_language

    assert _accept_language(Settings().lyrics_translation_lang) == "pt-BR"
    assert _accept_language("pt") == "pt-BR"
    assert _accept_language("") == ""  # vazio explícito: sem header
    assert _accept_language("es") == "es"


def test_en_humana_reserva_nao_bloqueia_lrcred_pt():
    real = importlib.reload(servico)
    motor = object.__new__(real.MotorLetras)
    motor.settings = real.opcoes(Settings())
    en = _candidata(EN_HUMANA, "LrcRed", idioma="es+en")
    pt = _candidata(PT_HUMANA, "LrcRed", idioma="en+pt")
    fraca = _candidata(
        "[00:01.00]Hola\n[00:01.00]Hello\n[00:03.00]Mundo\n[00:03.00]World",
        "LrcRed",
        idioma="unknown",
    )
    assert motor._acao_da_candidata(en, "_provider_lrcred", True, False) == "reserva"
    assert motor._acao_da_candidata(fraca, "_provider_lrcred", True, False) == "reserva"
    assert motor._acao_da_candidata(pt, "_provider_lrcred", True, True) == "entregar"


def test_existente_es_en_upgrade_pt_sem_force(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem = (
        "LrcRed · sincronizada · ES+EN · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=EN_HUMANA, origem=origem)
    assert real.alvos_upgrade_bilingue(settings, caminho) == [("lrc", "embutida", 5)]
    motor = _motor(real, settings, {"lrcred": _candidata(PT_HUMANA, "LrcRed", idioma="en+pt")})
    resultado = real.completar_letra(settings, _faixa(), caminho, cliente=_Nativo(MONO, False), engine=motor)
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == PT_HUMANA


def test_pt_automatica_optin_vence_en_humana_e_sem_optin_en_fica(tmp_path, monkeypatch):
    real = importlib.reload(servico)

    def google_fake(self, candidata, budget=None, on_provider=None):
        if candidata.bilingual or not self.settings.lyrics_auto_translation:
            return candidata  # mesmo portão opt-in do núcleo real
        return _candidata(PT_HUMANA, candidata.source, idioma="en+pt", tipo="automatica")

    monkeypatch.setattr(LyricsEngine, "_com_traducao_automatica", google_fake)
    origem = (
        "LrcRed · sincronizada · ES+EN · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    # Opt-in ligado: PT automática sobe sobre es+en sem force.
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_auto_translation=True)
    caminho = _arquivo(tmp_path, letra=EN_HUMANA, origem=origem)
    motor = _motor(real, settings, {"lrcred": _candidata(EN_HUMANA, "LrcRed", idioma="es+en")})
    resultado = real.completar_letra(settings, _faixa(), caminho, cliente=_Nativo(MONO, False), engine=motor)
    assert resultado["success"] and resultado["translation_kind"] == "automatica"
    assert letra_embutida(caminho) == PT_HUMANA
    # Opt-in desligado: EN humana existente fica (sem rebaixar).
    pasta2 = tmp_path / "sem-optin"
    pasta2.mkdir()
    settings2 = Settings(lyrics_providers="deezer,lrcred", lyrics_auto_translation=False)
    caminho2 = _arquivo(pasta2, letra=EN_HUMANA, origem=origem)
    motor2 = _motor(
        real, settings2, {"lrcred": _candidata(MONO, "LrcRed", idioma="en", bilingue=False, tipo="")}
    )
    resultado2 = real.completar_letra(
        settings2, _faixa(), caminho2, cliente=_Nativo(MONO, False), engine=motor2, force=True
    )
    assert not resultado2["alterada"]
    assert letra_embutida(caminho2) == EN_HUMANA  # sem rebaixar p/ monolíngue


def test_force_sem_rebaixar_pt_humana_por_en(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem = (
        "LrcRed · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(tmp_path, letra=PT_HUMANA, origem=origem)
    motor = _motor(real, settings, {"lrcred": _candidata(EN_HUMANA, "LrcRed", idioma="es+en")})
    resultado = real.completar_letra(
        settings, _faixa(), caminho, cliente=_Nativo(MONO, False), engine=motor, force=True
    )
    assert not resultado["alterada"]
    assert letra_embutida(caminho) == PT_HUMANA


def test_tags_sinaliza_upgrade_pt_sem_mexer_letra(tmp_path, monkeypatch, capsys):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    origem = (
        "LrcRed · sincronizada · ES+EN · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida"
    )
    caminho = _arquivo(raiz, letra=EN_HUMANA, origem=origem)
    escrita.gravar_valores(caminho, {"DEEZER_ID": ["42"]})
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["tags", str(raiz), "--offline", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["letra_upgrade_alvo"], dados
    assert letra_embutida(caminho) == EN_HUMANA  # tags só sinaliza
    assert cli.main(["tags", str(raiz), "--offline"]) == 0
    saida = capsys.readouterr().out
    assert "fora do alvo PT-BR" in saida and "dzdl lyrics" in saida


def test_ini_existente_sem_chave_usa_ptbr(tmp_path):
    pasta = str(tmp_path / "cfg2")
    os.makedirs(pasta)
    with open(settings_mod.caminho_config(pasta), "w", encoding="utf-8") as fh:
        fh.write("[deezer-dl-ultra]\nlyrics = true\n")
    assert settings_mod.carregar(pasta, persistir=False).lyrics_translation_lang == "pt-BR"


def test_unknown_pt_humana_nao_perde_para_automatica():
    real = importlib.reload(servico)
    origem = "LrcRed · sincronizada · UNKNOWN+PT · tradução humana · lrc/embutida"
    nivel = real.nivel_origem_registrada(origem, "lrc", "embutida")
    assert nivel is not None and nivel[0] == 2  # PT humana externa


def test_par_de_outra_saida_nao_torna_lrc_elegivel(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    origem = (
        "LrcRed · sincronizada · tradução humana · lrc/embutida; "
        "LrcRed · sincronizada · ES+EN · tradução humana · ttml/embutida"
    )
    caminho = _arquivo(tmp_path, letra=PT_HUMANA, origem=origem)
    alvos = real.alvos_upgrade_bilingue(settings, caminho)
    assert ("lrc", "embutida", 5) not in alvos


def test_lrc_ambos_es_en_com_ttml_e_elegivel(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred", lyrics_location="ambos")
    origem = (
        "LrcRed · sincronizada · ES+EN · tradução humana · lrc/ambos; "
        "LrcRed · sincronizada · tradução humana · ttml/embutida"
    )
    caminho = _arquivo(tmp_path, letra=EN_HUMANA, origem=origem)
    with open(str(tmp_path / "03. Música.lrc"), "w", encoding="utf-8") as fh:
        fh.write(EN_HUMANA)
    alvos = real.alvos_upgrade_bilingue(settings, caminho)
    assert ("lrc", "embutida", 5) in alvos
    assert ("lrc", "arquivo", 5) in alvos
