"""Letras só sincronizadas, sem exceção.

``only_synced_lyrics=true`` é o valor efetivo em Settings/tabela/
exemplo/assistente/doctor; ``false`` legado no config.ini, importado,
mutado ou por flag não reabre letra plana. Cascata e nativa sem
sincronia (e TTML sem tempos) não são gravadas nem em saída ausente
-- download, fila/retry/Atalho, retroativo e ``--force`` --, plain
existente só sobe com sincronizada válida (sem ela fica intacta) e
resumo/Atalho/COMMENT não fingem sucesso nem provedor sincronizado.
"""

from __future__ import annotations

import argparse
import os

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import CHAVES_EXTRAS, Settings
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

LETRA_SYNC = "[00:01.00] verso sincronizado"
LETRA_SEM_SYNC = "verso sem sincronia"


def _faixa() -> Faixa:
    return Faixa(id="42", titulo="Música", artista="Artista", album="Álbum", album_id="9", numero=3)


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


def _provedor_fake(monkeypatch, *, sincronizada: bool, fonte: str = "Genius"):
    """Cascata falsa com o mesmo contrato de descarte do serviço."""

    def buscar(settings, faixa, caminho, **kwargs):
        if kwargs.get("nivel_maximo_exclusivo") is not None:
            # Fake monolíngue nunca vence upgrade bilíngue estrito.
            return {
                "success": False,
                "source": fonte,
                "synchronized": True,
                "preservada_sem_rebaixar": True,
                "error": "letra existente preservada (sem bilíngue melhor)",
            }
        exigir = True  # regra absoluta, mesmo com false legado/mutado
        if exigir and not sincronizada:
            return {
                "success": False,
                "source": fonte,
                "synchronized": False,
                "descartada_sem_sincronia": True,
            }
        texto = LETRA_SYNC if sincronizada else LETRA_SEM_SYNC
        if settings.lyrics_location in ("arquivo", "ambos"):
            with open(os.path.splitext(caminho)[0] + ".lrc", "w", encoding="utf-8") as fh:
                fh.write(texto)
        if settings.lyrics_location in ("embutida", "ambos"):
            escrita.gravar_valores(caminho, {"LYRICS": [texto]})
        return {
            "success": True,
            "source": fonte,
            "synchronized": sincronizada,
            "lyrics_format": settings.lyrics_format,
            "lyrics_location": settings.lyrics_location,
        }

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar)


class _ClienteNativo:
    def __init__(self, texto: str, sincronizada: bool):
        self.texto = texto
        self.sincronizada = sincronizada

    def buscar_letra(self, faixa_id):
        return self.texto, self.sincronizada


def test_padrao_settings_tabela_e_exemplo():
    settings = Settings()
    assert settings.only_synced_lyrics is True
    assert settings.synced_lyrics is True
    assert settings.lyrics_auto_translation is False
    assert settings.lyrics_format == "lrc"
    assert settings.lyrics_location == "embutida"
    assert settings.lyrics_word_sync is False

    tabela = settings_mod.cfg_core.tabela_completa(CHAVES_EXTRAS)
    assert tabela["only_synced_lyrics"].padrao == "true"
    nomes = [chave.nome for chave in CHAVES_EXTRAS]
    assert len(nomes) == len(set(nomes))  # sem duplicar local/comum

    raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(raiz, "docs", "config.example.ini"), encoding="utf-8") as fh:
        exemplo = fh.read()
    assert "only_synced_lyrics = true" in exemplo
    assert "only_synced_lyrics = false" not in exemplo


def test_dedupe_com_chave_comum_do_nucleo_novo(monkeypatch):
    from ultra_core.configuracao import ChaveConfig

    extra = (ChaveConfig("only_synced_lyrics", "bool", "true"),)
    # Núcleo novo com a chave comum no mesmo padrão: extra some.
    monkeypatch.setattr(
        settings_mod.cfg_core,
        "CHAVES_COMUNS",
        (ChaveConfig("only_synced_lyrics", "bool", "true"),),
    )
    assert settings_mod._sem_duplicar_chave_comum(extra) == ()
    # Comum com padrão diferente: extra fica e o true vence.
    monkeypatch.setattr(
        settings_mod.cfg_core,
        "CHAVES_COMUNS",
        (ChaveConfig("only_synced_lyrics", "bool", "false"),),
    )
    assert settings_mod._sem_duplicar_chave_comum(extra) == extra
    # Núcleo antigo sem a chave: extra é quem garante a chave.
    monkeypatch.setattr(settings_mod.cfg_core, "CHAVES_COMUNS", ())
    assert settings_mod._sem_duplicar_chave_comum(extra) == extra


