"""Fatia E: existente incompleto completado com certeza + ``--force``.

Capa Deezer sobe p/ Apple provada (Deezer última opção, motivo
conciso), letra de provedor sem sincronia sobe p/ sincronizada sem
regressão, integridade (truncado/prévia/corrompido) rebaixa sem
perder o original em falha, tags faltantes completam sem trocar
valor presente, COMMENT duplicado deduplica mantendo notas 08 e
``--force`` em dl/tags/lyrics sobrescreve pela config atual.
"""

from __future__ import annotations

import argparse
import os

import pytest

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import ResultadoItem, baixar_faixa
from deezer_dl.downloads.existente import auditar_audio, capa_embutida_bytes
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

LETRA_SYNC = "[00:01.00] verso sincronizado"
LETRA_SEM_SYNC = "verso sem sincronia"


def _jpeg(largura: int, altura: int, marca: bytes = b"") -> bytes:
    """JPEG mínimo com SOF0 p/ dimensões legíveis sem Pillow."""
    sof = (
        b"\xff\xc0"
        + (17).to_bytes(2, "big")
        + b"\x08"
        + altura.to_bytes(2, "big")
        + largura.to_bytes(2, "big")
        + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    )
    return b"\xff\xd8" + sof + marca + b"\xff\xd9"


CAPA_APPLE = _jpeg(3000, 3000, b"apple")
CAPA_DEEZER = _jpeg(250, 250, b"deezer")
CAPA_CUSTOM = _jpeg(500, 500, b"custom")


def _faixa(**kwargs) -> Faixa:
    base = dict(
        id="42",
        titulo="Música",
        artista="Artista",
        album="Álbum",
        album_id="9",
        numero=3,
        total_faixas=16,
        total_faixas_album=16,
        ano=2026,
        data="2026-01-02",
        genero="Pop",
        generos=["Pop"],
        explicita=True,
        capa_url="https://exemplo/capa.jpg",
    )
    base.update(kwargs)
    return Faixa(**base)


def _settings(tmp_path, **kwargs) -> Settings:
    # Sem idioma alvo: estes testes isolam capa/tags/integridade;
    # upgrade monolíngue -> bilíngue tem suíte própria (fatia D).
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


def _existente(
    tmp_path,
    faixa: Faixa | None = None,
    *,
    capa: bytes | None = CAPA_APPLE,
    capa_origem: str = "Apple HQ 3000×3000",
    letra: str = LETRA_SYNC,
    letra_origem: str = "LRCLIB · sincronizada · lrc/embutida",
    nome: str = "03. Música.mp3",
) -> str:
    faixa = faixa or _faixa()
    caminho = str(tmp_path / nome)
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        faixa,
        qualidade_real="MP3 128kbps",
        capa=capa,
        capa_origem=capa_origem,
        letra=letra,
        letra_origem=letra_origem,
    )
    return caminho


class _Cliente:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def __init__(self, *, erro_stream: str = "", conteudo: bytes | None = None):
        self.streams = 0
        self.erro_stream = erro_stream
        self.conteudo = conteudo

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        self.streams += 1
        if self.erro_stream:
            raise RuntimeError(self.erro_stream)
        return self.conteudo or MP3, "MP3", ".mp3", "MP3 128kbps"

    def baixar_capa(self, url):
        return CAPA_DEEZER


def _letra_fake(monkeypatch, *, sincronizada: bool = True, fonte: str = "LRCLIB"):
    import deezer_dl.letras.servico as servico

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
        if kwargs.get("exigir_sincronizada") and not sincronizada:
            return {"success": False, "source": fonte, "descartada_sem_sincronia": True}
        texto = LETRA_SYNC if sincronizada else LETRA_SEM_SYNC
        local = getattr(settings, "lyrics_location", "embutida")
        if local in ("arquivo", "ambos"):
            ext = ".ttml" if getattr(settings, "lyrics_format", "lrc") == "ttml" else ".lrc"
            with open(caminho.rsplit(".", 1)[0] + ext, "w", encoding="utf-8") as fh:
                fh.write(texto)
        if local in ("embutida", "ambos"):
            escrita.gravar_valores(caminho, {"LYRICS": [texto]})
        return {
            "success": True,
            "source": fonte,
            "synchronized": sincronizada,
            "lyrics_format": "lrc",
            "lyrics_location": local,
        }

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar)


