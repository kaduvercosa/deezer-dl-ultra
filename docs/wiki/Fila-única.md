# Fila única

Uma fila só para udl, Qobuz, Tidal e Deezer (mesmo diretório do
núcleo): `dzdl fila adicionar <url>` confirma com
`[ DEEZER · ÁLBUM ] Artista — Título` (nome, não só ID), e
`listar`, `nome`, `repetir`, `retry` (baixa de novo só o que
falhou), `limpar`, `remover` e `baixar` enxergam os mesmos itens em
qualquer porta (`dzdl`, `deezer-dl` ou `udl`). Link inválido é
recusado na entrada sem bloquear os válidos.

- `dzdl adicionar <url>` é o atalho de adicionar à fila.
- `dzdl retry [pasta]` retoma downloads incompletos/falhos: só os
  falhos, pulando os prontos, sem loop infinito.
- Cada item baixa com o perfil gravado nele; migração da fila
  antiga não importa item já `baixado`.
- `--dry-run` não grava nada, nem roda a migração da fila antiga.

Com o ultra-core 0.10.6 publicado no PyPI (ainda sem deezer no
roteador do `udl`; a integração está só na master do núcleo,
depois da 0.10.6), o deezer grava/lê os itens dele no mesmo
diretório/formato, delega qobuz/tidal ao programa dono e deixa os
itens dos irmãos intactos com aviso; o caminho inverso (`udl`
reconhecendo link do Deezer) só fecha quando o núcleo publicar a
integração -- não é prometido pela versão instalada.
