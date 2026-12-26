# Solução de problemas

Comece pelo diagnóstico: `dzdl doctor` (login, config, ultra-core,
FFmpeg, pasta, API) e `dzdl auth` (estado do login, sem expor
segredo).

- **Sem login**: catálogo/busca/prévia pela API pública; com ARL, gateway primeiro
  funcionam; download completo e favoritos pedem `dzdl login`
  (ARL pelo navegador/terminal ou OAuth oficial — ver [[Login]]).
- **Faixa sai em qualidade menor que a pedida**: é o fallback do
  plano da conta; o aviso pedido × entregue aparece na árvore, no
  resumo e no Atalho, e a qualidade gravada é a real sondada (ver
  [[Qualidade-e-prévia]]). Confira o plano provado em `dzdl auth`
  e, se quiser, o canário `dzdl doctor --canario-qualidade`.
- **Plano "não confirmado"**: sessão antiga, login OAuth ou campo
  ausente na resposta — nunca é "Padrão" por default. Com ARL,
  `auth`/`doctor` reconfirmam na API; se persistir, faça login de
  novo.
- **HTTP 404/410 da API**: item não encontrado ou API pública
  indisponível/desligada (fim anunciado para 2027; o canário
  diário avisa). Link curto é resolvido antes do parse.
- **Demora sem explicação**: não deveria acontecer — espera longa
  avisa operação, serviço, tempo e motivo; no Atalho, telas de até
  32 caracteres ordenadas. Se travar mudo, é defeito: anote o
  comando e a última linha.
- **Álbum inteiro pelo Atalho dá timeout**: prefira o terminal em
  primeiro plano para álbum inteiro; a fila única retoma com
  `fila retry` (ver [[Atalho-iOS]] e [[Fila-única]]).
- **Pasta de downloads "sumiu" após reinstalar o a-Shell**: o
  container trocou de UUID; pasta gravada do container antigo com
  sufixo `Documents/...` é autocorrigida na leitura do config.
  Destino externo (iCloud/Arquivos) indisponível é preservado.
- **ARL exposto**: encerre as sessões da conta no Deezer e faça
  novo login; nunca cole o ARL em chat/log/argumento.
