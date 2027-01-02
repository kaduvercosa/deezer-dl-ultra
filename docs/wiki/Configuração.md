# Configuração

`dzdl config reset` roda o assistente em 6 etapas (cor, login
pulável, pasta, qualidade, nomes, preferências — incluindo formato
e local da letra, word-sync e tradução automática -- opt-in como
nos irmãos, com aviso de envio ao Google) e retoma da etapa gravada se interrompido.
`dzdl config show|path|get|set|reset|completar|perfis|preferencias|backup|exportar|importar|validar` edita sem apagar
comentários; credencial nunca mora no `config.ini` (fica em
`credentials.json`, `0600`, via `dzdl login` — ver [[Login]]).
Perfis: `dzdl perfil`/`perfis`, `--perfil <nome>` em qualquer
comando.

Exemplo comentado completo em `docs/config.example.ini` no
repositório. Chaves principais:

- **Pasta e qualidade**: `directory`, `quality` (tier/teto pedido:
  0=MP3 128, 1=MP3 320, 2=FLAC, 3=teto Hi-Res FLAC até 24/192
  pedindo `FLAC_24` primeiro; padrão 3, valor já salvo é
  preservado e `--quality 2` força FLAC CD — a real é sempre por faixa, ver
  [[Qualidade-e-prévia]]), `allow_quality_fallback`, `preview`,
  `app_id` (OAuth).
- **Visual**: `accent_color` (nome básico ou `R;G;B;`; inválida cai
  na cor padrão com aviso, nunca bloqueia comando),
  `interactive_layout`, `interactive_skip_quality`,
  `interactive_sort_date`, `progress_bar`, `progress_json`.
  `--ui` (densidade) é só flag da execução, não mora no config.
- **Nomes**: `folder_format`, `track_format`, `playlist_folder`,
  `multiple_disc_track_format`, `multiple_disc_prefix`,
  `continuous_track_numbers`, `artists_with_comma`.
- **Desempenho**: `max_workers`, `adaptive_workers`, `pipeline`,
  `check_storage`, `retries`, `delay`, `requests_per_minute`,
  `limit_rate`.
- **Lixeira do iOS** (só iOS/a-Shell): `trash_auto_clean` (padrão
  `true`), `trash_retention_days` (7), `trash_max_size_mb` (1024;
  0 = sem teto); `ULTRA_TRASH_AUTO_CLEAN=0/1` sobrescreve a
  automática. `segment_workers`/`download_parts` foram removidos
  (chave antiga é ignorada).
- **Letras e capas**: `lyrics`, `synced_lyrics`, `save_lrc`
  (legado, padrão `false`; quem manda é o local),
  `lyrics_format` (lrc padrão/ttml/ambos), `lyrics_location`
  (embutida padrão/arquivo/ambos), `lyrics_word_sync`
  (padrão `false` na ausência: linha por linha; `true` explícito
  preservado),
  `lyrics_auto_translation` (padrão `false`, opt-in; quando
  ativada, sem tradução humana, linhas são enviadas ao Google
  Tradutor web), `lyrics_translation_layout` (`juntas` padrão:
  original e tradução intercalados no `LYRICS`, mesmo timestamp,
  sem campo duplicado; `separadas` opt-in: `LYRICS` só original
  e `LYRICS-<LANG>` só tradução — nenhum player comum lê esse
  campo, tradução invisível na maioria dos players; legado
  `lyrics_separate_translation` true/false equivale e o layout
  explícito vence), `lyrics_translation_lang`,
  `lyrics_providers`, `only_synced_lyrics` (regra absoluta `true`:
  só letra sincronizada, sem sincronia é descartada; `false`
  legado é aceito sem efeito e nunca reabre plain),
  `og_cover` (capa Apple
  HQ), `cover_priority` (prioridade da capa: `apple,deezer` é o
  padrão — Deezer só como última opção se a Apple não encontrar;
  `deezer,apple` inverte, `apple`/`deezer` usam só uma fonte;
  flag `--cover-priority`; `og_cover = false`/`--no-og-cover`
  desliga a Apple), `embed_art`, `save_cover_file`, `embedded_art_size`,
  `saved_art_size`. Ver [[Letras]].
- **Tags**: `multi_value_tags`, `musicbrainz`, `no_credits` e os
  toggles `no_*_tag` (ex.: `no_genre_tag`, `no_replaygain_tag`,
  `no_isrc_tag`: ligado não grava e remove a tag existente).
- **Catálogo**: `catalog_provider` (`gateway,publica` padrão: com
  ARL gateway primeiro, pública fallback; sem login, pública).
- **Rede e hooks**: `proxy`, `ffmpeg_location`, `events_file`,
  `on_complete`, `on_error`, `on_finish`, `hook_timeout`,
  `hook_http_timeout`, `webhook_events`, `ntfy_events`, `rescan`,
  `subsonic_url`/`subsonic_user`, `plex_url`/`plex_section`,
  `jellyfin_url`, `blacklist` (segredos de webhook/ntfy/servidores
  não entram no config gerado nem são exibidos).
