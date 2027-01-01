"""Layout da tradução nas tags: juntas (padrão) ou separadas.

Juntas: original e tradução intercalados no ``LYRICS``, mesmo
timestamp (campo canônico que os players leem), sem
``LYRICS-<LANG>`` duplicado. Separadas (opt-in, tradução invisível
na maioria dos players, que não leem ``LYRICS-<LANG>``):
``LYRICS`` só com o original sincronizado e ``LYRICS-<LANG>`` só
com a tradução. Compatibilidade ``lyrics_separate_translation``
true=separadas/false=juntas, com ``lyrics_translation_layout``
explícito vencendo. Matriz formato x local sem duplicar: TTML no
bloco próprio, sidecar ``.lrc`` intercalado nos dois layouts.
``--force`` migra o estado existente; sem force nada é reescrito
à toa. Alternativa, outro idioma e multivalor restante ficam.
"""

from __future__ import annotations

import os
import struct

from deezer_dl.biblioteca.local import _tags, letra_embutida
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import CHAVES_EXTRAS, Settings
from deezer_dl.letras import servico
from deezer_dl.tags.escrita import gravar_valores
from tests.unit.test_letras_so_sincronizadas_padrao import _arquivo, _faixa

MONO = "[00:01.00]Hello world\n[00:05.00]Goodbye world"
BILINGUE = "[00:01.000]Hello world\n[00:01.000]Ola mundo\n[00:05.000]Goodbye world\n[00:05.000]Adeus mundo"
TRADUCAO = "[00:01.000]Ola mundo\n[00:05.000]Adeus mundo"
ALTERNATIVA = "[00:01.000]Oi mundo\n[00:05.000]Tchau mundo"
OUTRO_IDIOMA = "[00:01.000]Hola mundo\n[00:05.000]Adios mundo"
DECLARADA = {"LYRICS_BILINGUAL": ["1"], "LYRICS_LANG": ["en+pt"]}


def _sem_rede(monkeypatch):
    class Motor:
        def fetch_and_inject(self, *args, **kwargs):
            return {"success": False, "source": None, "error": "sem rede"}

        def close(self):
            pass

    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (Motor(), None))


def _config(tmp_path, extra: str) -> str:
    pasta = str(tmp_path)
    with open(os.path.join(pasta, "config.ini"), "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {pasta}\n{extra}")
    return pasta


def test_padrao_juntas_tabela_exemplo_e_compat(tmp_path):
    settings = Settings()
    settings.validate()
    assert settings.lyrics_translation_layout == "juntas"
    assert settings.lyrics_separate_translation is False
    tabela = settings_mod.cfg_core.tabela_completa(CHAVES_EXTRAS)
    assert tabela["lyrics_translation_layout"].padrao == "juntas"
    assert tabela["lyrics_translation_layout"].opcoes == ("juntas", "separadas")
    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(raiz, "docs", "config.example.ini"), encoding="utf-8") as fh:
        exemplo = fh.read()
    assert "lyrics_translation_layout = juntas" in exemplo
    assert "maioria dos players" in exemplo
    # Legado sozinho manda; layout explícito vence os dois.
    assert (
        settings_mod.carregar(
            _config(tmp_path, "lyrics_separate_translation = true\n")
        ).lyrics_translation_layout
        == "separadas"
    )
    pasta2 = tmp_path / "b"
    pasta2.mkdir()
    carregado = settings_mod.carregar(
        _config(pasta2, "lyrics_translation_layout = juntas\nlyrics_separate_translation = true\n")
    )
    assert carregado.lyrics_translation_layout == "juntas"
    assert carregado.lyrics_separate_translation is False
    pasta3 = tmp_path / "c"
    pasta3.mkdir()
    carregado = settings_mod.carregar(
        _config(pasta3, "lyrics_translation_layout = separadas\nlyrics_separate_translation = false\n")
    )
    assert carregado.lyrics_translation_layout == "separadas"
    assert carregado.lyrics_separate_translation is True


