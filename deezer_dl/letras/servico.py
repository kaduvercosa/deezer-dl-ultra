"""Letras pelo motor compartilhado do ultra-core (mesmo dos irmãos).

A API pública do Deezer não entrega letras: quem busca é a cascata
de provedores substituíveis do núcleo (LRCLIB, Musixmatch, BiniLyrics
etc.), com ISRC/UPC/duração da faixa Deezer como identidade. Formato
(lrc/ttml/ambos), local (embutida/arquivo/ambos), word-sync e
tradução automática (opt-in, como nos irmãos) são as chaves
comuns do núcleo; o layout da tradução nas tags é juntas por
padrão (intercalada no LYRICS, mesmo timestamp, sem campo
duplicado) ou separadas opt-in (LYRICS só original e
LYRICS-<LANG> só tradução, invisível na maioria dos players); o resultado informa provedor/sincronização p/
COMMENT e Atalho. Falha de letra nunca derruba o download.

Pipeline igual ao qobuz/tidal: a cascata roda em pré-busca junto do
download do áudio (só a entrega espera o arquivo) e um motor só serve
o lote inteiro, preservando cache de candidatos e token entre faixas
-- motor novo por faixa repetia rede e era a causa do "Buscando
letra" lento no iPad. O prazo total da faixa vai ao núcleo como
``total_budget`` quando a assinatura instalada aceita (ultra-core
pós-0.10.6: provedores e tradução automática dividem o mesmo prazo e
a reserva sincronizada é entregue no vencimento); com o núcleo do
PyPI (0.10.6) vale o teto externo daqui, sem depender de API nova.
"""

from __future__ import annotations

import asyncio
import atexit
import os
import shutil
import tempfile
import threading
import time
import types
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mutagen.id3 import ID3

from ultra_core.demora import vigia_padrao, vigiar
from ultra_core.letras.engine import LYRICS_NETWORK_BUDGET, LyricsCandidate, LyricsEngine
from ultra_core.letras.provedores import OpcoesLetra

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.nucleo.arquivos import apagar_arvore
from deezer_dl.nucleo.executores import abandonar as abandonar_no_pool
from deezer_dl.nucleo.executores import rodar, submeter

# Teto TOTAL da letra por faixa (cascata + fallback nativo): sem
# ele, cooldown de 429 por fonte somava minutos e travava o lote
# (foto de Eduardo: 4 esperas, mais antiga há 2min13s; álbum levou
# 3min14s na letra). A cascata reserva uma fatia do teto p/ a
# nativa, que também roda com prazo e vigia de demora: vencido o
# total, o download segue sem letra e o resultado tardio é
# ignorado sem gravar nada.
TEMPO_MAXIMO_LETRA_S = 45.0
RESERVA_NATIVA_S = 10.0

# Ordem de CONSULTA da cascata IGUAL qobuz/tidal (decisão Eduardo
# 2026-12-26): fonte da casa primeiro (Qobuz no qobuz, Tidal no
# tidal, Deezer aqui), depois a mesma ordem do núcleo. O provedor
# "qobuz" do núcleo sai: neste programa quem ocupa o slot é o
# Deezer (gateway com ARL); sem login ele devolve ausência e a
# cascata segue igual aos irmãos. Prioridade de ENTREGA
# (decisão Eduardo 2026-12-28): Deezer sincronizada com tradução
# humana primeiro, depois provedor externo sincronizado com
# tradução humana, depois Deezer sincronizada sem tradução,
# depois os outros sincronizados sem tradução; Google só por
# último, traduzindo a vencedora sem tradução humana. Por isso
# a Deezer traduzida entrega na hora e a Deezer sem tradução
# fica de reserva enquanto os provedores que traduzem são
# consultados (``MotorLetras._acao_da_candidata``).
PROVEDORES_DEEZER: tuple[str, ...] = (
    "deezer",
    "lrcred",
    "betterlyrics",
    "binilyrics",
    "musixmatch",
    "unison",
    "lyricsplus",
    "simpmusic",
    "lrclib",
    "kugou",
    "megalobiz",
)


def normalizar_provedores_deezer(valor: Any) -> tuple[str, ...]:
    """Texto/lista -> tupla canônica na ordem da cascata (vazio=todos).

    ``qobuz``/``tidal`` são apelidos da fonte da casa (``deezer``),
    p/ config copiado dos irmãos valer com o mesmo significado.
    Nome desconhecido levanta ``ValueError`` listando os válidos.
    A ordem devolvida é sempre a da cascata, não a escrita.
    """
    import re

    if valor is None:
        return ()
    if isinstance(valor, str):
        itens = re.split(r"[,;\s]+", valor)
    else:
        itens = []
        for item in valor:
            itens.extend(re.split(r"[,;\s]+", str(item)))
    if any(item.strip().lower() in ("all", "todos", "todas") for item in itens):
        return ()
    escolhidos: list[str] = []
    for item in itens:
        nome = item.strip().lower()
        if not nome:
            continue
        if nome in ("deezer", "qobuz", "tidal"):
            nome = "deezer"
        elif nome not in PROVEDORES_DEEZER:
            from ultra_core.letras.provedores import normalizar_provedores_de_letra

            try:
                nome = normalizar_provedores_de_letra(nome)[0]
            except Exception:
                raise ValueError(
                    f"provedor de letra desconhecido: {nome!r} (valores: {', '.join(PROVEDORES_DEEZER)})"
                ) from None
            if nome == "qobuz":
                nome = "deezer"
        if nome not in escolhidos:
            escolhidos.append(nome)
    return tuple(n for n in PROVEDORES_DEEZER if n in escolhidos)


def _provedores_escolhidos(valor: Any) -> tuple[str, ...]:
    """Escolha explícita (``--provedor``/config); vazio = todos.

    Inválido já é erro de uso na CLI; aqui, sem travar a letra,
    vale como todos (a validação nomeada acontece antes do lote).
    """
    try:
        return normalizar_provedores_deezer(valor)
    except Exception:
        return ()


def _aguardar_fio(fio: threading.Thread, segundos: float, abandonar: Any = None) -> None:
    """Espera o fio em fatias, tickando o vigia de demora.

    A busca roda em thread e quem espera é outra thread (worker do
    paralelo): sem tick, o registro do ``vigiar`` nunca redesenha e
    o terminal fica mudo após "Buscando letra" até o teto de 45s
    (foto 2026-12-26, paralelo). Em fatias de 0,5s a linha viva
    aparece aos 5s, atualiza 1x/s e some no fim, igual aos irmãos.
    """
    prazo = time.monotonic() + max(0.0, segundos)
    while fio.is_alive():
        if abandonar is not None and abandonar.is_set():
            return  # resultado não será usado: não segura a saída
        restante = prazo - time.monotonic()
        if restante <= 0:
            return
        fio.join(min(0.5, restante))
        try:
            vigia_padrao().tick()
        except Exception:
            pass  # aviso de demora nunca derruba a letra


def _contexto_letra(faixa: Faixa) -> Any:
    """Registro de demora da letra (uma linha física só no terminal).

    O vigia fica sempre registrado: pipe/log/JSON/quiet ganham o
    aviso permanente/evento com o provedor corrente, e no terminal
    quem desenha é a linha viva do plano (etapa/provedor/tempo),
    que sobrescreve a genérica no mesmo ``\\r`` e vira dona da
    linha -- o vigia não disputa nem repete permanente. O provedor
    corrente chega ao vigia por ``_etapa_motor``/``espera_ref``.
    """
    return vigiar(
        "Letra",
        servico="provedores de letra",
        item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
    )


def _etapa_motor(
    etapa: Callable[[str], None] | None, faixa: Faixa, espera_ref: list[Any]
) -> Callable[[str], None]:
    """Evento do motor -> etapa do plano ou vigia do retroativo."""

    def _emitir(texto: str) -> None:
        if etapa is not None:
            etapa(texto)
        espera = espera_ref[0] if espera_ref else None
        if espera is None:
            return
        partes = texto.split(":")
        if len(partes) >= 4 and partes[1] in ("buscando", "timeout"):
            rotulo, teto = partes[2], partes[3]
            try:
                espera.atualizar(
                    operacao="Letra (tempo esgotado)" if partes[1] == "timeout" else "Letra",
                    servico=rotulo,
                    item=f"{faixa.titulo} · de {teto}s".strip(" ·"),
                )
            except Exception:
                pass

    return _emitir


def idioma_alvo(settings: Settings) -> str:
    """Idioma alvo efetivo da tradução.

    Ausente no config.ini, o padrão é ``pt-BR`` (Settings);
    explícito é preservado como está e vazio explícito continua
    vazio (tradução não pedida, mesmo com automática ligada --
    o painel do ``lyrics`` avisa o motivo, sem reescrever a
    escolha do usuário p/ pt).
    """
    return str(settings.lyrics_translation_lang or "").strip()


def opcoes(settings: Settings) -> OpcoesLetra:
    provedores = normalizar_provedores_deezer(settings.lyrics_providers)
    campos: dict[str, Any] = {
        "lyrics_providers": provedores,
        "lyrics_word_sync": settings.lyrics_word_sync,
        "lyrics_translation_lang": idioma_alvo(settings),
        "lyrics_auto_translation": settings.lyrics_auto_translation,
        "lyrics_format": settings.lyrics_format,
        "lyrics_location": settings.lyrics_location,
        "lyrics_ttml": settings.lyrics_ttml,
    }
    # Regra absoluta: só sincronizada. ``only_synced_lyrics=false``
    # legado/mutado nunca chega ao núcleo; com núcleo antigo sem o
    # campo, quem descarta é este serviço (abaixo).
    import inspect

    if "only_synced_lyrics" in inspect.signature(OpcoesLetra).parameters:
        campos["only_synced_lyrics"] = True
    # Diário de erros (#100) na letra, só se o núcleo instalado aceita;
    # mantém compatibilidade com instalações antigas.
    _params_opcoes = inspect.signature(OpcoesLetra).parameters
    # Layout juntas/separadas: núcleo novo recebe o opt-in do campo
    # (separadas) e a reconciliação local tira a tradução da
    # principal; juntas não cria campo. Núcleo antigo sempre cria
    # o campo e quem reconcilia é aplicar_layout_traducao.
    if "lyrics_separate_translation" in _params_opcoes:
        campos["lyrics_separate_translation"] = layout_traducao(settings) == "separadas"
    if "lyrics_translation_layout" in _params_opcoes:
        campos["lyrics_translation_layout"] = layout_traducao(settings)
    if "diario_erros" in _params_opcoes:
        from deezer_dl.nucleo.diario import diario as _diario

        campos["diario_erros"] = _diario()
    return OpcoesLetra(**campos)


def layout_traducao(settings: Settings) -> str:
    """Layout efetivo da tradução: juntas (padrão) ou separadas.

    ``lyrics_translation_layout`` explícito vence; vazio/ausente cai
    no legado ``lyrics_separate_translation`` (true=separadas).
    Juntas é o padrão de fato dos players (original e tradução
    intercalados no mesmo timestamp no campo canônico LYRICS);
    separadas é opt-in: nenhum player comum lê ``LYRICS-<LANG>``,
    então a tradução fica invisível na maioria deles.
    """
    layout = str(getattr(settings, "lyrics_translation_layout", "") or "").strip().lower()
    if layout in ("juntas", "separadas"):
        return layout
    return "separadas" if getattr(settings, "lyrics_separate_translation", False) else "juntas"


def _lrc_embutida_na_matriz(settings: Settings) -> bool:
    return settings.lyrics_format in ("lrc", "ambos") and settings.lyrics_location in (
        "embutida",
        "ambos",
    )


def _campos_traducao(tags: dict[str, Any]) -> dict[str, list[str]]:
    """Campos ``LYRICS-<LANG>`` presentes, chave maiúscula -> valores."""
    import re

    campos: dict[str, list[str]] = {}
    for chave, valores in tags.items():
        if re.fullmatch(r"lyrics-[a-z]{2,3}(?:-[a-z]{2,})?", str(chave).lower()):
            textos = [str(valor) for valor in valores or [] if str(valor).strip()]
            if textos:
                campos[str(chave).upper()] = textos
    return campos


def _render_pares_lrc(estruturada: Any, modo: str, referencia: str = "") -> str:
    """LRC da estruturada: juntas, só original ou só tradução.

    Cabeçalho e pausas vêm da principal de referência; tradução
    separada leva só os versos traduzidos, nos tempos do original.
    """
    linhas_ref, cabecalho = _linhas_lrc_local(referencia)
    pausas = sorted(ms for ms, texto in linhas_ref if ms is not None and not _texto_visivel_linha(texto))
    saida: list[tuple[int, str]] = []
    for linha in estruturada.linhas:
        if linha.inicio_ms is None:
            continue
        ms = int(linha.inicio_ms)
        if modo in ("juntas", "original") and linha.texto:
            saida.append((ms, str(linha.texto)))
        if modo in ("juntas", "traducao") and linha.traducao:
            saida.append((ms, str(linha.traducao)))
    if modo != "traducao":
        for ms_pausa in pausas:
            if not any(ms == ms_pausa and not texto for ms, texto in saida):
                saida.append((ms_pausa, ""))
    # Estável: pausa entra na posição cronológica, par mantém ordem.
    ordenadas = sorted(enumerate(saida), key=lambda item: (item[1][0], item[0]))
    texto_linhas = []
    for _indice, (ms, texto) in ordenadas:
        minutos, resto = divmod(max(0, ms), 60000)
        texto_linhas.append(f"[{minutos:02d}:{resto / 1000:06.3f}]{texto}")
    return "\n".join([*cabecalho, *texto_linhas]) if cabecalho else "\n".join(texto_linhas)


def _comparavel_lrc(texto: str, manter_word_sync: bool) -> list[tuple[int | None, str]]:
    linhas, _cab = _linhas_lrc_local(texto)
    return [
        (ms, texto_linha.strip() if manter_word_sync else _texto_visivel_linha(texto_linha))
        for ms, texto_linha in linhas
        if _texto_visivel_linha(texto_linha)
    ]


def _traducao_comparavel(estruturada: Any, manter_word_sync: bool) -> list[tuple[int | None, str]]:
    return [
        (
            linha.inicio_ms,
            str(linha.traducao).strip() if manter_word_sync else _texto_visivel_linha(str(linha.traducao)),
        )
        for linha in estruturada.linhas
        if linha.traducao
    ]


def _offset_lrc(texto: str) -> int:
    """Offset numérico (ms); ausente/zero são o mesmo ajuste."""
    _linhas, cabecalho = _linhas_lrc_local(texto)
    for linha in cabecalho:
        if linha.startswith("[offset:"):
            try:
                return int(linha.removeprefix("[offset:").removesuffix("]").strip())
            except ValueError:
                return 0
    return 0


def _campo_exato(valor: str, estruturada: Any, manter_word_sync: bool, referencia: str = "") -> bool:
    """Campo é exatamente a tradução da principal (tempos e textos).

    ``[offset:]`` diferente é ajuste de tempo próprio: não é
    duplicata e não sai em juntas (devin PR #100).
    """
    if referencia and _offset_lrc(valor) != _offset_lrc(referencia):
        return False
    return _comparavel_lrc(valor, manter_word_sync) == _traducao_comparavel(estruturada, manter_word_sync)


def aplicar_layout_traducao(
    settings: Settings,
    caminho: str,
    *,
    force: bool = False,
    entrega_nova: bool = False,
    campos_antes: dict[str, list[str]] | None = None,
    idioma_traducao_hint: str = "",
    simular: bool = False,
) -> bool:
    """Reconcilia as tags LRC embutidas com o layout configurado.

    Juntas: principal bilíngue intercalada no mesmo timestamp, sem
    ``LYRICS-<LANG>`` duplicado. Separadas: ``LYRICS`` só com o
    original sincronizado e ``LYRICS-<LANG>`` só com a tradução,
    sem tradução na principal. Só vale com LRC embutida na matriz
    formato x local: TTML guarda a tradução no bloco próprio e o
    sidecar ``.lrc`` continua intercalado nos dois layouts, sem
    duplicar nem apagar fora da matriz.

    Estado existente só migra com ``force`` (ou numa entrega nova,
    que já nasce no layout): sem force nada é reescrito à toa --
    principal monolíngue + campo sobe p/ juntas como upgrade
    bilíngue de sempre, e em separadas esse estado já está certo.
    Alternativa diferente, outro idioma e valores restantes de
    multivalor são preservados; só a duplicata exata da tradução
    já na principal sai em juntas com force/entrega nova.
    """
    if not settings.lyrics or not _lrc_embutida_na_matriz(settings):
        return False
    if not os.path.isfile(caminho):
        return False
    from deezer_dl.biblioteca.local import _tags, letra_embutida

    tags = _tags(caminho)
    principal = letra_embutida(caminho)
    if not principal.strip() or not texto_sincronizado(principal, "lrc"):
        return False
    campos = _campos_traducao(tags)
    manter = bool(settings.lyrics_word_sync)
    idioma_tag = (tags.get("lyrics_lang") or [""])[0].strip().lower()
    idioma_original = idioma_tag.split("+")[0].split("-")[0] if idioma_tag else ""
    idioma_tag_traducao = idioma_tag.split("+")[1].split("-")[0] if "+" in idioma_tag else ""
    tipo = (tags.get("lyrics_translation_kind_lrc") or [""])[0].strip().lower()
    declarado = bool(
        (tags.get("lyrics_bilingual") or [""])[0] == "1"
        or "+" in idioma_tag
        or tipo in ("humana", "automatica", "automática")
    )
    alvo = _base_idioma(idioma_alvo(settings))
    hint = _base_idioma(idioma_traducao_hint)
    estruturada = _parear_lrc_local(
        principal,
        "",
        declarado_bilingue=declarado,
        idioma_original=idioma_original,
        idioma_traducao=idioma_tag_traducao or hint or alvo,
        idioma_traducao_declarado=bool(idioma_tag_traducao or hint),
        tipo_traducao=tipo if tipo in ("humana", "automatica", "automática") else "",
        manter_word_sync=manter,
    )
    layout = layout_traducao(settings)
    if estruturada is not None and estruturada.bilingue:
        # Principal monolíngue de dois versos com declaração antiga
        # pareia como um par deslocado: só é juntas de verdade com
        # par no mesmo timestamp ou pelo menos dois pares.
        linhas_principal, _cab = _linhas_lrc_local(principal)
        tempos: dict[int, int] = {}
        for ms, texto_linha in linhas_principal:
            if ms is not None and _texto_visivel_linha(texto_linha):
                tempos[ms] = tempos.get(ms, 0) + 1
        pares = sum(1 for linha in estruturada.linhas if linha.traducao)
        if not any(contagem >= 2 for contagem in tempos.values()):
            if pares < 2:
                estruturada = None
            else:
                # Principal só original já separada (4+ versos)
                # também pareia deslocado pela declaração antiga:
                # se um campo casa com a principal inteira como
                # tradução, é monolíngue + campo, não juntas --
                # repetir --force não move verso p/ o campo.
                for nome_campo, valores_campo in campos.items():
                    idioma_campo = nome_campo.removeprefix("LYRICS-").lower()
                    tempos_principal = sorted(
                        ms
                        for ms, texto_linha in linhas_principal
                        if ms is not None and _texto_visivel_linha(texto_linha)
                    )
                    for valor_campo in valores_campo:
                        linhas_campo, _cab_campo = _linhas_lrc_local(valor_campo)
                        tempos_campo = sorted(
                            ms
                            for ms, texto_linha in linhas_campo
                            if ms is not None and _texto_visivel_linha(texto_linha)
                        )
                        if len(tempos_campo) != len(tempos_principal) or any(
                            abs(campo_ms - principal_ms) > 1000
                            for campo_ms, principal_ms in zip(tempos_campo, tempos_principal, strict=True)
                        ):
                            # Campo alternativo ao lado de juntas
                            # com tempos distintos não transforma a
                            # principal em monolíngue (devin #100);
                            # já separada tem um verso de tradução
                            # p/ cada original, nos tempos dele ou
                            # próximos (tempos próprios).
                            continue
                        pareada = _parear_lrc_local(
                            principal,
                            valor_campo,
                            declarado_bilingue=True,
                            idioma_original=idioma_original,
                            idioma_traducao=idioma_campo,
                            idioma_traducao_declarado=True,
                            tipo_traducao=tipo
                            if tipo in ("humana", "automatica", "automática")
                            else "humana",
                            manter_word_sync=manter,
                        )
                        if pareada is not None and pareada.bilingue:
                            estruturada = None
                            break
                    if estruturada is None:
                        break
    valores: dict[str, list[str]] = {}
    removidas: list[str] = []

    def _restaurar_antes(campo_alvo: str, finais_alvo: list[str]) -> list[str]:
        """Alternativa/outro idioma que a entrega nova apagou volta."""
        if not entrega_nova or not campos_antes:
            return finais_alvo
        for campo_antes, valores_antes in campos_antes.items():
            if campo_antes == campo_alvo:
                for valor in valores_antes:
                    if valor not in finais_alvo and not _campo_exato(valor, estruturada, manter, principal):
                        finais_alvo.append(valor)
            else:
                atuais = campos.get(campo_antes, [])
                faltantes = [valor for valor in valores_antes if valor not in atuais]
                if faltantes:
                    valores[campo_antes] = [*atuais, *faltantes]
        return finais_alvo

    if estruturada is not None and estruturada.bilingue:
        # Principal já juntas: migrar/remover duplicata só com
        # force ou entrega nova; sem isso, fica como está.
        if not (force or entrega_nova):
            return False
        idioma = (
            _base_idioma(getattr(estruturada, "idioma_traducao", "")) or idioma_tag_traducao or hint or alvo
        )
        if not idioma:
            return False  # sem idioma provado não se nomeia campo
        campo = f"LYRICS-{idioma.upper()}"
        atuais = campos.get(campo, [])
        alternativas = [v for v in atuais if not _campo_exato(v, estruturada, manter, principal)]
        if layout == "juntas":
            juntas = _render_pares_lrc(estruturada, "juntas", principal)
            if _comparavel_lrc(principal, manter) != _comparavel_lrc(juntas, manter):
                valores["LYRICS"] = [juntas]
            finais = _restaurar_antes(campo, list(alternativas))
            if finais != atuais:
                if finais:
                    valores[campo] = finais
                elif atuais:
                    removidas.append(campo)
        else:
            valores["LYRICS"] = [_render_pares_lrc(estruturada, "original", principal)]
            traducao = _render_pares_lrc(estruturada, "traducao", principal)
            # Campo atual fica inteiro (alternativa e tradução
            # exata já presente); só acrescenta se ainda falta.
            finais = list(atuais)
            if not any(_campo_exato(v, estruturada, manter, principal) for v in atuais):
                finais.append(traducao)
            finais = _restaurar_antes(campo, finais)
            if finais != atuais:
                valores[campo] = finais
    else:
        # Principal monolíngue: campo que casa é a tradução.
        candidatos = []
        for idioma_candidato in (idioma_tag_traducao, hint, alvo):
            if idioma_candidato:
                nome = f"LYRICS-{idioma_candidato.upper()}"
                if nome in campos and nome not in candidatos:
                    candidatos.append(nome)
        if not candidatos and len(campos) == 1:
            candidatos = list(campos)
        achou = False
        for campo in candidatos:
            for valor in campos[campo]:
                idioma_campo = campo.removeprefix("LYRICS-").lower()
                estruturada = _parear_lrc_local(
                    principal,
                    valor,
                    declarado_bilingue=True,
                    idioma_original=idioma_original,
                    idioma_traducao=idioma_campo,
                    idioma_traducao_declarado=True,
                    tipo_traducao=tipo if tipo in ("humana", "automatica", "automática") else "humana",
                    manter_word_sync=manter,
                )
                if estruturada is not None and estruturada.bilingue:
                    achou = True
                    break
            if achou:
                break
        if not achou or estruturada is None:
            return False
        if layout == "separadas":
            return False  # já separadas: nada a reescrever
        # Juntas: intercala (upgrade bilíngue); campo só sai se
        # duplicata exata e com force/entrega nova.
        valores["LYRICS"] = [_render_pares_lrc(estruturada, "juntas", principal)]
        if force or entrega_nova:
            atuais = campos.get(campo, [])
            finais = [v for v in atuais if not _campo_exato(v, estruturada, manter, principal)]
            finais = _restaurar_antes(campo, finais)
            if finais != atuais:
                if finais:
                    valores[campo] = finais
                elif atuais:
                    removidas.append(campo)
    if not valores and not removidas:
        return False
    if simular:
        return True
    from deezer_dl.tags.escrita import gravar_valores

    gravar_valores(caminho, valores, removidas=removidas)
    return True


def _normalizar_identidade_texto(valor: Any) -> str:
    """Nome p/ identidade forte: caixa/acento/pontuação não distinguem."""
    import re
    import unicodedata

    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
    texto = texto.casefold().replace("&", " e ")
    return " ".join(re.findall(r"[a-z0-9]+", texto))


def _identidade_forte_lrcred(candidata: Any, consulta: Any) -> bool:
    """Identidade forte LrcRed: ISRC exato ou nome completo exato.

    Forte é ISRC válido idêntico, ou UPC idêntico + título/artista
    exatos, ou artista + título + álbum exatos (normalizados só em
    caixa/acento/pontuação). Duração declarada não entra: é justamente
    ela que a identidade forte pode vencer (PRISCILLA — HIGH, faixa
    2:12 e letra até 2:28). Sem isso, vale a tolerância de duração.
    """
    import re

    if not candidata or not getattr(candidata, "synchronized", False):
        return False
    fonte = str(getattr(candidata, "source", "") or "").casefold()
    if "lrcred" not in fonte and "lrc.red" not in fonte:
        return False

    def isrc(valor: Any) -> str:
        codigo = re.sub(r"[\s-]", "", str(valor or "")).upper()
        return codigo if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", codigo) else ""

    def upc(valor: Any) -> str:
        return re.sub(r"\D", "", str(valor or "")).lstrip("0")

    isrc_cand = isrc(getattr(candidata, "isrc", ""))
    isrc_consulta = isrc(getattr(consulta, "isrc", ""))
    if isrc_cand and isrc_cand == isrc_consulta:
        return True
    titulo_cand = _normalizar_identidade_texto(getattr(candidata, "track", ""))
    titulo_consulta = _normalizar_identidade_texto(
        getattr(consulta, "track", "") or getattr(consulta, "titulo", "")
    )
    artista_cand = _normalizar_identidade_texto(getattr(candidata, "artist", ""))
    artista_consulta = _normalizar_identidade_texto(
        getattr(consulta, "artist", "") or getattr(consulta, "artista", "")
    )
    if not titulo_cand or titulo_cand != titulo_consulta:
        return False
    if not artista_cand or artista_cand != artista_consulta:
        return False
    upc_cand = upc(getattr(candidata, "upc", ""))
    upc_consulta = upc(getattr(consulta, "upc", ""))
    if upc_cand and upc_cand == upc_consulta:
        return True
    album_cand = _normalizar_identidade_texto(getattr(candidata, "album", ""))
    album_consulta = _normalizar_identidade_texto(getattr(consulta, "album", ""))
    return bool(album_cand and album_cand == album_consulta)


def _candidata_cabe_na_duracao(candidata: Any, duracao: Any) -> bool:
    """Texto e tempos estruturados dentro da tolerância da faixa."""
    try:
        segundos = float(duracao or 0)
    except (TypeError, ValueError):
        return True
    if segundos <= 0:
        return True
    declarada = getattr(candidata, "duration", None)
    try:
        # Sem identidade forte, a duração declarada do resultado
        # também vale (filtro de busca do núcleo: divergência > 3 s
        # fora), mesmo se o último verso couber na faixa.
        if declarada and abs(float(declarada) - segundos) > 3:
            return False
    except (TypeError, ValueError):
        pass
    if not _letra_cabe_na_duracao(str(getattr(candidata, "text", "") or ""), segundos):
        return False
    estruturada = getattr(candidata, "estruturada", None)
    limite_ms = (segundos + 5) * 1000
    return not any(
        tempo > limite_ms
        for linha in (getattr(estruturada, "linhas", ()) or ())
        for tempo in (
            getattr(linha, "inicio_ms", None) or 0,
            getattr(linha, "fim_ms", None) or 0,
            *(
                tempo_palavra
                for palavra in (getattr(linha, "palavras", ()) or ())
                for tempo_palavra in (
                    getattr(palavra, "inicio_ms", None) or 0,
                    getattr(palavra, "fim_ms", None) or 0,
                )
            ),
        )
    )


def _candidata_sincronizada_valida(candidata: Any) -> bool:
    """Sincronia provada no conteúdo, não só no rótulo do provedor."""
    return bool(
        candidata
        and getattr(candidata, "synchronized", False)
        and texto_sincronizado(str(getattr(candidata, "text", "") or ""), "lrc")
    )


def _estruturada_sem_palavras(estruturada: Any) -> Any:
    """Cópia linha por linha: tempos/tradução ficam, palavras saem."""
    if estruturada is None:
        return None
    import dataclasses

    linhas = tuple(
        dataclasses.replace(linha, palavras=()) if getattr(linha, "palavras", ()) else linha
        for linha in (getattr(estruturada, "linhas", ()) or ())
    )
    return dataclasses.replace(estruturada, linhas=linhas)


