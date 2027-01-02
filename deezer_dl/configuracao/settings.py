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
from typing import Any

from ultra_core import configuracao as cfg_core
from ultra_core.configuracao import ChaveConfig

from deezer_dl.configuracao import paths
from deezer_dl.configuracao.accent import normalizar_accent, resolver_accent
from deezer_dl.configuracao.constants import (
    DEFAULT_FOLDER_FORMAT,
    DEFAULT_MULTIPLE_DISC_TRACK_FORMAT,
    DEFAULT_PLAYLIST_FOLDER_FORMAT,
    DEFAULT_QUALITY,
    DEFAULT_TRACK_FORMAT,
    QUALITY_MAP,
)
from deezer_dl.nucleo.exceptions import ConfigError

SECAO = "deezer-dl-ultra"
NOME_CONFIG = paths.NOME_CONFIG
NOME_CREDENCIAIS = paths.NOME_CREDENCIAIS

# Toggles ``no_*_tag`` dos irmãos: ligado, a tag não é gravada e a
# que uma gravação anterior deixou sai do arquivo (ordem explícita de
# quem desligou; vazio de dado continua nunca apagando nada).
TOGGLES_NO_TAG: tuple[str, ...] = (
    "no_album_artist_tag",
    "no_album_title_tag",
    "no_track_artist_tag",
    "no_track_title_tag",
    "no_release_date_tag",
    "no_media_type_tag",
    "no_genre_tag",
    "no_replaygain_tag",
    "no_album_url_tag",
    "no_track_number_tag",
    "no_track_total_tag",
    "no_disc_number_tag",
    "no_disc_total_tag",
    "no_composer_tag",
    "no_conductor_tag",
    "no_ensemble_tag",
    "no_work_tag",
    "no_credits_tag",
    "no_release_type_tag",
    "no_link_tags",
    "no_explicit_tag",
    "no_copyright_tag",
    "no_label_tag",
    "no_upc_tag",
    "no_isrc_tag",
)

