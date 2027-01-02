"""Regressões da fatia retroativos/biblioteca + inspect igual qobuz."""

import json
import os

import pytest

from deezer_dl import cli


def _mp3(caminho, titulo="Faixa", artista="Artista", album="Álbum", genero="Pop", deezer_id="1", extras=None):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import COMM, ID3, TALB, TCON, TIT2, TPE1, TXXX, USLT

    tags = ID3()
    tags.add(TIT2(encoding=3, text=titulo))
    tags.add(TPE1(encoding=3, text=artista))
    tags.add(TALB(encoding=3, text=album))
    if genero:
        tags.add(TCON(encoding=3, text=genero))
    if deezer_id:
        tags.add(TXXX(encoding=3, desc="DEEZER_ID", text=deezer_id))
    for desc, valor in (extras or {}).items():
        if desc == "COMMENT":
            tags.add(COMM(encoding=3, lang="por", desc="", text=valor))
        elif desc == "USLT":
            tags.add(USLT(encoding=3, lang="por", desc="", text=valor))
        else:
            tags.add(TXXX(encoding=3, desc=desc, text=valor))
    tags.save(str(caminho))


def _cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("DEEZER_DL_PERFIL", raising=False)
    monkeypatch.delenv("DEEZER_DL_PROFILE", raising=False)


