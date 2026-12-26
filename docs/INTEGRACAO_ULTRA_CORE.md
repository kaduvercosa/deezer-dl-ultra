# Integração com Ultra-Core 0.10.6

Estado: deezer-dl-ultra 0.1.0 **não publicado no PyPI**;
ultra-core 0.10.6 publicado no PyPI; a integração do Deezer no
roteador/fila do `udl` está só na master do núcleo, depois da
0.10.6. Nada aqui anuncia lançamento de nenhum dos dois.

## Integrado nesta etapa

- Dependência alinhada em `ultra-core>=0.10.6,<0.11` (piso = versão
  publicada; teto antes do próximo minor, que pode mudar a API
  interna 0.x).
- Pool de downloads concorrentes permanece em `ultra_core.pool.run_pool`.
- Tags e demais recursos compartilhados permanecem delegados ao núcleo.
- Downloads de binários públicos usam `ultra_core.http_cliente.make_sync_client`.
- Leitura de binários em blocos de 64 KiB, com limite defensivo de 25 MiB.
- Na master do núcleo (ainda não no 0.10.6 do PyPI), o
  orquestrador `udl` reconhece links do Deezer e delega ao
  executável `dzdl`/`deezer-dl` ou ao módulo `deezer_dl`; com o
  núcleo publicado, quem delega é o deezer (fila baixar/retry
  consumindo a ordem global e chamando qobuz/tidal donos).

## Ainda pendente

- Publicar a integração do deezer no roteador do `udl` (hoje só
  na master do núcleo; o 0.10.6 do PyPI ainda não reconhece
  Deezer): até lá o deezer grava/lê os itens dele no mesmo
  diretório/formato da fila única, com nome `Artista — Título`,
  flags guardadas, Atalho de 32 caracteres ordenado por item
  (1 tela/s) e resumo total em texto puro. `fila baixar`/`retry`
  do deezer já consomem a ordem global delegando qobuz/tidal ao
  programa dono (sessão/posição/anel no ambiente, JSON interno
  agregado); o reconhecimento no `udl` publicado fecha o caminho
  inverso e só então o pin pode subir.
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
