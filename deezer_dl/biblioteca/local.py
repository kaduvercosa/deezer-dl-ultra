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
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, wait
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, TypeVar, cast

if TYPE_CHECKING:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

from deezer_dl.nucleo.executores import esta_no_pool, executor, tetos

_T = TypeVar("_T")
_R = TypeVar("_R")

EXTENSOES = (".flac", ".m4a", ".mp3", ".ogg", ".opus")
TEMPORARIOS = (".part", ".tmp", ".download", ".crdownload")
# Campos multi do retroativo local: os mesmos do download/existente
# (``deezer_dl.tags.escrita.CAMPOS_MULTI`` -- créditos do núcleo,
# ``ultra_core.tags.CAMPOS_MULTI_VALOR_PADRAO``, sem ``*SORT`` e com
# ``CONDUCTOR``). Vorbis usa a chave; MP3, quadro padrão ou
# ``TXXX:<campo>``; M4A, átomo padrão ou freeform.
_CAMPOS_MULTI = (
    "ARTIST",
    "ALBUMARTIST",
    "GENRE",
    "COMPOSER",
    "LYRICIST",
    "PRODUCER",
    "MIXER",
    "ENGINEER",
    "ARRANGER",
    "CONDUCTOR",
)

# Átomo MP4 padrão -> nome Vorbis minúsculo (leitura em ``_tags``).
_ATOMOS_MP4_NOMES = {
    "\xa9nam": "title",
    "\xa9ART": "artist",
    "aART": "albumartist",
    "\xa9alb": "album",
    "\xa9day": "date",
    "\xa9gen": "genre",
    "\xa9wrt": "composer",
    "cprt": "copyright",
    "\xa9lyr": "lyrics",
    "\xa9cmt": "comment",
    "sonm": "titlesort",
    "soal": "albumsort",
    "soar": "artistsort",
    "soaa": "albumartistsort",
    # Advisory nativo iTunes (inteiro): prova de explícita.
    "rtng": "itunesadvisory",
}


def _ajustar_multi(valores: list[str], multi: bool) -> list[str]:
    """multi_tags retroativo: ligado separa em tags, desligado junta
    todos numa tag só separados por vírgula, nunca só o principal.
    Sem catálogo, só ``;`` é separador inequívoco ao dividir
    (vírgula pode morar no nome, ex. Tyler, The Creator, e fica
    intacta; conversão por vírgula só com a lista exata do catálogo,
    no caminho do existente). Dedup por ``casefold`` preservando a
    primeira grafia; segunda passada sem diff."""
    partes: list[str] = []
    vistos: set[str] = set()
    for valor in valores:
        for parte in str(valor).split(";"):
            limpa = parte.strip()
            if limpa and limpa.casefold() not in vistos:
                vistos.add(limpa.casefold())
                partes.append(limpa)
    if not partes:
        return []
    return partes if multi else [", ".join(partes)]


_PASTAS_ARQUIVADAS = {"_duplicatas", "_removidas", "_organize-substituidos"}


def _chave_caminho(caminho: str) -> str:
    """Identidade de caminho p/ colisão em FS case-insensitive.

    ``normcase`` cobre Windows; ``casefold`` + NFC cobre macOS/iOS
    (APFS) mesmo rodando o planejamento em Linux/Termux.
    """
    return unicodedata.normalize("NFC", os.path.normcase(os.path.abspath(caminho))).casefold()


def _tamanho_seguro(caminho: str) -> int:
    try:
        return os.path.getsize(caminho)
    except OSError:
        return 0


def listar_audio_com_erros(raiz: str) -> tuple[list[str], list[str]]:
    """Áudios sob ``raiz`` + erros de varredura (pasta ilegível etc.).

    Segue symlink de pasta com proteção anti-ciclo (inode visitado),
    ignora link quebrado e não conta cópia arquivada em
    ``_duplicatas``/``_removidas`` como biblioteca viva -- apontar a
    raiz direto p/ uma dessas pastas continua listando o conteúdo.
    """
    if os.path.isfile(raiz):
        return ([raiz] if raiz.lower().endswith(EXTENSOES) else []), []
    achados: list[str] = []
    erros: list[str] = []
    raiz_abs = os.path.abspath(raiz)
    pilha = [raiz]
    visitadas: set[tuple[int, int]] = set()
    while pilha:
        pasta = pilha.pop()
        try:
            info = os.stat(pasta)
        except OSError as exc:
            erros.append(f"{pasta}: {exc}")
            continue
        identidade = (info.st_dev, info.st_ino)
        if identidade in visitadas:
            continue
        visitadas.add(identidade)
        try:
            nomes = sorted(os.listdir(pasta))
        except OSError as exc:
            erros.append(f"{pasta}: {exc}")
            continue
        subpastas: list[str] = []
        for nome in nomes:
            caminho = os.path.join(pasta, nome)
            if os.path.isdir(caminho):
                if nome.casefold() in _PASTAS_ARQUIVADAS and os.path.abspath(pasta) != raiz_abs:
                    continue
                if nome.casefold() in _PASTAS_ARQUIVADAS and os.path.abspath(caminho) != raiz_abs:
                    # Arquivada sob a raiz examinada não é biblioteca
                    # viva; só entra se a raiz for ela mesma.
                    continue
                subpastas.append(caminho)
            elif nome.lower().endswith(EXTENSOES) and os.path.isfile(caminho):
                achados.append(caminho)
        pilha.extend(reversed(subpastas))
    return sorted(achados), erros


def listar_audio(raiz: str) -> list[str]:
    """Áudios sob ``raiz`` (ou a própria ``raiz``, se for um arquivo)."""
    return listar_audio_com_erros(raiz)[0]


def gravar_json_atomico(caminho: str, dados: object) -> None:
    """Grava JSON via temporário + rename (queda não trunca o alvo)."""
    pasta = os.path.dirname(os.path.abspath(caminho))
    os.makedirs(pasta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".~tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(dados, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, caminho)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _contador_casefold(nomes: list[str]) -> list[tuple[str, int]]:
    """Agrupa por ``casefold`` preservando a grafia mais frequente."""
    grupos: dict[str, Counter[str]] = defaultdict(Counter)
    for nome in nomes:
        grupos[nome.casefold()][nome] += 1
    saida: list[tuple[str, int]] = []
    for variantes in grupos.values():
        exibido = sorted(variantes.items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))[0][0]
        saida.append((exibido, sum(variantes.values())))
    return sorted(saida, key=lambda item: (-item[1], item[0].casefold()))


def _paralelo(
    itens: list[_T],
    funcao: Callable[[_T], _R],
    workers: int = 1,
    *,
    categoria: str = "scan",
) -> list[_R]:
    """Mapa com workers reais no pool dedicado, ordem preservada.

    ``workers`` é o pedido de quem chama (``--max-workers``); o
    teto da categoria manda por cima (scan 4, cpu 2, escrita 8 --
    desenho dos irmãos p/ o a-Shell), e a janela de submissão
    respeita os dois sem materializar um futuro por item do lote
    inteiro. Exceção de item só propaga depois que o lote inteiro
    assentou (como no ``ThreadPoolExecutor`` próprio de antes:
    escrita já entregue não fica pela metade atrás do erro).
    Chamado de dentro do mesmo pool, roda sequencial no próprio
    fio: esperar a fila limitada de dentro dela travaria o lote.
    """
    limite = max(1, min(int(workers or 1), tetos()[categoria], len(itens) or 1))
    if limite == 1 or esta_no_pool(categoria):
        return [funcao(item) for item in itens]
    pool = executor(categoria)
    resultados: list[Any] = [None] * len(itens)
    erros: dict[int, BaseException] = {}
    pendentes: dict[Future[_R], int] = {}
    proximo = 0
    try:
        while proximo < len(itens) or pendentes:
            while proximo < len(itens) and len(pendentes) < limite:
                pendentes[pool.submit(funcao, itens[proximo])] = proximo
                proximo += 1
            concluidos, _ = wait(pendentes, return_when=FIRST_COMPLETED)
            for futuro in concluidos:
                indice = pendentes.pop(futuro)
                try:
                    resultados[indice] = futuro.result()
                except BaseException as exc:  # lote assenta antes de propagar
                    erros[indice] = exc
    except BaseException:
        for futuro in pendentes:
            futuro.cancel()
        raise
    if erros:
        raise erros[min(erros)]
    return resultados


def _limitar(arquivos: list[str], limite: int | None) -> list[str]:
    return arquivos[: max(0, limite)] if limite is not None else arquivos


class ResumoBiblioteca(TypedDict):
    """Retorno de ``biblioteca_resumo`` (JSON da library)."""

    pasta: str
    arquivos: int
    total_arquivos: int
    truncado: bool
    limite: int | None
    bytes: int
    albuns: list[tuple[str, int]]
    artistas: list[tuple[str, int]]
    formatos: dict[str, int]
    anos: list[tuple[str, int]]
    generos: list[tuple[str, int]]
    explicitas: int
    sem_letra: list[str]
    sem_tags: list[str]
    sem_capa: list[str]
    sem_id: list[str]
    sem_isrc: list[str]
    erros_varredura: list[str]


class StatsBiblioteca(TypedDict):
    """Retorno de ``stats`` (contagens, sem as listas de caminhos)."""

    arquivos: int
    total_arquivos: int
    truncado: bool
    limite: int | None
    bytes: int
    pasta: str
    formatos: dict[str, int]
    albuns: int
    artistas: int
    artistas_lista: list[tuple[str, int]]
    anos: list[tuple[str, int]]
    generos: list[tuple[str, int]]
    explicitas: int
    sem_letra: int
    sem_capa: int
    sem_id: int
    erros_varredura: list[str]


class ComparacaoCatalogo(TypedDict):
    """Retorno de ``comparar_catalogo`` (disco x catálogo local)."""

    pasta: str
    arquivos: int
    total_arquivos: int
    truncado: bool
    limite: int | None
    bytes: int
    formatos: dict[str, int]
    catalogo: int
    catalogo_invalidas: int
    erros_varredura: list[str]
    novos_no_disco: list[str]
    sumidos_do_disco: list[str]
    sem_id: list[str]
    sem_isrc: list[str]
    entradas: list[dict[str, object]]