def test_completar_e_set_preservam_escolha(tmp_path):
    pasta = _config(tmp_path, "lyrics_separate_translation = true\n")
    acrescentadas = settings_mod.completar(pasta)
    assert "lyrics_translation_layout" in acrescentadas
    with open(os.path.join(pasta, "config.ini"), encoding="utf-8") as fh:
        assert "lyrics_translation_layout = separadas" in fh.read()
    assert settings_mod.carregar(pasta).lyrics_translation_layout == "separadas"
    # config set num dos dois sincroniza o outro.
    settings_mod.definir("lyrics_separate_translation", "false", pasta)
    assert settings_mod.carregar(pasta).lyrics_translation_layout == "juntas"
    settings_mod.definir("lyrics_translation_layout", "separadas", pasta)
    carregado = settings_mod.carregar(pasta)
    assert carregado.lyrics_translation_layout == "separadas"
    assert carregado.lyrics_separate_translation is True


def test_juntas_force_remove_so_duplicata_exata(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [BILINGUE],
            "LYRICS-PT": [TRADUCAO, ALTERNATIVA],
            "LYRICS-ES": [OUTRO_IDIOMA],
            **DECLARADA,
        },
    )
    # Sem force: estado existente fica como está.
    assert servico.aplicar_layout_traducao(Settings(), caminho) is False
    assert _tags(caminho)["lyrics-pt"] == [TRADUCAO, ALTERNATIVA]
    # Force: sai só a duplicata exata; alternativa, multivalor
    # restante e outro idioma ficam; principal juntas intacta.
    assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is True
    tags = _tags(caminho)
    assert letra_embutida(caminho) == BILINGUE
    assert tags["lyrics-pt"] == [ALTERNATIVA]
    assert tags["lyrics-es"] == [OUTRO_IDIOMA]
    # Idempotente.
    assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is False


def test_juntas_force_sem_alternativa_remove_campo(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS-PT": [TRADUCAO], **DECLARADA})
    assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is True
    assert "lyrics-pt" not in _tags(caminho)
    assert letra_embutida(caminho) == BILINGUE


def test_separadas_force_separa_preservando_alternativa(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [BILINGUE], "LYRICS-PT": [ALTERNATIVA], "LYRICS-ES": [OUTRO_IDIOMA], **DECLARADA},
    )
    settings = Settings(lyrics_translation_layout="separadas")
    # Sem force não migra.
    assert servico.aplicar_layout_traducao(settings, caminho) is False
    assert letra_embutida(caminho) == BILINGUE
    assert servico.aplicar_layout_traducao(settings, caminho, force=True) is True
    tags = _tags(caminho)
    assert letra_embutida(caminho) == "[00:01.000]Hello world\n[00:05.000]Goodbye world"
    assert tags["lyrics-pt"] == [ALTERNATIVA, TRADUCAO]
    assert tags["lyrics-es"] == [OUTRO_IDIOMA]
    # Já separadas: force de novo não reescreve.
    assert servico.aplicar_layout_traducao(settings, caminho, force=True) is False


def test_mono_mais_campo_juntas_intercala_separadas_fica(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [MONO], "LYRICS-PT": [TRADUCAO]})
    separadas = Settings(lyrics_translation_layout="separadas")
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True) is False
    assert letra_embutida(caminho) == MONO
    # Juntas sobe p/ intercalada; campo exato só sai com force.
    assert servico.aplicar_layout_traducao(Settings(), caminho) is True
    assert letra_embutida(caminho) == BILINGUE
    assert _tags(caminho)["lyrics-pt"] == [TRADUCAO]
    assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is True
    assert "lyrics-pt" not in _tags(caminho)


