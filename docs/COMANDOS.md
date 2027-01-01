# Comandos do deezer-dl-ultra

Comandos: `dzdl` e `deezer-dl` (mesmo programa). Sem comando, abre a
home (logo DEEZER-DL/ULTRA, DZDL no estreito, painéis do núcleo,
aviso de versão nova do PyPI; `DEEZER_DL_NO_UPDATE_CHECK=1` desliga).
`dzdl <comando> --help` detalha cada um em painéis agrupados.
São 33 comandos de topo no parser (mais os 8 subcomandos de
`fila`). Aliases: `search`=`i`/`interactive`/`fun`,
`sync-playlist`=`sp`, `sync-favorites`=`sf`,
`import-playlist`=`ip`, `duplicates`=`dups`, `cleanup`=`clean`,
`organize` (preserva `Playlist/`; `--include-playlists` inclui)=`rename`, `scan`=`library-scan`,
`artists`=`artist-review`, `library`=`lib`, `doctor`=`check`,
`auth`=`user`/`account`/`me`/`info`/`profile`,
`perfis`=`profiles`, `config`=`cfg`, `update`=`upgrade`,
`adicionar`=`add` (e `fila adicionar`=`fila add`).

## Conta
- `login` — sessão ARL (`--browser`, `--from-browser`, `--web`,
  `--arl`); `--oauth`, `--token`, `--status` (ver `docs/LOGIN.md`)
- `auth` (`user`/`account`/`me`/`info`/`profile`) — estado do login,
  sem expor segredo; `--json` JSON puro
- `logout [-y]` — apagar a sessão guardada
- `config` (`cfg`) — show/path/get/set/reset/completar/perfis/
  preferencias/backup/exportar/importar/validar
  (`reset -y`/`--force` grava padrão com backup; `--dry-run` prévia;
  `--json` JSON puro; sem terminal nunca trava esperando prompt)
- `doctor` (`check`) — diagnóstico (login, stream/backend,
  ultra-core, origem pip/editável/clone, FFmpeg, fonte do catálogo,
  item `Lixeira` do iOS com objeto `trash` no `--json`;
  `--json` sai 1 com falha, `--fix [--force|--dry-run]` força o
  throttle da lixeira sem atropelar desligada/env, `--dry-run`
  nunca apaga e reporta o que liberaria,
  `--canario-qualidade [URL|ID]` veredito Hi-Res na conta)
- `perfil [nome]` / `perfis` (`profiles`) — perfis de configuração
  (`--json`; `perfil --force` recria com backup, `--dry-run` prévia)

## Pipeline de download (único, igual qobuz/tidal)

Direto, fila, retry e delegado pelo ultra-core passam pelos mesmos
estágios, na mesma ordem, com os mesmos erros/existente/`--force`:

1. **Plano** — catálogo, pasta/templates, existente íntegro auditado
   (sem rebaixar) e incompleto/corrompido marcado p/ completar.
2. **Pré-busca paralela** — capa (por álbum, Apple primeiro/Deezer
   última) e letra (cascata Deezer, LrcRed, BetterLyrics, BiniLyrics,
   Musixmatch, Unison, LyricsPlus, SimpMusic, LRCLIB, KuGou,
   Megalobiz; motor único do lote, 15s/fonte em 45s total/faixa)
   largam junto do áudio, sem serializar o lote.
3. **Download** — desenho idêntico ao qobuz: painel inicial do
   conteúdo, `[01/03] Baixando: Título`; sequencial 1 worker com
   barra tqdm desde a largada e ramos ao vivo na árvore
   (`Áudio transferido`, `Letras`,
   `Qualidade`, um só `└─ Concluído: Título`), barra em linha
   própria com a viva da etapa logo abaixo; paralelo com bloco
   atômico na ordem de conclusão (Arquivo com
   métricas/Origem/Letras/Qualidade, sem ramo Capa) e viva
   agregada única no fim; `Capa salva` e o booklet saem antes
   das faixas (também na retomada/existente; existente sai só
   ``Pulando:``). Espera curta não polui; a partir de 5 s -- ou
   já, com motivo conhecido -- só a viva transitória (capa Apple/letra/áudio nomeados,
   provedor/tempo, spinner ASCII), que só sai substituída pela
   próxima permanente e volta embaixo
   se a etapa continua; `sem resposta` aos ~18s, timeout
   `trocando de provedor` (15s/fonte, 45s/faixa, Google
   Tradutor nomeado), quebra pela guia vertical sem cortar
   etapa/provedor/tempo/qualidade e sem repetir índice/título
   da largada/bloco (paralelo só `N esperas`). Atalho/JSON/quiet sem
   viva.
