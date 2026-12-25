# Biblioteca local

`tags` agrupa por álbum, unifica o gênero do álbum conforme
`multi_value_tags` e força a ordem canônica das 8 categorias do
COMMENT (notas do usuário na 08). `organize` leva relacionados
(`.lrc`/`.ttml` da faixa; capa/M3U/sentinela/Tracklist do álbum),
remove pasta que acaba vazia, avisa desconhecido que fica e grava
diário p/ `organize --undo`. `inspect` mostra qualidade real
sondada; `doctor` sonda o FFmpeg (`ffmpeg_location`).

`tags` cobre FLAC/MP3/M4A/Opus/Ogg, com `--offline`,
`--suggest-names`, `--continuous-track-numbers` e capas
retroativas (`--covers-only`/`--both`/`--force-covers`);
`--max-workers` e `--limit` valem nos modos locais.
`duplicates --por-isrc` agrupa a mesma gravação. `library`
aceita ações (`listar`, `resumo`, `artistas`, `albuns`,
`sem-letra`, `sem-tags`) e `scan` compara disco x catálogo do
`sync-db` (novos, sumidos, sem `DEEZER_ID`, sem ISRC).
`sync-favorites`/`sync-playlist` têm diff (`--download-new`,
`--download-missing`, `--every MIN`) e `watch [pasta]` observa a
pasta completando letras de áudios novos/alterados.