- **Biblioteca**: `no_database`, `write_sentinel`, `albums_only`,
  `no_m3u`, `playlist_as_albums`, `smart_discography`,
  `verify_after_download`, `default_limit`.

Valor existente nunca é apagado com vazio: só substituído por valor
novo.

## Todas as chaves

Explicação de cada chave do `config.ini` (o mesmo texto vai como
comentário no config gerado e em `docs/config.example.ini`):

- `accent_color` — cor de destaque R;G;B ou nome (ex.: red, vermelho)
- `adaptive_workers` — adaptativo AIMD: sobe com sucesso, corta em 429/stall (avisa)
- `albums_only` — só álbuns completos
- `allow_quality_fallback` — aceitar qualidade menor quando a pedida não existe
- `app_id` — app_id do seu aplicativo Deezer (OAuth)
- `artists_with_comma` — nomes de artista com vírgula protegidos, separados por ; (ex.: Earth, Wind & Fire)
- `assistente_incompleto` — interno do assistente (0-6); não edite à mão (dzdl -r recomeça)
- `before_date` — só lançamentos até esta data (YYYY-MM-DD ou YYYY)
- `blacklist` — arquivo com palavras-chave para ignorar (só vale se existir)
- `catalog_provider` — catálogo: gateway,publica (ARL primeiro, pública fallback) | publica,gateway | gateway | publica
- `check_storage` — verificar espaço antes de baixar
- `continuous_track_numbers` — numeração contínua entre discos (posição no álbum inteiro)
- `cover_priority` — prioridade da capa: apple,deezer (Deezer por último) | deezer,apple | apple | deezer
- `default_limit` — limite padrão de itens por busca/lote
- `delay` — pausa (s) entre faixas
- `directory` — pasta de downloads (padrão por plataforma; ver config de exemplo)
- `disable_keyring` — legado sem efeito: credencial mora em credentials.json (0600), sem keyring
- `embed_art` — embutir a capa no arquivo
- `embedded_art_size` — tamanho da capa embutida: org (original) ou pixels (ex.: 1000)
- `eps` — discografia: baixar só os EPs
- `events_file` — arquivo NDJSON de eventos
- `fallback_folder_format` — formato de pasta reserva quando folder_format falha
- `ffmpeg_location` — pasta ou arquivo do FFmpeg (vazio = ambiente/$APPDIR/bin/PATH)
- `filter_label` — só lançamentos desta gravadora (nome)
- `folder_format` — template da pasta do álbum ({album_artist}, {album_title}, {year}, {quality_tag}...)
- `hook_http_timeout` — prazo (s) das requisições dos hooks
- `hook_timeout` — prazo (s) dos comandos de hook (on_complete/on_error/on_finish)
- `interactive_layout` — layout da lista interativa
- `interactive_skip_quality` — busca interativa não pergunta a qualidade (-sq)
- `interactive_sort_date` — busca interativa ordena por data de lançamento
- `jellyfin_url` — URL do servidor Jellyfin
- `limit_rate` — limite de taxa da prévia/capa (ex.: 500K, 5M)
- `lyrics` — buscar e embutir letra sincronizada
- `lyrics_auto_translation` — tradução automática opt-in pelo Google Tradutor web não oficial (linhas da letra enviadas ao Google) sem tradução humana
- `lyrics_format` — formato da letra: lrc, ttml ou ambos
- `lyrics_location` — local da letra: embutida, arquivo ou ambos
- `lyrics_separate_translation` — legado: `true` = `lyrics_translation_layout = separadas`, `false` = `juntas` (layout explícito vence)
- `lyrics_translation_layout` — tradução nas tags: `juntas` (padrão, intercalada no `LYRICS` mesmo timestamp, sem duplicata) ou `separadas` (opt-in, `LYRICS` só original e `LYRICS-<LANG>` só tradução; maioria dos players não lê o campo separado)
- `lyrics_providers` — provedores de letra permitidos, separados por vírgula (vazio = cascata completa)
- `lyrics_translation_lang` — idioma alvo da tradução da letra (padrão pt-BR; vazio = sem tradução)
- `lyrics_ttml` — legada: migra para lyrics_format/lyrics_location=ambos
- `lyrics_word_sync` — sincronia por palavra (padrão `false`: LRC/TTML linha por linha; `true` explícito preserva palavra por palavra, tradução no mesmo timestamp/`begin`)
- `max_workers` — arquivos/faixas em paralelo (teto por modo; adaptativo pode ajustar)
- `multi_value_tags` — uma tag por valor (artista/gênero) em vez de valores juntos por vírgula
- `multiple_disc_one_dir` — vários discos numa pasta só (sem subpasta por disco)
- `multiple_disc_prefix` — prefixo da subpasta de disco (ex.: CD {disc_number:02d})
- `multiple_disc_track_format` — formato da faixa em vários discos (padrão com {version} depois do título, sem duplicar; customizado existente preservado)
- `musicbrainz` — gravar IDs do MusicBrainz quando título/versão/álbum/artista conferem
- `no_album_artist_tag` — não gravar a tag (no_album_artist_tag)
- `no_album_title_tag` — não gravar a tag (no_album_title_tag)
- `no_album_url_tag` — não gravar a tag (no_album_url_tag)
- `no_composer_tag` — não gravar a tag (no_composer_tag)
- `no_conductor_tag` — não gravar a tag (no_conductor_tag)
- `no_copyright_tag` — não gravar a tag (no_copyright_tag)
- `no_credits` — não gerar o arquivo Tracklist.txt (créditos e notas do álbum)
- `no_credits_tag` — não gravar a tag (no_credits_tag)
- `no_database` — não gravar o catálogo local (sync-db só grava com --force)
- `no_disc_number_tag` — não gravar a tag (no_disc_number_tag)
- `no_disc_total_tag` — não gravar a tag (no_disc_total_tag)
- `no_ensemble_tag` — não gravar a tag (no_ensemble_tag)
- `no_explicit_tag` — não gravar a tag (no_explicit_tag)
- `no_genre_tag` — não gravar a tag (no_genre_tag)
- `no_isrc_tag` — não gravar a tag (no_isrc_tag)
- `no_label_tag` — não gravar a tag (no_label_tag)
- `no_link_tags` — não gravar a tag (no_link_tags)
- `no_m3u` — não gerar .m3u de playlist
- `no_media_type_tag` — não gravar a tag (no_media_type_tag)
- `no_release_date_tag` — não gravar a tag (no_release_date_tag)
- `no_release_type_tag` — não gravar a tag (no_release_type_tag)
- `no_replaygain_tag` — não gravar a tag (no_replaygain_tag)
- `no_track_artist_tag` — não gravar a tag (no_track_artist_tag)
- `no_track_number_tag` — não gravar a tag (no_track_number_tag)
- `no_track_title_tag` — não gravar a tag (no_track_title_tag)
- `no_track_total_tag` — não gravar a tag (no_track_total_tag)
- `no_upc_tag` — não gravar a tag (no_upc_tag)
- `no_work_tag` — não gravar a tag (no_work_tag)
- `notificar` — notificação do sistema ao fim do download
- `ntfy_events` — eventos do ntfy (vazio = só sessão concluída)
- `og_cover` — buscar a capa em alta resolução na Apple (com prova de identidade)
- `on_complete` — comando ao concluir um lançamento
- `on_error` — comando em erro de lançamento
- `on_finish` — comando ao terminar o lote
- `only_synced_lyrics` — só letra sincronizada, sem exceção (false legado sem efeito)
- `pipeline` — pipeline rede/pós: vaga de rede liberada ao fim do áudio; letra pré-buscada e entregue fora do worker
- `playlist_as_albums` — playlist como álbuns
- `playlist_folder` — template da pasta de playlist (padrão Playlist/{playlist_name})
- `plex_section` — id(s) da biblioteca de música no Plex (vírgula)
- `plex_url` — URL do servidor Plex
- `preview` — baixar a prévia oficial de 30s
- `progress_bar` — barra de progresso sequencial
- `progress_json` — progresso em JSON
- `proxy` — proxy HTTP(S); vazio = direto/env
- `quality` — qualidade pedida: 0=MP3 128, 1=MP3 320, 2=FLAC, 3=teto Hi-Res FLAC (real sondada)
- `requests_per_minute` — teto de requisições por minuto ao Deezer (limitador compartilhado)
- `rescan` — servidores p/ reescanear no fim: navidrome, subsonic, plex, jellyfin
- `retries` — tentativas por faixa/requisição antes de falhar
- `save_cover_file` — gravar cover.jpg solto
- `save_lrc` — legado: arquivo .lrc (quem manda é lyrics_location; padrão embutida)
- `saved_art_size` — tamanho do cover.jpg solto: org (original) ou pixels (ex.: 1000)
- `since_date` — só lançamentos a partir desta data (YYYY-MM-DD ou YYYY)
- `smart_discography` — discografia sem duplicatas/edições repetidas do mesmo lançamento
- `subsonic_url` — URL do servidor Navidrome/Subsonic
- `subsonic_user` — usuário do Navidrome/Subsonic
- `synced_lyrics` — letra sincronizada, sem exceção (false legado sem efeito)
- `track_format` — template do nome da faixa ({track_number}, {track_title_base}, {version} depois do título no padrão, sem duplicar; 🅴 depois da versão, último token, {explicit} não posiciona; customizado existente preservado)
- `trash_auto_clean` — limpar a lixeira do a-Shell/iOS automaticamente (só no iOS)
- `trash_max_size_mb` — teto da lixeira do iOS em MB (0 = sem teto; graça de 1 hora)
- `trash_retention_days` — dias na lixeira do iOS antes de apagar (0 = sem espera)
- `verify_after_download` — decodificar com ffmpeg após baixar p/ detectar corrupção
- `webhook_events` — eventos do webhook (vazio = lançamento e sessão concluídos)
- `write_sentinel` — gravar sentinela .missing.txt p/ retry do que faltou