4. **Entrega** — no paralelo, capa/letra fora do worker, sobreposta
   aos downloads seguintes; no sequencial a faixa fecha inteira
   antes da próxima (pré-busca segue sobreposta ao áudio); reserva
   sincronizada entregue no prazo, nunca descartada;
   `--no-pipeline` volta a entrega ao worker.
5. **Tags/COMMENT** — qualidade real entregue, COMMENT canônico sem
   duplicar, letra bilíngue no mesmo campo/timestamps iguais.
6. **Organizar** — pasta final pela qualidade real, relacionados e
   sentinela/M3U/relatórios reconciliados.
7. **Resumo/Atalho** — resumo do núcleo (`RESUMO DO ÁLBUM` etc.) sem `[+]`, qualidade mista agrupada pela real; Atalho só texto
   puro com nome e resumo total, sem barra/heartbeat/JSON.

Primitivas do ultra-core são reusadas quando a versão instalada
aceita (inspeção de assinatura); com ultra-core 0.10.6 do PyPI vale
o fallback compatível, sem depender de API nova.

## Baixar e buscar
- `dl <url|id>` — faixa/álbum/playlist/artista (link curto
  `link.deezer.com`/`deezer.page.link`/`dzr.page.link` resolvido);
  com login ARL baixa a faixa completa conforme o plano da conta;
  `--preview` baixa a prévia oficial de 30s sem login; sem ARL e
  sem `--preview`, erro claro por faixa. `--dry-run` simula sem
  gravar (nem a migração da fila antiga roda). Pipeline: capas por álbum e cascata de letras (motor único do
  lote, prazo total da faixa) em paralelo sobrepostas ao download
  do áudio, entrega fora do worker (`--no-pipeline` volta ao worker), `--adaptive-workers`, `--delay SEG`,
  `--limit-rate 500K|5M` (prévia/capa), `--cover-priority
  apple,deezer|deezer,apple|apple|deezer` (padrão `apple,deezer`:
  capa do Deezer só como última opção se a Apple HQ não encontrar;
  `--no-og-cover` desliga a Apple), `--force` rebaixa e sobrescreve
  o existente pela config atual sem prompt; existente íntegro é
  auditado/completado (capa Apple provada, letra sincronizada,
  tags faltantes, COMMENT deduplicado) sem rebaixar, e
  truncado/prévia/corrompido rebaixa mantendo o original se
  falhar. Planejamento de alvos/artista/
  playlist-como-álbuns/retry em paralelo. `--segment-workers` e
  `--download-parts` foram removidos (stream completo é fronteira;
  chave antiga no config é ignorada).
- `search [termo]` — busca interativa no catálogo (gateway com ARL; pública fallback) sobre o seletor do
  núcleo (`-t track|album|artist|playlist|favorites`, `-n/-l`, `--indice` paginação,
  `-sd` ordenar por data, `-sq/--skip-quality`, `--layout tabela|cartao|compacto`,
  `--multiplo`, `--enfileirar`, `--listar`, `--interativo` textual sem TTY/a-Shell).
  No terminal: ↑↓ mover, espaço marcar, Enter baixar, `f` enfileirar, `→` abrir
  (artista→álbuns→faixas, álbum/playlist→faixas), `←` voltar, `m` mais resultados,
  `s` data, `q` sair; histórico ↑↓ persistido. Sem termo abre menu de tipo
  (faixas/álbuns/artistas/playlists/favoritos; favoritos abre submenu).
  Com termo e sem `-t`, busca faixas. `--atalho` baixa/enfileira o 1º resultado.
