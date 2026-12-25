"""Manutenção local que não depende da conta.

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
    # EasyID3 esconde TXXX (DEEZER_ID/ISRC do MP3) e o EasyMP4
    # esconde o átomo livre (LYRICS_TTML do M4A): relê sem easy.
    try:
        bruto = File(caminho, easy=False)
        if bruto is not None and bruto.tags:
            for chave in bruto.tags.keys():
                texto_chave = str(chave)
                if texto_chave.upper().startswith("TXXX:"):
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
        # Mesma etiqueta do download (downloader.planejar_album): só
        # a prévia ganha [MP3 prévia] na pasta, reconhecida pela
        # qualidade real no COMMENT; álbum completo fica sem
        # etiqueta e o [] do formato sai (review devin).
        from deezer_dl.tags.escrita import ler_comentario, qualidade_do_comentario

        qualidade = qualidade_do_comentario(ler_comentario(caminho))
        etiqueta = "MP3 prévia" if "prévia" in qualidade.lower() else ""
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
        if not etiqueta:
            # Igual a downloader.pasta_album: marcador vazio não fica.
            pasta_rel = pasta_rel.replace("[]", "").replace("[ ]", "").strip()
            nome = nome.replace("[]", "").replace("[ ]", "").strip()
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
            if chave.upper() in _CAMPOS_MULTI:
                limpos = _ajustar_multi(limpos, multi)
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


def retag_agrupado(
    raiz: str, *, dry_run: bool = False, multi: bool = False, limite: int | None = None
) -> tuple[int, list[str], dict[str, int]]:
    """Retag retroativo agrupado por álbum (mesmo desenho dos irmãos).

    - Exibição/relatório agrupados por ``Artista — Álbum``;
    - gênero unifica o álbum: o gênero não-vazio mais comum do grupo
      substitui os divergentes (respeitando ``multi``: com multi-tags
      divide em valores, sem ele fica o texto unido);
    - COMMENT força a ordem canônica das 8 categorias mesmo quando
      só reordena (exceção aprovada do retroativo ``tags``), notas do
      usuário preservadas na categoria 08;
    - nunca apaga valor existente com vazio; segunda passada sem
      mudança não regrava (diff real).
    Devolve ``(alterados, erros, {grupo: alterados})``.
    """
    from ultra_core.comentario import forcar_ordem_canonica_comentario

    arquivos = listar_audio(raiz)
    if limite is not None:
        arquivos = arquivos[: max(0, limite)]
    grupos: dict[str, list[str]] = defaultdict(list)
    identidade_album: dict[str, bool] = {}
    tags_por_arquivo: dict[str, dict[str, list[str]]] = {}
    for caminho in arquivos:
        tags = _tags(caminho)
        tags_por_arquivo[caminho] = tags
        artista = _primeira(tags, "albumartist", "artist")
        album = _primeira(tags, "album")
        grupo = f"{artista or '(sem artista)'} — {album or '(sem álbum)'}"
        grupos[grupo].append(caminho)
        # Rótulo de exibição não é identidade: sem artista ou sem
        # álbum de verdade, faixas sem relação não votam gênero
        # umas nas outras (review devin).
        identidade_album[grupo] = bool(artista and album)
    alterados = 0
    erros: list[str] = []
    por_grupo: dict[str, int] = {}
    for grupo, caminhos in sorted(grupos.items()):

        def _generos(caminho: str) -> tuple[str, ...]:
            valores = tags_por_arquivo[caminho].get("genre", [])
            partes = [p.strip() for v in valores for p in str(v).split(";") if p.strip()]
            return tuple(dict.fromkeys(partes))

        votos = (
            Counter(_generos(c) for c in caminhos if _generos(c))
            if identidade_album.get(grupo)
            else Counter()
        )
        genero_lista = list(votos.most_common(1)[0][0]) if votos else []
        genero_album = ", ".join(genero_lista)
        for caminho in caminhos:
            mudou = False
            try:
                if caminho.lower().endswith(".flac"):
                    from mutagen.flac import FLAC

                    audio = FLAC(caminho)
                    for chave in list(audio.keys()):
                        valores = list(audio[chave])
                        limpos = [v.strip() for v in valores if v and v.strip()]
                        if chave.upper() in _CAMPOS_MULTI:
                            limpos = _ajustar_multi(limpos, multi)
                        if chave.upper() == "COMMENT" and limpos:
                            # Só o 1º valor é o gerenciado; os demais ficam.
                            limpos = [forcar_ordem_canonica_comentario(limpos[0]), *limpos[1:]]
                        if limpos != valores:
                            mudou = True
                            if limpos:
                                audio[chave] = limpos
                            else:
                                del audio[chave]
                    if genero_album:
                        valores_genero = genero_lista if multi else [genero_album]
                        if list(audio.get("GENRE", [])) != valores_genero:
                            audio["GENRE"] = valores_genero
                            mudou = True
                    if mudou and not dry_run:
                        audio.save()
                elif caminho.lower().endswith(".mp3"):
                    from mutagen.id3 import TCOM, TCON, TPE1, TPE2
                    from mutagen.mp3 import MP3

                    audio_mp3 = MP3(caminho)
                    if audio_mp3.tags is not None:
                        for quadro in audio_mp3.tags.getall("COMM"):
                            if quadro.text:
                                canonico = forcar_ordem_canonica_comentario(str(quadro.text[0]))
                                if canonico != str(quadro.text[0]):
                                    # Só este quadro muda; os outros ficam.
                                    quadro.text = [canonico]
                                    mudou = True
                                break
                        for quadro_id, classe in (
                            ("TPE1", TPE1),
                            ("TPE2", TPE2),
                            ("TCOM", TCOM),
                            ("TCON", TCON),
                        ):
                            atual_quadro = audio_mp3.tags.get(quadro_id)
                            if atual_quadro is None:
                                continue
                            valores = _ajustar_multi([str(v) for v in atual_quadro.text], multi)
                            if quadro_id == "TCON" and genero_album:
                                valores = genero_lista if multi else [genero_album]
                            if valores and list(atual_quadro.text) != valores:
                                audio_mp3.tags.delall(quadro_id)
                                audio_mp3.tags.add(classe(encoding=3, text=valores))
                                mudou = True
                        if mudou and not dry_run:
                            audio_mp3.save()
            except Exception as exc:  # arquivo ilegível não derruba o lote
                erros.append(f"{caminho}: {exc}")
                continue
            if mudou:
                alterados += 1
                por_grupo[grupo] = por_grupo.get(grupo, 0) + 1
    return alterados, erros, por_grupo
