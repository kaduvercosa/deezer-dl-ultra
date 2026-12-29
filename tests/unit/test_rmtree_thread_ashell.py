"""``shutil.rmtree`` em thread trava no a-Shell: fora do programa.

Caso do Eduardo (2026-12-28): download parado em
``[01/02] Baixando: TOGETHER`` e o registro de travamento mostrando
o fio da letra parado no ``shutil.rmtree`` da pasta temporária
(``letras/servico.py``). O qobuz já evitava essa chamada em thread;
o deezer fazia exatamente ela -- na limpeza tardia da letra, no
fecho da busca e na lixeira automática (que roda em fio pelo
``em_fio`` do doctor). A limpeza agora é arquivo por arquivo
(``deezer_dl/nucleo/arquivos.py``) e este teste impede o retorno.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from deezer_dl.nucleo import arquivos
from deezer_dl.nucleo.arquivos import apagar_arvore

RAIZ = Path(__file__).resolve().parents[2]


def test_nenhum_rmtree_no_programa():
    ofensores = []
    for caminho in sorted((RAIZ / "deezer_dl").rglob("*.py")):
        texto = caminho.read_text(encoding="utf-8")
        for numero, linha in enumerate(texto.splitlines(), 1):
            codigo = linha.split("#", 1)[0]
            if "shutil.rmtree(" in codigo or "from shutil import" in codigo and "rmtree" in codigo:
                ofensores.append(f"{caminho.relative_to(RAIZ)}:{numero}: {linha.strip()}")
    assert ofensores == []


def test_apaga_arvore_aninhada(tmp_path):
    pasta = tmp_path / "tmp-letra"
    (pasta / "sub" / "funda").mkdir(parents=True)
    (pasta / "faixa.flac").write_bytes(b"x" * 10)
    (pasta / "sub" / "faixa.lrc").write_text("[00:01.00]oi", encoding="utf-8")
    (pasta / "sub" / "funda" / "faixa.ttml").write_text("<tt/>", encoding="utf-8")
    apagar_arvore(str(pasta))
    assert not pasta.exists()


def test_apaga_arquivo_e_pasta_vazia(tmp_path):
    arquivo = tmp_path / "solto.bin"
    arquivo.write_bytes(b"x")
    apagar_arvore(str(arquivo))
    assert not arquivo.exists()
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    apagar_arvore(str(vazia))
    assert not vazia.exists()


@pytest.mark.skipif(os.name == "nt", reason="symlink sem privilégio no Windows do CI")
def test_symlink_nunca_e_seguido(tmp_path):
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "segredo.bin").write_bytes(b"s")
    pasta = tmp_path / "tmp-letra"
    pasta.mkdir()
    (pasta / "link-pasta").symlink_to(fora)
    (pasta / "link-arquivo").symlink_to(fora / "segredo.bin")
    apagar_arvore(str(pasta))
    assert not pasta.exists()
    assert (fora / "segredo.bin").read_bytes() == b"s"
    # A própria raiz sendo symlink: apaga só o link.
    link = tmp_path / "link-raiz"
    link.symlink_to(fora)
    apagar_arvore(str(link))
    assert not link.exists() and (fora / "segredo.bin").exists()


def test_inexistente_ignora_ou_levanta(tmp_path):
    apagar_arvore(str(tmp_path / "nada"), ignorar_erros=True)
    with pytest.raises(OSError):
        apagar_arvore(str(tmp_path / "nada"))


def test_erro_num_arquivo_nao_para_os_outros_e_levanta(tmp_path, monkeypatch):
    pasta = tmp_path / "tmp-letra"
    pasta.mkdir()
    (pasta / "a.bin").write_bytes(b"a")
    (pasta / "b.bin").write_bytes(b"b")
    unlink_real = os.unlink

    def unlink_falho(caminho, *args, **kwargs):
        if os.path.basename(str(caminho)) == "a.bin":
            raise OSError("sem permissão")
        return unlink_real(caminho, *args, **kwargs)

    monkeypatch.setattr(arquivos.os, "unlink", unlink_falho)
    with pytest.raises(OSError, match="sem permissão"):
        apagar_arvore(str(pasta))
    # O outro arquivo saiu mesmo com o erro; a pasta fica com o resto.
    assert not (pasta / "b.bin").exists()
    assert (pasta / "a.bin").exists()
    # Ignorando erros, nada levanta (limpeza de temporário).
    apagar_arvore(str(pasta), ignorar_erros=True)
    assert (pasta / "a.bin").exists()


@pytest.mark.skipif(os.name == "nt", reason="corrida dir_fd/O_NOFOLLOW é do caminho Unix/a-Shell")
def test_corrida_troca_pasta_por_symlink_nao_sai_da_arvore(tmp_path, monkeypatch):
    # Apontamento do Devin (PR #55): outro processo troca uma pasta
    # já verificada por symlink p/ fora durante a varredura; a
    # limpeza não pode apagar nada fora da árvore.
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "segredo.bin").write_bytes(b"s")
    pasta = tmp_path / "lixeira"
    sub = pasta / "sub"
    sub.mkdir(parents=True)
    (sub / "dentro.bin").write_bytes(b"d")
    (pasta / "irmao.bin").write_bytes(b"i")
    scandir_real = os.scandir
    trocou = {"feito": False}

    def scandir_com_troca(alvo):
        resultado = scandir_real(alvo)
        entradas = list(resultado)
        resultado.close()
        if not trocou["feito"] and any(e.name == "sub" for e in entradas):
            trocou["feito"] = True
            sub.rename(pasta / "sub-real")
            sub.symlink_to(fora)
        return contextlib.nullcontext(iter(entradas))

    monkeypatch.setattr(arquivos.os, "scandir", scandir_com_troca)
    with pytest.raises(OSError):
        apagar_arvore(str(pasta))
    assert trocou["feito"]
    assert (fora / "segredo.bin").read_bytes() == b"s"  # fora intacto
    assert not (pasta / "irmao.bin").exists()  # irmão saiu mesmo assim


@pytest.mark.skipif(os.name == "nt", reason="descritores dir_fd são do caminho Unix/a-Shell")
def test_arvore_larga_nao_estoura_descritores(tmp_path, monkeypatch):
    # Apontamento do Devin (PR #56): abrir todas as subpastas irmãs
    # de uma vez estourava o limite de descritores e a lixeira
    # ficava pela metade. Profundidade primeiro: só o ramo ativo.
    pasta = tmp_path / "lixeira"
    for indice in range(200):
        sub = pasta / f"album-{indice:03d}"
        sub.mkdir(parents=True)
        (sub / "faixa.flac").write_bytes(b"x")
    abertos = {"agora": 0, "maximo": 0}
    open_real, close_real = os.open, os.close

    def open_contando(*args, **kwargs):
        fd = open_real(*args, **kwargs)
        abertos["agora"] += 1
        abertos["maximo"] = max(abertos["maximo"], abertos["agora"])
        return fd

    def close_contando(fd):
        abertos["agora"] -= 1
        return close_real(fd)

    monkeypatch.setattr(arquivos.os, "open", open_contando)
    monkeypatch.setattr(arquivos.os, "close", close_contando)
    apagar_arvore(str(pasta))
    assert not pasta.exists()
    assert abertos["maximo"] <= 3  # raiz + subpasta da vez (+ margem)


def test_reserva_por_caminho_sem_dir_fd(tmp_path, monkeypatch):
    # Windows não tem dir_fd: a reserva confere lstat por entrada.
    monkeypatch.setattr(arquivos, "_COM_DIR_FD", False)
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "segredo.bin").write_bytes(b"s")
    pasta = tmp_path / "tmp-letra"
    (pasta / "sub").mkdir(parents=True)
    (pasta / "sub" / "faixa.lrc").write_text("oi", encoding="utf-8")
    if os.name != "nt":
        (pasta / "link").symlink_to(fora)
    apagar_arvore(str(pasta))
    assert not pasta.exists()
    assert (fora / "segredo.bin").read_bytes() == b"s"
    apagar_arvore(str(tmp_path / "nada"), ignorar_erros=True)
    with pytest.raises(OSError):
        apagar_arvore(str(tmp_path / "nada"))


def test_reserva_por_caminho_erro_nao_para_os_outros(tmp_path, monkeypatch):
    monkeypatch.setattr(arquivos, "_COM_DIR_FD", False)
    pasta = tmp_path / "tmp-letra"
    pasta.mkdir()
    (pasta / "a.bin").write_bytes(b"a")
    (pasta / "b.bin").write_bytes(b"b")
    unlink_real = os.unlink

    def unlink_falho(caminho, *args, **kwargs):
        if os.path.basename(str(caminho)) == "a.bin":
            raise OSError("sem permissão")
        return unlink_real(caminho, *args, **kwargs)

    monkeypatch.setattr(arquivos.os, "unlink", unlink_falho)
    with pytest.raises(OSError, match="sem permissão"):
        apagar_arvore(str(pasta))
    assert not (pasta / "b.bin").exists()
    assert (pasta / "a.bin").exists()


@pytest.mark.skipif(os.name == "nt", reason="descritores dir_fd são do caminho Unix/a-Shell")
def test_falhas_de_abertura_varredura_e_remocao(tmp_path, monkeypatch):
    pasta = tmp_path / "tmp-letra"
    pasta.mkdir()
    (pasta / "faixa.bin").write_bytes(b"x")
    # Raiz vira ilegível entre o lstat e a abertura: nada é tocado.
    open_real = os.open

    def open_falho(caminho, *args, **kwargs):
        if str(caminho) == str(pasta):
            raise OSError("trocou")
        return open_real(caminho, *args, **kwargs)

    monkeypatch.setattr(arquivos.os, "open", open_falho)
    with pytest.raises(OSError, match="trocou"):
        apagar_arvore(str(pasta))
    assert (pasta / "faixa.bin").exists()
    monkeypatch.undo()
    # Varredura falhando: erro registrado e o resto não é apagado.
    monkeypatch.setattr(arquivos.os, "scandir", lambda alvo: (_ for _ in ()).throw(OSError("sem leitura")))
    with pytest.raises(OSError, match="sem leitura"):
        apagar_arvore(str(pasta))
    assert (pasta / "faixa.bin").exists()
    monkeypatch.undo()
    # stat de um filho falhando não para os irmãos.
    (pasta / "outra.bin").write_bytes(b"y")
    stat_real = os.stat

    def stat_falho(caminho, *args, **kwargs):
        if caminho == "faixa.bin":
            raise OSError("sumiu")
        return stat_real(caminho, *args, **kwargs)

    monkeypatch.setattr(arquivos.os, "stat", stat_falho)
    with pytest.raises(OSError, match="sumiu"):
        apagar_arvore(str(pasta))
    assert not (pasta / "outra.bin").exists()
    assert (pasta / "faixa.bin").exists()


def test_no_ios_nao_lista_por_descritor(tmp_path, monkeypatch):
    # a-Shell: scandir(fd) em thread nunca retorna.
    monkeypatch.setattr(arquivos, "eh_ios", lambda: True)
    scandir_real = os.scandir
    listdir_real = os.listdir

    def so_caminho(real):
        def listar(alvo="."):
            assert not isinstance(alvo, int), "listagem por descritor no iOS"
            return real(alvo)

        return listar

    monkeypatch.setattr(arquivos.os, "scandir", so_caminho(scandir_real))
    monkeypatch.setattr(arquivos.os, "listdir", so_caminho(listdir_real))
    pasta = tmp_path / "tmp-letra"
    (pasta / "sub").mkdir(parents=True)
    (pasta / "sub" / "faixa.lrc").write_text("oi", encoding="utf-8")
    apagar_arvore(str(pasta))
    monkeypatch.undo()
    assert not pasta.exists()


def test_tracklist_nao_nasce_para_faixa_avulsa(tmp_path):
    from deezer_dl.api.models import Faixa
    from deezer_dl.configuracao.settings import Settings
    from deezer_dl.downloads.downloader import PlanoLote, preparar_album

    faixa = Faixa(id="1", titulo="T1", artista="A", album="Al", album_id="9", numero=1)
    settings = Settings(directory=str(tmp_path))
    avulsa = tmp_path / "avulsa"
    plano = PlanoLote(faixas=[faixa], pasta=str(avulsa), album_completo=False, faixa_avulsa=True)
    assert preparar_album(settings, plano) == ("", "")
    assert not list(avulsa.glob("*Tracklist*"))
    # Single ou álbum reduzido a uma faixa por filtro continua ganhando.
    inteiro = PlanoLote(
        faixas=[faixa],
        pasta=str(tmp_path / "single"),
        album_completo=False,
        destinos={0: str(tmp_path / "single" / "01. T1.flac")},
    )
    assert preparar_album(settings, inteiro)[1].endswith("Tracklist.txt")
