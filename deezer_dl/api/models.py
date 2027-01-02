"""Modelos do catálogo Deezer, no vocabulário comum da família ultra.

Campos que gateway (ARL) ou API pública entregam e que o
programa usa; campo ausente fica ``None``/vazio e nunca é inventado
nem apaga valor existente em tag (regra da família).
"""

from __future__ import annotations

from dataclasses import dataclass, field


def titulo_com_versao(titulo: object, versao: object = "") -> str:
    """Título com a versão logo depois dele, uma vez só.

    O Deezer separa a versão do título (``VERSION`` no gateway,
    ``title_version`` na API pública): ``Um`` + ``(Remix)`` vira
    ``Um (Remix)`` -- é o que diferencia versões no filename, nas
    tags e na tela. Versão já presente no título (em qualquer
    grafia de sufixo) não duplica; a base sem versão vem do
    ``titulo_sem_versao`` do ultra-core quando disponível.
    """
    texto = " ".join(str(titulo or "").split()).strip()
    ver = " ".join(str(versao or "").split()).strip()
    if not ver:
        return texto
    if not texto:
        return ver
    try:
        from ultra_core.biblioteca.nomes import titulo_sem_versao

        base = titulo_sem_versao(texto, ver)
    except Exception:  # núcleo antigo sem o helper: sufixos usuais
        base = texto
        for sufixo in (f"({ver})", f"[{ver}]", f"- {ver}", ver):
            if base.casefold().endswith(sufixo.casefold()):
                base = base[: -len(sufixo)].rstrip(" -")
                break
    if base.casefold() != texto.casefold():
        return texto  # versão já estava no título
    # Grafia equivalente conta: ``Um - Remix`` já tem a versão
    # ``(Remix)`` (e vice-versa) -- não vira ``Um - Remix (Remix)``.
    nucleo = ver.strip("()[]").strip().casefold()
    # Sufixo delimitado completo: ``Alive`` não tem a versão
    # ``(Live)`` só por terminar em ``live`` (Devin #108).
    if nucleo:
        import re

        if re.search(rf"(?:^|[\s\-–—(\[]){re.escape(nucleo)}[)\]]?$", texto, re.IGNORECASE):
            return texto
    if ver.casefold() in texto.casefold():
        return texto
    return f"{texto} {ver}"


_PALAVRAS_VERSAO = (
    "remix",
    "live",
    "ao vivo",
    "acoustic",
    "acústic",
    "remaster",
    "edit",
    "version",
    "versão",
    "mix",
    "instrumental",
    "demo",
    "radio",
    "extended",
    "sped up",
    "slowed",
    "karaoke",
    "cover",
    "reprise",
    "interlude",
    "intro",
    "outro",
    "bonus",
    "deluxe",
)


