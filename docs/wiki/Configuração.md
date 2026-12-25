# Configuração

`dzdl config reset` roda o assistente em 6 etapas (cor, login
pulável, pasta, qualidade, nomes, preferências — incluindo formato
e local da letra, word-sync e tradução automática opt-in com aviso
de envio ao Google). `dzdl config show|get|set|completar` edita sem
apagar comentários; credencial nunca mora no `config.ini`.

Chaves novas do núcleo: `lyrics_format` (lrc/ttml/ambos),
`lyrics_location` (embutida/arquivo/ambos), `lyrics_word_sync`,
`lyrics_auto_translation`, `ffmpeg_location`, `og_cover` (capa
Apple HQ), `musicbrainz`, `no_credits`. Extras Deezer: `preview`,
`app_id`, `multi_value_tags`, `interactive_layout`,
`interactive_skip_quality`, `adaptive_workers`, `pipeline`,
`limit_rate`, `delay`. `segment_workers`/`download_parts`
foram removidos (chave antiga é ignorada). Exemplo em
`docs/config.example.ini`.
