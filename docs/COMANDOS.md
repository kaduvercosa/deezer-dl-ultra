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
  gravar (nem a migração da fila antiga roda).
- `search <termo>` — catálogo público (`-t track|album|artist|playlist`, `-n`)
- `lucky <termo>` — primeiro resultado da busca
- `sync-playlist <url>` — sincronizar playlist
- `sync-favorites` — favoritos da conta (pede login)
- `watch` — acompanhar favoritos da conta
- `import-playlist <arquivo>` / `export-playlist <url>`
- `artists`, `fila` (única udl/Qobuz/Tidal/Deezer: adicionar/listar/nome/repetir/retry/limpar/remover/baixar), `adicionar <url>`, `retry [pasta]`, `atalho`, `sync-db`
- `dl --atalho <url|@fila>`: Atalho do iOS, telas de 32 ordenadas e resumo total em texto puro

## Biblioteca local
- `tags [pasta]` — retag agrupado por álbum (gênero unificado, COMMENT 8 categorias, relatório)
- `lyrics [pasta]` — letras retroativas (LRC/TTML, --formato/--local/--word-sync)
- `duplicates`, `cleanup`, `organize` (relacionados, --undo), `library`, `stats`, `scan`,
  `inspect <arquivo|pasta>`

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
                        buscar no catálogo
    lucky               baixar o primeiro resultado da busca
    sync-playlist (sp)  sincronizar playlist com a biblioteca
    sync-favorites (sf)
                        sincronizar favoritos da conta
    watch               acompanhar novidades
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