def test_opcoes_compatível_com_opcoesletra_antigo_e_novo(monkeypatch):
    # Assinatura instalada (pin antigo ou núcleo novo): não quebra.
    opcoes = servico.opcoes(Settings())
    if hasattr(opcoes, "only_synced_lyrics"):
        assert opcoes.only_synced_lyrics is True

    class Nova:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    # Sem o campo na assinatura, o kwarg não é passado.
    monkeypatch.setattr(servico, "OpcoesLetra", lambda **kwargs: kwargs)
    assert "only_synced_lyrics" not in servico.opcoes(Settings())

    class ComCampo:
        def __init__(self, only_synced_lyrics=False, **kwargs):
            self.only_synced_lyrics = only_synced_lyrics
            self.kwargs = kwargs

    monkeypatch.setattr(servico, "OpcoesLetra", ComCampo)
    assert servico.opcoes(Settings()).only_synced_lyrics is True
    assert servico.opcoes(Settings(only_synced_lyrics=False)).only_synced_lyrics is True
    assert Nova  # (classe de referência do contrato novo)


def test_completar_acrescenta_true_e_false_legado_nao_reabre(tmp_path):
    pasta = str(tmp_path / "cfg")
    os.makedirs(pasta)
    caminho = os.path.join(pasta, "config.ini")
    with open(caminho, "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {tmp_path}\n")
    settings_mod.completar(pasta)
    assert "only_synced_lyrics = true" in open(caminho, encoding="utf-8").read()
    assert settings_mod.carregar(pasta).only_synced_lyrics is True

    # False legado: completar não reescreve o arquivo à toa, mas o
    # valor efetivo é true e nada plain volta a ser aceito.
    pasta2 = str(tmp_path / "cfg2")
    os.makedirs(pasta2)
    caminho2 = os.path.join(pasta2, "config.ini")
    with open(caminho2, "w", encoding="utf-8") as fh:
        fh.write(f"[deezer-dl-ultra]\ndirectory = {tmp_path}\nonly_synced_lyrics = false\n")
    settings_mod.completar(pasta2)
    texto = open(caminho2, encoding="utf-8").read()
    assert "only_synced_lyrics = false" in texto
    assert "only_synced_lyrics = true" not in texto
    assert settings_mod.carregar(pasta2).only_synced_lyrics is True
    assert settings_mod.carregar(pasta2).synced_lyrics is True


def test_flag_only_synced_liga_na_sessao():
    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    args = cli._parser().parse_args(["dl", "x", "--only-synced-lyrics"])
    cli._aplicar_flags(args, settings)
    assert settings.only_synced_lyrics is True
    assert settings.synced_lyrics is True


def test_download_sem_sincronia_descartada_e_resumo_verdadeiro(tmp_path, monkeypatch):
    from deezer_dl.biblioteca.local import letra_embutida
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    _provedor_fake(monkeypatch, sincronizada=False)
    caminho = _arquivo(tmp_path)
    etapas: list[str] = []
    resultado = servico.completar_letra(
        Settings(),
        _faixa(),
        caminho,
        cliente=_ClienteNativo(LETRA_SEM_SYNC, False),
        etapa=etapas.append,
    )
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert resultado["alterada"] is False
    assert letra_embutida(caminho) == ""
    assert not os.path.isfile(os.path.splitext(caminho)[0] + ".lrc")
    # COMMENT/Atalho: nenhum provedor (muito menos sincronizado).
    assert servico.origem_letra(resultado) == ""
    assert not any("sincronizada" in etapa for etapa in etapas)
    assert "Genius" not in escrita.ler_comentario(caminho)
    assert "Deezer ·" not in escrita.ler_comentario(caminho)
    # Árvore/resumo: sem fingir sucesso.
    plano = PlanoLote(faixas=[_faixa()], pasta=str(tmp_path))
    item = ResultadoItem(faixa=_faixa(), caminho=caminho, letra_origem="")
    ramos = dict(cli._ramos_resultado(cli.padrao, Settings(), plano, item))
    assert ramos["Letras"] == "sem sincronizada"


def test_download_sincronizada_aceita_cascata_e_nativa(tmp_path, monkeypatch):
    from deezer_dl.biblioteca.local import letra_embutida

    _provedor_fake(monkeypatch, sincronizada=True, fonte="LRCLIB")
    caminho = _arquivo(tmp_path)
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, cliente=None)
    assert resultado["success"] is True
    assert resultado["synchronized"] is True
    assert LETRA_SYNC in letra_embutida(caminho)
    assert "LRCLIB · sincronizada" in servico.origem_letra(resultado)

    # Cascata sem resultado: nativa sincronizada entra.
    monkeypatch.setattr(servico, "buscar_e_gravar", lambda *a, **k: {"success": False, "source": None})
    caminho2 = str(tmp_path / "outra.mp3")
    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho2, _faixa(), qualidade_real="MP3 128kbps")
    resultado2 = servico.completar_letra(
        Settings(), _faixa(), caminho2, cliente=_ClienteNativo(LETRA_SYNC, True)
    )
    assert resultado2["success"] is True
    assert resultado2["source"] == "Deezer"
    assert LETRA_SYNC in letra_embutida(caminho2)


