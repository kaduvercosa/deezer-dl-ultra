"""Auditoria COMANDOS/CONFIG/FILA/SYNC/LOGIN: regressões offline."""

from __future__ import annotations

import json
import os

import pytest

from deezer_dl.api import auth
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.nucleo.exceptions import ConfigError


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    pasta = tmp_path / "cfg"
    pasta.mkdir()
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(pasta))
    monkeypatch.delenv("DEEZER_DL_ATALHO", raising=False)
    return pasta


def _escrever_config(pasta, texto: str) -> None:
    (pasta / "config.ini").write_text(texto, encoding="utf-8")


# --- defaults / config -------------------------------------------------


def test_defaults_iguais_sem_e_com_arquivo(cfg):
    sem = settings_mod.carregar(str(cfg), persistir=False)
    _escrever_config(cfg, "[deezer-dl-ultra]\n")
    com = settings_mod.carregar(str(cfg), persistir=False)
    for campo in (
        "lyrics_auto_translation",
        "only_synced_lyrics",
        "accent_color",
        "multiple_disc_track_format",
    ):
        assert getattr(sem, campo) == getattr(com, campo), campo
    assert sem.lyrics_auto_translation is False
    assert sem.only_synced_lyrics is True


def test_completar_e_reset_mantem_traducao_desligada(cfg):
    _escrever_config(cfg, "[deezer-dl-ultra]\nquality = 2\n")
    acrescentadas = settings_mod.completar(str(cfg))
    assert "lyrics_auto_translation" in acrescentadas
    assert "disable_keyring" not in acrescentadas
    assert settings_mod.carregar(str(cfg)).lyrics_auto_translation is False
    assert settings_mod.completar(str(cfg)) == []
    settings_mod.salvar(Settings(), str(cfg), limpar=True)
    texto = (cfg / "config.ini").read_text(encoding="utf-8")
    assert "lyrics_auto_translation = false" in texto
    assert "disable_keyring" not in texto


def test_completar_preserva_traducao_explicitamente_habilitada(cfg):
    _escrever_config(cfg, "[deezer-dl-ultra]\nlyrics_auto_translation = true\n")
    assert settings_mod.carregar(str(cfg)).lyrics_auto_translation is True
    settings_mod.completar(str(cfg))
    assert settings_mod.carregar(str(cfg)).lyrics_auto_translation is True


def test_salvar_preserva_comentario_desconhecida_e_segredo(cfg):
    _escrever_config(
        cfg,
        "[deezer-dl-ultra]\n# meu comentário\nquality = 1\n"
        "chave_minha = valor\nwebhook_url = https://exemplo/segredo\n",
    )
    settings = settings_mod.carregar(str(cfg))
    settings.quality = 2
    settings_mod.salvar(settings, str(cfg))
    texto = (cfg / "config.ini").read_text(encoding="utf-8")
    assert "# meu comentário" in texto
    assert "chave_minha = valor" in texto
    assert "webhook_url = https://exemplo/segredo" in texto
    assert "quality = 2" in texto


def test_config_set_limpa_texto_e_dry_valida(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["config", "set", "proxy", "http://u:s@proxy.exemplo:8080"]) == 0
    assert "senha" not in capsys.readouterr().out
    assert cli.main(["config", "set", "proxy", ""]) == 0
    assert settings_mod.carregar(str(cfg)).proxy == ""
    assert cli.main(["config", "set", "lyrics", "talvez", "--dry-run"]) == 1
    assert cli.main(["config", "set", "default_limit", "0", "--dry-run"]) == 1
    assert cli.main(["config", "set", "since_date", "2026-99-99", "--dry-run"]) == 1
    assert cli.main(["config", "set", "disable_keyring", "true"]) == 1


def test_config_set_nova_e_get_redigido_case(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["config", "set", "minha_chave", "abc", "--nova"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "get", "MINHA_CHAVE"]) == 0
    assert capsys.readouterr().out.strip() == "abc"
    assert cli.main(["config", "set", "app_id", "123456"]) == 0
    assert "123456" not in capsys.readouterr().out
    assert cli.main(["config", "get", "APP_ID"]) == 0
    assert capsys.readouterr().out.strip() == "<redacted>"
    assert cli.main(["config", "get", "nao_existe"]) == 1


