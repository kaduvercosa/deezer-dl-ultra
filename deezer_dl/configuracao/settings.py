"""Settings do deezer-dl-ultra: config.ini, perfis e caminho no iOS.

Mesma tabela de chaves dos irmãos (``ultra_core.configuracao``: nome,
polaridade e default únicos, migração de chaves antigas, ``get``/``set``/
``completar`` preservando comentários) mais os extras da plataforma
(preview, app_id, multi-tags...). Credencial nunca mora no INI.

A normalização de pasta no iOS/a-Shell é a mesma correção dos irmãos
(2026-12-15): ``~/...``, relativo e absoluto dentro do container sem
``/Documents`` resolvem para dentro de ``~/Documents``; pasta externa
(iCloud/Arquivos) fica intacta; vazio/raiz é recusado nomeando a chave.
Pasta gravada de container antigo (UUID trocado) com sufixo
``Documents/...`` é autocorrigida na leitura: regravada uma vez como
``~/Documents/...`` no config; destino externo indisponível é
preservado sem regravar.
"""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass, field

from ultra_core import configuracao as cfg_core
from ultra_core.configuracao import ChaveConfig

from deezer_dl.configuracao import paths
from deezer_dl.configuracao.accent import normalizar_accent, resolver_accent
from deezer_dl.configuracao.constants import (
    DEFAULT_FOLDER_FORMAT,
    DEFAULT_PLAYLIST_FOLDER_FORMAT,
    DEFAULT_QUALITY,
    DEFAULT_TRACK_FORMAT,
    QUALITY_MAP,
)
from deezer_dl.nucleo.exceptions import ConfigError

SECAO = "deezer-dl-ultra"
NOME_CONFIG = paths.NOME_CONFIG
NOME_CREDENCIAIS = paths.NOME_CREDENCIAIS

# Extras da plataforma sobre a tabela comum do núcleo.
CHAVES_EXTRAS: tuple[ChaveConfig, ...] = (
    ChaveConfig("preview", "bool", "false", descricao="baixar a prévia oficial de 30s"),
    ChaveConfig("app_id", "texto", "", descricao="app_id do seu aplicativo Deezer (OAuth)"),
    ChaveConfig("check_storage", "bool", "true", descricao="verificar espaço antes de baixar"),
    ChaveConfig("multi_value_tags", "bool", "false", descricao="tags com vários valores"),
    ChaveConfig("synced_lyrics", "bool", "true", descricao="preferir letra sincronizada"),
    ChaveConfig("only_synced_lyrics", "bool", "false", descricao="só letra sincronizada"),
    ChaveConfig("albums_only", "bool", "false", descricao="só álbuns completos"),
    ChaveConfig("no_m3u", "bool", "false", descricao="não gerar .m3u de playlist"),
    ChaveConfig("playlist_as_albums", "bool", "false", descricao="playlist como álbuns"),
    ChaveConfig("smart_discography", "bool", "false", descricao="discografia inteligente"),
    ChaveConfig("verify_after_download", "bool", "false", descricao="verificar após baixar"),
    ChaveConfig("adaptive_workers", "bool", "false", descricao="workers adaptativos ao tamanho do lote"),
    ChaveConfig("pipeline", "bool", "true", descricao="pipeline: letra em estágio próprio após o download"),
    # segment_workers/download_parts foram removidos (fatia 2): o
    # stream completo é fronteira e a prévia é arquivo único sem
    # retomada por partes; chave antiga no config.ini é ignorada.
    ChaveConfig("limit_rate", "texto", "", descricao="limite de taxa da prévia/capa (ex.: 500K, 5M)"),
    ChaveConfig(
        "interactive_skip_quality",
        "bool",
        "false",
        descricao="busca interativa não pergunta a qualidade (-sq)",
    ),
    ChaveConfig("proxy", "texto", "", descricao="proxy HTTP(S); vazio = direto/env"),
    ChaveConfig("events_file", "texto", "", descricao="arquivo NDJSON de eventos"),
    ChaveConfig("on_complete", "texto", "", descricao="comando ao concluir um lançamento"),
    ChaveConfig("on_error", "texto", "", descricao="comando em erro de lançamento"),
    ChaveConfig("on_finish", "texto", "", descricao="comando ao terminar o lote"),
    ChaveConfig("hook_timeout", "int", "60", minimo=1),
    ChaveConfig("multiple_disc_prefix", "texto", "CD {disc_number:02d}"),
    ChaveConfig("multiple_disc_one_dir", "bool", "false"),
    ChaveConfig("continuous_track_numbers", "bool", "false"),
    ChaveConfig("artists_with_comma", "bool", "false"),
    ChaveConfig("assistente_incompleto", "int", "0", minimo=0, maximo=6, completavel=False),
)


