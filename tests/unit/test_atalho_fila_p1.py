"""Fatia A P1/P2: Atalho ordenado, fila/portas e --force de config."""

import json
import os
import time

import deezer_dl.cli as cli
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli.atalho import Emissor
from deezer_dl.downloads.downloader import ResultadoItem


def _faixa(id="1", titulo="Título", artista="Artista"):
    from deezer_dl.api.models import Faixa

    return Faixa(id=id, titulo=titulo, artista=artista, artista_id="9", album="Álbum", album_id="a1")


def test_emissor_buffer_ordenado_paralelo_etapas_completas():
    telas = []
    emissor = Emissor(intervalo=0, executar=telas.append)
    plano = emissor.registrar_plano(2)
    # Item 2 termina inteiro antes do item 1 (paralelo): a exibição
    # segura o 2 até o 1 fechar, sem intercalar nem descartar.
    for etapa in ("Download", "Capa", "Letra", "Tags"):
        emissor.etapa_item(plano, 2, 2, "B — Segunda", etapa)
    emissor.etapa_item(plano, 2, 2, "B — Segunda", "Pronta ✓", terminal=True)
    emissor.etapa_item(plano, 1, 2, "A — Primeira bem longa mesmo", "Download")
    emissor.etapa_letra_item(plano, 1, 2, "A — Primeira bem longa mesmo", "LRCLIB", sincronizada=True)
    emissor.etapa_item(plano, 1, 2, "A — Primeira bem longa mesmo", "Tags")
    emissor.etapa_item(plano, 1, 2, "A — Primeira bem longa mesmo", "Pronta ✓", terminal=True)
    emissor.liberar_plano(plano)
    emissor.fechar()
    assert all(len(tela) <= 32 for tela in telas)
    # Ordem total: 4 telas do item 1, depois as 5 do item 2.
    assert telas[0].startswith("[01/2]") and telas[0].endswith("- Download")
    # Etapa longa de letra degrada sem cabeçalho (desenho do núcleo,
    # igual irmãos): nome cortado + provedor/sincronia inteiros.
    assert "LRCLIB - sincronizada" in telas[1]
    assert telas[2].startswith("[01/2]") and telas[2].endswith("- Tags")
    assert telas[3].startswith("[01/2]") and telas[3].endswith("- Pronta ✓")
    assert all(tela.startswith("[02/2]") for tela in telas[4:])
    assert telas[-1].endswith("- Pronta ✓")
    # Nome corta com …, etapa inteira.
    assert "…" in telas[0]


def test_reiniciar_descarta_telas_antigas_antes_da_nova_sessao():
    emissor = Emissor(intervalo=0.2)
    plano_antigo = emissor.registrar_plano(1)
    for indice in range(40):
        emissor.etapa_item(plano_antigo, 1, 1, "Sessão antiga", f"Etapa {indice}")
    emissor.etapa_item(plano_antigo, 1, 1, "Sessão antiga", "Pronta ✓", terminal=True)

    prazo = time.monotonic() + 2
    while not emissor.telas and time.monotonic() < prazo:
        time.sleep(0.005)
    assert emissor.telas
    thread_antiga = emissor._thread
    assert thread_antiga is not None

    # Há dezenas de telas pendentes: o reset deve descartar a fila, não
    # esperar o timeout de cinco segundos e deixar a thread antiga viva.
    emissor.reiniciar()
    assert not thread_antiga.is_alive()

    plano_novo = emissor.registrar_plano(1)
    emissor.etapa_item(plano_novo, 1, 1, "Sessão nova", "Download")
    emissor.etapa_item(plano_novo, 1, 1, "Sessão nova", "Pronta ✓", terminal=True)
    emissor.liberar_plano(plano_novo)
    emissor.fechar()

    assert len(emissor.telas) == 2
    assert all("Sessão nova" in tela for tela in emissor.telas)


def test_emissor_anel_so_fecha_apos_ultima_tela():
    vistos = []
    emissor = Emissor(intervalo=0, executar=lambda tela: vistos.append((tela, emissor._anel_feito)))
    plano = emissor.registrar_plano(1)
    emissor.etapa_item(plano, 1, 1, "A — Um", "Download")
    emissor.etapa_item(plano, 1, 1, "A — Um", "Pronta ✓", terminal=True)
    emissor.liberar_plano(plano)
    emissor.fechar()
    assert len(vistos) == 2
    # Durante as telas o anel ainda não é 100%; fecha no fechar().
    assert all(feito < emissor._anel_total for _tela, feito in vistos)
    assert emissor._anel_feito == emissor._anel_total == 1000