def test_existente_integro_completo_nao_rebaixa_e_idempotente(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    cliente = _Cliente(erro_stream="não devia rebaixar")
    resultado = baixar_faixa(
        settings,
        cliente,
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado == "existente completo", resultado.detalhe_estado
    assert cliente.streams == 0
    antes = open(caminho, "rb").read()
    de_novo = baixar_faixa(
        settings,
        cliente,
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert de_novo.estado == "existente completo"
    assert open(caminho, "rb").read() == antes


def test_capa_deezer_troca_por_apple_provada(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, capa=CAPA_DEEZER, capa_origem="Deezer 250×250")
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert "capa Deezer 250×250 → Apple HQ 3000×3000" in resultado.detalhe_estado
    assert capa_embutida_bytes(caminho) == CAPA_APPLE
    comentario = escrita.ler_comentario(caminho)
    assert comentario.count("Capa embutida: Apple HQ") == 1
    assert "\nCapa:" not in comentario


def test_apple_sem_prova_mantem_deezer_e_resume_motivo(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, capa=CAPA_DEEZER, capa_origem="Deezer 250×250")
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_DEEZER,
        capa_origem="Deezer (Apple: sem correspondência provada)",
        destino_reservado=caminho,
    )
    # Ausência de prova Apple não é falha eterna: preservado com
    # motivo/ação, fora de sentinela/retry/código 1 (sonda fase 2).
    assert resultado.estado == "existente preservado"
    assert "sem correspondência provada" in resultado.detalhe_estado
    assert "ação:" in resultado.detalhe_estado


def test_capa_desconhecida_mantida_sem_force_e_trocada_com_force(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, capa=CAPA_CUSTOM, capa_origem="")
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    # Manual preservada: fora do loop de retry, com ação no detalhe.
    assert resultado.estado == "existente preservado"
    assert "preservado capa sem origem" in resultado.detalhe_estado
    assert capa_embutida_bytes(caminho) == CAPA_CUSTOM
    forcado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
        forcar=True,
    )
    assert forcado.estado in ("existente completado", "existente incompleto")
    assert capa_embutida_bytes(caminho) == CAPA_APPLE


def test_letra_provedor_sem_sincronia_troca_por_sincronizada(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=True)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/embutida",
    )
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert "letra" in resultado.detalhe_estado
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)
    assert "LRCLIB · sincronizada" in escrita.ler_comentario(caminho)


def test_letra_sincronizada_nao_regride_nem_com_force(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=False, fonte="Genius")
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
        forcar=True,
    )
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)
    assert resultado.estado == "existente completado"
    assert "letra sincronizada mantida" in resultado.detalhe_estado


def test_letra_manual_sem_sincronia_sobe_por_sincronizada(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=True)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, letra=LETRA_SEM_SYNC, letra_origem="")
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    # Plana manual + sincronizada na cascata: download existente
    # incompleto completa trocando pela sincronizada, sem --force.
    assert resultado.estado == "existente completado"
    assert "letra LRCLIB" in resultado.detalhe_estado
    estado, _fonte = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=True)
    assert estado in ("gravada", "existente")
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)