# Extras da plataforma sobre a tabela comum do núcleo.
CHAVES_EXTRAS: tuple[ChaveConfig, ...] = (
    ChaveConfig("preview", "bool", "false", descricao="baixar a prévia oficial de 30s"),
    ChaveConfig("app_id", "texto", "", descricao="app_id do seu aplicativo Deezer (OAuth)"),
    ChaveConfig("check_storage", "bool", "true", descricao="verificar espaço antes de baixar"),
    ChaveConfig("multi_value_tags", "bool", "false", descricao="tags com vários valores"),
    ChaveConfig(
        "synced_lyrics",
        "bool",
        "true",
        descricao="letra sincronizada (regra absoluta; false legado não reabre sem sincronia)",
    ),
    # Regra absoluta dos programas ultra: só sincronizada.
    # ``false`` legado no config.ini/flag não reabre letra plana;
    # a chave fica p/ compatibilidade e o valor efetivo é true.
    ChaveConfig(
        "only_synced_lyrics",
        "bool",
        "true",
        descricao="só letra sincronizada (regra absoluta; false legado não reabre sem sincronia)",
    ),
    # Paridade com qobuz/tidal: tradução automática é opt-in. Quando
    # ativada, as linhas podem ser enviadas ao Google Tradutor web.
    # Extra com padrão diferente substitui a comum na tabela: sem
    # arquivo, com arquivo vazio, completar e reset dizem o mesmo
    # ``false``.
    # Padrão pt-BR do deezer: extra vence a comum do núcleo (pt)
    # na leitura de INI existente sem a chave e no completar;
    # explícito/vazio no INI continuam preservados.
    ChaveConfig(
        "lyrics_translation_lang",
        "texto",
        "pt-BR",
        descricao="idioma alvo da tradução da letra (padrão pt-BR; vazio = sem tradução)",
    ),
    ChaveConfig(
        "lyrics_auto_translation",
        "bool",
        "false",
        descricao="tradução automática opcional (linhas enviadas ao Google sem tradução humana)",
    ),
    # Layout da tradução nas tags LRC embutidas: juntas (padrão) é
    # original e tradução intercalados no LYRICS, mesmo timestamp
    # (Neutron), sem campo duplicado; separadas é LYRICS só com o
    # original e LYRICS-<LANG> só com a tradução. TTML guarda a
    # tradução no bloco próprio e o sidecar .lrc continua
    # intercalado nos dois (é a única forma de ela existir no
    # arquivo); fora da LRC embutida nada é duplicado nem apagado.
    ChaveConfig(
        "lyrics_translation_layout",
        "escolha",
        "juntas",
        opcoes=("juntas", "separadas"),
        descricao=(
            "tradução nas tags: juntas = original+tradução intercalados no LYRICS "
            "(mesmo timestamp, padrão); separadas = LYRICS só original e "
            "LYRICS-<LANG> só tradução (opt-in; maioria dos players não lê o campo separado)"
        ),
    ),
    # Compatibilidade: true equivale a separadas e false a juntas,
    # mas lyrics_translation_layout explícito vence quando os dois
    # estão no arquivo. Fora do completar: quem manda é o layout.
    ChaveConfig(
        "lyrics_separate_translation",
        "bool",
        "false",
        completavel=False,
        descricao="legado: true = lyrics_translation_layout=separadas (layout explícito vence)",
    ),
    # Padrão LRC embutida (Neutron): save_lrc nasce false, senão o
    # completar gravava save_lrc=true ao lado de
    # lyrics_location=embutida e apagar o local depois mudava o
    # destino p/ ambos. Explícito antigo continua migrando
    # (save_lrc=true sem lyrics_location = ambos, leitura do
    # núcleo); quem manda é lyrics_location.
    ChaveConfig(
        "save_lrc",
        "bool",
        "false",
        descricao="legado: arquivo .lrc (quem manda é lyrics_location; padrão embutida)",
    ),
    # Formato de vários discos do deezer (config.example.ini): sem
    # este extra, arquivo vazio/completar caíam no formato do núcleo
    # e divergiam do padrão sem arquivo.
    ChaveConfig(
        "multiple_disc_track_format",
        "texto",
        DEFAULT_MULTIPLE_DISC_TRACK_FORMAT,
        descricao="formato da faixa em vários discos (padrão com {version} depois do título)",
    ),
    # Legada morta: credencial mora em credentials.json (0600), sem
    # keyring. Fora do completar e recusada no set (ver definir).
    ChaveConfig("disable_keyring", "bool", "false", completavel=False),
    ChaveConfig("albums_only", "bool", "false", descricao="só álbuns completos"),
    ChaveConfig("no_m3u", "bool", "false", descricao="não gerar .m3u de playlist"),
    ChaveConfig("playlist_as_albums", "bool", "false", descricao="playlist como álbuns"),
    ChaveConfig("smart_discography", "bool", "false", descricao="discografia inteligente"),
    ChaveConfig("eps", "bool", "false", descricao="discografia: baixar só os EPs"),
    ChaveConfig(
        "fallback_folder_format",
        "texto",
        "{album_artist} - {album}",
        descricao="formato de pasta reserva quando folder_format falha",
    ),
    ChaveConfig(
        "since_date", "texto", "", descricao="só lançamentos a partir desta data (YYYY-MM-DD ou YYYY)"
    ),
    ChaveConfig("before_date", "texto", "", descricao="só lançamentos até esta data (YYYY-MM-DD ou YYYY)"),
    ChaveConfig("filter_label", "texto", "", descricao="só lançamentos desta gravadora (nome)"),
    ChaveConfig("notificar", "bool", "false", descricao="notificação do sistema ao fim do download"),
    ChaveConfig("verify_after_download", "bool", "false", descricao="verificar após baixar"),
    ChaveConfig(
        "adaptive_workers",
        "bool",
        "false",
        descricao="adaptativo AIMD: sobe com sucesso, corta em 429/stall (avisa)",
    ),
    ChaveConfig(
        "pipeline",
        "bool",
        "true",
        descricao="pipeline rede/pós: vaga de rede liberada ao fim do áudio; letra pré-buscada e entregue fora do worker",
    ),
    ChaveConfig(
        "catalog_provider",
        "texto",
        "gateway,publica",
        descricao="catálogo: gateway,publica (ARL primeiro, pública fallback) | publica,gateway | gateway | publica",
    ),
    ChaveConfig(
        "cover_priority",
        "texto",
        "apple,deezer",
        descricao="prioridade da capa: apple,deezer (Deezer por último) | deezer,apple | apple | deezer",
    ),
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
    # Hooks/automação (mesmas chaves dos irmãos). Só as não-secretas
    # entram na tabela: webhook_url/secret, ntfy/token e as chaves
    # dos servidores de rescan são credenciais (CHAVES_SENSIVEIS do
    # núcleo) e só são lidas do ambiente ou do config.ini escrito à
    # mão, nunca exibidas nem aceitas no `config set`.
    ChaveConfig("hook_http_timeout", "int", "10", minimo=1, descricao="prazo (s) das requisições dos hooks"),
    ChaveConfig(
        "webhook_events",
        "texto",
        "",
        descricao="eventos do webhook (vazio = lançamento e sessão concluídos)",
    ),
    ChaveConfig("ntfy_events", "texto", "", descricao="eventos do ntfy (vazio = só sessão concluída)"),
    ChaveConfig(
        "rescan",
        "texto",
        "",
        descricao="servidores p/ reescanear no fim: navidrome, subsonic, plex, jellyfin",
    ),
    ChaveConfig("subsonic_url", "texto", "", descricao="URL do servidor Navidrome/Subsonic"),
    ChaveConfig("subsonic_user", "texto", "", descricao="usuário do Navidrome/Subsonic"),
    ChaveConfig("plex_url", "texto", "", descricao="URL do servidor Plex"),
    ChaveConfig("plex_section", "texto", "", descricao="id(s) da biblioteca de música no Plex (vírgula)"),
    ChaveConfig("jellyfin_url", "texto", "", descricao="URL do servidor Jellyfin"),
    ChaveConfig(
        "blacklist",
        "texto",
        "blacklist.txt",
        descricao="arquivo com palavras-chave para ignorar (só vale se existir)",
    ),
    *(ChaveConfig(nome, "bool", "false", descricao=f"não gravar a tag ({nome})") for nome in TOGGLES_NO_TAG),
    ChaveConfig("multiple_disc_prefix", "texto", "CD {disc_number:02d}"),
    ChaveConfig("multiple_disc_one_dir", "bool", "false"),
    ChaveConfig("continuous_track_numbers", "bool", "false"),
    ChaveConfig(
        "artists_with_comma",
        "texto",
        "",
        descricao="nomes de artista com vírgula protegidos, separados por ; (ex.: Earth, Wind & Fire)",
    ),
    # Limpeza automática da lixeira do iOS/a-Shell (só lá; fora é
    # no-op): mesmos padrões dos irmãos/núcleo. ULTRA_TRASH_AUTO_CLEAN
    # 0/1 sobrescreve a automática sem editar o config.
    ChaveConfig(
        "trash_auto_clean",
        "bool",
        "true",
        descricao="limpar a lixeira do iOS automaticamente (só iOS/a-Shell)",
    ),
    ChaveConfig(
        "trash_retention_days",
        "int",
        "7",
        minimo=0,
        maximo=365,
        descricao="dias p/ item da lixeira do iOS sair na limpeza automática",
    ),
    ChaveConfig(
        "trash_max_size_mb",
        "int",
        "1024",
        minimo=0,
        descricao="teto da lixeira do iOS em MB (0 = sem teto)",
    ),
    ChaveConfig("assistente_incompleto", "int", "0", minimo=0, maximo=6, completavel=False),
)


def _sem_duplicar_chave_comum(extras: tuple[ChaveConfig, ...]) -> tuple[ChaveConfig, ...]:
    """Extra some quando o núcleo já traz a chave com o mesmo padrão.

    O ultra-core novo pode ganhar ``only_synced_lyrics`` na tabela
    comum (padrão ``true``): duplicar local/comum é proibido, mas
    com o núcleo antigo (pin/editável sem a chave) o extra é quem
    garante leitura/completar/``config set``. Comum com padrão
    diferente do extra não deduplica: o extra continua vencendo na
    ``tabela_completa`` e o padrão ``true`` fica de pé.
    """
    comuns = {chave.nome: chave for chave in getattr(cfg_core, "CHAVES_COMUNS", ())}
    return tuple(
        chave
        for chave in extras
        if not (
            chave.nome in comuns
            and comuns[chave.nome].tipo == chave.tipo
            and comuns[chave.nome].padrao == chave.padrao
            and comuns[chave.nome].completavel == chave.completavel
            and comuns[chave.nome].opcoes == chave.opcoes
        )
    )


