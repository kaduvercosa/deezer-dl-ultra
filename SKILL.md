# SKILL — deezer-dl-ultra

Memória oficial do projeto. Atualizar as seções afetadas e o registro
de alterações a cada mudança; README só quando visível ao usuário.

## Desenho

- Irmão do qobuz/tidal/amazon ultra sobre o `ultra-core>=0.10.6,<0.11`:
  mesma organização/complexidade, comandos `dzdl`/`deezer-dl`, visual
  em painéis com `accent_color` (só comandos e rótulos antes de `:`
  coloridos), assistente em 6 etapas, config unificada, pool com
  backpressure, tags/letras/biblioteca locais.
- Catálogo/busca pela API pública oficial (`api.deezer.com`), sem
  login. Conta só por OAuth oficial de desenvolvedor (aplicativo
  próprio em developers.deezer.com; secret nunca gravado) ou
  `--token`; favoritos/playlists privadas por `/user/me/...`.
- **Stream completo é protegido: nunca implementar descriptografia
  nem contorno.** Download real = prévia oficial de 30s com
  `--preview` (setting `preview`); sem ela, erro claro por faixa,
  sentinela `.missing.txt`, `retry` coerente, dry-run sem gravar.
- Qualidade real em tudo: prévia é `MP3 prévia 30s`; tier pedido
  (0/1/2) chamado de tier. Tags nunca apagam valor com vazio;
  origem em `DEEZER_ID`.
- iOS/a-Shell: config/credenciais em `Documents/.deezer-dl-ultra`,
  pasta padrão `Deezer Downloads`, normalização de `~/...`, relativo,
  `$PWD` e container sem `/Documents` igual aos irmãos. Pasta gravada
  de container antigo (UUID trocado) com sufixo `Documents/...` é
  autocorrigida na leitura do config (`directory` e
  `video_directory`, se existir): regravada uma vez como
  `~/Documents/...`; destino externo indisponível preservado sem
  regravar; falha ao gravar nunca bloqueia comando.
- Ponte local de `accent_color` nomeado mantém aviso/doctor; o
  núcleo 0.10.6 já aceita nome de cor.
- Paridade 2026-12-25: COMMENT 8 categorias, letras do núcleo
  (formato/local/word-sync), demora, fila única (fallback no mesmo
  diretório enquanto o core publicado não reconhece deezer no udl),
  Atalho 32 ordenado, capa por álbum/Apple, qualidade sondada,
  organize/tags agrupados com journal/undo. Sem publicar.
- Código/comentários/mensagens/testes/commits em pt-BR. Não inventar
  endpoint/campo: API pública e OAuth documentados; resto degrada.
- Merge só com tudo correto (CI verde, review resolvido); release só
  com decisão do Eduardo e notas do changelog automático.
- Homônimos: destino reservado por faixa antes do lote (sufixo
  `[ID]` no desempate) e `DEEZER_ID` lido do quadro nativo (TXXX no
  MP3); existente de outro ID nunca é pulado nem retagado.
- Sentinela guarda contexto, `#preview`, posição e nome de cada
  faixa do lote; `retry` retoma na pasta da sentinela, com o modo e
  os nomes originais, e o M3U é regenerado da ordem completa.
- Login: segredo nunca com eco (sem leitura oculta, recusa);
  OAuth só leitura (`basic_access,offline_access`); sessão grava
  também no Windows (sem `os.fchmod`).
- Assistente grava a próxima etapa a cada passo e retoma dela na
  abertura interativa; `--reset` recomeça da etapa 1.

## Registro de alterações

- 2026-12-20: programa criado completo (0.1.0, sem publicar):
  catálogo público, OAuth guiado, prévia oficial, modos locais,
  docs pt-BR, CI com JUnit/qualidade bloqueante.
- 2026-12-20: autocorreção de container iOS antigo igual aos
  irmãos: `directory`/`video_directory` gravados com UUID velho e
  sufixo `Documents/...` regravados uma vez como `~/Documents/...`
  na leitura do config (aviso some); externo indisponível
  preservado sem regravar. Sem publicar.
- 2026-12-20: PR #1, 10 apontamentos do devin-ai corrigidos com
  regressão: homônimos em paralelo/sequencial, retry no destino
  original com preview/posição e M3U completo, retag sem trocar a
  qualidade real, fila com link inválido por item, login no Windows
  e sem eco, OAuth só leitura, assistente retomável.
- 2026-12-25: paridade deezer ao nível dos irmãos (ver acima), sem publicar/tag.