def test_previa_sem_marca_e_truncado_rebaixam(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa(duracao_segundos=200)
    caminho = _existente(tmp_path, faixa)
    # Substituto com a duração do catálogo (frames MP3 ~26ms cada).
    cliente = _Cliente(conteudo=(b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8000)
    resultado = baixar_faixa(
        settings,
        cliente,
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert cliente.streams == 1
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert "prévia/truncado" in resultado.detalhe_estado
    # Tamanho do catálogo denuncia truncado mesmo sem duração.
    faixa_tamanho = _faixa(filesize_mp3_128=10_000_000)
    auditoria = auditar_audio(settings, faixa_tamanho, caminho)
    assert auditoria.estado == "truncado"
    assert "tamanho" in auditoria.motivo


def test_corrompido_nao_completo_e_falha_mantem_original(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = str(tmp_path / "03. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(b"isto nao e audio")
    from deezer_dl.nucleo.exceptions import DownloadError

    with pytest.raises(DownloadError, match="corrompido.*original mantido"):
        baixar_faixa(
            settings,
            _Cliente(erro_stream="rede caiu"),
            faixa,
            str(tmp_path),
            capa=CAPA_APPLE,
            capa_origem="Apple HQ 3000×3000",
            destino_reservado=caminho,
        )
    assert open(caminho, "rb").read() == b"isto nao e audio"
    # Com rede, rebaixa e substitui.
    ok = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert not ok.erro and ok.estado == "existente completado"


def test_tags_faltantes_completam_sem_trocar_valor_presente(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa_sem = _faixa(genero="", generos=[], data="", ano=None, titulo="Título editado")
    caminho = _existente(tmp_path, faixa_sem)
    faixa = _faixa()
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    from deezer_dl.biblioteca.local import _tags

    tags = _tags(caminho)
    assert tags["title"] == ["Título editado"]
    assert tags["genre"] == ["Pop"]
    assert tags["date"] == ["2026-01-02"]


def test_comment_duplicado_deduplica_mantendo_notas_08(tmp_path):
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    from mutagen.id3 import COMM
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    quadro = audio.tags.getall("COMM")[0]
    texto = str(quadro.text[0])
    duplicado = texto + "\nCapa: Apple HQ 3000×3000\nNota minha\nNota minha"
    quadro.text = [duplicado, duplicado]
    audio.tags.add(COMM(encoding=3, lang="por", desc="outra", text=duplicado))
    audio.save()
    escrita.completar_tags_faltantes(caminho, faixa, qualidade_real="MP3 128kbps")
    comentario = escrita.ler_comentario(caminho)
    assert comentario.count("Capa embutida:") == 1
    assert "\nCapa:" not in comentario
    assert comentario.count("Nota minha") == 1
    audio = MutagenMP3(caminho)
    textos = [str(q.text[0]) for q in audio.tags.getall("COMM")]
    assert len(textos) == 1
    # Idempotente.
    escrita.completar_tags_faltantes(caminho, faixa, qualidade_real="MP3 128kbps")
    assert escrita.ler_comentario(caminho) == comentario


def test_resumo_item_indice_nome_estado_sem_caminho(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setenv("NO_COLOR", "1")
    settings = _settings(tmp_path)
    faixas = [_faixa(id=str(i), numero=i, titulo="Música" if i == 3 else f"Faixa {i}") for i in range(1, 17)]
    resultados = [
        ResultadoItem(
            faixa=faixa,
            caminho=str(tmp_path / "03. Música.mp3"),
            pulada=True,
            qualidade_real="MP3 128kbps",
            estado="existente incompleto" if faixa.numero == 3 else "existente completo",
            detalhe_estado=(
                "restante capa Deezer (Apple: sem prova); ação: dl --force" if faixa.numero == 3 else ""
            ),
        )
        for faixa in faixas
    ]
    cli._bloco_emitido = False
    cli._resumo_lote(cli._apresentacao(settings), "Álbum", "", str(tmp_path), resultados)
    saida = capsys.readouterr().out
    plano_texto = " ".join(saida.replace("│", " ").split())
    # Item só título (qobuz): sem artista/[E]; estado no detalhe.
    assert "[03/16] Música — incompleto" in plano_texto
    assert "Música - Artista" not in plano_texto
    for extra in ("Completados", "Preservados", "Incompletos", "Corrompidos"):
        assert extra not in plano_texto
    assert "incompleto · capa Deezer" in plano_texto
    assert "sem prova" in plano_texto
    assert "[+]" not in saida
    assert str(tmp_path) not in plano_texto.split("Itens:")[-1]


def test_atalho_completado_incompleto_sem_falso_sucesso():
    from deezer_dl.cli import atalho

    atalho._CONTAGEM.update({"baixadas": 0, "existentes": 0, "falhas": 0, "completados": 0, "incompletos": 0})
    atalho._ITENS.clear()
    atalho.registrar(
        [
            ResultadoItem(
                faixa=_faixa(),
                pulada=True,
                estado="existente completado",
                detalhe_estado="completado capa Apple HQ",
            ),
            ResultadoItem(
                faixa=_faixa(id="43", titulo="Outra"),
                pulada=True,
                estado="existente incompleto",
                detalhe_estado="restante letra sem sincronia; ação: lyrics --force",
            ),
        ]
    )
    texto = atalho.resumo_texto()
    assert "1 completado(s)" in texto and "1 incompleto(s)" in texto
    assert "Completado: Artista — Música" in texto
    assert "Incompleto: Artista — Outra" in texto
    assert "lyrics --force" in texto


def test_dl_force_rebaixa_pela_config_atual(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, capa=CAPA_DEEZER, capa_origem="Deezer 250×250")
    cliente = _Cliente()
    resultado = baixar_faixa(
        settings,
        cliente,
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
        forcar=True,
    )
    assert cliente.streams == 1
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert capa_embutida_bytes(caminho) == CAPA_APPLE
    # Parser: --force existe nos três comandos.
    parser = cli._parser()
    for argv in (["dl", "42", "--force"], ["tags", "--force"], ["lyrics", "--force"]):
        args = parser.parse_args(argv)
        assert args.force is True


def test_tags_force_completa_capa_comment_e_offline_deduplica(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    faixa_sem = _faixa(genero="", generos=[], data="", ano=None)
    caminho = _existente(raiz, faixa_sem, capa=CAPA_DEEZER, capa_origem="Deezer 250×250")
    from mutagen.id3 import COMM
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    quadro = audio.tags.getall("COMM")[0]
    quadro.text = [str(quadro.text[0]) + "\nNota minha\nNota minha"]
    audio.tags.add(COMM(encoding=3, lang="por", desc="outra", text=str(quadro.text[0])))
    audio.save()

    class ClienteTags(_Cliente):
        def faixa(self, faixa_id):
            return _faixa()

        def album_info(self, album_id):
            return None

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: ClienteTags())
    # Capa Apple provada entra pelo caminho real de busca de capa.
    import deezer_dl.downloads.capa as capa_mod

    async def capa_apple(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "https://exemplo/apple.jpg", "Apple HQ 3000×3000", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", capa_apple)
    monkeypatch.setattr(ClienteTags, "baixar_capa", lambda self, url: CAPA_APPLE, raising=False)
    assert cli.main(["tags", str(raiz), "--force"]) == 0
    saida = capsys.readouterr().out
    assert "COVER" in saida or "Capas" in saida
    assert capa_embutida_bytes(caminho) == CAPA_APPLE
    comentario = escrita.ler_comentario(caminho)
    assert comentario.count("Nota minha") == 1
    assert "Apple HQ" in comentario
    from deezer_dl.biblioteca.local import _tags

    assert _tags(caminho)["genre"] == ["Pop"]


def test_lyrics_force_sem_sincronizado_mantem_e_resume_motivo(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=False, fonte="Genius")
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=True)
    assert estado == "existente"
    assert "sincronizada" in motivo
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)
    # Sem sincronia de provedor e nenhum sincronizado: motivo conciso.
    caminho2 = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/embutida",
        nome="04. Outra.mp3",
    )
    estado2, motivo2 = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho2, force=False)
    assert estado2 == "sem-sincronia"
    assert motivo2 == "sem sincronizada · mantida"


@pytest.mark.parametrize("comando", ["tags", "lyrics"])
def test_force_sem_prompt(comando, tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    raiz.mkdir()
    _existente(raiz)
    monkeypatch.setattr("builtins.input", lambda *a, **k: (_ for _ in ()).throw(AssertionError("prompt")))
    if comando == "tags":
        assert cli.main(["tags", str(raiz), "--force", "--offline"]) == 0
    else:
        _letra_fake(monkeypatch, sincronizada=True)
        assert cli.main(["lyrics", str(raiz), "--force"]) == 0


def test_force_preserva_nota_08_e_tag_local(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    from mutagen.id3 import TXXX
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    quadro = audio.tags.getall("COMM")[0]
    quadro.text = [str(quadro.text[0]) + "\nMinha edição ao vivo"]
    audio.tags.add(TXXX(encoding=3, desc="MINHA_TAG", text="valor local"))
    audio.save()
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
        forcar=True,
    )
    assert not resultado.erro
    assert "Minha edição ao vivo" in escrita.ler_comentario(caminho)
    from deezer_dl.biblioteca.local import _tags

    assert _tags(caminho).get("minha_tag") == ["valor local"]


def test_reparo_recusa_substituto_truncado_e_mantem_original(tmp_path, monkeypatch):
    _letra_fake(monkeypatch)
    settings = _settings(tmp_path)
    faixa = _faixa(duracao_segundos=200)
    caminho = _existente(tmp_path, faixa)
    original = open(caminho, "rb").read()
    from deezer_dl.nucleo.exceptions import DownloadError

    # Stream curto reproduzível (prévia) não conta como reparo.
    with pytest.raises(DownloadError, match="substituto também incompleto.*original mantido"):
        baixar_faixa(
            settings,
            _Cliente(),
            faixa,
            str(tmp_path),
            capa=CAPA_APPLE,
            capa_origem="Apple HQ 3000×3000",
            destino_reservado=caminho,
        )
    assert open(caminho, "rb").read() == original


def test_verificacao_ffprobe_e_decode(tmp_path, monkeypatch):
    import deezer_dl.downloads.verificacao as verificacao

    caminho = _existente(tmp_path)
    dados, motivo = verificacao.sondar_ffprobe(caminho)
    if dados is None:
        assert motivo  # sem ffprobe: degrada honesto, sem inventar
    else:
        assert dados["codec"] == "MP3"
        assert dados["duracao"]
    import wave

    wav = str(tmp_path / "tom.wav")
    with wave.open(wav, "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(44100)
        fh.writeframes(b"\x00\x00" * 44100)
    ok, _motivo = verificacao.decodificar_audio(wav)
    assert ok in (True, None)
    lixo = str(tmp_path / "lixo.mp3")
    with open(lixo, "wb") as fh:
        fh.write(b"nao e audio")
    dados2, motivo2 = verificacao.sondar_ffprobe(lixo)
    assert dados2 is None and motivo2
    ok2, motivo_decode = verificacao.decodificar_audio(lixo)
    assert ok2 in (False, None)
    if ok2 is False:
        assert "decode" in motivo_decode

    # Sem ffmpeg: tri-state None, nunca corrompido inventado.
    class _SemFfmpeg:
        ffmpeg = None
        ffprobe = None
        motivo = "FFmpeg não encontrado"

    monkeypatch.setattr(verificacao, "descobrir_ffmpeg", lambda _loc=None: _SemFfmpeg())
    assert verificacao.sondar_ffprobe(caminho)[0] is None
    assert verificacao.decodificar_audio(caminho)[0] is None
    ok3, _m3 = verificacao.verificar_audio(caminho)
    assert ok3 is True


def test_existente_dimensoes_e_auditorias(tmp_path):
    from deezer_dl.downloads.existente import (
        auditar_capa,
        auditar_letra,
        capa_precisa_completar,
        dimensoes_imagem,
    )

    assert dimensoes_imagem(_jpeg(1200, 800)) == "1200×800"
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + (640).to_bytes(4, "big") + (480).to_bytes(4, "big")
    assert dimensoes_imagem(png) == "640×480"
    assert dimensoes_imagem(b"lixo") == ""
    settings = _settings(tmp_path)
    caminho = _existente(tmp_path, capa=CAPA_DEEZER, capa_origem="Deezer (Apple: sem prova)")
    auditoria = auditar_capa(settings, caminho)
    assert auditoria.estado == "deezer"  # motivo Apple não vira capa Apple
    assert capa_precisa_completar(settings, auditoria)
    assert auditar_letra(settings, caminho).estado == "sincronizada"
    sem_letra = _existente(tmp_path, letra="", letra_origem="", nome="05. Sem.mp3")
    assert auditar_letra(settings, sem_letra).estado == "ausente"
    # Arquivo vazio/ilegível é corrompido provado.
    vazio = str(tmp_path / "vazio.mp3")
    open(vazio, "wb").close()
    assert auditar_audio(settings, _faixa(), vazio).estado == "corrompido"
    assert auditar_audio(settings, _faixa(), str(tmp_path / "sumiu.mp3")).estado == "corrompido"


def test_devin_completar_nao_troca_numeracao_local(tmp_path):
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    from mutagen.id3 import TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(caminho)
    audio.tags.delall("TRCK")
    audio.tags.add(TRCK(encoding=3, text="7/20"))
    audio.save()
    escrita.completar_tags_faltantes(caminho, faixa, qualidade_real="MP3 128kbps")
    assert str(MutagenMP3(caminho).tags["TRCK"]) == "7/20"


def test_devin_preview_integra_nao_rebaixa_por_tamanho(tmp_path):
    settings = _settings(tmp_path, preview=True)
    faixa = _faixa(duracao_segundos=200, filesize_mp3_128=10_000_000)
    caminho = str(tmp_path / "previa.mp3")
    with open(caminho, "wb") as fh:
        fh.write((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 1200)  # ~31s
    escrita.gravar(caminho, faixa, qualidade_real="MP3 prévia 128kbps")
    assert auditar_audio(settings, faixa, caminho).estado == "integro"


def test_devin_letra_parcial_completa_outro_local(tmp_path, monkeypatch):
    import deezer_dl.letras.servico as servico

    def buscar(settings, faixa, caminho, **kwargs):
        base = caminho.rsplit(".", 1)[0]
        with open(base + ".lrc", "w", encoding="utf-8") as fh:
            fh.write(LETRA_SYNC)
        return {
            "success": True,
            "source": "LRCLIB",
            "synchronized": True,
            "lyrics_format": "lrc",
            "lyrics_location": "arquivo",
        }

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar)
    settings = _settings(tmp_path, lyrics_location="ambos")
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa)
    resultado = baixar_faixa(
        settings,
        _Cliente(),
        faixa,
        str(tmp_path),
        capa=CAPA_APPLE,
        capa_origem="Apple HQ 3000×3000",
        destino_reservado=caminho,
    )
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert os.path.isfile(str(tmp_path / "03. Música.lrc"))


def test_devin_manual_nao_vira_provedor_sem_sincronia(tmp_path, monkeypatch):
    # Manual embutida + LRC externo sincronizado: origem gravada é
    # sincronizada e a manual não vira alvo de upgrade depois.
    import deezer_dl.letras.servico as servico

    def buscar(settings, faixa, caminho, **kwargs):
        base = caminho.rsplit(".", 1)[0]
        with open(base + ".lrc", "w", encoding="utf-8") as fh:
            fh.write(LETRA_SYNC)
        return {
            "success": True,
            "source": "LRCLIB",
            "synchronized": True,
            "lyrics_format": "lrc",
            "lyrics_location": "arquivo",
        }

    monkeypatch.setattr(servico, "buscar_e_gravar", buscar)
    settings = _settings(tmp_path, lyrics_location="ambos")
    faixa = _faixa()
    caminho = _existente(tmp_path, faixa, letra=LETRA_SEM_SYNC, letra_origem="")
    estado, _fonte = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=False)
    assert estado == "gravada"
    comentario = escrita.ler_comentario(caminho)
    assert "LRCLIB · sincronizada" in comentario
    assert "sem sincronização" not in comentario
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SEM_SYNC in letra_embutida(caminho)


def test_devin_origem_por_local_nao_bloqueia_upgrade(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=True)
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Deezer · sem sincronização · lrc/embutida",
    )
    # synced + only_synced desligados (opt-out explícito) + ambos:
    # grava LRC sincronizado, origem da embutida (provedor sem
    # sincronia) é preservada na mescla.
    settings = _settings(tmp_path, lyrics_location="ambos", synced_lyrics=False, only_synced_lyrics=False)
    estado, _f = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=False)
    assert estado == "gravada"
    comentario = escrita.ler_comentario(caminho)
    assert "Deezer · sem sincronização · lrc/embutida" in comentario
    assert "LRCLIB · sincronizada" in comentario
    # Religando synced: embutida de provedor sobe p/ sincronizada.
    settings2 = _settings(tmp_path, lyrics_location="ambos", synced_lyrics=True)
    estado2, _f2 = cli._processar_letra_arquivo(argparse.Namespace(), settings2, caminho, force=False)
    assert estado2 == "gravada"
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)


def test_devin_origem_ambos_sobe_nos_dois_locais(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=True)
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/ambos",
    )
    with open(str(tmp_path / "03. Música.lrc"), "w", encoding="utf-8") as fh:
        fh.write(LETRA_SEM_SYNC)
    settings = _settings(tmp_path, lyrics_location="ambos", synced_lyrics=True)
    estado, _f = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=False)
    assert estado == "gravada"
    from deezer_dl.biblioteca.local import letra_embutida

    assert LETRA_SYNC in letra_embutida(caminho)
    assert LETRA_SYNC in open(str(tmp_path / "03. Música.lrc"), encoding="utf-8").read()