def test_false_legado_nao_aceita_sem_sincronia(tmp_path, monkeypatch):
    from deezer_dl.biblioteca.local import letra_embutida

    _provedor_fake(monkeypatch, sincronizada=False)
    caminho = _arquivo(tmp_path)
    settings = Settings(only_synced_lyrics=False, synced_lyrics=False)
    resultado = servico.completar_letra(settings, _faixa(), caminho, cliente=None)
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert letra_embutida(caminho) == ""
    assert servico.origem_letra(resultado) == ""


def test_existente_sem_sincronia_preservada_sem_force_e_com_force(tmp_path, monkeypatch):
    from deezer_dl.biblioteca.local import letra_embutida

    _provedor_fake(monkeypatch, sincronizada=False)
    # Manual (sem origem registrada): tenta upgrade sincronizado;
    # sem achar, mantém a existente sem apagar/rebaixar.
    caminho = _arquivo(tmp_path, letra=LETRA_SEM_SYNC)
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho, force=False)
    assert estado == "sem-sincronia"
    assert "mantida" in motivo
    assert letra_embutida(caminho) == LETRA_SEM_SYNC
    # --force relê a config atual (padrão só sincronizada), busca
    # sincronizada e, sem ela, mantém a existente reportando.
    estado, motivo = cli._processar_letra_arquivo(
        argparse.Namespace(),
        Settings(),
        caminho,
        force=True,
    )
    assert estado == "sem-sincronia"
    assert "mantida" in motivo
    assert letra_embutida(caminho) == LETRA_SEM_SYNC

    # Provedor sem sincronia registrado: upgrade tenta e descarta,
    # existente continua e o COMMENT não finge sincronizada.
    caminho2 = str(tmp_path / "02. Outra.mp3")
    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho2,
        _faixa(),
        qualidade_real="MP3 128kbps",
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/embutida",
    )
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho2, force=False)
    assert estado == "sem-sincronia"
    assert letra_embutida(caminho2) == LETRA_SEM_SYNC
    assert "sincronizada" not in escrita.ler_comentario(caminho2).split("Letra:")[-1]


def test_retroativo_ausente_so_sem_sincronia_reporta_descarte(tmp_path, monkeypatch):
    _provedor_fake(monkeypatch, sincronizada=False)
    caminho = _arquivo(tmp_path)
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), Settings(), caminho, force=False)
    assert estado == "sem-sincronia"
    assert "descartada" in motivo


def test_nativa_direta_sem_sincronia_e_ttml_sem_tempos_descartadas(tmp_path):
    caminho = _arquivo(tmp_path)
    resultado = servico.gravar_letra_nativa(Settings(), _faixa(), caminho, LETRA_SEM_SYNC, False)
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    from deezer_dl.biblioteca.local import letra_embutida

    assert letra_embutida(caminho) == ""

    # TTML sem tempos não entra mesmo rotulado sincronizado.
    settings_ttml = Settings(lyrics_format="ttml", lyrics_location="arquivo")
    resultado = servico.gravar_letra_nativa(settings_ttml, _faixa(), caminho, LETRA_SEM_SYNC, True)
    assert resultado["success"] is False
    assert not os.path.isfile(os.path.splitext(caminho)[0] + ".ttml")

    # False legado/mutado também não grava nativa plain.
    resultado = servico.gravar_letra_nativa(
        Settings(only_synced_lyrics=False, synced_lyrics=False),
        _faixa(),
        caminho,
        LETRA_SEM_SYNC,
        False,
    )
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert letra_embutida(caminho) == ""


def test_buscar_e_gravar_real_exige_pelo_padrao_e_prova_no_conteudo(tmp_path):
    import importlib

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path)
    antes = open(caminho, "rb").read()

    class MotorSemSync:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [LETRA_SEM_SYNC]})
            return {"success": True, "source": "Genius", "synchronized": False}

        def close(self):
            pass

    # Chamador sem exigir_sincronizada: o padrão manda e descarta.
    resultado = real.buscar_e_gravar(Settings(), _faixa(), caminho, engine=MotorSemSync())
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert open(caminho, "rb").read() == antes

    class MotorTtmlSemTempos:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            destino = os.path.splitext(caminho_motor)[0] + ".ttml"
            with open(destino, "w", encoding="utf-8") as fh:
                fh.write("<tt><body><p>verso sem tempos</p></body></tt>")
            return {"success": True, "source": "Genius", "synchronized": True}

        def close(self):
            pass

    settings_ttml = Settings(lyrics_format="ttml", lyrics_location="arquivo")
    resultado = real.buscar_e_gravar(settings_ttml, _faixa(), caminho, engine=MotorTtmlSemTempos())
    assert resultado["success"] is False
    assert resultado["descartada_sem_sincronia"] is True
    assert not os.path.isfile(os.path.splitext(caminho)[0] + ".ttml")


