# Changelog

## Em desenvolvimento

- Paridade com os irmãos sobre o ultra-core 0.10.6 (pin
  `>=0.10.6,<0.11`, Python 3.10–3.15): COMMENT nas 8 categorias,
  letras LRC/TTML com formato/local/word-sync e tradução automática
  opt-in, aviso de demora, fila única compartilhada + `adicionar`
  com nome, Atalho de 32 caracteres ordenado com provedor da letra,
  capa por álbum (Apple HQ) com aviso único de reuso, qualidade
  real sondada, FFmpeg no doctor/inspect, home com logo em accent
  e versão cinza, árvore de downloads, organize/tags agrupados com
  relacionados e undo, throttle 50/5s e link curto resolvido.
  Sem publicar.

- Programa novo, completo no desenho dos irmãos ultra sobre o
  ultra-core: mesma superfície de comandos/modos, assistente em 6
  etapas, config unificada, visual em painéis com accent_color, pool
  com backpressure, tags/letras/biblioteca locais.
- Catálogo e busca pela API pública oficial do Deezer, sem login.
- Login guiado por OAuth oficial de desenvolvedor (aplicativo
  próprio), com alternativa `--token`; favoritos e playlists
  privadas pela API da conta.
- Stream completo protegido: sem descriptografia nem contorno.
  Download real é a prévia oficial de 30s com `--preview`; sem ela,
  degradação por faixa com erro claro e sentinela/retry coerentes.
- Caminhos no iOS/a-Shell em `Documents/.deezer-dl-ultra`; pasta
  padrão `Deezer Downloads`.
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