def test_config_validar_faltantes_sai_1_e_atalho_texto(cfg, capsys):
    import deezer_dl.cli as cli

    _escrever_config(cfg, "[deezer-dl-ultra]\nquality = 2\nchave_minha = x\n")
    assert cli.main(["config", "validar", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["valido"] is False
    assert dados["faltantes"] and dados["desconhecidas"] == ["chave_minha"]
    assert cli.main(["config", "show", "--atalho"]) == 0
    saida = capsys.readouterr().out
    assert "quality=2" in saida and "╭" not in saida


def test_config_importar_dry_valida_bool_e_intervalo(cfg, tmp_path):
    origem = tmp_path / "import.ini"
    origem.write_text("[deezer-dl-ultra]\nlyrics = talvez\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        settings_mod.importar_config(str(origem), str(cfg), dry_run=True)
    origem.write_text(
        "[deezer-dl-ultra]\nsince_date = 2026-01-01\nbefore_date = 2025-01-01\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        settings_mod.importar_config(str(origem), str(cfg), dry_run=True)
    assert not (cfg / "config.ini").exists()


def test_config_backup_posicional_x_saida_e_extras(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["config", "backup", "a.ini", "-o", "b.ini"]) == 2
    assert cli.main(["config", "show", "extra"]) == 2
    assert cli.main(["config", "set", "quality", "2", "--nova"]) == 1
    capsys.readouterr()


def test_perfil_novo_limpo_e_sem_nome_force_erro(cfg, capsys):
    import deezer_dl.cli as cli

    _escrever_config(cfg, "[deezer-dl-ultra]\nquality = 0\nproxy = http://u:s@x\n")
    assert cli.main(["perfil", "Casa", "--json"]) == 0
    capsys.readouterr()
    perfil = settings_mod.carregar(settings_mod.pasta_perfil("Casa"))
    assert perfil.quality == Settings().quality
    assert perfil.proxy == ""
    assert cli.main(["perfil", "--force"]) == 2
    assert cli.main(["perfil", "--dry-run"]) == 2


# --- fila --------------------------------------------------------------


def test_fila_adicionar_dry_run_nao_grava_nem_segredo(cfg, capsys):
    import deezer_dl.cli as cli

    link = "https://www.deezer.com/track/123"
    assert cli.main(["adicionar", link, "--dry-run", "-q", "3"]) == 0
    assert cli._itens_fila(migrar=False) == []
    capsys.readouterr()
    assert (
        cli.main(
            [
                "fila",
                "adicionar",
                link,
                "-q",
                "3",
                "--proxy",
                "http://u:senha@proxy.exemplo",
                "--webhook",
                "https://exemplo/token",
            ]
        )
        == 0
    )
    saida = capsys.readouterr()
    assert "senha" not in saida.out + saida.err
    itens = cli._itens_fila(migrar=False)
    assert len(itens) == 1
    flags = " ".join(itens[0]["flags"])
    assert "-q" in flags and "proxy" not in flags and "webhook" not in flags
    bruto = open(itens[0]["caminho"], encoding="utf-8").read()
    assert "senha" not in bruto and "token" not in bruto


def test_fila_adicao_parcial_e_nome_sem_nome_saem_1(cfg, monkeypatch, capsys):
    import deezer_dl.cli as cli

    monkeypatch.setattr(cli, "_nome_link_fila", lambda link, dono: ("", "sem rede"))
    assert cli.main(["fila", "nome", "https://www.deezer.com/track/123"]) == 1
    capsys.readouterr()
    assert (
        cli.main(
            [
                "adicionar",
                "https://www.deezer.com/track/123",
                "não-é-link",
            ]
        )
        == 1
    )


def test_fila_limpar_sem_confirmacao_e_andamento(cfg, capsys):
    import deezer_dl.cli as cli

    cli._gravar_item_deezer("https://www.deezer.com/track/1", nome="Um")
    assert cli.main(["fila", "limpar"]) == 1  # sem TTY e sem -y
    assert len(cli._itens_fila(migrar=False)) == 1
    capsys.readouterr()
    item = cli._itens_fila(migrar=False)[0]
    andamento = str(item["caminho"]).replace(".link", ".andamento")
    os.replace(str(item["caminho"]), andamento)
    assert cli.main(["fila", "limpar", "--force"]) == 0
    assert os.path.isfile(andamento)


def test_flag_guardada_invalida_cai_sozinha_e_perfil_rodada(cfg, capsys):
    import deezer_dl.cli as cli

    flags = cli._validar_flags_item(
        ["-q", "3", "--flag-que-nao-existe", "valor", "--multi-tags", "--no-multi-tags"],
        "https://www.deezer.com/track/1",
    )
    assert flags == ["-q", "3", "--no-multi-tags"]
    assert "flag-que-nao-existe" in capsys.readouterr().err
    args = cli._parser().parse_args(["fila", "baixar", "--perfil", "Casa"])
    item = {
        "link": "https://www.deezer.com/track/1",
        "perfil": "Trabalho",
        "flags": ["--proxy", "http://u:s@x", "--dry-run"],
    }
    args_item = cli._args_item_deezer(args, item, [])
    assert args_item.perfil == "Trabalho"  # item preserva o perfil dele
    assert not args_item.dry_run
    assert not getattr(args_item, "proxy", "")


def test_combinar_codigos_falha_nao_vira_filtrado():
    import deezer_dl.cli as cli

    assert cli._combinar_codigos(1, 3) == 1
    assert cli._combinar_codigos(0, 3) == 0
    assert cli._combinar_codigos(3, 3) == 3
    assert cli._combinar_codigos() == 0


# --- sync / watch / import / export ------------------------------------


def test_sync_sem_tty_sem_confirmacao_recusa_e_tipos(cfg, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa, Playlist

    faixa = Faixa(id="1", titulo="Um", artista="A", album="B", album_id="9")

    class Cliente:
        def playlist(self, _id):
            return Playlist(id="99", titulo="Mix", faixas=[faixa])

        def favoritos_faixas(self, limite=1000):
            return [faixa]

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Cliente())
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(cfg / "dl"), lyrics=False))
    assert cli.main(["sync-playlist", "https://www.deezer.com/playlist/99"]) == 1
    assert "-y/--force" in capsys.readouterr().err
    assert cli.main(["sync-favorites", "https://www.deezer.com/playlist/99"]) == 2
    assert cli.main(["sync-playlist", "https://www.deezer.com/track/1", "-y"]) == 1
    assert cli.main(["export-playlist", "https://www.deezer.com/track/1", "--json"]) == 1


def test_every_dry_run_uma_vez_e_watch_conflito(cfg):
    from types import SimpleNamespace

    import deezer_dl.cli as cli

    chamadas = []
    args = SimpleNamespace(every=5, dry_run=True)
    assert cli._repetir_every(args, "X", lambda: chamadas.append(1) or 0) == 0
    assert chamadas == [1]
    assert cli.main(["watch", str(cfg), "--every", "5", "--intervalo", "10"]) == 2
    assert cli.main(["watch", str(cfg), "--uma-vez", "--dry-run"]) == 0


# --- doctor / auth / login ---------------------------------------------


def test_doctor_dry_canario_nao_baixa_e_config_invalida(cfg, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.cli import canario as canario_mod

    def _nao_chamar(*a, **k):
        raise AssertionError("canário baixou em dry-run")

    monkeypatch.setattr(canario_mod, "executar_canario", _nao_chamar)
    assert cli.main(["doctor", "--dry-run", "--canario-qualidade", "123", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["canario_qualidade"]["dry_run"] is True
    _escrever_config(cfg, "[deezer-dl-ultra]\nquality = 99\n")
    assert cli.main(["doctor", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert any(item["nome"] == "Configuração inválida" for item in dados["itens"])


def test_auth_json_nao_regrava_sessao_e_guardado_em_invalido(cfg, capsys):
    import deezer_dl.cli as cli

    sessao = auth.Sessao(arl="arl-secreto", metodo="arl", guardado_em=0)
    caminho = auth.salvar_sessao(sessao, str(cfg))
    dados = json.loads(open(caminho, encoding="utf-8").read())
    dados["guardado_em"] = "não-numero"
    dados["app_id"] = "999"
    open(caminho, "w", encoding="utf-8").write(json.dumps(dados))
    antes = open(caminho, encoding="utf-8").read()
    assert auth.ler_sessao(str(cfg)).guardado_em == 0
    assert auth.estado_login(str(cfg))["app_id"] == "<redacted>"
    assert cli.main(["auth", "--json"]) == 0
    saida = capsys.readouterr().out
    assert "arl-secreto" not in saida and "999" not in saida
    assert open(caminho, encoding="utf-8").read() == antes


def test_login_explicito_nao_pergunta_e_sem_guardar_falha(cfg, monkeypatch, capsys):
    import deezer_dl.cli as cli

    visto = {}

    def executar_fake(*a, **k):
        visto.update(k)
        return False, ""

    monkeypatch.setattr(cli.login_mod, "executar_login", executar_fake)
    assert cli.main(["login", "--web", "--port", "11114"]) == 1
    assert visto["confirmar_troca"] is False
    assert cli.main(["login", "--port", "11114"]) == 2
    assert cli.main(["login", "--web", "--arl"]) == 2
    assert cli.main(["login", "--status", "--web"]) == 2
    capsys.readouterr()


def test_logout_sem_tty_exige_confirmacao(cfg, capsys):
    import deezer_dl.cli as cli

    auth.salvar_sessao(auth.Sessao(arl="x", metodo="arl"), str(cfg))
    assert cli.main(["logout"]) == 1
    assert auth.tem_login(str(cfg))
    assert cli.main(["logout", "--force"]) == 0
    assert not auth.tem_login(str(cfg))
    assert cli.main(["logout", "--force"]) == 0  # idempotente
    capsys.readouterr()


# --- parser / ajuda / quiet / completion / update ----------------------


def test_ajuda_global_com_valor_e_search_dois_tracos(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["--perfil", "Casa", "dl", "--help"]) == 0
    saida = capsys.readouterr().out
    assert "dl" in saida and "Casa" not in saida.splitlines()[0]
    assert cli.main(["--proxy", "http://proxy.exemplo", "--help"]) == 0
    capsys.readouterr()
    args = cli._parser().parse_args(["search", "--", "--help"])
    assert args.termo == ["--help"]


def test_legada_com_comando_e_conflitos(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["--purge", "dl", "https://www.deezer.com/track/1"]) == 2
    assert cli.main(["dl", "https://www.deezer.com/track/1", "--multi-tags", "--no-multi-tags"]) == 2
    with pytest.raises(SystemExit) as erro_workers:
        cli.main(["dl", "https://www.deezer.com/track/1", "--max-workers", "0"])
    assert erro_workers.value.code == 2
    with pytest.raises(SystemExit) as erro_porta:
        cli.main(["login", "--web", "--port", "70000"])
    assert erro_porta.value.code == 2
    assert cli.main(["update", "--check", "--force"]) == 2
    capsys.readouterr()


def test_quiet_silencia_painel_mas_json_puro(cfg, capsys):
    import deezer_dl.cli as cli

    assert cli.main(["--quiet", "config", "show"]) == 0
    assert capsys.readouterr().out == ""
    assert cli.main(["--quiet", "fila", "listar"]) == 0
    assert capsys.readouterr().out == ""
    assert cli.main(["--quiet", "config", "show", "--json"]) == 0
    json.loads(capsys.readouterr().out)


def test_completion_quatro_shells_com_alias_sub_e_choices(cfg, capsys):
    import deezer_dl.cli as cli

    for shell in ("bash", "zsh", "fish", "powershell"):
        assert cli.main(["completion", shell]) == 0
        saida = capsys.readouterr().out
        assert "fila" in saida and "adicionar" in saida
        assert "chromium" in saida  # choices do login --browser
        assert "--quality" in saida or "quality" in saida


def test_update_clone_404_force_git_pull(cfg, monkeypatch, capsys):
    import urllib.error
    import urllib.request
    from types import SimpleNamespace

    import deezer_dl.cli as cli
    from deezer_dl.configuracao import origem as origem_mod

    origem = SimpleNamespace(
        modo="clone",
        detalhe="clone",
        raiz=str(cfg),
        caminho=str(cfg),
        editavel_ou_clone=True,
    )
    monkeypatch.setattr(origem_mod, "origem_instalacao", lambda *a, **k: origem)
    monkeypatch.setattr(origem_mod, "comando_atualizacao", lambda o: "git pull --ff-only")

    def _404(*a, **k):
        raise urllib.error.HTTPError("url", 404, "nf", None, None)

    monkeypatch.setattr(urllib.request, "urlopen", _404)
    comandos = []

    async def subprocess_fake(cmd, **k):
        # Update roda git via create_subprocess_exec (async).
        from deezer_dl.nucleo.orquestracao import ResultadoSubprocesso

        comandos.append(cmd)
        saida_fake = "" if "status" in cmd else "Already up to date."
        return ResultadoSubprocesso(returncode=0, stdout=saida_fake.encode(), stderr=b"")

    monkeypatch.setattr("deezer_dl.cli.executar_subprocesso", subprocess_fake)
    assert cli.main(["update", "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["aplicado"] is True
    assert any("pull" in cmd for cmd in comandos)


def test_search_enfileirar_guarda_flags_sem_segredo(cfg, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import ResultadoBusca

    class Cliente:
        def buscar(self, termo, tipo="track", limite=25, *, indice=0):
            return [ResultadoBusca(id="1", titulo="Um", tipo="track", artista="A")]

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Cliente())
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(cfg / "dl"), lyrics=False))
    assert (
        cli.main(
            [
                "search",
                "amor",
                "--atalho",
                "--enfileirar",
                "-q",
                "3",
                "--proxy",
                "http://u:senha@proxy.exemplo",
            ]
        )
        == 0
    )
    itens = cli._itens_fila(migrar=False)
    assert len(itens) == 1
    assert "-q" in itens[0]["flags"] and "3" in itens[0]["flags"]
    assert "senha" not in " ".join(itens[0]["flags"])
    capsys.readouterr()


def test_fila_listar_nao_migra_legado(cfg, capsys):
    import deezer_dl.cli as cli

    legado = cfg / "fila.json"
    legado.write_text(
        json.dumps([{"link": "https://www.deezer.com/track/1", "estado": "pendente"}]),
        encoding="utf-8",
    )
    assert cli.main(["fila", "listar"]) == 0
    assert legado.is_file()  # leitura não renomeia nem migra
    capsys.readouterr()


def test_sync_favoritos_vazio_espelha_e_watch_uma_vez_exit(cfg, monkeypatch, tmp_path, capsys):
    import deezer_dl.cli as cli

    class Cliente:
        def favoritos_faixas(self, limite=1000):
            return []

    monkeypatch.setattr(cli, "_cliente", lambda args, settings: Cliente())
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(cfg / "dl"), lyrics=False))
    assert cli.main(["sync-favorites", "-y"]) == 0
    assert "já sincronizada" in capsys.readouterr().out
    pasta = tmp_path / "musicas"
    pasta.mkdir()
    (pasta / "sem-tags.mp3").write_bytes(b"ID3")
    assert cli.main(["watch", str(pasta), "--uma-vez"]) == 1
    capsys.readouterr()


def test_devin_sessao_preserva_app_id_e_mascara_so_exibicao(cfg):
    sessao = auth.Sessao(arl="arl", app_id="123456", metodo="oauth")
    caminho = auth.salvar_sessao(sessao, str(cfg))
    assert json.loads(open(caminho, encoding="utf-8").read())["app_id"] == "123456"
    assert auth.ler_sessao(str(cfg)).app_id == "123456"
    assert auth.estado_login(str(cfg))["app_id"] == "<redacted>"
    dados = json.loads(open(caminho, encoding="utf-8").read())
    dados["app_id"] = "<redacted>"
    open(caminho, "w", encoding="utf-8").write(json.dumps(dados))
    assert auth.ler_sessao(str(cfg)).app_id == ""


def test_devin_importar_ignora_disable_keyring_legado(cfg, tmp_path):
    origem = tmp_path / "backup.ini"
    origem.write_text("[deezer-dl-ultra]\nquality = 1\ndisable_keyring = false\n", encoding="utf-8")
    assert settings_mod.importar_config(str(origem), str(cfg)) == ["quality"]
    assert settings_mod.carregar(str(cfg), persistir=False).quality == 1


def test_devin_rescan_dedupe_por_destino_nao_so_tipo(monkeypatch):
    from deezer_dl import automacao

    secoes = []

    def reescanear_fake(cliente, cfg):
        secoes.append(cfg.plex_section)
        return {"plex": (True, "ok")}

    monkeypatch.setattr(automacao, "reescanear", reescanear_fake)
    cfg1 = automacao.ConfigHooks(rescan=("plex",), plex_url="http://plex", plex_token="t", plex_section="1")
    cfg2 = automacao.ConfigHooks(rescan=("plex",), plex_url="http://plex", plex_token="t", plex_section="2")
    sessao = automacao.Sessao(cfg1, cliente_factory=lambda prazo: object())
    sessao.registrar_lancamento({"completo": True, "faixas_novas": 1}, cfg=cfg1)
    sessao.registrar_lancamento({"completo": True, "faixas_novas": 1}, cfg=cfg2)
    sessao.finalizar()
    assert secoes == ["1", "2"]


def test_devin_quiet_nao_esconde_saida_funcional(capsys):
    from deezer_dl.ui import apresentacao

    apresentacao.definir_quiet(True)
    try:
        apresentacao.emitir_linha("informativo")
        apresentacao.emitir_linha("Página local: http://127.0.0.1:11114/", funcional=True)
    finally:
        apresentacao.definir_quiet(False)
    saida = capsys.readouterr().out
    assert "informativo" not in saida
    assert "127.0.0.1:11114" in saida
