# Comandos do deezer-dl-ultra

Comandos: `dzdl` e `deezer-dl` (mesmo programa). Sem comando, abre a
home. `dzdl <comando> --help` detalha cada um. Aliases iguais aos
irmãos (i/interactive/fun, sp, sf, ip, dups, clean, rename...).

## Conta
- `login` — sessão ARL (`--browser`, `--from-browser`, `--web`,
  `--arl`); `--oauth`, `--token`, `--status` (ver `docs/LOGIN.md`)
- `auth` / `user` / `me` — estado do login, sem expor segredo
- `logout` — apagar a sessão guardada
- `config` — show/set/reset/path; `config reset` é o assistente
- `doctor` — diagnóstico (login, stream, ultra-core, pasta)
- `perfil` / `perfis` — perfis de configuração

## Baixar e buscar
- `dl <url|id>` — faixa/álbum/playlist/artista (link curto
  `link.deezer.com`/`deezer.page.link`/`dzr.page.link` resolvido);
  com login ARL baixa a faixa completa conforme o plano da conta;
  `--preview` baixa a prévia oficial de 30s sem login; sem ARL e
  sem `--preview`, erro claro por faixa. `--dry-run` simula sem
  gravar (nem a migração da fila antiga roda). Pipeline: capas por álbum em
  paralelo sobrepostas ao download, letra em estágio próprio depois
  (`--no-pipeline` volta ao worker), `--adaptive-workers`, `--delay SEG`,
  `--limit-rate 500K|5M` (prévia/capa), planejamento de alvos/artista/
  playlist-como-álbuns/retry em paralelo. `--segment-workers` e
  `--download-parts` foram removidos (stream completo é fronteira;
  chave antiga no config é ignorada).
- `search [termo]` — busca interativa no catálogo público sobre o seletor do
  núcleo (`-t track|album|artist|playlist`, `-n/-l`, `--indice` paginação,
  `-sd` ordenar por data, `-sq/--skip-quality`, `--layout tabela|cartao|compacto`,
  `--multiplo`, `--enfileirar`, `--listar`, `--interativo` textual sem TTY/a-Shell).
  No terminal: ↑↓ mover, espaço marcar, Enter baixar, `f` enfileirar, `→` abrir
  (artista→álbuns→faixas, álbum/playlist→faixas), `←` voltar, `m` mais resultados,
  `s` data, `q` sair; histórico ↑↓ persistido. Sem termo abre o prompt de pesquisa.
- `lucky <termo>` — primeiro resultado da busca
- `sync-playlist <url>` / `sync-favorites` — sincronizar com diff conta x disco:
  `--download-new` (novos desde a última sync, estado guardado),
  `--download-missing` (faltantes no disco por `DEEZER_ID`), `--every MIN`
  repete até Ctrl+C; removidos da conta só são relatados, nunca apagados
- `watch [pasta]` — observa a pasta e completa letras de áudios novos/alterados
  (`--intervalo SEG`, `--every MIN`, `--uma-vez`, `--force`); não é alias de favoritos
- `import-playlist <arquivo>` / `export-playlist <url>`
- `artists`, `fila` (única udl/Qobuz/Tidal/Deezer: adicionar/listar/nome/repetir/retry/limpar/remover/baixar), `adicionar <url>`, `retry [pasta]`, `atalho`, `sync-db`
- `dl --atalho <url|@fila>`: Atalho do iOS, telas de 32 ordenadas e resumo total em texto puro

## Biblioteca local
- `tags [pasta]` — retag agrupado por álbum em FLAC/MP3/M4A/Opus/Ogg (gênero
  unificado, COMMENT 8 categorias, relatório; `--offline`, `--suggest-names`,
  `--continuous-track-numbers`, `--tags-only/--covers-only/--both/--force-covers`,
  `--max-workers` reais, `--limit`)
- `lyrics [pasta]` — letras retroativas (LRC/TTML, --formato/--local/--word-sync, --max-workers)
- `duplicates [--por-isrc]`, `cleanup`, `organize` (relacionados, --undo, --show-files),
  `library [listar|resumo|artistas|albuns|sem-letra|sem-tags] [pasta]`, `stats`,
  `scan` (disco x catálogo do `sync-db`: novos/sumidos/sem ID/sem ISRC),
  `inspect <arquivo|pasta>` (`--resumo`/`--completo`)

## Sistema
- `completion`, `update`, `hooks`

## Ajuda completa (`dzdl --help`)

```
usage: dzdl [-h] [--version] [--perfil PERFIL] [-r] [-v] [--quiet]
            [--no-color] [--sync-db [PASTA]] [--find-duplicates [PASTA]]
            [--watch [PASTA]] [-sc]
            comando ...

Terminal para o Deezer: catálogo público, conta ARL/OAuth, downloads
completos e prévia oficial.

positional arguments:
  comando
    dl                  baixar faixa, álbum ou playlist
    search (i, interactive, fun)
                        buscar no catálogo (interativo no terminal)
    lucky               baixar o primeiro resultado da busca
    sync-playlist (sp)  sincronizar playlist com a biblioteca (diff disco x
                        conta)
    sync-favorites (sf)
                        sincronizar favoritos da conta (diff disco x conta)
    watch               observar pasta e completar letras de áudios
                        novos/alterados
    import-playlist (ip)
                        importar playlist de arquivo
    export-playlist     exportar manifesto Ultra Playlist
    fila                fila de links para baixar depois
    tags                retag retroativo local
    lyrics              letras retroativas
    duplicates (dups)   duplicatas por conteúdo
    cleanup (clean)     limpeza (simula; --apagar remove)
    organize (rename)   organizar pastas/nomes pelas tags
    scan (library-scan)
                        varrer pasta para o catálogo local
    inspect             inspecionar arquivo ou pasta
    artists             artistas da biblioteca
    retry               retomar downloads incompletos
    library (lib)       biblioteca local
    stats               estatísticas da biblioteca
    sync-db             sincronizar o índice local
    doctor (check)      diagnóstico do ambiente
    login               entrar com ARL sem app_id (ou OAuth oficial)
    auth (user, account, me, info)
                        estado do login guardado
    logout              apagar a sessão guardada neste aparelho
    perfis              listar perfis
    perfil              mostrar ou criar perfil de configuração
    config (cfg)        configuração
    completion          completar comandos no shell
    update (upgrade)    verificar versão nova
    atalho              atalho iOS/a-Shell

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
  --perfil PERFIL, --profile PERFIL
                        perfil de configuração
  -r, --reset           assistente de configuração
  -v, --verbose
  --quiet
  --no-color            sem cor (equivale a NO_COLOR)
  --sync-db [PASTA]
  --find-duplicates [PASTA]
  --watch [PASTA]
  -sc, --show-config

Início rápido: dzdl login | dzdl dl <url> | dzdl doctor Login passo a passo:
dzdl login --help
```
