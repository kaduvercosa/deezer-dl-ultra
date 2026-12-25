# Biblioteca local

`tags` agrupa por álbum, unifica o gênero do álbum conforme
`multi_value_tags` e força a ordem canônica das 8 categorias do
COMMENT (notas do usuário na 08). `organize` leva relacionados
(`.lrc`/`.ttml` da faixa; capa/M3U/sentinela/Tracklist do álbum),
remove pasta que acaba vazia, avisa desconhecido que fica e grava
diário p/ `organize --undo`. `inspect` mostra qualidade real
sondada; `doctor` sonda o FFmpeg (`ffmpeg_location`).
