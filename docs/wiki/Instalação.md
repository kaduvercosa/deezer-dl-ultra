# Instalação

Ainda não publicado no PyPI (versão do código 0.1.0; pending
publisher é passo manual do Eduardo e publicar é decisão dele):
instalação é pelo clone. Requer Python 3.10–3.15; o pip instala
`ultra-core>=0.10.8,<0.11` (já no PyPI) e as demais dependências
puras junto -- nada de `--no-deps`.

Desktop (Windows/macOS/Linux):

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e ".[crypto]"
dzdl login          # cola o ARL oculto; --browser/--web são opcionais
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127
dzdl dl https://www.deezer.com/br/album/302127 --preview   # sem login
dzdl doctor
```

## Extras

- `crypto` — `cryptography<52` (sem piso), backend rápido de
  descriptografia do download completo (alternativas:
  `pycryptodome` ou `blowfish` puro Python, ou o `cryptography`
  já embutido no a-Shell, preservado pelo marker iOS).
- `browser` — Playwright, para `dzdl login --browser` no desktop
  (depois `playwright install chromium`); sem ele, `dzdl login`
  e `dzdl login --web` funcionam.
- `cookies` — `browser-cookie3`, para `dzdl login --from-browser`
  no desktop.
- `speed` — rapidfuzz/brotli, só fora do iOS (fuzzy cai no
  `difflib` sem ele). Pillow não é dependência deste programa.
- `analyze` (numpy) e `duplicates` (pyacoustid): hoje nenhum
  caminho os exige (`inspect` é sem numpy, `duplicates` é
  conteúdo/ISRC); ficam pelos nomes dos irmãos, só desktop.
- `keyring` e `all` (todos os extras de uma vez).
- Todos os extras com binário/compilação têm marker
  `sys_platform != 'ios'`: no iOS instalam vazios, sem tentar
  compilar, e vale a alternativa sem extra acima.
- `dev`/`dev-full` — testes e ferramentas (`pytest>=9,<10`, Ruff,
  mypy, `vulture<3`) para quem desenvolve. Runtime com
  `httpx>=0.29,<1` e build com `setuptools>=77,<85`.

## iPhone/a-Shell

Python 3.13, sem compilar nada e sem `git` no a-Shell:
clone/atualize pelo Working Copy, abra a pasta do projeto no
a-Shell e instale editável, uma linha de cada vez:

```sh
cd ~/Documents/deezer-dl-ultra
python3 -m pip install -e .
python3 -m deezer_dl doctor
```

As dependências são Python puro (o pip instala junto, inclusive
o `ultra-core` do PyPI); os extras compilados entram vazios pelo
marker iOS. Backend de descriptografia: o `cryptography` já
embutido no a-Shell; se o `doctor` disser que falta backend,
`python3 -m pip install blowfish` (puro Python) resolve.
`python3 -m deezer_dl` vale sempre, mesmo sem `dzdl` no PATH.
Atualizar é pull no Working Copy; só reinstale se o
`pyproject.toml` mudar. Login no aparelho: `dzdl login` (colagem
oculta) ou `dzdl login --web`; `--browser`/`--from-browser` são
de desktop.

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

## Docker (validação/uso local, imagem não publicada)

```sh
docker build --tag deezer-dl-ultra:ci .
docker run --rm deezer-dl-ultra:ci --version
docker run --rm -it -v deezer-config:/home/deezer/.config/deezer-dl-ultra -v "$PWD/Downloads:/home/deezer/Downloads" deezer-dl-ultra:ci login
```

A imagem roda sem root, com FFmpeg e o extra `crypto` (backend do
download completo); login/config/downloads persistem nos volumes
acima. Sem volume, sessão e arquivos somem com o container.
