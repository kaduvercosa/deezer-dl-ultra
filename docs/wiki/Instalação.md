# Instalação

Ainda não publicado no PyPI (pending publisher é passo manual do
Eduardo; publicar só com decisão dele).

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e ".[crypto,browser,cookies]"   # desktop completo
dzdl login --browser
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127
dzdl dl https://www.deezer.com/br/album/302127 --preview   # sem login
```

No iPhone/a-Shell (Python puro): `pip install -e . --no-deps` e,
opcional, `pip install blowfish`. Extras que compilam (`speed`:
rapidfuzz/brotli) têm marker `sys_platform != 'ios'` e não são
tentados no iOS.

Requer Python 3.10–3.15 e `ultra-core>=0.10.6,<0.11` (o pip instala
junto). Config/credenciais na pasta nativa de cada sistema (mesma matriz do tidal/ultra-core): iOS/a-Shell `Documents/.deezer-dl-ultra`, Windows `%APPDATA%\deezer-dl-ultra`, macOS `~/Library/Application Support/deezer-dl-ultra`, Linux `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra`, Termux `~/.config/deezer-dl-ultra`; instalação antiga em `~/.config` continua descoberta sem perda. Downloads padrão: `Deezer Downloads` na base do sistema (Documents no iOS, `storage/shared/Download` no Termux com storage, Downloads no desktop); atalho `icloud:`/`~iCloud/` aponta p/ o iCloud do a-Shell.
Também testado em Windows, macOS (semanal/manual) e Linux no CI.