def versao_do_titulo(titulo: object) -> str:
    """Versão reconhecível no sufixo do título, ou ``""``.

    ``Um (Remix)``/``Um [Live]``/``Um - Acoustic`` -> ``(Remix)``/
    ``[Live]``/``- Acoustic``. Parênteses/colchetes finais primeiro
    (``Re-Entry (Live)`` é ``(Live)``, não ``-Entry (Live)``);
    travessão só delimitado por espaços. Palavra de versão em
    limite de palavra: ``Um (feat. Oliver)`` não é versão (``live``
    dentro de Oliver não conta). É o que o organize usa p/ não
    perder a distinção que o download gravou no TITLE.
    """
    import re

    texto = " ".join(str(titulo or "").split()).strip()

    def _eh_versao(sufixo: str) -> bool:
        if re.match(r"(?i)[(\[]?\s*(feat\.?|featuring)\b", sufixo):
            return False
        # ``with`` é crédito por padrão (``(with The Radio Dept.)``);
        # só padrão explícito de versão passa (``With Vocals
        # Karaoke Version`` -- Devin #108).
        # Construção explícita após ``with`` (``With Spoken Intro``,
        # ``With the Original Instrumental``); palavra solta no nome
        # do convidado não conta (``with the London Acoustic
        # Orchestra`` é crédito -- Devin #108).
        if re.match(r"(?i)[(\[]?\s*with\b", sufixo) and not re.match(
            r"(?i)[(\[]?\s*with\s+(the\s+)?(spoken|vocals|original|karaoke|instrumental|intro|outro|acoustic guitar|acústic[oa] guitar|live drums|live band)\b",
            sufixo,
        ):
            return False
        return any(
            re.search(rf"(?<!\w){re.escape(palavra)}", sufixo, re.IGNORECASE) for palavra in _PALAVRAS_VERSAO
        )

    parenteses = re.search(r"(\([^()]*\)|\[[^\[\]]*\])$", texto)
    if parenteses and _eh_versao(parenteses.group(1).strip()):
        return parenteses.group(1).strip()
    # Travessões da direita p/ a esquerda: ``Medley - Parte 2 -
    # Live`` é ``- Live``; versão composta estende p/ a esquerda
    # só por segmentos que também são qualificadores (``Canção -
    # Live - 2011 Remaster`` inteira -- Devin #108). Parêntese que
    # não é versão (ano) não esconde: ``Um - Live (2024)``.
    separadores = list(re.finditer(r"\s[-–—]\s", texto))
    for indice in range(len(separadores) - 1, -1, -1):
        inicio = separadores[indice].start()
        proximo = separadores[indice + 1].start() if indice + 1 < len(separadores) else len(texto)
        segmento = texto[separadores[indice].end() : proximo].strip()
        if not _eh_versao(segmento):
            continue
        # Estende p/ a esquerda por segmentos qualificadores contíguos.
        while indice > 0:
            anterior = texto[separadores[indice - 1].end() : separadores[indice].start()].strip()
            # Extensão estrita: segmento quase todo qualificador
            # (``Live``), não nome de música com palavra da lista
            # (``Radio Ga Ga`` -- Devin #108).
            palavras = re.findall(r"[^\W_]+", anterior.casefold())
            qualificadores = set()
            for palavra_versao in _PALAVRAS_VERSAO:
                qualificadores.update(palavra_versao.split())
            # Variantes explícitas, palavra inteira: prefixo solto
            # fazia ``Radioactive`` passar por ``radio`` (Devin #108).
            qualificadores.update(
                {
                    "acústico",
                    "acústica",
                    "acustico",
                    "acustica",
                    "remastered",
                    "remasterizado",
                    "remasterizada",
                    "edited",
                    "editado",
                    "editada",
                    "extended",
                    "remixed",
                    "remixado",
                    "remixada",
                }
            )
            todo_qualificador = (
                bool(palavras)
                and all(palavra in qualificadores or palavra.isdecimal() for palavra in palavras)
                and any(palavra in qualificadores for palavra in palavras)
            )
            # Complemento explícito: ``Live at Wembley`` sim,
            # ``Live and Let Die`` (nome de música) não.
            com_complemento = bool(
                re.match(
                    r"(?i)(live|ao vivo|acoustic|acústic[oa])\s+(at|in|from|no|na|em)\b",
                    anterior,
                )
                or re.match(r"(?i)(remix|mix|edit|version|versão)\s+(by|de|por)\b", anterior)
            )
            # Ano entre dois qualificadores faz parte da versão
            # (``Live - 1986 - 2011 Remaster``); sozinho antes do
            # primeiro, não (``Medley - 1999 - Live``).
            ano_entre = (
                bool(palavras)
                and all(palavra.isdecimal() for palavra in palavras)
                and indice > 1
                and _eh_versao(texto[separadores[indice - 2].end() : separadores[indice - 1].start()].strip())
            )
            if not (todo_qualificador or com_complemento or ano_entre):
                break
            indice -= 1
            inicio = separadores[indice].start()
        return texto[inicio:].strip()
    return ""


