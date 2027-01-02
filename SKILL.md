# SKILL — deezer-dl-ultra

Memória oficial do projeto. Atualizar as seções afetadas e o registro
de alterações a cada mudança; README só quando visível ao usuário.
Camada curta para acelerar atualizações: [`skills/`](skills/README.md)
(skill deste programa + ponte para a compartilhada no ultra-core).

## Desenho

- Irmão do qobuz/tidal/amazon ultra sobre o `ultra-core>=0.10.8,<0.11`:
  mesma organização/complexidade, comandos `dzdl`/`deezer-dl`, visual
  em painéis com `accent_color` (só comandos e rótulos antes de `:`
  coloridos), assistente em 6 etapas, config unificada, pool com
  backpressure, tags/letras/biblioteca locais.
- Catálogo substituível (`catalog_provider=gateway,publica`):
  com ARL, gateway primeiro e API pública (`api.deezer.com`) só
  como fallback; sem login, pública (chart/prévia seguem na
  pública; fim anunciado p/ 2027). Conta com login ARL do Eduardo
  na main (`--browser` Playwright e `--from-browser` no desktop,
  `--web` porta 11113, `--arl` oculto -- caminho do a-Shell) ou
  OAuth oficial de desenvolvedor (aplicativo próprio; secret
  nunca gravado) / `--token`; favoritos/playlists privadas.
- Estado de lançamento: 0.1.0 **não publicado no PyPI**
  (instalação pelo clone; a-Shell via Working Copy +
  `python3 -m pip install -e .`, nunca `--no-deps`);
  ultra-core 0.10.8 no PyPI, com a integração Deezer no `udl`.
  Tradução automática de letra é **opt-in**
  como nos irmãos (`lyrics_auto_translation=false` por padrão;
  quando ativada, linhas sem tradução humana vão ao Google
  Tradutor web), `only_synced_lyrics=true` como regra absoluta (false legado/flag sem efeito) e padrão
  `lyrics_format=lrc`/`lyrics_location=embutida`/
  `lyrics_word_sync=false`/`save_lrc=false` (Settings, tabela do
  completar e exemplo; legado `save_lrc=true` sem local = ambos,
  ttml/ambos explícito preservado); bilíngue intercalada mesmo
  timestamp (Neutron) em `lyrics_translation_layout=juntas`
  (padrão, sem campo duplicado; `separadas` opt-in põe a tradução
  em `LYRICS-<LANG>`, invisível na maioria dos players),
  monolíngue sobe da fonte local
  (sidecar/TTML/campo separado, tempos diferentes alinhados) e
  `--force` converte localmente sem candidata válida, sem apagar
  fora da matriz (`converter_letra_local`, testes
  `test_letras_lrc_neutron_padroes.py`); capa Apple primeiro,
  Deezer por último.
- **ARL/gateway/browser login/descriptografia são do Eduardo
  (main a6e941b): paridade/rebase preserva sem tocar nem melhorar
  esse mecanismo sem pedido explícito dele** (formatação mecânica
  do Ruff é a única exceção, sem mudar lógica). Com ARL, download
  completo conforme o plano; sem ARL, prévia oficial de 30s com
  `--preview`; sem os dois, erro claro por faixa, sentinela
  `.missing.txt`, `retry` coerente, dry-run sem gravar nada (nem
  migração da fila antiga).
- Qualidade real sondada em tudo: completa é FLAC/MP3 do arquivo,
  prévia é `MP3 prévia 30s · N kbps`; tier/teto pedido (0/1/2/3)
  nunca prometido: 3 é teto Hi-Res até 24/192 pedindo `FLAC_24`
  primeiro (token fresco principal/substituta, formato por fora),
  veredito e
  pasta `[FLAC 24／192]` só pelo arquivo sondado, fallback avisa,
  DRM detectado para sem contorno, headers do canário só por
  allowlist sanitizada. Tags nunca apagam valor com vazio;
  origem em `DEEZER_ID`.
- Caminhos: Config/credenciais na pasta nativa de cada sistema (mesma matriz do tidal/ultra-core): iOS/a-Shell `Documents/.deezer-dl-ultra`, Windows `%APPDATA%\deezer-dl-ultra`, macOS `~/Library/Application Support/deezer-dl-ultra`, Linux `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra`, Termux `~/.config/deezer-dl-ultra`; instalação antiga em `~/.config` continua descoberta sem perda. Downloads padrão: `Deezer Downloads` na base do sistema (Documents no iOS, `storage/shared/Download` no Termux com storage, Downloads no desktop); atalho `icloud:`/`~iCloud/` aponta p/ o iCloud do a-Shell.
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
- Lixeira do iOS (`biblioteca/lixeira.py`, contrato ultra-core/
  qobuz/tidal): só iOS/a-Shell, candidatos fechados validados sem
  symlink, `trash_auto_clean=true`/7d/1024MB, graça 1h, throttle
  24h (bypass espaço<2GiB/força sem atropelar desligada/env),
  `ULTRA_TRASH_AUTO_CLEAN=0/1`; gatilhos dl/fila baixar/fila
  retry/retry/delegado, doctor item `Lixeira`+JSON `trash`,
  cleanup painel/JSON; dry-run nunca apaga, quiet/JSON/Atalho sem
  linha solta. Exclusão fica no motor local até o núcleo garantir
  limite por execução e revalidação de identidade.