def _candidata_para_entrega(candidata: Any, *, manter_word_sync: bool) -> Any:
    """Candidata entregue na granularidade configurada.

    ``lyrics_word_sync=false`` é linha por linha no LRC e no TTML;
    ``true`` preserva palavra por palavra. Tradução continua presa
    à linha original (mesmo timestamp/`begin`).
    """
    if manter_word_sync:
        return candidata
    import copy

    copia = copy.copy(candidata)
    copia.text = _sem_sincronia_palavra(str(getattr(candidata, "text", "") or ""))
    copia.estruturada = _estruturada_sem_palavras(getattr(candidata, "estruturada", None))
    return copia


def _ttml_declaracao_utf8(texto: str) -> str:
    """Declaração XML combinando com os bytes UTF-8 gravados."""
    import re

    return re.sub(
        r'^(\ufeff?<\?xml[^>]*?\bencoding\s*=\s*["\'])[^"\']+(["\'])',
        r"\g<1>UTF-8\g<2>",
        texto,
        count=1,
        flags=re.IGNORECASE,
    )


def _ler_ttml_arquivo(caminho: str) -> str:
    """Bytes do .ttml decodificados pela codificação declarada.

    Forçar UTF-8 com substituição trocava acento de ISO-8859-1 por
    ``�`` e a regravação perdia o caractere. Declaração/BOM mandam;
    sem eles, UTF-8 estrito e, por último, latin-1 (sem perda).
    """
    import codecs
    import re

    try:
        with open(caminho, "rb") as fh:
            bruto = fh.read()
    except OSError:
        return ""
    for bom, codificacao in (
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if bruto.startswith(bom):
            try:
                return bruto.decode(codificacao)
            except UnicodeDecodeError:
                break
    declaracao = re.search(
        rb'^(?:\xef\xbb\xbf)?<\?xml[^>]*?\bencoding\s*=\s*["\']([A-Za-z0-9._-]+)["\']',
        bruto[:256],
        flags=re.IGNORECASE,
    )
    candidatas = [declaracao.group(1).decode("ascii")] if declaracao else []
    candidatas.append("utf-8")
    for codificacao in candidatas:
        try:
            return bruto.decode(codificacao)
        except (LookupError, UnicodeDecodeError):
            continue
    return bruto.decode("latin-1")


def _ttml_sem_palavras(texto: str, idioma_traducao: str = "") -> str:
    """TTML word-by-word -> linha por linha, tradução no mesmo `begin`.

    Achata só spans de palavra temporizados no XML existente:
    blocos de tradução (inclusive fora do idioma alvo), metadados,
    ids das linhas e anotações inline sem tempo (ruby/estilo/idioma)
    ficam intactos — mudar a granularidade nunca apaga conteúdo.
    Sem span temporizado, devolve o original (só a declaração de
    codificação é normalizada p/ UTF-8).
    """
    import re
    import xml.etree.ElementTree as ET

    try:
        for prefixo, uri in re.findall(r'xmlns(?::([\w.-]+))?="([^"]+)"', texto):
            # ns0/ns1... são reservados do ElementTree: o serializador
            # escolhe prefixo válido sozinho p/ esses namespaces.
            if prefixo != "xml" and not re.fullmatch(r"ns\d+", prefixo or ""):
                try:
                    ET.register_namespace(prefixo or "", uri)
                except ValueError:
                    pass
        raiz = ET.fromstring(texto)
    except Exception:
        return texto

    def local(tag: Any) -> str:
        return str(tag).rsplit("}", 1)[-1]

    pais = {filho: pai for pai in raiz.iter() for filho in pai}
    spans = [
        elemento
        for elemento in raiz.iter()
        if local(elemento.tag) == "span"
        and any(local(pai.tag) == "p" for pai in _ancestrais(elemento, pais))
        and any(local(chave) in ("begin", "end", "dur") for chave in elemento.attrib)
    ]
    if not spans:
        return _ttml_declaracao_utf8(texto)
    # De dentro p/ fora: span de palavra vira texto/filhos no pai,
    # cauda inclusa. Span com semântica (estilo/idioma/papel/ruby)
    # fica no lugar, só perdendo os atributos de tempo.
    for span in reversed(spans):
        semanticos = [
            chave for chave in span.attrib if local(chave) not in ("begin", "end", "dur", "id", "key")
        ]
        if semanticos:
            for chave in list(span.attrib):
                if local(chave) in ("begin", "end", "dur"):
                    del span.attrib[chave]
            continue
        pai = pais.get(span)
        if pai is None:
            continue
        indice = list(pai).index(span)
        if span.text:
            if indice == 0:
                pai.text = (pai.text or "") + span.text
            else:
                anterior = pai[indice - 1]
                anterior.tail = (anterior.tail or "") + span.text
        filhos = list(span)
        for deslocamento, filho in enumerate(filhos):
            pai.insert(indice + deslocamento, filho)
        if span.tail:
            if filhos:
                ultimo = filhos[-1]
                ultimo.tail = (ultimo.tail or "") + span.tail
            elif indice == 0:
                pai.text = (pai.text or "") + span.tail
            else:
                anterior = pai[indice - 1]
                anterior.tail = (anterior.tail or "") + span.tail
        pai.remove(span)
    for chave in list(raiz.attrib):
        if local(chave) == "timing":
            raiz.attrib[chave] = "Line"
    return ET.tostring(raiz, encoding="unicode", xml_declaration=True)


def _ancestrais(elemento: Any, pais: dict[Any, Any]) -> list[Any]:
    cadeia = []
    atual = pais.get(elemento)
    while atual is not None:
        cadeia.append(atual)
        atual = pais.get(atual)
    return cadeia


def _sem_traducao_indevida(resultado: Any, idioma: str) -> Any:
    """Descarta a tradução da Deezer que ninguém pediu.

    Música já no idioma alvo não ganha tradução (a Deezer manda a
    inglesa em faixa em português), nem tradução que veio em outro
    idioma. Pedir explicitamente = mudar o idioma alvo. Sem
    detecção forte, mantém o que veio.
    """
    alvo = str(idioma or "").strip().lower().replace("_", "-").split("-")[0]
    if not alvo or len(resultado) < 4 or not resultado[2] or not resultado[3]:
        return resultado
    texto, sincronizada, _bilingue, pares = resultado[:4]
    originais = idioma_real("\n".join(original for _ms, original, _tr in pares))
    traducoes = idioma_real("\n".join(tr for _ms, _original, tr in pares if tr))
    if originais != alvo and traducoes in ("", alvo):
        return resultado
    linhas = texto.split("\n")
    if len(linhas) != len(pares) + sum(1 for par in pares if par[2]):
        return resultado
    mantidas: list[str] = []
    posicao = 0
    for _ms, _original, traducao in pares:
        mantidas.append(linhas[posicao])
        posicao += 2 if traducao else 1
    return "\n".join(mantidas), sincronizada, False, tuple((ms, original, "") for ms, original, _ in pares)


def _chamar_nativa(cliente: Any, faixa_id: str, *, idioma: str, prazo_s: float | None) -> Any:
    """Nativa detalhada com idioma alvo e prazo absoluto da fonte.

    Cliente antigo/dublê sem ``idioma``/``prazo_s`` segue chamado
    só com o ID. Com prazo, a chamada roda em fio daemon e quem
    chama retoma no vencimento mesmo se transporte, limitador ou
    autenticação bloquearem: resultado tardio é descartado e não
    come o tempo dos provedores externos/Google.
    """
    if prazo_s is not None and prazo_s <= 0:
        return "", False, False, ()

    def executar() -> Any:
        import inspect

        detalhada = getattr(cliente, "buscar_letra_detalhada", None)
        if not callable(detalhada):
            texto, sincronizada = cliente.buscar_letra(faixa_id)
            return texto, sincronizada, False
        try:
            parametros = inspect.signature(detalhada).parameters
        except (TypeError, ValueError):
            return detalhada(faixa_id)
        kwargs: dict[str, Any] = {}
        if "idioma" in parametros or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()
        ):
            kwargs["idioma"] = idioma
        if "prazo_s" in parametros or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values()
        ):
            kwargs["prazo_s"] = prazo_s
        return detalhada(faixa_id, **kwargs)

    if prazo_s is None:
        return _sem_traducao_indevida(executar(), idioma)
    caixa: dict[str, Any] = {}

    def alvo() -> None:
        try:
            caixa["resultado"] = executar()
        except BaseException as exc:  # repassa no fio chamador
            caixa["erro"] = exc

    fio = threading.Thread(target=alvo, name="dzdl-letra-nativa-fonte", daemon=True)
    fio.start()
    fio.join(max(0.0, float(prazo_s)))
    if fio.is_alive():
        return "", False, False, ()
    if "erro" in caixa:
        raise caixa["erro"]
    return _sem_traducao_indevida(caixa.get("resultado", ("", False, False, ())), idioma)


def _prazo_restante_fonte() -> float | None:
    """Restante do ``http_budget`` da fonte (núcleo), se aberto.

    O gateway usa httpx próprio e o orçamento do núcleo não o
    limitava: quem passa o teto à nativa é este serviço.
    """
    try:
        from ultra_core.http_resiliente import tempo_restante_orcamento

        restante = tempo_restante_orcamento()
    except Exception:
        return None
    if restante is None:
        return None
    return max(0.0, float(restante))


def _romaji_de_kana(texto: str) -> str:
    """Transliteração aproximada kana->romaji p/ comparar pares.

    Só p/ reconhecer segunda linha que é a leitura do original
    (ごったまぜのよう -> gotta maze no you), não tradução. Kanji
    fica como está (sem leitura conhecida, não casa com romaji).
    """
    base = {
        "あ": "a",
        "い": "i",
        "う": "u",
        "え": "e",
        "お": "o",
        "か": "ka",
        "き": "ki",
        "く": "ku",
        "け": "ke",
        "こ": "ko",
        "が": "ga",
        "ぎ": "gi",
        "ぐ": "gu",
        "げ": "ge",
        "ご": "go",
        "さ": "sa",
        "し": "shi",
        "す": "su",
        "せ": "se",
        "そ": "so",
        "ざ": "za",
        "じ": "ji",
        "ず": "zu",
        "ぜ": "ze",
        "ぞ": "zo",
        "た": "ta",
        "ち": "chi",
        "つ": "tsu",
        "て": "te",
        "と": "to",
        "だ": "da",
        "ぢ": "ji",
        "づ": "zu",
        "で": "de",
        "ど": "do",
        "な": "na",
        "に": "ni",
        "ぬ": "nu",
        "ね": "ne",
        "の": "no",
        "は": "ha",
        "ひ": "hi",
        "ふ": "fu",
        "へ": "he",
        "ほ": "ho",
        "ば": "ba",
        "び": "bi",
        "ぶ": "bu",
        "べ": "be",
        "ぼ": "bo",
        "ぱ": "pa",
        "ぴ": "pi",
        "ぷ": "pu",
        "ぺ": "pe",
        "ぽ": "po",
        "ま": "ma",
        "み": "mi",
        "む": "mu",
        "め": "me",
        "も": "mo",
        "や": "ya",
        "ゆ": "yu",
        "よ": "yo",
        "ら": "ra",
        "り": "ri",
        "る": "ru",
        "れ": "re",
        "ろ": "ro",
        "わ": "wa",
        "を": "wo",
        "ん": "n",
        "ぁ": "a",
        "ぃ": "i",
        "ぅ": "u",
        "ぇ": "e",
        "ぉ": "o",
    }
    digrafos = {
        "きゃ": "kya",
        "きゅ": "kyu",
        "きょ": "kyo",
        "しゃ": "sha",
        "しゅ": "shu",
        "しょ": "sho",
        "ちゃ": "cha",
        "ちゅ": "chu",
        "ちょ": "cho",
        "にゃ": "nya",
        "にゅ": "nyu",
        "にょ": "nyo",
        "ひゃ": "hya",
        "ひゅ": "hyu",
        "ひょ": "hyo",
        "みゃ": "mya",
        "みゅ": "myu",
        "みょ": "myo",
        "りゃ": "rya",
        "りゅ": "ryu",
        "りょ": "ryo",
        "ぎゃ": "gya",
        "ぎゅ": "gyu",
        "ぎょ": "gyo",
        "じゃ": "ja",
        "じゅ": "ju",
        "じょ": "jo",
        "びゃ": "bya",
        "びゅ": "byu",
        "びょ": "byo",
        "ぴゃ": "pya",
        "ぴゅ": "pyu",
        "ぴょ": "pyo",
        "ふぁ": "fa",
        "ふぃ": "fi",
        "ふぇ": "fe",
        "ふぉ": "fo",
    }
    # Katakana -> hiragana (mesma leitura).
    texto = "".join(chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch for ch in str(texto or ""))
    saida: list[str] = []
    indice = 0
    geminar = False
    while indice < len(texto):
        ch = texto[indice]
        if ch == "っ":
            geminar = True
            indice += 1
            continue
        if ch == "ー":
            if saida and saida[-1] and saida[-1][-1] in "aiueo":
                saida.append(saida[-1][-1])
            indice += 1
            continue
        par = texto[indice : indice + 2]
        if par in digrafos:
            silaba = digrafos[par]
            indice += 2
        elif ch in base:
            silaba = base[ch]
            indice += 1
        else:
            saida.append(ch)
            indice += 1
            geminar = False
            continue
        if geminar and silaba:
            saida.append("t" if silaba.startswith("ch") else silaba[0])
            geminar = False
        saida.append(silaba)
    return "".join(saida)


def _promover_bilingue_intercalado(candidata: Any, idioma_alvo_texto: str) -> bool:
    """Reconhece tradução intercalada sem marca, com prova de idioma.

    Horário repetido sozinho não prova tradução: dueto monolíngue
    também tem duas vozes no mesmo início. Só promove quando a
    maioria dos timestamps traz exatamente original+segunda linha,
    a detecção forte separa os idiomas e a segunda linha está no
    idioma alvo. Ao promover, pareia original/tradução na
    estruturada (preservando tempos/palavras do original), para o
    TTML vincular a tradução em vez de gravá-la como verso.
    """
    import dataclasses
    import re

    alvo = str(idioma_alvo_texto or "").strip().lower().replace("_", "-").split("-")[0]
    if not alvo or getattr(candidata, "bilingual", False):
        return False
    estruturada = getattr(candidata, "estruturada", None)
    if estruturada is not None and (
        getattr(estruturada, "bilingue", False)
        or any(getattr(linha, "traducao", None) for linha in getattr(estruturada, "linhas", ()) or ())
    ):
        return False
    por_tempo: dict[int, list[str]] = {}
    ordem: list[int] = []
    pausas: list[int] = []
    for bruta in str(getattr(candidata, "text", "") or "").splitlines():
        deslocamento = re.match(r"^\[offset:\s*([+-]?\d+)\s*\]\s*$", bruta.strip(), re.IGNORECASE)
        if deslocamento and int(deslocamento.group(1)) != 0:
            # Igual ao analisador do núcleo: sem aplicar o offset,
            # sintetizar TTML dos horários brutos dessincroniza.
            return False
        achado = re.match(r"^\[(\d+):(\d{2})(?:\.(\d{1,3}))?\](.*)$", bruta.strip())
        if not achado:
            continue
        ms = (
            int(achado.group(1)) * 60000
            + int(achado.group(2)) * 1000
            + int((achado.group(3) or "0").ljust(3, "0"))
        )
        # Sincronia por palavra não entra no texto visível.
        texto = re.sub(r"<\d+:\d{2}(?:\.\d{1,3})?>", "", achado.group(4)).strip()
        texto = " ".join(texto.split())
        if not texto:
            pausas.append(ms)
            continue
        if ms not in por_tempo:
            por_tempo[ms] = []
            ordem.append(ms)
        por_tempo[ms].append(texto)
    if len(ordem) < 3:
        return False
    pares = [
        ms
        for ms in ordem
        if len(por_tempo[ms]) == 2 and por_tempo[ms][0].casefold() != por_tempo[ms][1].casefold()
    ]
    if len(pares) < 3 or len(pares) * 5 < len(ordem) * 3:
        return False
    originais = [por_tempo[ms][0] for ms in pares]
    traducoes = [por_tempo[ms][1] for ms in pares]
    try:
        from ultra_core.letras.mxm_traducao import MIN_EVIDENCIA_IDIOMA, detect_language

        idioma_original, evidencia_original = detect_language(originais)
        idioma_traducao, evidencia_traducao = detect_language(traducoes)
    except Exception:
        return False
    if idioma_traducao != alvo or evidencia_traducao < MIN_EVIDENCIA_IDIOMA:
        return False
    original_por_escrita = False
    if not idioma_original or evidencia_original < MIN_EVIDENCIA_IDIOMA:
        # Detector por vocabulário só cobre 6 idiomas: escrita
        # forte (kana/hangul/han/cirílico etc.) prova o outro lado
        # sem chutar idioma específico em escrita compartilhada.
        import unicodedata

        letras = [ch for texto in originais for ch in texto if ch.isalpha()]
        if len(letras) < 12:
            return False

        def fracao(prefixos: tuple[str, ...]) -> float:
            return sum(1 for ch in letras if unicodedata.name(ch, "").startswith(prefixos)) / len(letras)

        kana = fracao(("HIRAGANA", "KATAKANA"))
        han = fracao(("CJK",))
        hangul = fracao(("HANGUL",))
        outras = max(
            fracao((prefixo,)) for prefixo in ("CYRILLIC", "ARABIC", "HEBREW", "GREEK", "THAI", "DEVANAGARI")
        )
        if kana >= 0.2 and kana + han >= 0.6:
            idioma_original = "ja"
        elif hangul >= 0.6:
            idioma_original = "ko"
        elif han >= 0.6:
            idioma_original = "zh"
        elif outras >= 0.85:
            idioma_original = ""  # escrita compartilhada: sem chute
        else:
            return False
        original_por_escrita = True
    if idioma_original == alvo:
        return False
    if original_por_escrita or idioma_original == "ja":
        # Romanização do original (kimi to boku no ai) não é
        # tradução: partículas romanizadas (to/no/de/na...) contam
        # como palavra comum do alvo no detector. Só promove com
        # evidência do alvo fora das partículas ambíguas.
        try:
            from ultra_core.letras.mxm_traducao import _STOPWORDS

            palavras_alvo = _STOPWORDS.get(alvo, frozenset())
        except Exception:
            palavras_alvo = frozenset()
        ambiguas = {
            "wa",
            "ga",
            "wo",
            "ni",
            "he",
            "to",
            "no",
            "mo",
            "ka",
            "ya",
            "na",
            "da",
            "de",
            "ne",
            "yo",
            "sa",
            "te",
            "ba",
            "a",
            "i",
            "me",
            "do",
            "so",
            "by",
            "as",
            "an",
            "or",
            "se",
            "la",
            "le",
            "el",
            "en",
            "un",
            "una",
            "con",
            "por",
            "para",
            "que",
            "e",
            "o",
            "os",
            "em",
            "um",
            "ma",
            "shi",
            "bu",
            "ta",
            "men",
            # Romanização plausível que também é palavra do alvo:
            # よう -> you, いん -> in, おん -> on, かん -> can,
            # なう -> now, 有 -> you.
            "you",
            "in",
            "on",
            "can",
            "now",
        }
        tokens = re.findall(r"[^\W\d_]+", " ".join(traducoes).lower())
        evidencia = [t for t in tokens if t in palavras_alvo]
        distintas = {t for t in evidencia if t not in ambiguas}
        # Vocabulário repetido também prova: uma palavra do alvo
        # fora das ambíguas recorrente em vários versos (ex.: "eu"
        # em "Eu vim de longe" x6) é tradução, não romanização.
        linhas_com_evidencia = sum(
            1
            for linha in traducoes
            if any(t in palavras_alvo and t not in ambiguas for t in re.findall(r"[^\W\d_]+", linha.lower()))
        )
        if len(distintas) < 2 and linhas_com_evidencia < 3:
            # Tradução curta real ("You smile/shine/glow") só tem
            # "you" no vocabulário do detector, mas smile/glow não
            # são romanização japonesa plausível (l/cluster/final
            # impossível no romaji): se a maioria dos versos tem
            # token impossível no romaji, é tradução, não leitura
            # do original. Romaji de verdade (mou ichido aeru you)
            # é todo plausível e continua rejeitado.
            if idioma_original != "ja":
                return False

            def _romaji_plausivel(token: str) -> bool:
                if any(letra in token for letra in "lvxq"):
                    return False
                resto = token
                while resto:
                    # Geminação (sokuon): kitto/zutto/ippai/gakkou
                    # e tcha de matcha são romaji válido.
                    if len(resto) >= 2 and resto[0] == resto[1] and resto[0] in "bcdfghjkprstz":
                        resto = resto[1:]
                    elif resto.startswith("tch"):
                        resto = resto[1:]
                    achado = re.match(
                        r"^(?:ch|sh|ts|[bcdfghjkmnprstwyz]y?)?[aiueo]|^n(?![aiueoy])",
                        resto,
                    )
                    if not achado:
                        return False
                    resto = resto[achado.end() :]
                return True

            def _eh_romanizacao(original: str, traducao: str) -> bool:
                leitura = re.sub(r"[^a-z]", "", _romaji_de_kana(original).lower())
                segunda = re.sub(r"[^a-z]", "", traducao.lower())
                if leitura and leitura == segunda:
                    return True
                # Kanji sem leitura conhecida: inconclusivo, não
                # evidência de tradução. Se a parte em kana casa
                # dentro da segunda linha (風のよう -> kaze no you,
                # leitura "noyou"), é romanização.
                tem_kanji = any("\u4e00" <= ch <= "\u9fff" for ch in original)
                if not tem_kanji:
                    return False
                # Trecho longo casando dentro da linha, ou trecho
                # curto como palavra inteira (の -> "no" em
                # "kaze no you"); letra solta dentro de "amaze"
                # não prova nada.
                if len(leitura) >= 4 and leitura in segunda:
                    return True
                tokens = re.findall(r"[^\W\d_]+", traducao.lower())
                return len(leitura) >= 2 and leitura in tokens

            # "z" só prova romaji com correspondência à leitura do
            # original (gotta maze no you = ごったまぜのよう);
            # "You amaze me" segmenta a-ma-ze mas é inglês.
            linhas_romaji = sum(
                1
                for original, linha in zip(originais, traducoes, strict=True)
                if all(_romaji_plausivel(t) for t in re.findall(r"[^\W\d_]+", linha.lower()))
                and ("z" not in linha.lower() or _eh_romanizacao(original, linha))
            )
            # Construção inglesa ("You gotta go/run/hide"): gotta/
            # wanna/gonna e contrações são inglês, não romaji,
            # mesmo com sílabas plausíveis (go+ta).
            palavras_construcao = {
                "gotta",
                "wanna",
                "gonna",
                "hafta",
                "aint",
                "dont",
                "cant",
                "wont",
                "isnt",
                "arent",
                "doesnt",
                "didnt",
                "couldnt",
                "wouldnt",
                "shouldnt",
                "im",
                "youre",
                "weve",
                "theyre",
                "lets",
                "thats",
                "whats",
            }

            # Só alvo inglês, evidência por par e cobrindo fração
            # dos versos: um "gotta" copiado do original num par
            # só não desativa o filtro da letra romanizada inteira.
            def _construcao_explicada(original: str, traducao: str) -> bool:
                # Marcador explicado pelo kana (ごった -> gotta em
                # "gotta maze no you") não é inglês; coincidência
                # curta em outro token (ご退場 -> go em "You gotta
                # go") não anula o marcador.
                marcadores = palavras_construcao & set(re.findall(r"[^\W\d_]+", traducao.lower()))
                leitura = re.sub(r"[^a-z]", "", _romaji_de_kana(original).lower())
                return bool(marcadores) and all(marcador in leitura for marcador in marcadores)

            linhas_construcao = sum(
                1
                for original, traducao in zip(originais, traducoes, strict=True)
                if palavras_construcao & set(re.findall(r"[^\W\d_]+", traducao.lower()))
                and not palavras_construcao & set(re.findall(r"[^\W\d_]+", original.lower()))
                and not _construcao_explicada(original, traducao)
            )
            # Dois versos com construção introduzida pela tradução
            # já distinguem do romaji (o resto pode ser verso curto
            # "You hide"); copiado do original não conta acima.
            construcao_inglesa = alvo == "en" and linhas_construcao >= 2
            if linhas_romaji * 5 >= len(traducoes) * 4 and not construcao_inglesa:
                return False
    try:
        from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

        if estruturada is not None:
            existentes = list(getattr(estruturada, "linhas", ()) or ())
            achatadas = [(ms, texto) for ms in ordem for texto in por_tempo[ms]]
            cantadas = [linha for linha in existentes if str(getattr(linha, "texto", "") or "").strip()]
            if len(cantadas) != len(achatadas) or any(
                getattr(linha, "inicio_ms", None) != ms
                or " ".join(str(getattr(linha, "texto", "") or "").split()) != texto
                for linha, (ms, texto) in zip(cantadas, achatadas, strict=True)
            ):
                return False
            novas: list[Any] = []
            indice = 0
            consumidos: set[int] = set()
            posicao = 0
            while posicao < len(existentes):
                linha = existentes[posicao]
                posicao += 1
                if not str(getattr(linha, "texto", "") or "").strip():
                    novas.append(linha)  # pausa explícita fica
                    continue
                ms, texto = achatadas[indice]
                indice += 1
                if ms in pares and ms not in consumidos and texto == por_tempo[ms][0]:
                    consumidos.add(ms)
                    # A tradução é a próxima linha cantada; pausas
                    # entre original e tradução também ficam.
                    entre: list[Any] = []
                    while (
                        posicao < len(existentes)
                        and not str(getattr(existentes[posicao], "texto", "") or "").strip()
                    ):
                        entre.append(existentes[posicao])
                        posicao += 1
                    if posicao >= len(existentes):
                        return False
                    segunda = existentes[posicao]
                    posicao += 1
                    indice += 1
                    novas.append(
                        dataclasses.replace(
                            linha,
                            traducao=por_tempo[ms][1],
                            fim_ms=getattr(linha, "fim_ms", None) or getattr(segunda, "fim_ms", None),
                        )
                    )
                    novas.extend(entre)
                else:
                    novas.append(linha)
            candidata.estruturada = dataclasses.replace(
                estruturada,
                linhas=tuple(novas),
                idioma_original=idioma_original,
                idioma_traducao=alvo,
                tipo_traducao="humana",
                traducao_completa=True,
            )
        else:
            linhas: list[Any] = []
            for ms in ordem:
                if ms in pares:
                    linhas.append(LinhaLetra(texto=por_tempo[ms][0], inicio_ms=ms, traducao=por_tempo[ms][1]))
                else:
                    linhas.extend(LinhaLetra(texto=texto, inicio_ms=ms) for texto in por_tempo[ms])
            linhas.extend(LinhaLetra(texto="", inicio_ms=ms) for ms in pausas)
            linhas.sort(key=lambda linha: (linha.inicio_ms is None, linha.inicio_ms or 0))
            candidata.estruturada = LetraEstruturada(
                linhas=tuple(linhas),
                idioma_original=idioma_original,
                idioma_traducao=alvo,
                tipo_traducao="humana",
                traducao_completa=True,
            )
    except Exception:
        return False
    candidata.bilingual = True
    candidata.translation_kind = "humana"
    candidata.language = f"{idioma_original or 'und'}+{alvo}"
    return True


def _base_idioma(idioma: Any) -> str:
    return str(idioma or "").strip().lower().replace("_", "-").split("-")[0]


def idioma_traducao_declarado(idioma: Any) -> str:
    """Idioma da tradução num par ``es+en``/``en+pt`` (``""`` sem par)."""
    partes = [parte for parte in str(idioma or "").strip().lower().split("+") if parte.strip()]
    return _base_idioma(partes[1]) if len(partes) > 1 else ""


def _idioma_traducao_candidata(candidate: Any) -> str:
    """Idioma provado da tradução da candidata (``""`` = não provado).

    Estruturada manda; depois o par declarado (``es+en``); depois
    detecção forte nas segundas linhas intercaladas. Detecção
    fraca devolve ``""``: candidata assim é reserva, nunca
    entrega que bloqueia a busca da tradução no alvo (LrcRed PT).
    """
    estruturada = getattr(candidate, "estruturada", None)
    idioma = _base_idioma(getattr(estruturada, "idioma_traducao", ""))
    if idioma:
        return idioma
    idioma = idioma_traducao_declarado(getattr(candidate, "language", ""))
    if idioma:
        return idioma
    import re

    por_tempo: dict[str, list[str]] = {}
    for bruta in str(getattr(candidate, "text", "") or "").splitlines():
        achado = re.match(r"^(\[\d+:\d{2}(?:\.\d{1,3})?\])(.*)$", bruta.strip())
        if achado and achado.group(2).strip():
            por_tempo.setdefault(achado.group(1), []).append(achado.group(2).strip())
    segundas = [linhas[1] for linhas in por_tempo.values() if len(linhas) == 2]
    if len(segundas) < 3:
        return ""
    try:
        from ultra_core.letras.mxm_traducao import MIN_EVIDENCIA_IDIOMA, detect_language

        detectado, evidencia = detect_language(segundas)
    except Exception:
        return ""
    return str(detectado) if detectado and evidencia >= MIN_EVIDENCIA_IDIOMA else ""


