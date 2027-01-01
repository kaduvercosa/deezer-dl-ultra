"""Fatia 1 de paridade: ReplayGain, no-*-tag, verify, blacklist,
--ui/--layout/--log-level, webhook/ntfy/rescan, --on-* e resume."""

from __future__ import annotations

import argparse
import json
import os
import sys
from types import SimpleNamespace

import pytest

import deezer_dl.cli as cli
from deezer_dl import automacao, selecao
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.progresso import Progresso
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import verificacao
from deezer_dl.tags import escrita, replaygain

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _faixa(**kw):
    base = dict(
        id="111",
        titulo="Um",
        artista="Artista",
        album="Álbum",
        album_id="22",
        artista_album="Artista",
        numero=1,
        total_faixas=2,
        data="2001-03-12",
        isrc="GBDUW0000059",
        genero="Rock",
        gravadora="Selo",
        upc="123456789012",
    )
    base.update(kw)
    return Faixa(**base)


def _mp3(caminho, **tags):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), _faixa())
    if tags:
        escrita.gravar_valores(str(caminho), {k: [v] for k, v in tags.items()})
    return str(caminho)


def _tags_mp3(caminho):
    from deezer_dl.biblioteca.local import _tags

    return _tags(caminho)


# ---------------------------------------------------------------- tags
def test_no_tag_omite_e_remove_existente_sem_apagar_o_resto(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3", REPLAYGAIN_TRACK_GAIN="-4.00 dB", EXPLICIT="1")
    assert _tags_mp3(caminho)["genre"] == ["Rock"]
    mudancas = escrita.gravar(
        caminho,
        _faixa(explicita=True),
        omitir=("no_genre_tag", "no_replaygain_tag", "no_isrc_tag", "no_track_total_tag"),
    )
    tags = _tags_mp3(caminho)
    assert "genre" not in tags and "isrc" not in tags
    assert "replaygain_track_gain" not in tags
    assert tags["title"] == ["Um 🅴"] and tags["explicit"] == ["1"]
    from mutagen.id3 import ID3

    assert str(ID3(caminho).get("TRCK")) == "1"  # total saiu, número ficou
    assert {"GENRE", "ISRC"} <= set(mudancas)
    # Segunda passada: diff real vazio.
    assert (
        escrita.gravar(
            caminho,
            _faixa(explicita=True),
            omitir=("no_genre_tag", "no_isrc_tag", "no_track_total_tag"),
        )
        == []
    )


def test_explicit_so_quando_catalogo_afirma_e_residuo_sai(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3")
    assert "explicit" not in _tags_mp3(caminho)  # None: não inventa
    escrita.gravar(caminho, _faixa(explicita=True))
    assert _tags_mp3(caminho)["explicit"] == ["1"]
    escrita.gravar(caminho, _faixa(explicita=False))
    assert "explicit" not in _tags_mp3(caminho)


def test_montar_tags_replaygain_e_omitir():
    tags = escrita.montar_tags(_faixa(), replaygain=(-4.0, 0.89125094))
    assert tags["REPLAYGAIN_TRACK_GAIN"] == ["-4.00 dB"]
    assert tags["REPLAYGAIN_TRACK_PEAK"] == ["0.89125094"]
    tags = escrita.montar_tags(_faixa(), replaygain=(-4.0, 0.5), omitir=("no_replaygain_tag",))
    assert not any(k.startswith("REPLAYGAIN") for k in tags)


def test_flags_no_tag_e_aplicar(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    args = cli._parser().parse_args(
        ["dl", "x", "--no-genre-tag", "--no-isrc-tag", "--verify-download", "-b", "bl.txt"]
    )
    settings = Settings(directory=str(tmp_path))
    cli._aplicar_flags(args, settings)
    assert settings.no_genre_tag and settings.no_isrc_tag
    assert settings.verify_after_download and settings.blacklist == "bl.txt"
    assert escrita.toggles_ligados(settings) == ("no_genre_tag", "no_isrc_tag")


# ------------------------------------------------------------ ReplayGain
def _medir_falso(ganho=-4.0, pico=0.89125094):
    def medir(caminho, *, ffmpeg_location="", tolerante=False):
        return SimpleNamespace(ganho_db=ganho, pico=pico, medicao_tolerante=tolerante), ""

    return medir


def test_replaygain_preenche_so_faltante_e_preserva_valido(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3", REPLAYGAIN_TRACK_GAIN="-9.50 dB")
    gravados, detalhe = replaygain.completar_arquivo(caminho, medir=_medir_falso())
    assert gravados == ["REPLAYGAIN_TRACK_PEAK"]
    tags = _tags_mp3(caminho)
    assert tags["replaygain_track_gain"] == ["-9.50 dB"]  # válido preservado
    assert tags["replaygain_track_peak"] == ["0.89125094"]
    gravados, detalhe = replaygain.completar_arquivo(caminho, medir=_medir_falso())
    assert gravados == [] and "já tinha" in detalhe


def test_replaygain_zerado_conta_como_ausente_e_dry_run_nao_grava(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3", REPLAYGAIN_TRACK_GAIN="0.00 dB", REPLAYGAIN_TRACK_PEAK="0.00000000")
    antes = open(caminho, "rb").read()
    gravados, _ = replaygain.completar_arquivo(caminho, dry_run=True, medir=_medir_falso())
    assert set(gravados) == {"REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK"}
    assert open(caminho, "rb").read() == antes  # dry-run sem escrever


def test_replaygain_sem_ffmpeg_nao_grava_e_explica(tmp_path):
    caminho = _mp3(tmp_path / "a.mp3")
    gravados, detalhe = replaygain.completar_arquivo(
        caminho, medir=lambda *a, **k: (None, "FFmpeg não encontrado")
    )
    assert gravados == [] and "FFmpeg" in detalhe
    assert "replaygain_track_gain" not in _tags_mp3(caminho)


def test_replaygain_valido_regras():
    assert replaygain.replaygain_valido("REPLAYGAIN_TRACK_GAIN", "-4.00 dB")
    assert not replaygain.replaygain_valido("REPLAYGAIN_TRACK_GAIN", "0.00 dB")
    assert not replaygain.replaygain_valido("REPLAYGAIN_TRACK_PEAK", "-1")
    assert not replaygain.replaygain_valido("REPLAYGAIN_TRACK_PEAK", "lixo")
    assert replaygain.numero_replaygain("inf") is None


# ---------------------------------------------------------------- verify
def test_verify_sem_ffmpeg_mantem_e_corrompido_reprova(tmp_path, monkeypatch):
    caminho = _mp3(tmp_path / "a.mp3")
    monkeypatch.setattr(
        verificacao,
        "descobrir_ffmpeg",
        lambda loc=None: SimpleNamespace(ffmpeg=None, motivo="FFmpeg não encontrado"),
    )
    ok, _ = verificacao.verificar_audio(caminho)
    assert ok  # feature ausente nunca vira corrupção
    lixo = tmp_path / "lixo.mp3"
    lixo.write_bytes(b"nao e audio" * 10)
    ok, motivo = verificacao.verificar_audio(str(lixo))
    assert not ok and "não reconhecido" in motivo


def test_verify_decode_falha_reprova_e_timeout_mantem(tmp_path, monkeypatch):
    caminho = _mp3(tmp_path / "a.mp3")
    monkeypatch.setattr(
        verificacao,
        "descobrir_ffmpeg",
        lambda loc=None: SimpleNamespace(ffmpeg="/bin/ffmpeg", motivo=""),
    )
    monkeypatch.setattr(verificacao, "argv_ffmpeg", lambda exe, args: [exe, *args])
    monkeypatch.setattr(
        verificacao,
        "executar_ffmpeg",
        lambda cmd, timeout: SimpleNamespace(returncode=1, stderr="Invalid data found"),
    )
    ok, motivo = verificacao.verificar_audio(caminho)
    assert not ok and "corrompido" in motivo and "Invalid data" in motivo

    import subprocess

    def _timeout(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(verificacao, "executar_ffmpeg", _timeout)
    ok, _ = verificacao.verificar_audio(caminho)
    assert ok


# ------------------------------------------------------------- blacklist
def test_blacklist_palavra_inteira_e_filtro(tmp_path):
    arquivo = tmp_path / "bl.txt"
    arquivo.write_text("# comentário\nlive\n\nremix version\n", encoding="utf-8")
    palavras = selecao.carregar_blacklist(str(arquivo))
    assert palavras == ["live", "remix version"]
    assert selecao.na_blacklist("Song (Live)", palavras) == "live"
    assert selecao.na_blacklist("Alive", palavras) == ""
    mantidas, puladas = selecao.filtrar_faixas(
        [_faixa(titulo="Alive"), _faixa(id="2", titulo="Song Live")], palavras
    )
    assert [f.titulo for f in mantidas] == ["Alive"] and len(puladas) == 1
    assert selecao.carregar_blacklist(str(tmp_path / "ausente.txt")) == []


# ------------------------------------------------------ ui/layout/log
def test_ui_layout_log_level_antes_e_depois_do_comando(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    for argv in (
        ["--ui", "compact", "--layout", "cartao", "--log-level", "ERROR", "hooks"],
        ["hooks", "--ui", "comfortable", "--layout", "tabela", "--log-level", "WARNING"],
        ["dl", "x", "--ui", "compacto"],  # valor antigo vira layout
    ):
        args = cli._parser().parse_args(argv)
        settings = Settings(directory=str(tmp_path))
        cli._resolver_ui_layout(args, settings)
        if "compacto" in argv:
            assert settings.interactive_layout == "compacto" and settings.ui_density == "auto"
    assert cli.main(["hooks", "--ui", "compact", "--log-level", "ERROR"]) == 0
    assert "webhook" in capsys.readouterr().out


def test_apresentacao_densidade_encolhe_painel():
    from deezer_dl.ui.apresentacao import apresentacao

    # Vista única: mesma instância, densidade configura a largura.
    compacto = apresentacao("", ui_density="compact")
    assert compacto.largura == 48
    confortavel = apresentacao("", ui_density="comfortable")
    assert confortavel is compacto and confortavel.largura == 72


# ------------------------------------------------- hooks/webhook/ntfy
def _settings_hooks(tmp_path, **kw):
    return Settings(directory=str(tmp_path), **kw)


def _comando_hook(marcador, prefixo, variavel=None):
    """Comando de hook válido no sh e no cmd.exe, gravando UTF-8.

    ``echo completo-$VAR >> caminho`` é sintaxe só do sh: no
    Windows o cmd.exe grava ``$VAR`` literal (lá é ``%VAR%``) e o
    ``echo`` sai na codepage OEM, não em UTF-8. O que está sob
    teste é o hook rodar no shell com as variáveis DEEZER_DL_* no
    ambiente -- então o comando é o próprio Python lendo o
    ambiente e anexando ao marcador (caminho em as_posix p/ não
    virar escape dentro da string do -c no Windows).
    """
    valor = f"os.environ['{variavel}']" if variavel else "''"
    codigo = (
        f"import os; open('{marcador.as_posix()}', 'a', encoding='utf-8')"
        f".write('{prefixo}' + {valor} + chr(10))"
    )
    return f'"{sys.executable}" -c "{codigo}"'


def test_on_flags_honradas_e_sessao_uma_vez(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    marcador = tmp_path / "hooks.log"
    args = cli._parser().parse_args(
        [
            "dl",
            "x",
            "--on-complete",
            _comando_hook(marcador, "completo-", "DEEZER_DL_TITULO"),
            "--on-finish",
            _comando_hook(marcador, "fim-", "DEEZER_DL_LANCAMENTOS"),
        ]
    )
    settings = _settings_hooks(tmp_path)
    cli._aplicar_flags(args, settings)
    assert "DEEZER_DL_TITULO" in settings.on_complete and marcador.as_posix() in settings.on_complete
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    plano = PlanoLote(faixas=[_faixa()], pasta=str(tmp_path))
    resultado = ResultadoItem(faixa=_faixa(), caminho=str(tmp_path / "a.mp3"), qualidade_real="MP3 320")
    cli._eventos_e_hooks(args, settings, plano, [resultado], titulo="Álbum", subtitulo="Álbum")
    cli._eventos_e_hooks(args, settings, plano, [resultado], titulo="Álbum", subtitulo="Álbum")
    cli._fechar_sessao_automacao(True)
    linhas = marcador.read_text(encoding="utf-8").splitlines()
    assert linhas == ["completo-Álbum", "completo-Álbum", "fim-2"]  # on-finish uma vez só


def test_on_error_quando_incompleto(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    marcador = tmp_path / "erro.log"
    args = cli._parser().parse_args(["dl", "x", "--on-error", _comando_hook(marcador, "erro")])
    settings = _settings_hooks(tmp_path)
    cli._aplicar_flags(args, settings)
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem

    plano = PlanoLote(faixas=[_faixa()], pasta=str(tmp_path))
    cli._eventos_e_hooks(
        args, settings, plano, [ResultadoItem(faixa=_faixa(), erro="falhou")], titulo="Álbum"
    )
    cli._fechar_sessao_automacao(True)
    assert marcador.read_text(encoding="utf-8").strip() == "erro"


class _ClienteFalso:
    def __init__(self):
        self.chamadas = []

    def post(self, url, **kw):
        self.chamadas.append(("post", url, kw))
        return SimpleNamespace(status_code=204, json=lambda: {})

    def get(self, url, **kw):
        self.chamadas.append(("get", url, kw))
        return SimpleNamespace(status_code=200, json=lambda: {"subsonic-response": {"status": "ok"}})

    def close(self):
        pass


def test_webhook_ntfy_rescan_sessao(tmp_path):
    cfg = automacao.ConfigHooks(
        webhook_url="https://exemplo.test/hook?token=segredo",
        webhook_segredo="chave",
        ntfy="meu-topico",
        rescan=("navidrome", "plex", "jellyfin"),  # apelido já resolvido no carregar
        subsonic_url="https://navi.test",
        subsonic_user="edu",
        subsonic_password="senha",
        plex_url="https://plex.test",
        plex_token="tok",
        plex_section="3",
        jellyfin_url="https://jelly.test",
        jellyfin_api_key="chave-jelly",
    )
    cfg.rescan = ("subsonic", "plex", "jellyfin")
    cliente = _ClienteFalso()
    sessao = automacao.Sessao(cfg, cliente_factory=lambda timeout: cliente)
    sessao.registrar_lancamento(
        {
            "evento": "lancamento_concluido",
            "titulo": "Álbum",
            "artista": "Artista",
            "completo": True,
            "faixas_novas": 2,
            "resumo": {"total": 2, "concluidas": 2, "falhas": 0, "puladas": 0},
        }
    )
    ev = sessao.finalizar(True)
    assert ev and ev["faixas_novas"] == 2
    urls = [url for _m, url, _kw in cliente.chamadas]
    assert urls.count("https://exemplo.test/hook?token=segredo") == 2  # lançamento + sessão
    assert "https://ntfy.sh" in urls
    assert any(u.endswith("/rest/startScan") for u in urls)
    assert any(u.endswith("/library/sections/3/refresh") for u in urls)
    assert any(u.endswith("/Library/Refresh") for u in urls)
    # Assinatura HMAC presente e segredo fora dos cabeçalhos de evento.
    webhook = next(kw for _m, u, kw in cliente.chamadas if "exemplo" in u)
    assert webhook["headers"]["X-Deezer-DL-Signature"].startswith("sha256=")


def test_rescan_so_com_arquivo_novo_e_carregar_avisos(tmp_path):
    cfg, avisos = automacao.carregar(
        _settings_hooks(tmp_path, rescan="navidrome,desconhecido"),
        argparse.Namespace(),
        ambiente={},
    )
    assert cfg.rescan == ("subsonic",) and avisos
    cliente = _ClienteFalso()
    sessao = automacao.Sessao(cfg, cliente_factory=lambda timeout: cliente)
    sessao.registrar_lancamento(
        {"evento": "lancamento_concluido", "completo": True, "faixas_novas": 0, "resumo": {}}
    )
    sessao.finalizar(True)
    assert cliente.chamadas == []  # nada novo: sem rescan


def test_segredos_fora_do_config_show_e_get(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    pasta = str(tmp_path / "cfg")
    os.makedirs(pasta, exist_ok=True)
    (tmp_path / "cfg" / "config.ini").write_text(
        "[deezer-dl-ultra]\ndirectory = %s\nwebhook_url = https://exemplo.test/segredo\n"
        "ntfy = topico-secreto\n" % tmp_path,
        encoding="utf-8",
    )
    assert settings_mod.ler_segredos_automacao(pasta)["webhook_url"].endswith("/segredo")
    assert cli.main(["config", "get", "webhook_url"]) == 0
    saida = capsys.readouterr().out
    assert "<redacted>" in saida and "exemplo.test/segredo" not in saida
    assert cli.main(["hooks"]) == 0
    saida = capsys.readouterr().out
    assert "ligado" in saida and "exemplo.test" not in saida and "topico-secreto" not in saida
    with pytest.raises(Exception, match="credencial"):
        settings_mod.definir("webhook_url", "https://x.test", pasta)


# ---------------------------------------------------------------- resume
def test_progresso_resume_incremental_e_assinatura(tmp_path):
    raiz = tmp_path / "musica"
    raiz.mkdir()
    a = raiz / "a.mp3"
    a.write_bytes(MP3)
    b = raiz / "b.mp3"
    b.write_bytes(MP3)
    progresso = Progresso.abrir(str(tmp_path / "cfg"), str(raiz), "tags")
    progresso.comecar(manter_feitos=False)
    progresso.marcar(str(a))
    # "Interrompido": sem terminar. Nova abertura retoma pulando a.
    retomado = Progresso.abrir(str(tmp_path / "cfg"), str(raiz), "tags")
    assert retomado.interrompido
    retomado.ligar_pulo()
    restantes, pulados = retomado.filtrar([str(a), str(b)])
    assert restantes == [str(b)] and pulados == 1
    # Arquivo alterado depois é refeito.
    a.write_bytes(MP3 + b"x")
    assert not retomado.ja_feito(str(a))
    retomado.comecar(manter_feitos=True)
    retomado.marcar(str(a))
    retomado.marcar(str(b))
    retomado.terminar()
    de_novo = Progresso.abrir(str(tmp_path / "cfg"), str(raiz), "tags")
    assert not de_novo.interrompido
    de_novo.ligar_pulo()
    assert de_novo.filtrar([str(a), str(b)]) == ([], 2)


def test_tags_resume_e_replaygain_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3")
    _mp3(raiz / "b.mp3")
    assert cli.main(["tags", str(raiz)]) == 0
    capsys.readouterr()
    # Incremental: tudo já feito e igual -> pula os dois.
    assert cli.main(["tags", str(raiz), "--incremental", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["pulados_resume"] == 2
    # Resume só pula depois de interrupção (igual qobuz); execução
    # anterior completa não pula. Dry-run não grava nada.
    assert cli.main(["tags", str(raiz), "--resume", "--dry-run", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["dry_run"] is True and dados["pulados_resume"] == 0


def test_tags_calcular_replaygain_cli_sem_ffmpeg(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    caminho = _mp3(raiz / "a.mp3")
    monkeypatch.setattr(
        replaygain,
        "_medir_padrao",
        lambda c, *, ffmpeg_location="", tolerante=False: (
            SimpleNamespace(ganho_db=-4.0, pico=0.89125094, medicao_tolerante=False),
            "",
        ),
    )
    assert cli.main(["tags", str(raiz), "--calcular-replaygain", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["replaygain_alterados"] == 1
    assert _tags_mp3(caminho)["replaygain_track_gain"] == ["-4.00 dB"]


def test_lyrics_resume_pula_feitos(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    _mp3(raiz / "a.mp3", LYRICS="[00:01.00]oi")
    # Primeira passada: letra já existe, marca feito.
    assert cli.main(["lyrics", str(raiz)]) == 0
    capsys.readouterr()
    assert cli.main(["lyrics", str(raiz), "--incremental"]) == 0
    # Igual qobuz: tudo pulado vira conclusão, sem resumo zerado.
    assert "Nada a fazer" in capsys.readouterr().out


def test_replaygain_e_verify_com_ffmpeg_real(tmp_path):
    """Integração local: seno gerado pelo FFmpeg, medição de verdade."""
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg ausente neste ambiente")
    caminho = tmp_path / "seno.flac"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-af",
            "volume=0.5",
            str(caminho),
        ],
        check=True,
    )
    escrita.gravar(str(caminho), _faixa())
    gravados, detalhe = replaygain.completar_arquivo(str(caminho))
    assert set(gravados) == {"REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK"}, detalhe
    from deezer_dl.biblioteca.local import _tags

    tags = _tags(str(caminho))
    assert replaygain.replaygain_valido("REPLAYGAIN_TRACK_GAIN", tags["replaygain_track_gain"][0])
    assert 0 < float(tags["replaygain_track_peak"][0]) <= 1.0
    # Toggle remove também no FLAC.
    escrita.gravar(str(caminho), _faixa(), omitir=("no_genre_tag", "no_replaygain_tag"))
    tags = _tags(str(caminho))
    assert "genre" not in tags and "replaygain_track_gain" not in tags
    ok, _ = verificacao.verificar_audio(str(caminho))
    assert ok