def test_emissor_heartbeat_so_no_banner():
    telas = []
    emissor = Emissor(intervalo=0, batida_s=0.05, executar=telas.append)
    plano = emissor.registrar_plano(1)
    emissor.etapa_item(plano, 1, 1, "A — Um", "Letra")
    prazo = time.monotonic() + 2
    while not emissor.batidas and time.monotonic() < prazo:
        time.sleep(0.01)
    emissor.etapa_item(plano, 1, 1, "A — Um", "Pronta ✓", terminal=True)
    emissor.liberar_plano(plano)
    emissor.fechar()
    assert emissor.batidas  # renovou o banner na etapa longa
    assert len(telas) == 2  # heartbeat não vira tela nem texto final


def test_atualizacao_inicia_com_fase_preparando():
    telas = []
    emissor = Emissor(intervalo=0, executar=telas.append)
    emissor._progress_titulo = telas.append
    emissor.iniciar_sessao(fase="Preparando")
    assert telas[0].startswith("Deezer · Preparando")
    emissor.fechar(interrompido=True)


def test_resumo_sucesso_com_nome_e_falha_antes_do_plano():
    atalho_mod.reiniciar()
    atalho_mod.registrar(
        [ResultadoItem(faixa=_faixa(), caminho="/tmp/x.flac", qualidade_real="FLAC 16/44.1")]
    )
    atalho_mod.registrar_falha("Outro — Álbum", "login expirado")
    texto = atalho_mod.resumo_texto()
    assert "1 baixada(s), 0 existente(s), 1 falha(s) de 2." in texto
    assert "Baixada: Artista — Título (FLAC 16/44.1)" in texto
    assert "Falha: Outro — Álbum — login expirado" in texto
    dados = json.loads(atalho_mod.resumo_json())
    assert dados["ok"] is False and dados["total"] == 2
    atalho_mod.reiniciar()


def test_dl_atalho_erro_antes_do_plano_nao_e_zero_de_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    codigo = cli.main(["dl", "--atalho", "https://example.com/quebrado"])
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "0 de 0" not in saida
    assert "1 falha(s) de 1." in saida
    assert "Falha:" in saida