CHAVES_EXTRAS = _sem_duplicar_chave_comum(CHAVES_EXTRAS)

# Descrições locais: chave do núcleo sem descrição (ou fraca) ganha
# explicação do deezer no config gerado; extra duplicado não corrige
# descrição da comum, por isso o mapa mora aqui.
DESCRICOES_LOCAIS: dict[str, str] = {
    "assistente_incompleto": "interno do assistente (0-6); não edite à mão (dzdl -r recomeça)",
    "continuous_track_numbers": "numeração contínua entre discos (posição no álbum inteiro)",
    "default_limit": "limite padrão de itens por busca/lote",
    "directory": "pasta de downloads (padrão por plataforma; ver config de exemplo)",
    "disable_keyring": "legado sem efeito: credencial mora em credentials.json (0600), sem keyring",
    "embedded_art_size": "tamanho da capa embutida: org (original) ou pixels (ex.: 1000)",
    "folder_format": "template da pasta do álbum ({album_artist}, {album_title}, {year}, {quality_tag}...)",
    "hook_timeout": "prazo (s) dos comandos de hook (on_complete/on_error/on_finish)",
    "interactive_sort_date": "busca interativa ordena por data de lançamento",
    "lyrics_providers": "provedores de letra permitidos, separados por vírgula (vazio = cascata completa)",
    "lyrics_translation_lang": "idioma alvo da tradução da letra (padrão pt-BR; vazio = sem tradução)",
    "lyrics_word_sync": "sincronia por palavra/letra (padrão false: LRC linha por linha, Neutron)",
    "lyrics_translation_layout": (
        "tradução nas tags: juntas = original+tradução intercalados no LYRICS "
        "(mesmo timestamp, padrão); separadas = LYRICS só original e LYRICS-<LANG> só tradução (opt-in; maioria dos players não lê o campo separado)"
    ),
    "lyrics_separate_translation": "legado: true = lyrics_translation_layout=separadas (layout explícito vence)",
    "max_workers": "arquivos/faixas em paralelo (teto por modo; adaptativo pode ajustar)",
    "multi_value_tags": "uma tag por valor (artista/gênero) em vez de valores juntos por vírgula",
    "multiple_disc_one_dir": "vários discos numa pasta só (sem subpasta por disco)",
    "multiple_disc_prefix": "prefixo da subpasta de disco (ex.: CD {disc_number:02d})",
    "no_database": "não gravar o catálogo local (sync-db só grava com --force)",
    "playlist_folder": "template da pasta de playlist (padrão Playlist/{playlist_name})",
    "quality": "qualidade pedida: 0=MP3 128, 1=MP3 320, 2=FLAC, 3=teto Hi-Res FLAC (real sondada)",
    "requests_per_minute": "teto de requisições por minuto ao Deezer (limitador compartilhado)",
    "retries": "tentativas por faixa/requisição antes de falhar",
    "saved_art_size": "tamanho do cover.jpg solto: org (original) ou pixels (ex.: 1000)",
    "smart_discography": "discografia sem duplicatas/edições repetidas do mesmo lançamento",
    "synced_lyrics": "letra sincronizada (regra absoluta; false legado não reabre sem sincronia)",
    "only_synced_lyrics": "só letra sincronizada (regra absoluta; false legado não reabre sem sincronia)",
    "track_format": "template do nome da faixa (padrão {track_number}. {track_title_base} {version} {explicit}: versão depois do título, sem duplicar, 🅴 depois da versão como último token; customizado existente preservado)",
    "verify_after_download": "decodificar com ffmpeg após baixar p/ detectar corrupção",
    "write_sentinel": "gravar sentinela .missing.txt p/ retry do que faltou",
}


def descricao_chave(nome: str) -> str:
    """Explicação da chave: local primeiro, senão a da tabela."""
    if nome in DESCRICOES_LOCAIS:
        return DESCRICOES_LOCAIS[nome]
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    return tabela[nome].descricao if nome in tabela else ""


def normalizar_cover_priority(valor: object) -> str:
    """Valida/normaliza ``cover_priority`` ou levanta ``ConfigError``.

    Fonte única da regra (``Settings.validate`` e ``config set``):
    ``config set`` valida ANTES de gravar, senão o valor inválido
    entrava no arquivo e bloqueava até o comando que o corrigiria
    (review devin PR #8).
    """
    fontes = [f.strip().lower() for f in str(valor or "").split(",") if f.strip()]
    if not fontes or any(f not in ("apple", "deezer") for f in fontes) or len(set(fontes)) != len(fontes):
        raise ConfigError(
            f"cover_priority inválido: {valor!r} (use apple,deezer | deezer,apple | apple | deezer)"
        )
    return ",".join(fontes)


def normalizar_catalog_provider(valor: object) -> str:
    aliases = {
        "gateway": "gateway",
        "gw": "gateway",
        "publica": "publica",
        "public": "publica",
        "api-publica": "publica",
        "api_publica": "publica",
    }
    fontes = [aliases.get(f.strip().lower(), "") for f in str(valor or "").split(",") if f.strip()]
    if not fontes or "" in fontes or len(set(fontes)) != len(fontes):
        raise ConfigError(
            f"catalog_provider inválido: {valor!r} (use gateway,publica | publica,gateway | gateway | publica)"
        )
    return ",".join(fontes)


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


PERFIS_RESERVADOS = frozenset(
    {"padrao", "padrão", "default", "perfis", "perfil", "config", "credentials", "credenciais"}
)
_RE_PERFIL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validar_nome_perfil(nome: str) -> str:
    """Nome de perfil seguro em toda plataforma (pasta única).

    Sem separador, sem ``..``, sem espaço nem caractere de shell:
    o nome vira pasta e aparece em comando sugerido. Reservados
    (``padrão``/``default``...) são o perfil sem nome, não um perfil.
    """
    limpo = (nome or "").strip()
    if (
        not _RE_PERFIL.fullmatch(limpo)
        or limpo.endswith(".")
        or ".." in limpo
        or limpo.lower() in PERFIS_RESERVADOS
    ):
        raise ConfigError(
            f"nome de perfil inválido: {nome!r} "
            "(use 1-64 letras/números, '.', '_' ou '-', começando por letra/número)"
        )
    return limpo


