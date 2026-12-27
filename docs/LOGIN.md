# Login no Deezer-DL-Ultra

Sem login, catálogo/busca/prévia pela API pública. Com ARL, catálogo pelo gateway primeiro (pública como fallback).
Para downloads completos (conforme o plano da sua conta via `media.deezer.com/v1/get_url`)
e recursos de conta (favoritos, playlists privadas, letras), use uma sessão ARL.

> **Por que não há callback automático `localhost` como no Qobuz/Tidal?**
> O Deezer não redireciona para `http://localhost` com o cookie `arl`, e a política de
> mesma origem dos navegadores (Same-Origin Policy) impede que uma página local leia
> cookies de `deezer.com`. Por isso oferecemos três caminhos de navegador além da colagem
> oculta no terminal.

## Opções de login ARL

### 1. Navegador controlado (Playwright) — captura automática

Desktop, a partir do clone (o programa ainda não está no PyPI;
no iPhone/a-Shell este caminho não existe -- use `dzdl login`,
que abre o login via `openurl` e cola o ARL oculto):

```sh
pip install -e ".[browser]"
playwright install chromium
dzdl login --browser
```

Abre uma janela real do Chromium (ou `--browser firefox` / `--browser webkit`) em
`https://www.deezer.com/login`. Você faz login normalmente (e-mail, Google, Apple, 2FA);
assim que o cookie `arl` válido aparece, o programa captura, valida via `deezer.getUserData`,
fecha a janela e salva em `credentials.json` (permissão POSIX `0600`).

### 2. Ler cookie de um navegador já logado

Desktop, a partir do clone (sem PyPI ainda; não é caminho do
a-Shell):

```sh
pip install -e ".[cookies]"
dzdl login --from-browser           # detecta automaticamente
dzdl login --from-browser firefox   # ou chrome, edge, brave, opera, vivaldi, safari
```

### 3. Página local guiada (desktop, sem Playwright, porta `11113`)

```sh
dzdl login --web
```

Sobe `http://127.0.0.1:11113/` (ao lado de Qobuz `11111` e Tidal `11112`), com botão para
abrir `deezer.com/login`, passo a passo curto e campo mascarado (`type="password"` + nonce
CSRF). Valida o ARL antes de gravar. Use `--no-browser` para só imprimir a URL local ou
`--port <num>` para trocar a porta. No iOS/a-Shell não é caminho:
localhost/F12 são inviáveis no iPhone e o comando recusa com a
alternativa viável.

### 4. Colagem oculta no terminal (compatível com iPhone/a-Shell)

```sh
dzdl login
# ou
dzdl login --arl
```

No iOS/a-Shell, abre `https://www.deezer.com/login` pelo
`openurl` do a-Shell (navegador padrão do iOS, sem servidor local),
mostra instruções curtas e lê o ARL colado em modo cru sem eco --
só no programa, nunca em chat/log. Valida antes de gravar em
`credentials.json` (`0600`). No desktop, cola direto sem abrir
nada.

## Segurança

**ARL é uma credencial de sessão altamente sensível, equivalente a uma chave de acesso à conta.**
Não a envie em chats, não a coloque em logs e nunca a passe como argumento de linha de comando.
Se suspeitar de exposição, encerre as sessões da conta no Deezer e faça novo login.

## Alternativa OAuth oficial

Use `dzdl login --oauth` para o fluxo de desenvolvedor com `app_id`, `secret` e `redirect_uri`,
ou `dzdl login --token` para colar um `access_token` OAuth já obtido.

## Ver estado e sair

```sh
dzdl auth    # conta, método, plano provado (Lossless/HQ/Padrão/não confirmado) e país, sem expor ARL
dzdl logout  # remove a sessão guardada localmente
```

O plano exibido é o que a API provou na sessão: HQ/lossless vêm dos
campos de `USER.OPTIONS` (planos e `*_sound_quality` aninhados) e o
país de `license_country`. Sessão antiga, login OAuth ou campo
ausente mostram "não confirmado" -- nunca "Padrão (MP3 128)" por
default. Hi-Res segue tri-state próprio (`can_stream_hires`):
sem campo provado na resposta fica "não confirmado" (`null`),
nunca falso; o veredito real sai do canário
`dzdl doctor --canario-qualidade "<URL ou ID da faixa>"`, que sonda
o arquivo entregue. Com ARL, `dzdl auth`/`doctor` reconfirmam na API quando o
guardado está padrão/desconhecido ou sem país e atualizam a sessão.
