# TODO — deezer-dl-ultra

Estado: 0.1.0 não publicado no PyPI; ultra-core 0.10.8
publicado no PyPI; rota Deezer do `udl`/fila universal publicada
desde o ultra-core 0.10.7. A release do Deezer continua bloqueada
até o trusted publisher estar configurado e a validação no aparelho
ser concluída; tag/release/wiki seguem decisão do Eduardo.

- [ ] Validar na conta real e no iPhone/a-Shell: instalação
  editável pelo Working Copy (`python3 -m pip install -e .`, sem
  `--no-deps`), busca gateway/pública, álbum/faixa/playlist por
  URL e ID, download completo com ARL (backend embutido ou
  `blowfish`), `--preview` de ponta a ponta, login
  (`--arl`/`--web` no aparelho; `--browser`/`--from-browser` no
  desktop; OAuth), favoritos, assistente, Atalho com álbum
  inteiro, Hi-Res `quality = 3` em faixa sabidamente 24/192,
  capa Apple primeiro, painel/letra/`inspect`/`tags`.
- [ ] Conferir no GitHub depois de colar/mergear os workflows:
  Actions verdes (incl. smoke de build/Docker e Codecov na perna
  3.12), branch padrão `main`, devin-ai, secret `CODECOV_TOKEN`
  e checks `codecov/project`/`codecov/patch` postando (o
  auto-merge do Dependabot espera os dois).
- [ ] Pending publisher do PyPI (manual) antes de qualquer
  release; publicar só com decisão do Eduardo, notas do
  changelog automático integral, wiki só depois da versão
  lançada (o workflow exige a tag da release publicada).
- [ ] O piso do ultra-core passa a 0.10.8 nesta atualização; a
  integração Deezer no `udl`/fila está publicada desde 0.10.7.
  Validar delegação de ponta a ponta nas duas direções e manter o
  fallback local até os testes provarem que ele ficou obsoleto.
- [ ] Codecov: conferir painel (branch padrão `main`) e metas
  (projeto 70%, patch 60%) subindo com testes de verdade, nunca
  baixando para fechar check.
- ARL/gateway/browser login/descriptografia são atualizações do
  Eduardo na main: paridade/rebase não toca nem melhora esse
  mecanismo sem pedido explícito dele.
