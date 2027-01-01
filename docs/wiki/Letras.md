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

## Só sincronizada, sem exceção

`only_synced_lyrics = true` é regra absoluta: letra sem sincronia
da cascata, do próprio Deezer, de sidecar ou de `UNSYNCEDLYRICS`
(e TTML sem tempos) nunca é gravada como entrega nova, mesmo
quando a saída está ausente — no download, na fila, no retry, no
Atalho, em `lyrics`, em `tags` e com `--force`. `false` legado no
config e `--no-only-synced-lyrics` em comando/fila antigos são
aceitos sem efeito, para nada quebrar, mas nunca reabrem plain.
Sem sincronizada, nada grava. Plain existente nunca é apagada nem
rebaixada: ela só sobe p/ sincronizada válida no mesmo alvo e,
sem ela, fica intacta; `UNSYNCEDLYRICS` preexistente é campo
separado e também não é apagado nem copiado p/ o principal.

No LrcRed, identidade forte vence duração divergente: ISRC exato,
ou UPC+título+artista exatos, ou artista+título+álbum exatos
aceitam, por exemplo, PRISCILLA — HIGH (faixa de 2:12) com letra
até 2:28. Sem identidade forte, a tolerância de duração continua
valendo e candidata divergente é descartada. A busca tem teto total por faixa, com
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
- `lyrics_word_sync`: `false` por padrão entrega LRC e TTML linha
  por linha (o Neutron só mostra LRC assim; não funciona letra a
  letra/palavra): candidata ou existente com marcas/spans por
  palavra é entregue linha por linha na conversão/`--force`.
  `true` preserva palavra por palavra nos dois formatos. Nos dois
  modos, original e tradução ficam no mesmo timestamp/`begin`.
- Layout da tradução (`lyrics_translation_layout`): `juntas` é o
  padrão de fato dos players — original e tradução intercalados
  no campo canônico `LYRICS`, mesmo timestamp (Neutron mostra
  uma abaixo da outra), sem campo `LYRICS-<LANG>` duplicado.
  `separadas` é opt-in: `LYRICS` só com o original sincronizado
  e `LYRICS-<LANG>` só com a tradução, sem tradução na
  principal. Aviso: nenhum player comum lê `LYRICS-<LANG>`,
  então em separadas a tradução fica invisível na maioria dos
  players (serve p/ arquivo/ferramenta que lê o campo).
  Compatibilidade: `lyrics_separate_translation = true`
  equivale a separadas e `false` a juntas; com os dois no
  arquivo, o layout explícito vence. Flags:
  `--lyrics-translation-layout juntas|separadas` (legado
  `--lyrics-separate-translation`/`--no-lyrics-separate-translation`).
- Matriz formato × local sem duplicar: o layout muda só a tag
  LRC embutida. TTML (embutido ou arquivo) guarda a tradução no
  bloco próprio nos dois layouts e o sidecar `.lrc` continua
  intercalado nos dois (é a única forma de a tradução existir
  no arquivo); fora da LRC embutida nenhum campo é criado nem
  apagado.
- `--force` migra o estado existente conforme a config: juntas
  intercala principal monolíngue + campo e remove só a
  duplicata exata da tradução já na principal; separadas separa
  a principal intercalada em original + campo. Alternativa
  diferente, outro idioma e valores restantes de multivalor são
  preservados (em separadas a tradução entra como valor a mais
  ao lado da alternativa). Sem `--force`, nada é reescrito à
  toa: campo existente fica em juntas e principal intercalada
  fica em separadas; entrega nova já nasce no layout.
  Existente monolíngue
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
`--lyrics-translation-layout`, `--lyrics-auto-translation` e
`--lyrics-provider`.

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
