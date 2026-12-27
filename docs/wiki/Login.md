# Login

Sem login, catálogo/busca/prévia pela API pública. Com ARL, catálogo pelo gateway primeiro (pública como fallback). Prévias (`--preview`)
funcionam sem login. Para downloads completos (conforme o plano da
sua conta) e recursos de conta (favoritos, playlists privadas,
letras do Deezer), use uma sessão ARL.

Não há callback automático `localhost` como no Qobuz/Tidal: o Deezer
não redireciona para `http://localhost` com o cookie `arl`, e a
política de mesma origem dos navegadores impede que uma página local
leia cookies de `deezer.com`. Por isso são três caminhos de
navegador além da colagem oculta no terminal.

## Opções de login ARL

1. **Navegador controlado (Playwright, desktop)** — captura
   automática, a partir do clone (sem PyPI ainda):
   `pip install -e ".[browser]"`,
   `playwright install chromium`, `dzdl login --browser`.
   Não existe no iPhone/a-Shell. Abre
   `deezer.com/login` (ou `--browser firefox`/`webkit`); quando o
   cookie `arl` válido aparece, captura, valida e salva em
   `credentials.json` (permissão POSIX `0600`).
2. **Cookie de navegador já logado (desktop)** —
   `pip install -e ".[cookies]"` (do clone) e
   `dzdl login --from-browser` (detecta, ou `firefox`, `chrome`,
   `edge`, `brave`, `opera`, `vivaldi`, `safari`).
3. **Página local guiada (desktop)** — `dzdl login --web` sobe
   `http://127.0.0.1:11113/` (ao lado de Qobuz `11111` e Tidal
   `11112`), com passo a passo e campo mascarado; valida antes de
   gravar. `--no-browser` só imprime a URL; `--port <num>` troca a
   porta. No iOS/a-Shell não é caminho (localhost/F12 inviáveis).
4. **Colagem oculta no terminal (iPhone/a-Shell)** — `dzdl login`
   abre `https://www.deezer.com/login` via `openurl` do a-Shell
   (sem servidor local), instruções curtas e ARL colado sem eco,
   só no programa; valida antes de gravar (`0600`).

## Segurança

**ARL é credencial de sessão altamente sensível, equivalente a uma
chave de acesso à conta.** Não envie em chats, não coloque em logs e
nunca passe como argumento de linha de comando. Se suspeitar de
exposição, encerre as sessões da conta no Deezer e faça novo login.
Credencial nunca mora no `config.ini`.

## OAuth oficial

`dzdl login --oauth` usa o fluxo de desenvolvedor com `app_id`,
`secret` e `redirect_uri` de aplicativo próprio (só leitura);
`dzdl login --token` cola um `access_token` OAuth já obtido. O
secret nunca é gravado.

## Estado e sair

```sh
dzdl auth    # conta, método, plano provado e país, sem expor o ARL
dzdl logout  # remove a sessão guardada localmente
```

O plano exibido é o que a API provou na sessão (HQ/lossless dos
campos de `USER.OPTIONS`, país de `license_country`): sessão antiga,
login OAuth ou campo ausente mostram "não confirmado" — nunca
"Padrão (MP3 128)" por default. Com ARL, `auth`/`doctor` reconfirmam
na API quando o guardado está padrão/desconhecido ou sem país.