@dataclass
class Faixa:
    id: str
    titulo: str
    # Versão separada do título pelo catálogo (``VERSION``/
    # ``title_version``: ``(Remix)``, ``(Live)``...). ``titulo`` já
    # a traz depois do título; o campo guarda a prova p/ o filename
    # recolocar a versão mesmo se o título vier só com a base.
    versao: str = ""
    artista: str = ""
    artista_id: str = ""
    album: str = ""
    album_id: str = ""
    artista_album: str = ""
    numero: int | None = None
    total_faixas: int | None = None
    # Total do álbum, separado da numeração da playlist (que usa
    # total_faixas): a prova de capa Apple só aceita este.
    total_faixas_album: int | None = None
    disco: int | None = None
    total_discos: int | None = None
    duracao_segundos: float | None = None
    ano: int | None = None
    data: str = ""
    isrc: str = ""
    explicita: bool | None = None
    capa_url: str = ""
    compositores: list[str] = field(default_factory=list)
    # Créditos por papel (LYRICIST/PRODUCER/MIXER/ENGINEER/
    # ARRANGER/CONDUCTOR) quando o catálogo entrega; ausente fica
    # fora, nunca inventado.
    creditos: dict[str, list[str]] = field(default_factory=dict)
    artistas: list[str] = field(default_factory=list)  # principal + featured
    artistas_album: list[str] = field(default_factory=list)
    record_type: str = ""  # album | ep | single | compilation
    playlist_id: str = ""  # coleção de origem (numeração é dela)
    playlist_titulo: str = ""
    generos: list[str] = field(default_factory=list)
    genero: str = ""
    gravadora: str = ""
    copyright: str = ""
    preview_url: str = ""  # prévia oficial de 30s da API pública
    bpm: float | None = None
    # Metadados opcionais do gateway autenticado (ARL) para download completo
    track_token: str = ""
    fallback_id: str = ""  # faixa substituta indicada pelo gateway
    fallback_token: str = ""
    md5_origin: str = ""
    media_version: str = ""
    filesize_flac: int = 0
    # Só dica de canário/debug: >0 coincidiu com liberação no teste
    # real, mas =0 não prova ausência de Hi-Res (pode vir via FLAC).
    filesize_flac_24: int = 0
    fallback_filesize_flac_24: int = 0
    filesize_mp3_320: int = 0
    filesize_mp3_128: int = 0
    gain: float | None = None
    lyrics_id: str = ""
    upc: str = ""
    link: str = ""
    album_link: str = ""
    artista_link: str = ""
    explicit_content_lyrics: int | None = None
    rank: int | None = None


@dataclass
class Album:
    id: str
    titulo: str
    artista: str = ""
    artistas: list[str] = field(default_factory=list)
    artista_id: str = ""
    ano: int | None = None
    data: str = ""
    faixas: list[Faixa] = field(default_factory=list)
    capa_url: str = ""
    generos: list[str] = field(default_factory=list)
    genero: str = ""
    gravadora: str = ""
    copyright: str = ""
    total_faixas: int | None = None
    upc: str = ""
    link: str = ""
    artista_link: str = ""
    duracao_segundos: float | None = None
    record_type: str = ""  # album | ep | single | compilation (API pública)
    # Álbum contém explícita (não prova cada faixa); ausente = None.
    explicita: bool | None = None


@dataclass
class Playlist:
    id: str
    titulo: str
    faixas: list[Faixa] = field(default_factory=list)
    capa_url: str = ""
    curador: str = ""
    link: str = ""
    descricao: str = ""
    total_faixas: int | None = None


@dataclass
class ResultadoBusca:
    """Item de busca/catálogo com o que a API pública entrega.

    Campo ausente fica ``None``/vazio (nunca inventado): a busca
    interativa mostra só o que veio (álbum, duração, ano, explícito,
    rank, nº de faixas) e o seletor do núcleo recebe ``meta()``.
    """

    id: str
    tipo: str  # track | album | artist | playlist
    titulo: str
    versao: str = ""  # versão da faixa (título já a traz; ver Faixa)
    artista: str = ""
    artista_id: str = ""
    album: str = ""
    album_id: str = ""
    duracao_segundos: float | None = None
    ano: int | None = None
    data: str = ""
    explicita: bool | None = None
    rank: int | None = None
    total_faixas: int | None = None
    capa_url: str = ""
    link: str = ""
    isrc: str = ""
    record_type: str = ""  # album | ep | single | compilation (API pública)
    gravadora: str = ""

    @property
    def duracao_texto(self) -> str:
        if not self.duracao_segundos:
            return ""
        total = int(round(self.duracao_segundos))
        horas, resto = divmod(total, 3600)
        minutos, segundos = divmod(resto, 60)
        if horas:
            return f"{horas}:{minutos:02d}:{segundos:02d}"
        return f"{minutos}:{segundos:02d}"

    def rotulo(self) -> str:
        """``Artista — Título 🅴`` (playlist/artista: só o título).

        Explícita leva 🅴 como último token; limpa perde marcador
        legado do título e desconhecida não inventa (nunca ``[E]``).
        """
        from deezer_dl.nucleo.explicito import limpar_marcador, titulo_com_marcador

        titulo = limpar_marcador(self.titulo)
        nome = f"{self.artista} — {titulo}" if self.artista and self.tipo in ("track", "album") else titulo
        return titulo_com_marcador(nome, self.explicita) if self.tipo in ("track", "album") else nome

    def detalhe(self) -> str:
        """Detalhes reais p/ lista textual, separados por ``·``."""
        from deezer_dl.nucleo.explicito import limpar_marcador

        partes: list[str] = []
        if self.album and self.tipo == "track":
            partes.append(limpar_marcador(self.album))
        if self.ano:
            partes.append(str(self.ano))
        if self.duracao_texto:
            partes.append(self.duracao_texto)
        if self.total_faixas:
            rotulo_total = "lançamento(s)" if self.tipo == "artist" else "faixa(s)"
            partes.append(f"{self.total_faixas} {rotulo_total}")
        if self.explicita:
            partes.append("explícita")
        if self.rank:
            partes.append(f"rank {self.rank}")
        return " · ".join(partes)

    def meta(self) -> dict[str, object]:
        """Dict ``meta`` do ``ultra_core.ui.seletor`` (sem qualidade:
        a busca não promete tier que o plano ainda não entregou)."""
        from deezer_dl.nucleo.explicito import limpar_marcador

        return {
            "title": limpar_marcador(self.titulo),
            "name": limpar_marcador(self.titulo),
            "artist": self.artista,
            "owner": self.artista,
            "album": limpar_marcador(self.album),
            "year": str(self.ano or ""),
            "type": {"track": "faixa", "album": "álbum", "artist": "artista", "playlist": "playlist"}.get(
                self.tipo, self.tipo
            ),
            "duration": self.duracao_texto,
            "count": self.total_faixas if self.total_faixas is not None else "",
            "tracks_count": self.total_faixas or "",
            "quality": "",
        }


