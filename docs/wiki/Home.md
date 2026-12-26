# deezer-dl-ultra

Terminal para o Deezer, irmão do qobuz-dl-ultra e do tidal-dl-ultra
sobre o núcleo compartilhado `ultra-core` (>=0.10.6,<0.11): mesma
organização, comandos, visual em painéis com `accent_color`, fila
única, Atalho do iOS e modos locais. Comandos: `dzdl` e `deezer-dl`.
Sem comando, abre a home; `dzdl <comando> --help` detalha cada um.

- Catálogo: com ARL, gateway primeiro e API pública como fallback
  (`catalog_provider`); sem login, API pública.
- Conta com login ARL (`dzdl login --browser`, `--from-browser`,
  `--web` na porta 11113 ou `--arl` oculto no terminal) ou OAuth
  oficial de desenvolvedor (`--oauth`, aplicativo próprio, só
  leitura): favoritos e playlists privadas. Ver [[Login]].
- Com ARL, download completo conforme o plano da conta
  (FLAC → MP3 320 → MP3 128, qualidade real sondada do arquivo).
  Sem login, `--preview` baixa a prévia oficial de 30s
  (`MP3 prévia 30s · N kbps`). Confira os termos do Deezer para
  salvar/usar a prévia.
- Fim da API pública anunciado para 2027: com ARL o catálogo segue
  pelo gateway; sem login, erro claro (canário diário vigia).
- Demora nunca fica muda: espera longa avisa operação, serviço,
  tempo e motivo no terminal; no Atalho, telas de até 32 caracteres
  ordenadas, sem vazar para o terminal.

## Páginas

- [[Instalação]] — clone, extras, iPhone/a-Shell, pastas por sistema.
- [[Login]] — ARL pelo navegador/terminal, OAuth oficial, segurança.
- [[Configuração]] — assistente em 6 etapas e chaves do `config.ini`.
- [[Comandos]] — mapa completo dos comandos e aliases.
- [[Qualidade-e-prévia]] — qualidade real sondada, tier, fallback,
  canário de qualidade na sua conta.
- [[Letras]] — provedores, formato × local, word-sync, tradução.
- [[Fila-única]] — uma fila para udl, Qobuz, Tidal e Deezer.
- [[Biblioteca-local]] — tags, organize, inspect, doctor.
- [[Atalho-iOS]] — telas de 32 caracteres e resumo total em texto puro.
- [[Cross-platform]] — Windows, macOS, Linux, Termux e a-Shell.
- [[Solução-de-problemas]] — diagnóstico e erros comuns.

Ainda não publicado no PyPI: instalação é pelo clone do repositório
(ver [[Instalação]]); publicar é decisão do dono do projeto.