def _eh_ios() -> bool:
    return paths.eh_ios()


def normalizar_pasta_download(caminho: str, chave: str = "directory") -> str:
    bruto = (caminho or "").strip()
    if not bruto:
        raise ConfigError(f"{chave} vazia: configure uma pasta de download")
    expandido = paths.normalizar_caminho_ios(bruto)
    if expandido == os.path.sep:
        raise ConfigError(f"{chave} aponta para a raiz ({caminho!r}); escolha uma pasta")
    return expandido


def pasta_perfil(nome: str) -> str:
    limpo = (nome or "").strip()
    if not limpo or limpo in (".", "..") or "/" in limpo or "\\" in limpo:
        raise ConfigError(f"nome de perfil inválido: {nome!r}")
    return os.path.join(pasta_config_padrao(), "perfis", limpo)


def pasta_config_padrao() -> str:
    return paths.pasta_config_padrao()


def default_download_folder() -> str:
    return paths.default_download_folder()


@dataclass
class Settings:
    directory: str = field(default_factory=default_download_folder)
    quality: int = DEFAULT_QUALITY
    allow_quality_fallback: bool = True
    accent_color: str = ""
    folder_format: str = DEFAULT_FOLDER_FORMAT
    track_format: str = DEFAULT_TRACK_FORMAT
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER_FORMAT
    multiple_disc_track_format: str = "{disc_number}.{track_number} - {track_title_base}"
    max_workers: int = 3
    check_storage: bool = True
    multi_value_tags: bool = False
    og_cover: bool = True
    embed_art: bool = True
    save_cover_file: bool = True
    embedded_art_size: str = "org"
    saved_art_size: str = "org"
    lyrics: bool = True
    synced_lyrics: bool = True
    only_synced_lyrics: bool = False
    save_lrc: bool = True
    lyrics_providers: str = ""
    lyrics_word_sync: bool = False
    lyrics_translation_lang: str = "pt"
    lyrics_auto_translation: bool = False
    lyrics_format: str = "lrc"
    lyrics_location: str = "embutida"
    lyrics_ttml: bool = False
    ffmpeg_location: str = ""
    interactive_layout: str = "auto"
    interactive_sort_date: bool = False
    progress_bar: bool = True
    progress_json: bool = False
    default_limit: int = 500
    delay: float = 0.0
    retries: int = 5
    requests_per_minute: int = 240
    no_credits: bool = False
    musicbrainz: bool = False
    no_database: bool = False
    write_sentinel: bool = True
    disable_keyring: bool = False
    preview: bool = False
    app_id: str = ""
    albums_only: bool = False
    no_m3u: bool = False
    playlist_as_albums: bool = False
    smart_discography: bool = False
    verify_after_download: bool = False
    adaptive_workers: bool = False
    pipeline: bool = True
    limit_rate: str = ""
    interactive_skip_quality: bool = False
    proxy: str = ""
    events_file: str = ""
    on_complete: str = ""
    on_error: str = ""
    on_finish: str = ""
    hook_timeout: int = 60
    multiple_disc_prefix: str = "CD {disc_number:02d}"
    multiple_disc_one_dir: bool = False
    continuous_track_numbers: bool = False
    artists_with_comma: bool = False
    assistente_incompleto: int = 0

    @property
    def playlist_folder_format(self) -> str:
        return self.playlist_folder

    @playlist_folder_format.setter
    def playlist_folder_format(self, valor: str) -> None:
        self.playlist_folder = valor

    @property
    def ui_density(self) -> str:
        return self.interactive_layout

    @ui_density.setter
    def ui_density(self, valor: str) -> None:
        self.interactive_layout = valor

    def validate(self) -> None:
        # accent_color nunca é erro: nome válido vira o RGB da cor e
        # inválido vira a cor padrão com aviso (configuracao/accent.py).
        self.accent_color = resolver_accent(self.accent_color)
        self.directory = normalizar_pasta_download(self.directory, "directory")
        if self.quality not in QUALITY_MAP:
            raise ConfigError(f"quality inválida: {self.quality} (use 0, 1 ou 2)")
        if not 1 <= int(self.max_workers) <= 16:
            raise ConfigError(f"max_workers inválido: {self.max_workers} (use 1-16)")
        if self.lyrics_format not in ("lrc", "ttml", "ambos"):
            raise ConfigError(f"lyrics_format inválido: {self.lyrics_format!r} (use lrc, ttml ou ambos)")
        if float(self.delay or 0) < 0:
            raise ConfigError(f"delay inválido: {self.delay} (use segundos >= 0)")
        if self.interactive_layout not in ("auto", "tabela", "cartao", "compacto"):
            raise ConfigError(
                f"interactive_layout inválido: {self.interactive_layout!r} "
                "(use auto, tabela, cartao ou compacto)"
            )
        limite_taxa_bytes(self.limit_rate)  # valida o formato (erro claro)
        if self.lyrics_location not in ("embutida", "arquivo", "ambos"):
            raise ConfigError(
                f"lyrics_location inválido: {self.lyrics_location!r} (use embutida, arquivo ou ambos)"
            )


