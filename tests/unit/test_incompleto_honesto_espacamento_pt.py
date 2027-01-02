"""Incompleto honesto, espaçamento e PT (foto do Eduardo, 2027-01-01).

Falha/falta marca ``[INCOMPLETE]`` e só sai com auditoria completa
provada (letra sincronizada/tags/COMMENT/capa/booklet/cover);
parcial nunca é ``Concluído`` completo no resumo/Atalho; motivo
FLAC_24 repetido agrega conciso; tradução alvo padrão pt-BR.
"""

from __future__ import annotations

import os

from deezer_dl.api.models import Faixa
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader as dl
from deezer_dl.downloads.qualidade import aviso_curto
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_existente_incompleto import CAPA_APPLE, _letra_fake
from tests.unit.test_modos import MP3

LETRA_SYNC = "[00:01.00] verso sincronizado"


def _faixa() -> Faixa:
    return Faixa(
        id="1",
        titulo="Faixa 1",
        artista="Art",
        album="Disco",
        album_id="a1",
        numero=1,
        total_faixas=1,
        total_faixas_album=1,
        ano=2026,
        data="2026-01-02",
        genero="Pop",
        generos=["Pop"],
    )


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        lyrics_translation_lang="",
        lyrics_auto_translation=False,
    )
    base.update(kwargs)
    return Settings(**base)


def _arquivo(pasta: str, faixa: Faixa, *, letra: bool = True, capa: bool = True) -> str:
    os.makedirs(pasta, exist_ok=True)
    caminho = os.path.join(pasta, "01. Faixa 1.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        faixa,
        qualidade_real="MP3 128kbps",
        capa=CAPA_APPLE if capa else None,
        capa_origem="Apple HQ 3000×3000" if capa else "",
        letra=LETRA_SYNC if letra else "",
        letra_origem="LRCLIB · sincronizada · lrc/embutida" if letra else "",
    )
    return caminho


def test_falha_marca_incomplete_e_sentinela(tmp_path):
    settings = _settings(tmp_path)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa)
    plano = dl.PlanoLote(faixas=[faixa], pasta=pasta)
    resultado = dl.ResultadoItem(faixa=faixa, caminho=caminho, erro="stream falhou")
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    marcada = os.path.join(str(tmp_path), "[INCOMPLETE] Art - Disco (2026)")
    assert plano.pasta == marcada and os.path.isdir(marcada)
    assert resultado.caminho.startswith(marcada + os.sep)
    sentinela = open(os.path.join(marcada, ".missing.txt"), encoding="utf-8").read()
    assert "\n1\n" in sentinela


def test_erro_letra_e_parcial_marca_e_atalho_incompleto(tmp_path):
    settings = _settings(tmp_path)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa, letra=False)
    plano = dl.PlanoLote(faixas=[faixa], pasta=pasta)
    resultado = dl.ResultadoItem(
        faixa=faixa,
        caminho=caminho,
        qualidade_real="MP3 128kbps",
        incompletude="letra não completou (RuntimeError)",
    )
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    assert resultado.estado == "parcial"
    assert "letra não completou" in resultado.detalhe_estado
    assert "[INCOMPLETE]" in plano.pasta
    atalho_mod.reiniciar()
    atalho_mod.registrar([resultado])
    resumo = atalho_mod.resumo_texto()
    assert "1 incompleto(s)" in resumo and "Incompleto:" in resumo
    assert '"ok": false' in atalho_mod.resumo_json()


def test_ausencia_letra_pasta_limpa_nao_marca(tmp_path):
    settings = _settings(tmp_path)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa, letra=False)
    plano = dl.PlanoLote(faixas=[faixa], pasta=pasta)
    resultado = dl.ResultadoItem(faixa=faixa, caminho=caminho, qualidade_real="MP3 128kbps")
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    assert resultado.estado == "" and plano.pasta == pasta


def test_cover_faltando_mantem_marcador_e_retry_fecha(tmp_path):
    settings = _settings(tmp_path)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "[INCOMPLETE] Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa)
    plano = dl.PlanoLote(faixas=[faixa], pasta=pasta)
    resultado = dl.ResultadoItem(faixa=faixa, caminho=caminho, qualidade_real="MP3 128kbps")
    # Sem capa p/ cover.jpg: booklet gera, cover falta -> marcador fica.
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], None)
    assert plano.pasta == pasta and plano.incompletudes == ["cover.jpg"]
    sentinela = open(os.path.join(pasta, ".missing.txt"), encoding="utf-8").read()
    assert "#incompleto:cover.jpg" in sentinela
    # Retry/complementação com capa: cover entra, auditoria fecha.
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    final = os.path.join(str(tmp_path), "Art - Disco (2026)")
    assert plano.pasta == final and os.path.isfile(os.path.join(final, "cover.jpg"))
    assert not os.path.exists(os.path.join(final, ".missing.txt"))


