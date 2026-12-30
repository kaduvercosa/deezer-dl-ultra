# Qualidade e prévia

Qualidade mostrada é sempre a real do conteúdo entregue, sondada
do arquivo: faixa completa é `FLAC 24bit/192kHz`,
`FLAC 16bit/44,1kHz`, `MP3 320 kbps` ou `MP3 128 kbps` conforme o
plano da conta e o fallback; prévia é `MP3 prévia 30s · N kbps`
(terminal, resumo, COMMENT slot 02.1 e pasta `[MP3 prévia]`). O
tier/teto pedido (0=MP3 128, 1=MP3 320, 2=FLAC, 3=teto Hi-Res
FLAC até 24-bit/192 kHz) nunca é prometido como entregue: o 3
pede `FLAC_24` primeiro (token fresco principal e substituta,
formato por fora), cai p/ `FLAC`/MP3 com aviso e só o arquivo
sondado prova se veio acima de
16-bit/44,1 kHz. O padrão é `quality = 3` (valor já salvo no
config é preservado; `--quality 2` força FLAC CD). Com ele a pasta do álbum/faixa ganha a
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
resumo e no Atalho (pedido × entregue) **com o motivo registrado
da Media API**; COMMENT e pasta seguem só com a qualidade real,
sem o teto configurado. O programa consulta apenas a Media API
com o `license_token` da própria conta, sem forjar URLs legadas
para contornar o plano.

## Erro certo, sem falso sucesso

Recusa da Media API não some nem vira chute: cada tentativa
recusada aparece com formato, categoria e código/mensagem
sanitizados — **entitlement/plano**, **formato indisponível para
a faixa**, **DRM/proteção**, **região/direitos territoriais** ou
**sessão/token** só são afirmados quando a resposta do Deezer diz
isso; código desconhecido fica "causa não classificada" e HTTP
403 é dito como ambíguo (entitlement, região ou licença/URL
expirada). Com fallback permitido, o erro final lista
`FLAC -> MP3_320 -> MP3_128` recusados; com `--no-fallback`, diz
que formato menor não foi tentado. Entitlement provado/não
confirmado e país da licença entram como contexto, nunca como
causa inventada. FLAC entregue até CD avisa "formato FLAC foi
entregue, mas sem Hi-Res provado" (a entrega, sozinha, não prova
se o limite é entitlement, catálogo/formato ou região); qualidade
real não sondada avisa "não provada" em vez de contar como
sucesso; faixa substituta (`FALLBACK` do Deezer) avisa mesmo na
qualidade pedida; e conteúdo cuja assinatura não confere com o
formato liberado (HTML/lixo no lugar de FLAC/MP3) para com erro
de formato, nada gravado.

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

Com lossless provado tenta o teto Hi-Res pedindo `FLAC_24`
(Hi-Res provado `false` limita ao FLAC comum; não confirmado não
vira falso), sonda o arquivo entregue, dá o veredito acima ou não
de 16-bit/44,1 kHz, mostra só headers sanitizados (allowlist sem
cookie/token/URL assinada), relata marcador de DRM sem contorno e
avisa fallback; entitlement lossless/HQ não confirmado não baixa
nada. Baixar já usa o teto por padrão (`quality = 3`); para
forçar FLAC CD numa rodada: `dzdl dl "<URL>" --quality 2`. No CI, o workflow `canary.yaml` roda o
mesmo contrato só com mock/fixture, sem segredo, e a sonda pública
diária avisa se a API pública desligar (fim anunciado para 2027).
