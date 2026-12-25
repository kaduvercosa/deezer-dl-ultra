# Fila única

Uma fila só para udl, Qobuz, Tidal e Deezer (mesmo diretório do
núcleo): `dzdl fila adicionar <url>` confirma com
`[ DEEZER · ÁLBUM ] Artista — Título`, `listar`, `nome`, `repetir`,
`retry` (baixa de novo só o que falhou), `limpar`, `remover` e
`baixar` enxergam os mesmos itens em qualquer porta. Link inválido
é recusado na entrada sem bloquear os válidos.

Com ultra-core 0.10.6 publicado (ainda sem deezer no roteador do
`udl`), o deezer grava/lê os itens dele no mesmo diretório/formato
e deixa os dos irmãos intactos com aviso; o reconhecimento no
`udl` entra no próximo patch do núcleo.
