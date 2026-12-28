"""Limpeza recursiva segura em qualquer thread, inclusive no a-Shell.

``shutil.rmtree`` chamado de uma thread pode travar no a-Shell/iOS
(caso conhecido do qobuz e reproduzido no deezer ao limpar a pasta
temporária da letra): o fio fica parado dentro da chamada e o resto
do programa só espera. Aqui a árvore sai arquivo por arquivo, com
``os.scandir``/``os.unlink``/``os.rmdir``, sem essa chamada.

Symlink nunca é seguido: link para arquivo ou pasta apaga só o link,
inclusive se uma entrada trocar para symlink durante a varredura.
"""

from __future__ import annotations

import os
import stat

__all__ = ["apagar_arvore"]


def apagar_arvore(caminho: str, *, ignorar_erros: bool = False) -> None:
    """Apaga arquivo/pasta recursivamente, sem ``shutil.rmtree``.

    Com ``ignorar_erros``, qualquer falha é engolida (limpeza de
    temporário nunca derruba o lote). Sem ele, tenta apagar tudo o
    que der e levanta o primeiro ``OSError`` no fim -- quem chama
    (lixeira) conta a entrada como erro em vez de sucesso.
    """
    primeiro_erro: OSError | None = None

    def registrar(erro: OSError) -> None:
        nonlocal primeiro_erro
        if primeiro_erro is None:
            primeiro_erro = erro

    # Pilha de (caminho, filhos já varridos): pasta só sai depois
    # dos filhos, sem recursão (árvore funda não estoura a pilha).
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
            with os.scandir(atual) as varredura:
                filhos = [filho.path for filho in varredura]
        except OSError as erro:
            registrar(erro)
            # Sem varrer não dá p/ saber os filhos; tenta a pasta
            # mesmo assim (pode ter esvaziado entre o lstat e aqui).
            pilha.append((atual, True))
            continue
        pilha.append((atual, True))
        pilha.extend((filho, False) for filho in filhos)
    if primeiro_erro is not None and not ignorar_erros:
        raise primeiro_erro