def perfil_do_ambiente() -> str:
    """Perfil de ``DEEZER_DL_PERFIL``/``DEEZER_DL_PROFILE`` (validado)."""
    bruto = os.environ.get("DEEZER_DL_PERFIL", "") or os.environ.get("DEEZER_DL_PROFILE", "")
    return validar_nome_perfil(bruto) if bruto.strip() else ""


def pasta_perfil(nome: str) -> str:
    return os.path.join(pasta_config_padrao(), "perfis", validar_nome_perfil(nome))


def listar_perfis() -> list[str]:
    """Perfis nomeados existentes (só pastas com nome válido)."""
    pasta = os.path.join(pasta_config_padrao(), "perfis")
    if not os.path.isdir(pasta):
        return []
    nomes = []
    for nome in sorted(os.listdir(pasta)):
        if not os.path.isdir(os.path.join(pasta, nome)):
            continue
        try:
            nomes.append(validar_nome_perfil(nome))
        except ConfigError:
            continue  # pasta alheia/inválida não vira perfil
    return nomes


def pasta_config_padrao() -> str:
    return paths.pasta_config_padrao()


def default_download_folder() -> str:
    return paths.default_download_folder()


def validar_data_lancamento(valor: str, campo: str = "data") -> str:
    """``YYYY`` ou ``YYYY-MM-DD`` de verdade (2026-99-99 não passa)."""
    import datetime

    texto = (valor or "").strip()
    if re.fullmatch(r"\d{4}", texto):
        if int(texto) < 1:
            raise ConfigError(f"{campo} inválida: {valor!r} (use YYYY-MM-DD ou YYYY)")
        return texto
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        raise ConfigError(f"{campo} inválida: {valor!r} (use YYYY-MM-DD ou YYYY)")
    try:
        datetime.date.fromisoformat(texto)
    except ValueError:
        raise ConfigError(f"{campo} inválida: {valor!r} (data inexistente no calendário)") from None
    return texto


@dataclass
class Settings:
    directory: str = field(default_factory=default_download_folder)
    quality: int = DEFAULT_QUALITY
    allow_quality_fallback: bool = True
    # Mesmo padrão da tabela do núcleo/config.example.ini: sem
    # arquivo e com arquivo vazio a cor é a mesma.
    accent_color: str = "95;168;211"
    folder_format: str = DEFAULT_FOLDER_FORMAT
    track_format: str = DEFAULT_TRACK_FORMAT
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER_FORMAT
    multiple_disc_track_format: str = DEFAULT_MULTIPLE_DISC_TRACK_FORMAT
    max_workers: int = 3
    check_storage: bool = True
    multi_value_tags: bool = False
    og_cover: bool = True
    catalog_provider: str = "gateway,publica"
    cover_priority: str = "apple,deezer"
    embed_art: bool = True
    save_cover_file: bool = True
    embedded_art_size: str = "org"
    saved_art_size: str = "org"
    lyrics: bool = True
    synced_lyrics: bool = True
    # Só sincronizada, sem exceção: ``false`` legado/importado é
    # normalizado p/ true em validate() e ignorado no serviço.
    only_synced_lyrics: bool = True
    # Padrão lrc/embutida: sem .lrc solto (validate deriva do local).
    save_lrc: bool = False
    lyrics_providers: str = ""
    lyrics_word_sync: bool = False
    lyrics_translation_lang: str = "pt-BR"  # ausente no INI; explícito/vazio preservados
    lyrics_auto_translation: bool = False
    # Vazio = não escolhido: vale lyrics_separate_translation
    # (true=separadas, false=juntas). validate() resolve p/ o valor
    # efetivo e sincroniza o legado; layout explícito vence.
    lyrics_translation_layout: str = ""
    lyrics_separate_translation: bool = False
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
    preview: bool = False
    app_id: str = ""
    albums_only: bool = False
    no_m3u: bool = False
    playlist_as_albums: bool = False
    smart_discography: bool = False
    eps: bool = False
    fallback_folder_format: str = "{album_artist} - {album}"
    since_date: str = ""
    before_date: str = ""
    filter_label: str = ""
    notificar: bool = False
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
    hook_http_timeout: int = 10
    webhook_events: str = ""
    ntfy_events: str = ""
    rescan: str = ""
    subsonic_url: str = ""
    subsonic_user: str = ""
    plex_url: str = ""
    plex_section: str = ""
    jellyfin_url: str = ""
    blacklist: str = "blacklist.txt"
    no_album_artist_tag: bool = False
    no_album_title_tag: bool = False
    no_track_artist_tag: bool = False
    no_track_title_tag: bool = False
    no_release_date_tag: bool = False
    no_media_type_tag: bool = False
    no_genre_tag: bool = False
    no_replaygain_tag: bool = False
    no_album_url_tag: bool = False
    no_track_number_tag: bool = False
    no_track_total_tag: bool = False
    no_disc_number_tag: bool = False
    no_disc_total_tag: bool = False
    no_composer_tag: bool = False
    no_conductor_tag: bool = False
    no_ensemble_tag: bool = False
    no_work_tag: bool = False
    no_credits_tag: bool = False
    no_release_type_tag: bool = False
    no_link_tags: bool = False
    no_explicit_tag: bool = False
    no_copyright_tag: bool = False
    no_label_tag: bool = False
    no_upc_tag: bool = False
    no_isrc_tag: bool = False
    # Densidade visual (--ui): auto|compact|comfortable; o layout do
    # seletor continua em interactive_layout (--layout). Sem chave no
    # config.ini (igual aos irmãos: só flag da execução).
    ui_density: str = "auto"
    multiple_disc_prefix: str = "CD {disc_number:02d}"
    multiple_disc_one_dir: bool = False
    continuous_track_numbers: bool = False
    artists_with_comma: str = ""
    trash_auto_clean: bool = True
    trash_retention_days: int = 7
    trash_max_size_mb: int = 1024
    assistente_incompleto: int = 0

    @property
    def playlist_folder_format(self) -> str:
        return self.playlist_folder

    @playlist_folder_format.setter
    def playlist_folder_format(self, valor: str) -> None:
        self.playlist_folder = valor

    def validate(self) -> None:
        # accent_color nunca é erro: nome válido vira o RGB da cor e
        # inválido vira a cor padrão com aviso (configuracao/accent.py).
        self.accent_color = resolver_accent(self.accent_color) or "95;168;211"
        self.directory = normalizar_pasta_download(self.directory, "directory")
        if self.quality not in QUALITY_MAP:
            raise ConfigError(f"quality inválida: {self.quality} (use 0, 1, 2 ou 3)")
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
        if self.ui_density not in ("auto", "compact", "comfortable"):
            raise ConfigError(f"--ui inválido: {self.ui_density!r} (use auto, compact ou comfortable)")
        self.catalog_provider = normalizar_catalog_provider(self.catalog_provider)
        self.cover_priority = normalizar_cover_priority(self.cover_priority)
        for campo in ("embedded_art_size", "saved_art_size"):
            valor = str(getattr(self, campo) or "org").strip().lower()
            if valor not in ("50", "100", "150", "300", "600", "max", "org"):
                raise ConfigError(f"{campo} inválido: {valor!r} (use 50, 100, 150, 300, 600, max ou org)")
            setattr(self, campo, valor)
        for campo in ("since_date", "before_date"):
            valor = str(getattr(self, campo) or "").strip()
            if valor:
                validar_data_lancamento(valor, campo)
            setattr(self, campo, valor)
        if self.since_date and self.before_date:
            desde = self.since_date if len(self.since_date) > 4 else f"{self.since_date}-01-01"
            ate = self.before_date if len(self.before_date) > 4 else f"{self.before_date}-12-31"
            if desde > ate:
                raise ConfigError(
                    f"since_date ({self.since_date}) depois de before_date ({self.before_date}): "
                    "intervalo vazio"
                )
        if self.lyrics_location not in ("embutida", "arquivo", "ambos"):
            raise ConfigError(
                f"lyrics_location inválido: {self.lyrics_location!r} (use embutida, arquivo ou ambos)"
            )
        # Coerência interna: local manda no save_lrc (padrão
        # embutida não grava .lrc solto). Letra é só sincronizada,
        # sem exceção: false legado/importado/flag não reabre plana.
        self.save_lrc = self.lyrics_location in ("arquivo", "ambos")
        layout = str(self.lyrics_translation_layout or "").strip().lower()
        if layout and layout not in ("juntas", "separadas"):
            raise ConfigError(
                f"lyrics_translation_layout inválido: {self.lyrics_translation_layout!r} "
                "(use juntas ou separadas)"
            )
        if not layout:
            layout = "separadas" if self.lyrics_separate_translation else "juntas"
        self.lyrics_translation_layout = layout
        self.lyrics_separate_translation = layout == "separadas"
        self.only_synced_lyrics = True
        self.synced_lyrics = True
        # Mínimos/máximos da tabela valem também p/ Settings montado
        # à mão (importar/assistente/flags), não só na leitura do INI.
        for campo, minimo, maximo in (
            ("default_limit", 1, None),
            ("retries", 1, 10),
            ("requests_per_minute", 1, None),
            ("hook_timeout", 1, None),
            ("hook_http_timeout", 1, None),
            ("trash_retention_days", 0, 365),
            ("trash_max_size_mb", 0, None),
            ("assistente_incompleto", 0, 6),
        ):
            valor_num = getattr(self, campo)
            if not isinstance(valor_num, int) or isinstance(valor_num, bool):
                raise ConfigError(f"{campo} inválido: {valor_num!r} (use número inteiro)")
            if valor_num < minimo or (maximo is not None and valor_num > maximo):
                faixa = f"{minimo}-{maximo}" if maximo is not None else f">= {minimo}"
                raise ConfigError(f"{campo} inválido: {valor_num} (use {faixa})")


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
    layout_explicito = False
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
            # Layout explícito vence o legado; sem layout no
            # arquivo, o padrão da tabela (juntas) não pode apagar
            # um lyrics_separate_translation=true gravado à mão.
            layout_explicito = cfg.has_option(secao, "lyrics_translation_layout")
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
    if valores and not layout_explicito:
        valores["lyrics_translation_layout"] = ""
    # A tabela do núcleo já validou tipo de cada chave conhecida;
    # o dict é a fronteira dinâmica com o dataclass.
    conhecidos: dict[str, Any] = {k: v for k, v in valores.items() if k in _CAMPOS}
    settings = Settings(**conhecidos)
    settings.validate()
    return settings


