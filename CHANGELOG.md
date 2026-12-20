# Changelog

## Em desenvolvimento

- Programa novo, completo no desenho dos irmãos ultra sobre o
  ultra-core: mesma superfície de comandos/modos, assistente em 6
  etapas, config unificada, visual em painéis com accent_color, pool
  com backpressure, tags/letras/biblioteca locais.
- Catálogo e busca pela API pública oficial do Deezer, sem login.
- Login guiado por OAuth oficial de desenvolvedor (aplicativo
  próprio), com alternativa `--token`; favoritos e playlists
  privadas pela API da conta.
- Stream completo protegido: sem descriptografia nem contorno.
  Download real é a prévia oficial de 30s com `--preview`; sem ela,
  degradação por faixa com erro claro e sentinela/retry coerentes.
- Caminhos no iOS/a-Shell em `Documents/.deezer-dl-ultra`; pasta
  padrão `Deezer Downloads`.