def test_devin_ttml_manual_sem_tempos_sobe_por_sincronizada(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=True)
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/ambos",
    )
    ttml = str(tmp_path / "03. Música.ttml")
    with open(ttml, "w", encoding="utf-8") as fh:
        fh.write("<tt>manual sem tempos</tt>")
    settings = _settings(tmp_path, lyrics_format="ttml", lyrics_location="arquivo", synced_lyrics=True)
    estado, _motivo = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=False)
    assert estado == "gravada"
    assert "manual sem tempos" not in open(ttml, encoding="utf-8").read()


def test_devin_lyrics_sem_exigir_sincronia_nao_falha(tmp_path, monkeypatch):
    _letra_fake(monkeypatch, sincronizada=False, fonte="Genius")
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/embutida",
    )
    settings = _settings(tmp_path, synced_lyrics=False, only_synced_lyrics=False)
    estado, _motivo = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=False)
    assert estado == "existente"


def test_devin_lyrics_force_sem_resultado_nao_conclui(tmp_path, monkeypatch):
    import deezer_dl.letras.servico as servico

    monkeypatch.setattr(
        servico,
        "buscar_e_gravar",
        lambda settings, faixa, caminho, **kwargs: {"success": False, "source": None},
    )
    faixa = _faixa()
    caminho = _existente(
        tmp_path,
        faixa,
        letra=LETRA_SEM_SYNC,
        letra_origem="Genius · sem sincronização · lrc/embutida",
    )
    settings = _settings(tmp_path, synced_lyrics=False, only_synced_lyrics=False)
    estado, motivo = cli._processar_letra_arquivo(argparse.Namespace(), settings, caminho, force=True)
    assert estado == "sem-sincronia"
    assert motivo == "sem sincronizada · mantida"