- Design de download idêntico ao qobuz (2026-12-26, sem publicar):
  painel inicial é o header do núcleo (caixa de 48) em toda rota,
  emitido depois de planejar (`_resolver_painel` +
  `_painel_apos_planejar` em `_baixar_ref`, cache reaproveitado;
  retry tem header próprio; sync/import mantêm painéis próprios):
  Destino = pasta do plano relativa à base (`destino_relativo`,
  legada adotada inclusa; `destino_curto` só fora da base), ordem
  Qualidade pedida (rótulo único `QUALITY_LABELS`) → Modo → Destino,
  sem rótulo do teto do catálogo nem `Espaço livre` (aviso de espaço
  baixo fora do painel, doctor mantém); faixa avulsa sem
  Modo/Destino igual ao qobuz, mantendo Qualidade pedida
  (divergência imposta: entregue desconhecida antes); largada
  `[01/03] Baixando: Título` sem nota de reuso da capa no tail;
  sequencial = barra tqdm em linha própria desde a largada +
  viva da etapa logo abaixo (ex. `[|] Letra: Musixmatch · 6s de
  15s`, sem postfix cortado) + ramos ao vivo
  (`Áudio transferido`/`Procurando letras`/`Letras`/`Qualidade`,
  um só `└─ Concluído: Título`) e faixa fecha inteira antes da
  próxima (pipeline de entrega só no paralelo; pré-busca sempre
  sobreposta ao áudio); paralelo = bloco atômico na ordem de
  conclusão via callback `concluido` do `baixar_plano` (pós-letra),
  ramos Arquivo (métricas, sem nome)/Origem (`via provedor`)/
  Letras/Qualidade, sem ramo Capa, viva agregada única no fim, sem
  `Buscando letra` permanente; existente `Pulando: arquivo (Já
  existe · qualidade)` (+ Estado do existente completado/
  preservado/incompleto), falha `Não concluída`/`Erro:`; resumo
  `summary_downloads` do núcleo (`RESUMO DO ÁLBUM` etc., item só
  título com índice de exibição, máx. 5 baixadas e falhas/
  existentes todas, sem contadores extras de estado, qualidade
  real agrupada com contagens -- misto sem ambiguidade,
  desconhecida própria, nunca o teto --, sem `[+]`); índice de
  exibição via `format_index` do núcleo em largada/ramos/fecho/
  existente/erro/resumo (álbum `[01/03]`, multi-disco `[02.01]`
  pelo máximo de discos do plano, faixa avulsa `[03/12]`/`[03]`
  sem sufixo no título, playlist `[01/20]`; `posicao_lote`
  continua interno p/ JSON/Atalho/fila; barra/viva aprovadas não
  repetem índice); terminal/vista únicos (`ui.padrao` +
  `configure` uma vez por comando, `terminal()`/`apresentacao()`
  mesma instância, accent/densidade/layout/quiet persistindo
  painel → árvore → resumo, `reset_terminal` no `main`/testes;
  `_ramos_resultado`/`_meta_letra_*` recebem o terminal, fecho
  sequencial/paralelo alimenta a vista do núcleo a partir dos
  mesmos ramos); fallback de
  capa Apple→Deezer e sem-capa avisam uma vez (`plano.aviso_capa`);
  quiet só existente/erro, JSON sem desenho humano, Atalho sem
  vazar terminal. Não reintroduzir árvore pós-lote ordenada pela
  posição, ramo Capa, Arquivo com nome ou linha agregada.
- Paridade fatia 1 (2026-12-25, sem publicar): ReplayGain calculado
  (`tags --calcular-replaygain`, ultra_core.replaygain, só
  ausente/zerado), `--no-*-tag` removendo existente, `--verify-download`
  decode FFmpeg (sem FFmpeg mantém+aviso), blacklist `-b`,
  `--ui/--layout/--log-level` antes/depois do comando, automação
  (`deezer_dl/automacao.py`: on-complete/error por lançamento,
  on-finish/webhook/ntfy/rescan uma vez na sessão; segredos fora da
  tabela, nunca exibidos) e `--resume/--incremental` em tags/lyrics
  (`biblioteca/progresso.py`). Flags `--on-*` antes mortas agora valem.
- Letras só sincronizadas sem exceção (2027-01-01, sem publicar):
  `only_synced_lyrics=true` em Settings/tabela/exemplo/assistente/
  doctor; cascata e nativa sem sincronia (e TTML sem tempos)
  descartadas mesmo em saída ausente em todo caminho
  (direto/fila/retry/delegado/Atalho/retroativo/force), existente
  preservada, resumo/Atalho/COMMENT verdadeiros; existente sem
  sincronia (plana/metadata/manual) sobe p/ sincronizada válida no
  mesmo campo/config (incompleto/`lyrics`/`--force`), sem ela fica
  intacta; `false` legado e `--no-only-synced-lyrics` são aceitos
  sem efeito (fila/comando antigos não quebram), nunca reabrem
  plain, e completar nunca sobrescreve. LrcRed com identidade
  forte (ISRC exato, ou UPC+título+artista, ou artista+título+
  álbum exatos) vence duração divergente (PRISCILLA — HIGH 2:12
  × letra até 2:28); sem identidade forte, tolerância de duração
  continua. `lyrics_word_sync=false` entrega LRC/TTML linha por
  linha, `true` preserva palavra por palavra, tradução no mesmo
  timestamp/`begin`. Compatível
  com ultra-core antigo (sem chave comum/`OpcoesLetra` novo) e novo
  (sem duplicar local/comum). Índice exibido é posição/total do
  lote/fila, faixa do álbum separada (`[01/01]` + `faixa 08 do
  álbum`, nunca `[08/01]`); letra com teto total por faixa
  (cascata reserva fatia p/ nativa) e linha viva só após 30 s
  de espera (antes, nenhuma mensagem de espera na tela; capa
  Apple/letra/áudio nomeados, provedor/tempo,
  spinner ASCII, flush; só sai substituída pela próxima
  permanente e repõe embaixo; `sem resposta` ~18s, timeout
  `trocando de provedor` 15s/fonte/45s/faixa com Google
  Tradutor nomeado; sequencial barra própria + viva abaixo,
  paralelo agregada mais antiga/travada pronta acima/viva
  embaixo; quebra pela guia vertical sem cortar em
  79/60/48/40/37 CJK/combinantes, nunca última coluna,
  substituição apaga todas as físicas, sem repetir índice/
  título da largada/bloco (paralelo só `N esperas`);
  Atalho/JSON/quiet sem
  viva; ultra-core 0.10.6 fallback).
  Provedor nomeado pelo wrapper do `MotorLetras`
  (`definir_etapa`/`_consultar_fonte`), sem depender de
  `on_provider` do núcleo novo nem duplicar com ele.
