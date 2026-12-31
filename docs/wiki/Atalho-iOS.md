# Atalho do iOS

Superfície de primeira classe, igual aos irmãos: o que volta para o
Atalho é sempre texto puro legível — sem JSON, sem ANSI, sem caixa.

- `dzdl dl --atalho <url|@fila>` baixa e responde em telas de até
  32 caracteres a cada passo, ordenadas, no sequencial e no
  paralelo, com nome `Artista — Título` em vez de só ID (também ao
  adicionar à fila e no download direto).
- No fim, só o resumo total da fila, independente do tipo (faixa,
  álbum, playlist), em texto puro.
- Ctrl+C/cancelamento fecha rápido: sem exibir as telas pendentes
  a 1 s cada e sem fechar o anel em 100% fingindo sucesso; o
  `--done` sai uma vez e o resumo diz não concluído.
- Progresso/heartbeat do Atalho ("processando a fila") só aparece
  no Atalho, nunca no terminal — e o visual do terminal nunca vaza
  para o Atalho. A primeira tela é `Deezer · Preparando`; depois o
  banner avança por configuração/conta/link e renova a cada 2 s.
  As telas de etapa saem da thread principal, que é a que o a-Shell
  registra para o comando `progress`.
- Delegado pelo `udl` (`python3 -m ultra_core dl --atalho LINK`): o banner é do pai desde a partida dele e as telas deste programa sobem pelo arquivo `ULTRA_DL_FILA_PROGRESSO` p/ o pai reemitir na thread principal (da thread do filho o `progress` não chegava e dava timeout em 0%); resumo total único e `--done` no fim da rodada são do pai só com o canal presente (protocolo coordenado com o PR do ultra-core, ainda não publicado; sessão sem canal/sem-done no último item -- ultra-core 0.10.8/9 antigo -- fecha aqui como antes; consumidor dono do banner passa `ULTRA_DL_FILA_SEM_DONE=1` e o delegado não fecha no meio da rodada). Direto: emissor aceita o a-Shell `darwin` com HOME no container igual à partida, e consulta/ajuda/simulação não abrem banner. Contrato do fechamento: consumidor novo passa `ULTRA_DL_FILA_EXECUTADOS=i/N` (rodada executada; `retry 1` com 2 falhas é `1/1`) e dono sem canal/SEM_DONE só suprime o `--done` com executados `i < N`; sem sinal (consumidor antigo, posição ambígua) fecha aqui p/ o banner não pendurar -- no multi-item antigo fecha entre itens e o próximo reabre com as telas dele (validar no aparelho). Referência pelada sem subcomando (host sem esquema/app/prefixo/ID numérico) é erro de uso do parser e não abre banner (forma sem `dl` é só do udl); partida aceita `-v`/`-vv`/`-vvv` e opção válida da `fila` conforme o subparser, com `--` conforme o argparse (`dl --atalho -- LINK`, `fila baixar --atalho -- 1`); simulação (`--simular`/`--dry-run`) sem banner, telas, heartbeat nem andamento, resumo preservado; qualquer saída depois de o banner abrir (erro de sintaxe/validação, dry-run/simulação tardia, exceção, ajuda tardia) fecha com `--done` exatamente uma vez quando este processo é o dono (delegado/canal/`SEM_DONE` quem fecha é o pai); dry-run detectável antes não abre, tardio fecha sem telas e com resumo. Na `fila` (subparser por ação), antes da ação só valem as opções globais (`fila -vv baixar`); `--force` vale depois da ação (`fila baixar --force`). (master, sem lançar)
- Demora avisa também aqui: espera longa mostra operação/serviço/
  motivo nas telas de 32 caracteres.
- Fallback de qualidade e provedor da letra aparecem nas telas.

Álbum inteiro pelo Atalho pode dar timeout do iOS em downloads
longos: para álbum inteiro, o terminal em primeiro plano é hoje o
caminho mais confiável, e a fila única retoma com `fila retry` o
que faltar (ver [[Fila-única]]).
