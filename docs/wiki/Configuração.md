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
  (padrão `false`),
  `lyrics_auto_translation` (padrão `false`, opt-in; quando
  ativada, sem tradução humana, linhas são enviadas ao Google
  Tradutor web), `lyrics_translation_lang`,
  `lyrics_providers`, `only_synced_lyrics` (padrão `true`: só
  letra sincronizada, sem sincronia é descartada; `false`
  explícito aceita e nunca é sobrescrito pelo completar),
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
