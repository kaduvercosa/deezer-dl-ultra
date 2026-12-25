# deezer-dl-ultra

Terminal para o Deezer, irmão do `qobuz-dl-ultra`, `tidal-dl-ultra` e
`amazon-music-ultra`, sobre o núcleo compartilhado `ultra-core`:
mesma organização, mesmos modos, mesmo visual (painéis e caixas com
`accent_color`), mesma config, pool de downloads paralelos com
backpressure, cliente HTTP compartilhado, tags/letras/biblioteca e assistente de primeira
configuração em 6 etapas. Comandos: `dzdl` e `deezer-dl`.

## O que funciona

- **Downloads completos com ARL** (`dzdl dl <url>`): usa o Gateway autenticado
  (`gw-light.php`) + Media API (`media.deezer.com/v1/get_url`) respeitando o
  plano da sua conta, descriptografia `BF_CBC_STRIPE` em streaming (backend
  opcional `cryptography`, `pycryptodome` ou `blowfish`), fallback automático
  (`FLAC` → `MP3 320 kbps` → `MP3 128 kbps`), letras do Deezer e tags/capa
  reais com extensão `.flac` ou `.mp3`.
- **Login ARL pelo navegador** (`dzdl login`):
  - `--browser` (Playwright): abre `deezer.com/login`, captura e valida o `arl` automaticamente.
  - `--from-browser` (`browser-cookie3`): lê o `arl` de um navegador onde você já está logado.
  - `--web`: página local guiada em `http://127.0.0.1:11113/` (ao lado de Qobuz `11111` e Tidal `11112`).
  - `--arl` (padrão no terminal): colagem oculta compatível com iPhone/a-Shell.
  - `--oauth`: OAuth oficial de desenvolvedor.
  - Detalhes em `docs/LOGIN.md`.
- **Catálogo e busca sem login** pela API pública oficial (`api.deezer.com`).
- **Prévia oficial de 30s** com `--preview`: funciona sem login.
- **Modos locais completos**: `tags`, `lyrics`, `duplicates`,
  `cleanup`, `organize`, `library`, `stats`, `scan`, `inspect`,
  `artists`, `fila`, `import-playlist`, `export-playlist`, `retry`,
  perfis, hooks, `config`, `doctor`, `completion`, `update`.

## Instalação

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e ".[crypto,browser,cookies]"   # desktop completo
# ou no iPhone/a-Shell (Python puro):
pip install -e . --no-deps
pip install blowfish                         # opcional para descriptografia pura Python
```

## Uso rápido

```sh
dzdl login --browser
dzdl auth
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127
dzdl dl https://www.deezer.com/br/album/302127 --preview   # sem login, 30s
dzdl doctor
```

## Qualidade

Qualidade mostrada é sempre a real do conteúdo entregue (`FLAC`, `MP3 320 kbps`,
`MP3 128 kbps` ou `MP3 prévia 30s`). O programa consulta apenas a Media API com o
`license_token` da própria conta (sem forjar URLs legadas para contornar o plano).
Tags nunca apagam valor existente com vazio.