- `lucky <termo> [-n N] [-t tipo]` — baixa os N primeiros resultados
  (padrão 1, teto 100), em ordem; falha de um não aborta os demais.
  `--atalho` sem lista, com banner/resumo total.
- `sync-playlist <url>` / `sync-favorites` — diff nominal conta x pasta da
  coleção (`[03/16] Música - Artista [E]`, sem caminho): a baixar, já
  sincronizadas e órfãs. Confirma no terminal; `-y/--yes`, `--force`,
  `--every MIN` e `--atalho` não perguntam. `--download-new` (novos desde a
  última sync), `--download-missing` (faltantes na pasta), `--dry-run` prévia.
  Órfã com `DEEZER_ID` fora da coleção vai p/ `_removidas/` (com `.lrc`/`.ttml`,
  sem sobrescrever/apagar) só após download ok; sem ID nunca sai e pode ser
  reconhecida por ISRC ou título+artista. Repetir é idempotente.
  Pasta de outra coleção homônima é recusada; legada sem dono e
  lista truncada preservam órfãs. Prévia não dispensa download
  completo. Repetir é idempotente.
- `watch [pasta]` — observa a pasta e completa letras de áudios novos/alterados
  (`--intervalo SEG`, `--every MIN`, `--uma-vez`, `--force`); não é alias de favoritos
- `import-playlist <arquivo> [--name NOME]` — TXT/CSV/JSON (Ultra Playlist v1,
  legado, Spotify/Exportify/Last.fm/ListenBrainz) com matching ID/ISRC exato e
  fuzzy: ≥75% aceita, 60–75% pergunta (ou `--auto`), <60% pula. Menu no
  terminal; `--force` sem menu/prompt, `--dry-run` só prévia, `--atalho` sem
  menu/lista. Baixa p/ pasta da playlist (`--name` nomeia); sem rota verificada
  p/ criar playlist na conta Deezer.
- `export-playlist <url|pasta> -o <arquivo>` — manifesto Ultra Playlist v1
  (só metadados, sem caminho local). `--force` sobrescreve sem prompt e é
  idempotente; `--dry-run` prévia sem gravar; `--json` JSON puro.
- Discografia de artista: teto `default_limit` (500, paginado, não 100 fixo);
  filtros `--since/--before DATA`, `--filter-label GRAVADORA`, `--eps` (só EPs),
  `-s/--smart-discography` (tributo/feature/duplicado fora), cada corte avisado
- Flags de download dos irmãos: `-e/--embed-art`, `--embedded-art-size`/
  `--saved-art-size` (50..600/max/org, variante da URL da capa Apple/Deezer),
  `--only-synced-lyrics` (regra absoluta; `--no-only-synced-lyrics`
  legado é aceito sem efeito e nunca reabre plain), `--no-embed-lyrics`, `--ffmpeg-location`,
  `-fbff/--fallback-folder-format`, `--playlist-folder-format`,
  `--multiple-disc-*`, `--no-progress`, `--progress-json`, `--abrir-pasta`,
  `--notificar` (ou `notificar=true`), `--no-credits`/`--with-credits`
  (Tracklist.txt de créditos por álbum), `--musicbrainz` (IDs conferidos)
- `artists [--modo alfabetica|sorteio] [--sem-sincronizar]` (biblioteca +
  favoritos da conta quando a sessão expõe), `fila` (única
  udl/Qobuz/Tidal/Deezer: adicionar/add/listar/nome/repetir/retry/limpar/remover/baixar),
  `adicionar`/`add <url>`, `retry [pasta]`, `atalho`, `sync-db`, `--purge`
  (apaga o índice local `catalogo-local.json`)
