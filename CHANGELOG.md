# Changelog

## Em desenvolvimento

- DESTINO com qualidade, filename com versão e resumo com artista
  principal (sem publicar): o `DESTINO` do painel mostra a
  qualidade prevista do catálogo/pedido (`[FLAC]`/`[FLAC 24]`/
  `[MP3 320]`, sem teto 24/192 inventado) ou a sondada dos
  existentes (`[FLAC 16／44.1]`), igual à pasta final -- antes
  saía sem qualidade mesmo a pasta tendo. A versão da faixa
  (`VERSION` do gateway/`title_version` da API pública, que antes
  se perdia) vai sempre depois do título no filename
  (`01. Um (Remix) 🅴`), diferenciando versões em álbum,
  multi-disco, playlist, organize e template customizado, com o
  🅴 como último token; `{version}`/`{versao}` novos e no
  `track_format`/`multiple_disc_track_format` padrão e no
  example/docs, sem sobrescrever customizado existente.
  Resumo do álbum/faixa e do Atalho com o artista principal (sem
  feat.), igual à pasta. Painel com exatamente um branco
  antes/depois e linha viva única na mesma linha conferidos em
  teste. Testes em `tests/unit/test_destino_qualidade_versao.py`;
  validação no aparelho pendente após Pull.

- Renomeio aninhado/raiz pelo núcleo (sem publicar): classe do
  qobuz #176 conferida e corrigida -- template aninhado na raiz
  (`{album_title}/[{quality_tag}]`) era achatado como legado e
  renomeava a pasta inteira p/ `[FLAC ...]` na raiz; destino
  ancestral misturava as entregues em ancestral com conteúdo
  alheio; `_renomear_sem_marcador` renomeava a raiz marcada. Agora
  o destino aninhado usa o `renomear_pasta_seguro` do ultra-core
  (temporária irmã só com a cadeia limpa; recusando ou com núcleo
  antigo, só entregues/booklet/letra externa mudam de pasta),
  legado de verdade continua ganhando etiqueta no mesmo pai e a
  raiz nunca renomeia nem é destino. Pin de CI sobe p/ o merge do
  núcleo. Validação no aparelho pendente após Pull.