def test_adicionar_atalho_flags_arquivo_e_nome(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("deezer_dl.fila.buscar_nome", lambda link, **kw: "Artista — Álbum")
    lista = tmp_path / "links.txt"
    lista.write_text(
        "https://www.deezer.com/album/111\nhttps://www.deezer.com/track/222\n",
        encoding="utf-8",
    )
    codigo = cli.main(["adicionar", "--atalho", f"@{lista}", "--preview", "-q", "2"])
    saida = capsys.readouterr().out
    assert codigo == 0
    assert saida.count("[ DEEZER ·") == 2
    assert "Artista — Álbum" in saida
    assert "baixada(s)" not in saida  # sem resumo de download no adicionar
    itens = cli._itens_fila()
    assert len(itens) == 2
    assert all(item["nome"] == "Artista — Álbum" for item in itens)
    assert all(item["flags"] == ["--preview", "-q", "2"] for item in itens)


def test_adicionar_sem_nome_mostra_motivo(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    import deezer_dl.fila as fila_mod

    def sem_nome(link, **kw):
        fila_mod._registrar_erro("tempo esgotado ao consultar o Deezer")
        return None

    monkeypatch.setattr(fila_mod, "buscar_nome", sem_nome)
    assert cli.main(["adicionar", "--atalho", "https://www.deezer.com/album/111"]) == 0
    saida = capsys.readouterr().out
    assert "[ DEEZER · ÁLBUM ] 111" in saida
    assert "Sem o nome: tempo esgotado" in saida


def test_fila_baixar_ordem_global_delega_alheio(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("deezer_dl.fila.buscar_nome", lambda link, **kw: "Artista — Álbum")
    assert cli.main(["adicionar", "https://www.deezer.com/album/111"]) == 0
    # Item qobuz entra na mesma fila única pelo adicionar do deezer.
    assert cli.main(["adicionar", "https://open.qobuz.com/album/abc123"]) == 0
    assert cli.main(["adicionar", "https://www.deezer.com/album/222"]) == 0
    itens = cli._itens_fila()
    assert [item["programa"] for item in itens] == ["deezer", "qobuz", "deezer"]

    ordem = []

    def dl_fake(args, alvos=None, codigos=None):
        ordem.append(("deezer", alvos[0]))
        atalho_mod.registrar(
            [ResultadoItem(faixa=_faixa(titulo=alvos[0].rsplit("/", 1)[-1]), caminho="/tmp/x.flac")]
        )
        return 0

    def delegar_fake(args, item, *, indice, total, atalho, flags_rodada=None):
        ordem.append((item["programa"], item["link"], indice, total))
        atalho_mod.registrar_externo(item["programa"], [{"nome": "Q — Álbum Qobuz", "estado": "baixada"}])
        os.remove(str(item["caminho"]))
        return 0

    monkeypatch.setattr(cli, "_cmd_dl", dl_fake)
    monkeypatch.setattr(cli, "_delegar_item_fila", delegar_fake)
    assert cli.main(["fila", "baixar", "--atalho"]) == 0
    assert [entrada[0] for entrada in ordem] == ["deezer", "qobuz", "deezer"]
    assert ordem[1][2:] == (2, 3)
    saida = capsys.readouterr().out
    assert "3 baixada(s)" in saida
    assert "Q — Álbum Qobuz (qobuz)" in saida
    assert cli._itens_fila() == []


def test_fila_retry_simular_e_numero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("deezer_dl.fila.buscar_nome", lambda link, **kw: "Artista — Álbum")
    assert cli.main(["adicionar", "https://www.deezer.com/album/111"]) == 0
    item = cli._itens_fila()[0]
    cli._mover_item_fila(item, "falhou", erro="rede")
    assert cli.main(["fila", "retry", "--simular"]) == 0
    assert "simulação" in capsys.readouterr().out
    assert cli._itens_fila()[0]["estado"] == "falhou"  # simular não mexe
    assert cli.main(["fila", "retry", "9"]) == 2


def test_porta_leve_nome_varios_e_listar(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    import deezer_dl.fila as fila_mod

    monkeypatch.setattr(fila_mod, "buscar_nome", lambda link, **kw: "Artista — Álbum")
    assert (
        fila_mod.main(["nome", "https://www.deezer.com/album/111", "https://www.deezer.com/track/222"]) == 0
    )
    saida = capsys.readouterr().out
    assert "[ DEEZER · ÁLBUM ] Artista — Álbum" in saida
    assert "[ DEEZER · FAIXA ] Artista — Álbum" in saida
    assert fila_mod.main(["adicionar", "https://www.deezer.com/album/111"]) == 0
    assert fila_mod.main(["listar", "--atalho"]) == 0
    assert "Artista — Álbum" in capsys.readouterr().out


def test_config_reset_force_sem_prompt_idempotente(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["config", "set", "quality", "3"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "reset", "--force", "--atalho"]) == 0
    primeira = (tmp_path / "cfg" / "config.ini").read_bytes()
    assert b"quality = 3" in primeira
    assert cli.main(["config", "reset", "--force", "--atalho"]) == 0
    assert (tmp_path / "cfg" / "config.ini").read_bytes() == primeira
    assert "baixada(s)" not in capsys.readouterr().out


def test_dl_atalho_etapas_reais_e_resumo_com_nome(tmp_path, monkeypatch, capsys):
    from tests.unit.test_deezer import FAIXA_JSON, cliente

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    rotas = {
        "/album/302127": {
            "id": 302127,
            "title": "Discovery",
            "artist": {"name": "Daft Punk"},
            "release_date": "2001-03-12",
            "nb_tracks": 1,
            "cover_xl": "https://cdn.example/xl.jpg",
            "tracks": {"data": [FAIXA_JSON]},
        },
        "/album/302127/tracks": {"data": [FAIXA_JSON], "total": 1},
        "/p.mp3": (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 4,
        "/xl.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
    }
    monkeypatch.setattr(cli, "_cliente", lambda args, settings: cliente(rotas))
    monkeypatch.setattr(atalho_mod.EMISSOR, "_intervalo", 0)
    destino = str(tmp_path / "saida")
    assert cli.main(["config", "set", "directory", destino]) == 0
    capsys.readouterr()
    codigo = cli.main(["dl", "--atalho", "https://www.deezer.com/br/album/302127", "--preview"])
    saida = capsys.readouterr().out
    assert codigo == 0
    telas = atalho_mod.EMISSOR.telas
    assert all(len(tela) <= 32 for tela in telas)
    etapas = [tela.rsplit(" - ", 1)[-1] for tela in telas]
    # Integração com a fatia de download: marco real de 100% da
    # transferência entra na ordem do item, entre Download e Capa.
    assert etapas == ["Download", "baixando 100%", "Capa", "Letra", "Sem letra", "Tags", "Pronta ✓"]
    assert "1 baixada(s), 0 existente(s), 0 falha(s) de 1." in saida
    assert "Baixada: Daft Punk — One More Time" in saida
    # Texto final puro: sem caixa/ANSI/painel do terminal.
    assert "\x1b[" not in saida and "ÁLBUM" not in saida


def test_flags_guardadas_canonicaliza_abreviacao_e_anexado() -> None:
    """Devin PR: --dry-r e -q0 que o parser aceita não se perdem."""
    import argparse

    from deezer_dl.cli import _flags_guardadas

    args = argparse.Namespace(_argv_bruto=["fila", "baixar", "--dry-r", "-q0", "--quality=2"])
    assert _flags_guardadas(args) == ["--dry-run", "-q", "0", "--quality=2"]


def test_item_padrao_nao_herda_perfil_da_rodada() -> None:
    """Devin PR: item do perfil padrão baixa no padrão, não no da rodada."""
    import argparse

    from deezer_dl.cli import _args_item_deezer

    args = argparse.Namespace(perfil="outro", tag_only=False, no_sentinel=False)
    item = {"link": "https://www.deezer.com/track/1", "perfil": "", "flags": []}
    assert _args_item_deezer(args, item, []).perfil == ""


def test_delegado_dry_run_sem_programa_nao_mexe_na_fila(tmp_path, monkeypatch) -> None:
    """Devin PR: dry-run delegado sem programa não marca falhou."""
    import argparse
    import json as _json

    from ultra_core.orquestrador import programas

    from deezer_dl.cli import _delegar_item_fila

    caminho = tmp_path / "000001-qobuz.json"
    caminho.write_text(_json.dumps({"link": "https://www.qobuz.com/album/x"}), encoding="utf-8")
    item = {
        "programa": "qobuz",
        "link": "https://www.qobuz.com/album/x",
        "nome": "A — B",
        "perfil": "",
        "flags": [],
        "caminho": str(caminho),
    }
    monkeypatch.setattr(programas, "resolver", lambda *_args: None)
    monkeypatch.setattr("shutil.which", lambda _nome: None)
    codigo = _delegar_item_fila(
        argparse.Namespace(tag_only=False, no_sentinel=False),
        item,
        indice=1,
        total=1,
        atalho=False,
        flags_rodada=["--dry-run"],
    )
    assert codigo == 1
    assert caminho.exists()  # continua pendente, sem .falhou
    assert not list(tmp_path.glob("*.falhou"))


def test_fila_numero_global_e_zero_invalido(tmp_path, monkeypatch, capsys):
    """Devin integração: número da listagem é global; 0 não é todos."""
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("deezer_dl.fila.buscar_nome", lambda link, **kw: "Artista — Álbum")
    for album in ("111", "222", "333"):
        assert cli.main(["adicionar", f"https://www.deezer.com/album/{album}"]) == 0
    cli._mover_item_fila(cli._itens_fila()[0], "falhou", erro="rede")
    capsys.readouterr()
    baixados = []
    monkeypatch.setattr(cli, "_cmd_dl", lambda args, alvos=None, codigos=None: baixados.append(alvos[0]) or 0)
    # Listagem: 1 falhou, 2 pendente, 3 pendente. baixar 2 = item 2.
    assert cli.main(["fila", "baixar", "2"]) == 0
    assert baixados == ["https://www.deezer.com/album/222"]
    # baixar 1 (falho) e retry 3 (pendente) são erro de estado.
    assert cli.main(["fila", "baixar", "1"]) == 2
    assert cli.main(["fila", "retry", "3"]) == 2
    # 0/-1 explícitos não processam a fila inteira.
    assert cli.main(["fila", "baixar", "0"]) == 2
    assert cli.main(["fila", "retry", "0"]) == 2
    assert len(baixados) == 1


def test_flags_perfil_e_grupos_conflitantes():
    """Devin integração: perfil fora das flags; rodada vence grupo."""
    import argparse

    from deezer_dl.cli import _args_item_deezer, _flags_do_item, _flags_guardadas

    item = {
        "link": "https://www.deezer.com/track/1",
        "perfil": "",
        "flags": ["--perfil", "Casa", "--no-embed-art"],
    }
    assert _flags_do_item(item) == ["--no-embed-art"]
    item2 = {"link": "https://www.deezer.com/track/1", "perfil": "", "flags": ["--profile=Casa"]}
    assert _flags_do_item(item2) == []
    args = argparse.Namespace(_argv_bruto=["--perfil", "Casa", "fila", "baixar", "--embed-art"])
    assert _flags_guardadas(args) == ["--embed-art"]
    args_item = _args_item_deezer(argparse.Namespace(perfil="Casa"), item, ["--embed-art"])
    assert args_item.embed_art and not args_item.no_embed_art
    assert args_item.perfil == ""  # padrão do item, não o da rodada


def test_on_complete_por_lancamento(monkeypatch):
    """Devin integração: cada item executa o seu --on-complete."""
    from deezer_dl import automacao

    comandos = []
    monkeypatch.setattr(automacao, "executar_comando", lambda comando, ev, **kw: comandos.append(comando))
    sessao = automacao.Sessao(automacao.ConfigHooks(on_complete="echo A"))
    sessao.registrar_lancamento({"completo": True, "resumo": {}})
    sessao.registrar_lancamento(
        {"completo": True, "resumo": {}}, cfg=automacao.ConfigHooks(on_complete="echo B")
    )
    assert comandos == ["echo A", "echo B"]


def test_atalho_resumo_com_perfil_global(tmp_path, monkeypatch, capsys):
    """Devin integração: --perfil Casa não desloca comando/ação."""
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    codigo = cli.main(["--perfil", "Casa", "dl", "--atalho-json", "https://example.com/quebrado"])
    saida = capsys.readouterr().out
    assert codigo == 1
    assert "1 falha(s) de 1." in saida
    assert '"ok": false' in saida


def test_no_cover_guardado_sobrevive_a_rodada_embed():
    """Devin integração: --no-embed-art não reativa cover.jpg."""
    import argparse

    from deezer_dl.cli import _args_item_deezer, _sem_grupos_da_rodada

    assert _sem_grupos_da_rodada(["--no-cover"], ["--no-embed-art"]) == ["--no-cover"]
    assert _sem_grupos_da_rodada(["--embed-art"], ["--no-cover"]) == []
    item = {"link": "https://www.deezer.com/track/1", "perfil": "", "flags": ["--no-cover"]}
    args_item = _args_item_deezer(argparse.Namespace(perfil=""), item, ["--no-embed-art"])
    assert args_item.no_cover and args_item.no_embed_art


def test_http_do_lancamento_usa_prazo_do_item(monkeypatch):
    """Devin integração: webhook do item usa o timeout do perfil dele."""
    from deezer_dl import automacao

    prazos = []
    sessao = automacao.Sessao(
        automacao.ConfigHooks(webhook_url="https://exemplo.invalid/hook", timeout_http=1.0),
        cliente_factory=lambda prazo: prazos.append(prazo) or object(),
    )
    monkeypatch.setattr(automacao, "enviar_webhook", lambda *a, **kw: None)
    sessao.registrar_lancamento({"completo": True, "resumo": {}})
    sessao.registrar_lancamento(
        {"completo": True, "resumo": {}},
        cfg=automacao.ConfigHooks(webhook_url="https://exemplo.invalid/hook", timeout_http=10.0),
    )
    assert prazos == [1.0, 10.0]
