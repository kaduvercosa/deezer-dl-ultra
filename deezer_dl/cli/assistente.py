"""Assistente de primeira configuração, no desenho aprovado nos irmãos.

0 boas-vindas em caixa listando as 6 etapas; 1 cor de destaque primeiro
(seletor do núcleo, aplicada e gravada na hora); 2 login guiado com
opção de pular e login existente reconhecido; 3 pasta validada/criada;
4 qualidade com explicação; 5 nomes com atual + exemplo renderizado;
6 preferências; resumo em caixa + confirmação; próximos passos curtos.
Uma pergunta por bloco, prompt ``- `` na linha seguinte, título de etapa
e rótulos em accent. Ctrl+C/EOF limpos (130); cor/login já feitos ficam
gravados e a retomada não repete o que já foi feito.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from ultra_core.ui.cor import escolher_accent

from deezer_dl.cli import login as login_mod
from deezer_dl.configuracao import settings as settings_mod
from deezer_dl.configuracao.constants import QUALITY_LABELS, QUALITY_NAMES
from deezer_dl.nucleo.exceptions import ConfigError
from deezer_dl.nucleo.orquestracao import em_fio, ler_terminal
from deezer_dl.ui.apresentacao import apresentacao, emitir_aviso, emitir_linha, prompt, terminal

ETAPAS = ["Cor de destaque", "Login", "Pasta", "Qualidade", "Nomes", "Preferências"]
Perguntar = Callable[[str, str], str]


def _perguntar(rotulo: str, atual: str = "") -> str:
    resposta = input(prompt(rotulo, atual)).strip()
    return resposta or atual


def _etapa(numero: int, nome: str, accent: str) -> None:
    # Igual qobuz: respiro antes e depois, título em accent/negrito.
    term = terminal(accent)
    titulo = f"[ Etapa {numero} de 6 · {nome} ]"
    if term.cor_ligada:
        titulo = f"{term.accent.escape}\x1b[1m{titulo}{term.c(chr(27) + '[0m')}"
    print(f"\n{titulo}\n")


def _sim_nao(perguntar: Perguntar, rotulo: str, atual: bool) -> bool:
    padrao = "s" if atual else "n"
    while True:
        resposta = perguntar(rotulo, padrao).strip().lower()
        if resposta in ("s", "sim", "y", "yes", "true", "1"):
            return True
        if resposta in ("n", "nao", "não", "no", "false", "0"):
            return False
        emitir_aviso("Responda s ou n")


def _exemplo_pasta(formato: str) -> str:
    try:
        return formato.format(
            album_artist="Daft Punk",
            artist="Daft Punk",
            album="Discovery",
            year=2001,
            quality_tag="MP3 prévia",
            quality="FLAC",
            playlist_name="Favoritas",
        )
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"formato de pasta inválido: {exc}") from exc


def _exemplo_faixa(formato: str) -> str:
    try:
        return formato.format(
            track_number="01",
            title="One More Time",
            track_title="One More Time",
            artist="Daft Punk",
            album_artist="Daft Punk",
            album="Discovery",
            disc_number="01",
        )
    except (KeyError, IndexError, ValueError) as exc:
        raise ConfigError(f"formato de faixa inválido: {exc}") from exc


def executar(
    pasta: str | None = None,
    *,
    perguntar: Perguntar = _perguntar,
    oculto: Callable[[str], str] | None = None,
    reiniciar: bool = False,
) -> int:
    """Executa ou retoma o assistente da etapa guardada.

    ``assistente_incompleto`` guarda a próxima etapa antes de cada
    uma e a configuração é gravada ao fim de cada etapa: interromper
    (Ctrl+C/EOF) não perde o feito nem faz a próxima abertura pular
    para a home com a configuração pela metade.
    """
    oculto = oculto or login_mod.oculto_padrao
    settings = settings_mod.carregar(pasta)
    interativo_real = perguntar is _perguntar
    inicio = 1 if reiniciar else (settings.assistente_incompleto or 1)
    inicio = min(max(inicio, 1), 6)
    ap = apresentacao(settings.accent_color)
    linhas = [f"{i}. {etapa}" for i, etapa in enumerate(ETAPAS, 1)]
    linhas.append("Enter aceita o valor mostrado. Ctrl+C sai sem perder o feito.")
    if inicio > 1:
        linhas.append(f"Retomando da etapa {inicio} de 6 ({ETAPAS[inicio - 1]}).")
    print("\n".join(ap.painel("deezer-dl-ultra — primeira configuração", linhas=linhas)))

    def marcar(etapa: int) -> None:
        settings.assistente_incompleto = etapa
        settings_mod.salvar(settings, pasta)

    try:
        # 1. Cor primeiro, gravada na hora e valendo nas telas seguintes.
        if inicio <= 1:
            marcar(1)
            _etapa(1, "Cor de destaque", settings.accent_color)
            if interativo_real:
                settings.accent_color = escolher_accent(
                    ler=ler_terminal,
                    escrever=print,
                )
            else:
                settings.accent_color = perguntar("Cor de destaque (R;G;B)", settings.accent_color)
            marcar(2)

        # 2. Login guiado (mesmo fluxo do `dzdl login`), pulável.
        if inicio <= 2:
            marcar(2)
            _etapa(2, "Login", settings.accent_color)
            if interativo_real:
                if login_mod.eh_ios_ashell():
                    # iOS/a-Shell: sem Playwright/cookie/página local.
                    emitir_linha("Métodos: arl (abre deezer.com/login, cola oculto),", recuo=2)
                    emitir_linha("token, oauth, pular", recuo=2)
                    metodos: tuple[str, ...] = ("arl", "token", "oauth", "pular")
                else:
                    emitir_linha("Métodos: browser (Playwright), from-browser (cookie instalado),", recuo=2)
                    emitir_linha("web (página local), arl (colar oculto), token, oauth, pular", recuo=2)
                    metodos = ("browser", "from-browser", "web", "arl", "token", "oauth", "pular")
                metodo = perguntar("Método de login", "arl").strip().lower() or "arl"
                if metodo not in metodos:
                    emitir_aviso(f"Método '{metodo}' não reconhecido: usando arl")
                    metodo = "arl"
                if metodo != "pular":
                    _guardou, app_id = login_mod.executar_login(
                        pasta,
                        accent=settings.accent_color,
                        app_id_atual=settings.app_id,
                        permitir_pular=True,
                        metodo=metodo,
                        perguntar=ler_terminal,
                        oculto=oculto,
                    )
                    if app_id:
                        settings.app_id = app_id
            else:
                perguntar("Login (vazio para pular; OAuth no interativo)", "")
            marcar(3)

        # 3. Pasta validada e criada na hora.
        if inicio <= 3:
            marcar(3)
            _etapa(3, "Pasta", settings.accent_color)
            settings.directory = settings_mod.normalizar_pasta_download(
                perguntar("Pasta de download", settings.directory), "directory"
            )
            os.makedirs(settings.directory, exist_ok=True)
            emitir_linha(f"Pasta pronta: {settings.directory}")
            marcar(4)

        # 4. Qualidade pedida (tier; a real é por faixa).
        if inicio <= 4:
            marcar(4)
            _etapa(4, "Qualidade", settings.accent_color)
            for codigo in sorted(QUALITY_NAMES):
                emitir_linha(f"{codigo}. {QUALITY_LABELS[codigo]}", recuo=2)
            emitir_linha("Qualidade: a mostrada é sempre a real de cada faixa.", recuo=2)
            while True:
                bruto = perguntar("Qualidade pedida", str(settings.quality)).strip()
                if bruto.isdecimal() and int(bruto) in QUALITY_NAMES:
                    settings.quality = int(bruto)
                    break
                emitir_aviso("Escolha 0 (MP3 128), 1 (MP3 320), 2 (FLAC) ou 3 (FLAC Hi-Res, teto 24/192)")
            marcar(5)

        # 5. Nomes com atual + exemplo.
        if inicio <= 5:
            marcar(5)
            _etapa(5, "Nomes", settings.accent_color)
            settings.folder_format = perguntar("Nome da pasta", settings.folder_format)
            emitir_linha(f"Exemplo: {_exemplo_pasta(settings.folder_format)}")
            settings.track_format = perguntar("Nome da faixa", settings.track_format)
            emitir_linha(f"Exemplo: {_exemplo_faixa(settings.track_format)}")
            settings.playlist_folder = perguntar("Nome da pasta de playlist", settings.playlist_folder)
            marcar(6)

        # 6. Preferências.
        marcar(6)
        _etapa(6, "Preferências", settings.accent_color)
        settings.lyrics = _sim_nao(perguntar, "Buscar letras? [s/n]", settings.lyrics)
        if settings.lyrics:
            # Sem pergunta: só sincronizada é regra absoluta e
            # false legado não reabre letra plana.
            settings.only_synced_lyrics = True
            settings.synced_lyrics = True
            emitir_linha("Letras: só sincronizada (sem sincronia é descartada).", recuo=2)
            while True:
                formato = (
                    perguntar("Formato da letra (lrc/ttml/ambos)", settings.lyrics_format).strip().lower()
                )
                if formato in ("lrc", "ttml", "ambos"):
                    settings.lyrics_format = formato
                    break
                emitir_aviso("Escolha lrc, ttml ou ambos")
            while True:
                local = (
                    perguntar("Local da letra (embutida/arquivo/ambos)", settings.lyrics_location)
                    .strip()
                    .lower()
                )
                if local in ("embutida", "arquivo", "ambos"):
                    settings.lyrics_location = local
                    break
                emitir_aviso("Escolha embutida, arquivo ou ambos")
            settings.save_lrc = settings.lyrics_location in ("arquivo", "ambos")
            settings.lyrics_word_sync = _sim_nao(
                perguntar, "Sincronização por palavra (word-sync)? [s/n]", settings.lyrics_word_sync
            )
            emitir_linha(
                "Tradução nas tags: juntas (padrão) intercala original e tradução no LYRICS, "
                "mesmo timestamp, e os players leem; separadas põe a tradução em "
                "LYRICS-<LANG>, que a maioria dos players não lê (tradução invisível)."
            )
            while True:
                layout = (
                    perguntar(
                        "Tradução nas tags (juntas/separadas)",
                        settings.lyrics_translation_layout or "juntas",
                    )
                    .strip()
                    .lower()
                )
                if layout in ("juntas", "separadas"):
                    settings.lyrics_translation_layout = layout
                    settings.lyrics_separate_translation = layout == "separadas"
                    break
                emitir_aviso("Escolha juntas ou separadas")
            emitir_linha(
                "Tradução automática: sem tradução humana, as linhas da letra "
                "são enviadas ao Google Tradutor web não oficial."
            )
            settings.lyrics_auto_translation = _sim_nao(
                perguntar,
                "Tradução automática (padrão ligada no deezer)? [s/n]",
                settings.lyrics_auto_translation,
            )
        settings.preview = _sim_nao(
            perguntar, "Baixar prévia oficial de 30s por padrão? [s/n]", settings.preview
        )
        settings.og_cover = _sim_nao(
            perguntar, "Buscar capa em alta resolução na Apple? [s/n]", settings.og_cover
        )
        settings.multi_value_tags = _sim_nao(
            perguntar, "Tags com vários valores (multi-tags)? [s/n]", settings.multi_value_tags
        )
        while True:
            bruto = perguntar("Downloads paralelos (1-16)", str(settings.max_workers)).strip()
            if bruto.isdecimal() and 1 <= int(bruto) <= 16:
                settings.max_workers = int(bruto)
                break
            emitir_aviso("Escolha um número de 1 a 16")
        settings.validate()
        marcar(6)
    except (KeyboardInterrupt, EOFError):
        print()
        emitir_linha("Configuração: interrompida; o feito ficou gravado e a próxima abertura retoma daqui.")
        return 130
    except (ConfigError, ValueError) as exc:
        emitir_aviso(exc, erro=True)
        return 1

    ap = apresentacao(settings.accent_color)
    print(
        "\n"
        + "\n".join(
            ap.painel(
                "Resumo",
                pares=[
                    ("Pasta", settings.directory),
                    (
                        "Qualidade pedida",
                        QUALITY_LABELS[settings.quality],
                    ),
                    ("Prévia oficial", "sim" if settings.preview else "não (stream completo é protegido)"),
                    ("Paralelos", str(settings.max_workers)),
                    (
                        "Letras",
                        (f"{settings.lyrics_format}/{settings.lyrics_location} · só sincronizada")
                        if settings.lyrics
                        else "não",
                    ),
                    ("Multi-tags", "sim" if settings.multi_value_tags else "não"),
                ],
            )
        )
    )
    try:
        confirma = perguntar("Gravar esta configuração? [S/n]", "s").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return 130
    if confirma in ("n", "nao", "não", "no"):
        emitir_linha(
            "Configuração: não confirmado; as etapas feitas ficaram gravadas e a próxima abertura retoma."
        )
        return 130
    settings.assistente_incompleto = 0
    settings_mod.salvar(settings, pasta)
    emitir_linha("Próximos passos: dzdl doctor, depois dzdl search <termo>")
    return 0


async def executar_async(
    pasta: str | None = None,
    *,
    perguntar: Perguntar = _perguntar,
    oculto: Callable[[str], str] | None = None,
    reiniciar: bool = False,
) -> int:
    """Assistente fora do laço: perguntas/login/disco em fio.

    O fluxo interativo inteiro (``input``, seletor de cor, login
    guiado) é sequencial por desenho; a corrotina espera em fio e
    o laço do comando fica livre, sem mudar etapa nem tela.
    """
    # Só passa o que difere do padrão: seam síncrono substituído
    # com assinatura curta (``executar(pasta)``) continua valendo.
    kwargs: dict[str, Any] = {}
    if perguntar is not _perguntar:
        kwargs["perguntar"] = perguntar
    if oculto is not None:
        kwargs["oculto"] = oculto
    if reiniciar:
        kwargs["reiniciar"] = reiniciar
    return await em_fio(executar, pasta, categoria="isolado", **kwargs)
