# Qualidades pedidas (tier do plano, nunca promessa do conteúdo):
#   0 = MP3 128 kbps   1 = MP3 320 kbps   2 = FLAC
# O stream completo do Deezer é protegido e este programa não o
# descriptografa: sem --preview, o download degrada com erro claro
# por faixa; com --preview, baixa a prévia oficial de 30s da API
# pública e a qualidade real mostrada é a dela.
QUALITY_MAP = {0: "MP3_128", 1: "MP3_320", 2: "FLAC"}
QUALITY_BY_NAME = {v: k for k, v in QUALITY_MAP.items()}
QUALITY_LABELS = {
    0: "MP3 128 kbps (stream protegido; prévia oficial com --preview)",
    1: "MP3 320 kbps (stream protegido; prévia oficial com --preview)",
    2: "FLAC (stream protegido; prévia oficial com --preview)",
}
QUALITY_NAMES = {0: "MP3 128", 1: "MP3 320", 2: "FLAC"}
DEFAULT_QUALITY = 2

DEFAULT_FOLDER_FORMAT = "{album_artist} - {album} ({year}) [{quality_tag}]"
DEFAULT_TRACK_FORMAT = "{track_number}. {title}"
DEFAULT_PLAYLIST_FOLDER_FORMAT = "{playlist_name}"
