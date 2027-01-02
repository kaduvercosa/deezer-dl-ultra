---
name: deezer-dl-ultra
description: Guia de atualização do deezer-dl-ultra (CLI em Python sobre o ultra-core para catálogo, conta ARL/OAuth, download completo e prévia oficial do Deezer, com tags, capa Apple e letras). Leia antes de alterar deezer_dl/, catálogo gateway ou API pública, login, qualidade ou entitlement, capa, letras, fila, Atalho, inspect, tags, testes, CI ou README deste repositório.
---

# deezer-dl-ultra - guia de atualização

Camada curta; a memória oficial é o [SKILL.md da raiz](../../SKILL.md) e
as regras comuns estão em
[ultra-compartilhado](https://github.com/kaduvercosa/ultra-core/blob/master/skills/ultra-compartilhado/SKILL.md).
Mapa de módulos e comandos em
[arquitetura e comandos](references/arquitetura-e-comandos.md).
Comandos do usuário em [docs/COMANDOS.md](../../docs/COMANDOS.md), login em
[docs/LOGIN.md](../../docs/LOGIN.md) e integração em
[docs/INTEGRACAO_ULTRA_CORE.md](../../docs/INTEGRACAO_ULTRA_CORE.md).

## O que é

Pacote `deezer-dl-ultra` (import `deezer_dl`), comandos `dzdl` e
`deezer-dl` (também `python -m deezer_dl`), sobre
`ultra-core>=0.10.8,<0.11`, Python puro 3.10-3.15, branch padrão `main`
(os irmãos usam `master`: confira antes de abrir PR ou linkar). Mesmo
nível e organização do qobuz/tidal: painéis com `accent_color`, assistente
em 6 etapas, terminal igual ao qobuz, letras nos arquivos. Ainda sem
publicação: versão do código 0.1.0 na última sincronização, lançamento é
decisão do dono e nada se anuncia como lançado antes disso. A integração
com o `udl` (fila/Atalho/nome/retry reconhecendo Deezer) está no
ultra-core 0.10.8 publicado; confira ao vivo o que o núcleo instalado
conhece.

## Específico do Deezer (não generalizar para os irmãos)

- **Mecanismo do dono intocado**: ARL, gateway, login pelo navegador e
  descriptografia são código do Eduardo na `main`; paridade e rebase
  preservam sem tocar nem "melhorar" esse mecanismo sem pedido explícito
  dele (formatação mecânica do Ruff é a única exceção, sem mudar lógica).
  Com ARL, download completo conforme o plano; sem ARL, prévia oficial de
  30 s com `--preview`; sem os dois, erro claro por faixa, sentinela e
  `retry` coerentes, dry-run sem gravar nada.
- **Catálogo substituível** (`catalog_provider=gateway,publica`): com ARL,
  gateway primeiro para busca, faixa, álbum, artista, playlist e
  favoritos, API pública só como fallback avisado; sem login, pública.
  Chart e prévia seguem na pública, sem rota provada no gateway. A API
  pública pode parar em 2027 (aviso no doctor): não construir caminho novo
  só sobre ela, e não inventar método de gateway não provado.
- **Qualidade e entitlement tri-state**: tier pedido 0/1/2/3 nunca é
  promessa; padrão 3 (valor salvo no config preservado,
  `--quality 2` força FLAC CD), teto Hi-Res até 24/192 pedindo `FLAC_24` primeiro
  (provado na conta Premium BR em 2026-12-30; token fresco
  principal/substituta, formato por fora, resposta rebaixada
  recusada, `FILESIZE_FLAC_24` só dica). HQ/lossless/Hi-Res
  (`can_stream_hires`) só se afirma
  quando a resposta prova; ausente, OAuth ou sessão antiga é "não
  confirmado", nunca padrão baixo. Veredito, pasta e tags só pelo arquivo
  sondado; erro da qualidade maior aparece classificado, sem falso sucesso
  nem fallback silencioso; fallback de qualidade avisa. Canário com
  credenciais reais é do dono no a-Shell
  (`dzdl doctor --canario-qualidade "LINK"`), fora do CI.
- **Lixeira do iOS**: limpeza automática só no iOS/a-Shell
  (`~/Documents/.Trash`+`~/.Trash` validados sem symlink, retenção
  7d, teto 1024MB, graça 1h, throttle 24h, env
  `ULTRA_TRASH_AUTO_CLEAN`); dl/fila/retry/doctor/cleanup, dry-run
  nunca apaga, superfícies silenciosas sem linha solta.
  Limpeza recursiva sem `shutil.rmtree` (em thread trava no
  a-Shell): `deezer_dl/nucleo/arquivos.py` apaga arquivo por
  arquivo, symlink nunca seguido -- vale p/ lixeira e p/ a
  pasta temporária da letra.
- **DRM**: detectado, para com motivo claro, sem contorno e sem derrubar o
  restante legítimo do lote. Headers de diagnóstico só por allowlist
  sanitizada, sem URL assinada nem segredo.
- **Capa Apple padrão**: `cover_priority` padrão `apple,deezer`, capa do
  Deezer só como última opção, com motivo conciso quando a Apple recusa e
  prova pelo total real do álbum. Painel mostra a fonte real da capa.
- **Letras**: padrão `lrc`+`embutida`, `lyrics_word_sync=false`,
  `save_lrc=false` (legado em true sem local = ambos; explícito
  ttml/ambos preservado), bilíngue intercalada mesmo timestamp
  (Neutron); monolíngue sobe da fonte local (sidecar `.lrc`,
  TTML, campo separado com tempos diferentes) sem rede/sem
  rebaixar e `--force` converte localmente quando a candidata
  nova não serve, sem apagar campo/TTML/sidecar fora da matriz;
  só sincronizada sem exceção (`only_synced_lyrics=true`;
  `false` legado/`--no-only-synced-lyrics` sem efeito, nunca
  reabrem plain); existente sem sincronia
  sobe p/ sincronizada válida (mesmo campo, COMMENT troca), sem ela
  fica intacta; `lyrics`/ajuda/linhas concisas iguais ao qobuz
  (toda flag com descrição curta). Prioridade: Deezer
  sincronizada com tradução humana primeiro > provedor externo
  sincronizado com tradução humana (ex.: LrcRed) > Deezer
  sincronizada sem tradução > outros sincronizados sem tradução
  > Google por último sem humana no alvo; hierarquia vigente:
  PT humana > PT automática opt-in > EN humana > monolíngue
  (EN fraca é reserva, existente es+en sobe, tags sinaliza);
  `--force` sobrescreve nível
  igual/melhor e nunca rebaixa existente sem candidata válida.
  Origem/tipo por formato: captura das tags originais antes de
  limpar a cópia protege tradução humana só nas tags (sem COMMENT;
  provedor explícito continua sobrescrevendo), MP3 lê USLT
  principal antes do `UNSYNCEDLYRICS` plano preservado, M4A lê o
  COMMENT pelo átomo `©cmt` e LRC bilíngue não eleva TTML
  monolíngue (tipo próprio `LYRICS_TRANSLATION_KIND_LRC/TTML`,
  marcador `nenhuma` na entrega monolíngue, evidência do conteúdo).
  `--provedor lrcred` é só esse provedor (nativa fora da cascata
  e do fallback; escolha explícita sobrescreve a existente).
  Rótulo idêntico ao qobuz: `BILINGUAL · sincronizadas · via X`
  com tradução (legado bilíngue incluso), `sincronizadas · via X`
  sem, também no `Agora`/`Atual` do `lyrics` retroativo. Tradução automática
  **opt-in, como nos irmãos** (`lyrics_auto_translation=false` por
  padrão; quando ativada, sem tradução humana, linhas são enviadas
  ao Google Tradutor web). Layout nas tags:
  `lyrics_translation_layout=juntas` padrão (intercalada no
  `LYRICS` mesmo timestamp, sem campo duplicado); `separadas`
  opt-in (`LYRICS` só original + `LYRICS-<LANG>` só tradução,
  invisível na maioria dos players -- aviso em help/config/docs);
  legado `lyrics_separate_translation` equivalente, layout
  explícito vence; TTML/sidecar sem duplicar; `--force` migra
  preservando alternativa/outro idioma/multivalor. Nativa GraphQL com
  `Accept-Language` do idioma alvo (padrão pt-BR) e teto
  absoluto de 15s da fonte (JWT+GraphQL+gw-light); ausente no INI o padrão é
  `pt-BR`; explícito/vazio preservados (vazio = sem tradução) e o painel do
  `lyrics` mostra automática ligada/desligada com motivo.
- **Instalação**: sem PyPI ainda, é pelo clone; desktop
  `pip install -e ".[crypto]"`, a-Shell via Working Copy +
  `python3 -m pip install -e .` (nunca `--no-deps`, que deixa o
  programa sem dependências). Extras compilados têm marker iOS e
  instalam vazios no aparelho, com alternativa sem extra.
- **Login**: ARL é credencial de sessão sensível, nunca com eco, em chat,
  log ou argumento; OAuth oficial de desenvolvedor é só leitura e o secret
  nunca é gravado. Caminhos de config/credenciais seguem a matriz dos
  irmãos (a-Shell em `Documents/.deezer-dl-ultra`), com autocorreção de
  container iOS antigo igual aos outros.
- **Origem e homônimos**: `DEEZER_ID` nas tags é a identidade; destino é
  reservado por faixa antes do lote e existente de outro ID nunca é pulado
  nem retagado. Sentinela guarda contexto, posição e nome para o `retry`
  retomar na pasta e no modo originais. Renomeado à mão na pasta do plano
  não duplica (esperado > varredura por ID com cache preguiçoso > nome
  livre; retry inexistente idem, com M3U); álbum inteiro já numa variante
  etiquetada é adotado inteiro (destinos + pasta) em qualquer qualidade,
  parcial nunca divide o álbum (devin #41) e renomear etiqueta segue só
  Hi-Res. Testes: `tests/unit/test_sonda_fase3_fatia_b.py`.
- **multi_tags no existente** (fatia C, 2026-12-28): completar
  existente completa/converte todos os campos multi (artista,
  álbum, gênero, compositor e créditos LYRICIST/PRODUCER/MIXER/
  ENGINEER/ARRANGER/CONDUCTOR), não só GENRE: união com o presente
  (extra preservado, dedup casefold), ligado uma tag por valor,
  desligado todos por vírgula numa tag (nunca só o principal),
  Tyler, The Creator intacto, presente sem catálogo só reformata
  (`;`/juntar; vírgula ambígua intacta), vazio nunca apaga, 2ª
  passada sem diff. Retroativo local offline converte créditos
  (Vorbis/TXXX/TEXT/TPE3/freeform), split só por `;`. Testes:
  `tests/unit/test_sonda_fase3_fatia_c.py`.

- **Adaptativo/delay/Tracklist** (devin PR #64/#68, 2026-12-29):
  falha de tentativa emite sinal estruturado (`falha`/`status_http`
  no `ProgressoTransferencia`, `falhou` na definitiva) e o AIMD
  corta em 429/`sem_dados`/`sem_resposta` mesmo recuperando;
  admissão de rede coordenada com o `--delay` (pausa adicional sem
  vaga, limite reconfirmado na largada, fila de admissão em ordem).
  `PlanoLote.faixas_catalogo` (link de álbum) alimenta só o
  Tracklist: blacklist filtra o plano, créditos listam o álbum
  inteiro. Testes: `test_pipeline_rede_pos_adaptativo.py`,
  `test_preparo_antes_do_audio.py`.

- **TITLESORT/ALBUMSORT exatos** (2026-12-29): cópia exata de
  TITLE/ALBUM no download, existente completado e `tags` local/
  catálogo (FLAC/MP3 TSOT/TSOA/M4A sonm/soal/Opus/Ogg), código
  antigo errado/duplicado corrigido, vazio nunca apaga, toggle de
  título remove o sort, ARTISTSORT/ALBUMARTISTSORT como hoje.
  Testes: `tests/unit/test_titlesort_albumsort_exatos.py`.
- **Upgrade bilíngue** (fatia D, 2026-12-29): existente
  sincronizado monolíngue de provedor registrado, com idioma
  alvo, busca bilíngue melhor sem ``--force`` (existente,
  pré-busca e `lyrics`); só candidata bilíngue de nível
  estritamente melhor entra, sem bilíngue vira preservado com
  ação, manual/sem idioma não busca e `dl --force` nunca
  rebaixa bilíngue antiga. Testes:
  `tests/unit/test_sonda_fase3_fatia_d.py`.
- **Explícito 🅴 único, sempre último token** (2027-01-01, sem
  publicar, sobre o #99): filename/TITLE/TITLESORT com exatamente
  um 🅴 no fim igual ao qobuz (álbum/faixa/playlist/multi-disco,
  template customizado com sufixo depois do `{explicit}` ou sem
  placeholder), limpa sem marcador, busca/tracklist/booklet/
  organize/retroativos/inspect/terminal/playlists com 🅴, nunca
  `[E]` novo (só legado de entrada, qualquer posição); advisory
  EXPLICIT/ITUNESADVISORY/RATING
  + `rtng` M4A, leitura alheia como prova; gateway/pública lidos
  sem inventar campo, enriquecimento por ID se o gateway omite,
  desconhecido sem marcar/rebaixar; existente variantes com
  DEEZER_ID/ISRC, `tags` online renomeia só-marcador protegido,
  offline/organize reconciliam. Helper
  `deezer_dl/nucleo/explicito.py`; testes
  `test_explicit_marcador_unico.py`.
- **Retomada `[INCOMPLETE]`** (2027-01-01, sem publicar): baixar de
  novo o mesmo álbum adota a pasta `[INCOMPLETE]`/`[IN PROGRESS]`
  (nome exato; variante etiquetada/legada `()` e playlist só com
  identidade por DEEZER_ID/sentinela/associação), completa
  letras/tags/capa sem rebaixar áudio nem duplicar, marcador sai
  uma vez só ao fechar (falha/parcial/avulsa mantêm, destino final
  com conteúdo nunca mescla); retry fecha pela sentinela, force
  sobrescreve no mesmo lugar, retag enxerga a marcada. Helpers em
  `downloads/downloader.py` espelham o contrato do núcleo (o
  publicado 0.10.8 ainda não os tem; núcleo novo é usado quando
  presente). Capa após painel: um branco exato. Hooks de letra sem
  override legado. Testes `test_retomada_incomplete.py`.
- **Force sem rebaixar** (PR #91, 2026-12-31): `tags --force` refaz
  tags/COMMENT e completa capa ausente/Deezer, mas não implica
  `--force-covers` -- troca de capa sem melhoria só explícita, com
  Apple validada e vencendo `embed_art=false`; miss/timeout/exceção
  da Apple em `tags` são cacheados por álbum. Letra sincronizada de
  origem desconhecida/local é preservada no `--force` (inclusive
  `dl --force`, sem atribuir a fonte nova à restaurada) e candidata
  de fonte sem rank conhecido não grava; KuGou/Megalobiz são fontes
  conhecidas. Atalho direto abre `Deezer · Preparando` antes de
  autenticação/link, heartbeat na thread principal. CI testa contra
  ultra-core editável fixado por SHA (merge do core PR #137 (`4428d8b`)), não
  PyPI; modelos `docs/ci-colavel/` byte a byte.

- **Incompleto honesto/espaçamento/PT** (2027-01-02, sem
  publicar): álbum inteiro marca `[INCOMPLETE]` ao falhar/parcial
  (erro operacional de letra/tags; playlist na sentinela, avulsa/
  sync subconjunto não marcam) e só desmarca com auditoria
  completa provada; `#incompleto:` na sentinela; parcial em
  resumo/fila/Atalho/eventos; sem branco entre blocos via
  renderer do núcleo (fallback antigo); motivo FLAC_24 agregado;
  PT padrão e só-sincronizada normalizado. CI pin core #136.
  Testes `test_incompleto_honesto_espacamento_pt.py`.

- **Renderer #137/pasta real** (2027-01-02, sem publicar): um
  branco Booklet -> primeiro `Baixando`, nenhum entre blocos,
  paralelo sem ordenação/fila (mesma vista largada->fecho, sem
  `Baixando` duplicado/tardio), viva única após 5 s nomeando a
  espera, `tags` ordenado por álbum. Pasta pelo cálculo central
  do núcleo em qualquer qualidade (`[FLAC 16/44.1]`, Hi-Res real,
  `[MP3 320]`, misto sem prometer teto); `organize` sonda por
  álbum sem dividir misto. CI pin core #137 (`4428d8b`). Testes
  `test_renderer_137_pasta_real.py`.

## Validar

```sh
pip install -e ".[dev-full]"
pytest
ruff check .
ruff format --check .
mypy deezer_dl
vulture
```

CI igual aos irmãos: Ubuntu Python 3.10-3.15 (cobertura/Codecov só na
perna 3.12; as outras sem `--cov`), Windows em push/PR, macOS só
semanal/manual, Ruff unificado com pin `ruff==0.17.8` (= pre-commit),
mypy/Vulture nas faixas do `dev-full` (`pytest>=9,<10`,
`vulture<3`; runtime `httpx>=0.29,<1`, build
`setuptools>=77,<85`, `cryptography<52` fora do iOS com o
embutido do a-Shell preservado, `rapidfuzz`/`brotli` só fora do
iOS, sem Pillow; publish PyPI pinado por SHA completo), build/Docker com smoke de
instalação e canário diário da API pública sem conta. PyPI só em
release publicada depois dos mesmos portões do PR; wiki só depois
de versão lançada; auto-merge do Dependabot espera Codecov e não
mergeia com review/thread aberta. Cobertura com piso no
`pyproject.toml` (`fail_under = 70` na última sincronização) e meta no
`codecov.yml`: melhorar com teste de verdade, nunca baixar. Modelos em
`docs/ci-colavel/` byte a byte com `.github/workflows/` têm teste próprio.
Design de download idêntico ao qobuz: terminal/vista únicos
(`ui.padrao` + `configure` por comando, reset no `main`/testes),
índice de exibição do núcleo (`[01/03]`, multi `[02.01]`, avulsa
`[03/12]`/`[03]`, playlist `[01/20]`, sem sufixo no título;
barra/viva não repetem), painel header do núcleo depois de
planejar (Destino = pasta do plano relativa à base, `Máx. no
catálogo` só com prova `filesize_flac`, ordem Qualidade pedida →
Máx. → Modo → Destino, sem `Espaço livre`; faixa sem Modo/Destino
mantendo Qualidade pedida -- divergência imposta), resumo item só
título sem contadores extras e qualidade real agrupada,
sequencial com barra tqdm desde a largada (viva colada abaixo da barra) e ramos ao vivo na
árvore (`Procurando letras`/`Letras` dentro dela, um só
`└─ Concluído`), paralelo com bloco atômico na ordem de conclusão
(Arquivo métricas/Origem/Letras/Qualidade, sem ramo Capa nem
"Buscando letra" permanente). `Capa salva`/booklet antes das
faixas (também na retomada/existente; existente só ``Pulando:``,
sem ``Baixando:`` antes); espera curta não polui, a partir de
5 s -- ou já, com motivo conhecido (resolvendo/conectando/retry);
pausa conhecida não antecipa pelo total -- só a viva transitória
(capa Apple/letra/áudio nomeados, provedor/tempo, spinner
ASCII), atualizando e só saindo substituída pela próxima
permanente (repõe
embaixo se a etapa continua); sequencial barra em linha própria
com a viva abaixo (sem postfix), paralelo viva agregada única
no fim (mais antiga/travada, pronta acima/viva embaixo, `N
esperas`). `sem resposta` ~18s, timeout `trocando de provedor`
(15s/fonte, 45s/faixa, Google Tradutor nomeado), quebra pela
guia vertical sem cortar (79/60/48/40/37, CJK/combinantes,
nunca última coluna, substituição apaga todas as físicas), sem
repetir índice/título da largada/bloco (paralelo só `N esperas`).
Atalho/JSON/quiet sem viva; compatível ultra-core 0.10.6.
Viva transitória única etapa+demora (foto 2027-01-01):
atualização no mesmo lugar com a mesma forma, entrega
etapa<->demora sobrescrevendo a mesma linha e permanente
nascendo na linha da viva, sem ``\n`` extra (``Capa salva`` no
lugar de ``Capa: Apple``, ``Concluído`` colado em ``Baixando``);
respiro (um branco) só entre blocos/painel -- bloco fechado
marca separador pendente e a próxima viva/permanente emite esse
branco uma vez. Hook ``antes_permanente`` nas superfícies
``emitir*``/retroativas). O escritor da demora reconhece o
protocolo inteiro do vigia do núcleo -- 1ª aparição
``\n\r\033[K<linha>``, atualização ``\r\033[K<linha>`` e
apagar ``\r\033[K\n`` -- sem a 1ª virar permanente (duas
``Aguardando: MusicBrainz`` 5s/7s) nem o apagar recursar no
limpar despejando brancos (salto de tela). Ao sumir sem
permanente, a próxima viva volta no mesmo lugar e a permanente
seguinte nasce ali. Testes de tela:
``test_linha_viva_unica_demora.py``.

- **Laço sem bloqueio** (2026-12-28): em `baixar_plano`, disco/
  tags fora do laço via `asyncio.to_thread` (reserva de destinos,
  motor de letras, existente na pré-busca, qualidade da tag,
  preparação do álbum, pasta pela qualidade real); capa/letra em
  fio daemon com prazo/abandono de propósito (cancelar `await`
  não mata thread), callbacks de terminal no laço na ordem.
  Teste por thread: `tests/unit/test_asyncio_to_thread_deezer.py`.
- **Async completa** (2026-12-28): cliente/gateway/transferência
  com `AsyncClient` (Range/retry/cancelamento),
  `baixar_faixa_async` orquestrando no laço e comandos por
  corrotina com fronteira dual (`nucleo/orquestracao.py`,
  `asyncio.run` só na borda; seam sync antigo vale via
  `chamar`, sobrescrita sync vence `*_async` herdado via
  `chamar_metodo_async`). Infra em `nucleo/executores.py`
  (escrita 8/disco 4/scan 4/cpu 2/letras 3/rede 4; letras/rede
  daemon abandonáveis com reposição via `abandonar`, `rodar`
  preserva contextvars e submit isola, `rodar_isolado` p/
  orquestração/interativo, `grupo_tarefas` = TaskGroup
  3.11+/reserva 3.10, `executar_sync` ponte) e
  `nucleo/processos.py` (prazo, kill do grupo, cancelamento;
  iOS sem exec -- `progress`/`openurl` no `subprocess.run`
  nativo, variante async no pool). Orquestração da capa fora
  do pool `rede` (esperar de dentro travaria a fila); motor de
  letras do núcleo segue sync em fio do pool `letras` com
  prazo/abandono. Testes: `test_async_rede_deezer.py`,
  `test_async_pools_subprocessos.py`,
  `test_async_orquestracao_retroativos.py`.

## Ao entregar

Atualize esta skill se arquitetura/comando/comportamento mudar, o
[SKILL.md da raiz](../../SKILL.md) (seções afetadas + registro),
[README](../../README.md) quando visível ao usuário, docs e fonte da wiki
em `docs/wiki/` (nomes com acentuação correta) sem publicar wiki antes de
lançamento, e o [CHANGELOG](../../CHANGELOG.md) em "Em desenvolvimento".
Há PRs de paridade em andamento tocando README, CHANGELOG e SKILL: confira
os abertos antes de editar esses arquivos e documente conflito possível no
PR. Merge só com tudo verde e devin resolvido; lançamento, tag e wiki só
com decisão do dono.
