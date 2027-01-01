"""Marcador de explícito único (🅴), igual ao qobuz.

O símbolo vem do ultra-core (``marcador_explicito``); aqui só a
regra local fina: o 🅴 é **sempre o último token** de toda saída
(filename, TITLE/TITLESORT, busca, tracklist/booklet, organize,
retroativos, inspect, terminal e playlists), independente de
template customizado, de onde ``{explicit}`` esteja nele ou de
sufixo depois do título (versão/ISRC/ID/qualidade). Marcador
legado em qualquer posição (``🅴``/``[E]`` vindos da API ou de
gravação antiga) é dedup e move para o fim; faixa limpa não leva
marcador em posição nenhuma. A saída é sempre ``🅴``, nunca
``[E]``: ``[E]`` só é reconhecido como legado de entrada, para
dedup/mover/remover e para achar o arquivo antigo.

Advisory completo igual aos irmãos: ``EXPLICIT=1``,
``ITUNESADVISORY=1`` (átomo nativo ``rtng`` no M4A) e
``RATING=Explicit``. Leitura de arquivo existente aceita qualquer
um deles como prova (inclusive ``rtng`` de outro programa, que a
leitura de tags expõe como ``itunesadvisory``); valor limpo
explícito (``0``/``Clean``/``rtng=2``) é prova de não explícita e
ausência/desconhecido é ``None`` -- nunca apaga nem inventa.
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Mapping
from typing import Any

try:
    from ultra_core.biblioteca.nomes import marcador_explicito as _marcador_nucleo

    MARCADOR = _marcador_nucleo(True)
except Exception:  # núcleo antigo sem o helper: mesmo símbolo do qobuz
    MARCADOR = "\U0001f174"

# Advisory gravado quando explícita (ordem canônica dos irmãos).
ADVISORY_EXPLICITO: dict[str, str] = {
    "EXPLICIT": "1",
    "ITUNESADVISORY": "1",
    "RATING": "Explicit",
}
CHAVES_ADVISORY = tuple(ADVISORY_EXPLICITO)

_SIMBOLO = r"(?:\U0001f174|\[\s*e\s*\]|［\s*ｅ\s*］)"
# Marcador conhecido em qualquer posição: no fim ou antes de um
# sufixo (``X 🅴 (Remix)``, ``X [E] [FLAC]``, ``X 🅴 [123]``) ou de
# separador de template colado (``{track_title}-[{isrc}]`` renderiza
# ``X 🅴-[ISRC]``, ``{track_title}_{isrc}`` pode renderizar
# ``X🅴_US...``). Só token solto: seguido de espaço/fim/fecho,
# precedido de espaço e seguido de pontuação separadora, ou colado
# a separador seguido de sufixo. Símbolo colado numa palavra
# (``X🅴Y``) é conteúdo do título, não marcador; ``[Encore]`` e
# ``(Explicit)`` são texto e ficam.
_MARCADOR_TOKEN = re.compile(
    r"(?:\s*" + _SIMBOLO + r")+(?=\s|$|[)\]）］])"
    r"|(?:\s+" + _SIMBOLO + r")+(?=[\-–—_.,;:!?~])"
    r"|(?:" + _SIMBOLO + r")+(?=[\-_–—][A-Za-z0-9\[(（［])",
    re.IGNORECASE,
)
# Delimitador que só continha o marcador: ``(🅴)``/``[ 🅴 ]`` some junto.
_DELIMITADOR_SO_MARCADOR = re.compile(
    r"\s*(?:\(\s*" + _SIMBOLO + r"\s*\)|\[\s*" + _SIMBOLO + r"\s*\]"
    r"|\{\s*" + _SIMBOLO + r"\s*\}|（\s*" + _SIMBOLO + r"\s*）"
    r"|［\s*" + _SIMBOLO + r"\s*］)\s*",
    re.IGNORECASE,
)
_POSITIVOS = {"1", "true", "yes", "sim", "explicit", "explícita", "explicita"}
_NEGATIVOS = {"0", "false", "no", "não", "nao", "clean", "edited", "not explicit"}


def _base_sem_marcador(titulo: object) -> str:
    """Texto sem marcador em posição nenhuma (pode virar vazio)."""
    texto = str(titulo or "")
    while True:
        limpo = _DELIMITADOR_SO_MARCADOR.sub(" ", texto)
        if limpo == texto:
            break
        texto = limpo
    # Só o espaço adjacente ao marcador sai junto: espaçamento
    # personalizado do resto do nome é preservado.
    return _MARCADOR_TOKEN.sub("", texto).strip()


def limpar_marcador(titulo: object) -> str:
    """Título sem marcador (🅴/[E]) em qualquer posição.

    ``X 🅴 (Remix)``/``X [E] - Live``/repetidos viram ``X (Remix)``/
    ``X - Live``. Título que é só o marcador não vira vazio aqui
    (vazio nunca apaga valor existente); quem recoloca o marcador
    trata esse caso em :func:`titulo_com_marcador`.
    """
    texto = str(titulo or "").strip()
    return _base_sem_marcador(texto) or texto


def tem_marcador(titulo: object) -> bool:
    """True se há marcador conhecido em qualquer posição (token solto)."""
    return bool(_MARCADOR_TOKEN.search(str(titulo or "")))


def titulo_com_marcador(titulo: object, explicita: bool | None) -> str:
    """Exatamente um 🅴 como último token se explícita; nenhum se não.

    Marcador existente em qualquer posição sai e volta uma vez só,
    no fim, depois de qualquer sufixo. Limpa (``False``) perde o
    marcador de qualquer posição. Desconhecida (``None``, catálogo
    sem prova) também não marca -- símbolo da API sozinho não
    inventa explícito; superfície cuja única prova é o marcador do
    próprio arquivo passa ``True`` explicitamente.
    """
    base = _base_sem_marcador(titulo)
    if explicita:
        return f"{base} {MARCADOR}" if base else MARCADOR
    # Só-marcador sem prova/limpo: o texto original fica (vazio
    # nunca apaga); com base de verdade, ela sai limpa.
    return base or str(titulo or "").strip()


# Nome de arquivo (stem, sem extensão) segue a mesma forma: o 🅴 é
# o último token do nome, antes da extensão que quem chama põe.
nome_com_marcador = titulo_com_marcador


def variantes_nome(nome: str) -> list[str]:
    """Nome esperado e variantes só-marcador legadas, sem repetir.

    Além de sem/🅴 final/``[E]`` final, o marcador inserido em cada
    fronteira de token do nome base: template antigo com sufixo
    depois do ``{explicit}`` (``01. Um 🅴 [FLAC]``/``01. Um [E]
    [123]``) continua achável como existente. Variante alternativa
    só vale com identidade provada (quem chama garante), então
    fronteira a mais não rouba homônimo.
    """
    base = _base_sem_marcador(nome)
    if not base:
        return [nome] if nome else []
    variantes = [nome, base, f"{base} {MARCADOR}", f"{base} [E]"]
    for fronteira in re.finditer(r"\s+", base):
        antes, depois = base[: fronteira.start()], base[fronteira.end() :]
        if antes and depois:
            variantes.append(f"{antes} {MARCADOR} {depois}")
            variantes.append(f"{antes} [E] {depois}")
    for fronteira in re.finditer(r"(?=[\-_–—][A-Za-z0-9\[(（［])", base):
        antes, depois = base[: fronteira.start()], base[fronteira.start() :]
        if antes.strip() and depois:
            variantes.append(f"{antes} {MARCADOR}{depois}")
            variantes.append(f"{antes} [E]{depois}")
            variantes.append(f"{antes}{MARCADOR}{depois}")
    return list(dict.fromkeys(v for v in variantes if v))


def _valores(tags: Mapping[str, Any], chave: str) -> list[str]:
    bruto = tags.get(chave)
    if bruto is None:
        bruto = tags.get(chave.lower())
    if bruto is None:
        return []
    if isinstance(bruto, (list, tuple)):
        return [str(v).strip() for v in bruto if str(v).strip()]
    texto = str(bruto).strip()
    return [texto] if texto else []


def advisory_de_tags(tags: Mapping[str, Any]) -> bool | None:
    """Tri-state do advisory gravado (EXPLICIT/ITUNESADVISORY/RATING).

    Qualquer prova positiva vence; sem ela, valor limpo explícito
    (``0``/``Clean``/``rtng=2`` via ``itunesadvisory``) prova não
    explícita; ausência é ``None`` (desconhecido, não apaga nada).
    """
    negativo = False
    for chave in ("EXPLICIT", "ITUNESADVISORY", "RATING", "EXPLICIT_LYRICS"):
        for valor in _valores(tags, chave):
            texto = valor.strip().lower()
            # RATING numérico é avaliação em estrelas de outro
            # programa, não advisory: só texto Explicit/Clean prova.
            if chave == "RATING" and texto not in ("explicit", "clean"):
                continue
            if texto in _POSITIVOS:
                return True
            if texto in _NEGATIVOS or (chave == "ITUNESADVISORY" and texto == "2"):
                negativo = True
    return False if negativo else None


def avaliacoes_rating(valores: object) -> list[str]:
    """Valores de ``RATING`` que são avaliação do usuário (estrelas).

    Advisory é só ``Explicit``/``Clean``; qualquer outro valor
    (``5``, ``4.5``, ``80``) é avaliação de outro programa e nunca
    pode ser sobrescrito/apagado pela reconciliação do advisory.
    """
    if valores is None:
        return []
    itens = valores if isinstance(valores, (list, tuple)) else [valores]
    return [
        str(v).strip()
        for v in itens
        if str(v).strip() and str(v).strip().lower() not in ("explicit", "clean")
    ]


def explicito_de_status(valor: object) -> bool | None:
    """Status ``explicit_content_*`` do Deezer: 1 explícito, 0/3 limpo.

    Enum documentado da API pública (0 não explícito, 1 explícito,
    2 desconhecido, 3 editado/limpo, 4 parcialmente explícito --
    álbum, 5/6/7 sem conselho): só 1/4 afirmam explícito e só 0/3
    afirmam limpo; o resto degrada p/ ``None`` sem marcar.
    """
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, dict):
        # Gateway pode aninhar o status; só chave de letra conhecida.
        for chave in ("EXPLICIT_LYRICS_STATUS", "explicit_lyrics_status", "LYRICS_STATUS"):
            if chave in valor:
                return explicito_de_status(valor[chave])
        return None
    texto = str(valor).strip().lower() if valor not in (None, "") else ""
    if texto in ("1", "4", "true", "explicit"):
        return True
    if texto in ("0", "3", "false", "clean", "edited", "not explicit"):
        return False
    return None


def combinar_explicito(*valores: bool | None) -> bool | None:
    """Primeira prova na ordem dada; ``None`` não apaga prova alheia."""
    for valor in valores:
        if valor is not None:
            return valor
    return None


_TRAVA_RENOMEIO = threading.Lock()


def renomear_so_marcador(caminho: str, explicita: bool | None, *, dry_run: bool = False) -> tuple[str, str]:
    """Renomeia só o marcador do nome; ``(novo_caminho, erro)``.

    Explícita: marcador legado em qualquer posição (``Um [E]
    [FLAC]``) move para o fim como um 🅴 só; limpa: marcador sai
    de qualquer posição. Sufixo depois do marcador fica antes dele.

    Proteções: desconhecido (``None``) não mexe; destino existente
    (inclusive variante só de caixa/Unicode) nunca é sobrescrito;
    sidecars ``.lrc``/``.ttml`` do mesmo tronco acompanham e as
    linhas dos ``playlist.m3u`` da coleção (pasta e ancestrais que
    listam o caminho relativo) são atualizadas. A verificação de
    colisão e todos os movimentos são serializados (workers de
    ``tags`` em paralelo não convergem p/ o mesmo destino livre) e
    cada destino é reservado com criação exclusiva antes do
    movimento, p/ outro processo também enxergar o destino ocupado.
    Dry-run só devolve o destino planejado.
    """
    if explicita is None:
        return caminho, ""
    with _TRAVA_RENOMEIO:
        return _renomear_so_marcador(caminho, explicita, dry_run=dry_run)


def _renomear_so_marcador(caminho: str, explicita: bool, *, dry_run: bool) -> tuple[str, str]:
    pasta = os.path.dirname(caminho)
    nome, extensao = os.path.splitext(os.path.basename(caminho))
    novo_nome = titulo_com_marcador(nome, explicita)
    if novo_nome == nome:
        if not dry_run:
            # Retomada: nome já certo, mas a playlist pode ter ficado
            # para trás numa tentativa anterior; sincroniza variantes.
            avisos = []
            for variante in variantes_nome(nome):
                # Variante ainda em disco é outra gravação (versão
                # limpa x explícita): a entrada dela na playlist
                # não pode ser redirecionada p/ esta faixa.
                if variante != nome and not os.path.exists(os.path.join(pasta, variante + extensao)):
                    avisos.extend(atualizar_m3u_colecao(os.path.join(pasta, variante + extensao), caminho))
            if avisos:
                return caminho, "; ".join(avisos)
        return caminho, ""
    destino = os.path.join(pasta, novo_nome + extensao)
    # Colisão: qualquer entrada da pasta com a mesma chave dobrada
    # que não seja o próprio arquivo bloqueia (nunca sobrescrever).
    import unicodedata

    def _chave(texto: str) -> str:
        return unicodedata.normalize("NFC", texto).casefold()

    try:
        entradas = os.listdir(pasta or ".")
    except OSError:
        entradas = []
    for entrada in entradas:
        if _chave(entrada) == _chave(novo_nome + extensao) and entrada != os.path.basename(caminho):
            return caminho, f"renomear marcador: destino já existe: {destino}"
    if dry_run:
        return destino, ""
    pares: list[tuple[str, str]] = [(caminho, destino)]
    for entrada in entradas:
        tronco, ext = os.path.splitext(entrada)
        if tronco == nome and ext.lower() in (".lrc", ".ttml"):
            alvo = os.path.join(pasta, novo_nome + ext)
            if os.path.exists(alvo):
                return caminho, f"renomear marcador: destino já existe: {alvo}"
            pares.append((os.path.join(pasta, entrada), alvo))
    # Reserva exclusiva de cada destino: quem chegar depois (outro
    # worker já serializado, ou outro processo) vê o destino ocupado
    # em vez de sobrescrever no os.rename (POSIX substitui).
    reservas: list[str] = []
    feitos: list[tuple[str, str]] = []
    try:
        for _origem, alvo in pares:
            fd = os.open(alvo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            reservas.append(alvo)
        for origem, alvo in pares:
            # replace (não rename): no Windows rename não sobrescreve
            # nem a própria reserva; a reserva exclusiva é o que
            # impede outro processo de ocupar o destino antes.
            os.replace(origem, alvo)
            feitos.append((origem, alvo))
    except OSError as exc:
        reversao_incompleta: list[str] = []
        for origem, alvo in reversed(feitos):
            # Reversão sem sobrescrever: reserva exclusiva do nome
            # antigo; se outro processo recriou a origem, os dois
            # arquivos ficam e a falha é informada (nunca perda).
            try:
                fd = os.open(origem, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
            except OSError:
                reversao_incompleta.append(f"{origem} (mantido em {alvo})")
                continue
            try:
                os.replace(alvo, origem)
            except OSError:
                reversao_incompleta.append(f"{origem} (mantido em {alvo})")
                try:
                    os.remove(origem)
                except OSError:
                    pass
        if reversao_incompleta:
            return caminho, (
                f"renomear marcador: {exc}; reversão incompleta, "
                f"origem recriada preservada: {'; '.join(reversao_incompleta)}"
            )
        for alvo in reservas:
            if alvo not in {a for _o, a in feitos}:
                try:
                    os.remove(alvo)
                except OSError:
                    pass
        if isinstance(exc, FileExistsError):
            return caminho, f"renomear marcador: destino já existe: {exc.filename or destino}"
        return caminho, f"renomear marcador: {exc}"
    avisos = atualizar_m3u_colecao(caminho, destino)
    return destino, "; ".join(avisos)


_TRAVA_M3U = threading.Lock()


def atualizar_m3u_colecao(antigo: str, novo: str) -> list[str]:
    """Atualiza a entrada do arquivo nos ``playlist.m3u`` da coleção.

    A playlist pode morar na pasta da faixa ou num ancestral
    (multi-disco: M3U na raiz do álbum listando ``Disc 1/Faixa``):
    cada ancestral com ``playlist.m3u`` é conferido e só a linha que
    resolve exatamente p/ o caminho antigo (relativa àquele M3U) é
    trocada -- homônima de outra pasta não é tocada. Sobe no máximo
    alguns níveis p/ não varrer a biblioteca inteira. Devolve avisos
    de playlist que não deu p/ sincronizar com segurança.
    """
    avisos: list[str] = []
    with _TRAVA_M3U:
        pasta = os.path.dirname(os.path.abspath(novo))
        for _nivel in range(5):
            aviso = _atualizar_m3u_pasta(pasta, antigo, novo)
            if aviso:
                avisos.append(aviso)
            pai = os.path.dirname(pasta)
            if pai == pasta:
                break
            pasta = pai
    return avisos


def _identificar_codificacao_m3u(bruto: bytes, pasta: str) -> tuple[str, str] | None:
    """``(texto, codificação)`` de uma codificação única p/ o arquivo.

    UTF-8 válido manda. Senão CP1252 x CP932 são desempatados pelas
    entradas que existem em disco (playlist legada aponta p/ arquivos
    reais); empate fica no CP1252 do organizador. Nenhuma decodifica
    sem substituição -> ``None`` (não gravar híbrida nem mojibake).
    """
    corpo = bruto.removeprefix(b"\xef\xbb\xbf")
    try:
        return corpo.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    candidatos: list[tuple[int, int, str, str]] = []
    for prioridade, codificacao in enumerate(("cp1252", "cp932")):
        try:
            texto = corpo.decode(codificacao)
        except (UnicodeDecodeError, LookupError):
            continue
        pontos = 0
        for linha in re.split(r"\r\n|\r|\n", texto):
            entrada = linha.strip().replace("\\", "/")
            if entrada and not entrada.startswith("#"):
                if os.path.exists(os.path.join(pasta, entrada)):
                    pontos += 1
        candidatos.append((pontos, -prioridade, texto, codificacao))
    if not candidatos:
        return None
    candidatos.sort(reverse=True)
    _pontos, _prioridade, texto, codificacao = candidatos[0]
    return texto, codificacao


def _atualizar_m3u_pasta(pasta: str, antigo: str, novo: str) -> str:
    caminho_m3u = os.path.join(pasta, "playlist.m3u")
    try:
        with open(caminho_m3u, "rb") as fh:
            bruto = fh.read()
    except OSError:
        return ""
    rel_antigo = os.path.relpath(os.path.abspath(antigo), pasta)
    rel_novo = os.path.relpath(os.path.abspath(novo), pasta)
    if rel_antigo.startswith(".." + os.sep):
        return ""
    identificado = _identificar_codificacao_m3u(bruto, pasta)
    if identificado is None:
        return f"playlist não sincronizada (codificação ilegível): {caminho_m3u}"
    texto_m3u, codificacao = identificado
    # Terminadores CR, LF e CRLF preservados por linha.
    partes = re.split(r"(\r\n|\r|\n)", texto_m3u)
    mudou = False
    for indice in range(0, len(partes), 2):
        linha = partes[indice]
        if linha.strip().replace("\\", "/") != rel_antigo.replace(os.sep, "/"):
            continue
        separador = "/" if "/" in linha or "\\" in linha else os.sep
        partes[indice] = rel_novo.replace(os.sep, separador)
        mudou = True
    if not mudou:
        return ""
    novo_texto = "".join(partes)
    try:
        # Codificação original quando comporta o nome novo; senão o
        # arquivo inteiro transcodifica p/ UTF-8 (nunca híbrido).
        novo_bruto = novo_texto.encode(codificacao)
    except UnicodeEncodeError:
        novo_bruto = novo_texto.encode("utf-8")
        codificacao = "utf-8"
    if bruto.startswith(b"\xef\xbb\xbf") and codificacao == "utf-8":
        novo_bruto = b"\xef\xbb\xbf" + novo_bruto
    try:
        with open(caminho_m3u, "wb") as fh:
            fh.write(novo_bruto)
    except OSError as exc:
        return f"playlist não sincronizada ({exc}): {caminho_m3u}"
    return ""