def test_converter_sidecar_nos_dois_layouts(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    for layout, principal_esperada, tem_campo in (
        ("juntas", BILINGUE, False),
        ("separadas", MONO, True),  # principal preservada byte a byte
    ):
        pasta = tmp_path / layout
        pasta.mkdir()
        caminho = _arquivo(pasta)
        gravar_valores(caminho, {"LYRICS": [MONO]})
        with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
            fh.write(BILINGUE)
        settings = Settings(lyrics_translation_layout=layout)
        resultado = servico.completar_letra(settings, _faixa(), caminho)
        assert resultado["success"] and resultado["bilingual"], resultado
        assert letra_embutida(caminho) == principal_esperada
        tags = _tags(caminho)
        assert ("lyrics-pt" in tags) is tem_campo
        if tem_campo:
            assert tags["lyrics-pt"] == [TRADUCAO]


def test_matriz_arquivo_e_ttml_sem_campo_duplicado(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    # Separadas + só arquivo: sidecar intercalado, nenhuma tag.
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], **DECLARADA})
    settings = Settings(lyrics_translation_layout="separadas", lyrics_location="arquivo")
    resultado = servico.completar_letra(settings, _faixa(), caminho, force=True)
    assert resultado["success"], resultado
    with open(os.path.splitext(caminho)[0] + ".lrc", encoding="utf-8") as fh:
        assert fh.read().strip() == BILINGUE
    assert "lyrics-pt" not in _tags(caminho)
    assert letra_embutida(caminho) == BILINGUE  # fora da matriz: intacta
    # Separadas + TTML embutida: tradução no bloco TTML, sem campo.
    pasta2 = tmp_path / "ttml"
    pasta2.mkdir()
    caminho2 = _arquivo(pasta2)
    gravar_valores(caminho2, {"LYRICS": [MONO]})
    with open(os.path.splitext(caminho2)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(BILINGUE)
    settings2 = Settings(lyrics_translation_layout="separadas", lyrics_format="ttml")
    resultado2 = servico.completar_letra(settings2, _faixa(), caminho2)
    assert resultado2["success"], resultado2
    tags2 = _tags(caminho2)
    assert "Ola mundo" in (tags2.get("lyrics_ttml") or [""])[0]
    assert "lyrics-pt" not in tags2


def test_completar_force_migra_sem_rede(tmp_path, monkeypatch):
    _sem_rede(monkeypatch)
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS-PT": [TRADUCAO], **DECLARADA})
    # Juntas sem force: já completa, campo fica.
    resultado = servico.completar_letra(Settings(), _faixa(), caminho)
    assert resultado["ja_completa"] and not resultado["alterada"]
    assert "lyrics-pt" in _tags(caminho)
    # Force sem candidata: migra removendo a duplicata exata.
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"], resultado
    assert "lyrics-pt" not in _tags(caminho)
    assert letra_embutida(caminho) == BILINGUE
    # Separadas com force: separa principal e campo.
    settings = Settings(lyrics_translation_layout="separadas")
    resultado = servico.completar_letra(settings, _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"], resultado
    assert letra_embutida(caminho) == "[00:01.000]Hello world\n[00:05.000]Goodbye world"
    assert _tags(caminho)["lyrics-pt"] == [TRADUCAO]
    # E de volta p/ juntas com force.
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, force=True)
    assert resultado["success"] and resultado["alterada"], resultado
    assert letra_embutida(caminho) == BILINGUE
    assert "lyrics-pt" not in _tags(caminho)


def test_nativa_entrega_no_layout(tmp_path):
    pares = ((1000, "Hello world", "Ola mundo"), (5000, "Goodbye world", "Adeus mundo"))
    for layout, principal_esperada, tem_campo in (
        ("juntas", BILINGUE, False),
        ("separadas", "[00:01.000]Hello world\n[00:05.000]Goodbye world", True),
    ):
        pasta = tmp_path / layout
        pasta.mkdir()
        caminho = _arquivo(pasta)
        # Alternativa anterior preservada nos dois layouts.
        gravar_valores(caminho, {"LYRICS-PT": [ALTERNATIVA]})
        settings = Settings(lyrics_translation_layout=layout)
        resultado = servico.gravar_letra_nativa(
            settings, _faixa(), caminho, BILINGUE, True, force=True, bilingue=True, pares=pares
        )
        assert resultado["success"] and resultado["bilingual"], resultado
        assert letra_embutida(caminho) == principal_esperada
        valores = _tags(caminho).get("lyrics-pt") or []
        assert ALTERNATIVA in valores
        assert (TRADUCAO in valores) is tem_campo
        origem = servico.origem_letra(resultado)
        if tem_campo:
            assert "campo separado LYRICS-PT" in origem
        else:
            assert "mesmo campo LYRICS" in origem


def _flac(caminho):
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (44100 << 44) | (1 << 41) | ((16 - 1) << 36) | 44100
    streaminfo[10:18] = valor.to_bytes(8, "big")
    caminho.write_bytes(b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo))
    return str(caminho)


def _m4a(caminho):
    def box(tipo, payload):
        return struct.pack(">I", 8 + len(payload)) + tipo + payload

    caminho.write_bytes(box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b""))
    return str(caminho)