def test_indice_exibicao_igual_qobuz_e_nome_resumo_so_titulo():
    from deezer_dl.cli import _indice_exibicao, _nome_item_resumo
    from deezer_dl.cli.colecoes import indice_texto
    from deezer_dl.downloads.downloader import ResultadoItem

    # Atalho/coleções: posição/total do lote continua (interno).
    assert indice_texto(8, 1) == "[01/01]"
    # Faixa avulsa igual ao qobuz: [08/16] com total do álbum, [08]
    # sem total -- nunca [01/01] nem sufixo "(faixa 08 do álbum)".
    faixa8 = Faixa(
        id="8", titulo="Oitava", artista="Artista", numero=8, total_faixas_album=16, explicita=True
    )
    assert _indice_exibicao(faixa8, 1, 1, contexto="faixa") == "[08/16]"
    assert _indice_exibicao(Faixa(id="8", titulo="Oitava", numero=8), 1, 1, contexto="faixa") == "[08]"
    assert _nome_item_resumo(ResultadoItem(faixa=faixa8)) == "Oitava"
    # Álbum 1 disco e multi-disco.
    assert _indice_exibicao(Faixa(id="3", titulo="Terceira", numero=3, total_faixas=16), 3, 16) == "[03/16]"
    faixa_disco = Faixa(id="9", titulo="Nona", numero=5, disco=2, total_discos=2)
    assert _indice_exibicao(faixa_disco, 1, 1) == "[02.05]"
    # Playlist: posição/total da playlist.
    assert (
        _indice_exibicao(Faixa(id="1", titulo="Um", numero=1, total_faixas=20), 1, 20, contexto="playlist")
        == "[01/20]"
    )


def test_atalho_fila_um_item_faixa8_indice_coerente():
    from deezer_dl.cli.atalho import Emissor

    emissor = Emissor(intervalo=0)
    plano = emissor.registrar_plano(1)
    # Mesmo se um chamador passar o número do álbum (8) contra o
    # total da fila (1), a tela nunca mostra [08/01].
    emissor.etapa_item(plano, 8, 1, "Artista — Oitava", "Letra")
    telas = [texto for texto, _terminal in emissor._planos[plano].eventos[1]]
    assert telas and telas[0].startswith("[01/1]")
    assert "[08/01]" not in telas[0]


def test_letra_travada_timeout_total_e_resumo_verdadeiro(tmp_path, monkeypatch):
    import time

    from deezer_dl.biblioteca.local import letra_embutida

    # Provedor lento/travado: cascata respeita o teto reservando a
    # nativa; nativa travada também vence no teto total.
    monkeypatch.setattr(servico, "TEMPO_MAXIMO_LETRA_S", 0.6)
    monkeypatch.setattr(servico, "RESERVA_NATIVA_S", 0.2)

    def buscar_lento(settings, faixa, caminho, **kwargs):
        time.sleep(kwargs.get("tempo_maximo") or 0)
        return {"success": False, "source": None, "error": "letra: tempo esgotado"}

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar_lento)

    class ClienteTravado:
        def buscar_letra(self, faixa_id):
            time.sleep(5)
            return LETRA_SYNC, True

    caminho = _arquivo(tmp_path)
    inicio = time.monotonic()
    resultado = servico.completar_letra(Settings(), _faixa(), caminho, cliente=ClienteTravado())
    duracao = time.monotonic() - inicio
    assert duracao < 2.0  # teto total, sem travar o download
    assert resultado["success"] is False
    assert resultado["letra_tempo_esgotado"] is True
    assert resultado["alterada"] is False
    assert letra_embutida(caminho) == ""  # tardio não grava
    assert servico.origem_letra(resultado) == ""


def test_buscar_e_gravar_motor_travado_timeout_sem_publicar(tmp_path, monkeypatch):
    import importlib
    import time

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path)
    antes = open(caminho, "rb").read()

    class MotorTravado:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            time.sleep(5)
            escrita.gravar_valores(caminho_motor, {"LYRICS": [LETRA_SYNC]})
            return {"success": True, "source": "LRCLIB", "synchronized": True}

        def close(self):
            pass

    inicio = time.monotonic()
    resultado = real.buscar_e_gravar(Settings(), _faixa(), caminho, engine=MotorTravado(), tempo_maximo=0.3)
    assert time.monotonic() - inicio < 2.0
    assert resultado["success"] is False
    assert "tempo esgotado" in resultado["error"]
    assert open(caminho, "rb").read() == antes


