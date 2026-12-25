import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _sem_rede_externa(monkeypatch, tmp_path):
    """Letras/capa Apple são rede de verdade: fora dos testes unitários.

    Quem testa esses caminhos injeta motor/cliente falso e religa.
    A fila única dos testes mora numa pasta temporária própria.
    """
    import deezer_dl.downloads.capa as capa_mod
    import deezer_dl.letras.servico as letras_mod

    async def _sem_capa_apple(settings, faixa, faixas_album):
        return "", ""

    monkeypatch.setattr(capa_mod, "_capa_apple", _sem_capa_apple)
    monkeypatch.setattr(
        letras_mod,
        "buscar_e_gravar",
        lambda settings, faixa, caminho, **kwargs: {"success": False, "source": None},
    )
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
