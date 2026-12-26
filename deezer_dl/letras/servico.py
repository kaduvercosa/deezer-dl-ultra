"""Letras pelo motor compartilhado do ultra-core (mesmo dos irmãos).

A API pública do Deezer não entrega letras: quem busca é a cascata
de provedores substituíveis do núcleo (LRCLIB, Musixmatch, BiniLyrics
etc.), com ISRC/UPC/duração da faixa Deezer como identidade. Formato
(lrc/ttml/ambos), local (embutida/arquivo/ambos), word-sync e
tradução automática (ligada por padrão no deezer) são as chaves
comuns do núcleo; o
resultado informa provedor/sincronização p/ COMMENT e Atalho.
Falha de letra nunca derruba o download.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from ultra_core.demora import vigia_padrao, vigiar
from ultra_core.letras.engine import LYRICS_NETWORK_BUDGET, LyricsEngine
from ultra_core.letras.provedores import OpcoesLetra, normalizar_provedores_de_letra

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings

# Teto TOTAL da letra por faixa (cascata + fallback nativo): sem
# ele, cooldown de 429 por fonte somava minutos e travava o lote
# (foto de Eduardo: 4 esperas, mais antiga há 2min13s; álbum levou
# 3min14s na letra). A cascata reserva uma fatia do teto p/ a
# nativa, que também roda com prazo e vigia de demora: vencido o
# total, o download segue sem letra e o resultado tardio é
# ignorado sem gravar nada.
TEMPO_MAXIMO_LETRA_S = 45.0
RESERVA_NATIVA_S = 10.0


def _aguardar_fio(fio: threading.Thread, segundos: float) -> None:
    """Espera o fio em fatias, tickando o vigia de demora.

    A busca roda em thread e quem espera é outra thread (worker do
    paralelo): sem tick, o registro do ``vigiar`` nunca redesenha e
    o terminal fica mudo após "Buscando letra" até o teto de 45s
    (foto 2026-12-26, paralelo). Em fatias de 0,5s a linha viva
    aparece aos 5s, atualiza 1x/s e some no fim, igual aos irmãos.
    """
    prazo = time.monotonic() + max(0.0, segundos)
    while fio.is_alive():
        restante = prazo - time.monotonic()
        if restante <= 0:
            return
        fio.join(min(0.5, restante))
        try:
            vigia_padrao().tick()
        except Exception:
            pass  # aviso de demora nunca derruba a letra


def opcoes(settings: Settings) -> OpcoesLetra:
    provedores = normalizar_provedores_de_letra(settings.lyrics_providers)
    campos: dict[str, Any] = {
        "lyrics_providers": provedores,
        "lyrics_word_sync": settings.lyrics_word_sync,
        "lyrics_translation_lang": settings.lyrics_translation_lang,
        "lyrics_auto_translation": settings.lyrics_auto_translation,
        "lyrics_format": settings.lyrics_format,
        "lyrics_location": settings.lyrics_location,
        "lyrics_ttml": settings.lyrics_ttml,
    }
    # O ultra-core novo pode ganhar ``only_synced_lyrics`` em
    # ``OpcoesLetra``; com o pin/editável antigo o kwarg quebraria
    # a construção, então só entra se a assinatura instalada aceita.
    # Sem o campo no núcleo, quem descarta é este serviço (abaixo).
    import inspect

    if "only_synced_lyrics" in inspect.signature(OpcoesLetra).parameters:
        campos["only_synced_lyrics"] = settings.only_synced_lyrics
    return OpcoesLetra(**campos)


def _saida_presente_sem_sincronia(settings: Settings, caminho: str) -> bool:
    """Alguma saída pedida presente no arquivo está sem sincronia?

    Prova no conteúdo (timestamp LRC / ``begin=`` TTML), não no
    rótulo do provedor: TTML sem tempos ou LRC plano gravado na
    cópia temporária não publica sob exigência de sincronizada,
    mesmo se o motor disser ``synchronized``. Saída ausente não
    conta aqui (faltante é outro estado, não letra sem sincronia).
    """
    return any(saida["existe"] and not saida["sincronizada"] for saida in saidas_letra(settings, caminho))


def _buscar_e_gravar_uma_vez(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    engine: Any = None,
    etapa: Callable[[str], None] | None = None,
    tempo_maximo: float | None = None,
    exigir_sincronizada: bool = False,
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
    ``exigir_sincronizada`` (upgrade de letra sem sincronia ou
    ``only_synced_lyrics``): resultado sem sincronia é descartado
    sem publicar -- sincronizada nunca regride p/ sem sincronia e
    sem-sincronia de provedor não troca por outra sem-sincronia.
    ``only_synced_lyrics`` ligado (padrão) exige por si só, mesmo
    se um chamador esquecer ``exigir_sincronizada``: nenhum caminho
    (direto/fila/retry/delegado/Atalho/retroativo/force) grava sem
    sincronia sob o padrão. A prova é no conteúdo da cópia
    temporária (TTML sem ``begin=`` não publica), não só no rótulo.
    """
    if not settings.lyrics:
        return {"success": False, "source": None, "error": "letras desligadas"}
    exigir_sincronizada = bool(exigir_sincronizada or settings.only_synced_lyrics)
    fechar = engine is None
    motor: Any = engine
    sessao: Any = None
    try:
        if engine is None:
            import httpx

            sessao = httpx.Client(
                follow_redirects=True,
                trust_env=False,
                proxy=settings.proxy or None,
                timeout=15,
            )
            motor = LyricsEngine(settings=opcoes(settings), session=sessao)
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

        def _buscar() -> None:
            try:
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
                    network_budget=LYRICS_NETWORK_BUDGET,
                    quiet=True,
                    buffer_output=True,
                )
            except Exception as exc:  # letra é extra: nunca derruba o lote
                caixa["erro"] = exc

        teto = TEMPO_MAXIMO_LETRA_S if tempo_maximo is None else max(0.0, tempo_maximo)
        fio = threading.Thread(target=_buscar, name="dzdl-letra", daemon=True)
        with vigiar(
            "buscando letra",
            servico="provedores de letra",
            item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
        ):
            fio.start()
            _aguardar_fio(fio, teto)
        if fio.is_alive():
            # Cancela o que está em voo; o fio daemon só escreve na
            # cópia temporária, nunca no caminho real nem no fallback.
            for alvo in (motor, sessao):
                try:
                    if alvo is not None:
                        alvo.close()
                except Exception:
                    pass

            def _remover_tmp() -> None:
                shutil.rmtree(pasta_tmp, ignore_errors=True)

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
                if mudados and any(not _letra_cabe_na_duracao(texto, duracao) for texto in mudados):
                    fonte = resultado.get("source") if isinstance(resultado, dict) else None
                    return {
                        "success": False,
                        "source": fonte,
                        "synchronized": False,
                        "descartada_duracao_divergente": True,
                        "error": "letra com duração divergente da faixa descartada",
                    }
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
            shutil.rmtree(pasta_tmp, ignore_errors=True)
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
    if (
        resultado.get("success")
        and settings.lyrics_format in ("lrc", "ambos")
        and settings.lyrics_location in ("embutida", "ambos")
    ):
        try:
            if intercalar_traducao_no_campo_principal(caminho):
                resultado["bilingual"] = True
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
    while True:
        resultado = _buscar_e_gravar_uma_vez(
            atual,
            faixa,
            caminho,
            engine=engine,
            etapa=etapa,
            tempo_maximo=max(0.0, prazo - time.monotonic()),
            exigir_sincronizada=exigir_sincronizada,
        )
        if not resultado.get("descartada_duracao_divergente"):
            return resultado
        try:
            from ultra_core.letras.provedores import PROVEDORES_DE_LETRA, PROVEDORES_ROTULOS

            rotulo = str(resultado.get("source") or "").split(" (")[0].strip()
            nome = next((n for n, r in PROVEDORES_ROTULOS.items() if r == rotulo), rotulo.lower())
            todos = list(normalizar_provedores_de_letra(settings.lyrics_providers) or PROVEDORES_DE_LETRA)
        except Exception:
            return resultado
        if nome not in todos or nome in excluidos or prazo - time.monotonic() <= 0:
            return resultado
        excluidos.add(nome)
        restantes = [n for n in todos if n not in excluidos]
        if not restantes:
            return resultado
        atual = dataclasses.replace(settings, lyrics_providers=",".join(restantes))