def _candidata_original_sem_traducao(candidate: Any) -> Any:
    """Original monolíngue de bilíngue intercalada (p/ traduzir ao alvo).

    Estruturada manda (versos sem a tradução); sem ela, primeira
    linha de cada timestamp repetido. Sem pares provados devolve
    ``None``: nunca chuta qual linha é original.
    """
    import dataclasses
    import re

    estruturada = getattr(candidate, "estruturada", None)
    linhas_est = list(getattr(estruturada, "linhas", ()) or ())
    if linhas_est and any(getattr(linha, "traducao", None) for linha in linhas_est):
        texto = "\n".join(
            f"[{int(linha.inicio_ms) // 60000:02d}:{(int(linha.inicio_ms) % 60000) / 1000:05.2f}]"
            f"{linha.texto}"
            for linha in linhas_est
            if linha.texto
        )
        if texto:
            return dataclasses.replace(
                candidate,
                text=texto,
                bilingual=False,
                translation_kind="",
                language=_base_idioma(getattr(estruturada, "idioma_original", ""))
                or idioma_traducao_declarado(getattr(candidate, "language", ""))
                or "unknown",
                estruturada=None,
            )
    por_tempo: dict[str, list[str]] = {}
    ordem: list[str] = []
    for bruta in str(getattr(candidate, "text", "") or "").splitlines():
        achado = re.match(r"^(\[\d+:\d{2}(?:\.\d{1,3})?\])(.*)$", bruta.strip())
        if not achado or not achado.group(2).strip():
            continue
        if achado.group(1) not in por_tempo:
            por_tempo[achado.group(1)] = []
            ordem.append(achado.group(1))
        por_tempo[achado.group(1)].append(achado.group(2).strip())
    pares = [tempo for tempo in ordem if len(por_tempo[tempo]) == 2]
    if len(pares) < 3 or len(pares) * 5 < len(ordem) * 3:
        return None
    texto = "\n".join(f"{tempo}{por_tempo[tempo][0]}" for tempo in ordem)
    idioma_original = str(getattr(candidate, "language", "") or "").split("+")[0]
    return dataclasses.replace(
        candidate,
        text=texto,
        bilingual=False,
        translation_kind="",
        language=_base_idioma(idioma_original) or "unknown",
        estruturada=None,
    )


class MotorLetras(LyricsEngine):
    """Motor do núcleo com Deezer primeiro + pré-busca capturada.

    Tabelas iguais ao _EngineTidal: fonte da casa no slot/rank do
    Qobuz, restante na ordem do núcleo. Entrega (2026-12-28):
    Deezer sincronizada com tradução humana primeiro, depois
    provedor externo sincronizado com tradução humana, depois
    Deezer sincronizada sem tradução, depois os outros
    sincronizados sem tradução; Google só por último, sem
    tradução humana.
    """

    cliente_nativo_padrao: Any = None
    PROVIDERS: tuple[str, ...] = ("_provider_deezer",) + tuple(
        nome for nome in LyricsEngine.PROVIDERS if nome != "_provider_qobuz"
    )
    PROVIDER_RANKS = {
        **LyricsEngine.PROVIDER_RANKS,
        "_provider_deezer": LyricsEngine.PROVIDER_RANKS["_provider_qobuz"],
    }
    PROVIDER_LABELS = {**LyricsEngine.PROVIDER_LABELS, "_provider_deezer": "Deezer"}
    TRANSLATION_SEEKERS: tuple[str, ...] = ("_provider_deezer",) + tuple(
        nome for nome in LyricsEngine.TRANSLATION_SEEKERS if nome != "_provider_qobuz"
    )
    # GraphQL do Deezer traz lineTranslated (humana): traduz.
    TRANSLATING_PROVIDERS: tuple[str, ...] = ("_provider_deezer",) + tuple(
        nome for nome in LyricsEngine.TRANSLATING_PROVIDERS if nome != "_provider_qobuz"
    )

    def _inject_metadata(self, *args: Any, **kwargs: Any) -> Any:
        # Compat. núcleo publicado (<=0.10.8) sem guarda em
        # `self.settings.lyrics_word_sync` (igual qobuz/tidal):
        # sem instância completa, padrão linha por linha.
        if getattr(self, "settings", None) is None:
            shim = object.__new__(MotorLetras)
            shim.settings = types.SimpleNamespace(lyrics_word_sync=False)
            from ultra_core.letras import engine as _engine_nucleo

            shim.terminal = getattr(_engine_nucleo, "_ui_padrao", None)
            return LyricsEngine._inject_metadata(shim, *args, **kwargs)
        return super()._inject_metadata(*args, **kwargs)

    def definir_nativa(self, cliente: Any, faixa_id: str) -> None:
        """Cliente/faixa da busca corrente (por thread, motor único)."""
        local = self._captura_local()
        local.cliente_nativo = cliente
        local.faixa_nativa = faixa_id

    def definir_etapa(self, etapa: Callable[[str], None] | None) -> None:
        """Destino dos eventos transitórios de provedor (por thread).

        O núcleo publicado (0.10.6) não tem ``on_provider``: quem
        nomeia a fonte corrente é este motor, na consulta de cada
        fonte, igual com o núcleo novo (sem duplicar o evento).
        """
        self._captura_local().etapa_letra = etapa

    def _notificar_etapa(self, texto: str) -> None:
        etapa = getattr(self._captura_local(), "etapa_letra", None)
        if etapa is not None:
            try:
                etapa(texto)
            except Exception:
                pass  # progresso nunca derruba a letra

    def _consultar_fonte(self, provider_name: str, query: Any, network_budget: Any) -> Any:
        """Consulta nomeando a fonte e o timeout dela na linha viva.

        ``letra:buscando:<rótulo>:<teto>`` na largada da fonte e
        ``letra:timeout:<rótulo>:<teto>`` quando o orçamento da
        fonte (15s) vence sem candidata: a tela diz onde está e
        qual fonte estourou, nunca um "aguardando" genérico mudo.
        """
        rotulo = self.PROVIDER_LABELS.get(provider_name, provider_name.removeprefix("_provider_"))
        try:
            teto = float(network_budget) if network_budget else float(LYRICS_NETWORK_BUDGET)
        except (TypeError, ValueError):
            teto = float(LYRICS_NETWORK_BUDGET)
        self._notificar_etapa(f"letra:buscando:{rotulo}:{teto:g}")
        inicio = time.monotonic()
        try:
            candidata = super()._consultar_fonte(provider_name, query, network_budget)
        except BaseException:
            if time.monotonic() - inicio >= teto - 0.25:
                self._notificar_etapa(f"letra:timeout:{rotulo}:{teto:g}")
            raise
        if candidata is None and time.monotonic() - inicio >= teto - 0.25:
            self._notificar_etapa(f"letra:timeout:{rotulo}:{teto:g}")
        if candidata is None and provider_name == "_provider_lrcred":
            # Identidade forte vence duração divergente: a primeira
            # consulta já aplicou a tolerância do núcleo. Sem ela,
            # repete sem duração só p/ provar identidade forte (ou
            # letra que caiba); fraca divergente continua fora.
            duracao = getattr(query, "duration", None)
            if duracao:
                try:
                    import copy
                    import dataclasses

                    consulta_sem_duracao: Any = (
                        dataclasses.replace(query, duration=None)
                        if dataclasses.is_dataclass(query) and not isinstance(query, type)
                        else copy.copy(query)
                    )
                    if not dataclasses.is_dataclass(query):
                        consulta_sem_duracao.duration = None
                    alternativa = super()._consultar_fonte(
                        provider_name, consulta_sem_duracao, network_budget
                    )
                except Exception:
                    alternativa = None
                if (
                    alternativa is not None
                    and _candidata_sincronizada_valida(alternativa)
                    and (
                        _candidata_cabe_na_duracao(alternativa, duracao)
                        or _identidade_forte_lrcred(alternativa, query)
                    )
                ):
                    candidata = alternativa
        if candidata is not None and provider_name == "_provider_lrcred":
            try:
                candidata._identidade_forte_lrcred = _identidade_forte_lrcred(candidata, query)
            except Exception:
                pass
        if candidata is not None and provider_name != "_provider_deezer":
            # Tradução intercalada sem marca só vira humana com
            # prova de idioma + pares estruturados p/ TTML; dueto
            # monolíngue não sobrescreve tradução genuína.
            _promover_bilingue_intercalado(
                candidata,
                str(getattr(getattr(self, "settings", None), "lyrics_translation_lang", "") or ""),
            )
        return candidata

    def _acao_da_candidata(
        self, candidate: Any, provider_name: str, quer_traducao: bool, tem_reserva: bool
    ) -> str:
        """Prioridade de entrega pelo idioma alvo (padrão pt).

        Humana no alvo entrega na hora (Deezer primeiro, sem
        consultar externo; externo PT vence a reserva). Humana
        fora do alvo (EN) ou de idioma não provado (detecção
        fraca) é reserva: segue procurando PT (LrcRed incluso) e
        só entrega se nada melhor vier -- automática PT opt-in
        ainda vence essa reserva na entrega. Automática no alvo
        também é reserva (humana PT seguinte vence). Monolíngue
        de quem traduz é reserva p/ a humana; com reserva, outra
        monolíngue não derruba. Sem idioma alvo, a config manda
        e a humana entrega como antes.
        """
        if not candidate or not getattr(candidate, "text", ""):
            return "seguir"
        bilingue = bool(getattr(candidate, "bilingual", False))
        tipo = str(getattr(candidate, "translation_kind", "") or "").strip().lower()
        quer = bool(
            quer_traducao or getattr(getattr(self, "settings", None), "lyrics_auto_translation", False)
        )
        alvo = _base_idioma(getattr(getattr(self, "settings", None), "lyrics_translation_lang", ""))
        if bilingue and alvo:
            idioma = _idioma_traducao_candidata(candidate)
            if not idioma and provider_name == "_provider_deezer" and tipo != "automatica":
                # Nativa pedida no idioma alvo (Accept-Language) e
                # tradução provada fora do alvo já foi removida:
                # bilíngue que sobrou é a do alvo, mesmo sem
                # detecção forte no texto curto.
                idioma = alvo
            if tipo == "automatica":
                return "reserva" if idioma in ("", alvo) else "seguir"
            if idioma == alvo:
                return "entregar"
            return "reserva"  # EN/fraca: não bloqueia a busca PT
        if bilingue:
            return "entregar"
        if tem_reserva:
            return "seguir"  # sem tradução não derruba a reserva
        if quer and provider_name in self.TRANSLATION_SEEKERS:
            return "reserva"
        return "entregar"

    def _com_traducao_automatica(
        self, candidate: Any, network_budget: Any = None, on_provider: Any = None
    ) -> Any:
        """Google por último, mas PT automática vence EN humana.

        Bilíngue já no alvo nunca chama o Google; bilíngue fora do
        alvo (reserva EN) com automática opt-in ligada é despida
        p/ o original e traduzida p/ o alvo -- se o Google falhar,
        a reserva EN volta intacta (nunca rebaixa p/ monolíngue).
        Sem sincronia nunca traduz nem grava (regra absoluta).
        A cascata já buscou a humana no alvo antes.
        """
        if getattr(candidate, "bilingual", False):
            alvo = _base_idioma(getattr(getattr(self, "settings", None), "lyrics_translation_lang", ""))
            if (
                not alvo
                or not getattr(getattr(self, "settings", None), "lyrics_auto_translation", False)
                or _idioma_traducao_candidata(candidate) == alvo
            ):
                return candidate
            original = _candidata_original_sem_traducao(candidate)
            if original is None:
                return candidate
            if getattr(candidate, "_identidade_forte_lrcred", False):
                try:
                    original._identidade_forte_lrcred = True
                except Exception:
                    pass
            traduzida = self._com_traducao_automatica(original, network_budget, on_provider=on_provider)
            return traduzida if getattr(traduzida, "bilingual", False) else candidate
        if not _candidata_sincronizada_valida(candidate):
            return candidate
        traduz = bool(getattr(self.settings, "lyrics_auto_translation", False))
        kwargs = {"on_provider": on_provider} if on_provider is not None else {}
        if not traduz:
            return super()._com_traducao_automatica(candidate, network_budget, **kwargs)
        try:
            teto = float(network_budget) if network_budget else float(LYRICS_NETWORK_BUDGET)
        except (TypeError, ValueError):
            teto = float(LYRICS_NETWORK_BUDGET)
        rotulo = "Google Tradutor"
        self._notificar_etapa(f"letra:buscando:{rotulo}:{teto:g}")
        inicio = time.monotonic()
        resultado = super()._com_traducao_automatica(candidate, network_budget, **kwargs)
        if getattr(candidate, "_identidade_forte_lrcred", False) and resultado is not candidate:
            # O núcleo cria outra candidata ao traduzir: a prova de
            # identidade forte (exceção de duração) vai junto.
            try:
                resultado._identidade_forte_lrcred = True
            except Exception:
                pass
        if not getattr(resultado, "bilingual", False) and time.monotonic() - inicio >= teto - 0.25:
            self._notificar_etapa(f"letra:timeout:{rotulo}:{teto:g}")
        return resultado

    def _provider_deezer(self, query: Any) -> Any:
        # ``--provedor lrcred`` é só esse provedor: a nativa não
        # entra na cascata nem como reserva por fora da escolha.
        escolhidos = _provedores_escolhidos(getattr(getattr(self, "settings", None), "lyrics_providers", ""))
        if escolhidos and "deezer" not in escolhidos:
            return None
        local = self._captura_local()
        cliente = getattr(local, "cliente_nativo", None)
        faixa_id = getattr(local, "faixa_nativa", "")
        if cliente is None or not faixa_id or not getattr(cliente, "pode_buscar_letra", True):
            return None
        cache = self.__dict__.setdefault("_cache_nativa", {})
        if faixa_id not in cache:
            try:
                # Idioma alvo no GraphQL (lineTranslated) e teto da
                # fonte: nativa não come externos/Google dos 45s.
                # Idioma efetivo já vem de opcoes(): vazio só com
                # automática desligada, e aí tradução não é pedida.
                idioma = str(getattr(getattr(self, "settings", None), "lyrics_translation_lang", "") or "")
                prazo = _prazo_restante_fonte()
                if prazo is None:
                    prazo = float(LYRICS_NETWORK_BUDGET)
                cache[faixa_id] = _chamar_nativa(cliente, faixa_id, idioma=idioma, prazo_s=prazo)
            except Exception:
                cache[faixa_id] = ("", False, False)
        texto, sincronizada, *resto = cache[faixa_id]
        bilingue = bool(resto and resto[0])
        pares = resto[1] if len(resto) > 1 else ()
        # Cascata é só de sincronizada (regra absoluta); plana do
        # Deezer nunca entra, nem na reserva pós-cascata.
        if not texto or not sincronizada or not texto_sincronizado(texto, "lrc"):
            return None
        # Estruturada com pares original/tradução: TTML marca a
        # tradução como tradução, não como verso do original
        # (devin PR #42). Idiomas detectados em separado.
        estruturada = None
        if pares:
            try:
                from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

                original = "\n".join(linha for _ms, linha, _tr in pares if linha)
                traducao = "\n".join(tr for _ms, _linha, tr in pares if tr)
                estruturada = LetraEstruturada(
                    linhas=tuple(
                        LinhaLetra(texto=linha, inicio_ms=ms, traducao=tr or None) for ms, linha, tr in pares
                    ),
                    idioma_original=idioma_real(original),
                    # Sem chute: idioma alvo do Google não rotula
                    # tradução humana da fonte (devin PR #42);
                    # sem detecção forte fica "" e o núcleo não
                    # grava tag de idioma errada.
                    idioma_traducao=idioma_real(traducao) if bilingue else "",
                    tipo_traducao="humana" if bilingue else "",
                )
            except Exception:
                estruturada = None
        # Tradução humana do GraphQL: bilíngue de provedor vence
        # e o Google nem é chamado (só traduz vencedora sem ela).
        return LyricsCandidate(
            texto,
            "Deezer",
            True,
            language=idioma_real(texto),
            bilingual=bilingue,
            translation_kind="humana" if bilingue else "",
            estruturada=estruturada,
        )

    def nativa_em_cache(self, faixa_id: str) -> tuple[str, bool] | None:
        cache = self.__dict__.get("_cache_nativa") or {}
        valor = cache.get(faixa_id)
        if isinstance(valor, tuple) and len(valor) >= 2:
            return valor[0], valor[1]
        return None

    def nativa_detalhada_em_cache(self, faixa_id: str) -> tuple[Any, ...] | None:
        """Cache completo (texto, sincronizada, bilíngue, pares).

        O fallback após prazo vencido precisa dos pares p/ TTML
        marcar tradução como tradução, não verso do original.
        """
        cache = self.__dict__.get("_cache_nativa") or {}
        valor = cache.get(faixa_id)
        return valor if isinstance(valor, tuple) and len(valor) >= 2 else None

    def _captura_local(self) -> Any:
        local = self.__dict__.get("_prefetch_local")
        if local is None:
            local = threading.local()
            self.__dict__["_prefetch_local"] = local
        return local

    def _preservar_traducao_ttml(self, candidate: Any, destino: Any) -> None:
        """Tradução humana sem idioma detectado não some do TTML.

        O renderizador do núcleo só escreve o bloco com idioma;
        sem detecção forte, injeta o bloco sem ``xml:lang`` (sem
        rotular idioma errado nem criar LYRICS-<LANG>), versos
        vinculados por ``for="L<n>"`` (devin PR #42).
        """
        estruturada = getattr(candidate, "estruturada", None)
        if estruturada is None or str(getattr(estruturada, "idioma_traducao", "") or ""):
            return
        linhas = list(getattr(estruturada, "linhas", ()) or ())
        traduzidas = [(i, linha.traducao) for i, linha in enumerate(linhas, 1) if linha.traducao]
        if not traduzidas:
            return
        try:
            file_path, embed, _lrc, _dry, save_ttml, destinos = destino
        except (TypeError, ValueError):
            return
        import html
        import os

        automatica = getattr(estruturada, "tipo_traducao", "") == "automatica"
        bloco = (
            # xml:lang="" cancela herança da raiz sem indicar idioma.
            '<ttm:translation type="subtitle" xml:lang="" '
            f'automaticallyCreated="{"true" if automatica else "false"}">\n'
            + "\n".join(
                f'<text for="L{indice}">{html.escape(str(traducao))}</text>'
                for indice, traducao in traduzidas
            )
            + "\n</ttm:translation>\n"
        )

        def injetar(texto: str) -> str:
            if not texto or "<ttm:translation" in texto or "</metadata>" not in texto:
                return texto
            return texto.replace("</metadata>", bloco + "</metadata>", 1)

        try:
            if save_ttml:
                lado = os.path.splitext(str(file_path))[0] + ".ttml"
                if os.path.isfile(lado):
                    with open(lado, encoding="utf-8", errors="replace") as fh:
                        atual = fh.read()
                    novo = injetar(atual)
                    if novo != atual:
                        with open(lado, "w", encoding="utf-8") as fh:
                            fh.write(novo)
            formato = str(getattr(destinos, "formato", "") or "")
            if embed and formato in ("ttml", "ambos") and os.path.isfile(str(file_path)):
                from deezer_dl.biblioteca.local import _tags
                from deezer_dl.tags.escrita import gravar_valores

                valores = _tags(str(file_path)).get("lyrics_ttml") or []
                if valores and injetar(valores[0]) != valores[0]:
                    gravar_valores(str(file_path), {"LYRICS_TTML": [injetar(valores[0])]})
        except Exception:
            pass  # preservação é extra: entrega principal já gravou

    def _entregar_letra(self, candidate: Any, result: Any, _tw: Any, _ident: Any, track: Any, limitadas: Any, destino: Any) -> Any:  # fmt: skip
        if not _candidata_sincronizada_valida(candidate):
            # Regra absoluta também na entrega direta/pré-busca:
            # plain/TTML sem tempos não grava em nenhuma saída, nem
            # vira sucesso/captura de entrega por rótulo do núcleo.
            if isinstance(result, dict):
                result.update(
                    success=False,
                    source=getattr(candidate, "source", None),
                    synchronized=False,
                    descartada_sem_sincronia=True,
                    error="provedor só entregou letra sem sincronia",
                )
            captura = getattr(self._captura_local(), "atual", None)
            if captura is not None:
                captura.update(
                    tipo="sem_letra",
                    result=result,
                    ident=_ident,
                    track=track,
                    last_error="provedor só entregou letra sem sincronia",
                    limitadas=list(limitadas or []),
                )
            return result
        candidate = _candidata_para_entrega(
            candidate,
            manter_word_sync=bool(getattr(getattr(self, "settings", None), "lyrics_word_sync", False)),
        )
        if isinstance(result, dict) and getattr(candidate, "_identidade_forte_lrcred", False):
            result["identidade_forte_lrcred"] = True
        captura = getattr(self._captura_local(), "atual", None)
        if captura is not None:
            captura.update(
                tipo="entrega",
                candidate=candidate,
                result=result,
                ident=_ident,
                track=track,
                limitadas=list(limitadas or []),
                destino=destino,
            )
            return result
        entregue = super()._entregar_letra(candidate, result, _tw, _ident, track, limitadas, destino)
        self._preservar_traducao_ttml(candidate, destino)
        return entregue

    def _avisar_sem_letra(self, result: Any, _tw: Any, _ident: Any, last_error: Any, limitadas: Any) -> Any:  # fmt: skip
        captura = getattr(self._captura_local(), "atual", None)
        if captura is not None:
            captura.update(
                tipo="sem_letra",
                result=result,
                ident=_ident,
                last_error=last_error,
                limitadas=list(limitadas or []),
            )
            if last_error is not None:
                result["error"] = str(last_error)
            return None
        return super()._avisar_sem_letra(result, _tw, _ident, last_error, limitadas)

    def buscar_prefetch(self, **kwargs: Any) -> dict[str, Any] | None:
        """Busca sem gravar/imprimir; devolve a captura ou ``None``."""
        if not (
            hasattr(LyricsEngine, "_entregar_letra") and hasattr(LyricsEngine, "_avisar_sem_letra")
        ):  # pragma: no cover - núcleo incompatível
            return None
        captura: dict[str, Any] = {}
        local = self._captura_local()
        anterior = getattr(local, "atual", None)
        local.atual = captura
        try:
            kwargs["quiet"] = True
            kwargs["buffer_output"] = True
            retorno = self.fetch_and_inject(**kwargs)
        finally:
            local.atual = anterior
        if not captura and isinstance(retorno, dict) and retorno:
            # Núcleo novo devolve timeout/reserva por retorno direto
            # sem passar pelos ganchos: preservar, não rebuscar.
            captura = {"tipo": "sem_letra", "result": retorno}
        return captura or None

    def entregar_prefetch(
        self,
        captura: dict[str, Any],
        *,
        file_path: str,
        formato: str | None = None,
        local: str | None = None,
    ) -> dict[str, Any]:
        """Entrega a captura no arquivo final, sem repetir a rede.

        ``formato``/``local`` restringem a entrega à combinação alvo
        (matriz parcial: só o .lrc faltante, sem tocar a embutida
        manual); sem eles vale o destino da pré-busca. O resultado é
        cópia: entregar a mesma captura em duas saídas não mistura os
        campos de uma na outra. Nada imprime aqui: quem mostra
        provedor/sincronia é a etapa do chamador, uma vez só.
        """
        resultado = dict(captura.get("result") or {"success": False, "source": None})
        if captura.get("tipo") != "entrega":
            if captura.get("last_error") is not None:
                resultado.setdefault("error", str(captura["last_error"]))
            return resultado
        if not _candidata_sincronizada_valida(captura.get("candidate")):
            resultado.update(
                success=False,
                source=getattr(captura.get("candidate"), "source", None),
                synchronized=False,
                descartada_sem_sincronia=True,
                error="provedor só entregou letra sem sincronia",
            )
            return resultado
        captura = {
            **captura,
            "candidate": _candidata_para_entrega(
                captura["candidate"],
                manter_word_sync=bool(getattr(getattr(self, "settings", None), "lyrics_word_sync", False)),
            ),
        }
        if getattr(captura["candidate"], "_identidade_forte_lrcred", False):
            resultado["identidade_forte_lrcred"] = True
        _fp, embed, save_lrc, _dry, save_ttml, destinos = captura["destino"]
        if formato is not None or local is not None:
            try:
                from ultra_core.letras.provedores import destinos_letra

                destinos = destinos_letra(formato, local)
                embed = local in ("embutida", "ambos")
                save_lrc = formato in ("lrc", "ambos") and local in ("arquivo", "ambos")
                save_ttml = formato in ("ttml", "ambos") and local in ("arquivo", "ambos")
            except Exception:
                pass  # núcleo sem destinos_letra: destino da captura
        entregue = super()._entregar_letra(
            captura["candidate"],
            resultado,
            lambda *_a: None,
            captura.get("ident", ""),
            captura.get("track", ""),
            list(captura.get("limitadas") or []),
            (file_path, embed, save_lrc, False, save_ttml, destinos),
        )
        self._preservar_traducao_ttml(
            captura["candidate"], (file_path, embed, save_lrc, False, save_ttml, destinos)
        )
        return entregue if isinstance(entregue, dict) else resultado


def criar_motor(settings: Settings, cliente: Any = None) -> tuple[Any, Any]:
    """Um motor (e sessão) p/ o lote inteiro: cache/token reaproveitados."""
    import httpx

    sessao = httpx.Client(
        follow_redirects=True,
        trust_env=False,
        proxy=settings.proxy or None,
        timeout=15,
    )
    _kwargs_motor: dict[str, Any] = {}
    import inspect as _inspect

    if "diario_erros" in _inspect.signature(MotorLetras.__init__).parameters:
        from deezer_dl.nucleo.diario import diario as _diario

        _kwargs_motor["diario_erros"] = _diario()
    motor = MotorLetras(settings=opcoes(settings), session=sessao, **_kwargs_motor)
    motor.cliente_nativo_padrao = cliente
    return motor, sessao


def fechar_motor(motor: Any, sessao: Any = None) -> None:
    for alvo in (motor, sessao):
        try:
            if alvo is not None:
                alvo.close()
        except Exception:
            pass


def _kwargs_prazo(motor: Any, teto: float) -> dict[str, Any]:
    """``total_budget`` só se o núcleo instalado aceita.

    Com o ultra-core do PyPI (0.10.6) o argumento novo é omitido e
    vale o teto externo; com o núcleo novo o prazo é um só p/
    provedores + tradução automática e a reserva sincronizada é
    entregue no vencimento. O provedor corrente quem nomeia é o
    ``MotorLetras._consultar_fonte`` (vale nos dois núcleos, sem
    duplicar com o ``on_provider`` do núcleo novo).
    """
    import inspect

    try:
        parametros = inspect.signature(motor.fetch_and_inject).parameters
    except (TypeError, ValueError):
        return {}
    if "total_budget" in parametros:
        return {"total_budget": max(0.0, teto)}
    return {}


async def prebuscar_letra_async(
    settings: Settings,
    faixa: Faixa,
    *,
    engine: Any,
    etapa: Callable[[str], None] | None = None,
    tempo_maximo: float | None = None,
    abandonar: Any = None,
    cliente: Any = None,
    terminou: Any = None,
) -> dict[str, Any] | None:
    """Pré-busca da cascata junto do download; captura p/ entregar depois.

    ``None`` = pré-busca indisponível (motor sem captura, letras
    desligadas ou erro): quem chama busca no caminho normal.
    ``{"tipo": "expirada"}`` = prazo da cascata já gasto na
    pré-busca: a entrega NÃO reabre a cascata (só a reserva
    nativa), senão o teto honesto da faixa dobrava. ``abandonar``
    (áudio falhou/cancelou) solta a espera na hora.

    Orquestrada no laço de eventos, como nos irmãos: só a consulta
    bloqueante ocupa um fio do pool limitado ``letras``. O teto conta
    a partir do início da consulta (fila não gasta prazo); vencido,
    abandonado ou cancelado, o pool repõe a capacidade.
    """
    if abandonar is not None and abandonar.is_set():
        if terminou is not None:
            terminou.set()
        return {"tipo": "abandonada"}  # nem cria a thread da consulta
    if not settings.lyrics or engine is None or not hasattr(engine, "buscar_prefetch"):
        if terminou is not None:
            terminou.set()
        return None
    teto = TEMPO_MAXIMO_LETRA_S if tempo_maximo is None else max(0.0, tempo_maximo)
    if teto <= 0:
        if terminou is not None:
            terminou.set()  # quem espera a consulta não fica sem teto
        return None
    extras_prazo = _kwargs_prazo(engine, teto)

    espera_ref: list[Any] = [None]
    iniciou = threading.Event()

    def _buscar() -> Any:
        iniciou.set()
        try:
            if hasattr(engine, "definir_nativa"):
                engine.definir_nativa(cliente or getattr(engine, "cliente_nativo_padrao", None), faixa.id)
            if hasattr(engine, "definir_etapa"):
                engine.definir_etapa(_etapa_motor(etapa, faixa, espera_ref))
            duracao = faixa.duracao_segundos or None
            return engine.buscar_prefetch(
                file_path=f"prefetch-{faixa.id or 'faixa'}.flac",
                artist=faixa.artista,
                track=faixa.titulo,
                album=faixa.album,
                lyrics_format=settings.lyrics_format,
                lyrics_location=settings.lyrics_location,
                track_number=faixa.numero,
                isrc=faixa.isrc or None,
                upc=faixa.upc or None,
                duration=int(duracao) if duracao else None,
                track_id=faixa.id or None,
                network_budget=min(LYRICS_NETWORK_BUDGET, teto),
                **extras_prazo,
            )
        except Exception:
            return None
        finally:
            # Fio do pool é reaproveitado: etapa desta faixa não fica nele.
            if hasattr(engine, "definir_etapa"):
                engine.definir_etapa(None)
            if terminou is not None:
                terminou.set()

    # Com total_budget o núcleo encerra a rede no teto e pode
    # entregar a reserva logo depois: folga curta de entrega
    # (sem renovar prazo de rede) p/ não descartar a reserva.
    folga = 2.0 if "total_budget" in extras_prazo else 0.0
    with _contexto_letra(faixa) as espera:
        espera_ref[0] = espera
        futuro = submeter("letras", _buscar)
        consulta = asyncio.wrap_future(futuro)
        prazo: float | None = None
        try:
            while not consulta.done():
                if abandonar is not None and abandonar.is_set():
                    break  # resultado não será usado: não segura a saída
                if prazo is None and iniciou.is_set():
                    prazo = time.monotonic() + teto + folga
                fatia = 0.05 if prazo is None else min(0.5, prazo - time.monotonic())
                if fatia <= 0:
                    break
                await asyncio.wait({consulta}, timeout=fatia)
                try:
                    vigia_padrao().tick()
                except Exception:
                    pass  # aviso de demora nunca derruba a letra
            concluida = consulta.done() and not consulta.cancelled()
        finally:
            if not futuro.done():
                abandonar_no_pool("letras", futuro)
                consulta.cancel()
                # Cancelada ainda na fila: ``_buscar`` nunca roda.
                if futuro.cancelled() and terminou is not None:
                    terminou.set()
    if etapa is not None:
        # Pré-busca parou de esperar: provedor não fica fantasma na
        # barra/linha até a entrega (timeout nomeado continua).
        try:
            etapa("letra:fim-busca")
        except Exception:
            pass
    if abandonar is not None and abandonar.is_set():
        return {"tipo": "abandonada"}
    if not concluida:
        return {"tipo": "expirada", "gasto_s": teto}
    captura = consulta.result()
    return captura if isinstance(captura, dict) and captura else None


