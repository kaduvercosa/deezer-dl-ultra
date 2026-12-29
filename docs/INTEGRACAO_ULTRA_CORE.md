# Integração com Ultra-Core 0.10.8

Estado: deezer-dl-ultra 0.1.0 **não publicado no PyPI**;
ultra-core 0.10.8 publicado no PyPI. A rota Deezer do `udl` e a
fila universal foram publicadas no núcleo desde a 0.10.7. A
primeira release do Deezer ainda aguarda trusted publisher no PyPI
e validação no aparelho; nenhum lançamento é anunciado aqui.

## Integrado nesta etapa

- Dependência alinhada em `ultra-core>=0.10.8,<0.11` (piso = versão
  publicada; teto antes do próximo minor, que pode mudar a API
  interna 0.x).
- Pool de downloads concorrentes permanece em `ultra_core.pool.run_pool`.
- Tags e demais recursos compartilhados permanecem delegados ao núcleo.
- Downloads de binários públicos usam `ultra_core.http_cliente.make_sync_client`.
- Leitura de binários em blocos de 64 KiB, com limite defensivo de 25 MiB.
- Desde o ultra-core 0.10.7 publicado no PyPI, o `udl` reconhece
  links Deezer e delega a `dzdl`/`deezer-dl` ou ao módulo
  `deezer_dl`. O núcleo 0.10.8 já está publicado; o Deezer usa a
  mesma fila universal e delega Qobuz/Tidal ao programa dono.

## Ainda pendente

- Validar na conta real e no iPhone/a-Shell (ver
  `docs/maintenance/todo.md`), incluindo delegação nos dois
  sentidos. Manter o fallback local até a validação confirmar se
  ele ainda é necessário; não remover por suposição.
- Configurar e verificar o trusted publisher do Deezer no PyPI;
  só então preparar a tag/release 0.1.0, com changelog integral.

## Mecanismo de mídia (main do Eduardo)

Downloads completos com login ARL, gateway, browser login e
descriptografia são atualizações do Eduardo na main (ver
`README.md` e `docs/LOGIN.md`); a paridade com os irmãos não toca
nem melhora esse mecanismo. Sem ARL, o download é a prévia oficial
de 30s com `--preview`; sem ARL e sem `--preview`, erro claro por
faixa com sentinela/`retry` coerentes.

## Criptografia local do Ultra-Core

O núcleo também oferece `ultra_core.criptografia` para criptografar e
recuperar bytes/arquivos que pertençam ao usuário. A implementação usa
AES-256-GCM, nonce e salt aleatórios, derivação de chave scrypt e autenticação
integrada; senha incorreta e conteúdo adulterado falham sem distinguir as
causas. O recurso é opcional e requer o extra `security` do núcleo
instalado (`pip install "ultra-core[security]"` onde o núcleo já
está publicado; no clone do deezer, `pip install -e ".[crypto]"`
traz o `cryptography` do backend do programa).

Exemplo para dados locais autorizados:

```python
from ultra_core.criptografia import criptografar, descriptografar

pacote = criptografar(b"meus dados", "uma senha forte")
originais = descriptografar(pacote, "uma senha forte")
```

Essa API não implementa formatos de DRM nem descriptografa streams de
serviços de terceiros. A rotina `crypto.rs` do repositório Rust de referência
foi deliberadamente excluída da migração por estar vinculada à derivação de
chaves e à descriptografia do stream protegido do Deezer.