- `dl --atalho <url|@fila>`: Atalho do iOS, telas de 32 ordenadas por item
  (Download/Capa/Letra/provedor + sincronia/Tags/Pronta, 1 s/tela) e resumo
  total em texto puro com nome; `adicionar --atalho <url|@arquivo> [flags]`
  guarda as flags no item e confirma com `Artista — Título`;
  `fila baixar|retry [--atalho] [--simular] [N]` consome a ordem global
  delegando qobuz/tidal ao dono; `config reset --force` grava os padrões
  sem prompt (idempotente)
- `--atalho` em `dl`, `search`, `lucky`, `sync-playlist`, `sync-favorites`,
  `import-playlist` e `retry`: Atalho do iOS, telas de 32 ordenadas e resumo
  total em texto puro com nome nos avisos/falhas, sem painel/lista/prompt

## Biblioteca local
- `tags [pasta]` — retag agrupado por álbum em FLAC/MP3/M4A/Opus/Ogg (gênero
  unificado, COMMENT 8 categorias, TITLESORT/ALBUMSORT cópia exata
  de TITLE/ALBUM corrigindo código antigo, relatório; `--offline`, `--suggest-names`,
  `--continuous-track-numbers`, `--tags-only/--covers-only/--both/--force-covers`
  (sem flag de modo, pergunta só em terminal interativo -- a-Shell
  incluso -- depois de validar config/pasta, nunca em
  JSON/quiet/Atalho/report/progress-json; `--force`/`--force-covers`/
  `--musicbrainz`/`--calcular-replaygain` decidem ambos sem
  pergunta e combinações contraditórias são erro de uso; Ctrl+C/EOF
  na pergunta cancelam 130 limpo sem gravar; `--covers-only` não
  grava tag nem ReplayGain, só capa e o slot dela no COMMENT),
  Blocos saem com flush agrupados por álbum (álbuns na ordem da
  varredura, faixas na ordem do álbum; paralelo continua e
  concluído posterior bufferiza até o anterior sair, painel do
  álbum uma vez no início do grupo, linha viva só após 5 s sem
  bloco). `--force` completa/sobrescreve tags+COMMENT deduplicado pela
  config atual e completa capa ausente/Deezer sem rebaixar Apple
  validada (troca sem melhoria só com `--force-covers`, e só se a
  Apple validar outra; sem resultado/timeout/exceção da Apple são
  cacheados por álbum), sem prompt e ignorando
  resume/incremental (`--offline --force` só local),
  `--max-workers` reais, `--limit` corta os tocados depois de
  resume/incremental (painel/JSON distinguem tocados/fora do lote/
  pulados, cálculo sobre o álbum inteiro), erro de catálogo entra
  em JSON/exit, `--musicbrainz` é etapa com checkpoint próprio
  (`--offline`/`--covers-only` explícitos com ele = erro de uso),
  `embed_art=false` respeitado salvo `--force-covers`);
  `--calcular-replaygain [--replaygain-tolerante]` mede com FFmpeg/EBU
  R128 (-18 LUFS) e preenche só `REPLAYGAIN_TRACK_GAIN/PEAK` ausentes/zerados
  (valor válido é preservado; sem FFmpeg, avisa e não grava); `--resume` continua
  execução interrompida e `--incremental` só pega novo/alterado
