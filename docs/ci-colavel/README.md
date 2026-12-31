# Modelos de workflow coláveis

O app do GitHub não grava arquivos em `.github/workflows/` (403, sem
permissão de Workflows), então os workflows que precisam mudar ficam
aqui como modelo, prontos para o dono colar substituindo o arquivo de
mesmo nome em `.github/workflows/` deste repositório
(`kaduvercosa/deezer-dl-ultra`). Depois de colar, conferir um run verde
na aba Actions antes de afirmar que o workflow existe.

Estado em 2026-12-29: **todos** os 14 workflows têm modelo
(inclui o chamador `auditoria-semanal.yml` da auditoria
compartilhada do ultra-core, foco em assincronicidade + novidades deduplicadas em
issue única, reutilizável fixado por SHA, segunda 09:00 America/Recife +
manual)
aqui, **byte a byte idênticos** aos de mesmo nome em
`.github/workflows/` neste clone (teste
`tests/unit/test_ci_colavel.py` reprova divergência). As mudanças
desta fatia (cobertura só na perna 3.12 de verdade, pin do Ruff,
faixas de mypy/pytest, smoke no build/Docker, `workflow_call` nos
portões reusados pelo `pypi.yml`, Codecov/review no auto-merge do
Dependabot e trava de release no `publicar-wiki.yml`) ainda
**não** foram coladas nem rodaram no GitHub: só valem depois da
colagem/merge e de um run verde na aba Actions. O Ruff é um arquivo só (`ruff.yml` unificado: job
`conferir` bloqueante em push/PR; job `corrigir` só no disparo manual
com `corrigir: true`); não há `ruff-autofix.yml`. Hooks locais do
mesmo Ruff em `.pre-commit-config.yaml` (rev `v0.17.8`, piso igual no
extra `dev-full`).

| Modelo aqui | Destino | Estado |
| :--- | :--- | :--- |
| `tests.yml` | `.github/workflows/tests.yml` | Idêntico ao ativo neste clone: Ubuntu, Python 3.10–3.15, cobertura/Codecov só na perna 3.12 (as outras sem `--cov` e sem pytest-cov), JUnit só na falha (7 dias), sem upgrade de pip. Reutilizável (`workflow_call`) pelo `pypi.yml`. |
| `tests-crossplatform.yml` | `.github/workflows/tests-crossplatform.yml` | Idêntico ao ativo: Windows 3.10/3.13 em push/PR; macOS (`macos-15`/3.10 e `macos-latest`/3.13) **só** no semanal (segunda 06:00 UTC) e no manual — em PR/push os jobs macOS postam `skipping` e consomem 0 runner. Sem `PYTHONUTF8` forçado. |
| `tests-python-novo.yml` | `.github/workflows/tests-python-novo.yml` (novo) | Modelo novo da fatia 3, aguardando colagem/merge: semanal/manual leve, nenhum minuto de PR/push; Python 3.15t free-threaded como job normal (`--only-binary=:all:`) e 3.16-dev experimental (`continue-on-error`); instalação mínima sem `[all]` (+ `cryptography`, que a suíte exige); `DeprecationWarning` do `deezer_dl` como erro. Depois de colar, rodar manual uma vez e conferir. |
| `arm64-semanal.yml` | `.github/workflows/arm64-semanal.yml` (novo) | Modelo novo da fatia 3, aguardando colagem/merge: semanal/manual em `ubuntu-24.04-arm` / Python 3.13, instalação leve sem `[all]`/`[dev]`. Depois de colar, rodar manual uma vez e conferir. |
| `docker.yml` | `.github/workflows/docker.yml` | Build fresco da imagem (`python:3.13-slim` + `pip install ".[crypto]"`, usuário sem privilégios) sem publicar e sem cache de layers, em push/PR/manual e reutilizável pelo `pypi.yml`; smoke `dzdl --version` + não-root; sem filtro `paths:` para o check `Validate Docker image` sempre postar. |
| `build.yml` | `.github/workflows/build.yml` | `python -m build` (wheel + sdist) em PR/tag/manual e reutilizável pelo `pypi.yml`; smoke de instalação do wheel em venv limpo (`dzdl`/`deezer-dl`/`python -m deezer_dl --version`); artefato só fora de PR, retenção de 14 dias. |
| `dependabot-auto-merge.yml` | `.github/workflows/dependabot-auto-merge.yml` (novo) | Modelo novo da fatia 3, aguardando colagem/merge: merge automático só de minor/patch do Dependabot e só depois de todos os portões verdes (6 Pythons, Windows, macOS `skipping` em PR, Ruff, Qualidade, Build, Docker, `codecov/project` e `codecov/patch`) e sem review pedindo mudança/thread aberta; major nunca entra. As atualizações em si vêm do `.github/dependabot.yml` (semanal, segunda 06:00 America/Recife). |
| `ruff.yml` | `.github/workflows/ruff.yml` | Idêntico ao ativo: unificado, pin `ruff==0.17.8` (= rev do pre-commit), `conferir` (`Static checks`, só leitura) com `ruff check .` + `ruff format --check .` no repositório inteiro; `corrigir` só manual com `corrigir: true` (`ruff check --select I --fix`, `ruff check . --fix`, `ruff format .`, commit automático e conferência do SHA novo). Reutilizável pelo `pypi.yml`. |
| `qualidade.yml` | `.github/workflows/qualidade.yml` | Idêntico ao deste clone; a fatia 3 retirou o `schedule` semanal (mypy/Vulture são estáticos) — aguardando colagem/merge. Instala só o que roda (projeto sem extras + `mypy>=1.15,<2` + `vulture>=2.11,<3`, mesmas faixas do `dev-full`). Reutilizável pelo `pypi.yml`. |
| `canary.yaml` | `.github/workflows/canary.yaml` | Idêntico ao ativo: diário/manual, fora de PR; sonda pública sem conta + contrato de entitlement/canário só com mock/fixture, sem segredo. |
| `changelog.yml` | `.github/workflows/changelog.yml` | Idêntico ao ativo: reutilizável do qobuz-dl-ultra pinado por SHA completo; em tag gera as notas e o artifact `changelog-<tag>` só com `changelog.md` integral. |
| `publicar-wiki.yml` | `.github/workflows/publicar-wiki.yml` | Manual e só após lançamento: exige a tag da release já publicada, confere tag × `__version__` e release não-rascunho antes de publicar `docs/wiki/` (trava anti-pasta-vazia); apaga a branch `wiki-publicacao-temp` só após sucesso. Nunca disparar só para conferir. |
| `pypi.yml` | `.github/workflows/pypi.yml` | Só em release publicada; mesmos portões do PR via reutilizáveis (testes, cross-platform, Ruff, qualidade, build, Docker) + conferência tag × `__version__` + smoke do wheel antes do publish (`pypa/gh-action-pypi-publish` pinado por SHA completo `7245906fb61fa33a13554f9d5fb856fe61758086`). Nunca disparar só para conferir; publicar é decisão do Eduardo. |

Ao mudar qualquer workflow no futuro: atualizar o modelo aqui na mesma
fatia, o dono cola por cima do ativo, e a linha de estado desta tabela
só volta a "colado e idêntico" depois de conferir o conteúdo ativo e um
run verde na aba Actions (python-novo e arm64 pelo botão manual,
`workflow_dispatch`; `pypi.yml` e `publicar-wiki.yml` nunca disparar só
para conferir).