def titulo_sem_versao_explicita(titulo: object, versao: object = "") -> str:
    """Base p/ template com ``{title} {version}``: corta só o fim.

    Remove apenas o trecho final equivalente à versão explícita
    (``Tema - Versão Remasterizada - Ao Vivo`` + ``(Ao Vivo)`` ->
    ``Tema - Versão Remasterizada``), nunca a versão composta
    inteira que o catálogo não informou (Devin #108).
    """
    import re

    texto = " ".join(str(titulo or "").split()).strip()
    ver = " ".join(str(versao or "").split()).strip()
    if not texto or not ver:
        return texto
    try:
        from ultra_core.biblioteca.nomes import titulo_sem_versao

        base = titulo_sem_versao(texto, ver)
        if base.casefold() != texto.casefold():
            return base
    except Exception:
        pass
    # Versão inferida pode vir com o separador (``- Live``) e com
    # barra crua enquanto o título já foi sanitizado (``AC／DC``):
    # comparar na mesma forma, sem alterar o renderizado.
    nucleo = ver.replace("/", "／").strip("()[]").strip().lstrip("-–—").strip()
    casamento = re.search(
        rf"(?:\s[-–—]\s|\s*[(\[]){re.escape(nucleo)}[)\]]?$",
        texto,
        re.IGNORECASE,
    )
    if casamento:
        return texto[: casamento.start()].rstrip(" -–—")
    return texto


def versao_ja_no_titulo(titulo: object, versao: object = "") -> bool:
    """Versão literal já presente (delimitada) em qualquer posição.

    ``Tema (Live) [2011 Remaster]`` + ``(Live)``: o recorte do fim
    não remove, e preencher ``{version}`` duplicaria (Devin #108).
    Barra comparada na forma sanitizada (``AC／DC``).
    """
    import re

    texto = " ".join(str(titulo or "").split()).replace("/", "／")
    ver = " ".join(str(versao or "").split()).replace("/", "／")
    if not texto or not ver:
        return False
    nucleo = ver.strip("()[]").strip().lstrip("-–—").strip()
    if not nucleo:
        return False
    # Só qualificador completo: ``(Live)``, ``[Live]`` ou segmento
    # inteiro entre travessões -- palavra solta do título da música
    # (``Live and Let Die``) não representa a versão.
    return bool(
        re.search(rf"[(\[]{re.escape(nucleo)}[)\]]", texto, re.IGNORECASE)
        or re.search(
            rf"(?:^|\s[-–—]\s){re.escape(nucleo)}(?:\s*[(\[]\d{{4}}[)\]])?(?:$|\s[-–—]\s)",
            texto,
            re.IGNORECASE,
        )
    )


def campos_do_template(formato: object) -> set[str]:
    """Campos realmente renderizados (escape ``{{version}}`` não conta)."""
    import string

    try:
        return {
            campo.split(".")[0].split("[")[0]
            for _, campo, _, _ in string.Formatter().parse(str(formato or ""))
            if campo
        }
    except ValueError:
        return set()
