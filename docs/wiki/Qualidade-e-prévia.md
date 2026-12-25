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
