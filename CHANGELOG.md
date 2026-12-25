# Changelog

## Em desenvolvimento

- Fatia 2 de paridade (busca/pipeline/retroativos, sem publicar):
  busca interativa real sobre `ultra_core.ui.seletor` (seleção
  única/múltipla, drill-down artista→álbuns→faixas e
  álbum/playlist→faixas, baixar/enfileirar, histórico ↑↓
  persistido, layout tabela/cartão/compacto, fallback textual sem
  TTY/tela estreita do a-Shell, `-sq/--skip-quality` +
  `interactive_skip_quality`, `-sd`, `--layout`, `--multiplo`,
  `--listar/--interativo`); `ResultadoBusca` enriquecido
  (álbum/duração/ano/explícito/rank/faixas) com paginação
  (`index`/`limit`). Pipeline: cliente HTTP reutilizado
  (keep-alive), capas por álbum em paralelo limitado sobrepostas
  ao download, letra em estágio próprio fora do worker
  (`--no-pipeline` volta ao desenho antigo), planejamento de
  alvos/artista/playlist-como-álbuns/retry em paralelo,
  `--adaptive-workers`, `--delay` e `--limit-rate` (prévia/capa)
  honrados; `--segment-workers`/`--download-parts` removidos
  (chave antiga no config ignorada). Retroativos: retag
  M4A/Opus/Ogg, `--max-workers`/`--limit` reais nos modos locais,
  `tags --offline/--suggest-names/--continuous-track-numbers/
  --covers-only/--both/--force-covers`, `duplicates --por-isrc`,
  `sync-favorites`/`sync-playlist` com diff
  `--download-new/--download-missing` e `--every` honrado,
  `watch` observando a pasta para letras (não é mais alias de
  favoritos), `library` com ações
  (listar/resumo/artistas/albuns/sem-letra/sem-tags), `scan`
  disco x catálogo e `inspect --resumo/--completo`.
  Descriptografia/ARL/gateway/stream completo e resume `.part`
  intocados (fronteira).
- Correções do review devin do PR #7: sync incremental
  (`--download-new/--download-missing`) reconcilia M3U e sentinela
  pela coleção completa, sem perder faixa já baixada nem pendência
  fora do lote (inclusive sync sem nada novo); `watch` e completar
  letra sem `--force` só gravam as saídas faltantes, sem sobrescrever
  letra embutida existente pelo fallback nativo; numeração contínua
  do retag calcula posição/total e gênero sobre o álbum inteiro
  (`--limit` corta só as gravações) e por edição (UPC, link do álbum
  ou pasta de lançamento, com subpasta de disco), sem misturar
  edições homônimas; busca `--dry-run` não grava fila nem histórico;
  prévia já existente preserva os kbps reais no resumo e no COMMENT;
  seletor textual rejeita número inválido em vez de selecionar o
  foco; `scan` normaliza caminhos e só aponta sumido dentro da raiz
  examinada e fora do disco (`--limit`/subpasta não acusam presente).

- Linha viva de demora no terminal (flush, aparece e some; Atalho/
  JSON/pipe sem transitória), capa com prioridade Apple HQ,
  `multi_tags` completo (ligado: tag por artista/gênero/compositor;
  desligado: todos numa tag separados por vírgula, inclusive
  retroativo FLAC/MP3) e letras completas: provedores do núcleo
  primeiro (formato/local/TTML/tradução/word-sync), letra nativa do
  Deezer como fallback na mesma matriz, faixa já existente completa
  só as saídas faltantes e flags `--lyrics-format/--lyrics-location/
  --lyrics-word-sync/--lyrics-auto-translation/--lyrics-provider`
  em todos os modos de download.

- Entitlement HQ/lossless sem default falso: o parsing de
  `deezer.getUserData` lê os campos planos (`web_hq`/`mobile_hq`,
  `web_lossless`/`mobile_lossless`) e os aninhados
  (`*_sound_quality.high`/`lossless`) de `USER.OPTIONS`, mais
  `license_country` e `OFFER_NAME`; campo ausente, sessão antiga ou
  login OAuth vira "não confirmado" (JSON `null`), nunca "Padrão
  (MP3 128)" como fato -- padrão só quando web e mobile provam
  `false`. `dzdl auth`/`doctor` reconfirmam na API sessão ARL
  padrão/desconhecida ou sem país e corrigem a sessão guardada.
  No download, o formato pedido é tentado primeiro e fallback para
  qualidade menor avisa na árvore, no resumo e no Atalho, com
  qualidade real no COMMENT e sem promessa de teto na pasta.
