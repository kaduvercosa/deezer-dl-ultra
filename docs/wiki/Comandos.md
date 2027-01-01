# Comandos

Comandos: `dzdl` e `deezer-dl` (mesmo programa; também
`python3 -m deezer_dl`). Sem comando, abre a home.
`dzdl <comando> --help` detalha cada um. São 33 comandos de topo
(mais os 8 subcomandos de `fila`); aliases: `search`=`i`/
`interactive`/`fun`, `sync-playlist`=`sp`, `sync-favorites`=`sf`,
`import-playlist`=`ip`, `duplicates`=`dups`, `cleanup`=`clean`,
`organize`=`rename`, `scan`=`library-scan`,
`artists`=`artist-review`, `library`=`lib`, `doctor`=`check`,
`auth`=`user`/`account`/`me`/`info`/`profile`,
`perfis`=`profiles`, `config`=`cfg`, `update`=`upgrade`,
`adicionar`=`add`. Fonte única detalhada no repositório:
`docs/COMANDOS.md`.

## Conta

- `login` — sessão ARL (`--browser`, `--from-browser`, `--web`,
  `--arl`); `--oauth`, `--token`, `--status` (ver [[Login]])
- `auth` (`user`/`account`/`me`/`info`/`profile`) — estado do
  login, sem expor segredo; `--json`
- `logout [-y]` — apagar a sessão guardada
- `config` (`cfg`) — show/path/get/set/reset/completar/perfis/
  preferencias/backup/exportar/importar/validar (`--json`,
  `--dry-run`, `--force` em reset/importar com backup)
- `doctor` (`check`) — diagnóstico (login, stream/backend,
  ultra-core, pasta, FFmpeg, item `Lixeira` do iOS + `trash` no
  JSON; `--json` sai 1 com falha,
  `--fix [--force|--dry-run]` força o throttle da lixeira,
  `--dry-run` nunca apaga, `--canario-qualidade`)
- `perfil [nome]` / `perfis` (`profiles`) — perfis de
  configuração (`--json`; `perfil --force/--dry-run`)

## Baixar e buscar

- `dl <url|id>` — faixa/álbum/playlist/artista (link curto
  `link.deezer.com`/`deezer.page.link`/`dzr.page.link` resolvido);
  com login ARL baixa a faixa completa conforme o plano da conta;
  `--preview` baixa a prévia oficial de 30s sem login; sem ARL e
  sem `--preview`, erro claro por faixa. `--dry-run` simula sem
  gravar (nem a migração da fila antiga roda).
- `search [termo]` — busca interativa (seleção única/múltipla,
  drill-down artista→álbuns→faixas e álbum/playlist→faixas,
  baixar/enfileirar, histórico ↑↓, layouts tabela/cartão/compacto,
  fallback textual sem TTY/tela estreita; `-t`, `-n`, `-sq`,
  `--layout`, `--multiplo`, `--listar`/`--interativo`); sem termo,
  menu de tipo/favoritos com submenu
- `lucky <termo> [-n N]` — baixa os N primeiros resultados (teto 100)
- `sync-playlist <url>` / `sync-favorites` — diff nominal conta x
  pasta, confirmação (`-y/--force` sem prompt), órfãs p/
  `_removidas/` (`--download-new`, `--download-missing`,
  `--every MIN`, `--dry-run`)
- `watch [pasta]` — observa a pasta e completa letras de áudios
  novos/alterados (não é alias de favoritos)
- `import-playlist <arquivo> [--name NOME]` — matching ID/ISRC e
  fuzzy 75/60 p/ pasta local (`--auto/--force/--dry-run`)
- `export-playlist <url|pasta>` — Ultra Playlist v1
  (`--force/--dry-run/--json`)
- `artists` (`artist-review`), `fila` (única — ver
  [[Fila-única]]: adicionar/add, listar, nome, repetir, retry,
  remover, limpar, baixar), `adicionar`/`add <url>`,
  `retry [pasta]`, `atalho`, `sync-db`
- `--atalho` em dl/search/lucky/sync/import/retry/adicionar/
  config e nos subcomandos de `fila` — Atalho do iOS (ver
  [[Atalho-iOS]]); `--atalho-json` é interno da fila única

## Biblioteca local

