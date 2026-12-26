"""Design inspect/biblioteca: [01/N] Artista - Título, sem caminho."""

from deezer_dl import cli


def _mp3(caminho):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8)
    from mutagen.id3 import COMM, ID3, TALB, TIT2, TPE1, TXXX

    tags = ID3()
    tags.add(TIT2(encoding=3, text="Faixa"))
    tags.add(TPE1(encoding=3, text="Artista"))
    tags.add(TALB(encoding=3, text="Álbum"))
    tags.add(COMM(encoding=3, lang="por", desc="", text="Fonte: Deezer"))
    tags.add(TXXX(encoding=3, desc="DEEZER_ID", text="1"))
    tags.save(str(caminho))


def test_inspect_completo_paineis_sem_caminho(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    assert cli.main(["inspect", str(raiz), "--completo"]) == 0
    saida = capsys.readouterr().out
    assert "[01/01] ⚠ Artista — Faixa" in saida or "[01/01] ⚠ Artista - Faixa" in saida
    assert "[+] [" not in saida
    assert "TÉCNICO" in saida
    assert "TAGS — IDENTIFICAÇÃO" in saida
    assert "COMMENT" in saida
    assert "CAPAS" in saida and "LETRAS" in saida and "DIAGNÓSTICO" in saida
    assert str(raiz) not in saida


def test_library_stats_scan_artists_desenho_unico(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    raiz = tmp_path / "musica"
    _mp3(raiz / "01. Faixa.mp3")
    for argv, esperado in (
        (["library", "listar", str(raiz)], "[01/01] • Artista — Faixa"),
        (["library", "artistas", str(raiz)], "ARTISTAS"),
        (["library", "albuns", str(raiz)], "ÁLBUNS"),
        (["library", "sem-letra", str(raiz)], "SEM LETRA"),
        (["library", str(raiz)], "BIBLIOTECA"),
        (["stats", str(raiz), "--artistas"], "ESTATÍSTICAS"),
        (["scan", str(raiz)], "SCAN DISCO X CATÁLOGO"),
        (["artists", str(raiz), "--sem-sincronizar"], "ARTISTAS"),
    ):
        assert cli.main(argv) == 0, argv
        saida = capsys.readouterr().out
        assert esperado in saida, (argv, saida)
        assert "[+] [" not in saida  # bloco sem marcador; conclusão mantém [+]