def test_flac_e_m4a_separadas_e_juntas(tmp_path):
    for nome, criar in (("a.flac", _flac), ("b.m4a", _m4a)):
        caminho = criar(tmp_path / nome)
        gravar_valores(caminho, {"LYRICS": [BILINGUE], **DECLARADA})
        settings = Settings(lyrics_translation_layout="separadas")
        assert servico.aplicar_layout_traducao(settings, caminho, force=True) is True
        assert letra_embutida(caminho) == "[00:01.000]Hello world\n[00:05.000]Goodbye world"
        assert _tags(caminho)["lyrics-pt"] == [TRADUCAO]
        assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is True
        assert letra_embutida(caminho) == BILINGUE
        assert "lyrics-pt" not in _tags(caminho)


def test_mp3_uslt_traducao_preservado(tmp_path):
    from mutagen.id3 import USLT
    from mutagen.mp3 import MP3

    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS-PT": [TRADUCAO], **DECLARADA})
    audio = MP3(caminho)
    audio.tags.add(USLT(encoding=3, lang="por", desc="LYRICS-PT", text=TRADUCAO))
    audio.save()
    # Juntas force remove o TXXX duplicado; USLT de tradução fica.
    assert servico.aplicar_layout_traducao(Settings(), caminho, force=True) is True
    quadros = MP3(caminho).tags.getall("USLT")
    assert any(getattr(q, "desc", "") == "LYRICS-PT" for q in quadros)
    assert letra_embutida(caminho) == BILINGUE


def test_word_sync_fica_no_campo_certo(tmp_path):
    ws = (
        "[00:01.000]<00:01.000>Hello <00:01.500>world\n"
        "[00:01.000]<00:01.000>Ola <00:01.500>mundo\n"
        "[00:05.000]Goodbye world\n[00:05.000]Adeus mundo"
    )
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [ws], **DECLARADA})
    separadas = Settings(lyrics_translation_layout="separadas", lyrics_word_sync=True)
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True)
    assert "<00:01.500>world" in letra_embutida(caminho)
    assert "Ola" not in letra_embutida(caminho)
    assert "<00:01.500>mundo" in _tags(caminho)["lyrics-pt"][0]
    juntas = Settings(lyrics_translation_layout="juntas", lyrics_word_sync=True)
    assert servico.aplicar_layout_traducao(juntas, caminho, force=True)
    assert "<00:01.500>mundo" in letra_embutida(caminho)
    assert "lyrics-pt" not in _tags(caminho)


def test_separadas_campo_com_exata_e_alternativa_nao_perde_traducao(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {"LYRICS": [BILINGUE], "LYRICS-PT": [ALTERNATIVA, TRADUCAO], **DECLARADA},
    )
    separadas = Settings(lyrics_translation_layout="separadas")
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True)
    assert letra_embutida(caminho) == MONO.replace("00:01.00", "00:01.000").replace("00:05.00", "00:05.000")
    assert _tags(caminho)["lyrics-pt"] == [ALTERNATIVA, TRADUCAO]


def test_separadas_force_repetido_nao_move_versos(tmp_path):
    mono4 = "[00:01.000]One\n[00:03.000]Two\n[00:05.000]Three\n[00:07.000]Four"
    trad4 = "[00:01.000]Um\n[00:03.000]Dois\n[00:05.000]Tres\n[00:07.000]Quatro"
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [mono4], "LYRICS-PT": [trad4], **DECLARADA})
    separadas = Settings(lyrics_translation_layout="separadas")
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True) is False
    assert letra_embutida(caminho) == mono4
    assert _tags(caminho)["lyrics-pt"] == [trad4]
    # Juntas a partir do mesmo estado intercala os quatro pares.
    juntas = Settings(lyrics_translation_layout="juntas")
    assert servico.aplicar_layout_traducao(juntas, caminho, force=True)
    assert "Two" in letra_embutida(caminho) and "Dois" in letra_embutida(caminho)
    assert "lyrics-pt" not in _tags(caminho)


def test_juntas_offset_diferente_nao_e_duplicata(tmp_path):
    caminho = _arquivo(tmp_path)
    com_offset = "[offset:+500]\n" + TRADUCAO
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS-PT": [com_offset], **DECLARADA})
    juntas = Settings(lyrics_translation_layout="juntas")
    servico.aplicar_layout_traducao(juntas, caminho, force=True)
    assert _tags(caminho)["lyrics-pt"] == [com_offset]


