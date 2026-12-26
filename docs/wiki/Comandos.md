# Comandos

Comandos: `dzdl` e `deezer-dl` (mesmo programa). Sem comando, abre a
home. `dzdl <comando> --help` detalha cada um; aliases iguais aos
irmãos (`i`/`interactive`/`fun`, `sp`, `sf`, `ip`, `dups`, `clean`,
`rename`...). Fonte única no repositório: `docs/COMANDOS.md`.

## Conta

- `login` — sessão ARL (`--browser`, `--from-browser`, `--web`,
  `--arl`); `--oauth`, `--token`, `--status` (ver [[Login]])
- `auth` / `user` / `me` — estado do login, sem expor segredo
- `logout` — apagar a sessão guardada
- `config` — show/set/reset/path; `config reset` é o assistente
- `doctor` — diagnóstico (login, stream, ultra-core, pasta, FFmpeg)
- `perfil` / `perfis` — perfis de configuração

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
- `artists`, `fila` (única — ver [[Fila-única]]), `adicionar <url>`,
  `retry [pasta]`, `atalho`, `sync-db`
- `--atalho` em dl/search/lucky/sync/import/retry — Atalho do iOS
  (ver [[Atalho-iOS]])

## Biblioteca local

- `tags [pasta]` — retag agrupado por álbum em FLAC/MP3/M4A/Opus/Ogg
  (gênero unificado, COMMENT nas 8 categorias, relatório;
  `--offline`, `--suggest-names`, `--continuous-track-numbers`,
  `--covers-only`/`--both`/`--force-covers`, `--calcular-replaygain`,
  `--resume`/`--incremental`, `--max-workers`, `--limit`)
- `lyrics [pasta]` — letras retroativas (`--resume`/`--incremental`;
  ver [[Letras]])
- `duplicates` (`--por-isrc`), `cleanup`, `organize` (relacionados,
  `--undo`), `library` (listar/artistas/albuns/sem-letra/sem-tags/sem-capa/formatos),
  `stats [--generos|--anos]`, `scan [--gravar]`,
  `inspect [--auditar|--comparar|--espectro]`; `tags`/`lyrics --undo`
  desfaz o último lote e `--force` refaz com a config atual
  (`--resumo`/`--completo`)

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

- `completion`, `update`, `hooks`

Opções globais: `--version`, `--perfil PERFIL`, `-r/--reset`
(assistente), `-v`, `--quiet`, `--no-color` (equivale a `NO_COLOR`),
`--sync-db`, `--find-duplicates`, `--watch`, `-sc/--show-config`,
`--ui`/`--layout`/`--log-level` (antes ou depois do comando).
