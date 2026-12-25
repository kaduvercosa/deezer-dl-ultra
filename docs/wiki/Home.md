# deezer-dl-ultra

Terminal para o Deezer, irmão do qobuz-dl-ultra e do tidal-dl-ultra
sobre o núcleo compartilhado `ultra-core` (>=0.10.6,<0.11): mesma
organização, comandos, visual em painéis com `accent_color`, fila
única, Atalho do iOS e modos locais. Comandos: `dzdl` e `deezer-dl`.

- Catálogo e busca pela API pública oficial, sem login.
- Conta por OAuth oficial de desenvolvedor (aplicativo próprio),
  só leitura (`basic_access,offline_access`): favoritos e playlists
  privadas. Nunca login interno, cookie ou token de API privada.
- Stream completo é protegido e **não é descriptografado**.
  Download real é a prévia oficial de 30s com `--preview`, com
  qualidade real sondada (`MP3 prévia 30s · N kbps`). Confira os
  termos do Deezer para salvar/usar a prévia.
- A Deezer anunciou o fim da API pública para 2027: se ela
  desligar, o programa falha com erro claro (canário diário avisa).

Páginas: [[Instalação]] · [[Configuração]] · [[Comandos]] ·
[[Fila-única]] · [[Letras]] · [[Qualidade-e-prévia]] ·
[[Biblioteca-local]] · [[Solução-de-problemas]]