LETRA_PT = (
    "[00:01.00] eu não sei o que você quer de mim\n"
    "[00:02.00] mas eu sei que o meu amor é para você\n"
    "[00:03.00] e quando você não está aqui comigo\n"
    "[00:04.00] eu fico sem saber o que fazer da vida"
)
LETRA_EN = (
    "[00:01.00] I don't know what you want from me\n"
    "[00:02.00] but I know that my love is for you\n"
    "[00:03.00] and when you are not here with me\n"
    "[00:04.00] I don't know what to do with my life"
)


def test_idioma_real_pt_nao_vira_en_e_unknown_nao_chuta():
    assert servico.idioma_real(LETRA_PT, "en") == "pt"
    assert servico.idioma_real(LETRA_PT, "unknown") == "pt"
    assert servico.idioma_real(LETRA_EN, "pt") == "en"
    assert servico.idioma_real("[00:01.00] oh oh oh", "unknown") == ""
    assert servico.idioma_real("[00:01.00] oh oh oh", "") == ""
    # Bilíngue declarado fica bilíngue.
    assert servico.idioma_real(LETRA_EN + "\n" + LETRA_PT, "en+pt") == "en+pt"
    # COMMENT/resumo: PT aparece PT, unknown some, EN+PT aparece.
    origem_pt = servico.origem_letra(
        {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}
    )
    assert "· PT" in origem_pt and "EN" not in origem_pt
    origem_unknown = servico.origem_letra(
        {"success": True, "source": "LRCLIB", "synchronized": True, "language": "unknown"}
    )
    assert "EN" not in origem_unknown and "PT" not in origem_unknown
    origem_bilingue = servico.origem_letra(
        {
            "success": True,
            "source": "Musixmatch",
            "synchronized": True,
            "language": "en+pt",
            "bilingual": True,
            "translation_kind": "humana",
        }
    )
    assert "EN+PT" in origem_bilingue


def test_buscar_e_gravar_corrige_idioma_e_uslt(tmp_path):
    import importlib

    from mutagen.id3 import USLT
    from mutagen.mp3 import MP3 as MutagenMP3

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path)
    # Tradução automática opt-in, habilitada explicitamente no teste:
    # letra PT rotulada EN não vira bilíngue EN+PT.
    settings = Settings(lyrics_auto_translation=True)
    assert settings.lyrics_auto_translation is True
    assert settings.lyrics_translation_lang == "pt-BR"

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [LETRA_PT]})
            audio = MutagenMP3(caminho_motor)
            audio.tags.delall("USLT")
            audio.tags.add(USLT(encoding=3, lang="eng", desc="", text=LETRA_PT))
            audio.save()
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "en"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(settings, _faixa(), caminho, engine=Motor())
    assert resultado["success"] is True
    assert resultado["language"] == "pt"
    assert "· PT" in real.origem_letra(resultado)
    audio = MutagenMP3(caminho)
    assert [q.lang for q in audio.tags.getall("USLT")] == ["por"]


def test_nativa_idioma_detectado_e_uslt_sem_chute(tmp_path):
    from mutagen.mp3 import MP3 as MutagenMP3

    caminho = _arquivo(tmp_path)
    resultado = servico.gravar_letra_nativa(Settings(), _faixa(), caminho, LETRA_PT, True)
    assert resultado["success"] is True
    assert resultado["language"] == "pt"
    audio = MutagenMP3(caminho)
    assert [q.lang for q in audio.tags.getall("USLT")] == ["por"]
    # Texto curto sem evidência: unknown/xxx, nunca EN.
    caminho2 = str(tmp_path / "curta.mp3")
    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho2, _faixa(), qualidade_real="MP3 128kbps")
    resultado2 = servico.gravar_letra_nativa(Settings(), _faixa(), caminho2, "[00:01.00] oh oh oh", True)
    assert resultado2["language"] == "unknown"
    audio2 = MutagenMP3(caminho2)
    assert [q.lang for q in audio2.tags.getall("USLT")] == ["xxx"]


def test_ttml_nativa_pt_sai_pt_br_e_en_unknown_sem_chute(tmp_path):
    settings = Settings(lyrics_format="ambos", lyrics_location="ambos")
    caminho = _arquivo(tmp_path)
    resultado = servico.gravar_letra_nativa(settings, _faixa(), caminho, LETRA_PT, True)
    assert resultado["success"] is True
    lado = open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8").read()
    assert 'xml:lang="pt-BR"' in lado and 'xml:lang="en"' not in lado
    from deezer_dl.biblioteca.local import _tags

    assert 'xml:lang="pt-BR"' in (_tags(caminho).get("lyrics_ttml") or [""])[0]
    # EN real sai en; curto/unknown omite o atributo, nunca en.
    caminho_en = str(tmp_path / "en.mp3")
    with open(caminho_en, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho_en, _faixa(), qualidade_real="MP3 128kbps")
    servico.gravar_letra_nativa(settings, _faixa(), caminho_en, LETRA_EN, True)
    assert 'xml:lang="en"' in open(os.path.splitext(caminho_en)[0] + ".ttml", encoding="utf-8").read()
    caminho_curto = str(tmp_path / "curto.mp3")
    with open(caminho_curto, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho_curto, _faixa(), qualidade_real="MP3 128kbps")
    servico.gravar_letra_nativa(settings, _faixa(), caminho_curto, "[00:01.00] oh oh oh", True)
    ttml_curto = open(os.path.splitext(caminho_curto)[0] + ".ttml", encoding="utf-8").read()
    assert "xml:lang" not in ttml_curto.split("<head>")[0]


