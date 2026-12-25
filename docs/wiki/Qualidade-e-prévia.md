# Qualidade e prévia

Qualidade mostrada é sempre a real do conteúdo entregue, sondada
do arquivo: faixa completa é `FLAC 16bit/44,1kHz`, `MP3 320 kbps`
ou `MP3 128 kbps` conforme o plano da conta e o fallback; prévia é
`MP3 prévia 30s · N kbps` (terminal, resumo, COMMENT slot 02.1 e
pasta `[MP3 prévia]`). O tier pedido (0=MP3 128, 1=MP3 320,
2=FLAC) é chamado de tier e nunca prometido como entregue: se o
arquivo sondado é 128 kbps, é 128 kbps que aparece. Sem login ARL
e sem `--preview`, cada faixa degrada com erro claro, sentinela
`.missing.txt` e `retry` coerentes.

Se o Deezer não liberar o formato pedido e o fallback entregar
qualidade menor, a faixa sai com aviso de fallback na árvore, no
resumo e no Atalho (pedido × entregue); COMMENT e pasta seguem só
com a qualidade real, sem o teto configurado.

Canário na sua conta (opt-in, uma linha, saída sanitizada sem
credencial): `dzdl doctor --canario-qualidade "<URL ou ID da
faixa>"` tenta só o maior formato que o entitlement provado libera,
sonda o arquivo entregue e avisa fallback; entitlement não
confirmado não baixa nada. No CI, o workflow `canary.yaml` roda o
mesmo contrato só com mock/fixture, sem segredo.
