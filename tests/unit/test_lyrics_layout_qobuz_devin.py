"""Lyrics igual ao qobuz (foto 2026-12-27) + devin #38/#33.

Sem linha prévia ``[01/17] nome — estado`` sem cor repetindo o
bloco: painel, legenda específica, contagem, bloco de cada faixa
ao concluir na ordem da leva e resumo. TTML manual sincronizado
com aspas simples não é sobrescrito; nativa sem sincronia em
cache entra no fallback mesmo com o prazo da cascata vencido
(``only_synced_lyrics=false`` explícito).
"""

from __future__ import annotations

import os
import re
import time

import pytest

from deezer_dl import cli
from deezer_dl.configuracao.settings import Settings
from deezer_dl.letras import servico
from tests.unit.test_letras_so_sincronizadas_padrao import _arquivo, _faixa
from tests.unit.test_linhas_concisas_ajuda_lyrics import _cfg, _mp3, _sem_ansi

TTML_ASPAS_SIMPLES = (
    "<?xml version='1.0' encoding='UTF-8'?>"
    "<tt xmlns='http://www.w3.org/ns/ttml'><body><div>"
    "<p begin='00:00:01.000' end='00:00:03.000'>Meu verso</p>"
    "</div></body></tt>"
)


def test_lyrics_sem_linha_previa_bloco_uma_vez(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    for i in range(1, 4):
        _mp3(raiz / f"0{i}. Faixa{i}.mp3", titulo=f"Faixa{i}")
    codigo = cli.main(["lyrics", str(raiz), "--dry-run", "--max-workers", "3"])
    saida = _sem_ansi(capsys.readouterr().out)
    assert codigo == 0
    # Nenhuma linha prévia "[01/03] nome — estado" sem cor.
    assert not re.search(r"(?m)^\[\d+/\d+\] .* — (existente|dry-run|gravada|sem-)", saida)
    # Bloco de cada faixa uma vez só, na ordem da leva.
    posicoes = [saida.index(f"[{i:02d}/03]") for i in (1, 2, 3)]
    assert posicoes == sorted(posicoes)
    for i in (1, 2, 3):
        assert saida.count(f"Artista - Faixa{i}") == 1
    # Painel/legenda/contagem/resumo no desenho do qobuz.
    for trecho in (
        "Sincronia",
        "só letra sincronizada",
        "Tradução automática",
        "desligada no config: Google não entra",
        "letra inserida ou alterada",
        "atenção: letra não encontrada ou falha ao gravar",
        "3 arquivo(s) para verificar.",
        "Resumo",
        "Simulação concluída: nada foi gravado.",
    ):
        assert trecho in saida, trecho
    # Sem aviso solto de tradução antes do painel nem provedor no resumo.
    assert "tradução automática ligada" not in saida
    assert "letra(s) deste provedor" not in saida


def test_lyrics_pasta_vazia_conclusao_qobuz(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "vazia"
    raiz.mkdir()
    assert cli.main(["lyrics", str(raiz), "--dry-run"]) == 0
    saida = _sem_ansi(capsys.readouterr().out)
    assert "Nenhum arquivo de áudio encontrado na pasta." in saida
    assert "Resumo" not in saida


def test_ttml_aspas_simples_e_sincronizado_e_preservado(tmp_path):
    assert servico.texto_sincronizado(TTML_ASPAS_SIMPLES, "ttml")
    assert servico._letra_cabe_na_duracao(TTML_ASPAS_SIMPLES, 10)
    assert not servico._letra_cabe_na_duracao(TTML_ASPAS_SIMPLES.replace("00:00:01", "00:00:30"), 10)
    caminho = _arquivo(tmp_path)
    destino = os.path.splitext(caminho)[0] + ".ttml"
    with open(destino, "w", encoding="utf-8") as fh:
        fh.write(TTML_ASPAS_SIMPLES)
    settings = Settings(lyrics_format="ttml", lyrics_location="arquivo")
    resultado = servico.completar_letra(settings, _faixa(), caminho)
    assert resultado["ja_completa"] and not resultado["alterada"]
    with open(destino, encoding="utf-8") as fh:
        assert fh.read() == TTML_ASPAS_SIMPLES
    # Fallback nativo sem sincronia também não sobrescreve.
    nativo = servico.gravar_letra_nativa(
        Settings(lyrics_format="ttml", lyrics_location="arquivo", only_synced_lyrics=False),
        _faixa(),
        caminho,
        "verso plano",
        False,
        force=True,
    )
    assert not nativo["success"]
    with open(destino, encoding="utf-8") as fh:
        assert fh.read() == TTML_ASPAS_SIMPLES


def test_fallback_nativa_em_cache_apos_prazo_vencido(tmp_path, monkeypatch):
    """Devin #33: cascata expira, sincronizada em cache não se perde."""
    caminho = _arquivo(tmp_path)
    chamadas = []

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            chamadas.append(faixa_id)
            return "[00:01.00]verso do Deezer", True

    class MotorFake:
        def __init__(self):
            self.cache = {}

        def nativa_em_cache(self, faixa_id):
            return self.cache.get(faixa_id)

        def close(self):
            pass

    motor = MotorFake()
    monkeypatch.setattr(servico, "criar_motor", lambda settings, cliente=None: (motor, None))
    monkeypatch.setattr(servico, "TEMPO_MAXIMO_LETRA_S", 0.05)

    def cascata_expirada(settings, faixa, caminho_alvo, **kwargs):
        # A 1ª fonte (Deezer) já retornou a sincronizada p/ o cache
        # do motor; as demais estouram o prazo total.
        kwargs["engine"].cache[faixa.id] = ("[00:01.00]verso do Deezer", True)
        time.sleep(0.1)
        return {"success": False, "source": None, "error": "letra: tempo esgotado (0s)"}

    monkeypatch.setattr(servico, "buscar_e_gravar", cascata_expirada)
    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    resultado = servico.completar_letra(settings, _faixa(), caminho, cliente=Cliente())
    assert resultado["success"] and resultado["source"] == "Deezer"
    assert resultado["synchronized"]
    from deezer_dl.biblioteca.local import letra_embutida

    assert letra_embutida(caminho) == "[00:01.00]verso do Deezer"
    # Cache usado: nenhuma nova requisição depois do prazo.
    assert chamadas == []


def test_ttml_tempo_comentado_nao_e_sincronia():
    comentado = (
        "<tt><body><div><!-- <p begin='00:00:30.000'>x</p> --><p>verso sem tempos</p></div></body></tt>"
    )
    assert not servico.texto_sincronizado(comentado, "ttml")
    # Duração também ignora o tempo comentado.
    assert servico._letra_cabe_na_duracao(comentado, 10)
    ativo = comentado.replace("<!-- ", "").replace(" -->", "")
    assert servico.texto_sincronizado(ativo, "ttml")


def test_motor_proprio_fecha_mesmo_com_falha_na_gravacao(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    fechados = []

    class MotorFake:
        def nativa_em_cache(self, faixa_id):
            return "[00:01.00]verso", True

        def close(self):
            fechados.append("motor")

    monkeypatch.setattr(
        servico,
        "criar_motor",
        lambda settings, cliente=None: (
            MotorFake(),
            type("S", (), {"close": lambda self: fechados.append("sessao")})(),
        ),
    )
    monkeypatch.setattr(
        servico,
        "buscar_e_gravar",
        lambda *a, **k: {"success": False, "source": None},
    )

    def gravar_falha(*a, **k):
        raise OSError("pasta sem permissão de escrita")

    monkeypatch.setattr(servico, "gravar_letra_nativa", gravar_falha)

    class Cliente:
        pode_buscar_letra = True

        def buscar_letra(self, faixa_id):
            return "[00:01.00]verso", True

    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    with pytest.raises(OSError):
        servico.completar_letra(settings, _faixa(), caminho, cliente=Cliente())
    assert fechados == ["motor", "sessao"]


def test_ttml_cdata_nao_apaga_tempo_entre_blocos():
    # devin PR #39: <!-- dentro de CDATA é texto literal; os versos
    # cronometrados entre dois blocos continuam sincronia/duração.
    texto = (
        "<tt><body><div>"
        "<p><![CDATA[<!--]]></p>"
        "<p begin='00:00:30.000'>Verso</p>"
        "<p><![CDATA[-->]]></p>"
        "</div></body></tt>"
    )
    assert servico.texto_sincronizado(texto, "ttml")
    assert servico._letra_cabe_na_duracao(texto, 60.0)
    assert not servico._letra_cabe_na_duracao(texto, 10.0)


def test_ttml_tempo_so_em_comentario_ou_cdata_nao_e_sincronia():
    comentado = "<tt><body><!-- <p begin='00:00:01.000'>x</p> --></body></tt>"
    cdata = "<tt><body><p><![CDATA[<p begin='00:00:01.000'>x</p>]]></p></body></tt>"
    assert not servico.texto_sincronizado(comentado, "ttml")
    assert not servico.texto_sincronizado(cdata, "ttml")
    assert servico._letra_cabe_na_duracao(comentado, 1.0)


def test_ttml_malformado_cdata_citado_em_comentario():
    # devin PR #39: & sem escape cai no fallback; marcador CDATA
    # dentro de comentário não engole o verso cronometrado.
    texto = (
        "<tt><body><!-- exemplo <![CDATA[ -->"
        '<p begin="00:00:30.000"><![CDATA[Verso]]></p>'
        "<p>A & B</p></body></tt>"
    )
    assert servico.texto_sincronizado(texto, "ttml")
    assert servico._letra_cabe_na_duracao(texto, 60.0)
    assert not servico._letra_cabe_na_duracao(texto, 10.0)
