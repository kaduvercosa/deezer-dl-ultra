# Qualidade e prévia

Qualidade mostrada é sempre a real do conteúdo entregue, sondada
do arquivo: prévia é `MP3 prévia 30s · N kbps` (terminal, resumo,
COMMENT slot 02.1 e pasta `[MP3 prévia]`). O tier pedido
(0=MP3 128, 1=MP3 320, 2=FLAC) é chamado de tier e nunca prometido
como entregue, porque o stream completo é protegido e não é
descriptografado. Sem `--preview`, cada faixa degrada com erro
claro, sentinela `.missing.txt` e `retry` coerentes.
