import contextlib
import os
import sys
from collections.abc import Iterator

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _reiniciar_superficie_demora() -> None:
    """Zera o vigia de demora e o dono do bloco transitório.

    O vigia padrão de ``ultra_core.demora`` é estado global do
    processo: ``_configurar_demora_da_cli`` (via ``main``) grava
    escritor/``tty=True``/limiares nele e uma espera aberta num
    teste (download em fio que o teste não esperou) continua
    registrada. Sem reset, o teste seguinte que apaga a linha
    viva chama ``_tick_vigia_demora`` e a espera velha redesenha
    no stderr dele (CI py3.13: ``Aguardando: Deezer · 24s`` após
    o limpar de ``test_linha_viva_desenha_some...``, dependente
    da ordem sob pytest-randomly). Qobuz/tidal/ultra já isolam
    assim; o deezer era o único sem. O dono/linha atual do bloco
    transitório são a mesma superfície: ``desenhar`` nem desenha
    se um dono velho ("barra") ficou registrado.
    """
    from ultra_core.demora import reiniciar_demora_para_testes

    reiniciar_demora_para_testes()
    cli_mod = sys.modules.get("deezer_dl.cli")
    if cli_mod is not None:
        with cli_mod._TRAVA_TERMINAL:
            cli_mod._DONO_STDERR["nome"] = ""
            cli_mod._DONO_STDERR["barra"] = None
            cli_mod._LINHA_ETAPAS_ATUAL = None
            cli_mod._TRANSITORIA_LINHAS = 0
            cli_mod._SEPARADOR_PENDENTE = False
            cli_mod._TRANSITORIA_SEPARADA = False


@contextlib.contextmanager
def demora_isolada() -> Iterator[None]:
    """Vigia padrão limpo ao entrar e ao sair; ambiente restaurado.

    É o mecanismo da fixture autouse, exposto como contextmanager
    para o teste determinístico de isolamento exercitá-lo sem
    depender da ordem de execução dos testes (igual ultra/tidal).
    """
    modo_env = os.environ.pop("ULTRA_CORE_DEMORA", None)
    _reiniciar_superficie_demora()
    try:
        yield
    finally:
        _reiniciar_superficie_demora()
        if modo_env is None:
            os.environ.pop("ULTRA_CORE_DEMORA", None)
        else:
            os.environ["ULTRA_CORE_DEMORA"] = modo_env


@pytest.fixture(autouse=True)
def _demora_isolada() -> Iterator[None]:
    """Nenhum teste herda nem deixa superfície de demora p/ o próximo.

    Definida antes das outras fixtures autouse para montar
    primeiro e desmontar por último.
    """
    with demora_isolada():
        yield


@pytest.fixture(autouse=True)
def _sem_rede_externa(monkeypatch, tmp_path):
    """Letras/capa Apple são rede de verdade: fora dos testes unitários.

    Quem testa esses caminhos injeta motor/cliente falso e religa.
    A fila única dos testes mora numa pasta temporária própria.
    """
    import deezer_dl.downloads.capa as capa_mod
    import deezer_dl.letras.servico as letras_mod
    import deezer_dl.ui.apresentacao as apresentacao_mod

    # Vista única (singleton) não vaza entre testes (ordem
    # aleatória: um teste com accent vermelho/quiet/compact pintava
    # ou calava as telas básicas de outro e o CI caía só em algumas
    # pernas). Reset na mesma instância, como no início de comando.
    apresentacao_mod.reset_terminal()

    # Diário de erros isolado por teste (arquivo temporário):
    # aprendizado de um teste nunca pula fonte em outro.
    monkeypatch.setenv("ULTRA_DIARIO_ERROS", str(tmp_path / "diario_erros.json"))
    from deezer_dl.nucleo import diario as _diario_mod

    _diario_mod.reiniciar()

    async def _sem_capa_apple(settings, faixa, faixas_album, total_album, upc, record_type=""):
        return "", "", "sem rede nos testes"

    monkeypatch.setattr(capa_mod, "_capa_apple", _sem_capa_apple)
    monkeypatch.setattr(
        letras_mod,
        "buscar_e_gravar",
        lambda settings, faixa, caminho, **kwargs: {"success": False, "source": None},
    )

    # Pré-busca do pipeline também é rede: fora dos unitários (quem
    # testa o pipeline injeta a própria e religa).
    async def _sem_prefetch(*a, **k):
        if k.get("terminou") is not None:
            k["terminou"].set()
        return None

    monkeypatch.setattr(letras_mod, "prebuscar_letra_async", _sem_prefetch)
    import deezer_dl.cli as cli_mod

    _catalogo_real = cli_mod._tags_catalogo_retroativas

    def _catalogo_fake(*args, **kwargs):
        # --force explícito usa o catálogo real com cliente falso.
        if args and getattr(args[0], "force", False):
            return _catalogo_real(*args, **kwargs)
        ao = kwargs.get("ao_processar")
        arquivos = args[3] if len(args) > 3 else []
        if ao is not None and not kwargs.get("dry_run"):
            for caminho in arquivos:
                ao(caminho)
        return 0, [], {}

    monkeypatch.setattr(cli_mod, "_tags_catalogo_retroativas", _catalogo_fake)
    # Padrão tags+capas igual qobuz: capa retroativa é rede, fora
    # dos unitários; --covers-only/--both/--force-covers explícito
    # usa a implementação real com cliente falso do teste.
    _capas_real = cli_mod._capas_retroativas

    def _capas_fake(args, *a, **k):
        if (
            getattr(args, "covers_only", False)
            or getattr(args, "both", False)
            or getattr(args, "force_covers", False)
            or getattr(args, "force", False)
        ):
            return _capas_real(args, *a, **k)
        return 0, []

    monkeypatch.setattr(cli_mod, "_capas_retroativas", _capas_fake)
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


@pytest.fixture(autouse=True)
def _linha_viva_imediata(monkeypatch):
    """Os testes da linha viva exercitam o desenho sem esperar o limiar."""
    import deezer_dl.cli as cli_mod

    monkeypatch.setattr(cli_mod._LinhaVivaEtapas, "LIMIAR_S", 0.0)
