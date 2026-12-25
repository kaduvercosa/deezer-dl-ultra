# Letras

A API pública do Deezer não entrega letras: a busca é a cascata de
provedores substituíveis do ultra-core (LRCLIB, Musixmatch,
BiniLyrics etc.), com ISRC/UPC/duração como identidade e
MusicBrainz como fallback de identidade quando ligado.

`lyrics_format` (lrc/ttml/ambos) e `lyrics_location`
(embutida/arquivo/ambos) são independentes; `lyrics_word_sync`
grava sincronização por palavra quando a fonte oferece; tradução
humana vence, automática (Google web) só opt-in com aviso. O
provedor vencedor aparece na tela do Atalho e no slot 07 do
COMMENT. Retroativo: `dzdl lyrics [pasta]`.