- `lyrics [pasta]` — letras retroativas igual ao qobuz (painel/bloco/resumo;
  LRC/TTML, --lyrics-format/--lyrics-location/--lyrics-word-sync/
  --lyrics-translation-layout juntas|separadas,
  --lyrics-auto-translation/--no-lyrics-auto-translation
  (aliases --formato/--local/--word-sync/--traducao-automatica),
  --only-synced-lyrics/--no-only-synced-lyrics, --no-lyrics,
  --provedor, --refazer-pausas (só mantém mudança de pausa),
  --max-workers/--concurrency, --watch, --no-undo/--undo-list/
  --undo-force, --resume/--incremental; `--limit` avança depois
  do filtro e sem-letra não bloqueia a fila; provedor inválido é
  erro de uso); `watch [pasta]` retenta falha com backoff, isola
  exceção por arquivo e aceita `--json` (uma varredura), `--limit`
  por varredura e `--undo` do último lote; tradução automática é
  **opt-in** (`lyrics_auto_translation = false` por padrão; ao
  ativar, sem tradução humana, linhas são enviadas ao Google
  Tradutor web); só sincronizada por
  sem exceção (`only_synced_lyrics = true`; sem sincronia é
  descartada mesmo em saída ausente, `false` legado/
  `--no-only-synced-lyrics` sem efeito); sem `--force`
  completa faltante e sobe letra sem sincronia (plana/metadata/
  manual) p/ sincronizada válida no mesmo campo, COMMENT trocando
  provedor/sincronia; sem sincronizada, existente fica intacta.
  Padrão `lrc`+`embutida` (bilíngue intercalada mesmo timestamp,
  Neutron; sem `.lrc` solto). Layout da tradução nas tags:
  `lyrics_translation_layout = juntas` (padrão, intercalada no
  `LYRICS`, sem campo duplicado) ou `separadas` (opt-in: `LYRICS`
  só original e `LYRICS-<LANG>` só tradução — nenhum player
  comum lê esse campo, tradução invisível na maioria deles);
  legado `lyrics_separate_translation` true/false equivale,
  layout explícito vence. TTML guarda a tradução no bloco
  próprio e o sidecar `.lrc` continua intercalado nos dois
  layouts, sem duplicar; fora da LRC embutida nada muda.
  `--force` migra o existente entre layouts (juntas remove só a
  duplicata exata; separadas separa a principal), preservando
  alternativa, outro idioma e multivalor restante; sem force
  nada é reescrito à toa. Existente monolíngue sobe p/
  bilíngue da fonte local (sidecar/TTML/campo separado) sem rede.
  Com `--force` rebusca tudo pela config
  atual sem prompt e sem regredir sincronizada; candidata nova
  sem servir converte localmente (TTML/campo/sidecar, tempos
  diferentes alinhados) sem apagar fora da escolha; motivo conciso por
  item quando não dá. Índice exibido é posição/total do lote/fila
  (`[01/01]` em link único), faixa do álbum separada
  (`faixa 08 do álbum`), nunca `[08/01]`; busca de letra tem teto
  total por faixa com etapa visível e aviso de demora transitório
- `duplicates [--por-isrc] [--mover|--desfazer]` (mantém a cópia de
  maior qualidade; sobras + relacionados p/ `_duplicatas`, sem
  apagar; `--mover --limit` é erro de uso), `cleanup` (simula;
  `--apagar` remove, `--force` sozinho não; `--limit` é orçamento
  único; painel/JSON incluem a lixeira do iOS em `Lixeira`/`trash`,
  simulação reporta o que liberaria), `organize` (relacionados em qualquer caixa, diário
  write-ahead, `--undo` só último lote/parcial, `--show-files`;
  `--force` manda destino ocupado p/ quarentena restaurável),
  `library [listar|resumo|missing|history|review|reconcile|artistas|albuns|sem-letra|sem-tags|sem-capa|sem-id|sem-isrc|formatos|generos|anos] [pasta]`
  (missing = pendências de sentinela + sumidos do catálogo; history =
  sincronizações registradas; review = auditoria só leitura com
  `--report` HTML/CSV e `--duplicates`; reconcile = disco/sentinelas x
  catálogo, `--fix` grava),
  `stats [--artistas|--generos|--anos]`, `scan`/`sync-db` (disco x
  catálogo local mesclado/atômico: `--limit`/subpasta nunca truncam;
  `--gravar` grava, `--force` sozinho não; corrompido só recria com
  `--force` + backup), `artists` (agrupa por caixa, vista parcial
  avisada; `--checklist` exporta e `--sincronizar-checklist` traz os
  [x] de conferidos, espelhável no Apple Notas)