def stats(raiz: str, *, limite: int | None = None, workers: int = 1) -> StatsBiblioteca:
    resumo = biblioteca_resumo(raiz, workers=workers, limite=limite)
    return {
        "arquivos": resumo["arquivos"],
        "total_arquivos": resumo["total_arquivos"],
        "truncado": resumo["truncado"],
        "limite": limite,
        "bytes": resumo["bytes"],
        "pasta": raiz,
        "formatos": resumo["formatos"],
        "albuns": len(resumo["albuns"]),
        "artistas": len(resumo["artistas"]),
        "artistas_lista": resumo["artistas"],
        "anos": resumo["anos"],
        "generos": resumo["generos"],
        "explicitas": resumo["explicitas"],
        "sem_letra": len(resumo["sem_letra"]),
        "sem_capa": len(resumo["sem_capa"]),
        "sem_id": len(resumo["sem_id"]),
        "erros_varredura": resumo["erros_varredura"],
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

    def _sem_mesmo_inode(caminhos: list[str]) -> list[str]:
        """Link/hardlink p/ o mesmo arquivo não é cópia movível."""
        vistos: set[tuple[int, int]] = set()
        saida: list[str] = []
        for caminho in sorted(caminhos, key=lambda c: (os.path.islink(c), c)):
            try:
                info = os.stat(caminho)
                identidade = (info.st_dev, info.st_ino)
            except OSError:
                continue
            if identidade in vistos:
                continue
            vistos.add(identidade)
            saida.append(caminho)
        return sorted(saida)

    if por_isrc:

        def chave_isrc(caminho: str) -> tuple[str, str]:
            isrc = _primeira(_tags(caminho), "isrc").upper().replace("-", "").replace(" ", "")
            return (f"isrc:{isrc}" if isrc else "", caminho)

        grupos: dict[str, list[str]] = defaultdict(list)
        for chave, caminho in _paralelo(arquivos, chave_isrc, workers):
            if chave:
                grupos[chave].append(caminho)
        return {
            chave: limpos for chave, cs in sorted(grupos.items()) if len(limpos := _sem_mesmo_inode(cs)) > 1
        }

    def chave_hash(caminho: str) -> tuple[str, str]:
        # Vazio/corrompido não é duplicata; ilegível/sumido idem.
        if _tamanho_seguro(caminho) == 0:
            return "", caminho
        h = hashlib.md5()
        try:
            with open(caminho, "rb") as fh:
                for bloco in iter(lambda: fh.read(1 << 20), b""):
                    h.update(bloco)
        except OSError:
            return "", caminho
        return h.hexdigest(), caminho

    por_hash: dict[str, list[str]] = defaultdict(list)
    for chave, caminho in _paralelo(arquivos, chave_hash, workers, categoria="cpu"):
        if chave:
            por_hash[chave].append(caminho)
    return {h: limpos for h, cs in sorted(por_hash.items()) if len(limpos := _sem_mesmo_inode(cs)) > 1}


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
                elif texto_chave in _ATOMOS_MP4_NOMES:
                    # EasyMP4 não mapeia ©wrt (COMPOSER some da
                    # leitura); átomo padrão entra pelo nome Vorbis.
                    saida[_ATOMOS_MP4_NOMES[texto_chave]] = [str(v) for v in bruto.tags[chave]]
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


def letra_embutida(caminho: str, *, incluir_ttml: bool = False) -> str:
    """Letra embutida nas tags nativas (FLAC, MP3 USLT, M4A ©lyr)."""
    from mutagen import File, MutagenError

    if caminho.lower().endswith(".mp3"):
        try:
            audio_mp3 = File(caminho, easy=False)
            frames = audio_mp3.tags.getall("USLT") if audio_mp3 and audio_mp3.tags else []
            # Principal: desc vazia ou nome da fonte; plano
            # UNSYNCEDLYRICS e tradução LYRICS-<LANG> não são.
            principal = next(
                (
                    frame
                    for frame in frames
                    if str(getattr(frame, "desc", "") or "").upper() != "UNSYNCEDLYRICS"
                    and not str(getattr(frame, "desc", "") or "").upper().startswith("LYRICS-")
                ),
                None,
            )
            if principal is not None and str(getattr(principal, "text", "") or "").strip():
                return str(principal.text).strip()
            plana = next(
                (frame for frame in frames if getattr(frame, "desc", "") == "UNSYNCEDLYRICS"),
                None,
            )
            if plana is not None and str(getattr(plana, "text", "") or "").strip():
                return str(plana.text).strip()
        except (MutagenError, OSError):
            pass

    tags = _tags(caminho)
    simples = _primeira(tags, "lyrics", "unsyncedlyrics")
    if not simples and incluir_ttml:
        simples = _primeira(tags, "lyrics_ttml")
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


def sidecars_letra(caminho: str) -> list[str]:
    """Sidecars ``.lrc``/``.ttml`` ao lado, qualquer caixa, não vazios."""
    pasta = os.path.dirname(caminho) or "."
    base = os.path.splitext(os.path.basename(caminho))[0].casefold()
    achados: list[str] = []
    try:
        nomes = os.listdir(pasta)
    except OSError:
        return achados
    for nome in sorted(nomes):
        tronco, ext = os.path.splitext(nome)
        if tronco.casefold() == base and ext.casefold() in (".lrc", ".ttml"):
            alvo = os.path.join(pasta, nome)
            if os.path.isfile(alvo) and _tamanho_seguro(alvo) > 0:
                achados.append(alvo)
    return achados


def tem_letra(caminho: str, tags: dict[str, list[str]] | None = None) -> bool:
    """Letra embutida (incl. TTML) ou sidecar não vazio, qualquer caixa."""
    if tags is not None and _primeira(tags, "lyrics", "unsyncedlyrics", "lyrics_ttml"):
        return True
    if letra_embutida(caminho, incluir_ttml=True):
        return True
    return bool(sidecars_letra(caminho))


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
    from deezer_dl.nucleo.explicito import (
        advisory_de_tags,
        limpar_marcador,
        tem_marcador,
        titulo_com_marcador,
    )

    titulo_bruto = _primeira(tags, "title")
    explicita = advisory_de_tags(tags)
    if explicita is None and tem_marcador(titulo_bruto):
        explicita = True
    return {
        "caminho": caminho,
        "formato": os.path.splitext(caminho)[1].lower().lstrip("."),
        "artista": _primeira(tags, "artist", "albumartist"),
        # Saída nunca é [E]: 🅴 último token se explícita, limpa sem.
        "titulo": titulo_com_marcador(titulo_bruto, explicita),
        "album": limpar_marcador(_primeira(tags, "album")),
        "explicita": explicita,
        "codec": str(getattr(info, "codec", "") or ""),
        "sample_rate": getattr(info, "sample_rate", None),
        "bit_depth": getattr(info, "bits_per_sample", None),
        "bitrate": getattr(info, "bitrate", None),
        "duracao": getattr(info, "length", None),
        "canais": getattr(info, "channels", None),
        "tamanho_bytes": _tamanho_seguro(caminho),
        "tem_capa": tem_capa(caminho),
        "tem_letra": tem_letra(caminho, tags),
        "letra_embutida": bool(letra_embutida(caminho, incluir_ttml=True)),
        "letra_externa": sidecars_letra(caminho),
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
    return _contador_casefold(nomes)


def limpeza(
    raiz: str, *, apagar: bool = False, idade_horas: float | None = None, limite: int | None = None
) -> dict[str, object]:
    """Temporários de download e pastas vazias; só apaga com ``apagar``.

    ``limite`` é orçamento único de itens (temporários primeiro, em
    ordem alfabética estável; pastas vazias com o que sobrar) e só
    anuncia pasta que realmente esvazia com os temporários escolhidos.
    """
    todos_temporarios: list[str] = []
    erros: list[str] = []

    def _erro_varredura(exc: OSError) -> None:
        erros.append(f"{exc.filename or raiz}: {exc.strerror or exc}")

    for pasta, subpastas, arquivos in os.walk(raiz, onerror=_erro_varredura):
        subpastas.sort()
        for nome in sorted(arquivos):
            caminho = os.path.join(pasta, nome)
            # Só sobra identificável de download de áudio (ex.:
            # faixa.flac.part); .tmp alheio na biblioteca fica intacto.
            base = nome.lower()
            eh_sobra = any(base.endswith(ext + temp) for ext in EXTENSOES for temp in TEMPORARIOS)
            if eh_sobra and os.path.isfile(caminho):
                if idade_horas is not None:
                    try:
                        idade = (time.time() - os.path.getmtime(caminho)) / 3600
                    except OSError:
                        continue
                    if idade < idade_horas:
                        continue
                todos_temporarios.append(caminho)
    todos_temporarios.sort()
    orcamento = max(0, limite) if limite is not None else None
    temporarios = todos_temporarios[:orcamento] if orcamento is not None else todos_temporarios
    escolhidos = set(temporarios)
    todas_vazias: list[str] = []
    for pasta, subpastas, arquivos in os.walk(raiz, topdown=False, onerror=_erro_varredura):
        if os.path.abspath(pasta) == os.path.abspath(raiz):
            continue
        restantes = [a for a in arquivos if os.path.join(pasta, a) not in escolhidos]
        if not restantes and not [s for s in subpastas if os.path.join(pasta, s) not in todas_vazias]:
            todas_vazias.append(pasta)
    todas_vazias.sort(key=lambda p: (-p.count(os.sep), p))
    if orcamento is not None:
        vazias = todas_vazias[: max(0, orcamento - len(temporarios))]
    else:
        vazias = todas_vazias
    removidos_temp: list[str] = []
    removidas_vazias: list[str] = []
    if apagar:
        for caminho in temporarios:
            try:
                os.remove(caminho)
                removidos_temp.append(caminho)
            except OSError as exc:
                erros.append(f"{caminho}: {exc}")
        for pasta in vazias:
            try:
                if os.path.isdir(pasta) and not os.listdir(pasta):
                    os.rmdir(pasta)
                    removidas_vazias.append(pasta)
                elif os.path.isdir(pasta):
                    erros.append(f"{pasta}: pasta não esvaziou (restou conteúdo)")
            except OSError as exc:
                erros.append(f"{pasta}: {exc}")
        temporarios, vazias = removidos_temp, removidas_vazias
    total_candidatos = len(todos_temporarios) + len(todas_vazias)
    return {
        "temporarios": temporarios,
        "pastas_vazias": vazias,
        "erros": erros,
        "total_candidatos": total_candidatos,
        "truncado": bool(orcamento is not None and total_candidatos > orcamento),
        "limite": limite,
    }


def _nome_seguro(texto: str) -> str:
    limpo = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "／", texto).strip(" .")
    # Reservados do Windows (CON, PRN, AUX, NUL, COM1..., LPT1...).
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", limpo):
        limpo += "_"
    return limpo


def _mover(origem: str, destino: str) -> None:
    """Move arquivo ou link; link relativo é recriado válido no destino."""
    pai = os.path.dirname(os.path.abspath(destino))
    if os.path.exists(pai) and not os.path.isdir(pai):
        raise NotADirectoryError(f"destino bloqueado por arquivo: {pai}")
    os.makedirs(pai, exist_ok=True)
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
    # Capa/booklet do álbum acompanham as faixas p/ a pasta única
    # (igual ao qobuz): dividir o álbum por qualidade os separaria
    # das faixas ou os deixaria presos na origem.
    "booklet.pdf",
    "digital booklet.txt",
    "cover.jpg",
    "cover.png",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
    "back.jpg",
    "back.png",
    "disc.jpg",
    "disc.png",
    "playlist.m3u",
    "playlist.m3u8",
    ".missing.txt",
)
_RELACIONADOS_ALBUM_CF = {nome.casefold() for nome in RELACIONADOS_ALBUM}


def _relacionados_faixa(caminho: str) -> list[str]:
    """Sidecars da faixa em qualquer caixa (``.LRC`` acompanha)."""
    pasta = os.path.dirname(caminho) or "."
    base = os.path.splitext(os.path.basename(caminho))[0].casefold()
    achados: list[str] = []
    try:
        nomes = sorted(os.listdir(pasta))
    except OSError:
        return achados
    for nome in nomes:
        tronco, ext = os.path.splitext(nome)
        if tronco.casefold() == base and ext.casefold() in RELACIONADOS_FAIXA:
            alvo = os.path.join(pasta, nome)
            if os.path.isfile(alvo):
                achados.append(alvo)
    return achados


def _eh_relacionado_album(nome: str) -> bool:
    minusculo = nome.casefold()
    return (
        minusculo in _RELACIONADOS_ALBUM_CF
        or minusculo.endswith((" - tracklist.txt", ".report.json"))
        or minusculo == "report.html"
    )