def test_ttml_motor_pt_rotulado_en_corrigido_pt_br(tmp_path):
    caminho = _arquivo(tmp_path)
    settings = Settings(lyrics_format="ttml", lyrics_location="ambos")
    ttml_en = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en"><head><metadata>'
        '<ttm:translation xml:lang="en"/></metadata></head><body><div>'
        + "".join(
            f'<p begin="00:0{i}.000">{linha.split("] ", 1)[-1]}</p>'
            for i, linha in enumerate(LETRA_PT.splitlines(), 1)
        )
        + "</div></body></tt>"
    )

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS_TTML": [ttml_en]})
            with open(os.path.splitext(caminho_motor)[0] + ".ttml", "w", encoding="utf-8") as fh:
                fh.write(ttml_en)
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "en"}

        def close(self):
            pass

    import importlib

    real = importlib.reload(servico)
    resultado = real.buscar_e_gravar(settings, _faixa(), caminho, engine=Motor())
    assert resultado["success"] is True and resultado["language"] == "pt"
    lado = open(os.path.splitext(caminho)[0] + ".ttml", encoding="utf-8").read()
    # Raiz pt-BR; tradução do head preservada.
    assert '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="pt-BR">' in lado
    assert '<ttm:translation xml:lang="en"/>' in lado
    from deezer_dl.biblioteca.local import _tags

    assert 'xml:lang="pt-BR"' in (_tags(caminho).get("lyrics_ttml") or [""])[0]


def test_duracao_divergente_descartada_dentro_da_tolerancia_aceita(tmp_path):
    faixa = _faixa()
    faixa.duracao_segundos = 10
    longa = LETRA_PT.replace("[00:04.00]", "[00:40.00]")
    caminho = _arquivo(tmp_path)

    class Motor:
        def __init__(self, texto):
            self.texto = texto

        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            assert kw["duration"] == 10
            escrita.gravar_valores(caminho_motor, {"LYRICS": [self.texto]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    import importlib

    real = importlib.reload(servico)
    resultado = real.buscar_e_gravar(Settings(), faixa, caminho, engine=Motor(longa))
    assert resultado["success"] is False
    assert resultado["descartada_duracao_divergente"] is True
    from deezer_dl.biblioteca.local import letra_embutida

    assert letra_embutida(caminho).strip() == ""
    # Dentro da folga (último verso até duração+5s): aceita.
    dentro = LETRA_PT.replace("[00:04.00]", "[00:14.00]")
    resultado2 = real.buscar_e_gravar(Settings(), faixa, caminho, engine=Motor(dentro))
    assert resultado2["success"] is True
    # Nativa divergente também não grava.
    caminho2 = str(tmp_path / "nativa.mp3")
    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho2, faixa, qualidade_real="MP3 128kbps")
    nativa = real.gravar_letra_nativa(Settings(), faixa, caminho2, longa, True)
    assert nativa["success"] is False and nativa["descartada_duracao_divergente"] is True
    assert letra_embutida(caminho2).strip() == ""


def test_devin_force_preserva_letra_sem_sincronia_existente(tmp_path):
    # dl --force substitui o áudio antes da letra: se a rebusca só
    # acha sem sincronia (descartada sob o padrão), a anterior volta.
    from deezer_dl.biblioteca.local import letra_embutida
    from deezer_dl.downloads.downloader import baixar_faixa

    class Cliente:
        tem_arl = True
        pode_buscar_letra = True

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3 * 20, "MP3 128 kbps", ".mp3", "MP3"

        def buscar_letra(self, faixa_id):
            return LETRA_SEM_SYNC, False

    faixa = _faixa()
    pasta = str(tmp_path / "dl")
    settings = Settings(directory=pasta, quality=0, lyrics=False)
    primeiro = baixar_faixa(settings, Cliente(), faixa, pasta)
    escrita.gravar_valores(primeiro.caminho, {"LYRICS": [LETRA_SEM_SYNC]})
    settings_force = Settings(directory=pasta, quality=0, synced_lyrics=False)
    assert settings_force.only_synced_lyrics is True
    resultado = baixar_faixa(settings_force, Cliente(), faixa, pasta, forcar=True)
    assert letra_embutida(resultado.caminho).strip() == LETRA_SEM_SYNC
    assert "letra anterior mantida" in resultado.detalhe_estado


def test_devin_sem_login_nao_reserva_tempo_da_nativa(tmp_path, monkeypatch):
    # Prévia sem ARL: nativa não pode consultar o Deezer, então a
    # cascata usa o teto total inteiro (45s), sem reserva morta.
    import importlib

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path)
    tempos = []

    def cascata(settings, faixa, caminho_alvo, **kwargs):
        tempos.append(kwargs.get("tempo_maximo"))
        return {"success": False, "source": None}

    monkeypatch.setattr(real, "buscar_e_gravar", cascata)

    class ClienteSemLogin:
        pode_buscar_letra = False

        def buscar_letra(self, faixa_id):  # pragma: no cover - não chama
            raise AssertionError("nativa sem login não é consultada")

    real.completar_letra(Settings(), _faixa(), caminho, cliente=ClienteSemLogin())
    assert tempos and tempos[0] > 44


