"""Regressões P1/P2: sync/import/search/lucky/export e Atalho.

Tudo offline: cliente falso, download/plano capturados e arquivos
MP3 sintéticos com tags reais. O desenho conferido é o dos irmãos:
``[03/16] Título - Artista 🅴``, sem caminho e sem ``[+]``.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from deezer_dl.api.models import Faixa, Playlist, ResultadoBusca
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli import busca as busca_mod
from deezer_dl.cli import colecoes as col
from deezer_dl.configuracao.settings import Settings
from deezer_dl.nucleo.exceptions import DeezerUltraError
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3


def _faixa(fid: str, titulo: str, **kw) -> Faixa:
    kw.setdefault("artista", "Artista")
    kw.setdefault("album", "Álbum")
    kw.setdefault("album_id", "9")
    return Faixa(id=fid, titulo=titulo, **kw)


def _resultado(rid: str, titulo: str, **kw) -> ResultadoBusca:
    kw.setdefault("tipo", "track")
    kw.setdefault("artista", "Artista")
    return ResultadoBusca(id=rid, titulo=titulo, **kw)


def _mp3(caminho, faixa: Faixa, qualidade: str = "MP3 320 kbps") -> str:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    escrita.gravar(str(caminho), faixa, qualidade_real=qualidade)
    return str(caminho)


def _limpar_atalho() -> None:
    atalho_mod._CONTAGEM.update(
        {"baixadas": 0, "existentes": 0, "falhas": 0, "completados": 0, "incompletos": 0}
    )
    atalho_mod._ITENS.clear()
    atalho_mod.EMISSOR.telas.clear()
    atalho_mod.EMISSOR._intervalo = 0
    os.environ.pop("DEEZER_DL_ATALHO", None)


class ClienteFake:
    def __init__(self) -> None:
        self.resultados: list[ResultadoBusca] = []
        self.buscar_fn = None
        self.faixas: dict[str, Faixa] = {}
        self.playlist_obj: Playlist | None = None
        self.favoritos_faixas_lista: list[Faixa] = []
        self.favoritos_albuns_lista: list[ResultadoBusca] = []
        self.favoritos_artistas_lista: list[ResultadoBusca] = []
        self.minhas_playlists_lista: list[ResultadoBusca] = []
        self.buscar_chamadas: list[tuple[str, str, int, int]] = []
        self.faixa_chamadas: list[str] = []

    def buscar(self, termo, tipo="track", limite=25, *, indice=0):
        self.buscar_chamadas.append((termo, tipo, limite, indice))
        if self.buscar_fn is not None:
            return self.buscar_fn(termo, tipo, limite, indice)
        return list(self.resultados[:limite])

    def faixa(self, faixa_id):
        self.faixa_chamadas.append(str(faixa_id))
        return self.faixas[str(faixa_id)]

    def playlist(self, playlist_id):
        assert self.playlist_obj is not None
        return self.playlist_obj

    def favoritos_faixas(self, limite=1000):
        return list(self.favoritos_faixas_lista[:limite])

    def favoritos_albuns(self, limite=500):
        return list(self.favoritos_albuns_lista[:limite])

    def favoritos_artistas(self, limite=500):
        return list(self.favoritos_artistas_lista[:limite])

    def minhas_playlists(self, limite=500):
        return list(self.minhas_playlists_lista[:limite])

    def artista_albuns(self, artista_id, limite=100, *, indice=0):
        return []

    def album_faixas(self, album_id, limite=1000):
        return []

    def playlist_faixas(self, playlist_id, limite=2000):
        return []


@pytest.fixture()
def ambiente(tmp_path, monkeypatch):
    import deezer_dl.cli as cli

    cfg = tmp_path / "cfg"
    downloads = tmp_path / "downloads"
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(cfg))
    _limpar_atalho()
    cliente = ClienteFake()
    estado = {
        "tmp": tmp_path,
        "cfg": cfg,
        "downloads": downloads,
        "cliente": cliente,
        "terminal": False,
        "respostas": [],
        "prompts": [],
        "baixar_chamadas": [],
        "baixar_falhas": set(),
        "executar_chamadas": [],
        "executar_codigo": 0,
    }

    def settings_fake(args):
        return Settings(
            directory=str(downloads),
            max_workers=1,
            blacklist=str(tmp_path / "sem-blacklist.txt"),
            lyrics=False,
            embed_art=False,
            save_cover_file=False,
        )

    def baixar_fake(args, settings, cliente_fake, ref):
        estado["baixar_chamadas"].append((ref.tipo, ref.id))
        if ref.id in estado["baixar_falhas"]:
            raise DeezerUltraError("falha simulada")
        if getattr(args, "atalho", False):
            faixa = cliente.faixas.get(ref.id)
            if faixa is None:
                achado = next((r for r in cliente.resultados if r.id == ref.id), None)
                faixa = _faixa(
                    ref.id,
                    achado.titulo if achado else ref.id,
                    artista=achado.artista if achado else "Artista",
                )
            atalho_mod.EMISSOR.tela(1, 1, f"{faixa.artista} — {faixa.titulo}", "pronta")
            atalho_mod.registrar(
                [
                    SimpleNamespace(
                        faixa=faixa,
                        erro="",
                        pulada=False,
                        qualidade_real="MP3 prévia 30s",
                        aviso="",
                    )
                ]
            )
        return 0

    def executar_fake(args, settings, cliente_fake, plano, **kw):
        estado["executar_chamadas"].append(
            {
                "pasta": plano.pasta,
                "ids": [f.id for f in plano.faixas],
                "numeros": [f.numero for f in plano.faixas],
                "totais": [f.total_faixas for f in plano.faixas],
                "colecao": [f.id for f in plano.colecao_completa],
                "caminhos": dict(plano.caminhos_colecao),
                **kw,
            }
        )
        codigo = estado["executar_codigo"]
        if codigo == 0 and not getattr(args, "dry_run", False):
            for faixa in plano.faixas:
                destino = os.path.join(
                    plano.pasta,
                    f"{faixa.numero or 1:02d}. {faixa.titulo}.mp3",
                )
                if not os.path.exists(destino):
                    from pathlib import Path

                    _mp3(Path(destino), faixa)
        if getattr(args, "atalho", False):
            total = len(plano.faixas)
            for numero, faixa in enumerate(plano.faixas, 1):
                atalho_mod.EMISSOR.tela(
                    numero,
                    total,
                    f"{faixa.artista} — {faixa.titulo}",
                    "pronta" if codigo == 0 else "falha",
                )
            atalho_mod.registrar(
                [
                    SimpleNamespace(
                        faixa=faixa,
                        erro="falha simulada" if codigo else "",
                        pulada=False,
                        qualidade_real="MP3 prévia 30s" if codigo == 0 else "",
                        aviso="",
                    )
                    for faixa in plano.faixas
                ]
            )
        return codigo

    def input_fake(prompt=""):
        estado["prompts"].append(prompt)
        if not estado["respostas"]:
            raise AssertionError(f"input inesperado: {prompt!r}")
        return estado["respostas"].pop(0)

    monkeypatch.setattr(cli, "_settings", settings_fake)
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente)
    monkeypatch.setattr(cli, "_baixar_ref", baixar_fake)
    monkeypatch.setattr(cli, "_executar_plano", executar_fake)
    monkeypatch.setattr(cli, "_terminal_interativo", lambda: estado["terminal"])
    monkeypatch.setattr("builtins.input", input_fake)
    yield estado
    _limpar_atalho()


# ------------------------------------------------------------------ coleções


def test_indice_nome_e_chave():
    assert col.indice_texto(3, 16) == "[03/16]"
    assert col.indice_texto(3, 100) == "[003/100]"
    assert col.nome_faixa("Um", "Artista", True) == "Um - Artista 🅴"
    assert col.chave_texto("  Canção—Azul! ") == "cancao azul"


def test_diff_sync_reconhece_sem_id_e_nunca_remove_sem_id():
    colecao = [
        _faixa("1", "Um"),
        _faixa("2", "Dois", isrc="ABC123"),
        _faixa("3", "Três"),
        _faixa("4", "Quatro"),
    ]
    locais = [
        col.ArquivoLocal("/x/01.mp3", deezer_id="1", titulo="Um", artista="Artista"),
        col.ArquivoLocal("/x/02.mp3", titulo="Outro", artista="Alguém", isrc="abc123"),
        col.ArquivoLocal("/x/03.mp3", titulo="Tres", artista="Artista"),
        col.ArquivoLocal("/x/04.mp3", titulo="Quatro", artista="Outro"),
        col.ArquivoLocal("/x/99.mp3", deezer_id="99", titulo="Órfã", artista="Alguém"),
    ]
    diff = col.diff_sync(colecao, locais)
    assert [f.id for f in diff.sincronizadas] == ["1", "2", "3"]
    assert [f.id for f in diff.a_baixar] == ["4"]
    assert [a.deezer_id for a in diff.orfas] == ["99"]
    assert set(diff.reconhecidas) == {"2", "3"}
    assert len(diff.sem_id) == 3


def test_mover_orfa_com_sidecars_sem_sobrescrever(tmp_path):
    pasta = tmp_path / "Mix"
    origem = pasta / "sub" / "01. Orfa.mp3"
    origem.parent.mkdir(parents=True)
    origem.write_bytes(b"audio-novo")
    origem.with_suffix(".lrc").write_text("letra nova")
    origem.with_suffix(".ttml").write_text("ttml novo")
    removidas = pasta / "_removidas"
    removidas.mkdir()
    (removidas / "01. Orfa.mp3").write_bytes(b"audio-antigo")
    (removidas / "01. Orfa.lrc").write_text("letra antiga")

    ocupados = col.ocupados_removidas(str(pasta))
    assert col.mover_orfa(str(pasta), str(origem), ocupados)
    assert (removidas / "01. Orfa.mp3").read_bytes() == b"audio-antigo"
    assert (removidas / "01. Orfa (2).mp3").read_bytes() == b"audio-novo"
    assert (removidas / "01. Orfa (2).lrc").read_text() == "letra nova"
    assert (removidas / "01. Orfa (2).ttml").read_text() == "ttml novo"
    assert not origem.exists()
    col.limpar_pastas_vazias(str(pasta))
    assert not (pasta / "sub").exists()
    assert pasta.exists()


def test_escanear_pasta_ignora_removidas_e_duplicatas(tmp_path):
    pasta = tmp_path / "Mix"
    _mp3(pasta / "01. Um.mp3", _faixa("1", "Um", isrc="ABC123", explicita=True))
    _mp3(pasta / "02. Sem id.mp3", _faixa("", "Sem id"))
    _mp3(pasta / "_removidas" / "99. Orfa.mp3", _faixa("99", "Orfa"))
    _mp3(pasta / "_duplicatas" / "98. Dup.mp3", _faixa("98", "Dup"))
    achados = col.escanear_pasta(str(pasta))
    assert sorted(a.deezer_id for a in achados) == ["", "1"]
    com_id = next(a for a in achados if a.deezer_id == "1")
    assert (com_id.titulo, com_id.artista, com_id.isrc, com_id.explicita) == (
        "Um",
        "Artista",
        "ABC123",
        True,
    )


def test_import_parsers_txt_e_csv(tmp_path):
    txt = tmp_path / "lista.txt"
    txt.write_text(
        "# comentário\n\n123\nhttps://www.deezer.com/br/track/456\n"
        "Artista - Um\nOutro: Dois\nTerceiro | Três\nSó Título\n",
        encoding="utf-8",
    )
    leitura = col.ler_playlist_import(str(txt))
    assert [e.deezer_id for e in leitura.entradas[:2]] == ["123", "456"]
    assert [(e.artista, e.titulo) for e in leitura.entradas[2:]] == [
        ("Artista", "Um"),
        ("Outro", "Dois"),
        ("Terceiro", "Três"),
        ("", "Só Título"),
    ]

    csv_pt = tmp_path / "lista.csv"
    csv_pt.write_text(
        "titulo;artista;album;isrc\nUm;Artista, Outro;Álbum;abc123\n",
        encoding="utf-8",
    )
    entrada = col.ler_playlist_import(str(csv_pt)).entradas[0]
    assert (entrada.titulo, entrada.artista, entrada.album, entrada.isrc) == (
        "Um",
        "Artista",
        "Álbum",
        "ABC123",
    )

    exportify = tmp_path / "exportify.csv"
    exportify.write_text(
        'Track Name,Artist Name(s),Album Name,ISRC\nUm,"Artista, Outro",Álbum,ABC123\n',
        encoding="utf-8",
    )
    entrada = col.ler_playlist_import(str(exportify)).entradas[0]
    assert (entrada.titulo, entrada.artista, entrada.isrc) == ("Um", "Artista", "ABC123")

    sem_cabecalho = tmp_path / "sem.csv"
    sem_cabecalho.write_text("Artista,Um\n", encoding="utf-8")
    entrada = col.ler_playlist_import(str(sem_cabecalho)).entradas[0]
    assert (entrada.artista, entrada.titulo) == ("Artista", "Um")


def _gravar_json(caminho, dados):
    caminho.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    return str(caminho)


def test_import_parsers_json_variantes(tmp_path):
    ultra = _gravar_json(
        tmp_path / "ultra.json",
        {
            "format": "ultra-playlist",
            "version": 1,
            "service": "tidal",
            "name": "Mix",
            "tracks": [{"title": "Um", "artist": "Artista", "isrc": "abc", "album": "Álbum"}],
        },
    )
    leitura = col.ler_playlist_import(ultra)
    assert leitura.nome == "Mix" and leitura.origem == "Ultra Playlist v1 (tidal)"
    assert leitura.entradas[0].isrc == "ABC"

    legado = _gravar_json(
        tmp_path / "legado.json",
        {"formato": "ultra-playlist", "nome": "Antiga", "faixas": [{"id": 123, "titulo": "Um"}]},
    )
    assert col.ler_playlist_import(legado).entradas[0].deezer_id == "123"

    spotify = _gravar_json(
        tmp_path / "spotify.json",
        {
            "items": [
                {
                    "track": {
                        "name": "Um",
                        "artists": [{"name": "Artista"}],
                        "album": {"name": "Álbum"},
                        "external_ids": {"isrc": "abc"},
                    }
                }
            ]
        },
    )
    entrada = col.ler_playlist_import(spotify).entradas[0]
    assert (entrada.titulo, entrada.artista, entrada.album, entrada.isrc) == (
        "Um",
        "Artista",
        "Álbum",
        "ABC",
    )

    jsp = _gravar_json(
        tmp_path / "listenbrainz.json",
        {"playlist": {"title": "LB", "track": [{"title": "Um", "creator": "Artista"}]}},
    )
    leitura = col.ler_playlist_import(jsp)
    assert leitura.nome == "LB" and leitura.entradas[0].artista == "Artista"

    listens = _gravar_json(
        tmp_path / "listens.json",
        {
            "payload": {
                "listens": [
                    {"track_metadata": {"track_name": "Um", "artist_name": "Artista"}},
                    {"track_metadata": {"track_name": "Um", "artist_name": "Artista"}},
                    {"track_metadata": {"track_name": "Dois", "artist_name": "Artista"}},
                ]
            }
        },
    )
    assert [e.titulo for e in col.ler_playlist_import(listens).entradas] == ["Um", "Dois"]

    outra = _gravar_json(
        tmp_path / "outra.json",
        [{"id": 123, "title": "Um", "artist": "Artista"}],
    )
    assert col.ler_playlist_import(outra).entradas[0].deezer_id == ""

    versao2 = _gravar_json(
        tmp_path / "v2.json",
        {"format": "ultra-playlist", "version": 2, "name": "Mix", "tracks": []},
    )
    with pytest.raises(DeezerUltraError, match="v2"):
        col.ler_playlist_import(versao2)


def test_casar_id_isrc_confirmado_e_erro():
    cliente = ClienteFake()
    cliente.faixas = {"1": _faixa("1", "Um"), "2": _faixa("2", "Dois", isrc="ABC123")}
    match = col.casar_entrada(cliente, col.EntradaImport(deezer_id="1"), 1)
    assert match.via == "id" and match.deezer_id() == "1"

    cliente.resultados = [_resultado("2", "Dois", isrc="")]
    match = col.casar_entrada(
        cliente,
        col.EntradaImport(titulo="Dois", artista="Artista", isrc="ABC123"),
        2,
    )
    assert match.via == "isrc" and cliente.faixa_chamadas[-1] == "2"

    def buscar(termo, tipo, limite, indice):
        if termo == "ABC123":
            return [_resultado("9", "Errada", isrc="OUTRO")]
        return [_resultado("2", "Dois", isrc="")]

    cliente.buscar_fn = buscar
    match = col.casar_entrada(
        cliente,
        col.EntradaImport(titulo="Dois", artista="Artista", isrc="ABC123"),
        2,
    )
    assert match.via == "fuzzy" and match.deezer_id() == "2"

    cliente.buscar_fn = lambda *a: (_ for _ in ()).throw(RuntimeError("rede caiu"))
    match = col.casar_entrada(cliente, col.EntradaImport(titulo="Um", artista="Artista"), 1)
    assert match.via == "sem-match" and match.erro == "rede caiu"


@pytest.mark.parametrize(
    ("score", "via"),
    [(0.75, "fuzzy"), (0.60, "duvida"), (0.59, "sem-match")],
)
def test_casar_limiares_fuzzy(monkeypatch, score, via):
    cliente = ClienteFake()
    cliente.resultados = [_resultado("1", "Um")]
    monkeypatch.setattr(col, "similaridade", lambda a, b: score)
    match = col.casar_entrada(cliente, col.EntradaImport(titulo="Um", artista="Artista"), 1)
    assert match.via == via
    assert match.casada is (via != "sem-match")


def test_manifesto_v1_e_force_idempotente(tmp_path):
    payload = col.manifesto_v1(
        "Mix",
        [
            {"title": "Um", "artist": "Artista", "isrc": "abc", "album": "Álbum"},
            {"title": "", "artist": "Ignorada"},
            {"title": "Dois", "artist": ""},
        ],
    )
    assert payload == {
        "format": "ultra-playlist",
        "version": 1,
        "service": "deezer",
        "name": "Mix",
        "tracks": [
            {"title": "Um", "artist": "Artista", "isrc": "ABC", "album": "Álbum"},
            {"title": "Dois", "artist": ""},
        ],
    }
    destino = tmp_path / "mix.json"
    col.gravar_manifesto(str(destino), payload, force=False)
    bytes_1 = destino.read_bytes()
    with pytest.raises(DeezerUltraError, match="--force"):
        col.gravar_manifesto(str(destino), payload, force=False)
    col.gravar_manifesto(str(destino), payload, force=True)
    assert destino.read_bytes() == bytes_1


# ------------------------------------------------------------------ lucky/search


def test_lucky_baixa_n_primeiros_com_indice_e_explicito(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [
        _resultado("1", "Um", explicita=True),
        _resultado("2", "Dois"),
        _resultado("3", "Três"),
        _resultado("4", "Quatro"),
    ]
    assert cli.main(["lucky", "amor", "-n", "3"]) == 0
    assert ambiente["baixar_chamadas"] == [("track", "1"), ("track", "2"), ("track", "3")]
    saida = capsys.readouterr().out
    assert "[01/03] Um - Artista 🅴" in saida
    assert "[03/03] Três - Artista" in saida
    assert "[+]" not in saida


def test_lucky_n_invalido_teto_e_falha_nao_aborta(ambiente, capsys):
    import deezer_dl.cli as cli

    for valor in ("0", "-1"):
        with pytest.raises(SystemExit) as exc:
            cli.main(["lucky", "amor", "-n", valor])
        assert exc.value.code == 2
    capsys.readouterr()

    ambiente["cliente"].resultados = [_resultado(str(i), f"Faixa {i}") for i in (1, 2, 3)]
    ambiente["baixar_falhas"] = {"2"}
    assert cli.main(["lucky", "amor", "-n", "101"]) == 1
    assert ambiente["cliente"].buscar_chamadas[-1][2] == 100
    assert [item[1] for item in ambiente["baixar_chamadas"]] == ["1", "2", "3"]
    saida = capsys.readouterr()
    assert "teto de 100" in saida.out
    assert "Faixa 2 - Artista" in saida.err


def test_search_termo_sem_tipo_e_cartao():
    estado = busca_mod.EstadoBusca(
        itens=[_resultado("1", "Um", explicita=True), _resultado("2", "Dois")],
        titulo="Busca: amor",
        tipo="track",
    )
    linhas = busca_mod.renderizar(estado, largura=80, preferencia="cartao")
    texto = "\n".join(linhas)
    assert "[01/02] Um - Artista 🅴" in texto
    assert "[02/02] Dois - Artista" in texto
    assert "[+]" not in texto


def test_search_termo_sem_tipo_busca_track(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [_resultado("1", "Um", explicita=True)]
    assert cli.main(["search", "amor", "--listar"]) == 0
    assert ambiente["cliente"].buscar_chamadas[-1][:2] == ("amor", "track")
    saida = capsys.readouterr().out
    assert "Um" in saida and "🅴" in saida and "[E]" not in saida and "[+]" not in saida


def test_search_menu_favoritos_submenu(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["terminal"] = True
    ambiente["respostas"] = ["5", "2", "q"]
    ambiente["cliente"].favoritos_albuns_lista = [
        _resultado("9", "Discovery", tipo="album", artista="Daft Punk")
    ]
    assert cli.main(["search", "--interativo"]) == 0
    saida = capsys.readouterr().out
    assert "O que buscar?" in saida
    assert "[5] Favoritos" in saida
    assert "Quais favoritos?" in saida
    assert "Favoritos: álbuns" in saida
    assert "Discovery" in saida
    assert ambiente["cliente"].buscar_chamadas == []


def test_search_menu_tipo_pergunta_termo(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    ambiente["terminal"] = True
    ambiente["respostas"] = ["1", "q"]
    ambiente["cliente"].resultados = [_resultado("1", "Um")]
    monkeypatch.setattr(busca_mod, "perguntar_termo", lambda tipo, historico, accent: "amor")
    assert cli.main(["search", "--interativo"]) == 0
    assert ambiente["cliente"].buscar_chamadas[-1][:2] == ("amor", "track")
    assert "Busca: amor" in capsys.readouterr().out


def test_search_tipo_favorites_minhas_playlists(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["terminal"] = True
    ambiente["respostas"] = ["4", "q"]
    ambiente["cliente"].minhas_playlists_lista = [_resultado("9", "Minha", tipo="playlist", artista="")]
    assert cli.main(["search", "-t", "favorites", "--interativo"]) == 0
    saida = capsys.readouterr().out
    assert "Minhas playlists" in saida and "Minha" in saida


def test_search_atalho_primeiro_sem_lista_e_nada_encontrado(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [_resultado("1", "Um"), _resultado("2", "Dois")]
    assert cli.main(["search", "amor", "--atalho"]) == 0
    assert ambiente["baixar_chamadas"] == [("track", "1")]
    saida = capsys.readouterr().out
    assert saida.startswith("Deezer: 1 baixada(s)")
    assert "Busca:" not in saida and "[01/" not in saida
    assert atalho_mod.EMISSOR.telas and all(len(t) <= 32 for t in atalho_mod.EMISSOR.telas)
    assert any("Um" in tela for tela in atalho_mod.EMISSOR.telas)

    _limpar_atalho()
    ambiente["cliente"].resultados = []
    assert cli.main(["search", "nada", "--atalho"]) == 1
    assert "Aviso: nada — nada encontrado" in capsys.readouterr().out


def test_search_atalho_enfileirar_com_nome(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [_resultado("1", "Um", explicita=True)]
    assert cli.main(["search", "amor", "--atalho", "--enfileirar"]) == 0
    assert ambiente["baixar_chamadas"] == []
    saida = capsys.readouterr().out
    assert "Aviso: Um - Artista 🅴 — na fila" in saida
    assert "Busca:" not in saida


def test_lucky_atalho_resumo_sem_lista(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [_resultado("1", "Um"), _resultado("2", "Dois")]
    assert cli.main(["lucky", "amor", "-n", "2", "--atalho"]) == 0
    saida = capsys.readouterr().out
    assert saida.startswith("Deezer: 2 baixada(s)")
    assert "[01/02]" not in saida
    assert all(len(tela) <= 32 for tela in atalho_mod.EMISSOR.telas)


# ------------------------------------------------------------------ sync


def _preparar_sync(ambiente, *, estado=None, completo=True):
    cliente = ambiente["cliente"]
    colecao = [
        _faixa("1", "Um"),
        _faixa("2", "Dois", explicita=True),
        _faixa("3", "Três", isrc="ABC123"),
    ]
    cliente.faixas = {f.id: f for f in colecao}
    cliente.playlist_obj = Playlist(id="99", titulo="Mix", faixas=list(colecao))
    pasta = ambiente["downloads"] / "Mix"
    _mp3(pasta / "01. Um.mp3", colecao[0])
    # Dono comprovado da pasta (sentinela da playlist 99).
    (pasta / ".missing.txt").write_text("#contexto:playlist-id:99:Mix\n", encoding="utf-8")
    if completo:
        _mp3(pasta / "03. Tres sem id.mp3", _faixa("", "Três", isrc="ABC123"))
        orfa = pasta / "99. Orfa.mp3"
        _mp3(orfa, _faixa("99", "Orfa", artista="Alguém", explicita=True))
        orfa.with_suffix(".lrc").write_text("letra nova")
        orfa.with_suffix(".ttml").write_text("ttml novo")
        removidas = pasta / "_removidas"
        removidas.mkdir(parents=True, exist_ok=True)
        (removidas / "99. Orfa.mp3").write_bytes(b"antigo")
        (removidas / "99. Orfa.lrc").write_text("letra antiga")
    if estado is not None:
        ambiente["cfg"].mkdir(parents=True, exist_ok=True)
        (ambiente["cfg"] / "sync-estado.json").write_text(
            json.dumps({"playlist:99": estado}),
            encoding="utf-8",
        )
    return pasta, colecao


def test_sync_diff_nominal_orfa_estado_e_idempotente(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 0
    saida = capsys.readouterr().out
    assert "SINCRONIZAÇÃO" in saida
    assert "[02/03] • Dois - Artista 🅴" in saida
    assert "Orfa - Alguém 🅴" in saida
    assert "_removidas/" in saida
    assert "[+]" not in saida
    chamada = ambiente["executar_chamadas"][0]
    assert chamada["ids"] == ["2"]
    assert chamada["numeros"] == [2]
    assert chamada["totais"] == [3]
    assert chamada["colecao"] == ["1", "2", "3"]
    assert chamada["caminhos"]["3"] == "03. Tres sem id.mp3"
    assert "03. Tres sem id.mp3" in (pasta / "playlist.m3u").read_text(encoding="utf-8")
    removidas = pasta / "_removidas"
    assert (removidas / "99. Orfa.mp3").read_bytes() == b"antigo"
    assert (removidas / "99. Orfa (2).mp3").exists()
    assert (removidas / "99. Orfa (2).lrc").read_text() == "letra nova"
    assert (removidas / "99. Orfa (2).ttml").read_text() == "ttml novo"
    assert (pasta / "03. Tres sem id.mp3").exists()
    estado = json.loads((ambiente["cfg"] / "sync-estado.json").read_text())
    assert estado["playlist:99"]["ids"] == ["1", "2", "3"]
    assert estado["playlist:99"]["pasta"] == str(pasta)

    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 0
    assert len(ambiente["executar_chamadas"]) == 1
    assert "já sincronizada" in capsys.readouterr().out
    assert (removidas / "99. Orfa (2).mp3").exists()


def test_sync_confirmacao_cancelar_e_aceitar(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    ambiente["terminal"] = True
    ambiente["respostas"] = ["n"]
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99"]) == 0
    assert ambiente["executar_chamadas"] == []
    assert (pasta / "99. Orfa.mp3").exists()
    assert not (ambiente["cfg"] / "sync-estado.json").exists()
    assert "cancelada" in capsys.readouterr().out

    ambiente["respostas"] = ["s"]
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99"]) == 0
    assert ambiente["executar_chamadas"][0]["ids"] == ["2"]
    assert not (pasta / "99. Orfa.mp3").exists()


def test_sync_dry_run_nao_baixa_move_nem_grava_estado(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "--dry-run"]) == 0
    saida = capsys.readouterr().out
    assert "prévia" in saida and "[02/03] • Dois - Artista 🅴" in saida
    assert ambiente["executar_chamadas"] == []
    assert (pasta / "99. Orfa.mp3").exists()
    assert not (ambiente["cfg"] / "sync-estado.json").exists()
    assert (pasta / ".missing.txt").read_text() == "#contexto:playlist-id:99:Mix\n"
    assert not (pasta / "playlist.m3u").exists()


def test_sync_falha_download_nao_move_orfa_nem_grava_estado(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    ambiente["executar_codigo"] = 1
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "--force"]) == 1
    assert (pasta / "99. Orfa.mp3").exists()
    assert not (ambiente["cfg"] / "sync-estado.json").exists()
    assert "remoções canceladas" in capsys.readouterr().out


def test_sync_download_new_e_missing(ambiente):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente, estado=["1", "2"], completo=False)
    assert (
        cli.main(
            [
                "sync-playlist",
                "https://www.deezer.com/playlist/99",
                "-y",
                "--download-new",
            ]
        )
        == 0
    )
    assert ambiente["executar_chamadas"][-1]["ids"] == ["3"]

    # Volta ao cenário: estado antigo e Três fora da pasta.
    (pasta / "03. Três.mp3").unlink()
    (ambiente["cfg"] / "sync-estado.json").write_text(
        json.dumps({"playlist:99": ["1", "2"]}),
        encoding="utf-8",
    )
    assert (
        cli.main(
            [
                "sync-playlist",
                "https://www.deezer.com/playlist/99",
                "-y",
                "--download-missing",
            ]
        )
        == 0
    )
    assert ambiente["executar_chamadas"][-1]["ids"] == ["2", "3"]


def test_sync_atalho_orfa_e_ja_sincronizada(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "--atalho", "-y"]) == 0
    saida = capsys.readouterr().out
    assert saida.startswith("Deezer: 1 baixada(s)")
    assert "Aviso: Orfa - Alguém 🅴 — movida p/ _removidas/" in saida
    assert "SINCRONIZAÇÃO" not in saida and "[02/03]" not in saida
    assert not (pasta / "99. Orfa.mp3").exists()
    assert all(len(tela) <= 32 for tela in atalho_mod.EMISSOR.telas)

    _limpar_atalho()
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "--atalho", "-y"]) == 0
    saida = capsys.readouterr().out
    assert "Aviso: Mix — já sincronizada" in saida
    assert len(ambiente["executar_chamadas"]) == 1


def test_sync_favoritos_pasta_propria(ambiente):
    import deezer_dl.cli as cli

    faixa = _faixa("1", "Um")
    ambiente["cliente"].favoritos_faixas_lista = [faixa]
    ambiente["cliente"].faixas = {"1": faixa}
    assert cli.main(["sync-favorites", "-y"]) == 0
    chamada = ambiente["executar_chamadas"][0]
    assert chamada["ids"] == ["1"]
    assert chamada["pasta"].endswith(os.path.join("downloads", "Playlist", "Favoritos"))


# ------------------------------------------------------------------ import/export


def _preparar_import(ambiente, monkeypatch, linhas):
    cliente = ambiente["cliente"]
    faixas = {
        "1": _faixa("1", "Um", explicita=True),
        "2": _faixa("2", "Dois"),
        "3": _faixa("3", "Três"),
    }
    cliente.faixas = faixas

    def buscar(termo, tipo, limite, indice):
        if "Um" in termo:
            return [_resultado("1", "Um", explicita=True)]
        if "Dois" in termo:
            return [_resultado("2", "Dois")]
        return [_resultado("3", "Três")]

    cliente.buscar_fn = buscar

    def similaridade(a, b):
        if "um" in b:
            return 1.0
        if "dois" in b:
            return 0.70
        return 0.40

    monkeypatch.setattr(col, "similaridade", similaridade)
    arquivo = ambiente["tmp"] / "import.txt"
    arquivo.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return arquivo


def test_import_menu_cancelar_nao_busca(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(ambiente, monkeypatch, ["Artista - Um"])
    ambiente["terminal"] = True
    ambiente["respostas"] = ["0"]
    assert cli.main(["import-playlist", str(arquivo)]) == 0
    saida = capsys.readouterr().out
    assert "IMPORTAR PLAYLIST" in saida
    assert "[1] Baixar" in saida and "[0] Cancelar" in saida
    assert "sem rota verificada" in saida
    assert ambiente["cliente"].buscar_chamadas == []
    assert ambiente["executar_chamadas"] == []


def test_import_menu_baixar_name_pasta_e_duplicada_uma_vez(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(
        ambiente,
        monkeypatch,
        ["Artista - Um", "Artista - Um", "Artista - Três"],
    )
    ambiente["terminal"] = True
    ambiente["respostas"] = ["1"]
    codigo = cli.main(["import-playlist", str(arquivo), "--name", "Minha Pasta"])
    assert codigo == 1  # Três ficou sem correspondência
    saida = capsys.readouterr().out
    assert "[01/03] ✓ Um - Artista 🅴" in saida
    assert "[+]" not in saida
    chamada = ambiente["executar_chamadas"][0]
    assert chamada["ids"] == ["1"]
    assert chamada["numeros"] == [1]
    assert chamada["totais"] == [3]
    assert chamada["pasta"].endswith(os.path.join("downloads", "Playlist", "Minha Pasta"))
    assert chamada["contexto"] == "playlist:Minha Pasta"


def test_import_dry_run_separa_encontradas_duvidas_e_sem_match(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(
        ambiente,
        monkeypatch,
        ["Artista - Um", "Artista - Dois", "Artista - Três"],
    )
    assert (
        cli.main(["import-playlist", str(arquivo), "--name", "Prévia", "--dry-run"]) == 1
    )  # dúvida/sem-match não é sucesso
    saida = capsys.readouterr().out
    assert "PRÉVIA DA IMPORTAÇÃO" in saida
    assert "Encontradas" in saida and "1 de 3" in saida
    assert "Dúvidas 60-75%" in saida
    assert "Sem correspondência" in saida
    assert ambiente["executar_chamadas"] == []
    assert not (ambiente["downloads"] / "Prévia").exists()


@pytest.mark.parametrize(("resposta", "codigo", "ids"), [("s", 0, ["2"]), ("n", 1, [])])
def test_import_duvida_pergunta_no_terminal(ambiente, monkeypatch, resposta, codigo, ids):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(ambiente, monkeypatch, ["Artista - Dois"])
    ambiente["terminal"] = True
    ambiente["respostas"] = ["1", resposta]
    assert cli.main(["import-playlist", str(arquivo)]) == codigo
    chamadas = ambiente["executar_chamadas"]
    assert (chamadas[0]["ids"] if chamadas else []) == ids


def test_import_auto_aceita_duvida_e_force_sozinho_nao(ambiente, monkeypatch):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(ambiente, monkeypatch, ["Artista - Dois"])
    ambiente["terminal"] = True
    ambiente["respostas"] = []
    assert cli.main(["import-playlist", str(arquivo), "--force"]) == 1
    assert ambiente["executar_chamadas"] == []

    assert cli.main(["import-playlist", str(arquivo), "--auto"]) == 0
    assert ambiente["executar_chamadas"][0]["ids"] == ["2"]


def test_import_atalho_sem_painel_com_avisos_nomeados(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(
        ambiente,
        monkeypatch,
        ["Artista - Um", "Artista - Dois", "Artista - Três"],
    )
    assert cli.main(["import-playlist", str(arquivo), "--name", "Mix", "--atalho"]) == 1
    saida = capsys.readouterr().out
    assert saida.startswith("Deezer: 1 baixada(s)")
    assert "Aviso: Dois - Artista — dúvida 70% não baixada" in saida
    assert "Aviso: Três - Artista — sem correspondência" in saida
    assert "IMPORTAR PLAYLIST" not in saida
    assert "MATCHING" not in saida
    assert "[01/03]" not in saida
    assert ambiente["executar_chamadas"][0]["ids"] == ["1"]


def test_export_playlist_v1_importavel(ambiente, capsys):
    import deezer_dl.cli as cli

    faixa = _faixa("1", "Um", isrc="ABC123")
    ambiente["cliente"].playlist_obj = Playlist(id="99", titulo="Mix", faixas=[faixa])
    ambiente["cliente"].faixas = {"1": faixa}
    ambiente["cliente"].resultados = [_resultado("1", "Um", isrc="ABC123")]
    destino = ambiente["tmp"] / "mix.json"
    assert (
        cli.main(
            [
                "export-playlist",
                "https://www.deezer.com/playlist/99",
                "-o",
                str(destino),
            ]
        )
        == 0
    )
    dados = json.loads(destino.read_text(encoding="utf-8"))
    assert dados == {
        "format": "ultra-playlist",
        "version": 1,
        "service": "deezer",
        "name": "Mix",
        "tracks": [{"title": "Um", "artist": "Artista", "isrc": "ABC123", "album": "Álbum"}],
    }
    capsys.readouterr()
    assert cli.main(["import-playlist", str(destino), "--dry-run"]) == 0
    assert "Encontradas" in capsys.readouterr().out


def test_export_pasta_local_sem_caminho(ambiente):
    import deezer_dl.cli as cli

    pasta = ambiente["tmp"] / "Minha Pasta"
    _mp3(pasta / "01. Um.mp3", _faixa("1", "Um", isrc="ABC123"))
    destino = ambiente["tmp"] / "local.json"
    assert cli.main(["export-playlist", str(pasta), "-o", str(destino)]) == 0
    texto = destino.read_text(encoding="utf-8")
    dados = json.loads(texto)
    assert dados["name"] == "Minha Pasta"
    assert dados["tracks"][0]["title"] == "Um"
    assert str(ambiente["tmp"]) not in texto
    assert "caminho" not in texto


def test_export_force_dry_run_json_puro_e_idempotente(ambiente, capsys):
    import deezer_dl.cli as cli

    faixa = _faixa("1", "Um", isrc="ABC123")
    ambiente["cliente"].playlist_obj = Playlist(id="99", titulo="Mix", faixas=[faixa])
    destino = ambiente["tmp"] / "mix.json"
    destino.write_text("antigo\n", encoding="utf-8")
    alvo = "https://www.deezer.com/playlist/99"

    assert cli.main(["export-playlist", alvo, "-o", str(destino)]) == 1
    assert "destino já existe" in capsys.readouterr().err
    assert destino.read_text() == "antigo\n"

    assert cli.main(["export-playlist", alvo, "-o", str(destino), "--force", "--dry-run"]) == 0
    assert "prévia" in capsys.readouterr().out
    assert destino.read_text() == "antigo\n"

    assert cli.main(["export-playlist", alvo, "-o", str(destino), "--force", "--json"]) == 0
    saida = capsys.readouterr().out
    dados = json.loads(saida)  # JSON puro: nada além do manifesto
    assert dados["format"] == "ultra-playlist"
    assert destino.read_text() == "antigo\n"  # --json não grava arquivo

    assert cli.main(["export-playlist", alvo, "-o", str(destino), "--force"]) == 0
    capsys.readouterr()
    assert json.loads(destino.read_text(encoding="utf-8")) == dados
    bytes_1 = destino.read_bytes()
    assert cli.main(["export-playlist", alvo, "-o", str(destino), "--force"]) == 0
    capsys.readouterr()
    assert destino.read_bytes() == bytes_1

    outro = ambiente["tmp"] / "outro.json"
    assert (
        cli.main(
            [
                "export-playlist",
                alvo,
                "-o",
                str(outro),
                "--force",
                "--dry-run",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["name"] == "Mix"
    assert not outro.exists()


# ------------------------------------------------------- devin PR #21


def test_chave_texto_preserva_alfabetos_nao_latinos():
    assert col.chave_texto("宇多田ヒカル") == "宇多田ヒカル"
    assert col.chave_texto("Земфира") == "земфира"
    assert col.chave_texto("ガラス") != col.chave_texto("カラス")
    assert col.chave_texto("カ\u3099ラス") == col.chave_texto("ガラス")
    assert col.chave_texto("Canção") == col.chave_texto("Cancao")
    assert col.similaridade("", "") == 0.0
    cliente = ClienteFake()
    cliente.resultados = [
        _resultado("1", "First Love", artista="別の歌手"),
        _resultado("2", "First Love", artista="宇多田ヒカル"),
    ]
    match = col.casar_entrada(cliente, col.EntradaImport(titulo="First Love", artista="宇多田ヒカル"), 1)
    assert match.via == "fuzzy" and match.deezer_id() == "2"


def test_diff_sync_previa_nao_dispensa_download_completo():
    colecao = [_faixa("1", "Um"), _faixa("2", "Dois")]
    locais = [
        col.ArquivoLocal("/x/01.mp3", deezer_id="1", titulo="Um", artista="Artista"),
        col.ArquivoLocal("/x/02.mp3", deezer_id="2", titulo="Dois", artista="Artista"),
    ]
    diff = col.diff_sync(colecao, locais, satisfaz=lambda caminho: caminho.endswith("02.mp3"))
    assert [f.id for f in diff.a_baixar] == ["1"]  # prévia: baixa completo
    assert [f.id for f in diff.sincronizadas] == ["2"]
    assert diff.orfas == []  # presença do ID nunca arquiva


def test_sync_homonima_recusa_e_legada_preserva_na_primeira(ambiente, capsys):
    import deezer_dl.cli as cli

    pasta, _colecao = _preparar_sync(ambiente)
    # Sentinela diz que a pasta é de outra playlist homônima.
    (pasta / ".missing.txt").write_text("#contexto:playlist-id:77:Mix\n", encoding="utf-8")
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 1
    assert ambiente["executar_chamadas"] == []
    assert (pasta / "99. Orfa.mp3").exists()
    assert "outra coleção homônima" in capsys.readouterr().err

    # Sem dono comprovado: 1ª sync baixa e preserva; 2ª move.
    (pasta / ".missing.txt").unlink()
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 0
    assert (pasta / "99. Orfa.mp3").exists()
    assert "órfãs preservadas" in capsys.readouterr().out
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 0
    assert not (pasta / "99. Orfa.mp3").exists()

    # Pasta apagada não bloqueia homônima nova pelo estado salvo.
    import shutil

    shutil.rmtree(pasta)
    ambiente["cliente"].playlist_obj = Playlist(id="77", titulo="Mix", faixas=[_faixa("7", "Sete")])
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/77", "-y"]) == 0
    assert ambiente["executar_chamadas"][-1]["ids"] == ["7"]
    # Nova dona registrada: repetir a 77 passa e a antiga é recusada.
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/77", "-y"]) == 0
    ambiente["cliente"].playlist_obj = Playlist(id="99", titulo="Mix", faixas=[_faixa("1", "Um")])
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99", "-y"]) == 1
    assert (ambiente["downloads"] / "Playlist" / "Mix" / "01. Sete.mp3").exists()


def test_sync_favoritos_pede_lista_completa_e_truncada_preserva(ambiente, capsys):
    import deezer_dl.cli as cli

    faixa = _faixa("1", "Um")
    pasta = ambiente["downloads"] / "Favoritos"
    _mp3(pasta / "01. Um.mp3", faixa)
    _mp3(pasta / "99. Orfa.mp3", _faixa("99", "Orfa"))
    (pasta / ".missing.txt").write_text("#contexto:playlist-id:favoritos:Favoritos\n", encoding="utf-8")
    limites = []

    def favoritos(limite=1000):
        limites.append(limite)
        return [faixa]

    ambiente["cliente"].favoritos_faixas = favoritos
    assert cli.main(["sync-favorites", "-y"]) == 0
    assert limites == [100000]
    assert not (pasta / "99. Orfa.mp3").exists()  # lista completa: move
    capsys.readouterr()

    # Lista exatamente no teto pode estar truncada: não move.
    _mp3(pasta / "98. Orfa.mp3", _faixa("98", "Orfa"))
    ambiente["cliente"].favoritos_faixas = lambda limite=1000: [faixa] * limite
    assert cli.main(["sync-favorites", "-y"]) == 0
    assert (pasta / "98. Orfa.mp3").exists()
    assert "truncada" in capsys.readouterr().out


def test_search_atalho_listar_nao_baixa_nem_enfileira(ambiente, capsys):
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = [_resultado("1", "Um")]
    assert cli.main(["search", "amor", "--atalho", "--listar", "--enfileirar"]) == 2  # conflito nomeado
    assert ambiente["baixar_chamadas"] == []
    assert "não combina" in capsys.readouterr().err


def test_import_respeita_filtros_data_gravadora_e_albums_only(ambiente, monkeypatch, capsys):
    import deezer_dl.cli as cli

    arquivo = _preparar_import(ambiente, monkeypatch, ["Artista - Um"])
    faixa = ambiente["cliente"].faixas["1"]
    faixa.data, faixa.ano, faixa.gravadora = "2010-01-01", 2010, "Selo A"
    assert cli.main(["import-playlist", str(arquivo), "--force", "--since", "2020"]) == 3
    assert ambiente["executar_chamadas"] == []
    assert "filtros de data/gravadora" in capsys.readouterr().out

    assert cli.main(["import-playlist", str(arquivo), "--force", "--filter-label", "Selo B"]) == 3
    assert ambiente["executar_chamadas"] == []
    capsys.readouterr()

    assert cli.main(["import-playlist", str(arquivo), "--force", "--albums-only"]) == 3
    assert ambiente["executar_chamadas"] == []
    assert "albums_only" in capsys.readouterr().out


def test_export_pasta_ignora_removidas_mas_exporta_arquivo_explicito(ambiente):
    import deezer_dl.cli as cli

    pasta = ambiente["tmp"] / "Mix"
    _mp3(pasta / "01. Um.mp3", _faixa("1", "Um"))
    _mp3(pasta / "_removidas" / "02. Dois.mp3", _faixa("2", "Dois"))
    destino = ambiente["tmp"] / "mix.json"
    assert cli.main(["export-playlist", str(pasta), "-o", str(destino)]) == 0
    dados = json.loads(destino.read_text(encoding="utf-8"))
    assert [t["title"] for t in dados["tracks"]] == ["Um"]

    arquivo = ambiente["tmp"] / "arquivo.json"
    assert cli.main(["export-playlist", str(pasta / "_removidas"), "-o", str(arquivo)]) == 0
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    assert [t["title"] for t in dados["tracks"]] == ["Dois"]


def test_force_sync_import_nao_forca_download(tmp_path, monkeypatch):
    """Devin integração: --force sem prompt não substitui existente."""
    import argparse

    import deezer_dl.cli as cli
    from deezer_dl.downloads import downloader

    settings = Settings(directory=str(tmp_path), quality=1, check_storage=False, lyrics=False)
    plano = downloader.planejar_album(settings, None, [_faixa("1", "Um")])
    vistos = []

    async def plano_fake(*args, **kwargs):
        vistos.append(plano.forcar)
        return []

    monkeypatch.setattr(cli, "baixar_plano", plano_fake)
    args = argparse.Namespace(dry_run=False, atalho=True, no_sentinel=True, no_m3u=True, force=True)
    assert (
        cli._executar_plano(
            args, settings, object(), plano, titulo="Álbum", subtitulo="Artista", forcar_download=False
        )
        == 0
    )
    assert vistos == [False]


def test_search_atalho_json_sem_resultado_nao_e_ok(ambiente, capsys):
    """Devin integração: código 1 com só aviso => ok false no JSON."""
    import deezer_dl.cli as cli

    ambiente["cliente"].resultados = []
    assert cli.main(["search", "nada", "--atalho-json"]) == 1
    saida = capsys.readouterr().out
    dados = json.loads(saida.strip().splitlines()[-1])
    assert dados["ok"] is False and dados["falhas"] == 1
