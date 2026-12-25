# Instalação

Ainda não publicado no PyPI (pending publisher é passo manual do
Eduardo; publicar só com decisão dele). Requer Python 3.10–3.15 e
`ultra-core>=0.10.6,<0.11` (o pip instala junto).

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e ".[crypto,browser,cookies]"   # desktop completo
dzdl login --browser
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127
dzdl dl https://www.deezer.com/br/album/302127 --preview   # sem login
dzdl doctor
```

## Extras

- `crypto` — `cryptography`, backend rápido de descriptografia do
  download completo (alternativas: `pycryptodome` ou `blowfish`
  puro Python).
- `browser` — Playwright, para `dzdl login --browser` (depois
  `playwright install chromium`).
- `cookies` — `browser-cookie3`, para `dzdl login --from-browser`.
- `speed` — rapidfuzz/brotli; compilam, por isso têm marker
  `sys_platform != 'ios'` e nunca são tentados no iOS (o fuzzy cai
  no `difflib` da biblioteca padrão).
- `keyring`, `analyze` (numpy), `duplicates` (pyacoustid) e `all`.
- `dev`/`dev-full` — testes e ferramentas (pytest, Ruff, mypy,
  Vulture) para quem desenvolve.

## iPhone/a-Shell

Python puro, sem compilar nada:

```sh
pip install -e . --no-deps
pip install blowfish   # opcional, descriptografia pura Python
```

## Pastas por sistema

Config/credenciais na pasta nativa de cada sistema (mesma matriz do
tidal/ultra-core): iOS/a-Shell `Documents/.deezer-dl-ultra`, Windows
`%APPDATA%\deezer-dl-ultra`, macOS
`~/Library/Application Support/deezer-dl-ultra`, Linux
`$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra`,
Termux `~/.config/deezer-dl-ultra`; instalação antiga em `~/.config`
continua descoberta sem perda. Downloads padrão: `Deezer Downloads`
na base do sistema (Documents no iOS, `storage/shared/Download` no
Termux com storage, Downloads no desktop); atalho `icloud:`/`~iCloud/`
aponta para o iCloud do a-Shell.

Se o a-Shell for reinstalado e o container trocar de UUID, pasta
gravada do container antigo com sufixo `Documents/...` é
autocorrigida na leitura (regravada uma vez como `~/Documents/...`);
destino externo (iCloud/Arquivos) indisponível é preservado, sem
regravar.

Também testado em Windows, macOS (semanal/manual) e Linux no CI —
ver [[Cross-platform]].
