# Qualidades pedidas (tier do plano, nunca promessa do conteúdo):
#   0 = MP3 128 kbps   1 = MP3 320 kbps   2 = FLAC
# Com login ARL e backend Blowfish instalado, baixa o stream completo
# autorizado pelo plano da conta (com fallback se permitido).
# Sem login ou com --preview, baixa apenas a prévia oficial de 30s.
QUALITY_MAP = {0: "MP3_128", 1: "MP3_320", 2: "FLAC"}
QUALITY_BY_NAME = {v: k for k, v in QUALITY_MAP.items()}
QUALITY_LABELS = {
    0: "MP3 128 kbps (ARL para completo; --preview para 30s)",
    1: "MP3 320 kbps (ARL para completo; --preview para 30s)",
    2: "FLAC (ARL para completo; --preview para 30s)",
}
QUALITY_NAMES = {0: "MP3 128", 1: "MP3 320", 2: "FLAC"}
DEFAULT_QUALITY = 2

DEFAULT_FOLDER_FORMAT = "{album_artist} - {album} ({year}) [{quality_tag}]"
DEFAULT_TRACK_FORMAT = "{track_number}. {title}"
DEFAULT_PLAYLIST_FOLDER_FORMAT = "{playlist_name}"
