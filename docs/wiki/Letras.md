# Letras

A busca é a cascata de provedores substituíveis do ultra-core
(LRCLIB, Musixmatch, BiniLyrics etc.), com ISRC/UPC/duração como
identidade e MusicBrainz como fallback de identidade quando ligado
(`musicbrainz`). Sem resultado dos provedores, a letra do próprio
Deezer (gateway, com login ARL) entra como fallback — sempre na
mesma matriz formato × local, nunca embutida à força. Faixa já
existente completa só as saídas de letra que faltam, sem rebaixar o
áudio. Letra sincronizada sem tradução, com origem de provedor
registrada e idioma alvo configurado, busca bilíngue melhor mesmo
sem `--force`: só candidata bilíngue de nível estritamente melhor
entra (humana no alvo > automática no alvo opt-in > humana fora
do alvo > monolíngue; existente es+en sobe p/ PT); sem bilíngue melhor, a existente
fica como preservada, sem loop de retry.

## Só sincronizada por padrão

`only_synced_lyrics = true` é o padrão: letra sem sincronia da
cascata ou do próprio Deezer (e TTML sem tempos) é descartada,
mesmo quando a saída está ausente — no download, na fila/Atalho,
no retroativo e com `--force`. Letra existente nunca é apagada nem
rebaixada por isso, e o resumo diz quando só havia sem sincronia.
Para aceitar sem sincronia, ponha `only_synced_lyrics = false`
explicitamente no `config.ini` (o `config completar` nunca
sobrescreve esse `false`). A busca tem teto total por faixa, com
etapa visível e aviso de demora transitório. O idioma no COMMENT/
resumo é o da letra entregue (detecção do texto vence metadado do
provedor: português não aparece EN, bilíngue aparece `EN+PT` e
desconhecido não vira EN). No TTML, português sai
`xml:lang="pt-BR"` na raiz e candidata com duração divergente
da faixa é descartada sem publicar. O índice exibido é a
posição/total do lote ou da fila (`[01/01]` em link único), com a
faixa do álbum separada (`faixa 08 do álbum`), nunca `[08/01]`.

## Formato × local (independentes)

- `lyrics_format`: `lrc` (padrão), `ttml` ou `ambos`.
- `lyrics_location`: `embutida` (padrão), `arquivo` ou `ambos`.
  No padrão não nasce `.lrc` solto (`save_lrc = false`; legado
  em `true` sem `lyrics_location` continua valendo `ambos`).
- `lyrics_word_sync`: `false` por padrão. O Neutron só mostra
  LRC linha por linha (não funciona letra a letra/palavra):
  candidata ou existente com marcas por palavra/letra é entregue
  linha por linha na conversão/`--force`, original e tradução no
  mesmo timestamp. Sincronização por palavra só com escolha
  explícita (`lyrics_word_sync = true`).
- Bilíngue é intercalada no campo principal, original e tradução
  no mesmo timestamp (Neutron mostra uma abaixo da outra); campo
  separado `LYRICS-<LANG>` fica como extra. Existente monolíngue
  sobe p/ bilíngue sincronizada já gravada (sidecar `.lrc`, TTML
  embutido/arquivo ou campo separado, mesmo com tempos diferentes
  entre original e tradução) sem rede e sem rebaixar; no padrão
  LRC, TTML existente não conta como saída LRC pronta — converte.
  Com `--force`, se a candidata nova não serve, a conversão local
  completa a matriz e alinha tempos diferentes do par no tempo do
  original. Fora da escolha nada é apagado (campo, TTML e sidecar
  ficam) e vazio nunca apaga valor existente.
- Prioridade de entrega: tradução humana no idioma alvo (padrão pt-BR; Deezer primeiro) > tradução automática no alvo (opt-in) > tradução humana fora do alvo (ex.: EN) > monolíngue.
  EN de detecção fraca é reserva e não bloqueia LrcRed PT;
  `lyrics_translation_lang` ausente vale pt-BR (nativa pede
  `Accept-Language: pt-BR`), explícito/vazio preservados.
  Tradução automática (Google web) vem
  opcional e desligada por padrão (`lyrics_auto_translation = false`,
  como nos irmãos); quando ativada, sem tradução humana no alvo, as linhas
  são enviadas ao Google, com original e tradução no mesmo
  timestamp/campo LYRICS e COMMENT marcando a fonte e o tipo.
- O provedor vencedor aparece na tela do Atalho e no slot 07 do
  COMMENT.

Flags nos modos de download: `--lyrics-format`,
`--lyrics-location`, `--lyrics-word-sync`,
`--lyrics-auto-translation` e `--lyrics-provider`.

## Retroativo

`dzdl lyrics [pasta]` (flags/painel/bloco/resumo iguais ao qobuz;
`--lyrics-format`/`--lyrics-location`/`--lyrics-auto-translation`/
`--concurrency`/`--watch`/`--no-undo`/`--undo-list`/`--undo-force`,
aliases em português mantidos): sem `--force`, as saídas que
faltam (local × formato) são gravadas e letra existente sem
sincronia (plana/metadata/manual) sobe p/ sincronizada válida no
mesmo campo, com o COMMENT trocando provedor/sincronia; sem
sincronizada, a existente fica intacta. Com `--force`, rebusca tudo pela
config atual, sem prompt e ignorando resume/incremental, e
sobrescreve com nível igual ou melhor (Deezer traduzido troca a
externa traduzida); sem candidata válida melhor ou igual, a
existente traduzida nunca é apagada nem rebaixada. Valor
existente nunca é apagado com vazio; motivo conciso por item
quando não dá.
