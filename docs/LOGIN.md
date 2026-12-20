# Login no deezer-dl-ultra

**Catálogo, busca, metadados e prévia oficial não pedem login.**
Login serve só para dados da conta: favoritos (`sync-favorites`),
playlists privadas.

## OAuth oficial (principal)

O Deezer usa OAuth de desenvolvedor: cada pessoa cria o próprio
aplicativo (grátis) e o programa usa as credenciais dele.

1. Abra https://developers.deezer.com/myapps e crie um aplicativo.
   Nome livre. Em **Redirect URL**, ponha
   `https://localhost/callback` (ou outro endereço seu — precisa ser
   o mesmo que você informar no programa).
2. Rode `dzdl login`. O programa mostra as instruções e pede o
   **app_id** e o **redirect_uri** do aplicativo.
3. Ele mostra a URL de autorização. Abra no navegador, entre na sua
   conta Deezer e aprove. A senha fica só no navegador.
4. O navegador volta para o redirect_uri com `?code=...` na barra de
   endereço (página pode nem abrir — é normal). Copie a **URL
   completa** ou só o código e cole no terminal. A colagem fica
   oculta (pontinhos), inclusive no a-Shell.
5. Informe o **secret** do aplicativo, também oculto. Ele é usado só
   na troca do código por `access_token` e **nunca é gravado**.
6. O programa valida o token em `/user/me` e guarda só o
   `access_token` em `credentials.json` (0600), em
   `Documents/.deezer-dl-ultra` no iOS/a-Shell.

Permissões pedidas: `basic_access,offline_access` (só leitura;
nenhuma permissão de escrita na biblioteca).

## Alternativa: token já obtido

`dzdl login --token` cola um `access_token` que você já tenha (oculto),
valida em `/user/me` e guarda do mesmo jeito.

## Segurança

- Nunca cole senha, cookie de navegador, secret ou token em chat,
  nota sincronizada ou captura de tela.
- `dzdl auth` mostra o estado sem expor o token. `dzdl logout` apaga
  a sessão guardada neste aparelho.
- Sem login, `sync-favorites` e playlists privadas degradam com erro
  claro pedindo `dzdl login`; nada é simulado.
