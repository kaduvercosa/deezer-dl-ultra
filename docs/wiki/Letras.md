# Letras

A busca é a cascata de provedores substituíveis do ultra-core
(LRCLIB, Musixmatch, BiniLyrics etc.), com ISRC/UPC/duração como
identidade e MusicBrainz como fallback de identidade quando
ligado. Sem resultado dos provedores, a letra do próprio Deezer
(gateway, com login ARL) entra como fallback — sempre na mesma
matriz formato × local, nunca embutida à força. Faixa já existente
completa só as saídas de letra que faltam, sem rebaixar o áudio.
No retroativo (`dzdl lyrics`), sem `--force` só as saídas que
faltam (local × formato) são gravadas; letra embutida existente
(USLT no MP3, ©lyr no M4A) nunca é trocada.

`lyrics_format` (lrc/ttml/ambos) e `lyrics_location`
(embutida/arquivo/ambos) são independentes; `lyrics_word_sync`
grava sincronização por palavra quando a fonte oferece; tradução
humana vence, automática (Google web) só opt-in com aviso. Flags
nos modos de download: `--lyrics-format`, `--lyrics-location`,
`--lyrics-word-sync`, `--lyrics-auto-translation` e
`--lyrics-provider`. O provedor vencedor aparece na tela do Atalho
e no slot 07 do COMMENT. Retroativo: `dzdl lyrics [pasta]`.