def _saida_presente_sem_sincronia(settings: Settings, caminho: str) -> bool:
    """Alguma saída pedida presente no arquivo está sem sincronia?

    Prova no conteúdo (timestamp LRC / ``begin=`` TTML), não no
    rótulo do provedor: TTML sem tempos ou LRC plano gravado na
    cópia temporária não publica sob exigência de sincronizada,
    mesmo se o motor disser ``synchronized``. Saída ausente não
    conta aqui (faltante é outro estado, não letra sem sincronia).
    """
    return any(saida["existe"] and not saida["sincronizada"] for saida in saidas_letra(settings, caminho))


def _chave_provedor_rotulo(rotulo: Any) -> str:
    """Rótulo de exibição -> chave canônica (``BetterLyrics (QQ)``)."""
    base = str(rotulo or "").split(" (")[0].strip()
    if base == "Deezer":
        return "deezer"
    try:
        from ultra_core.letras.provedores import PROVEDORES_ROTULOS

        return next((n for n, r in PROVEDORES_ROTULOS.items() if r == base), base.lower())
    except Exception:
        return base.lower()


def _limpar_letras_embutidas_temporarias(caminho: str, *, limpar_lrc: bool, limpar_ttml: bool) -> None:
    """Remove letras só da cópia isolada antes do ranking próprio do Deezer.

    ultra-core 0.10.8 protege letras existentes por origem, mas ainda não
    conhece o rank da fonte Deezer. ``completar_letra`` mantém essa política
    local e decide depois se publica a cópia; aqui removemos os campos de
    letra apenas do temporário para o núcleo avaliar candidatos, sem tocar no
    arquivo real nem em COMMENT/notas do usuário.
    """
    if not limpar_lrc and not limpar_ttml:
        return
    extensao = os.path.splitext(caminho)[1].lower()
    if extensao not in {".mp3", ".flac", ".m4a", ".mp4"}:
        return
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=False)
        tags = getattr(audio, "tags", None) if audio is not None else None
        if tags is None:
            return

        campos_lrc = {
            "LYRICS_SOURCE",
            "LYRICS_BILINGUAL",
            "LYRICS_LANG",
            "LYRICS_TRANSLATION_KIND_LRC",
        }
        campos_ttml = {"LYRICS_TTML", "LYRICS_TRANSLATION_KIND_TTML"}
        alterado = False
        if extensao == ".mp3":
            if limpar_lrc:
                for quadro in list(tags.getall("USLT")):
                    desc_quadro = str(getattr(quadro, "desc", "") or "").upper()
                    if desc_quadro != "UNSYNCEDLYRICS" and not desc_quadro.startswith("LYRICS-"):
                        tags.delall(quadro.HashKey)
                        alterado = True
            for quadro in list(tags.getall("TXXX")):
                campo = str(getattr(quadro, "desc", "")).upper()
                if (limpar_lrc and campo in campos_lrc) or (limpar_ttml and campo in campos_ttml):
                    tags.delall(quadro.HashKey)
                    alterado = True
        elif extensao in {".m4a", ".mp4"}:
            for chave in list(tags.keys()):
                nome = str(chave)
                campo = nome.rsplit(":", 1)[-1].upper() if nome.startswith("----:") else ""
                if (limpar_lrc and nome == "\xa9lyr") or (
                    nome.startswith("----:")
                    and ((limpar_lrc and campo in campos_lrc) or (limpar_ttml and campo in campos_ttml))
                ):
                    tags.pop(chave, None)
                    alterado = True
        else:
            for chave in list(tags.keys()):
                campo = str(chave).upper()
                if (
                    (limpar_lrc and campo == "LYRICS")
                    or (limpar_lrc and campo in campos_lrc)
                    or (limpar_ttml and campo in campos_ttml)
                ):
                    del tags[chave]
                    alterado = True
        if alterado:
            audio.save()
    except Exception as exc:
        raise RuntimeError("não foi possível preparar a cópia temporária de letras") from exc


def _restaurar_letras_embutidas_temporarias(
    original: str, temporario: str, *, restaurar_lrc: bool, restaurar_ttml: bool
) -> None:
    """Recoloca destinos antigos que o candidato novo não preencheu."""
    if not restaurar_lrc and not restaurar_ttml:
        return
    from deezer_dl.biblioteca.local import _tags, letra_embutida
    from deezer_dl.tags.escrita import gravar_valores

    tags = _tags(original)
    valores: dict[str, list[str]] = {}
    if restaurar_lrc:
        texto = letra_embutida(original)
        if texto.strip():
            valores["LYRICS"] = [texto]
            for chave in (
                "LYRICS_SOURCE",
                "LYRICS_BILINGUAL",
                "LYRICS_LANG",
                "LYRICS_TRANSLATION_KIND_LRC",
            ):
                encontrados = tags.get(chave.lower()) or []
                if encontrados:
                    valores[chave] = list(encontrados)
            comentarios = tags.get("comment") or []
            if comentarios:
                valores["COMMENT"] = list(comentarios)
    if restaurar_ttml:
        ttml = tags.get("lyrics_ttml") or []
        if ttml:
            valores["LYRICS_TTML"] = list(ttml)
        tipo_ttml = tags.get("lyrics_translation_kind_ttml") or []
        if tipo_ttml:
            valores["LYRICS_TRANSLATION_KIND_TTML"] = list(tipo_ttml)
    if valores:
        gravar_valores(temporario, valores)


def _buscar_e_gravar_uma_vez(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    engine: Any = None,
    etapa: Callable[[str], None] | None = None,
    tempo_maximo: float | None = None,
    exigir_sincronizada: bool = False,
    prefetch: dict[str, Any] | None = None,
    cancelar: Any = None,
    cliente: Any = None,
    origem_registrada: str | None = None,
    provedores_escolhidos_usuario: tuple[str, ...] | None = None,
    nivel_maximo_exclusivo: int | None = None,
    limpar_existente: bool = False,
) -> dict[str, Any]:
    """Busca e grava a letra da faixa; devolve o resultado do motor.

    ``etapa`` recebe o provedor vencedor com a sincronia real
    (``letra: LRCLIB|sincronizada``, ``|sem-sync``, ``|traducao``
    quando bilíngue) p/ a tela do Atalho mostrar provedor +
    sincronia numa tela só; sem letra, devolve ``success=False``.
    Orçamento por fonte (``network_budget``, igual qobuz) e teto
    total por faixa: vencido, fecha a sessão (cancela requisições
    em voo), ignora resultado tardio e devolve falha p/ o fallback
    nativo entrar sem travar o download. O motor grava numa cópia
    temporária isolada: só publica no caminho real se chegar no
    prazo, então letra tardia nunca sobrescreve o fallback.
    Resultado sem sincronia é sempre descartado sem publicar --
    sincronizada nunca regride p/ sem sincronia e sem-sincronia de
    provedor não troca por outra sem-sincronia. Nenhum caminho
    (direto/fila/retry/delegado/Atalho/retroativo/force) grava sem
    sincronia, mesmo com ``only_synced_lyrics=false`` legado/mutado.
    A prova é no conteúdo da cópia temporária (TTML sem ``begin=``
    não publica), não só no rótulo.
    """
    if not settings.lyrics:
        return {"success": False, "source": None, "error": "letras desligadas"}
    exigir_sincronizada = True  # regra absoluta; parâmetro legado não reabre plain
    fechar = engine is None
    campos_antes: dict[str, list[str]] = {}
    motor: Any = engine
    sessao: Any = None
    try:
        if engine is None:
            motor, sessao = criar_motor(settings, cliente)
        # Isolamento: motor busca E grava numa cópia temporária;
        # publicar é decisão do chamador, só dentro do prazo.
        pasta_tmp = tempfile.mkdtemp(prefix="dzdl-letra-")
        caminho_tmp = os.path.join(pasta_tmp, os.path.basename(caminho) or "faixa")
        existia = os.path.isfile(caminho)
        if existia:
            shutil.copy2(caminho, caminho_tmp)
        else:
            open(caminho_tmp, "wb").close()
        caixa: dict[str, Any] = {}
        duracao = _duracao_faixa(faixa, caminho)

        def _textos_entregues(alvo: str) -> dict[str, str]:
            textos: dict[str, str] = {}
            for extensao in (".lrc", ".ttml"):
                lado = os.path.splitext(alvo)[0] + extensao
                if os.path.isfile(lado):
                    with open(lado, encoding="utf-8", errors="replace") as fh:
                        textos[extensao] = fh.read()
            try:
                from deezer_dl.biblioteca.local import _tags, letra_embutida

                textos["lyrics"] = letra_embutida(alvo)
                valores = _tags(alvo).get("lyrics_ttml") or []
                textos["lyrics_ttml"] = valores[0] if valores else ""
            except Exception:
                pass
            return textos

        textos_antes = _textos_entregues(caminho_tmp)
        # Origem/tipo das tags originais por destino, capturados
        # ANTES de limpar a cópia: a cópia limpa chega ao núcleo sem
        # letra nem LYRICS_SOURCE/LYRICS_BILINGUAL, e a comparação
        # local de não-rebaixamento usa esta captura quando o
        # COMMENT não identifica a tradução (devin PR #71).
        origem_tags_original = origem_letra_registrada(caminho) if existia else ""
        # Campo de tradução anterior: alternativa/outro idioma que
        # o motor sobrescrever na cópia volta na reconciliação do
        # layout (só a duplicata exata da nova tradução sai).
        campos_antes = {}
        if existia:
            try:
                from deezer_dl.biblioteca.local import _tags as _tags_antes

                campos_antes = _campos_traducao(_tags_antes(caminho))
            except Exception:
                campos_antes = {}
        limpar_lrc = bool(
            limpar_existente
            and settings.lyrics_format in ("lrc", "ambos")
            and settings.lyrics_location in ("embutida", "ambos")
        )
        limpar_ttml = bool(
            limpar_existente
            and settings.lyrics_format in ("ttml", "ambos")
            and settings.lyrics_location in ("embutida", "ambos")
        )
        if limpar_existente:
            _limpar_letras_embutidas_temporarias(caminho_tmp, limpar_lrc=limpar_lrc, limpar_ttml=limpar_ttml)

        teto = TEMPO_MAXIMO_LETRA_S if tempo_maximo is None else max(0.0, tempo_maximo)
        espera_ref: list[Any] = [None]

        def _buscar() -> None:
            try:
                if hasattr(motor, "definir_nativa"):
                    motor.definir_nativa(cliente or getattr(motor, "cliente_nativo_padrao", None), faixa.id)
                if hasattr(motor, "definir_etapa"):
                    motor.definir_etapa(_etapa_motor(etapa, faixa, espera_ref))
                if prefetch is not None and hasattr(motor, "entregar_prefetch"):
                    # Entrega da pré-busca (rede já feita junto do
                    # áudio): grava na cópia temporária p/ as mesmas
                    # validações de sincronia/duração de sempre.
                    caixa["resultado"] = motor.entregar_prefetch(
                        prefetch,
                        file_path=caminho_tmp,
                        formato=settings.lyrics_format,
                        local=settings.lyrics_location,
                    )
                    return
                caixa["resultado"] = motor.fetch_and_inject(
                    caminho_tmp,
                    faixa.artista,
                    faixa.titulo,
                    faixa.album,
                    lyrics_format=settings.lyrics_format,
                    lyrics_location=settings.lyrics_location,
                    track_number=faixa.numero,
                    isrc=faixa.isrc or None,
                    upc=faixa.upc or None,
                    duration=int(duracao) if duracao else None,
                    track_id=faixa.id or None,
                    # Orçamento por fonte nunca maior que o teto
                    # restante da faixa (núcleo antigo sem
                    # total_budget não soma 15s por provedor).
                    network_budget=min(LYRICS_NETWORK_BUDGET, teto) if teto else LYRICS_NETWORK_BUDGET,
                    quiet=True,
                    buffer_output=True,
                    **_kwargs_prazo(motor, teto),
                )
            except Exception as exc:  # letra é extra: nunca derruba o lote
                caixa["erro"] = exc

        fio = threading.Thread(target=_buscar, name="dzdl-letra", daemon=True)
        with _contexto_letra(faixa) as espera:
            espera_ref[0] = espera
            fio.start()
            # Com total_budget o núcleo devolve no prazo (reserva
            # entregue) e a gravação local fica fora do corte: a
            # espera externa ganha folga curta p/ essa entrega, sem
            # descartar a reserva por um fio ainda gravando.
            folga = 10.0 if "total_budget" in _kwargs_prazo(motor, teto) else 0.0
            _aguardar_fio(fio, teto + folga)
        if etapa is not None and not fio.is_alive():
            try:
                etapa("letra:fim-busca")
            except Exception:
                pass
        if fio.is_alive():
            # Cancela o que está em voo; o fio daemon só escreve na
            # cópia temporária, nunca no caminho real nem no fallback.
            # Motor compartilhado do lote NUNCA fecha aqui: fechar
            # derrubaria a busca das outras faixas em paralelo.
            if fechar:
                fechar_motor(motor, sessao)

            def _remover_tmp() -> None:
                apagar_arvore(pasta_tmp, ignorar_erros=True)

            # Mesmo se o processo sair com o fio tardio vivo
            # (watch --uma-vez), a cópia não fica no disco.
            atexit.register(_remover_tmp)

            def _limpar_tardio() -> None:
                fio.join()
                _remover_tmp()
                atexit.unregister(_remover_tmp)

            threading.Thread(target=_limpar_tardio, name="dzdl-letra-limpeza", daemon=True).start()
            return {
                "success": False,
                "source": None,
                "error": f"letra: tempo esgotado ({int(teto)}s)",
            }
        try:
            if "erro" in caixa:
                raise caixa["erro"]
            resultado = caixa.get("resultado")
            sucesso = resultado.get("success") if isinstance(resultado, dict) else bool(resultado)
            formatos_restaurados: set[str] = set()
            if limpar_existente and sucesso:
                textos_atuais = _textos_entregues(caminho_tmp)
                restaurar_lrc = limpar_lrc and not textos_atuais.get("lyrics", "").strip()
                restaurar_ttml = limpar_ttml and not textos_atuais.get("lyrics_ttml", "").strip()
                if restaurar_lrc:
                    formatos_restaurados.add("lrc")
                if restaurar_ttml:
                    formatos_restaurados.add("ttml")
                _restaurar_letras_embutidas_temporarias(
                    caminho,
                    caminho_tmp,
                    restaurar_lrc=restaurar_lrc,
                    restaurar_ttml=restaurar_ttml,
                )
            if sucesso and isinstance(resultado, dict) and settings.lyrics_location in ("embutida", "ambos"):
                textos_atuais = _textos_entregues(caminho_tmp)
                formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
                valores_tipo: dict[str, list[str]] = {}
                for formato in formatos:
                    chave_texto = "lyrics" if formato == "lrc" else "lyrics_ttml"
                    if not textos_atuais.get(chave_texto, "").strip():
                        continue
                    if formato in formatos_restaurados:
                        # Formato restaurado da cópia não é entrega
                        # nova: o tipo dele continua o antigo (já
                        # recolocado pela restauração).
                        continue
                    if (
                        limpar_existente
                        and textos_atuais[chave_texto] == textos_antes.get(chave_texto, "")
                        and not resultado.get(f"embedded_{formato}")
                    ):
                        # Texto igual sem prova de regravação do motor
                        # (``embedded_lrc/ttml``) é preservação, não
                        # entrega: não relabelar. Regravação idêntica
                        # provada grava o tipo de novo -- a limpeza da
                        # cópia o removeu (devin PR #71).
                        continue
                    campo_tipo = f"LYRICS_TRANSLATION_KIND_{formato.upper()}"
                    if resultado.get("bilingual"):
                        tipo = str(resultado.get("translation_kind") or "humana").strip().lower()
                        valores_tipo[campo_tipo] = [tipo]
                    else:
                        # Marcador monolíngue explícito por formato:
                        # sem ele, o bilinguismo global do outro
                        # formato elevaria este a tradução humana na
                        # releitura pelas tags (devin PR #71).
                        valores_tipo[campo_tipo] = ["nenhuma"]
                if valores_tipo:
                    from deezer_dl.tags.escrita import gravar_valores

                    gravar_valores(caminho_tmp, valores_tipo)
            if (
                sucesso
                and exigir_sincronizada
                and (
                    not (isinstance(resultado, dict) and resultado.get("synchronized"))
                    or _saida_presente_sem_sincronia(settings, caminho_tmp)
                )
            ):
                fonte = resultado.get("source") if isinstance(resultado, dict) else None
                return {
                    "success": False,
                    "source": fonte,
                    "synchronized": False,
                    "descartada_sem_sincronia": True,
                    "error": "provedor só entregou letra sem sincronia",
                }
            if sucesso and duracao:
                # Candidata com duração divergente (último verso
                # além do fim da faixa) não vence como certa nem
                # publica: prova no conteúdo da cópia temporária,
                # mesma folga do núcleo, p/ LRC e TTML.
                # Só saída nova/alterada pelo motor conta: TTML
                # embutido entra, LRC antigo herdado na cópia não
                # reprova a candidata nem a valida por engano.
                flags = {
                    "lyrics": "embedded_lrc",
                    "lyrics_ttml": "embedded_ttml",
                    ".lrc": "saved_external",
                    ".ttml": "saved_ttml",
                }
                mudados = [
                    texto
                    for chave, texto in _textos_entregues(caminho_tmp).items()
                    if texto.strip()
                    and (
                        texto != textos_antes.get(chave, "")
                        or (isinstance(resultado, dict) and resultado.get(flags.get(chave, "")))
                    )
                ]
                identidade_forte = bool(
                    isinstance(resultado, dict)
                    and resultado.get("identidade_forte_lrcred")
                    and "lrcred" in str(resultado.get("source") or "").casefold()
                )
                if (
                    mudados
                    and not identidade_forte
                    and any(not _letra_cabe_na_duracao(texto, duracao) for texto in mudados)
                ):
                    fonte = resultado.get("source") if isinstance(resultado, dict) else None
                    return {
                        "success": False,
                        "source": fonte,
                        "synchronized": False,
                        "descartada_duracao_divergente": True,
                        "error": "letra com duração divergente da faixa descartada",
                    }
            if sucesso and isinstance(resultado, dict) and resultado.get("synchronized"):
                # Nunca rebaixar: existente sincronizada de nível
                # melhor (ex.: Deezer tradução humana) fica intacta
                # se a cascata só achou externa traduzida, automática
                # ou sem tradução -- nem com --force. Igual ou
                # melhor sobrescreve (refresh/upgrade do force).
                # Escolha explícita sem o Deezer (``--provedor
                # lrcred``) pode sobrescrever uma origem conhecida de
                # nível melhor; origem desconhecida continua protegida.
                # Barreira só de saída que existe sincronizada:
                # origem registrada de .lrc apagado não bloqueia
                # recriar o arquivo com candidata de nível menor.
                saidas_sincronizadas = [
                    s for s in saidas_letra(settings, caminho) if s["existe"] and s["sincronizada"]
                ]
                presente = bool(saidas_sincronizadas)
                # Origem ORIGINAL da matriz (snapshot de quem chama):
                # gravar uma combinação troca o COMMENT e a próxima
                # não pode perder a barreira da saída ainda presente
                # (devin PR #45, LRC+TTML embutidos). A captura das
                # tags originais (antes da limpeza da cópia) entra
                # junto: COMMENT sem a origem/tradução não apaga a
                # barreira da tradução humana só nas tags -- vale o
                # melhor nível provado p/ esta combinação, com a
                # prioridade Deezer e a exceção de provedor explícito
                # abaixo intactas (devin PR #71).
                niveis_existentes: list[tuple[int, str, bool]] = []
                for saida_existente in saidas_sincronizadas:
                    niveis_destino = [
                        nivel
                        for origem in (origem_registrada or "", origem_tags_original)
                        if (
                            nivel := nivel_origem_registrada(
                                origem,
                                saida_existente["formato"],
                                saida_existente["local"],
                                idioma_alvo(settings),
                            )
                        )
                        is not None
                    ]
                    if not niveis_destino:
                        return {
                            "success": False,
                            "source": origem_tags_original or origem_registrada or None,
                            "synchronized": True,
                            "preservada_sem_rebaixar": True,
                            "origem_desconhecida": True,
                            "error": "letra sincronizada mantida (origem/qualidade desconhecida)",
                        }
                    niveis_existentes.extend(niveis_destino)
                existente = (
                    min(niveis_existentes, key=lambda nivel: nivel[0])
                    if presente and niveis_existentes
                    else None
                )
                idioma_novo = idioma_traducao_declarado(resultado.get("language"))
                if (
                    not idioma_novo
                    and resultado.get("bilingual")
                    and "deezer" in str(resultado.get("source") or "").lower()
                ):
                    # Nativa bilíngue é a do alvo (pedida nele e
                    # fora do alvo removida), mesmo sem par no
                    # idioma declarado do resultado.
                    idioma_novo = idioma_alvo(settings)
                novo = nivel_letra(
                    resultado.get("source"),
                    resultado.get("bilingual"),
                    resultado.get("translation_kind") or "",
                    idioma_novo,
                    idioma_alvo(settings),
                )
                if novo is None:
                    return {
                        "success": False,
                        "source": resultado.get("source"),
                        "synchronized": True,
                        "preservada_sem_rebaixar": True,
                        "origem_desconhecida": True,
                        "error": "candidata mantida fora (origem/qualidade desconhecida)",
                    }
                if nivel_maximo_exclusivo is not None and (
                    not resultado.get("bilingual") or novo >= nivel_maximo_exclusivo
                ):
                    # Upgrade monolíngue -> bilíngue sem --force:
                    # candidata sem tradução (mesmo de provedor de
                    # nível "melhor") não troca a existente; só
                    # bilíngue estritamente melhor publica.
                    return {
                        "success": False,
                        "source": existente[1] if existente is not None else resultado.get("source"),
                        "synchronized": True,
                        "bilingual": existente[2] if existente is not None else False,
                        "preservada_sem_rebaixar": True,
                        "error": "letra existente preservada (sem bilíngue melhor)",
                    }
                # Seleção ORIGINAL do usuário: a retentativa sem a
                # fonte divergente troca settings.lyrics_providers
                # por filtro interno, que não é ``--provedor``.
                escolhidos = (
                    provedores_escolhidos_usuario
                    if provedores_escolhidos_usuario is not None
                    else _provedores_escolhidos(settings.lyrics_providers)
                )
                fonte_escolhida = bool(
                    escolhidos
                    and "deezer" not in escolhidos
                    and _chave_provedor_rotulo(resultado.get("source")) in escolhidos
                )
                if existente is not None and existente[0] < novo and not fonte_escolhida:
                    return {
                        "success": False,
                        "source": existente[1],
                        "synchronized": True,
                        "bilingual": existente[2],
                        "preservada_sem_rebaixar": True,
                        "error": "letra existente melhor preservada (provedor sem válida melhor)",
                    }
            if sucesso and cancelar is not None and cancelar.is_set():
                return {"success": False, "source": None, "error": "cancelado"}
            if sucesso:
                # Publica só o que o motor gravou na cópia: sidecars
                # e o áudio com a letra embutida.
                for extensao in (".lrc", ".ttml"):
                    origem = os.path.splitext(caminho_tmp)[0] + extensao
                    if os.path.isfile(origem):
                        shutil.copy2(origem, os.path.splitext(caminho)[0] + extensao)
                # Só arquivo: áudio não é tocado (nem link vira cópia).
                if existia and os.path.isfile(caminho_tmp) and settings.lyrics_location != "arquivo":
                    # Publica no alvo real (link preservado) via
                    # staging na mesma pasta/volume do destino:
                    # os.replace direto falharia com EXDEV entre
                    # temporário e biblioteca em outro volume.
                    alvo = os.path.realpath(caminho)
                    fd, staging = tempfile.mkstemp(prefix=".dzdl-letra-", dir=os.path.dirname(alvo) or ".")
                    os.close(fd)
                    try:
                        shutil.copy2(caminho_tmp, staging)
                        os.replace(staging, alvo)
                    finally:
                        if os.path.exists(staging):
                            os.remove(staging)
        finally:
            apagar_arvore(pasta_tmp, ignorar_erros=True)
    except Exception as exc:  # letra é extra: nunca derruba o lote
        return {"success": False, "source": None, "error": str(exc)}
    finally:
        if fechar and motor is not None:
            try:
                motor.close()
            except Exception:
                pass
    if not isinstance(resultado, dict):
        resultado = {"success": bool(resultado), "source": None}
    if resultado.get("success") and not settings.lyrics_word_sync:
        # Candidata com sincronia por palavra/letra: Neutron só
        # LRC linha por linha -- marcas saem da saída LRC entregue
        # (embutida/sidecar da matriz), tempos de linha ficam.
        # Word-sync só com escolha explícita (lyrics_word_sync).
        try:
            _remover_sincronia_palavra_entregue(settings, caminho)
        except Exception:
            pass
    if resultado.get("success") and _lrc_embutida_na_matriz(settings):
        # Entrega nova nasce no layout: juntas intercalada sem
        # campo duplicado; separadas principal só original +
        # LYRICS-<LANG> só tradução. Alternativa anterior fica.
        try:
            idioma_hint = idioma_traducao_declarado(resultado.get("language"))
            if aplicar_layout_traducao(
                settings,
                caminho,
                entrega_nova=True,
                campos_antes=campos_antes,
                idioma_traducao_hint=idioma_hint,
            ):
                resultado["bilingual"] = True
            resultado["lyrics_translation_layout"] = layout_traducao(settings)
        except Exception:
            pass
    if resultado.get("success"):
        # Idioma do rótulo é o da letra entregue, não o metadado
        # chutado do provedor: PT rotulado EN vira PT e unknown
        # nunca vira EN (some). Bilíngue EN+PT declarado fica.
        try:
            from deezer_dl.biblioteca.local import letra_embutida

            # Só a saída pedida (formato x local) nomeia o idioma e
            # é corrigida: completar só o sidecar não rotula pela
            # embutida antiga nem regrava campo fora da seleção.
            formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
            texto_entregue = ""
            if settings.lyrics_location in ("embutida", "ambos"):
                if "lrc" in formatos:
                    texto_entregue = letra_embutida(caminho)
                if not texto_entregue.strip() and "ttml" in formatos:
                    from deezer_dl.biblioteca.local import _tags

                    valores_ttml = _tags(caminho).get("lyrics_ttml") or []
                    texto_entregue = valores_ttml[0] if valores_ttml else ""
            if not texto_entregue.strip() and settings.lyrics_location in ("arquivo", "ambos"):
                for extensao in (".lrc", ".ttml"):
                    if extensao[1:] not in formatos:
                        continue
                    lado = os.path.splitext(caminho)[0] + extensao
                    if os.path.isfile(lado):
                        with open(lado, encoding="utf-8", errors="replace") as fh:
                            texto_entregue = fh.read()
                        break
            resultado["language"] = idioma_real(texto_entregue, resultado.get("language")) or "unknown"
            if "lrc" in formatos and settings.lyrics_location in ("embutida", "ambos"):
                _corrigir_lang_uslt(caminho, resultado["language"], bool(resultado.get("bilingual")))
            if "ttml" in formatos:
                _corrigir_xml_lang_ttml(caminho, resultado["language"], settings.lyrics_location)
        except Exception:
            pass
    if etapa is not None and resultado.get("success"):
        fonte = resultado.get("source") or "provedor"
        sincronia = "sincronizada" if resultado.get("synchronized") else "sem-sync"
        traducao = "|traducao" if resultado.get("bilingual") else ""
        if sincronia == "sem-sync":
            etapa("letra:sem-sync")
        else:
            etapa(f"letra: {fonte}|{sincronia}{traducao}")
    return resultado


