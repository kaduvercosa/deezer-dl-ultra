# Qualidades pedidas (tier/teto, nunca promessa do conteúdo):
#   0 = MP3 128 kbps   1 = MP3 320 kbps   2 = FLAC
#   3 = teto Hi-Res FLAC até 24-bit/192 kHz
# O 3 não inventa formato da API: pede o mesmo formato conhecido
# "FLAC" do 2 e só o arquivo sondado prova se veio acima de
# 16-bit/44,1 kHz (fallback avisa; pasta usa a qualidade real).
# Com login ARL e backend Blowfish instalado, baixa o stream completo
# autorizado pelo plano da conta (com fallback se permitido).
# Sem login ou com --preview, baixa apenas a prévia oficial de 30s.
QUALITY_MAP = {0: "MP3_128", 1: "MP3_320", 2: "FLAC", 3: "FLAC"}
# FLAC continua nomeando o 2: o 3 é teto sobre o mesmo formato.
QUALITY_BY_NAME = {"MP3_128": 0, "MP3_320": 1, "FLAC": 2}
QUALITY_LABELS = {
    0: "MP3 128 kbps (ARL para completo; --preview para 30s)",
    1: "MP3 320 kbps (ARL para completo; --preview para 30s)",
    2: "FLAC (ARL para completo; --preview para 30s)",
    3: "FLAC Hi-Res, teto 24bit/192kHz (pede o FLAC conhecido; entregue sondado, fallback avisa)",
}
QUALITY_NAMES = {0: "MP3 128", 1: "MP3 320", 2: "FLAC", 3: "FLAC Hi-Res (teto 24/192)"}
DEFAULT_QUALITY = 2

DEFAULT_FOLDER_FORMAT = "{album_artist} - {album} ({year}) [{quality_tag}]"
DEFAULT_TRACK_FORMAT = "{track_number}. {title}"
DEFAULT_PLAYLIST_FOLDER_FORMAT = "{playlist_name}"