_CAMPOS = {f.name for f in Settings.__dataclass_fields__.values()}

_RE_LIMITE_TAXA = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([KMG]?)(?:B|/s)?\s*$", re.I)


def limite_taxa_bytes(texto: str) -> int:
    """``--limit-rate``/``limit_rate`` -> bytes/s (0 = sem limite).

    Aceita ``500K``, ``5M``, ``1.5M``, ``1024`` (bytes/s). Formato
    inválido é erro de configuração claro, nunca limite silencioso.
    """
    bruto = (texto or "").strip()
    if not bruto:
        return 0
    casamento = _RE_LIMITE_TAXA.match(bruto)
    if not casamento:
        raise ConfigError(f"limit_rate inválido: {texto!r} (ex.: 500K, 5M, 1.5M)")
    valor = float(casamento.group(1).replace(",", "."))
    multiplicador = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[casamento.group(2).upper()]
    return int(valor * multiplicador)


def caminho_config(pasta: str | None = None) -> str:
    return paths.caminho_config(pasta)


# Pastas gravadas no config que a autocorreção de container antigo
# alcança. ``video_directory`` não é chave do deezer (sem vídeo), mas
# se existir no arquivo (config copiado de um irmão) é corrigida
# igual, sem virar setting.
CHAVES_PASTA = ("directory", "video_directory")


def _regravar_chave_ini(texto: str, secao: str, chave: str, valor: str) -> tuple[str, str] | None:
    """Troca ``chave`` na seção que a declara, preservando o resto.

    A ocorrência válida é a da seção do programa; sem ela, a de
    ``[DEFAULT]`` (herdada) -- nunca cria cópia local por cima da
    herança. Opções irmãs com o mesmo recuo são preservadas: só
    continuação de verdade (recuo maior que o da chave) sai junto
    com o valor antigo. Comentários, ordem e linhas em branco
    ficam. Devolve ``(novo_texto, seção_declarante)`` ou ``None``
    quando a chave não é declarada em nenhuma das duas.
    """
    import re

    # Mesmo cabeçalho do ConfigParser (SECTCRE, ganancioso até o
    # último "]"): comentário após o colchete vale, nome é exato
    # (caixa/espaços distinguem seção; só [DEFAULT] herda).
    padrao_secao = re.compile(r"^\s*\[(?P<nome>.+)\]")
    padrao_chave = re.compile(r"^(?P<recuo>\s*)(?P<chave>[^\s=:#;][^=:]*?)(?P<sep>\s*[=:])(?P<valor>.*)$")
    linhas = texto.splitlines()
    ocorrencias: dict[str, int] = {}
    atual = ""
    recuo_opcao: int | None = None
    for i, linha in enumerate(linhas):
        if not linha.strip() or linha.lstrip()[:1] in ("#", ";"):
            continue  # branco/comentário não encerra continuação
        # Recuo como no ConfigParser: todo espaço em branco (tabulação,
        # não separável...) conta 1 caractere.
        recuo_linha = len(linha) - len(linha.lstrip())
        if recuo_opcao is not None and recuo_linha > recuo_opcao:
            continue  # continuação do valor anterior, mesmo com "[...]"
        casamento = padrao_secao.match(linha)
        if casamento:
            atual = casamento.group("nome")
            recuo_opcao = None
            continue
        casamento = padrao_chave.match(linha)
        if casamento:
            recuo_opcao = recuo_linha
            if casamento.group("chave").strip().lower() == chave and atual in (secao, "DEFAULT"):
                ocorrencias.setdefault(atual, i)
    declarante = secao if secao in ocorrencias else ("DEFAULT" if "DEFAULT" in ocorrencias else None)
    if declarante is None:
        return None
    i = ocorrencias[declarante]
    casamento = padrao_chave.match(linhas[i])
    assert casamento is not None
    recuo = len(casamento.group("recuo"))
    # Continuações do valor antigo saem (mesmo após branco/comentário,
    # como no ConfigParser); branco/comentário e opção irmã ficam.
    remover: set[int] = set()
    for j in range(i + 1, len(linhas)):
        seguinte = linhas[j]
        if not seguinte.strip() or seguinte.lstrip()[:1] in ("#", ";"):
            continue
        recuo_seguinte = len(seguinte) - len(seguinte.lstrip())
        if recuo_seguinte <= recuo:
            break  # opção irmã (mesmo recuo ou menos): preservada
        remover.add(j)
    linhas = [linha for j, linha in enumerate(linhas) if j not in remover]
    linhas[i] = f"{casamento.group('recuo')}{casamento.group('chave')}{casamento.group('sep')} {valor}"
    novo = "\n".join(linhas) + ("\n" if texto.endswith("\n") else "")
    return novo, declarante


