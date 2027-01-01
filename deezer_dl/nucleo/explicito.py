"""Marcador de explícito único (🅴), igual ao qobuz.

O símbolo vem do ultra-core (``marcador_explicito``); aqui só a
regra local fina: título/nome limpo sem marcador final repetido
(``🅴``/``[E]`` vindos da API ou de gravação antiga), exatamente um
🅴 quando a faixa é explícita e nenhum quando é limpa. Busca e
tracklist continuam mostrando ``[E]`` (superfície de texto dos
irmãos); filename, TITLE e TITLESORT usam o 🅴.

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

_MARCADOR_FINAL = re.compile(r"(?:\s*(?:\U0001f174|\[E\]))+\s*$", re.IGNORECASE)
_POSITIVOS = {"1", "true", "yes", "sim", "explicit", "explícita", "explicita"}
_NEGATIVOS = {"0", "false", "no", "não", "nao", "clean", "edited", "not explicit"}


def limpar_marcador(titulo: object) -> str:
    """Título sem marcador final (🅴/[E], repetido ou não)."""
    texto = str(titulo or "").strip()
    limpo = _MARCADOR_FINAL.sub("", texto).strip()
    # Título que é só o marcador não vira vazio (vazio nunca apaga).
    return limpo or texto


def tem_marcador(titulo: object) -> bool:
    texto = str(titulo or "").strip()
    return bool(texto) and limpar_marcador(texto) != texto


def titulo_com_marcador(titulo: object, explicita: bool | None) -> str:
    """Exatamente um 🅴 se explícita; limpo sem marcador se não."""
    limpo = limpar_marcador(titulo)
    if explicita and limpo:
        return f"{limpo} {MARCADOR}"
    return limpo


def variantes_nome(nome: str) -> list[str]:
    """Nome esperado e variantes só-marcador (🅴/[E]/sem), sem repetir."""
    base = limpar_marcador(nome)
    variantes = [nome, base, f"{base} {MARCADOR}", f"{base} [E]"]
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


def renomear_so_marcador(caminho: str, explicita: bool | None, *, dry_run: bool = False) -> tuple[str, str]:
    """Renomeia só o marcador final do nome; ``(novo_caminho, erro)``.

    Proteções: desconhecido (``None``) não mexe; destino existente
    (inclusive variante só de caixa/Unicode) nunca é sobrescrito;
    sidecars ``.lrc``/``.ttml`` do mesmo tronco acompanham e a
    linha do ``playlist.m3u`` da pasta é atualizada. Dry-run só
    devolve o destino planejado.
    """
    if explicita is None:
        return caminho, ""
    pasta = os.path.dirname(caminho)
    nome, extensao = os.path.splitext(os.path.basename(caminho))
    base = limpar_marcador(nome)
    novo_nome = f"{base} {MARCADOR}" if explicita else base
    if novo_nome == nome:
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
    feitos: list[tuple[str, str]] = []
    try:
        for origem, alvo in pares:
            os.rename(origem, alvo)
            feitos.append((origem, alvo))
    except OSError as exc:
        for origem, alvo in reversed(feitos):
            try:
                os.rename(alvo, origem)
            except OSError:
                pass
        return caminho, f"renomear marcador: {exc}"
    _atualizar_m3u(pasta, os.path.basename(caminho), novo_nome + extensao)
    return destino, ""


_TRAVA_M3U = threading.Lock()


def _atualizar_m3u(pasta: str, antigo: str, novo: str) -> None:
    # Retag paralelo renomeia várias faixas da mesma playlist:
    # ler-modificar-gravar serializado p/ nenhuma atualização cair.
    with _TRAVA_M3U:
        _atualizar_m3u_sem_trava(pasta, antigo, novo)


def _atualizar_m3u_sem_trava(pasta: str, antigo: str, novo: str) -> None:
    caminho_m3u = os.path.join(pasta, "playlist.m3u")
    try:
        with open(caminho_m3u, encoding="utf-8") as fh:
            linhas = fh.read().splitlines()
    except OSError:
        return
    novas = [novo if linha.strip() == antigo else linha for linha in linhas]
    if novas == linhas:
        return
    try:
        with open(caminho_m3u, "w", encoding="utf-8") as fh:
            fh.write("\n".join(novas) + "\n")
    except OSError:
        pass
