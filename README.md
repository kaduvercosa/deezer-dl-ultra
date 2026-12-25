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
  a API pública entrega, com tags (COMMENT nas 8 categorias do
  núcleo), capa por álbum (Apple HQ com `og_cover`, reuso avisado
  uma vez), letras dos provedores do núcleo (LRC/TTML, formato e
  local independentes, word-sync) e qualidade real sondada
  (`MP3 prévia 30s · N kbps`) — nunca como FLAC/320. Confira os
  termos do Deezer para salvar/usar a prévia.
- **Modos locais completos**: `tags` (agrupado por álbum, gênero
  unificado), `lyrics`, `duplicates`, `cleanup`, `organize`
  (relacionados + diário/`--undo`), `library`, `stats`, `scan`,
  `inspect` (qualidade sondada), `artists`, `fila` única
  udl/Qobuz/Tidal/Deezer, `adicionar`, `import-playlist`,
  `export-playlist`, `retry`, perfis, hooks, `config`, `doctor`
  (sonda FFmpeg), `completion`, `update`, Atalho do iOS
  (`dl --atalho`, telas de 32 ordenadas, resumo total em texto puro).
- Demora nunca fica muda: espera longa avisa operação/serviço/tempo/
  motivo. API pública pode desligar em 2027 (anunciado): erro claro
  e canário diário sem conta.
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
pip install -e .
dzdl
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127 --preview
```

O pip instala `ultra-core>=0.10.6,<0.11` junto (Python 3.10–3.15).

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
