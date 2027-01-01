# deezer-dl-ultra - arquitetura e comandos

Volte para a [skill do deezer-dl-ultra](../SKILL.md). Confira no código
antes de confiar; comandos detalhados em
[docs/COMANDOS.md](../../../docs/COMANDOS.md).

## Mapa de módulos (`deezer_dl/`)

| Área | Onde | O que guarda |
| :--- | :--- | :--- |
| Entrada e CLI | `cli/`, `__init__.py`, `__main__.py`, `selecao.py` | comandos `dzdl`/`deezer-dl`, home em painéis do núcleo, busca interativa |
| API e catálogo | `api/` | gateway com ARL, API pública como fallback, login browser/ARL/OAuth (mecanismo do dono, não tocar sem pedido) |
| Download | `downloads/` | stream completo e prévia, pipeline de capa/letra, qualidade sondada, sentinela |
| Tags e capa | `tags/` | COMMENT 8 categorias, `multi_tags`, capa Apple primeiro e Deezer por último |
| Letras | `letras/` | ponte para a cascata do núcleo, só sincronizada sem exceção (`only_synced_lyrics=true`, `false` legado sem efeito), teto total por faixa, formato x local |
| Biblioteca | `biblioteca/`, `fila.py` | catálogo local, progresso retroativo, fila única com fallback local |
| Configuração | `configuracao/` | settings, perfis, caminhos por plataforma (a-Shell incluso) |
| Terminal e automação | `ui/`, `automacao.py`, `nucleo/` | painéis iguais ao qobuz, hooks/webhook/ntfy sem expor segredo, pontes para o ultra-core |

## Comandos

33 comandos de topo no parser (+ 8 subcomandos de `fila`);
aliases e flags por comando em
[docs/COMANDOS.md](../../../docs/COMANDOS.md) (fonte conferida no
parser: `--json`/`--dry-run`/`--force`/`--quiet`, códigos de
saída 0/1/2/10/130).

```text
dzdl                   # home (logo, versão, sessão, painéis)
dzdl login             # ARL oculto (a-Shell); desktop --browser/--from-browser/--web; --oauth/--token
dzdl auth|logout       # estado do login (--json) / apagar sessão
dzdl search [termo]    # i/interactive/fun; gateway com ARL, pública fallback
dzdl dl <url|id>       # faixa, álbum, playlist ou artista; --preview sem login
dzdl lucky <termo>     # N primeiros resultados (-n, teto 100)
dzdl sync-playlist <url> / sync-favorites / watch [pasta]
dzdl import-playlist / export-playlist   # ip; Ultra Playlist v1
dzdl tags [pasta]      # retag agrupado por álbum, --offline, ReplayGain
dzdl lyrics [pasta]    # formato x local; só sincronizada; tradução automática opt-in
dzdl inspect <alvo>    # navegador prompt_toolkit sem caminho, igual ao qobuz
dzdl organize|library|scan|stats|duplicates|cleanup|artists|sync-db
dzdl fila [adicionar|listar|nome|repetir|retry|remover|limpar|baixar]
dzdl adicionar <url> / retry [pasta]     # add; fila única entre portas
dzdl doctor            # check; login, stream/backend, ultra-core, pasta, catálogo
dzdl config|perfil|perfis                # cfg/profiles; --json/--dry-run/--force
dzdl completion|update|hooks|atalho      # upgrade; update --check sai 10
dzdl dl --atalho <url> # Atalho do iOS: telas de 32 ordenadas, resumo em texto puro
```

Link curto (`link.deezer.com`, `deezer.page.link`, `dzr.page.link`) e
`deezer://` resolvem antes de rotear; discografia de artista tem teto
paginado configurável, não corte fixo silencioso, e cada corte é avisado.
Toda porta vale igual (`dzdl`, `deezer-dl`, módulo, delegado pelo `udl`),
no direto, na fila, no retry e no Atalho. Flag nova se audita em todos os
modos que ela deveria afetar e chave de config nova entra no assistente,
no `config`, no doctor e na documentação na mesma fatia.

## Armadilhas conhecidas

- Gateway só nos métodos provados; chart/prévia na pública. Cliente de
  terceiros da API pública já foi avaliado e descartado como dependência:
  não reintroduzir sem prova nova.
- Gênero, data, gravadora e UPC podem vir completados da pública quando o
  gateway não traz, sem apagar valor existente; ano vazio não vira `()`.
- `multi_tags` desligado junta todos os valores por vírgula numa tag só,
  nunca só o artista principal; pasta usa só o artista principal.
- Extra com binário/compilação (`crypto`, `browser`, `cookies`,
  `speed`, `analyze`, `duplicates`) com marker
  `sys_platform != 'ios'`: no iOS instala vazio e vale a
  alternativa sem extra; subir piso/teto de dependência exige
  provar instalação no a-Shell (Python 3.13, Working Copy, sem
  `--no-deps`).
