# deezer-dl-ultra

Terminal para o Deezer, irmão do qobuz-dl-ultra, tidal-dl-ultra e
amazon-music-ultra, sobre o núcleo compartilhado `ultra-core`:
mesma organização, mesmos modos, mesmo visual (painéis e caixas com
`accent_color`), mesma config, pool de downloads paralelos com
backpressure, tags/letras/biblioteca e assistente de primeira
configuração em 6 etapas. Comandos: `dzdl` e `deezer-dl`.

## O que funciona

- **Catálogo e busca sem login** pela API pública oficial do Deezer
  (`api.deezer.com`): busca, faixa, álbum, artista, playlist, chart.
- **Conta com OAuth oficial** (`dzdl login`, guiado): favoritos e
  playlists privadas, com aplicativo próprio criado em
  developers.deezer.com. Passo a passo em `docs/LOGIN.md`.
- **Prévia oficial de 30s** com `--preview`: baixa o MP3 de prévia que
  a API pública entrega, com tags, capa, pool e qualidade real
  mostrada como prévia — nunca como FLAC/320.
- **Modos locais completos**: `tags`, `lyrics`, `duplicates`,
  `cleanup`, `organize`, `library`, `stats`, `scan`, `inspect`,
  `artists`, `fila`, `import-playlist`, `export-playlist`, `retry`,
  perfis, hooks, `config`, `doctor`, `completion`, `update`.
- iPhone/a-Shell: config e credenciais em
  `Documents/.deezer-dl-ultra`, pasta padrão `Deezer Downloads`.
  Se o a-Shell for reinstalado e o container trocar de UUID, pasta
  gravada do container antigo com sufixo `Documents/...` é
  autocorrigida na leitura: regravada uma vez como
  `~/Documents/...` no config e o aviso some. Destino externo
  (iCloud/Arquivos) indisponível é preservado, sem regravar.

## O limite, dito claro

O **stream completo do Deezer é protegido** e este programa **não o
descriptografa** nem contorna a proteção. Sem `--preview`, o download
resolve os metadados, mostra cabeçalho e destino, e degrada por faixa
com erro claro (sentinela `.missing.txt` e `retry` coerentes).
`--dry-run` simula sem gravar nada. Nenhum sucesso é simulado.

## Instalação

Ainda não publicado no PyPI (pending publisher é passo manual futuro).
No a-Shell ou no computador, a partir do clone:

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e . --no-deps   # ultra-core 0.9.1 já instalado
dzdl
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127 --preview
```

Sem `--no-deps`, o pip instala `ultra-core>=0.9.1,<0.10` junto.

## Configuração

`dzdl config reset` roda o assistente (cor, login pulável, pasta,
qualidade, nomes, preferências). `dzdl config show` mostra tudo;
`dzdl config set preview true` liga a prévia por padrão. Exemplo
comentado em `docs/config.example.ini`. Lista de comandos em
`docs/COMANDOS.md`.

## Qualidade

Qualidade mostrada é sempre a real do conteúdo: prévia é
`MP3 prévia 30s`; o tier pedido (0=MP3 128, 1=MP3 320, 2=FLAC) é
chamado de tier e nunca prometido como entregue. Tags nunca apagam
valor existente com vazio.