def buscar_e_gravar(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    engine: Any = None,
    etapa: Callable[[str], None] | None = None,
    tempo_maximo: float | None = None,
    exigir_sincronizada: bool = False,
    prefetch: dict[str, Any] | None = None,
    cancelar: Any = None,
    cliente: Any = None,
    origem_registrada: str | None = None,
    nivel_maximo_exclusivo: int | None = None,
    limpar_existente: bool = False,
) -> dict[str, Any]:
    """Cascata com nova tentativa sem a fonte divergente.

    Candidata descartada por duração não encerra a busca: exclui o
    provedor vencedor (rótulo -> nome da cascata do núcleo) e tenta
    as outras fontes dentro do mesmo teto. Fonte repetida/desconhecida
    ou sem provedor restante devolve o descarte verdadeiro.
    """
    import dataclasses

    teto = TEMPO_MAXIMO_LETRA_S if tempo_maximo is None else max(0.0, tempo_maximo)
    prazo = time.monotonic() + teto
    excluidos: set[str] = set()
    atual = settings
    motor_atual = engine
    captura = prefetch
    while True:
        resultado = _buscar_e_gravar_uma_vez(
            atual,
            faixa,
            caminho,
            engine=motor_atual,
            etapa=etapa,
            tempo_maximo=min(teto, max(0.0, prazo - time.monotonic())),
            exigir_sincronizada=exigir_sincronizada,
            prefetch=captura,
            cancelar=cancelar,
            cliente=cliente,
            origem_registrada=origem_registrada,
            provedores_escolhidos_usuario=_provedores_escolhidos(settings.lyrics_providers),
            nivel_maximo_exclusivo=nivel_maximo_exclusivo,
            limpar_existente=limpar_existente,
        )
        captura = None  # pré-busca só na primeira tentativa
        if not resultado.get("descartada_duracao_divergente"):
            return resultado
        try:
            nome = _chave_provedor_rotulo(resultado.get("source"))
            todos = list(normalizar_provedores_deezer(settings.lyrics_providers) or PROVEDORES_DEEZER)
        except Exception:
            return resultado
        if nome not in todos or nome in excluidos or prazo - time.monotonic() <= 0:
            return resultado
        excluidos.add(nome)
        restantes = [n for n in todos if n not in excluidos]
        if not restantes:
            return resultado
        atual = dataclasses.replace(settings, lyrics_providers=",".join(restantes))
        # Motor compartilhado tem os provedores do lote nas opções:
        # a retentativa sem a fonte divergente usa motor próprio
        # (raro), nunca reconfigura o motor das outras faixas.
        # Motor injetado por quem chama (dublê/compatível) é
        # reutilizado como sempre foi.
        if isinstance(engine, MotorLetras):
            motor_atual = None


def _remover_sincronia_palavra_entregue(settings: Settings, caminho: str) -> None:
    """Linha por linha nas saídas LRC/TTML da matriz (word_sync=false).

    LRC perde marcas ``<mm:ss.xx>``; TTML perde spans de palavra e
    volta ``timing=Line``, com tradução presa ao mesmo ``begin`` da
    linha original. ``lyrics_word_sync=true`` nem chama esta limpeza.
    """
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    for formato in formatos:
        if settings.lyrics_location in ("arquivo", "ambos"):
            lado = os.path.splitext(caminho)[0] + f".{formato}"
            if os.path.isfile(lado):
                if formato == "ttml":
                    atual = _ler_ttml_arquivo(lado)
                else:
                    with open(lado, encoding="utf-8", errors="replace") as fh:
                        atual = fh.read()
                limpo = (
                    _sem_sincronia_palavra(atual)
                    if formato == "lrc"
                    else _ttml_sem_palavras(atual, idioma_alvo(settings))
                )
                if limpo != atual:
                    with open(lado, "w", encoding="utf-8") as fh:
                        fh.write(limpo)
        if settings.lyrics_location in ("embutida", "ambos"):
            from deezer_dl.biblioteca.local import _tags, letra_embutida
            from deezer_dl.tags.escrita import gravar_valores

            if formato == "lrc":
                atual = letra_embutida(caminho)
                limpo = _sem_sincronia_palavra(atual)
                if atual.strip() and limpo != atual:
                    gravar_valores(caminho, {"LYRICS": [limpo]})
            else:
                valores = _tags(caminho).get("lyrics_ttml") or []
                atual = valores[0] if valores else ""
                limpo = _ttml_sem_palavras(atual, idioma_alvo(settings)) if atual.strip() else atual
                if atual.strip() and limpo != atual:
                    gravar_valores(caminho, {"LYRICS_TTML": [limpo]})


def intercalar_traducao_no_campo_principal(caminho: str, *, manter_word_sync: bool = False) -> bool:
    """Tradução no mesmo campo LYRICS, timestamps iguais (Neutron).

    Campo separado ``LYRICS-EN`` é ignorado pelo Neutron (só
    original aparece): padrão é original e tradução intercalados
    no LYRICS com o mesmo timestamp de cada linha, igual irmãos.
    Tempos diferentes entre principal e campo separado casam por
    ordem e a tradução entra no tempo do original. O campo
    separado fica como extra; COMMENT nomeia o bilíngue. Já
    intercalada no mesmo tempo não regrava (idempotente).
    """
    import re

    from deezer_dl.biblioteca.local import _tags, letra_embutida
    from deezer_dl.tags.escrita import gravar_valores

    tags = _tags(caminho)
    principal = letra_embutida(caminho)
    traducoes = [
        (chave.removeprefix("lyrics-"), valores[0])
        for chave, valores in tags.items()
        if re.fullmatch(r"lyrics-[a-z]{2,3}(?:-[a-z]{2,})?", chave) and valores and valores[0].strip()
    ]
    if not principal.strip() or not traducoes:
        return False
    idioma_campo, traducao = traducoes[0]
    estruturada = _parear_lrc_local(
        principal,
        traducao,
        declarado_bilingue=True,
        idioma_traducao=idioma_campo,
        tipo_traducao="humana",
        manter_word_sync=manter_word_sync,
    )
    if estruturada is None or not estruturada.bilingue:
        return False
    from ultra_core.letras.ttml import texto_principal_lrc

    linhas_atuais, cabecalho = _linhas_lrc_local(principal)
    texto_final = texto_principal_lrc(estruturada)
    linhas_novas, _cab = _linhas_lrc_local(texto_final)
    if [(ms, _texto_visivel_linha(t)) for ms, t in linhas_atuais if t] == [
        (ms, _texto_visivel_linha(t)) for ms, t in linhas_novas if t
    ] and (manter_word_sync or _sem_sincronia_palavra(principal) == principal):
        return False
    if cabecalho:
        texto_final = "\n".join([*cabecalho, texto_final])
    gravar_valores(caminho, {"LYRICS": [texto_final]})
    return True


def idioma_real(texto: str, declarado: object = "") -> str:
    """Idioma da letra entregue: detecção forte vence metadado.

    Reusa a detecção por palavras comuns do núcleo
    (``ultra_core.letras.mxm_traducao.detect_language``), sem
    duplicar lógica: texto em português rotulado ``en`` pelo
    provedor vira ``pt``; ``unknown``/ausente nunca vira ``en``
    chutado (sem evidência forte, devolve o declarado conhecido ou
    ``""``). Par bilíngue declarado (``en+pt``) é mantido: o texto
    intercalado mistura os dois e não prova um só.
    """
    bruto = str(declarado or "").strip().lower().replace("_", "-")
    if "+" in bruto:
        partes = [parte.split("-")[0] for parte in bruto.split("+") if parte.strip()]
        return "+".join(partes) if len(partes) > 1 else (partes[0] if partes else "")
    base = bruto.split("-")[0] if bruto else ""
    import re

    # TTML entregue: só o texto dos versos conta, tag/atributo não.
    limpo = re.sub(r"<[^>]+>", " ", texto or "")
    linhas = [
        linha.split("]", 1)[-1].strip() if linha.strip().startswith("[") else linha.strip()
        for linha in limpo.splitlines()
    ]
    linhas = [linha for linha in linhas if linha]
    try:
        from ultra_core.letras.mxm_traducao import MIN_EVIDENCIA_IDIOMA, detect_language

        detectado, evidencia = detect_language(linhas)
    except Exception:
        detectado, evidencia, MIN_EVIDENCIA_IDIOMA = None, 0, 6
    if detectado and evidencia >= MIN_EVIDENCIA_IDIOMA:
        return str(detectado)
    if base and base != "unknown":
        return base
    return ""


def _xml_lang(idioma: object) -> str:
    """``xml:lang`` da raiz TTML: PT sai ``pt-BR``, unknown some.

    Bilíngue (``en+pt``/``pt+en``): a raiz é o idioma original
    (primeiro do par); a tradução fica no ``<head>``. Desconhecido
    devolve ``""`` -- atributo omitido, nunca ``en`` chutado.
    """
    bruto = str(idioma or "").strip().lower().replace("_", "-")
    original = bruto.split("+")[0].split("-")[0] if bruto else ""
    if not original or original == "unknown":
        return ""
    return "pt-BR" if original == "pt" else original


def _corrigir_xml_lang_ttml(caminho: str, idioma: str, local: str = "ambos") -> None:
    """Raiz do TTML entregue com o idioma real (PT não fica ``en``).

    O motor renderiza pelo metadado do provedor; se a detecção
    corrigiu o idioma, sidecar ``.ttml`` e campo ``LYRICS_TTML``
    acompanham. Só o atributo da raiz ``<tt>`` muda: a tradução
    bilíngue do ``<head>`` é preservada. Unknown remove o atributo.
    """
    import re

    alvo = _xml_lang(idioma)
    padrao = re.compile(r"(<tt\b[^>]*?)(\s+xml:lang=\"[^\"]*\")?(\s*>)")

    def corrigir(texto: str) -> str:
        if not texto or "<tt" not in texto:
            return texto
        atributo = f' xml:lang="{alvo}"' if alvo else ""
        return padrao.sub(lambda m: f"{m.group(1)}{atributo}{m.group(3)}", texto, count=1)

    lado = os.path.splitext(caminho)[0] + ".ttml"
    if local in ("arquivo", "ambos") and os.path.isfile(lado):
        with open(lado, encoding="utf-8", errors="replace") as fh:
            atual = fh.read()
        novo = corrigir(atual)
        if novo != atual:
            with open(lado, "w", encoding="utf-8") as fh:
                fh.write(novo)
    if local in ("embutida", "ambos") and os.path.isfile(caminho):
        from deezer_dl.biblioteca.local import _tags
        from deezer_dl.tags.escrita import gravar_valores

        valores = _tags(caminho).get("lyrics_ttml") or []
        if valores and corrigir(valores[0]) != valores[0]:
            gravar_valores(caminho, {"LYRICS_TTML": [corrigir(valores[0])]})


def _duracao_faixa(faixa: Faixa, caminho: str) -> float | None:
    """Duração p/ validar candidata: catálogo ou o próprio arquivo.

    Retroativo monta a faixa das tags sem duração; sem ela o motor
    não valida e candidata de outra versão (duração divergente)
    venceria como certa. Reserva: duração completa do COMMENT e
    sonda do áudio -- arquivo encurtado com COMMENT antigo usa a
    menor das duas; prévia de 30s usa só a do COMMENT (o recorte
    não é a faixa) e sem ela fica desconhecida.
    """
    if faixa.duracao_segundos:
        return float(faixa.duracao_segundos)
    do_comment: float | None = None
    previa = False
    try:
        from deezer_dl.tags.escrita import ler_comentario, origem_do_comentario

        previa = "prévia" in ler_comentario(caminho).lower()
        texto_duracao = origem_do_comentario(caminho, "duracao")
        partes = [int(parte) for parte in texto_duracao.split(":") if parte.strip().isdecimal()]
        if len(partes) >= 2:
            total = 0
            for parte in partes:
                total = total * 60 + parte
            do_comment = float(total) if total > 0 else None
    except Exception:
        pass
    if previa:
        return do_comment
    sondada: float | None = None
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho)
        comprimento = float(getattr(getattr(audio, "info", None), "length", 0) or 0)
        sondada = comprimento or None
    except Exception:
        sondada = None
    if do_comment and sondada:
        return min(do_comment, sondada)
    return sondada or do_comment


def _tempos_begin_ttml(texto: str) -> list[str]:
    """Valores ``begin`` dos elementos TTML (nunca comentário/CDATA).

    Parse XML de verdade: ``<!--`` dentro de CDATA é texto literal,
    não comentário -- regex de comentários apagava os versos entre
    dois blocos CDATA e a letra sincronizada era sobrescrita sem
    ``--force`` (devin PR #39). TTML malformado cai p/ regex sobre
    o texto sem CDATA e sem comentários, nessa ordem.
    """
    import re
    import xml.etree.ElementTree as ET

    try:
        raiz = ET.fromstring(texto)
    except ET.ParseError:
        # Passagem única: o bloco aberto manda no delimitador --
        # "<![CDATA[" citado dentro de comentário não abre CDATA
        # nem engole o verso cronometrado seguinte (devin PR #39).
        partes: list[str] = []
        posicao = 0
        while posicao < len(texto):
            if texto.startswith("<!--", posicao):
                fim = texto.find("-->", posicao + 4)
                posicao = len(texto) if fim < 0 else fim + 3
            elif texto.startswith("<![CDATA[", posicao):
                fim = texto.find("]]>", posicao + 9)
                posicao = len(texto) if fim < 0 else fim + 3
            else:
                partes.append(texto[posicao])
                posicao += 1
        limpo = "".join(partes)
        return re.findall(r"\bbegin\s*=\s*[\"']([^\"']+)[\"']", limpo)
    return [
        valor
        for elemento in raiz.iter()
        for chave, valor in elemento.attrib.items()
        if chave == "begin" or chave.endswith("}begin")
    ]


def _letra_cabe_na_duracao(texto: str, duracao: float | None) -> bool:
    """Último verso dentro da faixa (+ folga do núcleo: 5s).

    Reusa ``lrc_fits_duration`` do núcleo p/ LRC; p/ TTML compara
    o maior ``begin=`` com a mesma folga. Sem duração/timestamps
    não há o que checar. Letra que termina antes (instrumental)
    cabe: só divergência p/ além do fim reprova.
    """
    if not duracao or duracao <= 0 or not texto:
        return True
    try:
        from ultra_core.letras.engine import lrc_fits_duration

        if not lrc_fits_duration(texto, duracao):
            return False
    except Exception:
        pass
    import re

    ultimo = 0.0
    # Tempos dos elementos reais (aspas simples/duplas, sem
    # comentário nem CDATA): devin PR #38/#39.
    for valor in _tempos_begin_ttml(texto):
        achado = re.fullmatch(r"(?:(\d+):)?(\d+):(\d{2}(?:\.\d+)?)", valor.strip())
        if achado:
            horas = int(achado.group(1) or 0)
            ultimo = max(ultimo, horas * 3600 + int(achado.group(2)) * 60 + float(achado.group(3)))
            continue
        segundos = re.fullmatch(r"(\d+(?:\.\d+)?)s", valor.strip())
        if segundos:
            ultimo = max(ultimo, float(segundos.group(1)))
    return ultimo <= duracao + 5


def _corrigir_lang_uslt(caminho: str, idioma: str, bilingue: bool) -> None:
    """Frame USLT do MP3 com o idioma real (PT não fica ``eng``).

    O motor grava o USLT pelo metadado do provedor; se a detecção
    corrigiu o idioma, o frame acompanha. Bilíngue/desconhecido =
    ``xxx`` neutro, nunca EN chutado. Só MP3 tem USLT.
    """
    if not caminho.lower().endswith(".mp3") or not os.path.isfile(caminho):
        return
    try:
        from ultra_core.letras.idiomas import uslt_lang

        alvo = str(uslt_lang(None if idioma == "unknown" else idioma, bilingual=bilingue))
    except Exception:
        alvo = "xxx" if bilingue or idioma == "unknown" else {"pt": "por", "en": "eng"}.get(idioma, "xxx")
    from mutagen.mp3 import MP3

    audio = MP3(caminho)
    # O mutagen infere tags=None; em runtime é ID3 ou None.
    tags_mp3: ID3 | None = audio.tags
    if tags_mp3 is None:
        return
    mudou = False
    for quadro in tags_mp3.getall("USLT"):
        # Só o USLT principal: USLT de tradução (desc LYRICS-<LANG>)
        # e o plano UNSYNCEDLYRICS ficam intactos.
        desc_quadro = str(getattr(quadro, "desc", "") or "").upper()
        if (
            desc_quadro != "UNSYNCEDLYRICS"
            and not desc_quadro.startswith("LYRICS-")
            and str(getattr(quadro, "lang", "")) != alvo
        ):
            quadro.lang = alvo
            mudou = True
    if mudou:
        audio.save()


def origem_letra(resultado: dict[str, Any]) -> str:
    """Linha do slot 07 (LETRA) do COMMENT a partir do resultado.

    Idioma é o da letra entregue (``language`` já corrigido pela
    detecção em ``buscar_e_gravar``/nativa): PT aparece PT, bilíngue
    aparece ``EN+PT`` e ``unknown`` não vira EN -- some do rótulo.
    """
    if not resultado.get("success"):
        return ""
    fonte = str(resultado.get("source") or "provedor")
    partes = [fonte]
    partes.append("sincronizada" if resultado.get("synchronized") else "sem sincronização")
    idioma = str(resultado.get("language") or "").strip().lower()
    if idioma and idioma != "unknown":
        partes.append(idioma.upper())
    if resultado.get("bilingual"):
        tipo = str(resultado.get("translation_kind") or "humana").strip().lower()
        if tipo in ("automatica", "automatic"):
            tipo = "automática"  # grafia do núcleo ganha acento no COMMENT
        if resultado.get("lyrics_translation_layout") == "separadas":
            idioma_traducao = idioma_traducao_declarado(idioma)
            campo = f"LYRICS-{idioma_traducao.upper()}" if idioma_traducao else "LYRICS-<LANG>"
            partes.append(f"tradução {tipo} em campo separado {campo}, LYRICS só original")
        else:
            partes.append(f"tradução {tipo} no mesmo campo LYRICS, timestamps iguais")
    formato = str(resultado.get("lyrics_format") or "")
    local = str(resultado.get("lyrics_location") or "")
    if formato or local:
        partes.append("/".join(p for p in (formato, local) if p))
    return " · ".join(partes)


def _combo_da_origem(parte: str) -> tuple[str, str]:
    """(formato, local) registrados numa parte da origem."""
    # Legado com vírgulas/parênteses separa igual ao atual com ``·``.
    normalizada = parte.replace("(", "·").replace(")", "·").replace(",", "·")
    sufixo = normalizada.rsplit("·", 1)[-1].strip().lower()
    if "/" in sufixo:
        formato, _, local = sufixo.partition("/")
        return formato, local
    if sufixo in ("embutida", "arquivo"):
        return "", sufixo
    return "", ""


def _combos_expandidos(formato: str, local: str) -> set[tuple[str, str]]:
    formatos = ("lrc", "ttml") if formato == "ambos" else (formato,)
    locais = ("arquivo", "embutida") if local == "ambos" else (local,)
    return {(fmt, loc) for fmt in formatos for loc in locais if fmt and loc}


def nivel_letra(
    fonte: Any,
    bilingue: Any,
    tipo_traducao: Any = "",
    idioma_traducao: Any = "",
    alvo: Any = "pt",
) -> int | None:
    """Nível de prioridade da letra sincronizada (menor vence).

    Hierarquia pelo idioma alvo (padrão pt): tradução humana no
    alvo > tradução automática no alvo (opt-in) > tradução
    humana fora do alvo (ex.: EN) > monolíngue. 1 = Deezer humana
    no alvo; 2 = externa humana no alvo; 3 = Deezer automática no
    alvo; 4 = externa automática no alvo; 5 = humana fora do alvo
    ou de idioma não provado (detecção fraca não bloqueia upgrade
    p/ o alvo); 6 = Deezer sem tradução; 7 = outra sem tradução.
    Automática sem idioma declarado é a do alvo (Google traduz p/
    ele). Serve p/ nunca rebaixar a existente quando a cascata
    não acha válida melhor ou igual (``--force``) e p/ o upgrade
    sem force (existente ``es+en`` sobe p/ PT). Fonte
    ausente/desconhecida retorna ``None``: não é nível inferior.
    """
    tipo = str(tipo_traducao or "").strip().lower()
    nome = str(fonte or "").strip().lower()
    if not nome:
        return None
    conhecidas = (
        "deezer",
        "qobuz",
        "tidal",
        "lrclib",
        "lrc.red",
        "lrcred",
        "betterlyrics",
        "musixmatch",
        "musicmatch",
        "binilyrics",
        "unison",
        "lyricsplus",
        "simpmusic",
        "kugou",
        "megalobiz",
        "google",
    )
    if not any(provedor in nome for provedor in conhecidas):
        return None
    deezer = "deezer" in nome
    if not bilingue:
        return 6 if deezer else 7
    idioma = _base_idioma(idioma_traducao)
    alvo_base = _base_idioma(alvo) or "pt"
    if tipo in ("automatica", "automática", "automatic"):
        if idioma and idioma != alvo_base:
            return 5
        return 3 if deezer else 4
    if idioma == alvo_base:
        return 1 if deezer else 2
    return 5


def nivel_origem_registrada(
    origem: str, formato: str, local: str, alvo: Any = "pt"
) -> tuple[int, str, bool] | None:
    """(nível, fonte, bilíngue) da origem sincronizada gravada.

    Só parte da origem que cobre a combinação formato×local
    pedida (parte legada sem combinação cobre todas) e que diz
    ``sincronizada`` conta: letra sem sincronia/manual não cria
    barreira contra sincronizada nova. ``None`` = sem origem conhecida
    para comparar; saída sincronizada presente deve ser preservada.
    """
    melhor: tuple[int, str, bool] | None = None
    for parte in (origem or "").split("; "):
        texto = parte.strip()
        if not texto or "sincronizada" not in texto.lower() or "sem sincronização" in texto.lower():
            continue
        formato_parte, local_parte = _combo_da_origem(texto)
        if formato_parte or local_parte:
            combos = _combos_expandidos(formato_parte or "ambos", local_parte or "ambos")
            pedidos = _combos_expandidos(formato or "ambos", local or "ambos")
            if not (combos & pedidos):
                continue
        fonte = texto.split("·")[0].split("(")[0].strip()
        texto_baixo = texto.lower()
        bilingue = any(
            marca in texto_baixo for marca in ("tradução", "traducao", "bilíngue", "bilingue", "bilingual")
        )
        # Tipo gravado pode vir sem acento ("automatica", grafia do
        # núcleo) ou legado ("bilíngue EN+PT"): extrai a palavra
        # após a marca e nivel_letra normaliza -- automática nunca
        # vira humana na releitura; legado sem tipo é humana.
        tipo = ""
        if bilingue:
            for marca in ("tradução ", "traducao ", "bilíngue ", "bilingue ", "bilingual "):
                if marca in texto_baixo:
                    tipo = texto_baixo.partition(marca)[2].split(" ", 1)[0].strip("·,()")
                    break
        import re as _re_idioma

        achado_par = _re_idioma.search(
            r"\b((?:unknown|und|[a-z]{2,3}(?:-[a-z]{2})?)\+[a-z]{2,3}(?:-[a-z]{2})?)\b", texto.lower()
        )
        idioma_par = idioma_traducao_declarado(achado_par.group(1)) if achado_par else ""
        nivel = nivel_letra(fonte, bilingue, tipo, idioma_par, alvo)
        if nivel is None:
            continue
        if melhor is None or nivel < melhor[0]:
            melhor = (nivel, fonte, bilingue)
    return melhor


def alvos_upgrade_bilingue(
    settings: Settings,
    caminho: str,
    saidas: list[dict[str, Any]] | None = None,
    origem: str | None = None,
) -> list[tuple[str, str, int]]:
    """Saídas sincronizadas monolíngues que buscam bilíngue melhor.

    ``(formato, local, nível existente)`` só p/ saída presente e
    sincronizada com origem de provedor registrada abaixo do alvo:
    monolíngue (nível 6/7) ou bilíngue fora do alvo/não provada
    (ex.: ``es+en``, nível 5) com idioma alvo configurado. Manual
    sem origem nunca é alvo sem ``--force``; bilíngue já no alvo
    (humana ou automática) também não (sem loop de rebusca).
    Aceitação é estrita em ``completar_letra``: só candidata
    bilíngue de nível menor (PT humana/automática sobre EN).
    """
    if not settings.lyrics or not idioma_alvo(settings):
        return []
    saidas_efetivas = saidas if saidas is not None else saidas_letra(settings, caminho)
    origem_efetiva = origem_letra_registrada(caminho) if origem is None else origem
    # Principal monolíngue + campo de tradução que casa já é
    # bilíngue completa (separadas, ou juntas ainda não intercalada
    # sem force): não rebuscar tradução que já está no arquivo.
    campo_completa = False
    try:
        from deezer_dl.biblioteca.local import _tags, letra_embutida

        campos = _campos_traducao(_tags(caminho))
        principal = letra_embutida(caminho)
        alvo_base = _base_idioma(idioma_alvo(settings))
        for campo, valores_campo in campos.items():
            # Tradução em outro idioma não bloqueia a busca no
            # alvo (devin PR #100): só o campo do alvo completa.
            if campo.removeprefix("LYRICS-").lower().split("-")[0] != alvo_base:
                continue
            for valor in valores_campo:
                estruturada_campo = _parear_lrc_local(
                    principal,
                    valor,
                    declarado_bilingue=True,
                    idioma_traducao=campo.removeprefix("LYRICS-").lower(),
                    idioma_traducao_declarado=True,
                    tipo_traducao="humana",
                    manter_word_sync=settings.lyrics_word_sync,
                )
                if estruturada_campo is not None and estruturada_campo.bilingue:
                    campo_completa = True
    except Exception:
        campo_completa = False
    alvos: list[tuple[str, str, int]] = []
    for saida in saidas_efetivas:
        if not (saida.get("existe") and saida.get("sincronizada")):
            continue
        if campo_completa and (saida["formato"], saida["local"]) == ("lrc", "embutida"):
            continue
        nivel = nivel_origem_registrada(
            origem_efetiva, saida["formato"], saida["local"], idioma_alvo(settings)
        )
        if nivel is not None and nivel[0] >= 6:
            alvos.append((saida["formato"], saida["local"], nivel[0]))
        elif nivel is not None and nivel[0] == 5:
            # Bilíngue fora do alvo só é alvo com par provado na
            # origem (es+en): humana sem par pode ser a do alvo
            # (nativa) e rebuscar viraria loop de upgrade.
            import re as _re_par

            # Só a parte que cobre esta combinação (ambos expande
            # igual à classificação): par de outra saída (TTML
            # ES+EN) não torna o LRC elegível.
            combo_saida = (saida["formato"], saida["local"])
            todas_partes = origem_efetiva.split(";")
            partes_combo = [
                parte for parte in todas_partes if combo_saida in _combos_expandidos(*_combo_da_origem(parte))
            ]
            if not partes_combo and len(todas_partes) == 1:
                partes_combo = todas_partes  # origem legada sem marcador
            pares = _re_par.findall(
                r"\b((?:unknown|und|[a-z]{2,3}(?:-[a-z]{2})?)\+[a-z]{2,3}(?:-[a-z]{2})?)\b",
                ";".join(partes_combo).lower(),
            )
            if any(
                idioma_traducao_declarado(par) not in ("", _base_idioma(idioma_alvo(settings)))
                for par in pares
            ):
                alvos.append((saida["formato"], saida["local"], nivel[0]))
    return alvos


def provedor_sem_sync_saida(origem: str, formato: str, local: str) -> bool:
    """Origem prova provedor sem sincronia p/ esta saída?

    Origem pode ter uma parte por combinação formato×local
    (``... · lrc/arquivo; ... · ttml/embutida``): parte de outra
    combinação não prova nada sobre esta saída (manual não vira
    provedor, e provedor sem sincronia não some atrás de outra
    saída sincronizada). ``ambos`` vale só na dimensão registrada;
    parte legada sem formato/local vale p/ todas.
    """
    for parte in origem.split("; "):
        if "sem sincronização" not in parte.lower():
            continue
        formato_parte, local_parte = _combo_da_origem(parte)
        if not formato_parte and not local_parte:
            return True
        if (formato, local) in _combos_expandidos(formato_parte or formato, local_parte or local):
            # Dimensão ausente na parte legada não restringe.
            if formato_parte and formato_parte not in (formato, "ambos"):
                continue
            if local_parte and local_parte not in (local, "ambos"):
                continue
            return True
    return False


def mesclar_origem_letra(atual: str, nova: str) -> str:
    """Origem nova substitui só as combinações que ela cobre."""
    if not atual:
        return nova
    formato_nova, local_nova = _combo_da_origem(nova)
    if not formato_nova and not local_nova:
        return nova
    cobertos = _combos_expandidos(formato_nova or "ambos", local_nova or "ambos")
    partes: list[str] = []
    for parte in atual.split("; "):
        formato_parte, local_parte = _combo_da_origem(parte)
        if not formato_parte and not local_parte:
            continue
        combos = _combos_expandidos(formato_parte or "ambos", local_parte or "ambos")
        restantes = combos - cobertos
        if not restantes:
            continue
        if restantes == combos:
            partes.append(parte)
            continue
        # Desdobra preservando só combinações não substituídas.
        base = parte.rsplit(" · ", 1)[0]
        for formato_restante, local_restante in sorted(restantes):
            partes.append(f"{base} · {formato_restante}/{local_restante}")
    return "; ".join([*partes, nova])