- Prioridade da letra traduzida (2026-12-28, sem publicar):
  Deezer sincronizada com tradução humana primeiro > provedor
  externo sincronizado com tradução humana (ex.: LrcRed) >
  Deezer sincronizada sem tradução > outros sincronizados sem
  tradução > Google por último sem humana; Deezer traduzida
  entrega na hora e Deezer sem tradução fica de reserva na
  cascata (`_acao_da_candidata`), mesmo
  timestamp/campo LYRICS, COMMENT slot 07 fonte/tradução,
  ISRC/UPC, só sincronizadas, `--force` sobrescreve nível
  igual/melhor e nunca apaga/rebaixa existente sem provedor
  válido (`nivel_letra`/`preservada_sem_rebaixar`), idempotente;
  origem/tipo resolvidos por formato (captura das tags antes de
  limpar a cópia protege tradução só nas tags sem COMMENT, MP3
  principal antes do plano `UNSYNCEDLYRICS` preservado, M4A
  COMMENT pelo átomo `©cmt`, LRC bilíngue não eleva TTML
  monolíngue -- tipo por formato com marcador `nenhuma`),
  direto/fila/retry/delegado/Atalho/`lyrics`, painel conciso
  `Deezer traduzido > provedor traduzido > Deezer sincronizada >
  outros > Google`.
  `--provedor lrcred` é só esse provedor: nativa fora da cascata
  (`_provider_deezer`) e do fallback (`tem_nativa`), `--force`
  incluso. Rótulo idêntico ao qobuz (`_meta_letra`/
  `_meta_letra_origem`/`_meta_letra_retroativa`): `BILINGUAL ·
  sincronizadas · via X` com tradução (origem legada bilíngue
  reconhecida), `sincronizadas · via X` sem; fecho sem origem
  preserva a tradução da etapa e o `lyrics` retroativo mostra
  esse rótulo em `Agora`/`Atual`, não só o nome do provedor.
  Correção 2026-12-27 (`lyrics --force` sempre Deezer sem
  tradução no aparelho): GraphQL da nativa com `Accept-Language`
  do idioma alvo (`lyrics_translation_lang`, padrão pt-BR --
  sem ele `lineTranslated` dependia do locale da conta) e teto
  da fonte de verdade (JWT+GraphQL+gw-light dividem os 15s via
  `prazo_s` absoluto de parede, limitador/transporte bloqueado
  não segura a cascata); ausente no INI o
  padrão é `pt-BR`; explícito/vazio preservados (vazio = sem
  tradução, mesmo com automática ligada), painel do `lyrics` mostra
  automática ligada/desligada+motivo (vazio+desligada não pede
  nem entrega `lineTranslated`); bilíngue intercalada de
  provedor sem marca `bilingual` só é reconhecida humana em
  `_consultar_fonte` com prova de idioma e pares estruturados
  p/ TTML (`_promover_bilingue_intercalado`; dueto monolíngue
  não sobrescreve tradução genuína). Testes de
  integração laço real/config padrão (provedores vazios=todos)
  no mesmo arquivo de prioridade.
- Linhas concisas/ajuda/`lyrics` (2026-12-27, sem publicar):
  demora/Estado/Letras/Qualidade/capa curtos sem repetir
  título/provedor/detalhe do COMMENT; toda flag do parser na
  home/`--help` com descrição curta (inventário em teste, larguras
  79/60/48/40/37, accent só comando/flag/rótulo); `lyrics` igual
  ao qobuz em flags/painel/bloco/resumo (aliases pt mantidos,
  `--watch`/`--no-undo`/`--undo-list`/`--undo-force`), índice da
  leva, artista-título com explícito, sem caminho/`[+]`.
- Paridade 2026-12-25: COMMENT 8 categorias, letras do núcleo
  (formato/local/word-sync), demora, fila única (fallback no mesmo
  diretório enquanto o core publicado não reconhece deezer no udl),
  Atalho 32 ordenado (partida em `deezer_dl/_partida.py` ligada na
  importação com `--atalho`, heartbeat de sessão a cada 2 s antes do
  plano, emissor exibindo na thread do laço via `os.system` --
  `progress` de thread separada/subprocesso não chega ao banner no
  a-Shell e dava timeout em 0%; delegação drena/pausa/retoma o
  banner), capa por álbum (Apple HQ primeiro, Deezer por último; `cover_priority`/`--cover-priority`), qualidade sondada,
  organize/tags agrupados com journal/undo. Sem publicar.
- Entitlement tri-state: HQ/lossless/Hi-Res (`can_stream_hires`)
  só afirmados quando a resposta
  prova (campos planos e `*_sound_quality` aninhados de
  `USER.OPTIONS`); ausente/OAuth/sessão antiga = "não confirmado",
  nunca padrão/128 por default. Fallback de qualidade avisa.
- Código/comentários/mensagens/testes/commits em pt-BR. Não inventar
  endpoint/campo: gateway só nos métodos provados; chart/prévia na
  pública; resto degrada com fallback claro.
- Merge só com tudo correto (CI verde, review resolvido); release só
  com decisão do Eduardo e notas do changelog automático.
- Existente incompleto (fatia E): auditar integridade/capa/letra/
  tags/COMMENT e completar com certeza sem rebaixar íntegro;
  Apple provada > Deezer, sincronizada nunca regride (nem
  `--force` dl/tags/lyrics, que sobrescreve pela config atual sem
  prompt), truncado/prévia/corrompido rebaixa mantendo original
  em falha, resumo `[03/16] Música` (só título) + estado/motivo no detalhe.
- Homônimos: destino reservado por faixa antes do lote (sufixo
  `[ID]` no desempate) e `DEEZER_ID` lido do quadro nativo (TXXX no
  MP3); existente de outro ID nunca é pulado nem retagado.
- Sentinela guarda contexto, `#preview`, posição e nome de cada
  faixa do lote; `retry` retoma na pasta da sentinela, com o modo e
  os nomes originais, e o M3U é regenerado da ordem completa.
- Login: segredo nunca com eco nem em chat/log/argumento; ARL é
  credencial de sessão sensível (ver `docs/LOGIN.md`); OAuth só
  leitura (`basic_access,offline_access`); sessão grava também no
  Windows (sem `os.fchmod`).