def _autocorrigir_container_antigo(
    cfg: configparser.ConfigParser, secao: str, caminho: str, *, persistir: bool = True
) -> None:
    """Regrava uma vez pasta de container iOS antigo como ``~/Documents/...``.

    Só o sufixo ``Documents/...`` de outro container é corrigido
    (``paths.caminho_portatil_container_antigo``); destino externo
    indisponível fica preservado, sem regravar. A gravação preserva
    comentários/ordem e acontece uma vez: na leitura seguinte o
    valor já é ``~/Documents/...`` e nada muda. Com
    ``persistir=False`` (``--dry-run``: simulação não grava nada) a
    correção vale só em memória. Falha ao gravar (config
    somente-leitura) nunca bloqueia o comando: em memória a
    normalização já remapeia p/ o container atual, e a próxima
    leitura tenta de novo.
    """
    correcoes: list[tuple[str, str]] = []
    for chave in CHAVES_PASTA:
        if not cfg.has_option(secao, chave):
            continue
        bruto = cfg.get(secao, chave)
        corrigido = paths.caminho_portatil_container_antigo(bruto)
        if corrigido and corrigido != bruto.strip():
            correcoes.append((chave, corrigido))
    if not correcoes:
        return
    texto = None
    if persistir:
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                texto = arquivo.read()
        except OSError:
            texto = None
    for chave, corrigido in correcoes:
        declarante = secao
        if texto is not None:
            regravado = _regravar_chave_ini(texto, secao, chave, corrigido)
            if regravado is not None:
                texto, declarante = regravado
        cfg.set(declarante, chave, corrigido)
    if texto is not None:
        try:
            cfg_core.gravar_texto(caminho, texto)
        except OSError:
            pass  # só em memória desta vez; próxima leitura tenta de novo


def carregar(pasta: str | None = None, *, persistir: bool = True) -> Settings:
    caminho = caminho_config(pasta)
    valores: dict[str, object] = {}
    if os.path.isfile(caminho):
        try:
            cfg = cfg_core.ler_config(caminho)
            secao = cfg_core.secao_padrao(cfg, SECAO)
            # Container iOS antigo (UUID trocado na reinstalação do
            # a-Shell): pasta gravada com sufixo Documents/... é
            # regravada uma vez como ~/Documents/... e o aviso de
            # destino indisponível some; externo indisponível é
            # preservado sem regravar.
            _autocorrigir_container_antigo(cfg, secao, caminho, persistir=persistir)
            # accent_color resolvido ANTES da tabela do núcleo:
            # nome válido vira RGB e inválido cai no padrão com aviso,
            # sem bloquear comando nenhum (nem o login/config set).
            # (Histórico: o ultra-core 0.9.1 levantava ErroConfig
            # para "red"/inválido, bloqueando até o login e o próprio
            # `config set` que corrigiria. Nome válido vira o RGB da
            # cor; inválido, a cor padrão com aviso -- só em memória,
            # o config.ini do usuário não é reescrito.
            if cfg.has_option(secao, "accent_color"):
                cfg.set(
                    secao,
                    "accent_color",
                    resolver_accent(cfg.get(secao, "accent_color")),
                )
            # max_workers legado: a versão anterior do deezer aceitava
            # até 32 e a tabela comum valida até 16; valor salvo em
            # 17-32 normaliza p/ 16 em memória antes da validação,
            # senão até o `config set` que corrigiria falhava (review
            # devin). O arquivo não é reescrito aqui.
            if cfg.has_option(secao, "max_workers"):
                try:
                    trabalhadores = int(cfg.get(secao, "max_workers").strip())
                except ValueError:
                    trabalhadores = 0
                if 17 <= trabalhadores <= 32:
                    cfg.set(secao, "max_workers", "16")
            valores = cfg_core.ler_valores(
                cfg,
                secao,
                extras=CHAVES_EXTRAS,
                padroes_programa={
                    "directory": default_download_folder(),
                    "quality": DEFAULT_QUALITY,
                    "folder_format": DEFAULT_FOLDER_FORMAT,
                    "track_format": DEFAULT_TRACK_FORMAT,
                    "playlist_folder": DEFAULT_PLAYLIST_FOLDER_FORMAT,
                },
            )
        except cfg_core.ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
    conhecidos = {k: v for k, v in valores.items() if k in _CAMPOS}
    settings = Settings(**conhecidos)  # type: ignore[arg-type]
    settings.validate()
    return settings


