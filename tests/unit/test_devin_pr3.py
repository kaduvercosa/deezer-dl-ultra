"""Regressões dos 8 apontamentos devin abertos no PR #3 (rebase).

Cada teste nomeia o apontamento: fila/perfil, letra USLT, baixado
na migração, undo com pasta explícita, saídas de letra faltantes,
dry-run sem gravar, origem da letra em M4A/Opus e organize sem
mover relacionados quando uma faixa fica.
"""

from __future__ import annotations

import json
import struct

from deezer_dl.biblioteca.local import organizar
from deezer_dl.configuracao.settings import Settings

MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _mp3_com_tags(caminho, *, titulo="Um", numero="1"):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(MP3)
    from mutagen.id3 import TALB, TIT2, TPE1, TPE2, TRCK
    from mutagen.mp3 import MP3 as MutagenMP3

    audio = MutagenMP3(str(caminho))
    audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=titulo))
    audio.tags.add(TPE1(encoding=3, text="Artista"))
    audio.tags.add(TPE2(encoding=3, text="Artista"))
    audio.tags.add(TALB(encoding=3, text="Álbum"))
    audio.tags.add(TRCK(encoding=3, text=numero))
    audio.save()
    return caminho


def _fila_antiga(base, perfil, itens):
    pasta = base if not perfil else base / "perfis" / perfil
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "fila.json").write_text(json.dumps(itens), encoding="utf-8")
    return pasta / "fila.json"


def _preparar_fila(tmp_path, monkeypatch):
    import deezer_dl.cli as cli
    from deezer_dl.configuracao import settings as settings_mod

    base = tmp_path / "cfg"
    base.mkdir()
    monkeypatch.setattr(settings_mod, "pasta_config_padrao", lambda: str(base))
    monkeypatch.setenv("ULTRA_DL_FILA_DIR", str(tmp_path / "fila-unica"))
    return cli, base


def test_devin_baixado_nao_volta_na_migracao(tmp_path, monkeypatch):
    cli, base = _preparar_fila(tmp_path, monkeypatch)
    _fila_antiga(
        base,
        "",
        [
            {"link": "https://www.deezer.com/album/1", "estado": "baixado"},
            {"link": "https://www.deezer.com/album/2", "estado": "pendente"},
            {"link": "https://www.deezer.com/album/3", "estado": "falhou"},
        ],
    )
    itens = cli._itens_fila()
    links = {str(i["link"]) for i in itens}
    assert links == {"https://www.deezer.com/album/2", "https://www.deezer.com/album/3"}


def test_devin_dry_run_nao_migra_nem_grava(tmp_path, monkeypatch):
    cli, base = _preparar_fila(tmp_path, monkeypatch)
    arquivo = _fila_antiga(base, "", [{"link": "https://www.deezer.com/album/1", "estado": "pendente"}])
    vistos = []
    monkeypatch.setattr(cli, "_cmd_dl", lambda args, alvos, codigos=None: vistos.extend(alvos) or 0)
    assert cli.main(["fila", "baixar", "--dry-run"]) == 0
    assert vistos == ["https://www.deezer.com/album/1"]  # simulou o item legado
    assert arquivo.is_file()  # não renomeou
    assert not (base / "fila.json.migrada").exists()
    compartilhada = tmp_path / "fila-unica"
    assert not compartilhada.exists() or not list(compartilhada.glob("*.link"))


def test_devin_fila_baixar_perfil_do_item(tmp_path, monkeypatch):
    cli, base = _preparar_fila(tmp_path, monkeypatch)
    _fila_antiga(base, "Casa", [{"link": "https://www.deezer.com/album/1", "estado": "pendente"}])
    _fila_antiga(base, "Trabalho", [{"link": "https://www.deezer.com/album/2", "estado": "pendente"}])
    perfis = []

    def falso_dl(args, alvos, codigos=None):
        perfis.append((alvos[0], getattr(args, "perfil", "")))
        return 0

    monkeypatch.setattr(cli, "_cmd_dl", falso_dl)
    assert cli.main(["--perfil", "Casa", "fila", "baixar"]) == 0
    assert perfis == [
        ("https://www.deezer.com/album/1", "Casa"),
        ("https://www.deezer.com/album/2", "Trabalho"),
    ]
    assert cli._itens_fila() == []