def intercalar_traducao_no_campo_principal(caminho: str) -> bool:
    """Tradução no mesmo campo LYRICS, timestamps iguais (Neutron).

    Campo separado ``LYRICS-EN`` é ignorado pelo Neutron (só
    original aparece): padrão é original e tradução intercalados
    no LYRICS com o mesmo timestamp de cada linha, igual irmãos.
    O campo separado fica como extra; COMMENT nomeia o bilíngue.
    """
    import re

    from deezer_dl.biblioteca.local import _tags, letra_embutida
    from deezer_dl.tags.escrita import gravar_valores

    tags = _tags(caminho)
    principal = letra_embutida(caminho)
    traducoes = [
        valores[0]
        for chave, valores in tags.items()
        if re.fullmatch(r"lyrics-[a-z]{2,3}", chave) and valores and valores[0].strip()
    ]
    if not principal.strip() or not traducoes:
        return False
    padrao = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\](.*)$")

    def linhas(texto: str) -> list[tuple[float, int, str]]:
        saida = []
        for linha in texto.splitlines():
            achado = padrao.match(linha.strip())
            if achado:
                tempo = int(achado.group(1)) * 60 + float(achado.group(2))
                saida.append((tempo, 0, linha.strip()))
        return saida

    originais = linhas(principal)
    if not originais:
        return False

    def chave(tempo: float, linha: str) -> tuple[int, str]:
        texto = linha.split("]", 1)[-1].strip()
        return round(tempo * 1000), texto

    existentes = {chave(tempo, linha) for tempo, _o, linha in originais}
    novas: list[tuple[float, int, str]] = []
    for traducao in traducoes:
        for tempo, _ordem, linha in linhas(traducao):
            if chave(tempo, linha) not in existentes:
                novas.append((tempo, 1, linha))
    if not novas:
        return False
    mescladas = sorted([*originais, *novas], key=lambda item: (item[0], item[1]))
    cabecalho = [
        linha.strip() for linha in principal.splitlines() if linha.strip() and not padrao.match(linha.strip())
    ]
    texto_final = "\n".join([*cabecalho, *[linha for _t, _o, linha in mescladas]])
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
        partes = [int(parte) for parte in texto_duracao.split(":") if parte.strip().isdigit()]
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
    for achado in re.finditer(r'begin="(?:(\d+):)?(\d+):(\d{2}(?:\.\d+)?)"', texto):
        horas = int(achado.group(1) or 0)
        ultimo = max(ultimo, horas * 3600 + int(achado.group(2)) * 60 + float(achado.group(3)))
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
    if audio.tags is None:
        return
    mudou = False
    for quadro in audio.tags.getall("USLT"):
        if str(getattr(quadro, "lang", "")) != alvo:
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
        tipo = resultado.get("translation_kind") or "humana"
        partes.append(f"tradução {tipo} no mesmo campo LYRICS, timestamps iguais")
    formato = str(resultado.get("lyrics_format") or "")
    local = str(resultado.get("lyrics_location") or "")
    if formato or local:
        partes.append("/".join(p for p in (formato, local) if p))
    return " · ".join(partes)