def test_devin_arvore_resumo_indice_pela_posicao_do_lote(tmp_path, capsys, monkeypatch):
    # Paralelo conclui fora de ordem: índice é a posição no lote,
    # não a ordem de conclusão ([02/02] antes de [01/02] na lista).
    from deezer_dl.downloads.downloader import ResultadoItem

    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    settings = Settings(directory=str(tmp_path))
    resultados = [
        ResultadoItem(
            faixa=Faixa(id="2", titulo="Segunda", artista="Artista", numero=2),
            caminho=str(tmp_path / "02.mp3"),
            qualidade_real="MP3 128kbps",
            posicao_lote=2,
        ),
        ResultadoItem(
            faixa=Faixa(id="1", titulo="Primeira", artista="Artista", numero=1),
            caminho=str(tmp_path / "01.mp3"),
            qualidade_real="MP3 128kbps",
            posicao_lote=1,
        ),
    ]
    cli._bloco_emitido = False
    cli._resumo_lote(cli._apresentacao(settings), "Álbum", "", str(tmp_path), resultados)
    saida = " ".join(capsys.readouterr().out.replace("│", " ").split())
    assert "[01/02] Primeira" in saida and "[02/02] Segunda" in saida
    assert saida.index("[01/02]") < saida.index("[02/02]")


def test_devin_ttml_hhmmss_e_embutido_na_duracao(tmp_path):
    import importlib

    real = importlib.reload(servico)
    # begin HH:MM:SS.mmm do renderizador do núcleo conta.
    assert real._letra_cabe_na_duracao('<p begin="00:02:20.000">verso</p>', 60) is False
    assert real._letra_cabe_na_duracao('<p begin="00:00:50.000">verso</p>', 60) is True
    # TTML só embutido divergente não publica.
    faixa = _faixa()
    faixa.duracao_segundos = 10
    caminho = _arquivo(tmp_path)
    ttml = '<tt xml:lang="pt-BR"><body><div><p begin="00:00:40.000">verso</p></div></body></tt>'

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS_TTML": [ttml]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    settings = Settings(lyrics_format="ttml", lyrics_location="embutida")
    resultado = real.buscar_e_gravar(settings, faixa, caminho, engine=Motor())
    assert resultado["success"] is False and resultado["descartada_duracao_divergente"] is True


