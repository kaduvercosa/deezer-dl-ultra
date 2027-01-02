# Qualidades pedidas (tier/teto, nunca promessa do conteúdo):
#   0 = MP3 128 kbps   1 = MP3 320 kbps   2 = FLAC
#   3 = teto Hi-Res FLAC até 24-bit/192 kHz
# O 3 pede FLAC_24 primeiro (provado na conta Premium BR em
# 2026-12-30) e cai p/ FLAC/MP3 com aviso; só o arquivo sondado
# prova bits/taxa reais (pasta usa a qualidade real).
# Com login ARL e backend Blowfish instalado, baixa o stream completo
# autorizado pelo plano da conta (com fallback se permitido).
# Sem login ou com --preview, baixa apenas a prévia oficial de 30s.
QUALITY_MAP = {0: "MP3_128", 1: "MP3_320", 2: "FLAC", 3: "FLAC_24"}
QUALITY_BY_NAME = {"MP3_128": 0, "MP3_320": 1, "FLAC": 2, "FLAC_24": 3}
QUALITY_LABELS = {
    0: "MP3 128 kbps",
    1: "MP3 320 kbps",
    2: "FLAC",
    3: "FLAC Hi-Res (teto 24/192)",
}
QUALITY_NAMES = {0: "MP3 128", 1: "MP3 320", 2: "FLAC", 3: "FLAC Hi-Res (teto 24/192)"}
DEFAULT_QUALITY = 3  # padrão Hi-Res; quality salvo no config é preservado

# Templates padrão iguais ao núcleo compartilhado (mesma organização
# em disco do qobuz/tidal): tipo/artista - álbum (ano) [qualidade],
# número + título base + 🅴 (explícita), playlists em Playlist/<nome>. Quem já
# tem template gravado no config.ini mantém o seu; pasta no layout
# antigo (sem tipo/Playlist) continua sendo encontrada p/ existente.
try:
    from ultra_core.biblioteca.nomes import DEFAULT_FOLDER as _PASTA_NUCLEO
    from ultra_core.biblioteca.nomes import DEFAULT_TRACK as _FAIXA_NUCLEO
    from ultra_core.biblioteca.nomes import PLAYLIST_FOLDER as _PLAYLIST_NUCLEO
except Exception:  # núcleo antigo sem os templates: literais iguais
    _PASTA_NUCLEO = "{release_type}/{album_artist} - {album_title} ({year}) [{quality_tag}]"
    _FAIXA_NUCLEO = "{track_number}. {track_title_base} {explicit}"
    _PLAYLIST_NUCLEO = "Playlist"

DEFAULT_FOLDER_FORMAT = _PASTA_NUCLEO
# Padrão do deezer inclui {version} explícito depois do título
# (sem duplicar: título entra sem a versão quando {version} está
# no template; 🅴 depois da versão, último token). Quem já tem
# track_format gravado no config.ini mantém o seu.
DEFAULT_TRACK_FORMAT = "{track_number}. {track_title_base} {version} {explicit}"
DEFAULT_MULTIPLE_DISC_TRACK_FORMAT = "{disc_number}.{track_number} - {track_title_base} {version} {explicit}"
DEFAULT_PLAYLIST_FOLDER_FORMAT = _PLAYLIST_NUCLEO + "/{playlist_name}"
# Layout anterior (pré-paridade), só p/ localizar existente.
LEGACY_FOLDER_FORMAT = "{album_artist} - {album} ({year}) [{quality_tag}]"
LEGACY_PLAYLIST_FOLDER_FORMAT = "{playlist_name}"
