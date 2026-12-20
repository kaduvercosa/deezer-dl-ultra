# SKILL — deezer-dl-ultra

Memória oficial do projeto. Atualizar as seções afetadas e o registro
de alterações a cada mudança; README só quando visível ao usuário.

## Desenho

- Irmão do qobuz/tidal/amazon ultra sobre o `ultra-core>=0.9.1,<0.10`:
  mesma organização/complexidade, comandos `dzdl`/`deezer-dl`, visual
  em painéis com `accent_color` (só comandos e rótulos antes de `:`
  coloridos), assistente em 6 etapas, config unificada, pool com
  backpressure, tags/letras/biblioteca locais.
- Catálogo/busca pela API pública oficial (`api.deezer.com`), sem
  login. Conta só por OAuth oficial de desenvolvedor (aplicativo
  próprio em developers.deezer.com; secret nunca gravado) ou
  `--token`; favoritos/playlists privadas por `/user/me/...`.
- **Stream completo é protegido: nunca implementar descriptografia
  nem contorno.** Download real = prévia oficial de 30s com
  `--preview` (setting `preview`); sem ela, erro claro por faixa,
  sentinela `.missing.txt`, `retry` coerente, dry-run sem gravar.
- Qualidade real em tudo: prévia é `MP3 prévia 30s`; tier pedido
  (0/1/2) chamado de tier. Tags nunca apagam valor com vazio;
  origem em `DEEZER_ID`.
- iOS/a-Shell: config/credenciais em `Documents/.deezer-dl-ultra`,
  pasta padrão `Deezer Downloads`, normalização de `~/...`, relativo,
  `$PWD` e container sem `/Documents` igual aos irmãos.
- Ponte local de `accent_color` nomeado até o ultra-core publicar a
  correção; depois remover.
- Código/comentários/mensagens/testes/commits em pt-BR. Não inventar
  endpoint/campo: API pública e OAuth documentados; resto degrada.
- Merge só com tudo correto (CI verde, review resolvido); release só
  com decisão do Eduardo e notas do changelog automático.

## Registro de alterações

- 2026-12-20: programa criado completo (0.1.0, sem publicar):
  catálogo público, OAuth guiado, prévia oficial, modos locais,
  docs pt-BR, CI com JUnit/qualidade bloqueante.
