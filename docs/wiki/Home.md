# deezer-dl-ultra

Terminal para o Deezer, irmão do qobuz-dl-ultra e do tidal-dl-ultra
sobre o núcleo compartilhado `ultra-core` (>=0.10.6,<0.11): mesma
organização, comandos, visual em painéis com `accent_color`, fila
única, Atalho do iOS e modos locais. Comandos: `dzdl` e `deezer-dl`.

- Catálogo e busca pela API pública oficial, sem login.
- Conta com login ARL (`dzdl login --browser`, `--from-browser`,
  `--web` na porta 11113 ou `--arl` oculto no terminal) ou OAuth
  oficial de desenvolvedor (`--oauth`, aplicativo próprio, só
  leitura): favoritos e playlists privadas. Ver `docs/LOGIN.md`.
- Com ARL, download completo conforme o plano da conta
  (FLAC → MP3 320 → MP3 128, qualidade real sondada do arquivo).
  Sem login, `--preview` baixa a prévia oficial de 30s
  (`MP3 prévia 30s · N kbps`). Confira os termos do Deezer para
  salvar/usar a prévia.
- A Deezer anunciou o fim da API pública para 2027: se ela
  desligar, o programa falha com erro claro (canário diário avisa).

Páginas: [[Instalação]] · [[Configuração]] · [[Comandos]] ·
[[Fila-única]] · [[Letras]] · [[Qualidade-e-prévia]] ·
[[Biblioteca-local]] · [[Solução-de-problemas]]
