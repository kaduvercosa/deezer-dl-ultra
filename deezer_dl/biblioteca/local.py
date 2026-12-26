"""Manutenção local que não depende da conta.

Retag retroativo cobre FLAC/MP3/M4A/Opus/Ogg (fatia 2) e os modos
locais aceitam ``workers`` reais (``--max-workers``) para leitura de
tags/hash/escrita por arquivo, sempre preservando a ordem.

Scan/stats/duplicates/inspect/artists/cleanup/organize/tags/sync-db/retry
operam só sobre arquivos locais. Link quebrado nunca derruba a varredura:
candidato só entra se apontar para arquivo regular acessível.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

_T = TypeVar("_T")
_R = TypeVar("_R")

EXTENSOES = (".flac", ".m4a", ".mp3", ".ogg", ".opus")
TEMPORARIOS = (".part", ".tmp", ".download", ".crdownload")
_CAMPOS_MULTI = ("ARTIST", "ALBUMARTIST", "COMPOSER", "GENRE")


def _ajustar_multi(valores: list[str], multi: bool) -> list[str]:
    """multi_tags retroativo: ligado separa em tags, desligado junta
    todos numa tag só separados por vírgula. Só ``;`` é separador
    inequívoco ao dividir (vírgula pode morar no nome, ex. Tyler)."""
    partes = list(dict.fromkeys(p.strip() for v in valores for p in str(v).split(";") if p.strip()))
    if not partes:
        return []
    return partes if multi else [", ".join(partes)]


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


def _paralelo(itens: list[_T], funcao: Callable[[_T], _R], workers: int = 1) -> list[_R]:
    """Mapa com workers reais, ordem preservada (1 = sequencial)."""
    limite = max(1, min(int(workers or 1), 16, len(itens) or 1))
    if limite == 1:
        return [funcao(item) for item in itens]
    with ThreadPoolExecutor(max_workers=limite, thread_name_prefix="dzdl-local") as pool:
        return list(pool.map(funcao, itens))


def _limitar(arquivos: list[str], limite: int | None) -> list[str]:
    return arquivos[: max(0, limite)] if limite is not None else arquivos


def stats(raiz: str, *, limite: int | None = None, workers: int = 1) -> dict[str, object]:
    arquivos = _limitar(listar_audio(raiz), limite)
    total = sum(os.path.getsize(c) for c in arquivos)
    resumo = biblioteca_resumo(raiz, workers=workers, limite=limite)
    return {
        "arquivos": len(arquivos),
        "bytes": total,
        "pasta": raiz,
        "formatos": resumo["formatos"],
        "albuns": len(resumo["albuns"]),  # type: ignore[arg-type]
        "artistas": len(resumo["artistas"]),  # type: ignore[arg-type]
        "anos": resumo["anos"],
        "generos": resumo["generos"],
        "explicitas": resumo["explicitas"],
        "sem_letra": len(resumo["sem_letra"]),  # type: ignore[arg-type]
        "sem_capa": len(resumo["sem_capa"]),  # type: ignore[arg-type]
        "sem_id": len(resumo["sem_id"]),  # type: ignore[arg-type]
    }


def duplicatas(
    raiz: str,
    *,
    por_isrc: bool = False,
    workers: int = 1,
    limite: int | None = None,
) -> dict[str, list[str]]:
    """Duplicata por conteúdo (MD5) ou, com ``por_isrc``, pela mesma
    gravação (ISRC normalizado, mesmo em álbuns/formatos diferentes).
    Sem apagar nada; ISRC vazio nunca agrupa."""
    arquivos = _limitar(listar_audio(raiz), limite)
    if por_isrc:

        def chave_isrc(caminho: str) -> tuple[str, str]:
            isrc = _primeira(_tags(caminho), "isrc").upper().replace("-", "").replace(" ", "")
            return (f"isrc:{isrc}" if isrc else "", caminho)

        grupos: dict[str, list[str]] = defaultdict(list)
        for chave, caminho in _paralelo(arquivos, chave_isrc, workers):
            if chave:
                grupos[chave].append(caminho)
        return {chave: sorted(cs) for chave, cs in sorted(grupos.items()) if len(cs) > 1}

    def chave_hash(caminho: str) -> tuple[str, str]:
        h = hashlib.md5()
        with open(caminho, "rb") as fh:
            for bloco in iter(lambda: fh.read(1 << 20), b""):
                h.update(bloco)
        return h.hexdigest(), caminho

    por_hash: dict[str, list[str]] = defaultdict(list)
    for chave, caminho in _paralelo(arquivos, chave_hash, workers):
        por_hash[chave].append(caminho)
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
    # EasyID3 esconde TXXX (DEEZER_ID/ISRC do MP3) e COMM (COMMENT,
    # onde mora o link do álbum) e o EasyMP4 esconde o átomo livre
    # (LYRICS_TTML do M4A): relê sem easy.
    try:
        bruto = File(caminho, easy=False)
        if bruto is not None and bruto.tags:
            comentarios: list[tuple[bool, str]] = []
            for chave in bruto.tags.keys():
                texto_chave = str(chave)
                if texto_chave.upper().startswith("COMM"):
                    quadro = bruto.tags[chave]
                    for valor in getattr(quadro, "text", []):
                        comentarios.append((bool(getattr(quadro, "desc", "")), str(valor)))
                elif texto_chave.upper().startswith("TXXX:"):
                    quadro = bruto.tags[chave]
                    saida[texto_chave[5:].lower()] = [str(v) for v in quadro.text]
                elif texto_chave.startswith("----:"):
                    nome = texto_chave.rsplit(":", 1)[-1].lower()
                    valores = bruto.tags[chave]
                    if not isinstance(valores, list):
                        valores = [valores]
                    saida[nome] = [
                        v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in valores
                    ]
            if comentarios:
                # Gerenciado (sem descrição) primeiro, notas depois.
                comentarios.sort(key=lambda item: item[0])
                saida["comment"] = [texto for _desc, texto in comentarios]
    except Exception:
        pass
    for chave, valores in audio.tags.items():
        nome = str(chave).lower()
        if nome.startswith("txxx:"):
            nome = nome[5:]
        saida[nome] = [str(v) for v in valores]
    # EasyID3 chama TPUB de organization; o programa grava LABEL.
    if "label" not in saida and saida.get("organization"):
        saida["label"] = saida["organization"]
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
        "canais": getattr(info, "channels", None),
        "tamanho_bytes": os.path.getsize(caminho),
        "tem_capa": tem_capa(caminho),
        "tem_letra": bool(letra_embutida(caminho)),
        "total_tags": len(tags),
    }


def artistas(raiz: str, *, workers: int = 1, limite: int | None = None) -> list[tuple[str, int]]:
    """Artistas da biblioteca pelas tags, com contagem de faixas."""
    arquivos = _limitar(listar_audio(raiz), limite)
    nomes = _paralelo(
        arquivos,
        lambda c: _primeira(_tags(c), "albumartist", "artist") or "(sem artista)",
        workers,
    )
    contagem: Counter[str] = Counter(nomes)
    return sorted(contagem.items(), key=lambda item: (-item[1], item[0].lower()))


def limpeza(
    raiz: str, *, apagar: bool = False, idade_horas: float | None = None, limite: int | None = None
) -> dict[str, list[str]]:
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
    if limite is not None:
        temporarios = temporarios[: max(0, limite)]
        vazias = vazias[: max(0, limite)]
    if apagar:
        for caminho in temporarios:
            os.remove(caminho)
        for pasta in vazias:
            if os.path.isdir(pasta) and not os.listdir(pasta):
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


RELACIONADOS_FAIXA = (".lrc", ".ttml")
RELACIONADOS_ALBUM = (
    "cover.jpg",
    "cover.png",
    "folder.jpg",
    "playlist.m3u",
    ".missing.txt",
)


def organizar(
    raiz: str,
    *,
    dry_run: bool = False,
    folder_format: str = "",
    track_format: str = "",
    journal: str = "",
    workers: int = 1,
    limite: int | None = None,
    forcar: bool = False,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Move para ``Artista/Álbum/NN. Título`` pelas tags, sem sobrescrever.

    Relacionados da faixa (``.lrc``/``.ttml``) acompanham; relacionados
    do álbum (capa solta, M3U, sentinela, Tracklist/relatório) vão
    junto quando todos os áudios da pasta de origem saem para o mesmo
    destino; pasta que acaba vazia é removida (desconhecido/lixo de SO
    fica e é avisado). Destinos reservados no planejamento: a
    simulação (diff) prevê as mesmas colisões da execução real. Com
    ``journal``, grava o diário p/ ``desfazer_organizar`` (undo).
    """
    movidos: list[tuple[str, str]] = []
    erros: list[str] = []
    reservados: set[str] = set()
    arquivos_organizar = _limitar(listar_audio(raiz), limite)
    # Leitura de tags/COMMENT em paralelo (workers reais); a reserva
    # de destinos e os movimentos seguem sequenciais, sem colisão.
    from deezer_dl.tags.escrita import ler_comentario as _ler_comentario_cache

    _tags_cache = dict(zip(arquivos_organizar, _paralelo(arquivos_organizar, _tags, workers), strict=True))
    _comentario_cache = dict(
        zip(
            arquivos_organizar,
            _paralelo(arquivos_organizar, _ler_comentario_cache, workers),
            strict=True,
        )
    )
    for caminho in arquivos_organizar:
        tags = _tags_cache.get(caminho, {})
        artista = _nome_seguro(_primeira(tags, "albumartist", "artist"))
        album = _nome_seguro(_primeira(tags, "album"))
        titulo = _nome_seguro(_primeira(tags, "title"))
        if not (artista and album and titulo):
            erros.append(f"{caminho}: tags insuficientes (artista/álbum/título)")
            continue
        numero = _primeira(tags, "tracknumber").split("/")[0].strip()
        numero_fmt = f"{int(numero):02d}" if numero.isdigit() else numero
        ano = _primeira(tags, "date", "year")[:4]
        # Mesma etiqueta do download (downloader.planejar_album):
        # prévia ganha [MP3 prévia] e Hi-Res provado no COMMENT
        # ganha a etiqueta real ([FLAC 24/192]); resto completo
        # fica sem etiqueta e o [] do formato sai (review devin).
        # COMMENT vem do cache lido em paralelo (fatia 2).
        from deezer_dl.downloads.qualidade import etiqueta_pasta_de_rotulo, posto_qualidade
        from deezer_dl.tags.escrita import qualidade_do_comentario

        qualidade = qualidade_do_comentario(_comentario_cache.get(caminho, ""))
        if "prévia" in qualidade.lower():
            etiqueta = "MP3 prévia"
        elif posto_qualidade(qualidade) == 3:
            etiqueta = etiqueta_pasta_de_rotulo(qualidade)
        else:
            etiqueta = ""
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
            "quality_tag": etiqueta,
            "quality": etiqueta,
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
        # Igual a downloader.pasta_album: marcador vazio não fica
        # (``({year})`` sem ano virava ``Álbum ()`` na pasta).
        pasta_rel = " ".join(re.sub(r"\(\s*\)|\[\s*\]", "", pasta_rel).split()).strip(" -")
        nome = " ".join(re.sub(r"\(\s*\)|\[\s*\]", "", nome).split()).strip(" -")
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
        pares = [(caminho, destino)]
        for extensao_rel in RELACIONADOS_FAIXA:
            rel_origem = os.path.splitext(caminho)[0] + extensao_rel
            if os.path.isfile(rel_origem):
                pares.append((rel_origem, os.path.splitext(destino)[0] + extensao_rel))
        # Destino reservado por outra faixa do MESMO lote nunca é
        # sobrescrito, nem com --force (apagaria a faixa recém-movida).
        colisao_lote = next((d for _o, d in pares if os.path.abspath(d) in reservados), "")
        if colisao_lote:
            erros.append(f"{caminho}: destino já usado no lote: {colisao_lote}")
            continue
        colisao = next((d for _o, d in pares if os.path.exists(d)), "")
        if colisao and not forcar:
            erros.append(f"{caminho}: destino já existe: {colisao}")
            continue
        if colisao and forcar and not dry_run:
            # --force sobrescreve o destino pré-existente (pedido explícito).
            for _origem_par, destino_par in pares:
                if os.path.isfile(destino_par):
                    os.remove(destino_par)
        for origem, alvo in pares:
            reservados.add(os.path.abspath(alvo))
            movidos.append((origem, alvo))
            if not dry_run:
                _mover(origem, alvo)
    # Relacionados do álbum: só quando nenhum áudio fica na pasta de
    # origem e todos foram para a mesma pasta de destino.
    audios_movidos = [(o, d) for o, d in movidos if o.lower().endswith(EXTENSOES)]
    origens: dict[str, set[str]] = defaultdict(set)
    for origem, destino in audios_movidos:
        origens[os.path.dirname(origem)].add(os.path.dirname(destino))
    for pasta_origem, destinos in sorted(origens.items()):
        if len(destinos) != 1:
            continue
        pasta_destino = next(iter(destinos))
        if os.path.abspath(pasta_origem) == os.path.abspath(pasta_destino):
            continue
        movidas = {os.path.abspath(o) for o, _d in audios_movidos} if dry_run else set()
        restantes = [c for c in listar_audio(pasta_origem) if os.path.abspath(c) not in movidas]
        if restantes:
            continue
        try:
            nomes = sorted(os.listdir(pasta_origem))
        except OSError:
            nomes = []
        for nome in nomes:
            if (
                nome in RELACIONADOS_ALBUM
                or nome.endswith((" - Tracklist.txt", ".report.json"))
                or nome == "report.html"
            ):
                origem_rel = os.path.join(pasta_origem, nome)
                destino_rel = os.path.join(pasta_destino, nome)
                if os.path.isfile(origem_rel) and not os.path.exists(destino_rel):
                    if os.path.abspath(destino_rel) in reservados:
                        continue
                    reservados.add(os.path.abspath(destino_rel))
                    movidos.append((origem_rel, destino_rel))
                    if not dry_run:
                        _mover(origem_rel, destino_rel)
    # M3U acompanha o mapa de movimentos: entrada que apontava p/
    # faixa movida é reescrita em relação à pasta final do M3U
    # (movido junto ou deixado na origem quando os álbuns se
    # dividem), senão a playlist quebra (review devin). O conteúdo
    # original vai ao diário p/ o undo restaurar os caminhos.
    m3u_original: dict[str, dict[str, str]] = {}
    if not dry_run and audios_movidos:
        mapa = {os.path.abspath(o): d for o, d in audios_movidos}
        candidatos_m3u: dict[str, str] = {}  # caminho final -> pasta original
        for origem_m3u, destino_m3u in movidos:
            if origem_m3u.lower().endswith(".m3u"):
                candidatos_m3u[destino_m3u] = os.path.dirname(origem_m3u)
        for pasta_origem in origens:
            try:
                for nome in sorted(os.listdir(pasta_origem)):
                    if nome.lower().endswith(".m3u"):
                        candidatos_m3u.setdefault(os.path.join(pasta_origem, nome), pasta_origem)
            except OSError:
                continue
        for caminho_m3u, pasta_original in sorted(candidatos_m3u.items()):
            if not os.path.isfile(caminho_m3u):
                continue
            try:
                with open(caminho_m3u, "rb") as fh:
                    bytes_original = fh.read()
            except OSError:
                continue
            # Codificação legada (Windows-1252) sem perdas: lê e
            # regrava na mesma; bytes originais vão ao diário.
            try:
                conteudo = bytes_original.decode("utf-8")
                codificacao = "utf-8"
            except UnicodeDecodeError:
                conteudo = bytes_original.decode("cp1252")
                codificacao = "cp1252"
            linhas: list[str] = []
            mudou_m3u = False
            for linha in conteudo.splitlines():
                entrada = linha.strip()
                if entrada and not entrada.startswith("#"):
                    alvo = entrada if os.path.isabs(entrada) else os.path.join(pasta_original, entrada)
                    destino_audio = mapa.get(os.path.abspath(alvo))
                    if destino_audio:
                        # Barra normal sempre: M3U portável entre
                        # sistemas (Windows aceita, Linux/iOS também).
                        nova = os.path.relpath(destino_audio, os.path.dirname(caminho_m3u)).replace(
                            os.sep, "/"
                        )
                        if nova != entrada:
                            linha = nova
                            mudou_m3u = True
                linhas.append(linha)
            if mudou_m3u:
                original = os.path.join(pasta_original, os.path.basename(caminho_m3u))
                novo_conteudo = ("\n".join(linhas) + "\n").encode(codificacao)
                m3u_original[original] = {
                    "conteudo_b64": base64.b64encode(bytes_original).decode("ascii"),
                    "sha256_gravado": hashlib.sha256(novo_conteudo).hexdigest(),
                }
                try:
                    with open(caminho_m3u, "wb") as fh:
                        fh.write(novo_conteudo)
                except OSError as exc:
                    erros.append(f"{caminho_m3u}: não deu para atualizar o M3U: {exc}")
    if not dry_run:
        # Pasta que acabou vazia sai; com desconhecido/lixo de SO fica
        # e avisa (nunca apagar o que não conhecemos).
        for pasta_origem in sorted(origens, key=len, reverse=True):
            atual = pasta_origem
            while os.path.abspath(atual) != os.path.abspath(raiz) and os.path.isdir(atual):
                try:
                    sobras = [
                        n for n in os.listdir(atual) if n not in (".DS_Store", "Thumbs.db", "desktop.ini")
                    ]
                    if sobras:
                        erros.append(f"{atual}: pasta não removida (restou: {', '.join(sorted(sobras)[:5])})")
                        break
                    for lixo in os.listdir(atual):
                        os.remove(os.path.join(atual, lixo))
                    os.rmdir(atual)
                except OSError:
                    break
                atual = os.path.dirname(atual)
        if journal and movidos:
            os.makedirs(os.path.dirname(os.path.abspath(journal)), exist_ok=True)
            registro: dict[str, object] = {"raiz": os.path.abspath(raiz), "movidos": movidos}
            if m3u_original:
                registro["m3u_original"] = m3u_original
            with open(journal, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return movidos, erros


def desfazer_organizar(
    journal: str, *, dry_run: bool = False, raiz: str = ""
) -> tuple[list[tuple[str, str]], list[str]]:
    """Undo do organize pelo diário: devolve cada arquivo, sem sobrescrever."""
    movidos: list[tuple[str, str]] = []
    erros: list[str] = []
    if not os.path.isfile(journal):
        return movidos, [f"diário não encontrado: {journal}"]
    lotes: list[tuple[list[tuple[str, str]], dict[str, object]]] = []
    with open(journal, encoding="utf-8") as fh:
        for linha in fh:
            try:
                dados = json.loads(linha)
            except ValueError:
                continue
            if raiz and dados.get("raiz") and os.path.abspath(str(dados["raiz"])) != os.path.abspath(raiz):
                continue  # lote de outra biblioteca: undo não mexe
            m3u = dados.get("m3u_original") or {}
            lotes.append(
                (
                    [(str(o), str(d)) for o, d in dados.get("movidos", [])],
                    {str(k): v for k, v in m3u.items()} if isinstance(m3u, dict) else {},
                )
            )
    for lote, m3u_original in reversed(lotes):
        devolvidos: set[str] = set()
        for origem, destino in reversed(lote):
            if not os.path.isfile(destino):
                erros.append(f"{destino}: não está mais lá (undo pulado)")
                continue
            if os.path.exists(origem):
                erros.append(f"{origem}: já existe algo no destino do undo (nada sobrescrito)")
                continue
            movidos.append((destino, origem))
            devolvidos.add(os.path.abspath(origem))
            if not dry_run:
                _mover(destino, origem)
        # Conteúdo original do M3U volta junto, mas nunca por cima
        # de edição posterior nem de arquivo que o undo não devolveu
        # (review devin): hash do gravado confere a identidade.
        if not dry_run:
            movidos_lote = {os.path.abspath(o) for o, _d in lote}
            for caminho_m3u, registro in m3u_original.items():
                if os.path.abspath(caminho_m3u) in movidos_lote and (
                    os.path.abspath(caminho_m3u) not in devolvidos
                ):
                    erros.append(f"{caminho_m3u}: M3U não devolvido, conteúdo preservado")
                    continue
                if not os.path.isfile(caminho_m3u):
                    continue
                if isinstance(registro, dict):
                    try:
                        bytes_original = base64.b64decode(str(registro.get("conteudo_b64") or ""))
                    except ValueError:
                        continue
                    esperado = str(registro.get("sha256_gravado") or "")
                else:  # diário antigo: texto puro, sem hash
                    bytes_original = str(registro).encode("utf-8")
                    esperado = ""
                try:
                    with open(caminho_m3u, "rb") as fh:
                        atual = fh.read()
                    if esperado and hashlib.sha256(atual).hexdigest() != esperado:
                        erros.append(f"{caminho_m3u}: M3U editado depois do organize, conteúdo preservado")
                        continue
                    with open(caminho_m3u, "wb") as fh:
                        fh.write(bytes_original)
                except OSError as exc:
                    erros.append(f"{caminho_m3u}: não deu para restaurar o M3U: {exc}")
    return movidos, erros


def _audio_vorbis(caminho: str):
    """Objeto mutagen de FLAC/Opus/Ogg (comentários Vorbis)."""
    minusculo = caminho.lower()
    if minusculo.endswith(".flac"):
        from mutagen.flac import FLAC

        return FLAC(caminho)
    if minusculo.endswith(".opus"):
        from mutagen.oggopus import OggOpus

        return OggOpus(caminho)
    from mutagen.oggvorbis import OggVorbis

    return OggVorbis(caminho)


def _resumo_valores(valores: list[str]) -> str:
    texto = "; ".join(valores) if valores else "(vazio)"
    return texto if len(texto) <= 60 else texto[:57] + "…"


def _normalizar_arquivo(
    caminho: str,
    *,
    dry_run: bool = False,
    multi: bool = False,
    genero_lista: list[str] | None = None,
    numero_continuo: int | None = None,
    total_continuo: int | None = None,
    diffs: list[str] | None = None,
) -> bool:
    """Retag retroativo de um arquivo (FLAC/MP3/M4A/Opus/Ogg).

    Multi-tags, valores vazios fora, gênero do álbum (votado no
    grupo), COMMENT na ordem canônica (só o gerenciado) e, com
    ``numero_continuo``, numeração contínua entre discos. Nunca
    apaga valor existente com vazio; sem diff não regrava.
    """
    from deezer_dl.tags.escrita import comentarios_sem_duplicata, deduplicar_comentario

    genero_lista = genero_lista or []
    genero_album = ", ".join(genero_lista)
    valores_genero = genero_lista if multi else ([genero_album] if genero_album else [])
    minusculo = caminho.lower()
    mudou = False
    if minusculo.endswith((".flac", ".opus", ".ogg")):
        audio = _audio_vorbis(caminho)
        for chave in list(audio.keys()):
            valores = [str(v) for v in audio[chave]]
            limpos = [v.strip() for v in valores if v and v.strip()]
            if chave.upper() in _CAMPOS_MULTI:
                limpos = _ajustar_multi(limpos, multi)
            if chave.upper() in ("COMMENT", "DESCRIPTION") and limpos:
                # Canônico + deduplicado; nota 08 distinta fica.
                limpos = comentarios_sem_duplicata(limpos, deduplicar_comentario(limpos[0]))
            if limpos != valores:
                mudou = True
                if diffs is not None:
                    rotulo = (
                        "COMMENT (ordem canônica)"
                        if chave.upper() in ("COMMENT", "DESCRIPTION")
                        else chave.upper()
                    )
                    diffs.append(f"{rotulo}: {_resumo_valores(valores)} -> {_resumo_valores(limpos)}")
                if limpos:
                    audio[chave] = limpos
                else:
                    del audio[chave]
        if valores_genero and [str(v) for v in audio.get("GENRE", [])] != valores_genero:
            if diffs is not None:
                diffs.append(
                    f"GENRE: {_resumo_valores([str(v) for v in audio.get('GENRE', [])])} -> {_resumo_valores(valores_genero)}"
                )
            audio["GENRE"] = valores_genero
            mudou = True
        if numero_continuo:
            texto = f"{numero_continuo}/{total_continuo}" if total_continuo else str(numero_continuo)
            if [str(v) for v in audio.get("TRACKNUMBER", [])] != [texto]:
                if diffs is not None:
                    diffs.append(
                        f"TRACKNUMBER: {_resumo_valores([str(v) for v in audio.get('TRACKNUMBER', [])])} -> {texto}"
                    )
                audio["TRACKNUMBER"] = [texto]
                mudou = True
        if mudou and not dry_run:
            audio.save()
        return mudou
    if minusculo.endswith(".mp3"):
        from mutagen.id3 import TCOM, TCON, TPE1, TPE2, TRCK
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        if audio_mp3.tags is None:
            return False
        quadros_comm = [q for q in audio_mp3.tags.getall("COMM") if q.text]
        quadros_comm.sort(key=lambda q: bool(getattr(q, "desc", "")))
        if quadros_comm:
            gerenciado = quadros_comm[0]
            canonico = deduplicar_comentario(str(gerenciado.text[0]))
            extras = [
                str(v) for v in gerenciado.text[1:] if str(v) not in (str(gerenciado.text[0]), canonico)
            ]
            if canonico != str(gerenciado.text[0]) or extras != [str(v) for v in gerenciado.text[1:]]:
                if diffs is not None:
                    diffs.append("COMMENT: ordem canônica/deduplicado")
                gerenciado.text = [canonico, *extras]
                mudou = True
            for quadro in quadros_comm[1:]:
                texto_quadro = str(quadro.text[0])
                if texto_quadro == canonico or deduplicar_comentario(texto_quadro) == canonico:
                    extras_distintos = [
                        str(v)
                        for v in quadro.text[1:]
                        if str(v) not in (texto_quadro, canonico)
                        and str(v) not in [str(x) for x in gerenciado.text]
                    ]
                    if extras_distintos:
                        gerenciado.text = [
                            *[str(v) for v in gerenciado.text],
                            *extras_distintos,
                        ]
                    del audio_mp3.tags[quadro.HashKey]
                    if diffs is not None and not any("COMMENT" in d for d in diffs):
                        diffs.append("COMMENT: duplicado removido (notas 08 mantidas)")
                    mudou = True
        for quadro_id, classe in (("TPE1", TPE1), ("TPE2", TPE2), ("TCOM", TCOM), ("TCON", TCON)):
            atual_quadro = audio_mp3.tags.get(quadro_id)
            if atual_quadro is None:
                if quadro_id == "TCON" and valores_genero:
                    if diffs is not None:
                        diffs.append(f"GENRE: (vazio) -> {_resumo_valores(valores_genero)}")
                    audio_mp3.tags.add(TCON(encoding=3, text=valores_genero))
                    mudou = True
                continue
            valores = _ajustar_multi([str(v) for v in atual_quadro.text], multi)
            if quadro_id == "TCON" and valores_genero:
                valores = valores_genero
            if valores and list(atual_quadro.text) != valores:
                if diffs is not None:
                    nome_campo = {
                        "TPE1": "ARTIST",
                        "TPE2": "ALBUMARTIST",
                        "TCOM": "COMPOSER",
                        "TCON": "GENRE",
                    }[quadro_id]
                    diffs.append(
                        f"{nome_campo}: {_resumo_valores([str(v) for v in atual_quadro.text])} -> {_resumo_valores(valores)}"
                    )
                audio_mp3.tags.delall(quadro_id)
                audio_mp3.tags.add(classe(encoding=3, text=valores))
                mudou = True
        if numero_continuo:
            texto = f"{numero_continuo}/{total_continuo}" if total_continuo else str(numero_continuo)
            if str(audio_mp3.tags.get("TRCK", "")) != texto:
                audio_mp3.tags.delall("TRCK")
                audio_mp3.tags.add(TRCK(encoding=3, text=texto))
                mudou = True
        if mudou and not dry_run:
            audio_mp3.save()
        return mudou
    if minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4

        audio_mp4 = MP4(caminho)
        if audio_mp4.tags is None:
            return False
        tags_mp4 = audio_mp4.tags
        for atomo in ("\xa9ART", "aART", "\xa9wrt", "\xa9gen"):
            valores = [str(v) for v in tags_mp4.get(atomo, [])]
            if not valores:
                if atomo == "\xa9gen" and valores_genero:
                    if diffs is not None:
                        diffs.append(f"GENRE: (vazio) -> {_resumo_valores(valores_genero)}")
                    tags_mp4[atomo] = valores_genero
                    mudou = True
                continue
            limpos = _ajustar_multi([v.strip() for v in valores if v.strip()], multi)
            if atomo == "\xa9gen" and valores_genero:
                limpos = valores_genero
            if limpos and limpos != valores:
                if diffs is not None:
                    nome_campo = {
                        "\xa9ART": "ARTIST",
                        "aART": "ALBUMARTIST",
                        "\xa9wrt": "COMPOSER",
                        "\xa9gen": "GENRE",
                    }[atomo]
                    diffs.append(f"{nome_campo}: {_resumo_valores(valores)} -> {_resumo_valores(limpos)}")
                tags_mp4[atomo] = limpos
                mudou = True
        comentarios = [str(v) for v in tags_mp4.get("\xa9cmt", [])]
        if comentarios:
            limpos = comentarios_sem_duplicata(comentarios, deduplicar_comentario(comentarios[0]))
            if limpos != comentarios:
                if diffs is not None:
                    diffs.append("COMMENT: ordem canônica/deduplicado")
                tags_mp4["\xa9cmt"] = limpos
                mudou = True
        if numero_continuo:
            par = [(numero_continuo, total_continuo or 0)]
            if list(tags_mp4.get("trkn", [])) != par:
                tags_mp4["trkn"] = par
                mudou = True
        if mudou and not dry_run:
            audio_mp4.save()
        return mudou
    return False


def normalizar_tags(
    raiz: str,
    *,
    dry_run: bool = False,
    multi: bool = False,
    limite: int | None = None,
    workers: int = 1,
) -> tuple[int, list[str]]:
    """Retag local (FLAC/MP3/M4A/Opus/Ogg): multi-tags e vazios fora.

    Nunca apaga valor existente com vazio: só remove chave cujo valor já
    está vazio e só divide campo quando multi-tags está ligado.
    """
    candidatos = _limitar(listar_audio(raiz), limite)

    def um(caminho: str) -> tuple[bool, str]:
        try:
            return _normalizar_arquivo(caminho, dry_run=dry_run, multi=multi), ""
        except Exception as exc:  # arquivo ilegível não derruba o lote
            return False, f"{caminho}: {exc}"

    resultados = _paralelo(candidatos, um, workers)
    return sum(1 for mudou, _e in resultados if mudou), [e for _m, e in resultados if e]


def indice_local(raiz: str, *, workers: int = 1, limite: int | None = None) -> list[dict[str, object]]:
    """Índice da biblioteca para o sync-db (caminho, tamanho e tags)."""
    arquivos = _limitar(listar_audio(raiz), limite)

    def entrada(caminho: str) -> dict[str, object]:
        tags = _tags(caminho)
        return {
            "caminho": caminho,
            "bytes": os.path.getsize(caminho),
            "artista": _primeira(tags, "albumartist", "artist"),
            "titulo": _primeira(tags, "title"),
            "album": _primeira(tags, "album"),
            "isrc": _primeira(tags, "isrc"),
            "id": _primeira(tags, "deezer_id"),
        }

    return _paralelo(arquivos, entrada, workers)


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


_PASTA_DISCO = re.compile(r"^(?:cd|disc|disco|disk|vol(?:ume)?)\s*[-_. ]?\d+$", re.IGNORECASE)


def _identificadores_edicao(tags: dict[str, list[str]]) -> tuple[str, str]:
    """(UPC, id do link do álbum), cada um vazio se ausente."""
    upc = re.sub(r"[^0-9A-Za-z]", "", _primeira(tags, "upc")).upper()
    comentario = _primeira(tags, "comment", "description")
    achado = re.search(r"deezer\.com/(?:[a-z]{2}/)?album/(\d+)", comentario)
    return upc, (achado.group(1) if achado else "")


def _identificador_edicao(tags: dict[str, list[str]]) -> tuple[str, str] | None:
    """UPC da tag ou link do álbum no COMMENT, se a faixa tiver um."""
    upc, album_id = _identificadores_edicao(tags)
    if upc:
        return ("upc", upc)
    if album_id:
        return ("album", album_id)
    return None


def _pasta_edicao(caminho: str) -> str:
    """Pasta do lançamento; subpasta de disco pertence à pasta-mãe."""
    pasta = os.path.dirname(os.path.abspath(caminho))
    if _PASTA_DISCO.match(os.path.basename(pasta)):
        pasta = os.path.dirname(pasta)
    return os.path.normcase(pasta)


def _chave_edicao(caminho: str, tags: dict[str, list[str]], rotulo: str) -> tuple[str, ...]:
    """Identidade da edição p/ gênero/numeração do retag agrupado.

    Artista+título é só o rótulo do relatório: duas edições do mesmo
    álbum (pastas diferentes) não compartilham posição/total nem
    voto de gênero (review devin PR #7). Identidade, nesta ordem:
    UPC da tag, link do álbum no COMMENT (``deezer.com/album/<id>``)
    e, sem identificador, a pasta do lançamento -- subpasta de disco
    (``CD 01``/``Disco 2``) pertence à pasta-mãe. O rótulo entra na
    chave p/ identificador reutilizado em outro álbum não fundir.
    """
    identificador = _identificador_edicao(tags)
    if identificador:
        return (rotulo, *identificador)
    return (rotulo, "pasta", _pasta_edicao(caminho))


def retag_agrupado(
    raiz: str,
    *,
    dry_run: bool = False,
    multi: bool = False,
    limite: int | None = None,
    workers: int = 1,
    continuo: bool = False,
    arquivos: list[str] | None = None,
    omitir: tuple[str, ...] = (),
    ao_processar: object = None,
    catalogo: list[str] | None = None,
    detalhes: dict[str, list[tuple[str, list[str]]]] | None = None,
    arquivos_sem_voto: set[str] | None = None,
) -> tuple[int, list[str], dict[str, int]]:
    """Retag retroativo agrupado por álbum (mesmo desenho dos irmãos).

    - Exibição/relatório agrupados por ``Artista — Álbum``;
    - gênero unifica o álbum: o gênero não-vazio mais comum do grupo
      substitui os divergentes (respeitando ``multi``);
    - COMMENT força a ordem canônica das 8 categorias mesmo quando
      só reordena, notas do usuário preservadas na categoria 08;
    - ``continuo`` renumera as faixas do álbum em sequência única
      entre discos (``--continuous-track-numbers``), por edição
      (UPC/link do álbum/pasta), nunca misturando edições homônimas;
    - ``limite`` corta só as gravações: posição/total e voto de
      gênero calculam sobre o álbum inteiro, senão ``--limit 3``
      gravava ``1/3`` num álbum de dez (review devin PR #7);
    - FLAC/MP3/M4A/Opus/Ogg, escrita por arquivo com ``workers``
      reais; nunca apaga valor com vazio; segunda passada sem
      mudança não regrava (diff real);
    - ``arquivos`` são os candidatos à gravação (resume/incremental
      já filtrado) e ``catalogo`` o universo completo do cálculo:
      grupo, voto de gênero e numeração contínua saem do catálogo,
      nunca só dos candidatos -- senão o incremental renumerava a
      única faixa alterada de um álbum de dez para ``1/1`` (review
      devin PR #8). Sem ``catalogo``, ele é ``arquivos`` (ou a
      varredura da raiz); candidato fora do catálogo entra no
      universo para não ficar sem grupo.
    - ``omitir`` são os toggles ``no_*_tag`` (não grava o gênero
      votado e remove a tag existente) e ``ao_processar`` avisa
      cada arquivo assim que ele conclui, dentro do worker
      (``erro=True`` no que falhou; sucesso em dry-run não avisa,
      progresso não grava) -- checkpoint por arquivo, interrupção
      no meio do lote não perde os já gravados (review devin PR #8).
    Devolve ``(alterados, erros, {grupo: alterados})``.
    """
    if catalogo is None:
        catalogo = list(arquivos) if arquivos is not None else listar_audio(raiz)
    if arquivos is None:
        arquivos = list(catalogo)
    universo = list(dict.fromkeys([*catalogo, *arquivos]))
    selecionados = set(_limitar(arquivos, limite))
    tags_lidas = _paralelo(universo, _tags, workers)
    tags_por_arquivo = dict(zip(universo, tags_lidas, strict=True))
    # Identificador parcial (UPC só em parte das faixas) não parte a
    # edição: quem não tem herda o único identificador da sua pasta
    # de lançamento, quando ele é inequívoco.
    identificadores_pasta: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    dados_arquivo: dict[str, tuple[str, bool]] = {}
    for caminho in universo:
        tags = tags_por_arquivo[caminho]
        artista = _primeira(tags, "albumartist", "artist")
        album = _primeira(tags, "album")
        rotulo = f"{artista or '(sem artista)'} — {album or '(sem álbum)'}"
        dados_arquivo[caminho] = (rotulo, bool(artista and album))
        identificador = _identificador_edicao(tags)
        if identificador:
            identificadores_pasta[(rotulo, _pasta_edicao(caminho))].add(identificador)
    # Reconcilia UPC x link: retag parcial grava UPC só em parte
    # do álbum; quem só tem o link herda o UPC inequívoco dele,
    # senão a numeração contínua parte a edição em 1/1 + 1/1.
    upcs_por_link: dict[tuple[str, str], set[str]] = defaultdict(set)
    for caminho in universo:
        rotulo_link, _tem = dados_arquivo[caminho]
        upc_link, album_link = _identificadores_edicao(tags_por_arquivo[caminho])
        if upc_link and album_link:
            upcs_por_link[(rotulo_link, album_link)].add(upc_link)
    grupos: dict[tuple[str, ...], list[str]] = defaultdict(list)
    identidade_album: dict[tuple[str, ...], bool] = {}
    for caminho in universo:
        rotulo, tem_identidade = dados_arquivo[caminho]
        upc_c, album_c = _identificadores_edicao(tags_por_arquivo[caminho])
        grupo: tuple[str, ...]
        if upc_c:
            grupo = (rotulo, "upc", upc_c)
        elif album_c and len(upcs_por_link.get((rotulo, album_c), set())) == 1:
            grupo = (rotulo, "upc", next(iter(upcs_por_link[(rotulo, album_c)])))
        elif _identificador_edicao(tags_por_arquivo[caminho]):
            grupo = _chave_edicao(caminho, tags_por_arquivo[caminho], rotulo)
        else:
            herdados = identificadores_pasta.get((rotulo, _pasta_edicao(caminho)), set())
            grupo = (
                (rotulo, *next(iter(herdados)))
                if len(herdados) == 1
                else (rotulo, "pasta", _pasta_edicao(caminho))
            )
        grupos[grupo].append(caminho)
        identidade_album[grupo] = tem_identidade

    tarefas: list[tuple[str, str, list[str], int | None, int | None]] = []
    for grupo, caminhos in sorted(grupos.items()):
        rotulo = grupo[0]

        def _generos(caminho: str) -> tuple[str, ...]:
            valores = tags_por_arquivo[caminho].get("genre", [])
            partes = [p.strip() for v in valores for p in str(v).split(";") if p.strip()]
            return tuple(dict.fromkeys(partes))

        votos = (
            Counter(_generos(c) for c in caminhos if _generos(c))
            if identidade_album.get(grupo)
            else Counter()
        )
        genero_lista = list(votos.most_common(1)[0][0]) if votos and "no_genre_tag" not in omitir else []

        def _ordem(caminho: str) -> tuple[int, int, str]:
            tags = tags_por_arquivo[caminho]
            disco = _primeira(tags, "discnumber").split("/")[0].strip()
            numero = _primeira(tags, "tracknumber").split("/")[0].strip()
            return (
                int(disco) if disco.isdigit() else 1,
                int(numero) if numero.isdigit() else 0,
                caminho,
            )

        ordenados = sorted(caminhos, key=_ordem)
        for posicao, caminho in enumerate(ordenados, 1):
            if caminho not in selecionados:
                continue  # limite é de gravação; o cálculo já é do todo
            tarefas.append(
                (
                    rotulo,
                    caminho,
                    # Quem o catálogo vai retagar não recebe voto
                    # local de gênero: brigava e oscilava por run.
                    [] if arquivos_sem_voto and caminho in arquivos_sem_voto else genero_lista,
                    posicao if continuo and identidade_album.get(grupo) else None,
                    len(ordenados) if continuo and identidade_album.get(grupo) else None,
                )
            )

    def executar(
        tarefa: tuple[str, str, list[str], int | None, int | None],
    ) -> tuple[str, str, bool, str, list[str]]:
        grupo, caminho, genero_lista, numero, total = tarefa
        diffs: list[str] = []
        try:
            mudou = _normalizar_arquivo(
                caminho,
                dry_run=dry_run,
                multi=multi,
                genero_lista=genero_lista,
                numero_continuo=numero,
                total_continuo=total,
                diffs=diffs,
            )
            if omitir:
                from deezer_dl.tags import escrita as _escrita

                removidas = list(_escrita.chaves_removidas(omitir))
                removidas_real = _escrita.gravar_valores(caminho, {}, dry_run=dry_run, removidas=removidas)
                if removidas_real:
                    mudou = True
                    diffs.extend(f"{chave}: removida (toggle)" for chave in removidas_real)
        except Exception as exc:  # arquivo ilegível não derruba o lote
            if ao_processar is not None:
                ao_processar(caminho, True)  # type: ignore[operator]
            return grupo, caminho, False, f"{caminho}: {exc}", diffs
        # Checkpoint já, sem esperar o lote inteiro recolher
        # (review devin PR #8): queda/interrupção depois daqui não
        # faz o --resume reprocessar este arquivo.
        if ao_processar is not None and not dry_run:
            ao_processar(caminho, False)  # type: ignore[operator]
        return grupo, caminho, mudou, "", diffs

    resultados = _paralelo(tarefas, executar, workers)
    alterados = 0
    erros: list[str] = []
    por_grupo: dict[str, int] = {}
    for rotulo_resultado, caminho_resultado, mudou, erro, diffs in resultados:
        if erro:
            erros.append(erro)
        if mudou:
            alterados += 1
            por_grupo[rotulo_resultado] = por_grupo.get(rotulo_resultado, 0) + 1
            if detalhes is not None:
                relativo = (
                    os.path.relpath(caminho_resultado, raiz) if os.path.isdir(raiz) else caminho_resultado
                )
                detalhes.setdefault(rotulo_resultado, []).append((relativo, diffs))
    return alterados, erros, por_grupo


def nomes_sugeridos(raiz: str, *, limite: int | None = None, workers: int = 1) -> list[tuple[str, str]]:
    """``--suggest-names``: nome sugerido pelas tags, sem renomear."""
    arquivos = _limitar(listar_audio(raiz), limite)

    def sugestao(caminho: str) -> tuple[str, str] | None:
        tags = _tags(caminho)
        titulo = _nome_seguro(_primeira(tags, "title"))
        if not titulo:
            return None
        numero = _primeira(tags, "tracknumber").split("/")[0].strip()
        prefixo = f"{int(numero):02d}. " if numero.isdigit() else ""
        sugerido = prefixo + titulo + os.path.splitext(caminho)[1].lower()
        return (caminho, sugerido) if sugerido != os.path.basename(caminho) else None

    return [item for item in _paralelo(arquivos, sugestao, workers) if item is not None]


def embutir_capa(caminho: str, capa: bytes, *, dry_run: bool = False, forcar: bool = False) -> bool:
    """Embute capa retroativa preservando as tags (todos os formatos).

    Sem ``forcar``, arquivo que já tem capa fica intacto.
    """
    if not capa:
        return False
    minusculo = caminho.lower()
    mime = "image/png" if capa.startswith(b"\x89PNG") else "image/jpeg"
    if minusculo.endswith(".flac"):
        from mutagen.flac import FLAC, Picture

        audio = FLAC(caminho)
        if audio.pictures and not forcar:
            return False
        foto = Picture()
        foto.type = 3
        foto.mime = mime
        foto.data = capa
        audio.clear_pictures()
        audio.add_picture(foto)
        if not dry_run:
            audio.save()
        return True
    if minusculo.endswith((".opus", ".ogg")):
        import struct

        audio = _audio_vorbis(caminho)
        if audio.get("METADATA_BLOCK_PICTURE") and not forcar:
            return False
        mime_bytes = mime.encode("ascii")
        bloco = struct.pack(">I", 3)
        bloco += struct.pack(">I", len(mime_bytes)) + mime_bytes
        bloco += struct.pack(">I", 0)
        bloco += struct.pack(">IIII", 0, 0, 0, 0)
        bloco += struct.pack(">I", len(capa)) + capa
        audio["METADATA_BLOCK_PICTURE"] = [base64.b64encode(bloco).decode("ascii")]
        if not dry_run:
            audio.save()
        return True
    if minusculo.endswith(".mp3"):
        from mutagen.id3 import APIC
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        if audio_mp3.tags is None:
            audio_mp3.add_tags()
        assert audio_mp3.tags is not None
        if audio_mp3.tags.getall("APIC") and not forcar:
            return False
        audio_mp3.tags.delall("APIC")
        audio_mp3.tags.add(APIC(encoding=3, mime=mime, type=3, desc="", data=capa))
        if not dry_run:
            audio_mp3.save()
        return True
    if minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4, MP4Cover

        audio_mp4 = MP4(caminho)
        if audio_mp4.tags is None:
            audio_mp4.add_tags()
        assert audio_mp4.tags is not None
        if audio_mp4.tags.get("covr") and not forcar:
            return False
        formato = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        audio_mp4.tags["covr"] = [MP4Cover(capa, imageformat=formato)]
        if not dry_run:
            audio_mp4.save()
        return True
    return False


def tem_capa(caminho: str) -> bool:
    """Já tem capa embutida? (p/ ``tags --covers-only`` não refazer)"""
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            return bool(FLAC(caminho).pictures)
        if minusculo.endswith((".opus", ".ogg")):
            return bool(_audio_vorbis(caminho).get("METADATA_BLOCK_PICTURE"))
        if minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio_mp3 = MP3(caminho)
            return bool(audio_mp3.tags and audio_mp3.tags.getall("APIC"))
        if minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio_mp4 = MP4(caminho)
            return bool(audio_mp4.tags and audio_mp4.tags.get("covr"))
    except Exception:
        return False
    return False


def comparar_catalogo(
    raiz: str,
    catalogo: list[dict[str, object]] | None,
    *,
    workers: int = 1,
    limite: int | None = None,
) -> dict[str, object]:
    """Scan disco x catálogo local (``sync-db``): novos, sumidos, sem ID.

    Identidade por caminho normalizado (relativo e absoluto do mesmo
    arquivo casam); ``sem_id``/``sem_isrc`` apontam o que o
    retroativo não consegue casar com o catálogo do Deezer. Sumido é
    só entrada do catálogo dentro da raiz examinada e fora do disco:
    com ``limite`` ou varrendo subpasta, arquivo presente fora do
    recorte não é acusado (review devin PR #7).
    """
    entradas = indice_local(raiz, workers=workers, limite=limite)
    caminhos_disco = {str(e["caminho"]) for e in entradas}
    caminhos_catalogo = {str(e.get("caminho") or "") for e in catalogo or [] if e.get("caminho")}

    def _normal(caminho: str) -> str:
        return os.path.normcase(os.path.realpath(os.path.expanduser(caminho)))

    catalogo_normal = {_normal(c) for c in caminhos_catalogo}
    novos = sorted(c for c in caminhos_disco if _normal(c) not in catalogo_normal)
    raiz_normal = _normal(raiz if os.path.isdir(raiz) else os.path.dirname(raiz) or ".")
    sumidos = sorted(
        c
        for c in caminhos_catalogo
        if (_normal(c) == raiz_normal or _normal(c).startswith(raiz_normal + os.sep))
        and not os.path.isfile(os.path.expanduser(c))
    )
    formatos: Counter[str] = Counter(os.path.splitext(c)[1].lower().lstrip(".") for c in caminhos_disco)
    return {
        "pasta": raiz,
        "arquivos": len(entradas),
        "bytes": sum(int(str(e["bytes"])) for e in entradas),
        "formatos": dict(sorted(formatos.items())),
        "catalogo": len(caminhos_catalogo),
        "novos_no_disco": novos if catalogo is not None else [],
        "sumidos_do_disco": sumidos if catalogo is not None else [],
        "sem_id": sorted(str(e["caminho"]) for e in entradas if not e["id"]),
        "sem_isrc": sorted(str(e["caminho"]) for e in entradas if not e["isrc"]),
        "entradas": entradas,
    }


def biblioteca_resumo(raiz: str, *, workers: int = 1, limite: int | None = None) -> dict[str, object]:
    """Resumo da ``library``: álbuns/artistas/formatos/anos/gêneros e faltas.

    Uma leitura de tags por arquivo alimenta tudo (sem reler p/
    artistas): sem-letra/sem-tags/sem-capa/sem-id/sem-isrc são
    listas de caminhos p/ as ações da library e p/ o JSON.
    """
    arquivos = _limitar(listar_audio(raiz), limite)
    tags_lidas = _paralelo(arquivos, _tags, workers)
    albuns: Counter[str] = Counter()
    contagem_artistas: Counter[str] = Counter()
    formatos: Counter[str] = Counter()
    anos: Counter[str] = Counter()
    generos: Counter[str] = Counter()
    sem_tags: list[str] = []
    sem_id: list[str] = []
    sem_isrc: list[str] = []
    explicitas = 0
    for caminho, tags in zip(arquivos, tags_lidas, strict=True):
        artista = _primeira(tags, "albumartist", "artist")
        album = _primeira(tags, "album")
        titulo = _primeira(tags, "title")
        contagem_artistas[artista or "(sem artista)"] += 1
        formatos[os.path.splitext(caminho)[1].upper().lstrip(".") or "?"] += 1
        ano = _primeira(tags, "date", "year")[:4]
        if ano.isdigit():
            anos[ano] += 1
        for genero in tags.get("genre", []):
            for parte in str(genero).split(";"):
                if parte.strip():
                    generos[parte.strip()] += 1
        if _primeira(tags, "explicit").lower() in ("1", "true", "yes", "sim"):
            explicitas += 1
        if artista and album:
            albuns[f"{artista} — {album}"] += 1
        if not (artista and album and titulo):
            sem_tags.append(caminho)
        if not _primeira(tags, "deezer_id"):
            sem_id.append(caminho)
        if not _primeira(tags, "isrc"):
            sem_isrc.append(caminho)
    sem_letra = [
        caminho
        for caminho in arquivos
        if not os.path.isfile(os.path.splitext(caminho)[0] + ".lrc") and not letra_embutida(caminho)
    ]
    sem_capa = [caminho for caminho in arquivos if not tem_capa(caminho)]
    ordenado = lambda contador: sorted(contador.items(), key=lambda item: (-item[1], item[0].lower()))  # noqa: E731
    return {
        "pasta": raiz,
        "arquivos": len(arquivos),
        "bytes": sum(os.path.getsize(c) for c in arquivos),
        "albuns": ordenado(albuns),
        "artistas": ordenado(contagem_artistas),
        "formatos": dict(sorted(formatos.items())),
        "anos": sorted(anos.items()),
        "generos": ordenado(generos),
        "explicitas": explicitas,
        "sem_letra": sem_letra,
        "sem_tags": sem_tags,
        "sem_capa": sem_capa,
        "sem_id": sem_id,
        "sem_isrc": sem_isrc,
    }


def auditar_arquivo(caminho: str, dados: dict[str, object] | None = None) -> list[str]:
    """Problemas de um arquivo p/ ``inspect --auditar`` (conciso).

    Só fato local: tag essencial ausente, sem capa/letra/ID/ISRC,
    explícita sem marcação não é inferida. Vazio = nada apontado.
    """
    dados = dados or inspecionar(caminho)
    tags = _tags(caminho)
    problemas: list[str] = []
    for rotulo, chaves in (
        ("sem título", ("title",)),
        ("sem artista", ("artist", "albumartist")),
        ("sem álbum", ("album",)),
        ("sem DEEZER_ID", ("deezer_id",)),
        ("sem ISRC", ("isrc",)),
        ("sem gênero", ("genre",)),
        ("sem data", ("date", "year")),
    ):
        if not _primeira(tags, *chaves):
            problemas.append(rotulo)
    if not dados.get("tem_capa"):
        problemas.append("sem capa embutida")
    if not dados.get("tem_letra") and not os.path.isfile(os.path.splitext(caminho)[0] + ".lrc"):
        problemas.append("sem letra")
    return problemas


def espectro_arquivo(caminho: str, *, ffmpeg_location: str = "") -> dict[str, object]:
    """Espectro resumido via FFmpeg (bandas), degradando com motivo.

    Decodifica até 30s mono e mede energia em bandas com FFT pura
    (sem numpy: a-Shell). Sem FFmpeg/erro de decode devolve
    ``disponivel=False`` + motivo curto -- nunca "corrompido".
    """
    import math
    import struct
    import subprocess

    try:
        from ultra_core.ffmpeg import descobrir_ffmpeg

        descoberta = descobrir_ffmpeg(ffmpeg_location or None)
        ffmpeg = descoberta.ffmpeg
    except Exception:
        ffmpeg = ""
    if not ffmpeg:
        return {"disponivel": False, "motivo": "FFmpeg não encontrado (espectro opcional)"}
    try:
        processo = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-t",
                "30",
                "-i",
                caminho,
                "-ac",
                "1",
                "-ar",
                "44100",
                "-f",
                "s16le",
                "-",
            ],
            capture_output=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"disponivel": False, "motivo": f"FFmpeg não decodificou: {exc}"}
    bruto = processo.stdout or b""
    if processo.returncode != 0 or len(bruto) < 8192:
        detalhe = (processo.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return {"disponivel": False, "motivo": (detalhe[-1][:120] if detalhe else "áudio curto demais")}
    amostras = struct.unpack(f"<{len(bruto) // 2}h", bruto[: len(bruto) // 2 * 2])
    tamanho = 4096
    bandas = {"graves": 0.0, "medios": 0.0, "agudos": 0.0, "brilho": 0.0}
    janelas = 0
    pico_hz = 0.0
    pico_energia = -1.0
    for inicio in range(0, min(len(amostras) - tamanho, tamanho * 8), tamanho):
        trecho = amostras[inicio : inicio + tamanho]
        # DFT por banda (Goertzel em frequências representativas):
        # barato, sem numpy, suficiente p/ resumo honesto.
        for nome, frequencias in (
            ("graves", (60, 120, 250)),
            ("medios", (500, 1000, 2000)),
            ("agudos", (4000, 8000)),
            ("brilho", (12000, 16000)),
        ):
            for freq in frequencias:
                omega = 2 * math.pi * freq / 44100
                coeficiente = 2 * math.cos(omega)
                s1 = s2 = 0.0
                for amostra in trecho:
                    s0 = amostra + coeficiente * s1 - s2
                    s2, s1 = s1, s0
                energia = s1 * s1 + s2 * s2 - coeficiente * s1 * s2
                bandas[nome] += energia
                if energia > pico_energia:
                    pico_energia, pico_hz = energia, float(freq)
        janelas += 1
    total = sum(bandas.values()) or 1.0
    return {
        "disponivel": True,
        "bandas_pct": {nome: round(100 * valor / total, 1) for nome, valor in bandas.items()},
        "pico_hz": int(pico_hz),
        "janelas": janelas,
        "segundos": round(len(amostras) / 44100, 1),
    }