def _texto_valor(valor: object) -> str:
    return str(valor).lower() if isinstance(valor, bool) else str(valor)


def salvar(settings: Settings, pasta: str | None = None, *, limpar: bool = False) -> str:
    """Grava as chaves conhecidas preservando o resto do arquivo.

    Comentários, ordem, chaves desconhecidas e segredos escritos à
    mão (webhook_url/ntfy/...) sobrevivem: só as chaves da tabela
    são atualizadas/criadas na seção. ``limpar=True`` é o reset/
    perfil recriado: arquivo novo só com o padrão (quem chama faz
    backup antes). Arquivo ausente nasce completo.
    """
    settings.validate()
    destino_pasta = pasta or pasta_config_padrao()
    os.makedirs(destino_pasta, exist_ok=True)
    caminho = caminho_config(destino_pasta)
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    # ui_density é só flag da execução (--ui), não mora no config.ini.
    nomes = sorted(_CAMPOS - {"ui_density"})
    if limpar or not os.path.isfile(caminho):
        linhas = [f"[{SECAO}]"]
        for nome in nomes:
            descricao = DESCRICOES_LOCAIS.get(nome) or (tabela[nome].descricao if nome in tabela else "")
            if descricao:
                linhas.append(f"# {descricao}")
            linhas.append(f"{nome} = {_texto_valor(getattr(settings, nome))}")
        cfg_core.gravar_texto(caminho, "\n".join(linhas) + "\n")
        return caminho
    with open(caminho, encoding="utf-8") as fh:
        texto = fh.read()
    try:
        cfg = cfg_core.ler_config(caminho)
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
    secao = cfg_core.secao_padrao(cfg, SECAO)
    if secao == "DEFAULT" and not cfg.has_section(SECAO):
        # Formato antigo só com [DEFAULT]: cria a seção do programa
        # ao fim sem apagar a herança nem o resto.
        texto = texto.rstrip("\n") + f"\n\n[{SECAO}]\n"
        secao = SECAO
    for nome in nomes:
        texto, _antigo = cfg_core.definir_no_texto(
            texto, secao, nome, _texto_valor(getattr(settings, nome)), criar=True
        )
    cfg_core.gravar_texto(caminho, texto)
    return caminho