def test_incompleto_sem_erro_retorna_codigo_1(tmp_path, monkeypatch):
    """Devin integração: incompleto não sai da fila como sucesso."""
    from deezer_dl.downloads import downloader

    settings = _settings(tmp_path, lyrics=False)
    faixa = _faixa()
    plano = downloader.planejar_album(settings, None, [faixa])

    async def plano_incompleto(*args, **kwargs):
        return [
            ResultadoItem(
                faixa=faixa,
                caminho=str(tmp_path / "03. Música.mp3"),
                pulada=True,
                estado="existente incompleto",
                detalhe_estado="restante letra sem sincronia",
            )
        ]

    monkeypatch.setattr(cli, "baixar_plano", plano_incompleto)
    args = argparse.Namespace(dry_run=False, atalho=True, no_sentinel=True, no_m3u=True)
    assert cli._executar_plano(args, settings, object(), plano, titulo="Álbum", subtitulo="Artista") == 1


def test_incompleto_entra_na_sentinela_e_nao_dispara_sucesso(tmp_path, monkeypatch):
    """Devin integração: sentinela guarda incompleto; hook é on-error."""
    from deezer_dl.downloads import downloader

    settings = _settings(tmp_path, lyrics=False)
    faixa = _faixa()
    plano = downloader.planejar_album(settings, None, [faixa])
    resultado = ResultadoItem(
        faixa=faixa,
        caminho=str(tmp_path / "03. Música.mp3"),
        pulada=True,
        estado="existente incompleto",
        detalhe_estado="restante letra sem sincronia",
    )
    downloader.gravar_capa_e_sentinela(settings, plano, [resultado], None)
    sentinela = open(os.path.join(plano.pasta, ".missing.txt"), encoding="utf-8").read()
    assert faixa.id in sentinela

    eventos = []
    monkeypatch.setattr(
        cli,
        "_sessao_automacao",
        lambda args, settings: (
            type("S", (), {"registrar_lancamento": lambda self, ev=None, cfg=None: eventos.append(ev)})(),
            None,
        ),
    )
    args = argparse.Namespace(events="")
    cli._eventos_e_hooks(args, settings, plano, [resultado], titulo="Álbum", subtitulo="Artista")
    assert eventos and eventos[0]["completo"] is False and eventos[0]["ok"] is False
    assert eventos[0]["resumo"]["incompletos"] == 1


def test_sentinela_guarda_cover_priority_e_nome_entregue(tmp_path):
    """Devin integração: retry não apaga pendência apple nem duplica formato."""
    from deezer_dl.downloads import downloader

    settings = _settings(tmp_path, lyrics=False, cover_priority="apple,deezer")
    faixa = _faixa()
    plano = downloader.planejar_album(settings, None, [faixa])
    entregue = os.path.join(plano.pasta, "03. Música.flac")
    resultado = ResultadoItem(
        faixa=faixa,
        caminho=entregue,
        pulada=True,
        estado="existente incompleto",
        detalhe_estado="restante capa Deezer",
    )
    downloader.gravar_capa_e_sentinela(settings, plano, [resultado], None)
    dados = downloader._ler_sentinela(os.path.join(plano.pasta, ".missing.txt"))
    assert dados["cover_priority"] == "apple,deezer"
    assert dados["ordem"][0][3] == "03. Música.flac"
    assert dados["ids"] == [faixa.id]