def test_devin_letra_uslt_e_saidas_faltantes(tmp_path):
    from mutagen.id3 import USLT
    from mutagen.mp3 import MP3 as MutagenMP3

    import deezer_dl.cli as cli

    caminho = _mp3_com_tags(tmp_path / "Um.mp3")
    audio = MutagenMP3(str(caminho))
    audio.tags.add(USLT(encoding=3, lang="por", desc="", text="letra manual"))
    audio.save()
    (tmp_path / "Um.lrc").write_text("[00:01.00]oi\n", encoding="utf-8")

    # Embutida (USLT) já existe: sem --force nada falta p/ embutida/lrc.
    s = Settings(lyrics_location="embutida", lyrics_format="lrc")
    assert cli._saidas_letra_faltantes(s, str(caminho), {}) == []
    # Ambos/ambos: falta só o .ttml de arquivo e o TTML embutido.
    s = Settings(lyrics_location="ambos", lyrics_format="ambos")
    assert cli._saidas_letra_faltantes(s, str(caminho), {}) == [
        ("arquivo", "ttml"),
        ("embutida", "ttml"),
    ]


def _m4a_minimo(caminho):
    def box(tipo, payload):
        return struct.pack(">I", 8 + len(payload)) + tipo + payload

    caminho.write_bytes(box(b"ftyp", b"M4A \x00\x00\x00\x00M4A mp42") + box(b"moov", b""))
    return caminho


def test_devin_origem_letra_m4a_preserva_extras(tmp_path):
    from mutagen.mp4 import MP4

    import deezer_dl.cli as cli

    caminho = _m4a_minimo(tmp_path / "a.m4a")
    audio = MP4(str(caminho))
    audio.add_tags()
    audio.tags["\xa9cmt"] = ["Fonte: Deezer\nminha nota", "nota extra"]
    audio.save()
    cli._atualizar_origem_letra(str(caminho), "LRCLIB · sincronizada")
    valores = MP4(str(caminho)).tags["\xa9cmt"]
    assert "Letra: LRCLIB · sincronizada" in valores[0]
    assert "minha nota" in valores[0]
    assert valores[1] == "nota extra"


def test_devin_organize_relacionado_fica_se_faixa_fica(tmp_path):
    raiz = tmp_path / "musica"
    origem = raiz / "bagunca"
    _mp3_com_tags(origem / "Um.mp3", titulo="Um", numero="1")
    _mp3_com_tags(origem / "Dois.mp3", titulo="Dois", numero="2")
    (origem / "cover.jpg").write_bytes(b"jpg")
    # Colisão no destino da faixa 2: ela fica na origem.
    destino = raiz / "Artista - Álbum"
    destino.mkdir(parents=True)
    (destino / "02. Dois.mp3").write_bytes(MP3)
    movidos, _erros = organizar(
        str(raiz),
        folder_format="{album_artist} - {album}",
        track_format="{track_number}. {title}",
    )
    assert (destino / "01. Um.mp3").is_file()
    assert (origem / "Dois.mp3").is_file()
    # A capa do álbum não sai da pasta onde ainda há faixa.
    assert (origem / "cover.jpg").is_file()
    assert not (destino / "cover.jpg").exists()
    assert all("cover.jpg" not in d for _o, d in movidos)


def test_devin_undo_sugerido_com_pasta_explicita(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli

    raiz = tmp_path / "Importados"
    _mp3_com_tags(raiz / "bagunca" / "Um.mp3")
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["organize", str(raiz)]) == 0
    saida = capsys.readouterr().out
    # Painel pode quebrar o caminho longo (Windows): compara sem
    # espaços/bordas, o comando sugerido continua o mesmo.
    compacto = "".join(saida.split()).replace("│", "")
    assert f"Desfazer:dzdlorganize{raiz}--undo" in compacto
    # E o comando sugerido funciona de verdade.
    assert cli.main(["organize", str(raiz), "--undo"]) == 0
    assert (raiz / "bagunca" / "Um.mp3").is_file()


