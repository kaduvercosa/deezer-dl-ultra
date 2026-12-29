"""Limpeza recursiva segura em qualquer thread, inclusive no a-Shell.

``shutil.rmtree`` chamado de uma thread pode travar no a-Shell/iOS
(caso conhecido do qobuz e reproduzido no deezer ao limpar a pasta
temporária da letra): o fio fica parado dentro da chamada e o resto
do programa só espera. Aqui a árvore sai arquivo por arquivo, com
``os.scandir``/``os.unlink``/``os.rmdir``, sem essa chamada.

Symlink nunca é seguido -- nem na corrida de outro processo trocar
uma pasta já verificada por um link para fora da árvore (apontamento
do Devin no PR #55): onde a plataforma aceita ``dir_fd`` (iOS/
a-Shell, Linux, macOS), cada pasta é aberta uma vez com
``O_NOFOLLOW`` e os filhos são apagados pelo descritor do pai, sem
resolver caminho de novo; troca por symlink faz a abertura falhar
em vez de seguir o link. Sem ``dir_fd`` (Windows), vale a varredura
por caminho, conferindo ``lstat`` de cada entrada antes de descer.

No a-Shell/iOS vale sempre a varredura por caminho: listar pasta por
descritor (``os.scandir(fd)``) numa thread nunca retorna (registro do
``faulthandler`` no aparelho, 2026-12-29).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable

from deezer_dl.configuracao.paths import eh_ios

__all__ = ["apagar_arvore"]

# dir_fd em tudo que a travessia usa; scandir aceita descritor sem
# estar em supports_dir_fd (o argumento é o próprio caminho/fd).
_COM_DIR_FD = all(
    funcao in os.supports_dir_fd for funcao in (os.open, os.stat, os.unlink, os.rmdir)
) and hasattr(os, "O_NOFOLLOW")


def apagar_arvore(caminho: str, *, ignorar_erros: bool = False) -> None:
    """Apaga arquivo/pasta recursivamente, sem ``shutil.rmtree``.

    Com ``ignorar_erros``, qualquer falha é engolida (limpeza de
    temporário nunca derruba o lote). Sem ele, tenta apagar tudo o
    que der e levanta o primeiro ``OSError`` no fim -- quem chama
    (lixeira) conta a entrada como erro em vez de sucesso.
    """
    erros: list[OSError] = []

    def registrar(erro: OSError) -> None:
        if not erros:
            erros.append(erro)

    if _COM_DIR_FD and not eh_ios():
        _apagar_com_descritores(caminho, registrar)
    else:
        _apagar_por_caminho(caminho, registrar)
    if erros and not ignorar_erros:
        raise erros[0]


def _flags_pasta() -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    return flags | getattr(os, "O_CLOEXEC", 0)


def _apagar_com_descritores(caminho: str, registrar: Callable[[OSError], None]) -> None:
    """Travessia presa aos descritores: caminho nunca é resolvido 2x."""
    try:
        info = os.lstat(caminho)
    except OSError as erro:
        registrar(erro)
        return
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        try:
            os.unlink(caminho)
        except OSError as erro:
            registrar(erro)
        return
    try:
        raiz_fd = os.open(caminho, _flags_pasta())
    except OSError as erro:
        # Trocou por symlink/arquivo entre o lstat e a abertura:
        # O_NOFOLLOW recusa seguir; nada fora da árvore é tocado.
        registrar(erro)
        return
    # Pilha de quadros (fd, nome no pai, fd do pai, filhos, próximo).
    # Profundidade primeiro, abrindo cada subpasta só na vez dela:
    # os descritores abertos são só os do ramo ativo, então árvore
    # rasa e larga (lixeira com centenas de álbuns irmãos) não
    # estoura o limite de descritores (apontamento do Devin, PR #56).
    # O pai fica aberto até os filhos saírem; a pasta sai pelo nome
    # no descritor do pai, nunca por caminho resolvido de novo.
    pilha: list[list] = [[raiz_fd, None, None, _listar(raiz_fd, registrar), 0]]
    while pilha:
        quadro = pilha[-1]
        fd, nome, pai_fd, filhos, proximo = quadro
        if proximo >= len(filhos):
            pilha.pop()
            os.close(fd)
            try:
                if nome is None:
                    os.rmdir(caminho)
                else:
                    os.rmdir(nome, dir_fd=pai_fd)
            except OSError as erro:
                registrar(erro)
            continue
        quadro[4] = proximo + 1
        filho = filhos[proximo]
        try:
            info_filho = os.stat(filho, dir_fd=fd, follow_symlinks=False)
        except OSError as erro:
            registrar(erro)
            continue
        if stat.S_ISLNK(info_filho.st_mode) or not stat.S_ISDIR(info_filho.st_mode):
            try:
                os.unlink(filho, dir_fd=fd)
            except OSError as erro:
                registrar(erro)
            continue
        try:
            filho_fd = os.open(filho, _flags_pasta(), dir_fd=fd)
        except OSError as erro:
            # Virou symlink entre o stat e a abertura (ou sem
            # permissão): recusa seguir e segue p/ os irmãos.
            registrar(erro)
            continue
        pilha.append([filho_fd, filho, fd, _listar(filho_fd, registrar), 0])


def _listar(fd: int, registrar: Callable[[OSError], None]) -> list[str]:
    try:
        with os.scandir(fd) as varredura:
            return [filho.name for filho in varredura]
    except OSError as erro:
        registrar(erro)
        return []


def _apagar_por_caminho(caminho: str, registrar: Callable[[OSError], None]) -> None:
    """Reserva por caminho (Windows e a-Shell/iOS): lstat de cada entrada."""
    pilha: list[tuple[str, bool]] = [(caminho, False)]
    while pilha:
        atual, varrido = pilha.pop()
        if varrido:
            try:
                os.rmdir(atual)
            except OSError as erro:
                registrar(erro)
            continue
        try:
            info = os.lstat(atual)
        except OSError as erro:
            registrar(erro)
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            try:
                os.unlink(atual)
            except OSError as erro:
                registrar(erro)
            continue
        try:
            filhos = [os.path.join(atual, nome) for nome in os.listdir(atual)]
        except OSError as erro:
            registrar(erro)
            pilha.append((atual, True))
            continue
        pilha.append((atual, True))
        pilha.extend((filho, False) for filho in filhos)