- Extras com binário/compilação (`crypto`, `browser`, `cookies`,
  `speed`, `analyze`, `duplicates`) com marker
  `sys_platform != 'ios'` (no iOS instalam vazios; alternativa
  sem extra documentada; `cryptography<52` sem piso fora do iOS,
  embutido do a-Shell preservado; `rapidfuzz`/`brotli` só fora do
  iOS; Pillow não é dependência daqui); deps de runtime puras com
  piso/teto (`httpx>=0.29,<1`; build `setuptools>=77,<85`;
  `pytest>=9,<10`; `vulture<3`; major novo só provado no
  CI/a-Shell); `pypa/gh-action-pypi-publish` pinado por SHA
  completo; CI Python 3.10–3.15,
  macOS só semanal/manual, cobertura/Codecov só no Ubuntu 3.12
  (outras pernas sem `--cov`; Instrumento fixo `core = "ctrace"` + piso explícito do coverage no extra `dev` (`>=7.18.1` no 3.11+, `>=7.16.2,<7.17` no 3.10, fora do iOS): sysmon do 3.14+ diverge do ctrace que calibrou o piso (coveragepy #2303) e release do coverage não muda o número sozinho; meta intacta.), Ruff pin `ruff==0.17.8` =
  pre-commit, mypy/Vulture nas faixas do `dev-full`, build/Docker
  com smoke, PyPI só em release após os mesmos portões do PR,
  wiki só após versão lançada (workflow exige a tag publicada),
  auto-merge do Dependabot esperando Codecov e sem review/thread
  aberta. Aviso do próprio pacote em teste é erro
  (`filterwarnings`), sem ignore genérico.
- Fatia 2 paridade (2026-12-25, PR sem merge): busca interativa
  sobre `ultra_core.ui.seletor` (única/múltipla, drill-down,
  baixar/enfileirar, histórico, tabela/cartão/compacto, fallback
  sem TTY/estreito, `-sq`), ResultadoBusca enriquecido + paginação;
  pipeline (cliente HTTP reutilizado, capas paralelas sobrepostas,
  letra em estágio próprio, planejamento paralelo,
  adaptive AIMD (sobe com sucesso, corta em 429/stall, avisa)/
  pipeline rede/pós (vaga de rede liberada ao fim do áudio,
  pós limitado, backpressure workers+post)/limit-rate/delay
  honrados; diário de erros #100 em capa/download/letra com
  shim p/ núcleo 0.10.6 (ULTRA_DIARIO_ERROS=off desliga),
  segment-workers/download-parts removidos); retroativos
  (retag M4A/Opus/Ogg, workers reais, duplicates ISRC, sync diff
  + `--every`, watch de letras na pasta, library ações, scan
  disco x catálogo). Fronteira: descriptografia/ARL/gateway/stream
  completo/resume `.part` intocados.
- CI fatia 3 (2026-12-25, só local/sem push): 13 workflows com
  modelo byte a byte em `docs/ci-colavel/` + teste de contrato
  (`test_ci_colavel.py`); novos python-novo 3.15t/3.16-dev e arm64
  semanais/manuais, docker/build em PR, dependabot-auto-merge só
  minor/patch após portões verdes, qualidade sem schedule, Ruff
  unificado + `.pre-commit-config.yaml` rev/piso 0.17.8. Wiki-fonte
  é `docs/wiki/` (publicar-wiki publica dela); não criar
  `docs/wiki-fonte/` duplicada.
- Assistente grava a próxima etapa a cada passo e retoma dela na
  abertura interativa; `--reset` recomeça da etapa 1.
- Sync/import/busca P1/P2 (2026-12-26, fatia B, sem merge/publicar):
  `cli/colecoes.py` puro/testável (diff sync, parsers/matching de
  import, manifesto v1). Índice `[03/16]` zero à esquerda posição
  real, nome `Música - Artista 🅴` sem caminho, sem `[+]`.
  `search` sem termo menu tipo/favoritos+submenu; `lucky -n N` N
  primeiros teto 100. Sync escopado à pasta da coleção: diff
  nominal, confirmação (`-y/--force/--every/--atalho` sem prompt),
  órfã com `DEEZER_ID` p/ `_removidas/`+sidecars só após download
  ok, sem ID nunca sai (ISRC/título+artista reconhece), idempotente.
  Import ID/ISRC exato + fuzzy ≥75 aceita/60–75 pergunta ou
  `--auto`/`<60` pula, menu, `--name` pasta, `--force` sem prompt
  (dúvida só com `--auto`), `--dry-run` prévia; sem rota verificada
  p/ criar playlist na conta, destino é pasta local. Export Ultra
  Playlist v1, `--force` sobrescreve idempotente, `--dry-run`
  prévia, `--json` puro. `--atalho` search/lucky/sync/import sem
  painel/lista/prompt; mínimo compartilhado `atalho.registrar_aviso`
  (aviso nomeado no resumo sem inflar contagem) e índice zero à
  esquerda em `ui/retroativos._sem_marcador`.
  Devin PR #21: identidade da pasta (sentinela/estado) protege
  homônimas e legada sem dono; favoritos pede lista completa e
  truncada não move; reuso do downloader decide sincronizada;
  `caminhos_colecao` leva reconhecida ao M3U; chave Unicode;
  `--listar` no Atalho só lê; import filtra data/gravadora/
  `albums_only`; export local ignora `_removidas/_duplicatas`.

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
- 2026-12-25: fatia 2 busca/pipeline/retroativos (ver acima), PR sem merge/publicar.
- 2026-12-25: rebase do PR #3 sobre a main a6e941b do Eduardo
  (links curtos, CSRF do gateway, espaço livre no painel,
  qualidade real; ARL/gateway/browser/descriptografia preservados
  sem tocar), 8 apontamentos devin resolvidos com regressão
  (perfil da fila, USLT, baixado na migração, undo com pasta,
  saídas de letra faltantes, dry-run sem gravar, origem M4A/Opus,
  relacionados do organize), docs/pins/requirements sincronizados
  e marker iOS nos extras speed. Sem publicar.
- 2026-12-25: fatia 3 da paridade (CI/docs): workflows
  python-novo/arm64/docker/build/dependabot-auto-merge,
  pre-commit, ci-colavel byte a byte (13), wiki expandida.
  Só arquivos locais; sem push/PR/merge/publicar e sem run no
  GitHub dos workflows novos.
- 2026-12-26: pasta `skills/` do projeto (skill curta do deezer +
  ponte para a compartilhada no ultra-core, sem duplicar regras
  comuns); README/CHANGELOG/SKILL apontando para ela, links
  validados por script local. Sem publicar/tag/wiki.

- 2026-12-26: fatia B sync/import/search/lucky P1/P2 (ver desenho
  acima), testes de regressão em `tests/unit/test_colecoes_p1.py`.
  PR sem merge/publicar; conta real/iPhone/a-Shell pendentes.
- 2026-12-26: auditoria total, fatia docs/CI/pacote (sem
  commit/push/PR/publicar): README sem badge PyPI/downloads e sem
  redesign, instalação a-Shell/desktop corrigida (sem `--no-deps`,
  Working Copy), `config.example.ini` completo conforme Settings,
  COMANDOS/wiki/SKILLs conferidos no parser (33 comandos de topo
  + 8 de `fila`, aliases, `--json`/`--dry-run`/`--force`/`--quiet`,
  códigos de saída), extras com marker iOS e alternativas sem
  extra, pisos/tetos de deps, workflows com cobertura só na
  perna 3.12, pins consistentes, smoke build/Docker, PyPI com os
  portões do PR, wiki travada por release, modelos ci-colavel
  sincronizados. Pendente: colar/rodar no GitHub e validar no
  aparelho/conta real.
- 2026-12-26: design de download idêntico ao qobuz (ver desenho
  acima), testes em `tests/unit/test_download_identico_qobuz.py`.
  Sem publicar/tag/wiki; aparelho/conta real pendentes.

- 2026-12-28: prioridade Deezer traduzido > provedor externo
  traduzido > Deezer sincronizada > outros sincronizados >
  Google (corrige a ordem de 2026-12-27), `--provedor`
  respeitado e rótulo `BILINGUAL · sincronizadas · via X`
  idêntico ao qobuz (ver desenho acima), testes em
  `tests/unit/test_letra_provedor_traduzido_prioridade.py`.
  Sem publicar/tag/wiki; aparelho/conta real pendentes.

- Capa primeiro (2026-12-27, sem publicar): capa do álbum (uma vez; playlist agrupa por álbum, avulsa só a dela) resolve e a informação dela sai antes do primeiro byte de áudio, com prazo nomeado de 30 s -- vencido, o áudio começa sem esperar (busca segue, entrega nas tags, fecho avisa com a fonte real); busca Apple com teto total de 30 s caindo p/ Deezer com motivo, enriquecer total/UPC 5 s, transferência 30 s e espera do lote 60 s, viva com teto visível e troca de fonte; letra em paralelo sem serializar, existente completo não paga a espera, sem ramo Capa na árvore (origem no COMMENT), painel/resumo idênticos ao qobuz.

- 2026-12-27: linha viva desde o início da etapa aprovada em
  vídeo (ver desenho acima), testes em
  `tests/unit/test_sequencial_linha_viva.py`. Sem
  publicar/tag/wiki (0.1.0 não publicado); aparelho/conta real
  pendentes.
- 2026-12-28: terminal na organização do qobuz (PR #49, sem
  publicar): `Capa salva`/booklet antes das faixas, nenhuma
  espera na tela antes de 30 s e depois só a transitória
  (pausa conhecida/`--delay` longo não antecipa pelo total;
  `limiar_conhecida=inf`, `limiar_viva=30`), limiar da viva por
  instância (`limiar_s`, testes do desenho com 0 sem patch
  global vazando no reload), Tracklist provisório corrigido
  antes do rename Hi-Res e adotado na retomada após cancelar
  (marca `QUALIDADE : pedida`, arquivo do usuário intacto),
  testes em `tests/unit/test_preparo_antes_do_audio.py`.
  Aparelho pendente: Pull no Working Copy, reabrir a-Shell.

- 2026-12-27: viva Apple sem congelar -- relógio próprio da
  linha viva fora do laço do plano (spinner/tempo andam mesmo
  com laço ocupado; antes ``Capa: Apple · 2s de 15s`` parava no
  a-Shell) e tick da etapa antes do vigia de demora, teste em
  `tests/unit/test_sequencial_linha_viva.py`. Sem
  publicar/tag/wiki; validar no aparelho após Pull.

- Aviso de capa único agregando fallbacks do lote (reserva da
  playlist inclusa) e letra Deezer bilíngue curta
  (``Deezer sincronizada bilíngue``) em qualquer grafia da
  origem, testes em `tests/unit/test_sequencial_linha_viva.py`.

- 2026-12-28: terminal travado no álbum "Heartbreaker" -- a
  vaga do semáforo de pré-busca de letra solta após o teto da
  faixa (45 s) + folga de 5 s (`FOLGA_CONSULTA_PREFETCH_S`);
  consulta pendurada vira órfã em fio daemon e não bloqueia as
  pré-buscas seguintes nem a entrega sem etapa/motivo. Teste
  nomeando Heartbreaker em
  `tests/unit/test_letra_pipeline_motor.py`. Sem
  publicar/tag/wiki; validar no aparelho após Pull.

- 2026-12-28: `asyncio.to_thread` em todo bloqueio do laço de
  `baixar_plano` (reserva de destinos, motor de letras
  criar/fechar, existente na pré-busca, qualidade da tag na
  entrega, preparação do álbum, pasta pela qualidade real);
  capa/letra seguem em fio daemon com prazo/abandono de
  propósito, callbacks de terminal no laço na ordem. Teste por
  thread em `tests/unit/test_asyncio_to_thread_deezer.py`. Sem
  publicar/tag/wiki; validar no aparelho após Pull.

- 2026-12-28: arquitetura async completa igual qobuz/tidal --
  cliente/gateway/transferência com `AsyncClient`,
  `baixar_faixa_async` no laço, pools por categoria
  (escrita/disco/scan/cpu/letras/rede, letras/rede daemon
  abandonáveis com reposição), `rodar` com contextvars,
  TaskGroup 3.11+/reserva 3.10, subprocesso async com
  prazo/kill do grupo/cancelamento, comandos por corrotina com
  fronteira dual (`asyncio.run` só na borda), automação/
  inspect/biblioteca/catálogo/capa async, atalho/login
  preservando o caminho nativo do a-Shell. Sync preservado p/
  compatibilidade; sobrescrita sync vence `*_async` herdado.
  Sem publicar/tag/wiki; testes em
  `tests/unit/test_async_rede_deezer.py`,
  `tests/unit/test_async_pools_subprocessos.py` e
  `tests/unit/test_async_orquestracao_retroativos.py`.
- 2026-12-28: `shutil.rmtree` fora do programa -- em thread
  trava no a-Shell (download congelado limpando a pasta
  temporária da letra; lixeira automática também roda em
  fio). Limpeza recursiva arquivo por arquivo em
  `deezer_dl/nucleo/arquivos.py` (`apagar_arvore`, symlink
  nunca seguido); teste de varredura em
  `tests/unit/test_rmtree_thread_ashell.py`. Sem publicar.
- 2026-12-28: sonda fase 3, fatia A (design restante igual ao
  qobuz, sem publicar): vista única, índice de exibição, painel
  após planejar com Destino relativo e sem teto de catálogo, resumo
  só título/agrupado (ver desenho acima); testes em
  `tests/unit/test_sonda_fase3_design.py`. Aparelho pendente:
  Pull no Working Copy, reabrir a-Shell.
- 2026-12-29: rótulo de teto do catálogo removido do painel inicial
  e do header de retry; a qualidade pedida permanece e a qualidade
  real continua no resultado após o download.
- 2026-12-28: sonda fase 3, fatia B (sem publicar), em
  `reservar_destinos`: renomeado à mão na pasta do plano com
  `DEEZER_ID` certo não duplica (álbum/avulsa/playlist/CD 02/
  retry com destino salvo inexistente + M3U) -- esperado
  existente > varredura por ID com cache preguiçoso por pasta
  (só quando o nome não resolve) > nome livre, validando
  `reutilizavel`/`usados`/`isfile` como no ramo variante;
  prévia/MP3 `--no-fallback` renomeado não satisfaz, `--force`
  adota como alvo, repetida não reusa, esperado vence renomeado
  e homônimo de outra faixa não esconde o certo. Pré-passe de
  álbum inteiro não-prévia em qualquer qualidade (sem gate
  Hi-Res): variante etiquetada (`excluir_preview=True`) só
  adota com TODAS as faixas reutilizáveis na mesma variante
  (esperado com ID provado + renomeado pelo mesmo cache, sem
  colisão), destinos e `plano.pasta` na variante (espelho da
  legada ()), parcial mantém devin #41, várias completas
  desempatam mais áudios/depois nome sem misturar, completa
  vence base parcial, base/legada completa mantém fluxo atual,
  `--force` sobrescreve dentro da variante e gate de renomear
  etiqueta (`_pasta_qualidade_real`) em qualquer qualidade
  desde o renderer #137 (antes só q3). Testes em
  `tests/unit/test_sonda_fase3_fatia_b.py` (devin #60: prévia
  forçada só mira prévia, candidatos por ID em lista p/ MP3 de
  fallback não esconder FLAC renomeado, nome esperado da
  repetida protegido na varredura). Aparelho pendente:
  Pull no Working Copy, reabrir a-Shell, repetir álbum já em
  `[FLAC 24／96]` em q2 e faixa renomeada à mão.
- 2026-12-28: sonda fase 3, fatia C (sem publicar): multi_tags
  convertendo o existente em todos os campos multi
  (`tags/escrita.py` `CAMPOS_MULTI`/`_uniao_multi`, lista crua via
  `montar_tags(multi=True)`): união existente+catálogo, ligado uma
  tag por valor, desligado todos por vírgula numa tag (nunca só o
  principal), extra/grafia preservados, dedup casefold, nome com
  vírgula protegido (catálogo/`NOMES_COM_VIRGULA_PADRAO` do núcleo;
  Tyler intacto inclusive juntado com feat e partido em tags
  vizinhas), gênero mantém quebra legada por vírgula, presente sem
  catálogo só reformata (`;`/juntar lista, vírgula ambígua
  intacta), vazio nunca apaga, toggle remove sem reformatar, diff
  só se diferente (2ª passada vazia). Leitura do presente mescla
  representações (MP3 TXXX+TEXT/TPE3, M4A átomo+freeform em
  qualquer caixa) e gravar apaga a velha; `_tags` local lê o
  COMPOSER do `©wrt`. Retroativo local offline
  (`biblioteca/local.py` `_CAMPOS_MULTI`/`_normalizar_arquivo`)
  converte créditos em Vorbis/TXXX/TEXT/TPE3/freeform, split só
  por `;`. Gravar de catálogo (substituição) intacto. Testes em
  `tests/unit/test_sonda_fase3_fatia_c.py` (FLAC/MP3/M4A).
  Aparelho pendente: Pull, baixar existente só-principal/com
  vírgula nos dois multi e conferir artista/créditos.
- 2026-12-29: sonda fase 3, fatia D (sem publicar): upgrade
  monolíngue -> bilíngue sem `--force`. Helper único
  `alvos_upgrade_bilingue` (`letras/servico.py`): saída presente
  sincronizada com origem registrada nível 5/6 e idioma alvo;
  manual sem origem e sem idioma não buscam. `completar_letra`
  alvos ganham nível máximo exclusivo; cascata
  (`buscar_e_gravar(nivel_maximo_exclusivo=)`) e fallback nativo
  só aceitam bilíngue estritamente melhor (mono de provedor
  "melhor" não troca); ausência/erro/prazo só-upgrade vira
  preservada (`upgrade_sem_melhor`), nunca incompleto/retry.
  `_completar_existente` classifica preservado com ação
  `lyrics --force`, `_precisa_prefetch` pré-busca o upgrade e
  dry-run do `lyrics` anuncia busca bilíngue/`--force`.
  `dl --force` sync/async restaura snapshot se antiga registrada
  é de nível melhor que a nova (`_letra_antiga_melhor`). Testes
  em `tests/unit/test_sonda_fase3_fatia_d.py`. Aparelho pendente:
  Pull, existente mono -> bilíngue Deezer e sem bilíngue =
  preservado sem travar.
- 2026-12-29: primeira linha sem silêncio (sem publicar):
  gateway sem vigia + async com vigia síncrono (sem tick) era a
  espera muda pré-painel específica do deezer; ``vigiar_async``
  em gateway/API/link curto/limitador/cooldown/stream igual
  qobuz, largada com motivo ``resolvendo stream`` já, flush nas
  permanentes, espaçamento um branco antes/depois do painel
  (resumo/retry/retroativos/home/ajuda idem, sem duplo) e capa
  30/30/60 com aviso único no fecho. Testes em
  `tests/unit/test_primeira_linha_sem_silencio.py`. Aparelho
  pendente: Pull no Working Copy, reabrir a-Shell, repetir o EP.
- 2026-12-29: TITLESORT/ALBUMSORT exatos (sem publicar): cópia
  exata de TITLE/ALBUM no download (`montar_tags`), existente
  completado (`tags_faltantes` corrige código errado/duplicado/
  só-legado, fonte = TITLE/ALBUM final do arquivo,
  exceção à regra de não trocar presente) e `tags` retroativo
  local (`_normalizar_arquivo`, fonte = TITLE/ALBUM do arquivo) e
  de catálogo (`gravar`), em FLAC/MP3 TSOT/TSOA/M4A sonm/soal/
  Opus/Ogg, representação velha TXXX/freeform apagada, vazio
  nunca apaga, `no_*_title_tag` remove o sort junto,
  ARTISTSORT/ALBUMARTISTSORT como hoje (catálogo não gera; só
  representação canônica TSOP/TSO2/soar/soaa ao gravar/remover).
  Checkpoint `tags-sort-exato` invalida o anterior p/ o
  `--incremental` corrigir arquivo já feito. Testes em
  `tests/unit/test_titlesort_albumsort_exatos.py` ("Die On This
  Hill", código antigo, 2ª passada vazia). Aparelho pendente:
  Pull, `tags` na pasta e conferir ordenação no player.
- 2026-12-29: devin PR #64/#68 (sem publicar): sinal estruturado
  de falha por tentativa na transferência (``falha``/``status_http``
  no progresso, estado ``falhou`` na definitiva) alimenta o AIMD --
  429/``sem_dados``/``sem_resposta`` cortam mesmo com retentativa
  recuperada, sucesso limpo sobe; admissão de rede coordenada com
  o espaçamento do ``--delay`` (fila de admissão, pausa adicional
  sem vaga, limite reconfirmado na largada). Tracklist de álbum:
  ``faixas_catalogo`` no plano (lista completa do link de álbum)
  alimenta só os créditos; blacklist filtra o plano, não o
  Tracklist. Testes em `test_pipeline_rede_pos_adaptativo.py`,
  `test_download_travado.py`, `test_preparo_antes_do_audio.py`.
- 2026-12-30: `FLAC_24` provado na conta Premium BR do Eduardo
  (5/7 confirmadas; substituta às vezes é a única rota; Takkra/Roni
  entregam 24-bit dentro do `FLAC`): quality 3 pede `FLAC_24`
  primeiro com token fresco, formato por fora principal/substituta,
  resposta rebaixada recusada, `FILESIZE_FLAC_24` só dica de
  canário/debug, aviso `24b -> 16b` e nenhum aviso quando o `FLAC`
  sonda 24-bit. Padrão quality 3 (valor salvo preservado;
  `--quality 2` força FLAC CD); existente 16-bit reutilizado
  sem `--force`. Testes: `tests/unit/test_flac24_hires.py`.
- 2026-12-29: auditoria semanal compartilhada (sem publicar):
  chamador `auditoria-semanal.yml` (segunda 09:00 America/Recife
  + manual) do reutilizável do ultra-core fixado por SHA do merge
  `c6452b6`, foco principal em assincronicidade
  (bloqueios/pools/tasks/to_thread), só Ruff seguro automático,
  PR `auditoria/semanal` com motivo/melhoria/evidência, nunca
  merge automático; 14 workflows com modelo byte a byte.

- 2027-01-01: Retomada `[INCOMPLETE]` do mesmo álbum (sem
  publicar): planejar adota a pasta marcada (nome exato, variante
  etiquetada/legada `()` provada por DEEZER_ID/sentinela, playlist
  só com prova), completa letras/tags/capa sem rebaixar áudio nem
  duplicar pasta/faixa; marcador sai uma vez só ao fechar o álbum
  (baixar_plano completo ou sentinela sem pendência no
  retry/gravar; falha/parcial e faixa avulsa mantêm, etiqueta real
  Hi-Res preserva `[INCOMPLETE]` enquanto incompleto, destino
  final com conteúdo nunca mescla/sobrescreve); `--force` mira o
  existente na pasta marcada; retag localiza na marcada. Capa após
  o painel com exatamente um branco (núcleo novo/publicado) e
  hooks de letra sem override legado da assinatura nova do núcleo.
  Testes `tests/unit/test_retomada_incomplete.py`; aparelho
  pendente.
- 2027-01-01: Layout da tradução nas tags (2027-01-01, sem publicar):
  `lyrics_translation_layout=juntas` padrão de fato dos players
  (original e tradução intercalados no `LYRICS`, mesmo timestamp,
  sem `LYRICS-<LANG>` duplicado); `separadas` opt-in (`LYRICS` só
  original + `LYRICS-<LANG>` só tradução, campo que nenhum player
  comum lê -- tradução invisível na maioria, aviso em
  help/config/docs/assistente/painel do `lyrics`/doctor).
  Legado `lyrics_separate_translation` true=separadas/
  false=juntas, layout explícito vence (completar grava
  separadas sobre legado true; `config set` sincroniza os dois).
  Matriz sem duplicar: layout só muda a tag LRC embutida; TTML no
  bloco próprio e sidecar `.lrc` intercalado nos dois. Entrega
  nova (cascata/nativa/conversão) nasce no layout com núcleo
  antigo ou novo (`opcoes` repassa o opt-in quando aceito;
  `aplicar_layout_traducao` reconcilia). `--force` migra o
  existente (juntas remove só duplicata exata; separadas separa
  a principal), sem force nada reescreve à toa; alternativa,
  outro idioma e multivalor restante preservados, USLT de
  tradução (desc `LYRICS-<LANG>`) intacto e principal MP3 só
  USLT desc vazia. COMMENT slot 07 nomeia o campo só em
  separadas. Testes `test_letras_traducao_juntas_separadas.py`.
- 2027-01-01: linha viva única etapa+demora (foto faixa 10/14,
  duas ``Aguardando: MusicBrainz`` 5s/7s e saltos de tela, sem
  lançar): escritor da demora reconhece o protocolo inteiro do
  vigia do núcleo (1ª aparição/atualização/apagar), viva única
  atualizando no mesmo lugar, entrega etapa<->demora na mesma
  linha, permanente na linha da viva sem ``\n`` extra (``Capa
  salva``/``Concluído``; respiro só entre blocos/painel, hook
  nas superfícies ``emitir*``/retroativas), viva colada abaixo
  da barra no sequencial. Testes de tela em
  ``tests/unit/test_linha_viva_unica_demora.py``. Aparelho
  pendente: Pull e conferir no a-Shell/iPad.
- Atalho delegado pelo udl (2026-12-31, sem lançar): partida/emissor escrevem as telas no arquivo `ULTRA_DL_FILA_PROGRESSO` do consumidor, que reemite na thread principal (banner é do pai; `--done` do consumidor). Direto inalterado.
| 2026-12-31 | **Auditoria semanal: novidades deduplicadas (sem publicar):** chamador com bump do SHA do reutilizável do ultra-core, `issues: write` e dry-run `somente-relatorio`; novidades PyPI/OSV/Python/Actions/a-Shell em issue única atualizada só com fingerprint novo, sem auto-update; sem tag/release/PyPI/wiki | `.github/workflows/auditoria-semanal.yml`, `docs/ci-colavel/`, `CHANGELOG.md`, `SKILL.md` |
- 2027-01-01: explícito 🅴 único e sempre último token igual ao
  qobuz (sem publicar, sobre o #99): filename/TITLE/TITLESORT com
  exatamente um 🅴 no fim (álbum/faixa/playlist/multi-disco, mesmo
  template customizado com sufixo depois do `{explicit}` ou sem
  placeholder -- placeholder não posiciona), limpa sem marcador
  mesmo com símbolo da API, busca/tracklist/booklet/organize/
  retroativos/inspect/terminal/playlists com 🅴 e nunca `[E]`
  novo (`[E]` só legado de entrada, marcador em qualquer posição
  dedup/move p/ o fim ou some se limpa);
  advisory completo EXPLICIT/ITUNESADVISORY/RATING + `rtng`
  nativo M4A, leitura de advisory alheio como prova; campos
  gateway/pública lidos (`EXPLICIT_TRACK_CONTENT` etc., álbum
  no modelo), enriquecimento pela pública por ID quando o
  gateway omite, desconhecido degrada sem marcar/rebaixar;
  existente variantes 🅴/[E]/sem com DEEZER_ID/ISRC, `tags`
  online renomeia só-marcador com proteções, offline reconcilia
  do arquivo, organize idem. Helper fino
  `deezer_dl/nucleo/explicito.py` sobre `marcador_explicito` do
  núcleo. Testes: `tests/unit/test_explicit_marcador_unico.py`.
- 2026-12-31: PR #91 (sem publicar): miss/timeout/exceção da capa
  Apple em `tags` cacheados por álbum (sem repetir a espera de 30 s
  por faixa); `tags --force` não implica `--force-covers` (troca de
  capa sem melhoria só explícita e com Apple validada,
  `embed_art=false` respeitado salvo `--force-covers`); letra
  sincronizada de origem desconhecida/local preservada no `--force`
  (dl/tags/lyrics, sem atribuir a fonte nova à restaurada) e
  candidata sem rank conhecido não grava; KuGou/Megalobiz contam
  como fonte conhecida; Atalho direto abre com `Deezer · Preparando`
  na thread principal; linha viva separada dos blocos com espaço na
  limpeza; CI (Ubuntu/Windows) contra ultra-core editável fixado no
  SHA do merge do core PR #112 (`e7b3ef7`), modelos coláveis iguais.
  Aparelho pendente: Pull e conferir Atalho/tags no a-Shell.
- 2027-01-02: incompleto honesto/espaçamento/PT (sem publicar):
  álbum inteiro marca `[INCOMPLETE]` ao falhar/fechar parcial e
  só desmarca com auditoria completa provada (letra/capa/tags/
  COMMENT/cover/booklet); sentinela `#incompleto:` p/ retry
  complementar sem rebaixar; erro de letra = parcial em
  resumo/fila/Atalho/eventos, ausência em pasta limpa não é
  falha; sem branco entre blocos pelo renderer único do núcleo
  (fallback antigo), motivo FLAC_24 agregado/conciso; PT
  `pt-BR` padrão, legado só-sincronizada normalizado, plano
  aposentado ao lado da sincronizada; CI pin core #136
  (`91cbc0f`). Testes `test_incompleto_honesto_espacamento_pt.py`.
  Aparelho pendente: Pull no Working Copy e conferir no a-Shell.
- 2027-01-02: DESTINO/versão/resumo (sem publicar): painel
  `Destino` com a qualidade prevista do catálogo/pedido
  (`[FLAC]`/`[FLAC 24]`/`[MP3 320]`, sem teto inventado) ou
  sondada dos existentes com DEEZER_ID provado, igual à pasta
  final (`destino_exibicao`/`etiqueta_prevista`, agregado do
  ultra-core; só exibição, plano/reserva intactos; playlist/
  retry/template sem `{quality_tag}` mostram a pasta real).
  Versão (`VERSION`/`title_version`) guardada em `Faixa.versao`/
  `ResultadoBusca.versao`, título sempre com ela depois do título
  (`titulo_com_versao` sobre `titulo_sem_versao` do núcleo) e
  filename idem; padrão `track_format`/`multiple_disc_track_format`
  e example/docs incluem `{version}` depois do título, sem duplicar;
  template customizado existente preservado, sem sobrescrever no
  config, 🅴 depois da versão como último token.
  Resumo álbum/faixa e Atalho: artista principal sem feat.
  Painel 1 branco antes/depois e viva única mesma linha em teste
  (`test_destino_qualidade_versao.py`). Aparelho pendente: Pull.
- 2027-01-02: renderer #137/pasta real (sem publicar): vista da
  faixa aberta na largada com título/índice e reusada no fecho
  (sequencial e paralelo, `ui/apresentacao.py`
  `abrir/com/fechar_vista_faixa`, fallback núcleo antigo sem
  `titulo=`); um branco Booklet -> primeiro `Baixando`, nenhum
  entre blocos, painel 1 antes/depois, paralelo sem
  ordenação/fila (flush à medida que acontece, sem `Baixando`
  duplicado/tardio), `tags` ordenado por álbum como antes; viva
  única após 5 s nomeando espera, viva de etapas local adiando a
  vigia do núcleo enquanto nomeia (timeout não congela);
  `configure` preserva estado de tela do renderer. Pasta pelo
  cálculo central do núcleo em qualquer qualidade
  (`[FLAC 16/44.1]`/Hi-Res real/`[MP3 320]`, misto lista reais
  sem prometer teto, desconhecida bloqueia); `organize` sonda
  arquivos por álbum e não divide misto. CI pin core #137
  (`4428d8b`). Testes `test_renderer_137_pasta_real.py`.
  Aparelho pendente: Pull nos clones e conferir no a-Shell.
