# DEEZER-DL-ULTRA

[![codecov](https://codecov.io/gh/kaduvercosa/deezer-dl-ultra/branch/main/graph/badge.svg)](https://codecov.io/gh/kaduvercosa/deezer-dl-ultra)



Terminal para o Deezer, irmão do `qobuz-dl-ultra`, `tidal-dl-ultra` e
`amazon-music-ultra`, sobre o núcleo compartilhado `ultra-core`
(`ultra-core>=0.10.8,<0.11`, Python 3.10–3.15): mesma organização,
mesmos modos, mesmo visual (painéis e caixas com `accent_color`),
mesma config, pool de downloads paralelos com backpressure, cliente
HTTP compartilhado, tags/letras/biblioteca e assistente de primeira
configuração em 6 etapas. Comandos: `dzdl` e `deezer-dl`.

> **Ainda não publicado no PyPI** (versão do código: 0.1.0):
> instale pelo clone do repositório (ver Instalação). A primeira
> publicação aguarda a configuração do trusted publisher do PyPI e
> validação no aparelho. O `ultra-core` 0.10.8 já está publicado e o
> pip o instala junto; a rota Deezer do `udl` e a fila universal
> chegaram ao núcleo publicado na 0.10.7. Deezer e `udl` usam o
> mesmo diretório/formato de fila e delegam Qobuz/Tidal ao dono.

## O que funciona

- **Downloads completos com ARL** (`dzdl dl <url>`): usa o Gateway autenticado
  (`gw-light.php`) + Media API (`media.deezer.com/v1/get_url`) respeitando o
  plano da sua conta, descriptografia `BF_CBC_STRIPE` em streaming (backend
  opcional `cryptography`, `pycryptodome` ou `blowfish`), fallback automático
  (`FLAC` → `MP3 320 kbps` → `MP3 128 kbps`), letras do Deezer e tags/capa
  reais com extensão `.flac` ou `.mp3`.
- **Login ARL pelo navegador** (`dzdl login`):
  - `--browser` (Playwright): abre `deezer.com/login`, captura e valida o `arl` automaticamente.
  - `--from-browser` (`browser-cookie3`): lê o `arl` de um navegador onde você já está logado.
  - `--web`: página local guiada em `http://127.0.0.1:11113/` (ao lado de Qobuz `11111` e Tidal `11112`).
  - `--arl` (padrão no terminal): colagem oculta compatível com iPhone/a-Shell.
  - `--oauth`: OAuth oficial de desenvolvedor.
  - Detalhes em `docs/LOGIN.md`.
- **Catálogo substituível** (`catalog_provider`, padrão
  `gateway,publica`): com ARL, gateway do player primeiro e API
  pública (`api.deezer.com`) só como fallback; sem login, pública.
  Busca interativa real sobre o seletor do núcleo
  (tabela/cartão/compacto, seleção única/múltipla, drill-down
  artista→álbuns→faixas, baixar/enfileirar, histórico, paginação,
  `-sq/--skip-quality`, fallback textual sem TTY/tela estreita),
  faixa, álbum, artista, playlist, chart.
  Links curtos (`link.deezer.com`, `deezer.page.link`,
  `dzr.page.link`) são resolvidos antes do parse.
- **Prévia oficial de 30s** com `--preview`: funciona sem login;
  baixa o MP3 de prévia que a API pública entrega, com tags (COMMENT
  nas 8 categorias do núcleo), capa por álbum (Apple HQ primeiro,
  capa do Deezer só como última opção se a Apple não encontrar;
  prioridade em `cover_priority`/`--cover-priority`, reuso avisado
  uma vez), letras só sincronizadas, sem exceção
  (`only_synced_lyrics = true`; sem sincronia é descartada em
  download/fila/retry/Atalho/`lyrics`/`tags`/`--force`, mesmo em
  saída ausente — `false` legado e `--no-only-synced-lyrics` são
  aceitos sem efeito e nunca reabrem plain; plain existente só
  sobe p/ sincronizada válida e, sem ela, fica intacta)
  dos provedores do
  núcleo (padrão `lyrics_format = lrc` + `lyrics_location =
  embutida`, `lyrics_word_sync = false` (Neutron só linha por
  linha: marcas por palavra/letra saem na conversão/`--force`;
  word-sync só explícito), sem `.lrc` solto —
  bilíngue intercalada original/tradução no mesmo timestamp,
  Neutron (`lyrics_translation_layout = juntas`, padrão de fato
  dos players, sem campo duplicado; `separadas` é opt-in —
  `LYRICS` só original e `LYRICS-<LANG>` só tradução, campo que
  nenhum player comum lê, tradução invisível na maioria deles;
  legado `lyrics_separate_translation` equivalente, layout
  explícito vence; TTML no bloco próprio e sidecar `.lrc`
  intercalado nos dois, sem duplicar; `--force` migra o
  existente preservando alternativa/outro idioma/multivalor);
  TTML/arquivo/ambos explícitos preservados, formato e
  local independentes; existente monolíngue sobe p/ bilíngue da
  fonte local — sidecar `.lrc`, TTML ou campo separado — e
  `--force` converte localmente quando a candidata nova não
  serve, sem apagar campo/TTML/sidecar fora da escolha;
  prioridade: tradução humana no idioma alvo (padrão pt-BR; Deezer primeiro) > tradução automática no alvo (opt-in) > tradução humana fora do alvo (ex.: EN) > monolíngue;
  tradução automática é **opt-in**, como nos
  irmãos (`lyrics_auto_translation = false` por padrão): quando
  ativada, sem tradução humana no alvo, as linhas da letra são enviadas ao
  Google Tradutor web não oficial, com original e tradução no mesmo
  timestamp) e
  qualidade real sondada (`MP3 prévia 30s · N kbps`) — nunca como
  FLAC/320. Confira os termos do Deezer para salvar/usar a prévia.
- **Paridade com os irmãos**: ReplayGain calculado
  (`tags --calcular-replaygain`, FFmpeg/EBU R128, só campos
  ausentes/zerados), `--no-*-tag`, `--verify-download` (decode com
  FFmpeg), blacklist (`-b arquivo`, padrão `blacklist.txt`),
  `--ui/--layout/--log-level`, hooks/webhook/ntfy/rescan
  (Navidrome/Subsonic, Plex, Jellyfin) e `--resume/--incremental`
  nos retroativos. Detalhes em `docs/COMANDOS.md`.
- **Download igual ao qobuz**: painel inicial do conteúdo, largada
  `[01/03] Baixando: Título`, sequencial com barra tqdm desde a
  largada e ramos ao vivo na árvore (`Letras`
  dentro dela, um só `└─ Concluído`), paralelo com bloco atômico na
  ordem de conclusão (Arquivo/Origem/Letras/Qualidade, sem ramo
  Capa) e resumo final do núcleo sem `[+]`; `Capa salva` e o
  booklet saem antes das faixas (também na retomada/existente;
  existente sai só ``Pulando:``, sem ``Baixando:`` antes). Pasta
  ``[INCOMPLETE]`` do mesmo álbum é retomada no lugar: completa
  letras/tags/capa sem rebaixar o áudio nem duplicar, e o marcador
  sai quando o álbum fecha (retry/``--force`` idem). Espera
  curta não polui; a partir de 5 s -- ou já, com motivo conhecido
  (resolvendo stream/conectando/retry) -- só a linha viva transitória
  (capa Apple/letra/áudio nomeados, provedor/tempo, spinner
  ASCII, flush) atualizando no mesmo lugar e virando a linha
  permanente ali mesmo (``Capa salva``/``Concluído``, sem pular
  linha nem branco dentro de Baixando/Concluído; respiro só
  entre blocos/painel): sequencial com a barra em linha própria
  e a viva colada abaixo dela, paralelo com viva agregada única
  no fim (pronta acima, viva embaixo; etapa e demora dividem a
  mesma linha, nunca duas);
  `sem resposta` aos ~18s, timeout `trocando de provedor`, tela
  estreita descendo pela guia vertical sem cortar nada e sem
  repetir índice/título da largada (só etapa/provedor/tempo).
- **Pipeline**: cliente HTTP reutilizado (keep-alive), capas por
  álbum e cascata de letras (motor único do lote) em paralelo
  sobrepostas ao download do áudio, entrega da letra fora do worker
  (`--no-pipeline` volta ao worker), planejamento de
  alvos/artista/playlist-como-álbuns/retry em paralelo,
  `--adaptive-workers`, `--delay`, `--limit-rate` (prévia/capa).
  `--segment-workers`/`--download-parts` removidos.
- **Modos locais completos**: `tags` (agrupado por álbum em
  FLAC/MP3/M4A/Opus/Ogg, gênero unificado, capas retroativas,
  TITLESORT/ALBUMSORT exatos iguais a TITLE/ALBUM também no
  download; explícita com exatamente um 🅴 como último token
  no nome/TITLE/TITLESORT, busca, tracklist/booklet, organize,
  retroativos, inspect, terminal e playlists -- nunca `[E]`
  novo, mesmo com template customizado ou sem `{explicit}` --
  e advisory completo, limpa sem marcador),
  `lyrics`, `duplicates` (conteúdo ou `--por-isrc`), `cleanup`,
  `organize` (preserva `Playlist/`; `--include-playlists` inclui) (relacionados + diário/`--undo`), `library`
  (listar/resumo/missing/history/review/reconcile/artistas/albuns/
  sem-letra/sem-tags), `stats`, `scan`
  (disco x catálogo), `sync-favorites`/`sync-playlist` com diff
  nominal e órfãs p/ `_removidas/`
  (`-y/--force/--download-new/--download-missing/--every`), `watch`
  de letras na pasta (retry com backoff, `--json`/`--limit`/`--undo`),
  `inspect` igual qobuz (navegador `prompt_toolkit`, relatório
  detalhado, espectro/autenticidade sem numpy, auditoria
  pasta/COMMENT x áudio real), `artists`,
  `fila` única udl/Qobuz/Tidal/Deezer, `adicionar`,
  `import-playlist` (matching ISRC/fuzzy 75/60 p/ pasta local),
  `export-playlist` Ultra Playlist v1 (`--force/--dry-run/--json`),
  `search` sem termo com menu tipo/favoritos, `lucky -n N` com os N
  primeiros, `retry`, perfis (também `DEEZER_DL_PERFIL`), hooks
  (`--exemplos`), `config` (backup/exportar/importar), `doctor`
  (sonda FFmpeg e origem pip/clone), `completion` do parser,
  `update -y`, Atalho do iOS (`--atalho` em
  dl/search/lucky/sync/import/retry, telas de 32 ordenadas, resumo
  total em texto puro); `tags`/`lyrics --undo` e `--force` nos
  modos locais.
- **Lixeira do iOS**: limpeza automática só no iOS/a-Shell
  (`~/Documents/.Trash` + `~/.Trash` validados, retenção 7 dias,
  teto 1024 MB, graça de 1h, no máximo 1x/24h; `trash_auto_clean`,
  `trash_retention_days`, `trash_max_size_mb` e
  `ULTRA_TRASH_AUTO_CLEAN=0/1`); roda em dl/fila/retry, doctor
  (item `Lixeira`; `--dry-run` só simula) e cleanup.
- Demora nunca fica muda: espera longa avisa operação/serviço/tempo/
  motivo. API pública pode desligar em 2027 (anunciado): com ARL o
  catálogo segue pelo gateway; sem login, erro claro. Canário diário
  vigia o fallback público. Chart/prévia seguem na pública.
- Caminhos por plataforma: Config/credenciais na pasta nativa de cada sistema (mesma matriz do tidal/ultra-core): iOS/a-Shell `Documents/.deezer-dl-ultra`, Windows `%APPDATA%\deezer-dl-ultra`, macOS `~/Library/Application Support/deezer-dl-ultra`, Linux `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra`, Termux `~/.config/deezer-dl-ultra`; instalação antiga em `~/.config` continua descoberta sem perda. Downloads padrão: `Deezer Downloads` na base do sistema (Documents no iOS, `storage/shared/Download` no Termux com storage, Downloads no desktop); atalho `icloud:`/`~iCloud/` aponta p/ o iCloud do a-Shell.
- iPhone/a-Shell: pasta padrão `Deezer Downloads`.
  Se o a-Shell for reinstalado e o container trocar de UUID, pasta
  gravada do container antigo com sufixo `Documents/...` é
  autocorrigida na leitura: regravada uma vez como
  `~/Documents/...` no config e o aviso some. Destino externo
  (iCloud/Arquivos) indisponível é preservado, sem regravar.
- Extras com binário/compilação (`crypto`, `browser`, `cookies`,
  `speed`, `analyze`, `duplicates`) têm marker
  `sys_platform != 'ios'`: no iOS/a-Shell eles instalam vazios, sem
  tentar compilar nada, e vale a alternativa sem extra --
  `cryptography` já embutido no a-Shell ou `blowfish` puro Python,
  login `--web`/`--arl`, fuzzy com `difflib` da biblioteca padrão,
  `inspect` sem numpy e `duplicates` por conteúdo/ISRC.

## Instalação

Ainda sem PyPI: é pelo clone. Requer Python 3.10–3.15; o pip
instala `ultra-core>=0.10.8,<0.11` e as demais dependências puras
junto (nada de `--no-deps`: sem elas o programa nem abre).

Desktop (Windows/macOS/Linux):

```sh
git clone https://github.com/kaduvercosa/deezer-dl-ultra
cd deezer-dl-ultra
pip install -e ".[crypto]"
dzdl doctor
```

O extra `crypto` é o backend de descriptografia do download
completo (alternativas: `pycryptodome` ou `blowfish` puro Python
instalados à parte). Login pelo navegador é opcional e separado:
`pip install -e ".[browser]"` + `playwright install chromium`
para `dzdl login --browser`, ou `pip install -e ".[cookies]"`
para `dzdl login --from-browser`; sem nenhum dos dois, `dzdl
login` (colagem oculta) e `dzdl login --web` funcionam. Extras
`speed`/`analyze`/`duplicates`/`keyring`/`all` estão no
`pyproject.toml`; nenhum é exigido pelo uso normal.

iPhone/iPad (a-Shell, Python 3.13): o a-Shell não tem `git` --
clone/atualize pelo Working Copy, abra a pasta do projeto no
a-Shell e instale editável, uma linha de cada vez:

```sh
cd ~/Documents/deezer-dl-ultra
python3 -m pip install -e .
python3 -m deezer_dl doctor
```

As dependências são Python puro e instalam sem compilar; os
extras compilados têm marker iOS e entram vazios (ver acima). O
backend de descriptografia usa o `cryptography` já embutido no
a-Shell; se o `doctor` disser que falta backend, `python3 -m pip
install blowfish` (puro Python) resolve. `python3 -m deezer_dl`
vale sempre, mesmo se o comando `dzdl` não estiver no PATH do
a-Shell. Atualizar: pull no Working Copy (o código editável já
reflete; só reinstale se o `pyproject.toml` mudar).

## Uso rápido

```sh
dzdl login          # a-Shell: abre deezer.com/login, cola ARL oculto; desktop: --browser/--web
dzdl auth
dzdl search "daft punk"
dzdl dl https://www.deezer.com/br/album/302127
dzdl dl https://www.deezer.com/br/album/302127 --preview   # sem login, 30s
dzdl doctor
```

## Qualidade

Qualidade mostrada é sempre a real do conteúdo entregue (`FLAC 24bit/192kHz`,
`FLAC 16bit/44,1kHz`, `MP3 320 kbps`, `MP3 128 kbps` ou `MP3 prévia 30s · N kbps`).
`quality = 3` é o padrão (valor já salvo no config é preservado;
`--quality 2` força FLAC CD) e é teto Hi-Res até 24-bit/192 kHz: pede
`FLAC_24` primeiro (token fresco principal e substituta), cai p/ `FLAC`/MP3 com
aviso e `--no-fallback` tenta só `FLAC_24`; só o arquivo sondado prova bits/taxa
reais (Hi-Res pode vir dentro do `FLAC`), e a pasta do álbum usa a
qualidade real em qualquer qualidade pedida (ex.: `[FLAC 16／44.1]`,
`[FLAC 24／192]`, `[MP3 320]`; barra de largura total porque `/` é
separador de caminho; misto lista as reais, ex.:
`[FLAC 24／192 · 16／44.1]`, sem prometer o teto). O `organize`
sonda os arquivos de cada álbum do mesmo jeito, sem dividir álbum
misto por qualidade. Entitlement Hi-Res é
tri-state (`can_stream_hires`: provado/não confirmado, nunca falso por default).
O programa consulta apenas a Media API com o `license_token` da própria conta
(sem forjar URLs legadas para contornar o plano); DRM detectado na entrega para
com erro claro, sem contorno. Tags nunca apagam valor existente com vazio.

Veredito Hi-Res na sua conta, com a credencial real já guardada localmente
(uma linha, sem segredo no comando nem na saída sanitizada; a-Shell idem):

```sh
dzdl doctor --canario-qualidade "<URL ou ID da faixa>"
```
## Desenvolvimento

```sh
pip install -e ".[dev-full]"   # "pytest>=9,<10", "ruff>=0.17.8", mypy, "vulture<3"
pre-commit install             # hooks do Ruff (.pre-commit-config.yaml)
```

Para acelerar atualizações, as skills do projeto ficam em [`skills/`](skills/README.md): o específico deste programa aqui e as regras compartilhadas dos programas ultra no ultra-core.

CI igual aos irmãos: testes Ubuntu Python 3.10–3.15 (cobertura e
Codecov só na perna 3.12; as outras rodam sem `--cov`), Windows
3.10/3.13 em push/PR e macOS só no semanal/manual, Ruff unificado
(pin `ruff==0.17.8`, lint + formato; correção só no disparo
manual), mypy/Vulture, build do pacote com smoke de instalação
(wheel instalado + `dzdl --version`) e da imagem Docker, canário
diário da API pública, Python novo (3.15t/3.16-dev) e arm64
semanais/manuais e merge automático só de minor/patch do
Dependabot após todos os portões verdes, Codecov incluído e sem
review pedindo mudança/thread aberta. Publicação no PyPI só em
release publicada, depois dos mesmos portões do PR; wiki só
depois de uma versão lançada. Modelos coláveis de todos os workflows em
`docs/ci-colavel/` (byte a byte com `.github/workflows/`); páginas da
wiki-fonte em `docs/wiki/`.
