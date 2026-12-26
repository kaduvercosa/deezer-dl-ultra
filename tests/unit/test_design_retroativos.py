"""Design retroativo igual qobuz/tidal: nome uma vez, diff, resumo."""

from ultra_core.ui.apresentacao import DiffCampo, juntar_blocos

from deezer_dl.ui.apresentacao import apresentacao
from deezer_dl.ui.retroativos import blocos_tags, diff_de_texto


def test_diff_texto_vira_estruturado():
    diff = diff_de_texto("GENRE: Unknown Genre -> MPB")
    assert isinstance(diff, DiffCampo)
    assert diff.campo == "GENRE"
    assert diff.antigos == ("Unknown Genre",)
    assert diff.novos == ("MPB",)
    assert diff_de_texto("COMMENT: slots atualizados (ordem canônica)")


def test_blocos_tags_nome_uma_vez_dedup_local_catalogo():
    ap = apresentacao("", largura=72)
    detalhes = {
        "Artista — Álbum": [
            ("01. Faixa.mp3", ["GENRE: Unknown Genre -> MPB", "DATE: (vazio) -> 2026-01-10"]),
            # Mesma faixa na etapa catálogo: não repete o bloco.
            ("01. Faixa.mp3", ["GENRE: Unknown Genre -> MPB", "ISRC: (vazio) -> BRXXX"]),
            ("02. Outra.mp3", ["GENRE: Unknown Genre -> MPB"]),
        ]
    }
    texto = juntar_blocos(
        *blocos_tags(
            ap,
            detalhes,
            total_verificados=27,
            nomes={"01. Faixa.mp3": "Artista - Faixa", "02. Outra.mp3": "Artista - Outra"},
        )
    )
    # Igual qobuz: [01/27] Artista - Título, sem [+] e sem caminho.
    assert "[01/27] ✓ Artista - Faixa" in texto
    assert "[02/27] ✓ Artista - Outra" in texto
    assert "[+]" not in texto
    assert "01. Faixa.mp3" not in texto
    assert "ÁLBUM" in texto
    assert "~ GENRE:" in texto
    assert "- Unknown Genre" in texto
    assert "+ MPB" in texto
    assert texto.count("Artista - Faixa") == 1


def test_blocos_tags_remocao_textual_nao_vira_diff_quebrado():
    ap = apresentacao("", largura=72)
    texto = juntar_blocos(
        *blocos_tags(
            ap,
            {"Artista — Álbum": [("01. Faixa.mp3", ["GENRE: removida (toggle)", "COMMENT: ordem canônica"])]},
        )
    )
    assert "GENRE: removida (toggle)" in texto
    assert "COMMENT: ordem canônica" in texto
    assert "~ G:" not in texto
