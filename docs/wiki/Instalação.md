# Instalação

Ainda não publicado no PyPI (pending publisher é passo manual do
Eduardo; publicar só com decisão dele).

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e .
dzdl
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127 --preview
```

Requer Python 3.10–3.15 e `ultra-core>=0.10.6,<0.11` (o pip instala
junto). No a-Shell (iOS/iPadOS), config/credenciais ficam em
`Documents/.deezer-dl-ultra` e a pasta padrão é `Deezer Downloads`.
Também testado em Windows, macOS (semanal/manual) e Linux no CI.