def validar_definicao(
    chave: str | None, valor: str | None, pasta: str | None = None, *, nova: bool = False
) -> tuple[str, str]:
    """Valida ``config set`` sem gravar; devolve (chave, valor normalizado).

    É a mesma validação do ``set`` real (o ``--dry-run`` não valida
    só cover_priority): tipo/mínimo/escolha da tabela, domínio do
    deezer e intervalo de datas. Valor vazio limpa chave de texto
    (proxy/app_id/events_file/...); bool/número vazio é erro.
    """
    chave = (chave or "").strip().lower()
    valor = "" if valor is None else str(valor)
    if chave == "disable_keyring":
        raise ConfigError(
            "'disable_keyring' é legado sem efeito: a credencial mora em credentials.json (0600), sem keyring"
        )
    if chave in cfg_core.CHAVES_SENSIVEIS and chave != "app_id":
        raise ConfigError(
            f"'{chave}' é credencial e não é editável por aqui "
            "(use variável de ambiente DEEZER_DL_* ou edite o config.ini à mão)"
        )
    if chave == "ui_density":
        raise ConfigError("'ui_density' não mora no config.ini: use a flag --ui na execução")
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    if chave not in _CAMPOS and chave not in tabela:
        if not nova:
            raise ConfigError(f"chave desconhecida: {chave} (veja `dzdl config show`; --nova cria)")
        if not re.fullmatch(r"[a-z][a-z0-9_.-]*", chave):
            raise ConfigError(f"nome de chave inválido: {chave!r}")
        return chave, valor
    if nova and chave in tabela:
        raise ConfigError(f"'{chave}' já é chave conhecida: --nova é só p/ chave fora da tabela")
    if chave == "quality" and valor.strip() not in ("0", "1", "2", "3"):
        raise ConfigError(f"quality inválida: {valor!r} (use 0, 1, 2 ou 3)")
    if chave == "directory":
        normalizar_pasta_download(valor, "directory")
    if chave in ("since_date", "before_date"):
        valor_limpo = valor.strip()
        if valor_limpo:
            validar_data_lancamento(valor_limpo, chave)
        outra = ""
        caminho = caminho_config(pasta)
        if os.path.isfile(caminho):
            try:
                cfg_cru = cfg_core.ler_config(caminho)
            except cfg_core.ErroConfig as exc:
                raise ConfigError(str(exc)) from exc
            secao_crua = cfg_core.secao_padrao(cfg_cru, SECAO)
            outra_chave = "before_date" if chave == "since_date" else "since_date"
            if cfg_cru.has_option(secao_crua, outra_chave):
                outra = cfg_cru.get(secao_crua, outra_chave).strip()
                try:
                    validar_data_lancamento(outra, outra_chave)
                except ConfigError:
                    outra = ""  # inválida antiga não trava a correção
        desde = valor_limpo if chave == "since_date" else outra
        ate = valor_limpo if chave == "before_date" else outra
        if desde and ate:
            desde_norm = desde if len(desde) > 4 else f"{desde}-01-01"
            ate_norm = ate if len(ate) > 4 else f"{ate}-12-31"
            if desde_norm > ate_norm:
                raise ConfigError(f"since_date ({desde}) depois de before_date ({ate}): intervalo vazio")
        valor = valor_limpo
    if chave == "catalog_provider":
        valor = normalizar_catalog_provider(valor)
    if chave == "cover_priority":
        valor = normalizar_cover_priority(valor)
    if chave == "accent_color":
        aplicado, aviso = normalizar_accent(valor)
        if aviso:
            raise ConfigError(aviso)
        valor = aplicado or "95;168;211"
    if chave == "limit_rate":
        limite_taxa_bytes(valor)
    if chave in ("embedded_art_size", "saved_art_size"):
        if valor.strip().lower() not in ("50", "100", "150", "300", "600", "max", "org"):
            raise ConfigError(f"{chave} inválido: {valor!r} (use 50, 100, 150, 300, 600, max ou org)")
        valor = valor.strip().lower()
    # Tipo/mínimo/máximo/escolha da tabela (bool inválido não vira
    # false, número abaixo do mínimo não entra).
    definicao = tabela.get(chave)
    if definicao is not None:
        try:
            tipado = cfg_core.validar_valor(definicao, valor)
        except cfg_core.ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
        valor = _texto_valor(tipado)
    if chave in ("only_synced_lyrics", "synced_lyrics"):
        # Regra absoluta: config set false não grava opt-out; o
        # valor normalizado/devolvido é o efetivo (true).
        valor = "true"
    return chave, valor


def definir(chave: str, valor: str, pasta: str | None = None, *, nova: bool = False) -> Settings:
    chave, valor = validar_definicao(chave, valor, pasta, nova=nova)
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        salvar(Settings(), pasta)
    try:
        cfg_core.definir(
            caminho,
            SECAO,
            chave,
            valor,
            criar=nova,
            extras=CHAVES_EXTRAS,
            # app_id mora no config (login grava); set/clear dele é
            # legítimo, exibição continua redigida.
            sensiveis=cfg_core.CHAVES_SENSIVEIS - {"app_id"},
        )
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
    # Layout e legado andam juntos no arquivo: set num deles
    # sincroniza o outro, senão o layout gravado venceria um
    # ``config set lyrics_separate_translation true`` em silêncio.
    if chave in ("lyrics_translation_layout", "lyrics_separate_translation"):
        layout = (
            valor if chave == "lyrics_translation_layout" else ("separadas" if valor == "true" else "juntas")
        )
        try:
            cfg_core.definir(
                caminho,
                SECAO,
                "lyrics_translation_layout",
                layout,
                extras=CHAVES_EXTRAS,
                sensiveis=cfg_core.CHAVES_SENSIVEIS - {"app_id"},
            )
            cfg_core.definir(
                caminho,
                SECAO,
                "lyrics_separate_translation",
                "true" if layout == "separadas" else "false",
                extras=CHAVES_EXTRAS,
                sensiveis=cfg_core.CHAVES_SENSIVEIS - {"app_id"},
            )
        except cfg_core.ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
    return carregar(pasta)


