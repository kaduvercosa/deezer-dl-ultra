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

- Contrato de sessão externa `ULTRA_DL_FILA_SESSAO` e resumo JSON do Atalho.
  Até essa migração, o orquestrador bloqueia explicitamente links Deezer na
  fila compartilhada/Atalho, para não produzir um falso sucesso.
- Unificação do catálogo local, sincronização e retry da fila entre as três
  plataformas.
- Revisão dos módulos específicos do Deezer contra as interfaces atuais do
  Ultra-Core e cobertura adicional de regressão.

## Limite do mecanismo de mídia

O projeto usa somente a prévia oficial disponibilizada pela API pública.
O stream completo protegido não é descriptografado nem contornado. O código
Rust de referência foi consultado para compreender a separação entre API,
modelos, transporte e orquestração; a rotina de derivação de chaves e
quebra da proteção do stream não foi portada.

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
