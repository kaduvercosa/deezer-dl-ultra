# Qualidade e prévia

Qualidade mostrada é sempre a real do conteúdo entregue, sondada
do arquivo: faixa completa é `FLAC 24bit/192kHz`,
`FLAC 16bit/44,1kHz`, `MP3 320 kbps` ou `MP3 128 kbps` conforme o
plano da conta e o fallback; prévia é `MP3 prévia 30s · N kbps`
(terminal, resumo, COMMENT slot 02.1 e pasta `[MP3 prévia]`). O
tier/teto pedido (0=MP3 128, 1=MP3 320, 2=FLAC, 3=teto Hi-Res
FLAC até 24-bit/192 kHz) nunca é prometido como entregue: o 3
pede o mesmo formato conhecido `FLAC` da API, sem inventar
formato/campo, e só o arquivo sondado prova se veio acima de
16-bit/44,1 kHz. Com `quality = 3` a pasta do álbum/faixa ganha a
etiqueta real (`[FLAC 24／192]` uniforme, `[FLAC 24／192 · 16／44.1]`
misto; `／` porque `/` é separador de caminho), qualidade
desconhecida não etiqueta e playlist não renomeia. Sem login ARL
e sem `--preview`, cada faixa degrada com erro claro, sentinela
`.missing.txt` e `retry` coerentes. DRM detectado na entrega
(boxes `pssh`/`sinf`/`schm`/`tenc`/`enca`/`encv`, Widevine,
Content-Type DRM) para com erro claro e nada gravado, sem contorno.

Se o arquivo sondado é 128 kbps, é 128 kbps que aparece — em
terminal, rótulos, resumo, tags e nome da pasta, diferenciando
faixa, álbum e playlist com qualidades mistas.

## Fallback com aviso

Se o Deezer não liberar o formato pedido e o fallback entregar
qualidade menor, a faixa sai com aviso de fallback na árvore, no
resumo e no Atalho (pedido × entregue); COMMENT e pasta seguem só
com a qualidade real, sem o teto configurado. O programa consulta
apenas a Media API com o `license_token` da própria conta, sem
forjar URLs legadas para contornar o plano.

## Sem login

Sem ARL e sem `--preview`, cada faixa degrada com erro claro,
sentinela `.missing.txt` e `retry` coerentes (nada é gravado como
se fosse completo). Com `--preview`, baixa a prévia oficial de 30s
que a API pública entrega, com tags (COMMENT nas 8 categorias),
capa por álbum (Apple HQ primeiro, Deezer por último — `cover_priority`/`--cover-priority`, reuso avisado uma vez) e
letras — nunca rotulada como FLAC/320. Confira os termos do Deezer
para salvar/usar a prévia.

## Entitlement provado, não presumido

HQ/lossless/Hi-Res (`can_stream_hires`) só são afirmados quando a
resposta da conta prova
(campos de `USER.OPTIONS`); ausente, sessão antiga ou OAuth vira
"não confirmado", nunca "Padrão (MP3 128)" por default — padrão só
quando web e mobile provam `false`. Ver [[Login]].

## Canário na sua conta

Opt-in, uma linha, saída sanitizada sem credencial:

```sh
dzdl doctor --canario-qualidade "<URL ou ID da faixa>"
```

Com lossless provado tenta o teto Hi-Res sobre o FLAC conhecido
(Hi-Res provado `false` limita ao FLAC comum; não confirmado não
vira falso), sonda o arquivo entregue, dá o veredito acima ou não
de 16-bit/44,1 kHz, mostra só headers sanitizados (allowlist sem
cookie/token/URL assinada), relata marcador de DRM sem contorno e
avisa fallback; entitlement lossless/HQ não confirmado não baixa
nada. Para baixar com o teto: `dzdl dl "<URL>" --quality 3` (ou
`quality = 3` no config). No CI, o workflow `canary.yaml` roda o
mesmo contrato só com mock/fixture, sem segredo, e a sonda pública
diária avisa se a API pública desligar (fim anunciado para 2027).