def test_comment_ausente_completa_preservando_nota(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _arquivo(str(tmp_path), faixa)
    # Só nota do dono: COMMENT técnico ausente é falta provada.
    escrita.gravar_valores(caminho, {"COMMENT": ["minha nota"]})
    assert not escrita.comentario_tecnico_presente(caminho)

    class Cliente:
        tem_arl = True

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            raise AssertionError("não devia rebaixar")

    resultado = dl.baixar_faixa(
        settings,
        Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado in ("existente completado", "existente preservado"), resultado.detalhe_estado
    assert "COMMENT" in resultado.detalhe_estado
    comentario = escrita.ler_comentario(caminho)
    assert escrita.comentario_tecnico_presente(caminho)
    assert "minha nota" in comentario


def test_motivo_flac24_conciso_e_agregado_no_atalho():
    aviso = (
        "fallback: 24b -> 16b · pedido Hi-Res (teto 24/192), entregue "
        "FLAC 16bit/44,1kHz · sem Hi-Res provado · motivo: FLAC_24 "
        "[causa não classificada pela resposta do Deezer] Media API "
        "não devolveu fonte de stream nem erro explicativo"
    )
    curto = aviso_curto(aviso, "FLAC 16bit/44,1kHz")
    assert curto == (
        "fallback: 24b -> 16b · pedido Hi-Res (teto 24/192) · "
        "sem Hi-Res provado · motivo: FLAC_24 sem fonte (causa não classificada)"
    )
    atalho_mod.reiniciar()
    resultados = [
        dl.ResultadoItem(
            faixa=Faixa(id=str(i), titulo=f"Faixa {i}", artista="Art"),
            caminho=f"/tmp/{i}.flac",
            qualidade_real="FLAC 16bit/44,1kHz",
            aviso=aviso,
        )
        for i in (1, 2)
    ]
    atalho_mod.registrar(resultados)
    resumo = atalho_mod.resumo_texto()
    assert resumo.count("FLAC_24 sem fonte") == 1
    assert "Faixa 1, Art — Faixa 2" in resumo or "Art — Faixa 1, Art — Faixa 2" in resumo


def test_pt_padrao_ausente_explicito_preservado(tmp_path):
    pasta = str(tmp_path / "cfg")
    os.makedirs(pasta)
    with open(os.path.join(pasta, "config.ini"), "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {tmp_path}\n")
    assert settings_mod.carregar(pasta).lyrics_translation_lang == "pt-BR"
    assert servico.idioma_alvo(Settings()) == "pt-BR"
    assert servico.opcoes(Settings()).lyrics_translation_lang == "pt-BR"
    # Explícito/vazio preservados: sem tradução pedida não vira PT.
    assert servico.idioma_alvo(Settings(lyrics_translation_lang="en")) == "en"
    assert servico.idioma_alvo(Settings(lyrics_translation_lang="")) == ""


def test_preview_nao_marca_e_retry_preview_desmarca(tmp_path):
    settings = _settings(tmp_path, preview=True)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa)
    plano = dl.PlanoLote(faixas=[faixa], pasta=pasta, preview=True)
    resultado = dl.ResultadoItem(faixa=faixa, caminho=caminho, erro="prévia falhou")
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    assert plano.pasta == pasta and os.path.isdir(pasta)
    # Marcada antiga de prévia fecha e desmarca no retry completo.
    marcada = os.path.join(str(tmp_path), "[INCOMPLETE] Art - Disco (2026)")
    os.rename(pasta, marcada)
    plano.pasta = marcada
    resultado.caminho = os.path.join(marcada, os.path.basename(caminho))
    resultado.erro = ""
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    assert plano.pasta == pasta and os.path.isdir(pasta)


def test_retry_booklet_gera_e_fecha(tmp_path):
    settings = _settings(tmp_path)
    faixa = _faixa()
    pasta = os.path.join(str(tmp_path), "[INCOMPLETE] Art - Disco (2026)")
    caminho = _arquivo(pasta, faixa)
    plano = dl.PlanoLote(
        faixas=[faixa],
        pasta=pasta,
        tipo_destino="retry",
        contexto="album:9",
        incompletudes=["booklet"],
    )
    resultado = dl.ResultadoItem(faixa=faixa, caminho=caminho, qualidade_real="MP3 128kbps")
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], CAPA_APPLE)
    final = os.path.join(str(tmp_path), "Art - Disco (2026)")
    assert plano.pasta == final
    assert any(nome.endswith("Tracklist.txt") for nome in os.listdir(final))
