# Cross-platform

Mesmo programa e comportamento em todas as plataformas; só muda o
que o sistema impõe (pastas nativas, extras que compilam).

| Plataforma | Instalação | Config/credenciais | Downloads padrão |
| :--- | :--- | :--- | :--- |
| iPhone/iPad (a-Shell) | `pip install -e . --no-deps` (+ `blowfish` opcional) | `Documents/.deezer-dl-ultra` | `Documents/Deezer Downloads` |
| Windows | `pip install -e ".[crypto,browser,cookies]"` | `%APPDATA%\deezer-dl-ultra` | Downloads do usuário |
| macOS | idem desktop | `~/Library/Application Support/deezer-dl-ultra` | Downloads do usuário |
| Linux | idem desktop | `$XDG_CONFIG_HOME/deezer-dl-ultra` ou `~/.config/deezer-dl-ultra` | Downloads do usuário |
| Termux (Android) | Python puro | `~/.config/deezer-dl-ultra` | `storage/shared/Download` com storage |

- Python 3.10–3.15 em todas; núcleo Python puro, sem compilar nada
  no a-Shell. Extras que compilam (`speed`: rapidfuzz/brotli) têm
  marker `sys_platform != 'ios'`.
- Login `--arl` oculto funciona no terminal do a-Shell; `--browser`
  (Playwright) e `--from-browser` são de desktop; `--web` sobe a
  página local guiada na porta 11113.
- Atalho `icloud:`/`~iCloud/` aponta para o iCloud do a-Shell;
  container antigo do a-Shell (UUID trocado) é autocorrigido na
  leitura do config (ver [[Instalação]]).

## CI

- Ubuntu: Python 3.10–3.15 em push/PR (cobertura/Codecov só na
  perna 3.12); Python novo 3.15t/3.16-dev e arm64
  (`ubuntu-24.04-arm`) só semanal/manual.
- Windows 3.10/3.13 em push/PR, sem máscara UTF-8 forçada (prova
  cp1252 de verdade).
- macOS só no semanal/manual (decisão de 2026-12-22: fila arm64
  escassa cancelava job sem runner); em PR/push os jobs macOS
  postam `skipping`.
- Ruff unificado, mypy/Vulture, build do pacote e da imagem Docker
  e canário diário da API pública completam os portões; modelos
  coláveis em `docs/ci-colavel/` no repositório.