def valor_cru_config(pasta: str | None, chave: str) -> str | None:
    """Valor cru de chave presente no arquivo (desconhecida inclusa)."""
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        return None
    try:
        cfg = cfg_core.ler_config(caminho)
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
    secao = cfg_core.secao_padrao(cfg, SECAO)
    nome = (chave or "").strip().lower()
    return cfg.get(secao, nome) if cfg.has_option(secao, nome) else None


def chaves_desconhecidas(pasta: str | None = None) -> list[str]:
    """Chaves no arquivo fora da tabela/legadas/segredos manuais."""
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        return []
    try:
        cfg = cfg_core.ler_config(caminho)
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc
    secao = cfg_core.secao_padrao(cfg, SECAO)
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    conhecidas = set(tabela) | set(CHAVES_SEGREDO_AUTOMACAO) | {"video_directory"}
    for definicao in tabela.values():
        conhecidas.update(antiga for antiga, _inv in definicao.antigas)
    return sorted(nome for nome in cfg.options(secao) if nome.lower() not in conhecidas)


# Segredos de automação que podem morar no config.ini escrito à mão
# (mesmas chaves dos irmãos). Fora da tabela: `config get/show` nunca
# os exibe e `config set` os recusa; aqui só a leitura crua p/ uso.
CHAVES_SEGREDO_AUTOMACAO: tuple[str, ...] = (
    "webhook_url",
    "webhook_secret",
    "ntfy",
    "ntfy_token",
    "subsonic_password",
    "plex_token",
    "jellyfin_api_key",
)


def ler_segredos_automacao(pasta: str | None = None) -> dict[str, str]:
    """Valores crus das chaves-secretas de automação do config.ini.

    URL/comando podem ter ``%``: leitura sem interpolação. Arquivo
    ausente/ilegível devolve ``{}`` (automação desligada, sem erro).
    """
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        return {}
    try:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(caminho, encoding="utf-8")
        secao = SECAO if cfg.has_section(SECAO) else "DEFAULT"
        return {
            chave: cfg.get(secao, chave, fallback="", raw=True).strip()
            for chave in CHAVES_SEGREDO_AUTOMACAO
            if cfg.get(secao, chave, fallback="", raw=True).strip()
        }
    except Exception:
        return {}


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


def chaves_faltantes(pasta: str | None = None) -> list[str]:
    """Chaves que o ``completar`` acrescentaria (só leitura).

    Mesma regra do núcleo (``faltando``): chave sem padrão da tabela
    (directory/quality) e legada não completável não entram, e
    chave antiga presente conta como presente. A prévia é exatamente
    o que a gravação faz -- nada a mais, nada a menos.
    """
    caminho = caminho_config(pasta)
    tabela = cfg_core.tabela_completa(CHAVES_EXTRAS)
    if not os.path.isfile(caminho):
        return sorted(nome for nome, chave in tabela.items() if chave.entra_no_completar)
    try:
        cfg = cfg_core.ler_config(caminho)
        secao = cfg_core.secao_padrao(cfg, SECAO)
        return sorted(
            nome
            for nome in cfg_core.faltando(cfg, secao, extras=CHAVES_EXTRAS)
            if tabela.get(nome) is None or tabela[nome].entra_no_completar
        )
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc


def completar(pasta: str | None = None, *, dry_run: bool = False) -> list[str]:
    """Acrescenta chaves faltantes; idempotente (2ª vez: nada).

    ``dry_run`` só lista as faltantes, sem criar nem tocar o arquivo.
    Sem arquivo, cria o padrão completo e reporta o que entrou.
    """
    faltantes = chaves_faltantes(pasta)
    if dry_run:
        return faltantes
    caminho = caminho_config(pasta)
    if not os.path.isfile(caminho):
        salvar(Settings(), pasta)
        return faltantes
    try:
        cfg = cfg_core.ler_config(caminho)
        secao = cfg_core.secao_padrao(cfg, SECAO)
        _autocorrigir_container_antigo(cfg, secao, caminho)
        # Legado true sem layout: o completar acrescenta o layout
        # como separadas, nunca juntas por cima da escolha gravada.
        legado_separado = (
            not cfg.has_option(secao, "lyrics_translation_layout")
            and cfg.has_option(secao, "lyrics_separate_translation")
            and cfg.get(secao, "lyrics_separate_translation").strip().lower()
            in ("true", "1", "yes", "on", "sim")
        )
        acrescentadas = cfg_core.completar(caminho, SECAO, extras=CHAVES_EXTRAS)
        # Regra absoluta também no arquivo, com qualquer núcleo:
        # false legado de only_synced/synced normaliza p/ true.
        cfg_depois = cfg_core.ler_config(caminho)
        secao_depois = cfg_core.secao_padrao(cfg_depois, SECAO)
        for chave_sync in ("only_synced_lyrics", "synced_lyrics"):
            if cfg_depois.has_option(secao_depois, chave_sync) and cfg_depois.get(
                secao_depois, chave_sync
            ).strip().lower() in ("false", "0", "no", "off", "não", "nao"):
                cfg_core.definir(
                    caminho,
                    SECAO,
                    chave_sync,
                    "true",
                    extras=CHAVES_EXTRAS,
                    sensiveis=cfg_core.CHAVES_SENSIVEIS - {"app_id"},
                )
        if legado_separado and "lyrics_translation_layout" in acrescentadas:
            cfg_core.definir(
                caminho,
                SECAO,
                "lyrics_translation_layout",
                "separadas",
                extras=CHAVES_EXTRAS,
                sensiveis=cfg_core.CHAVES_SENSIVEIS - {"app_id"},
            )
        return acrescentadas
    except cfg_core.ErroConfig as exc:
        raise ConfigError(str(exc)) from exc


def redigir_url(valor: str) -> str:
    """URL sem userinfo/query/fragment p/ exibição/exportação."""
    bruto = str(valor or "")
    if not bruto or ("@" not in bruto and "?" not in bruto and "#" not in bruto):
        return bruto
    from urllib.parse import urlsplit, urlunsplit

    partes = urlsplit(bruto if "://" in bruto else f"//{bruto}")
    host = partes.netloc.rsplit("@", 1)[-1]
    return urlunsplit((partes.scheme, host, partes.path, "", "")) if partes.scheme else host