def anexar_journal(caminho: str, registro: dict[str, object]) -> None:
    """Append JSONL seguro: cauda parcial ganha ``\\n`` antes, com fsync."""
    pasta = os.path.dirname(os.path.abspath(caminho))
    os.makedirs(pasta, exist_ok=True)
    prefixo = ""
    try:
        if os.path.getsize(caminho) > 0:
            with open(caminho, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    prefixo = "\n"
    except OSError:
        prefixo = ""
    with open(caminho, "a", encoding="utf-8") as fh:
        fh.write(prefixo + json.dumps(registro, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def ler_journal(caminho: str) -> list[dict[str, object]]:
    """Registros dict válidos do JSONL; lixo/linha rasgada é ignorado."""
    registros: list[dict[str, object]] = []
    try:
        with open(caminho, encoding="utf-8") as fh:
            linhas = fh.readlines()
    except OSError:
        return registros
    for linha in linhas:
        try:
            dados = json.loads(linha)
        except ValueError:
            continue
        if isinstance(dados, dict):
            registros.append(dados)
    return registros


def reescrever_journal(caminho: str, registros: list[dict[str, object]]) -> None:
    """Reescrita atômica do diário (temporário + rename + fsync)."""
    pasta = os.path.dirname(os.path.abspath(caminho))
    os.makedirs(pasta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".~tmp_", suffix=".jsonl")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for registro in registros:
                fh.write(json.dumps(registro, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, caminho)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _rotulo_tipo_tags(tags: dict[str, list[str]]) -> str:
    tipo = _primeira(tags, "release_type", "releasetype").strip().lower()
    return {"ep": "EP", "single": "Single", "album": "Album"}.get(tipo, "Album")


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
    detalhes: dict[str, object] | None = None,
    include_playlists: bool = False,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Move para ``Artista/Álbum/NN. Título`` pelas tags, sem apagar.

    Relacionados da faixa (``.lrc``/``.ttml``, qualquer caixa)
    acompanham; relacionados do álbum vão junto quando todos os
    áudios da pasta de origem saem para o mesmo destino. Colisão do
    lote (inclusive só de caixa) nunca sobrescreve; destino
    pré-existente só sai com ``forcar`` e vai p/ quarentena
    registrada no diário -- ``--undo`` devolve a faixa e o
    substituído. O diário é write-ahead: o plano entra antes do
    primeiro movimento e o fechamento registra o que realmente
    moveu, então interrupção/exceção não deixa movimento sem undo.
    """
    erros: list[str] = []
    avisos: list[str] = []
    reservados: set[str] = set()
    todos = listar_audio(raiz)
    if not include_playlists:
        # Pasta Playlist/ preservada por padrão (igual qobuz): a
        # ordem/nome da playlist não vira pasta de álbum sem pedido.
        raiz_abs = os.path.abspath(raiz)
        todos = [
            caminho
            for caminho in todos
            if os.path.relpath(os.path.abspath(caminho), raiz_abs).split(os.sep)[0].casefold() != "playlist"
        ]
    arquivos_organizar = _limitar(todos, limite)
    if detalhes is not None:
        detalhes["total_arquivos"] = len(todos)
        detalhes["truncado"] = bool(limite is not None and len(todos) > limite)
        detalhes["limite"] = limite
    from deezer_dl.tags.escrita import ler_comentario as _ler_comentario_cache

    # Etiqueta da pasta representa o álbum inteiro, não o lote:
    # com --limit, sondar só as selecionadas tiraria uma faixa da
    # pasta mista já correta p/ uma de qualidade única, separando-a
    # do resto do álbum (review devin PR #105). O limite restringe
    # quem move; tags/COMMENT/sonda da etiqueta leem todos.
    _arquivos_etiqueta = (
        todos if "{quality_tag}" in folder_format or "{quality}" in folder_format else arquivos_organizar
    )
    _tags_cache = dict(zip(_arquivos_etiqueta, _paralelo(_arquivos_etiqueta, _tags, workers), strict=True))
    _comentario_cache = dict(
        zip(
            _arquivos_etiqueta,
            _paralelo(_arquivos_etiqueta, _ler_comentario_cache, workers),
            strict=True,
        )
    )
    # Etiqueta da pasta pelo cálculo centralizado do núcleo
    # (#137), sondando os arquivos de cada álbum: uniforme
    # ``[FLAC 16/44.1]``/``[MP3 320]``, misto lista as qualidades
    # reais numa pasta só (não divide o álbum por qualidade nem
    # promete a maior faixa), ilegível bloqueia a etiqueta do
    # grupo. Antes era por arquivo e só Hi-Res pelo COMMENT:
    # FLAC comum caía sem etiqueta e álbum misto se dividia.
    # Grupo de prévias mantém ``[MP3 prévia]`` (o COMMENT prova).
    _etiqueta_por_caminho: dict[str, str] = {}
    if "{quality_tag}" in folder_format or "{quality}" in folder_format:
        from deezer_dl.downloads.qualidade import etiqueta_pasta
        from deezer_dl.nucleo.explicito import limpar_marcador as _limpar_marcador_org
        from deezer_dl.tags.escrita import qualidade_do_comentario as _qualidade_comentario_org

        def _eh_previa_org(caminho: str) -> bool:
            return "prévia" in _qualidade_comentario_org(_comentario_cache.get(caminho, "")).lower()

        def _chave_album_org(caminho: str) -> tuple[str, str, str, str, str] | None:
            tags_org = _tags_cache.get(caminho, {})
            artista_org = _nome_seguro(_primeira(tags_org, "albumartist", "artist"))
            album_org = _nome_seguro(_limpar_marcador_org(_primeira(tags_org, "album")))
            if not (artista_org and album_org and _primeira(tags_org, "title")):
                return None
            return (
                artista_org.casefold(),
                album_org.casefold(),
                _primeira(tags_org, "date", "year")[:4],
                _rotulo_tipo_tags(tags_org),
                # Prévia e completa do mesmo álbum são pastas
                # distintas (o download separa): agrupar juntas dava
                # o mesmo destino às duas e o --force trocava a
                # completa pela prévia (review devin PR #105).
                "previa" if _eh_previa_org(caminho) else "completa",
            )

        _grupos_org: dict[tuple[str, str, str, str, str], list[str]] = {}
        for _caminho_org in _arquivos_etiqueta:
            _chave_org = _chave_album_org(_caminho_org)
            if _chave_org is not None:
                _grupos_org.setdefault(_chave_org, []).append(_caminho_org)
        if _grupos_org:
            from ultra_core.qualidade import sondar_qualidade as _sondar_org

            _sondas_org = dict(
                zip(
                    _arquivos_etiqueta,
                    _paralelo(_arquivos_etiqueta, _sondar_org, workers),
                    strict=True,
                )
            )
            for _chave_grupo, _caminhos_grupo in _grupos_org.items():
                if _chave_grupo[-1] == "previa":
                    _etiqueta_grupo = "MP3 prévia"
                else:
                    _etiqueta_grupo = etiqueta_pasta(_sondas_org.get(c) for c in _caminhos_grupo)
                for _caminho_grupo in _caminhos_grupo:
                    _etiqueta_por_caminho[_caminho_grupo] = _etiqueta_grupo
    planejados: list[tuple[str, str]] = []
    substituidos_planejados: list[tuple[str, str]] = []  # (quarentena, destino original)
    carimbo = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"

    def _quarentena(destino: str) -> str:
        relativo = os.path.relpath(os.path.abspath(destino), os.path.abspath(raiz))
        if relativo.startswith(".." + os.sep):
            relativo = os.path.basename(destino)
        alvo = os.path.join(raiz, "_organize-substituidos", carimbo, relativo)
        base, ext = os.path.splitext(alvo)
        contador = 1
        while os.path.exists(alvo) or _chave_caminho(alvo) in reservados:
            contador += 1
            alvo = f"{base} ({contador}){ext}"
        reservados.add(_chave_caminho(alvo))
        return alvo

    def _planejar(pares: list[tuple[str, str]], rotulo: str) -> bool:
        """Valida colisões do lote/disco e reserva; False = erro nomeado."""
        colisao_lote = next((d for _o, d in pares if _chave_caminho(d) in reservados), "")
        if colisao_lote:
            erros.append(f"{rotulo}: destino já usado no lote: {colisao_lote}")
            return False
        substituidos: list[tuple[str, str]] = []
        for origem, destino in pares:
            pai = os.path.dirname(os.path.abspath(destino))
            if os.path.exists(pai) and not os.path.isdir(pai):
                erros.append(f"{rotulo}: destino bloqueado por arquivo: {pai}")
                return False
            if os.path.isdir(destino) and not os.path.islink(destino):
                erros.append(f"{rotulo}: destino é uma pasta: {destino}")
                return False
            if os.path.lexists(destino):
                mesmo = False
                try:
                    mesmo = os.path.samefile(origem, destino)
                except OSError:
                    mesmo = False
                if mesmo and _chave_caminho(origem) == _chave_caminho(destino):
                    continue  # rename só de caixa / mesmo arquivo
                if not forcar:
                    erros.append(f"{rotulo}: destino já existe: {destino}")
                    return False
                substituidos.append((_quarentena(destino), os.path.abspath(destino)))
        for origem, destino in pares:
            reservados.add(_chave_caminho(destino))
            planejados.append((os.path.abspath(origem), os.path.abspath(destino)))
        substituidos_planejados.extend(substituidos)
        return True

    for caminho in arquivos_organizar:
        tags = _tags_cache.get(caminho, {})
        from deezer_dl.nucleo.explicito import (
            advisory_de_tags,
            limpar_marcador,
            tem_marcador,
            titulo_com_marcador,
        )

        artista = _nome_seguro(_primeira(tags, "albumartist", "artist"))
        album = _nome_seguro(limpar_marcador(_primeira(tags, "album")))
        titulo_bruto = _primeira(tags, "title")
        # Versão depois do título no filename do organize também:
        # TITLE já a traz; tag VERSION separada (outro programa)
        # recoloca sem duplicar.
        from deezer_dl.api.models import titulo_com_versao, versao_do_titulo

        versao_org = _primeira(tags, "version") or versao_do_titulo(limpar_marcador(titulo_bruto))
        titulo = _nome_seguro(limpar_marcador(titulo_com_versao(titulo_bruto, versao_org)))
        explicita_org = advisory_de_tags(tags)
        if explicita_org is None and tem_marcador(titulo_bruto):
            explicita_org = True
        if not (artista and album and titulo):
            erros.append(f"{caminho}: tags insuficientes (artista/álbum/título)")
            continue
        numero = _primeira(tags, "tracknumber").split("/")[0].strip()
        numero_fmt = f"{int(numero):02d}" if numero.isdecimal() else numero
        ano = _primeira(tags, "date", "year")[:4]
        # Etiqueta única do álbum, sondada dos arquivos (acima).
        etiqueta = _etiqueta_por_caminho.get(caminho, "")
        valores = {
            "album_artist": artista,
            "artist": _nome_seguro(_primeira(tags, "artist")) or artista,
            "album": album,
            "album_title": album,
            "release_type": _rotulo_tipo_tags(tags),
            "explicit": "🅴" if explicita_org else "",
            "title": titulo,
            "track_title": titulo,
            "track_title_base": titulo,
            "version": _nome_seguro(versao_org),
            "versao": _nome_seguro(versao_org),
            "track_number": numero_fmt,
            "disc_number": _primeira(tags, "discnumber").split("/")[0] or "01",
            "year": ano,
            "quality_tag": etiqueta,
            "quality": etiqueta,
            "playlist_name": album,
        }
        try:
            pasta_rel = (
                folder_format.replace("\\", "/").replace("/", "\x00").format(**valores)
                if folder_format
                else artista + "\x00" + album
            )
            # Na faixa, {explicit} não posiciona o símbolo: renderiza
            # vazio e o 🅴 entra como último token do nome pronto,
            # depois de qualquer sufixo do template (e mesmo sem
            # placeholder). Na pasta, o placeholder fica onde está.
            valores_faixa = {**valores, "explicit": ""}
            if versao_org and track_format and ("{version}" in track_format or "{versao}" in track_format):
                # Template posiciona a versão: título sem ela, sem duplicar.
                try:
                    from ultra_core.biblioteca.nomes import titulo_sem_versao

                    base_org = titulo_sem_versao(titulo, versao_org)
                except Exception:
                    base_org = titulo
                if base_org.casefold() == titulo.casefold() and versao_do_titulo(titulo):
                    sufixo_org = versao_do_titulo(titulo)
                    base_org = titulo[: -len(sufixo_org)].rstrip(" -–—")
                for chave_org in ("title", "track_title", "track_title_base"):
                    valores_faixa[chave_org] = base_org
            nome = (
                track_format.format(**valores_faixa)
                if track_format
                else (f"{numero_fmt}. " if numero_fmt else "") + titulo
            )
            campos_org = set(re.findall(r"\{(\w+)", track_format or ""))
            emitiu_org = (
                bool(campos_org & {"title", "track_title", "track_title_base", "version", "versao"})
                or not track_format
            )
            if versao_org and not emitiu_org:
                # Template sem título/versão não apaga a versão que o
                # download preservou (Devin #108); comparação por
                # campo, não por texto (barra vira fullwidth no nome).
                nome = f"{nome} {_nome_seguro(versao_org)}".strip()
        except (KeyError, IndexError, ValueError) as exc:
            erros.append(f"{caminho}: formato inválido: {exc}")
            continue
        pasta_rel = " ".join(re.sub(r"\(\s*\)|\[\s*\]", "", pasta_rel).split()).strip(" -")
        nome = " ".join(re.sub(r"\(\s*\)|\[\s*\]", "", nome).split()).strip(" -")
        nome = titulo_com_marcador(nome, explicita_org)
        partes = [limpa for parte in pasta_rel.split("\x00") if (limpa := _nome_seguro(parte))]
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
        for rel_origem in _relacionados_faixa(caminho):
            ext_rel = os.path.splitext(rel_origem)[1]
            pares.append((rel_origem, os.path.splitext(destino)[0] + ext_rel))
        _planejar(pares, caminho)

    # Relacionados do álbum: só quando nenhum áudio fica na origem e
    # todos foram para a mesma pasta de destino.
    audios_planejados = [(o, d) for o, d in planejados if o.lower().endswith(EXTENSOES)]
    origens: dict[str, set[str]] = defaultdict(set)
    for origem, destino in audios_planejados:
        origens[os.path.dirname(origem)].add(os.path.dirname(destino))
    for pasta_origem, destinos in sorted(origens.items()):
        try:
            nomes = sorted(os.listdir(pasta_origem))
        except OSError:
            nomes = []
        relacionados = [n for n in nomes if _eh_relacionado_album(n)]
        if not relacionados:
            continue
        movidas = {os.path.abspath(o) for o, _d in audios_planejados}
        restantes = [c for c in listar_audio(pasta_origem) if os.path.abspath(c) not in movidas]
        if len(destinos) != 1:
            for nome in relacionados:
                erros.append(
                    f"{os.path.join(pasta_origem, nome)}: relacionado preso "
                    "(álbum dividido em mais de um destino)"
                )
            continue
        pasta_destino = next(iter(destinos))
        if os.path.abspath(pasta_origem) == os.path.abspath(pasta_destino):
            continue
        if restantes:
            for nome in relacionados:
                avisos.append(
                    f"{os.path.join(pasta_origem, nome)}: relacionado fica "
                    f"({len(restantes)} áudio(s) ainda na pasta de origem)"
                )
            continue
        for nome in relacionados:
            origem_rel = os.path.join(pasta_origem, nome)
            destino_rel = os.path.join(pasta_destino, nome)
            if os.path.isfile(origem_rel):
                _planejar([(origem_rel, destino_rel)], origem_rel)

    # Ocupante que ele mesmo sai no lote não é substituído: a
    # execução ordena quem libera o destino primeiro (sem
    # quarentena nem erro falso).
    origens_planejadas = {_chave_caminho(o) for o, _d in planejados}
    substituidos_planejados = [
        (q, d) for q, d in substituidos_planejados if _chave_caminho(d) not in origens_planejadas
    ]
    if detalhes is not None:
        detalhes["substituidos"] = list(substituidos_planejados)
        detalhes["avisos"] = avisos
    if dry_run:
        return planejados, erros

    lote_id = f"{time.time_ns()}-{os.getpid()}"
    if journal and (planejados or substituidos_planejados):
        try:
            anexar_journal(
                journal,
                {
                    "tipo": "organize",
                    "id": lote_id,
                    "quando": time.time(),
                    "raiz": os.path.abspath(raiz),
                    "movidos": planejados,
                    "substituidos": substituidos_planejados,
                    "estado": "pendente",
                },
            )
        except OSError as exc:
            return [], [*erros, f"diário do organize não gravável ({journal}): {exc} (nada movido)"]

    movidos: list[tuple[str, str]] = []
    substituidos: list[tuple[str, str]] = []
    for quarentena, destino_original in substituidos_planejados:
        try:
            _mover(destino_original, quarentena)
            substituidos.append((quarentena, destino_original))
        except OSError as exc:
            erros.append(f"{destino_original}: não deu para guardar o substituído: {exc}")
    destinos_bloqueados = {
        _chave_caminho(destino)
        for quarentena, destino in substituidos_planejados
        if (quarentena, destino) not in substituidos
    }
    pendentes = list(planejados)
    while pendentes:
        progresso = False
        adiados: list[tuple[str, str]] = []
        origens_pendentes = {_chave_caminho(o) for o, _d in pendentes}
        for origem, destino in pendentes:
            if _chave_caminho(destino) in destinos_bloqueados and os.path.lexists(destino):
                erros.append(f"{origem}: destino continua ocupado: {destino}")
                progresso = True
                continue
            if (
                os.path.lexists(destino)
                and _chave_caminho(destino) in origens_pendentes
                and _chave_caminho(origem) != _chave_caminho(destino)
            ):
                adiados.append((origem, destino))  # ocupante sai primeiro
                continue
            try:
                if _chave_caminho(origem) == _chave_caminho(destino) and os.path.abspath(origem) != (
                    os.path.abspath(destino)
                ):
                    temporario = destino + ".dzdl-renomeando"
                    contador = 1
                    while os.path.lexists(temporario):
                        contador += 1
                        temporario = f"{destino}.dzdl-renomeando{contador}"
                    _mover(origem, temporario)
                    _mover(temporario, destino)
                else:
                    _mover(origem, destino)
                movidos.append((origem, destino))
                progresso = True
            except OSError as exc:
                erros.append(f"{origem}: não deu para mover: {exc}")
                progresso = True
        pendentes = adiados
        if pendentes and not progresso:
            # Ciclo (A->B, B->A): um ocupante vai p/ temporário e o
            # plano dele é atualizado p/ sair de lá.
            origem_ciclo, destino_ciclo = pendentes[0]
            temporario_ciclo = destino_ciclo + ".dzdl-ciclo"
            contador = 1
            while os.path.lexists(temporario_ciclo):
                contador += 1
                temporario_ciclo = f"{destino_ciclo}.dzdl-ciclo{contador}"
            try:
                _mover(destino_ciclo, temporario_ciclo)
            except OSError as exc:
                for origem_r, _destino_r in pendentes:
                    erros.append(f"{origem_r}: não deu para mover (ciclo): {exc}")
                break
            pendentes = [
                (temporario_ciclo if _chave_caminho(o) == _chave_caminho(destino_ciclo) else o, d)
                for o, d in pendentes
            ]

    # M3U/M3U8 acompanha o mapa de movimentos (entradas Windows
    # inclusas); conteúdo original vai ao diário p/ o undo.
    m3u_original: dict[str, dict[str, str]] = {}
    audios_movidos = [(o, d) for o, d in movidos if o.lower().endswith(EXTENSOES)]
    if audios_movidos:
        mapa = {os.path.abspath(o): d for o, d in audios_movidos}
        candidatos_m3u: dict[str, str] = {}
        for origem_m3u, destino_m3u in movidos:
            if origem_m3u.lower().endswith((".m3u", ".m3u8")):
                candidatos_m3u[destino_m3u] = os.path.dirname(origem_m3u)
        for pasta_origem in origens:
            try:
                for nome in sorted(os.listdir(pasta_origem)):
                    if nome.lower().endswith((".m3u", ".m3u8")):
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
                    entrada_posix = entrada.replace("\\", "/")
                    alvo = (
                        entrada_posix
                        if os.path.isabs(entrada_posix)
                        else os.path.join(pasta_original, entrada_posix)
                    )
                    destino_audio = mapa.get(os.path.abspath(alvo))
                    if destino_audio:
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
                    with open(caminho_m3u, "wb") as fh_escrita:
                        fh_escrita.write(novo_conteudo)
                except OSError as exc:
                    erros.append(f"{caminho_m3u}: não deu para atualizar o M3U: {exc}")

    # Pasta que acabou vazia sai; lixo de SO vai p/ quarentena (não
    # some), desconhecido fica e avisa.
    for pasta_origem in sorted(origens, key=len, reverse=True):
        atual = pasta_origem
        while os.path.abspath(atual) != os.path.abspath(raiz) and os.path.isdir(atual):
            try:
                nomes_atuais = os.listdir(atual)
            except OSError:
                break
            sobras = [n for n in nomes_atuais if n not in (".DS_Store", "Thumbs.db", "desktop.ini")]
            destinos_aqui = {
                os.path.basename(d)
                for _o, d in movidos
                if os.path.dirname(os.path.abspath(d)) == os.path.abspath(atual)
            }
            if sobras and set(sobras) <= destinos_aqui:
                break  # pasta reaproveitada por destino do próprio lote
            if sobras:
                erros.append(f"{atual}: pasta não removida (restou: {', '.join(sorted(sobras)[:5])})")
                break
            try:
                for lixo in nomes_atuais:
                    origem_lixo = os.path.join(atual, lixo)
                    quarentena = _quarentena(origem_lixo)
                    _mover(origem_lixo, quarentena)
                    substituidos.append((quarentena, os.path.abspath(origem_lixo)))
                os.rmdir(atual)
            except OSError as exc:
                erros.append(f"{atual}: pasta vazia não removida: {exc}")
                break
            atual = os.path.dirname(atual)

    if detalhes is not None:
        detalhes["substituidos"] = list(substituidos)
        detalhes["avisos"] = avisos
    if journal and (planejados or substituidos_planejados):
        try:
            anexar_journal(
                journal,
                {
                    "tipo": "organize_fim",
                    "id": lote_id,
                    "raiz": os.path.abspath(raiz),
                    "movidos": movidos,
                    "substituidos": substituidos,
                    "m3u_original": m3u_original,
                },
            )
        except OSError as exc:
            erros.append(f"diário do organize não fechado ({journal}): {exc} (plano já registrado)")
    return movidos, erros


def desfazer_organizar(
    journal: str,
    *,
    dry_run: bool = False,
    raiz: str = "",
    limite: int | None = None,
    detalhes: dict[str, object] | None = None,
) -> tuple[list[tuple[str, str]], list[str]]:
    """Undo do organize: só o último lote da raiz, sem sobrescrever.

    O que já voltou sai do diário; pendente (origem ocupada, destino
    sumido, fora do ``limite``) fica registrado p/ retry só tentar o
    resto. Substituído do ``--force`` volta da quarentena depois que
    a faixa organizada sai do destino.
    """
    movidos: list[tuple[str, str]] = []
    erros: list[str] = []
    if not os.path.isfile(journal):
        return movidos, [f"diário não encontrado: {journal}"]
    registros = ler_journal(journal)
    raiz_chave = _chave_caminho(raiz) if raiz else ""
    indice_alvo = -1
    alvo: dict[str, object] | None = None
    for indice, registro in enumerate(registros):
        if registro.get("tipo") not in (None, "organize"):
            continue
        raiz_lote = str(registro.get("raiz") or "")
        if raiz_chave:
            if raiz_lote and _chave_caminho(raiz_lote) != raiz_chave:
                continue
            if not raiz_lote:
                # Diário antigo sem raiz: só vale se os movimentos
                # moram sob a raiz pedida.
                pares_legado: list[Any] = (
                    cast(list[Any], registro.get("movidos"))
                    if isinstance(registro.get("movidos"), list)
                    else []
                )
                dentro = any(
                    isinstance(par, (list, tuple))
                    and len(par) == 2
                    and _chave_caminho(str(par[0])).startswith(raiz_chave + os.sep)
                    for par in pares_legado
                )
                if not dentro:
                    continue
        indice_alvo, alvo = indice, registro
    if alvo is None:
        return movidos, []  # sem lote desta raiz: nada a desfazer, sem falso erro
    lote_id = str(alvo.get("id") or "")
    fim = next(
        (
            r
            for r in reversed(registros)
            if r.get("tipo") == "organize_fim" and lote_id and str(r.get("id") or "") == lote_id
        ),
        None,
    )
    fonte = fim or alvo

    def _pares(chave: str) -> list[tuple[str, str]]:
        bruto = fonte.get(chave) or []
        saida: list[tuple[str, str]] = []
        if isinstance(bruto, list):
            for par in bruto:
                if isinstance(par, (list, tuple)) and len(par) == 2:
                    saida.append((os.path.abspath(str(par[0])), os.path.abspath(str(par[1]))))
        return saida

    pares = _pares("movidos")
    substituidos = _pares("substituidos")
    m3u_bruto = fonte.get("m3u_original") or {}
    m3u_original: dict[str, object] = (
        {str(k): v for k, v in m3u_bruto.items()} if isinstance(m3u_bruto, dict) else {}
    )
    # Plano interrompido: par que nunca moveu (origem presente,
    # destino ausente) não é pendência nem erro.
    candidatos: list[tuple[str, str]] = []
    pendentes: list[tuple[str, str]] = []
    for origem, destino in reversed(pares):
        if not os.path.lexists(destino) and os.path.lexists(origem):
            continue
        candidatos.append((origem, destino))
    escolhidos = candidatos[: max(0, limite)] if limite is not None else candidatos
    pendentes.extend(candidatos[len(escolhidos) :])
    devolvidos: set[str] = set()
    for origem, destino in escolhidos:
        if not os.path.lexists(destino):
            erros.append(f"{destino}: não está mais lá (undo pulado)")
            pendentes.append((origem, destino))
            continue
        if os.path.lexists(origem):
            mesmo = False
            try:
                mesmo = os.path.samefile(origem, destino)
            except OSError:
                mesmo = False
            if not (mesmo and _chave_caminho(origem) == _chave_caminho(destino)):
                erros.append(f"{origem}: já existe algo no destino do undo (nada sobrescrito)")
                pendentes.append((origem, destino))
                continue
        movidos.append((destino, origem))
        devolvidos.add(os.path.abspath(origem))
        if dry_run:
            continue
        try:
            if _chave_caminho(origem) == _chave_caminho(destino) and os.path.abspath(origem) != (
                os.path.abspath(destino)
            ):
                temporario = origem + ".dzdl-renomeando"
                contador = 1
                while os.path.lexists(temporario):
                    contador += 1
                    temporario = f"{origem}.dzdl-renomeando{contador}"
                _mover(destino, temporario)
                _mover(temporario, origem)
            else:
                _mover(destino, origem)
        except OSError as exc:
            movidos.pop()
            devolvidos.discard(os.path.abspath(origem))
            erros.append(f"{destino}: não deu para devolver: {exc}")
            pendentes.append((origem, destino))

    substituidos_pendentes: list[tuple[str, str]] = []
    if not dry_run:
        movidos_lote = {os.path.abspath(o) for o, _d in pares}
        for caminho_m3u, registro_m3u_bruto in list(m3u_original.items()):
            registro_m3u: Any = registro_m3u_bruto
            if os.path.abspath(caminho_m3u) in movidos_lote and (
                os.path.abspath(caminho_m3u) not in devolvidos
            ):
                erros.append(f"{caminho_m3u}: M3U não devolvido, conteúdo preservado")
                continue
            if not os.path.isfile(caminho_m3u):
                continue
            if isinstance(registro_m3u, dict):
                try:
                    bytes_original = base64.b64decode(str(registro_m3u.get("conteudo_b64") or ""))
                except ValueError:
                    continue
                esperado = str(registro_m3u.get("sha256_gravado") or "")
            else:
                bytes_original = str(registro_m3u).encode("utf-8")
                esperado = ""
            try:
                with open(caminho_m3u, "rb") as fh:
                    atual = fh.read()
                if esperado and hashlib.sha256(atual).hexdigest() != esperado:
                    erros.append(f"{caminho_m3u}: M3U editado depois do organize, conteúdo preservado")
                    continue
                with open(caminho_m3u, "wb") as fh_escrita:
                    fh_escrita.write(bytes_original)
                del m3u_original[caminho_m3u]
            except OSError as exc:
                erros.append(f"{caminho_m3u}: não deu para restaurar o M3U: {exc}")
        for quarentena, destino_original in substituidos:
            if not os.path.lexists(quarentena):
                continue
            if os.path.lexists(destino_original):
                erros.append(f"{destino_original}: substituído continua na quarentena (destino ocupado)")
                substituidos_pendentes.append((quarentena, destino_original))
                continue
            try:
                _mover(quarentena, destino_original)
            except OSError as exc:
                erros.append(f"{quarentena}: não deu para devolver o substituído: {exc}")
                substituidos_pendentes.append((quarentena, destino_original))
        # Diário: lote desfeito sai; pendência fica como lote novo.
        restantes = [
            r
            for i, r in enumerate(registros)
            if i != indice_alvo
            and not (r.get("tipo") == "organize_fim" and lote_id and str(r.get("id") or "") == lote_id)
        ]
        if pendentes or substituidos_pendentes or m3u_original:
            restantes.append(
                {
                    "tipo": "organize",
                    "id": lote_id or f"{time.time_ns()}-{os.getpid()}",
                    "quando": alvo.get("quando") or time.time(),
                    "raiz": alvo.get("raiz") or (os.path.abspath(raiz) if raiz else ""),
                    "movidos": list(reversed(pendentes)),
                    "substituidos": substituidos_pendentes,
                    "m3u_original": m3u_original,
                    "estado": "pendente",
                }
            )
        try:
            reescrever_journal(journal, restantes)
        except OSError as exc:
            erros.append(f"diário do organize não atualizado ({journal}): {exc}")
    if detalhes is not None:
        detalhes["pendentes"] = len(pendentes) + len(substituidos_pendentes)
        detalhes["substituidos_pendentes"] = substituidos_pendentes
    return movidos, erros


class AudioVorbis(Protocol):
    """Objeto mutagen de FLAC/Opus/Ogg (comentários Vorbis)."""

    def get(self, chave: str, padrao: Any = None) -> Any: ...

    def keys(self) -> Any: ...

    def items(self) -> Any: ...

    def __getitem__(self, chave: str) -> list[str]: ...

    def __setitem__(self, chave: str, valores: list[str]) -> None: ...

    def __delitem__(self, chave: str) -> None: ...

    def save(self) -> None: ...


def _audio_vorbis(caminho: str) -> AudioVorbis:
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
    omitir: tuple[str, ...] = (),
) -> bool:
    """Retag retroativo de um arquivo (FLAC/MP3/M4A/Opus/Ogg).

    Multi-tags, valores vazios fora, gênero do álbum (votado no
    grupo), COMMENT na ordem canônica (só o gerenciado) e, com
    ``numero_continuo``, numeração contínua entre discos.
    TITLESORT/ALBUMSORT viram cópia exata do TITLE/ALBUM local
    (código antigo errado/duplicado sai; toggle ``no_*_title_tag``
    ligado não grava e a remoção é de quem chama). Nunca apaga
    valor existente com vazio; sem diff não regrava.
    """
    from deezer_dl.tags.escrita import (
        comentarios_sem_duplicata,
        deduplicar_comentario,
        diffs_comentario_slots,
    )

    genero_lista = genero_lista or []
    genero_album = ", ".join(genero_lista)
    valores_genero = genero_lista if multi else ([genero_album] if genero_album else [])
    minusculo = caminho.lower()
    mudou = False
    if minusculo.endswith((".flac", ".opus", ".ogg")):
        audio = _audio_vorbis(caminho)
        for chave in list(audio.keys()):
            if chave.upper() in ("TITLESORT", "ALBUMSORT"):
                continue  # bloco exato abaixo, sem diff de aparo antes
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
                    if chave.upper() in ("COMMENT", "DESCRIPTION"):
                        # Por slot, igual qobuz: só o que mudou de
                        # valor; reordenação pura vira uma linha.
                        diffs.extend(
                            diffs_comentario_slots(valores[0] if valores else "", limpos[0] if limpos else "")
                            or ["COMMENT: ordem canônica aplicada (categorias 01–08)"]
                        )
                    else:
                        diffs.append(
                            f"{chave.upper()}: {_resumo_valores(valores)} -> {_resumo_valores(limpos)}"
                        )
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
        for campo_sort, campo_fonte, toggle in (
            ("TITLESORT", "TITLE", "no_track_title_tag"),
            ("ALBUMSORT", "ALBUM", "no_album_title_tag"),
        ):
            fonte = [str(v) for v in audio.get(campo_fonte, [])]
            if toggle in omitir or not fonte or not fonte[0].strip():
                continue  # vazio nunca apaga o código existente
            antigos = [str(v) for v in audio.get(campo_sort, [])]
            if antigos != [fonte[0]]:
                if diffs is not None:
                    diffs.append(f"{campo_sort}: {_resumo_valores(antigos)} -> {fonte[0]}")
                audio[campo_sort] = [fonte[0]]
                mudou = True
        if mudou and not dry_run:
            audio.save()
        return mudou
    if minusculo.endswith(".mp3"):
        from mutagen.id3 import TCOM, TCON, TEXT, TPE1, TPE2, TPE3, TRCK, TSOA, TSOT, TXXX
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        # O mutagen infere tags=None; em runtime é ID3/MP4Tags ou None.
        tags_mp3: ID3 | None = audio_mp3.tags
        if tags_mp3 is None:
            return False
        quadros_comm = [q for q in tags_mp3.getall("COMM") if q.text]
        quadros_comm.sort(key=lambda q: bool(getattr(q, "desc", "")))
        if quadros_comm:
            gerenciado = quadros_comm[0]
            canonico = deduplicar_comentario(str(gerenciado.text[0]))
            extras = [
                str(v) for v in gerenciado.text[1:] if str(v) not in (str(gerenciado.text[0]), canonico)
            ]
            if canonico != str(gerenciado.text[0]) or extras != [str(v) for v in gerenciado.text[1:]]:
                if diffs is not None:
                    diffs.extend(
                        diffs_comentario_slots(str(gerenciado.text[0]), canonico)
                        or ["COMMENT: ordem canônica aplicada (categorias 01–08)"]
                    )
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
                    del tags_mp3[quadro.HashKey]
                    if diffs is not None and not any("COMMENT" in d for d in diffs):
                        diffs.append("COMMENT: duplicado removido (notas 08 mantidas)")
                    mudou = True
        quadros_multi = (
            ("TPE1", TPE1, "ARTIST"),
            ("TPE2", TPE2, "ALBUMARTIST"),
            ("TCOM", TCOM, "COMPOSER"),
            ("TCON", TCON, "GENRE"),
            ("TEXT", TEXT, "LYRICIST"),
            ("TPE3", TPE3, "CONDUCTOR"),
        )
        for quadro_id, classe, nome_campo in quadros_multi:
            atual_quadro = tags_mp3.get(quadro_id)
            if atual_quadro is None:
                if quadro_id == "TCON" and valores_genero:
                    if diffs is not None:
                        diffs.append(f"GENRE: (vazio) -> {_resumo_valores(valores_genero)}")
                    tags_mp3.add(TCON(encoding=3, text=valores_genero))
                    mudou = True
                continue
            valores = _ajustar_multi([str(v) for v in atual_quadro.text], multi)
            if quadro_id == "TCON" and valores_genero:
                valores = valores_genero
            if valores and list(atual_quadro.text) != valores:
                if diffs is not None:
                    diffs.append(
                        f"{nome_campo}: {_resumo_valores([str(v) for v in atual_quadro.text])} -> {_resumo_valores(valores)}"
                    )
                tags_mp3.delall(quadro_id)
                tags_mp3.add(classe(encoding=3, text=valores))
                mudou = True
        # Créditos em TXXX (onde o deezer grava PRODUCER/MIXER/
        # ENGINEER/ARRANGER e também LYRICIST/CONDUCTOR): converte
        # no lugar, preservando a grafia da descrição.
        for quadro in list(tags_mp3.getall("TXXX")):
            desc = str(getattr(quadro, "desc", ""))
            if desc.upper() not in _CAMPOS_MULTI:
                continue
            atuais = [str(v) for v in quadro.text]
            valores = _ajustar_multi(atuais, multi)
            if valores and atuais != valores:
                if diffs is not None:
                    diffs.append(f"{desc.upper()}: {_resumo_valores(atuais)} -> {_resumo_valores(valores)}")
                del tags_mp3[quadro.HashKey]
                tags_mp3.add(TXXX(encoding=3, desc=desc, text=valores))
                mudou = True
        for campo_sort, quadro_fonte, campo_fonte, quadro_sort, classe_sort, toggle in (
            ("TITLESORT", "TIT2", "TITLE", "TSOT", TSOT, "no_track_title_tag"),
            ("ALBUMSORT", "TALB", "ALBUM", "TSOA", TSOA, "no_album_title_tag"),
        ):
            quadro_titulo = tags_mp3.get(quadro_fonte)
            if quadro_titulo is not None:
                valores_fonte: list[str] = [str(v) for v in quadro_titulo.text]
            else:
                # Título/álbum só em TXXX: mesma seleção da leitura
                # da biblioteca, a última representação equivalente.
                representacoes = [
                    [str(v) for v in q.text]
                    for q in tags_mp3.getall("TXXX")
                    if str(getattr(q, "desc", "")).upper() == campo_fonte
                ]
                valores_fonte = representacoes[-1] if representacoes else []
            fonte_texto = next((v for v in valores_fonte if v.strip()), "")
            if toggle in omitir or not fonte_texto.strip():
                continue  # vazio nunca apaga o código existente
            antigos = [str(v) for q in tags_mp3.getall(quadro_sort) for v in q.text]
            velhos_txxx = [
                q for q in tags_mp3.getall("TXXX") if str(getattr(q, "desc", "")).upper() == campo_sort
            ]
            antigos_txxx = [str(v) for q in velhos_txxx for v in q.text]
            if antigos != [fonte_texto] or velhos_txxx:
                if diffs is not None:
                    diffs.append(
                        f"{campo_sort}: {_resumo_valores([*antigos, *antigos_txxx])} -> {fonte_texto}"
                    )
                for quadro_velho in velhos_txxx:
                    del tags_mp3[quadro_velho.HashKey]
                if antigos != [fonte_texto]:
                    tags_mp3.delall(quadro_sort)
                    tags_mp3.add(classe_sort(encoding=3, text=[fonte_texto]))
                mudou = True
        if numero_continuo:
            texto = f"{numero_continuo}/{total_continuo}" if total_continuo else str(numero_continuo)
            if str(tags_mp3.get("TRCK", "")) != texto:
                if diffs is not None:
                    diffs.append(f"TRACKNUMBER: {tags_mp3.get('TRCK', '') or '(vazio)'} -> {texto}")
                tags_mp3.delall("TRCK")
                tags_mp3.add(TRCK(encoding=3, text=texto))
                mudou = True
        if mudou and not dry_run:
            audio_mp3.save()
        return mudou
    if minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4

        audio_mp4 = MP4(caminho)
        tags_mp4: MP4Tags | None = audio_mp4.tags
        if tags_mp4 is None:
            return False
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
        # Créditos em freeform (onde o deezer grava LYRICIST/
        # PRODUCER/MIXER/ENGINEER/ARRANGER/CONDUCTOR): converte no
        # lugar, preservando a chave do átomo como está.
        for chave_atomo in list(tags_mp4.keys()):
            texto_chave = str(chave_atomo)
            if not texto_chave.startswith("----:"):
                continue
            campo = texto_chave.rsplit(":", 1)[-1].upper()
            if campo not in _CAMPOS_MULTI:
                continue
            atuais = [
                v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                for v in tags_mp4[chave_atomo]
            ]
            limpos = _ajustar_multi([v.strip() for v in atuais if v.strip()], multi)
            if limpos and limpos != atuais:
                if diffs is not None:
                    diffs.append(f"{campo}: {_resumo_valores(atuais)} -> {_resumo_valores(limpos)}")
                tags_mp4[chave_atomo] = [v.encode("utf-8") for v in limpos]
                mudou = True
        comentarios = [str(v) for v in tags_mp4.get("\xa9cmt", [])]
        if comentarios:
            limpos = comentarios_sem_duplicata(comentarios, deduplicar_comentario(comentarios[0]))
            if limpos != comentarios:
                if diffs is not None:
                    diffs.extend(
                        diffs_comentario_slots(comentarios[0], limpos[0] if limpos else "")
                        or ["COMMENT: ordem canônica aplicada (categorias 01–08)"]
                    )
                tags_mp4["\xa9cmt"] = limpos
                mudou = True
        for campo_sort, atomo_fonte, campo_fonte, atomo_sort, toggle in (
            ("TITLESORT", "\xa9nam", "TITLE", "sonm", "no_track_title_tag"),
            ("ALBUMSORT", "\xa9alb", "ALBUM", "soal", "no_album_title_tag"),
        ):
            if atomo_fonte in tags_mp4:
                valores_fonte = [str(v) for v in tags_mp4[atomo_fonte]]
            else:
                # Título/álbum só em freeform: mesma seleção da
                # leitura da biblioteca, a última representação.
                representacoes = [
                    [
                        v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                        for v in tags_mp4[chave_atomo]
                    ]
                    for chave_atomo in tags_mp4.keys()
                    if str(chave_atomo).startswith("----:")
                    and str(chave_atomo).rsplit(":", 1)[-1].upper() == campo_fonte
                ]
                valores_fonte = representacoes[-1] if representacoes else []
            fonte_texto = next((v for v in valores_fonte if v.strip()), "")
            if toggle in omitir or not fonte_texto.strip():
                continue  # vazio nunca apaga o código existente
            antigos = [str(v) for v in tags_mp4.get(atomo_sort, [])]
            chaves_livres = [
                chave_atomo
                for chave_atomo in list(tags_mp4.keys())
                if str(chave_atomo).startswith("----:")
                and str(chave_atomo).rsplit(":", 1)[-1].upper() == campo_sort
            ]
            antigos_livres = [
                v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
                for chave_atomo in chaves_livres
                for v in tags_mp4[chave_atomo]
            ]
            if antigos != [fonte_texto] or chaves_livres:
                if diffs is not None:
                    diffs.append(
                        f"{campo_sort}: {_resumo_valores([*antigos, *antigos_livres])} -> {fonte_texto}"
                    )
                for chave_atomo in chaves_livres:
                    del tags_mp4[chave_atomo]
                if antigos != [fonte_texto]:
                    tags_mp4[atomo_sort] = [fonte_texto]
                mudou = True
        if numero_continuo:
            par = [(numero_continuo, total_continuo or 0)]
            if list(tags_mp4.get("trkn", [])) != par:
                if diffs is not None:
                    antes_trkn = list(tags_mp4.get("trkn", []))
                    texto_antes = f"{antes_trkn[0][0]}/{antes_trkn[0][1]}" if antes_trkn else "(vazio)"
                    texto_depois = (
                        f"{numero_continuo}/{total_continuo}" if total_continuo else str(numero_continuo)
                    )
                    diffs.append(f"TRACKNUMBER: {texto_antes} -> {texto_depois}")
                tags_mp4["trkn"] = par
                mudou = True
        if mudou and not dry_run:
            audio_mp4.save()
        return mudou
    return False


def indice_local(raiz: str, *, workers: int = 1, limite: int | None = None) -> list[dict[str, object]]:
    """Índice da biblioteca para o sync-db (caminho, tamanho e tags)."""
    arquivos = _limitar(listar_audio(raiz), limite)

    def entrada(caminho: str) -> dict[str, object] | None:
        if not os.path.isfile(caminho):
            return None  # sumiu durante a varredura: não indexa fantasma
        tags = _tags(caminho)
        return {
            "caminho": os.path.abspath(caminho),
            "bytes": _tamanho_seguro(caminho),
            "artista": _primeira(tags, "albumartist", "artist"),
            "titulo": _primeira(tags, "title"),
            "album": _primeira(tags, "album"),
            "isrc": _primeira(tags, "isrc"),
            "id": _primeira(tags, "deezer_id"),
        }

    return [e for e in _paralelo(arquivos, entrada, workers) if e is not None]


def entradas_catalogo_validas(bruto: object) -> tuple[list[dict[str, object]], int]:
    """``(entradas dict com caminho, inválidas)`` de um catálogo lido."""
    if not isinstance(bruto, list):
        return [], 1
    validas: list[dict[str, object]] = []
    invalidas = 0
    for item in bruto:
        if isinstance(item, dict) and isinstance(item.get("caminho"), str) and item["caminho"]:
            validas.append(item)
        else:
            invalidas += 1
    return validas, invalidas


def mesclar_catalogo(
    existente: list[dict[str, object]],
    novas: list[dict[str, object]],
    raiz: str,
    *,
    completo: bool,
) -> list[dict[str, object]]:
    """Mescla o recorte examinado no catálogo global sem truncar.

    Entrada fora da raiz examinada fica; dentro da raiz, só some se a
    varredura foi completa (sem ``--limit``) e o arquivo não está
    mais no disco. Recorte parcial atualiza quem examinou e preserva
    o resto -- ``sync-db --limit 1`` nunca apaga o índice inteiro.
    """
    raiz_chave = _chave_caminho(raiz if os.path.isdir(raiz) else os.path.dirname(raiz) or ".")
    novas_por_chave = {_chave_caminho(str(e["caminho"])): e for e in novas}
    saida: dict[str, dict[str, object]] = {}
    for entrada in existente:
        caminho = str(entrada.get("caminho") or "")
        if not caminho:
            continue
        chave = _chave_caminho(os.path.expanduser(caminho))
        dentro = chave == raiz_chave or chave.startswith(raiz_chave + os.sep)
        if dentro and completo and chave not in novas_por_chave:
            continue  # sumiu do disco numa varredura completa da raiz
        saida[chave] = entrada
    saida.update(novas_por_chave)
    return [saida[chave] for chave in sorted(saida)]


def pendencias_retry(raiz: str) -> list[str]:
    """Linhas dos ``.missing.txt`` sob a pasta (incompletos conhecidos)."""
    pendencias: list[str] = []
    for pasta, subpastas, arquivos in os.walk(raiz, onerror=lambda _e: None):
        subpastas[:] = sorted(s for s in subpastas if s.casefold() not in _PASTAS_ARQUIVADAS)
        for nome in sorted(arquivos):
            if nome.casefold().endswith(".missing.txt"):
                caminho = os.path.join(pasta, nome)
                try:
                    with open(caminho, encoding="utf-8", errors="replace") as fh:
                        pendencias.extend(linha.strip() for linha in fh if linha.strip())
                except OSError:
                    continue
    return pendencias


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


def _numeros_relativos_disco(
    caminhos: list[str], tags_por_arquivo: dict[str, dict[str, list[str]]]
) -> dict[str, tuple[int, int]]:
    """(disco, número relativo) com escala decidida pelo conjunto.

    ``n/total`` com total do álbum também é numeração por disco:
    sequência local completa (1..N do disco) fica; sequência
    global completa (offset+1..offset+N) volta p/ relativo; misto
    parcial decide por faixa (número além do disco é global;
    duplicado com total do álbum ao lado de local é o global).
    """
    por_disco: dict[int, list[str]] = defaultdict(list)
    bruto: dict[str, tuple[int, int, int]] = {}
    for caminho in caminhos:
        tags = tags_por_arquivo.get(caminho) or {}
        disco_txt = _primeira(tags, "discnumber").split("/")[0].strip()
        disco = int(disco_txt) if disco_txt.isdecimal() else 1
        numero_txt, _, total_txt = _primeira(tags, "tracknumber").partition("/")
        numero = int(numero_txt.strip()) if numero_txt.strip().isdecimal() else 0
        total = int(total_txt.strip()) if total_txt.strip().isdecimal() else 0
        bruto[caminho] = (disco, numero, total)
        por_disco[disco].append(caminho)
    offsets: dict[int, int] = {}
    acumulado = 0
    for disco in sorted(por_disco):
        offsets[disco] = acumulado
        acumulado += len(por_disco[disco])
    saida: dict[str, tuple[int, int]] = {}
    for disco, lista in por_disco.items():
        numeros = [bruto[c][1] for c in lista]
        offset = offsets[disco]
        if set(numeros) == set(range(1, len(lista) + 1)):
            escala_global = False
        elif offset and set(numeros) == set(range(offset + 1, offset + len(lista) + 1)):
            escala_global = True
        else:
            escala_global = None
        # Atribuição local/global que fecha 1..N do disco sem
        # duplicata vence (preferindo local); sem fechamento,
        # evidência mista só converte faixa global provada.
        atribuicao: dict[str, int] | None = None
        if escala_global is None and offset:
            opcoes: dict[str, list[int]] = {}
            for caminho in lista:
                numero = bruto[caminho][1]
                valores = [numero]
                if numero - offset >= 1:
                    valores.append(numero - offset)
                opcoes[caminho] = [v for v in valores if 1 <= v <= len(lista)]
            # Emparelhamento bipartido perfeito de custo mínimo
            # (Hungarian O(n^3), sem corte dependente da ordem):
            # custo 0 local, 1 global com total do álbum, 2 global
            # sem total; posição fora das opções é proibida.
            n_disco = len(lista)
            infinito = 10**9
            custo = [[infinito] * (n_disco + 1) for _ in range(n_disco + 1)]
            for indice_faixa, caminho in enumerate(lista, 1):
                numero = bruto[caminho][1]
                for valor in opcoes[caminho]:
                    custo[indice_faixa][valor] = (
                        0 if valor == numero else 1 if bruto[caminho][2] > n_disco else 2
                    )
            u = [0] * (n_disco + 1)
            v = [0] * (n_disco + 1)
            par_posicao = [0] * (n_disco + 1)
            caminho_aug = [0] * (n_disco + 1)
            for faixa_i in range(1, n_disco + 1):
                par_posicao[0] = faixa_i
                j0 = 0
                minv = [infinito] * (n_disco + 1)
                usado = [False] * (n_disco + 1)
                while True:
                    usado[j0] = True
                    i0 = par_posicao[j0]
                    delta = infinito
                    j1 = 0
                    for posicao_j in range(1, n_disco + 1):
                        if usado[posicao_j]:
                            continue
                        atual_custo = custo[i0][posicao_j] - u[i0] - v[posicao_j]
                        if atual_custo < minv[posicao_j]:
                            minv[posicao_j] = atual_custo
                            caminho_aug[posicao_j] = j0
                        if minv[posicao_j] < delta:
                            delta = minv[posicao_j]
                            j1 = posicao_j
                    for posicao_j in range(n_disco + 1):
                        if usado[posicao_j]:
                            u[par_posicao[posicao_j]] += delta
                            v[posicao_j] -= delta
                        else:
                            minv[posicao_j] -= delta
                    j0 = j1
                    if par_posicao[j0] == 0:
                        break
                while True:
                    j1 = caminho_aug[j0]
                    par_posicao[j0] = par_posicao[j1]
                    j0 = j1
                    if j0 == 0:
                        break
            if all(par_posicao[pos] for pos in range(1, n_disco + 1)) and all(
                custo[par_posicao[pos]][pos] < infinito for pos in range(1, n_disco + 1)
            ):
                atribuicao = {lista[par_posicao[pos] - 1]: pos for pos in range(1, n_disco + 1)}
        evidencia_mista = (
            escala_global is None
            and bool(offset)
            and any(
                bruto[c][2] > len(lista)
                and (
                    bruto[c][1] > len(lista)
                    or any(
                        outro != c and bruto[outro][1] == bruto[c][1] and bruto[outro][2] <= len(lista)
                        for outro in lista
                    )
                )
                for c in lista
            )
        )
        for caminho in lista:
            _disco, numero, total = bruto[caminho]
            if escala_global is True:
                numero -= offset
            elif atribuicao is not None:
                numero = atribuicao[caminho]
            elif evidencia_mista and total > len(lista) and numero > len(lista):
                numero -= offset
            saida[caminho] = (disco, numero)
    return saida


def ordem_emissao_album(
    catalogo: list[str], tags_por_arquivo: dict[str, dict[str, list[str]]]
) -> dict[str, tuple[str, str, int, int]]:
    """Identidade da edição + ordem normalizada p/ emissão do tags.

    Mesma resolução de ``preparar_retag_agrupado``: UPC/link/pasta
    distinguem edições homônimas (identificador parcial herdado da
    pasta inequívoca, UPC reconciliado pelo link) e número contínuo
    parcial volta p/ relativo ao disco (disco ausente = 1).
    Devolve caminho -> (chave, rótulo, disco, número relativo).
    """
    dados: dict[str, str] = {}
    for caminho in catalogo:
        tags = tags_por_arquivo.get(caminho) or {}
        artista = _primeira(tags, "albumartist", "artist")
        album = _primeira(tags, "album")
        dados[caminho] = f"{artista or '(sem artista)'} — {album or '(sem álbum)'}"
    upcs_por_link: dict[tuple[str, str], set[str]] = defaultdict(set)
    for caminho in catalogo:
        upc_link, album_link = _identificadores_edicao(tags_por_arquivo.get(caminho) or {})
        if upc_link and album_link:
            upcs_por_link[(dados[caminho], album_link)].add(upc_link)
    # Pasta enxerga identificador já reconciliado (link -> UPC):
    # faixa sem identificador herda a edição inequívoca.
    identificadores_pasta: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for caminho in catalogo:
        tags = tags_por_arquivo.get(caminho) or {}
        upc_c, album_c = _identificadores_edicao(tags)
        if upc_c:
            identificador: tuple[str, str] | None = ("upc", upc_c)
        elif album_c and len(upcs_por_link.get((dados[caminho], album_c), set())) == 1:
            identificador = ("upc", next(iter(upcs_por_link[(dados[caminho], album_c)])))
        else:
            identificador = _identificador_edicao(tags)
        if identificador:
            identificadores_pasta[(dados[caminho], _pasta_edicao(caminho))].add(identificador)
    grupos: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for caminho in catalogo:
        rotulo = dados[caminho]
        tags = tags_por_arquivo.get(caminho) or {}
        upc_c, album_c = _identificadores_edicao(tags)
        if upc_c:
            grupo: tuple[str, ...] = (rotulo, "upc", upc_c)
        elif album_c and len(upcs_por_link.get((rotulo, album_c), set())) == 1:
            grupo = (rotulo, "upc", next(iter(upcs_por_link[(rotulo, album_c)])))
        elif _identificador_edicao(tags):
            grupo = _chave_edicao(caminho, tags, rotulo)
        else:
            herdados = identificadores_pasta.get((rotulo, _pasta_edicao(caminho)), set())
            grupo = (
                (rotulo, *next(iter(herdados)))
                if len(herdados) == 1
                else (rotulo, "pasta", _pasta_edicao(caminho))
            )
        grupos[grupo].append(caminho)
    saida: dict[str, tuple[str, str, int, int]] = {}
    for grupo, caminhos in grupos.items():
        relativos = _numeros_relativos_disco(caminhos, tags_por_arquivo)
        for caminho in caminhos:
            disco_num, numero = relativos[caminho]
            saida[caminho] = ("\0".join(grupo), grupo[0], disco_num, numero)
    return saida


def preparar_retag_agrupado(
    raiz: str,
    *,
    multi: bool = False,
    limite: int | None = None,
    workers: int = 1,
    continuo: bool = False,
    arquivos: list[str] | None = None,
    omitir: tuple[str, ...] = (),
    catalogo: list[str] | None = None,
    arquivos_sem_voto: set[str] | None = None,
) -> list[tuple[str, str, list[str], int | None, int | None]]:
    """Tarefas do retag agrupado, calculadas uma vez p/ o lote.

    Grupo/edição, voto de gênero e numeração contínua saem do
    catálogo inteiro (ver ``retag_agrupado``); executar é por
    arquivo (``executar_retag_tarefa``), p/ o pipeline do ``tags``
    concluir e mostrar um arquivo de cada vez sem recalcular o
    voto nem reler a biblioteca a cada faixa.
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

        # Ordem do álbum p/ contínua: escala pelo conjunto do
        # disco (local completa fica, global completa volta,
        # parcial por faixa) -- mesma regra da emissão.
        relativos_grupo = _numeros_relativos_disco(caminhos, tags_por_arquivo)

        def _ordem(
            caminho: str, _relativos: dict[str, tuple[int, int]] = relativos_grupo
        ) -> tuple[int, int, str]:
            disco_num, numero = _relativos[caminho]
            return (disco_num, numero, caminho)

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

    return tarefas


def executar_retag_tarefa(
    tarefa: tuple[str, str, list[str], int | None, int | None],
    *,
    dry_run: bool = False,
    multi: bool = False,
    omitir: tuple[str, ...] = (),
    ao_processar: Callable[[str, bool], None] | None = None,
) -> tuple[str, str, bool, str, list[str]]:
    """Executa UMA tarefa preparada: ``(grupo, caminho, mudou, erro, diffs)``."""
    grupo, caminho, genero_lista, numero, total = tarefa
    diffs: list[str] = []
    try:
        # Explícito ANTES de normalizar: marcador só no TITLESORT é
        # evidência e a normalização o sobrescreveria copiando o
        # TITLE (dry-run previa, gravação apagava -- devin PR #101).
        from deezer_dl.tags import escrita as _escrita_reconcilia

        diffs_explicito = _escrita_reconcilia.reconciliar_explicito_local(
            caminho, dry_run=dry_run, omitir=omitir
        )
        mudou = _normalizar_arquivo(
            caminho,
            dry_run=dry_run,
            multi=multi,
            genero_lista=genero_lista,
            numero_continuo=numero,
            total_continuo=total,
            diffs=diffs,
            omitir=omitir,
        )
        if diffs_explicito:
            mudou = True
            diffs.extend(d for d in diffs_explicito if d not in diffs)
        if omitir:
            from deezer_dl.tags import escrita as _escrita

            removidas = list(_escrita.chaves_removidas(omitir))
            removidas_real = _escrita.gravar_valores(caminho, {}, dry_run=dry_run, removidas=removidas)
            if removidas_real:
                mudou = True
                diffs.extend(f"{chave}: removida (toggle)" for chave in removidas_real)
    except Exception as exc:  # arquivo ilegível não derruba o lote
        if ao_processar is not None:
            ao_processar(caminho, True)
        return grupo, caminho, False, f"{caminho}: {exc}", diffs
    # Checkpoint já, sem esperar o lote inteiro recolher
    # (review devin PR #8): queda/interrupção depois daqui não
    # faz o --resume reprocessar este arquivo.
    if ao_processar is not None and not dry_run:
        ao_processar(caminho, False)
    return grupo, caminho, mudou, "", diffs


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
    ao_processar: Callable[[str, bool], None] | None = None,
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
    - TITLESORT/ALBUMSORT cópia exata do TITLE/ALBUM local (código
      antigo errado/duplicado corrigido, toggle de título respeitado);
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
    tarefas = preparar_retag_agrupado(
        raiz,
        multi=multi,
        limite=limite,
        workers=workers,
        continuo=continuo,
        arquivos=arquivos,
        omitir=omitir,
        catalogo=catalogo,
        arquivos_sem_voto=arquivos_sem_voto,
    )

    def executar(
        tarefa: tuple[str, str, list[str], int | None, int | None],
    ) -> tuple[str, str, bool, str, list[str]]:
        return executar_retag_tarefa(
            tarefa, dry_run=dry_run, multi=multi, omitir=omitir, ao_processar=ao_processar
        )

    resultados = _paralelo(tarefas, executar, workers, categoria="escrita")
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
        prefixo = f"{int(numero):02d}. " if numero.isdecimal() else ""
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

        audio_vorbis = _audio_vorbis(caminho)
        if audio_vorbis.get("METADATA_BLOCK_PICTURE") and not forcar:
            return False
        mime_bytes = mime.encode("ascii")
        bloco = struct.pack(">I", 3)
        bloco += struct.pack(">I", len(mime_bytes)) + mime_bytes
        bloco += struct.pack(">I", 0)
        bloco += struct.pack(">IIII", 0, 0, 0, 0)
        bloco += struct.pack(">I", len(capa)) + capa
        audio_vorbis["METADATA_BLOCK_PICTURE"] = [base64.b64encode(bloco).decode("ascii")]
        if not dry_run:
            audio_vorbis.save()
        return True
    if minusculo.endswith(".mp3"):
        from mutagen.id3 import APIC
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        # O mutagen infere tags=None; em runtime é ID3/MP4Tags ou None.
        tags_mp3: ID3 | None = audio_mp3.tags
        if tags_mp3 is None:
            audio_mp3.add_tags()
            tags_mp3 = audio_mp3.tags
        assert tags_mp3 is not None
        if tags_mp3.getall("APIC") and not forcar:
            return False
        tags_mp3.delall("APIC")
        tags_mp3.add(APIC(encoding=3, mime=mime, type=3, desc="", data=capa))
        if not dry_run:
            audio_mp3.save()
        return True
    if minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4, MP4Cover

        audio_mp4 = MP4(caminho)
        tags_mp4: MP4Tags | None = audio_mp4.tags
        if tags_mp4 is None:
            audio_mp4.add_tags()
            tags_mp4 = audio_mp4.tags
        assert tags_mp4 is not None
        if tags_mp4.get("covr") and not forcar:
            return False
        formato = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        tags_mp4["covr"] = [MP4Cover(capa, imageformat=formato)]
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
            tags_mp3: ID3 | None = audio_mp3.tags
            return bool(tags_mp3 and tags_mp3.getall("APIC"))
        if minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio_mp4 = MP4(caminho)
            tags_mp4: MP4Tags | None = audio_mp4.tags
            return bool(tags_mp4 and tags_mp4.get("covr"))
    except Exception:
        return False
    return False


def comparar_catalogo(
    raiz: str,
    catalogo: list[dict[str, object]] | None,
    *,
    workers: int = 1,
    limite: int | None = None,
) -> ComparacaoCatalogo:
    """Scan disco x catálogo local (``sync-db``): novos, sumidos, sem ID.

    Identidade por caminho normalizado (relativo e absoluto do mesmo
    arquivo casam); ``sem_id``/``sem_isrc`` apontam o que o
    retroativo não consegue casar com o catálogo do Deezer. Sumido é
    só entrada do catálogo dentro da raiz examinada e fora do disco:
    com ``limite`` ou varrendo subpasta, arquivo presente fora do
    recorte não é acusado (review devin PR #7).
    """
    todos, erros_varredura = listar_audio_com_erros(raiz)
    entradas = indice_local(raiz, workers=workers, limite=limite)
    caminhos_disco = {str(e["caminho"]) for e in entradas}
    validas, invalidas = entradas_catalogo_validas(catalogo) if catalogo is not None else ([], 0)
    caminhos_catalogo = {str(e["caminho"]) for e in validas}

    def _normal(caminho: str) -> str:
        return _chave_caminho(os.path.realpath(os.path.expanduser(caminho)))

    catalogo_normal = {_normal(c) for c in caminhos_catalogo}
    novos = sorted(c for c in caminhos_disco if _normal(c) not in catalogo_normal)
    raiz_normal = _normal(raiz if os.path.isdir(raiz) else os.path.dirname(raiz) or ".")
    # Raiz do volume já termina em separador: "/"+sep="//" nunca
    # casa e sumido sob "/" sumia do relatório (devin PR #7).
    prefixo_raiz = raiz_normal if raiz_normal.endswith(os.sep) else raiz_normal + os.sep
    sumidos = sorted(
        c
        for c in caminhos_catalogo
        if (_normal(c) == raiz_normal or _normal(c).startswith(prefixo_raiz))
        and not os.path.isfile(os.path.expanduser(c))
    )
    formatos: Counter[str] = Counter(os.path.splitext(c)[1].lower().lstrip(".") for c in caminhos_disco)
    return {
        "pasta": raiz,
        "arquivos": len(entradas),
        "total_arquivos": len(todos),
        "truncado": bool(limite is not None and len(todos) > limite),
        "limite": limite,
        "bytes": sum(int(str(e["bytes"])) for e in entradas),
        "formatos": dict(sorted(formatos.items())),
        "catalogo": len(caminhos_catalogo),
        "catalogo_invalidas": invalidas,
        "erros_varredura": erros_varredura,
        "novos_no_disco": novos if catalogo is not None else [],
        "sumidos_do_disco": sumidos if catalogo is not None else [],
        "sem_id": sorted(str(e["caminho"]) for e in entradas if not e["id"]),
        "sem_isrc": sorted(str(e["caminho"]) for e in entradas if not e["isrc"]),
        "entradas": entradas,
    }


def biblioteca_resumo(raiz: str, *, workers: int = 1, limite: int | None = None) -> ResumoBiblioteca:
    """Resumo da ``library``: álbuns/artistas/formatos/anos/gêneros e faltas.

    Uma leitura de tags por arquivo alimenta tudo (sem reler p/
    artistas): sem-letra/sem-tags/sem-capa/sem-id/sem-isrc são
    listas de caminhos p/ as ações da library e p/ o JSON.
    """
    todos, erros_varredura = listar_audio_com_erros(raiz)
    arquivos = _limitar(todos, limite)
    tags_lidas = _paralelo(arquivos, _tags, workers)
    nomes_albuns: list[str] = []
    nomes_artistas: list[str] = []
    nomes_generos: list[str] = []
    formatos: Counter[str] = Counter()
    anos: Counter[str] = Counter()
    sem_tags: list[str] = []
    sem_id: list[str] = []
    sem_isrc: list[str] = []
    explicitas = 0
    for caminho, tags in zip(arquivos, tags_lidas, strict=True):
        artista = _primeira(tags, "albumartist", "artist")
        album = _primeira(tags, "album")
        titulo = _primeira(tags, "title")
        nomes_artistas.append(artista or "(sem artista)")
        formatos[os.path.splitext(caminho)[1].upper().lstrip(".") or "?"] += 1
        ano = _primeira(tags, "date", "year")[:4]
        if ano.isdecimal():
            anos[ano] += 1
        for genero in tags.get("genre", []):
            for parte in str(genero).split(";"):
                if parte.strip():
                    nomes_generos.append(parte.strip())
        from deezer_dl.nucleo.explicito import advisory_de_tags as _advisory_tags

        if _advisory_tags(tags):
            explicitas += 1
        if artista and album:
            nomes_albuns.append(f"{artista} — {album}")
        if not (artista and album and titulo):
            sem_tags.append(caminho)
        if not _primeira(tags, "deezer_id"):
            sem_id.append(caminho)
        if not _primeira(tags, "isrc"):
            sem_isrc.append(caminho)
    tags_por_caminho = dict(zip(arquivos, tags_lidas, strict=True))
    sem_letra = [
        caminho
        for caminho in _paralelo(
            arquivos,
            lambda c: c if not tem_letra(c, tags_por_caminho.get(c)) else "",
            workers,
        )
        if caminho
    ]
    sem_capa = [
        caminho for caminho in _paralelo(arquivos, lambda c: c if not tem_capa(c) else "", workers) if caminho
    ]
    return {
        "pasta": raiz,
        "arquivos": len(arquivos),
        "total_arquivos": len(todos),
        "truncado": bool(limite is not None and len(todos) > limite),
        "limite": limite,
        "bytes": sum(_tamanho_seguro(c) for c in arquivos),
        "albuns": _contador_casefold(nomes_albuns),
        "artistas": _contador_casefold(nomes_artistas),
        "formatos": dict(sorted(formatos.items())),
        "anos": sorted(anos.items()),
        "generos": _contador_casefold(nomes_generos),
        "explicitas": explicitas,
        "sem_letra": sem_letra,
        "sem_tags": sem_tags,
        "sem_capa": sem_capa,
        "sem_id": sem_id,
        "sem_isrc": sem_isrc,
        "erros_varredura": erros_varredura,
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
    if not dados.get("tem_letra") and not tem_letra(caminho, tags):
        problemas.append("sem letra")
    return problemas


def espectro_arquivo(caminho: str, *, ffmpeg_location: str = "") -> dict[str, object]:
    """Espectro/autenticidade detalhado (fachada; ver inspect_detalhe).

    Taxa nativa, corte/Nyquist/banda/veredito + bandas/pico p/
    compatibilidade. Sem FFmpeg degrada com motivo, nunca corrompido.
    """
    from deezer_dl.biblioteca.inspect_detalhe import espectro_detalhado

    return espectro_detalhado(caminho, ffmpeg_location=ffmpeg_location)


async def espectro_arquivo_async(caminho: str, *, ffmpeg_location: str = "") -> dict[str, object]:
    """``espectro_arquivo`` sem bloquear o laço (ver inspect_detalhe)."""
    from deezer_dl.biblioteca.inspect_detalhe import espectro_detalhado_async

    return await espectro_detalhado_async(caminho, ffmpeg_location=ffmpeg_location)
