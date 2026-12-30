# deezer-dl-ultra

Terminal para o Deezer, irmão do qobuz-dl-ultra e do tidal-dl-ultra
sobre o núcleo compartilhado `ultra-core` (>=0.10.6,<0.11): mesma
organização, comandos, visual em painéis com `accent_color`, fila
única, Atalho do iOS e modos locais. Comandos: `dzdl` e `deezer-dl`.
Sem comando, abre a home; `dzdl <comando> --help` detalha cada um.

- Catálogo: com ARL, gateway primeiro e API pública como fallback
  (`catalog_provider`); sem login, API pública.
- Conta com login ARL (`dzdl login`: no a-Shell abre
  deezer.com/login via `openurl` e cola o ARL oculto; no desktop
  `--browser`/`--from-browser`/`--web`) ou OAuth
  oficial de desenvolvedor (`--oauth`, aplicativo próprio, só
  leitura): favoritos e playlists privadas. Ver [[Login]].
- Com ARL, download completo conforme o plano da conta
  (padrão Hi-Res: FLAC_24 → FLAC → MP3 320 → MP3 128,
  qualidade real sondada do arquivo; valor salvo preservado).
  Sem login, `--preview` baixa a prévia oficial de 30s
  (`MP3 prévia 30s · N kbps`). Confira os termos do Deezer para
  salvar/usar a prévia.
- Fim da API pública anunciado para 2027: com ARL o catálogo segue
  pelo gateway; sem login, erro claro (canário diário vigia).
- Download com o mesmo desenho do qobuz: painel inicial, largada
  `[01/03] Baixando: Título`, sequencial com barra e ramos ao vivo
  na árvore, paralelo com bloco por faixa na ordem de conclusão
  (Arquivo/Origem/Letras/Qualidade) e resumo final do núcleo.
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

Ainda não publicado no PyPI (0.1.0): instalação é pelo clone do
repositório (ver [[Instalação]]); publicar é decisão do dono do
projeto, e esta wiki só é publicada depois de uma versão lançada.