- `inspect [arquivo|pasta] [outro]` igual qobuz: sem caminho ou com
  pasta abre navegador `prompt_toolkit` p/ escolher a faixa
  (`--resumo`/`--json`/`--auditar` resumem a pasta); arquivo
  detalhado por padrão (técnico, tags agrupadas/outras, COMMENT,
  links inteiros, capas tipo/dimensões, letras sincronia/prévia,
  diagnóstico com dicas) com espectro/autenticidade na taxa nativa
  sem numpy (corte/Nyquist/banda/veredito + gráfico HTML ao lado;
  `--sem-espectro` pula, na pasta `--espectro` pede p/ todos);
  `--completo` decode inteiro + volume/pico (FFmpeg, degrada com
  motivo); `--auditar` faltas + qualidade da pasta/COMMENT contra
  o áudio real; `--comparar` difere do segundo arquivo/pasta por
  caminho relativo ou, sem segundo, simula o retag do catálogo;
  `--abrir [pasta|deezer|album|artista|apple|apple-album]` abre
  pasta/link gravado (JSON continua puro)

## Automação e seleção (download)
- `-b/--blacklist <arquivo>` — palavras-chave (uma por linha, `#` comenta) para pular
  faixa/álbum pelo título, por palavra inteira; padrão `blacklist.txt` no diretório atual,
  só vale se existir (chave `blacklist` no config.ini)
- `--verify-download` — decodifica cada faixa com FFmpeg após baixar; sem FFmpeg mantém o
  arquivo com aviso uma vez (chave `verify_after_download`)
- `--no-*-tag` — não grava a tag e remove a que uma gravação anterior deixou
  (ex.: `--no-genre-tag`, `--no-replaygain-tag`, `--no-isrc-tag`; chaves `no_*_tag`)
- `--on-complete/--on-error <comando>` por lançamento, `--on-finish <comando>` uma vez no
  fim da sessão; dados em variáveis `DEEZER_DL_*` e JSON no stdin, nunca colados no comando
- `--webhook <url>` POST JSON (lançamento e sessão; `webhook_events` ajusta),
  `--ntfy <tópico|url>` notificação no fim da sessão (`ntfy_events` ajusta),
  `--rescan navidrome,plex,jellyfin` reescaneia se baixou arquivo novo
  (URLs/usuário/seção no config.ini; senhas/tokens só por ambiente `DEEZER_DL_*`
  ou config.ini escrito à mão, nunca exibidos — `dzdl hooks` mostra o estado)
- `--ui auto|compact|comfortable`, `--layout auto|cartao|compacto|tabela` e
  `--log-level DEBUG|INFO|WARNING|ERROR|CRITICAL` valem antes ou depois do comando
- Debug de travamento (opt-in): `python3 -m deezer_dl dl "LINK" --log-level DEBUG`
  em uma linha no a-Shell registra no stderr cada etapa (painel, capa/booklet,
  largada/barra, reserva/existente, gateway/API, stream, primeiro byte) com
  tempo decorrido, thread/task e prazo, mais watchdog da etapa vencida — sem
  ARL/JWT/cookie/URL assinada/token (tudo redigido). Se travar no aparelho,
  cole de volta só as linhas `DEBUG deezer_dl.debug:` a partir da última etapa.

## Sistema
- `completion [bash|zsh|fish|powershell|pwsh]` (gerado do parser:
  comandos/aliases/flags), `update` (`upgrade`)
  `[--check|--json|-y|--force|--dry-run]` (`--check` sai 10 se
  houver versão nova; `--force` em clone/editável faz
  `git pull --ff-only` se limpo -- no a-Shell, atualize pelo
  Working Copy; enquanto o programa não estiver no PyPI, o
  `--check` responde "ainda não publicado" e sai 0), `hooks [--exemplos|--json]`, `atalho` (ajuda do
  Atalho do iOS/a-Shell); modos locais aceitam `--force` (config
  atual, sem prompt, vence resume) e
  `tags`/`lyrics`/`organize`/`duplicates` têm `--undo`/`--desfazer`

## Flags que valem em vários comandos (conferido no parser)

