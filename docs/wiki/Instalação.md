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
junto). No a-Shell (iOS/iPadOS), config/credenciais ficam em
`Documents/.deezer-dl-ultra` e a pasta padrão é `Deezer Downloads`.
Também testado em Windows, macOS (semanal/manual) e Linux no CI.
