"""Regressões dos 10 apontamentos do devin-ai no PR #1 (offline)."""

from __future__ import annotations

import asyncio
import os

import pytest

from deezer_dl.api import auth, oauth
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import baixar_faixa, baixar_plano, id_da_tag, planejar_playlist

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 4


class ClientePreview:
    def __init__(self, falhar: set[str] | None = None):
        self.falhar = falhar or set()

    def baixar_preview(self, faixa):
        if faixa.id in self.falhar:
            raise RuntimeError("prévia indisponível")
        return MP3


def _faixa(fid: str, titulo: str = "Intro", numero: int = 1) -> Faixa:
    return Faixa(
        id=fid,
        titulo=titulo,
        artista="Artista",
        artista_album="Artista",
        album="Álbum",
        numero=numero,
        total_faixas=2,
        ano="2026",
        preview_url="https://cdn.example/p.mp3",
    )


def _settings(tmp_path, **kw) -> Settings:
    base = {"directory": str(tmp_path / "downloads"), "preview": True, "track_format": "{title}"}
    base.update(kw)
    return Settings(**base)


def test_1_paralelo_homonimos_nao_sobrescreve(tmp_path):
    s = _settings(tmp_path, max_workers=2)
    faixas = [_faixa("111", numero=1), _faixa("222", numero=2)]
    plano = planejar_playlist(s, None, "Minha", faixas)
    resultados = asyncio.run(baixar_plano(s, ClientePreview(), plano))
    assert [r.erro for r in resultados] == ["", ""]
    caminhos = [r.caminho for r in resultados]
    assert len(set(caminhos)) == 2
    assert [id_da_tag(c) for c in caminhos] == ["111", "222"]


def test_2_id_mp3_lido_e_homonimo_sequencial_preserva(tmp_path):
    s = _settings(tmp_path)
    pasta = str(tmp_path / "p")
    primeiro = baixar_faixa(s, ClientePreview(), _faixa("111"), pasta)
    assert id_da_tag(primeiro.caminho) == "111"
    segundo = baixar_faixa(s, ClientePreview(), _faixa("222", numero=2), pasta)
    assert not segundo.pulada
    assert segundo.caminho != primeiro.caminho
    assert id_da_tag(primeiro.caminho) == "111"
    assert id_da_tag(segundo.caminho) == "222"
    # Retag do segundo não cruza para o primeiro.
    de_novo = baixar_faixa(s, ClientePreview(), _faixa("222", numero=2), pasta)
    assert de_novo.pulada and de_novo.caminho == segundo.caminho


def _playlist_json():
    def faixa(fid, titulo, posicao_album):
        return {
            "id": int(fid),
            "title": titulo,
            "track_position": posicao_album,
            "preview": "https://cdn.example/p.mp3",
            "artist": {"id": 1, "name": "Artista"},
            "album": {"id": 9, "title": "Álbum"},
        }

    return faixa


