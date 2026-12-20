"""Manutenção local que não depende da conta.

Scan/stats/duplicates/inspect/artists/cleanup/organize/tags/sync-db/retry
operam só sobre arquivos locais. Link quebrado nunca derruba a varredura:
candidato só entra se apontar para arquivo regular acessível.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from collections import Counter, defaultdict

EXTENSOES = (".flac", ".m4a", ".mp3", ".ogg", ".opus")
TEMPORARIOS = (".part", ".tmp", ".download", ".crdownload")
_CAMPOS_MULTI = ("ARTIST", "ALBUMARTIST", "COMPOSER", "GENRE")


def listar_audio(raiz: str) -> list[str]:
    """Áudios sob ``raiz`` (ou a própria ``raiz``, se for um arquivo)."""
    if os.path.isfile(raiz):
        return [raiz] if raiz.lower().endswith(EXTENSOES) else []
    achados: list[str] = []
    for pasta, _sub, arquivos in os.walk(raiz):
        for nome in sorted(arquivos):
            caminho = os.path.join(pasta, nome)
            if nome.lower().endswith(EXTENSOES) and os.path.isfile(caminho):
                achados.append(caminho)
    return sorted(achados)


def stats(raiz: str) -> dict[str, object]:
    arquivos = listar_audio(raiz)
    total = sum(os.path.getsize(c) for c in arquivos)
    return {"arquivos": len(arquivos), "bytes": total, "pasta": raiz}


def duplicatas(raiz: str) -> dict[str, list[str]]:
    """Duplicata por conteúdo (MD5), sem apagar nada."""
    por_hash: dict[str, list[str]] = defaultdict(list)
    for caminho in listar_audio(raiz):
        h = hashlib.md5()
        with open(caminho, "rb") as fh:
            for bloco in iter(lambda: fh.read(1 << 20), b""):
                h.update(bloco)
        por_hash[h.hexdigest()].append(caminho)
    return {h: cs for h, cs in por_hash.items() if len(cs) > 1}


def _tags(caminho: str, *, estrito: bool = False) -> dict[str, list[str]]:
    """Tags em chaves minúsculas; {} se formato não reconhecido.

    Arquivo corrompido não derruba lote: sem ``estrito`` devolve {};
    com ``estrito`` vira ValueError nomeando o arquivo.
    """
    from mutagen import File, MutagenError

    try:
        audio = File(caminho, easy=True)
    except (MutagenError, OSError) as exc:
        if estrito:
            raise ValueError(f"áudio ilegível: {caminho}: {exc}") from exc
        return {}
    if audio is None or audio.tags is None:
        return {}
    saida: dict[str, list[str]] = {}
    # EasyID3 esconde TXXX (DEEZER_ID/ISRC do MP3): relê sem easy.
    try:
        bruto = File(caminho, easy=False)
        if bruto is not None and bruto.tags:
            for chave in bruto.tags.keys():
                if str(chave).upper().startswith("TXXX:"):
                    quadro = bruto.tags[chave]
                    saida[str(chave)[5:].lower()] = [str(v) for v in quadro.text]
    except Exception:
        pass
    for chave, valores in audio.tags.items():
        nome = str(chave).lower()
        if nome.startswith("txxx:"):
            nome = nome[5:]
        saida[nome] = [str(v) for v in valores]
    return saida


def letra_embutida(caminho: str) -> str:
    """Letra embutida nas tags nativas (FLAC, MP3 USLT, M4A ©lyr)."""
    from mutagen import File, MutagenError

    simples = _primeira(_tags(caminho), "lyrics", "unsyncedlyrics")
    if simples:
        return simples
    try:
        audio = File(caminho, easy=False)
    except (MutagenError, OSError):
        return ""
    if audio is None or audio.tags is None:
        return ""
    for chave, valor in audio.tags.items():
        if str(chave).upper().startswith("USLT"):
            texto = str(getattr(valor, "text", "") or "").strip()
            if texto:
                return texto
        if str(chave) == "\xa9lyr":
            valores = valor if isinstance(valor, list) else [valor]
            for item in valores:
                if str(item).strip():
                    return str(item).strip()
    return ""


def _primeira(tags: dict[str, list[str]], *chaves: str) -> str:
    for chave in chaves:
        valores = [v.strip() for v in tags.get(chave, []) if v.strip()]
        if valores:
            return valores[0]
    return ""


def inspecionar(caminho: str) -> dict[str, object]:
    """Propriedades reais de um arquivo; erro claro se ilegível."""
    from mutagen import File, MutagenError

    if not os.path.isfile(caminho):
        raise ValueError(f"arquivo não encontrado: {caminho}")
    try:
        audio = File(caminho, easy=False)
    except (MutagenError, OSError) as exc:
        raise ValueError(f"áudio ilegível: {caminho}: {exc}") from exc
    if audio is None:
        raise ValueError(f"formato de áudio não reconhecido: {caminho}")
    tags = _tags(caminho, estrito=True)
    info = audio.info
    return {
        "caminho": caminho,
        "formato": os.path.splitext(caminho)[1].lower().lstrip("."),
        "artista": _primeira(tags, "artist", "albumartist"),
        "titulo": _primeira(tags, "title"),
        "album": _primeira(tags, "album"),
        "codec": str(getattr(info, "codec", "") or ""),
        "sample_rate": getattr(info, "sample_rate", None),
        "bit_depth": getattr(info, "bits_per_sample", None),
        "bitrate": getattr(info, "bitrate", None),
        "duracao": getattr(info, "length", None),
        "tem_letra": bool(letra_embutida(caminho)),
    }


def artistas(raiz: str) -> list[tuple[str, int]]:
    """Artistas da biblioteca pelas tags, com contagem de faixas."""
    contagem: Counter[str] = Counter()
    for caminho in listar_audio(raiz):
        artista = _primeira(_tags(caminho), "albumartist", "artist") or "(sem artista)"
        contagem[artista] += 1
    return sorted(contagem.items(), key=lambda item: (-item[1], item[0].lower()))


def limpeza(raiz: str, *, apagar: bool = False, idade_horas: float | None = None) -> dict[str, list[str]]:
    """Temporários de download e pastas vazias; só apaga com ``apagar``."""
    temporarios: list[str] = []
    for pasta, _sub, arquivos in os.walk(raiz):
        for nome in sorted(arquivos):
            caminho = os.path.join(pasta, nome)
            # Só sobra identificável de download de áudio (ex.:
            # faixa.flac.part); .tmp alheio na biblioteca fica intacto.
            base = nome.lower()
            eh_sobra = any(base.endswith(ext + temp) for ext in EXTENSOES for temp in TEMPORARIOS)
            if eh_sobra and os.path.isfile(caminho):
                if idade_horas is not None:
                    idade = (time.time() - os.path.getmtime(caminho)) / 3600
                    if idade < idade_horas:
                        continue
                temporarios.append(caminho)
    vazias: list[str] = []
    for pasta, subpastas, arquivos in os.walk(raiz, topdown=False):
        if os.path.abspath(pasta) == os.path.abspath(raiz):
            continue
        restantes = [a for a in arquivos if os.path.join(pasta, a) not in temporarios]
        if not restantes and not [s for s in subpastas if os.path.join(pasta, s) not in vazias]:
            vazias.append(pasta)
    if apagar:
        for caminho in temporarios:
            os.remove(caminho)
        for pasta in vazias:
            os.rmdir(pasta)
    return {"temporarios": temporarios, "pastas_vazias": vazias}


def _nome_seguro(texto: str) -> str:
    return re.sub(r'[/\\:*?"<>|]', "／", texto).strip(" .")


def _mover(origem: str, destino: str) -> None:
    """Move arquivo ou link; link relativo é recriado válido no destino."""
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    if os.path.islink(origem):
        alvo = os.readlink(origem)
        if not os.path.isabs(alvo):
            alvo_abs = os.path.normpath(os.path.join(os.path.dirname(origem), alvo))
            os.symlink(os.path.relpath(alvo_abs, os.path.dirname(destino)), destino)
            os.remove(origem)
            return
    shutil.move(origem, destino)


def organizar(
    raiz: str,
    *,
    dry_run: bool = False,
    folder_format: str = "",
    track_format: str = "",
) -> tuple[list[tuple[str, str]], list[str]]:
    """Move para ``Artista/Álbum/NN. Título`` pelas tags, sem sobrescrever.

    O ``.lrc`` ao lado acompanha a faixa. Destinos aceitos são reservados
    no planejamento, então a simulação prevê as mesmas colisões da
    execução real.
    """
    movidos: list[tuple[str, str]] = []
    erros: list[str] = []
    reservados: set[str] = set()
    for caminho in listar_audio(raiz):
        tags = _tags(caminho)
        artista = _nome_seguro(_primeira(tags, "albumartist", "artist"))
        album = _nome_seguro(_primeira(tags, "album"))
        titulo = _nome_seguro(_primeira(tags, "title"))
        if not (artista and album and titulo):
            erros.append(f"{caminho}: tags insuficientes (artista/álbum/título)")
            continue
        numero = _primeira(tags, "tracknumber").split("/")[0].strip()
        numero_fmt = f"{int(numero):02d}" if numero.isdigit() else numero
        ano = _primeira(tags, "date", "year")[:4]
        valores = {
            "album_artist": artista,
            "artist": _nome_seguro(_primeira(tags, "artist")) or artista,
            "album": album,
            "title": titulo,
            "track_title": titulo,
            "track_title_base": titulo,
            "track_number": numero_fmt,
            "disc_number": _primeira(tags, "discnumber").split("/")[0] or "01",
            "year": ano,
            "quality_tag": "",
            "quality": "",
            "playlist_name": album,
        }
        try:
            pasta_rel = folder_format.format(**valores) if folder_format else os.path.join(artista, album)
            nome = (
                track_format.format(**valores)
                if track_format
                else (f"{numero_fmt}. " if numero_fmt else "") + titulo
            )
        except (KeyError, IndexError, ValueError) as exc:
            erros.append(f"{caminho}: formato inválido: {exc}")
            continue
        # Limpa cada parte e descarta as que esvaziam (".", "..", "..."):
        # nenhuma parte vazia pode virar barra inicial que escape da raiz
        # no os.path.join. Raiz da biblioteca só quando o formato pede
        # explicitamente ("." ou "./"); formato que esvazia por falta de
        # metadado (ex.: "{year}" sem ano) agrupa pelo artista.
        partes = [
            limpa for parte in pasta_rel.replace("\\", "/").split("/") if (limpa := _nome_seguro(parte))
        ]
        if not partes and folder_format.strip() not in (".", "./", ".\\"):
            partes = [artista]
        pasta_rel = os.sep.join(partes)
        nome_seguro = _nome_seguro(nome)
        if not nome_seguro:
            erros.append(f"{caminho}: formato inválido: nome de faixa vazio")
            continue
        destino = os.path.join(raiz, pasta_rel, nome_seguro + os.path.splitext(caminho)[1].lower())
        if os.path.abspath(destino) == os.path.abspath(caminho):
            continue
        lrc_origem = os.path.splitext(caminho)[0] + ".lrc"
        pares = [(caminho, destino)]
        if os.path.isfile(lrc_origem):
            pares.append((lrc_origem, os.path.splitext(destino)[0] + ".lrc"))
        colisao = next(
            (d for _o, d in pares if os.path.exists(d) or os.path.abspath(d) in reservados),
            "",
        )
        if colisao:
            erros.append(f"{caminho}: destino já existe: {colisao}")
            continue
        for origem, alvo in pares:
            reservados.add(os.path.abspath(alvo))
            movidos.append((origem, alvo))
            if not dry_run:
                _mover(origem, alvo)
    return movidos, erros


def normalizar_tags(
    raiz: str, *, dry_run: bool = False, multi: bool = False, limite: int | None = None
) -> tuple[int, list[str]]:
    """Retag local FLAC: multi-tags (se ligado) e valores vazios fora.

    Nunca apaga valor existente com vazio: só remove chave cujo valor já
    está vazio e só divide campo quando multi-tags está ligado.
    """
    alterados = 0
    erros: list[str] = []
    candidatos = [c for c in listar_audio(raiz) if c.lower().endswith(".flac")]
    if limite is not None:
        candidatos = candidatos[: max(0, limite)]
    for caminho in candidatos:
        if not caminho.lower().endswith(".flac"):
            continue
        from mutagen.flac import FLAC

        try:
            audio = FLAC(caminho)
        except Exception as exc:  # arquivo ilegível não derruba o lote
            erros.append(f"{caminho}: {exc}")
            continue
        mudou = False
        for chave in list(audio.keys()):
            valores = list(audio[chave])
            limpos = [v.strip() for v in valores if v and v.strip()]
            if multi and chave.upper() in _CAMPOS_MULTI:
                limpos = [p.strip() for v in limpos for p in v.split(";") if p.strip()]
            if limpos != valores:
                mudou = True
                if limpos:
                    audio[chave] = limpos
                else:
                    del audio[chave]
        if mudou:
            alterados += 1
            if not dry_run:
                audio.save()
    return alterados, erros


def indice_local(raiz: str) -> list[dict[str, object]]:
    """Índice da biblioteca para o sync-db (caminho, tamanho e tags)."""
    entradas: list[dict[str, object]] = []
    for caminho in listar_audio(raiz):
        tags = _tags(caminho)
        entradas.append(
            {
                "caminho": caminho,
                "bytes": os.path.getsize(caminho),
                "artista": _primeira(tags, "albumartist", "artist"),
                "titulo": _primeira(tags, "title"),
                "album": _primeira(tags, "album"),
                "isrc": _primeira(tags, "isrc"),
                "id": _primeira(tags, "deezer_id"),
            }
        )
    return entradas


def pendencias_retry(raiz: str) -> list[str]:
    """Linhas dos ``.missing.txt`` sob a pasta (incompletos conhecidos)."""
    pendencias: list[str] = []
    for pasta, _sub, arquivos in os.walk(raiz):
        for nome in sorted(arquivos):
            if nome.endswith(".missing.txt"):
                caminho = os.path.join(pasta, nome)
                with open(caminho, encoding="utf-8", errors="replace") as fh:
                    pendencias.extend(linha.strip() for linha in fh if linha.strip())
    return pendencias


def gravar_lrc_embutido(caminho: str) -> bool:
    """Grava ``.lrc`` ao lado a partir da letra embutida, se houver."""
    letra = letra_embutida(caminho)
    if not letra:
        return False
    destino = os.path.splitext(caminho)[0] + ".lrc"
    if os.path.isfile(destino):
        return False
    with open(destino, "w", encoding="utf-8") as fh:
        fh.write(letra + "\n")
    return True