- Canário opt-in `dzdl doctor --canario-qualidade "<URL ou ID da
  faixa>"`: tenta só o maior formato que o entitlement provado
  libera, sonda o arquivo entregue (assinatura/codec/bitrate) e
  imprime saída sanitizada sem credencial; desconhecido não baixa
  nada. Workflow `canary.yaml` (manual/agendado, fora de PR) ganha
  job mock/contrato + fixture, sem segredo/conta real no CI.

- Rebase da paridade (PR #3) sobre a main atual do Eduardo,
  preservando as atualizações dele (download completo com ARL,
  gateway, login pelo navegador e descriptografia — sem tocar
  nesse mecanismo): links curtos resolvidos
  (`link.deezer.com`/`deezer.page.link`/`dzr.page.link`), cookies
  de sessão do gateway persistidos (CSRF), "Espaço livre" dentro
  do painel inicial e qualidade real do arquivo exibida
  (ex.: `FLAC 16bit/44,1kHz`, `MP3 320 kbps` sondados).
- Paridade com os irmãos sobre o ultra-core 0.10.6 (pin
  `>=0.10.6,<0.11`, Python 3.10–3.15): COMMENT nas 8 categorias,
  letras LRC/TTML com formato/local/word-sync e tradução automática
  opt-in (letra do Deezer com ARL tem prioridade), aviso de demora,
  fila única compartilhada + `adicionar` com nome, Atalho de 32
  caracteres ordenado (1 tela/s) com provedor da letra, capa por
  álbum (Apple HQ) com aviso único de reuso, qualidade real
  sondada, FFmpeg no doctor/inspect, home com logo em accent
  e versão cinza, árvore de downloads, organize/tags agrupados com
  relacionados e undo, throttle 50/5s e link curto resolvido.
  Extras `speed` (rapidfuzz/brotli) com marker iOS. Sem publicar.
- Correções do review devin do PR #3: fila baixa cada item com o
  perfil gravado nele; migração da fila antiga não importa item
  `baixado`; `--dry-run` não grava nem migra a fila; `lyrics` sem
  `--force` reconhece letra embutida nativa (USLT/©lyr) e só grava
  as saídas (local × formato) que faltam; origem da letra gravada
  também em M4A/Opus preservando comentários extras; comando de
  undo do organize com a pasta/perfil/diário usados; relacionados
  do álbum ficam se alguma faixa fica na pasta.
- Downloads de binários públicos (prévia oficial e capas) usam a
  fábrica HTTP compartilhada do ultra-core, com leitura em blocos e
  teto defensivo de 25 MiB.

- Programa novo, completo no desenho dos irmãos ultra sobre o
  ultra-core: mesma superfície de comandos/modos, assistente em 6
  etapas, config unificada, visual em painéis com accent_color, pool
  com backpressure, tags/letras/biblioteca locais.
- Catálogo e busca pela API pública oficial do Deezer, sem login.
- Login guiado: ARL pelo navegador/terminal e OAuth oficial de
  desenvolvedor (aplicativo próprio), com alternativa `--token`;
  favoritos e playlists privadas pela API da conta.
- Com ARL, download completo conforme o plano da conta; sem login,
  prévia oficial de 30s com `--preview`; sem os dois, degradação
  por faixa com erro claro e sentinela/retry coerentes.
- Caminhos por plataforma: Config/credenciais na pasta nativa de cada sistema (mesma matriz do tidal/ultra-core): iOS/a-Shell `Documents/.deezer-dl-ultra`, Windows `%APPDATA%\deezer-dl-ultra`, macOS `~/Library/Application Support/deezer-dl-ultra`, Linux `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra`, Termux `~/.config/deezer-dl-ultra`; instalação antiga em `~/.config` continua descoberta sem perda. Downloads padrão: `Deezer Downloads` na base do sistema (Documents no iOS, `storage/shared/Download` no Termux com storage, Downloads no desktop); atalho `icloud:`/`~iCloud/` aponta p/ o iCloud do a-Shell.
- Autocorreção de container iOS antigo: pasta gravada
  (`directory`/`video_directory`) com UUID de container anterior e
  sufixo `Documents/...` é regravada uma vez como
  `~/Documents/...` na leitura do config e o aviso de destino
  indisponível some; destino externo realmente indisponível é
  preservado, sem regravar.
- Correções do review do PR #1: faixas homônimas não se sobrescrevem
  nem são confundidas pelo ID; `retry` retoma na pasta original com
  o modo e a posição do lote e sem encolher o M3U; retag preserva a
  qualidade real; link inválido na fila falha só o item; login grava
  no Windows, nunca aceita segredo com eco e pede só permissões de
  leitura; assistente interrompido retoma da etapa guardada.