def test_3_4_retry_destino_original_preview_posicao_e_m3u(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from tests.unit.test_deezer import cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    faixa = _playlist_json()
    # Posições de álbum invertidas em relação à playlist (2, 1).
    f1, f2 = faixa("111", "Um", 2), faixa("222", "Dois", 1)
    rotas = {
        "/playlist/9": {"id": 9, "title": "Minha", "tracks": {"data": [f1, f2], "total": 2}},
        "/playlist/9/tracks": {"data": [f1, f2], "total": 2},
        "/track/111": f1,
        "/track/222": f2,
        "/p.mp3": MP3,
    }
    real = cliente(rotas)
    estado = {"falhar_222": True}

    class Falso:
        def __getattr__(self, nome):
            return getattr(real, nome)

        def baixar_preview(self, faixa_obj):
            if estado["falhar_222"] and faixa_obj.id == "222":
                raise RuntimeError("prévia indisponível")
            return MP3

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Falso())
    padrao = tmp_path / "padrao"
    custom = tmp_path / "musica-custom"
    assert cli.main(["config", "set", "directory", str(padrao)]) == 0
    # --preview só na linha de comando; destino customizado com -d.
    assert (
        cli.main(["sync-playlist", "https://www.deezer.com/playlist/9", "--preview", "-y", "-d", str(custom)])
        == 1
    )
    pasta_playlist = custom / "Playlist" / "Minha"
    assert (pasta_playlist / ".missing.txt").is_file()
    m3u_antes = (pasta_playlist / "playlist.m3u").read_text().splitlines()
    assert len([linha for linha in m3u_antes if linha.endswith(".mp3")]) == 1

    estado["falhar_222"] = False
    assert cli.main(["retry", str(custom)]) == 0
    # Recuperada na pasta original, com nome pela posição da playlist (02).
    recuperada = pasta_playlist / "02. Dois.mp3"
    assert recuperada.is_file(), sorted(p.name for p in pasta_playlist.iterdir())
    assert id_da_tag(str(recuperada)) == "222"
    assert not (pasta_playlist / ".missing.txt").exists()
    # M3U completo, na ordem da playlist, sem perder a primeira.
    linhas = [
        linha
        for linha in (pasta_playlist / "playlist.m3u").read_text().splitlines()
        if linha.endswith(".mp3")
    ]
    assert linhas == ["01. Um.mp3", "02. Dois.mp3"]
    # Nada foi parar no diretório padrão do perfil.
    assert not list(padrao.rglob("*.mp3")) if padrao.exists() else True


def test_5_retag_nao_marca_preview_como_flac(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from tests.unit.test_deezer import cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    faixa = _playlist_json()
    f1 = faixa("111", "Um", 1)
    rotas = {
        "/playlist/9": {"id": 9, "title": "Minha", "tracks": {"data": [f1], "total": 1}},
        "/playlist/9/tracks": {"data": [f1], "total": 1},
        "/p.mp3": MP3,
    }
    real = cliente(rotas)

    class Falso:
        def __getattr__(self, nome):
            return getattr(real, nome)

        def baixar_preview(self, faixa_obj):
            return MP3

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Falso())
    destino = tmp_path / "saida"
    assert cli.main(["config", "set", "directory", str(destino)]) == 0
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/9", "--preview", "-y"]) == 0
    arquivo = destino / "Playlist" / "Minha" / "01. Um.mp3"
    assert arquivo.is_file()
    # Retag sem --preview, tier padrão FLAC: COMMENT real preservado.
    assert cli.main(["dl", "https://www.deezer.com/playlist/9", "--tag-only"]) == 0
    from mutagen.id3 import ID3

    comentarios = [str(f) for f in ID3(str(arquivo)).getall("COMM")]
    # COMMENT nas 8 categorias: qualidade real no slot 02.1, sem FLAC.
    assert "Qualidade: MP3 prévia 30s" in comentarios[0]
    assert "FLAC" not in comentarios[0]


def test_6_fila_link_invalido_nao_bloqueia(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from tests.unit.test_deezer import FAIXA_JSON, cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    rotas = {
        "/album/302127": {
            "id": 302127,
            "title": "Discovery",
            "artist": {"name": "Daft Punk"},
            "release_date": "2001-03-12",
            "nb_tracks": 1,
            "tracks": {"data": [FAIXA_JSON]},
        },
        "/album/302127/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/p.mp3": MP3,
    }
    real = cliente(rotas)

    class Falso:
        def __getattr__(self, nome):
            return getattr(real, nome)

        def baixar_preview(self, faixa_obj):
            return MP3

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Falso())
    destino = tmp_path / "saida"
    assert cli.main(["config", "set", "directory", str(destino)]) == 0
    # Fila única: link inválido é recusado na entrada sem bloquear o válido.
    assert cli.main(["fila", "adicionar", "https://example.com/quebrado"]) == 1
    assert cli.main(["fila", "adicionar", "https://www.deezer.com/album/302127"]) == 0
    assert cli.main(["fila", "baixar", "--preview"]) == 0
    assert list(destino.rglob("*.mp3"))
    assert cli._itens_fila() == []  # baixado sai da fila única


