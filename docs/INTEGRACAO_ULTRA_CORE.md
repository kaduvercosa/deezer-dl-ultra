# Integração com Ultra-Core 0.10.6

## Integrado nesta etapa

- Dependência alinhada em `ultra-core>=0.10.6,<0.11`.
- Pool de downloads concorrentes permanece em `ultra_core.pool.run_pool`.
- Tags e demais recursos compartilhados permanecem delegados ao núcleo.
- Downloads de binários públicos usam `ultra_core.http_cliente.make_sync_client`.
- Leitura de binários em blocos de 64 KiB, com limite defensivo de 25 MiB.
- O orquestrador `udl` reconhece links e prefixos `deezer:` e delega ao
  executável `dzdl`/`deezer-dl` ou ao módulo `deezer_dl`.

## Ainda pendente

- Reconhecimento do deezer no roteador do `udl` do ultra-core
  publicado (0.10.6 ainda sem deezer): até lá o deezer grava/lê os
  itens dele no mesmo diretório/formato da fila única, com nome
  `Artista — Título`, flags guardadas, Atalho de 32 caracteres
  ordenado por item (1 tela/s) e resumo total em texto puro.
  `fila baixar`/`retry` do deezer já consomem a ordem global
  delegando qobuz/tidal ao programa dono (sessão/posição/anel no
  ambiente, JSON interno agregado); o reconhecimento no `udl`
  publicado fecha o caminho inverso.
- Validar na conta real e no iPhone/a-Shell (ver
  `docs/maintenance/todo.md`).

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
causas. O recurso é opcional e requer `pip install "ultra-core[security]"`.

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