def test_force_sozinho_nao_apaga_move_nem_grava(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    _mp3(raiz / "copia.mp3")
    (raiz / "01. Faixa.mp3.part").write_text("x")
    assert cli.main(["cleanup", str(raiz), "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["apagado"] is False
    assert (raiz / "01. Faixa.mp3.part").exists()
    assert cli.main(["duplicates", str(raiz), "--force", "--json"]) == 0
    capsys.readouterr()
    assert (raiz / "copia.mp3").exists()
    assert cli.main(["scan", str(raiz), "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados.get("catalogo_total") in (None, 0) or dados.get("gravado") in (None, False)


def test_cleanup_limit_orcamento_unico(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    raiz.mkdir(parents=True)
    (raiz / "a.mp3.part").write_text("x")
    (raiz / "vazia").mkdir()
    assert cli.main(["cleanup", str(raiz), "--limit", "1", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert len(dados["temporarios"]) + len(dados["pastas_vazias"]) == 1
    assert dados["total_candidatos"] == 2 and dados["truncado"] is True


def test_sync_db_limit_e_subpasta_nao_truncam_catalogo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "a" / "01. Um.mp3", titulo="Um", deezer_id="1")
    _mp3(raiz / "b" / "02. Dois.mp3", titulo="Dois", deezer_id="2")
    assert cli.main(["sync-db", str(raiz), "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["catalogo_total"] == 2
    assert cli.main(["sync-db", str(raiz), "--limit", "1", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["catalogo_total"] == 2 and dados["truncado"] is True
    assert cli.main(["sync-db", str(raiz / "a"), "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["catalogo_total"] == 2


def test_catalogo_malformado_erro_e_force_backup(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    catalogo = tmp_path / "catalogo.json"
    catalogo.write_text("{quebrado", encoding="utf-8")
    assert cli.main(["sync-db", str(raiz), "--catalogo", str(catalogo), "--json"]) == 1
    assert catalogo.read_text(encoding="utf-8") == "{quebrado"
    capsys.readouterr()
    assert cli.main(["sync-db", str(raiz), "--catalogo", str(catalogo), "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["catalogo_backup"]
    assert os.path.isfile(dados["catalogo_backup"])


def test_letra_ttml_e_lrc_maiusculo_contam(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    (raiz / "01. Faixa.TTML").write_text(
        '<tt><body><div><p begin="00:01.000">oi</p></div></body></tt>', encoding="utf-8"
    )
    _mp3(raiz / "02. Outra.mp3", titulo="Outra", deezer_id="2")
    (raiz / "02. Outra.LRC").write_text("[00:01.00] oi\n", encoding="utf-8")
    _mp3(raiz / "03. Vazia.mp3", titulo="Vazia", deezer_id="3")
    (raiz / "03. Vazia.lrc").write_text("", encoding="utf-8")
    assert cli.main(["library", "sem-letra", str(raiz), "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    sem = [os.path.basename(c) for c in dados["sem_letra"]]
    assert sem == ["03. Vazia.mp3"]


def test_artists_casefold_e_truncado(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Um.mp3", artista="Artista", deezer_id="1")
    _mp3(raiz / "02. Dois.mp3", artista="ARTISTA", titulo="Dois", deezer_id="2")
    assert cli.main(["artists", str(raiz), "--sem-sincronizar", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert len(dados["biblioteca"]) == 1 and dados["biblioteca"][0][1] == 2
    assert (
        cli.main(["artists", str(raiz), "--sem-sincronizar", "--limit", "1", "--minimo", "2", "--json"]) == 0
    )
    dados = json.loads(capsys.readouterr().out)
    assert dados["truncado"] is True and dados["aviso"]


def test_inspect_arquivo_detalhado_e_json_puro_abrir(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "Artista - Álbum [FLAC 24-96]"
    arquivo = raiz / "01. Faixa.mp3"
    _mp3(
        arquivo,
        extras={
            "DEEZER_TRACK_URL": "https://www.deezer.com/track/1",
            "ISRC": "BRXXX2600001",
            "USLT": "[00:01.00] primeira linha\n[00:02.00] segunda",
            "COMMENT": "Fonte: Deezer\nQualidade: FLAC 24bit/96kHz",
        },
    )
    assert cli.main(["inspect", str(arquivo), "--sem-espectro"]) == 0
    saida = capsys.readouterr().out
    for esperado in (
        "TÉCNICO",
        "TAGS — IDENTIFICAÇÃO",
        "COMMENT",
        "LINKS",
        "CAPAS",
        "LETRAS",
        "DIAGNÓSTICO",
        "AUDITORIA DE QUALIDADE",
        "https://www.deezer.com/track/1",
        "primeira linha",
    ):
        assert esperado in saida, esperado
    assert (
        cli.main(["inspect", str(arquivo), "--sem-espectro", "--abrir", "deezer", "--dry-run", "--json"]) == 0
    )
    dados = json.loads(capsys.readouterr().out)
    assert dados["abrir"]["alvo"] == "https://www.deezer.com/track/1"
    assert dados["arquivos"][0]["detalhe"]["auditoria_qualidade"]["pasta_ok"] is False
    assert dados["arquivos"][0]["detalhe"]["auditoria_qualidade"]["comentario_ok"] is False


def test_inspect_comparar_relativo_sem_colisao(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz, outro = tmp_path / "a", tmp_path / "b"
    _mp3(raiz / "x" / "01. Faixa.mp3", titulo="Um")
    _mp3(raiz / "y" / "01. Faixa.mp3", titulo="Dois", deezer_id="2")
    _mp3(outro / "x" / "01. Faixa.mp3", titulo="Um")
    _mp3(outro / "y" / "01. Faixa.mp3", titulo="Diferente", deezer_id="2")
    assert cli.main(["inspect", str(raiz), str(outro), "--comparar", "--sem-espectro", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    diffs = {os.path.relpath(item["arquivo"], raiz): item["diff"] for item in dados["comparacao"]}
    assert diffs[os.path.join("x", "01. Faixa.mp3")] == []
    assert any("titulo" in d for d in diffs[os.path.join("y", "01. Faixa.mp3")])


def test_espectro_detalhado_sem_ffmpeg_degrada(monkeypatch, tmp_path):
    from deezer_dl.biblioteca import inspect_detalhe

    arquivo = tmp_path / "01. Faixa.mp3"
    _mp3(arquivo)
    monkeypatch.setattr(
        "ultra_core.ffmpeg.descobrir_ffmpeg",
        lambda _loc=None: type("D", (), {"ffmpeg": "", "motivo": "sem ffmpeg"})(),
    )
    resultado = inspect_detalhe.espectro_detalhado(str(arquivo))
    assert resultado["disponivel"] is False


def test_navegador_symlink_e_extensoes(tmp_path):
    from deezer_dl.cli.navegador import EstadoNavegador

    real = tmp_path / "real"
    real.mkdir()
    (real / "faixa.wav").write_bytes(b"x")
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlink sem privilégio")
    estado = EstadoNavegador(str(tmp_path))
    assert any(e.nome == "link" and e.is_dir for e in estado.entradas)
    estado.cursor = next(i for i, e in enumerate(estado.entradas) if e.nome == "link")
    assert estado.tecla("enter") is None
    assert [e.nome for e in estado.entradas] == ["faixa.wav"]


def test_organize_force_quarentena_e_undo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "solto.mp3", titulo="Faixa", artista="Artista", album="Álbum")
    # Destino com a etiqueta real sondada ([MP3 128]).
    destino = raiz / "Album" / "Artista - Álbum [MP3 128]" / "Faixa.mp3"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import ID3, TIT2

    _antiga = ID3()
    _antiga.add(TIT2(encoding=3, text="Antiga"))
    _antiga.save(str(destino))
    # Ocupante sem tags é erro nomeado, mas a quarentena acontece.
    assert cli.main(["organize", str(raiz), "--force", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["substituidos"]
    assert not (raiz / "solto.mp3").exists()
    assert cli.main(["organize", str(raiz), "--undo", "--json"]) == 0
    capsys.readouterr()
    assert (raiz / "solto.mp3").exists()
    from deezer_dl.biblioteca.local import _tags

    assert _tags(str(destino))["title"] == ["Antiga"]


def test_duplicates_mover_relacionado_e_undo_bloqueado(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3", extras={"ISRC": "BRXXX2600001"})
    from mutagen.id3 import APIC, ID3

    _tags_capa = ID3(str(raiz / "01. Faixa.mp3"))
    _tags_capa.add(
        APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=b"\xff\xd8\xff\xe0" + b"\x00" * 64)
    )
    _tags_capa.save(str(raiz / "01. Faixa.mp3"))
    _mp3(raiz / "copia.mp3", extras={"ISRC": "BRXXX2600001"})
    (raiz / "copia.lrc").write_text("[00:01.00] oi\n", encoding="utf-8")
    assert cli.main(["duplicates", str(raiz), "--por-isrc", "--mover", "--json"]) == 0
    capsys.readouterr()
    assert not (raiz / "copia.mp3").exists()
    assert not (raiz / "copia.lrc").exists()
    _mp3(raiz / "copia.mp3", titulo="Bloqueio", deezer_id="7")
    assert cli.main(["duplicates", str(raiz), "--desfazer", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["erros"]


def test_watch_json_limit_e_undo(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    _mp3(raiz / "02. Outra.mp3", titulo="Outra", deezer_id="2")
    monkeypatch.setattr(
        cli,
        "_processar_letra_arquivo",
        lambda *a, **k: ("existente", "já sincronizada"),
    )
    assert cli.main(["watch", str(raiz), "--uma-vez", "--limit", "1", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["examinados"] == 1 and dados["pendentes"] == 1 and dados["truncado"] is True
    # Sem lote gravado, undo nomeia o erro (não finge sucesso).
    assert cli.main(["watch", str(raiz), "--undo", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["restaurados"] == [] and dados["erros"]


def test_lyrics_provedor_invalido_uso_e_desligada(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    assert cli.main(["lyrics", str(raiz), "--provedor", "nao-existe", "--json"]) == 2
    capsys.readouterr()
    assert cli.main(["lyrics", str(raiz), "--no-lyrics", "--json"]) in (0, 1)
    dados = json.loads(capsys.readouterr().out)
    assert dados["arquivos"][0]["estado"] == "desligada"


def test_undo_bruto_mp3_preserva_nota_e_uslt(tmp_path):
    from deezer_dl.biblioteca import desfazer

    arquivo = tmp_path / "01. Faixa.mp3"
    _mp3(
        arquivo,
        extras={"COMMENT": "Fonte: Deezer", "USLT": "[00:01.00] oi"},
    )
    from mutagen.id3 import COMM, ID3

    tags = ID3(str(arquivo))
    tags.add(COMM(encoding=3, lang="por", desc="nota", text="minha nota"))
    tags.save(str(arquivo))
    snapshot = desfazer.snapshot_arquivos([str(arquivo)])
    diario = str(tmp_path / "undo.jsonl")
    fechar = desfazer.registrar_fechamento(diario, str(tmp_path), snapshot)
    tags = ID3(str(arquivo))
    tags.delall("COMM")
    tags.add(COMM(encoding=3, lang="por", desc="", text="Fonte: outra"))
    tags.save(str(arquivo))
    assert fechar(apenas={str(arquivo)}) == 1
    restaurados, erros = desfazer.desfazer(diario, str(tmp_path))
    assert restaurados == [str(arquivo)] and erros == []
    textos = [str(v) for q in ID3(str(arquivo)).getall("COMM") for v in q.text]
    assert "minha nota" in textos and "Fonte: Deezer" in textos


def test_undo_restaura_sidecar_e_nao_toca_nao_tocado(tmp_path):
    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arq = raiz / "01. Faixa.mp3"
    _mp3(arq)
    (raiz / "01. Faixa.lrc").write_bytes(b"[00:01.00] original\r\n")
    (raiz / "01. Faixa.ttml").write_bytes(b"<tt>original</tt>")
    antes = desfazer.snapshot_arquivos([str(arq)])
    (raiz / "01. Faixa.lrc").write_bytes(b"[00:02.00] nova\n")
    diario = str(tmp_path / "undo.jsonl")
    assert desfazer.gravar_lote(diario, str(raiz), antes) == 1
    # TTML muda depois, mas o lote não tocou nele: undo não apaga.
    (raiz / "01. Faixa.ttml").write_bytes(b"<tt>editado depois</tt>")
    restaurados, erros = desfazer.desfazer(diario, str(raiz))
    assert restaurados == [str(arq)] and not erros
    assert (raiz / "01. Faixa.lrc").read_bytes() == b"[00:01.00] original\r\n"
    assert (raiz / "01. Faixa.ttml").read_bytes() == b"<tt>editado depois</tt>"


def test_inspect_abrir_recusa_url_de_tag_maliciosa(tmp_path, monkeypatch, capsys):
    _cfg(tmp_path, monkeypatch)
    raiz = tmp_path / "musica"
    arq = raiz / "01. Faixa.mp3"
    _mp3(arq, extras={"DEEZER_TRACK_URL": "file:///tmp/programa.exe"})
    assert cli.main(["inspect", str(arq), "--abrir", "deezer", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert not dados["abrir"] and dados["erro_abrir"]


def test_undo_sidecar_hardlink_fora_do_lote_intacto(tmp_path):
    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arq = raiz / "01. Faixa.mp3"
    _mp3(arq)
    (raiz / "01. Faixa.lrc").write_bytes(b"original")
    antes = desfazer.snapshot_arquivos([str(arq)])
    (raiz / "01. Faixa.lrc").write_bytes(b"nova")
    diario = str(tmp_path / "undo.jsonl")
    assert desfazer.gravar_lote(diario, str(raiz), antes) == 1
    arquivo = tmp_path / "arquivo.lrc"
    os.link(raiz / "01. Faixa.lrc", arquivo)
    restaurados, erros = desfazer.desfazer(diario, str(raiz))
    assert restaurados and not erros
    assert (raiz / "01. Faixa.lrc").read_bytes() == b"original"
    assert arquivo.read_bytes() == b"nova"


@pytest.mark.skipif(os.name != "posix", reason="symlink/modo POSIX")
def test_undo_sidecar_symlink_e_modo_preservados(tmp_path):
    from deezer_dl.biblioteca import desfazer

    raiz = tmp_path / "musica"
    arq = raiz / "01. Faixa.mp3"
    _mp3(arq)
    destino = raiz / "letras" / "Faixa.lrc"
    destino.parent.mkdir(parents=True)
    destino.write_bytes(b"original")
    os.chmod(destino, 0o644)
    os.symlink(destino, raiz / "01. Faixa.lrc")
    antes = desfazer.snapshot_arquivos([str(arq)])
    destino.write_bytes(b"nova")
    diario = str(tmp_path / "undo.jsonl")
    assert desfazer.gravar_lote(diario, str(raiz), antes) == 1
    restaurados, erros = desfazer.desfazer(diario, str(raiz))
    assert restaurados and not erros
    assert (raiz / "01. Faixa.lrc").is_symlink()
    assert destino.read_bytes() == b"original"
    assert (destino.stat().st_mode & 0o777) == 0o644