- `tags [pasta]` — retag agrupado por álbum em FLAC/MP3/M4A/Opus/Ogg
  (gênero unificado, COMMENT nas 8 categorias,
  TITLESORT/ALBUMSORT exatos, relatório;
  `--offline`, `--suggest-names`, `--continuous-track-numbers`,
  `--covers-only`/`--both`/`--force-covers`, `--calcular-replaygain`,
  `--resume`/`--incremental`, `--max-workers`, `--limit`; `--force`
  refaz tags sem rebaixar capa Apple validada, troca sem melhoria
  só com `--force-covers`)
- `lyrics [pasta]` — letras retroativas igual ao qobuz
  (`--lyrics-format`/`--lyrics-location`/`--lyrics-word-sync`/
  `--lyrics-auto-translation`, `--watch`, `--no-undo`/`--undo-list`/
  `--undo-force`, `--resume`/`--incremental`; tradução automática
  é opt-in, ver [[Letras]])
- `duplicates` (`dups`, `--por-isrc`, `--mover`/`--desfazer`),
  `cleanup` (`clean`, simula; `--apagar` remove), `organize`
  (`rename`, relacionados, `--undo`), `library` (`lib`:
  listar/resumo/missing/history/review/reconcile/artistas/albuns/
  sem-letra/sem-tags/sem-capa/
  sem-id/sem-isrc/formatos/generos/anos), `stats
  [--artistas|--generos|--anos]`, `scan` (`library-scan`,
  `--gravar`/`--sem-id`), `inspect [arquivo|pasta] [outro]`
  (navegador `prompt_toolkit` sem caminho/com pasta; arquivo
  detalhado + espectro/autenticidade por padrão, `--completo`
  decode/volume, `--auditar` faltas + qualidade pasta/COMMENT x
  real, `--comparar`, `--abrir deezer|album|artista|apple|
  apple-album`, `--sem-espectro`);
  `tags`/`lyrics`/`organize`/`duplicates --undo` desfaz (parcial
  retenta só o resto) e `--force` refaz com a config atual sem
  prompt (idempotente; `--dry-run` continua prévia; `--force`
  sozinho nunca apaga/move/grava)

## Automação e seleção (download)

- `-b`/`--blacklist <arquivo>` (padrão `blacklist.txt`), `--verify-download`
  (decode com FFmpeg), `--no-*-tag` (não grava e remove a existente)
- `--on-complete`/`--on-error` por lançamento, `--on-finish` uma vez na
  sessão, `--webhook`, `--ntfy`, `--rescan`
  navidrome/subsonic/plex/jellyfin; `hooks` mostra o estado sem segredo
- `--adaptive-workers`, `--delay`, `--limit-rate`, `--no-pipeline`,
  `--cover-priority apple,deezer|deezer,apple|apple|deezer`
  (padrão `apple,deezer`: Deezer só como última opção)

## Sistema

- `completion [bash|zsh|fish|powershell|pwsh]`, `update`
  (`upgrade`: `--check` sai 10 se houver versão nova -- enquanto
  não houver publicação no PyPI, responde "ainda não publicado"
  e sai 0 --, `--json`, `-y`, `--force`, `--dry-run`),
  `hooks [--exemplos|--json]`, `atalho`

Opções globais (antes ou depois do comando): `-v/--verbose`,
`--quiet`, `--no-color` (equivale a `NO_COLOR`),
`--perfil/--profile PERFIL`, `--proxy URL`, `--ui`,
`--layout/--interactive-layout`, `--log-level`. Só na raiz:
`--version`, `-r/--reset` (assistente), `--sync-db [PASTA]`,
`--find-duplicates [PASTA]`, `--watch [PASTA]`,
`-sc/--show-config`, `-p/--purge`.

`--json` existe em `export-playlist`, `hooks`, modos locais,
`doctor`, `auth`, `perfis`, `perfil`, `config` e `update` (não em
`dl`/`search`/`login`/`fila`/`adicionar`). `--dry-run` existe nos
comandos de download, `export-playlist`, modos locais,
`doctor --fix`, `perfil`, `config` e `update`.

Códigos de saída: `0` sucesso, `1` falha/parcial (inclui
`doctor` com falha e `auth` sem login), `2` erro de uso,
`10` só `update --check` com versão nova, `130` Ctrl+C/EOF.
