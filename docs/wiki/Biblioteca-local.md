# Biblioteca local

Modos que trabalham sobre os arquivos já baixados, sem rede de
download:

- `tags [pasta]` — retag agrupado por álbum: unifica o gênero do
  álbum conforme `multi_value_tags` (ligado: uma tag por
  artista/gênero/compositor; desligado: todos numa tag separados
  por vírgula) e força a ordem canônica das 8 categorias do COMMENT
  (notas do usuário na 08), mesmo quando só reordena.
  TITLESORT/ALBUMSORT são cópia exata de TITLE/ALBUM (download e
  retroativo), corrigindo código de ordenação antigo errado.
  Explícita leva exatamente um 🅴 como último token no nome do
  arquivo, no TITLE e no TITLESORT -- e também na busca, no
  tracklist/booklet, no organize, nos retroativos, no inspect,
  no terminal e nas playlists, nunca `[E]` novo mesmo com
  template customizado ou sem `{explicit}` (limpa, nenhum), com
  advisory completo
  (`EXPLICIT`/`ITUNESADVISORY`/`RATING`, `rtng` nativo no M4A);
  `tags` online renomeia só o marcador sem sobrescrever destino
  existente, offline reconcilia do próprio arquivo e o
  `organize` usa o mesmo marcador.
  Relatório ao final; valor existente nunca é apagado com vazio.
- `organize [pasta]` — reorganiza pastas/nomes pelas tags, levando
  os relacionados (`.lrc`/`.ttml` da faixa; capa/M3U/sentinela/
  Tracklist do álbum), remove pasta que acaba vazia, avisa
  desconhecido que fica e grava diário para `organize --undo`
  (com a pasta/perfil/diário usados).
- `lyrics [pasta]` — letras retroativas (ver [[Letras]]).
- `duplicates` — duplicatas por conteúdo ou `--por-isrc`;
  `cleanup` — limpeza (simula; `--apagar` remove).
- `library` (listar/resumo/artistas/albuns/sem-letra/sem-tags/sem-capa/sem-id/formatos/generos/anos),
  `stats`, `scan` (disco x catálogo)/`sync-db` — catálogo/índice local.
- `inspect [arquivo|pasta] [outro]` — igual qobuz: sem caminho ou
  com pasta abre navegador `prompt_toolkit`; arquivo detalhado por
  padrão (técnico, tags agrupadas/outras, COMMENT, links, capas,
  letras, diagnóstico) com espectro/autenticidade sem numpy
  (corte/Nyquist/veredito + gráfico HTML; `--sem-espectro` pula);
  `--completo` decode + volume/pico, `--auditar` faltas +
  qualidade da pasta/COMMENT contra o real, `--comparar` por
  caminho relativo ou simulação do catálogo, `--abrir
  deezer|album|artista|apple|apple-album`.
- `artists` — artistas da biblioteca/conta agrupados por caixa,
  com vista parcial (`--limit`/`--minimo`) avisada.
- `--force` sozinho nunca apaga/move/grava: `cleanup` pede
  `--apagar`, `duplicates` pede `--mover`, `scan` pede `--gravar`;
  catálogo local mescla sem truncar em `--limit`/subpasta e
  corrompido só recria com `--force` + backup. Undo de
  tags/lyrics/organize/duplicates é parcial e retentável.
- `doctor` — diagnóstico: login, config, ultra-core, FFmpeg
  (`ffmpeg_location`), pasta e API.

`tags` cobre FLAC/MP3/M4A/Opus/Ogg, com `--offline`,
`--suggest-names`, `--continuous-track-numbers` e capas
retroativas (`--covers-only`/`--both`/`--force-covers`) e
`--force` (tags+COMMENT deduplicado pela config atual e capa
ausente/Deezer completada sem rebaixar Apple validada; troca sem
melhoria só com `--force-covers` e Apple validada, miss/timeout/
exceção da Apple cacheados por álbum; sem prompt, ignorando
resume/incremental; `--offline --force` só local);
`--max-workers` e `--limit` valem nos modos locais.
`duplicates --por-isrc` agrupa a mesma gravação. `library`
aceita ações (`listar`, `resumo`, `artistas`, `albuns`,
`sem-letra`, `sem-tags`) e `scan` compara disco x catálogo do
`sync-db` (novos, sumidos, sem `DEEZER_ID`, sem ISRC).
`sync-favorites`/`sync-playlist` têm diff nominal com confirmação
e órfãs p/ `_removidas/` (`-y/--force`, `--download-new`,
`--download-missing`, `--every MIN`, `--dry-run`) e `watch [pasta]` observa a
pasta completando letras de áudios novos/alterados.
`tags --calcular-replaygain` mede o áudio com FFmpeg/EBU R128
(-18 LUFS, via ultra-core) e preenche só `REPLAYGAIN_TRACK_GAIN/PEAK`
ausentes ou zerados; valor válido é preservado e sem FFmpeg nada é
gravado. `tags`/`lyrics` aceitam `--resume` (continua execução
interrompida) e `--incremental` (só novo/alterado); o progresso mora
na pasta de config do perfil, é marcado por arquivo e por etapa
(tags x ReplayGain; ReplayGain pendente sem FFmpeg não vira
"feito") e dry-run nunca o grava. Nas letras o progresso é por
formato/local pedidos: trocar `--formato/--local` com
`--incremental` processa a saída nova, arquivo externo apagado
volta para a fila e `--force` ignora o checkpoint. O retag
incremental calcula gênero e numeração contínua no álbum inteiro,
não só nas faixas alteradas. No download:
blacklist (`-b`), `--verify-download`, `--no-*-tag` e automação
(`--on-complete/--on-error/--on-finish`, `--webhook`, `--ntfy`,
`--rescan`) iguais aos irmãos; `dzdl hooks` mostra o estado sem
expor segredo.

Homônimos: destino é reservado por faixa antes do lote (sufixo
`[ID]` no desempate) e a origem é lida do `DEEZER_ID` nativo;
existente de outro ID nunca é pulado nem retagado.