- **Cobertura: instrumento fixo ctrace + piso explícito (sem
  publicar):** `core = "ctrace"` em `[tool.coverage.run]` -- mesmo
  instrumento em toda perna/local que o da perna Linux 3.12 que
  sobe pro Codecov e calibrou o piso; sem isto o Python 3.14+
  media com sysmon (padrão novo), que diverge do ctrace (linha
  após `async for` que levanta conta como executada, coveragepy
  #2303; com branch, parcial falso na saída por raise). Piso de
  versão explícito do coverage no extra `dev`
  (`coverage>=7.18.1` no Python 3.11+; no 3.10
  `coverage>=7.16.2,<7.17`, última linha que ainda o suporta;
  fora do iOS p/ não forçar wheel compilada no a-Shell, onde sem
  extensão C cai p/ pytrace com aviso), p/ um release do coverage
  não mudar o número sem mudança de código. Meta intacta
  (70% project / 60% patch, `fail_under` igual): subir com
  testes reais, nunca baixar p/ fechar check. Contrato em
  `tests/unit/test_cobertura_ctrace.py`. Sem tag/release/PyPI/wiki.
- Renderer único do ultra-core #137 e pasta real em qualquer
  qualidade (sem publicar): exatamente um branco entre o
  `Concluído` do Digital Booklet e o primeiro `Baixando`, nenhum
  branco entre blocos de faixa e painel com um branco antes/
  depois; download paralelo sem ordenação nem fila de exibição
  (`Baixando`/`Concluído` com flush à medida que acontecem, mesma
  vista da largada ao fecho -- sem `Baixando` duplicado nem depois
  do `Concluído` da mesma faixa; `tags` continua ordenado por
  álbum); linha viva única após 5 s nomeando a espera (a viva de
  etapas local cede/assume sem disputar, timeout de vigia não
  congela o display). Pasta padrão pelo cálculo centralizado do
  núcleo em qualquer qualidade pedida: `[FLAC 16/44.1]` no FLAC
  comum, Hi-Res real sondado no teto, `[MP3 320]` no MP3 e misto
  listando as qualidades reais sem prometer o teto; `organize`
  sonda os arquivos de cada álbum e não divide álbum misto por
  qualidade. CI contra ultra-core fixado no SHA do merge do core
  PR #137 (`4428d8b`), modelos coláveis iguais. Testes em
  `tests/unit/test_renderer_137_pasta_real.py`; validação no
  aparelho pendente.
- Incompleto honesto, espaçamento e PT (sem publicar): álbum
  inteiro que falha ou fecha parcial (erro operacional de
  letra/tags, tags/COMMENT faltantes) agora **marca**
  `[INCOMPLETE]` na pasta (sem mesclar destino ocupado; playlist
  continua na sentinela/M3U, faixa avulsa e subconjunto de sync
  não marcam o álbum/coleção). Marcador só sai com auditoria
  completa provada no fecho -- letra sincronizada se ligada,
  capa embutida válida se pedida, tags/COMMENT/ordenação,
  `cover.jpg` e booklet conforme a configuração; faltando,
  mantém/restaura marcador e sentinela (`#incompleto:cover.jpg`
  etc.) p/ o `retry` complementar sem rebaixar áudio. Ausência
  de letra/capa em pasta limpa não é falha; erro de letra nunca
  fecha como `Concluído` completo -- parcial honesto em resumo,
  fila, Atalho, eventos e código de saída. COMMENT ausente/só
  com nota completa preservando a nota. Sem branco entre blocos
  `Baixando`/`Concluído` nem entre faixas (respiro só do painel,
  1 antes/depois) pelo renderer único do ultra-core novo
  (fallback p/ núcleo publicado antigo); motivo repetido de
  fallback `FLAC_24` resumido e agregado uma vez no
  resumo/Atalho (aviso completo segue no JSON/eventos, setinha
  `24b -> 16b` preservada). PT preferencial conferido
  (`pt-BR` padrão ausente, explícito/vazio preservados),
  `only_synced_lyrics=false` legado normalizado p/ `true` no
  arquivo e letra sincronizada aposenta plano `UNSYNCEDLYRICS`
  ao lado dela. CI contra ultra-core fixado no SHA do merge do
  core PR #136 (`91cbc0f`), modelos coláveis iguais. Testes em
  `tests/unit/test_incompleto_honesto_espacamento_pt.py`;
  validação no aparelho pendente.
- mypy completo no rigor do qobuz (sem publicar): mesma
  configuração estrita da referência (`check_untyped_defs`,
  `disallow_untyped_defs`/`disallow_incomplete_defs` em todo
  módulo, `warn_unreachable`, `strict_equality`, `extra_checks` e
  os códigos extras `possibly-undefined`/`truthy-*`/
  `ignore-without-code`/`redundant-expr`/`unused-awaitable`), sem
  baseline e sem nenhum `type: ignore` nos 63 arquivos de
  `deezer_dl` (eram 37). Correção na causa: assinaturas/callbacks
  tipados, `TypedDict` nos resumos da biblioteca, overloads do
  catálogo por tipo, protocolo da medição ReplayGain e o
  `tags` do mutagen alargado para `ID3 | None`/`MP4Tags | None`
  (o mutagen infere `None`; em runtime pode ser `None` de
  verdade). Ramo morto da auditoria de existente e checks
  redundantes removidos sem mudar comportamento; fechador do
  undo inicializado (`possibly-undefined`). Sem mudança de
  comportamento para quem usa.
- Retomada `[INCOMPLETE]` do mesmo álbum (sem publicar): baixar
  de novo reconhece a pasta `[INCOMPLETE]`/`[IN PROGRESS]` (nome
  exato, variante etiquetada `[FLAC ...]` ou legada `()` com
  identidade por DEEZER_ID/sentinela; playlist marcada só com
  prova) como o mesmo álbum incompleto -- completa
  letras/tags/capa sem rebaixar o áudio já entregue nem duplicar
  pasta/faixa, e o marcador sai uma vez só quando o álbum fecha
  (falha/parcial e faixa avulsa mantêm; destino final com
  conteúdo nunca é mesclado nem sobrescrito). `retry` só refaz
  falha/parcial e fecha pela sentinela; `--force` sobrescreve o
  existente no mesmo lugar. Retag (`localizar_arquivos_existentes`)
  enxerga a pasta marcada. Capa após o painel com exatamente um
  branco (núcleo novo e publicado) e hooks de letra conferidos
  na assinatura atual do núcleo, sem override legado. Testes em
  `tests/unit/test_retomada_incomplete.py`; validação no
  aparelho pendente.

- Layout da tradução nas tags (sem publicar):
  `lyrics_translation_layout = juntas` é o padrão de fato dos
  players (original e tradução intercalados no `LYRICS`, mesmo
  timestamp, sem campo duplicado); `separadas` é opt-in
  (`LYRICS` só com o original sincronizado e `LYRICS-<LANG>` só
  com a tradução, sem tradução na principal) com aviso em
  help/config/docs/assistente de que nenhum player comum lê
  `LYRICS-<LANG>` e a tradução fica invisível na maioria deles.
  Compatibilidade `lyrics_separate_translation` true=separadas/
  false=juntas, layout explícito vencendo quando os dois estão
  no arquivo (completar e `config set` mantêm os dois coerentes).
  Matriz formato × local sem duplicar: o layout muda só a tag
  LRC embutida; TTML guarda a tradução no bloco próprio e o
  sidecar `.lrc` continua intercalado nos dois layouts.
  `--force` migra o existente conforme a config (juntas remove
  só a duplicata exata; separadas separa a principal),
  preservando alternativa, outro idioma e multivalor restante;
  sem force nada é reescrito à toa e entrega nova já nasce no
  layout (download/fila/retry/Atalho/`lyrics`/`tags`, FLAC/MP3
  TXXX com USLT de tradução preservado/M4A freeform). Offset
  próprio, alternativa e outro idioma nunca são apagados nem
  misturados na migração (devin PR #100).

- Explícito 🅴 único e sempre último token, igual ao qobuz (sem
  publicar): filename, TITLE e TITLESORT com exatamente um 🅴 no
  fim em álbum, faixa, playlist e multi-disco, mesmo com template
  customizado com sufixo depois do `{explicit}` ou sem placeholder
  (`{explicit}` não posiciona mais o símbolo); busca, tracklist/
  booklet, organize, retroativos, inspect, terminal e playlists
  também saem com 🅴 -- nunca `[E]` novo, que só é legado de
  entrada (dedup/mover/remover e achar arquivo antigo, marcador
  em qualquer posição inclusive antes da versão); limpa sem
  marcador mesmo com símbolo da API. Advisory completo
  `EXPLICIT=1`/`ITUNESADVISORY=1`/`RATING=Explicit`, com `rtng`
  nativo no M4A e leitura de advisory de outro programa como
  prova. Campos já presentes nas respostas são lidos
  (`EXPLICIT_LYRICS`/`EXPLICIT_TRACK_CONTENT` do gateway,
  `explicit_lyrics`/`explicit_content_lyrics` da pública, álbum
  incluso); gateway omitindo, o enriquecimento completa pela
  pública por ID da faixa e desconhecido degrada sem marcar nem
  rebaixar. Existente reconhece variantes 🅴/[E]/sem com prova
  DEEZER_ID/ISRC; `tags` online reconcilia e renomeia só o
  marcador (destino existente bloqueia, sidecars/M3U acompanham),
  offline reconcilia do arquivo e `organize` usa o mesmo 🅴.
  Renomeio serializado com destino reservado (paralelo não
  sobrescreve), `playlist.m3u` de ancestral (multi-disco)
  acompanha, undo não sobrescreve sidecar criado no nome
  original, `RATING` em estrelas é avaliação preservada,
  `--incremental` invalida checkpoint anterior ao marcador e
  renomeio bloqueado fica pendente p/ retomada.

- Linha viva única de verdade (foto 2027-01-01, faixa 10/14 com
  duas ``Aguardando: MusicBrainz`` de 5s e 7s e saltos de tela):
  o escritor da demora reconhece o protocolo inteiro do vigia do
  núcleo (primeira aparição, atualização e apagar), sem a
  primeira virar permanente nem o apagar recursar despejando
  linhas em branco. Etapa e demora dividem uma linha só,
  atualizando no mesmo lugar; ao encerrar uma, a outra assume a
  mesma linha, e a permanente nasce na linha da viva (``Capa
  salva`` no lugar de ``Capa: Apple``, ``Concluído`` sem branco
  interno depois de ``Baixando``), sem pular linha. Respiro (um
  branco) só entre blocos/painel; sequencial com a viva colada
  abaixo da barra. Múltiplos vigias seguem agregados numa
  linha só (a mais antiga), a-Shell/iPad igual ao terminal.

- Letra só sincronizada, sem exceção (sem publicar): plain nunca
  é gravada como entrega nova em download, fila, retry, Atalho,
  `lyrics`, `tags`, `--force`, sidecar, `UNSYNCEDLYRICS` ou nativa
  Deezer sem sincronia; `only_synced_lyrics=false` legado e
  `--no-only-synced-lyrics` são aceitos sem efeito. Sem
  sincronizada, nada grava; plain existente só sobe p/
  sincronizada válida e, sem ela, fica intacta. LrcRed com
  identidade forte (ISRC exato, UPC+título+artista ou
  artista+título+álbum exatos) vence duração divergente
  (PRISCILLA — HIGH 2:12 × letra até 2:28); sem identidade forte,
  a tolerância continua. `lyrics_word_sync=false` entrega LRC/TTML
  linha por linha, `true` preserva palavra por palavra, com a
  tradução no mesmo timestamp/`begin`.

- Letra: idioma alvo padrão `pt-BR` quando ausente no config
  (nativa pede `Accept-Language: pt-BR`); explícito e vazio
  preservados. Hierarquia nova: PT humana > PT automática
  opt-in > EN humana > monolíngue -- EN de detecção fraca é
  reserva e não bloqueia LrcRed PT, existente `es+en` sobe p/
  PT sem `--force`, `--force` nunca rebaixa, e o `tags` sinaliza
  tradução fora do alvo (bloco/resumo/JSON) sem mexer na letra.

- `tags` sem flag de modo: pergunta só em terminal interativo
  (a-Shell incluso), depois de validar config/pasta, nunca em
  JSON/quiet/Atalho/report/progress-json; `--force`,
  `--force-covers`, `--musicbrainz` e `--calcular-replaygain`
  decidem ambos sem pergunta, e combinações contraditórias
  (`--covers-only` com ReplayGain/MusicBrainz, `--tags-only` com
  `--force-covers`, `--offline` com capas) são erro de uso.
  Ctrl+C real/EOF na pergunta cancelam com 130 limpo, sem
  traceback, sem pendurar no shutdown e sem gravar; a espera da
  resposta é do usuário no vigia de demora. `--covers-only` não
  grava tag nem ReplayGain, só capa e o slot dela no COMMENT,
  com blocos na ordem do álbum.

- Capa Apple em `tags`: sem resultado, timeout e exceção são
  cacheados por álbum; arquivos do mesmo álbum não repetem a busca
  de 30 segundos. A primeira linha viva de cada etapa fica separada
  dos blocos e a limpeza deixa espaço antes do próximo resultado.
- `tags --force` recalcula tags sem implicar troca forçada de capa;
  somente `--force-covers` pode substituir uma existente por Apple
  validada. Em letras, `--force` conserva sincronizada de origem
  desconhecida e não grava candidata vazia ou sem rank conhecido.
- Atalho iOS: exibe `Deezer · Preparando` antes de autenticação e
  leitura do link; a sessão continua enviando heartbeat no event loop
  da thread principal exigida pelo a-Shell.
- CI dos três sistemas: testa contra o checkout editável de `ultra-core`
  fixado no SHA do merge do PR #112 na `master`
  (`e7b3ef7bc3e54181f37abefbe2c9a2b5a85c46c1`), não contra uma versão
  instalada do PyPI.

- **Dependências seguras, sem publicar:** `httpx>=0.29,<1`,
  `pytest>=9,<10` (pyproject, workflows e modelos coláveis),
  build com `setuptools>=77,<85` e teto `cryptography<52` sem
  piso (extra `crypto` segue fora do iOS pelo marker, preservando
  o cryptography embutido do a-Shell; dev/CI com o mesmo teto).
  `rapidfuzz`/`brotli` conferidos fora do iOS no extra `speed`,
  `vulture>=2.11,<3` mantido e Pillow não é dependência deste
  programa (capa sem Pillow; nada a limitar aqui). Publicação
  PyPI pinada por SHA completo do `pypa/gh-action-pypi-publish`
  (`7245906fb61fa33a13554f9d5fb856fe61758086`, `release/v1`).

- **Auditoria semanal: novidades deduplicadas (sem publicar):**
  chamador atualizado p/ o reutilizável do ultra-core com relatório
  de novidades em issue única (PyPI/OSV, Python/EOL, Actions,
  a-Shell; streaming sem fonte oficial automatizável registrado
  como limitação), atualizado só quando o fingerprint muda, sem
  auto-update; manual com `somente-relatorio` é dry-run. Ruff
  seguro/PR `auditoria/semanal` preservados, nunca merge automático.

- Atalho: Ctrl+C fecha rápido e erro de parser fecha uma vez
  (sem lançamento): cancelamento (130/143/`KeyboardInterrupt`/
  `CancelledError`) não exibe mais as telas pendentes a 1 s cada
  nem fecha o anel em 100% fingindo sucesso -- buffer descartado,
  `--done` exatamente uma vez e resumo não concluído, igual aos
  irmãos. Teste do erro de parser após `--` isolado de verdade
  (todas as variáveis `ULTRA_DL_FILA*` herdadas fora; contagem do
  `--done` com o sufixo do `os.system`): produção já fechava uma
  vez, o teste é que contava 0 e dependia do ambiente da ordem.

- Atalho: banner aberto sempre fecha, exatamente uma vez (sem
  lançamento): posse do banner sobrevive à transferência p/ o
  emissor; qualquer saída -- erro de sintaxe/validação (inclusive
  `SystemExit` do parser, ex.: `dl ID --atalho -- --dry-run`),
  dry-run/simulação, exceção, ajuda tardia -- fecha emissor/
  partida com `progress --done` uma vez (`main` + `atexit`), sem
  fechar o banner do pai delegado/canal/`SEM_DONE`, restaurando
  o ambiente. `fila baixar --directory Musica --atalho` (e
  `-dMusica`, `--quality 3`, `-es`, sinal/`=`) reconhece as
  opções com valor do subparser: valor não vira item e a partida
  liga. Dry-run detectável antes não abre; tardio fecha sem
  telas, resumo mantido.

- Atalho: filtro alinhado ao parser, `fila` com opção, `-vv` e
  `--done` do retry único (sem lançamento): referência pelada
  sem subcomando (host sem esquema, link curto, app link,
  prefixo `programa:<id>`, ID numérico `3135556`, `@fila`) é
  erro de uso do parser e não abre banner (forma sem `dl` é só
  do udl); `--` antes do comando/ação idem, `dl --atalho --
  LINK` e `fila baixar --atalho -- 1` baixam; dry-run/simulação
  sem banner, telas, heartbeat nem andamento (emissor
  silenciado), resumo preservado; erro inicial fecha o banner
  quando este processo é o dono; na `fila`
  (subparser por ação) antes da ação só valem as globais
  (`fila -vv baixar`) e opção da ação vale depois dela
  (`fila baixar --force`); `-v`/`-vv`/`-vvv` combinados valem,
  com ação global (`-vr`) não; `--dry-run` não abre banner.
  Consumidor passa `ULTRA_DL_FILA_EXECUTADOS=i/N` e dono sem
  canal/SEM_DONE decide o `--done` por ele -- sem sinal de
  consumidor antigo (`udl retry 1` com 2 falhas mandava posição
  `1/2` executando um só e o pai antigo não fechava) fecha aqui
  em vez de pendurar; no multi-item antigo fecha entre itens e o
  próximo reabre com as telas dele (reabertura só o aparelho
  prova).

- Atalho direto/delegado sem banner congelado nem fechamento no
  meio (sem lançamento): emissor usa o mesmo critério `eh_ios` da
  partida (a-Shell `darwin` com HOME no container emite; macOS
  comum não); partida/sessão/`--done` só em comando que baixa e
  não é simulação (opção global com valor antes do subcomando não
  suprime); consumidor dono do banner passa
  `ULTRA_DL_FILA_SEM_DONE=1` e o delegado não fecha no meio da
  rodada -- com canal de progresso quem fecha é o consumidor, sem
  canal/sem-done no último item (ultra-core 0.10.8/9 antigo) fecha
  aqui como antes. Letras: shim compatível com o núcleo publicado
  (≤0.10.8) p/ `_inject_metadata` sem `settings`.

- Atalho delegado pelo udl sem timeout em 0% (sem lançamento):
  delegado (`python3 -m ultra_core dl --atalho LINK`), partida e
  emissor escrevem cada tela `progress ...` no arquivo do
  consumidor (`ULTRA_DL_FILA_PROGRESSO`), que reemite na thread
  principal -- da thread do filho o comando nativo não chegava ao
  banner. Com o canal presente o `--done` é do consumidor no fim
  da rodada; sessão delegada sem canal (ultra-core publicado
  antigo -- a outra ponta é o PR coordenado, ainda não lançado)
  fecha aqui como antes. Partida aceita o a-Shell `darwin` com
  HOME no container (critério leve igual ultra-core). Direto
  inalterado.

- Atalho do iOS sem timeout de partida (sem lançamento): o deezer
  ganha a partida dos irmãos (`deezer_dl/_partida.py`): com
  `--atalho`, o primeiro `progress` sai já na importação do pacote
  e o heartbeat da sessão renova título/anel a cada 2 s cobrindo
  login/catálogo/indexação antes do plano existir. O emissor de
  telas passa a exibir na thread do laço via `os.system`, igual
  qobuz/tidal -- antes chamava `subprocess.run(["progress", ...])`
  de uma thread separada, que o ios_system do a-Shell não registra,
  e o banner ficava em 0% "0 of 1" até o timeout do Long Command.
  Na fila, o banner é drenado/pausado enquanto o delegado
  (qobuz/tidal) emite o dele e retomado do piso de anel absorvido;
  `fechar()` drena na thread principal o que o laço não exibiu.

- `--force`/help/config explicados (sem lançamento): matriz do
  `--force` por comando no `docs/COMANDOS.md` e no `-h` de cada
  modo local (leitura não apaga/move/grava sozinha; destrutivo
  exige flag própria); `retry --force` sem sentinela não erra mais
  (com sentinela baixa sobrescrevendo pela config atual);
  `doctor --force` documentado como `--fix` sem prompt;
  `--dry-run` em `fila remover|limpar` e `logout`. Cada chave do
  `config.ini` (109) tem explicação no config gerado, no
  `docs/config.example.ini` comentado e na wiki-fonte
  `Configuração` (inclui `disable_keyring` legado sem efeito e o
  padrão real `playlist_folder = Playlist/{playlist_name}`).

- `tags` streaming na ordem do álbum (sem lançamento): blocos com
  flush agrupados por álbum (álbuns na ordem da varredura, faixas
  na ordem do álbum), `max_workers` paralelo com concluído
  posterior bufferizado até o anterior sair, painel do álbum uma
  vez no início do grupo, índice da ordem de emissão e linha viva
  só após 5 s sem bloco; Ctrl+C mantém blocos já emitidos, sem
  fantasma nem resumo falso.

- Letras LRC/Neutron e padrões (sem lançamento): padrão
  `lyrics_format=lrc` + `lyrics_location=embutida` +
  `lyrics_word_sync=false` com `save_lrc=false` em Settings,
  tabela do `config completar` e config de exemplo (antes
  `save_lrc=true` divergia do destino embutida); config existente
  preservada (legado `save_lrc=true` sem local continua `ambos`,
  ttml/ambos explícito fica). Bilíngue intercalada original/
  tradução no mesmo timestamp; existente monolíngue sobe p/
  bilíngue sincronizada já gravada (sidecar `.lrc`, TTML
  embutido/arquivo — no padrão LRC, TTML não conta como saída
  pronta — ou campo separado, mesmo com tempos diferentes) sem
  rede e sem rebaixar, respeitando a prioridade Deezer traduzido
  primeiro na busca. `--force` converte localmente quando a
  candidata nova não serve, alinhando tempos diferentes do par;
  sidecar existente completa a saída conforme o destino, fora da
  escolha nada é apagado, vazio nunca apaga e só sincronizada
  segue o padrão. Neutron só LRC linha por linha: marcas por
  palavra/letra da candidata/existente saem na conversão/`--force`
  (word-sync só com `lyrics_word_sync=true` explícito).

- Hi-Res `FLAC_24` de verdade (sem lançamento): `quality = 3` pede
  `FLAC_24` primeiro com token fresco principal/substituta e formato
  por fora (substituta Hi-Res vence FLAC da principal), cai p/
  `FLAC`/MP3 com aviso `24b -> 16b` quando entrega CD e
  `--no-fallback` tenta só `FLAC_24`. Resposta da Media API com
  formato diferente do pedido é recusada; `FILESIZE_FLAC_24` entra
  só como dica de canário/debug. Sem aviso de fallback quando o
  `FLAC` entregue sonda 24-bit. Padrão passa a `quality = 3`
  (valor já salvo no config é preservado; `--quality 2` força
  FLAC CD) e existente 16-bit é reutilizado sem `--force`.

- Auditoria semanal compartilhada (sem lançamento): novo chamador
  `auditoria-semanal.yml` (segunda 09:00 America/Recife + manual,
  fora de PR/push) do workflow reutilizável do ultra-core fixado
  por SHA do merge, com foco principal em assincronicidade
  (bloqueios no laço, pools/filas sem teto, tasks e
  `to_thread`/`rodar`), docs x versão, marcadores, workflows e pin;
  única alteração automática é correção segura do Ruff, havendo
  diff abre/atualiza um PR `auditoria/semanal` com
  motivo/melhoria/evidência e validação redisparada, sem diff
  nenhum PR, nunca merge automático. Modelo colável idêntico
  (14 workflows).

- TITLESORT/ALBUMSORT exatos (sem lançamento): download, existente
  completado e `tags` retroativo (local e catálogo) gravam cópia
  exata do TITLE/ALBUM que fica no arquivo (local editado
  preservado vence o catálogo) em FLAC/MP3 (TSOT/TSOA)/M4A (sonm/soal)/
  Opus/Ogg, sobrescrevendo código antigo errado/duplicado (ex.:
  "Die On This Hill" não ordena mais na letra O pelo artigo
  alemão), idempotente, vazio nunca apaga e toggle de título
  remove o sort junto. ARTISTSORT/ALBUMARTISTSORT como hoje.
  Checkpoint do `tags` versionado p/ o `--incremental` não pular
  arquivo feito antes da correção.

- Adaptativo aprende com retentativa recuperada e delay não segura
  vaga (devin PR #64): 429/stall (``sem_dados``)/timeout de cada
  tentativa que falha cortam o limite AIMD na hora, mesmo quando a
  retentativa recupera; falha definitiva também. A pausa adicional
  do ``--delay`` acontece sem vaga de rede e a largada reconfirma o
  limite vigente, então corte durante a pausa vale p/ quem ainda
  não largou. Tracklist de álbum com blacklist lista o álbum
  inteiro do catálogo (devin PR #68): o plano baixa só o
  subconjunto, os créditos listam todas as faixas.

- Compatibilidade com ultra-core 0.10.8: as prioridades de letras
  permanecem sob a política do Deezer, os campos não substituídos
  ficam preservados e a limpeza da lixeira mantém limite e revalidação
  de arquivo no motor local. A origem/tipo da letra é resolvida por
  formato (LRC/TTML): tradução humana identificada só nas tags não
  é rebaixada pelo ``--force``, letra plana de outro app no MP3 não
  bloqueia a sincronizada e LRC bilíngue não eleva TTML monolíngue.
- Atualizado o piso para `ultra-core>=0.10.8,<0.11`, já publicado
  no PyPI; o roteamento/fila Deezer no `udl` está publicado no
  núcleo desde a 0.10.7.
- Música já no idioma alvo (padrão ``pt``) não ganha mais a
  tradução da Deezer, nem entra tradução em idioma diferente do
  pedido.
- Tela mais limpa: com a barra de progresso o áudio não tem linha
  viva; as demais só aparecem com demora evidente. Saiu o ramo
  ``Procurando letras``; fica a linha
  ``Letras:``. A linha viva da capa deixa uma linha em branco depois
  do painel.
- Corrigido o travamento no a-Shell depois do áudio: a limpeza da
  pasta temporária da letra ficava presa em ``os.scandir(fd)``. No
  iOS a limpeza passa a listar por caminho.
- Faixa baixada sozinha não cria mais ``Tracklist.txt``.

- Pré-busca de letra orquestrada no asyncio, como nos irmãos: a
  consulta usa direto o pool limitado ``letras`` (sem fio extra por
  faixa), com o mesmo teto e abandono; o prazo conta a partir do
  início da consulta. Provedores, prioridades e saídas não mudam.

- Removido o rótulo `Máx. no catálogo` dos painéis inicial e de
  retry; a qualidade pedida permanece visível e a qualidade real
  continua no resultado após o download.

- Pipeline rede/pós + adaptativo AIMD + diário de erros (sem
  lançamento): igual ao qobuz, ao terminar o áudio a faixa libera
  a vaga de rede (a próxima transferência já começa) e segue no
  pós (verificação/capa/tags/letra) com vaga própria limitada;
  em andamento limitado a workers+post. ``--adaptive-workers``
  vira AIMD de verdade: começa em ``ceil(sqrt(total))``, sobe com
  sucesso até o teto e corta pela metade em 429/stall/timeout,
  anunciando a mudança. Diário de erros do ultra-core (#100)
  adotado em capa Apple/download/letra com shim p/ núcleo antigo
  0.10.6 (``ULTRA_DIARIO_ERROS=off`` desliga). Testes em
  `tests/unit/test_pipeline_rede_pos_adaptativo.py`.

- Primeira linha sem silêncio (sem lançamento): o catálogo
  padrão com ARL passa pelo gateway, que não tinha vigia
  nenhum, e os caminhos async usavam o vigia síncrono (sem a
  tarefa de tick do laço) -- gateway/token/API lentos antes do
  painel eram espera muda por tempo indeterminado, diferente
  do qobuz (``vigiar_async`` em toda chamada). Agora gateway,
  API pública, link curto, limitador, cooldown da Media API e
  stream usam ``vigiar_async``; a largada já nomeia a etapa
  (``Áudio: Deezer · resolvendo stream``) sem esperar o limiar
  nem o primeiro byte; linhas permanentes com flush (stdout
  não-TTY no a-Shell). Espaçamento: um branco antes/depois do
  painel, resumo/retry/retroativos/home/ajuda sem colar no
  comando nem branco duplo. Capa: busca Apple 30 s (15 era
  pouco), espera antes do áudio 30 s com aviso único no fecho
  (demorou/chegou tardia), lote 60 s, transferência sem
  espremer em busca+reserva. Testes em
  `tests/unit/test_primeira_linha_sem_silencio.py`.

- Sonda fase 3, fatia D -- letra monolíngue sobe p/ bilíngue
  (sem lançamento): existente sincronizado sem tradução, com
  origem de provedor registrada e idioma alvo configurado, agora
  busca upgrade sem ``--force`` (download existente, pré-busca
  junto do áudio e ``lyrics`` retroativo, dry-run anunciando a
  busca) e só aceita candidata bilíngue de nível estritamente
  melhor na prioridade Deezer traduzido > externo traduzido >
  Deezer sincronizada > outros sincronizada > Google -- candidata
  monolíngue, mesmo de provedor "melhor", nunca troca a existente
  só por churn. Sem bilíngue melhor, a monolíngue fica intacta
  como ``existente preservado`` com ação ``lyrics --force``, fora
  de incompleto eterno/retry; manual sem origem e config sem
  idioma alvo não buscam; matriz parcial só sobe a saída
  monolíngue e ``dl --force`` (sync e async) restaura a bilíngue
  antiga se a rebusca entregar monolíngue. Testes em
  `tests/unit/test_sonda_fase3_fatia_d.py`.

- Sonda fase 3, fatia C -- multi_tags convertendo o existente
  (sem lançamento): completar o arquivo existente agora completa e
  converte todos os campos multi (artista, artista do álbum,
  gênero, compositor, letrista, produtor, mixagem, engenharia,
  arranjo e regente), não só o gênero -- ligado uma tag por valor,
  desligado todos separados por vírgula numa tag, nunca só o
  principal. União com o presente (extra e grafia preservados,
  dedup sem repetir por caixa), nome com vírgula do catálogo
  intacto (Tyler, The Creator não parte, nem juntado com o feat),
  conjunto igual em formato errado converte, campo presente sem
  catálogo só reformata (`;` separa, lista junta quando desligado,
  vírgula ambígua intacta), catálogo vazio nunca apaga, toggle
  `no_*_tag` remove sem reformatar e segunda passada sem diff.
  Representação velha ao lado da canônica (TEXT/TPE3 e TXXX em
  outra caixa no MP3, freeform em outra caixa no M4A) é lida na
  união e sai ao gravar -- inclusive duplicada com valor igual --,
  sem campo faltante eterno e sem apagar nota livre de COMMENT;
  gênero extra adjacente separa tudo e nome local com fragmento do
  catálogo (`Smith, John`) não parte (devin); leitura local
  do M4A enxerga o COMPOSER do átomo `©wrt`. Retroativo local
  offline converte os créditos também (Vorbis, TXXX/TEXT/TPE3 no
  MP3, freeform no M4A), split só por `;` sem catálogo. Gravar de
  catálogo (substituição do retag) sem mudança de desenho. Testes
  em `tests/unit/test_sonda_fase3_fatia_c.py` (FLAC/MP3/M4A).

- Sonda fase 3, fatia B -- renomeado por ID e variante completa
  (sem lançamento): arquivo renomeado à mão na pasta do plano
  com o `DEEZER_ID` certo não duplica mais o download (álbum,
  avulsa, playlist, multidisco CD 02 e destino salvo de retry
  inexistente, com M3U atualizado): nome esperado existente
  vence, depois a varredura por ID com cache preguiçoso (só
  quando o nome não resolve, custo no a-Shell) e só então nome
  livre; homônimo de outra faixa não esconde o renomeado,
  prévia/MP3 de fallback renomeado não satisfaz pedido
  completo/`--no-fallback`, `--force` adota o renomeado como
  alvo e repetida na playlist não reusa o mesmo arquivo. Álbum
  inteiro já entregue numa variante etiquetada (`[FLAC 24／96]`
  e afins) é adotado inteiro em qualquer qualidade (q0/q1/q2/
  q3, sem gate Hi-Res; `reutilizavel` decide `--no-fallback`):
  destinos e pasta do plano na variante, base sem etiqueta nem
  criada, capa/booklet/sentinela junto dos áudios; parcial
  mantém o fluxo atual (devin #41, não divide o álbum), várias
  variantes completas desempatam por mais áudios e depois nome
  sem misturar, variante completa vence base parcial, base
  completa mantém o fluxo atual, `--force` sobrescreve dentro
  da variante e renomear etiqueta pela qualidade real segue só
  Hi-Res. Prévia forçada só mira prévia existente (nunca apaga
  a completa renomeada/esperada, ajuste de extensão incluso),
  candidatos por ID em lista (MP3 de fallback não esconde o
  FLAC renomeado com `--no-fallback`) e ocorrência faltante de
  repetida não toma o arquivo da outra (M3U sem caminho
  repetido). Testes em `tests/unit/test_sonda_fase3_fatia_b.py`.

- Sonda fase 3, fatia A -- design restante igual ao qobuz (sem
  lançamento): terminal/vista únicos (`padrao` + `configure` uma
  vez por comando; accent/densidade/layout/quiet persistem do
  painel ao resumo, sem vazar entre comandos); índice de exibição
  do núcleo em largada/ramos/fecho/existente/erro/resumo (álbum
  `[01/03]`, multi-disco `[02.01]`, faixa avulsa `[03/12]`/`[03]`,
  playlist `[01/20]`), sem sufixo `(faixa 08 do álbum)`; painel
  depois de planejar com `Destino` = pasta do plano relativa à
  base (legada adotada inclusa), sem rótulo de teto do catálogo,
  ordem Qualidade pedida → Modo →
  Destino, rótulo único sem `FLAC (FLAC)` e sem `Espaço livre`
  (aviso de espaço baixo fora do painel; doctor mantém o valor);
  faixa avulsa sem Modo/Destino igual ao qobuz, mantendo
  Qualidade pedida (divergência imposta: entregue desconhecida
  antes de baixar); resumo com item só título, sem contadores
  extras de estado e qualidade real agrupada com contagens
  (misto sem ambiguidade, desconhecida própria, nunca o teto).
  Testes em `tests/unit/test_sonda_fase3_design.py`.

- Sonda fase 2, existente (sem lançamento): sem letra nos
  provedores, capa Apple sem prova/Deezer mantida/não encontrada
  e qualidade abaixo da pedida com fallback viram ``existente
  preservado`` com motivo/ação -- fora de incompleto eterno,
  sentinela, retry e código 1 (ausência em provedor não é
  falha). Reconhecimento: FLAC vence MP3 homônimo, ``.ogg``
  conhecido, caixa/Unicode (``.FLAC``/NFD) achados na pasta,
  ``DEEZER_ID`` lido do freeform M4A e ISRC divergente recusa
  homônimo. ``only_synced_lyrics=false`` explícito aceita letra
  sem sincronia sem buscar upgrade. Auditoria de áudio com
  cache por arquivo intacto e ffprobe só com verificação
  ligada ou duração ausente (sem subprocesso dobrado no
  a-Shell). Testes em ``tests/unit/test_sonda_fase2_existente.py``.

- Sonda completa do download no a-Shell (sem lançamento):
  existente não anuncia mais ``Baixando:`` antes de ``Pulando:``
  (largada só depois da auditoria, igual ao qobuz; sem ARL/prévia
  não há largada falsa); ``Capa salva``/booklet faltante saem
  antes das faixas também na retomada/álbum existente (fallback
  Deezer nunca rebaixa ``cover.jpg`` existente diferente). A fase
  antes do primeiro byte não fica muda: resolver stream e
  conectar anunciam progresso ``aguardando`` com motivo, a linha
  viva aparece aos 5 s (motivo conhecido/timeout já) em vez de
  30 s, e barra tqdm que falha não tenta de novo em silêncio --
  a viva de etapas assume. Renovação de sessão e JWT do pipe são
  single-flight sem segurar trava de thread durante a rede/await
  (a trava segurada congelava o laço async e os fios sync de
  letra/capa). Testes em
  ``tests/unit/test_sonda_a_shell_design_qobuz.py``.

- Download travado no a-Shell pelo `shutil.rmtree` em thread
  (sem lançamento): a limpeza da pasta temporária da letra
  (fecho da busca e limpeza tardia do fio abandonado) e a
  lixeira automática (que roda em fio no doctor) chamavam
  `shutil.rmtree`, que pode travar dentro de thread no
  a-Shell/iOS -- o fio ficava parado na chamada e o terminal
  congelava em `[01/02] Baixando: ...`. Limpeza recursiva
  agora é arquivo por arquivo em
  `deezer_dl/nucleo/arquivos.py` (`apagar_arvore`, symlink
  nunca seguido, erro parcial levanta p/ a lixeira contar a
  entrada como erro e é ignorado na limpeza de temporário);
  nenhum `rmtree` resta no programa, com teste de varredura
  em `tests/unit/test_rmtree_thread_ashell.py`.

- Arquitetura async completa, igual qobuz/tidal (sem lançamento):
  rede/download/comandos de ponta a ponta sem bloquear o laço.
  Cliente/gateway com `httpx.AsyncClient` (catálogo gateway/
  pública, conta, letra GraphQL/gw-light, capa/prévia/stream),
  transferência async com Range/retomada/retry/`Retry-After`/
  stall/limite de taxa, `baixar_faixa_async` orquestrando no
  laço (disco/tags/auditoria nos pools, descriptografia no pool
  `cpu`, MusicBrainz async) e `baixar_plano` sem mandar a faixa
  inteira para thread. Pools dedicados limitados por categoria
  em `deezer_dl/nucleo/executores.py` (escrita 8, disco 4, scan
  4, cpu 2, letras 3, rede 4 -- tetos dos irmãos/núcleo p/ o
  a-Shell; letras/rede daemon abandonáveis com reposição de
  capacidade), `rodar` preservando `contextvars`, grupo com
  `TaskGroup` no Python 3.11+ e reserva manual no 3.10, ponte
  síncrona e subprocesso async com prazo/kill do grupo/
  cancelamento em `deezer_dl/nucleo/processos.py`. Comandos fora
  do download por corrotina com fronteira dual
  (`deezer_dl/nucleo/orquestracao.py`, `asyncio.run` só na borda
  da CLI): `input`/TUI/login/assistente em fio isolado, disco/
  tags/scan nos pools, delegação da fila/update/hooks/espectro
  em subprocesso async, retroativos sequenciais por desenho com
  pool por arquivo. Hooks/webhook/ntfy/rescan, ffprobe/decode/
  espectro/integridade, biblioteca local, relatório do catálogo
  e capa (pool `rede`, prazo/abandono e orquestração fora do
  pool) async; OAuth/referência/link curto async. Caminhos
  síncronos preservados p/ compatibilidade; sobrescrita sync de
  dublê/subclasse continua mandando sobre o `*_async` herdado.
  `progress`/`openurl` do a-Shell seguem pelo `subprocess.run`
  nativo (sem exec no iOS), com variante async no pool; motor
  de letras do núcleo e orquestração da capa seguem em fio com
  prazo/abandono de propósito. Sem mudança visual; progresso,
  Atalho, JSON e quiet iguais. Testes em
  `tests/unit/test_async_rede_deezer.py`,
  `tests/unit/test_async_pools_subprocessos.py` e
  `tests/unit/test_async_orquestracao_retroativos.py`.

- `asyncio.to_thread` em tudo que bloqueia (sem lançamento): o
  laço de `baixar_plano` não executa mais disco/tags em série --
  reserva de destinos, criação/fechamento do motor de letras,
  conferência de existente na pré-busca (`DEEZER_ID`/saídas de
  letra), qualidade da tag na entrega (antes lida como argumento
  do `to_thread`, ou seja, no laço), preparação do álbum
  (cover.jpg/booklet) e pasta pela qualidade real (sonda +
  renomear/mover) rodam fora do laço, igual aos irmãos. Capa e
  letra mantêm os fios daemon com prazo/abandono (cancelar o
  `await` não mata a thread, então `to_thread` ali perderia o
  teto); callbacks de terminal seguem no laço, na ordem. Tick
  da linha viva não espera mais leitura de tag nem varredura de
  pasta. Teste por thread de cada chamada em
  `tests/unit/test_asyncio_to_thread_deezer.py`.

- Terminal travado no álbum "Heartbreaker" (sem lançamento):
  provedor de letra pendurado na faixa 1 segurava o semáforo de
  pré-busca para sempre -- a pré-busca da faixa 2 nunca largava
  e a entrega dela esperava a captura sem etapa/motivo. A vaga
  agora solta após o teto da letra (45 s/faixa) + folga curta
  de 5 s; a consulta órfã segue em fio daemon sem gravar nada
  e as faixas seguintes pré-buscam normalmente. Teto zero da
  pré-busca também marca a consulta terminada. Sem mensagem
  de espera antes de 30 s; depois, só a linha transitória.

- Terminal na organização do qobuz (sem lançamento): ``Capa
  salva`` e o booklet saem antes das faixas e nenhuma espera
  aparece na tela antes de 30 s (depois, só a linha
  transitória; pausa conhecida longa, ex. ``--delay 40``, não
  antecipa pelo total previsto). Qualidade do Tracklist
  corrigida no fecho, antes de renomear a pasta Hi-Res pela
  etiqueta real, e provisório de download cancelado é
  finalizado na retomada (arquivo do usuário sem a marca
  ``pedida`` nunca é reescrito).

- `lyrics --force` com tradução de verdade (sem lançamento): a
  letra nativa Deezer pede a tradução humana no idioma alvo
  (`Accept-Language` de `lyrics_translation_lang`, padrão pt-BR;
  antes dependia do locale da conta e `lineTranslated` vinha
  vazio), dentro do teto de 15s da fonte (JWT+GraphQL+fallback
  gw-light dividindo o orçamento com prazo absoluto de parede,
  sem comer provedores/Google dos 45s/faixa). Idioma alvo vazio
  com tradução automática
  ligada (config antiga) vale `pt` no motor -- o Google por
  último volta a entrar em vez de a nativa sem tradução entregar
  em silêncio; painel do `lyrics` mostra tradução automática
  ligada/desligada com motivo. Bilíngue intercalada de provedor
  externo sem marca só é reconhecida como humana com prova de
  idioma (dueto monolíngue não conta), pareada na estruturada
  p/ o TTML, e vence a reserva nativa sem tradução; idioma
  vazio com automática desligada não pede nem entrega tradução
  nativa. Prioridade (Eduardo, 2026-12-28): Deezer traduzido >
  provedor externo traduzido > Deezer sincronizada sem tradução
  > outros sincronizados sem tradução > Google por último;
  Deezer traduzido entrega na hora, sem consultar externo.
  `--force` sobrescreve igual/melhor e nunca rebaixa a existente,
  `--provedor lrcred` segue só esse provedor (escolha explícita
  sobrescreve mesmo a Deezer traduzida existente).

- Linha viva Apple sem congelar (sem lançamento): spinner/tempo
  da capa Apple andam mesmo com o laço do plano ocupado -- a
  viva ganhou relógio próprio fora do laço (antes dependia só
  da tarefa assíncrona do plano e ``[/] Capa: Apple · 2s de
  15s`` ficava parado no a-Shell) e o tick da etapa sai antes
  do vigia de demora. Mesmo desenho aprovado, sem spam;
  Atalho/JSON/quiet/pipe seguem sem viva. Aviso de capa
  agrega os fallbacks do lote numa linha só (motivos +
  contagem de álbuns; reserva Deezer da playlist após Apple
  tentada também avisa, abandono soma sem esconder o motivo)
  e a letra Deezer bilíngue curta do Atalho/resumo reconhece
  ``BILINGUAL``/``sincronizadas`` em qualquer grafia.

- Capa Apple com teto total e fallback (sem lançamento): a busca
  Apple vence em 15 s no total (antes cada consulta levava até
  8 s e a cascata somava minutos em ``Capa: Apple`` sem prazo
  visível), cai para a capa Deezer com motivo
  (``Capa: Deezer · Apple: sem resposta em 15s``) e a linha viva
  mostra o teto (``12s de 15s``) trocando p/ ``Capa: Deezer`` no
  fallback. Enriquecer total/UPC vence em 5 s e segue sem ele;
  transferência da capa 30 s, espera do lote 45 s (antes
  150/180 s) e áudio espera no máximo 20 s pela capa.

- Linha viva desde o início da etapa (sem lançamento, 0.1.0 não
  publicado): capa Apple/letra/áudio nomeados com
  provedor/tempo e spinner ASCII, flush, atualizando sem
  silêncio -- nunca mais ``[01/14] Baixando: Profondo`` travado
  sem etapa/motivo. Sequencial com barra em linha própria e
  viva logo abaixo (sem postfix cortado em 40 colunas);
  paralelo com viva agregada única no fim (etapa mais
  antiga/travada, pronta acima e viva embaixo). Só sai
  substituída pela próxima permanente e repõe embaixo se a
  etapa continua; ``sem resposta`` aos ~18s, timeout
  ``trocando de provedor`` (15s/fonte e 45s/faixa da letra
  preservados, Google Tradutor nomeado), sem spam permanente.
  Árvore/viva em 40 colunas descem alinhadas pela guia vertical
  sem cortar nome/etapa/provedor/tempo/qualidade (testado
  79/60/48/40/37, CJK/combinantes, nunca última coluna;
  substituição apaga todas as linhas físicas), sem repetir
  índice/título já na largada/bloco (só etapa/provedor/tempo/
  sem resposta; paralelo só `N esperas`). Rótulo com
  accent só até o ``:``, Qualidade sem ramo Capa, Atalho/JSON/
  quiet limpos, compatível com ultra-core 0.10.6 do PyPI.

- Letra: Deezer traduzido primeiro (sem lançamento; prioridade
  corrigida por Eduardo em 2026-12-28): Deezer sincronizada com
  tradução humana > provedor externo sincronizado com tradução
  humana (ex.: LrcRed) > Deezer sincronizada sem tradução >
  outros sincronizados sem tradução; Google só por último, sem
  tradução humana. Original+tradução no mesmo
  timestamp/campo LYRICS, COMMENT slot 07 com fonte/tradução,
  ISRC/UPC na identidade, só sincronizadas; `--force` sobrescreve
  com nível igual/melhor e nunca apaga/rebaixa a existente se o
  provedor não achar válida. `--provedor lrcred` é só esse
  provedor (nativa fora da cascata e do fallback, `--force`
  incluso). Rótulo idêntico ao qobuz no ramo, no fecho e no
  `lyrics` retroativo (`Agora`/`Atual`): `BILINGUAL ·
  sincronizadas · via X` com tradução (legado bilíngue incluso),
  `sincronizadas · via X` sem. Vale direto/fila/retry/delegado/
  Atalho/`lyrics`, painel de prioridade conciso.

- Capa primeiro, antes do áudio (main, sem lançamento): as capas
  do lote (uma por álbum, playlist agrupada, Apple prioridade)
  resolvem antes da largada dos workers, com a etapa Capa
  primeiro no Atalho/linha viva; prazo nomeado de 20 s -- vencido,
  o áudio começa sem esperar e o fecho avisa com a fonte real,
  com a busca seguindo até o teto de espera e a entrega nas tags.
  Letra continua em paralelo; lote só com existente (sem áudio
  novo) não paga a espera; árvore/resumo idênticos ao qobuz, sem
  ramo Capa.

- Capa por edição e letra GraphQL traduzida (main, sem
  lançamento): sem `album_id`/UPC, a identidade da arte Deezer
  separa edições homônimas (mesma arte em outro tamanho agrupa);
  playlist com 1ª faixa sem URL usa a capa da seguinte, uma busca
  só (devin PR #40). Letra do Deezer pelo GraphQL do player
  (`pipe.deezer.com`, JWT curto do ARL só em memória): sincronizada
  com `lineTranslated` humana no mesmo timestamp, provedor
  primeiro e Google só na vencedora sem humana; identidade exata
  pelo ID, ISRC/UPC seguem na cascata; fallback gw-light
  `song.getLyrics` quando o GraphQL não entrega. Sem guardar/
  expor ARL/JWT/URL assinada, sem contorno de DRM.

- Devin restantes (main, sem lançamento): `ULTRA_CORE_DEMORA=off`
  cala linha viva/vigia sem tirar a barra; total `8/²` e demais
  números Unicode não derrubam retag/entrada (`isdecimal`);
  playlist legada preserva numeração pela sentinela da pasta, sem
  heurística de total (total desatualizado corrige); contínua
  parcial com `--limit` não renumera ao repetir; M3U mantém faixa
  repetida em cada posição e completa vence prévia vizinha
  (M3U/tag-only); avulsa qualidade 2 reconhece FLAC em pasta
  etiquetada; sync sem lote preserva `#preview` da sentinela;
  scan da raiz do volume aponta sumidos; `duplicates` marca
  mantido fora de `_duplicatas`; comando sugerido cita caminho
  p/ cmd.exe no Windows e POSIX fora dele. Pedido FLAC ao CDN
  igual ao player web oficial: `Range: bytes=0-` inicial (retomada
  validada por `Content-Range`), mesmo User-Agent do gateway,
  `Accept: */*` e `Accept-Encoding: identity`, sem cookie/
  credencial na URL assinada; qualidade segue formato FULL
  `BF_CBC_STRIPE` FLAC com fallback registrado e qualidade real
  sondada do conteúdo.

- `lyrics` sem linha prévia (main, sem lançamento): sai a lista
  `[01/17] nome — existente/sem-sincronia` sem cor que repetia o
  bloco; painel (com Sincronia e Tradução automática), legenda das
  cores específica, contagem, bloco de cada faixa ao concluir na
  ordem da leva e resumo iguais ao qobuz, só rótulos em accent.
  TTML manual sincronizado com aspas simples (`begin='...'`) não é
  mais tratado como sem sincronia nem sobrescrito sem `--force`
  (devin PR #38); nativa sem sincronia já obtida pela cascata entra
  no fallback pelo cache do motor mesmo com o prazo vencido, sem
  nova rede, quando `only_synced_lyrics=false` (devin PR #33).

- Login viável no iOS/a-Shell e capa uma vez por álbum (main, sem
  lançamento): `dzdl login` no a-Shell abre
  `https://www.deezer.com/login` via `openurl` (sem localhost),
  instruções curtas e ARL colado só oculto, validado antes de
  gravar `0600`; `--browser`/`--from-browser`/`--web` são desktop
  (Playwright/cookie/página local com F12 não existem no iPhone) e
  recusam no iOS com a alternativa viável, sem prometer o
  impossível (ajuda, assistente, auth e doctor por plataforma).
  Capa: playlist agrupa por álbum mesmo sem `album_id` (UPC ou
  artista+álbum), faixa avulsa busca só a dela, retroativos
  tags/capas com single-flight por álbum em paralelo; Apple
  prioridade e Deezer fallback único, com buscas contadas em teste.

- Linhas concisas, ajuda completa e `lyrics` igual ao qobuz (main,
  sem lançamento; 0.1.0 segue não publicado): demora vira
  `Aguardando: MusicBrainz · 17s`, Estado/Letras/Qualidade/capa sem
  repetir título/provedor/detalhe do COMMENT (`Estado: completo ·
  capa Apple · letra LrcRed sincronizada`, `Letras: sem
  sincronizada`); toda flag do parser aparece na home/`--help` com
  descrição curta (teste inventário parser × ajuda, larguras
  79/60/48/40/37); `lyrics` com flags/painel/bloco/resumo do qobuz
  (`--lyrics-format`/`--lyrics-location`/`--lyrics-auto-translation`/
  `--concurrency`/`--watch`/`--no-undo`/`--undo-list`/`--undo-force`,
  aliases em português mantidos), índice `[03/16]` da leva,
  artista-título com explícito, sem caminho nem `[+]`. Letra
  existente sem sincronia (plana/metadata/manual) sobe p/
  sincronizada válida no mesmo campo/config (download incompleto,
  `lyrics`, `--force`), COMMENT troca provedor/sincronia sem
  duplicar; sem sincronizada, existente fica intacta e sincronizada
  boa nunca rebaixa. `only_synced_lyrics=false` explícito segue
  respeitado. Tradução humana de provedor primeiro, Google só por
  último na vencedora sincronizada sem bilíngue (nunca com humana
  nem sem sincronia); ISRC da faixa + UPC do álbum vão ao motor p/
  rejeitar outra faixa/edição.

- Limpeza automática da lixeira do iOS/a-Shell (main, sem
  lançamento), igual ultra-core/qobuz/tidal: só no iOS, candidatos
  fechados `~/Documents/.Trash` + `~/.Trash` validados sem symlink,
  `trash_auto_clean=true`, retenção 7 dias, teto 1024 MB, graça de
  1h, throttle de 24h com bypass de espaço livre baixo/força e
  `ULTRA_TRASH_AUTO_CLEAN=0/1`. Gatilhos em dl/fila baixar/fila
  retry/retry/delegado, item `Lixeira` + objeto `trash` no doctor
  (`--fix` força o throttle, `--dry-run` nunca apaga) e no
  cleanup (simulação reporta, `--apagar` força, `--force` sozinho
  nunca apaga); quiet/JSON/Atalho sem linha solta.

- Sequencial/linha viva aprovados (main, sem lançamento): barra
  sequencial desde a largada, antes do primeiro byte, com a etapa
  demorada no postfix (`Letra Musixmatch 6s de 15s`, somando com
  retry/sem-dados); paralelo com a mesma etapa numa linha viva
  transitória única do lote, só em demora real (>= 5s), timeout de
  fonte nomeado (`Musixmatch tempo esgotado (15s)`) e sumindo ao
  terminar -- sem linha permanente repetida, árvore final idêntica
  ao qobuz e Atalho/JSON/quiet sem linha solta. Provedor é nomeado
  pelo motor local, inclusive com o ultra-core 0.10.6 publicado.

- Design de download idêntico ao qobuz-dl-ultra (main, sem
  lançamento; 0.1.0 segue não publicado): painel inicial no header
  do núcleo em toda rota (direto/fila/busca/artista/retry), largada
  `[01/03] Baixando: Título` em accent, sem nota de reuso da capa;
  sequencial com barra tqdm e ramos ao vivo dentro da árvore
  (`Áudio transferido`, `Procurando letras`, `Letras`, `Qualidade`,
  um só `└─ Concluído: Título`); paralelo com bloco atômico na ordem
  de conclusão (Arquivo com métricas reais/Origem/Letras/Qualidade,
  sem ramo Capa, sem linha agregada nem `Buscando letra` fora da
  árvore, rótulos caindo na tela estreita); existente
  `Pulando: arquivo (Já existe · qualidade)`, falha `Não concluída`,
  resumo `RESUMO DO ÁLBUM/DA PLAYLIST/DA FAIXA` do núcleo sem `[+]`
  e qualidade mista agrupada pela real. Demora/fallback seguem
  transitórios com flush (vigia), somem depois e nunca viram linha
  permanente repetida; Atalho continua texto puro com etapas e
  resumo total próprios, sem vazar terminal.

- Ordem/prioridade de provedores de letra igual qobuz/tidal:
  Deezer (fonte da casa, gateway com ARL) primeiro no slot do
  Qobuz/Tidal, depois LrcRed, BetterLyrics, BiniLyrics,
  Musixmatch, Unison, LyricsPlus, SimpMusic, LRCLIB, KuGou e
  Megalobiz; tradução humana vence, automática só na vencedora
  dentro do prazo total, `only_synced` padrão e motor único do
  lote com cache da nativa. (main, sem lançamento)

- Config honrada: `retries` (tentativas da transferência; capa/binário
  até 3), `requests_per_minute` (teto da API além de 50/5 s) e
  `artists_with_comma` (nomes protegidos separados por `;`) deixam de
  ser config morta. Templates padrão iguais ao núcleo
  (`{release_type}/...`, `{track_number}. {track_title_base} {explicit}`,
  `Playlist/{playlist_name}`); biblioteca no layout antigo continua
  reconhecida sem duplicar. `organize` preserva `Playlist/` por
  padrão (`--include-playlists` inclui). (main, sem lançamento)

- Biblioteca/catálogo igual qobuz (sem publicar): `library missing`
  (pendências de sentinela + sumidos do catálogo), `history`
  (sincronizações registradas de sync-db/reconcile/download),
  `review` (auditoria só leitura, `--report` HTML/CSV sem
  sobrescrever, `--duplicates`) e `reconcile` (disco/sentinelas x
  catálogo, `--fix` grava idempotente; aliases `status`/`list`);
  checklist de artistas exportável/sincronizável
  (`artists --checklist`/`--sincronizar-checklist`); download grava
  `.report.json`/`report.html` na pasta e `collection_index.jsonl`
  na raiz (formato do núcleo; `no_database` desliga só o índice).

- Pipeline único documentado (plano -> capa+letra paralelas ao
  áudio -> download -> entrega -> tags/COMMENT -> organizar ->
  resumo/Atalho), mesmo em direto/fila/retry/delegado.
- Letra em pipeline igual qobuz/tidal (sem publicar): cascata de
  provedores em pré-busca junto do download do áudio (sequencial e
  paralelo), motor de letras único por lote (cache/token entre
  faixas), entrega sobreposta aos downloads seguintes sem serializar
  o lote, prazo total da faixa via `total_budget` quando o núcleo
  instalado aceita (reserva sincronizada entregue no vencimento;
  com ultra-core 0.10.6 do PyPI vale o teto externo, sem depender de
  API nova), provedor atual em linha transitória na demora e ramo
  Arquivo da árvore com tamanho/tempo/velocidade reais.

- Retroativos/biblioteca + inspect igual qobuz (sem publicar):
  `--force` sozinho nunca apaga/move/grava (só `--apagar`/`--mover`/
  `--gravar`); catálogo local mescla sem truncar em `--limit`/
  subpasta, grava atômico e corrompido só recria com `--force` +
  backup; cleanup `--limit` é orçamento único; letra TTML/`.LRC`
  maiúsculo conta e vazia não; artistas/álbuns/gêneros agrupam por
  caixa; symlink de pasta é seguido e arquivadas
  (`_duplicatas`/`_removidas`) fora da biblioteca viva; duplicatas
  mantêm a cópia de maior qualidade, relacionados acompanham e
  undo bloqueado sai 1; organize `--force` manda destino ocupado
  p/ quarentena restaurável (ocupante que sai no lote libera sem
  quarentena), diário write-ahead e undo só do último lote/parcial;
  undo de tags/lyrics é bruto/fiel (nota do usuário, USLT, UFID,
  freeform binário, sidecar cp1252/CRLF), parcial retenta só o
  resto e queda dura recupera o pendente; tags erro de catálogo
  entra em JSON/exit, `--limit` mostra tocados/fora do lote,
  MusicBrainz é etapa com checkpoint próprio (offline/covers-only
  explícitos viram erro de uso), `embed_art=false` respeitado e
  COMMENT nasce no retag; lyrics `--limit` avança depois de
  resume/incremental, sem-letra não bloqueia, `--refazer-pausas`
  só mantém mudança de pausa, flags liga/desliga de
  only-synced/tradução e provedor inválido é erro de uso; watch
  retenta com backoff, isola exceção, `--json`/`--limit`/`--undo`
  reais e índice geral. Inspect no nível do qobuz: sem caminho ou
  com pasta abre navegador `prompt_toolkit` (pasta inicial por
  dispositivo, symlink/extensões), arquivo detalhado por padrão
  (técnico, tags agrupadas/outras, COMMENT, links inteiros, capas
  com tipo/dimensões, letras com sincronia/prévia, diagnóstico com
  dicas), espectro/autenticidade na taxa nativa sem numpy
  (corte/Nyquist/banda/veredito + gráfico HTML ao lado),
  `--completo` decode inteiro + volume/pico, `--auditar` faltas +
  qualidade da pasta/COMMENT contra o áudio real, `--comparar`
  por caminho relativo ou simulação do catálogo sem segundo lado,
  `--abrir deezer|album|artista|apple|apple-album` (JSON puro).

- Auditoria total, fatias download/comandos/docs (sem publicar):
  barra sequencial dona exclusiva do stderr com `sem dados há Xs`
  ao vivo, restart do zero sem congelar, quiet/pipe/JSON sem barra
  nem linhas humanas no JSONL, tick de demora até o fim do estágio
  de letra, capa abandonada sem segurar a saída, existente manual
  preservado sem loop de fila/retry, letra gravada não vira
  "Sem letra" se as tags falharem e delay sem rajada. Comandos: `adicionar --dry-run` não grava,
  sync sem terminal exige confirmação, doctor dry-run não baixa,
  códigos de saída sem máscara, busca enfileira com flags, perfil
  novo limpo, login explícito sem prompt, `--quiet` de verdade,
  padrões sem/com arquivo iguais (tradução ligada), ajuda com
  globais, conflitos nomeados, `salvar()` preservando comentários/
  chaves/segredos manuais, fila sem segredo guardado, update de
  clone/editável, completion dos 4 shells. Docs/CI/pacote: README
  sem badge de PyPI inexistente, instalação a-Shell sem
  `--no-deps`, `config.example.ini` completo, extras compilados
  fora do iOS, cobertura só na perna 3.12, smoke de pacote/Docker
  e Dependabot esperando Codecov/review.

- Sequencial com barra e paralelo sem silêncio na letra (sem
  publicar): download sequencial (1 worker) ganha a barra tqdm do
  qobuz (`⬇️`, percentual, bytes, tempo decorrido/restante, postfix
  de stall/retry e `sem dados há Xs`, fechando sem deixar linha),
  No paralelo, quem espera o fio da letra ticka o vigia de demora
  em fatias e o laço do plano ticka durante download/capa: a linha
  viva aparece aos 5s, atualiza e some no fim -- terminal nunca
  fica mudo na busca da letra até o teto de 45s, e o resultado
  entra no bloco atômico da faixa (sequencial: ramo `Letras` ao
  vivo na árvore).

- Demora do download em linha viva transitória única (sem
  publicar): álbum paralelo não despeja "Aguardando" repetido a
  cada atualização nem tem linha agregada própria (igual ao
  qobuz); "Aguardando" fica só para demora real
  (stall/retry/letra/capa), numa linha só sobrescrita no lugar,
  com flush, que some depois e nunca cola em linha permanente.

- Letras só sincronizadas por padrão (sem publicar; segue 0.1.0,
  quem usa editável precisa atualizar a pasta):
  `only_synced_lyrics = true` é o padrão em Settings/tabela de
  config/exemplo/assistente/doctor, igual aos irmãos e ao núcleo.
  Cascata de provedores e letra nativa do Deezer sem sincronia (e
  TTML sem tempos) são descartadas mesmo em saída ausente — download
  direto/fila/retry/delegado/Atalho, `lyrics` retroativo, existente
  incompleto e `--force` —, sem apagar nem rebaixar letra existente
  e sem resumo/Atalho/COMMENT fingirem sucesso ou provedor
  sincronizado. `only_synced_lyrics = false` explícito no
  `config.ini` continua respeitado (aceita sem sincronia) e
  `config completar` só acrescenta a chave faltante com `true`,
  nunca sobrescreve o `false` existente. `--only-synced-lyrics`
  continua ligando na sessão. Compatível com o ultra-core antigo
  (pin/editável sem a chave comum/`OpcoesLetra` novo) e com o novo
  (sem duplicar chave local/comum). Junto, correção do índice
  `08/01` na busca de letra: numeração exibida é posição/total do
  lote/fila (`[01/01]` em link único/fila de 1 item), faixa do
  álbum separada (`faixa 08 do álbum`), nunca atual maior que
  total, em terminal, resumo, coleções e Atalho; busca de letra
  com teto total por faixa (cascata + nativa), etapa
  etapa de letra visível na árvore, aviso de demora transitório
  com motivo e timeout sem gravar tardio nem travar o download.
  Idioma da letra é o entregue: detecção do texto (núcleo) vence
  metadado do provedor/nativo — português não é rotulado EN no
  COMMENT/resumo/USLT, bilíngue aparece `EN+PT` e desconhecido
  não vira EN (some do rótulo, USLT `xxx`). TTML em português sai
  `xml:lang="pt-BR"` na raiz (sidecar e campo; tradução bilíngue
  preservada, desconhecido omite o atributo) e candidata com
  duração divergente da faixa (último verso além do fim + folga)
  é descartada sem publicar, na cascata e na nativa.

- Telas básicas/design igual qobuz/tidal em todos os modos:
  comandos e rótulos antes de `:` em `accent_color`, explicações
  na cor padrão, respiro entre painéis/etapas/blocos e quebra
  alinhada na tela estreita — inclusive avisos de demora (com o
  accent do usuário), fallback, erro, prompt e resumo. Erro de
  uso em pt-BR com comandos quebrados; home respeita `COLUMNS`
  (DZDL no estreito). JSON/completion/Atalho seguem texto puro.

- Pasta `skills/` do projeto (sem mudança de comportamento nem de
  versão): skill curta do deezer-dl-ultra com arquitetura/comandos e
  ponte para a skill compartilhada dos programas ultra no ultra-core,
  para acelerar atualizações sem duplicar as regras comuns. README e
  SKILL apontam para ela; segue sem lançamento.

- Sync/import/busca no desenho dos irmãos (sem publicar): `search`
  sem termo abre menu tipo/favoritos (com submenu) e cartão com
  `[01/02] Música - Artista [E]`; `lucky -n N` baixa os N primeiros
  (teto 100, falha não aborta); `sync-playlist`/`sync-favorites`
  com diff nominal `[03/16]`, confirmação (`-y/--force/--every`
  sem prompt), `--dry-run`, órfãs com `DEEZER_ID` p/ `_removidas/`
  com sidecars só após download ok, sem ID nunca removida
  (reconhecida por ISRC/título+artista) e repetição idempotente;
  `import-playlist` TXT/CSV/JSON com matching ID/ISRC exato e
  fuzzy 75/60, menu, `--name` nomeando a pasta, `--auto/--force/
  --dry-run`; `export-playlist` Ultra Playlist v1 com
  `--force` idempotente, `--dry-run` e `--json` puro. `--atalho`
  em search/lucky/sync/import sem painel/lista/prompt, resumo
  total com nome. Sem rota verificada p/ criar playlist na conta
  Deezer: import baixa p/ pasta local.
  Review devin PR #21: pasta homônima de outra coleção recusada,
  legada sem dono e lista truncada preservam órfãs, prévia não
  dispensa download completo, reconhecida entra no M3U, matching
  preserva alfabetos não latinos, `search --atalho --listar` só lê,
  import respeita data/gravadora/`albums_only`, export ignora
  `_removidas/`.

- Existente incompleto é auditado e completado com certeza, sem
  rebaixar áudio íntegro: integridade por tamanho/duração/codec/
  bits/taxa (ffprobe e decode `ffmpeg -xerror` quando disponível,
  degradando honesto sem eles), capa Deezer sobe p/ Apple HQ
  provada (Deezer só última opção, motivo conciso do fallback),
  letra de provedor sem sincronia sobe p/ sincronizada (nunca
  regride, nem com `--force`), tags faltantes (gênero/data/...)
  completam sem trocar valor presente nem apagar com vazio e
  COMMENT duplicado deduplica os slots canônicos mantendo as
  notas da categoria 08. Truncado/prévia de 30s fingindo completo
  ou corrompido rebaixa e só substitui após download íntegro
  (original mantido se falhar); incerto vira incompleto com
  motivo e ação. Resumo por item `[03/16] Música - Artista [E]`
  com estado existente completo/completado/incompleto, o que
  faltava/foi completado/restante, sem caminho nem `[+]`; Atalho
  resume completados/incompletos com nome e motivo, sem falso
  sucesso. `--force` em `dl`/`tags`/`lyrics` completa/sobrescreve
  pela config atual, sem prompt e ignorando resume/incremental
  (`tags --offline --force` fica no retag local + COMMENT
  deduplicado).

- Biblioteca/retroativos (fatia C): `library` com
  sem-capa/sem-id/sem-isrc/formatos/generos/anos e resumo completo;
  `inspect --auditar/--comparar/--abrir/--espectro/--sem-espectro`;
  `tags`/`lyrics --undo` por diário (organize já tinha) e `--force`
  em todos os modos locais aplicáveis (config atual, sem prompt,
  vence resume/incremental, dry-run continua prévia, JSON puro);
  índices `[03/16]` na posição real do total verificado, erros
  antes do resumo, flags/JSON antes ignorados agora valem
  (lyrics/duplicates/scan/organize/sync-db). `completion` gerado
  do parser (aliases/subcomandos/flags); `config
  backup/exportar/importar/validar`, completar com prévia/JSON e
  reset/importar com `-y/--force` sem travar sem terminal; `hooks
  --exemplos/--json`; `update -y/--force/--dry-run` conforme a
  origem (pip x editável/clone); `doctor --json` sai 1 com falha e
  mostra origem editável/clone; perfis por
  `DEEZER_DL_PERFIL` com validação completa e `--json`.

- Atalho igual qobuz/tidal: buffer ordenado por item na ordem total
  do plano (paralelo baixa, exibição mostra Download/Capa/Letra/
  provedor + sincronia real/Tags/Pronta ✓ de um item antes do
  próximo, 1 s/tela, nome cortado com `…` e etapa inteira em até
  32 caracteres), heartbeat só no banner, anel monotônico que só
  fecha em 100% depois da última tela, resumo total em texto puro
  com `Artista — Título` também no sucesso e erro antes do plano
  como falha nomeada (nunca `0 de 0`). Fila/portas: `adicionar`
  aceita `@arquivo`, flags de download guardadas no item e
  `--atalho`, confirma com nome completo ou `Sem o nome: motivo`;
  `fila baixar`/`retry` (e `dl @fila`) consomem a ordem global
  delegando qobuz/tidal ao programa dono; porta leve
  `python3 -m deezer_dl.fila` com nome/adicionar/listar/baixar/
  retry/repetir/remover/limpar; `config reset --force` sobrescreve
  a config pelos padrões sem prompt, idempotente.

- Download não trava mais mudo em "Baixando": transferência
  controlada do stream/prévia/capa com timeout por fase (conectar
  10s, sem dados 20s), detecção de servidor pingando, retry limitado
  com backoff/jitter respeitando `Retry-After` (429/5xx/rede/corpo
  interrompido), retomada por `Range` validada dentro da chamada,
  URL assinada expirada resolvida de novo, tamanho entregue
  conferido (parcial nunca é sucesso nem vira arquivo), progresso
  real (bytes/velocidade/ETA/tentativa) na linha viva, no
  `--progress-json` e em marcos no Atalho, e Ctrl+C cancelando
  entre blocos sem parcial no destino. Media API transitória repete
  o mesmo formato antes de degradar a qualidade.

- `tags` retroativo igual irmãos: além da normalização local,
  busca no catálogo por DEEZER_ID (agrupado por álbum) e grava
  gênero/data/gravadora/UPC/ISRC reais respeitando multi_tags e
  toggles (`--offline` fica só local); painel mostra examinados,
  alterados, sem alteração, fonte e diff por arquivo/grupo
  (incl. COMMENT ordem canônica), sem caminho absoluto gigante.
  Todos os modos retroativos (library/stats/scan/duplicates/
  cleanup/organize/lyrics/sync-db/retry/inspect) mostram caminho
  curto/relativo no painel e nas listas; JSON segue completo.

- Painel inicial com conteúdo igual qobuz/tidal (título, artista,
  tipo, ano, gravadora, gênero, faixas, duração; faixa/playlist/
  artista idem), buscando antes e reaproveitando no download.
  Letra com orçamento por fonte e teto total de 45s por faixa,
  com fallback nativo no vencimento, sem travar o lote. No
  terminal, aviso de demora só como linha viva com flush em
  demora real, sumindo ao terminar, sem permanente repetida.
  Ano ausente não vira `()` na pasta/resumo (deriva da data
  quando presente), igual no `organize`. Álbum/faixa/playlist do
  gateway sem gênero/data/ano/gravadora/UPC completam na API
  pública (1 requisição por álbum, sem apagar valor existente),
  p/ tags, pasta, painel e tracklist sem Unknown Genre/Date.
  Letra tardia grava isolada e não sobrescreve o fallback; pasta
  antiga com `()` segue reconhecida; sync periódica relê a
  playlist; capa Apple usa total do álbum, não o da playlist.
  `inspect` sem caminho abre navegador prompt_toolkit de
  pastas/arquivos igual qobuz, com caminho curto e só nomes
  (sem lista de caminho absoluto gigante).

- Catálogo substituível: com ARL, gateway primeiro e API pública
  como fallback (`catalog_provider`); sem login, pública. Busca,
  faixa, álbum, artista, playlist e favoritos pelo gateway;
  chart/prévia seguem na pública. Doctor mostra a fonte real.

- Paridade (fatia 3): home pelo `render_home` do núcleo (logo
  DEEZER-DL/ULTRA em 62+, DZDL em 40, versão em cinza, sessão,
  probe de update do PyPI) e `--help` em painéis agrupados do
  parser real; config que era morta agora vale
  (`smart_discography`, `embedded_art_size`/`saved_art_size`,
  `progress_bar`/`progress_json`, `no_credits` com Tracklist.txt
  de créditos, `musicbrainz` com IDs conferidos); flags dos
  irmãos (`--embed-art`, tamanhos de capa, `--only-synced-lyrics`,
  `--ffmpeg-location`, `--fallback-folder-format`, `--abrir-pasta`,
  `--notificar`, `--no-embed-lyrics`, `--no-progress`,
  `--since`/`--before`, `--filter-label`, `--smart-discography`,
  `--eps`, `--purge`); discografia sem teto fixo de 100
  (`default_limit` paginado) com filtros avisados; aliases
  `add`/`artist-review`/`profile`; `artists --modo sorteio` e
  favoritos da conta, `duplicates --mover/--desfazer`, `stats`
  com formatos. Fila única: campo `resultado` da `Adicao` do
  núcleo (era `estado`, quebrava com o ultra-core que já delega
  deezer).

- Capa Apple HQ volta a encontrar em faixa avulsa/playlist parcial:
  a prova de identidade recebia o tamanho do grupo baixado como
  total do álbum (`Deezer 1, Apple 13`) e vetava todo candidato,
  sobrando a capa do Deezer sem motivo. Agora usa o total real
  (`nb_tracks`), enriquece total/UPC que faltam pela API pública
  uma vez por álbum (sem apagar valor existente), passa
  `release_kind` single x álbum, edição estrita e fallback de
  países como o qobuz, lista de faixas só com o álbum inteiro e
  exibe o motivo quando a Apple perde
  (`Deezer (Apple: ...)`). Textos de fallback concisos
  como o qobuz: aviso de qualidade, motivo da capa e rótulos
  do painel curtos, sem perder a verdade (causa não provada
  continua dita).

- Correções do review devin do PR #8: tipo de destino explícito
  (álbum/playlist/retry) na etiqueta de qualidade real da pasta --
  álbum inteiro com `--quality 3` ganha `[FLAC 24／192]`, playlist e
  retry ficam na pasta da sentinela e repetir o download reconhece
  a entrega etiquetada pelo `DEEZER_ID` sem deixar cópia extra;
  retag incremental calcula grupo/gênero/numeração no catálogo
  completo (nunca `1/1` na faixa alterada); `cover_priority`
  inválido é recusado antes de gravar e `config set` corrige
  arquivo já inválido; checkpoint por arquivo e por etapa
  (tags x ReplayGain) no `--resume/--incremental`, com ReplayGain
  pendente (sem FFmpeg) ou com erro fora do progresso; progresso
  de letras amarrado a formato/local e demais requisitos, saída
  externa ausente volta para a fila e `--force` ignora o
  checkpoint; logs padrão sem HTTP de terceiros em INFO e com
  URL/segredo redigidos (URL assinada e token de webhook fora do
  stderr). Segunda rodada do mesmo review: download completo não
  reaproveita prévia de 30s (pasta `[MP3 prévia]` fora da busca e
  prévia identificada no COMMENT recusada) nem MP3 de fallback com
  `--no-fallback`; destino pendente de álbum parcial remapeia para
  a pasta etiquetada, então o `retry` na qualidade padrão grava a
  faixa recuperada dentro do álbum; faixa avulsa não desmembra
  álbum misto etiquetado (reutiliza no lugar e a que falta entra na
  pasta dele); `--tag-only` encontra o álbum na pasta etiquetada
  pelo `DEEZER_ID`, em somente leitura; e a chave do progresso de
  retag inclui as opções efetivas (`multi`, numeração contínua,
  toggles `omitir`), então `--incremental --no-replaygain-tag`
  remove o ReplayGain já calculado em vez de pular as faixas.

- Qualidade 3 com erro certo e sem falso sucesso: recusa da Media
  API é classificada pelo que a resposta diz (entitlement/plano,
  formato indisponível, DRM/proteção, região/direitos, sessão/
  token; código desconhecido = causa não classificada, HTTP 403 =
  ambíguo), com tentativas `FLAC -> MP3_320 -> MP3_128` listadas
  no erro final e motivo registrado no aviso de fallback; FLAC até
  CD avisa sem Hi-Res provado sem inventar causa, qualidade não
  sondada avisa "não provada", faixa substituta do Deezer avisa
  mesmo em Hi-Res, assinatura divergente do formato liberado não
  grava nada e o canário separa `ok` do diagnóstico de
  `sucesso_hires`.

- Terminal na organização do qobuz: respiro entre painel, etapa de
  capa, largadas (`Baixando:`), árvore de downloads (bloco atômico
  por faixa com Arquivo/Letras/Capa/Qualidade, sequencial e
  paralelo, estreito sem vazar da largura) e resumo; destino de
  container iOS encurtado (`~/Documents/...`) quebrando dentro do
  painel; capa/letra com provedor e sincronização na árvore e no
  resumo; qualidade real Hi-Res com aviso de fallback quando o
  entregue ficou em 16bit. Prioridade da capa configurável
  (`cover_priority`/`--cover-priority`, padrão `apple,deezer`:
  Deezer só como última opção se a Apple não encontrar; vale
  também no retroativo `--covers-only`).

- Paridade fatia 1 com qobuz/tidal: ReplayGain calculado local
  (`tags --calcular-replaygain [--replaygain-tolerante]`, FFmpeg/EBU
  R128 via ultra-core, só GAIN/PEAK ausentes/zerados), toggles
  `--no-*-tag` (não grava e remove a existente), `--verify-download`
  (decode com FFmpeg; sem FFmpeg mantém com aviso), blacklist
  (`-b/--blacklist`, padrão `blacklist.txt`), `--ui/--layout/
  --log-level` antes ou depois do comando, automação completa
  (`--on-complete/--on-error` por lançamento, `--on-finish` uma vez
  na sessão, `--webhook`, `--ntfy`, `--rescan`
  navidrome/subsonic/plex/jellyfin; segredos por ambiente/config à
  mão, nunca exibidos) e `--resume/--incremental` nos retroativos
  `tags`/`lyrics`. Flags `--on-*` que eram aceitas e ignoradas
  agora valem por cima do config.ini.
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
- Hi-Res 24/192 como teto configurável (`quality = 3` /
  `--quality 3`): pede o mesmo formato conhecido `FLAC` da API,
  sem inventar formato/campo; entitlement `can_stream_hires`
  tri-state (não confirmado nunca vira falso), canário do
  `doctor --canario-qualidade` com veredito do arquivo sondado
  acima ou não de 16-bit/44,1 kHz, headers só sanitizados por
  allowlist, DRM detectado relatado/parado sem contorno, pasta do
  álbum com a qualidade real (`[FLAC 24／192]`, misto idem) e
  fallback avisado. Descriptografia/ARL/gateway intocados.
  Sem publicar.
- Fatia 3 da paridade (CI/docs, sem publicar): workflows novos
  `tests-python-novo.yml` (3.15t normal + 3.16-dev experimental, só
  semanal/manual), `arm64-semanal.yml` (ubuntu-24.04-arm, semanal/
  manual), `docker.yml` (build da imagem sem publicar), `build.yml`
  (wheel + sdist) e `dependabot-auto-merge.yml` (só minor/patch e só
  após todos os portões verdes); `qualidade.yml` sem schedule
  semanal; macOS continua só semanal/manual no cross-platform;
  Ruff unificado num arquivo só com hooks locais em
  `.pre-commit-config.yaml` (rev/piso `ruff>=0.17.8` alinhados);
  modelos de todos os 13 workflows em `docs/ci-colavel/` byte a byte
  com teste de contrato; páginas da wiki-fonte (`docs/wiki/`)
  expandidas. Workflows novos ainda não colados/rodados no GitHub.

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