def _combo_da_origem(parte: str) -> tuple[str, str]:
    """(formato, local) registrados numa parte da origem."""
    sufixo = parte.rsplit(" · ", 1)[-1].strip().lower()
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
        return bool(re.search(r'\bbegin="[^"]+"', texto))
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
    """Slot LETRA do COMMENT (provedor · sincronia), ``""`` se ausente."""
    try:
        from deezer_dl.tags import escrita as tags_escrita

        return tags_escrita.origem_do_comentario(caminho, "letra")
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
) -> dict[str, Any]:
    """Letra do próprio Deezer gravada na matriz formato x local.

    Fallback quando os provedores do núcleo não acham: nunca embute
    à força fora do local escolhido nem pula o TTML pedido. Sob
    ``only_synced_lyrics`` (padrão), nativa sem sincronia é
    descartada aqui dentro -- nenhum chamador escapa -- e TTML sem
    tempos não entra mesmo se o texto vier rotulado sincronizado.
    Sincronizada existente nunca regride, nem com ``force``.
    """
    import os

    if not texto.strip():
        return {"success": False, "source": None}
    if settings.only_synced_lyrics and not sincronizada:
        return {
            "success": False,
            "source": "Deezer",
            "synchronized": False,
            "descartada_sem_sincronia": True,
            "error": "letra nativa sem sincronia descartada (only_synced_lyrics)",
        }
    if sincronizada and not _letra_cabe_na_duracao(texto, _duracao_faixa(faixa, caminho)):
        return {
            "success": False,
            "source": "Deezer",
            "synchronized": False,
            "descartada_duracao_divergente": True,
            "error": "letra nativa com duração divergente da faixa descartada",
        }
    formatos = ("lrc", "ttml") if settings.lyrics_format == "ambos" else (settings.lyrics_format,)
    locais = ("arquivo", "embutida") if settings.lyrics_location == "ambos" else (settings.lyrics_location,)
    ttml = ""
    if "ttml" in formatos:
        try:
            from ultra_core.letras.ttml import letra_de_lrcs, renderizar_ttml

            # PT sai pt-BR na raiz; unknown omite xml:lang.
            estruturada = letra_de_lrcs(texto, idioma_original=_xml_lang(idioma_real(texto)))
            ttml = renderizar_ttml(estruturada) if estruturada is not None else ""
        except Exception:
            ttml = ""
    gravou = False
    descartada = False
    for formato in formatos:
        conteudo = texto if formato == "lrc" else ttml
        if not conteudo:
            continue
        # Prova no conteúdo: TTML sem ``begin=`` (ou LRC sem
        # timestamp) não entra sob only_synced, rótulo não basta.
        if settings.only_synced_lyrics and not texto_sincronizado(conteudo, formato):
            descartada = True
            continue
        for local in locais:
            if local == "arquivo":
                destino = os.path.splitext(caminho)[0] + f".{formato}"
                existente = ""
                if os.path.isfile(destino):
                    with open(destino, encoding="utf-8", errors="replace") as fh:
                        existente = fh.read()
                # Sidecar sem sincronia só é trocado por sincronizada
                # (ou --force); sincronizado nunca regride, nem com
                # --force p/ uma nativa sem sincronia.
                regride = texto_sincronizado(existente, formato) and not sincronizada
                if not regride and (
                    not existente.strip()
                    or force
                    or (sincronizada and not texto_sincronizado(existente, formato))
                ):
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
                # Embutida sincronizada nunca regride p/ sem
                # sincronia; sem sincronia existente só troca por
                # sincronizada ou com --force (manual preservada).
                if existente.strip() and existente.strip() != conteudo.strip():
                    if texto_sincronizado(existente, formato) and not sincronizada:
                        continue
                    if not force and not (sincronizada and not texto_sincronizado(existente, formato)):
                        continue
                # Só o campo da letra: retag completo trocava tag
                # editada à mão ao completar a letra do existente.
                tags_escrita.gravar_valores(
                    caminho,
                    {"LYRICS": [texto]} if formato == "lrc" else {"LYRICS_TTML": [ttml]},
                )
                gravou = True
    if not gravou:
        if descartada:
            return {
                "success": False,
                "source": "Deezer",
                "synchronized": False,
                "descartada_sem_sincronia": True,
                "error": "letra nativa sem sincronia descartada (only_synced_lyrics)",
            }
        return {"success": False, "source": None}
    return {
        "success": True,
        "source": "Deezer",
        "synchronized": sincronizada,
        # Nativa não traz idioma: detecção do texto ou unknown,
        # nunca EN/PT chutado.
        "language": idioma_real(texto) or "unknown",
        "lyrics_format": settings.lyrics_format,
        "lyrics_location": settings.lyrics_location,
    }