def salvar(settings: Settings, pasta: str | None = None) -> str:
    settings.validate()
    destino_pasta = pasta or pasta_config_padrao()
    os.makedirs(destino_pasta, exist_ok=True)
    caminho = caminho_config(destino_pasta)
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    linhas = [f"[{SECAO}]"]
    for nome in sorted(_CAMPOS):
        valor = getattr(settings, nome)
        texto = str(valor).lower() if isinstance(valor, bool) else str(valor)
        descricao = tabela[nome].descricao if nome in tabela else ""
        if descricao:
            linhas.append(f"# {descricao}")
        linhas.append(f"{nome} = {texto}")
    cfg_core.gravar_texto(caminho, "\n".join(linhas) + "\n")
    return caminho


def definir(chave: str, valor: str, pasta: str | None = None) -> Settings:
    chave = (chave or "").strip().lower()
    if chave in cfg_core.CHAVES_SENSIVEIS:
        raise ConfigError(f"'{chave}' é credencial e não é editável por aqui (use `dzdl login`)")
    if chave not in _CAMPOS and chave not in cfg_core.tabela_completa(CHAVES_EXTRAS):
        raise ConfigError(f"chave desconhecida: {chave} (veja `dzdl config show`)")
    # Valida o domínio ANTES de gravar: valor inválido nunca
    # entra no arquivo para bloquear a CLI depois.
    if chave == "quality" and valor.strip() not in ("0", "1", "2"):
        raise ConfigError(f"quality inválida: {valor!r} (use 0, 1 ou 2)")
    if chave == "directory":
        normalizar_pasta_download(valor, "directory")
    if chave == "accent_color":
        # Nome de cor básico vale: grava o R;G;B canônico (o núcleo só
        # valida/grava esse formato). Inválido aqui é erro claro sem
        # gravar -- diferente do valor já no config.ini, que nunca
        # bloqueia comando nenhum.
        aplicado, aviso = normalizar_accent(valor)
        if aviso:
            raise ConfigError(aviso)
        valor = aplicado
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        salvar(Settings(), pasta)
    try:
        cfg_core.definir(caminho, SECAO, chave, valor, extras=CHAVES_EXTRAS)
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
    return carregar(pasta)


def aviso_accent(pasta: str | None = None) -> str | None:
    """Aviso do ``accent_color`` bruto do arquivo, ou None se válido.

    Para o doctor: inválido não bloqueia nada (cai na cor padrão com
    aviso na partida), mas é lá que a pessoa descobre o porquê da cor
    diferente da escrita no config.ini. Nome válido não é aviso.
    """
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        return None
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(caminho, encoding="utf-8")
        secao = SECAO if cfg.has_section(SECAO) else "DEFAULT"
        bruto = cfg.get(secao, "accent_color", fallback="")
    except Exception:
        return None  # config ilegível já é erro próprio na leitura
    _aplicado, aviso = normalizar_accent(bruto)
    return aviso


def completar(pasta: str | None = None) -> list[str]:
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        salvar(carregar(pasta), pasta)
        return []
    try:
        cfg = cfg_core.ler_config(caminho)
        _autocorrigir_container_antigo(cfg, cfg_core.secao_padrao(cfg, SECAO), caminho)
        return cfg_core.completar(caminho, SECAO, extras=CHAVES_EXTRAS)
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
