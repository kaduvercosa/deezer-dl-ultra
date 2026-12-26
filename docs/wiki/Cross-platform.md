# Cross-platform

Mesmo programa e comportamento em todas as plataformas; só muda o
que o sistema impõe (pastas nativas, extras que compilam).

| Plataforma | Instalação | Config/credenciais | Downloads padrão |
| :--- | :--- | :--- | :--- |
| iPhone/iPad (a-Shell) | Working Copy (clone/pull) + `python3 -m pip install -e .` | `Documents/.deezer-dl-ultra` | `Documents/Deezer Downloads` |
| Windows | clone + `pip install -e ".[crypto]"` | `%APPDATA%\deezer-dl-ultra` | Downloads do usuário |
| macOS | idem desktop | `~/Library/Application Support/deezer-dl-ultra` | Downloads do usuário |
| Linux | idem desktop | `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra` | Downloads do usuário |
| Termux (Android) | Python puro | `~/.config/deezer-dl-ultra` | `storage/shared/Download` com storage |

- Python 3.10–3.15 em todas (a-Shell: 3.13); núcleo Python puro,
  sem compilar nada no a-Shell e sem `git` lá (clone/pull pelo
  Working Copy). Extras com binário/compilação (`crypto`,
  `browser`, `cookies`, `speed`, `analyze`, `duplicates`) têm
  marker `sys_platform != 'ios'` e instalam vazios no iOS, com
  alternativa sem extra (ver [[Instalação]]).
- Login `--arl` oculto funciona no terminal do a-Shell; `--browser`
  (Playwright) e `--from-browser` são de desktop; `--web` sobe a
  página local guiada na porta 11113.
- Atalho `icloud:`/`~iCloud/` aponta para o iCloud do a-Shell;
  container antigo do a-Shell (UUID trocado) é autocorrigido na
  leitura do config (ver [[Instalação]]).

## CI

- Ubuntu: Python 3.10–3.15 em push/PR (cobertura/Codecov só na
  perna 3.12; as outras rodam sem `--cov`); Python novo
  3.15t/3.16-dev e arm64 (`ubuntu-24.04-arm`) só semanal/manual.
- Windows 3.10/3.13 em push/PR, sem máscara UTF-8 forçada (prova
  cp1252 de verdade).
- macOS só no semanal/manual (decisão de 2026-12-22: fila arm64
  escassa cancelava job sem runner); em PR/push os jobs macOS
  postam `skipping`.
- Ruff unificado (pin `ruff==0.17.8`), mypy/Vulture, build do
  pacote com smoke de instalação, imagem Docker com smoke e
  canário diário da API pública completam os portões; modelos
  coláveis em `docs/ci-colavel/` no repositório. Publicação no
  PyPI só em release publicada, depois dos mesmos portões.