def completar_letra(
    settings: Settings,
    faixa: Faixa,
    caminho: str,
    *,
    cliente: Any = None,
    etapa: Callable[[str], None] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Completa faltantes e sobe letra de provedor sem sincronia.

    Alvos: saída ausente sempre; saída presente sem sincronia só
    quando a origem registrada no COMMENT prova que veio de
    provedor (``... · sem sincronização``) ou com ``force`` -- letra
    editada à mão/sem origem nunca é trocada sem ``force``.
    Sincronizada vence sem sincronia: busca de upgrade exige
    resultado sincronizado (descarta sem publicar o resto) e
    ``only_synced_lyrics`` não grava sem sincronia nem em saída
    ausente. ``force`` rebusca tudo com a config atual, mas também
    nunca regride sincronizada para sem sincronia. Provedores do
    núcleo primeiro; sem resultado, a nativa do Deezer entra nas
    mesmas regras. Devolve ``alterada``/``ja_completa``/
    ``sincronizada`` (estado final de todas as saídas) além do
    resultado do motor.
    """
    if not settings.lyrics:
        return {"success": False, "source": None, "error": "letras desligadas"}
    import dataclasses

    quer_sync = bool(settings.only_synced_lyrics or settings.synced_lyrics)
    origem_registrada = origem_letra_registrada(caminho)

    def alvos_de(saidas: list[dict[str, Any]]) -> list[tuple[str, str, bool]]:
        """(formato, local, exigir_sincronizada) a buscar agora."""
        alvos: list[tuple[str, str, bool]] = []
        for saida in saidas:
            if force:
                alvos.append((saida["formato"], saida["local"], bool(saida["sincronizada"] or quer_sync)))
            elif not saida["existe"]:
                alvos.append((saida["formato"], saida["local"], bool(settings.only_synced_lyrics)))
            elif (
                quer_sync
                and not saida["sincronizada"]
                and provedor_sem_sync_saida(origem_registrada, saida["formato"], saida["local"])
            ):
                alvos.append((saida["formato"], saida["local"], True))
        return alvos

    saidas_antes = saidas_letra(settings, caminho)
    alvos = alvos_de(saidas_antes)
    if not alvos:
        return {
            "success": True,
            "source": None,
            "ja_completa": True,
            "alterada": False,
            "synchronized": all(s["sincronizada"] for s in saidas_antes),
        }
    total_saidas = len(saidas_antes)

    # Etapa final uma vez só: matriz parcial (várias saídas alvo)
    # emitia "Letra: provedor" por saída gravada -- linha repetida
    # no terminal e tela repetida no Atalho. As chamadas internas
    # registram; quem emite é o fim, com o provedor do resultado.
    def _etapa_unica(texto: str) -> None:
        if not texto.startswith("letra:") and etapa is not None:
            etapa(texto)

    # Teto total da faixa vale somando cascata + nativa e as saídas
    # parciais, não por combinação: 4 saídas não viram 4 tetos e a
    # nativa não soma outro teto depois da cascata travada.
    prazo = time.monotonic() + TEMPO_MAXIMO_LETRA_S
    tem_nativa = (
        cliente is not None
        and hasattr(cliente, "buscar_letra")
        and bool(getattr(cliente, "pode_buscar_letra", True))
    )
    reserva = min(RESERVA_NATIVA_S, TEMPO_MAXIMO_LETRA_S / 2) if tem_nativa else 0.0
    prazo_cascata = prazo - reserva
    resultado: dict[str, Any] = {"success": False, "source": None}
    exigir_uniforme = {exigir for _f, _l, exigir in alvos}
    if len(alvos) == total_saidas and len(exigir_uniforme) == 1:
        resultado = buscar_e_gravar(
            settings,
            faixa,
            caminho,
            etapa=_etapa_unica,
            tempo_maximo=max(0.0, prazo_cascata - time.monotonic()),
            exigir_sincronizada=exigir_uniforme.pop(),
        )
    else:
        # Só as combinações alvo recebem gravação: passar a matriz
        # completa sobrescrevia saída existente (ex.: letra embutida
        # editada à mão) ao completar só o .lrc (review devin PR #7).
        for formato_alvo, local_alvo, exigir in alvos:
            restante = prazo_cascata - time.monotonic()
            if restante <= 0:
                break
            parcial = dataclasses.replace(settings, lyrics_location=local_alvo, lyrics_format=formato_alvo)
            parcial_resultado = buscar_e_gravar(
                parcial,
                faixa,
                caminho,
                etapa=_etapa_unica,
                tempo_maximo=restante,
                exigir_sincronizada=exigir,
            )
            if parcial_resultado.get("success"):
                resultado = parcial_resultado
            elif (
                parcial_resultado.get("descartada_sem_sincronia")
                or parcial_resultado.get("descartada_duracao_divergente")
            ) and not resultado.get("success"):
                resultado = parcial_resultado
    # Fallback nativo nas mesmas regras: só alvo ainda pendente, e
    # sem sincronia só entra em saída ausente sem only_synced.
    pendentes = alvos_de(saidas_letra(settings, caminho)) if not force else []
    if force and not resultado.get("success"):
        pendentes = alvos
    if pendentes and tem_nativa:
        # Nativa dentro do mesmo teto total, com vigia de demora
        # transitória (motivo visível, flush, some depois) e fio
        # daemon: vencido o prazo, segue sem letra e o resultado
        # tardio é ignorado -- nada grava depois do timeout e o
        # download não trava (cancelamento limpo).
        caixa_nativa: dict[str, Any] = {}

        def _buscar_nativa() -> None:
            try:
                caixa_nativa["resultado"] = cliente.buscar_letra(faixa.id)
            except Exception:
                caixa_nativa["resultado"] = ("", False)

        restante_nativa = prazo - time.monotonic()
        texto, sincronizada = "", False
        if restante_nativa > 0:
            fio_nativo = threading.Thread(target=_buscar_nativa, name="dzdl-letra-nativa", daemon=True)
            with vigiar(
                "buscando letra no Deezer",
                servico="Deezer",
                item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
                motivo="fallback nativo após os provedores",
            ):
                fio_nativo.start()
                _aguardar_fio(fio_nativo, restante_nativa)
            if fio_nativo.is_alive():
                if not resultado.get("success"):
                    resultado = {
                        **resultado,
                        "source": resultado.get("source") or "Deezer",
                        "synchronized": False,
                        "letra_tempo_esgotado": True,
                        "error": f"letra: tempo esgotado ({int(TEMPO_MAXIMO_LETRA_S)}s)",
                    }
            else:
                texto, sincronizada = caixa_nativa.get("resultado", ("", False))
        if texto:
            nativo: dict[str, Any] = {"success": False, "source": None}
            for formato_alvo, local_alvo, exigir in pendentes:
                if exigir and not sincronizada:
                    continue
                parcial = dataclasses.replace(
                    settings, lyrics_location=local_alvo, lyrics_format=formato_alvo
                )
                parcial_nativo = gravar_letra_nativa(
                    parcial, faixa, caminho, texto, sincronizada, force=force or exigir
                )
                if parcial_nativo.get("success"):
                    nativo = parcial_nativo
                elif parcial_nativo.get("descartada_duracao_divergente") and not nativo.get("success"):
                    nativo = parcial_nativo
            if nativo.get("success"):
                sincronia = "sincronizada" if sincronizada else "sem-sync"
                _etapa_unica(f"letra: Deezer|{sincronia}")
                resultado = nativo
            elif nativo.get("descartada_duracao_divergente") and not resultado.get("success"):
                resultado = {**resultado, **nativo}
            elif not sincronizada and any(exigir for _f, _l, exigir in pendentes):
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
    saidas_depois = saidas_letra(settings, caminho)
    resultado = dict(resultado)
    resultado["alterada"] = bool(resultado.get("success"))
    existentes = [s for s in saidas_depois if s["existe"]]
    # Origem é do provedor que gravou agora: saída manual antiga
    # sem sincronia em outro local não marca o resultado como
    # "sem sincronização" (senão a próxima passada a sobrescreve).
    if not resultado.get("success"):
        resultado["synchronized"] = all(s["sincronizada"] for s in existentes) if existentes else False
    resultado["ausente_restante"] = any(not s["existe"] for s in saidas_depois)
    resultado["sem_sincronia_restante"] = any(s["existe"] and not s["sincronizada"] for s in saidas_depois)
    if resultado.get("success"):
        # Formato/local do resultado são os da config atual, não os
        # da chamada parcial que por acaso venceu.
        resultado.setdefault("lyrics_format", settings.lyrics_format)
        resultado.setdefault("lyrics_location", settings.lyrics_location)
        # Slot único com origem por local: parte de outro local
        # (manual ou provedor sem sincronia) é preservada.
        resultado["origem_mesclada"] = mesclar_origem_letra(origem_registrada, origem_letra(resultado))
    if etapa is not None and resultado.get("success"):
        # Uma etapa final só, do provedor/sincronia do resultado.
        fonte = resultado.get("source") or "provedor"
        sincronia = "sincronizada" if resultado.get("synchronized") else "sem-sync"
        traducao = "|traducao" if resultado.get("bilingual") else ""
        etapa(f"letra: {fonte}|{sincronia}{traducao}")
    return resultado
