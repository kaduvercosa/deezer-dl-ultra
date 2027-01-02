"""Fatia C P1/P2: biblioteca/retroativos/inspect/undo/force/config/hooks/update."""

import json
import os

from deezer_dl import cli
from deezer_dl.configuracao import settings as settings_mod


def _mp3(caminho, titulo="Faixa", artista="Artista", album="Álbum", genero="Pop; Rock", deezer_id="1"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import ID3, TALB, TCON, TIT2, TPE1, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text=artista))
    tags.add(TALB(encoding=3, text=album))
    if genero:
        tags.add(TCON(encoding=3, text=genero))
    if deezer_id:
        tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    tags.save(str(caminho))


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("DEEZER_DL_PERFIL", raising=False)
    monkeypatch.delenv("DEEZER_DL_PROFILE", raising=False)


def test_library_acoes_novas_e_json(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    _mp3(raiz / "02. Outra.mp3", titulo="Outra", deezer_id="")
    for acao, esperado in (
        ("sem-capa", "SEM CAPA"),
        ("sem-id", "[02/02]"),
        ("formatos", "FORMATOS"),
        ("generos", "GÊNEROS"),
        ("anos", "ANOS"),
    ):
        assert cli.main(["library", acao, str(raiz)]) == 0, acao
        assert esperado in capsys.readouterr().out, acao
    assert cli.main(["library", str(raiz), "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["formatos"] == {"MP3": 2}
    assert len(dados["sem_capa"]) == 2 and len(dados["sem_id"]) == 1
    assert cli.main(["library", "inexistente", str(raiz)]) == 1
    assert "ação de library desconhecida" in capsys.readouterr().err


def test_inspect_auditar_comparar_json_e_sem_espectro(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3", genero="")
    outro = tmp_path / "outra"
    _mp3(outro / "01. Faixa.mp3", titulo="Diferente")
    assert cli.main(["inspect", str(raiz), "--auditar", "--sem-espectro", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    problemas = dados["arquivos"][0]["problemas"]
    assert "sem gênero" in problemas and "sem capa embutida" in problemas
    assert cli.main(["inspect", str(raiz), str(outro), "--comparar", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert any("titulo" in d for d in dados["comparacao"][0]["diff"])
    assert cli.main(["inspect", str(raiz), "--auditar"]) == 0
    saida = capsys.readouterr().out
    assert "[01/01]" in saida and "[+]" not in saida and "Problemas" in saida


def test_tags_force_vence_resume_e_undo_restaura(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    # multi off: "Pop; Rock" vira uma tag com vírgula; undo volta.
    assert cli.main(["tags", str(raiz), "--offline", "--json"]) == 0
    capsys.readouterr()
    from deezer_dl.biblioteca.local import _tags

    assert _tags(str(raiz / "01. Faixa.mp3"))["genre"] == ["Pop, Rock"]
    assert cli.main(["tags", str(raiz), "--undo", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert len(dados["restaurados"]) == 1
    assert _tags(str(raiz / "01. Faixa.mp3"))["genre"] == ["Pop; Rock"]
    # --force com --incremental reprocessa (não pula) e é idempotente.
    assert cli.main(["tags", str(raiz), "--offline", "--incremental", "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["alterados"] == 1
    assert cli.main(["tags", str(raiz), "--offline", "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["alterados"] == 0


def test_force_covers_exige_opcao_explicita():
    from argparse import Namespace

    assert not cli._force_covers_explicito(Namespace(force=True, force_covers=False))
    assert cli._force_covers_explicito(Namespace(force=False, force_covers=True))


def test_lyrics_json_puro_e_undo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    # Sem provedor (conftest): JSON puro, código 1, sem painel/progresso.
    assert cli.main(["lyrics", str(raiz), "--json"]) == 1
    saida = capsys.readouterr().out
    dados = json.loads(saida)
    assert dados["gravadas"] == 0 and dados["sem_letra"]
    assert "LETRAS" not in saida
    # dry-run é prévia e não falha.
    assert cli.main(["lyrics", str(raiz), "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True


def test_duplicates_json_mover_e_desfazer(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a" / "01. Faixa.mp3")
    _mp3(raiz / "b" / "01. Faixa.mp3")
    assert cli.main(["duplicates", str(raiz), "--mover", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["movidas"] == 1
    assert cli.main(["duplicates", str(raiz), "--undo", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["devolvidos"] == 1


def test_scan_gravar_e_organize_json_show_files(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    assert cli.main(["scan", str(raiz), "--gravar", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["gravado"] is True and os.path.isfile(dados["catalogo_caminho"])
    assert cli.main(["scan", str(raiz), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["novos_no_disco"] == []
    assert cli.main(["organize", str(raiz), "--dry-run", "--show-files", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["arquivos"] and dados["dry_run"] is True


def test_config_backup_exportar_importar_completar_reset(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["config", "completar", "--dry-run", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["dry_run"] and dados["acrescentadas"]
    assert not os.path.isfile(settings_mod.caminho_config())
    assert cli.main(["config", "completar", "--force", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "completar", "--force", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["acrescentadas"] == []
    assert cli.main(["config", "backup", "--json"]) == 0
    backup = json.loads(capsys.readouterr().out)["backup"]
    assert os.path.isfile(backup)
    destino = tmp_path / "export.json"
    assert cli.main(["config", "exportar", str(destino)]) == 0
    capsys.readouterr()
    exportado = json.loads(destino.read_text(encoding="utf-8"))
    assert "webhook_url" not in json.dumps(exportado)
    # importar sem -y e sem TTY não trava: erro nomeando a flag.
    assert cli.main(["config", "importar", str(destino)]) == 1
    assert "-y/--force" in capsys.readouterr().err
    assert cli.main(["config", "importar", str(destino), "--dry-run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert cli.main(["config", "importar", str(destino), "-y", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["backup"]
    # reset sem TTY idem; com -y grava padrão com backup.
    assert cli.main(["config", "reset"]) == 1
    assert "-y/--force" in capsys.readouterr().err
    assert cli.main(["config", "reset", "-y", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["gravado"] is True
    assert cli.main(["config", "validar", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valido"] is True


def test_hooks_exemplos_json_sem_segredo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    monkeypatch.setenv("DEEZER_DL_WEBHOOK_URL", "https://exemplo.invalid/segredo")
    assert cli.main(["hooks", "--exemplos", "--json"]) == 0
    saida = capsys.readouterr().out
    dados = json.loads(saida)
    assert dados["exemplos"] and "exemplo.invalid" not in saida


def test_completion_gerado_do_parser(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["completion", "bash"]) == 0
    saida = capsys.readouterr().out
    for esperado in ("inspect", "--auditar", "--comparar", "library-scan", "--force", "fila"):
        assert esperado in saida
    assert cli.main(["completion", "fish"]) == 0
    assert "-l auditar" in capsys.readouterr().out


def test_perfis_env_validacao_e_json(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["perfil", "casa", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["criado"] is True
    monkeypatch.setenv("DEEZER_DL_PERFIL", "casa")
    assert cli.main(["perfis", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["atual"] == "casa" and "casa" in dados["perfis"]
    monkeypatch.setenv("DEEZER_DL_PERFIL", "../fuga")
    assert cli.main(["perfis", "--json"]) == 2
    capsys.readouterr()
    monkeypatch.delenv("DEEZER_DL_PERFIL")
    assert cli.main(["--perfil", "nome com espaço", "perfis"]) == 2


def test_doctor_json_origem_e_falha_codigo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["doctor", "--json", "--fix", "--dry-run"]) in (0, 1)
    dados = json.loads(capsys.readouterr().out)
    assert dados["origem"]["modo"] in ("clone", "editavel", "pip", "ashell", "desconhecido")
    assert "origem_ultra_core" in dados and dados["dry_run"] is True
    assert any(item["nome"] == "Instalação" for item in dados["itens"])


def test_update_dry_run_json_origem(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)

    class _Resposta:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"info": {"version": "99.0.0"}}'

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Resposta())
    assert cli.main(["update", "--dry-run", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["nova"] is True and dados["dry_run"] is True and dados["comando"]
    assert cli.main(["update", "--check", "--json"]) == 10
    capsys.readouterr()


def test_home_e_parser_em_sincronia():
    from deezer_dl.ui.home import COMANDOS_HOME

    mapa = cli._mapa_completion()
    comandos_parser = {k for k in mapa if k and " " not in k}
    comandos_home = {c[0] for c in COMANDOS_HOME}
    assert comandos_parser == comandos_home
    assert set(cli.COMANDOS) == comandos_home


def test_limite_e_workers_invalidos(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    for argv in (
        ["library", str(raiz), "--limit", "0"],
        ["inspect", str(raiz), "--max-workers", "-1"],
    ):
        try:
            codigo = cli.main(argv)
        except SystemExit as exc:
            codigo = exc.code
        assert codigo == 2, argv
        capsys.readouterr()


def test_organize_force_sobrescreve_destino(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "solta.mp3")
    # Destino com a etiqueta real sondada ([MP3 128]).
    destino = raiz / "Album" / "Artista - Álbum [MP3 128]" / "Faixa.mp3"
    _mp3(destino, genero="Velho")
    antes = destino.read_bytes()
    assert cli.main(["organize", str(raiz), "--json"]) == 1
    capsys.readouterr()
    assert destino.read_bytes() == antes
    assert cli.main(["organize", str(raiz), "--force", "--json"]) == 0
    capsys.readouterr()
    assert destino.read_bytes() != antes


def test_devin_organize_force_nao_apaga_faixa_do_lote(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a" / "um.mp3")
    _mp3(raiz / "b" / "dois.mp3", genero="Outro")
    assert cli.main(["organize", str(raiz), "--force", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert len(dados["movidos"]) == 1
    assert any("destino já usado no lote" in e for e in dados["erros"])
    assert (raiz / "b" / "dois.mp3").is_file()  # segunda não apagou a primeira


def test_devin_undo_respeita_sidecar_e_comm_apic(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    from mutagen.id3 import APIC, COMM
    from mutagen.mp3 import MP3

    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arquivo = raiz / "faixa.mp3"
    _mp3(arquivo)
    audio = MP3(str(arquivo))
    audio.tags.add(COMM(encoding=3, lang="por", desc="nota1", text="primeiro"))
    audio.tags.add(COMM(encoding=3, lang="eng", desc="nota2", text="segundo"))
    audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="frente", data=b"\xff\xd8frente"))
    audio.tags.add(APIC(encoding=3, mime="image/png", type=4, desc="verso", data=b"\x89PNGverso"))
    audio.save()
    antes = desfazer.snapshot_arquivos([str(arquivo)])
    # lote grava letra externa e muda gênero
    (raiz / "faixa.lrc").write_text("[00:01.00] verso\n", encoding="utf-8")
    audio = MP3(str(arquivo))
    audio.tags.delall("COMM")
    audio.tags.delall("APIC")
    audio.save()
    diario = str(tmp_path / "undo.jsonl")
    assert desfazer.gravar_lote(diario, str(raiz), antes) == 1
    # edição posterior do sidecar bloqueia undo sem --force
    (raiz / "faixa.lrc").write_text("[00:01.00] corrigido\n", encoding="utf-8")
    restaurados, erros = desfazer.desfazer(diario, str(raiz))
    assert not restaurados and any("letra externa editada" in e for e in erros)
    restaurados, erros = desfazer.desfazer(diario, str(raiz), forcar=True)
    assert restaurados and not erros
    audio = MP3(str(arquivo))
    comms = {(q.desc, q.lang): q.text[0] for q in audio.tags.getall("COMM")}
    assert comms[("nota1", "por")] == "primeiro" and comms[("nota2", "eng")] == "segundo"
    apics = {(q.desc, q.type): q.data for q in audio.tags.getall("APIC")}
    assert apics[("frente", 3)] == b"\xff\xd8frente" and apics[("verso", 4)] == b"\x89PNGverso"
    assert not (raiz / "faixa.lrc").exists()


def test_devin_backup_permissao_e_export_proxy(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    assert cli.main(["config", "set", "proxy", "http://usuario:senha@proxy.exemplo:8080"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "exportar", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert "senha" not in json.dumps(dados) and dados["config"]["proxy"] == "http://proxy.exemplo:8080"
    assert cli.main(["config", "backup", "--json"]) == 0
    backup = json.loads(capsys.readouterr().out)["backup"]
    import os
    import stat

    if os.name != "nt":  # Windows não tem modo POSIX
        assert stat.S_IMODE(os.stat(backup).st_mode) == 0o600


def test_devin_update_clone_sem_raiz_nao_roda_git(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    from deezer_dl.configuracao.origem import OrigemInstalacao

    monkeypatch.setattr(
        "deezer_dl.configuracao.origem.origem_instalacao",
        lambda *a, **k: OrigemInstalacao("clone", "/tmp/pacote", "", "instalado de pasta local"),
    )
    import io

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda url, timeout=5: io.BytesIO(json.dumps({"info": {"version": "99.0.0"}}).encode()),
    )
    assert cli.main(["update", "-y", "--force", "--json"]) == 1
    assert "não roda git" in capsys.readouterr().err


def test_devin_lote_interrompido_fecha_diario(tmp_path, monkeypatch):
    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arquivo = raiz / "faixa.mp3"
    _mp3(arquivo)
    antes = desfazer.snapshot_arquivos([str(arquivo)])
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer.registrar_fechamento(diario, str(raiz), antes)
    _mp3(arquivo, genero="Mudou")  # gravação parcial antes do Ctrl-C
    assert fechar() == 1
    assert fechar() == 1  # idempotente, não duplica lote
    linhas = open(diario, encoding="utf-8").read().strip().splitlines()
    assert len(linhas) == 1


def test_devin2_diario_sem_escrita_falha_antes(tmp_path):
    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arquivo = raiz / "faixa.mp3"
    _mp3(arquivo)
    antes = desfazer.snapshot_arquivos([str(arquivo)])
    diario = tmp_path / "pasta-diario"
    diario.mkdir()  # diário é pasta: pré-voo falha antes de gravar
    try:
        desfazer.registrar_fechamento(str(diario), str(raiz), antes)
        raise AssertionError("devia falhar no pré-voo")
    except OSError:
        pass


def test_devin2_sidecar_compartilhado_e_tipo_zero(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    from mutagen.id3 import APIC
    from mutagen.mp3 import MP3

    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    mp3 = raiz / "faixa.mp3"
    flac = raiz / "faixa.MP3"
    _mp3(mp3)
    _mp3(flac)  # mesmo nome base: sidecar .lrc compartilhado
    audio = MP3(str(mp3))
    audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=0, desc="outra", data=b"\xff\xd8outra"))
    audio.save()
    antes = desfazer.snapshot_arquivos([str(mp3), str(flac)])
    (raiz / "faixa.lrc").write_text("[00:01.00] verso\n", encoding="utf-8")
    diario = str(tmp_path / "undo.jsonl")
    assert desfazer.gravar_lote(diario, str(raiz), antes) == 2
    restaurados, erros = desfazer.desfazer(diario, str(raiz))
    assert len(restaurados) == 2 and not erros
    assert not (raiz / "faixa.lrc").exists()
    audio = MP3(str(mp3))
    tipos = {q.desc: q.type for q in audio.tags.getall("APIC")}
    assert tipos["outra"] == 0
    # proxy IPv6 exportado mantém colchetes
    assert cli.main(["config", "set", "proxy", "http://u:s@[2001:db8::1]:8080"]) == 0
    capsys.readouterr()
    assert cli.main(["config", "exportar", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["config"]["proxy"] == "http://[2001:db8::1]:8080"
