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

    async def _sem_capa_apple(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "", "", "sem rede nos testes"

    monkeypatch.setattr(capa_mod, "_capa_apple", _sem_capa_apple)
    monkeypatch.setattr(
        letras_mod,
        "buscar_e_gravar",
        lambda settings, faixa, caminho, **kwargs: {"success": False, "source": None},
    )
    import deezer_dl.cli as cli_mod

    def _catalogo_fake(*args, **kwargs):
        ao = kwargs.get("ao_processar")
        arquivos = args[3] if len(args) > 3 else []
        if ao is not None and not kwargs.get("dry_run"):
            for caminho in arquivos:
                ao(caminho)
        return 0, [], {}

    monkeypatch.setattr(cli_mod, "_tags_catalogo_retroativas", _catalogo_fake)
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    # Teste unitário não toca rede externa (só 127.0.0.1): proxy do
    # ambiente não pode quebrar nem desviar o cliente HTTP local.
    for variavel in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "no_proxy",
        "NO_PROXY",
    ):
        monkeypatch.delenv(variavel, raising=False)
