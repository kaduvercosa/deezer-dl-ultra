"""Atalho anel, letra bilíngue no LYRICS e padrões de letra."""

from deezer_dl.cli.atalho import Emissor
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras.servico import intercalar_traducao_no_campo_principal, origem_letra


def test_padroes_letra():
    s = Settings()
    assert s.lyrics_auto_translation is False
    assert s.lyrics_format == "lrc"
    assert s.lyrics_location == "embutida"
    assert s.lyrics_word_sync is False


def test_anel_monotonico_acumula_planos():
    e = Emissor(intervalo=0)
    e.anel(0, 2)
    e.anel(2, 2)
    assert (e._anel_feito, e._anel_total) == (2000, 2000)
    e.anel(0, 1)
    e.anel(1, 1)
    assert (e._anel_feito, e._anel_total) == (3000, 3000)


def test_intercalar_traducao_mesmo_timestamp_sem_duplicar(tmp_path):
    from deezer_dl.biblioteca.local import letra_embutida
    from deezer_dl.tags.escrita import gravar_valores

    caminho = tmp_path / "faixa.mp3"
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    gravar_valores(
        str(caminho),
        {
            "LYRICS": ["[offset:+250]\n[00:01.00]Hola\n[00:05.06]Mundo"],
            "LYRICS-EN": ["[00:01.000]Hello\n[00:05.060]World"],
        },
    )
    assert intercalar_traducao_no_campo_principal(str(caminho))
    letra = letra_embutida(str(caminho))
    assert "[offset:+250]" in letra
    assert letra.index("Hola") < letra.index("Hello") < letra.index("Mundo")
    assert letra.count("Hello") == 1
    assert not intercalar_traducao_no_campo_principal(str(caminho))


def test_origem_letra_bilingue_comment():
    texto = origem_letra({"success": True, "source": "LRCLIB", "synchronized": True, "bilingual": True})
    assert "mesmo campo LYRICS" in texto
    assert "timestamps iguais" in texto