def test_devin_divergente_tenta_outra_fonte(tmp_path):
    import importlib

    real = importlib.reload(servico)
    faixa = _faixa()
    faixa.duracao_segundos = 10
    caminho = _arquivo(tmp_path)
    longa = LETRA_PT.replace("[00:04.00]", "[00:40.00]")
    chamadas = []

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            chamadas.append(1)
            texto = longa if len(chamadas) == 1 else LETRA_PT
            fonte = "LRCLIB" if len(chamadas) == 1 else "Musixmatch"
            escrita.gravar_valores(caminho_motor, {"LYRICS": [texto]})
            return {"success": True, "source": fonte, "synchronized": True, "language": "pt"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(Settings(), faixa, caminho, engine=Motor())
    assert resultado["success"] is True and resultado["source"] == "Musixmatch"
    assert len(chamadas) == 2


def test_devin_previa_nao_sonda_duracao(tmp_path):
    caminho = _arquivo(tmp_path)
    escrita.gravar_valores(caminho, {"COMMENT": ["MP3 prévia 30s · 128 kbps"]})
    assert servico._duracao_faixa(_faixa(), caminho) is None


def test_devin_idioma_so_saida_pedida(tmp_path):
    import importlib

    real = importlib.reload(servico)
    caminho = _arquivo(tmp_path, letra=LETRA_EN)
    settings = Settings(lyrics_format="lrc", lyrics_location="arquivo")

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            with open(os.path.splitext(caminho_motor)[0] + ".lrc", "w", encoding="utf-8") as fh:
                fh.write(LETRA_PT)
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "en"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(settings, _faixa(), caminho, engine=Motor())
    # Idioma é o do sidecar novo (PT), não o da embutida antiga (EN).
    assert resultado["language"] == "pt"
    from deezer_dl.biblioteca.local import letra_embutida

    assert letra_embutida(caminho).strip() == LETRA_EN


def test_devin_force_sidecar_somente_leitura_nao_falha(tmp_path):
    from deezer_dl.downloads.downloader import baixar_faixa

    class Cliente:
        tem_arl = True
        pode_buscar_letra = True

        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3 * 20, "MP3 128 kbps", ".mp3", "MP3"

        def buscar_letra(self, faixa_id):
            return LETRA_SEM_SYNC, False

    faixa = _faixa()
    pasta = str(tmp_path / "dl")
    primeiro = baixar_faixa(Settings(directory=pasta, quality=0, lyrics=False), Cliente(), faixa, pasta)
    escrita.gravar_valores(primeiro.caminho, {"LYRICS": [LETRA_SEM_SYNC]})
    lado = os.path.splitext(primeiro.caminho)[0] + ".lrc"
    with open(lado, "w", encoding="utf-8") as fh:
        fh.write(LETRA_SEM_SYNC)
    os.chmod(lado, 0o444)
    try:
        # Local embutida (padrão): sidecar vizinho fora da config
        # não é regravado nem derruba o re-download.
        resultado = baixar_faixa(
            Settings(directory=pasta, quality=0, synced_lyrics=False),
            Cliente(),
            faixa,
            pasta,
            forcar=True,
        )
        assert not resultado.erro
    finally:
        os.chmod(lado, 0o644)


def test_devin_betterlyrics_qq_e_previa_com_duracao_do_comment(tmp_path):
    import importlib

    real = importlib.reload(servico)
    # Prévia com duração completa no COMMENT: usa a da faixa.
    caminho_previa = _arquivo(tmp_path)
    escrita.gravar(
        caminho_previa,
        Faixa(id="42", titulo="Música", artista="Artista", duracao_segundos=200),
        qualidade_real="MP3 prévia 30s · 128 kbps",
    )
    assert real._duracao_faixa(_faixa(), caminho_previa) == 200
    # BetterLyrics (QQ) divergente exclui betterlyrics e tenta outra.
    faixa = _faixa()
    faixa.duracao_segundos = 10
    caminho = str(tmp_path / "qq.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho, faixa, qualidade_real="MP3 128kbps")
    longa = LETRA_PT.replace("[00:04.00]", "[00:40.00]")
    chamadas = []

    class Motor:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            chamadas.append(1)
            if len(chamadas) == 1:
                escrita.gravar_valores(caminho_motor, {"LYRICS": [longa]})
                return {
                    "success": True,
                    "source": "BetterLyrics (QQ)",
                    "synchronized": True,
                    "language": "pt",
                    "embedded_lrc": True,
                }
            escrita.gravar_valores(caminho_motor, {"LYRICS": [LETRA_PT]})
            return {"success": True, "source": "LRCLIB", "synchronized": True, "language": "pt"}

        def close(self):
            pass

    resultado = real.buscar_e_gravar(Settings(), faixa, caminho, engine=Motor())
    assert resultado["success"] is True and len(chamadas) == 2
    # Regravada idêntica (flag embedded_lrc) também valida duração.
    caminho2 = str(tmp_path / "identica.mp3")
    with open(caminho2, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(caminho2, faixa, qualidade_real="MP3 128kbps", letra=longa)

    class MotorIdentico:
        def fetch_and_inject(self, caminho_motor, artista, titulo, album, **kw):
            escrita.gravar_valores(caminho_motor, {"LYRICS": [longa]})
            return {
                "success": True,
                "source": "LRCLIB",
                "synchronized": True,
                "language": "pt",
                "embedded_lrc": True,
            }

        def close(self):
            pass

    resultado2 = real.buscar_e_gravar(Settings(), faixa, caminho2, engine=MotorIdentico())
    assert resultado2["success"] is False and resultado2["descartada_duracao_divergente"] is True


def test_devin_arquivo_encurtado_usa_menor_duracao(tmp_path, monkeypatch):
    caminho = _arquivo(tmp_path)
    escrita.gravar(
        caminho,
        Faixa(id="42", titulo="Música", artista="Artista", duracao_segundos=200),
        qualidade_real="MP3 128 kbps",
    )

    class Info:
        length = 60.0

    class Audio:
        info = Info()

    monkeypatch.setattr("mutagen.File", lambda _caminho: Audio())
    assert servico._duracao_faixa(_faixa(), caminho) == 60