- Globais, antes ou depois do comando: `-v/--verbose`, `--quiet`
  (só avisos/erros), `--no-color`, `--perfil/--profile NOME`,
  `--proxy URL`, `--ui`, `--layout/--interactive-layout`,
  `--log-level`. Só na raiz: `--version`, `-r/--reset`
  (assistente), `--sync-db [PASTA]`, `--find-duplicates [PASTA]`,
  `--watch [PASTA]`, `-sc/--show-config`, `-p/--purge`.
- `--json` (JSON puro no stdout) existe em: `export-playlist`,
  `hooks`, modos locais (`tags`, `lyrics`, `duplicates`,
  `cleanup`, `organize`, `scan`, `inspect`, `artists`, `retry`,
  `library`, `stats`, `sync-db`), `doctor`, `auth`, `perfis`,
  `perfil`, `config` e `update`. Não existe em
  `dl`/`search`/`lucky`/`login`/`logout`/`fila`/`adicionar`/
  `completion`/`atalho` -- nesses, `--atalho`/`--progress-json`
  são as saídas de máquina quando aplicáveis.
- `--dry-run` (prévia, nada gravado/baixado) existe nos comandos
  de download (`dl`, `search`, `lucky`, `sync-*`, `watch`,
  `import-playlist`, `adicionar`, `fila adicionar|retry|baixar`),
  em `export-playlist`, nos modos locais, em
  `doctor --fix`, `perfil`, `config` e `update`.
- `--force` muda de sentido por comando, sempre sem prompt e
  idempotente ao repetir, sem apagar com vazio nem rebaixar sem
  substituto válido; destrutivo exige flag própria e `--dry-run`
  continua prévia (inclusive `fila remover|limpar` e `logout`):
  download/fila/retry/adicionar rebaixam/sobrescrevem o existente
  pela config atual; `sync-*`/`import-playlist` executam sem
  prompt e completam o existente pela config, sem rebaixar áudio
  íntegro (órfãs p/ `_removidas/`; dúvida 60-75% só com `--auto`);
  `export-playlist` sobrescreve o manifesto; `watch` refaz a
  letra; `tags`/`lyrics` refazem/completam vencendo
  `--resume`/`--incremental`; `organize` manda destino ocupado p/
  quarentena restaurável; `duplicates`/`cleanup`/`inspect`/
  `artists`/`stats` são leitura com `--force` sozinho (mover é
  `--mover`, apagar é `--apagar`, checklist/report sobrescrevem
  só com `--force`); `scan` sozinho não grava (corrompido recria
  com `--gravar --force` + backup) e `sync-db` grava, recriando
  corrompido com backup; `library reconcile` grava o catálogo;
  `doctor --force` aplica correções sem prompt (= `--fix` sem
  prompt, inclusive com `--json`); `perfil --force` recria a
  config com backup; `config reset|importar|exportar --force`
  sobrescreve com backup/sem prompt; `fila remover|limpar` e
  `logout` apagam sem prompt; `update --force` é o pull do clone.
  Sem `--force`: `login` (fluxo próprio substitui a sessão),
  `auth`/`perfis`/`hooks`/`completion`/`atalho` (leitura/instrução).
- `--atalho` (texto puro, telas de 32, resumo total) existe em
  `dl`, `search`, `lucky`, `sync-playlist`, `sync-favorites`,
  `import-playlist`, `retry`, `adicionar`, `config` e nos
  subcomandos de `fila`; `--atalho-json` é a linha JSON interna
  da fila única (uso do `udl`/delegação, não do Atalho).
- `fila` sem subcomando lista; subcomandos: `adicionar`/`add`
  (`--simular` só mostra), `listar`, `nome`, `repetir` (devolve
  falhos à fila), `retry [N]` (baixa só o que falhou),
  `remover N`, `limpar [--falhados]`, `baixar [N]`
  (`--simular` só lista). Flags de download em
  `adicionar`/`fila adicionar` ficam guardadas no item e valem
  no `baixar`.

## Códigos de saída

- `0` sucesso (inclusive dry-run/prévia e já-existia íntegro).
- `1` falha ou parcial: item com erro/incompleto no lote,
  `doctor` com falha, `auth` sem login, modo local com erro ou
  pendência (ex.: `lyrics` sem letra fora de dry-run).
