# Letras

Com login ARL, a letra do próprio Deezer (gateway) tem
prioridade no download completo. Sem ela, a busca é a cascata de
provedores substituíveis do ultra-core (LRCLIB, Musixmatch,
BiniLyrics etc.), com ISRC/UPC/duração como identidade e
MusicBrainz como fallback de identidade quando ligado. No
retroativo (`dzdl lyrics`), sem `--force` só as saídas que faltam
(local × formato) são gravadas; letra embutida existente (USLT no
MP3, ©lyr no M4A) nunca é trocada.

`lyrics_format` (lrc/ttml/ambos) e `lyrics_location`
(embutida/arquivo/ambos) são independentes; `lyrics_word_sync`
grava sincronização por palavra quando a fonte oferece; tradução
humana vence, automática (Google web) só opt-in com aviso. O
provedor vencedor aparece na tela do Atalho e no slot 07 do
COMMENT. Retroativo: `dzdl lyrics [pasta]`.
