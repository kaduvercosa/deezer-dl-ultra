"""Telas básicas/design: accent só em comando/rótulo, respiro, estreito.

Matriz dos modos seguros (sem rede/conta) em largura larga e
estreita: nenhuma linha estoura, accent presente, explicação na cor
padrão. Completion/config get/JSON/Atalho são texto de máquina e
ficam fora da regra visual.
"""

from __future__ import annotations

import re

import pytest

from deezer_dl import cli
from deezer_dl.ui.apresentacao import aviso, linha, prompt
from deezer_dl.ui.home import home_texto

_ANSI = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;;[^\x07\x1b]*(\x07|\x1b\\)")
_ACCENT = "38;2;95;168;211"


def _sem_ansi(texto: str) -> str:
    return _ANSI.sub("", texto)


@pytest.fixture(autouse=True)
def _cor_forcada(monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("DEEZER_DL_NO_UPDATE_CHECK", "1")


def test_linha_accent_so_rotulo_e_comando():
    texto = linha("Baixar: dzdl dl <ID> [--preview] depois confira a pasta")
    assert f"\x1b[{_ACCENT}mBaixar:\x1b[0m" in texto
    assert f"\x1b[{_ACCENT}mdzdl dl\x1b[0m" in texto
    # Explicação/flags na cor padrão: sem ANSI depois do comando.
    assert "[--preview] depois confira a pasta" in texto
    assert texto.count(_ACCENT) == 2


def test_linha_estreita_quebra_alinhada_sem_estourar(monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    texto = linha("Update: ainda não publicado no PyPI (primeira release pendente)")
    linhas = _sem_ansi(texto).splitlines()
    assert all(len(parte) <= 40 for parte in linhas)
    assert linhas[1].startswith("        (")  # continuação após "Update: "


def test_aviso_marcador_tom_rotulo_accent_e_quebra(monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    texto = aviso("Fila: link não aceito na fila única, confira o endereço colado")
    assert texto.startswith("\x1b[33m[!]\x1b[0m ")
    assert f"\x1b[{_ACCENT}mFila:\x1b[0m" in texto
    assert all(len(parte) <= 40 for parte in _sem_ansi(texto).splitlines())
    erro = aviso("referência Deezer não reconhecida", erro=True)
    assert erro.startswith("\x1b[31m[!]\x1b[0m ")


def test_prompt_rotulo_e_traco_accent_valor_padrao(monkeypatch):
    texto = prompt("Pasta de download", "~/Music")
    assert texto == f"\x1b[{_ACCENT}mPasta de download:\x1b[0m [~/Music]\n\x1b[{_ACCENT}m- \x1b[0m"
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    assert prompt("Pasta de download", "~/Music") == "Pasta de download [~/Music]:\n- "


def test_home_estreita_dzdl_sem_estourar(monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    texto = home_texto(logado=False, pasta="~/Music", qualidade="FLAC")
    linhas = _sem_ansi(texto).splitlines()
    assert all(len(parte) <= 40 for parte in linhas), [p for p in linhas if len(p) > 40]
    assert "Sessão" in texto and _ACCENT in texto
    monkeypatch.setenv("COLUMNS", "100")
    larga = home_texto(logado=True, pasta="~/Music", qualidade="FLAC")
    assert all(len(parte) <= 100 for parte in _sem_ansi(larga).splitlines())


def test_erro_de_uso_ptbr_comandos_quebrados_accent(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "40")
    with pytest.raises(SystemExit) as saida_erro:
        cli.main(["xyz"])
    assert saida_erro.value.code == 2
    erro = capsys.readouterr().err
    assert "Comando desconhecido: 'xyz'." in _sem_ansi(erro)
    assert "Comandos:" in _sem_ansi(erro)
    assert _ACCENT in erro
    assert all(len(parte) <= 40 for parte in _sem_ansi(erro).splitlines())
    with pytest.raises(SystemExit):
        cli.main(["dl"])
    erro = capsys.readouterr().err
    assert "Faltam argumentos: alvos." in _sem_ansi(erro)
    assert "the following" not in erro


def test_matriz_modos_basicos_largo_e_estreito(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    musica = tmp_path / "Music"
    musica.mkdir()
    (musica / "lista.csv").write_text("Artista - Musica\n", encoding="utf-8")
    # Import novo casa no catálogo: cliente falso, matriz sem rede.
    from types import SimpleNamespace

    from deezer_dl.api.models import ResultadoBusca

    resultado = ResultadoBusca(id="1", titulo="Musica", tipo="track", artista="Artista")
    monkeypatch.setattr(cli, "_cliente", lambda *a, **k: SimpleNamespace(buscar=lambda *a, **k: [resultado]))
    casos = [
        (["auth"], 1),
        (["config", "show"], 0),
        (["config", "path"], 0),
        (["perfis"], 0),
        (["perfil"], 0),
        (["hooks"], 0),
        (["atalho"], 0),
        (["fila", "listar"], 0),
        (["library", str(musica)], 0),
        (["stats", str(musica)], 0),
        (["scan", str(musica)], 0),
        (["duplicates", str(musica)], 0),
        (["cleanup", str(musica)], 0),
        (["organize", "--dry-run", str(musica)], 0),
        (["tags", str(musica)], 0),
        (["lyrics", str(musica)], 0),
        (["artists", str(musica)], 0),
        (["sync-db", str(musica)], 0),
        (["doctor"], 0),
        (["logout", "-y"], 0),
        (["import-playlist", str(musica / "lista.csv"), "--dry-run"], 0),
        (["inspect", str(musica / "nada.flac")], 1),
        (["dl", "https://exemplo.com/x"], 1),
        (["adicionar", "https://exemplo.com/x"], 1),
        (["retry", str(musica)], 0),
    ]
    for colunas in ("100", "40"):
        monkeypatch.setenv("COLUMNS", colunas)
        for argv, esperado in casos:
            assert cli.main(argv) == esperado, argv
            captura = capsys.readouterr()
            saida = captura.out + captura.err
            assert _ACCENT in saida, (colunas, argv)
            largas = [p for p in _sem_ansi(saida).splitlines() if len(p) > int(colunas)]
            assert not largas, (colunas, argv, largas[:3])
            assert "[+] [" not in _sem_ansi(saida), (colunas, argv)


def test_doctor_respiro_entre_painel_e_resumo(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "100")
    assert cli.main(["doctor"]) == 0
    linhas = _sem_ansi(capsys.readouterr().out).splitlines()
    indice = next(i for i, parte in enumerate(linhas) if "Doctor:" in parte)
    assert linhas[indice - 1] == ""  # respiro, nada agarrado no painel


def test_linha_url_inteira_no_estreito(monkeypatch):
    monkeypatch.setenv("COLUMNS", "24")
    texto = _sem_ansi(linha("Página local de login aberta em: http://127.0.0.1:11113/"))
    assert "http://127.0.0.1:11113/" in [parte.strip() for parte in texto.splitlines()]


def test_erro_valor_invalido_identifica_opcao(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "40")
    with pytest.raises(SystemExit):
        cli.main(["search", "abba", "-t", "faixa"])
    erro = _sem_ansi(capsys.readouterr().err)
    assert "Valor inválido para -t" in " ".join(erro.split())
    assert "Comando desconhecido" not in erro
