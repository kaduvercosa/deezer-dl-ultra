"""Sync/import/export de coleções, no desenho dos irmãos ultra.

Peças puras/testáveis de ``sync-playlist``/``sync-favorites``,
``import-playlist`` e ``export-playlist``:

- sync: diff nominal pasta x conta (a baixar/a remover/já
  sincronizadas), arquivo sem ``DEEZER_ID`` nunca é removido e é
  reconhecido por ISRC ou título+artista; órfã (com ID, fora da
  conta) vai para ``_removidas/`` com os sidecars, nunca é apagada
  (modelo do tidal: sem ``send2trash``, o a-Shell não tem lixeira);
- import: TXT/CSV/JSON (Exportify/Spotify/Last.fm/ListenBrainz e o
  manifesto Ultra Playlist v1), matching por ISRC exato e depois
  fuzzy ``artista título`` com os limiares dos irmãos (75 aceita,
  60 pergunta/``--auto``, abaixo disso pula);
- export: manifesto Ultra Playlist v1
  (``format``/``version``/``service``/``name``/``tracks``), o mesmo
  que qobuz/tidal escrevem e leem; o formato antigo do deezer
  (``formato``/``faixas``) continua legível no import.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from deezer_dl.api.models import Faixa, ResultadoBusca
from deezer_dl.nucleo.exceptions import DeezerUltraError
from deezer_dl.nucleo.orquestracao import chamar_metodo_async, em_fio

PASTA_REMOVIDAS = "_removidas"
_PASTAS_IGNORADAS = {PASTA_REMOVIDAS, "_duplicatas"}
_EXTENSOES_AUDIO = (".flac", ".mp3", ".m4a", ".mp4", ".opus", ".ogg")
LIMIAR_ACEITA = 0.75
LIMIAR_PERGUNTA = 0.60
FORMATO_MANIFESTO = "ultra-playlist"
VERSAO_MANIFESTO = 1


def chave_texto(texto: str) -> str:
    """Chave de comparação: sem acento/caixa/pontuação, espaços únicos.

    Letras/dígitos Unicode são preservados (cirílico, japonês etc.):
    apagar alfabetos não latinos confundia artistas diferentes com o
    mesmo título em inglês no matching (review devin PR #21).
    Marcador 🅴/[E] em qualquer posição sai antes: com marcador no
    meio, no fim ou sem marcador é a mesma chave (sync/import não
    tratam como outra faixa).
    """
    from deezer_dl.nucleo.explicito import limpar_marcador

    decomposto = unicodedata.normalize("NFKD", limpar_marcador(texto or ""))
    partes: list[str] = []
    base_latina = False
    for caractere in decomposto:
        if unicodedata.combining(caractere):
            # Acento latino sai; marca significativa de outro
            # alfabeto fica (ガラス != カラス, devin PR #21).
            if not base_latina:
                partes.append(caractere)
            continue
        partes.append(caractere)
        base_latina = ord(caractere) < 0x0250
    limpo = unicodedata.normalize("NFC", "".join(partes)).casefold()
    limpo = re.sub(r"[^\w]+|_+", " ", limpo, flags=re.UNICODE)
    return " ".join(limpo.split())


def nome_faixa(titulo: str, artista: str = "", explicita: bool | None = None) -> str:
    """``Título - Artista 🅴``: música-artista, sem caminho, conciso.

    🅴 é sempre o último token e a saída nunca é ``[E]``: marcador
    legado no título (qualquer posição) dedup/move para o fim.
    Limpa afirmada (``False``) perde o marcador; sem prova
    (``None``), o marcador do próprio título é a prova.
    """
    from deezer_dl.nucleo.explicito import limpar_marcador, tem_marcador, titulo_com_marcador

    limpo = limpar_marcador(titulo)
    nome = f"{limpo} - {artista}" if artista else limpo
    prova = explicita if explicita is not None else tem_marcador(titulo)
    return titulo_com_marcador(nome, prova)


def indice_texto(posicao: int, total: int) -> str:
    """``[03/16]``: zero à esquerda na largura do total, posição real.

    Nunca atual maior que total: posição fora do intervalo é
    limitada ao total (número da faixa no álbum não é posição da
    coleção/lote -- link único da faixa 8 é ``[01/01]``).
    """
    total = max(1, int(total or 1))
    posicao = min(max(1, int(posicao or 1)), total)
    largura = max(2, len(str(total)))
    return f"[{posicao:0{largura}d}/{total:0{largura}d}]"


# ------------------------------------------------------------------ sync


@dataclass
class ArquivoLocal:
    caminho: str
    deezer_id: str = ""
    titulo: str = ""
    artista: str = ""
    isrc: str = ""
    explicita: bool | None = None

    def nome(self) -> str:
        if self.titulo:
            return nome_faixa(self.titulo, self.artista, self.explicita)
        # Fallback pelo nome do arquivo: marcador legado move p/ o
        # fim como 🅴 (nunca [E] na saída), limpa afirmada remove.
        tronco = os.path.splitext(os.path.basename(self.caminho))[0]
        return nome_faixa(tronco, "", self.explicita)


@dataclass
class DiffSync:
    """Diff pasta x conta; listas na ordem da coleção/disco."""

    a_baixar: list[Faixa] = field(default_factory=list)
    orfas: list[ArquivoLocal] = field(default_factory=list)
    sincronizadas: list[Faixa] = field(default_factory=list)
    reconhecidas: dict[str, str] = field(default_factory=dict)
    sem_id: list[ArquivoLocal] = field(default_factory=list)


def _info_local(caminho: str) -> ArquivoLocal:
    from deezer_dl.biblioteca.local import _primeira, _tags
    from deezer_dl.downloads.downloader import id_da_tag

    try:
        tags = _tags(caminho)
    except Exception:
        tags = {}
    from deezer_dl.nucleo.explicito import advisory_de_tags, limpar_marcador, tem_marcador

    titulo_bruto = _primeira(tags, "title")
    explicita = advisory_de_tags(tags)
    if explicita is None and tem_marcador(titulo_bruto):
        explicita = True
    return ArquivoLocal(
        caminho=caminho,
        deezer_id=id_da_tag(caminho) or _primeira(tags, "deezer_id"),
        titulo=limpar_marcador(titulo_bruto),
        artista=_primeira(tags, "artist", "albumartist"),
        isrc=_primeira(tags, "isrc").strip().upper(),
        explicita=explicita,
    )


def escanear_pasta(pasta: str) -> list[ArquivoLocal]:
    """Áudios da pasta da coleção (recursivo, sem ``_removidas``)."""
    achados: list[ArquivoLocal] = []
    if not os.path.isdir(pasta):
        return achados
    for raiz, subpastas, arquivos in os.walk(pasta):
        subpastas[:] = sorted(d for d in subpastas if d not in _PASTAS_IGNORADAS)
        for nome in sorted(arquivos):
            if nome.lower().endswith(_EXTENSOES_AUDIO):
                achados.append(_info_local(os.path.join(raiz, nome)))
    return achados


def _artista_confere(artista_local: str, aceitos: set[str]) -> bool:
    chave = chave_texto(artista_local)
    if chave and chave in aceitos:
        return True
    partes = re.split(r"[,;/&]|\bfeat\.?|\bft\.?", artista_local or "", flags=re.I)
    return any((parte_chave := chave_texto(parte)) and parte_chave in aceitos for parte in partes)


def _reconhecer_sem_id(sem_id: list[ArquivoLocal], pendentes: list[Faixa]) -> dict[str, str]:
    """``{id_remoto: caminho}`` por ISRC, senão título E artista.

    Igual aos irmãos: um arquivo só casa uma faixa, desempate pela
    ordem dos caminhos, título sozinho nunca basta.
    """
    por_isrc: dict[str, list[ArquivoLocal]] = {}
    por_titulo: dict[str, list[ArquivoLocal]] = {}
    for arquivo in sorted(sem_id, key=lambda a: a.caminho):
        if arquivo.isrc:
            por_isrc.setdefault(arquivo.isrc.strip().upper(), []).append(arquivo)
        titulo = chave_texto(arquivo.titulo)
        if titulo:
            por_titulo.setdefault(titulo, []).append(arquivo)
    usados: set[str] = set()
    casados: dict[str, str] = {}
    for faixa in pendentes:
        escolhido: ArquivoLocal | None = None
        isrc = (faixa.isrc or "").strip().upper()
        if isrc:
            escolhido = next(
                (a for a in por_isrc.get(isrc, []) if a.caminho not in usados),
                None,
            )
        if escolhido is None:
            aceitos = {
                chave
                for chave in (
                    chave_texto(faixa.artista),
                    chave_texto(faixa.artista_album),
                    *(chave_texto(a) for a in faixa.artistas),
                )
                if chave
            }
            for candidato in sorted(por_titulo.get(chave_texto(faixa.titulo), []), key=lambda a: a.caminho):
                if candidato.caminho in usados:
                    continue
                if aceitos and _artista_confere(candidato.artista, aceitos):
                    escolhido = candidato
                    break
        if escolhido is not None:
            casados[faixa.id] = escolhido.caminho
            usados.add(escolhido.caminho)
    return casados


def diff_sync(
    colecao: list[Faixa],
    locais: list[ArquivoLocal],
    *,
    satisfaz: Any = None,
) -> DiffSync:
    """A baixar (faltantes na pasta), órfãs e já sincronizadas.

    ``satisfaz(caminho)`` é a política de reuso do downloader:
    presença do ID evita arquivamento, mas prévia de 30s (ou MP3 de
    fallback com ``--no-fallback``) não dispensa o download completo
    (review devin PR #21). Sem a função, presença basta.
    """
    ids_colecao = {f.id for f in colecao}
    com_id: dict[str, list[ArquivoLocal]] = {}
    sem_id: list[ArquivoLocal] = []
    for arquivo in locais:
        if arquivo.deezer_id:
            com_id.setdefault(arquivo.deezer_id, []).append(arquivo)
        else:
            sem_id.append(arquivo)

    def _satisfaz(caminho: str) -> bool:
        if satisfaz is None:
            return True
        try:
            return bool(satisfaz(caminho))
        except Exception:
            return False

    pendentes = [f for f in colecao if not any(_satisfaz(a.caminho) for a in com_id.get(f.id, []))]
    reconhecidas = _reconhecer_sem_id(sem_id, pendentes)
    diff = DiffSync(reconhecidas=reconhecidas, sem_id=sem_id)
    for faixa in colecao:
        presente_ok = any(_satisfaz(a.caminho) for a in com_id.get(faixa.id, []))
        reconhecida_ok = faixa.id in reconhecidas and _satisfaz(reconhecidas[faixa.id])
        if presente_ok or reconhecida_ok:
            diff.sincronizadas.append(faixa)
        else:
            diff.a_baixar.append(faixa)
    diff.orfas = [
        arquivo
        for deezer_id in sorted(com_id)
        if deezer_id not in ids_colecao
        for arquivo in com_id[deezer_id]
    ]
    return diff


def _chave_colisao(nome: str) -> str:
    return unicodedata.normalize("NFC", nome).casefold()


def mover_orfa(pasta: str, caminho: str, ocupados: set[str] | None = None) -> bool:
    """Move órfã + ``.lrc``/``.ttml`` p/ ``_removidas/``; nada é apagado.

    Um nome-base livre p/ o conjunto (áudio e sidecars juntos, senão
    a letra se perde do áudio); colisão ganha sufixo ``(2)``, nunca
    sobrescreve o que já foi arquivado.
    """
    destino_dir = os.path.join(pasta, PASTA_REMOVIDAS)
    origens = [
        origem
        for origem in (
            caminho,
            os.path.splitext(caminho)[0] + ".lrc",
            os.path.splitext(caminho)[0] + ".ttml",
        )
        if os.path.isfile(origem)
    ]
    if not origens:
        return True
    try:
        os.makedirs(destino_dir, exist_ok=True)
    except OSError:
        return False
    base = os.path.splitext(os.path.basename(caminho))[0]
    extensoes = [os.path.splitext(origem)[1] for origem in origens]
    candidato = base
    numero = 2
    while True:
        nomes = [candidato + ext for ext in extensoes]
        if ocupados is not None:
            livre = all(_chave_colisao(nome) not in ocupados for nome in nomes)
        else:
            livre = all(not os.path.exists(os.path.join(destino_dir, nome)) for nome in nomes)
        if livre:
            break
        candidato = f"{base} ({numero})"
        numero += 1
    if ocupados is not None:
        ocupados.update(_chave_colisao(nome) for nome in nomes)
    ok = True
    for origem, nome in zip(origens, nomes, strict=True):
        try:
            shutil.move(origem, os.path.join(destino_dir, nome))
        except OSError:
            ok = False
    return ok


def ocupados_removidas(pasta: str) -> set[str]:
    try:
        return {_chave_colisao(nome) for nome in os.listdir(os.path.join(pasta, PASTA_REMOVIDAS))}
    except OSError:
        return set()


def limpar_pastas_vazias(pasta: str) -> None:
    """Subpastas esvaziadas pela remoção somem; a pasta da coleção fica."""
    for raiz, subpastas, _arquivos in os.walk(pasta, topdown=False):
        for nome in subpastas:
            if nome in _PASTAS_IGNORADAS:
                continue
            caminho = os.path.join(raiz, nome)
            try:
                if not os.listdir(caminho):
                    os.rmdir(caminho)
            except OSError:
                continue


# ---------------------------------------------------------------- import


@dataclass
class EntradaImport:
    titulo: str = ""
    artista: str = ""
    album: str = ""
    isrc: str = ""
    deezer_id: str = ""
    bruto: str = ""

    def nome(self) -> str:
        return nome_faixa(self.titulo or self.bruto, self.artista)


@dataclass
class ResultadoImport:
    nome: str
    entradas: list[EntradaImport] = field(default_factory=list)
    origem: str = "arquivo"


def _texto(valor: Any) -> str:
    return str(valor or "").strip()


def _entrada_de_item(item: Any) -> EntradaImport | None:
    if isinstance(item, str):
        return _entrada_de_linha(item)
    if not isinstance(item, dict):
        return None
    # Spotify: {"track": {"name": ..., "artists": [{"name": ...}],
    # "external_ids": {"isrc": ...}, "album": {"name": ...}}}
    faixa = item.get("track") if isinstance(item.get("track"), dict) else None
    if faixa is not None:
        artistas = faixa.get("artists") if isinstance(faixa.get("artists"), list) else []
        album = faixa.get("album") if isinstance(faixa.get("album"), dict) else {}
        externos = faixa.get("external_ids") if isinstance(faixa.get("external_ids"), dict) else {}
        return EntradaImport(
            titulo=_texto(faixa.get("name") or faixa.get("title")),
            artista=_texto(artistas[0].get("name")) if artistas and isinstance(artistas[0], dict) else "",
            album=_texto(album.get("name")),
            isrc=_texto(externos.get("isrc") or faixa.get("isrc")).upper(),
        )
    # ListenBrainz (listens): {"track_metadata": {...}}
    meta = item.get("track_metadata") if isinstance(item.get("track_metadata"), dict) else None
    if meta is not None:
        return EntradaImport(
            titulo=_texto(meta.get("track_name")),
            artista=_texto(meta.get("artist_name")),
            album=_texto(meta.get("release_name")),
            isrc=_texto(meta.get("isrc")).upper(),
        )
    artista_bruto = (
        item.get("artist")
        or item.get("artists")
        or item.get("creator")
        or item.get("Artist Name(s)")
        or item.get("artist_name")
        or item.get("artista")
        or ""
    )
    if isinstance(artista_bruto, dict):
        artista = _texto(artista_bruto.get("name") or artista_bruto.get("nome"))
    elif isinstance(artista_bruto, list):
        primeiro = artista_bruto[0] if artista_bruto else ""
        artista = _texto(primeiro.get("name")) if isinstance(primeiro, dict) else _texto(primeiro)
    else:
        artista = _texto(artista_bruto)
    if "," in artista and "Artist Name(s)" in item:
        artista = artista.split(",")[0].strip()
    album_bruto = item.get("album") or item.get("Album Name") or item.get("release_name") or ""
    album = (
        _texto(album_bruto.get("title") or album_bruto.get("name"))
        if isinstance(album_bruto, dict)
        else _texto(album_bruto)
    )
    url = _texto(item.get("url") or item.get("link"))
    deezer_id = ""
    if url and "deezer." in url:
        achado = re.search(r"/track/(\d+)", url)
        deezer_id = achado.group(1) if achado else ""
    if (
        not deezer_id
        and _texto(item.get("id")).isdecimal()
        and ("titulo" in item or "artista" in item or item.get("service") == "deezer")
    ):
        # Manifesto antigo do deezer: id é do Deezer. ID de outra
        # plataforma (Spotify etc.) nunca vira ID do Deezer.
        deezer_id = _texto(item.get("id"))
    entrada = EntradaImport(
        titulo=_texto(
            item.get("title")
            or item.get("name")
            or item.get("Track Name")
            or item.get("track_name")
            or item.get("titulo")
        ),
        artista=artista,
        album=album,
        isrc=_texto(item.get("isrc") or item.get("ISRC")).upper(),
        deezer_id=deezer_id,
        bruto=url,
    )
    return entrada if (entrada.titulo or entrada.deezer_id or entrada.isrc) else None


_SEP_LINHA = re.compile(r"\s*(?:\s–\s|\s-\s|:\s|\s\|\s)\s*")


def _entrada_de_linha(linha: str) -> EntradaImport | None:
    texto = (linha or "").strip()
    if not texto or texto.startswith("#"):
        return None
    if texto.isdecimal():
        return EntradaImport(deezer_id=texto, bruto=texto)
    if "deezer." in texto:
        achado = re.search(r"/track/(\d+)", texto)
        if achado:
            return EntradaImport(deezer_id=achado.group(1), bruto=texto)
    partes = _SEP_LINHA.split(texto, maxsplit=1)
    if len(partes) == 2 and partes[0].strip() and partes[1].strip():
        return EntradaImport(titulo=partes[1].strip(), artista=partes[0].strip(), bruto=texto)
    return EntradaImport(titulo=texto, bruto=texto)


def _parse_json(caminho: str, nome_padrao: str) -> ResultadoImport:
    with open(caminho, encoding="utf-8", errors="ignore") as fh:
        dados = json.load(fh)
    nome = nome_padrao
    origem = "arquivo"
    itens: Any = dados
    if isinstance(dados, dict):
        if dados.get("format") == FORMATO_MANIFESTO or dados.get("formato") == FORMATO_MANIFESTO:
            versao = dados.get("version", dados.get("versao", VERSAO_MANIFESTO))
            try:
                versao_int = int(str(versao))
            except (TypeError, ValueError):
                versao_int = VERSAO_MANIFESTO
            if versao_int > VERSAO_MANIFESTO:
                raise DeezerUltraError(
                    f"manifesto Ultra Playlist v{versao_int} não suportado (este programa lê até v1)"
                )
            nome = _texto(dados.get("name") or dados.get("nome") or dados.get("titulo")) or nome
            servico = _texto(dados.get("service") or dados.get("origem"))
            origem = f"Ultra Playlist v{versao_int}" + (f" ({servico})" if servico else "")
            itens = dados.get("tracks") or dados.get("faixas") or []
        elif isinstance(dados.get("playlist"), dict):
            # ListenBrainz JSPF
            playlist = dados["playlist"]
            nome = _texto(playlist.get("title")) or nome
            origem = "ListenBrainz"
            itens = playlist.get("track") or []
        elif isinstance(dados.get("payload"), dict) and "listens" in dados["payload"]:
            origem = "ListenBrainz"
            itens = dados["payload"].get("listens") or []
        elif "items" in dados:
            itens = dados.get("items") or []
        elif "tracks" in dados:
            itens = dados.get("tracks") or []
            if isinstance(itens, dict):
                itens = itens.get("items") or itens.get("data") or []
        elif "faixas" in dados:
            itens = dados.get("faixas") or []
        elif "track" in dados:
            itens = dados.get("track") or []
        else:
            itens = [dados]
    if not isinstance(itens, list):
        raise DeezerUltraError("JSON sem lista de faixas reconhecível")
    entradas: list[EntradaImport] = []
    vistos_listen: set[tuple[str, str]] = set()
    for item in itens:
        entrada = _entrada_de_item(item)
        if entrada is None:
            continue
        if isinstance(item, dict) and isinstance(item.get("track_metadata"), dict):
            chave = (chave_texto(entrada.artista), chave_texto(entrada.titulo))
            if chave in vistos_listen:
                continue  # histórico de escutas repete a mesma faixa
            vistos_listen.add(chave)
        entradas.append(entrada)
    return ResultadoImport(nome=nome, entradas=entradas, origem=origem)


_COLUNAS = {
    "titulo": ("title", "track", "track name", "track_name", "song", "song name", "name", "titulo", "título"),
    "artista": (
        "artist",
        "artists",
        "artist name",
        "artist_name",
        "artist name(s)",
        "performer",
        "track artist",
        "artista",
        "creator",
    ),
    "album": ("album", "album name", "album_name", "release", "release_name", "álbum"),
    "isrc": ("isrc",),
    "id": ("id", "deezer_id", "track id"),
    "url": ("url", "link", "track url"),
}


def _parse_csv(caminho: str, nome_padrao: str) -> ResultadoImport:
    with open(caminho, encoding="utf-8", errors="ignore", newline="") as fh:
        amostra = fh.read(4096)
    separador = ","
    for candidato in ("\t", ";", ","):
        if amostra.count(candidato) > amostra.count(separador):
            separador = candidato
    entradas: list[EntradaImport] = []
    with open(caminho, encoding="utf-8", errors="ignore", newline="") as fh:
        leitor = csv.reader(fh, delimiter=separador)
        linhas = [linha for linha in leitor if any(celula.strip() for celula in linha)]
    if not linhas:
        return ResultadoImport(nome=nome_padrao, entradas=[], origem="arquivo")
    cabecalho = [celula.strip().lower() for celula in linhas[0]]
    colunas: dict[str, int] = {}
    for campo, nomes in _COLUNAS.items():
        for nome_coluna in nomes:
            if nome_coluna in cabecalho:
                colunas[campo] = cabecalho.index(nome_coluna)
                break
    if "titulo" in colunas or "isrc" in colunas or "id" in colunas:
        for linha in linhas[1:]:

            def celula(campo: str, linha: list[str] = linha) -> str:
                indice = colunas.get(campo)
                return linha[indice].strip() if indice is not None and indice < len(linha) else ""

            artista = celula("artista")
            coluna_artista = cabecalho[colunas["artista"]] if "artista" in colunas else ""
            if "," in artista and (separador != "," or coluna_artista == "artist name(s)"):
                # Exportify lista vários artistas separados por vírgula;
                # o matching usa o principal, igual aos irmãos.
                artista = artista.split(",")[0].strip()
            entrada = EntradaImport(
                titulo=celula("titulo"),
                artista=artista,
                album=celula("album"),
                isrc=celula("isrc").upper(),
                deezer_id=celula("id") if celula("id").isdecimal() else "",
                bruto=celula("url"),
            )
            if entrada.bruto and "deezer." in entrada.bruto and not entrada.deezer_id:
                achado = re.search(r"/track/(\d+)", entrada.bruto)
                entrada.deezer_id = achado.group(1) if achado else ""
            if entrada.titulo or entrada.deezer_id or entrada.isrc:
                entradas.append(entrada)
    else:
        # Sem cabeçalho reconhecido: "Artista,Título" ou linha única.
        for linha in linhas:
            celulas = [celula.strip() for celula in linha if celula.strip()]
            if len(celulas) >= 2:
                entradas.append(EntradaImport(titulo=celulas[1], artista=celulas[0]))
            elif celulas:
                entrada_linha = _entrada_de_linha(celulas[0])
                if entrada_linha is not None:
                    entradas.append(entrada_linha)
    return ResultadoImport(nome=nome_padrao, entradas=entradas, origem="arquivo")


def _parse_txt(caminho: str, nome_padrao: str) -> ResultadoImport:
    entradas: list[EntradaImport] = []
    with open(caminho, encoding="utf-8", errors="ignore") as fh:
        for linha in fh:
            entrada = _entrada_de_linha(linha)
            if entrada is not None:
                entradas.append(entrada)
    return ResultadoImport(nome=nome_padrao, entradas=entradas, origem="arquivo")


def ler_playlist_import(caminho: str) -> ResultadoImport:
    """Arquivo TXT/CSV/JSON -> entradas normalizadas (ordem da origem)."""
    if not os.path.isfile(caminho):
        raise DeezerUltraError(f"arquivo de playlist não encontrado: {caminho}")
    nome_padrao = os.path.splitext(os.path.basename(caminho))[0] or "Playlist"
    extensao = os.path.splitext(caminho)[1].lower()
    try:
        if extensao == ".json":
            resultado = _parse_json(caminho, nome_padrao)
        elif extensao == ".csv":
            resultado = _parse_csv(caminho, nome_padrao)
        elif extensao in (".txt", ".text", ".m3u", ".m3u8", ""):
            resultado = _parse_txt(caminho, nome_padrao)
        else:
            with open(caminho, encoding="utf-8", errors="ignore") as fh:
                cabeca = fh.read(512)
            if cabeca.lstrip().startswith(("{", "[")):
                resultado = _parse_json(caminho, nome_padrao)
            elif any(sep in cabeca for sep in (",", "\t", ";")):
                resultado = _parse_csv(caminho, nome_padrao)
            else:
                resultado = _parse_txt(caminho, nome_padrao)
    except DeezerUltraError:
        raise
    except (OSError, ValueError) as exc:
        raise DeezerUltraError(f"não consegui ler a playlist: {exc}") from exc
    if not resultado.entradas:
        raise DeezerUltraError(f"nenhuma faixa válida em {os.path.basename(caminho)}")
    return resultado


def similaridade(a: str, b: str) -> float:
    """0..1: rapidfuzz se instalado (extra speed), senão difflib."""
    if not a or not b:
        return 0.0  # chave vazia nunca é correspondência
    try:
        from rapidfuzz import fuzz  # type: ignore[import-not-found]

        return float(fuzz.ratio(a, b)) / 100.0
    except Exception:
        import difflib

        return difflib.SequenceMatcher(None, a, b).ratio()


@dataclass
class MatchImport:
    entrada: EntradaImport
    posicao: int
    resultado: ResultadoBusca | None = None
    faixa: Faixa | None = None
    score: float = 0.0
    via: str = ""  # id | isrc | fuzzy | duvida | sem-match
    erro: str = ""

    @property
    def casada(self) -> bool:
        return self.resultado is not None or self.faixa is not None

    def deezer_id(self) -> str:
        if self.faixa is not None:
            return self.faixa.id
        return self.resultado.id if self.resultado is not None else ""

    def nome_resultado(self) -> str:
        if self.faixa is not None:
            return nome_faixa(self.faixa.titulo, self.faixa.artista, self.faixa.explicita)
        if self.resultado is not None:
            return nome_faixa(self.resultado.titulo, self.resultado.artista, self.resultado.explicita)
        return ""


def _melhor_fuzzy(
    entrada: EntradaImport, candidatos: list[ResultadoBusca]
) -> tuple[ResultadoBusca | None, float]:
    alvo = chave_texto(f"{entrada.artista} {entrada.titulo}")
    melhor: ResultadoBusca | None = None
    melhor_score = 0.0
    for candidato in candidatos:
        score = similaridade(alvo, chave_texto(f"{candidato.artista} {candidato.titulo}"))
        if score > melhor_score:
            melhor, melhor_score = candidato, score
    return melhor, melhor_score


def casar_entrada(cliente: Any, entrada: EntradaImport, posicao: int) -> MatchImport:
    """ID direto -> ISRC exato -> fuzzy (limiares decididos no CLI).

    Devolve também a dúvida (60-75) com o melhor candidato: quem
    chama pergunta, aceita com ``--auto`` ou pula sem terminal.
    """
    match = MatchImport(entrada=entrada, posicao=posicao)
    try:
        if entrada.deezer_id:
            match.faixa = cliente.faixa(entrada.deezer_id)
            match.score, match.via = 1.0, "id"
            return match
        if entrada.isrc:
            for candidato in cliente.buscar(entrada.isrc, "track", 5):
                isrc_candidato = (candidato.isrc or "").strip().upper()
                if not isrc_candidato:
                    # Busca nem sempre traz ISRC: confirma na faixa
                    # antes de aceitar como exato (nunca por fé).
                    try:
                        isrc_candidato = (cliente.faixa(candidato.id).isrc or "").strip().upper()
                    except Exception:
                        continue
                if isrc_candidato == entrada.isrc:
                    match.resultado, match.score, match.via = candidato, 1.0, "isrc"
                    return match
        termo = f"{entrada.artista} {entrada.titulo}".strip()
        if not termo:
            match.via = "sem-match"
            return match
        candidato, score = _melhor_fuzzy(entrada, cliente.buscar(termo, "track", 5))
        match.score = score
        if candidato is not None and score >= LIMIAR_ACEITA:
            match.resultado, match.via = candidato, "fuzzy"
        elif candidato is not None and score >= LIMIAR_PERGUNTA:
            match.resultado, match.via = candidato, "duvida"
        else:
            match.via = "sem-match"
    except Exception as exc:  # uma entrada quebrada não derruba o lote
        match.erro = str(exc)
        match.via = "sem-match"
    return match


# ---------------------------------------------------------------- export


def manifesto_v1(nome: str, faixas: list[dict[str, str]]) -> dict[str, Any]:
    """Payload Ultra Playlist v1, igual qobuz/tidal (só metadados)."""
    from deezer_dl.nucleo.explicito import limpar_marcador

    tracks: list[dict[str, str]] = []
    for faixa in faixas:
        titulo = limpar_marcador(_texto(faixa.get("title") or faixa.get("titulo")))
        if not titulo:
            continue
        track: dict[str, str] = {
            "title": titulo,
            "artist": _texto(faixa.get("artist") or faixa.get("artista")),
        }
        isrc = _texto(faixa.get("isrc")).upper()
        if isrc:
            track["isrc"] = isrc
        album = limpar_marcador(_texto(faixa.get("album")))
        if album:
            track["album"] = album
        tracks.append(track)
    return {
        "format": FORMATO_MANIFESTO,
        "version": VERSAO_MANIFESTO,
        "service": "deezer",
        "name": nome or "Playlist",
        "tracks": tracks,
    }


def gravar_manifesto(caminho: str, payload: dict[str, Any], *, force: bool) -> None:
    """Grava o manifesto; ``force`` sobrescreve sem prompt, atômico.

    Sem ``force``, destino existente é erro (nunca sobrescreve em
    silêncio). Repetir com o mesmo payload gera os mesmos bytes
    (idempotente).
    """
    destino = os.path.abspath(os.path.expanduser(caminho))
    pai = os.path.dirname(destino)
    os.makedirs(pai, exist_ok=True)
    conteudo = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if not force:
        try:
            descritor = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise DeezerUltraError(f"destino já existe: {caminho} (use --force)") from None
        try:
            with os.fdopen(descritor, "wb") as saida:
                saida.write(conteudo)
                saida.flush()
                os.fsync(saida.fileno())
        except BaseException:
            try:
                os.unlink(destino)
            except OSError:
                pass
            raise
        return
    descritor, temporario = tempfile.mkstemp(prefix=".ultra-playlist-", dir=pai)
    try:
        if os.name == "posix":
            os.fchmod(descritor, 0o600)
        with os.fdopen(descritor, "wb") as saida:
            saida.write(conteudo)
            saida.flush()
            os.fsync(saida.fileno())
        os.replace(temporario, destino)
    except BaseException:
        try:
            os.unlink(temporario)
        except OSError:
            pass
        raise


# --- fronteira async: scan/parse/matching/disco fora do laço ------


async def escanear_pasta_async(pasta: str) -> list[ArquivoLocal]:
    """Varredura+tags da coleção fora do laço, ordem preservada."""
    return await em_fio(escanear_pasta, pasta, categoria="scan")


async def ler_playlist_import_async(caminho: str) -> ResultadoImport:
    """Parse TXT/CSV/JSON fora do laço, ordem da origem intacta."""
    return await em_fio(ler_playlist_import, caminho, categoria="scan")


async def casar_entrada_async(cliente: Any, entrada: EntradaImport, posicao: int) -> MatchImport:
    """``casar_entrada`` pelo cliente async, mesma ordem de decisão.

    O lote casa em paralelo limitado pelo chamador
    (``mapa_limitado``), com resultados na ordem das entradas.
    Sobrescrita sync legada do cliente continua mandando.
    """
    match = MatchImport(entrada=entrada, posicao=posicao)
    try:
        if entrada.deezer_id:
            match.faixa = await chamar_metodo_async(cliente, "faixa", entrada.deezer_id)
            match.score, match.via = 1.0, "id"
            return match
        if entrada.isrc:
            for candidato in await chamar_metodo_async(cliente, "buscar", entrada.isrc, "track", 5):
                isrc_candidato = (candidato.isrc or "").strip().upper()
                if not isrc_candidato:
                    try:
                        faixa_candidata = await chamar_metodo_async(cliente, "faixa", candidato.id)
                        isrc_candidato = (faixa_candidata.isrc or "").strip().upper()
                    except Exception:
                        continue
                if isrc_candidato == entrada.isrc:
                    match.resultado, match.score, match.via = candidato, 1.0, "isrc"
                    return match
        termo = f"{entrada.artista} {entrada.titulo}".strip()
        if not termo:
            match.via = "sem-match"
            return match
        candidatos = await chamar_metodo_async(cliente, "buscar", termo, "track", 5)
        candidato, score = _melhor_fuzzy(entrada, candidatos)
        match.score = score
        if candidato is not None and score >= LIMIAR_ACEITA:
            match.resultado, match.via = candidato, "fuzzy"
        elif candidato is not None and score >= LIMIAR_PERGUNTA:
            match.resultado, match.via = candidato, "duvida"
        else:
            match.via = "sem-match"
    except Exception as exc:  # uma entrada quebrada não derruba o lote
        match.erro = str(exc)
        match.via = "sem-match"
    return match


async def gravar_manifesto_async(caminho: str, payload: dict[str, Any], *, force: bool) -> None:
    """Gravação atômica do manifesto fora do laço."""
    await em_fio(gravar_manifesto, caminho, payload, force=force, categoria="escrita")


async def mover_orfa_async(pasta: str, caminho: str, ocupados: set[str] | None = None) -> bool:
    """Mover órfã p/ ``_removidas`` fora do laço."""
    return await em_fio(mover_orfa, pasta, caminho, ocupados, categoria="escrita")


async def limpar_pastas_vazias_async(pasta: str) -> None:
    """Limpeza de pastas vazias do sync fora do laço."""
    await em_fio(limpar_pastas_vazias, pasta)
