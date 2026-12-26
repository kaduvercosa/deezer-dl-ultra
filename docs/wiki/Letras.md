# Letras

A busca é a cascata de provedores substituíveis do ultra-core
(LRCLIB, Musixmatch, BiniLyrics etc.), com ISRC/UPC/duração como
identidade e MusicBrainz como fallback de identidade quando ligado
(`musicbrainz`). Sem resultado dos provedores, a letra do próprio
Deezer (gateway, com login ARL) entra como fallback — sempre na
mesma matriz formato × local, nunca embutida à força. Faixa já
existente completa só as saídas de letra que faltam, sem rebaixar o
áudio.

## Formato × local (independentes)

- `lyrics_format`: `lrc`, `ttml` ou `ambos`.
- `lyrics_location`: `embutida`, `arquivo` ou `ambos`.
- `lyrics_word_sync`: sincronização por palavra quando a fonte
  oferece.
- Tradução humana de qualquer provedor vence; tradução automática
  (Google web) vem ligada por padrão (`lyrics_auto_translation = true`; desligue no config), com aviso
  de que as linhas são enviadas ao Google, original e tradução no
  mesmo timestamp e COMMENT marcando "tradução automática".
- O provedor vencedor aparece na tela do Atalho e no slot 07 do
  COMMENT.

Flags nos modos de download: `--lyrics-format`,
`--lyrics-location`, `--lyrics-word-sync`,
`--lyrics-auto-translation` e `--lyrics-provider`.

## Retroativo

`dzdl lyrics [pasta]`: sem `--force`, só as saídas que faltam
(local × formato) são gravadas; letra embutida existente (USLT no
MP3, ©lyr no M4A) nunca é trocada. Valor existente nunca é apagado
com vazio.