def saidas_faltantes(settings: Settings, caminho: str) -> list[tuple[str, str]]:
    """(formato, local) da matriz configurada ainda sem saída no disco."""
    import os

    from deezer_dl.biblioteca.local import _tags, letra_embutida

    tags = _tags(caminho)
    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    faltantes: list[tuple[str, str]] = []
    for formato in formatos:
        for local in locais:
            if local == "arquivo":
                existe = os.path.isfile(os.path.splitext(caminho)[0] + f".{formato}")
            elif formato == "ttml":
                existe = bool(tags.get("lyrics_ttml"))
            else:
                existe = bool(letra_embutida(caminho))
            if not existe:
                faltantes.append((formato, local))
    return faltantes


def texto_sincronizado(texto: str, formato: str = "lrc") -> bool:
    """Texto tem sincronia provada no próprio conteúdo?

    LRC: linhas com timestamp ``[mm:ss.xx]`` (tradução intercalada
    repete o mesmo timestamp e conta igual). TTML: ``begin=``.
    Uma linha só com timestamp também prova (interlúdio curto).
    """
    import re

    if not (texto or "").strip():
        return False
    if formato == "ttml":
        # begin dos elementos reais (aspas simples/duplas, sem
        # comentário nem CDATA): exigir só duplas ou apagar entre
        # CDATA tratava TTML manual sincronizado como sem
        # sincronia e o sobrescrevia sem --force (devin #38/#39).
        return any(valor.strip() for valor in _tempos_begin_ttml(texto))
    return bool(re.search(r"(?m)^\[\d+:\d{2}(?:\.\d+)?\]", texto))


def saidas_letra(settings: Settings, caminho: str) -> list[dict[str, Any]]:
    """Cada saída pedida (formato x local) com existe/sincronizada.

    É a auditoria do existente: saída presente sem sincronia não é
    "completa" quando a config pede sincronizada, e saída ausente
    é faltante -- as duas coisas separadas, sem rebuscar à toa.
    """
    from deezer_dl.biblioteca.local import _tags, letra_embutida

    tags = _tags(caminho)
    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    saidas: list[dict[str, Any]] = []
    for formato in formatos:
        for local in locais:
            texto = ""
            if local == "arquivo":
                destino = os.path.splitext(caminho)[0] + f".{formato}"
                if os.path.isfile(destino):
                    try:
                        with open(destino, encoding="utf-8", errors="replace") as fh:
                            texto = fh.read()
                    except OSError:
                        texto = ""
            elif formato == "ttml":
                valores = tags.get("lyrics_ttml") or []
                texto = valores[0] if valores else ""
            else:
                texto = letra_embutida(caminho)
            saidas.append(
                {
                    "formato": formato,
                    "local": local,
                    "existe": bool(texto.strip()),
                    "sincronizada": texto_sincronizado(texto, formato),
                }
            )
    return saidas


def origem_letra_registrada(caminho: str) -> str:
    """Origem por formato/local: COMMENT, recuando p/ as tags.

    O COMMENT gerenciado é a origem por combinação; formato
    embutido presente sem parte no COMMENT (ou sem COMMENT) é
    resolvido pelas tags daquele formato -- fonte, tipo de
    tradução próprio (``LYRICS_TRANSLATION_KIND_LRC/TTML``,
    inclusive o marcador monolíngue ``nenhuma``) e evidência do
    próprio conteúdo. O sinal global ``LYRICS_BILINGUAL`` nunca
    eleva o outro formato quando o tipo explícito de um formato
    já o explica: LRC automático não transforma TTML sem tradução
    em tradução humana (devin PR #71). Legado sem tipo por formato
    mantém o bilinguismo global nos dois formatos.
    """
    try:
        import re

        from deezer_dl.biblioteca.local import _tags, letra_embutida
        from deezer_dl.tags import escrita as tags_escrita

        origem = tags_escrita.origem_do_comentario(caminho, "letra")
        tags = _tags(caminho)
        fonte = next(iter(tags.get("lyrics_source") or []), "").strip()
        texto_lrc = letra_embutida(caminho)
        texto_ttml = next((str(valor) for valor in tags.get("lyrics_ttml") or [] if str(valor).strip()), "")
        textos = {"lrc": texto_lrc, "ttml": texto_ttml}
        formatos = [formato for formato in ("lrc", "ttml") if textos[formato].strip()]
        bilingue_global = next(iter(tags.get("lyrics_bilingual") or []), "") == "1"
        automatica_fonte = any(
            marca in fonte.casefold() for marca in ("google", "machine translation", "tradução automática")
        )

        def kind_bruto(formato: str) -> str:
            valores = tags.get(f"lyrics_translation_kind_{formato}") or []
            return str(next(iter(valores), "")).strip().lower()

        def tipo_para(formato: str) -> str:
            tipo = kind_bruto(formato)
            if tipo in ("automatica", "automática", "automatic"):
                return "automática"
            if tipo in ("humana", "human"):
                return "humana"
            return ""

        def marcador_monolingue(formato: str) -> bool:
            return kind_bruto(formato) in (
                "nenhuma",
                "none",
                "mono",
                "monolingue",
                "monolíngue",
                "sem tradução",
                "sem traducao",
            )

        def evidencia_bilingue(formato: str) -> str:
            """Tipo provado pelo conteúdo embutido, "" sem prova.

            Horário repetido sozinho não prova tradução: dueto
            monolíngue também tem duas vozes no mesmo início. Só
            conta marcação semântica de tradução no TTML, ou pares
            intercalados maioria com idiomas distintos detectados
            (ou ``LYRICS_LANG`` bilíngue explícito) -- igual à
            prova de ``_promover_bilingue_intercalado``.
            """
            texto = textos.get(formato, "")
            if formato == "ttml":
                baixo = texto.lower()
                if any(
                    marca in baixo for marca in ("<ttm:translation", "x-translation", 'role="translation"')
                ):
                    if 'automaticallycreated="true"' in baixo.replace(" ", ""):
                        return "automática"
                    return "humana"
                por_inicio: dict[str, list[str]] = {}
                for inicio, linha in re.findall(r'begin="([^"]+)"[^>]*>([^<]+)', texto):
                    if linha.strip():
                        por_inicio.setdefault(inicio, []).append(linha.strip())
                pares = [
                    linhas
                    for linhas in por_inicio.values()
                    if len(linhas) == 2 and linhas[0].casefold() != linhas[1].casefold()
                ]
                total = len(por_inicio)
            else:
                por_tempo: dict[str, list[str]] = {}
                for tempo, linha in re.findall(r"(?m)^\[(\d+:\d{2}(?:\.\d+)?)\](.*)$", texto):
                    if linha.strip():
                        por_tempo.setdefault(tempo, []).append(linha.strip())
                pares = [
                    linhas
                    for linhas in por_tempo.values()
                    if len(linhas) == 2 and linhas[0].casefold() != linhas[1].casefold()
                ]
                total = len(por_tempo)
            idioma_tag = next(iter(tags.get("lyrics_lang") or []), "")
            if "+" in idioma_tag and len(formatos) == 1:
                # Declaração bilíngue explícita com um só formato
                # embutido ao qual atribuí-la: tradução parcial
                # (minoria de pares) continua protegida, sem usar
                # a proporção de pares contra a declaração.
                return "automática" if automatica_fonte else "humana"
            if not pares or len(pares) * 5 < total * 3:
                return ""
            if "+" in idioma_tag:
                return "automática" if automatica_fonte else "humana"
            if len(pares) < 3:
                return ""
            try:
                from ultra_core.letras.mxm_traducao import detect_language

                idioma_primeiras, evidencia_primeiras = detect_language([par[0] for par in pares])
                idioma_segundas, evidencia_segundas = detect_language([par[1] for par in pares])
            except Exception:
                return ""
            if (
                idioma_primeiras
                and idioma_segundas
                and idioma_primeiras != idioma_segundas
                and evidencia_primeiras >= 3
                and evidencia_segundas >= 3
            ):
                return "automática" if automatica_fonte else "humana"
            return ""

        def parte_das_tags(formato: str) -> str:
            """Parte ``formato/embutida`` resolvida só pelas tags."""
            if formato not in formatos:
                return ""
            if not fonte and not kind_bruto(formato):
                # Sem fonte nem tipo/marcador do formato, a letra
                # pode ser manual: nenhuma origem é inventada.
                return ""
            outro = "ttml" if formato == "lrc" else "lrc"
            outro_explicito = bool(kind_bruto(outro))
            if tipo_para(formato):
                traducao = f" · tradução {tipo_para(formato)}"
            elif marcador_monolingue(formato):
                traducao = ""
            elif evidencia_bilingue(formato):
                traducao = f" · tradução {evidencia_bilingue(formato)}"
            elif bilingue_global and not outro_explicito:
                # Legado: bilinguismo global sem tipo por formato
                # vale p/ os formatos presentes (protege a tradução
                # identificada só nas tags, devin PR #71).
                traducao = " · tradução automática" if automatica_fonte else " · tradução humana"
            else:
                # Global explicado pelo outro formato (ou ausente):
                # este formato é monolíngue -- TTML sem bloco de
                # tradução e LRC sem intercalação não herdam o
                # bilinguismo do irmão.
                traducao = ""
            idioma_tag = next(iter(tags.get("lyrics_lang") or []), "").strip().upper()
            par_idioma = f" · {idioma_tag}" if traducao and "+" in idioma_tag else ""
            return f"{fonte or 'provedor'} · sincronizada{par_idioma}{traducao} · {formato}/embutida"

        if origem:
            partes = []
            cobertos: set[tuple[str, str]] = set()
            for parte in origem.split("; "):
                texto_parte = parte.strip()
                if not texto_parte:
                    continue
                baixo = texto_parte.lower()
                formato, local = _combo_da_origem(texto_parte)
                if formato or local:
                    cobertos |= _combos_expandidos(formato or "ambos", local or "ambos")
                else:
                    cobertos |= _combos_expandidos("ambos", "ambos")
                # Tipo do próprio formato (tag ou conteúdo embutido)
                # completa parte sem tipo: automática nunca vira
                # humana e tradução provada não fica monolíngue.
                tipo_rotulo = ""
                if formato and local in ("", "embutida") and not marcador_monolingue(formato):
                    tipo_rotulo = tipo_para(formato) or evidencia_bilingue(formato)
                    if not tipo_rotulo and "+" in texto_parte and bilingue_global and len(formatos) <= 1:
                        # COMMENT EN+PT + bilinguismo global, formato
                        # único: tradução (parcial inclusive) provada
                        # pela declaração, não pela proporção de pares.
                        tipo_rotulo = "automática" if automatica_fonte else "humana"
                tem_tipo = any(
                    marca in baixo
                    for marca in (
                        "tradução humana",
                        "tradução automática",
                        "traducao humana",
                        "traducao automatica",
                    )
                )
                if tipo_rotulo and not tem_tipo:
                    prefixo, separador, sufixo = texto_parte.rpartition(" · ")
                    if separador and ("/" in sufixo or sufixo.lower() in ("embutida", "arquivo")):
                        texto_parte = f"{prefixo} · tradução {tipo_rotulo} · {sufixo}"
                    else:
                        texto_parte = f"{texto_parte} · tradução {tipo_rotulo}"
                partes.append(texto_parte)
            # Formato embutido presente fora do COMMENT entra pela
            # resolução das tags, sem herdar a parte do irmão.
            for formato in formatos:
                if (formato, "embutida") not in cobertos:
                    parte_tags = parte_das_tags(formato)
                    if parte_tags:
                        partes.append(parte_tags)
            return "; ".join(partes)

        return "; ".join(parte for formato in formatos if (parte := parte_das_tags(formato)))
    except Exception:
        return ""


def gravar_letra_nativa(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    texto: str,
    sincronizada: bool,
    *,
    force: bool = False,
    bilingue: bool = False,
    pares: Any = (),
) -> dict[str, Any]:
    """Letra do próprio Deezer gravada na matriz formato x local.

    Fallback quando os provedores do núcleo não acham: nunca embute
    à força fora do local escolhido nem pula o TTML pedido. Nativa
    sem sincronia é sempre descartada aqui dentro -- nenhum
    chamador/config/flag escapa -- e TTML sem tempos não entra mesmo
    se o texto vier rotulado sincronizado. Sincronizada existente
    nunca regride, nem com ``force``; plain existente só sobe com
    sincronizada válida e fica intacta sem ela.
    """
    import os

    if not texto.strip():
        return {"success": False, "source": None}
    if not sincronizada or not texto_sincronizado(texto, "lrc"):
        return {
            "success": False,
            "source": "Deezer",
            "synchronized": False,
            "descartada_sem_sincronia": True,
            "error": "letra nativa sem sincronia descartada (só sincronizada)",
        }
    if not settings.lyrics_word_sync:
        # Neutron só linha por linha (ver _sem_sincronia_palavra).
        texto = _sem_sincronia_palavra(texto)
    if not _letra_cabe_na_duracao(texto, _duracao_faixa(faixa, caminho)):
        return {
            "success": False,
            "source": "Deezer",
            "synchronized": False,
            "descartada_duracao_divergente": True,
            "error": "letra nativa com duração divergente da faixa descartada",
        }
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    campos_antes_nativa: dict[str, list[str]] = {}
    try:
        from deezer_dl.biblioteca.local import _tags as _tags_nativa

        campos_antes_nativa = _campos_traducao(_tags_nativa(caminho))
    except Exception:
        campos_antes_nativa = {}
    ttml = ""
    if "ttml" in formatos:
        try:
            from ultra_core.letras.ttml import letra_de_lrcs, renderizar_ttml

            estruturada: Any = None
            if bilingue and pares:
                # Pares original/tradução: TTML marca a tradução
                # como tradução, não verso do original (devin #43).
                from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

                original = "\n".join(linha for _ms, linha, _tr in pares if linha)
                traducao = "\n".join(tr for _ms, _linha, tr in pares if tr)
                estruturada = LetraEstruturada(
                    linhas=tuple(
                        LinhaLetra(texto=linha, inicio_ms=ms, traducao=tr or None) for ms, linha, tr in pares
                    ),
                    idioma_original=idioma_real(original),
                    idioma_traducao=idioma_real(traducao),
                    tipo_traducao="humana",
                )
            else:
                # PT sai pt-BR na raiz; unknown omite xml:lang.
                estruturada = letra_de_lrcs(texto, idioma_original=_xml_lang(idioma_real(texto)))
            ttml = renderizar_ttml(estruturada) if estruturada is not None else ""
            if bilingue and pares and ttml and "<ttm:translation" not in ttml and "</metadata>" in ttml:
                # Sem idioma detectado o renderizador omite a
                # tradução: injeta bloco sem xml:lang (devin #43),
                # igual à entrega da cascata.
                import html

                traduzidas = [(i, tr) for i, (_ms, _linha, tr) in enumerate(pares, 1) if tr]
                if traduzidas:
                    bloco = (
                        '<ttm:translation type="subtitle" xml:lang="" '
                        'automaticallyCreated="false">\n'
                        + "\n".join(
                            f'<text for="L{indice}">{html.escape(str(traducao))}</text>'
                            for indice, traducao in traduzidas
                        )
                        + "\n</ttm:translation>\n"
                    )
                    ttml = ttml.replace("</metadata>", bloco + "</metadata>", 1)
        except Exception:
            ttml = ""
    gravou = False
    descartada = False
    for formato in formatos:
        conteudo = texto if formato == "lrc" else ttml
        if not conteudo:
            continue
        # Prova no conteúdo: TTML sem ``begin=`` (ou LRC sem
        # timestamp) nunca entra, rótulo não basta.
        if not texto_sincronizado(conteudo, formato):
            descartada = True
            continue
        for local in locais:
            if local == "arquivo":
                destino = os.path.splitext(caminho)[0] + f".{formato}"
                existente = ""
                if os.path.isfile(destino):
                    with open(destino, encoding="utf-8", errors="replace") as fh:
                        existente = fh.read()
                # Sidecar plain sobe só p/ sincronizada válida;
                # sincronizado nunca regride p/ outra sem prova.
                if not existente.strip() or force or not texto_sincronizado(existente, formato):
                    with open(destino, "w", encoding="utf-8") as fh:
                        fh.write(conteudo.rstrip("\n") + "\n")
                    gravou = True
                elif existente.strip() == conteudo.strip():
                    gravou = True
            else:
                from deezer_dl.biblioteca.local import _tags, letra_embutida
                from deezer_dl.tags import escrita as tags_escrita

                if formato == "ttml":
                    valores = _tags(caminho).get("lyrics_ttml") or []
                    existente = valores[0] if valores else ""
                else:
                    existente = letra_embutida(caminho)
                # Embutida plain sobe só p/ sincronizada válida;
                # sincronizada existente só troca com --force.
                if existente.strip() and existente.strip() != conteudo.strip():
                    if not force and texto_sincronizado(existente, formato):
                        continue
                # Só o campo da letra (+ tipo do formato entregue:
                # humana ou marcador monolíngue ``nenhuma``, p/ a
                # releitura pelas tags não herdar o bilinguismo do
                # outro formato): retag completo trocava tag editada
                # à mão ao completar a letra do existente.
                valores_nativa = {"LYRICS": [texto]} if formato == "lrc" else {"LYRICS_TTML": [ttml]}
                valores_nativa[f"LYRICS_TRANSLATION_KIND_{formato.upper()}"] = [
                    "humana" if bilingue else "nenhuma"
                ]
                tags_escrita.gravar_valores(caminho, valores_nativa)
                gravou = True
    if not gravou:
        if descartada:
            return {
                "success": False,
                "source": "Deezer",
                "synchronized": False,
                "descartada_sem_sincronia": True,
                "error": "letra nativa sem sincronia descartada (só sincronizada)",
            }
        return {"success": False, "source": None}
    # Entrega nova no layout: separadas separa a principal
    # intercalada; juntas não deixa campo duplicado. Alternativa
    # anterior preservada.
    try:
        hint_nativa = ""
        if bilingue and pares:
            hint_nativa = idioma_real("\n".join(tr for _ms, _linha, tr in pares if tr)) or _base_idioma(
                idioma_alvo(settings)
            )
        aplicar_layout_traducao(
            settings,
            caminho,
            entrega_nova=True,
            campos_antes=campos_antes_nativa,
            idioma_traducao_hint=hint_nativa,
        )
    except Exception:
        pass
    idioma = idioma_real(texto) or "unknown"
    if bilingue and pares:
        original = idioma_real("\n".join(linha for _ms, linha, _tr in pares if linha))
        traducao = idioma_real("\n".join(tr for _ms, _linha, tr in pares if tr)) or _base_idioma(
            idioma_alvo(settings)
        )
        if traducao and original != traducao:
            idioma = f"{original or 'unknown'}+{traducao}"
    return {
        "success": True,
        "source": "Deezer",
        "synchronized": sincronizada,
        "bilingual": bool(bilingue),
        "translation_kind": "humana" if bilingue else "",
        # Nativa não traz idioma: detecção do texto ou unknown,
        # nunca EN/PT chutado.
        "language": idioma,
        "lyrics_format": settings.lyrics_format,
        "lyrics_location": settings.lyrics_location,
        "lyrics_translation_layout": layout_traducao(settings),
    }