def test_7_salvar_sessao_sem_fchmod(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "fchmod", raising=False)
    auth.salvar_sessao(auth.Sessao(access_token="tok", nome="Eduardo"), str(tmp_path))
    assert auth.ler_sessao(str(tmp_path)).access_token == "tok"


def test_8_assistente_interrompido_retoma(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from deezer_dl.cli import assistente
    from deezer_dl.configuracao import settings as settings_mod

    pasta = str(tmp_path / "cfg")
    respostas = iter(["255;0;0"])

    def perguntar(rotulo, atual=""):
        try:
            return next(respostas)
        except StopIteration:
            raise KeyboardInterrupt from None

    assert assistente.executar(pasta, perguntar=perguntar) == 130
    gravado = settings_mod.carregar(pasta)
    assert gravado.assistente_incompleto >= 2  # próxima etapa: login

    # Abertura interativa sem comando retoma o assistente.
    chamado = {}
    monkeypatch.setattr(
        cli.assistente, "executar", lambda pasta=None: chamado.setdefault("pasta", pasta) or 0
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", pasta)
    assert cli.main([]) == 0
    assert "pasta" in chamado  # retomou (pasta via ambiente = None)


def test_8b_assistente_retoma_da_etapa_guardada(tmp_path):
    from deezer_dl.cli import assistente
    from deezer_dl.configuracao import settings as settings_mod

    pasta = str(tmp_path / "cfg")
    s = settings_mod.carregar(pasta)
    s.assistente_incompleto = 3  # pasta é a próxima
    settings_mod.salvar(s, pasta)
    perguntas: list[str] = []
    respostas = iter(
        [str(tmp_path / "downloads"), "2", "{album_artist} - {album}", "{track_number}. {title}", "Playlists"]
    )

    def perguntar(rotulo, atual=""):
        perguntas.append(rotulo)
        if rotulo.startswith(
            ("Buscar", "Gravar arquivo", "Preferir", "Baixar prévia", "Buscar capa", "Tags")
        ):
            return "n"
        if rotulo.startswith("Downloads paralelos"):
            return "5"
        if rotulo.startswith("Gravar esta"):
            return "s"
        return next(respostas)

    assert assistente.executar(pasta, perguntar=perguntar) == 0
    assert not any("Cor de destaque" in p for p in perguntas)
    assert settings_mod.carregar(pasta).assistente_incompleto == 0


def test_9_login_sem_leitura_oculta_recusa_sem_eco(tmp_path, monkeypatch):
    import deezer_dl.cli.login as login_mod
    from deezer_dl.nucleo.exceptions import AuthError

    # Sem candidatos de tty e getpass sem eco: recusa, nunca lê visível.
    monkeypatch.setattr(login_mod, "_candidatos_tty", lambda: [])
    import getpass as getpass_mod

    def sem_eco(prompt=""):
        raise getpass_mod.GetPassWarning("sem eco")

    monkeypatch.setattr(login_mod.getpass, "getpass", sem_eco)
    assert not hasattr(login_mod, "_ler_visivel")
    with pytest.raises(AuthError):
        login_mod.oculto_padrao("token:\n- ")


def test_10_oauth_sem_permissao_de_escrita():
    assert "manage_library" not in oauth.PERMISSOES
    assert "delete_library" not in oauth.PERMISSOES
    url = oauth.url_autorizacao("123", "https://localhost/callback")
    assert "manage_library" not in url


def test_11_retry_nao_sobrescreve_caminho_salvo_de_outra_faixa(tmp_path):
    s = _settings(tmp_path)
    pasta = tmp_path / "p"
    pasta.mkdir()
    ocupante = baixar_faixa(s, ClientePreview(), _faixa("222"), str(pasta))
    from deezer_dl.downloads.downloader import PlanoLote

    plano = PlanoLote(
        faixas=[_faixa("111")],
        pasta=str(pasta),
        destinos={0: ocupante.caminho},
        m3u_ordem=[os.path.basename(ocupante.caminho)],
    )
    resultados = asyncio.run(baixar_plano(s, ClientePreview(), plano))
    assert resultados[0].caminho != ocupante.caminho
    assert id_da_tag(ocupante.caminho) == "222"
    assert id_da_tag(resultados[0].caminho) == "111"
    assert plano.m3u_ordem == [os.path.basename(resultados[0].caminho)]


def test_12_homonimos_so_caixa_diferente(tmp_path):
    s = _settings(tmp_path, max_workers=1)
    faixas = [_faixa("111", "Intro", 1), _faixa("222", "INTRO", 2)]
    plano = planejar_playlist(s, None, "Minha", faixas)
    resultados = asyncio.run(baixar_plano(s, ClientePreview(), plano))
    nomes = [os.path.basename(r.caminho).casefold() for r in resultados]
    assert len(set(nomes)) == 2
    assert [id_da_tag(r.caminho) for r in resultados] == ["111", "222"]


def test_13_retry_preview_explicito_vence_sentinela(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from tests.unit.test_deezer import cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    faixa = _playlist_json()
    f1 = faixa("111", "Um", 1)
    rotas = {"/track/111": f1, "/p.mp3": MP3}
    real = cliente(rotas)

    class Falso:
        def __getattr__(self, nome):
            return getattr(real, nome)

        def baixar_preview(self, faixa_obj):
            return MP3

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Falso())
    pasta = tmp_path / "album"
    pasta.mkdir()
    (pasta / ".missing.txt").write_text("#contexto:track:111\n#preview:0\n#faixa:111|1|01. Um.mp3\n111\n")
    assert cli.main(["retry", str(pasta), "--preview"]) == 0
    assert (pasta / "01. Um.mp3").is_file()


def test_14_sentinela_ordem_completa_remove_saidas(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    s = _settings(tmp_path)
    pasta = tmp_path / "pl"
    plano = PlanoLote(
        faixas=[_faixa("111", "Um", 1), _faixa("222", "Dois", 2)], pasta=str(pasta), ordem_completa=True
    )
    gravar_capa_e_sentinela(
        s,
        plano,
        [ResultadoItem(faixa=plano.faixas[0]), ResultadoItem(faixa=plano.faixas[1], erro="x")],
        None,
        contexto="playlist:Minha",
        preview=True,
    )
    # Playlist ressincronizada sem a 111, 222 ainda pendente.
    plano2 = PlanoLote(faixas=[_faixa("222", "Dois", 1)], pasta=str(pasta), ordem_completa=True)
    gravar_capa_e_sentinela(
        s,
        plano2,
        [ResultadoItem(faixa=plano2.faixas[0], erro="x")],
        None,
        contexto="playlist:Minha",
        preview=True,
    )
    texto = (pasta / ".missing.txt").read_text()
    assert "#faixa:111" not in texto
    assert "#faixa:222" in texto


def test_15_retry_faixa_avulsa_sem_total_inventado_e_sem_m3u_com_capa(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from tests.unit.test_deezer import cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    f1 = {
        "id": 111,
        "title": "Sete",
        "track_position": 7,
        "preview": "https://cdn.example/p.mp3",
        "artist": {"id": 1, "name": "Artista"},
        "album": {"id": 9, "title": "Álbum", "cover_xl": "https://cdn.example/xl.jpg"},
    }
    rotas = {"/track/111": f1, "/p.mp3": MP3, "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 50}
    real = cliente(rotas)

    class Falso:
        def __getattr__(self, nome):
            return getattr(real, nome)

        def baixar_preview(self, faixa_obj):
            return MP3

        def baixar_capa(self, url):
            return b"\xff\xd8\xff\xe0" + b"\x00" * 50

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Falso())
    pasta = tmp_path / "album"
    pasta.mkdir()
    (pasta / ".missing.txt").write_text("#contexto:track:111\n#preview:1\n#faixa:111|7|07. Sete.mp3\n111\n")
    assert cli.main(["retry", str(pasta)]) == 0
    arquivo = pasta / "07. Sete.mp3"
    assert arquivo.is_file()
    assert not (pasta / "playlist.m3u").exists()
    from mutagen.id3 import ID3

    id3 = ID3(str(arquivo))
    assert str(id3.getall("TRCK")[0]) == "7"
    assert id3.getall("APIC")


def test_16_faixas_avulsas_mesma_pasta_preservam_pendencias(tmp_path):
    from deezer_dl.downloads.downloader import ResultadoItem, gravar_capa_e_sentinela, planejar_album

    s = _settings(tmp_path, preview=False)
    for fid in ("111", "222"):
        faixa = _faixa(fid, numero=int(fid[0]))
        plano = planejar_album(s, None, [faixa])
        gravar_capa_e_sentinela(
            s, plano, [ResultadoItem(faixa=faixa, erro="protegido")], None, contexto=f"track:{fid}"
        )
    texto = open(os.path.join(plano.pasta, ".missing.txt")).read()
    assert "\n111\n" in texto and "\n222\n" in texto


def test_17_playlist_renomeada_mesma_pasta_remove_pendencia(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    s = _settings(tmp_path)
    pasta = tmp_path / "Rock／Pop"
    plano = PlanoLote(
        faixas=[_faixa("111", "Um", 1), _faixa("222", "Dois", 2)],
        pasta=str(pasta),
        ordem_completa=True,
    )
    gravar_capa_e_sentinela(
        s,
        plano,
        [ResultadoItem(faixa=f, erro="x") for f in plano.faixas],
        None,
        contexto="playlist-id:9:Rock/Pop",
        preview=False,
    )
    plano2 = PlanoLote(faixas=[_faixa("222", "Dois", 1)], pasta=str(pasta), ordem_completa=True)
    gravar_capa_e_sentinela(
        s,
        plano2,
        [ResultadoItem(faixa=plano2.faixas[0], erro="x")],
        None,
        contexto="playlist-id:9:Rock:Pop",
        preview=True,
    )
    texto = (pasta / ".missing.txt").read_text()
    assert "#faixa:111" not in texto and "\n111\n" not in texto
    assert "#faixa:222" in texto


def test_18_favoritos_nao_perde_pendencia_para_outra_playlist(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    s = _settings(tmp_path)
    pasta = tmp_path / "Favoritos"
    plano = PlanoLote(faixas=[_faixa("111", "Um", 1)], pasta=str(pasta), ordem_completa=True)
    gravar_capa_e_sentinela(
        s,
        plano,
        [ResultadoItem(faixa=plano.faixas[0], erro="x")],
        None,
        contexto="playlist-id:favoritos:Favoritos",
    )
    plano2 = PlanoLote(faixas=[_faixa("222", "Dois", 1)], pasta=str(pasta), ordem_completa=True)
    gravar_capa_e_sentinela(
        s,
        plano2,
        [ResultadoItem(faixa=plano2.faixas[0], erro="x")],
        None,
        contexto="playlist-id:77:Favoritos.",
    )
    texto = (pasta / ".missing.txt").read_text()
    assert "\n111\n" in texto and "\n222\n" in texto


def test_19_sentinela_legada_titulo_numerico_migra(tmp_path):
    from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem, gravar_capa_e_sentinela

    s = _settings(tmp_path)
    pasta = tmp_path / "2024"
    plano = PlanoLote(
        faixas=[_faixa("111", "Um", 1), _faixa("222", "Dois", 2)],
        pasta=str(pasta),
        ordem_completa=True,
    )
    gravar_capa_e_sentinela(
        s,
        plano,
        [ResultadoItem(faixa=f, erro="x") for f in plano.faixas],
        None,
        contexto="playlist:2024",
    )
    plano2 = PlanoLote(faixas=[_faixa("222", "Dois", 1)], pasta=str(pasta), ordem_completa=True)
    gravar_capa_e_sentinela(
        s,
        plano2,
        [ResultadoItem(faixa=plano2.faixas[0], erro="x")],
        None,
        contexto="playlist-id:9:2024",
    )
    texto = (pasta / ".missing.txt").read_text()
    assert "#faixa:111" not in texto and "\n111\n" not in texto