- `2` erro de uso do parser (comando/flag/valor inválido).
- `10` só `update --check` quando há versão nova.
- `130` Ctrl+C/EOF cancelando.

## Ajuda completa (`dzdl --help`)

```
usage: dzdl [-h] [--version] [-r] [-v] [--quiet] [--no-color]
            [--perfil PERFIL] [--proxy PROXY]
            [--ui {auto,compact,comfortable,cartao,compacto,tabela}]
            [--layout {auto,cartao,compacto,tabela}]
            [--log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}]
            [--sync-db [PASTA]] [--find-duplicates [PASTA]] [--watch [PASTA]]
            [-sc] [-p]
            comando ...

Terminal para o Deezer: catálogo gateway com fallback público, conta
ARL/OAuth, downloads completos e prévia oficial.

positional arguments:
  comando
    dl                  baixar faixa, álbum ou playlist
    search (i, interactive, fun)
                        buscar no catálogo (sem termo: menu tipo/favoritos)
    lucky               baixar os N primeiros resultados da busca
    sync-playlist (sp)  sincronizar playlist com a pasta (diff nominal,
                        órfãs p/ _removidas/)
    sync-favorites (sf)
                        sincronizar favoritos com a pasta (diff nominal,
                        órfãs p/ _removidas/)
    watch               observar pasta e completar letras de áudios
                        novos/alterados
    import-playlist (ip)
                        importar playlist de arquivo (matching ISRC/fuzzy)
    export-playlist     exportar manifesto Ultra Playlist v1
    hooks               mostra eventos/hooks configurados (sem executar)
    fila                fila de links para baixar depois
    tags                retag retroativo local
    lyrics              letras retroativas
    duplicates (dups)   duplicatas por conteúdo
    cleanup (clean)     limpeza (simula; --apagar remove)
    organize (rename)   organizar pastas/nomes pelas tags
    scan (library-scan)
                        varrer pasta para o catálogo local
    inspect             inspecionar arquivo ou pasta
    artists (artist-review)
                        artistas da biblioteca/conta
    retry               retomar downloads incompletos
    library (lib)       biblioteca local
    stats               estatísticas da biblioteca
    sync-db             sincronizar o índice local
    doctor (check)      diagnóstico do ambiente
    login               entrar com ARL (navegador, cookie local ou colagem) ou
                        OAuth oficial
    auth (user, account, me, info, profile)
                        estado do login guardado
    logout              apagar a sessão guardada neste aparelho
    perfis (profiles)   listar perfis
    perfil              mostrar ou criar perfil de configuração
    config (cfg)        configuração
    completion          completar comandos no shell (gerado do parser)
    update (upgrade)    verificar/aplicar versão nova
    adicionar (add)     coloca links na fila única com nome
    atalho              atalho iOS/a-Shell

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
  -r, --reset           assistente de configuração
  -v, --verbose
  --quiet
  --no-color            sem cor (equivale a NO_COLOR)
  --perfil PERFIL, --profile PERFIL
                        perfil de configuração
  --proxy PROXY         proxy http(s):// ou socks5://
  --ui {auto,compact,comfortable,cartao,compacto,tabela}
                        densidade visual: auto detecta a largura; compact usa
                        cartões para celular/iPad; comfortable privilegia
                        detalhes (cartao|compacto|tabela, valores antigos,
                        viram --layout)
  --layout {auto,cartao,compacto,tabela}, --interactive-layout {auto,cartao,compacto,tabela}
                        layout do seletor interativo (interactive_layout no
                        config.ini)
  --log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}
                        controle fino do logger (sobrepõe -v/--quiet)
  --sync-db [PASTA]
  --find-duplicates [PASTA]
  --watch [PASTA]
  -sc, --show-config
  -p, --purge           apaga o índice local de downloads
                        (catalogo-local.json) do perfil

Início rápido: dzdl login | dzdl dl <url> | dzdl doctor Login sem app_id: dzdl
login | OAuth: dzdl login --oauth
```