def test_juntas_tempos_distintos_alternativa_nao_mistura(tmp_path):
    intercalada = (
        "[00:01.000]Hello world\n[00:02.000]Ola mundo\n[00:05.000]Goodbye world\n[00:06.000]Adeus mundo"
    )
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [intercalada], "LYRICS-PT": [ALTERNATIVA], **DECLARADA})
    juntas = Settings(lyrics_translation_layout="juntas")
    assert servico.aplicar_layout_traducao(juntas, caminho, force=True)
    letra = letra_embutida(caminho)
    assert "Ola mundo" in letra and "Oi mundo" not in letra
    assert _tags(caminho)["lyrics-pt"] == [ALTERNATIVA]


def test_campo_outro_idioma_nao_bloqueia_upgrade(tmp_path):
    from deezer_dl.letras.servico import alvos_upgrade_bilingue

    caminho = _arquivo(tmp_path)
    gravar_valores(
        caminho,
        {
            "LYRICS": [MONO],
            "LYRICS-EN": [TRADUCAO],
            "LYRICS_SOURCE": ["LrcRed"],
            "LYRICS_BILINGUAL": ["0"],
            "LYRICS_LANG": ["en"],
            "LYRICS_TRANSLATION_KIND_LRC": ["nenhuma"],
        },
    )
    settings = Settings(lyrics_translation_lang="pt-BR")
    assert alvos_upgrade_bilingue(settings, caminho) != []


def test_separadas_campo_incompativel_importa_sidecar(tmp_path):
    caminho = _arquivo(tmp_path)
    incompativel = "[00:09.000]Outra coisa solta"
    gravar_valores(caminho, {"LYRICS": [MONO], "LYRICS-PT": [incompativel]})
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(BILINGUE)
    separadas = Settings(lyrics_translation_layout="separadas")
    resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
    assert resultado["success"] and resultado["alterada"], resultado
    valores = _tags(caminho)["lyrics-pt"]
    assert incompativel in valores and TRADUCAO in valores


def test_juntas_offset_zero_e_duplicata(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [BILINGUE], "LYRICS-PT": ["[offset:0]\n" + TRADUCAO], **DECLARADA})
    juntas = Settings(lyrics_translation_layout="juntas")
    assert servico.aplicar_layout_traducao(juntas, caminho, force=True)
    assert "lyrics-pt" not in _tags(caminho)


def test_separadas_tempos_proprios_force_nao_move_versos(tmp_path):
    mono4 = "[00:01.000]One\n[00:03.000]Two\n[00:05.000]Three\n[00:07.000]Four"
    trad4 = "[00:01.500]Um\n[00:03.500]Dois\n[00:05.500]Tres\n[00:07.500]Quatro"
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [mono4], "LYRICS-PT": [trad4], **DECLARADA})
    separadas = Settings(lyrics_translation_layout="separadas")
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True) is False
    assert letra_embutida(caminho) == mono4


def test_separadas_importa_sem_apagar_offset_original(tmp_path):
    caminho = _arquivo(tmp_path)
    original = "[offset:+250]\n" + MONO
    gravar_valores(caminho, {"LYRICS": [original], "LYRICS-PT": ["[00:09.000]Outra coisa solta"]})
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(BILINGUE)
    separadas = Settings(lyrics_translation_layout="separadas")
    resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
    assert resultado["success"] and resultado["alterada"], resultado
    assert "[offset:+250]" in letra_embutida(caminho)
    assert "[offset:+250]\n" + TRADUCAO in _tags(caminho)["lyrics-pt"]


def test_intercalada_alternativa_mesma_contagem_nao_confunde(tmp_path):
    intercalada = (
        "[00:01.000]Hello world\n[00:02.000]Ola mundo\n[00:05.000]Goodbye world\n[00:06.000]Adeus mundo"
    )
    alternativa4 = "[00:01.500]Oi\n[00:03.500]Mundo\n[00:05.500]Tchau\n[00:07.500]Mundo"
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [intercalada], "LYRICS-PT": [alternativa4], **DECLARADA})
    separadas = Settings(lyrics_translation_layout="separadas")
    assert servico.aplicar_layout_traducao(separadas, caminho, force=True)
    letra = letra_embutida(caminho)
    assert "Hello world" in letra and "Ola mundo" not in letra
    assert alternativa4 in _tags(caminho)["lyrics-pt"]