def exportar_config(pasta: str | None = None) -> dict[str, object]:
    """Config atual em dict exportável, sem credencial nem segredo.

    ``app_id`` sai redigido (presente/ausente) e as chaves-secretas
    de automação nunca entram: exportar não vaza webhook/token.
    """
    settings = carregar(pasta)
    dados: dict[str, object] = {
        nome: getattr(settings, nome) for nome in sorted(_CAMPOS - {"ui_density", "app_id"})
    }
    dados["app_id"] = "<redacted>" if settings.app_id else ""
    for campo_url in ("proxy", "subsonic_url", "plex_url", "jellyfin_url"):
        bruto_url = str(dados.get(campo_url) or "")
        if bruto_url and ("@" in bruto_url or "?" in bruto_url or "#" in bruto_url):
            # Credencial/token em userinfo/query nunca sai na exportação.
            from urllib.parse import urlsplit, urlunsplit

            partes = urlsplit(bruto_url if "://" in bruto_url else f"//{bruto_url}")
            host = partes.netloc.rsplit("@", 1)[-1]  # mantém colchetes IPv6
            dados[campo_url] = (
                urlunsplit((partes.scheme, host, partes.path, "", "")) if partes.scheme else host
            )
    return {"programa": "deezer-dl-ultra", "secao": SECAO, "config": dados}


def backup_config(destino: str = "", pasta: str | None = None, *, dry_run: bool = False) -> str:
    """Cópia datada do config.ini (sem credenciais); devolve o caminho.

    Destino vazio = ``config-backup-<data>.ini`` ao lado do config;
    destino existente nunca é sobrescrito sem nome novo (sufixo).
    ``dry_run`` devolve onde gravaria, sem gravar.
    """
    import datetime
    import shutil

    origem = caminho_config(pasta)
    if not destino:
        carimbo = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        destino = os.path.join(os.path.dirname(origem), f"config-backup-{carimbo}.ini")
    destino = os.path.expanduser(destino)
    base, ext = os.path.splitext(destino)
    contador = 1
    while os.path.exists(destino):
        contador += 1
        destino = f"{base}-{contador}{ext}"
    if dry_run:
        return destino
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    if not os.path.isfile(origem):
        salvar(carregar(pasta), pasta)
    # Backup pode conter segredos: nasce 0600 (sem janela legível
    # entre copiar e chmod em pasta compartilhada).
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as saida, open(origem, "rb") as entrada:
            shutil.copyfileobj(entrada, saida)
    except BaseException:
        try:
            os.remove(destino)
        except OSError:
            pass
        raise
    try:
        os.chmod(destino, 0o600)
    except OSError:
        pass
    return destino


def importar_config(origem: str, pasta: str | None = None, *, dry_run: bool = False) -> list[str]:
    """Importa INI/JSON exportado validando cada chave antes de gravar.

    JSON é o formato de ``config exportar``; INI é um config.ini.
    Chave desconhecida/segredo é recusada nomeando a chave, sem
    gravar nada. ``dry_run`` lista as chaves que entrariam.
    Devolve as chaves importadas (ordenadas).
    """
    import json

    caminho_origem = os.path.expanduser(origem or "")
    if not caminho_origem or not os.path.isfile(caminho_origem):
        raise ConfigError(f"arquivo de importação não encontrado: {origem!r}")
    valores: dict[str, str] = {}
    if caminho_origem.lower().endswith(".json"):
        try:
            with open(caminho_origem, encoding="utf-8") as fh:
                bruto = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"JSON de importação ilegível: {exc}") from exc
        fonte = bruto.get("config") if isinstance(bruto, dict) else None
        if not isinstance(fonte, dict):
            raise ConfigError('JSON de importação sem objeto "config" (use a saída de config exportar)')
        valores = {str(k).lower(): str(v) for k, v in fonte.items()}
    else:
        try:
            cfg = cfg_core.ler_config(caminho_origem)
            secao = cfg_core.secao_padrao(cfg, SECAO)
            valores = {nome: cfg.get(secao, nome) for nome in cfg.options(secao)}
        except cfg_core.ErroConfig as exc:
            raise ConfigError(str(exc)) from exc
    # Legada morta em backup antigo/exemplo: ignora na importação
    # (config set continua recusando, pois não tem efeito).
    valores.pop("disable_keyring", None)
    # Redigido/segredo nunca importa: exportar não carrega segredo.
    valores = {
        k: v for k, v in valores.items() if v != "<redacted>" and not (k == "app_id" and not v.strip())
    }
    desconhecidas = sorted(
        k
        for k in valores
        if k not in _CAMPOS or (k in cfg_core.CHAVES_SENSIVEIS and k != "app_id") or k == "ui_density"
    )
    if desconhecidas:
        raise ConfigError(f"chave(s) não importável(is): {', '.join(desconhecidas)} (nada foi gravado)")
    # Valida tudo num Settings candidato antes de tocar o arquivo --
    # inclusive no dry-run: prévia que aceita lixo é falso sucesso.
    candidato = carregar(pasta, persistir=False)
    booleanos = {
        "true": True,
        "1": True,
        "yes": True,
        "on": True,
        "sim": True,
        "false": False,
        "0": False,
        "no": False,
        "off": False,
        "nao": False,
        "não": False,
    }
    for chave, valor in valores.items():
        atual = getattr(candidato, chave)
        if isinstance(atual, bool):
            convertido = booleanos.get(valor.strip().lower())
            if convertido is None:
                raise ConfigError(f"{chave} inválido na importação: {valor!r} (use true ou false)")
            setattr(candidato, chave, convertido)
        elif isinstance(atual, int):
            try:
                setattr(candidato, chave, int(valor))
            except ValueError as exc:
                raise ConfigError(f"{chave} inválido na importação: {valor!r}") from exc
        elif isinstance(atual, float):
            try:
                setattr(candidato, chave, float(valor.replace(",", ".")))
            except ValueError as exc:
                raise ConfigError(f"{chave} inválido na importação: {valor!r}") from exc
        else:
            setattr(candidato, chave, valor)
    # Domínio de cada chave (cover/catalog/data/limite...) também.
    for chave, valor in valores.items():
        if chave not in ("since_date", "before_date"):  # intervalo é do candidato
            validar_definicao(chave, valor, pasta)
    if "lyrics_separate_translation" in valores and "lyrics_translation_layout" not in valores:
        candidato.lyrics_translation_layout = ""  # legado importado manda
    candidato.validate()
    if dry_run:
        return sorted(valores)
    salvar(candidato, pasta)
    return sorted(valores)