def _linhas_lrc_local(texto: str) -> tuple[list[tuple[int | None, str]], list[str]]:
    """Linhas ``(ms, texto)`` + cabeçalho de metadados de um LRC.

    Várias marcas na mesma linha expandem (refrão repetido); linha
    só com marca é pausa e fica; metadado ``[ti:]``/``[la:]`` etc.
    vai p/ o cabeçalho preservado, ``[offset:]`` incluso (os tempos
    crus continuam valendo com ele). Sem marca nenhuma, texto plano
    linha a linha (``ms=None``).
    """
    import re

    marca = re.compile(r"\[(\d+):(\d{2})(?:\.(\d{1,3}))?\]")
    linhas: list[tuple[int | None, str]] = []
    cabecalho: list[str] = []
    planas: list[str] = []
    tem_marca = False
    for bruta in str(texto or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        linha = bruta.strip()
        if not linha:
            continue
        marcas = list(marca.finditer(linha))
        if marcas and linha.startswith("["):
            tem_marca = True
            resto = marca.sub("", linha).strip()
            for achado in marcas:
                ms = (
                    int(achado.group(1)) * 60000
                    + int(achado.group(2)) * 1000
                    + int((achado.group(3) or "0").ljust(3, "0"))
                )
                linhas.append((ms, resto))
            continue
        if re.match(r"^\[[a-zA-Z#][^\]]*:[^\]]*\]$", linha):
            cabecalho.append(linha)
            continue
        planas.append(linha)
    if tem_marca:
        return linhas, cabecalho
    return [(None, plana) for plana in planas], cabecalho


def _sem_sincronia_palavra(texto: str) -> str:
    """Remove marcas por palavra/letra ``<mm:ss.xx>`` do LRC.

    Neutron só mostra LRC linha por linha: sincronia por palavra
    (ou por letra/sílaba, mesma marca) quebra a exibição. Sem
    ``lyrics_word_sync`` explícito, a entrega é linha por linha;
    os tempos de linha e o texto ficam, só as marcas saem.
    """
    import re

    return re.sub(r"<\d+:\d{2}(?:\.\d{1,3})?>", "", texto or "")


def _texto_visivel_linha(texto: str) -> str:
    """Texto da linha sem marcas de palavra ``<mm:ss.xx>``."""
    import re

    return " ".join(re.sub(r"<\d+:\d{2}(?:\.\d{1,3})?>", "", texto or "").split())


def _estruturada_local(
    linhas: list[tuple[int | None, str, str | None]],
    *,
    idioma_original: str = "",
    idioma_traducao: str = "",
    idioma_traducao_declarado: bool = False,
    tipo_traducao: str = "",
    traducao_completa: bool = True,
) -> Any:
    from ultra_core.letras.ttml import LetraEstruturada, LinhaLetra

    return LetraEstruturada(
        linhas=tuple(
            LinhaLetra(texto=texto, inicio_ms=ms, traducao=traducao or None)
            for ms, texto, traducao in linhas
            if texto or traducao
        ),
        idioma_original=idioma_original,
        idioma_traducao=idioma_traducao,
        tipo_traducao=tipo_traducao if any(traducao for _ms, _t, traducao in linhas) else "",
        traducao_completa=traducao_completa,
    )


def _parear_lrc_local(
    principal: str,
    traducao_separada: str = "",
    *,
    declarado_bilingue: bool = False,
    idioma_original: str = "",
    idioma_traducao: str = "",
    idioma_traducao_declarado: bool = False,
    tipo_traducao: str = "",
    manter_word_sync: bool = False,
) -> Any:
    """Estruturada de um LRC já gravado (+ campo separado, se houver).

    Bilíngue intercalada sai com original e tradução no MESMO
    timestamp (Neutron): campo separado com tempos diferentes casa
    por ordem (mesma contagem) ou pelo tempo mais próximo único, e
    a tradução entra no tempo do original; principal já intercalada
    com tempos diferentes (declarada bilíngue ou com o campo
    separado conferindo os textos) tem os pares alinhados no tempo
    do original. Pares no mesmo tempo sem declaração só viram
    tradução com prova de idioma (maioria dos tempos com par e
    segunda linha no idioma alvo) -- dueto monolíngue não vira
    tradução. Sem prova, devolve a monolíngue como está.
    """
    linhas, _cabecalho = _linhas_lrc_local(principal)
    if not manter_word_sync:
        linhas = [(ms, _sem_sincronia_palavra(texto).strip()) for ms, texto in linhas]
    uteis = [(ms, texto) for ms, texto in linhas if texto]
    if not uteis:
        return None
    sincronizada = any(ms is not None for ms, _texto in uteis)
    traducoes: list[tuple[int | None, str]] = []
    if traducao_separada.strip():
        separadas, _cab = _linhas_lrc_local(traducao_separada)
        if not manter_word_sync:
            separadas = [(ms, _sem_sincronia_palavra(texto).strip()) for ms, texto in separadas]
        traducoes = [(ms, texto) for ms, texto in separadas if texto]
    if traducoes:
        textos_traducao = [_texto_visivel_linha(texto) for _ms, texto in traducoes]
        # Principal já intercalada: os textos da tradução aparecem
        # nela; os pares são (original, tradução) em sequência, com
        # tempos iguais ou não -- alinhar no tempo do original.
        visiveis = [_texto_visivel_linha(texto) for _ms, texto in uteis]
        if all(texto in visiveis for texto in textos_traducao) and len(uteis) > len(traducoes):
            restantes = list(textos_traducao)
            pares: list[tuple[int | None, str, str | None]] = []
            for ms, texto in uteis:
                if restantes and _texto_visivel_linha(texto) == restantes[0] and pares:
                    pares[-1] = (pares[-1][0], pares[-1][1], texto)
                    restantes.pop(0)
                else:
                    pares.append((ms, texto, None))
            if not restantes and any(traducao for _ms, _t, traducao in pares):
                return _estruturada_local(
                    pares,
                    idioma_original=idioma_original,
                    idioma_traducao=idioma_traducao,
                    tipo_traducao=tipo_traducao or "humana",
                )
        # Campo separado: casa por ordem (contagem igual) ou pelo
        # tempo exato/mais próximo único de cada tradução.
        originais = uteis
        casadas: dict[int, str] = {}
        if len(traducoes) == len(originais):
            casadas = {indice: texto for indice, (_ms, texto) in enumerate(traducoes)}
        elif sincronizada:
            usados: set[int] = set()
            for ms_traducao, texto_traducao in traducoes:
                if ms_traducao is None:
                    casadas = {}
                    break
                candidatos = [
                    (abs((ms or 0) - ms_traducao), indice)
                    for indice, (ms, _texto) in enumerate(originais)
                    if ms is not None and indice not in usados
                ]
                if not candidatos:
                    casadas = {}
                    break
                distancia, indice = min(candidatos)
                if distancia > 2000:
                    casadas = {}
                    break
                usados.add(indice)
                casadas[indice] = texto_traducao
        if casadas:
            return _estruturada_local(
                [(ms, texto, casadas.get(indice)) for indice, (ms, texto) in enumerate(originais)],
                idioma_original=idioma_original,
                idioma_traducao=idioma_traducao,
                tipo_traducao=tipo_traducao or "humana",
            )
        return None  # campo não casa: ambíguo, não adivinhar
    # Sem campo separado: pares declarados ou provados por idioma.
    if sincronizada and len(uteis) >= 2:
        # Par mesmo timestamp prova o pareamento daquele trecho:
        # verso solto entre pares pode ser sem tradução (parcial)
        # ou tradução com tempo deslocado (misto) -- decide trecho
        # a trecho, com evidência, nunca no arquivo inteiro
        # (devin PR #84).
        tem_par_mesmo_tempo = any(
            uteis[i][0] is not None
            and uteis[i][0] == uteis[i + 1][0]
            and _texto_visivel_linha(uteis[i][1]) != _texto_visivel_linha(uteis[i + 1][1])
            for i in range(len(uteis) - 1)
        )
        # Corpus dos pares já alinhados prova o idioma da tradução;
        # linha candidata curta sozinha tem evidência fraca demais.
        corpus_idioma_provado = False
        if tem_par_mesmo_tempo:
            segundas_alinhadas = [
                _texto_visivel_linha(uteis[i + 1][1])
                for i in range(len(uteis) - 1)
                if uteis[i][0] is not None and uteis[i][0] == uteis[i + 1][0]
            ]
            try:
                from ultra_core.letras.mxm_traducao import MIN_EVIDENCIA_IDIOMA, detect_language

                idioma_corpus, ev_corpus = detect_language(segundas_alinhadas)
                primeiras_alinhadas = [
                    _texto_visivel_linha(uteis[i][1])
                    for i in range(len(uteis) - 1)
                    if uteis[i][0] is not None and uteis[i][0] == uteis[i + 1][0]
                ]
                idioma_primeiras, _ev_primeiras = detect_language(primeiras_alinhadas)
                if not idioma_original and idioma_primeiras:
                    idioma_original = idioma_primeiras
                if idioma_traducao_declarado:
                    # Tag gravada manda: palpite do detector não
                    # substitui es+pt por en (devin PR #84).
                    corpus_idioma_provado = True
                elif idioma_corpus and (
                    declarado_bilingue
                    or (
                        ev_corpus >= MIN_EVIDENCIA_IDIOMA
                        and idioma_primeiras
                        and idioma_primeiras != idioma_corpus
                    )
                ):
                    # Idioma real do corpus vence a preferência:
                    # sidecar es sem origem não vira campo pt; dueto
                    # monolíngue (primeiras sem idioma ou mesmo
                    # idioma) não habilita pareamento (devin PR #84).
                    idioma_traducao = idioma_corpus
                    corpus_idioma_provado = True
            except Exception:
                corpus_idioma_provado = False
        pares_tempo: list[tuple[int | None, str, str | None]] = []
        indice = 0
        total_pares = 0
        while indice < len(uteis):
            ms, texto = uteis[indice]
            if indice + 1 < len(uteis):
                ms_seguinte, texto_seguinte = uteis[indice + 1]
                mesmo_tempo = ms is not None and ms_seguinte == ms
                alternado = (
                    (declarado_bilingue or corpus_idioma_provado)
                    and ms is not None
                    and ms_seguinte is not None
                    and ms < ms_seguinte
                    and (indice + 2 >= len(uteis) or (uteis[indice + 2][0] or 0) > ms_seguinte)
                )
                if alternado and tem_par_mesmo_tempo:
                    # Misto: proximidade de tempo não prova tradução
                    # (dois versos próximos sem tradução virariam par
                    # falso, devin PR #84). Só pareia com idioma alvo
                    # detectado na segunda linha e não no original;
                    # inconclusivo mantém os tempos originais.
                    idioma_provado = False
                    if idioma_traducao:
                        try:
                            from ultra_core.letras.mxm_traducao import (
                                MIN_EVIDENCIA_IDIOMA,
                                detect_language,
                                is_vocable_only,
                            )

                            # Vocalização («Na na») pontua no idioma
                            # alvo sem ser tradução (devin PR #84).
                            if is_vocable_only(_texto_visivel_linha(texto_seguinte)):
                                raise ValueError("vocalização não é tradução")
                            idioma_segunda, evidencia = detect_language(
                                [_texto_visivel_linha(texto_seguinte)]
                            )
                            idioma_primeira, _ev = detect_language([_texto_visivel_linha(texto)])
                            alvo_idioma = idioma_traducao.split("-")[0].lower()
                            idioma_provado = bool(
                                idioma_segunda == alvo_idioma
                                and (
                                    evidencia >= MIN_EVIDENCIA_IDIOMA
                                    or (corpus_idioma_provado and evidencia > 0)
                                )
                                and idioma_primeira != alvo_idioma
                            )
                        except Exception:
                            idioma_provado = False
                    alternado = idioma_provado
                if (mesmo_tempo or alternado) and _texto_visivel_linha(texto) != _texto_visivel_linha(
                    texto_seguinte
                ):
                    pares_tempo.append((ms, texto, texto_seguinte))
                    total_pares += 1
                    indice += 2
                    continue
            pares_tempo.append((ms, texto, None))
            indice += 1
        if total_pares:
            maioria = total_pares * 5 >= len(pares_tempo) * 3
            provado = declarado_bilingue and (maioria or tem_par_mesmo_tempo)
            if not provado and maioria and idioma_traducao:
                originais_texto = [texto for _ms, texto, traducao in pares_tempo if traducao]
                traducoes_texto = [str(traducao) for _ms, _texto, traducao in pares_tempo if traducao]
                try:
                    from ultra_core.letras.mxm_traducao import (
                        MIN_EVIDENCIA_IDIOMA,
                        detect_language,
                    )

                    idioma_segunda, evidencia = detect_language(
                        [_texto_visivel_linha(texto) for texto in traducoes_texto]
                    )
                    idioma_primeira, _ev = detect_language(
                        [_texto_visivel_linha(texto) for texto in originais_texto]
                    )
                    alvo = idioma_traducao.split("-")[0].lower()
                    provado = bool(
                        idioma_segunda == alvo
                        and evidencia >= MIN_EVIDENCIA_IDIOMA
                        and idioma_primeira != alvo
                    )
                except Exception:
                    provado = False
            if provado:
                return _estruturada_local(
                    pares_tempo,
                    idioma_original=idioma_original,
                    idioma_traducao=idioma_traducao,
                    tipo_traducao=tipo_traducao or "humana",
                )
            if maioria or total_pares >= 2:
                # Pares sem prova (dueto?): ficam marcados
                # incompletos p/ quem chama promover só se os
                # originais casarem com uma saída monolíngue da
                # faixa; sem promoção, não viram tradução.
                return _estruturada_local(
                    pares_tempo,
                    idioma_original=idioma_original,
                    idioma_traducao=idioma_traducao,
                    traducao_completa=False,
                )
    return _estruturada_local(
        [(ms, texto, None) for ms, texto in uteis],
        idioma_original=idioma_original,
    )


def converter_letra_local(
    settings: Settings,
    caminho: str,
    *,
    force: bool = False,
    somente_melhor: bool = False,
    simular: bool = False,
    upgrade_plain_local: bool = True,
) -> dict[str, Any]:
    """Converte/completa a letra já gravada, sem rede, na matriz atual.

    Fontes locais: LRC embutida (+ campo separado ``LYRICS-<LANG>``),
    sidecar ``.lrc``, TTML embutido e sidecar ``.ttml``. Destinos são
    só os da matriz ``lyrics_format`` x ``lyrics_location``: saída
    ausente é completada da melhor fonte local (bilíngue vence
    monolíngue; no padrão LRC, TTML existente não conta como saída
    LRC pronta -- converte p/ LRC intercalada mesmo timestamp),
    monolíngue presente sobe p/ bilíngue local sem rebaixar, e com
    ``force`` tempos diferentes do par são alinhados no tempo do
    original. ``somente_melhor`` limita a completar/subir (sem
    realinhar o que já está bilíngue). Fora da matriz nada é
    apagado nem tocado (campo separado, TTML e sidecar ficam);
    vazio nunca apaga; fonte sem sincronia nunca gera saída nova
    (plain existente fica intacta sem sincronizada). Devolve
    ``alterada`` e o estado
    bilíngue/sincronizado da fonte usada.
    """
    import re

    if not settings.lyrics or not os.path.isfile(caminho):
        return {"success": False, "alterada": False, "source": None}
    from deezer_dl.biblioteca.local import _tags, letra_embutida

    tags = _tags(caminho)
    origem = origem_letra_registrada(caminho)
    nivel_origem = nivel_origem_registrada(origem, "ambos", "ambos")
    idioma_tag = (tags.get("lyrics_lang") or [""])[0].strip().lower()
    idioma_original = idioma_tag.split("+")[0].split("-")[0] if idioma_tag else ""
    idioma_traducao_tag = idioma_tag.split("+")[1].split("-")[0] if "+" in idioma_tag else ""
    # Tipo/declaração por formato: TTML bilíngue não classifica o
    # LRC monolíngue (tipo ``nenhuma`` no LRC) como bilíngue, nem o
    # contrário (devin PR #84). Marca global (LYRICS_BILINGUAL/
    # LYRICS_LANG com +) só vale p/ formato sem tipo próprio.
    tipo_por_formato: dict[str, str] = {}
    for formato_tipo in ("lrc", "ttml"):
        valores_tipo = tags.get(f"lyrics_translation_kind_{formato_tipo}") or []
        tipo_por_formato[formato_tipo] = valores_tipo[0].strip().lower() if valores_tipo else ""
    declarado_global = bool((tags.get("lyrics_bilingual") or [""])[0] == "1" or "+" in idioma_tag)

    def _declarado(formato: str, local: str) -> bool:
        nivel_combo = nivel_origem_registrada(origem, formato, local)
        if nivel_combo is not None and nivel_combo[2]:
            return True
        tipo_formato = tipo_por_formato.get(formato, "")
        if tipo_formato in ("humana", "automatica", "automática"):
            return True
        if tipo_formato == "nenhuma":
            return False
        return declarado_global

    def _tipo(formato: str) -> str:
        tipo_formato = tipo_por_formato.get(formato, "")
        return tipo_formato if tipo_formato in ("humana", "automatica", "automática") else ""

    alvo = idioma_alvo(settings) or idioma_traducao_tag

    # Pareamento da letra já gravada usa o idioma dela (LYRICS_LANG),
    # não a preferência de busca: en+es alinha mesmo com alvo pt
    # (devin PR #84). Busca nova continua na preferência.
    def _idioma_local(formato: str, local: str) -> str:
        # Idioma gravado vale p/ a saída registrada bilíngue; fonte
        # externa sem registro usa a preferência (devin PR #84).
        nivel_combo = nivel_origem_registrada(origem, formato, local)
        if idioma_traducao_tag and (local == "embutida" or (nivel_combo is not None and nivel_combo[2])):
            return idioma_traducao_tag
        return alvo

    campos_separados = {
        chave: valores[0]
        for chave, valores in tags.items()
        if re.fullmatch(r"lyrics-[a-z]{2,3}(?:-[a-z]{2,})?", chave) and valores and valores[0].strip()
    }
    campo_separado = ""
    idioma_campo = ""
    for chave, valor in campos_separados.items():
        idioma_campo = chave.removeprefix("lyrics-").split("-")[0]
        if not alvo or idioma_campo == alvo.split("-")[0]:
            campo_separado = valor
            break
    if not campo_separado and campos_separados:
        chave, campo_separado = next(iter(campos_separados.items()))
        idioma_campo = chave.removeprefix("lyrics-").split("-")[0]

    def _ler_sidecar(formato: str) -> str:
        destino = os.path.splitext(caminho)[0] + f".{formato}"
        if os.path.isfile(destino):
            if formato == "ttml":
                return _ler_ttml_arquivo(destino)
            try:
                with open(destino, encoding="utf-8", errors="replace") as fh:
                    return fh.read()
            except OSError:
                return ""
        return ""

    embutida = letra_embutida(caminho)
    sidecar_lrc = _ler_sidecar("lrc")
    ttml_embutido = (tags.get("lyrics_ttml") or [""])[0]
    sidecar_ttml = _ler_sidecar("ttml")

    textos_mono: list[list[str]] = []
    for texto_mono in (embutida, sidecar_lrc):
        linhas_mono, _cab_mono = _linhas_lrc_local(texto_mono)
        # Vários tempos agrupados na linha do refrão: ordem da
        # música (cronológica), não a física do arquivo.
        linhas_mono.sort(key=lambda item: (item[0] is None, item[0] or 0))
        textos_mono.append([_texto_visivel_linha(t) for _ms, t in linhas_mono if t])

    def _parear_com_promocao(
        texto: str, campo: str = "", *, mono_outro: list[str] | None = None, **kwargs: Any
    ) -> Any:
        estruturada = _parear_lrc_local(texto, campo, **kwargs)
        if (
            estruturada is not None
            and estruturada.tem_traducao
            and not estruturada.bilingue
            and not kwargs.get("declarado_bilingue")
        ):
            originais = [_texto_visivel_linha(linha.texto) for linha in estruturada.linhas if linha.texto]
            originais_pares = [
                _texto_visivel_linha(linha.texto)
                for linha in estruturada.linhas
                if linha.texto and linha.traducao
            ]
            mono_ref = [mono_outro] if mono_outro else []

            def _subsequencia(agulhas: list[str], palheiro: list[str]) -> bool:
                resto = iter(palheiro)
                return all(any(texto == candidato for candidato in resto) for texto in agulhas)

            if mono_ref and (
                originais in mono_ref or (originais_pares and _subsequencia(originais_pares, mono_ref[0]))
            ):
                # Originais são os da saída monolíngue: segunda
                # linha é tradução (não dueto); re-pareia declarado
                # p/ alinhar deslocados e rotular o idioma real.
                kwargs["declarado_bilingue"] = True
                if estruturada.idioma_traducao:
                    kwargs["idioma_traducao"] = estruturada.idioma_traducao
                estruturada = _parear_lrc_local(texto, campo, **kwargs)
        return estruturada

    fontes: list[tuple[int, Any, str]] = []  # (preferência, estruturada, descrição)

    def _registrar(preferencia: int, estruturada: Any, descricao: str) -> None:
        if estruturada is None or not any(linha.texto for linha in estruturada.linhas):
            return
        if not estruturada.sincronizada:
            return
        fontes.append((preferencia, estruturada, descricao))

    # LRC é a referência no padrão; TTML só vence monolíngue LRC se
    # for bilíngue (a ordenação abaixo põe bilíngue primeiro).
    _registrar(
        0,
        _parear_com_promocao(
            embutida,
            campo_separado,
            mono_outro=textos_mono[1],
            declarado_bilingue=_declarado("lrc", "embutida"),
            idioma_original=idioma_original,
            idioma_traducao=idioma_campo or _idioma_local("lrc", "embutida"),
            idioma_traducao_declarado=bool(idioma_campo or idioma_traducao_tag),
            tipo_traducao=_tipo("lrc"),
            manter_word_sync=settings.lyrics_word_sync,
        )
        if embutida.strip()
        else None,
        "embutida",
    )
    _registrar(
        1,
        _parear_com_promocao(
            sidecar_lrc,
            mono_outro=textos_mono[0],
            declarado_bilingue=_declarado("lrc", "arquivo"),
            idioma_original=idioma_original,
            idioma_traducao=_idioma_local("lrc", "arquivo"),
            idioma_traducao_declarado=bool(
                idioma_traducao_tag
                and (nivel_origem_registrada(origem, "lrc", "arquivo") or (0, "", False))[2]
            ),
            tipo_traducao=_tipo("lrc"),
            manter_word_sync=settings.lyrics_word_sync,
        )
        if sidecar_lrc.strip()
        else None,
        "sidecar .lrc",
    )
    for preferencia, texto_ttml, descricao in (
        (2, ttml_embutido, "TTML embutido"),
        (3, sidecar_ttml, "sidecar .ttml"),
    ):
        if texto_ttml.strip():
            try:
                from ultra_core.letras.ttml import letra_de_ttml

                _registrar(
                    preferencia,
                    letra_de_ttml(texto_ttml, idioma_traducao=alvo, tipo_traducao=_tipo("ttml")),
                    descricao,
                )
            except Exception:
                pass
    if not fontes:
        return {"success": False, "alterada": False, "source": None}
    # Pares sem prova de idioma promovem quando os originais são
    # exatamente os de uma saída monolíngue da faixa (sidecar
    # bilíngue x embutida monolíngue): a segunda linha é tradução,
    # não dueto. Sem esse casamento, continua sem virar tradução.
    promovidas: list[tuple[int, Any, str]] = []
    for preferencia, estruturada, descricao in fontes:
        if estruturada.tem_traducao and not estruturada.bilingue:
            originais = [_texto_visivel_linha(linha.texto) for linha in estruturada.linhas if linha.texto]
            mono_outro = (
                textos_mono[0]
                if descricao == "sidecar .lrc"
                else textos_mono[1]
                if descricao == "embutida"
                else []
            )
            if mono_outro and originais == mono_outro:
                import dataclasses

                estruturada = dataclasses.replace(
                    estruturada,
                    traducao_completa=True,
                    idioma_traducao=estruturada.idioma_traducao or alvo,
                    tipo_traducao=_tipo("lrc") or "humana",
                )
        promovidas.append((preferencia, estruturada, descricao))
    fontes = promovidas
    # Bilíngue primeiro, sincronizada primeiro; depois a preferência
    # da fonte (LRC antes de TTML no padrão e no explícito lrc;
    # TTML antes quando o formato pedido é só ttml).
    if settings.lyrics_format == "ttml":
        fontes.sort(
            key=lambda item: (
                not item[1].bilingue,
                not item[1].sincronizada,
                item[1].tem_traducao and not item[1].bilingue,
                -item[0],
            )
        )
    else:
        fontes.sort(
            key=lambda item: (
                not item[1].bilingue,
                not item[1].sincronizada,
                item[1].tem_traducao and not item[1].bilingue,
                item[0],
            )
        )
    _pref, melhor, descricao_fonte = fontes[0]
    if not settings.lyrics_word_sync:
        # TTML/LRC de origem word-by-word entrega linha por linha;
        # tradução segue na linha original (mesmo timestamp/begin).
        melhor = _estruturada_sem_palavras(melhor)

    from ultra_core.letras.ttml import renderizar_ttml

    # Render próprio: pares ainda sem prova preservam a segunda
    # linha (texto_principal_lrc a omitiria por não ser bilíngue
    # provada); bilíngue sai intercalada no mesmo timestamp.
    linhas_lrc: list[str] = []
    for linha in melhor.linhas:
        if not linha.texto and not linha.traducao:
            continue
        marca = ""
        if linha.inicio_ms is not None:
            minutos, resto = divmod(max(0, linha.inicio_ms), 60000)
            marca = f"[{minutos:02d}:{resto / 1000:06.3f}]"
        if linha.texto:
            linhas_lrc.append(f"{marca}{linha.texto}")
        if linha.traducao:
            linhas_lrc.append(f"{marca}{linha.traducao}")
    # Pausas (timestamp sem texto) e cabeçalho -- inclusive
    # [offset:], que ajusta os tempos brutos -- vêm da fonte LRC
    # que gerou o conteúdo; descartar mudaria tempo/exibição
    # (devin PR #84). Fonte TTML não herda offset de LRC alheio.
    texto_fonte_lrc = {"embutida": embutida, "sidecar .lrc": sidecar_lrc}.get(descricao_fonte, "")
    if texto_fonte_lrc:
        linhas_fonte, cabecalho = _linhas_lrc_local(texto_fonte_lrc)
        pausas = sorted(
            ms for ms, texto_pausa in linhas_fonte if ms is not None and not _texto_visivel_linha(texto_pausa)
        )
        for ms_pausa in pausas:
            minutos, resto = divmod(max(0, ms_pausa), 60000)
            marca_pausa = f"[{minutos:02d}:{resto / 1000:06.3f}]"
            if marca_pausa not in linhas_lrc:
                posicao = next(
                    (
                        i
                        for i, linha_lrc in enumerate(linhas_lrc)
                        if linha_lrc.startswith("[")
                        and _linhas_lrc_local(linha_lrc)[0]
                        and (_linhas_lrc_local(linha_lrc)[0][0][0] or 0) > ms_pausa
                    ),
                    len(linhas_lrc),
                )
                linhas_lrc.insert(posicao, marca_pausa)
    else:
        cabecalho = []
    texto_lrc = "\n".join(linhas_lrc)
    if not texto_lrc.strip():
        return {"success": False, "alterada": False, "source": None}
    if cabecalho:
        texto_lrc = "\n".join([*cabecalho, texto_lrc])
    texto_ttml = ""
    if settings.lyrics_format in ("ttml", "ambos"):
        fonte_ttml = {"TTML embutido": ttml_embutido, "sidecar .ttml": sidecar_ttml}.get(descricao_fonte, "")
        traducoes = [linha.traducao for linha in melhor.linhas if linha.traducao]
        if fonte_ttml and all(traducao in fonte_ttml for traducao in traducoes):
            # TTML -> TTML copia o XML da fonte (só achata spans se
            # linha por linha): traduções fora do alvo e metadados
            # não somem ao completar a outra saída.
            texto_ttml = (
                _ttml_declaracao_utf8(fonte_ttml)
                if settings.lyrics_word_sync
                else _ttml_sem_palavras(fonte_ttml, alvo)
            )
        else:
            try:
                texto_ttml = renderizar_ttml(melhor)
            except Exception:
                texto_ttml = ""

    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    atuais = {
        ("lrc", "embutida"): embutida,
        ("lrc", "arquivo"): sidecar_lrc,
        ("ttml", "embutida"): ttml_embutido,
        ("ttml", "arquivo"): sidecar_ttml,
    }
    layout = layout_traducao(settings)
    texto_lrc_original = (
        _render_pares_lrc(melhor, "original", texto_fonte_lrc or embutida) if melhor.bilingue else texto_lrc
    )
    alteracoes: list[tuple[str, str, str]] = []  # (formato, local, conteúdo)
    for formato in formatos:
        conteudo_base = texto_lrc if formato == "lrc" else texto_ttml
        if not conteudo_base.strip():
            continue
        if not texto_sincronizado(conteudo_base, formato):
            continue
        for local in locais:
            # Separadas muda só a tag LRC embutida; sidecar/TTML
            # seguem a matriz sem duplicar a tradução.
            conteudo = (
                texto_lrc_original
                if layout == "separadas" and formato == "lrc" and local == "embutida"
                else conteudo_base
            )
            atual = atuais[(formato, local)]
            if not atual.strip():
                # Ausente: completa da fonte local. Em somente_melhor
                # (antes da rede), monolíngue só completa derivado
                # de saída presente na matriz; fonte fora da matriz
                # monolíngue espera a candidata da rede primeiro.
                if melhor.tem_traducao and not melhor.bilingue:
                    # Pares sem prova (dueto?) não completam saída
                    # ausente como se fossem tradução.
                    continue
                if somente_melhor and not melhor.bilingue:
                    # Antes da rede só bilíngue local completa/sobe:
                    # derivado monolíngue (ou plano) não preempta
                    # candidata bilíngue/sincronizada da busca; ele
                    # entra depois, se ela não servir.
                    continue
                alteracoes.append((formato, local, conteudo))
                continue
            if not texto_sincronizado(atual, formato):
                # Plain existente (embutida/sidecar/TTML sem tempos)
                # sobe com segurança p/ a sincronizada local válida;
                # sem fonte sincronizada, nem chega aqui e fica intacta.
                # Antes da rede, monolíngue local não preempta candidata
                # bilíngue: completar_letra desliga aqui e religa depois.
                if somente_melhor and not melhor.bilingue and not upgrade_plain_local:
                    continue
                if atual.strip() != conteudo.strip():
                    alteracoes.append((formato, local, conteudo))
                continue
            if formato == "ttml":
                if not settings.lyrics_word_sync:
                    limpo_ttml = _ttml_sem_palavras(atual, alvo)
                    if limpo_ttml != atual:
                        alteracoes.append((formato, local, limpo_ttml))
                continue  # TTML sincronizado presente não é reescrito
            # Bilíngue atual é a intercalada no próprio texto:
            # campo separado ao lado de principal monolíngue é
            # justamente o que falta intercalar, não prova de
            # saída pronta.
            atual_estruturada = _parear_lrc_local(
                atual,
                "",
                declarado_bilingue=_declarado(formato, local),
                idioma_original=idioma_original,
                idioma_traducao=(idioma_campo if local == "embutida" else "")
                or _idioma_local(formato, local),
                idioma_traducao_declarado=bool(
                    (idioma_campo and local == "embutida")
                    or (
                        idioma_traducao_tag
                        and (
                            local == "embutida"
                            or (nivel_origem_registrada(origem, formato, local) or (0, "", False))[2]
                        )
                    )
                ),
                tipo_traducao=_tipo(formato),
                manter_word_sync=settings.lyrics_word_sync,
            )
            atual_bilingue = bool(atual_estruturada is not None and atual_estruturada.bilingue)
            # Campo que não casa com a tradução da fonte não faz a
            # saída completa: a tradução válida ainda é importada
            # (devin PR #100), preservando o campo incompatível.
            campo_compativel = any(
                _campo_exato(valor_campo, melhor, settings.lyrics_word_sync, atual)
                for valor_campo in campos_separados.values()
            )
            if (
                layout == "separadas"
                and local == "embutida"
                and melhor.bilingue
                and campo_compativel
                and _comparavel_lrc(atual, settings.lyrics_word_sync)
                == _comparavel_lrc(texto_lrc_original, settings.lyrics_word_sync)
            ):
                # Principal só original + campo tradução: já
                # separadas, completa -- não intercalar nem rebuscar.
                atual_bilingue = True
            if not settings.lyrics_word_sync and _sem_sincronia_palavra(atual) != atual:
                # Existente com sincronia por palavra/letra: Neutron
                # só linha por linha -- conversão/--force entrega a
                # mesma letra sem as marcas (tempos de linha e par
                # original/tradução no mesmo timestamp ficam). Só
                # quando o conteúdo é o mesmo (ou subida bilíngue):
                # fonte local diferente não troca a saída à toa.
                linhas_atuais_ws, _cab_ws = _linhas_lrc_local(atual)
                linhas_novas_ws, _cab2_ws = _linhas_lrc_local(conteudo)
                mesmos_textos = [
                    _texto_visivel_linha(t) for _ms, t in linhas_atuais_ws if _texto_visivel_linha(t)
                ] == [_texto_visivel_linha(t) for _ms, t in linhas_novas_ws if _texto_visivel_linha(t)]
                if mesmos_textos or (melhor.bilingue and not atual_bilingue):
                    # Mesmos tempos de linha: limpa o próprio atual
                    # (pausa/cabeçalho/tempos ficam); subida ou
                    # realinhamento usa o conteúdo convertido.
                    # Mesmos textos: limpa o próprio atual,
                    # preservando tempos/offset dele (fonte TTML
                    # com tempos diferentes não sobrescreve).
                    # Deslocado é no próprio destino: tradução
                    # fora do tempo do verso dele (fonte com
                    # tempos diferentes não é desalinhamento).
                    pares_atual = [
                        (linha.inicio_ms, _texto_visivel_linha(texto_par))
                        for linha in (atual_estruturada.linhas if atual_estruturada else [])
                        for texto_par in (linha.texto, linha.traducao)
                        if texto_par
                    ]
                    realinhar = (
                        force
                        and not somente_melhor
                        and melhor.bilingue
                        and atual_bilingue
                        and pares_atual
                        != [
                            (ms, _texto_visivel_linha(t))
                            for ms, t in linhas_atuais_ws
                            if _texto_visivel_linha(t)
                        ]
                    )
                    if realinhar:
                        # --force alinha tradução deslocada no
                        # tempo do original, preservando offset.
                        limpo = conteudo
                        offset = next((linha for linha in _cab_ws if linha.startswith("[offset:")), "")
                        if offset and "[offset:" not in limpo:
                            limpo = offset + "\n" + limpo
                    else:
                        limpo = _sem_sincronia_palavra(atual) if mesmos_textos else conteudo
                    alteracoes.append((formato, local, limpo))
                    continue
            if melhor.bilingue and not atual_bilingue:
                # Monolíngue presente sobe p/ bilíngue local, sem
                # rebaixar. Já intercalada com os mesmos textos e
                # tempos (só sem declaração) não regrava.
                linhas_atuais, _cab = _linhas_lrc_local(atual)
                linhas_novas, _cab2 = _linhas_lrc_local(conteudo)
                mesmos_versos = [(ms, _texto_visivel_linha(t)) for ms, t in linhas_atuais if t] == [
                    (ms, _texto_visivel_linha(t)) for ms, t in linhas_novas if t
                ]
                if not mesmos_versos or (
                    # Separadas: principal já só original, mas o
                    # campo da tradução ainda falta -- completa.
                    layout == "separadas"
                    and formato == "lrc"
                    and local == "embutida"
                    and not campo_compativel
                ):
                    if mesmos_versos and layout == "separadas":
                        # Só falta o campo: principal preservada
                        # (cabeçalho/offset/marcas dela não somem);
                        # word-sync da fonte entra sob o cabeçalho
                        # atual quando ela traz marcas novas
                        # (devin PR #100).
                        if settings.lyrics_word_sync:
                            # Mescla por verso: marca nova entra
                            # só onde falta; marca existente e
                            # cabeçalho/offset atuais ficam.
                            # Casa por timestamp+texto visível:
                            # pausa só num lado não desalinha nem
                            # apaga verso (devin PR #100).
                            novas_por_verso: dict[tuple[int | None, str], list[str]] = {}
                            for ms_novo, texto_novo in linhas_novas:
                                if _texto_visivel_linha(texto_novo):
                                    novas_por_verso.setdefault(
                                        (ms_novo, _texto_visivel_linha(texto_novo)), []
                                    ).append(texto_novo)
                            mescladas = []
                            for ms_atual, texto_atual in linhas_atuais:
                                escolhido = texto_atual
                                candidatos = novas_por_verso.get(
                                    (ms_atual, _texto_visivel_linha(texto_atual)), []
                                )
                                texto_novo = candidatos.pop(0) if candidatos else ""
                                if "<" not in texto_atual and "<" in texto_novo:
                                    escolhido = texto_novo
                                if ms_atual is None:
                                    mescladas.append(escolhido)
                                else:
                                    minutos, resto = divmod(max(0, ms_atual), 60000)
                                    mescladas.append(f"[{minutos:02d}:{resto / 1000:06.3f}]{escolhido}")
                            conteudo_final = "\n".join([*_cab, *mescladas])
                        else:
                            conteudo_final = atual
                    else:
                        conteudo_final = conteudo
                    alteracoes.append((formato, local, conteudo_final))
            elif force and not somente_melhor and melhor.bilingue and atual_bilingue:
                # Tempos diferentes do par: realinha no tempo do
                # original só se o conteúdo é o mesmo par.
                linhas_atuais, _cab = _linhas_lrc_local(atual)
                linhas_novas, _cab2 = _linhas_lrc_local(conteudo)
                textos_atuais = [_texto_visivel_linha(t) for _ms, t in linhas_atuais if t]
                textos_novos = [_texto_visivel_linha(t) for _ms, t in linhas_novas if t]
                if textos_atuais == textos_novos and linhas_atuais != linhas_novas:
                    alteracoes.append((formato, local, conteudo))
    if not alteracoes:
        # Sem saída p/ converter, o force ainda migra o layout
        # (juntas remove duplicata exata; separadas separa a
        # principal), preservando alternativa/outro idioma.
        if force and aplicar_layout_traducao(settings, caminho, force=True, simular=simular):
            fonte_migracao = (
                nivel_origem[1] if nivel_origem is not None else origem.split("·")[0].split("(")[0].strip()
            )
            idioma_migracao = ""
            if melhor.bilingue:
                traducao_idioma = melhor.idioma_traducao or idioma_campo or alvo
                if traducao_idioma:
                    idioma_migracao = (
                        f"{melhor.idioma_original or idioma_original or 'unknown'}+{traducao_idioma}"
                    )
            return {
                "success": True,
                "alterada": True,
                "source": fonte_migracao or "local",
                "synchronized": bool(melhor.sincronizada),
                "bilingual": bool(melhor.bilingue),
                "translation_kind": (melhor.tipo_traducao or "humana") if melhor.bilingue else "",
                "language": idioma_migracao or idioma_original or "unknown",
                "lyrics_format": settings.lyrics_format,
                "lyrics_location": settings.lyrics_location,
                "lyrics_translation_layout": layout,
                "conversao_local": descricao_fonte,
                "saidas_convertidas": ["lrc/embutida"],
            }
        return {
            "success": False,
            "alterada": False,
            "source": None,
            "bilingual": bool(melhor.bilingue),
            "synchronized": bool(melhor.sincronizada),
        }
    if not simular:
        valores: dict[str, list[str]] = {}
        for formato, local, conteudo in alteracoes:
            if local == "arquivo":
                destino = os.path.splitext(caminho)[0] + f".{formato}"
                with open(destino, "w", encoding="utf-8") as fh:
                    fh.write(conteudo.rstrip("\n") + "\n")
            else:
                chave = "LYRICS" if formato == "lrc" else "LYRICS_TTML"
                valores[chave] = [conteudo]
                valores[f"LYRICS_TRANSLATION_KIND_{formato.upper()}"] = [
                    (melhor.tipo_traducao or "humana") if melhor.bilingue else "nenhuma"
                ]
        # Campo separado só em separadas: juntas não cria duplicata.
        # Alternativa existente fica e a tradução entra como valor
        # a mais (multivalor), nunca apagando a alternativa.
        if (
            layout == "separadas"
            and melhor.bilingue
            and "lrc" in formatos
            and "embutida" in locais
            and (force or any(f == "lrc" and loc == "embutida" for f, loc, _c in alteracoes))
        ):
            campo_novo = melhor.campo_traducao
            if not campo_novo and (idioma_campo or alvo):
                campo_novo = f"LYRICS-{(idioma_campo or alvo).split('-')[0].upper()}"
            # Referência é a principal final: offset dela vale
            # também p/ o campo, tempos efetivos alinhados.
            principal_final = (valores.get("LYRICS") or [embutida])[0]
            texto_traducao = _render_pares_lrc(melhor, "traducao", principal_final)
            if campo_novo and texto_traducao:
                existentes_campo = _campos_traducao(tags).get(campo_novo, [])
                if not any(
                    _campo_exato(v, melhor, settings.lyrics_word_sync, principal_final)
                    for v in existentes_campo
                ):
                    valores[campo_novo] = [*existentes_campo, texto_traducao]
        if valores:
            from deezer_dl.tags.escrita import gravar_valores

            gravar_valores(caminho, valores)
        # Force migra o restante do estado (duplicata exata em
        # juntas; principal juntas em separadas) sem tocar
        # alternativa/outro idioma/multivalor restante.
        if force:
            aplicar_layout_traducao(settings, caminho, force=True)
    fonte_registrada = (
        nivel_origem[1] if nivel_origem is not None else origem.split("·")[0].split("(")[0].strip()
    )
    idioma = ""
    if melhor.bilingue:
        original_idioma = melhor.idioma_original or idioma_original
        traducao_idioma = (melhor.idioma_traducao or idioma_campo or alvo).split("-")[0]
        if traducao_idioma:
            idioma = f"{original_idioma or 'unknown'}+{traducao_idioma}"
    return {
        "success": True,
        "alterada": True,
        "source": fonte_registrada or "local",
        "synchronized": bool(melhor.sincronizada),
        "bilingual": bool(melhor.bilingue),
        "translation_kind": (melhor.tipo_traducao or "humana") if melhor.bilingue else "",
        "language": idioma or idioma_original or "unknown",
        "lyrics_format": settings.lyrics_format,
        "lyrics_location": settings.lyrics_location,
        "lyrics_translation_layout": layout,
        "conversao_local": descricao_fonte,
        "saidas_convertidas": [f"{formato}/{local}" for formato, local, _c in alteracoes],
    }


def completar_letra(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    cliente: Any = None,
    etapa: Callable[[str], None] | None = None,
    force: bool = False,
    engine: Any = None,
    prefetch: dict[str, Any] | None = None,
    cancelar: Any = None,
) -> dict[str, Any]:
    """Completa faltantes e sobe letra sem sincronia p/ sincronizada.

    Alvos: saída ausente sempre; sincronizada monolíngue de provedor
    registrado busca bilíngue estritamente melhor sem ``--force``
    (sem bilíngue melhor, preservada sem loop); saída sem sincronia
    (plana/metadata, de provedor ou manual) sempre busca upgrade --
    só substitui se achar sincronizada válida no mesmo
    formato/local; sem ela, a existente fica intacta (nunca apaga
    nem rebaixa). Sincronizada boa nunca regride. Busca exige
    resultado sincronizado (descarta sem publicar o resto) e nada
    sem sincronia grava, nem em saída ausente, mesmo com
    ``only_synced_lyrics=false`` legado. ``force`` rebusca tudo com
    a config atual e sobrescreve
    com nível igual ou melhor (Deezer traduzido troca a externa
    traduzida), mas nunca rebaixa: sem candidata válida melhor
    ou igual, a existente traduzida fica intacta. Prioridade:
    Deezer tradução humana > provedor externo tradução humana >
    Deezer sincronizada sem tradução > outros sincronizados sem
    tradução > Google por último. Devolve
    ``alterada``/``ja_completa``/
    ``sincronizada`` (estado final de todas as saídas) além do
    resultado do motor.
    """
    if not settings.lyrics:
        return {"success": False, "source": None, "error": "letras desligadas"}
    import dataclasses

    quer_sync = True  # regra absoluta
    origem_registrada = origem_letra_registrada(caminho)

    def alvos_de(
        saidas: list[dict[str, Any]], origem: str | None = None
    ) -> list[tuple[str, str, bool, int | None]]:
        """(formato, local, exigir_sincronizada, nível máximo) agora.

        Nível máximo só no upgrade monolíngue -> bilíngue sem
        ``--force``: candidata precisa ser bilíngue e de nível
        estritamente menor que o da existente registrada.
        """
        upgrades = (
            {}
            if force
            else {
                (formato, local): nivel
                for formato, local, nivel in alvos_upgrade_bilingue(
                    settings,
                    caminho,
                    saidas=saidas,
                    origem=origem_registrada if origem is None else origem,
                )
            }
        )
        alvos: list[tuple[str, str, bool, int | None]] = []
        for saida in saidas:
            if force:
                alvos.append((saida["formato"], saida["local"], True, None))
            elif not saida["existe"]:
                alvos.append((saida["formato"], saida["local"], True, None))
            elif (saida["formato"], saida["local"]) in upgrades:
                alvos.append(
                    (
                        saida["formato"],
                        saida["local"],
                        True,
                        upgrades[(saida["formato"], saida["local"])],
                    )
                )
            elif quer_sync and not saida["sincronizada"]:
                # Plana/metadata/manual: upgrade só com sincronizada
                # válida (exigir=True descarta o resto sem publicar);
                # sem ela, a existente permanece como está.
                alvos.append((saida["formato"], saida["local"], True, None))
        return alvos

    saidas_antes = saidas_letra(settings, caminho)
    alvos = alvos_de(saidas_antes)
    # Conversão local antes da rede, só p/ completar/subir: sidecar
    # .lrc bilíngue, TTML (embutido/arquivo) e campo separado já
    # gravados completam a matriz e monolíngue sobe p/ bilíngue
    # mesmo timestamp sem buscar de novo. Com --force a candidata
    # nova é tentada primeiro; a conversão local entra depois, se
    # ela não servir (abaixo).
    conversao_previa: dict[str, Any] = {"alterada": False}
    if not force:
        try:
            conversao_previa = converter_letra_local(
                settings, caminho, somente_melhor=True, upgrade_plain_local=False
            )
        except Exception:
            conversao_previa = {"alterada": False}
        if conversao_previa.get("alterada"):
            saidas_antes = saidas_letra(settings, caminho)
            alvos = alvos_de(saidas_antes)
            if not alvos:
                if etapa is not None:
                    fonte = conversao_previa.get("source") or "provedor"
                    sincronia = "sincronizada" if conversao_previa.get("synchronized") else "sem-sync"
                    traducao = "|traducao" if conversao_previa.get("bilingual") else ""
                    etapa(f"letra: {fonte}|{sincronia}{traducao}")
                return {
                    **conversao_previa,
                    "success": True,
                    "ja_completa": True,
                    "alterada": True,
                    "synchronized": all(s["sincronizada"] for s in saidas_antes),
                    "upgrade_bilingue": False,
                    "somente_upgrade_bilingue": False,
                    "upgrade_sem_melhor": False,
                    "origem_mesclada": (
                        mesclar_origem_letra(origem_registrada, origem_letra(conversao_previa))
                        if origem_registrada
                        else origem_letra(conversao_previa)
                    ),
                }
    if not alvos:
        return {
            "success": True,
            "source": None,
            "ja_completa": True,
            "alterada": False,
            "synchronized": all(s["sincronizada"] for s in saidas_antes),
            "upgrade_bilingue": False,
            "somente_upgrade_bilingue": False,
            "upgrade_sem_melhor": False,
        }
    total_saidas = len(saidas_antes)

    # Etapa final uma vez só: matriz parcial (várias saídas alvo)
    # emitia "Letra: provedor" por saída gravada -- linha repetida
    # no terminal e tela repetida no Atalho. As chamadas internas
    # registram; quem emite é o fim, com o provedor do resultado.
    def _etapa_unica(texto: str) -> None:
        # Final (letra: PROVEDOR|...) sai uma vez no fim; o evento
        # transitório do provedor atual (letra:buscando:...) passa
        # na hora, p/ demora longa dizer onde está.
        if etapa is not None and (
            not texto.startswith("letra:")
            or texto.startswith(("letra:buscando:", "letra:timeout:"))
            or texto == "letra:fim-busca"
        ):
            etapa(texto)

    # Teto total da faixa vale somando cascata + nativa e as saídas
    # parciais, não por combinação: 4 saídas não viram 4 tetos e a
    # nativa não soma outro teto depois da cascata travada.
    expirada = isinstance(prefetch, dict) and (
        prefetch.get("tipo") in ("expirada", "abandonada")
        or (
            prefetch.get("tipo") == "sem_letra"
            and bool((prefetch.get("result") or {}).get("deadline_exceeded"))
        )
    )
    prazo = time.monotonic() + (RESERVA_NATIVA_S if expirada else TEMPO_MAXIMO_LETRA_S)
    _escolhidos = _provedores_escolhidos(settings.lyrics_providers)
    tem_nativa = (
        cliente is not None
        and hasattr(cliente, "buscar_letra")
        and bool(getattr(cliente, "pode_buscar_letra", True))
        # ``--provedor lrcred`` respeitado também no fallback:
        # sem o Deezer na escolha, a nativa não entrega por fora
        # (nem com ``--force``); existente boa fica preservada.
        and (not _escolhidos or "deezer" in _escolhidos)
    )
    # Nativa já é a 1ª fonte da cascata (igual qobuz/tidal): sem
    # reserva separada cortando a cascata. Orçamento deezer
    # nomeado: 15s/fonte (network_budget do núcleo) dentro do
    # prazo total de 45s/faixa (total_budget quando o núcleo
    # aceita); reserva sincronizada entregue no vencimento, nunca
    # retida além dele. RESERVA_NATIVA_S só p/ plana em cache
    # após cascata expirada.
    prazo_cascata = prazo
    # Motor próprio quando quem chama não passa um (retroativo):
    # a cascata guarda a nativa sem sincronia no cache dele e o
    # fallback precisa enxergar esse cache -- motor criado e
    # fechado dentro de buscar_e_gravar o escondia (devin PR #33).
    motor_proprio = None
    sessao_propria = None
    engine_efetivo = engine
    if engine is None and not expirada:
        try:
            motor_proprio, sessao_propria = criar_motor(settings, cliente)
            engine_efetivo = motor_proprio
        except Exception:
            motor_proprio = sessao_propria = None
            engine_efetivo = None
    try:
        resultado: dict[str, Any] = {"success": False, "source": None}
        if expirada:
            resultado = {
                "success": False,
                "source": None,
                "letra_tempo_esgotado": True,
                "error": f"letra: tempo esgotado ({int(TEMPO_MAXIMO_LETRA_S)}s)",
            }
        exigir_uniforme = {exigir for _f, _l, exigir, _n in alvos}
        limites = {limite for _f, _l, _e, limite in alvos}
        somente_upgrade = bool(alvos) and all(limite is not None for _f, _l, _e, limite in alvos)
        # Force na matriz inteira é por combinação: nível de saída
        # ausente/manual não bloqueia as outras nem a origem de
        # arquivo apagado protege saída que não existe (devin #45).
        dividir = len(alvos) > 1 and (force or len(limites) > 1)
        origem_acumulada = origem_registrada
        if expirada:
            pass  # cascata já gastou o prazo na pré-busca: só nativa
        elif len(alvos) == total_saidas and len(exigir_uniforme) == 1 and not dividir:
            resultado = buscar_e_gravar(
                settings,
                faixa,
                caminho,
                etapa=_etapa_unica if etapa is not None else None,
                tempo_maximo=max(0.0, prazo_cascata - time.monotonic()),
                exigir_sincronizada=exigir_uniforme.pop(),
                engine=engine_efetivo,
                prefetch=prefetch,
                cancelar=cancelar,
                cliente=cliente,
                origem_registrada=origem_registrada,
                nivel_maximo_exclusivo=min(
                    (limite for _f, _l, _e, limite in alvos if limite is not None),
                    default=None,
                ),
                limpar_existente=True,
            )
            if resultado.get("success"):
                origem_acumulada = mesclar_origem_letra(origem_acumulada, origem_letra(resultado))
        else:
            # Só as combinações alvo recebem gravação: passar a matriz
            # completa sobrescrevia saída existente (ex.: letra embutida
            # editada à mão) ao completar só o .lrc (review devin PR #7).
            for indice_alvo, (formato_alvo, local_alvo, exigir, limite) in enumerate(alvos):
                # Orçamento dividido entre combinações restantes: a
                # primeira não consome o prazo inteiro e a reserva
                # entregue no limite ainda grava as outras saídas
                # (devin PR #45, LRC+TTML com --force).
                restante = (prazo_cascata - time.monotonic()) / (len(alvos) - indice_alvo)
                if restante <= 0:
                    break
                parcial = dataclasses.replace(
                    settings, lyrics_location=local_alvo, lyrics_format=formato_alvo
                )
                parcial_resultado = buscar_e_gravar(
                    parcial,
                    faixa,
                    caminho,
                    etapa=_etapa_unica if etapa is not None else None,
                    tempo_maximo=restante,
                    exigir_sincronizada=exigir,
                    engine=engine_efetivo,
                    prefetch=prefetch,
                    cancelar=cancelar,
                    cliente=cliente,
                    origem_registrada=origem_registrada,
                    nivel_maximo_exclusivo=limite,
                    limpar_existente=True,
                )
                if parcial_resultado.get("success"):
                    resultado = parcial_resultado
                    # Origem por combinação acumula: sucesso numa
                    # saída não apaga a origem preservada da outra.
                    origem_acumulada = mesclar_origem_letra(origem_acumulada, origem_letra(parcial_resultado))
                elif (
                    parcial_resultado.get("descartada_sem_sincronia")
                    or parcial_resultado.get("descartada_duracao_divergente")
                    or parcial_resultado.get("preservada_sem_rebaixar")
                ) and not resultado.get("success"):
                    resultado = parcial_resultado
        # Fallback nativo nas mesmas regras: só alvo ainda pendente;
        # sem sincronia nunca entra, nem em saída ausente.
        pendentes = alvos_de(saidas_letra(settings, caminho), origem=origem_acumulada) if not force else []
        if force and not resultado.get("success"):
            # Sem pré-filtrar saída sincronizada: a nativa pode
            # MELHORAR a existente (humana > automática) e só a
            # comparação de nível por combinação, com a candidata
            # em mãos, decide preservar (devin PR #45).
            pendentes = alvos
        if pendentes and tem_nativa and not (cancelar is not None and cancelar.is_set()):
            # Nativa dentro do mesmo teto total, com vigia de demora
            # transitória (motivo visível, flush, some depois) e fio
            # daemon: vencido o prazo, segue sem letra e o resultado
            # tardio é ignorado -- nada grava depois do timeout e o
            # download não trava (cancelamento limpo).
            caixa_nativa: dict[str, Any] = {}

            def _cache_detalhado() -> Any:
                if engine_efetivo is not None and hasattr(engine_efetivo, "nativa_detalhada_em_cache"):
                    return engine_efetivo.nativa_detalhada_em_cache(faixa.id)
                if engine_efetivo is not None and hasattr(engine_efetivo, "nativa_em_cache"):
                    return engine_efetivo.nativa_em_cache(faixa.id)
                return None

            def _buscar_nativa() -> None:
                try:
                    em_cache = _cache_detalhado()
                    if em_cache is not None:
                        caixa_nativa["resultado"] = em_cache
                    elif expirada:
                        # Prazo total já gasto: nada de nova rede.
                        caixa_nativa["resultado"] = ("", False)
                    else:
                        # Pares p/ TTML não descaracterizar a tradução;
                        # idioma alvo + teto da fonte dentro do total.
                        caixa_nativa["resultado"] = _chamar_nativa(
                            cliente,
                            faixa.id,
                            idioma=idioma_alvo(settings),
                            prazo_s=min(
                                float(LYRICS_NETWORK_BUDGET),
                                max(0.0, prazo - time.monotonic()),
                            ),
                        )
                except Exception:
                    caixa_nativa["resultado"] = ("", False)

            restante_nativa = prazo - time.monotonic()
            texto, sincronizada, bilingue_nativa, pares_nativa = "", False, False, ()
            if restante_nativa <= 0:
                # Prazo vencido não apaga o que a cascata já obteve:
                # nativa em cache entra sem nova rede (devin PR #33);
                # sem cache, nada de requisição nova depois do teto.
                em_cache = _cache_detalhado()
                if em_cache is not None:
                    texto, sincronizada, *resto_cache = em_cache
                    bilingue_nativa = bool(resto_cache and resto_cache[0])
                    pares_nativa = resto_cache[1] if len(resto_cache) > 1 else ()
            if restante_nativa <= 0 and not texto and not resultado.get("success"):
                resultado = {
                    **resultado,
                    "letra_tempo_esgotado": True,
                    "error": resultado.get("error")
                    or f"letra: tempo esgotado ({int(TEMPO_MAXIMO_LETRA_S)}s)",
                }
            if restante_nativa > 0:
                fio_nativo = threading.Thread(target=_buscar_nativa, name="dzdl-letra-nativa", daemon=True)
                _etapa_unica(f"letra:buscando:Deezer:{restante_nativa:g}")
                contexto_nativa = vigiar(
                    "Letra",
                    servico="Deezer",
                    item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
                    motivo="fallback nativo após os provedores",
                )
                with contexto_nativa:
                    fio_nativo.start()
                    _aguardar_fio(fio_nativo, restante_nativa, cancelar)
                if fio_nativo.is_alive():
                    _etapa_unica(f"letra:timeout:Deezer:{restante_nativa:g}")
                    if not resultado.get("success"):
                        resultado = {
                            **resultado,
                            "source": resultado.get("source") or "Deezer",
                            "synchronized": False,
                            "letra_tempo_esgotado": True,
                            "error": f"letra: tempo esgotado ({int(TEMPO_MAXIMO_LETRA_S)}s)",
                        }
                else:
                    texto, sincronizada, *resto_nativa = caixa_nativa.get("resultado", ("", False))
                    bilingue_nativa = bool(resto_nativa and resto_nativa[0])
                    pares_nativa = resto_nativa[1] if len(resto_nativa) > 1 else ()
                    if not texto and time.monotonic() >= prazo and not resultado.get("success"):
                        # Prazo absoluto da nativa devolve vazio no
                        # vencimento (fio interno abandonado): o
                        # resumo continua dizendo tempo esgotado.
                        _etapa_unica(f"letra:timeout:Deezer:{restante_nativa:g}")
                        resultado = {
                            **resultado,
                            "source": resultado.get("source") or "Deezer",
                            "synchronized": False,
                            "letra_tempo_esgotado": True,
                            "error": f"letra: tempo esgotado ({int(TEMPO_MAXIMO_LETRA_S)}s)",
                        }
            if texto and sincronizada and not (cancelar is not None and cancelar.is_set()):
                # Nível nativo x existente DESTA combinação (origem
                # original, saída presente sincronizada): pior não
                # grava, igual/melhor sobrescreve com --force.
                nivel_nativo = (
                    nivel_letra(
                        "Deezer",
                        bilingue_nativa,
                        "humana" if bilingue_nativa else "",
                        idioma_alvo(settings) if bilingue_nativa else "",
                        idioma_alvo(settings),
                    )
                    or 99
                )
                saidas_originais = {(saida["formato"], saida["local"]): saida for saida in saidas_antes}
                elegiveis: list[tuple[str, str, bool, int | None]] = []
                for formato_alvo, local_alvo, exigir, limite in pendentes:
                    if limite is not None:
                        # Upgrade sem --force: nativa só bilíngue e
                        # estritamente melhor que a monolíngue atual.
                        if bilingue_nativa and nivel_nativo < limite:
                            elegiveis.append((formato_alvo, local_alvo, exigir, limite))
                        continue
                    saida_original = saidas_originais.get((formato_alvo, local_alvo), {})
                    existente_combo = (
                        nivel_origem_registrada(
                            origem_registrada, formato_alvo, local_alvo, idioma_alvo(settings)
                        )
                        if saida_original.get("existe") and saida_original.get("sincronizada")
                        else None
                    )
                    existe_sync = bool(saida_original.get("existe") and saida_original.get("sincronizada"))
                    if not existe_sync or (
                        existente_combo is not None and existente_combo[0] >= nivel_nativo
                    ):
                        elegiveis.append((formato_alvo, local_alvo, exigir, limite))
                pendentes = elegiveis
            if texto and not (cancelar is not None and cancelar.is_set()):
                nativo: dict[str, Any] = {"success": False, "source": None}
                for formato_alvo, local_alvo, exigir, _limite in pendentes:
                    if exigir and not sincronizada:
                        continue
                    parcial = dataclasses.replace(
                        settings, lyrics_location=local_alvo, lyrics_format=formato_alvo
                    )
                    parcial_nativo = gravar_letra_nativa(
                        parcial,
                        faixa,
                        caminho,
                        texto,
                        sincronizada,
                        force=force or exigir,
                        bilingue=bilingue_nativa,
                        pares=pares_nativa,
                    )
                    if parcial_nativo.get("success"):
                        nativo = parcial_nativo
                        # Cascata + fallback em saídas diferentes:
                        # origem das duas fica no COMMENT (devin #43).
                        origem_acumulada = mesclar_origem_letra(
                            origem_acumulada, origem_letra(parcial_nativo)
                        )
                    elif parcial_nativo.get("descartada_duracao_divergente") and not nativo.get("success"):
                        nativo = parcial_nativo
                if nativo.get("success"):
                    sincronia = "sincronizada" if sincronizada else "sem-sync"
                    traducao_nativa = "|traducao" if bilingue_nativa else ""
                    _etapa_unica(f"letra: Deezer|{sincronia}{traducao_nativa}")
                    resultado = nativo
                elif nativo.get("descartada_duracao_divergente") and not resultado.get("success"):
                    resultado = {**resultado, **nativo}
                elif not sincronizada and any(exigir for _f, _l, exigir, _n in pendentes):
                    # Só havia nativa sem sincronia e ela foi descartada:
                    # o resultado diz isso (resumo/Atalho/COMMENT não
                    # fingem provedor sincronizado nem sucesso).
                    if not resultado.get("success"):
                        resultado = {
                            **resultado,
                            "source": resultado.get("source") or "Deezer",
                            "synchronized": False,
                            "descartada_sem_sincronia": True,
                        }
        # Candidata nova não serviu (ausência, descarte, nível pior
        # ou prazo): converte o que já está gravado -- TTML, campo
        # separado e sidecar .lrc viram a saída da matriz, tempos
        # diferentes do par alinham no tempo do original com
        # --force -- sem apagar campo/TTML/sidecar fora da escolha
        # e sem rebaixar bilíngue existente. Sucesso parcial da
        # rede também completa o que faltou da fonte local melhor.
        try:
            conversao_local = converter_letra_local(
                settings,
                caminho,
                force=force,
                somente_melhor=bool(resultado.get("success")),
            )
        except Exception:
            conversao_local = {"alterada": False}
        if conversao_local.get("alterada"):
            if resultado.get("success"):
                resultado = {
                    **resultado,
                    "bilingual": bool(resultado.get("bilingual") or conversao_local.get("bilingual")),
                    "conversao_local": conversao_local.get("conversao_local"),
                }
            else:
                resultado = {
                    **conversao_local,
                    "success": True,
                }
                origem_acumulada = (
                    mesclar_origem_letra(origem_registrada, origem_letra(conversao_local))
                    if origem_registrada
                    else origem_letra(conversao_local)
                )
        elif conversao_previa.get("alterada") and not resultado.get("success"):
            # A conversão prévia já gravou a melhora local; a rede
            # não achou melhor p/ o resto -- sucesso parcial real,
            # nunca falso erro sobre o que já foi completado.
            resultado = {
                **conversao_previa,
                "success": True,
                "error": resultado.get("error"),
            }
            origem_acumulada = (
                mesclar_origem_letra(origem_registrada, origem_letra(conversao_previa))
                if origem_registrada
                else origem_letra(conversao_previa)
            )
        if force and not resultado.get("success") and not resultado.get("preservada_sem_rebaixar"):
            # Existente traduzida intacta (cascata e fallback sem
            # candidata igual/melhor): já completa, sem falso erro.
            existente_final = nivel_origem_registrada(
                origem_registrada,
                settings.lyrics_format,
                settings.lyrics_location,
                idioma_alvo(settings),
            )
            saidas_finais = saidas_letra(settings, caminho)
            if (
                existente_final is not None
                and existente_final[2]
                and saidas_finais
                and all(saida["existe"] and saida["sincronizada"] for saida in saidas_finais)
            ):
                resultado = {
                    **resultado,
                    "success": False,
                    "source": existente_final[1],
                    "synchronized": True,
                    "bilingual": existente_final[2],
                    "preservada_sem_rebaixar": True,
                    "error": "letra existente melhor preservada (provedor sem válida melhor)",
                }
        saidas_depois = saidas_letra(settings, caminho)
        resultado = dict(resultado)
        if (
            resultado.get("preservada_sem_rebaixar")
            and not resultado.get("success")
            and saidas_depois
            and all(s["existe"] and s["sincronizada"] for s in saidas_depois)
        ):
            # Existente melhor ficou intacta: já completa, sem
            # alteração nem falso erro; COMMENT não é reescrito.
            resultado["success"] = True
            resultado["ja_completa"] = True
            resultado["alterada"] = False
            resultado["origem_mesclada"] = origem_registrada
        else:
            resultado["alterada"] = bool(resultado.get("success"))
        if (
            somente_upgrade
            and not resultado.get("success")
            and saidas_depois
            and all(s["existe"] and s["sincronizada"] for s in saidas_depois)
        ):
            # Upgrade opcional sem bilíngue melhor (ausência, erro
            # de provedor ou prazo): monolíngue sincronizada fica
            # como preservada, nunca incompleto eterno/retry.
            resultado["success"] = True
            resultado["ja_completa"] = True
            resultado["alterada"] = False
            resultado["synchronized"] = True
            resultado["preservada_sem_rebaixar"] = True
            resultado["origem_mesclada"] = origem_registrada
            resultado.pop("error", None)
        resultado["upgrade_bilingue"] = any(limite is not None for _f, _l, _e, limite in alvos)
        resultado["somente_upgrade_bilingue"] = somente_upgrade
        combos_upgrade = {(formato, local) for formato, local, _e, limite in alvos if limite is not None}
        resultado["upgrade_sem_melhor"] = bool(combos_upgrade) and any(
            (formato, local) in combos_upgrade
            for formato, local, _nivel in alvos_upgrade_bilingue(
                settings, caminho, saidas=saidas_depois, origem=origem_acumulada
            )
        )
        existentes = [s for s in saidas_depois if s["existe"]]
        # Origem é do provedor que gravou agora: saída manual antiga
        # sem sincronia em outro local não marca o resultado como
        # "sem sincronização" (senão a próxima passada a sobrescreve).
        if not resultado.get("success"):
            resultado["synchronized"] = all(s["sincronizada"] for s in existentes) if existentes else False
        resultado["ausente_restante"] = any(not s["existe"] for s in saidas_depois)
        resultado["sem_sincronia_restante"] = any(
            s["existe"] and not s["sincronizada"] for s in saidas_depois
        )
        if resultado.get("success"):
            # Formato/local do resultado são os da config atual, não os
            # da chamada parcial que por acaso venceu.
            resultado.setdefault("lyrics_format", settings.lyrics_format)
            resultado.setdefault("lyrics_location", settings.lyrics_location)
            # Slot único com origem por local: parte de outro local
            # (manual ou provedor sem sincronia) é preservada.
            if not resultado.get("preservada_sem_rebaixar"):
                resultado["origem_mesclada"] = (
                    origem_acumulada
                    if origem_acumulada != origem_registrada
                    else mesclar_origem_letra(origem_registrada, origem_letra(resultado))
                )
        if etapa is not None and resultado.get("success"):
            # Uma etapa final só, do provedor/sincronia do resultado.
            fonte = resultado.get("source") or "provedor"
            sincronia = "sincronizada" if resultado.get("synchronized") else "sem-sync"
            traducao = "|traducao" if resultado.get("bilingual") else ""
            if sincronia == "sem-sync":
                etapa("letra:sem-sync")
            else:
                etapa(f"letra: {fonte}|{sincronia}{traducao}")
        return resultado
    finally:
        # Motor/sessão próprios fecham mesmo se a gravação falhar
        # (devin PR #39); motor do chamador nunca é fechado aqui.
        if motor_proprio is not None:
            fechar_motor(motor_proprio, sessao_propria)


async def buscar_e_gravar_async(*args: Any, **kwargs: Any) -> Any:
    """Busca/entrega retroativa fora do laço, mesma prioridade."""
    return await rodar("letras", buscar_e_gravar, *args, **kwargs)


async def completar_letra_async(*args: Any, **kwargs: Any) -> Any:
    """Completa letra fora do laço, sem rebaixar existente."""
    return await rodar("letras", completar_letra, *args, **kwargs)