def test_separadas_importa_word_sync_do_sidecar(tmp_path):
    caminho = _arquivo(tmp_path)
    gravar_valores(caminho, {"LYRICS": [MONO], "LYRICS-PT": ["[00:09.000]Outra coisa solta"]})
    sidecar = (
        "[00:01.000]<00:01.100>Hello <00:01.450>world\n[00:01.000]Ola mundo\n"
        "[00:05.000]Goodbye world\n[00:05.000]Adeus mundo"
    )
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(sidecar)
    separadas = Settings(lyrics_translation_layout="separadas", lyrics_word_sync=True)
    resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
    assert resultado["success"] and resultado["alterada"], resultado
    assert "<00:01.450>world" in letra_embutida(caminho)
    assert TRADUCAO in _tags(caminho)["lyrics-pt"]


def test_separadas_word_sync_preserva_offset_e_marcas(tmp_path):
    sidecar = (
        "[00:01.000]<00:01.100>Hello <00:01.450>world\n[00:01.000]Ola mundo\n"
        "[00:05.000]Goodbye world\n[00:05.000]Adeus mundo"
    )
    for nome, principal, espera_marca in (
        ("offset", "[offset:+250]\n" + MONO, True),
        ("marcas", "[00:01.00]<00:01.10>Hello <00:01.45>world\n[00:05.00]Goodbye world", True),
    ):
        pasta = tmp_path / nome
        pasta.mkdir()
        caminho = _arquivo(pasta)
        gravar_valores(caminho, {"LYRICS": [principal], "LYRICS-PT": ["[00:09.000]Outra solta"]})
        with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
            fh.write(sidecar)
        separadas = Settings(lyrics_translation_layout="separadas", lyrics_word_sync=True)
        resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
        assert resultado["success"] and resultado["alterada"], resultado
        letra = letra_embutida(caminho)
        assert ("<00:01" in letra) is espera_marca
        if nome == "offset":
            assert "[offset:+250]" in letra
            assert any("[offset:+250]" in v for v in _tags(caminho)["lyrics-pt"])
        esperado = "[offset:+250]\n" + TRADUCAO if nome == "offset" else TRADUCAO
        assert esperado in _tags(caminho)["lyrics-pt"]


def test_separadas_word_sync_mescla_por_verso(tmp_path):
    caminho = _arquivo(tmp_path)
    principal = "[00:01.00]<00:01.10>Hello <00:01.45>world\n[00:05.00]Goodbye world"
    gravar_valores(caminho, {"LYRICS": [principal], "LYRICS-PT": ["[00:09.000]Outra solta"]})
    sidecar = (
        "[00:01.000]<00:01.100>Hello <00:01.450>world\n[00:01.000]Ola mundo\n"
        "[00:05.000]<00:05.100>Goodbye <00:05.450>world\n[00:05.000]Adeus mundo"
    )
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(sidecar)
    separadas = Settings(lyrics_translation_layout="separadas", lyrics_word_sync=True)
    resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
    assert resultado["success"] and resultado["alterada"], resultado
    letra = letra_embutida(caminho)
    assert "<00:01.10>Hello" in letra and "<00:05.100>Goodbye" in letra


def test_separadas_word_sync_pausa_nao_desalinha(tmp_path):
    caminho = _arquivo(tmp_path)
    principal = "[00:01.00]Hello world\n[00:03.00]\n[00:05.00]Goodbye world"
    gravar_valores(caminho, {"LYRICS": [principal], "LYRICS-PT": ["[00:09.000]Outra solta"]})
    sidecar = (
        "[00:01.000]<00:01.100>Hello <00:01.450>world\n[00:01.000]Ola mundo\n"
        "[00:05.000]<00:05.100>Goodbye <00:05.450>world\n[00:05.000]Adeus mundo"
    )
    with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
        fh.write(sidecar)
    separadas = Settings(lyrics_translation_layout="separadas", lyrics_word_sync=True)
    resultado = servico.converter_letra_local(separadas, caminho, somente_melhor=True)
    assert resultado["success"] and resultado["alterada"], resultado
    letra = letra_embutida(caminho)
    assert "[00:03.000]\n" in letra
    assert "[00:05.000]<00:05.100>Goodbye" in letra