def _opus_minimo(caminho):
    """Ogg Opus mínimo (OpusHead + OpusTags) que o mutagen aceita."""
    poli = 0x04C11DB7
    tabela = []
    for i in range(256):
        resto = i << 24
        for _ in range(8):
            resto = ((resto << 1) ^ poli) & 0xFFFFFFFF if resto & 0x80000000 else (resto << 1) & 0xFFFFFFFF
        tabela.append(resto)

    def crc(dados):
        resto = 0
        for byte in dados:
            resto = ((resto << 8) & 0xFFFFFFFF) ^ tabela[((resto >> 24) ^ byte) & 0xFF]
        return resto

    def pagina(payload, sequencia, bos=False):
        segmentos = []
        restante = len(payload)
        while restante >= 255:
            segmentos.append(255)
            restante -= 255
        segmentos.append(restante)
        cabecalho = struct.pack(
            "<4sBBqIIIB", b"OggS", 0, 2 if bos else 0, 0, 1234, sequencia, 0, len(segmentos)
        ) + bytes(segmentos)
        dados = bytearray(cabecalho + payload)
        dados[22:26] = struct.pack("<I", crc(bytes(dados)))
        return bytes(dados)

    head = b"OpusHead" + bytes([1, 2]) + struct.pack("<HIhB", 0, 48000, 0, 0)
    comentario = b"COMMENT=Fonte: Deezer"
    tags = b"OpusTags" + struct.pack("<I", 0) + struct.pack("<I", 1)
    tags += struct.pack("<I", len(comentario)) + comentario
    caminho.write_bytes(pagina(head, 0, bos=True) + pagina(tags, 1))
    return caminho


def test_devin_origem_letra_opus_preserva_extras(tmp_path):
    from mutagen.oggopus import OggOpus

    import deezer_dl.cli as cli

    caminho = _opus_minimo(tmp_path / "a.opus")
    audio = OggOpus(str(caminho))
    audio["COMMENT"] = ["Fonte: Deezer\nminha nota", "nota extra"]
    audio.save()
    cli._atualizar_origem_letra(str(caminho), "LRCLIB · sincronizada")
    valores = OggOpus(str(caminho))["comment"]
    assert "Letra: LRCLIB · sincronizada" in valores[0]
    assert valores[1] == "nota extra"


def test_paridade_hooks_albums_only_e_multidisco(tmp_path, monkeypatch, capsys):
    import deezer_dl.cli as cli
    from deezer_dl.api.models import Faixa
    from deezer_dl.downloads.downloader import planejar_album, reservar_destinos

    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["hooks"]) == 0
    assert "on_complete" in capsys.readouterr().out

    s = Settings(directory=str(tmp_path / "dl"), albums_only=True)
    import pytest

    with pytest.raises(Exception, match="albums_only"):
        cli._baixar_ref(object(), s, object(), cli.Referencia(tipo="track", id="1"))

    faixas = [
        Faixa(id="1", titulo="Um", artista="A", album="Álbum", numero=1, disco=1, total_discos=2),
        Faixa(id="2", titulo="Dois", artista="A", album="Álbum", numero=1, disco=2, total_discos=2),
    ]
    plano = planejar_album(Settings(directory=str(tmp_path / "dl")), None, faixas)
    destinos = reservar_destinos(Settings(directory=str(tmp_path / "dl")), plano)
    assert "CD 01" in destinos[0] and "CD 02" in destinos[1]
    plano2 = planejar_album(
        Settings(directory=str(tmp_path / "dl"), multiple_disc_one_dir=True), None, faixas
    )
    destinos2 = reservar_destinos(
        Settings(directory=str(tmp_path / "dl"), multiple_disc_one_dir=True), plano2
    )
    assert "CD 01" not in destinos2[0]
