"""Orquestração de download sobre o pool do ultra-core.

Pipeline: capas por álbum e a cascata de letras buscam em paralelo
sobrepostas ao download do áudio (pré-busca do lote com motor único;
só a entrega da letra espera o arquivo) e a entrega roda fora do
worker de áudio, sobreposta aos downloads seguintes -- nunca depois
do lote inteiro (``--no-pipeline``/``pipeline=false`` volta a letra
p/ dentro do worker, ainda com pré-busca junto do áudio). ``--delay`` pausa antes de cada faixa,
``--adaptive-workers`` ajusta os workers ao tamanho do lote e
``--limit-rate`` limita os bytes da prévia/capa no cliente HTTP.

Mesmo contrato dos irmãos: workers fixos + fila limitada
(backpressure), ordem preservada, exceção por item sem derrubar o
lote, dry-run sem gravar nem disparar hook, existente pulado sem
regravar, sentinela .missing.txt e resumo com qualidade real.

Plataforma: com login ARL e backend Blowfish instalado, baixa o stream
completo autorizado pelo plano da conta (FLAC, MP3 320 kbps ou MP3 128 kbps)
com a extensão e a qualidade reais entregues. Com ``--preview``, baixa a
prévia oficial de 30s da API pública. Sem ARL nem ``--preview``, degrada
por faixa com erro claro (``StreamProtegidoError``).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import inspect
import math
import os
import re
import shutil
import signal
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

from ultra_core.demora import vigia_padrao, vigiar
from ultra_core.pool import run_pool
from ultra_core.qualidade import sondar_qualidade

from deezer_dl.api.models import Faixa, titulo_com_versao
from deezer_dl.configuracao.constants import QUALITY_NAMES
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.capa import chave_capa
from deezer_dl.downloads.pipeline import (
    AdaptiveLimiter,
    PipelineHandoff,
    avisar_audio_baixado,
    current_handoff,
    post_limit,
    reportar_throttle,
)
from deezer_dl.downloads.qualidade import (
    QUALIDADE_HIRES,
    assinatura_audio,
    aviso_fallback,
    detectar_drm,
    etiqueta_pasta_de_arquivos,
    etiqueta_prevista,
    formato_entregue_confere,
    posto_qualidade,
)
from deezer_dl.downloads.transferencia import (
    PRAZO_CAPA_ANTES_AUDIO_S,
    PRAZO_ESPERA_CAPA_S,
    ProgressoTransferencia,
    TransferenciaCancelada,
    formatar_progresso,
)
from deezer_dl.nucleo.exceptions import DownloadError, StreamProtegidoError
from deezer_dl.nucleo.executores import rodar, rodar_isolado, thread_isolada
from deezer_dl.nucleo.explicito import (
    MARCADOR,
    avaliacoes_rating,
    limpar_marcador,
    tem_marcador,
    titulo_com_marcador,
    variantes_nome,
)
from deezer_dl.tags import escrita as tags_escrita

_EXTENSOES_CONHECIDAS = (".flac", ".mp3", ".opus", ".ogg", ".m4a", ".mp4")
QUALIDADE_PREVIEW = "MP3 prévia 30s"
# Folga p/ a consulta de letra encerrar depois do teto da pré-busca
# antes de soltar a vaga do semáforo: provedor pendurado além disso
# não segura as pré-buscas das faixas seguintes (terminal travado no
# álbum "Heartbreaker": a faixa 2 esperava a vaga sem etapa/motivo).
FOLGA_CONSULTA_PREFETCH_S = 5.0
# Teto de consultas de letra órfãs vivas ao mesmo tempo: soltar a
# vaga não pode acumular uma thread pendurada por faixa em playlist
# longa (devin PR #52). No limite, a pré-busca nem abre -- captura
# expirada encerra a letra da faixa sem bloquear o áudio nem abrir
# outra consulta pelo fallback.
LIMITE_CONSULTAS_LETRA_ORFAS = 4


@dataclass
class ResultadoItem:
    faixa: Faixa
    caminho: str = ""
    erro: str = ""
    pulada: bool = False
    qualidade_real: str = ""
    tier: str = ""
    codec: str = ""
    # Aviso visível (árvore/resumo/Atalho) quando o entregue ficou
    # abaixo do pedido -- fallback nunca é silencioso.
    aviso: str = ""
    # Origem real da capa embutida e da letra (provedor · sincronia),
    # p/ árvore/resumo/COMMENT mostrarem o que foi entregue; vazio =
    # não buscado/não encontrado nesta execução nem na tag existente.
    capa_origem: str = ""
    letra_origem: str = ""
    # Estado do existente (fatia E): "existente completo" |
    # "existente completado" | "existente preservado" (capa/letra
    # manual mantida, fora do loop de retry) | "existente
    # incompleto" | "existente corrompido"; vazio = download novo.
    # ``detalhe_estado`` resume o que faltava/completou/restou com
    # motivo e ação, sem caminho. ``letra_tentada`` impede o estágio
    # de letra do pipeline de rebuscar o que o existente já tentou.
    estado: str = ""
    detalhe_estado: str = ""
    # Erro operacional de letra/tags: parcial honesto, nunca
    # "Concluído" completo (ausência de letra/capa não entra aqui).
    incompletude: str = ""
    letra_tentada: bool = False
    # Métricas reais da transferência p/ o ramo Arquivo da árvore
    # (tamanho entregue, tempo e velocidade média); 0 = existente/
    # dry-run, onde só o tamanho do arquivo é mostrado.
    tamanho_bytes: int = 0
    tempo_download_s: float = 0.0
    # Posição 1-based no lote/fila (ordem do plano, não a de
    # conclusão do paralelo): árvore/resumo numeram por ela.
    posicao_lote: int = 0


@dataclass
class PlanoLote:
    faixas: list[Faixa]
    pasta: str
    qualidades: dict[str, str] = field(default_factory=dict)
    erros: dict[str, str] = field(default_factory=dict)
    # Destino reservado por índice da faixa (homônimos em paralelo não
    # disputam o mesmo caminho; retry retoma o nome original).
    destinos: dict[int, str] = field(default_factory=dict)
    # Ordem completa da playlist (nomes de arquivo) para o M3U não
    # encolher quando o retry só recupera um subconjunto.
    m3u_ordem: list[str] = field(default_factory=list)
    contexto: str = ""
    preview: bool | None = None
    # Capa por álbum (playlist agrupa por álbum; álbum/faixa uma vez):
    # album_id -> (bytes, origem). Reuso avisa uma vez no CLI.
    capas: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    # Variante saved_art_size da capa (cover.jpg) por álbum, quando
    # difere da embutida; vazia = cover.jpg usa os mesmos bytes.
    capas_salvas: dict[str, bytes] = field(default_factory=dict)
    capa_origem: str = ""
    # Aviso conciso único quando a busca de capa é abandonada por
    # demora (quem chama exibe; abandono nunca é silencioso).
    aviso_capa: str = ""
    # Espera da capa antes do áudio venceu (30 s): o fecho avisa
    # uma vez (demorou ou chegou tardia), igual ao qobuz.
    capa_demorou_antes_audio: bool = False
    apple_links: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Só coleção completa (playlist sincronizada, álbum inteiro)
    # substitui a ordem da sentinela; faixa avulsa e retry são
    # subconjuntos e preservam pendências das outras faixas.
    ordem_completa: bool = False
    # Coleção completa e ordenada quando ``faixas`` é só o subconjunto
    # a baixar (sync incremental --download-new/--download-missing):
    # M3U e sentinela reconciliam pela coleção, nunca pelo lote, senão
    # faixa já baixada sai do M3U e pendência não selecionada some do
    # retry (review devin PR #7). Vazia = ``faixas`` é a coleção.
    colecao_completa: list[Faixa] = field(default_factory=list)
    # Caminhos relativos já conhecidos da coleção (sync: arquivo sem
    # DEEZER_ID reconhecido por ISRC/título+artista). Sem isso o M3U
    # perdia a faixa reconhecida com nome fora do padrão (devin #21).
    caminhos_colecao: dict[str, str] = field(default_factory=dict)
    # Tipo do destino, explícito (review devin PR #8): ``album``
    # (álbum inteiro ou faixa avulsa, pasta do álbum), ``playlist``
    # ou ``retry`` (pasta da sentinela, onde quer que ela esteja).
    # Só ``album`` ganha a etiqueta de qualidade real na pasta;
    # ``ordem_completa`` é da reconciliação da sentinela e não diz
    # o tipo -- álbum completo e playlist a ligam, retry de playlist
    # não, e usar um pelo outro quebrava os dois lados.
    tipo_destino: str = "album"
    # Tracklist criado antes do áudio (qualidade corrigida no fecho).
    booklet: str = ""
    # O plano representa o álbum inteiro? Faixa avulsa (``False``)
    # nunca desmembra álbum já etiquetado: a etiqueta recalculada só
    # das faixas do pedido moveria a faixa p/ outra pasta e deixaria
    # o álbum incompleto (review devin PR #8). Só a coleção completa
    # consolida/renomeia a pasta etiquetada.
    album_completo: bool = True
    # Pedido de uma faixa só (link/ID de faixa): sem Tracklist. Álbum
    # reduzido por filtro a uma faixa continua sendo álbum.
    faixa_avulsa: bool = False
    # Lista completa do álbum no catálogo quando a origem é link de
    # álbum e ``faixas`` é só o subconjunto a baixar (blacklist
    # filtrou): o Tracklist de créditos lista o álbum inteiro, o
    # plano de download continua sendo o subconjunto (devin PR #68).
    # Vazia = ``faixas`` já é a lista dos créditos. Não reconcilia
    # sentinela/M3U (isso é ``colecao_completa``).
    faixas_catalogo: list[Faixa] = field(default_factory=list)
    # ``dl --force``: rebaixa e sobrescreve o existente pela config
    # atual (áudio/capa/letra/tags), sem prompt; original só é
    # substituído após download íntegro gravado no temporário.
    forcar: bool = False
    # Faltas do álbum/coleção provadas na auditoria do fecho
    # (booklet/cover.jpg): entram na sentinela p/ o retry refazer a
    # complementação sem rebaixar áudio; vazio = nada provado faltando.
    incompletudes: list[str] = field(default_factory=list)


def _limpar_nome(nome: str) -> str:
    limpo = "".join(c if c not in '/\\:*?"<>|' else "／" for c in nome)
    return " ".join(limpo.split()).strip(" .")


def _ano_faixa(faixa: Faixa) -> str:
    if faixa.ano:
        return str(faixa.ano)
    trecho = (faixa.data or "")[:4]
    return trecho if trecho.isdecimal() else ""


def _colapsar_vazios(texto: str) -> str:
    """Marcador sem valor não fica: ``({year})`` sem ano some inteiro.

    Sem isto a pasta/resumo mostravam ``Álbum ()`` quando o catálogo
    não trazia o ano (foto de Eduardo).
    """
    texto = re.sub(r"\(\s*\)", "", texto)
    texto = re.sub(r"\[\s*\]", "", texto)
    return " ".join(texto.split()).strip(" -")


def _rotulo_tipo(faixa: Faixa) -> str:
    try:
        from ultra_core.biblioteca.nomes import classificar_release_type

        tipo = classificar_release_type(
            title=faixa.album,
            track_count=faixa.total_faixas_album or 0,
            api_release_type=faixa.record_type or None,
            item_type="album",
        )
        return {"ep": "EP"}.get(tipo, tipo.title() if tipo else "Album")
    except Exception:
        return {"ep": "EP", "single": "Single"}.get((faixa.record_type or "").lower(), "Album")


def _segmentos_pasta(pasta: str) -> str:
    """Template com ``/`` vira subpastas; cada segmento é limpo.

    Só a barra literal do template separa (marcada com ``\\x00``
    antes de formatar): barra vinda de valor (``FLAC 16/44,1``,
    título com ``/``) vira ``／`` dentro do segmento, como sempre.
    """
    partes = [_limpar_nome(parte) for parte in pasta.split("\x00")]
    return os.path.join(*[parte for parte in partes if parte]) if any(partes) else ""


def nome_arquivo(settings: Settings, faixa: Faixa) -> str:
    """Nome da faixa: 🅴 sempre último token, independente do template.

    ``{explicit}`` renderiza vazio onde quer que esteja (meio,
    começo, repetido) e template sem placeholder também ganha o
    marcador no fim se explícita; sufixo depois dele no template
    (``[FLAC]``, ``({year})``, ``[{id}]``...) fica antes do 🅴.
    Limpa/desconhecida não leva marcador em posição nenhuma,
    inclusive ``[E]`` literal digitado no template.
    """
    # Versão sempre depois do título no filename (diferencia
    # Remix/Live/Acoustic da mesma faixa), mesmo se o título tiver
    # vindo só com a base e a versão no campo próprio; 🅴 continua
    # o último token, depois da versão e de qualquer sufixo.
    titulo_versao = limpar_marcador(titulo_com_versao(faixa.titulo, faixa.versao))
    valores = {
        "track_number": f"{faixa.numero:02d}" if faixa.numero else "00",
        "disc_number": faixa.disco or 1,
        "title": titulo_versao,
        "track_title": titulo_versao,
        "track_title_base": titulo_versao,
        "version": limpar_marcador(faixa.versao),
        "versao": limpar_marcador(faixa.versao),
        "artist": faixa.artista,
        "album_artist": artista_principal(
            faixa.artista_album or faixa.artista, getattr(settings, "artists_with_comma", "")
        ),
        "album": limpar_marcador(faixa.album),
        "album_title": limpar_marcador(faixa.album),
        "release_type": _rotulo_tipo(faixa),
        # Placeholder não posiciona o símbolo: quem recoloca é o
        # fim do nome renderizado, depois de qualquer sufixo.
        "explicit": "",
        "year": _ano_faixa(faixa),
        "id": faixa.id,
    }
    formato = settings.track_format
    if (faixa.total_discos or 1) > 1:
        formato = settings.multiple_disc_track_format
    if faixa.versao and ("{version}" in formato or "{versao}" in formato):
        # Template posiciona a versão: título entra sem ela, senão
        # ``{track_title_base} {version}`` duplicava (Devin #108).
        try:
            from ultra_core.biblioteca.nomes import titulo_sem_versao

            base = titulo_sem_versao(titulo_versao, faixa.versao)
        except Exception:
            base = titulo_versao
        if base.casefold() == titulo_versao.casefold():
            # Grafia equivalente (``Um - Remix`` + ``(Remix)``): corta
            # o sufixo reconhecível p/ a versão entrar uma vez só.
            from deezer_dl.api.models import versao_do_titulo

            sufixo = versao_do_titulo(titulo_versao)
            if sufixo:
                base = titulo_versao[: -len(sufixo)].rstrip(" -–—")
        for chave in ("title", "track_title", "track_title_base"):
            valores[chave] = base
    try:
        nome = formato.format(**valores)
    except (KeyError, IndexError, ValueError):
        nome = f"{valores['track_number']}. {titulo_versao}"
    nome = _limpar_nome(_colapsar_vazios(nome))
    versao_limpa = _limpar_nome(limpar_marcador(faixa.versao))
    # Versão emitida pelos campos do template (título já a traz, ou
    # {version} posiciona): não recolocar por coincidência de texto
    # noutro campo (``Olive`` contém ``live`` -- Devin #108).
    campos_template = set(re.findall(r"\{(\w+)", formato))
    emitiu_versao = bool(campos_template & {"title", "track_title", "track_title_base", "version", "versao"})
    if versao_limpa and not emitiu_versao:
        # Template sem título/versão não pode apagar a diferença
        # entre versões: ela entra depois do nome, antes do 🅴.
        nome = f"{nome} {versao_limpa}".strip()
    return titulo_com_marcador(nome, faixa.explicita) if nome else faixa.id


def nomes_protegidos(valor: object) -> tuple[str, ...]:
    """``artists_with_comma``: nomes com vírgula separados por ``;``.

    Legado bool (``true``/``false`` gravado) não é nome: vira vazio.
    """
    texto = str(valor or "").strip()
    if texto.lower() in ("true", "false"):
        return ()
    return tuple(parte.strip() for parte in texto.split(";") if parte.strip())


def artista_principal(nome: str, protegidos: object = "") -> str:
    """Só o artista principal p/ a pasta (tags/créditos completos).

    Corta participação (feat./featuring/with); vírgula/& de nome de
    banda ficam (``Earth, Wind & Fire`` é um artista só) e nome
    protegido em ``artists_with_comma`` nunca é cortado.
    """
    for protegido in nomes_protegidos(protegidos):
        if (nome or "").casefold().startswith(protegido.casefold()):
            return protegido
    partes = re.split(r"\s+(?:feat\.?|featuring|with)\s+", nome or "", flags=re.IGNORECASE)
    return partes[0].strip() or (nome or "")


def pasta_album(settings: Settings, faixa: Faixa, *, quality_tag: str = "", formato: str = "") -> str:
    valores = {
        "album_artist": artista_principal(
            faixa.artista_album or faixa.artista, getattr(settings, "artists_with_comma", "")
        ),
        "artist": faixa.artista,
        "album": limpar_marcador(faixa.album),
        "album_title": limpar_marcador(faixa.album),
        "release_type": _rotulo_tipo(faixa),
        "explicit": MARCADOR if faixa.explicita else "",
        "year": _ano_faixa(faixa),
        "quality_tag": quality_tag,
    }
    try:
        pasta = (formato or settings.folder_format).replace("/", "\x00").format(**valores).strip()
        if not pasta.strip("[] "):
            raise ValueError("folder_format vazio")
    except (KeyError, IndexError, ValueError):
        # --fallback-folder-format: formato principal quebrado não
        # derruba o download; a reserva (também quebrada) cai no
        # "Artista - Álbum" fixo.
        try:
            pasta = settings.fallback_folder_format.replace("/", "\x00").format(**valores).strip()
        except (KeyError, IndexError, ValueError):
            pasta = ""
        if not pasta:
            pasta = f"{valores['album_artist']} - {faixa.album}".strip(" -")
    pasta = _colapsar_vazios(pasta)
    return os.path.join(settings.directory, _segmentos_pasta(pasta))


def pasta_playlist(settings: Settings, nome: str, *, formato: str = "") -> str:
    try:
        pasta = (formato or settings.playlist_folder_format).replace("/", "\x00").format(playlist_name=nome)
    except (KeyError, IndexError, ValueError):
        pasta = nome
    return os.path.join(settings.directory, _segmentos_pasta(pasta) or "Playlist")


# Marcador de estado no nome da pasta (contrato do ultra-core,
# ``biblioteca/nomes.py``): baixar de novo o mesmo álbum reconhece
# ``[INCOMPLETE] X``/``[IN PROGRESS] X`` como o MESMO álbum
# incompleto -- completa letra/tags/capa sem rebaixar o áudio já
# entregue nem duplicar pasta/faixa, e o marcador sai uma vez só
# quando o álbum fecha. O núcleo publicado (0.10.8) ainda não tem
# os helpers, então a regra mora aqui também, idêntica.
_MARCADOR_ESTADO_RE = re.compile(r"^\s*\[(IN PROGRESS|INCOMPLETE)\]\s*", re.IGNORECASE)


def estado_marcador_pasta(nome: str) -> str:
    """``"in_progress"`` | ``"incomplete"`` | ``"ok"`` pelo nome."""
    achado = _MARCADOR_ESTADO_RE.match(str(nome or ""))
    if not achado:
        return "ok"
    return "in_progress" if achado.group(1).upper() == "IN PROGRESS" else "incomplete"


def nome_sem_marcador_estado(nome: str) -> str:
    """Nome final da pasta, sem ``[INCOMPLETE]``/``[IN PROGRESS]``."""
    return _MARCADOR_ESTADO_RE.sub("", str(nome or ""), count=1)


def _pasta_marcada(pasta: str) -> bool:
    return bool(pasta) and estado_marcador_pasta(os.path.basename(pasta)) != "ok"


def _ids_na_pasta(pasta: str) -> set[str]:
    """DEEZER_IDs dos áudios da pasta (e um nível de disco)."""
    ids: set[str] = set()
    if not os.path.isdir(pasta):
        return ids
    for raiz, subpastas, arquivos in os.walk(pasta):
        if os.path.abspath(raiz) != os.path.abspath(pasta):
            subpastas[:] = []
        for nome in arquivos:
            if nome.lower().endswith(_EXTENSOES_CONHECIDAS):
                faixa_id = id_da_tag(os.path.join(raiz, nome))
                if faixa_id:
                    ids.add(faixa_id)
    return ids


def _identidade_pasta_marcada(pasta: str, faixas: list[Faixa], *, exigir_prova: bool) -> bool:
    """A pasta marcada é mesmo deste álbum/coleção?

    DEEZER_ID de alguma faixa prova; IDs presentes sem nenhum da
    coleção recusam (homônimo de outro álbum). Sentinela com IDs
    idem. Sem prova nenhuma, nome exato da pasta planejada vale
    (``exigir_prova=False``: arquivo sem tag com o nome esperado é
    a entrega anterior, como na pasta do plano); variante com
    etiqueta/playlist exige prova.
    """
    ids_pedido = {f.id for f in faixas if f.id}
    ids_pasta = _ids_na_pasta(pasta)
    if ids_pasta & ids_pedido:
        return True
    if ids_pasta:
        return False
    try:
        with open(os.path.join(pasta, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
            ids_sentinela = {linha.strip() for linha in fh if linha.strip().isdecimal()}
    except OSError:
        ids_sentinela = set()
    if ids_sentinela & ids_pedido:
        return True
    if ids_sentinela:
        return False
    return not exigir_prova


def _variantes_marcadas_exatas(pasta: str) -> list[str]:
    """Irmãs ``[INCOMPLETE] X``/``[IN PROGRESS] X`` da pasta ``X``.

    Qualquer caixa e com/sem espaço após o marcador (contrato do
    núcleo); incompleta antes de em-curso, como no núcleo.
    """
    pai, nome = os.path.dirname(pasta), os.path.basename(pasta)
    if not pai or not nome or _pasta_marcada(pasta):
        return []
    try:
        entradas = sorted(os.listdir(pai))
    except OSError:
        return []
    achadas: list[tuple[int, str]] = []
    for entrada in entradas:
        estado = estado_marcador_pasta(entrada)
        if estado == "ok":
            continue
        if nome_sem_marcador_estado(entrada).casefold() != nome.casefold():
            continue
        caminho = os.path.join(pai, entrada)
        if os.path.isdir(caminho):
            achadas.append((0 if estado == "incomplete" else 1, caminho))
    return [caminho for _ordem, caminho in sorted(achadas)]


def _pasta_final_ocupada(pasta: str) -> bool:
    """Pasta final já existe com conteúdo (não mesclar com a marcada)."""
    try:
        return os.path.isdir(pasta) and bool(os.listdir(pasta))
    except OSError:
        return False


def _adotar_pasta_marcada(
    settings: Settings,
    bases: list[str],
    faixas: list[Faixa],
    *,
    exigir_prova: bool = False,
    etiquetada: bool = False,
) -> str:
    """Pasta marcada do mesmo álbum/coleção, ou ``""``.

    Pasta final com conteúdo vence e nada é mesclado: a marcada
    ao lado fica intocada (duplicidade já existente não se resolve
    apagando/misturando). Final vazia/inexistente: a marcada é o
    destino do plano, p/ completar no lugar e perder o marcador
    no fecho. Variante etiquetada marcada (``[INCOMPLETE] X
    [FLAC 24／96]``) só com identidade provada e nunca p/ prévia
    (prévia não mora na pasta da faixa completa).
    """
    if not faixas or any(_pasta_marcada(base) for base in bases):
        return bases[0] if bases and _pasta_marcada(bases[0]) else ""
    if any(_pasta_final_ocupada(base) for base in bases):
        return ""
    for base in bases:
        for candidata in _variantes_marcadas_exatas(base):
            if _identidade_pasta_marcada(candidata, faixas, exigir_prova=exigir_prova):
                return candidata
    if etiquetada and not settings.preview and bases:
        variantes = [
            variante
            for variante in _pastas_variantes_etiqueta(settings, bases[0], faixas[0], excluir_preview=True)
            if _pasta_marcada(variante) and _identidade_pasta_marcada(variante, faixas, exigir_prova=True)
        ]
        if variantes:
            return min(
                variantes,
                key=lambda variante: (
                    -sum(
                        1
                        for _raiz, _pastas, arquivos in os.walk(variante)
                        for nome in arquivos
                        if nome.lower().endswith(_EXTENSOES_CONHECIDAS)
                    ),
                    os.path.basename(variante),
                    variante,
                ),
            )
        # Legada ``()`` marcada também é o destino do plano:
        # só descobrir na busca de existentes dividia o álbum
        # (faltantes na pasta nova, review devin PR #102).
        for legada in _pastas_legadas_ano_vazio(settings, bases[0], faixas[0], excluir_preview=True):
            if not _pasta_marcada(legada):
                continue
            # Versão final da legada ocupada vence: adotar a
            # marcada ignoraria faixas já entregues nela e
            # rebaixaria (review devin PR #102).
            final_legada = os.path.join(
                os.path.dirname(legada), nome_sem_marcador_estado(os.path.basename(legada))
            )
            if _pasta_final_ocupada(final_legada):
                # Final legada provada do álbum é o destino das
                # faltantes (senão nasce uma terceira pasta sem
                # ``()``); a marcada segue só como fonte de
                # reaproveitamento por ID na reserva, sem mover
                # nem duplicar (devin PR #102).
                if _identidade_pasta_marcada(final_legada, faixas, exigir_prova=True):
                    return final_legada
                continue
            if _identidade_pasta_marcada(legada, faixas, exigir_prova=True):
                return legada
    return ""


def _renomear_seguro_nucleo(origem: str, destino: str, raiz: str) -> str:
    """``renomear_pasta_seguro`` do núcleo; ``""`` se o núcleo é antigo.

    Contrato único da classe do qobuz #176: ancestral/descendente
    via temporária irmã só com a cadeia limpa, raiz nunca renomeia,
    destino ocupado não mescla. Núcleo publicado/pinado antigo não
    tem a função -- quem chama cai no caminho restrito local (só as
    entregues mudam de pasta, conteúdo alheio nunca é varrido).
    """
    try:
        from ultra_core.biblioteca import nomes as _nomes_nucleo

        _renomear_nucleo = getattr(_nomes_nucleo, "renomear_pasta_seguro", None)
        if callable(_renomear_nucleo):
            return str(_renomear_nucleo(origem, destino, raiz=raiz or None) or "")
    except Exception:
        pass
    return ""


def _destino_legado_raiz(settings: Settings, origem: str, destino: str, faixa: Faixa) -> str:
    """Álbum legado direto na raiz ganha etiqueta no mesmo pai.

    Sem migrar p/ ``Album/`` no meio do download -- mas só legado de
    verdade: se a origem é a provisória do próprio template (ex.:
    ``{album_title}/[{quality_tag}]`` põe o álbum na raiz e a
    etiqueta numa subpasta), achatar p/ a raiz renomeava a pasta
    inteira p/ ``[FLAC ...]`` varrendo conteúdo alheio junto. Nesse
    caso o destino aninhado do template fica como está.
    """
    if os.path.dirname(os.path.abspath(origem)) != os.path.abspath(settings.directory):
        return destino
    if os.path.dirname(os.path.abspath(origem)) == os.path.dirname(os.path.abspath(destino)):
        return destino
    provisoria = pasta_album(settings, faixa)
    if os.path.dirname(os.path.abspath(origem)) == os.path.dirname(
        os.path.abspath(provisoria)
    ) and nome_sem_marcador_estado(os.path.basename(origem)) == nome_sem_marcador_estado(
        os.path.basename(provisoria)
    ):
        return destino
    return os.path.join(os.path.dirname(origem), os.path.basename(destino))


def _renomear_sem_marcador(
    plano: PlanoLote, resultados: list[ResultadoItem], settings: Settings | None = None
) -> bool:
    """Remove o marcador renomeando a pasta, uma vez só, sem duplicar.

    Destino final vazio sai; destino com conteúdo NÃO é mesclado
    nem sobrescrito -- a marcada fica e o retorno é ``False``
    (retry/force nunca geram cópia nem apagam a pasta que já
    estava lá). Caminhos do plano/resultados acompanham.
    """
    origem = plano.pasta
    if not _pasta_marcada(origem) or not os.path.isdir(origem):
        return False
    if settings is not None and os.path.abspath(origem) == os.path.abspath(settings.directory):
        return False  # raiz de downloads nunca renomeia (igual ao com_marcador)
    destino = os.path.join(os.path.dirname(origem), nome_sem_marcador_estado(os.path.basename(origem)))
    if os.path.abspath(destino) == os.path.abspath(origem):
        return False
    # Núcleo novo tem o mesmo contrato pronto; o publicado/fixado
    # no CI, não -- getattr p/ o mypy do CI não reprovar o import
    # de atributo que só existe no núcleo novo.
    final = ""
    try:
        from ultra_core.biblioteca import nomes as _nomes_nucleo

        _renomear_nucleo = getattr(_nomes_nucleo, "renomear_pasta_sem_marcador", None)
        if callable(_renomear_nucleo):
            final = str(_renomear_nucleo(origem) or "")
    except Exception:
        final = ""
    if not final:
        if os.path.exists(destino):
            try:
                if os.path.isdir(destino) and not os.listdir(destino):
                    os.rmdir(destino)
                else:
                    return False
            except OSError:
                return False
        try:
            os.rename(origem, destino)
            final = destino
        except OSError:
            return False
    if not final or os.path.abspath(final) == os.path.abspath(origem):
        return False
    _atualizar_caminhos_pasta(plano, resultados, origem, final)
    return True


ESTADOS_INCOMPLETOS = ("existente incompleto", "existente corrompido", "parcial")


def resultado_incompleto(resultado: ResultadoItem) -> bool:
    """Falha ou parcial provado: nunca conta como concluído completo."""
    return bool(resultado.erro) or getattr(resultado, "estado", "") in ESTADOS_INCOMPLETOS


def _resultados_completos(resultados: list[ResultadoItem]) -> bool:
    """Nenhuma falha nem parcial/incompleto/corrompido no lote."""
    return bool(resultados) and all(not resultado_incompleto(r) for r in resultados)


def _atualizar_caminhos_pasta(
    plano: PlanoLote, resultados: list[ResultadoItem], origem: str, destino: str
) -> None:
    def _novo(caminho: str) -> str:
        if not caminho:
            return caminho
        relativo = os.path.relpath(caminho, origem)
        if relativo == ".." or relativo.startswith(".." + os.sep):
            return caminho
        return os.path.join(destino, relativo)

    plano.pasta = destino
    plano.booklet = _novo(plano.booklet)
    plano.destinos = {indice: _novo(caminho) for indice, caminho in plano.destinos.items()}
    for resultado in resultados:
        resultado.caminho = _novo(resultado.caminho)


def _renomear_com_marcador(
    plano: PlanoLote, resultados: list[ResultadoItem], settings: Settings | None = None
) -> bool:
    """Marca ``[INCOMPLETE]`` ao falhar, sem mesclar nem duplicar.

    Pasta já marcada fica; destino marcado ocupado por outra
    entrega não é mesclado nem sobrescrito (a pasta atual fica e o
    parcial continua dito no resumo/sentinela). Caminhos do
    plano/resultados acompanham o rename.
    """
    origem = plano.pasta
    if not origem or _pasta_marcada(origem) or not os.path.isdir(origem):
        return False
    if settings is not None and os.path.abspath(origem) == os.path.abspath(settings.directory):
        return False  # raiz de downloads nunca renomeia
    destino = os.path.join(
        os.path.dirname(origem), "[INCOMPLETE] " + nome_sem_marcador_estado(os.path.basename(origem))
    )
    if os.path.abspath(destino) == os.path.abspath(origem):
        return False
    if os.path.exists(destino):
        try:
            if os.path.isdir(destino) and not os.listdir(destino):
                os.rmdir(destino)
            else:
                return False
        except OSError:
            return False
    try:
        os.rename(origem, destino)
    except OSError:
        return False
    _atualizar_caminhos_pasta(plano, resultados, origem, destino)
    return True


def _colecao_inteira(plano: PlanoLote) -> bool:
    """O plano representa a coleção inteira (marca/desmarca a pasta)?

    Faixa avulsa não fecha nem marca o álbum inteiro; retry mora na
    pasta da sentinela e fecha/marca pela pendência dela.
    """
    if plano.tipo_destino == "retry":
        return True
    if len(plano.colecao_completa) > len(plano.faixas):
        return False  # sync/subconjunto: pendência fora do lote
    if plano.tipo_destino == "album":
        if not plano.album_completo or plano.faixa_avulsa:
            return False
        total = max((f.total_faixas or 0) for f in plano.faixas) if plano.faixas else 0
        return not total or len(plano.faixas) >= total
    return bool(plano.ordem_completa)


def _pode_marcar(plano: PlanoLote) -> bool:
    """Marcador é da pasta do álbum; playlist fica na sentinela/M3U."""
    if plano.tipo_destino == "album":
        return _colecao_inteira(plano)
    if plano.tipo_destino == "retry":
        return plano.contexto.startswith("album:") or _pasta_marcada(plano.pasta)
    return False


def auditar_completude(
    settings: Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    *,
    album: bool = True,
) -> list[str]:
    """Auditoria completa do fecho; devolve faltas do álbum/coleção.

    Marcador só sai com prova completa: letra sincronizada (se
    ligada), capa embutida válida (se pedida), tags/COMMENT/
    ordenação sem faltante, ``cover.jpg`` e booklet conforme a
    configuração. Erro operacional de letra/tags e tags faltantes
    viram parcial honesto (erro de letra nunca fecha como
    ``Concluído`` completo); ausência de letra/capa em pasta limpa
    não é falha nem marca pasta (instrumental/sem capa nos
    provedores), mas em pasta já marcada mantém marcador/sentinela
    até provar. Prévia não entra na auditoria. Capa válida presente
    nunca é falta por origem (Apple é prioridade na busca, não
    motivo p/ rebaixar a embutida).
    """
    if settings.preview or plano.preview:
        plano.incompletudes = []
        return []
    from deezer_dl.downloads.existente import auditar_capa, auditar_letra

    faltas_album: list[str] = []
    marcada = _pasta_marcada(plano.pasta)
    for resultado in resultados:
        if resultado.erro or not resultado.caminho or not os.path.isfile(resultado.caminho):
            continue
        faltas: list[str] = []  # ausência letra/capa
        faltas_tags: list[str] = []
        if settings.lyrics:
            try:
                letra = auditar_letra(settings, resultado.caminho)
                if letra.estado != "sincronizada":
                    faltas.append("letra sincronizada")
            except Exception:
                faltas.append("letra sincronizada")
        if settings.embed_art:
            try:
                if not auditar_capa(settings, resultado.caminho).presente:
                    faltas.append("capa embutida")
            except Exception:
                faltas.append("capa embutida")
        try:
            faltantes = tags_escrita.tags_faltantes(
                resultado.caminho,
                resultado.faixa,
                multi=settings.multi_value_tags,
                qualidade_real=resultado.qualidade_real,
                capa_origem=resultado.capa_origem,
                letra_origem=resultado.letra_origem,
                omitir=tags_escrita.toggles_ligados(settings),
            )
            if "COMMENT" in faltantes and tags_escrita.comentario_tecnico_presente(resultado.caminho):
                faltantes = {chave: valores for chave, valores in faltantes.items() if chave != "COMMENT"}
            if faltantes:
                rotulos = [tags_escrita.ROTULOS_TAGS.get(chave, chave.lower()) for chave in sorted(faltantes)]
                faltas_tags.append("tags: " + "/".join(rotulos))
        except Exception:
            faltas_tags.append("tags/COMMENT")
        todas = faltas + faltas_tags
        if not todas and not resultado.incompletude:
            continue
        if not (faltas_tags or resultado.incompletude or marcada):
            continue  # ausência em pasta limpa: não é falha
        if resultado.estado not in ESTADOS_INCOMPLETOS:
            resultado.estado = "existente incompleto" if resultado.pulada else "parcial"
        if todas and not resultado.incompletude:
            resultado.incompletude = "falta " + ", ".join(todas)
        detalhe = "incompleto: " + resultado.incompletude + "; ação: retry"
        if detalhe not in resultado.detalhe_estado:
            resultado.detalhe_estado = "; ".join(
                parte for parte in (resultado.detalhe_estado, detalhe) if parte
            )
    if (
        album
        and _colecao_inteira(plano)
        and resultados
        and any(not r.erro and r.caminho for r in resultados)
        and (marcada or any(resultado_incompleto(r) for r in resultados))
    ):
        if settings.save_cover_file and plano.tipo_destino in ("album", "playlist", "retry"):
            if not os.path.isfile(os.path.join(plano.pasta, "cover.jpg")):
                faltas_album.append("cover.jpg")
        if (
            (
                (plano.tipo_destino == "album" and plano.album_completo and not plano.faixa_avulsa)
                or (plano.tipo_destino == "retry" and plano.contexto.startswith("album:"))
            )
            and not getattr(settings, "no_credits", False)
            and plano.faixas
        ):
            titulo = plano.faixas[0].album or plano.faixas[0].titulo
            caminho_booklet = plano.booklet or _caminho_booklet(plano.pasta, titulo)
            booklet_ok = False
            if caminho_booklet and os.path.isfile(caminho_booklet):
                try:
                    with open(caminho_booklet, encoding="utf-8") as fh:
                        booklet_ok = _booklet_cobre_plano(plano, fh.read())
                except OSError:
                    booklet_ok = False
            if not booklet_ok:
                faltas_album.append("booklet")
    if album:
        plano.incompletudes = faltas_album
    return faltas_album


def _pasta_legada_existente(
    nova: str, legada: str, *, audio_direto_evidencia: bool = True, evidencia_colecao: bool = False
) -> str:
    """Layout antigo com arquivos vence pasta nova vazia (existente).

    Trocar o template padrão não pode duplicar a biblioteca de quem
    já baixou sem tipo/Playlist: se a pasta legada tem áudio e a
    nova não existe, o plano continua na legada.
    """
    if os.path.abspath(nova) == os.path.abspath(legada) or os.path.isdir(nova):
        return nova
    if os.path.abspath(legada) == os.path.dirname(os.path.abspath(nova)):
        return nova  # agrupador (Playlist/Album) nunca é a coleção
    if os.path.basename(legada).casefold() in ("album", "single", "ep", "playlist"):
        # Nome igual ao agrupador: só é coleção legada com evidência
        # no próprio diretório (sentinela/m3u ou áudio direto, p/
        # playlist antiga baixada com --no-m3u), não áudio recursivo
        # de subpastas do agrupador.
        evidencia = (
            evidencia_colecao
            or any(os.path.isfile(os.path.join(legada, nome)) for nome in (".missing.txt", "playlist.m3u"))
            or (
                audio_direto_evidencia
                and os.path.isdir(legada)
                and any(
                    nome.lower().endswith(_EXTENSOES_CONHECIDAS)
                    and os.path.isfile(os.path.join(legada, nome))
                    for nome in os.listdir(legada)
                )
            )
        )
        if not evidencia:
            return nova
    candidatas = [legada]
    pai, base = os.path.dirname(legada), os.path.basename(legada)
    prefixo = base.split(" [")[0]
    # Prévia só aceita a pasta exata de prévias: variante FLAC
    # legada nunca recebe MP3 de 30s por cima da faixa completa.
    if "[MP3 prévia]" not in base:
        try:
            candidatas += [
                os.path.join(pai, entrada)
                for entrada in sorted(os.listdir(pai))
                if entrada.startswith(prefixo + " [")
            ]
        except OSError:
            pass
    for candidata in candidatas:
        if os.path.isdir(candidata) and any(
            nome.lower().endswith(_EXTENSOES_CONHECIDAS)
            for _raiz, _subs, arquivos in os.walk(candidata)
            for nome in arquivos
        ):
            # Variante etiquetada legada: base sem etiqueta p/ o
            # reconhecimento/rename de qualidade real funcionar
            # como antes (não gravar FLAC dentro de [MP3 320]).
            if candidata != legada and " [" not in base:
                return legada
            return candidata
    return nova


def verificar_espaco(settings: Settings) -> str:
    if not settings.check_storage:
        return ""
    alvo = settings.directory
    while alvo and not os.path.exists(alvo):
        alvo = os.path.dirname(alvo)
    try:
        livre = shutil.disk_usage(alvo or ".").free
    except OSError as exc:
        return f"não foi possível verificar espaço livre: {exc}"
    return f"{livre / 1e9:.1f} GB livres".replace(".", ",")


def id_da_tag(caminho: str) -> str:
    """DEEZER_ID gravado no arquivo, lendo o quadro nativo.

    No MP3 o ID mora num TXXX, que o EasyID3 não expõe; sem a leitura
    nativa, MP3 homônimo de outra faixa era aceito como existente e o
    retag cruzava os metadados.
    """
    try:
        if caminho.lower().endswith(".mp3"):
            from mutagen.id3 import ID3

            for quadro in ID3(caminho).getall("TXXX"):
                if str(getattr(quadro, "desc", "")).upper() == "DEEZER_ID" and quadro.text:
                    return str(quadro.text[0])
            return ""
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=False)
        if audio is not None and audio.tags:
            for chave, valores in audio.tags.items():
                chave_txt = str(chave).upper()
                if chave_txt == "DEEZER_ID" or chave_txt.endswith(":DEEZER_ID"):
                    valor = valores[0] if isinstance(valores, (list, tuple)) else valores
                    if isinstance(valor, bytes):
                        valor = valor.decode("utf-8", "replace")
                    return str(getattr(valor, "text", valor) or "")
    except Exception:
        pass
    return ""


def isrc_da_tag(caminho: str) -> str:
    """ISRC gravado (MP3 TSRC, FLAC ISRC, M4A freeform)."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=False)
        if audio is not None and audio.tags:
            for chave, valores in audio.tags.items():
                if str(chave).upper() in ("ISRC", "TSRC") or str(chave).upper().endswith(":ISRC"):
                    valor = valores[0] if isinstance(valores, (list, tuple)) else valores
                    if isinstance(valor, bytes):
                        valor = valor.decode("utf-8", "replace")
                    texto = str(getattr(valor, "text", valor) or "")
                    if isinstance(getattr(valor, "text", None), (list, tuple)):
                        texto = str(valor.text[0])
                    return texto.strip().upper().replace("-", "")
    except Exception:
        pass
    return ""


def qualidade_da_tag(caminho: str) -> str:
    """Qualidade real do slot 02.1 do COMMENT, p/ existente sem download."""
    from deezer_dl.tags.escrita import ler_comentario, qualidade_do_comentario

    return qualidade_do_comentario(ler_comentario(caminho))


def sondar_preview(caminho: str) -> str:
    """Qualidade real da prévia sondada do arquivo (bitrate de verdade).

    ``MP3 prévia 30s · 128 kbps`` quando o probe lê o MP3; sem probe,
    só ``MP3 prévia 30s`` -- nunca o tier pedido como se fosse entregue.
    """
    try:
        qualidade = sondar_qualidade(caminho)
    except Exception:
        qualidade = None
    bitrate = getattr(qualidade, "bitrate_kbps", None) or getattr(qualidade, "kbps", None)
    if not bitrate and qualidade is not None:
        bruto = getattr(qualidade, "bitrate", None)
        bitrate = round(bruto / 1000) if bruto and bruto > 1000 else bruto
    return f"{QUALIDADE_PREVIEW} · {int(bitrate)} kbps" if bitrate else QUALIDADE_PREVIEW


def _existente(
    pasta: str,
    nome: str,
    faixa_id: str = "",
    reutilizavel: Callable[[str], bool] | None = None,
    faixa_isrc: str = "",
    extensoes: tuple[str, ...] = _EXTENSOES_CONHECIDAS,
) -> str:
    # Nome legado sem [E] (e vice-versa) é o mesmo arquivo: template
    # novo não duplica biblioteca antiga; identidade por DEEZER_ID
    # e ISRC divergente recusa homônimo. Caixa/Unicode (NFD, .FLAC)
    # achados pelo índice da pasta, como no tidal.
    import unicodedata

    # Variantes só-marcador (🅴/[E]/sem): nome alternativo só com
    # identidade provada (DEEZER_ID ou ISRC), nunca homônimo.
    nomes = variantes_nome(nome)
    indice: dict[str, list[str]] = {}
    try:
        for entrada in os.listdir(pasta):
            indice.setdefault(unicodedata.normalize("NFC", entrada).casefold(), []).append(entrada)
    except OSError:
        pass
    isrc_pedido = (faixa_isrc or "").strip().upper().replace("-", "")
    for nome_candidato in nomes:
        for extensao in extensoes:
            alvo = nome_candidato + extensao
            # Literal primeiro; aliases caixa/Unicode depois, e
            # alias ambíguo só com identidade provada (devin #58).
            reais = [alvo] + [
                e for e in indice.get(unicodedata.normalize("NFC", alvo).casefold(), []) if e != alvo
            ]
            for real in reais:
                caminho = os.path.join(pasta, real)
                if not os.path.isfile(caminho):
                    continue
                tag = id_da_tag(caminho)
                if (
                    real != alvo
                    and sum(os.path.isfile(os.path.join(pasta, r)) for r in reais) > 1
                    and tag != faixa_id
                ):
                    continue  # alias ambíguo sem identidade provada
                if faixa_id and tag and tag != faixa_id:
                    continue
                isrc_tag = isrc_da_tag(caminho) if isrc_pedido and not tag else ""
                if isrc_tag and isrc_tag != isrc_pedido:
                    continue  # homônimo de outra gravação
                if (
                    nome_candidato != nome
                    and tag != faixa_id
                    and not (isrc_pedido and isrc_tag == isrc_pedido)
                ):
                    continue  # nome alternativo só com identidade provada
                if reutilizavel is not None and not reutilizavel(caminho):
                    continue  # prévia/MP3 de fallback não esconde o FLAC ao lado
                return caminho
    return ""


def _qualidade_existente(settings: Settings, caminho: str) -> str:
    """Qualidade real de arquivo já no disco (nunca rótulo genérico).

    Prévia existente: a da tag (``MP3 prévia 30s · 128 kbps``) vence;
    tag genérica/ausente é enriquecida sondando o arquivo. Devolver
    só ``MP3 prévia 30s`` fazia o estágio de letra apagar os kbps do
    COMMENT ao regravar (review devin PR #7).
    """
    da_tag = qualidade_da_tag(caminho)
    if not settings.preview:
        return _formatar_qualidade_real(caminho, da_tag)
    if "kbps" in da_tag or (da_tag and "prévia" not in da_tag.lower()):
        return da_tag  # qualidade real registrada (prévia c/ kbps ou completa)
    if not caminho.lower().endswith(".mp3"):
        return _formatar_qualidade_real(caminho, da_tag)
    sondada = sondar_preview(caminho)
    if "kbps" in sondada:
        return sondada
    return da_tag or sondada


def _arquivo_preview(caminho: str) -> bool:
    """Prévia de 30s identificada pela qualidade real do COMMENT."""
    return "prévia" in qualidade_da_tag(caminho).lower()


def _reutilizavel(settings: Settings, caminho: str) -> bool:
    """Arquivo existente satisfaz este pedido (pode pular o download)?

    Prévia nunca satisfaz pedido completo -- mesmo ID na pasta da
    prévia fazia o download completo ser pulado e o usuário ficava
    com 30 segundos (review devin PR #8). Com ``--no-fallback``, o
    existente também precisa atender à política do pedido: MP3 de
    fallback anterior não substitui o FLAC pedido (o teto Hi-Res
    aceita FLAC até CD, como na entrega; MP3 128 não atende MP3 320).
    Pedido de prévia aceita o que já está no disco (prévia ou faixa
    completa, que é mais do que o pedido).
    """
    if settings.preview:
        return True
    if _arquivo_preview(caminho):
        return False
    if settings.allow_quality_fallback:
        return True
    codec = os.path.splitext(caminho)[1].upper().lstrip(".")
    posto = posto_qualidade(_formatar_qualidade_real(caminho, qualidade_da_tag(caminho)), codec)
    if posto is None:
        # Sem posto sondado, só o codec prova: FLAC atende pedido de
        # FLAC; MP3 sem bitrate provado não atende MP3 320.
        return codec == "FLAC" if settings.quality >= 2 else settings.quality == 0
    return posto >= min(settings.quality, 2)


def _reutilizavel_pedido(settings: Settings, caminho: str, *, forcar: bool = False) -> bool:
    """``_reutilizavel`` com o alvo do ``--force``.

    Com ``--force``, existente da mesma faixa é o alvo a
    sobrescrever -- exceto prévia forçada: só prévia existente é
    alvo, faixa completa (esperada ou renomeada, ex.: playlist,
    onde prévia e completa moram na mesma pasta) nunca é apagada
    por 30 segundos (devin PR #60).
    """
    if forcar:
        return _arquivo_preview(caminho) if settings.preview else True
    return _reutilizavel(settings, caminho)


def _qualidade_plano(settings: Settings) -> str:
    # Qualidade real conhecida antes de baixar só a da prévia; o tier
    # pedido nunca é apresentado como qualidade entregue.
    return QUALIDADE_PREVIEW if settings.preview else ""


def planejar_album(
    settings: Settings,
    cliente: Any,
    faixas: list[Faixa],
    *,
    completo: bool = True,
    faixas_catalogo: list[Faixa] | None = None,
    _adotar_marcada: bool = True,
) -> PlanoLote:
    """Plano na pasta do álbum; ``completo=False`` é faixa avulsa.

    A faixa avulsa mora na pasta do álbum, mas o pedido é parcial:
    não consolida nem renomeia pasta etiquetada com base só nela
    (review devin PR #8). ``faixas_catalogo`` é a lista completa do
    álbum quando ``faixas`` é subconjunto filtrado (blacklist): só
    o Tracklist de créditos a usa (devin PR #68).
    """
    qualidade = _qualidade_plano(settings)
    etiqueta = "MP3 prévia" if settings.preview else ""
    pasta = pasta_album(settings, faixas[0], quality_tag=etiqueta) if faixas else settings.directory
    if faixas:
        from deezer_dl.configuracao.constants import (
            DEFAULT_FOLDER_FORMAT,
            LEGACY_FOLDER_FORMAT,
        )

        pasta_padrao = pasta
        # Legado só na transição do padrão: formato personalizado
        # do usuário nunca é anulado pela pasta antiga.
        if settings.folder_format == DEFAULT_FOLDER_FORMAT:
            pasta = _pasta_legada_existente(
                pasta,
                pasta_album(settings, faixas[0], quality_tag=etiqueta, formato=LEGACY_FOLDER_FORMAT),
            )
        if _adotar_marcada:
            # Retomada: ``[INCOMPLETE]`` do mesmo álbum (nome exato
            # ou variante etiquetada provada) é o destino -- sem
            # isto, baixar de novo criava a pasta final ao lado e
            # rebaixava/duplicava o áudio já entregue.
            bases = list(dict.fromkeys([pasta, pasta_padrao]))
            marcada = _adotar_pasta_marcada(settings, bases, faixas, etiquetada=True)
            if marcada:
                pasta = marcada
    return PlanoLote(
        faixas=faixas,
        pasta=pasta,
        qualidades={f.id: qualidade for f in faixas},
        album_completo=completo,
        faixas_catalogo=list(faixas_catalogo) if faixas_catalogo else [],
    )


def _playlist_associada(pasta: str, playlist_id: str) -> bool:
    """Associação gravada playlist->pasta prova a coleção legada."""
    if not playlist_id:
        return False
    try:
        with open(os.path.join(pasta, ".deezer-playlist-id"), encoding="utf-8") as fh:
            if fh.read().strip() == str(playlist_id):
                return True
    except OSError:
        pass
    try:
        with open(os.path.join(pasta, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
            return any(linha.strip().startswith(f"#contexto:playlist-id:{playlist_id}:") for linha in fh)
    except OSError:
        return False


def _dono_playlist_pasta(pasta: str) -> str:
    """ID de playlist registrado na pasta, ou ``""`` sem dono."""
    try:
        with open(os.path.join(pasta, ".deezer-playlist-id"), encoding="utf-8") as fh:
            dono = fh.read().strip()
            if dono:
                return dono
    except OSError:
        pass
    try:
        with open(os.path.join(pasta, ".missing.txt"), encoding="utf-8", errors="replace") as fh:
            for linha in fh:
                texto = linha.strip()
                if texto.startswith("#contexto:playlist-id:"):
                    return texto.removeprefix("#contexto:playlist-id:").split(":", 1)[0]
    except OSError:
        pass
    return ""


def planejar_playlist(
    settings: Settings,
    cliente: Any,
    nome: str,
    faixas: list[Faixa],
    *,
    colecao_completa: list[Faixa] | None = None,
    playlist_id: str = "",
) -> PlanoLote:
    """Plano de playlist; ``colecao_completa`` separa o todo do lote.

    Sem ela, ``faixas`` é a playlist inteira. No sync incremental o
    lote é só o novo/faltante e a coleção completa (ordem da conta)
    é quem reconcilia M3U/sentinela.
    """
    plano = planejar_album(settings, cliente, faixas, _adotar_marcada=False)
    from deezer_dl.configuracao.constants import (
        DEFAULT_PLAYLIST_FOLDER_FORMAT,
        LEGACY_PLAYLIST_FOLDER_FORMAT,
    )

    plano.pasta = pasta_playlist(settings, nome)
    pasta_padrao = plano.pasta
    if settings.playlist_folder_format == DEFAULT_PLAYLIST_FOLDER_FORMAT:
        # folder_format={release_type} grava álbuns direto em EP/:
        # áudio direto lá não prova playlist legada homônima.
        agrupador_album = settings.folder_format.strip().strip("/\\") == "{release_type}"
        legada = pasta_playlist(settings, nome, formato=LEGACY_PLAYLIST_FOLDER_FORMAT)
        plano.pasta = _pasta_legada_existente(
            plano.pasta,
            legada,
            audio_direto_evidencia=not agrupador_album,
            evidencia_colecao=_playlist_associada(legada, playlist_id),
        )
    # Retomada da playlist marcada: só com prova (associação
    # gravada, sentinela ou DEEZER_ID da coleção) -- nome igual
    # sozinho pode ser playlist homônima de outra conta.
    colecao = list(colecao_completa) if colecao_completa is not None else list(faixas)
    bases = list(dict.fromkeys([plano.pasta, pasta_padrao]))
    marcada = ""
    if colecao:
        for base in bases:
            for candidata in _variantes_marcadas_exatas(base):
                # Dono registrado divergente recusa mesmo com faixa
                # em comum: homônima de outra playlist não adota
                # nem sobrescreve associação/M3U da original
                # (review devin PR #102). Faixa em comum só prova
                # pasta sem dono registrado.
                dono = _dono_playlist_pasta(candidata)
                if dono and dono != str(playlist_id or ""):
                    continue
                ocupadas = [b for b in bases if _pasta_final_ocupada(b)]
                if ocupadas and not (
                    # Final ocupada pela homônima (dono divergente
                    # comprovado) não esconde a marcada da original
                    # com associação inequívoca (devin PR #102).
                    playlist_id
                    and dono == str(playlist_id)
                    and all(
                        _dono_playlist_pasta(b) and _dono_playlist_pasta(b) != str(playlist_id)
                        for b in ocupadas
                    )
                ):
                    continue
                if _playlist_associada(candidata, playlist_id) or _identidade_pasta_marcada(
                    candidata, colecao, exigir_prova=True
                ):
                    marcada = candidata
                    break
            if marcada:
                break
    if marcada:
        plano.pasta = marcada
    plano.tipo_destino = "playlist"
    plano.ordem_completa = True
    plano.colecao_completa = list(colecao_completa) if colecao_completa is not None else list(faixas)
    return plano


def _colecao_do_plano(plano: PlanoLote) -> list[Faixa]:
    """Coleção completa do plano, ou [] se o lote é subconjunto solto."""
    if plano.colecao_completa:
        return plano.colecao_completa
    return list(plano.faixas) if plano.ordem_completa else []


def _existentes_por_id(pasta: str) -> dict[str, str]:
    """DEEZER_ID -> caminho relativo à pasta, p/ reconciliar coleção.

    Varre a pasta e um nível de subpasta (disco CD 01/CD 02); arquivo
    sem ID na tag não entra (nome é resolvido pelo chamador).
    """
    achados: dict[str, str] = {}
    if not os.path.isdir(pasta):
        return achados
    for raiz, subpastas, arquivos in os.walk(pasta):
        if os.path.abspath(raiz) != os.path.abspath(pasta):
            subpastas[:] = []  # um nível (disco) basta
        for nome in sorted(arquivos):
            if not nome.lower().endswith(_EXTENSOES_CONHECIDAS):
                continue
            caminho = os.path.join(raiz, nome)
            faixa_id = id_da_tag(caminho)
            if not faixa_id:
                continue
            relativo = os.path.relpath(caminho, pasta)
            anterior = achados.get(faixa_id)
            # Completa vence prévia do mesmo ID: a prévia .mp3
            # ordena antes do .flac e entrava no M3U/retag no
            # lugar da completa (devin PR #8).
            if anterior is None or (
                _arquivo_preview(os.path.join(pasta, anterior)) and not _arquivo_preview(caminho)
            ):
                achados[faixa_id] = relativo
    return achados


def nomes_m3u_colecao(
    settings: Settings | None, plano: PlanoLote, resultados: list[ResultadoItem]
) -> list[str]:
    """Nomes do M3U na ordem da coleção completa (só arquivo no disco).

    Resultado do lote vence; faixa fora do lote entra pelo arquivo já
    baixado (DEEZER_ID ou nome esperado), nunca some porque o sync
    incremental só baixou um subconjunto (review devin PR #7).
    """
    colecao = _colecao_do_plano(plano)
    if not colecao:
        return []
    # Fila por ID na ordem dos resultados: faixa repetida na
    # playlist entra em cada posição, com o arquivo daquela
    # ocorrência (devin PR #7); dict por ID + dedup omitia.
    from collections import deque

    fila_resultado: dict[str, deque[str]] = {}
    for r in sorted(resultados, key=lambda item: item.posicao_lote or 0):
        if r.caminho and not r.erro:
            fila_resultado.setdefault(r.faixa.id, deque()).append(os.path.relpath(r.caminho, plano.pasta))
    faltam = [f for f in colecao if f.id not in fila_resultado]
    # Esperado por posição: repetida tem nome próprio (número da
    # playlist); dict por ID fazia a 1ª ocorrência apontar p/ o
    # arquivo da última.
    esperados: dict[int, str] = {}
    if settings is not None:
        for posicao, faixa in enumerate(colecao):
            if faixa.id in fila_resultado:
                continue
            nome_base = nome_arquivo(settings, faixa)
            # Pedido completo nunca resolve p/ prévia vizinha
            # (devin PR #8): .mp3 prévia ordena antes do .flac.
            reutilizavel = None if settings.preview else lambda caminho: not _arquivo_preview(caminho)
            esperado = _existente(
                plano.pasta, nome_base, faixa.id, reutilizavel=reutilizavel, faixa_isrc=faixa.isrc
            ) or _existente(
                plano.pasta,
                f"{nome_base} [{faixa.id}]",
                faixa.id,
                reutilizavel=reutilizavel,
                faixa_isrc=faixa.isrc,
            )
            if esperado:
                esperados[posicao] = os.path.basename(esperado)
    # Varredura por DEEZER_ID só p/ quem o nome esperado não resolveu
    # (arquivo renomeado/sufixado fora do padrão).
    existentes = (
        _existentes_por_id(plano.pasta)
        if any(pos not in esperados for pos, f in enumerate(colecao) if f.id in {x.id for x in faltam})
        else {}
    )
    nomes: list[str] = []
    for posicao, faixa in enumerate(colecao):
        fila = fila_resultado.get(faixa.id)
        nome = (
            (fila.popleft() if fila else "")
            or plano.caminhos_colecao.get(faixa.id)
            or esperados.get(posicao)
            or existentes.get(faixa.id, "")
        )
        # Repetida entra repetida: é a ordem da playlist.
        if nome and os.path.isfile(os.path.join(plano.pasta, nome)):
            nomes.append(nome)
    return nomes


def _chave_caminho(caminho: str) -> str:
    """Chave de colisão: caixa e normalização Unicode não distinguem.

    Em disco sem distinção de caixa (Windows, macOS padrão), Intro.mp3
    e intro.mp3 são o mesmo arquivo; reservar como distintos fazia a
    segunda gravação sobrescrever a primeira.
    """
    return unicodedata.normalize("NFC", caminho).casefold()


def _extensao_padrao(settings: Settings) -> str:
    if settings.preview:
        return ".mp3"
    return ".flac" if settings.quality >= 2 else ".mp3"


def _destino_livre(
    pasta: str,
    nome: str,
    faixa_id: str,
    usados: set[str],
    *,
    extensao: str = ".mp3",
    reutilizavel: Callable[[str], bool] | None = None,
    faixa_isrc: str = "",
    somente_extensao: bool = False,
) -> str:
    """Caminho reservado: existente da mesma faixa, ou nome sem colisão.

    ``usados`` guarda chaves de ``_chave_caminho`` já reservadas no lote.
    Existente que não satisfaz o pedido (prévia p/ download completo,
    MP3 de fallback com ``--no-fallback``) não é reservado nem
    sobrescrito: o destino novo convive com ele (outra extensão ou
    sufixo ``[ID]``), e o download acontece de verdade.
    """

    def _aceita(caminho: str) -> bool:
        return reutilizavel is None or reutilizavel(caminho)

    # Pedido MP3/prévia nunca reserva FLAC completo p/ sobrescrever;
    # pedido FLAC prefere FLAC e aceita MP3 como alvo de upgrade.
    # Extensão pedida primeiro (MP3 íntegro vence FLAC truncado
    # homônimo; FLAC pedido vence MP3), demais como reutilização.
    # Ajuste de extensão: alvo tem de ter a extensão pedida, senão
    # o MP3 de origem volta pelo ISRC e recebe áudio FLAC (devin).
    ordem_ext = (
        (extensao,)
        if somente_extensao
        else (extensao,) + tuple(e for e in _EXTENSOES_CONHECIDAS if e != extensao)
    )
    existente = _existente(
        pasta, nome, faixa_id, reutilizavel=reutilizavel, faixa_isrc=faixa_isrc, extensoes=ordem_ext
    )
    if existente and _chave_caminho(existente) not in usados:
        return existente
    candidato = os.path.join(pasta, nome + extensao)
    if _chave_caminho(candidato) not in usados:
        if not os.path.isfile(candidato):
            return candidato
        if id_da_tag(candidato) == faixa_id and _aceita(candidato):
            return candidato
    # Sufixo de homônimo entra antes do marcador: ``Um [42] 🅴``,
    # nunca ``Um 🅴 [42]``/``Um 🅴 (2)`` -- 🅴 é o último token.
    base_sem_marcador = limpar_marcador(nome)
    explicita_nome = tem_marcador(nome)

    def _slot_legado(nome_slot: str) -> tuple[str, bool]:
        """``(existente reservável, slot ocupado por outra gravação)``.

        Legado com marcador antes do sufixo (``Um 🅴 [42]``) é o
        mesmo slot do nome novo (``Um [42] 🅴``): só reserva com
        identidade provada (DEEZER_ID igual, ou sem ID com ISRC
        igual); sem prova ou outra gravação bloqueia o slot e o
        próximo sufixo é tentado -- ``--force`` nunca substitui
        homônimo não confirmado (devin PR #101).
        """
        if not explicita_nome:
            return "", False
        isrc_pedido = (faixa_isrc or "").strip().upper().replace("-", "")
        for variante in variantes_nome(nome_slot):
            if variante == nome_slot or not tem_marcador(variante):
                continue
            caminho = os.path.join(pasta, variante + extensao)
            if not os.path.isfile(caminho) or _chave_caminho(caminho) in usados:
                continue
            id_tag = id_da_tag(caminho)
            isrc_tag = isrc_da_tag(caminho) if isrc_pedido else ""
            provado = id_tag == faixa_id or (not id_tag and bool(isrc_pedido) and isrc_tag == isrc_pedido)
            if not provado:
                return "", True
            if _aceita(caminho):
                return caminho, False
            return "", True
        return "", False

    for sufixo in (f" [{faixa_id}]", f" [{faixa_id}] (2)", f" [{faixa_id}] (3)"):
        nome_sufixo = titulo_com_marcador(f"{base_sem_marcador}{sufixo}", explicita_nome)
        legado, ocupado_outro = _slot_legado(nome_sufixo)
        if legado:
            return legado
        if ocupado_outro:
            continue
        candidato = os.path.join(pasta, nome_sufixo + extensao)
        if _chave_caminho(candidato) in usados:
            continue
        if os.path.isfile(candidato) and id_da_tag(candidato) not in ("", faixa_id):
            continue
        if (
            os.path.isfile(candidato)
            and faixa_isrc
            and isrc_da_tag(candidato)
            and isrc_da_tag(candidato) != faixa_isrc.strip().upper().replace("-", "")
            and id_da_tag(candidato) != faixa_id
        ):
            continue  # homônimo de outra gravação (ISRC divergente)
        if os.path.isfile(candidato) and not _aceita(candidato):
            continue
        return candidato
    # Último recurso também não sobrescreve: contador sobe até
    # nome livre (ou da própria faixa).
    contador = len(usados)
    while True:
        nome_contador = titulo_com_marcador(f"{base_sem_marcador} [{faixa_id}] {contador}", explicita_nome)
        legado, ocupado_outro = _slot_legado(nome_contador)
        if legado:
            return legado
        if ocupado_outro:
            contador += 1
            continue
        candidato = os.path.join(pasta, nome_contador + extensao)
        isrc_candidato = isrc_da_tag(candidato) if os.path.isfile(candidato) else ""
        if _chave_caminho(candidato) not in usados and (
            not os.path.isfile(candidato)
            or (
                id_da_tag(candidato) in ("", faixa_id)
                and _aceita(candidato)
                and not (
                    faixa_isrc
                    and isrc_candidato
                    and isrc_candidato != faixa_isrc.strip().upper().replace("-", "")
                    and id_da_tag(candidato) != faixa_id
                )
            )
        ):
            return candidato
        contador += 1


def _elegivel_etiqueta_real(settings: Settings, plano: PlanoLote) -> bool:
    """Pasta pode ganhar/reconhecer a etiqueta de qualidade real?

    Em qualquer qualidade pedida (igual ao qobuz): a pasta padrão
    leva formato+qualidade real sondada -- ``[FLAC 16/44.1]`` no
    FLAC comum, Hi-Res real no teto, ``[MP3 320]`` no MP3, misto
    listando as reais sem prometer o teto. Prévia tem pasta própria
    (``[MP3 prévia]``) e playlist/retry não são renomeados.
    """
    return (
        not settings.preview and plano.tipo_destino == "album" and "{quality_tag}" in settings.folder_format
    )


def destino_exibicao(settings: Settings, plano: PlanoLote) -> str:
    """Pasta do DESTINO do painel, com a qualidade igual à pasta final.

    A pasta do plano nasce sem etiqueta (a real só é sondada do
    arquivo entregue, no fecho) e o painel mostrava ``Artista -
    Álbum (2026)`` enquanto a pasta final tinha ``[FLAC 16/44.1]``
    -- DESTINO sem qualidade mesmo a pasta tendo. Aqui a exibição
    usa, nesta ordem:

    1. a pasta do plano como está, se ela já traz etiqueta
       (variante adotada/marcada, prévia ``[MP3 prévia]``);
    2. a etiqueta **sondada** dos arquivos existentes das faixas do
       plano (DEEZER_ID provado, na pasta do plano ou numa variante
       etiquetada irmã) -- igual à que o fecho vai gravar;
    3. a etiqueta **prevista** do catálogo/pedido
       (``etiqueta_prevista``: ``[FLAC]``/``[FLAC 24]``/``[MP3 320]``,
       sem bits/taxa inventados nem teto 24/192).

    Só exibição: ``plano.pasta`` e a reserva de destinos não mudam.
    Playlist/retry e template sem ``{quality_tag}`` mostram a pasta
    real, como sempre (a pasta deles não ganha etiqueta).
    """
    if not _elegivel_etiqueta_real(settings, plano) or not plano.faixas:
        return plano.pasta
    if re.search(r"\[(?:FLAC|MP3|INCOMPLETE|IN PROGRESS)\b", os.path.basename(plano.pasta)):
        return plano.pasta  # já etiquetada (adotada/marcada/legada)
    etiqueta = _etiqueta_sondada_existente(settings, plano)
    if not etiqueta:
        etiqueta = etiqueta_prevista(plano.faixas, settings.quality)
    if not etiqueta:
        return plano.pasta
    destino = pasta_album(settings, plano.faixas[0], quality_tag=etiqueta)
    destino = _destino_legado_raiz(settings, plano.pasta, destino, plano.faixas[0])
    if _pasta_marcada(plano.pasta):
        destino = os.path.join(
            os.path.dirname(destino),
            "[INCOMPLETE] " + nome_sem_marcador_estado(os.path.basename(destino)),
        )
    return destino


def _etiqueta_sondada_existente(settings: Settings, plano: PlanoLote) -> str:
    """Etiqueta sondada dos existentes do plano, ou ``""``.

    Só arquivo com DEEZER_ID de faixa do plano conta (homônimo de
    outra coleção na mesma pasta não etiqueta o DESTINO); sondagem
    pelo cálculo do ultra-core (``etiqueta_pasta_de_arquivos``).
    """
    ids = {faixa.id for faixa in plano.faixas if faixa.id}
    if not ids:
        return ""
    candidatas = [plano.pasta]
    try:
        candidatas += _pastas_variantes_etiqueta(settings, plano.pasta, plano.faixas[0], excluir_preview=True)
    except Exception:
        pass
    arquivos: list[str] = []
    vistos: set[str] = set()
    for pasta in candidatas:
        if not os.path.isdir(pasta):
            continue
        for raiz, subpastas, nomes in os.walk(pasta):
            if os.path.abspath(raiz) != os.path.abspath(pasta):
                subpastas[:] = []  # um nível (disco) basta
            for nome in sorted(nomes):
                if not nome.lower().endswith(_EXTENSOES_CONHECIDAS):
                    continue
                caminho = os.path.join(raiz, nome)
                if caminho in vistos:
                    continue
                vistos.add(caminho)
                try:
                    # Prévia de 30s não etiqueta o DESTINO do pedido
                    # completo (Devin #108): ela mora em [MP3 prévia]
                    # e o completo grava na pasta da qualidade real.
                    if id_da_tag(caminho) in ids and not _arquivo_preview(caminho):
                        arquivos.append(caminho)
                except Exception:
                    continue
    if not arquivos:
        return ""
    try:
        return etiqueta_pasta_de_arquivos(arquivos)
    except Exception:
        return ""


def _nome_pasta_preview(settings: Settings, faixa: Faixa) -> str:
    """Nome da pasta de prévias gerada pelo modelo (``[MP3 prévia]``)."""
    return os.path.basename(pasta_album(settings, faixa, quality_tag="MP3 prévia"))


def _pastas_variantes_etiqueta(
    settings: Settings, pasta_base: str, faixa: Faixa, *, excluir_preview: bool = False
) -> list[str]:
    """Pastas irmãs da base com alguma etiqueta no lugar de ``{quality_tag}``.

    A entrega anterior renomeou ``Artista - Álbum (2026)`` para
    ``... [FLAC 24／192]`` (ou a etiqueta mista); sem reconhecer a
    variante, repetir o download procurava só na pasta sem etiqueta
    e baixava uma cópia extra (review devin PR #8). O prefixo/sufixo
    em volta de ``{quality_tag}`` vem do próprio formato; quem
    decide se o arquivo de lá é desta faixa é o DEEZER_ID da tag.
    ``excluir_preview`` tira a pasta de prévias da busca: download
    completo nunca reaproveita a prévia de 30s que mora lá.
    """
    marcador = "ZZETIQUETAZZ"
    caminho_marcador = pasta_album(settings, faixa, quality_tag=marcador)
    if marcador not in caminho_marcador:
        return []
    # Etiqueta pode estar em segmento intermediário
    # (Album/[{quality_tag}]/{album_title}): varre irmãs daquele
    # segmento e reconstrói o resto do caminho.
    antes, depois = caminho_marcador.split(marcador, 1)
    pai_segmento = os.path.dirname(antes) or "."
    prefixo = os.path.basename(antes)
    resto = depois.split(os.sep, 1)
    sufixo = resto[0]
    cauda = resto[1] if len(resto) > 1 else ""
    # Além do pai do segmento no modelo atual, varre o pai da base
    # planejada e a raiz da biblioteca: entrega legada (álbum direto
    # na raiz, antes do agrupador Album/) continua reconhecida.
    pais: list[str] = []
    extras = () if cauda else (os.path.dirname(pasta_base), settings.directory)
    for pai in (pai_segmento, *extras):
        if pai and os.path.abspath(pai) not in {os.path.abspath(x) for x in pais}:
            pais.append(pai)
    variantes: list[str] = []
    for pai in pais:
        try:
            entradas = sorted(os.listdir(pai))
        except OSError:
            continue
        for entrada in entradas:
            # ``[INCOMPLETE] X [FLAC ...]`` é a mesma variante
            # etiquetada, ainda incompleta: o marcador de estado
            # sai da comparação, o caminho real fica.
            limpa = nome_sem_marcador_estado(entrada)
            if not limpa.startswith(prefixo):
                continue
            if sufixo and not limpa.endswith(sufixo):
                continue
            meio = limpa[len(prefixo) : len(limpa) - len(sufixo) if sufixo else len(limpa)].strip()
            if meio in ("", "[]", "[ ]") or (excluir_preview and "MP3 prévia" in limpa):
                continue
            # Só etiqueta que o programa produz; agrupador (Playlist)
            # no lugar de {quality_tag} não é variante do álbum.
            if not any(formato in meio.upper() for formato in ("FLAC", "MP3", "AAC", "OGG", "OPUS")):
                continue
            caminho = os.path.join(pai, entrada, cauda) if cauda else os.path.join(pai, entrada)
            # Qualidade antes do título ([{quality_tag}]/{album_title}):
            # a entrega parcial mora em [FLAC...]/[INCOMPLETE] Disco --
            # marcador na folha da cauda também é a mesma variante,
            # senão repetir o download duplica as faixas entregues.
            caminhos = [caminho]
            if cauda:
                pai_cauda, folha_cauda = os.path.split(cauda)
                for marcador_estado in ("[INCOMPLETE] ", "[IN PROGRESS] "):
                    caminhos.append(os.path.join(pai, entrada, pai_cauda, marcador_estado + folha_cauda))
            for caminho in caminhos:
                if os.path.abspath(caminho) == os.path.abspath(pasta_base):
                    continue
                if os.path.isdir(caminho) and caminho not in variantes:
                    variantes.append(caminho)
    return variantes


def _pastas_legadas_ano_vazio(
    settings: Settings, pasta_base: str, faixa: Faixa, *, excluir_preview: bool = False
) -> list[str]:
    """Pastas antigas com ``()`` de ano vazio, p/ reconhecer entrega.

    Antes do colapso, álbum sem ano morava em ``Artista - Álbum ()``
    (e variantes etiquetadas). Repetir download/retag procura lá
    também, com identidade por DEEZER_ID; entrega nova usa o nome
    novo, sem ``()`` (devin PR #12).
    """
    if _ano_faixa(faixa) or "{year}" not in settings.folder_format:
        return []
    valores = {
        "album_artist": artista_principal(
            faixa.artista_album or faixa.artista, getattr(settings, "artists_with_comma", "")
        ),
        "artist": faixa.artista,
        "album": limpar_marcador(faixa.album),
        "album_title": limpar_marcador(faixa.album),
        "release_type": _rotulo_tipo(faixa),
        "explicit": MARCADOR if faixa.explicita else "",
        "year": "",
    }

    def legado(quality_tag: str) -> str:
        try:
            nome = (
                settings.folder_format.replace("/", "\x00").format(**valores, quality_tag=quality_tag).strip()
            )
        except (KeyError, IndexError, ValueError):
            return ""
        if not quality_tag:
            nome = nome.replace("[]", "").replace("[ ]", "").strip()
        return os.path.basename(_segmentos_pasta(nome))

    pai = os.path.dirname(pasta_base) or "."
    base = nome_sem_marcador_estado(os.path.basename(pasta_base))
    nome_preview = legado("MP3 prévia")
    pais = [pai]
    raiz_legada = os.path.dirname(pai)
    if raiz_legada and raiz_legada != pai:
        pais.append(raiz_legada)  # layout antigo: álbum direto na raiz
    # Pasta do plano primeiro: cópia provada nela (final legada
    # etiquetada adotada) vence a irmã marcada na reserva.
    candidatas: list[str] = [pasta_base]
    exata = legado("")
    if exata:
        # Final legada primeiro (mesmo sendo a pasta do plano):
        # cópia reutilizável nela vence a irmã marcada; marcada
        # só entra quando a final não tem arquivo adequado
        # (devin PR #102).
        candidatas += [os.path.join(p, exata) for p in pais]
        # Legada ``()`` marcada [INCOMPLETE] também é a entrega,
        # inclusive quando o plano já mora na legada final
        # (álbum dividido final/marcada: reaproveitar por ID).
        for p in pais:
            candidatas += _variantes_marcadas_exatas(os.path.join(p, exata))
    marcador = "ZZETIQUETAZZ"
    nome_marcador = legado(marcador)
    if marcador in nome_marcador:
        prefixo, sufixo = nome_marcador.split(marcador, 1)
        for pai_candidato in pais:
            try:
                entradas = sorted(os.listdir(pai_candidato))
            except OSError:
                entradas = []
            for entrada in entradas:
                limpa = nome_sem_marcador_estado(entrada)
                # Exclui pelo nome real, não pelo sem marcador:
                # irmã marcada etiquetada tem o mesmo nome limpo
                # da final e continua candidata (devin PR #102).
                if entrada in (base, exata) or not limpa.startswith(prefixo):
                    continue
                if sufixo and not limpa.endswith(sufixo):
                    continue
                meio = limpa[len(prefixo) : len(limpa) - len(sufixo) if sufixo else len(limpa)].strip()
                if meio in ("", "[]", "[ ]"):
                    continue
                candidatas.append(os.path.join(pai_candidato, entrada))
    saida = [c for c in dict.fromkeys(candidatas) if os.path.isdir(c)]
    if excluir_preview:
        saida = [c for c in saida if nome_sem_marcador_estado(os.path.basename(c)) != nome_preview]
    else:
        saida.sort(key=lambda c: nome_sem_marcador_estado(os.path.basename(c)) == nome_preview)
    return saida


def _existente_etiquetado(
    settings: Settings,
    faixa: Faixa,
    subpasta: str,
    usados: set[str],
    variantes: list[str],
    reutilizavel: Callable[[str], bool] | None = None,
) -> str:
    """Arquivo desta faixa já entregue numa pasta etiquetada, ou ``""``.

    Identidade inequívoca: só vale com DEEZER_ID da tag igual ao da
    faixa (homônimo sem ID ou de outra faixa nunca é reconhecido).
    """
    if reutilizavel is None:

        def reutilizavel(caminho: str) -> bool:
            return _reutilizavel(settings, caminho)

    nome = nome_arquivo(settings, faixa)
    for variante in variantes:
        pasta = os.path.join(variante, subpasta) if subpasta else variante
        for candidato_nome in (nome, f"{nome} [{faixa.id}]"):
            achado = _existente(
                pasta, candidato_nome, faixa.id, reutilizavel=reutilizavel, faixa_isrc=faixa.isrc
            )
            if achado and id_da_tag(achado) == faixa.id and _chave_caminho(achado) not in usados:
                return achado
    return ""


def reservar_destinos(settings: Settings, plano: PlanoLote) -> dict[int, str]:
    """Reserva um destino por faixa antes de despachar o lote.

    Sem reserva, duas faixas homônimas em paralelo encontram o destino
    vazio e a última gravação substitui a primeira. Destino já posto
    no plano (retry) é revalidado: se outra faixa ocupou o caminho
    salvo, reserva nome livre e atualiza a ordem do M3U. Arquivo
    renomeado à mão na pasta do plano continua sendo a entrega: o
    nome esperado existente vence, depois a varredura por
    ``DEEZER_ID`` (cache preguiçoso, só quando o nome não resolve --
    custo no a-Shell) e só então o nome livre. Álbum inteiro já
    entregue numa variante etiquetada é adotado inteiro (destinos e
    pasta do plano na variante), em qualquer qualidade; variante
    parcial não adota (devin PR #41: não dividir o álbum).
    """
    usados: set[str] = set()
    ext = _extensao_padrao(settings)
    # Reconhecer entrega etiquetada não exige pedido Hi-Res:
    # avulsa em qualidade 2 com FLAC já na pasta [FLAC ...]
    # duplicava p/ pasta sem etiqueta (devin PR #8). Renomear a
    # pasta pela etiqueta real vale em qualquer qualidade.
    elegivel = (
        not settings.preview
        and plano.tipo_destino == "album"
        and "{quality_tag}" in settings.folder_format
        # Álbum inteiro fora do Hi-Res não consolida variante
        # parcial faixa a faixa: reaproveitar 1 faixa etiquetada
        # dividia o álbum entre pastas se o resto falhasse (devin
        # PR #41). Variante com o álbum inteiro é adotada no
        # pré-passe abaixo, em qualquer qualidade; avulsa e Hi-Res
        # seguem por faixa. Renomear a pasta pela etiqueta real no
        # fecho vale em qualquer qualidade (_pasta_qualidade_real).
        and (settings.quality == QUALIDADE_HIRES or not plano.album_completo)
    )

    def reutilizavel(caminho: str) -> bool:
        # --force: existente da mesma faixa é o alvo a sobrescrever
        # (identidade por DEEZER_ID conferida à parte); prévia
        # forçada só mira prévia, nunca a faixa completa.
        return _reutilizavel_pedido(settings, caminho, forcar=plano.forcar)

    def subpasta_disco_de(faixa: Faixa) -> str:
        if (faixa.total_discos or 1) > 1 and not settings.multiple_disc_one_dir:
            # Álbum multidisco: subpasta por disco (prefixo do config),
            # igual aos irmãos; multiple_disc_one_dir junta tudo.
            prefixo = settings.multiple_disc_prefix.format(disc_number=faixa.disco or 1)
            return _limpar_nome(prefixo)
        return ""

    # Varredura por DEEZER_ID com cache preguiçoso por pasta: só
    # varre quando o nome esperado não resolveu (a-Shell), e a
    # mesma varredura serve pasta do plano, variantes e legadas.
    # Lista de candidatos por ID (não o caminho único de
    # _existentes_por_id, cujo contrato M3U/retag fica): MP3 de
    # fallback e FLAC renomeado do mesmo ID coexistem, e rejeitar
    # o primeiro por --no-fallback não pode esconder o segundo
    # (devin PR #60). Ordem: completa antes de prévia, extensão
    # pedida primeiro, depois caminho.
    ids_cache: dict[str, dict[str, list[str]]] = {}
    ordem_ext = (ext,) + tuple(e for e in _EXTENSOES_CONHECIDAS if e != ext)

    def ids_da_pasta(pasta: str) -> dict[str, list[str]]:
        if pasta not in ids_cache:
            candidatos: dict[str, list[tuple[bool, int, str]]] = {}
            if os.path.isdir(pasta):
                for raiz, subpastas, arquivos in os.walk(pasta):
                    if os.path.abspath(raiz) != os.path.abspath(pasta):
                        subpastas[:] = []  # um nível (disco) basta
                    for nome in sorted(arquivos):
                        if not nome.lower().endswith(_EXTENSOES_CONHECIDAS):
                            continue
                        caminho = os.path.join(raiz, nome)
                        faixa_id = id_da_tag(caminho)
                        if not faixa_id:
                            continue
                        extensao = os.path.splitext(nome)[1].lower()
                        candidatos.setdefault(faixa_id, []).append(
                            (
                                _arquivo_preview(caminho),
                                ordem_ext.index(extensao) if extensao in ordem_ext else len(ordem_ext),
                                caminho,
                            )
                        )
            ids_cache[pasta] = {
                faixa_id: [caminho for _previa, _ordem, caminho in sorted(lista)]
                for faixa_id, lista in candidatos.items()
            }
        return ids_cache[pasta]

    # Nome esperado existente de cada ocorrência de ID repetido
    # (lote + coleção completa) é protegido: ocorrência faltante
    # não toma o arquivo da repetida na varredura, senão o ajuste
    # de extensão do fallback aponta as duas p/ o mesmo arquivo
    # e o M3U repete o caminho (devin PR #60). Sem ID repetido,
    # nada é calculado (custo no a-Shell).
    protegidos_cache: dict[str, set[str]] | None = None

    def protegidos_por_id() -> dict[str, set[str]]:
        nonlocal protegidos_cache
        if protegidos_cache is None:
            protegidos_cache = {}
            # Lote e coleção trazem a mesma ocorrência: dedupe por
            # (ID, número, disco) p/ repetida ser só ocorrência real.
            vistas: set[tuple[str, int, int]] = set()
            todas: list[Faixa] = []
            for faixa in [*plano.faixas, *plano.colecao_completa]:
                chave = (faixa.id, faixa.numero or 0, faixa.disco or 1)
                if chave not in vistas:
                    vistas.add(chave)
                    todas.append(faixa)
            contagem: dict[str, int] = {}
            for faixa in todas:
                contagem[faixa.id] = contagem.get(faixa.id, 0) + 1
            repetidos = {faixa_id for faixa_id, total in contagem.items() if total > 1}
            # Mesmo reconhecimento de _existente: alias de caixa/
            # Unicode (.MP3, NFD) e nome com/sem marcador (🅴/[E]) do esperado
            # também é o arquivo daquela ocorrência (devin #60).
            indices: dict[str, dict[str, str]] = {}
            for faixa in todas:
                if faixa.id not in repetidos:
                    continue
                subpasta = subpasta_disco_de(faixa)
                pasta = os.path.join(plano.pasta, subpasta) if subpasta else plano.pasta
                if pasta not in indices:
                    try:
                        indices[pasta] = {
                            _chave_caminho(entrada): os.path.join(pasta, entrada)
                            for entrada in os.listdir(pasta)
                        }
                    except OSError:
                        indices[pasta] = {}
                nome = nome_arquivo(settings, faixa)
                candidatos = {
                    *variantes_nome(nome),
                    f"{nome} [{faixa.id}]",
                    f"{limpar_marcador(nome)} [{faixa.id}] {MARCADOR}",
                    f"{limpar_marcador(nome)} [{faixa.id}] [E]",
                }
                for candidato in candidatos:
                    for extensao in _EXTENSOES_CONHECIDAS:
                        caminho = indices[pasta].get(_chave_caminho(candidato + extensao), "")
                        if caminho and os.path.isfile(caminho):
                            protegidos_cache.setdefault(faixa.id, set()).add(_chave_caminho(caminho))
        return protegidos_cache

    def achado_por_id(pasta: str, faixa: Faixa, ocupados: set[str]) -> str:
        """Renomeado à mão com o DEEZER_ID desta faixa, ou ``""``."""
        nome = nome_arquivo(settings, faixa)
        proprios = {
            _chave_caminho(candidato)
            for candidato in (
                *variantes_nome(nome),
                f"{nome} [{faixa.id}]",
                f"{limpar_marcador(nome)} [{faixa.id}] {MARCADOR}",
                f"{limpar_marcador(nome)} [{faixa.id}] [E]",
            )
        }
        protegidos = protegidos_por_id().get(faixa.id, set())
        for achado in ids_da_pasta(pasta).get(faixa.id, []):
            if (
                _chave_caminho(achado) in protegidos
                and _chave_caminho(os.path.splitext(os.path.basename(achado))[0]) not in proprios
            ):
                continue  # é o nome esperado de outra ocorrência
            if os.path.isfile(achado) and reutilizavel(achado) and _chave_caminho(achado) not in ocupados:
                return achado
        return ""

    def esperado_na_raiz(raiz: str, faixa: Faixa, ocupados: set[str], *, exigir_id: bool) -> str:
        """Nome esperado existente sob a raiz (disco incluso), ou ``""``.

        Fora da pasta do plano (variante/legada) só vale com o
        DEEZER_ID provado na tag; na pasta do plano, homônimo sem
        ID continua valendo, como sempre.
        """
        subpasta = subpasta_disco_de(faixa)
        pasta = os.path.join(raiz, subpasta) if subpasta else raiz
        nome = nome_arquivo(settings, faixa)
        for candidato in (nome, f"{nome} [{faixa.id}]"):
            achado = _existente(pasta, candidato, faixa.id, reutilizavel=reutilizavel, faixa_isrc=faixa.isrc)
            if (
                achado
                and (
                    not exigir_id
                    or id_da_tag(achado) == faixa.id
                    or (faixa.isrc and isrc_da_tag(achado) == faixa.isrc.strip().upper().replace("-", ""))
                )
                and _chave_caminho(achado) not in ocupados
            ):
                return achado
        return ""

    def colecao_completa(raiz: str, *, exigir_id: bool) -> dict[int, str] | None:
        """Destinos se TODAS as faixas já moram reutilizáveis na raiz.

        Nome esperado primeiro, renomeado por DEEZER_ID depois;
        qualquer falta, prévia/MP3 que não satisfaz o pedido
        (``reutilizavel`` decide, ``--no-fallback`` incluso) ou
        colisão de caminho devolve ``None`` -- nunca mistura
        pastas nem reusa o mesmo arquivo p/ duas faixas.
        """
        ocupados: set[str] = set()
        destinos: dict[int, str] = {}
        for indice, faixa in enumerate(plano.faixas):
            caminho = esperado_na_raiz(raiz, faixa, ocupados, exigir_id=exigir_id) or achado_por_id(
                raiz, faixa, ocupados
            )
            if not caminho:
                return None
            destinos[indice] = caminho
            ocupados.add(_chave_caminho(caminho))
        return destinos

    def esperado_existente(caminho: str, faixa: Faixa) -> bool:
        """O destino reservado é um arquivo existente desta faixa?"""
        return os.path.isfile(caminho) and id_da_tag(caminho) in ("", faixa.id) and reutilizavel(caminho)

    def destino_na_pasta_do_plano(faixa: Faixa, pasta_faixa: str, ocupados: set[str]) -> str:
        """Nome esperado existente > renomeado por ID > nome livre.

        Sem a varredura, arquivo renomeado à mão com o DEEZER_ID
        certo na pasta do plano (álbum, avulsa, playlist, CD 02)
        duplicava o download ao lado dele; homônimo de outra
        faixa no nome esperado não esconde o renomeado certo, e
        prévia/MP3 de fallback renomeado não satisfaz o pedido
        completo (``reutilizavel``; com ``--force`` o renomeado é
        o alvo a sobrescrever). Repetida não reusa arquivo já
        reservado no lote (``ocupados``).
        """
        destino = _destino_livre(
            pasta_faixa,
            nome_arquivo(settings, faixa),
            faixa.id,
            ocupados,
            extensao=ext,
            reutilizavel=reutilizavel,
            faixa_isrc=faixa.isrc,
        )
        if esperado_existente(destino, faixa):
            return destino
        return achado_por_id(plano.pasta, faixa, ocupados) or destino

    def _audios(variante: str) -> int:
        return sum(
            1
            for _raiz, _pastas, arquivos in os.walk(variante)
            for nome in arquivos
            if nome.lower().endswith(_EXTENSOES_CONHECIDAS)
        )

    # Pré-passe: álbum inteiro já entregue numa variante
    # etiquetada ([FLAC 24／96] e afins) é adotado inteiro em
    # qualquer qualidade -- repetir em q2/q0/q1 criava a pasta
    # sem etiqueta e duplicava o álbum (só avulsa q2 e álbum q3
    # reconheciam). Só adota com TODAS as faixas reutilizáveis
    # na mesma variante (parcial mantém o fluxo atual, devin
    # PR #41) e nunca mistura variantes: várias completas,
    # desempate determinístico por mais áudios e depois nome.
    # Destinos e pasta do plano vão p/ a variante (espelho da
    # legada ()): capa/booklet/sentinela/preparo moram junto dos
    # áudios, inclusive multidisco. Renomear a etiqueta pela
    # qualidade real vale em qualquer qualidade
    # (_pasta_qualidade_real). Base (ou legada ()) já completa
    # mantém o fluxo atual: fora do Hi-Res a base vence a variante,
    # no Hi-Res a consolidação faixa a faixa de sempre decide.
    # Destino já posto (retry)
    # nunca é desviado p/ variante.
    if (
        plano.album_completo
        and not settings.preview
        and plano.tipo_destino == "album"
        and "{quality_tag}" in settings.folder_format
        and plano.faixas
        and not plano.destinos
    ):
        variantes = _pastas_variantes_etiqueta(settings, plano.pasta, plano.faixas[0], excluir_preview=True)
        completas = [
            (variante, destinos_variante)
            for variante in variantes
            if (destinos_variante := colecao_completa(variante, exigir_id=True)) is not None
        ]
        if completas and colecao_completa(plano.pasta, exigir_id=False) is None:
            legadas_completas = any(
                colecao_completa(legada, exigir_id=True) is not None
                for legada in _pastas_legadas_ano_vazio(
                    settings, plano.pasta, plano.faixas[0], excluir_preview=True
                )
            )
            if not legadas_completas:
                variante, destinos_variante = min(
                    completas,
                    key=lambda item: (-_audios(item[0]), os.path.basename(item[0]), item[0]),
                )
                plano.destinos.update(destinos_variante)
                plano.pasta = variante
                return plano.destinos

    variantes_cache: dict[tuple[str, str, object], list[str]] = {}
    legadas_vistas: list[str] = []
    for indice, faixa in enumerate(plano.faixas):
        destino = plano.destinos.get(indice, "")
        if destino:
            ocupado_outra = os.path.isfile(destino) and id_da_tag(destino) not in ("", faixa.id)
            # Destino salvo ocupado por prévia/MP3 de fallback que não
            # satisfaz o pedido também não é reutilizado.
            nao_satisfaz = os.path.isfile(destino) and not reutilizavel(destino)
            if (
                os.path.isfile(destino)
                and not ocupado_outra
                and not nao_satisfaz
                and _chave_caminho(destino) not in usados
            ):
                usados.add(_chave_caminho(destino))
                continue
            subpasta_salva = subpasta_disco_de(faixa)
            pasta_salva = os.path.join(plano.pasta, subpasta_salva) if subpasta_salva else plano.pasta
            if not os.path.isfile(destino) and _chave_caminho(destino) not in usados:
                # Destino salvo inexistente pode ser renomeação à
                # mão: nome esperado existente > renomeado por
                # DEEZER_ID na pasta da sentinela (CD 02 incluso);
                # sem achado, o nome salvo é o destino do retry.
                achado = destino_na_pasta_do_plano(faixa, pasta_salva, usados)
                if not esperado_existente(achado, faixa):
                    usados.add(_chave_caminho(destino))
                    continue
                novo = achado
            else:
                # Ocupado por outra faixa, não satisfaz o pedido ou
                # já reservado no lote: esperado > renomeado > livre.
                novo = destino_na_pasta_do_plano(faixa, pasta_salva, usados)
            antigos = {os.path.basename(destino), os.path.relpath(destino, plano.pasta)}
            plano.m3u_ordem = [
                os.path.relpath(novo, plano.pasta) if nome in antigos else nome for nome in plano.m3u_ordem
            ]
            plano.destinos[indice] = novo
            usados.add(_chave_caminho(novo))
            continue
        subpasta_disco = subpasta_disco_de(faixa)
        pasta_faixa = os.path.join(plano.pasta, subpasta_disco) if subpasta_disco else plano.pasta
        destino = ""
        if elegivel:
            # Entrega anterior já etiquetada é o destino final:
            # reconhecer por identidade antes de baixar outra cópia
            # para a pasta sem etiqueta (review devin PR #8).
            chave_album = (faixa.artista_album or faixa.artista, faixa.album, faixa.ano)
            if chave_album not in variantes_cache:
                variantes_cache[chave_album] = _pastas_variantes_etiqueta(
                    settings, plano.pasta, faixa, excluir_preview=not settings.preview
                )
            destino = _existente_etiquetado(
                settings, faixa, subpasta_disco, usados, variantes_cache[chave_album], reutilizavel
            )
            if not destino and variantes_cache[chave_album]:
                # Nome esperado não achou: varre a variante por
                # DEEZER_ID (arquivo renomeado à mão continua sendo
                # a entrega anterior, não motivo p/ outra cópia).
                for variante in variantes_cache[chave_album]:
                    destino = achado_por_id(variante, faixa, usados)
                    if destino:
                        break
            if not destino and not plano.album_completo and variantes_cache[chave_album]:
                # Faixa avulsa que falta no álbum já etiquetado entra
                # na pasta dele (a com mais áudios, se houver várias),
                # não numa pasta nova com a etiqueta só dela -- mas
                # existente na pasta do plano (nome esperado ou
                # renomeado por DEEZER_ID) vence: entrar na variante
                # duplicaria a faixa que já mora na base.
                destino_base = destino_na_pasta_do_plano(faixa, pasta_faixa, usados)
                if esperado_existente(destino_base, faixa):
                    destino = destino_base
                else:
                    variante_album = max(variantes_cache[chave_album], key=_audios)
                    pasta_variante = (
                        os.path.join(variante_album, subpasta_disco) if subpasta_disco else variante_album
                    )
                    destino = _destino_livre(
                        pasta_variante,
                        nome_arquivo(settings, faixa),
                        faixa.id,
                        usados,
                        extensao=ext,
                        reutilizavel=reutilizavel,
                        faixa_isrc=faixa.isrc,
                    )
        if not destino and plano.tipo_destino == "album":
            # Entrega antiga em pasta com () de ano vazio é a mesma
            # faixa (DEEZER_ID prova): reconhecer, não duplicar.
            legadas = _pastas_legadas_ano_vazio(
                settings, plano.pasta, faixa, excluir_preview=not settings.preview
            )
            legadas_vistas.extend(x for x in legadas if x not in legadas_vistas)
            # Por pasta, na ordem (final/plano primeiro): nome
            # esperado e renomeado por ID nela antes da irmã
            # marcada -- senão a cópia marcada com nome esperado
            # vence a renomeada da final (devin PR #102).
            for legada in legadas:
                destino = _existente_etiquetado(
                    settings, faixa, subpasta_disco, usados, [legada], reutilizavel
                ) or achado_por_id(legada, faixa, usados)
                if destino:
                    break
        if not destino:
            destino = destino_na_pasta_do_plano(faixa, pasta_faixa, usados)
        plano.destinos[indice] = destino
        usados.add(_chave_caminho(destino))
    # Entrega inteira reaproveitada numa pasta legada (): capa e
    # tracklist vão junto dos áudios, não numa pasta nova vazia.
    for legada in legadas_vistas:
        if plano.destinos and all(
            destino == legada or destino.startswith(legada + os.sep) for destino in plano.destinos.values()
        ):
            plano.pasta = legada
            break
    return plano.destinos


def localizar_arquivos_existentes(
    settings: Settings, plano: PlanoLote
) -> tuple[dict[str, str], dict[str, str]]:
    """Arquivos já no disco das faixas do plano, só leitura (retag).

    Devolve ``({faixa_id: caminho}, {faixa_id: pasta_raiz})``. Além
    da pasta do plano, álbum procura nas variantes etiquetadas
    (``[FLAC 24／192]``, mista, prévia por último): depois do
    download em qualidade 3 a pasta ganhou etiqueta e o
    ``--tag-only`` procurava só na pasta sem etiqueta, terminando
    com sucesso sem atualizar nada (review devin PR #8). Na variante
    só vale identidade inequívoca (DEEZER_ID da tag igual); na pasta
    do plano, arquivo sem ID com o nome esperado também vale, como
    antes. Nome esperado não achou: varre por DEEZER_ID (renomeado
    à mão continua sendo a entrega). Nada é movido nem gravado.
    """
    achados: dict[str, str] = {}
    raizes: dict[str, str] = {}
    if not plano.faixas:
        return achados, raizes
    variantes: list[str] = []
    if plano.tipo_destino == "album" and "{quality_tag}" in settings.folder_format:
        variantes = _pastas_variantes_etiqueta(settings, plano.pasta, plano.faixas[0])
        nome_preview = _nome_pasta_preview(settings, plano.faixas[0])
        # Completa etiquetada vence a prévia quando as duas existem.
        variantes.sort(key=lambda v: nome_sem_marcador_estado(os.path.basename(v)) == nome_preview)
    legadas = (
        _pastas_legadas_ano_vazio(settings, plano.pasta, plano.faixas[0])
        if plano.tipo_destino == "album"
        else []
    )
    # Retag também enxerga a pasta marcada do mesmo álbum (nome
    # exato; identidade por DEEZER_ID como nas variantes, pois a
    # raiz difere da pasta do plano).
    marcadas = _variantes_marcadas_exatas(plano.pasta) if plano.tipo_destino == "album" else []
    pastas = [
        plano.pasta,
        *[p for p in marcadas if p not in variantes],
        *variantes,
        *[p for p in legadas if p not in variantes and p not in marcadas],
    ]
    ids_cache: dict[str, dict[str, str]] = {}
    for faixa in plano.faixas:
        subpasta_disco = ""
        if (faixa.total_discos or 1) > 1 and not settings.multiple_disc_one_dir:
            prefixo = settings.multiple_disc_prefix.format(disc_number=faixa.disco or 1)
            subpasta_disco = _limpar_nome(prefixo)
        nome = nome_arquivo(settings, faixa)
        # Prévia na pasta do plano não esconde a completa
        # etiquetada: guarda a prévia e segue procurando
        # completa (devin PR #8); sem completa, prévia vale.
        previa_guardada: tuple[str, str] | None = None
        for raiz in pastas:
            pasta = os.path.join(raiz, subpasta_disco) if subpasta_disco else raiz
            for candidato_nome in (nome, f"{nome} [{faixa.id}]"):
                achado = _existente(
                    pasta,
                    candidato_nome,
                    faixa.id,
                    reutilizavel=lambda caminho: not _arquivo_preview(caminho),
                    faixa_isrc=faixa.isrc,
                )
                if not achado and previa_guardada is None:
                    previa = _existente(pasta, candidato_nome, faixa.id, faixa_isrc=faixa.isrc)
                    if previa and (raiz == plano.pasta or id_da_tag(previa) == faixa.id):
                        previa_guardada = (previa, raiz)
                if not achado:
                    continue
                if raiz != plano.pasta and id_da_tag(achado) != faixa.id:
                    continue  # variante: só com identidade provada
                achados[faixa.id] = achado
                raizes[faixa.id] = raiz
                break
            if faixa.id in achados:
                break
        if faixa.id not in achados and previa_guardada is not None:
            achados[faixa.id], raizes[faixa.id] = previa_guardada
        if faixa.id in achados:
            continue
        for raiz in pastas:
            if raiz not in ids_cache:
                ids_cache[raiz] = {
                    faixa_id: os.path.join(raiz, relativo)
                    for faixa_id, relativo in _existentes_por_id(raiz).items()
                }
            achado = ids_cache[raiz].get(faixa.id, "")
            if achado and os.path.isfile(achado):
                achados[faixa.id] = achado
                raizes[faixa.id] = raiz
                break
    return achados, raizes


def _ajustar_extensao(destino: str, extensao: str, pasta: str, settings: Settings, faixa: Faixa) -> str:
    base, atual = os.path.splitext(destino)
    if atual.lower() == extensao.lower():
        return destino
    candidato = base + extensao
    # Prévia nunca grava por cima da faixa completa no ajuste de
    # extensão (devin PR #60): completo existente bloqueia o
    # candidato e o destino livre só aceita prévia como alvo.
    isrc_candidato = isrc_da_tag(candidato) if os.path.isfile(candidato) else ""
    if os.path.isfile(candidato) and (
        id_da_tag(candidato) not in ("", faixa.id)
        or (
            faixa.isrc
            and isrc_candidato
            and isrc_candidato != faixa.isrc.strip().upper().replace("-", "")
            and id_da_tag(candidato) != faixa.id
        )
        or not _reutilizavel(settings, candidato)
        or (settings.preview and not _arquivo_preview(candidato))
    ):
        return _destino_livre(
            pasta,
            nome_arquivo(settings, faixa),
            faixa.id,
            set(),
            extensao=extensao,
            reutilizavel=lambda c: _arquivo_preview(c) if settings.preview else _reutilizavel(settings, c),
            faixa_isrc=faixa.isrc,
            somente_extensao=True,
        )
    return candidato


def _formatar_qualidade_real(caminho: str, fallback: str) -> str:
    """Enriquece ``fallback`` com bits/taxa ou bitrate reais lidos do arquivo."""
    info = sondar_qualidade(caminho)
    if info is None or not info.conhecida:
        return fallback
    rotulo = info.rotulo_curto
    if not rotulo or rotulo == "qualidade desconhecida":
        return fallback
    formato = info.formato or ""
    if formato and not rotulo.upper().startswith(formato.upper()):
        return f"{formato} {rotulo}"
    return rotulo


def _normalizar_entrega_letra(valor: Any) -> tuple[str, str]:
    """``(origem, erro)``; dublê/clone antigo devolve só a origem."""
    if isinstance(valor, tuple):
        return str(valor[0] or ""), str(valor[1] or "") if len(valor) > 1 else ""
    return str(valor or ""), ""


def _completar_letra(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    destino: str,
    qualidade_real: str,
    capa: bytes | None,
    capa_origem: str,
    apple_faixa: str,
    apple_album: str,
    etapa: Callable[[str], None] | None,
    *,
    force: bool = False,
    engine: Any = None,
    prefetch: dict[str, Any] | None = None,
    cancelar: threading.Event | asyncio.Event | None = None,
) -> tuple[str, str]:
    """Letra completa na matriz formato x local, nova ou existente.

    Devolve ``(origem, erro_operacional)``: origem p/ árvore/resumo
    e erro só quando a entrega falhou de verdade (ausência de letra
    nos provedores não é erro nem parcial).
    """
    if not settings.lyrics:
        return "", ""

    final_emitida = False

    def _etapa(texto: str) -> None:
        # Progresso nunca derruba a gravação (review PR #18). Etapa
        # final da letra uma vez só: "sem" depois de provedor (ou
        # provedor repetido) é falso erro na tela.
        nonlocal final_emitida
        if texto in ("letra:sem", "letra:sem-sync") or texto.startswith("letra: "):
            if final_emitida:
                return
            final_emitida = True
        if etapa is not None:
            try:
                etapa(texto)
            except Exception:
                pass

    # Pré-busca pronta: a busca já rodou junto do áudio (com linha
    # de demora/provedor se demorou); "Buscando letra" agora seria
    # falso. Sem pré-busca, a etapa abre como sempre.
    if prefetch is None:
        _etapa("letra:inicio")
    origem = ""
    erro_operacional = ""
    try:
        from deezer_dl.letras.servico import completar_letra, origem_letra

        resultado = completar_letra(
            settings,
            faixa,
            destino,
            cliente=cliente,
            etapa=_etapa,
            force=force,
            engine=engine,
            prefetch=prefetch,
            cancelar=cancelar,
        )
        origem = resultado.get("origem_mesclada") or origem_letra(resultado)
        _erro = str(resultado.get("error") or "")
        if (
            _erro
            and not resultado.get("alterada")
            and not resultado.get("ja_completa")
            and not any(
                marca in _erro
                for marca in (
                    "sem sincronia",
                    "duração divergente",
                    "existente melhor",
                    "descartada",
                    "sem bilíngue",
                    "preservada",
                )
            )
        ):
            erro_operacional = f"letra não completou ({_erro})"
        if not origem and resultado.get("ja_completa"):
            origem = tags_escrita.origem_do_comentario(destino, "letra")
            if origem:
                # Já completa: provedor/sincronia reais do COMMENT
                # (``LRCLIB · sincronizada · lrc/embutida``). Sem
                # sincronia nunca vira entrega nova (regra absoluta).
                partes = [parte.strip() for parte in origem.split("·")]
                sincronia = "sincronizada" if "sincronizada" in partes else "sem-sync"
                traducao = "|traducao" if any("tradução" in parte for parte in partes) else ""
                if sincronia == "sem-sync":
                    _etapa("letra:sem-sync")
                else:
                    _etapa(f"letra: {partes[0]}|{sincronia}{traducao}")
        if origem and not final_emitida:
            # Provedor do resultado mesmo se o serviço não emitiu
            # (dublê/compatível): a etapa final não some. Sem
            # sincronia nunca anuncia provedor
            # como entregue: é ``sem sincronizada`` e nada gravou.
            partes = [parte.strip() for parte in origem.split("·")]
            sincronia = "sincronizada" if "sincronizada" in partes else "sem-sync"
            traducao = "|traducao" if any("tradução" in parte for parte in partes) else ""
            if sincronia == "sem-sync":
                _etapa("letra:sem-sync")
            else:
                _etapa(f"letra: {partes[0]}|{sincronia}{traducao}")
        if not origem:
            _etapa("letra:sem-sync")
    except Exception as exc:
        erro_operacional = f"letra não completou ({type(exc).__name__})"
        # Letra gravada antes da falha não vira "sem letra": origem
        # registrada no COMMENT prova o que ficou no arquivo.
        origem = tags_escrita.origem_do_comentario(destino, "letra")
        if origem and not final_emitida:
            partes = [parte.strip() for parte in origem.split("·")]
            sincronia = "sincronizada" if "sincronizada" in partes else "sem-sync"
            if sincronia == "sem-sync":
                _etapa("letra:sem-sync")
            else:
                _etapa(f"letra: {partes[0]}|{sincronia}")
        elif not origem:
            _etapa("letra:sem-sync")
    if origem:
        # Tags em try próprio: falha aqui não apaga a letra já
        # gravada nem a origem devolvida (falso "Sem letra").
        try:
            # Só faltantes: letra nova não troca tag editada à mão
            # nem apaga valor com vazio; COMMENT deduplica.
            tags_escrita.completar_tags_faltantes(
                destino,
                faixa,
                multi=settings.multi_value_tags,
                qualidade_real=qualidade_real,
                letra_origem=origem,
                capa_origem=capa_origem if capa and settings.embed_art else "",
                apple_faixa=apple_faixa,
                apple_album=apple_album,
                omitir=tags_escrita.toggles_ligados(settings),
            )
        except Exception as exc:
            _etapa(f"tags:erro:{type(exc).__name__}")
            erro_operacional = erro_operacional or f"tags não completaram ({type(exc).__name__})"
    _etapa("tags")
    # Letra sincronizada provada no arquivo apaga erro de busca
    # anterior (ex.: candidata descartada depois de gravar).
    if origem and "sincronizada" in origem and erro_operacional.startswith("letra"):
        erro_operacional = ""
    return origem, erro_operacional


# Categorias estruturadas que cortam o adaptativo (AIMD): 429
# (``limite``), stall/pingando (``sem_dados``) e timeout
# (``sem_resposta``). O sinal vem da transferência a cada tentativa
# que falha -- recuperada ou definitiva (devin PR #64).
_CATEGORIAS_THROTTLE = frozenset({"limite", "sem_dados", "sem_resposta"})


def _sinal_throttle(falha: str, status_http: int | None = None) -> bool:
    return falha in _CATEGORIAS_THROTTLE or status_http == 429


def _reportar_throttle_download(exc: BaseException) -> None:
    """429/stall/timeout de rede corta o adaptativo (AIMD).

    Categoria estruturada primeiro (``ErroTransferencia.categoria``,
    incl. ``sem_dados``); o texto só é reserva p/ erro sem categoria
    (gateway resolvendo stream, cliente compatível).
    """
    if _sinal_throttle(str(getattr(exc, "categoria", "") or "")):
        reportar_throttle("limite do servidor ou rede instável")
        return
    texto = f"{type(exc).__name__} {exc}".lower()
    marcadores = (
        "429",
        "timeout",
        "timed out",
        "stall",
        "sem_dados",
        "sem_resposta",
        "servidor pingando",
        "rate limit",
        "limite de requisições",
    )
    if any(m in texto for m in marcadores):
        reportar_throttle("limite do servidor ou rede instável")


def trabalhadores_efetivos(settings: Settings, total: int) -> int:
    """Workers do lote: ``max_workers``, ou adaptativo ao tamanho.

    Adaptativo (``--adaptive-workers``): teto ``max_workers`` com
    limiter AIMD começando em ``ceil(sqrt(total))``, subindo com
    sucesso e cortando em throttle (429/stall/timeout).
    """
    teto = max(1, int(settings.max_workers))
    if total <= 0:
        return teto
    if not settings.adaptive_workers:
        return min(teto, total)
    # Adaptativo AIMD: teto é o configurado; o limiter começa em
    # ceil(sqrt(total)) e reage a sucesso/throttle durante o lote.
    return min(teto, total)


def trabalhadores_iniciais(settings: Settings, total: int) -> int:
    """Workers na largada (rótulo do painel): adaptativo começa
    em ``ceil(sqrt(total))`` e sobe até o teto; fixo é o efetivo."""
    efetivos = trabalhadores_efetivos(settings, total)
    if not settings.adaptive_workers or total <= 0:
        return efetivos
    return max(1, min(efetivos, math.ceil(math.sqrt(total))))


def _aviso_entrega(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    qualidade_real: str,
    codec: str,
) -> str:
    """Aviso da entrega: fallback com motivo real + faixa substituta.

    O motivo vem das tentativas recusadas registradas pelo cliente
    (categoria da Media API: entitlement/formato/DRM/região/...);
    sem registro, o aviso não afirma causa. Faixa substituta
    (``FALLBACK`` do Deezer) avisa mesmo na qualidade pedida --
    sucesso silencioso com outra faixa é falso sucesso.
    """
    entregas = getattr(cliente, "ultimas_entregas_stream", None)
    info = entregas.get(faixa.id, {}) if isinstance(entregas, dict) else {}
    if not isinstance(info, dict):
        info = {}
    motivo = ""
    tentativas = info.get("tentativas_recusadas")
    if isinstance(tentativas, list) and tentativas:
        pedido = str(info.get("formato_pedido") or "")
        relevantes = [
            item
            for item in tentativas
            if isinstance(item, dict) and (not pedido or item.get("formato") == pedido)
        ] or [item for item in tentativas if isinstance(item, dict)]
        motivo = "; ".join(
            dict.fromkeys(
                f"{item.get('formato')} [{item.get('categoria')}] {item.get('erro')}".strip()
                for item in relevantes
            )
        )
    avisos = []
    aviso = aviso_fallback(settings.quality, qualidade_real, codec, motivo=motivo)
    if aviso:
        avisos.append(aviso)
    # Sem aviso = posto entregue atende o pedido. FLAC_24 recusado
    # com FLAC sondado 24-bit (caso Takkra/Roni) é Hi-Res entregue,
    # não fallback: nenhum aviso espúrio pelo nome do formato.
    if info.get("faixa_substituta"):
        avisos.append(
            "faixa substituta entregue pelo Deezer "
            f"(pedida {info.get('faixa_original') or faixa.id}, "
            f"entregue {info.get('faixa_efetiva')}); "
            "nome/tags/pasta são da faixa pedida -- confira se é a mesma gravação"
        )
    return "; ".join(avisos)


_TRAVA_MUSICBRAINZ = threading.Lock()


def ids_musicbrainz(settings: Settings, faixa: Faixa) -> dict[str, Any] | None:
    """IDs do MusicBrainz conferidos (opt-in ``musicbrainz``/flag).

    Correspondência estrita do núcleo por ISRC (título, álbum e
    artista conferem); qualquer falha devolve ``None`` e a faixa é
    tagueada normalmente, só sem os IDs. Nunca levanta.
    """
    if not getattr(settings, "musicbrainz", False) or not faixa.isrc:
        return None
    try:
        from ultra_core.musicbrainz import lookup_matching

        # Serializado: cada worker abriria seu loop com asyncio.run e
        # o semáforo compartilhado do núcleo travaria entre loops
        # (review devin PR #10). O MusicBrainz pede 1 req/s mesmo.
        with _TRAVA_MUSICBRAINZ:
            return asyncio.run(
                lookup_matching(
                    isrc=faixa.isrc,
                    title=faixa.titulo,
                    album=faixa.album,
                    artists=tuple(faixa.artistas or [faixa.artista]),
                    artist_text=faixa.artista,
                    upc=faixa.upc,
                    duration=faixa.duracao_segundos,
                )
            )
    except Exception:
        return None


async def ids_musicbrainz_async(settings: Settings, faixa: Faixa) -> dict[str, Any] | None:
    """``ids_musicbrainz`` no laço, igual aos irmãos (sem ``asyncio.run``).

    A consulta do núcleo já é async e o limitador dele vive neste
    laço; qualquer falha devolve ``None`` e nunca levanta.
    """
    if not getattr(settings, "musicbrainz", False) or not faixa.isrc:
        return None
    try:
        from ultra_core.musicbrainz import lookup_matching

        return await lookup_matching(
            isrc=faixa.isrc,
            title=faixa.titulo,
            album=faixa.album,
            artists=tuple(faixa.artistas or [faixa.artista]),
            artist_text=faixa.artista,
            upc=faixa.upc,
            duration=faixa.duracao_segundos,
        )
    except Exception:
        return None


def _completar_existente(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    destino: str,
    *,
    capa: bytes | None,
    capa_origem: str,
    capa_pendente: Callable[[], tuple[bytes | None, str]] | None,
    apple_faixa: str,
    apple_album: str,
    etapa: Callable[[str], None] | None,
    engine: Any = None,
    prefetch: Any = None,
    cancelar: threading.Event | asyncio.Event | None = None,
) -> tuple[ResultadoItem | None, str]:
    """Audita e completa o existente; ``(None, motivo)`` = rebaixar.

    Áudio íntegro nunca é rebaixado: completa só capa (Apple provada
    troca Deezer; sem prova mantém e resume o motivo), letra
    (sincronizada de provedor troca sem-sincronia; sincronizada não
    regride; sem origem registrada pode ser manual e fica), tags
    faltantes (gênero/data/...) e COMMENT duplicado, sem apagar
    valor existente com vazio nem trocar valor diferente. Truncado/
    prévia/corrompido provado devolve motivo p/ o chamador rebaixar
    substituindo só após download íntegro. Incerto não declara
    completo: estado incompleto com motivo e ação. Capa/letra sem
    origem registrada (pode ser edição manual) é preservada sem
    esperar busca que nunca a trocaria e sem virar incompleto
    eterno na fila/retry: estado ``existente preservado``, com o
    motivo e a ação manual no detalhe -- não é falso sucesso.
    Etapas capa/letra/tags saem como no download novo (terminal e
    Atalho), com a final da letra uma vez só.
    """
    from deezer_dl.downloads.existente import (
        auditar_audio,
        auditar_capa,
        auditar_letra,
        capa_precisa_completar,
        dimensoes_imagem,
    )

    final_letra_emitida = False

    def _etapa(texto: str) -> None:
        nonlocal final_letra_emitida
        if texto in ("letra:sem", "letra:sem-sync") or texto.startswith("letra: "):
            if final_letra_emitida:
                return
            final_letra_emitida = True
        if etapa is not None:
            try:
                etapa(texto)
            except Exception:
                pass  # progresso nunca derruba o existente

    integridade = auditar_audio(settings, faixa, destino)
    if integridade.rebaixar:
        return None, f"existente {integridade.estado}: {integridade.motivo}"
    qualidade_existente = _qualidade_existente(settings, destino)
    ext_real = os.path.splitext(destino)[1].upper().lstrip(".") or "MP3"
    faltava: list[str] = []
    completado: list[str] = []
    restante: list[str] = []
    preservado: list[str] = []
    if integridade.estado == "incerto":
        restante.append(f"áudio incerto ({integridade.motivo}); ação: rebaixar com --force")
    _posto_existente = posto_qualidade(qualidade_existente, ext_real)
    if _posto_existente is not None and _posto_existente < min(settings.quality, 2):
        # Fallback aceito não é "completo" na qualidade pedida:
        # preservado com ação, sem loop de re-download do mesmo
        # fallback a cada execução (sonda fase 2).
        preservado.append(
            f"qualidade {qualidade_existente} abaixo da pedida; ação: dl --no-fallback ou --force"
        )
    # --- capa: Apple provada primeiro, Deezer última opção ---
    if settings.embed_art or settings.save_cover_file:
        _etapa("capa")
    capa_aud = auditar_capa(settings, destino)
    capa_origem_final = capa_aud.origem
    if capa_precisa_completar(settings, capa_aud) and capa_aud.estado == "desconhecida":
        # Sem origem registrada pode ser capa personalizada: nunca
        # é trocada sem --force, então esperar a busca da capa nova
        # é espera impossível e marcar incompleto é loop eterno de
        # fila/retry. Preserva e diz a ação manual, sem falso sucesso.
        preservado.append(
            "capa sem origem registrada mantida (pode ser personalizada); "
            "ação: tags --force-covers ou dl --force"
        )
    elif capa_precisa_completar(settings, capa_aud):
        rotulo_capa = (
            "sem capa"
            if not capa_aud.presente
            else (
                f"capa {capa_aud.estado.capitalize()}{f' {capa_aud.dimensoes}' if capa_aud.dimensoes else ''}"
            )
        )
        faltava.append(rotulo_capa)
        if capa is None and capa_pendente is not None:
            try:
                capa, capa_origem = capa_pendente()
            except Exception:
                capa, capa_origem = None, ""
        if capa and settings.embed_art:
            buscada_apple = capa_origem.lower().startswith("apple")
            dimensoes_buscada = dimensoes_imagem(capa)
            maior = False
            if dimensoes_buscada and capa_aud.dimensoes:
                try:
                    maior = int(dimensoes_buscada.split("×")[0]) > int(capa_aud.dimensoes.split("×")[0])
                except ValueError:
                    maior = False
            trocar = not capa_aud.presente or (capa_aud.estado == "deezer" and (buscada_apple or maior))
            if trocar:
                try:
                    from deezer_dl.biblioteca.local import embutir_capa

                    if embutir_capa(destino, capa, forcar=True):
                        capa_origem_final = capa_origem
                        destino_capa = capa_origem
                        if dimensoes_buscada and dimensoes_buscada not in destino_capa:
                            destino_capa += f" {dimensoes_buscada}"
                        completado.append(
                            f"capa {rotulo_capa.removeprefix('capa ')} → {destino_capa}"
                            if capa_aud.presente
                            else f"capa {destino_capa}"
                        )
                        if not buscada_apple and str(settings.cover_priority).startswith("apple"):
                            preservado.append(
                                f"capa Apple sem prova ({capa_origem}); ação: conferir edição ou --force"
                            )
                    else:
                        restante.append("capa não embutiu; ação: tags --force-covers")
                except Exception as exc:
                    restante.append(f"capa não embutiu ({type(exc).__name__}); ação: tags --force-covers")
            else:
                # Deezer mantida: origem buscada traz o motivo da Apple.
                motivo = capa_origem or "Apple não conferida nesta execução"
                preservado.append(f"capa Deezer mantida ({motivo}); ação: conferir edição ou --force")
        else:
            preservado.append("capa não encontrada nesta execução; ação: repetir ou tags --force-covers")
    # --- letra: sincronizada vence, sem regressão ---
    letra_origem_final = tags_escrita.origem_do_comentario(destino, "letra")
    if settings.lyrics:
        _etapa("letra:inicio")
        letra_aud = auditar_letra(settings, destino)
        quer_sync = True  # regra absoluta: plain é incompleta/upgrade
        from deezer_dl.letras.servico import alvos_upgrade_bilingue

        # Sincronizada monolíngue de provedor registrado busca
        # bilíngue melhor sem --force (fatia D); manual/sem idioma
        # alvo não entra e não vira incompleto eterno.
        # Alvo é por saída: outra saída sem sincronia não bloqueia
        # o upgrade da sincronizada monolíngue (devin PR #62).
        upgrade_bilingue = bool(
            alvos_upgrade_bilingue(settings, destino, saidas=letra_aud.saidas, origem=letra_aud.origem)
        )
        # Conversão local (sidecar/TTML/campo separado bilíngue)
        # também completa existente manual completa no destino:
        # sem rede, separada da decisão de buscar provedor
        # (devin PR #84).
        conversao_local = False
        try:
            from deezer_dl.letras.servico import converter_letra_local

            conversao_local = bool(
                converter_letra_local(settings, destino, somente_melhor=True, simular=True).get("alterada")
            )
        except Exception:
            conversao_local = False
        if letra_aud.estado == "ausente":
            faltava.append("sem letra")
        elif letra_aud.estado == "parcial":
            faltava.append("letra faltando em saída da config atual")
        elif letra_aud.estado == "sem_sincronia" and quer_sync:
            # Plana/metadata/manual: incompleta sob a config atual;
            # upgrade só entra se achar sincronizada válida, senão
            # a existente fica intacta (sem apagar/rebaixar).
            faltava.append(f"letra sem sincronia ({letra_aud.origem or 'manual'})")
        elif upgrade_bilingue:
            faltava.append("letra sincronizada sem tradução")
        elif conversao_local:
            faltava.append("letra bilíngue local por converter")
        if (
            letra_aud.estado in ("ausente", "parcial")
            or (letra_aud.estado == "sem_sincronia" and quer_sync)
            or upgrade_bilingue
            or conversao_local
        ):
            try:
                from deezer_dl.letras.servico import completar_letra, origem_letra

                # Pré-busca só é esperada se a letra realmente
                # precisa completar: existente completo não espera
                # busca nenhuma (callable preguiçoso do pipeline).
                captura = prefetch() if callable(prefetch) else prefetch
                resultado_letra = completar_letra(
                    settings,
                    faixa,
                    destino,
                    cliente=cliente,
                    etapa=_etapa,
                    engine=engine,
                    prefetch=captura,
                    cancelar=cancelar,
                )
                letra_alterada = bool(resultado_letra.get("alterada"))
                if letra_alterada:
                    letra_origem_final = (
                        resultado_letra.get("origem_mesclada")
                        or origem_letra(resultado_letra)
                        or letra_origem_final
                    )
                    completado.append(f"letra {letra_origem_final}")
                letra_depois = auditar_letra(settings, destino)
                _erro_letra = str(resultado_letra.get("error") or "")
                _ausencia = any(
                    marca in _erro_letra
                    for marca in ("sem sincronia", "duração divergente", "existente melhor", "descartada")
                )
                if (
                    _erro_letra
                    and not _ausencia
                    and not letra_alterada
                    and not resultado_letra.get("somente_upgrade_bilingue")
                ):
                    # Falha operacional (escrita/tempo): incompleto
                    # p/ retry, não preservado (devin PR #58).
                    restante.append(f"letra não completou ({_erro_letra}); ação: lyrics --force")
                elif letra_depois.estado in ("ausente", "parcial"):
                    preservado.append(
                        "sem letra sincronizada (só havia sem sincronia; descartada)"
                        if resultado_letra.get("descartada_sem_sincronia")
                        else "sem letra nos provedores (pode ser instrumental)"
                    )
                elif letra_depois.estado == "sem_sincronia" and quer_sync:
                    preservado.append(
                        "letra sem sincronia mantida (nenhum provedor sincronizado); ação: lyrics"
                    )
                elif upgrade_bilingue and resultado_letra.get("upgrade_sem_melhor"):
                    # Sem bilíngue melhor: preservado com ação, fora
                    # de incompleto/retry (ausência não é falha).
                    preservado.append(
                        "letra sincronizada sem tradução mantida "
                        "(nenhum provedor bilíngue); ação: lyrics --force"
                    )
                elif letra_depois.origem and not letra_alterada:
                    letra_origem_final = letra_depois.origem
            except Exception as exc:
                restante.append(f"letra não completou ({type(exc).__name__}); ação: lyrics --force")
        if not final_letra_emitida:
            # Final uma vez só, com a verdade do arquivo: provedor
            # registrado, manual preservada ou sem letra.
            if letra_origem_final:
                partes_letra = [parte.strip() for parte in letra_origem_final.split("·")]
                sincronia_letra = "sincronizada" if "sincronizada" in partes_letra else "sem-sync"
                traducao_letra = "|traducao" if any("tradução" in parte for parte in partes_letra) else ""
                if sincronia_letra == "sem-sync":
                    # Existente sem sincronia mantida/incompleta:
                    # nunca anunciada como entregue (foto Deezer).
                    _etapa("letra:sem-sync")
                else:
                    _etapa(f"letra: {partes_letra[0]}|{sincronia_letra}{traducao_letra}")
            elif auditar_letra(settings, destino).estado == "sem_sincronia":
                _etapa("letra:sem-sync")
            else:
                _etapa("letra:sem-sync")
    # --- COMMENT duplicado + tags faltantes ---
    comentarios_antes = tags_escrita.ler_comentarios(destino)
    comment_duplicado = bool(comentarios_antes) and (
        tags_escrita.deduplicar_comentario(comentarios_antes[0]) != comentarios_antes[0]
        or len(comentarios_antes) > 1
        and tags_escrita.comentarios_sem_duplicata(
            comentarios_antes, tags_escrita.deduplicar_comentario(comentarios_antes[0])
        )
        != comentarios_antes
    )
    if comment_duplicado:
        faltava.append("COMMENT duplicado")
    faltantes_antes = tags_escrita.tags_faltantes(
        destino,
        faixa,
        multi=settings.multi_value_tags,
        qualidade_real=qualidade_existente,
        capa_origem=capa_origem_final,
        letra_origem=letra_origem_final,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
        omitir=tags_escrita.toggles_ligados(settings),
    )
    rotulos_faltantes = [
        tags_escrita.ROTULOS_TAGS.get(chave, chave.lower()) for chave in faltantes_antes if chave != "COMMENT"
    ]
    if rotulos_faltantes:
        faltava.append("tags: " + "/".join(rotulos_faltantes))
    comment_faltava = "COMMENT" in faltantes_antes and not tags_escrita.comentario_tecnico_presente(destino)
    if comment_faltava and not comment_duplicado:
        # COMMENT técnico ausente/só nota do dono é falta provada:
        # completa do modelo + qualidade real, nota 08 preservada.
        faltava.append("COMMENT")
    try:
        # Origem nova de capa/letra substitui o slot antigo no
        # COMMENT (completar só faltantes não trocaria).
        if capa_origem_final and capa_origem_final != capa_aud.origem:
            tags_escrita.atualizar_slot_comentario(destino, "capa_embutida", capa_origem_final)
        origem_letra_antes = tags_escrita.origem_do_comentario(destino, "letra")
        if letra_origem_final and letra_origem_final != origem_letra_antes:
            tags_escrita.atualizar_slot_comentario(destino, "letra", letra_origem_final)
        alteradas = tags_escrita.completar_tags_faltantes(
            destino,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real=qualidade_existente,
            capa_origem=capa_origem_final,
            letra_origem=letra_origem_final,
            apple_faixa=apple_faixa,
            apple_album=apple_album,
            omitir=tags_escrita.toggles_ligados(settings),
        )
    except Exception as exc:
        alteradas = []
        restante.append(f"tags não completaram ({type(exc).__name__}); ação: tags --force")
    if alteradas:
        rotulos_alteradas = [
            tags_escrita.ROTULOS_TAGS.get(chave, chave.lower()) for chave in alteradas if chave != "COMMENT"
        ]
        if rotulos_alteradas:
            completado.append("tags: " + "/".join(rotulos_alteradas))
        if "COMMENT" in alteradas and comment_duplicado:
            completado.append("COMMENT deduplicado (notas 08 mantidas)")
        elif "COMMENT" in alteradas and comment_faltava:
            completado.append("COMMENT")
    faltantes_depois = tags_escrita.tags_faltantes(
        destino,
        faixa,
        multi=settings.multi_value_tags,
        qualidade_real=qualidade_existente,
        capa_origem=capa_origem_final,
        letra_origem=letra_origem_final,
        apple_faixa=apple_faixa,
        apple_album=apple_album,
        omitir=tags_escrita.toggles_ligados(settings),
    )
    rotulos_restantes = [
        tags_escrita.ROTULOS_TAGS.get(chave, chave.lower())
        for chave in faltantes_depois
        if chave != "COMMENT" or not tags_escrita.comentario_tecnico_presente(destino)
    ]
    if rotulos_restantes and not any("tags não completaram" in item for item in restante):
        restante.append("tags ainda faltando: " + "/".join(rotulos_restantes) + "; ação: tags --force")
    _etapa("tags")
    if restante:
        estado = "existente incompleto"
    elif preservado:
        estado = "existente preservado"
    elif faltava or completado:
        estado = "existente completado"
    else:
        estado = "existente completo"
    partes: list[str] = []
    if faltava:
        partes.append("faltava " + ", ".join(faltava))
    if completado:
        partes.append("completado " + ", ".join(completado))
    if preservado:
        partes.append("preservado " + "; ".join(preservado))
    if restante:
        partes.append("restante " + "; ".join(restante))
    if estado == "existente completo":
        prova = [f"áudio íntegro ({integridade.metodo})"]
        if capa_origem_final:
            prova.append(f"capa {capa_origem_final}")
        if letra_origem_final:
            prova.append(f"letra {letra_origem_final}")
        partes.append(", ".join(prova))
    return (
        ResultadoItem(
            faixa=faixa,
            caminho=destino,
            pulada=True,
            qualidade_real=qualidade_existente,
            tier=QUALITY_NAMES[settings.quality],
            codec=ext_real,
            aviso=(
                ""
                if settings.preview
                else aviso_fallback(
                    settings.quality,
                    _formatar_qualidade_real(destino, qualidade_da_tag(destino)),
                    ext_real,
                )
            ),
            capa_origem=capa_origem_final,
            letra_origem=letra_origem_final,
            estado=estado,
            detalhe_estado="; ".join(partes),
            letra_tentada=True,
        ),
        "",
    )


def _chamar_com_progresso(
    funcao: Callable[..., Any],
    *args: Any,
    progresso: Callable[[ProgressoTransferencia], None] | None,
    cancelar: threading.Event | asyncio.Event | None,
    **kwargs: Any,
) -> Any:
    """Chama o cliente passando progresso/cancelar só se ele aceita.

    Cliente real aceita; dublês/compatíveis antigos sem os parâmetros
    seguem funcionando sem shim de ``TypeError`` (que mascararia erro
    de dentro da chamada).
    """
    try:
        parametros: dict[str, inspect.Parameter] = dict(inspect.signature(funcao).parameters)
    except (TypeError, ValueError):
        parametros = {}
    aceita_tudo = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values())
    if progresso is not None and (aceita_tudo or "progresso" in parametros):
        kwargs["progresso"] = progresso
    if cancelar is not None and (aceita_tudo or "cancelar" in parametros):
        kwargs["cancelar"] = cancelar
    return funcao(*args, **kwargs)


def _settings_preservacao_letra(settings: Settings) -> Settings:
    """Matriz completa p/ preservar, separada da matriz de busca.

    ``--lyrics-location arquivo`` busca/grava só o ``.lrc`` nesta
    execução, mas substituir o áudio não pode apagar a letra
    embutida que já existia (devin PR #62): snapshot e
    restauração auditam formato×local inteiros.
    """
    import dataclasses

    return dataclasses.replace(settings, lyrics=True, lyrics_format="ambos", lyrics_location="ambos")


def _origem_restrita(origem: str, combos: set[tuple[str, str]]) -> str:
    """Origem só das combinações pedidas, parte por combinação."""
    from deezer_dl.letras.servico import _combo_da_origem, _combos_expandidos

    partes: list[str] = []
    for parte in (origem or "").split("; "):
        texto = parte.strip()
        if not texto:
            continue
        formato_parte, local_parte = _combo_da_origem(texto)
        cobertos = _combos_expandidos(formato_parte or "ambos", local_parte or "ambos")
        intersecao = cobertos & combos
        if not intersecao:
            continue
        if intersecao == cobertos and (formato_parte or local_parte):
            partes.append(texto)
            continue
        base = texto.rsplit(" · ", 1)[0] if (formato_parte or local_parte) else texto
        for formato, local in sorted(intersecao):
            partes.append(f"{base} · {formato}/{local}")
    return "; ".join(partes)


def _restaurar_letra_antiga(
    settings: Settings, destino: str, letra_antiga: dict[str, Any], letra_origem: str
) -> tuple[bool, str]:
    """Restaura só a saída antiga que a rebusca rebaixou (dl --force).

    Por combinação formato×local: saída antiga volta se a nova
    sumiu, perdeu a sincronia ou ficou de nível pior que a antiga
    registrada (bilíngue antiga x monolíngue nova). Origem antiga
    desconhecida também é preservada conservadoramente. Saída nova
    igual/melhor fica -- restaurar a embutida não desfaz a
    tradução nova do ``.lrc`` (devin PR #62). A origem final é
    recomposta saída a saída. Devolve (restaurou, origem final).
    """
    from deezer_dl.downloads.existente import auditar_letra
    from deezer_dl.letras.servico import idioma_alvo, nivel_origem_registrada

    auditoria_nova = auditar_letra(_settings_preservacao_letra(settings), destino)
    novas = {(s["formato"], s["local"]): s for s in auditoria_nova.saidas}
    antigas = list(letra_antiga.get("saidas") or [])
    if not antigas:
        antigas = [
            {
                "formato": formato,
                "local": local,
                "existe": True,
                "sincronizada": bool(letra_antiga.get("sincronizada")),
            }
            for formato, local in novas
        ]
    origem_antiga = str(letra_antiga.get("origem") or "")
    origem_nova = letra_origem or auditoria_nova.origem
    restaurar: set[tuple[str, str]] = set()
    for saida_antiga in antigas:
        if not saida_antiga.get("existe"):
            continue
        combo = (saida_antiga["formato"], saida_antiga["local"])
        nova = novas.get(combo)
        if nova is None:
            continue
        if not nova["existe"] or (saida_antiga.get("sincronizada") and not nova["sincronizada"]):
            restaurar.add(combo)
            continue
        nivel_antigo = nivel_origem_registrada(origem_antiga, combo[0], combo[1], alvo=idioma_alvo(settings))
        if saida_antiga.get("sincronizada") and nivel_antigo is None:
            restaurar.add(combo)
            continue
        if nivel_antigo is not None:
            nivel_novo = nivel_origem_registrada(origem_nova, combo[0], combo[1], alvo=idioma_alvo(settings))
            if nivel_novo is None or nivel_antigo[0] < nivel_novo[0]:
                restaurar.add(combo)
    if not restaurar:
        return False, letra_origem
    valores_restaurar: dict[str, list[str]] = {}
    if ("lrc", "embutida") in restaurar and letra_antiga.get("lyrics"):
        valores_restaurar["LYRICS"] = list(letra_antiga["lyrics"])
    if ("ttml", "embutida") in restaurar and letra_antiga.get("lyrics_ttml"):
        valores_restaurar["LYRICS_TTML"] = list(letra_antiga["lyrics_ttml"])
    # Identificação antiga nas tags volta junto do formato
    # restaurado (tipo/marcador do formato; fonte/bilinguismo/
    # idioma quando o LRC embutido volta): marcador ``nenhuma`` da
    # candidata monolíngue rebaixada não pode ficar rotulando a
    # tradução humana restaurada.
    tags_letra_antiga = dict(letra_antiga.get("tags_letra") or {})
    remover_tags_letra: list[str] = []
    for formato in ("lrc", "ttml"):
        if (formato, "embutida") not in restaurar:
            continue
        campo_tipo = f"lyrics_translation_kind_{formato}"
        if tags_letra_antiga.get(campo_tipo):
            valores_restaurar[campo_tipo.upper()] = list(tags_letra_antiga[campo_tipo])
        else:
            remover_tags_letra.append(campo_tipo.upper())
    if ("lrc", "embutida") in restaurar:
        for campo in ("lyrics_source", "lyrics_bilingual", "lyrics_lang"):
            if tags_letra_antiga.get(campo):
                valores_restaurar[campo.upper()] = list(tags_letra_antiga[campo])
            else:
                remover_tags_letra.append(campo.upper())
    if valores_restaurar or remover_tags_letra:
        tags_escrita.gravar_valores(destino, valores_restaurar, removidas=remover_tags_letra)
    base_nova = os.path.splitext(destino)[0]
    for formato in ("lrc", "ttml"):
        if (formato, "arquivo") not in restaurar:
            continue
        conteudo_sidecar = dict(letra_antiga.get("sidecars") or {}).get(f".{formato}")
        if conteudo_sidecar is None:
            continue
        try:
            with open(base_nova + f".{formato}", "wb") as fh_sidecar:
                fh_sidecar.write(conteudo_sidecar)
        except OSError:
            pass  # sidecar somente leitura não derruba o re-download
    origem_restaurada = _origem_restrita(origem_antiga, restaurar)
    origem_final = "; ".join(
        parte
        for parte in (
            _origem_restrita(origem_nova, set(novas) - restaurar),
            origem_restaurada,
        )
        if parte
    )
    if not origem_final:
        sincronizada_antiga = any(
            saida.get("sincronizada") and (saida["formato"], saida["local"]) in restaurar for saida in antigas
        )
        origem_final = (
            "anterior · sincronizada · origem não registrada"
            if sincronizada_antiga
            else "anterior · sem sincronização"
        )
    # Não atribui à letra antiga a fonte nova que foi desfeita.
    tags_escrita.atualizar_slot_comentario(destino, "letra", origem_final)
    return True, origem_final


def baixar_faixa(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    pasta: str,
    *,
    capa: bytes | None = None,
    destino_reservado: str = "",
    capa_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    etapa: Callable[[str], None] | None = None,
    letra_no_worker: bool = True,
    capa_pendente: Callable[[], tuple[bytes | None, str]] | None = None,
    forcar: bool = False,
    progresso_download: Callable[[ProgressoTransferencia], None] | None = None,
    cancelar: threading.Event | None = None,
    motor_letra: Any = None,
    obter_prefetch_letra: Callable[[], dict[str, Any] | None] | None = None,
    inicio: Callable[[], None] | None = None,
) -> ResultadoItem:
    # Pipeline: com letra_no_worker=False a letra é estágio próprio do
    # baixar_plano; capa_pendente resolve a capa (busca sobreposta ao
    # download) só na hora de gravar as tags. Existente é auditado e
    # completado no worker (letra inclusive) p/ o estado sair certo
    # sem o pipeline rebuscar; ``forcar`` (dl --force) rebaixa e
    # sobrescreve pela config atual, sem prompt.
    ext_padrao = _extensao_padrao(settings)
    motivo_rebaixar = ""
    substituir_antigo = ""
    forcar_existente = False
    letra_sync_antiga: dict[str, Any] = {}
    letra_restaurada = False
    comentario_antigo = ""
    tags_antigas: dict[str, list[str]] = {}

    def _etapa(texto: str) -> None:
        if etapa is not None:
            try:
                etapa(texto)
            except Exception:
                pass  # progresso nunca derruba o download

    def _inicio() -> None:
        # Largada só depois da auditoria do existente, igual ao
        # qobuz: existente sai só ``Pulando:`` (nunca ``Baixando:``
        # antes), e sem ARL/prévia não há largada falsa.
        if inicio is not None and (settings.preview or getattr(cliente, "tem_arl", False)):
            try:
                inicio()
            except Exception:
                pass  # progresso nunca derruba o download

    def _prefetch() -> dict[str, Any] | None:
        if obter_prefetch_letra is None:
            return None
        try:
            return obter_prefetch_letra()
        except Exception:
            return None

    def _letra(destino_letra: str, qualidade_letra: str) -> tuple[str, str]:
        if letra_no_worker or motivo_rebaixar or forcar:
            return _normalizar_entrega_letra(
                _completar_letra(
                    settings,
                    cliente,
                    faixa,
                    destino_letra,
                    qualidade_letra,
                    capa,
                    capa_origem,
                    apple_faixa,
                    apple_album,
                    etapa,
                    force=forcar,
                    engine=motor_letra,
                    prefetch=_prefetch(),
                    cancelar=cancelar,
                )
            )
        return "", ""

    def _existente(destino_existente: str) -> ResultadoItem | None:
        """Completa o existente ou marca rebaixar (None)."""
        nonlocal motivo_rebaixar, substituir_antigo, forcar_existente, letra_sync_antiga
        nonlocal comentario_antigo, tags_antigas
        if os.path.isfile(destino_existente):
            # Force/reparo não apaga nota 08 nem tag local que o
            # catálogo não fornece (review devin PR #23).
            try:
                from deezer_dl.biblioteca.local import _tags as _tags_snapshot

                comentario_antigo = tags_escrita.ler_comentario(destino_existente)
                tags_antigas = {
                    str(k): [str(v) for v in valores]
                    for k, valores in _tags_snapshot(destino_existente).items()
                }
            except Exception:
                comentario_antigo, tags_antigas = "", {}
        if os.path.isfile(destino_existente):
            # Sincronizada nunca regride, nem com --force: se a
            # rebusca não entregar sincronizada, a antiga volta.
            try:
                from deezer_dl.biblioteca.local import _tags as _tags_antigas
                from deezer_dl.biblioteca.local import letra_embutida as _letra_antiga
                from deezer_dl.downloads.existente import auditar_letra as _auditar_letra_antiga

                auditoria_antiga = _auditar_letra_antiga(
                    _settings_preservacao_letra(settings), destino_existente
                )
                if auditoria_antiga.estado != "ausente":
                    tags_antigas = _tags_antigas(destino_existente)
                    base_antiga = os.path.splitext(destino_existente)[0]
                    letra_sync_antiga = {
                        "sincronizada": auditoria_antiga.estado == "sincronizada",
                        "saidas": [dict(saida) for saida in auditoria_antiga.saidas],
                        "origem": auditoria_antiga.origem,
                        "lyrics": [_letra_antiga(destino_existente)]
                        if _letra_antiga(destino_existente)
                        else list(tags_antigas.get("lyrics") or []),
                        "lyrics_ttml": list(tags_antigas.get("lyrics_ttml") or []),
                        # Origem/tipo por formato capturados antes de
                        # substituir o áudio: restaurar a letra antiga
                        # também restaura a identificação dela nas
                        # tags (fonte/bilinguismo/tipo/marcador), sem
                        # deixar o marcador da candidata rebaixada.
                        "tags_letra": {
                            chave: list(tags_antigas[chave])
                            for chave in (
                                "lyrics_source",
                                "lyrics_bilingual",
                                "lyrics_lang",
                                "lyrics_translation_kind_lrc",
                                "lyrics_translation_kind_ttml",
                            )
                            if tags_antigas.get(chave)
                        },
                        "sidecars": {
                            ext: open(base_antiga + ext, "rb").read()
                            for ext in (".lrc", ".ttml")
                            if os.path.isfile(base_antiga + ext)
                        },
                    }
            except Exception:
                letra_sync_antiga = {}
        if forcar:
            forcar_existente = True
            substituir_antigo = destino_existente
            return None
        resultado, motivo = _completar_existente(
            settings,
            cliente,
            faixa,
            destino_existente,
            capa=capa,
            capa_origem=capa_origem,
            capa_pendente=capa_pendente,
            apple_faixa=apple_faixa,
            apple_album=apple_album,
            etapa=etapa,
            engine=motor_letra,
            prefetch=_prefetch,
            cancelar=cancelar,
        )
        if resultado is None:
            motivo_rebaixar = motivo
            substituir_antigo = destino_existente
        return resultado

    if destino_reservado:
        destino = destino_reservado
        pasta = os.path.dirname(destino) or pasta
        if os.path.isfile(destino) and (
            id_da_tag(destino) not in ("", faixa.id) or (not forcar and not _reutilizavel(settings, destino))
        ):
            # Reservado ocupado por outra faixa, prévia ou MP3 de
            # fallback que não satisfaz o pedido: destino novo, sem
            # pular a transferência nem sobrescrever o existente.
            # Com --force, prévia/fallback da mesma faixa é o alvo.
            destino = _destino_livre(
                pasta,
                nome_arquivo(settings, faixa),
                faixa.id,
                set(),
                extensao=ext_padrao,
                reutilizavel=lambda c: _reutilizavel_pedido(settings, c, forcar=forcar),
                faixa_isrc=faixa.isrc,
            )
            pasta = os.path.dirname(destino) or pasta
        if os.path.isfile(destino) and id_da_tag(destino) in ("", faixa.id):
            resultado_existente = _existente(destino)
            if resultado_existente is not None:
                return resultado_existente
    else:
        nome = nome_arquivo(settings, faixa)
        destino = _destino_livre(
            pasta,
            nome,
            faixa.id,
            set(),
            extensao=ext_padrao,
            reutilizavel=lambda c: _reutilizavel_pedido(settings, c, forcar=forcar),
            faixa_isrc=faixa.isrc,
        )
        if os.path.isfile(destino) and (forcar or _reutilizavel(settings, destino)):
            resultado_existente = _existente(destino)
            if resultado_existente is not None:
                return resultado_existente

    _inicio()
    _etapa("download")
    inicio_transferencia = time.monotonic()
    if settings.preview:
        item_preview = f"{faixa.artista} — {faixa.titulo}".strip(" —")
        with vigiar(
            "baixando prévia oficial",
            servico="Deezer",
            item=item_preview,
        ) as espera_preview:

            def _progresso_preview(prog: ProgressoTransferencia) -> None:
                espera_preview.atualizar(
                    item=f"{item_preview} · {formatar_progresso(prog)}",
                    motivo="limite" if "HTTP 429" in prog.motivo else "rede",
                    tentativa=prog.tentativa,
                    total_tentativas=prog.total_tentativas,
                )
                if progresso_download is not None:
                    progresso_download(prog)

            try:
                conteudo = _chamar_com_progresso(
                    cliente.baixar_preview,
                    faixa,
                    progresso=_progresso_preview,
                    cancelar=cancelar,
                )
            except Exception as exc:
                _reportar_throttle_download(exc)
                if motivo_rebaixar or forcar_existente:
                    raise DownloadError(
                        f"{motivo_rebaixar or 'existente com --force'}; re-download falhou: {exc}; "
                        "arquivo original mantido"
                    ) from exc
                raise
        if not conteudo:
            raise DownloadError(f"{faixa.titulo or faixa.id}: prévia vazia")
        qualidade_real = QUALIDADE_PREVIEW
        extensao = ".mp3"
        # Reparo de existente FLAC truncado: prévia MP3 nunca
        # grava no caminho .flac (devin PR #58).
        destino = _ajustar_extensao(destino, extensao, pasta, settings, faixa)
        codec = "MP3"
        letra = ""
    elif getattr(cliente, "tem_arl", False):
        try:
            conteudo, qualidade_real, extensao, codec = _chamar_com_progresso(
                cliente.baixar_stream_completo,
                faixa,
                progresso=progresso_download,
                cancelar=cancelar,
                qualidade=settings.quality,
                allow_fallback=settings.allow_quality_fallback,
            )
        except Exception as exc:
            _reportar_throttle_download(exc)
            if motivo_rebaixar or forcar_existente:
                raise DownloadError(
                    f"{motivo_rebaixar or 'existente com --force'}; re-download falhou: {exc}; "
                    "arquivo original mantido"
                ) from exc
            raise
        if not conteudo:
            raise DownloadError(f"{faixa.titulo or faixa.id}: stream vazio")
        destino = _ajustar_extensao(destino, extensao, pasta, settings, faixa)
        if (
            not motivo_rebaixar
            and not forcar
            and os.path.isfile(destino)
            and id_da_tag(destino) == faixa.id
            and _reutilizavel(settings, destino)
        ):
            resultado_existente = _existente(destino)
            if resultado_existente is not None:
                return resultado_existente
            # Truncado/corrompido na extensão entregue: o conteúdo já
            # baixado substitui esse arquivo na gravação abaixo.
        letra = ""
    else:
        raise StreamProtegidoError(
            (f"{motivo_rebaixar}; arquivo original mantido; " if motivo_rebaixar else "")
            + f"{faixa.titulo or faixa.id}: stream completo do Deezer é protegido; "
            "faça login com ARL (`dzdl login` ou `dzdl login --browser`) para baixar a faixa completa, "
            "ou use --preview para a prévia oficial de 30s"
        )

    if not settings.preview:
        marcadores_drm = detectar_drm(conteudo, getattr(cliente, "ultimos_headers_stream", None))
        if marcadores_drm:
            raise DownloadError(
                f"{faixa.titulo or faixa.id}: DRM/proteção -- DRM detectado na entrega ("
                + ", ".join(marcadores_drm)
                + "); nada foi gravado e nenhum contorno é tentado"
            )
    if not formato_entregue_confere(conteudo, codec):
        raise DownloadError(
            f"{faixa.titulo or faixa.id}: formato entregue não confere "
            f"(esperado {codec}, assinatura {assinatura_audio(conteudo)}); "
            "nada foi gravado e a entrega não conta como sucesso"
        )
    os.makedirs(pasta, exist_ok=True)
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".dzdl-", suffix=extensao)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(conteudo)
        if settings.preview:
            qualidade_real = sondar_preview(temporario)
        else:
            qualidade_real = _formatar_qualidade_real(temporario, qualidade_real)
        if settings.verify_after_download:
            from deezer_dl.downloads.verificacao import verificar_audio

            ok, motivo = verificar_audio(temporario, ffmpeg_location=settings.ffmpeg_location)
            if not ok:
                raise DownloadError(
                    f"{faixa.titulo or faixa.id}: verificação pós-download falhou "
                    f"({motivo}; nada foi gravado no destino)"
                )
        if settings.embed_art or settings.save_cover_file:
            _etapa("capa")
        if capa_pendente is not None and capa is None:
            try:
                capa, capa_origem = capa_pendente()
            except Exception:
                capa, capa_origem = None, ""  # capa é extra
        if motivo_rebaixar or forcar_existente:
            # Substituto também é auditado antes de descartar o
            # original: download curto reproduzível não conta como
            # reparo (review devin PR #23).
            from deezer_dl.downloads.existente import auditar_audio as _auditar_substituto

            auditoria_substituto = _auditar_substituto(settings, faixa, temporario)
            if auditoria_substituto.rebaixar:
                raise DownloadError(
                    f"{motivo_rebaixar or 'existente com --force'}; substituto também "
                    f"incompleto ({auditoria_substituto.estado}: {auditoria_substituto.motivo}); "
                    "arquivo original mantido"
                )
        if (motivo_rebaixar or forcar_existente) and tags_antigas:
            # --force sem rebaixar: catálogo desconhecido não apaga
            # advisory/🅴 provados no arquivo que sai.
            faixa = tags_escrita.faixa_sem_rebaixar_explicito(faixa, tags_antigas)
        ids_mb_novos = ids_musicbrainz(settings, faixa)
        tags_escrita.gravar(
            temporario,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real=qualidade_real,
            capa=capa if settings.embed_art else None,
            letra=letra,
            capa_origem=capa_origem if capa and settings.embed_art else "",
            apple_faixa=apple_faixa,
            apple_album=apple_album,
            omitir=tags_escrita.toggles_ligados(settings),
            musicbrainz_ids=ids_mb_novos,
            comentario_anterior=comentario_antigo if (motivo_rebaixar or forcar_existente) else "",
        )
        if (motivo_rebaixar or forcar_existente) and tags_antigas:
            # Tag local que o catálogo/config atual não fornece
            # volta p/ o substituto (sem ressuscitar omitida).
            omitidas = tags_escrita.chaves_removidas(tags_escrita.toggles_ligados(settings))
            fornecidas = tags_escrita.montar_tags(
                faixa,
                multi=settings.multi_value_tags,
                qualidade_real=qualidade_real,
                musicbrainz_ids=ids_mb_novos,
            )
            preservar = {
                chave.upper(): valores
                for chave, valores in tags_antigas.items()
                if chave.upper() not in fornecidas
                and chave.upper() not in omitidas
                and chave.lower()
                not in (
                    "comment",
                    "description",
                    "lyrics",
                    "unsyncedlyrics",
                    "tracknumber",
                    "discnumber",
                )
                and valores
                # Catálogo afirma não explícita: marcação antiga
                # não volta; MusicBrainz ligado: ID conferido manda.
                and not (
                    faixa.explicita is False and chave.upper() in ("EXPLICIT", "ITUNESADVISORY", "RATING")
                )
                and not (getattr(settings, "musicbrainz", False) and chave.upper().startswith("MUSICBRAINZ_"))
            }
            # RATING em estrelas é avaliação do usuário: volta p/
            # o substituto mesmo com advisory do catálogo/limpa.
            _avaliacoes = avaliacoes_rating(tags_antigas.get("rating") or tags_antigas.get("RATING"))
            if _avaliacoes:
                preservar["RATING"] = _avaliacoes
            # Total local de faixa/disco (MP3 lê "3/16" junto) fica
            # quando o catálogo só fornece o número.
            for chave_par, chave_numero, chave_total in (
                ("tracknumber", "TRACKNUMBER", "TRACKTOTAL"),
                ("discnumber", "DISCNUMBER", "DISCTOTAL"),
            ):
                antigo_par = (tags_antigas.get(chave_par) or [""])[0]
                numero_antigo, _, total_antigo = antigo_par.partition("/")
                if (
                    numero_antigo.strip().isdecimal()
                    and chave_numero not in fornecidas
                    and chave_numero not in omitidas
                ):
                    preservar[chave_numero] = [numero_antigo.strip()]
                if (
                    total_antigo.strip().isdecimal()
                    and chave_total not in fornecidas
                    and chave_total not in omitidas
                ):
                    preservar[chave_total] = [total_antigo.strip()]
            if preservar:
                tags_escrita.gravar_valores(temporario, preservar)
        os.replace(temporario, destino)
        temporario = ""
        if not settings.lyrics:
            _etapa("tags")
    finally:
        if temporario and os.path.exists(temporario):
            os.remove(temporario)
    if (
        substituir_antigo
        and os.path.abspath(substituir_antigo) != os.path.abspath(destino)
        and os.path.isfile(substituir_antigo)
        and id_da_tag(substituir_antigo) in ("", faixa.id)
    ):
        # Extensão mudou (prévia/truncado .mp3 -> FLAC): o antigo
        # provado incompleto sai só depois do novo íntegro gravado.
        try:
            os.remove(substituir_antigo)
        except OSError:
            pass
    letra_origem, letra_erro = _letra(destino, qualidade_real)
    if letra_sync_antiga:
        # Sincronizada antiga volta por saída se a nova rebaixou;
        # sem-sincronia antiga volta se a rebusca não gravou nada
        # (ex.: dl --force rejeitou a nativa plana):
        # substituir o áudio nunca apaga a letra que já existia,
        # nem desfaz tradução nova de outra saída (devin PR #62).
        letra_restaurada, letra_origem = _restaurar_letra_antiga(
            settings, destino, letra_sync_antiga, letra_origem
        )
    estado = ""
    detalhe_estado = ""
    if motivo_rebaixar or forcar_existente:
        from deezer_dl.downloads.existente import auditar_letra

        restante: list[str] = []
        capa_final = capa_origem if capa and settings.embed_art else ""
        if settings.embed_art and not capa_final:
            restante.append("sem capa encontrada")
        elif (
            capa_final
            and not capa_final.lower().startswith("apple")
            and str(settings.cover_priority).startswith("apple")
        ):
            restante.append(f"capa mantida sem prova Apple ({capa_final})")
        if settings.lyrics:
            letra_aud = auditar_letra(settings, destino)
            if letra_aud.estado == "ausente":
                restante.append("sem letra sincronizada nos provedores (sem sincronia é descartada)")
            elif letra_aud.estado == "sem_sincronia":
                restante.append("letra sem sincronia (nenhum provedor sincronizado)")
            if not letra_origem:
                letra_origem = letra_aud.origem
        estado = "existente preservado" if restante else "existente completado"
        origem_motivo = motivo_rebaixar or "--force"
        completado = ["áudio rebaixado", "tags/COMMENT pela config atual"]
        if capa_final:
            completado.append(f"capa {capa_final}")
        if letra_origem:
            completado.append(
                (
                    f"letra sincronizada mantida ({letra_origem}; rebusca sem melhor)"
                    if any(saida.get("sincronizada") for saida in letra_sync_antiga.get("saidas") or [])
                    else f"letra anterior mantida ({letra_origem}; rebusca sem melhor)"
                )
                if letra_restaurada
                else f"letra {letra_origem}"
            )
        detalhe_estado = f"{origem_motivo}; completado " + ", ".join(completado)
        if restante:
            detalhe_estado += "; restante " + "; ".join(restante)
    if letra_erro:
        estado = "parcial"
        detalhe_estado = "; ".join(
            parte for parte in (detalhe_estado, f"incompleto: {letra_erro}; ação: retry") if parte
        )
    return ResultadoItem(
        faixa=faixa,
        caminho=destino,
        qualidade_real=qualidade_real,
        tier=QUALITY_NAMES[settings.quality],
        codec=codec,
        aviso="" if settings.preview else _aviso_entrega(settings, cliente, faixa, qualidade_real, codec),
        capa_origem=capa_origem if capa and settings.embed_art else "",
        letra_origem=letra_origem,
        estado=estado,
        detalhe_estado=detalhe_estado,
        incompletude=letra_erro,
        letra_tentada=bool(motivo_rebaixar or forcar),
        tamanho_bytes=len(conteudo),
        tempo_download_s=max(0.0, time.monotonic() - inicio_transferencia),
    )


def _escrever_bytes_fd(fd: int, conteudo: bytes) -> None:
    with os.fdopen(fd, "wb") as fh:
        fh.write(conteudo)


def _escrever_bytes_caminho(caminho: str, conteudo: bytes) -> None:
    with open(caminho, "wb") as fh:
        fh.write(conteudo)


async def _chamar_com_progresso_async(
    cliente: Any,
    nome: str,
    *args: Any,
    progresso: Callable[[ProgressoTransferencia], None] | None,
    cancelar: threading.Event | asyncio.Event | None,
    **kwargs: Any,
) -> Any:
    """Cliente async quando existe; dublê/legado sync fora do laço.

    Quem sobrescreve só o método síncrono (dublê/subclasse legada)
    continua mandando: o ``*_async`` herdado/delegado não contorna
    a sobrescrita -- senão a falha simulada sumia e o download
    real acontecia por baixo.
    """
    funcao_async = getattr(cliente, f"{nome}_async", None)
    if funcao_async is not None:
        mro = type(cliente).__mro__
        dono_sync = next((c for c in mro if nome in c.__dict__), None)
        dono_async = next((c for c in mro if f"{nome}_async" in c.__dict__), None)
        if dono_sync is not None and (dono_async is None or mro.index(dono_sync) < mro.index(dono_async)):
            funcao_async = None
    if funcao_async is not None:
        try:
            parametros = dict(inspect.signature(funcao_async).parameters)
        except (TypeError, ValueError):
            parametros = {}
        aceita_tudo = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parametros.values())
        if progresso is not None and (aceita_tudo or "progresso" in parametros):
            kwargs["progresso"] = progresso
        if cancelar is not None and (aceita_tudo or "cancelar" in parametros):
            kwargs["cancelar"] = cancelar
        return await funcao_async(*args, **kwargs)
    return await rodar(
        "rede",
        _chamar_com_progresso,
        getattr(cliente, nome),
        *args,
        progresso=progresso,
        cancelar=cancelar,
        **kwargs,
    )


async def baixar_faixa_async(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    pasta: str,
    *,
    capa: bytes | None = None,
    destino_reservado: str = "",
    capa_origem: str = "",
    apple_faixa: str = "",
    apple_album: str = "",
    etapa: Callable[[str], None] | None = None,
    letra_no_worker: bool = True,
    capa_pendente: Callable[[], tuple[bytes | None, str]] | None = None,
    forcar: bool = False,
    progresso_download: Callable[[ProgressoTransferencia], None] | None = None,
    cancelar: threading.Event | asyncio.Event | None = None,
    motor_letra: Any = None,
    obter_prefetch_letra: Callable[[], dict[str, Any] | None] | None = None,
    inicio: Callable[[], None] | None = None,
) -> ResultadoItem:
    # Pipeline: com letra_no_worker=False a letra é estágio próprio do
    # baixar_plano; capa_pendente resolve a capa (busca sobreposta ao
    # download) só na hora de gravar as tags. Existente é auditado e
    # completado no worker (letra inclusive) p/ o estado sair certo
    # sem o pipeline rebuscar; ``forcar`` (dl --force) rebaixa e
    # sobrescreve pela config atual, sem prompt.
    ext_padrao = _extensao_padrao(settings)
    motivo_rebaixar = ""
    substituir_antigo = ""
    forcar_existente = False
    letra_sync_antiga: dict[str, Any] = {}
    letra_restaurada = False
    comentario_antigo = ""
    tags_antigas: dict[str, list[str]] = {}

    def _etapa(texto: str) -> None:
        if etapa is not None:
            try:
                etapa(texto)
            except Exception:
                pass  # progresso nunca derruba o download

    def _inicio() -> None:
        # Largada só depois da auditoria do existente, igual ao
        # qobuz: existente sai só ``Pulando:`` (nunca ``Baixando:``
        # antes), e sem ARL/prévia não há largada falsa.
        if inicio is not None and (settings.preview or getattr(cliente, "tem_arl", False)):
            try:
                inicio()
            except Exception:
                pass  # progresso nunca derruba o download

    def _prefetch() -> dict[str, Any] | None:
        if obter_prefetch_letra is None:
            return None
        try:
            return obter_prefetch_letra()
        except Exception:
            return None

    async def _prefetch_async() -> dict[str, Any] | None:
        # Nunca ``_prefetch()`` direto no laço: ele espera o evento
        # da captura e a tarefa de pré-busca precisa do laço para
        # andar -- deadlock até o teto de 60 s (Heartbreaker).
        if obter_prefetch_letra is None:
            return None
        caixa = getattr(obter_prefetch_letra, "caixa", None)
        if caixa is None:
            return await rodar_isolado(_prefetch)
        limite = time.monotonic() + 60
        while not caixa["pronta"].is_set():
            if time.monotonic() >= limite:
                return None
            await asyncio.sleep(0.05)
        captura = caixa.get("captura")
        return captura if isinstance(captura, dict) and captura else None

    async def _letra(destino_letra: str, qualidade_letra: str) -> tuple[str, str]:
        if letra_no_worker or motivo_rebaixar or forcar:
            return _normalizar_entrega_letra(
                await rodar(
                    "letras",
                    _completar_letra,
                    settings,
                    cliente,
                    faixa,
                    destino_letra,
                    qualidade_letra,
                    capa,
                    capa_origem,
                    apple_faixa,
                    apple_album,
                    etapa,
                    force=forcar,
                    engine=motor_letra,
                    prefetch=await _prefetch_async(),
                    cancelar=cancelar,
                )
            )
        return "", ""

    def _existente(destino_existente: str) -> ResultadoItem | None:
        """Completa o existente ou marca rebaixar (None)."""
        nonlocal motivo_rebaixar, substituir_antigo, forcar_existente, letra_sync_antiga
        nonlocal comentario_antigo, tags_antigas
        if os.path.isfile(destino_existente):
            # Force/reparo não apaga nota 08 nem tag local que o
            # catálogo não fornece (review devin PR #23).
            try:
                from deezer_dl.biblioteca.local import _tags as _tags_snapshot

                comentario_antigo = tags_escrita.ler_comentario(destino_existente)
                tags_antigas = {
                    str(k): [str(v) for v in valores]
                    for k, valores in _tags_snapshot(destino_existente).items()
                }
            except Exception:
                comentario_antigo, tags_antigas = "", {}
        if os.path.isfile(destino_existente):
            # Sincronizada nunca regride, nem com --force: se a
            # rebusca não entregar sincronizada, a antiga volta.
            try:
                from deezer_dl.biblioteca.local import _tags as _tags_antigas
                from deezer_dl.biblioteca.local import letra_embutida as _letra_antiga
                from deezer_dl.downloads.existente import auditar_letra as _auditar_letra_antiga

                auditoria_antiga = _auditar_letra_antiga(
                    _settings_preservacao_letra(settings), destino_existente
                )
                if auditoria_antiga.estado != "ausente":
                    tags_antigas = _tags_antigas(destino_existente)
                    base_antiga = os.path.splitext(destino_existente)[0]
                    letra_sync_antiga = {
                        "sincronizada": auditoria_antiga.estado == "sincronizada",
                        "saidas": [dict(saida) for saida in auditoria_antiga.saidas],
                        "origem": auditoria_antiga.origem,
                        "lyrics": [_letra_antiga(destino_existente)]
                        if _letra_antiga(destino_existente)
                        else list(tags_antigas.get("lyrics") or []),
                        "lyrics_ttml": list(tags_antigas.get("lyrics_ttml") or []),
                        # Origem/tipo por formato capturados antes de
                        # substituir o áudio: restaurar a letra antiga
                        # também restaura a identificação dela nas
                        # tags (fonte/bilinguismo/tipo/marcador), sem
                        # deixar o marcador da candidata rebaixada.
                        "tags_letra": {
                            chave: list(tags_antigas[chave])
                            for chave in (
                                "lyrics_source",
                                "lyrics_bilingual",
                                "lyrics_lang",
                                "lyrics_translation_kind_lrc",
                                "lyrics_translation_kind_ttml",
                            )
                            if tags_antigas.get(chave)
                        },
                        "sidecars": {
                            ext: open(base_antiga + ext, "rb").read()
                            for ext in (".lrc", ".ttml")
                            if os.path.isfile(base_antiga + ext)
                        },
                    }
            except Exception:
                letra_sync_antiga = {}
        if forcar:
            forcar_existente = True
            substituir_antigo = destino_existente
            return None
        resultado, motivo = _completar_existente(
            settings,
            cliente,
            faixa,
            destino_existente,
            capa=capa,
            capa_origem=capa_origem,
            capa_pendente=capa_pendente,
            apple_faixa=apple_faixa,
            apple_album=apple_album,
            etapa=etapa,
            engine=motor_letra,
            prefetch=_prefetch,
            cancelar=cancelar,
        )
        if resultado is None:
            motivo_rebaixar = motivo
            substituir_antigo = destino_existente
        return resultado

    if destino_reservado:
        destino = destino_reservado
        pasta = os.path.dirname(destino) or pasta
        if os.path.isfile(destino) and (
            (await rodar("scan", id_da_tag, destino)) not in ("", faixa.id)
            or (not forcar and not await rodar("scan", _reutilizavel, settings, destino))
        ):
            # Reservado ocupado por outra faixa, prévia ou MP3 de
            # fallback que não satisfaz o pedido: destino novo, sem
            # pular a transferência nem sobrescrever o existente.
            # Com --force, prévia/fallback da mesma faixa é o alvo.
            destino = await rodar(
                "scan",
                _destino_livre,
                pasta,
                nome_arquivo(settings, faixa),
                faixa.id,
                set(),
                extensao=ext_padrao,
                reutilizavel=lambda c: _reutilizavel_pedido(settings, c, forcar=forcar),
            )
            pasta = os.path.dirname(destino) or pasta
        if os.path.isfile(destino) and (await rodar("scan", id_da_tag, destino)) in ("", faixa.id):
            resultado_existente = await rodar("escrita", _existente, destino)
            if resultado_existente is not None:
                return resultado_existente
    else:
        nome = nome_arquivo(settings, faixa)
        destino = await rodar(
            "scan",
            _destino_livre,
            pasta,
            nome,
            faixa.id,
            set(),
            extensao=ext_padrao,
            reutilizavel=lambda c: _reutilizavel_pedido(settings, c, forcar=forcar),
        )
        if os.path.isfile(destino) and (forcar or await rodar("scan", _reutilizavel, settings, destino)):
            resultado_existente = await rodar("escrita", _existente, destino)
            if resultado_existente is not None:
                return resultado_existente

    from deezer_dl.nucleo.debug_etapas import etapa as _etapa_debug
    from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

    _marco_debug("faixa-pronta-para-largada", f"id={faixa.id}")
    with _etapa_debug("largada-terminal", prazo_s=10.0):
        _inicio()
    _marco_debug("faixa-largada-concluida", f"id={faixa.id}")
    _etapa("download")
    inicio_transferencia = time.monotonic()
    if settings.preview:
        item_preview = f"{faixa.artista} — {faixa.titulo}".strip(" —")
        with vigiar(
            "baixando prévia oficial",
            servico="Deezer",
            item=item_preview,
        ) as espera_preview:

            def _progresso_preview(prog: ProgressoTransferencia) -> None:
                espera_preview.atualizar(
                    item=f"{item_preview} · {formatar_progresso(prog)}",
                    motivo="limite" if "HTTP 429" in prog.motivo else "rede",
                    tentativa=prog.tentativa,
                    total_tentativas=prog.total_tentativas,
                )
                if progresso_download is not None:
                    progresso_download(prog)

            try:
                conteudo = await _chamar_com_progresso_async(
                    cliente,
                    "baixar_preview",
                    faixa,
                    progresso=_progresso_preview,
                    cancelar=cancelar,
                )
            except Exception as exc:
                _reportar_throttle_download(exc)
                if motivo_rebaixar or forcar_existente:
                    raise DownloadError(
                        f"{motivo_rebaixar or 'existente com --force'}; re-download falhou: {exc}; "
                        "arquivo original mantido"
                    ) from exc
                raise
        if not conteudo:
            raise DownloadError(f"{faixa.titulo or faixa.id}: prévia vazia")
        qualidade_real = QUALIDADE_PREVIEW
        extensao = ".mp3"
        # Reparo de existente FLAC truncado: prévia MP3 nunca
        # grava no caminho .flac (devin PR #58).
        destino = _ajustar_extensao(destino, extensao, pasta, settings, faixa)
        codec = "MP3"
        letra = ""
    elif getattr(cliente, "tem_arl", False):
        try:
            conteudo, qualidade_real, extensao, codec = await _chamar_com_progresso_async(
                cliente,
                "baixar_stream_completo",
                faixa,
                progresso=progresso_download,
                cancelar=cancelar,
                qualidade=settings.quality,
                allow_fallback=settings.allow_quality_fallback,
            )
        except Exception as exc:
            _reportar_throttle_download(exc)
            if motivo_rebaixar or forcar_existente:
                raise DownloadError(
                    f"{motivo_rebaixar or 'existente com --force'}; re-download falhou: {exc}; "
                    "arquivo original mantido"
                ) from exc
            raise
        if not conteudo:
            raise DownloadError(f"{faixa.titulo or faixa.id}: stream vazio")
        destino = await rodar("scan", _ajustar_extensao, destino, extensao, pasta, settings, faixa)
        if (
            not motivo_rebaixar
            and not forcar
            and os.path.isfile(destino)
            and (await rodar("scan", id_da_tag, destino)) == faixa.id
            and await rodar("scan", _reutilizavel, settings, destino)
        ):
            resultado_existente = await rodar("escrita", _existente, destino)
            if resultado_existente is not None:
                return resultado_existente
            # Truncado/corrompido na extensão entregue: o conteúdo já
            # baixado substitui esse arquivo na gravação abaixo.
        letra = ""
    else:
        raise StreamProtegidoError(
            (f"{motivo_rebaixar}; arquivo original mantido; " if motivo_rebaixar else "")
            + f"{faixa.titulo or faixa.id}: stream completo do Deezer é protegido; "
            "faça login com ARL (`dzdl login` ou `dzdl login --browser`) para baixar a faixa completa, "
            "ou use --preview para a prévia oficial de 30s"
        )

    # Áudio terminou: libera a vaga de rede p/ a próxima faixa e
    # segue no pós (verificação/capa/tags/letra) com vaga própria.
    await avisar_audio_baixado()
    if not settings.preview:
        marcadores_drm = await rodar(
            "cpu", detectar_drm, conteudo, getattr(cliente, "ultimos_headers_stream", None)
        )
        if marcadores_drm:
            raise DownloadError(
                f"{faixa.titulo or faixa.id}: DRM/proteção -- DRM detectado na entrega ("
                + ", ".join(marcadores_drm)
                + "); nada foi gravado e nenhum contorno é tentado"
            )
    if not await rodar("cpu", formato_entregue_confere, conteudo, codec):
        raise DownloadError(
            f"{faixa.titulo or faixa.id}: formato entregue não confere "
            f"(esperado {codec}, assinatura {assinatura_audio(conteudo)}); "
            "nada foi gravado e a entrega não conta como sucesso"
        )
    await rodar("disco", os.makedirs, pasta, exist_ok=True)
    fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".dzdl-", suffix=extensao)
    try:
        await rodar("escrita", _escrever_bytes_fd, fd, conteudo)
        if settings.preview:
            qualidade_real = await rodar("scan", sondar_preview, temporario)
        else:
            qualidade_real = await rodar("scan", _formatar_qualidade_real, temporario, qualidade_real)
        if settings.verify_after_download:
            from deezer_dl.downloads.verificacao import verificar_audio_async

            ok, motivo = await verificar_audio_async(temporario, ffmpeg_location=settings.ffmpeg_location)
            if not ok:
                raise DownloadError(
                    f"{faixa.titulo or faixa.id}: verificação pós-download falhou "
                    f"({motivo}; nada foi gravado no destino)"
                )
        if settings.embed_art or settings.save_cover_file:
            _etapa("capa")
        if capa_pendente is not None and capa is None:
            try:
                capa, capa_origem = await rodar_isolado(capa_pendente)
            except Exception:
                capa, capa_origem = None, ""  # capa é extra
        if motivo_rebaixar or forcar_existente:
            # Substituto também é auditado antes de descartar o
            # original: download curto reproduzível não conta como
            # reparo (review devin PR #23).
            from deezer_dl.downloads.existente import auditar_audio as _auditar_substituto

            auditoria_substituto = await rodar("scan", _auditar_substituto, settings, faixa, temporario)
            if auditoria_substituto.rebaixar:
                raise DownloadError(
                    f"{motivo_rebaixar or 'existente com --force'}; substituto também "
                    f"incompleto ({auditoria_substituto.estado}: {auditoria_substituto.motivo}); "
                    "arquivo original mantido"
                )
        if (motivo_rebaixar or forcar_existente) and tags_antigas:
            faixa = tags_escrita.faixa_sem_rebaixar_explicito(faixa, tags_antigas)
        ids_mb_novos = await ids_musicbrainz_async(settings, faixa)
        await rodar(
            "escrita",
            tags_escrita.gravar,
            temporario,
            faixa,
            multi=settings.multi_value_tags,
            qualidade_real=qualidade_real,
            capa=capa if settings.embed_art else None,
            letra=letra,
            capa_origem=capa_origem if capa and settings.embed_art else "",
            apple_faixa=apple_faixa,
            apple_album=apple_album,
            omitir=tags_escrita.toggles_ligados(settings),
            musicbrainz_ids=ids_mb_novos,
            comentario_anterior=comentario_antigo if (motivo_rebaixar or forcar_existente) else "",
        )
        if (motivo_rebaixar or forcar_existente) and tags_antigas:
            # Tag local que o catálogo/config atual não fornece
            # volta p/ o substituto (sem ressuscitar omitida).
            omitidas = tags_escrita.chaves_removidas(tags_escrita.toggles_ligados(settings))
            fornecidas = tags_escrita.montar_tags(
                faixa,
                multi=settings.multi_value_tags,
                qualidade_real=qualidade_real,
                musicbrainz_ids=ids_mb_novos,
            )
            preservar = {
                chave.upper(): valores
                for chave, valores in tags_antigas.items()
                if chave.upper() not in fornecidas
                and chave.upper() not in omitidas
                and chave.lower()
                not in (
                    "comment",
                    "description",
                    "lyrics",
                    "unsyncedlyrics",
                    "tracknumber",
                    "discnumber",
                )
                and valores
                # Catálogo afirma não explícita: marcação antiga
                # não volta; MusicBrainz ligado: ID conferido manda.
                and not (
                    faixa.explicita is False and chave.upper() in ("EXPLICIT", "ITUNESADVISORY", "RATING")
                )
                and not (getattr(settings, "musicbrainz", False) and chave.upper().startswith("MUSICBRAINZ_"))
            }
            # RATING em estrelas é avaliação do usuário: volta p/
            # o substituto mesmo com advisory do catálogo/limpa.
            _avaliacoes = avaliacoes_rating(tags_antigas.get("rating") or tags_antigas.get("RATING"))
            if _avaliacoes:
                preservar["RATING"] = _avaliacoes
            # Total local de faixa/disco (MP3 lê "3/16" junto) fica
            # quando o catálogo só fornece o número.
            for chave_par, chave_numero, chave_total in (
                ("tracknumber", "TRACKNUMBER", "TRACKTOTAL"),
                ("discnumber", "DISCNUMBER", "DISCTOTAL"),
            ):
                antigo_par = (tags_antigas.get(chave_par) or [""])[0]
                numero_antigo, _, total_antigo = antigo_par.partition("/")
                if (
                    numero_antigo.strip().isdecimal()
                    and chave_numero not in fornecidas
                    and chave_numero not in omitidas
                ):
                    preservar[chave_numero] = [numero_antigo.strip()]
                if (
                    total_antigo.strip().isdecimal()
                    and chave_total not in fornecidas
                    and chave_total not in omitidas
                ):
                    preservar[chave_total] = [total_antigo.strip()]
            if preservar:
                await rodar("escrita", tags_escrita.gravar_valores, temporario, preservar)
        await rodar("escrita", os.replace, temporario, destino)
        temporario = ""
        if not settings.lyrics:
            _etapa("tags")
    finally:
        if temporario:
            temporario_existe = await rodar("disco", os.path.exists, temporario)
            if temporario_existe:
                await rodar("escrita", os.remove, temporario)
    if (
        substituir_antigo
        and os.path.abspath(substituir_antigo) != os.path.abspath(destino)
        and (await rodar("disco", os.path.isfile, substituir_antigo))
        and (await rodar("scan", id_da_tag, substituir_antigo)) in ("", faixa.id)
    ):
        # Extensão mudou (prévia/truncado .mp3 -> FLAC): o antigo
        # provado incompleto sai só depois do novo íntegro gravado.
        try:
            await rodar("escrita", os.remove, substituir_antigo)
        except OSError:
            pass
    letra_origem, letra_erro = await _letra(destino, qualidade_real)
    if letra_sync_antiga:
        # Idem sync: restauração por saída, fora do laço.
        letra_restaurada, letra_origem = await rodar(
            "escrita",
            _restaurar_letra_antiga,
            settings,
            destino,
            letra_sync_antiga,
            letra_origem,
        )
    estado = ""
    detalhe_estado = ""
    if motivo_rebaixar or forcar_existente:
        from deezer_dl.downloads.existente import auditar_letra

        restante: list[str] = []
        capa_final = capa_origem if capa and settings.embed_art else ""
        if settings.embed_art and not capa_final:
            restante.append("sem capa encontrada")
        elif (
            capa_final
            and not capa_final.lower().startswith("apple")
            and str(settings.cover_priority).startswith("apple")
        ):
            restante.append(f"capa mantida sem prova Apple ({capa_final})")
        if settings.lyrics:
            letra_aud = await rodar("scan", auditar_letra, settings, destino)
            if letra_aud.estado == "ausente":
                restante.append("sem letra sincronizada nos provedores (sem sincronia é descartada)")
            elif letra_aud.estado == "sem_sincronia":
                restante.append("letra sem sincronia (nenhum provedor sincronizado)")
            if not letra_origem:
                letra_origem = letra_aud.origem
        estado = "existente preservado" if restante else "existente completado"
        origem_motivo = motivo_rebaixar or "--force"
        completado = ["áudio rebaixado", "tags/COMMENT pela config atual"]
        if capa_final:
            completado.append(f"capa {capa_final}")
        if letra_origem:
            completado.append(
                (
                    f"letra sincronizada mantida ({letra_origem}; rebusca sem melhor)"
                    if any(saida.get("sincronizada") for saida in letra_sync_antiga.get("saidas") or [])
                    else f"letra anterior mantida ({letra_origem}; rebusca sem melhor)"
                )
                if letra_restaurada
                else f"letra {letra_origem}"
            )
        detalhe_estado = f"{origem_motivo}; completado " + ", ".join(completado)
        if restante:
            detalhe_estado += "; restante " + "; ".join(restante)
    if letra_erro:
        estado = "parcial"
        detalhe_estado = "; ".join(
            parte for parte in (detalhe_estado, f"incompleto: {letra_erro}; ação: retry") if parte
        )
    return ResultadoItem(
        faixa=faixa,
        caminho=destino,
        qualidade_real=qualidade_real,
        tier=QUALITY_NAMES[settings.quality],
        codec=codec,
        aviso="" if settings.preview else _aviso_entrega(settings, cliente, faixa, qualidade_real, codec),
        capa_origem=capa_origem if capa and settings.embed_art else "",
        letra_origem=letra_origem,
        estado=estado,
        detalhe_estado=detalhe_estado,
        incompletude=letra_erro,
        letra_tentada=bool(motivo_rebaixar or forcar),
        tamanho_bytes=len(conteudo),
        tempo_download_s=max(0.0, time.monotonic() - inicio_transferencia),
    )


def _ler_sentinela(caminho: str) -> dict[str, Any]:
    dados: dict[str, Any] = {
        "contexto": "",
        "preview": None,
        "cover_priority": "",
        "ordem": [],
        "ids": [],
        "incompletudes": [],
    }
    if not os.path.isfile(caminho):
        return dados
    with open(caminho, encoding="utf-8", errors="replace") as fh:
        for linha in fh:
            linha = linha.strip()
            if linha.startswith("#contexto:"):
                dados["contexto"] = linha[len("#contexto:") :]
            elif linha.startswith("#preview:"):
                dados["preview"] = linha[len("#preview:") :] == "1"
            elif linha.startswith("#cover-priority:"):
                dados["cover_priority"] = linha[len("#cover-priority:") :]
            elif linha.startswith("#incompleto:"):
                dados["incompletudes"] = [item for item in linha[len("#incompleto:") :].split(",") if item]
            elif linha.startswith("#faixa:"):
                partes = linha[len("#faixa:") :].split("|", 3)
                if len(partes) == 3 and partes[0]:
                    partes = [partes[0], partes[1], "", partes[2]]
                if len(partes) == 4 and partes[0]:
                    dados["ordem"].append(partes)
            elif linha and not linha.startswith("#"):
                dados["ids"].append(linha)
    return dados


def _gravar_cover_jpg(pasta: str, capa: bytes, origem_capa: str, *, substituir: bool = True) -> str:
    """Grava/substitui ``cover.jpg`` atomicamente; devolve origem.

    Apple provada substitui capa diferente; fallback Deezer nunca
    rebaixa existente diferente. Falha de escrita preserva os bytes
    originais (temporário + replace do núcleo, devin PR #57).
    """
    destino = os.path.join(pasta, "cover.jpg")
    try:
        existente = b""
        if os.path.isfile(destino):
            with open(destino, "rb") as fh:
                existente = fh.read()
        if existente == capa:
            return origem_capa or "Deezer"
        if existente and (not substituir or not (origem_capa or "").lower().startswith("apple")):
            return ""
        os.makedirs(pasta, exist_ok=True)
        from ultra_core.auxiliares.arquivos import atomic_writer

        with atomic_writer(destino, "wb") as fh:
            fh.write(capa)
        return origem_capa or "Deezer"
    except OSError:
        return ""


def preparar_album(settings: Settings, plano: PlanoLote) -> tuple[str, str]:
    """Grava ``cover.jpg`` e o Tracklist antes do áudio (ordem do qobuz).

    Devolve ``(origem da capa salva, nome do booklet criado)``; vazio no
    que não se aplica. Informação da capa primeiro também na
    retomada/álbum existente, igual ao qobuz: ``cover.jpg`` já igual
    à capa provada anuncia a origem; Apple provada substitui;
    fallback Deezer nunca rebaixa capa existente diferente. A
    qualidade do booklet nasce como a pedida e é corrigida no fecho.
    """
    if plano.tipo_destino != "album" or not plano.faixas:
        return "", ""
    # Faixa avulsa Hi-Res já na variante etiquetada: preparo mora
    # na pasta real do áudio, sem criar pasta sem etiqueta com
    # Tracklist duplicado (devin PR #57).
    destinos = [d for d in plano.destinos.values() if d]
    if destinos and all(os.path.isfile(d) for d in destinos):
        comum = os.path.commonpath([os.path.dirname(d) for d in destinos])
        if comum != plano.pasta and os.path.basename(comum).startswith(os.path.basename(plano.pasta)):
            plano.pasta = comum
    origem = ""
    capa, origem_capa = next(iter(plano.capas.values()), (None, ""))
    capa = next(iter(plano.capas_salvas.values()), None) or capa
    if capa and settings.save_cover_file:
        origem = _gravar_cover_jpg(plano.pasta, capa, origem_capa)
    if plano.faixa_avulsa:
        return origem, ""
    # Provisório de escopo menor (faixa avulsa cancelada) não pode
    # virar o Tracklist do álbum inteiro: sai p/ o gerador criar o
    # do plano atual. Só arquivo com a marca ``pedida`` é removido.
    _remover_provisorio_de_escopo_menor(settings, plano)
    provisorios = [
        ResultadoItem(
            faixa=plano.faixas[0],
            caminho=plano.destinos.get(0, ""),
            qualidade_real=_qualidade_provisoria(settings),
        )
    ]
    criado = _gerar_booklet(settings, plano, provisorios)
    # Existente provisório (cancelou e retomou) é adotado p/ o
    # fecho corrigir a qualidade; só o criado agora é anunciado.
    plano.booklet = criado or _booklet_provisorio(plano)
    return origem, os.path.basename(criado)


def _qualidade_provisoria(settings: Settings) -> str:
    return f"pedida {QUALITY_NAMES[settings.quality]}"


def _caminho_booklet(pasta: str, titulo: str) -> str:
    """Caminho do Tracklist: nome estável limpo, legado reconhecido.

    Booklet antigo pode morar em ``Álbum [E] - Tracklist.txt`` (ou
    com 🅴 antes do sufixo): é o mesmo arquivo, achado p/ adoção e
    normalização -- saída nova nunca cria nome com ``[E]``.
    """
    from ultra_core.auxiliares.tracklist import caminho_tracklist

    caminho = caminho_tracklist(pasta, limpar_marcador(titulo))
    if os.path.isfile(caminho):
        return caminho
    tronco, extensao = os.path.splitext(caminho)
    sufixo = " - Tracklist"
    if tronco.endswith(sufixo):
        base = tronco[: -len(sufixo)]
        for marcador in ("[E]", MARCADOR):
            legado = f"{base} {marcador}{sufixo}{extensao}"
            if os.path.isfile(legado):
                return legado
    return caminho


def _booklet_provisorio(plano: PlanoLote) -> str:
    """Tracklist antecipado de execução anterior, ou ``""``.

    A marca é a própria linha ``QUALIDADE : pedida ...`` que só o
    preparo grava: arquivo do usuário sem essa linha nunca é
    adotado nem reescrito. Cancelar antes da primeira faixa deixa
    o provisório no disco; retomar precisa achá-lo p/ o fecho
    registrar a qualidade entregue (devin PR #49).
    """
    if not plano.faixas or not plano.pasta:
        return ""
    try:
        titulo = plano.faixas[0].album or plano.faixas[0].titulo
        caminho = _caminho_booklet(plano.pasta, titulo)
        with open(caminho, encoding="utf-8") as fh:
            texto = fh.read()
    except Exception:
        return ""
    return caminho if re.search(r"(?m)^QUALIDADE : pedida ", texto) else ""


def _faixas_creditos(plano: PlanoLote) -> list[Faixa]:
    """Faixas do Tracklist: catálogo completo do álbum, se houver.

    Origem link de álbum com blacklist: ``faixas`` é o subconjunto
    a baixar, mas os créditos listam o álbum inteiro -- senão o
    Tracklist nasce incompleto e continua assim quando o álbum
    inteiro é baixado depois na mesma pasta (devin PR #68).
    """
    return plano.faixas_catalogo or plano.faixas


def _booklet_cobre_plano(plano: PlanoLote, texto: str) -> bool:
    """O Tracklist lista todas as faixas dos créditos atuais?"""
    listadas: dict[str, int] = {}
    for titulo in re.findall(r"(?m)^\[\d+(?:\.\d+)?\] (.+?)\s{2,}\[\d+:\d+\]\s*$", texto):
        titulo = limpar_marcador(titulo)
        listadas[titulo] = listadas.get(titulo, 0) + 1
    for faixa in _faixas_creditos(plano):
        titulo_faixa = limpar_marcador(faixa.titulo)
        if not listadas.get(titulo_faixa, 0):
            return False
        listadas[titulo_faixa] -= 1
    return True


def _remover_provisorio_de_escopo_menor(settings: Settings, plano: PlanoLote) -> None:
    """Remove provisório que não lista faixas do plano atual.

    Faixa avulsa cancelada deixa Tracklist só dela; baixar o álbum
    inteiro na mesma pasta precisa gerar o completo, não só
    corrigir a qualidade do menor (devin PR #51). Provisório com
    faixas além do plano (álbum completo, pedido parcial agora)
    fica: escopo menor nunca encolhe o maior. Sem a marca
    ``pedida`` nada é removido.
    """
    if plano.tipo_destino != "album" or getattr(settings, "no_credits", False):
        # Sem créditos não há substituto: apagar o provisório
        # deixaria a pasta sem Tracklist (devin PR #51).
        return
    caminho = _booklet_provisorio(plano)
    if not caminho:
        return
    try:
        with open(caminho, encoding="utf-8") as fh:
            texto = fh.read()
    except OSError:
        return
    if _booklet_cobre_plano(plano, texto):
        return  # plano inteiro já listado: provisório serve
    try:
        os.remove(caminho)
    except OSError:
        return
    if plano.booklet == caminho:
        plano.booklet = ""


def _normalizar_marcador_booklet(texto: str) -> str:
    """Tracklist/booklet sempre com 🅴 último token, nunca ``[E]``.

    O gerador do núcleo publicado ainda formata ``[E]`` a partir do
    bool; a saída do deezer troca o marcador legado por 🅴 no fim do
    título do álbum (cabeçalho) e de cada faixa (antes da duração),
    sem tocar créditos, descrição ou letras anexadas.
    """

    def _album(encontrado: re.Match[str]) -> str:
        titulo = encontrado.group(1)
        if not tem_marcador(titulo):
            return encontrado.group(0)
        return f"ÁLBUM : {titulo_com_marcador(titulo, True)}"

    texto = re.sub(r"(?m)^ÁLBUM : (.+?)\s*$", _album, texto, count=1)

    def _faixa(encontrado: re.Match[str]) -> str:
        numero, titulo, duracao = encontrado.groups()
        if not tem_marcador(titulo):
            return encontrado.group(0)
        prefixo = f"[{numero}] {titulo_com_marcador(titulo, True)}"
        return f"{prefixo:<60} {duracao}"

    return re.sub(r"(?m)^\[(\d+(?:\.\d+)?)\] (.+?)\s+(\[\d+:\d+\])\s*$", _faixa, texto)


def _normalizar_booklet(caminho: str) -> None:
    """Reescreve o booklet só se o marcador legado mudar algo."""
    if not caminho or not os.path.isfile(caminho):
        return
    try:
        with open(caminho, encoding="utf-8") as fh:
            texto = fh.read()
        novo = _normalizar_marcador_booklet(texto)
        if novo == texto:
            return
        from ultra_core.auxiliares.arquivos import atomic_writer

        with atomic_writer(caminho, "w", encoding="utf-8") as fh:
            fh.write(novo)
    except Exception:
        pass


def _corrigir_qualidade_booklet(plano: PlanoLote, resultados: list[ResultadoItem]) -> None:
    """Troca a qualidade pedida do booklet antecipado pela real."""
    real = next((r.qualidade_real for r in resultados if not r.erro and r.qualidade_real), "")
    if not real:
        return
    if not plano.booklet or not os.path.isfile(plano.booklet):
        # Sem caminho (retomada) ou caminho velho (pasta renomeada
        # pela etiqueta real): o provisório mora na pasta do plano.
        plano.booklet = _booklet_provisorio(plano) or plano.booklet
    if not plano.booklet:
        return
    try:
        with open(plano.booklet, encoding="utf-8") as fh:
            texto_original = fh.read()
        texto, trocas = re.subn(
            r"(?m)^QUALIDADE : pedida .*$", lambda _: f"QUALIDADE : {real}", texto_original, count=1
        )
        if not trocas:
            return  # sem marca provisória: arquivo do usuário fica
        texto = _normalizar_marcador_booklet(texto)
        if texto == texto_original:
            return  # já corrigido/sem marca: não regrava à toa
        if trocas and not _booklet_cobre_plano(plano, texto):
            # Provisório parcial preservado (ex.: --no-credits sem
            # substituto): manter a marca p/ execução com créditos
            # regenerar o completo depois (devin PR #51).
            return
        # Atômico igual ao gerador do núcleo: falha de escrita no
        # fecho não trunca o Tracklist existente (devin PR #51).
        from ultra_core.auxiliares.arquivos import atomic_writer

        with atomic_writer(plano.booklet, "w", encoding="utf-8") as fh:
            fh.write(texto)
    except Exception:
        pass


def _gerar_booklet(settings: Settings, plano: PlanoLote, resultados: list[ResultadoItem]) -> str:
    """Tracklist.txt de créditos por álbum (``no_credits`` desliga).

    Mesmo gerador do núcleo que o qobuz usa; só álbum (playlist
    agrupa álbuns distintos e não ganha booklet misturado), só com
    faixa baixada/existente de verdade e nunca sobrescreve o que já
    existe. Extra: falha aqui não muda o resultado do download.
    """
    if getattr(settings, "no_credits", False) or plano.faixa_avulsa:
        return ""
    if plano.tipo_destino == "retry":
        if not plano.contexto.startswith("album:") or "booklet" not in plano.incompletudes:
            return ""
        total_album = max((f.total_faixas or 0) for f in plano.faixas) if plano.faixas else 0
        if total_album and len(plano.faixas) < total_album:
            return ""  # booklet parcial bloquearia a conclusão
    elif plano.tipo_destino != "album":
        return ""
    prontas = [r for r in resultados if not r.erro and r.caminho]
    if not prontas or not plano.faixas:
        return ""
    try:
        from ultra_core.auxiliares import tracklist as _tracklist

        primeira = plano.faixas[0]
        creditos = _faixas_creditos(plano)
        qualidade = next((r.qualidade_real for r in prontas if r.qualidade_real), "")
        album = {
            "titulo": limpar_marcador(primeira.album or primeira.titulo),
            "artista": primeira.artista_album or primeira.artista,
            "compositor": ", ".join(dict.fromkeys(c for f in creditos for c in f.compositores)),
            "rotulo": primeira.gravadora or "Independent",
            "genero": primeira.genero or ", ".join(primeira.generos),
            "data_lancamento": primeira.data or (str(primeira.ano) if primeira.ano else ""),
            "qualidade": qualidade,
            "explicito": any(f.explicita for f in creditos),
            "total_discos": max((f.total_discos or 1) for f in creditos),
            "descricao": "",
            "faixas": [
                {
                    "numero": f.numero or 0,
                    "disco": f.disco or 1,
                    "titulo": limpar_marcador(f.titulo),
                    "explicito": bool(f.explicita),
                    "duracao": int(f.duracao_segundos or 0),
                    "creditos": list(f.compositores),
                    "artista": f.artista,
                }
                for f in creditos
            ],
        }
        os.makedirs(plano.pasta, exist_ok=True)
        # Existente (legado incluso) é o booklet deste álbum: o
        # gerador não cria outro ao lado. Só o gerado agora e o
        # provisório do programa (marca ``QUALIDADE : pedida``)
        # normalizam p/ 🅴 e nome limpo; tracklist do usuário sem
        # essa prova fica intacto, nome e conteúdo (devin PR #101).
        legado = _caminho_booklet(plano.pasta, str(album["titulo"]))
        if os.path.isfile(legado):
            gerado = ""
            try:
                with open(legado, encoding="utf-8") as fh:
                    do_programa = bool(re.search(r"(?m)^QUALIDADE : pedida ", fh.read()))
            except OSError:
                do_programa = False
            if not do_programa:
                return gerado
            if plano.tipo_destino == "retry":
                try:
                    with open(legado, encoding="utf-8") as fh:
                        cobre = _booklet_cobre_plano(plano, fh.read())
                except OSError:
                    cobre = False
                if not cobre:
                    # Provisório parcial do programa: regenera inteiro.
                    try:
                        os.remove(legado)
                    except OSError:
                        return gerado
                    gerado = _tracklist.gerar_tracklist(plano.pasta, album) or ""
                    legado = gerado or legado
        else:
            gerado = _tracklist.gerar_tracklist(plano.pasta, album) or ""
            legado = gerado
        limpo = _tracklist.caminho_tracklist(plano.pasta, str(album["titulo"]))
        if legado and legado != limpo and os.path.isfile(legado) and not os.path.exists(limpo):
            try:
                os.replace(legado, limpo)
                legado = limpo
            except OSError:
                pass
        _normalizar_booklet(legado)
        return gerado
    except Exception:
        return ""


def gravar_capa_e_sentinela(
    settings: Settings,
    plano: PlanoLote,
    resultados: list[ResultadoItem],
    capa: bytes | None,
    *,
    sentinela: bool = True,
    contexto: str = "",
    preview: bool | None = None,
) -> None:
    if not resultados and not _colecao_do_plano(plano):
        return
    capa_salva = next(iter(plano.capas_salvas.values()), None) or capa
    if capa_salva and settings.save_cover_file:
        # Mesma política do preparo também no fecho: capa Apple que
        # chegou depois do preparo substitui a antiga; fallback
        # Deezer não rebaixa (devin PR #57).
        _origem_fecho = next((o for _b, o in plano.capas.values() if o), "")
        _gravar_cover_jpg(plano.pasta, capa_salva, _origem_fecho, substituir=plano.tipo_destino == "album")
    _remover_provisorio_de_escopo_menor(settings, plano)
    _gerar_booklet(settings, plano, resultados)
    _corrigir_qualidade_booklet(plano, resultados)
    # Associação playlist->pasta sobrevive a --no-m3u/sentinela
    # completa: é a prova p/ reconhecer pasta legada homônima.
    contexto_marcador = contexto or plano.contexto
    if contexto_marcador.startswith("playlist-id:"):
        identidade = contexto_marcador.split(":", 2)[1]
        try:
            os.makedirs(plano.pasta, exist_ok=True)
            with open(os.path.join(plano.pasta, ".deezer-playlist-id"), "w", encoding="utf-8") as marcador:
                marcador.write(identidade + "\n")
        except OSError:
            pass
    # Auditoria completa antes da sentinela/marcador: falta provada
    # (letra/tags/COMMENT/capa/booklet/cover) é pendência honesta.
    auditar_completude(settings, plano, resultados)
    faltantes_final: list[str] | None = None
    if sentinela and settings.write_sentinel:
        caminho = os.path.join(plano.pasta, ".missing.txt")
        try:
            anterior = _ler_sentinela(caminho)

            # Incompleto/corrompido sem erro também é pendência:
            # entra na sentinela p/ o retry local retomar.
            def pendente(r: ResultadoItem) -> bool:
                return resultado_incompleto(r)

            resolvidos = {r.faixa.id for r in resultados if not pendente(r)}
            faltantes = [a for a in anterior["ids"] if a not in resolvidos]
            for resultado in resultados:
                if pendente(resultado) and resultado.faixa.id not in faltantes:
                    faltantes.append(resultado.faixa.id)
            contexto_final = contexto or plano.contexto or anterior["contexto"]
            preview_final = preview
            if preview_final is None:
                preview_final = plano.preview if plano.preview is not None else anterior["preview"]
            if preview_final is None:
                preview_final = settings.preview
            # Ordem completa do lote (posição + nome reservado) para o
            # retry retomar no destino original e o M3U não encolher.
            # Nome na sentinela é o arquivo entregue (resultado),
            # não o destino reservado: --force pode trocar o
            # formato e o retry não recria o formato removido.
            resultado_por_id = {r.faixa.id: r for r in resultados}
            atuais = [
                [
                    faixa.id,
                    str(faixa.numero or ""),
                    str(faixa.total_faixas or ""),
                    os.path.relpath(resultado_por_id[faixa.id].caminho, plano.pasta)
                    if faixa.id in resultado_por_id and resultado_por_id[faixa.id].caminho
                    else (
                        os.path.relpath(plano.destinos[indice], plano.pasta)
                        if plano.destinos.get(indice)
                        else nome_arquivo(settings, faixa) + _extensao_padrao(settings)
                    ),
                ]
                for indice, faixa in enumerate(plano.faixas)
            ]
            # Requisito de capa que gerou a pendência sobrevive na
            # sentinela: retry com perfil deezer-first não apaga
            # pendência apple sem instalar a capa Apple.
            cover_final = settings.cover_priority
            if anterior["cover_priority"].startswith("apple") and not cover_final.startswith("apple"):
                cover_final = anterior["cover_priority"]

            # Identidade inequívoca da coleção: playlist-id:<id>:<título>
            # (favoritos = playlist-id:favoritos:...). Sentinela antiga
            # playlist:<título> só migra quando o título completo é o
            # mesmo -- pasta igual não prova identidade, e título
            # numérico não é ID.
            def _identidade(ctx: str) -> str:
                partes = ctx.split(":", 2)
                if len(partes) == 3 and partes[0] == "playlist-id":
                    return f"playlist-id:{partes[1]}"
                return ctx

            def _titulo_playlist(ctx: str) -> str:
                if ctx.startswith("playlist-id:"):
                    return ctx.split(":", 2)[2] if ctx.count(":") >= 2 else ""
                if ctx.startswith("playlist:"):
                    return ctx[len("playlist:") :]
                return ""

            mesmo_contexto = (
                not anterior["contexto"]
                or _identidade(anterior["contexto"]) == _identidade(contexto_final)
                or (
                    anterior["contexto"].startswith("playlist:")
                    and contexto_final.startswith("playlist-id:")
                    and _titulo_playlist(anterior["contexto"]) == _titulo_playlist(contexto_final)
                )
            )
            colecao = _colecao_do_plano(plano)
            if colecao and mesmo_contexto:
                # Coleção completa reconcilia: ordem é a da coleção
                # (não a do lote) e quem saiu dela não volta pelo
                # retry/M3U. Faixa fora do lote mantém o nome da
                # sentinela anterior ou o arquivo já baixado, e a
                # pendência dela sobrevive ao sync incremental
                # (review devin PR #7).
                por_id_atual = {p[0]: p for p in atuais}
                por_id_anterior = {
                    p[0]: (p if len(p) == 4 else [p[0], p[1], "", p[2]]) for p in anterior["ordem"]
                }
                fora_do_lote = [f for f in colecao if f.id not in por_id_atual]
                existentes = (
                    _existentes_por_id(plano.pasta)
                    if any(f.id not in por_id_anterior for f in fora_do_lote)
                    else {}
                )
                ordem = []
                for faixa in colecao:
                    if faixa.id in por_id_atual:
                        ordem.append(por_id_atual[faixa.id])
                        continue
                    nome = (
                        por_id_anterior.get(faixa.id, ["", "", "", ""])[3]
                        or existentes.get(faixa.id, "")
                        or nome_arquivo(settings, faixa) + _extensao_padrao(settings)
                    )
                    ordem.append([faixa.id, str(faixa.numero or ""), str(faixa.total_faixas or ""), nome])
                ids_colecao = {f.id for f in colecao}
                faltantes = [a for a in faltantes if a in ids_colecao]
            else:
                ordem = [list(p) for p in anterior["ordem"]]
                # Sentinela antiga sem total: normaliza para 4 campos.
                ordem = [p if len(p) == 4 else [p[0], p[1], "", p[2]] for p in ordem]
                conhecidos = {p[0] for p in ordem}
                for entrada in atuais:
                    if entrada[0] in conhecidos:
                        ordem = [entrada if p[0] == entrada[0] else p for p in ordem]
                    else:
                        ordem.append(entrada)
                        conhecidos.add(entrada[0])
            if (
                preview_final
                and anterior["preview"] is False
                and any(a in anterior["ids"] for a in faltantes)
            ):
                # Modo escolhido depois da reconciliação: prévia não
                # rebaixa pendência completa sobrevivente p/ 30s, mas
                # falha nova de prévia não herda modo completo se a
                # pendência completa saiu da coleção.
                preview_final = False
            if plano.incompletudes:
                # Booklet/cover faltando: retry refaz a complementação
                # das faixas da ordem (existente auditado, sem áudio
                # novo) e o fecho regenera booklet/cover.
                for entrada in ordem:
                    if entrada[0] not in faltantes:
                        faltantes.append(entrada[0])
            if faltantes:
                os.makedirs(plano.pasta, exist_ok=True)
                linhas = []
                if contexto_final:
                    linhas.append(f"#contexto:{contexto_final}")
                linhas.append(f"#preview:{1 if preview_final else 0}")
                if cover_final:
                    linhas.append(f"#cover-priority:{cover_final}")
                if plano.incompletudes:
                    linhas.append("#incompleto:" + ",".join(plano.incompletudes))
                linhas += [f"#faixa:{p[0]}|{p[1]}|{p[2]}|{p[3]}" for p in ordem]
                linhas += faltantes
                with open(caminho, "w", encoding="utf-8") as arquivo:
                    arquivo.write("\n".join(linhas) + "\n")
            elif os.path.isfile(caminho):
                os.remove(caminho)
            faltantes_final = faltantes
        except OSError:
            pass
    # Marcador honesto: [INCOMPLETE] marca ao falhar/faltar e só
    # sai com auditoria completa provada (sem pendência na
    # sentinela, sem falta do álbum, resultados completos), uma
    # vez só e sem mesclar destino com conteúdo. Faixa avulsa não
    # fecha nem marca o álbum inteiro; prévia não marca.
    if _colecao_inteira(plano):
        if faltantes_final is not None:
            completo = (
                not faltantes_final
                and not plano.incompletudes
                and (_resultados_completos(resultados) if resultados else True)
            )
        else:
            completo = _resultados_completos(resultados) and not plano.incompletudes
        entregues_dentro = all(
            not r.caminho or os.path.abspath(r.caminho).startswith(os.path.abspath(plano.pasta) + os.sep)
            for r in resultados
            if not r.erro
        )
        if completo and entregues_dentro and (not (settings.preview or plano.preview) or plano.preview):
            if _pasta_marcada(plano.pasta):
                _renomear_sem_marcador(plano, resultados, settings)
        elif not completo and resultados and _pode_marcar(plano) and not (settings.preview or plano.preview):
            _renomear_com_marcador(plano, resultados, settings)


def _pasta_qualidade_real(settings: Settings, plano: PlanoLote, resultados: list[ResultadoItem]) -> None:
    """Pasta do álbum/faixa com a qualidade **real** sondada.

    Em qualquer qualidade pedida e só destino ``album`` (álbum
    inteiro ou faixa avulsa): playlist e retry nunca são
    renomeados -- a pasta da playlist/sentinela fica onde está
    (review devin PR #8; ``ordem_completa`` não é o tipo). Sonda
    cada arquivo entregue/existente pelo cálculo centralizado do
    núcleo (#137) e renomeia para ``... [FLAC 16/44.1]``/
    ``[FLAC 24/192]``/``[MP3 320]`` (uniforme) ou a etiqueta mista
    (``[FLAC 24/192 · 16/44.1]``), sem prometer o teto configurado.
    Desconhecida em qualquer faixa,
    prévia ou template sem ``{quality_tag}``: não renomeia -- pasta
    nunca promete o teto. Destino já existente recebe os arquivos
    sem sobrescrever homônimo (conflito fica na origem e o resultado
    continua apontando para a origem, nunca para o homônimo alheio).
    Entregue reconhecido numa variante etiquetada anterior também
    consolida no destino final quando a etiqueta muda (mista).
    Pedido parcial (faixa avulsa) nunca desmembra o álbum: existente
    em variante etiquetada fica onde está e pasta com outras faixas
    não é renomeada pela qualidade de uma só -- só a coleção
    completa consolida (review devin PR #8). Destino reservado de
    faixa que falhou remapeia para a pasta final, senão a sentinela
    apontava de volta p/ a pasta sem etiqueta e o retry gravava a
    faixa recuperada fora do álbum.
    """
    if not _elegivel_etiqueta_real(settings, plano) or not plano.faixas:
        return
    entregues = [r for r in resultados if not r.erro and r.caminho and os.path.isfile(r.caminho)]
    if not entregues:
        return
    if _pasta_marcada(plano.pasta) and any(
        not os.path.abspath(r.caminho).startswith(os.path.abspath(plano.pasta) + os.sep) for r in entregues
    ):
        return  # álbum dividido marcada/final: nada move aqui
    etiqueta = etiqueta_pasta_de_arquivos(r.caminho for r in entregues)
    if not etiqueta:
        return
    destino_pasta = pasta_album(settings, plano.faixas[0], quality_tag=etiqueta)
    origem = plano.pasta
    # Biblioteca legada (álbum direto na raiz): etiqueta no mesmo
    # pai, sem migrar p/ Album/ no meio do download; template
    # aninhado na raiz respeita o caminho (ver _destino_legado_raiz).
    destino_pasta = _destino_legado_raiz(settings, origem, destino_pasta, plano.faixas[0])
    if _pasta_marcada(origem):
        # A etiqueta real entra e o marcador fica: só o fecho final,
        # com cover/booklet auditados, desmarca a pasta.
        destino_pasta = os.path.join(
            os.path.dirname(destino_pasta),
            "[INCOMPLETE] " + nome_sem_marcador_estado(os.path.basename(destino_pasta)),
        )
    # Retomada marcada nunca mescla com destino ocupado (review
    # devin PR #102): destino final com conteúdo desvia p/ a
    # variante marcada etiquetada; se ela também está ocupada,
    # nada renomeia/move -- a marcada fica como está.
    _entregue_marcado = _pasta_marcada(origem) or any(
        estado_marcador_pasta(os.path.basename(os.path.dirname(r.caminho))) != "ok"
        or estado_marcador_pasta(os.path.basename(os.path.dirname(os.path.dirname(r.caminho)))) != "ok"
        for r in entregues
    )
    if (
        _entregue_marcado
        and os.path.abspath(destino_pasta) != os.path.abspath(origem)
        and _pasta_final_ocupada(destino_pasta)
    ):
        if any(
            os.path.abspath(r.caminho).startswith(os.path.abspath(destino_pasta) + os.sep) for r in entregues
        ):
            # Álbum dividido marcada/final: desviar p/ outra
            # marcada retiraria da final as faixas reaproveitadas
            # dela (devin PR #102). Nada move; cada pasta fica.
            return
        if _pasta_marcada(destino_pasta):
            return
        destino_marcado = os.path.join(
            os.path.dirname(destino_pasta),
            "[INCOMPLETE] " + nome_sem_marcador_estado(os.path.basename(destino_pasta)),
        )
        if os.path.abspath(destino_marcado) != os.path.abspath(origem) and _pasta_final_ocupada(
            destino_marcado
        ):
            return
        destino_pasta = destino_marcado
    origem_abs = os.path.abspath(origem)
    destino_abs = os.path.abspath(destino_pasta)
    variantes_abs = {
        os.path.abspath(v) for v in _pastas_variantes_etiqueta(settings, origem, plano.faixas[0])
    }
    # Modelo sem identidade do álbum (ex.: {release_type}/[{quality_tag}]):
    # a pasta é agrupador compartilhado por vários álbuns/edições.
    _exclusiva_album = "{album}" in settings.folder_format or "{album_title}" in settings.folder_format
    if not plano.album_completo:
        # Raiz (origem/destino/variante) de cada entregue; subpasta
        # de disco fica um nível abaixo da raiz do álbum.
        def _raiz(caminho: str) -> str:
            caminho_abs = os.path.abspath(caminho)
            for raiz in (origem_abs, destino_abs, *sorted(variantes_abs)):
                if caminho_abs.startswith(raiz + os.sep):
                    return raiz
            return ""

        raizes = {_raiz(r.caminho) for r in entregues}
        if len(raizes) != 1 or "" in raizes:
            return  # espalhado/fora: pedido parcial não consolida
        raiz_unica = next(iter(raizes))
        ids_entregues = {r.faixa.id for r in entregues}
        caminhos_entregues = {os.path.abspath(r.caminho) for r in entregues}
        audios_raiz = [
            os.path.join(raiz, nome)
            for raiz, _pastas, arquivos in os.walk(raiz_unica)
            for nome in arquivos
            if nome.lower().endswith(_EXTENSOES_CONHECIDAS)
        ]
        outros = [
            caminho
            for caminho in audios_raiz
            if os.path.abspath(caminho) not in caminhos_entregues and id_da_tag(caminho) not in ids_entregues
        ]
        if outros:
            # Faixa avulsa nova numa variante etiquetada anterior:
            # a etiqueta tem de refletir o álbum inteiro que mora
            # ali, não só a primeira faixa (review devin PR #105).
            # Só renomeia a pasta inteira se todo áudio dela for
            # provadamente deste álbum (tags) e o destino estiver
            # livre -- sem desmembrar nem tocar noutra coleção.
            from deezer_dl.biblioteca.local import _primeira as _primeira_tag
            from deezer_dl.biblioteca.local import _tags as _tags_arquivo

            faixa_ref = plano.faixas[0]
            album_ref = limpar_marcador(faixa_ref.album).casefold()
            artista_ref = artista_principal(
                faixa_ref.artista_album or faixa_ref.artista,
                getattr(settings, "artists_with_comma", ""),
            ).casefold()

            def _mesmo_album(caminho: str) -> bool:
                tags_arq = _tags_arquivo(caminho)
                album_arq = limpar_marcador(_primeira_tag(tags_arq, "album")).casefold()
                artista_arq = artista_principal(
                    _primeira_tag(tags_arq, "albumartist", "artist"),
                    getattr(settings, "artists_with_comma", ""),
                ).casefold()
                # Outra edição do mesmo título/artista não é este
                # álbum: ID de edição gravado, quando há dos dois
                # lados, tem de coincidir (review devin PR #105).
                album_id_arq = _primeira_tag(tags_arq, "deezer_album_id").strip()
                if album_id_arq and faixa_ref.album_id and album_id_arq != str(faixa_ref.album_id):
                    return False
                return bool(album_arq) and album_arq == album_ref and artista_arq == artista_ref

            # Pasta compartilhada (modelo sem identidade) nunca é
            # renomeada inteira no parcial: deslocaria outra
            # edição/álbum que mora nela (review devin PR #105).
            etiqueta_toda = (
                etiqueta_pasta_de_arquivos(audios_raiz)
                if _exclusiva_album and all(_mesmo_album(c) for c in outros)
                else ""
            )
            destino_todo = (
                pasta_album(settings, faixa_ref, quality_tag=etiqueta_toda) if etiqueta_toda else ""
            )
            if destino_todo:
                # Biblioteca legada (álbum direto na raiz): etiqueta
                # no mesmo pai, sem migrar p/ Album/ no parcial;
                # template aninhado na raiz respeita o caminho.
                destino_todo = _destino_legado_raiz(settings, raiz_unica, destino_todo, faixa_ref)
            if destino_todo and _pasta_marcada(raiz_unica):
                destino_todo = os.path.join(
                    os.path.dirname(destino_todo),
                    "[INCOMPLETE] " + nome_sem_marcador_estado(os.path.basename(destino_todo)),
                )
            if destino_todo and os.path.abspath(destino_todo) == raiz_unica:
                plano.pasta = raiz_unica  # etiqueta já é a do álbum todo
                return
            if (
                not destino_todo
                or os.path.exists(destino_todo)
                or os.path.abspath(destino_todo).startswith(raiz_unica + os.sep)
                or raiz_unica == os.path.abspath(settings.directory)
                or os.path.abspath(destino_todo) == os.path.abspath(settings.directory)
            ):
                if raiz_unica != origem_abs:
                    plano.pasta = raiz_unica  # já mora no álbum: fica
                return
            try:
                os.makedirs(os.path.dirname(destino_todo), exist_ok=True)
                os.rename(raiz_unica, destino_todo)
            except OSError:
                if raiz_unica != origem_abs:
                    plano.pasta = raiz_unica
                return
            for resultado in resultados:
                caminho_abs = os.path.abspath(resultado.caminho) if resultado.caminho else ""
                if caminho_abs.startswith(raiz_unica + os.sep):
                    resultado.caminho = os.path.join(destino_todo, os.path.relpath(caminho_abs, raiz_unica))
            plano.destinos = {
                i: (
                    os.path.join(destino_todo, os.path.relpath(os.path.abspath(c), raiz_unica))
                    if os.path.abspath(c).startswith(raiz_unica + os.sep)
                    else c
                )
                for i, c in plano.destinos.items()
            }
            if plano.booklet and os.path.abspath(plano.booklet).startswith(raiz_unica + os.sep):
                plano.booklet = os.path.join(
                    destino_todo, os.path.relpath(os.path.abspath(plano.booklet), raiz_unica)
                )
            plano.pasta = destino_todo
            return
        if raiz_unica != origem_abs:
            plano.pasta = raiz_unica  # já mora no álbum: fica
            return
        # Só as entregues na origem: renomeação normal abaixo.
    # Qualidade real no Tracklist ANTES de renomear/mover: depois
    # do rename o caminho guardado apontava p/ a pasta antiga e o
    # arquivo final ficava com a pedida (devin PR #49).
    _corrigir_qualidade_booklet(plano, resultados)
    # Modelo sem identidade do álbum (ex.: {release_type}/[{quality_tag}]):
    # a origem sem etiqueta é um agrupador compartilhado por vários
    # álbuns -- renomear/mesclar a pasta inteira moveria álbuns
    # alheios (review devin PR #105). Só as entregues deste plano
    # (e o booklet dele) mudam de pasta; o resto fica onde está.
    # Raiz da biblioteca nunca renomeia nem é destino (template sem
    # componente põe o álbum nela; mover a raiz levaria os outros
    # álbuns junto) -- classe do qobuz #176.
    if os.path.abspath(settings.directory) in (origem_abs, destino_abs):
        return
    movidos: dict[str, str] = {}
    renomeou_inteira = False
    # Destino aninhado (ancestral/descendente da origem): contrato
    # único do núcleo, troca via temporária irmã só com a cadeia
    # limpa. Recusando (conteúdo alheio na cadeia/destino ocupado)
    # ou com núcleo antigo, só as entregues/booklet/letra externa
    # mudam de pasta pelo caminho restrito abaixo -- nunca a
    # varredura arquivo a arquivo da origem inteira, que varria
    # conteúdo alheio p/ dentro do destino.
    _aninhado = destino_abs.startswith(origem_abs + os.sep) or origem_abs.startswith(destino_abs + os.sep)
    _aninhado_recusado = False
    # Subpasta alheia na origem (outra edição morando na pasta
    # provisória, ex.: [{quality_tag}]/{album_title} com destino em
    # outro ramo): renomear/mesclar a pasta inteira a deslocaria
    # junto -- só as entregues mudam, pelo caminho restrito.
    if _exclusiva_album and not _aninhado and os.path.isdir(origem):
        # Prefixo de disco configurável (ex.: "Volume {disc_number:02d}")
        # também é subpasta do álbum, não conteúdo alheio.
        _prefixo_disco = re.escape(str(getattr(settings, "multiple_disc_prefix", "") or ""))
        _prefixo_disco = re.sub(r"\\\{disc_number[^}]*\\\}", r"\\d+", _prefixo_disco)
        # Prefixo só é disco em álbum multidisco: em disco único,
        # "Volume 01" é outra edição e não pode ir junto (Devin #107).
        if not any((faixa.total_discos or 1) > 1 or (faixa.disco or 1) > 1 for faixa in plano.faixas):
            _prefixo_disco = ""
        try:
            _alheias = [
                nome
                for nome in os.listdir(origem_abs)
                if os.path.isdir(os.path.join(origem_abs, nome))
                and not re.fullmatch(r"(?i)(?:cd|dis[ck]o?|dvd)[\s._-]*\d+", nome)
                and not (_prefixo_disco and re.fullmatch(_prefixo_disco, nome))
            ]
        except OSError:
            _alheias = []
        _aninhado_recusado = bool(_alheias)
    try:
        if _exclusiva_album and _aninhado and origem_abs != destino_abs and os.path.isdir(origem):
            _final = _renomear_seguro_nucleo(origem, destino_pasta, settings.directory)
            if _final and os.path.abspath(_final) == destino_abs:
                renomeou_inteira = True
                for resultado in entregues:
                    relativo = os.path.relpath(resultado.caminho, origem)
                    if not relativo.startswith(".." + os.sep) and relativo != "..":
                        movidos[os.path.abspath(resultado.caminho)] = os.path.join(destino_pasta, relativo)
            elif _final and os.path.abspath(_final) != origem_abs:
                # Recuperação deixou o conteúdo na temporária nomeada:
                # aponta o plano p/ ela, sem fingir destino/origem.
                plano.pasta = _final
                return
            else:
                _aninhado_recusado = True
        if renomeou_inteira:
            pass
        elif (not _exclusiva_album or _aninhado_recusado) and os.path.abspath(origem) != destino_abs:
            os.makedirs(destino_pasta, exist_ok=True)
            for resultado in entregues:
                caminho_abs = os.path.abspath(resultado.caminho)
                if not caminho_abs.startswith(origem_abs + os.sep):
                    continue
                # Já mora no destino ou numa variante etiquetada
                # filha da origem: relativo à origem duplicaria a
                # etiqueta; a consolidação por variante abaixo
                # calcula da raiz dela (review devin PR #105). No
                # ancestral recusado a entregue mora no destino só
                # por estar dentro da origem: ela ainda tem de subir.
                if (
                    caminho_abs.startswith(destino_abs + os.sep)
                    and not caminho_abs.startswith(origem_abs + os.sep)
                ) or any(caminho_abs.startswith(variante + os.sep) for variante in variantes_abs):
                    continue
                para = os.path.join(destino_pasta, os.path.relpath(caminho_abs, origem_abs))
                if os.path.abspath(para) == caminho_abs or os.path.exists(para):
                    continue  # nunca sobrescreve homônimo
                os.makedirs(os.path.dirname(para), exist_ok=True)
                shutil.move(resultado.caminho, para)
                movidos[caminho_abs] = para
                # Letra externa (.lrc/.ttml, qualquer caixa) mora ao
                # lado do áudio pelo mesmo nome-base: acompanha, ou
                # a auditoria a registra ausente (devin PR #105).
                tronco = os.path.splitext(caminho_abs)[0]
                for nome_lado in os.listdir(os.path.dirname(caminho_abs)):
                    lado = os.path.join(os.path.dirname(caminho_abs), nome_lado)
                    tronco_lado, ext_lado = os.path.splitext(lado)
                    if tronco_lado.casefold() != tronco.casefold() or ext_lado.casefold() not in (
                        ".lrc",
                        ".ttml",
                    ):
                        continue
                    para_lado = os.path.splitext(para)[0] + ext_lado
                    if os.path.exists(para_lado):
                        continue
                    shutil.move(lado, para_lado)
                    movidos[os.path.abspath(lado)] = para_lado
            if plano.booklet and os.path.isfile(plano.booklet):
                booklet_abs = os.path.abspath(plano.booklet)
                if booklet_abs.startswith(origem_abs + os.sep):
                    para_booklet = os.path.join(destino_pasta, os.path.relpath(booklet_abs, origem_abs))
                    if not os.path.exists(para_booklet):
                        os.makedirs(os.path.dirname(para_booklet), exist_ok=True)
                        shutil.move(plano.booklet, para_booklet)
                        movidos[booklet_abs] = para_booklet
            # Capa e sentinela da raiz acompanham: sentinela esquecida
            # na origem faz o retry baixar de novo na pasta antiga o
            # que já foi entregue (Devin #107).
            for nome_estado in ("cover.jpg", ".missing.txt"):
                estado = os.path.join(origem_abs, nome_estado)
                para_estado = os.path.join(destino_pasta, nome_estado)
                if nome_estado == ".missing.txt" and os.path.isfile(estado):
                    # Sentinela de playlist/outro álbum na pasta
                    # compartilhada não acompanha: só a deste álbum,
                    # provada por contexto ou IDs do plano.
                    try:
                        dados_sentinela = _ler_sentinela(estado)
                    except OSError:
                        # Ilegível aqui só não anda (áudio já moveu e
                        # precisa remapear); fora daqui a leitura segue
                        # levantando p/ a sincronização não apagar
                        # pendências que não conseguiu ler.
                        continue
                    ids_plano = {faixa.id for faixa in plano.faixas if faixa.id}
                    if not (
                        (plano.contexto and dados_sentinela["contexto"] == plano.contexto)
                        or ids_plano & set(dados_sentinela["ids"])
                        or ids_plano & {parte[0] for parte in dados_sentinela["ordem"]}
                    ):
                        continue
                if os.path.isfile(estado) and not os.path.exists(para_estado):
                    os.makedirs(destino_pasta, exist_ok=True)
                    shutil.move(estado, para_estado)
                    movidos[estado] = para_estado
        elif os.path.isdir(origem) and os.path.abspath(origem) != destino_abs:
            if not os.path.exists(destino_pasta) and not destino_abs.startswith(origem_abs + os.sep):
                os.makedirs(os.path.dirname(destino_pasta), exist_ok=True)
                os.rename(origem, destino_pasta)
                renomeou_inteira = True
                for resultado in entregues:
                    relativo = os.path.relpath(resultado.caminho, origem)
                    if not relativo.startswith(".." + os.sep) and relativo != "..":
                        movidos[os.path.abspath(resultado.caminho)] = os.path.join(destino_pasta, relativo)
            else:
                os.makedirs(destino_pasta, exist_ok=True)
                for raiz, pastas, arquivos in os.walk(origem):
                    pastas[:] = [
                        nome for nome in pastas if os.path.abspath(os.path.join(raiz, nome)) != destino_abs
                    ]
                    if os.path.abspath(raiz).startswith(destino_abs + os.sep):
                        continue
                    for nome in arquivos:
                        de = os.path.join(raiz, nome)
                        para = os.path.join(destino_pasta, os.path.relpath(de, origem))
                        if os.path.exists(para):
                            continue  # nunca sobrescreve homônimo
                        os.makedirs(os.path.dirname(para), exist_ok=True)
                        shutil.move(de, para)
                        movidos[os.path.abspath(de)] = para
                for raiz, _pastas, _arquivos in os.walk(origem, topdown=False):
                    try:
                        os.rmdir(raiz)
                    except OSError:
                        pass  # conflito/desconhecido fica e é visível
        # Entregues fora da origem e do destino (variante etiquetada
        # anterior, ex.: [FLAC 16/44.1] virando etiqueta mista) só
        # consolidam com identidade provada e sem homônimo no destino.
        for resultado in entregues:
            caminho_abs = os.path.abspath(resultado.caminho)
            if caminho_abs in movidos or caminho_abs.startswith(destino_abs + os.sep):
                continue
            pasta_do_arquivo = os.path.dirname(caminho_abs)
            # A variante é a pasta do álbum; subpasta de disco fica um
            # nível abaixo dela.
            raiz_variante = (
                pasta_do_arquivo
                if pasta_do_arquivo in variantes_abs
                else os.path.dirname(pasta_do_arquivo)
                if os.path.dirname(pasta_do_arquivo) in variantes_abs
                else ""
            )
            if not raiz_variante or id_da_tag(resultado.caminho) != resultado.faixa.id:
                continue
            para = os.path.join(destino_pasta, os.path.relpath(caminho_abs, raiz_variante))
            if os.path.exists(para):
                continue  # homônimo no destino: nada se move nem se aponta
            os.makedirs(os.path.dirname(para), exist_ok=True)
            shutil.move(resultado.caminho, para)
            movidos[caminho_abs] = para
            # Letra externa de mesmo nome-base acompanha a faixa da
            # variante, senão fica separada na pasta antiga.
            tronco = os.path.splitext(caminho_abs)[0]
            for nome_lado in os.listdir(os.path.dirname(caminho_abs)):
                lado = os.path.join(os.path.dirname(caminho_abs), nome_lado)
                tronco_lado, ext_lado = os.path.splitext(lado)
                if tronco_lado.casefold() != tronco.casefold() or ext_lado.casefold() not in (
                    ".lrc",
                    ".ttml",
                ):
                    continue
                para_lado = os.path.splitext(para)[0] + ext_lado
                if os.path.exists(para_lado):
                    continue
                shutil.move(lado, para_lado)
                movidos[os.path.abspath(lado)] = para_lado
    except OSError:
        return  # renomear é organização: falha não perde download

    def _novo(caminho: str, faixa_id: str = "", *, reservado: bool = False) -> str:
        if not caminho:
            return caminho
        caminho_abs = os.path.abspath(caminho)
        if caminho_abs in movidos:
            return movidos[caminho_abs]
        if caminho_abs.startswith(destino_abs + os.sep):
            return caminho  # já estava no destino final
        relativo = os.path.relpath(caminho, origem)
        if relativo.startswith(".." + os.sep) or relativo == "..":
            return caminho
        candidato = os.path.join(destino_pasta, relativo)
        if reservado and not os.path.isfile(caminho):
            # Destino ainda não gravado (faixa que falhou): remapeia
            # p/ a nova raiz preservando nome/subpasta, senão a
            # sentinela mandava o retry p/ a pasta sem etiqueta e a
            # faixa recuperada nascia fora do álbum (devin PR #8).
            return candidato
        # Não movido (conflito): só aponta para o destino se o arquivo
        # de lá for inequivocamente esta faixa (mesmo DEEZER_ID);
        # homônimo alheio nunca vira o caminho do resultado.
        if faixa_id and os.path.isfile(candidato) and id_da_tag(candidato) == faixa_id:
            return candidato
        return caminho

    if plano.booklet:
        booklet_abs = os.path.abspath(plano.booklet)
        if booklet_abs in movidos:
            plano.booklet = movidos[booklet_abs]
        elif renomeou_inteira and booklet_abs.startswith(origem_abs + os.sep):
            # Pasta inteira renomeada: o Tracklist foi junto. No
            # caminho de conflito (mover arquivo a arquivo) só o
            # ``movidos`` prova; homônimo no destino nunca é adotado.
            plano.booklet = os.path.join(destino_pasta, os.path.relpath(booklet_abs, origem_abs))
    for resultado in resultados:
        resultado.caminho = _novo(resultado.caminho, resultado.faixa.id)
    plano.destinos = {
        i: _novo(c, plano.faixas[i].id if i < len(plano.faixas) else "", reservado=True)
        for i, c in plano.destinos.items()
    }
    # A pasta do plano é a final quando tudo que foi entregue mora
    # nela (sentinela/capa/resumo vão para lá), mesmo se a origem
    # sobrou com conflito ou nem existia (tudo já etiquetado).
    if entregues and all(os.path.abspath(r.caminho).startswith(destino_abs + os.sep) for r in entregues):
        plano.pasta = destino_pasta


def _completar_letra_com_qualidade(
    settings: Settings,
    cliente: Any,
    faixa: Faixa,
    resultado: ResultadoItem,
    capa_faixa: bytes | None,
    origem_capa: str,
    apple_faixa: str,
    apple_album: str,
    etapa: Callable[[str], None] | None,
    *,
    engine: Any = None,
    prefetch: dict[str, Any] | None = None,
    cancelar: threading.Event | asyncio.Event | None = None,
) -> tuple[str, str]:
    """Entrega da letra inteira fora do laço, qualidade da tag inclusa.

    A qualidade do COMMENT era lida (mutagen/disco) como argumento
    do ``asyncio.to_thread`` -- ou seja, no laço de eventos, com o
    tick da linha viva esperando a leitura. Aqui ela nasce na
    mesma thread que entrega a letra.
    """
    qualidade = (
        qualidade_da_tag(resultado.caminho) or resultado.qualidade_real
        if resultado.pulada
        else resultado.qualidade_real or qualidade_da_tag(resultado.caminho)
    )
    return _normalizar_entrega_letra(
        _completar_letra(
            settings,
            cliente,
            faixa,
            resultado.caminho,
            qualidade,
            capa_faixa,
            origem_capa,
            apple_faixa,
            apple_album,
            etapa,
            engine=engine,
            prefetch=prefetch,
            cancelar=cancelar,
        )
    )


async def baixar_plano(
    settings: Settings,
    cliente: Any,
    plano: PlanoLote,
    *,
    capa: bytes | None = None,
    dry_run: bool = False,
    progresso: Callable[[ResultadoItem], None] | None = None,
    concluido: Callable[[ResultadoItem], None] | None = None,
    etapa: Callable[[int, Faixa, str], None] | None = None,
    buscar_capas: Callable[..., dict[str, tuple[bytes, str]]] | None = None,
    antes_do_audio: Callable[[], None] | None = None,
    inicio: Callable[[int, Faixa], None] | None = None,
    progresso_download: Callable[[int, Faixa, ProgressoTransferencia], None] | None = None,
    tick_progresso: Callable[[], None] | None = None,
    cancelar: threading.Event | asyncio.Event | None = None,
    prazo_capa_s: float = PRAZO_ESPERA_CAPA_S,
    aviso: Callable[[str], None] | None = None,
) -> list[ResultadoItem]:
    """Baixa o plano no pool, com pipeline de capa e letra.

    ``buscar_capas`` roda em fio daemon e resolve ANTES do áudio:
    a largada dos workers espera a capa até
    ``PRAZO_CAPA_ANTES_AUDIO_S`` (informação da capa primeiro);
    vencido o prazo, o áudio começa sem esperar e a busca segue em
    paralelo -- cada worker só espera a capa do seu álbum ao gravar
    as tags, até
    um prazo absoluto único (``prazo_capa_s`` desde a largada da
    busca, não um teto novo por faixa): vencido, abandona com aviso
    conciso em ``plano.aviso_capa`` e o fio daemon nunca segura a
    saída do processo. Com ``pipeline`` ligado (padrão), a letra é
    estágio próprio depois dos downloads; desligado, volta para
    dentro do worker. ``delay`` pausa antes de cada faixa (nunca no
    dry-run), com largadas escalonadas no paralelo (sem rajada) e
    vigia de demora na pausa conhecida -- "Baixando" só sai depois
    da pausa. ``etapa(indice, faixa, texto)`` leva a posição no
    plano: playlist que repete o mesmo objeto não confunde o índice
    (nada de ``id(objeto)``). ``progresso_download(indice, faixa,
    progresso)`` recebe bytes/velocidade/ETA/tentativa;
    ``tick_progresso`` é chamado 2x/s pelo laço principal (a barra
    sequencial redesenha o stall sem esperar byte novo);
    ``progresso(resultado)`` sai ao fim do worker de áudio e
    ``concluido(resultado)`` uma vez por faixa, só depois da entrega
    da letra do pipeline (ordem de conclusão real: é ele que fecha a
    árvore da faixa no terminal, igual ao qobuz); ``cancelar`` aborta
    as transferências em andamento entre
    blocos (Ctrl+C liga o evento interno antes de propagar, sem
    esperar timeout de leitura nem deixar parcial no destino). O
    tick da demora vive até o fim do plano, estágio de letra
    inclusive, e é aguardado no cancelamento.
    """
    evento_cancelar = cancelar if cancelar is not None else threading.Event()
    # Reserva varre a pasta e lê tags (mutagen) por faixa: fora do
    # laço, igual ao download -- lote grande não congela o tick.
    from deezer_dl.nucleo.debug_etapas import etapa_async as _etapa_debug_async
    from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

    async with _etapa_debug_async("reserva-destinos-existente"):
        await rodar("scan", reservar_destinos, settings, plano)
    trabalhadores = trabalhadores_efetivos(settings, len(plano.faixas))
    # Pipeline de entrega da letra só no paralelo: no sequencial a
    # faixa fecha inteira (áudio -> letra -> Concluído) antes da
    # próxima largada, igual ao qobuz -- senão a árvore intercala
    # [02/03] Baixando no meio dos ramos da [01/03]. A pré-busca da
    # cascata continua sobreposta ao áudio nos dois modos.
    pipeline = bool(settings.pipeline) and not dry_run and trabalhadores > 1
    if not pipeline and settings.adaptive_workers and not dry_run:
        # Sem pipeline não há limiter AIMD: o pool fixo usa a
        # largada adaptativa (sqrt), não o teto (devin PR #64).
        trabalhadores = trabalhadores_iniciais(settings, len(plano.faixas))
    # Pipeline rede/pós (igual qobuz): vaga de rede liberada ao
    # fim do áudio; pós com vaga própria limitada; em andamento
    # limitado a workers+post (backpressure). Adaptativo AIMD
    # começa em ceil(sqrt(total)) e reage a sucesso/throttle.
    _limiter: AdaptiveLimiter | None = None
    _vaga_rede: Any = None
    _vaga_post: asyncio.Semaphore | None = None
    if pipeline:
        if settings.adaptive_workers:

            def _mudou_limite(antigo: int, novo: int, motivo: str) -> None:
                if aviso is not None:
                    verbo = "Reduzindo" if novo < antigo else "Aumentando"
                    aviso(f"{verbo} downloads simultâneos: {antigo} -> {novo} ({motivo})")

            _limiter = AdaptiveLimiter(
                trabalhadores,
                initial_limit=trabalhadores_iniciais(settings, len(plano.faixas)),
                on_change=_mudou_limite,
            )
            _vaga_rede = _limiter
        else:
            _vaga_rede = asyncio.Semaphore(trabalhadores)
        _vaga_post = asyncio.Semaphore(post_limit(trabalhadores))

    futuro_capas: concurrent.futures.Future[dict[str, tuple[bytes, str]]] | None = None
    prazo_capas = 0.0
    capa_necessaria = False
    capa_abandonada = False
    if buscar_capas is not None and not dry_run and plano.faixas and not plano.capas:
        try:
            aceita_cancelar = "cancelar" in inspect.signature(buscar_capas).parameters
        except (TypeError, ValueError):
            aceita_cancelar = False
        futuro_capas = concurrent.futures.Future()
        prazo_capas = time.monotonic() + max(0.0, float(prazo_capa_s))

        def _buscar_capas_daemon() -> None:
            # Fio daemon, nunca executor: executor tem fios
            # não-daemon e o atexit do concurrent.futures os espera
            # na saída -- capa abandonada segurava o processo.
            assert futuro_capas is not None
            try:
                capas = buscar_capas(evento_cancelar) if aceita_cancelar else buscar_capas()
            except BaseException as exc:  # capa é extra
                if not futuro_capas.done():
                    futuro_capas.set_exception(exc)
            else:
                if not futuro_capas.done():
                    futuro_capas.set_result(capas or {})

        thread_isolada(_buscar_capas_daemon, nome="dzdl-capas", daemon=True).start()

    def _avisar_capa_abandonada() -> None:
        nonlocal capa_abandonada
        if not capa_abandonada:
            capa_abandonada = True
            if not plano.aviso_capa:
                plano.aviso_capa = "Capa: busca abandonada por demora"

    def capa_do_album(faixa: Faixa) -> tuple[bytes | None, str]:
        nonlocal capa_necessaria
        capa_necessaria = True
        if futuro_capas is not None:
            capas: dict[str, tuple[bytes, str]] = {}
            try:
                # Prazo absoluto da busca: faixa sequencial seguinte
                # não ganha outro teto inteiro de espera.
                while not futuro_capas.done():
                    if evento_cancelar.is_set():
                        return capa, plano.capa_origem
                    restante = prazo_capas - time.monotonic()
                    if restante <= 0:
                        _avisar_capa_abandonada()
                        return capa, plano.capa_origem
                    try:
                        capas = futuro_capas.result(timeout=min(0.5, restante))
                        break
                    except concurrent.futures.TimeoutError:
                        continue
                else:
                    capas = futuro_capas.result()
            except Exception:
                return capa, plano.capa_origem
            if capas:
                plano.capas = capas
            achada = capas.get(chave_capa(faixa))
            if achada:
                return achada
            if capas:
                return next(iter(capas.values()))
            return capa, plano.capa_origem
        return plano.capas.get(chave_capa(faixa), (capa, plano.capa_origem))

    def _etapa_da_faixa(indice: int, faixa: Faixa) -> Callable[[str], None] | None:
        if etapa is None:
            return None

        def _emitir(texto: str) -> None:
            etapa(indice, faixa, texto)

        return _emitir

    def _progresso_da_faixa(indice: int, faixa: Faixa) -> Callable[[ProgressoTransferencia], None]:
        def _emitir(prog: ProgressoTransferencia) -> None:
            # 429/stall/timeout que a retentativa recupera também
            # corta o adaptativo: sucesso final não esconde a
            # instabilidade (devin PR #64). Sinal estruturado da
            # tentativa (``falha``/``status_http``, incl.
            # ``sem_dados``); motivo é só reserva compatível.
            if _sinal_throttle(
                str(getattr(prog, "falha", "") or ""),
                getattr(prog, "status_http", None),
            ):
                reportar_throttle("limite do servidor ou rede instável")
            else:
                motivo = str(getattr(prog, "motivo", "") or "").lower()
                if any(m in motivo for m in ("429", "sem dados", "stall", "servidor pingando")):
                    reportar_throttle("limite do servidor ou rede instável")
            if progresso_download is not None:
                progresso_download(indice, faixa, prog)

        return _emitir

    # Largadas do delay: cada worker espera ao menos ``delay`` da
    # sua vez e as largadas do paralelo são espaçadas de ``delay``
    # (antes todos dormiam o mesmo tempo e disparavam em rajada).
    trava_largada = asyncio.Lock()
    proxima_largada = 0.0
    ultima_largada_real = 0.0
    # Fila de admissão do delay (ordem de chegada após a pausa
    # inicial): só a cabeça tenta a vaga/espaçamento, as demais
    # esperam sem vaga nenhuma.
    condicao_admissao = asyncio.Condition()
    fila_admissao: list[int] = []
    proximo_ticket_admissao = 0

    async def _admitir_rede() -> None:
        """Admissão de rede coordenada com o espaçamento do delay.

        A pausa adicional (vagas liberadas em sequência depois de a
        pausa inicial já ter vencido) nunca segura vaga de rede: a
        faixa devolve a vaga, dorme o espaçamento restante e só
        então readquire -- reconfirmando o limite vigente naquele
        momento. Corte do adaptativo durante a pausa vale p/ quem
        ainda não largou (devin PR #64); sem isto, a faixa em pausa
        largava acima do novo limite segurando a vaga antiga.
        """
        nonlocal ultima_largada_real, proximo_ticket_admissao
        assert _vaga_rede is not None
        delay = float(settings.delay or 0)
        if delay <= 0 or dry_run:
            await _vaga_rede.acquire()
            return
        async with condicao_admissao:
            ticket = proximo_ticket_admissao
            proximo_ticket_admissao += 1
            fila_admissao.append(ticket)
        try:
            async with condicao_admissao:
                await condicao_admissao.wait_for(lambda: bool(fila_admissao) and fila_admissao[0] == ticket)
            while True:
                await _vaga_rede.acquire()
                try:
                    async with trava_largada:
                        agora = time.monotonic()
                        espacamento_pronto = not ultima_largada_real or agora >= ultima_largada_real + delay
                        # Corte entre a concessão da vaga e a largada:
                        # quem ainda não largou não passa do limite
                        # novo (devin PR #72). Devolver e readquirir
                        # espera a capacidade vigente, sem polling.
                        capacidade_ok = _limiter is None or _limiter.in_use <= _limiter.limit
                        if espacamento_pronto and capacidade_ok:
                            ultima_largada_real = agora
                            return
                        espera = ultima_largada_real + delay - agora if not espacamento_pronto else 0.0
                except BaseException:
                    _vaga_rede.release()
                    raise
                # Pausa adicional sem vaga: devolve e dorme fora;
                # sem espera de espaçamento, o readquire bloqueia
                # até caber no limite vigente.
                _vaga_rede.release()
                if espera > 0:
                    await asyncio.sleep(espera)
        finally:
            async with condicao_admissao:
                if ticket in fila_admissao:
                    fila_admissao.remove(ticket)
                condicao_admissao.notify_all()

    async def _esperar_delay(indice: int, faixa: Faixa) -> None:
        nonlocal proxima_largada
        delay = float(settings.delay or 0)
        if delay <= 0 or dry_run:
            return
        async with trava_largada:
            agora = time.monotonic()
            largada = max(agora + delay, proxima_largada)
            proxima_largada = largada + delay
        espera = largada - time.monotonic()
        if espera <= 0:
            return
        if etapa is not None:
            try:
                etapa(indice, faixa, f"delay:{espera:.0f}")
            except Exception:
                pass
        item = f"{faixa.artista} — {faixa.titulo}".strip(" —") or faixa.id
        with vigiar(
            "pausa entre faixas",
            servico="Deezer",
            item=item,
            motivo="pausa",
            espera_conhecida=espera,
        ) as espera_demora:
            await vigia_padrao().dormir_async(espera, espera_demora)

    # Motor de letras único do lote (cache/token entre faixas) e
    # pré-busca da cascata junto do áudio, igual qobuz/tidal: as
    # tarefas largam com o plano (pool limitado) e só a entrega
    # espera o arquivo. Existente já completo não pré-busca à toa.
    motor_letra: Any = None
    sessao_letra: Any = None
    prefetch_caixas: dict[int, dict[str, Any]] = {}
    tarefas_prefetch: list[asyncio.Task[Any]] = []
    tarefas_letra: list[asyncio.Task[Any]] = []
    entrega_por_indice: dict[int, asyncio.Task[Any]] = {}
    if settings.lyrics and not dry_run and plano.faixas:
        try:
            from deezer_dl.letras import servico as _servico_letra

            # Sessão HTTP do motor (contexto TLS/certificados) fora
            # do laço; cancelado no meio, o motor que nascer tarde é
            # fechado pelo callback -- sessão nunca vaza aberta.
            tarefa_motor = asyncio.ensure_future(
                rodar("letras", _servico_letra.criar_motor, settings, cliente)
            )
            try:
                motor_letra, sessao_letra = await asyncio.shield(tarefa_motor)
            except asyncio.CancelledError:

                def _fechar_motor_tardio(tarefa: asyncio.Task[Any]) -> None:
                    if not tarefa.cancelled() and tarefa.exception() is None:
                        motor_tardio, sessao_tardia = tarefa.result()
                        _servico_letra.fechar_motor(motor_tardio, sessao_tardia)

                tarefa_motor.add_done_callback(_fechar_motor_tardio)
                raise
        except asyncio.CancelledError:
            raise
        except Exception:
            motor_letra, sessao_letra = None, None
    # Pré-busca e entrega com limites próprios: letra pronta nunca
    # espera atrás das pré-buscas das faixas seguintes (devin #31).
    semaforo_prefetch = asyncio.Semaphore(max(1, min(4, trabalhadores)))
    semaforo_entrega = asyncio.Semaphore(max(1, min(4, trabalhadores)))
    consultas_letra_vivas: list[threading.Event] = []
    # Janela: pré-busca só das próximas faixas do download, não do
    # lote inteiro enfileirado antes das entregas.
    janela_prefetch = max(2, trabalhadores * 2)
    cursor_prefetch = [0]  # próxima faixa ainda não liberada p/ pré-busca

    def _liberar_prefetch(ate_indice: int) -> None:
        # Cursor: tarefa só nasce quando entra na janela (lote de
        # 2.000 favoritos não acorda 2.000 tarefas por faixa).
        if motor_letra is None:
            return
        limite = min(len(plano.faixas), ate_indice + janela_prefetch + 1)
        while cursor_prefetch[0] < limite:
            indice = cursor_prefetch[0]
            cursor_prefetch[0] += 1
            tarefas_prefetch.append(asyncio.ensure_future(_prefetch(indice, plano.faixas[indice])))

    def _precisa_prefetch(indice: int, faixa: Faixa) -> bool:
        if motor_letra is None or evento_cancelar.is_set():
            return False
        if plano.forcar:
            return True
        destino = plano.destinos.get(indice, "")
        if destino and os.path.isfile(destino) and id_da_tag(destino) in ("", faixa.id):
            try:
                from deezer_dl.letras.servico import alvos_upgrade_bilingue, saidas_letra

                saidas = saidas_letra(settings, destino)
                if (
                    saidas
                    and all(saida["existe"] for saida in saidas)
                    and all(saida["sincronizada"] for saida in saidas)
                    # Monolíngue sincronizada ainda busca bilíngue:
                    # pré-busca junto do áudio, igual letra faltante.
                    and not alvos_upgrade_bilingue(settings, destino, saidas=saidas)
                ):
                    return False
            except Exception:
                pass
        return True

    async def _prefetch(indice: int, faixa: Faixa) -> None:
        caixa = prefetch_caixas[indice]
        try:
            async with semaforo_prefetch:
                # Conferir existente lê DEEZER_ID e saídas de letra
                # do disco (mutagen): fora do laço, senão cada
                # pré-busca congelava o tick da linha viva.
                precisa = not evento_cancelar.is_set() and not caixa["abandonar"].is_set()
                if precisa:
                    precisa = await rodar("scan", _precisa_prefetch, indice, faixa)
                if not precisa:
                    caixa["consulta"].set()
                    return
                consultas_letra_vivas[:] = [e for e in consultas_letra_vivas if not e.is_set()]
                if len(consultas_letra_vivas) >= LIMITE_CONSULTAS_LETRA_ORFAS:
                    # Órfãs no teto: não abre outra consulta (nem
                    # pelo fallback da entrega -- captura expirada
                    # encerra a letra desta faixa) e o áudio segue.
                    caixa["captura"] = {"tipo": "expirada", "gasto_s": 0.0}
                    caixa["consulta"].set()
                    return
                consultas_letra_vivas.append(caixa["consulta"])
                from deezer_dl.letras import servico as _servico_letra

                teto = _servico_letra.TEMPO_MAXIMO_LETRA_S
                caixa["captura"] = await _servico_letra.prebuscar_letra_async(
                    settings,
                    faixa,
                    engine=motor_letra,
                    etapa=_etapa_da_faixa(indice, faixa),
                    tempo_maximo=teto,
                    abandonar=caixa["abandonar"],
                    cliente=cliente,
                    terminou=caixa["consulta"],
                )
                caixa["pronta"].set()  # entrega não espera a vaga
                # A vaga fica ocupada só por uma folga curta depois
                # do teto: consulta pendurada além disso é órfã em
                # fio daemon (não grava nada) e NÃO segura o
                # semáforo -- antes, a pré-busca da faixa seguinte
                # nunca largava e a entrega dela esperava a captura
                # sem etapa/motivo no terminal (álbum "Heartbreaker"
                # travado na faixa 2 com o provedor pendurado na 1).
                prazo_consulta = time.monotonic() + FOLGA_CONSULTA_PREFETCH_S
                while not caixa["consulta"].is_set() and time.monotonic() < prazo_consulta:
                    if evento_cancelar.is_set():
                        break
                    await asyncio.sleep(0.05)
        except Exception:
            caixa["captura"] = None
        finally:
            caixa["pronta"].set()

    def _obter_prefetch(indice: int) -> Callable[[], dict[str, Any] | None] | None:
        caixa = prefetch_caixas.get(indice)
        if caixa is None:
            return None

        def _esperar() -> dict[str, Any] | None:
            # Espera só quem precisa entregar (existente completo
            # nunca chama): teto da pré-busca + folga, sem travar.
            caixa["pronta"].wait(timeout=60)
            captura = caixa.get("captura")
            return captura if isinstance(captura, dict) and captura else None

        # Atributo dinâmico lido via getattr na entrega assíncrona.
        cast(Any, _esperar).caixa = caixa

        return _esperar

    def _avisar_concluido(resultado: ResultadoItem) -> None:
        # Auditoria da faixa antes do fecho na tela: erro/falta de
        # letra/tags/capa vira parcial, nunca "Concluído" completo.
        if not dry_run:
            try:
                auditar_completude(settings, plano, [resultado], album=False)
            except Exception:
                pass
        # Fecha a faixa na superfície (árvore do terminal): uma vez
        # só, na ordem de conclusão real, e nunca derruba o lote.
        if concluido is not None and not evento_cancelar.is_set():
            try:
                concluido(resultado)
            except Exception:
                pass

    async def _entregar_letra(resultado: ResultadoItem) -> None:
        faixa = resultado.faixa
        indice = max(0, resultado.posicao_lote - 1)
        capa_faixa, origem_capa = plano.capas.get(chave_capa(faixa), (capa, plano.capa_origem))
        if capa_faixa and settings.embed_art and not resultado.capa_origem:
            resultado.capa_origem = origem_capa
        apple_faixa, apple_album = plano.apple_links.get(faixa.album_id, ("", ""))
        obter = _obter_prefetch(indice)
        captura = None
        if obter is not None:
            # Espera assíncrona: não ocupa thread do executor que
            # baixa o áudio só p/ aguardar a captura.
            caixa = getattr(obter, "caixa", None)
            limite = time.monotonic() + 60
            while caixa is not None and not caixa["pronta"].is_set():
                if time.monotonic() >= limite or evento_cancelar.is_set():
                    break
                await asyncio.sleep(0.05)
            # Leitura direta da caixa: o ``obter()`` espera com
            # ``Event.wait`` -- certo na thread do worker, bloqueio
            # desnecessário aqui no laço (pronta já foi conferida).
            if caixa is not None and caixa["pronta"].is_set():
                bruta = caixa.get("captura")
                captura = bruta if isinstance(bruta, dict) and bruta else None
        try:
            await _entregar_letra_inner(
                resultado, indice, capa_faixa, origem_capa, apple_faixa, apple_album, captura
            )
        finally:
            _avisar_concluido(resultado)

    async def _entregar_letra_inner(
        resultado: ResultadoItem,
        indice: int,
        capa_faixa: bytes | None,
        origem_capa: str,
        apple_faixa: str,
        apple_album: str,
        captura: dict[str, Any] | None,
    ) -> None:
        faixa = resultado.faixa
        async with semaforo_entrega:
            _entrega_letra = await rodar(
                "letras",
                _completar_letra_com_qualidade,
                settings,
                cliente,
                faixa,
                resultado,
                capa_faixa,
                origem_capa,
                apple_faixa,
                apple_album,
                _etapa_da_faixa(indice, faixa),
                engine=motor_letra,
                prefetch=captura,
                cancelar=evento_cancelar,
            )
            # Dublê/clone desencontrado pode devolver só a origem.
            resultado.letra_origem, resultado.incompletude = _normalizar_entrega_letra(_entrega_letra)

    async def worker(indice: int, faixa: Faixa) -> ResultadoItem:
        _marco_debug("faixa-worker-inicio", f"posicao={indice + 1}/{len(plano.faixas)}")
        _liberar_prefetch(indice)
        if dry_run:
            if inicio is not None:
                inicio(indice, faixa)
            resultado = ResultadoItem(
                faixa=faixa,
                caminho=plano.destinos[indice],
                pulada=True,
                qualidade_real=plano.qualidades.get(faixa.id, ""),
                tier=QUALITY_NAMES[settings.quality],
                codec="MP3",
            )
        else:
            try:
                # Pausa antes do "Baixando": anunciar e depois ficar
                # mudo na pausa é demora sem motivo na tela.
                await _esperar_delay(indice, faixa)
                _marco_debug("faixa-worker-apos-delay", f"posicao={indice + 1}")
                if pipeline and _vaga_rede is not None:
                    # Admissão coordenada: pausa adicional do delay
                    # sem vaga e limite reconfirmado na largada.
                    await _admitir_rede()
                    _handoff = current_handoff.get()
                    if _handoff is not None:
                        _handoff.segurar_rede()
                _marco_debug("faixa-worker-chamando-audio", f"posicao={indice + 1}")
                capa_faixa, origem_capa = plano.capas.get(chave_capa(faixa), (capa, plano.capa_origem))
                apple_faixa, apple_album = plano.apple_links.get(faixa.album_id, ("", ""))
                resultado = await baixar_faixa_async(
                    settings,
                    cliente,
                    faixa,
                    plano.pasta,
                    capa=capa_faixa,
                    destino_reservado=plano.destinos[indice],
                    capa_origem=origem_capa,
                    apple_faixa=apple_faixa,
                    apple_album=apple_album,
                    etapa=_etapa_da_faixa(indice, faixa),
                    letra_no_worker=not pipeline,
                    forcar=plano.forcar,
                    capa_pendente=((lambda: capa_do_album(faixa)) if futuro_capas is not None else None),
                    progresso_download=_progresso_da_faixa(indice, faixa),
                    cancelar=evento_cancelar,
                    motor_letra=motor_letra,
                    obter_prefetch_letra=_obter_prefetch(indice),
                    inicio=(lambda: inicio(indice, faixa)) if inicio is not None else None,
                )
            except TransferenciaCancelada as exc:
                resultado = ResultadoItem(faixa=faixa, erro=str(exc))
            except Exception as exc:
                # Rede de segurança do AIMD: falha definitiva que
                # não passou pelo sinal da transferência (resolução
                # do stream, cliente compatível) também corta. Se o
                # sinal já veio, o cooldown do limiter evita corte
                # dobrado.
                _reportar_throttle_download(exc)
                resultado = ResultadoItem(faixa=faixa, erro=str(exc))
        resultado.posicao_lote = indice + 1
        if not dry_run:
            from deezer_dl.nucleo.diario import chave as _chave_diario
            from deezer_dl.nucleo.diario import diario as _diario

            _chave_dl = _chave_diario(faixa.id)
            if resultado.erro:
                _diario().registrar_falha("download", "deezer", _chave_dl, tipo="erro", motivo=resultado.erro)
            elif not resultado.pulada:
                _diario().registrar_sucesso("download", "deezer", _chave_dl)
        if resultado.erro and indice in prefetch_caixas:
            # Áudio falhou: pré-busca descartada não segura a saída.
            prefetch_caixas[indice]["abandonar"].set()
        if (
            pipeline
            and settings.lyrics
            and resultado.caminho
            and not resultado.erro
            and not resultado.letra_tentada
        ):
            # Entrega da letra sobreposta aos downloads seguintes,
            # fora do worker de áudio: o lote nunca serializa
            # áudios -> letras (causa do travamento no iPad). Quem
            # fecha a faixa é a entrega (``concluido`` nela).
            _tarefa_letra = asyncio.ensure_future(_entregar_letra(resultado))
            tarefas_letra.append(_tarefa_letra)
            entrega_por_indice[indice] = _tarefa_letra
            if progresso is not None:
                progresso(resultado)
        else:
            if progresso is not None:
                progresso(resultado)
            _avisar_concluido(resultado)
        return resultado

    async def _rodar_pipeline() -> list[ResultadoItem]:
        """Dois estágios: rede libera ao fim do áudio, pós segue.

        Em andamento limitado a workers+post; ordem do lote
        preservada no retorno; exceção por faixa vira resultado
        com erro (worker já trata), cancelamento cancela tudo.
        """
        assert _vaga_rede is not None and _vaga_post is not None
        em_andamento = asyncio.Semaphore(trabalhadores + post_limit(trabalhadores))
        resultados_lote: list[ResultadoItem | None] = [None] * len(plano.faixas)

        async def _uma(indice: int, faixa: Faixa) -> None:
            async with em_andamento:
                handoff = PipelineHandoff(_vaga_rede, _vaga_post, _limiter)
                token = current_handoff.set(handoff)
                try:
                    resultados_lote[indice] = await worker(indice, faixa)
                    # Entrega da letra conta no em-andamento/pós:
                    # áudio rápido + letra lenta não escapa do
                    # limite (devin PR #64).
                    _entrega = entrega_por_indice.get(indice)
                    if _entrega is not None:
                        await _entrega
                finally:
                    handoff.release()
                    current_handoff.reset(token)

        tarefas = [asyncio.ensure_future(_uma(indice, faixa)) for indice, faixa in enumerate(plano.faixas)]
        try:
            await asyncio.gather(*tarefas)
        except BaseException:
            for tarefa in tarefas:
                tarefa.cancel()
            await asyncio.gather(*tarefas, return_exceptions=True)
            raise
        return [r for r in resultados_lote if r is not None]

    # Ctrl+C: liga o cancelamento cooperativo ANTES de propagar, p/
    # as threads de transferência abortarem entre blocos em vez de
    # esperarem o timeout de leitura com o lote congelado.
    manipulador_anterior: Any = None
    if not dry_run and threading.current_thread() is threading.main_thread():
        try:
            atual = signal.getsignal(signal.SIGINT)
            if atual is signal.default_int_handler:

                def _ctrl_c(_sinal: int, _quadro: Any) -> None:
                    evento_cancelar.set()
                    raise KeyboardInterrupt

                signal.signal(signal.SIGINT, _ctrl_c)
                manipulador_anterior = atual
        except (ValueError, OSError):
            manipulador_anterior = None

    # Vigia de demora tickando no laço principal: download/capa/
    # letra registram esperas em threads de worker e, sem tick, a
    # linha viva nunca redesenha -- terminal mudo no stall e após
    # "Buscando letra" no paralelo (foto 2026-12-26). Uma tarefa
    # só, 2x/s, sem thread nova, viva até o fim do plano (letra do
    # pipeline inclusive: antes era cancelada antes desse estágio
    # e a busca lenta ficava muda). O mesmo tick redesenha a
    # barra sequencial (stall sem byte novo não congela).
    async def _tick_demora() -> None:
        while True:
            # Viva da etapa primeiro: vigia de demora lento/
            # bloqueado nunca segura spinner/tempo da capa Apple
            # atrás dele (vídeo 2026-12-27, ``2s de 15s`` parado).
            if tick_progresso is not None:
                try:
                    tick_progresso()
                except Exception:
                    pass
            try:
                vigia_padrao().tick()
            except Exception:
                pass
            await asyncio.sleep(0.5)

    tarefa_demora = asyncio.ensure_future(_tick_demora()) if not dry_run else None
    try:
        if motor_letra is not None:
            for indice_prefetch in range(len(plano.faixas)):
                prefetch_caixas[indice_prefetch] = {
                    "pronta": threading.Event(),
                    "captura": None,
                    "abandonar": threading.Event(),
                    "consulta": threading.Event(),
                }
            _liberar_prefetch(0)

        # Existente completo/incompleto sem áudio novo não espera a
        # capa aqui (quem completa espera na tags, como antes); só
        # lote com download de verdade põe a capa na frente dele.
        def _precisa_audio(indice: int) -> bool:
            if evento_cancelar.is_set():
                return False  # Ctrl+C: varredura sai entre faixas
            destino = plano.destinos.get(indice, "")
            if not os.path.isfile(destino):
                return True
            # Existente truncado/corrompido é reparado com áudio
            # novo: também espera a capa primeiro (devin PR #44).
            try:
                from deezer_dl.downloads.existente import auditar_audio

                return bool(auditar_audio(settings, plano.faixas[indice], destino).rebaixar)
            except Exception:
                return False

        # Auditoria só quando há capa pendente p/ esperar (nunca em
        # dry-run/sem busca) e fora do laço de eventos: ffprobe/
        # decodificação em série não trava o tick (devin PR #44).
        _vai_baixar_audio = False
        if futuro_capas is not None and not futuro_capas.done() and not dry_run:
            try:
                _vai_baixar_audio = bool(getattr(plano, "forcar", False)) or await rodar(
                    "scan", lambda: any(_precisa_audio(i) for i in range(len(plano.faixas)))
                )
            except asyncio.CancelledError:
                evento_cancelar.set()
                raise
        _esperar_capa_preparo = _vai_baixar_audio or (
            settings.save_cover_file and plano.tipo_destino == "album"
        )
        if futuro_capas is not None and not futuro_capas.done() and _esperar_capa_preparo:
            # Capa primeiro, informação primeiro: etapa Capa do
            # primeiro item (Atalho/linha viva, sem poluir) e espera
            # nomeada com prazo -- falha/demora da capa não trava o
            # lote: vencido o prazo o áudio larga e a busca segue.
            if etapa is not None and plano.faixas:
                with contextlib.suppress(Exception):
                    etapa(0, plano.faixas[0], "capa")
            espera_inicial = min(PRAZO_CAPA_ANTES_AUDIO_S, max(0.0, float(prazo_capa_s)))
            from deezer_dl.nucleo.debug_etapas import marco as _marco_debug

            _marco_debug("capa-espera-antes-audio", f"prazo={espera_inicial:.0f}s")
            try:
                capas_prontas = await asyncio.wait_for(
                    asyncio.shield(asyncio.wrap_future(futuro_capas)),
                    timeout=espera_inicial,
                )
                if capas_prontas and not plano.capas:
                    plano.capas = capas_prontas
            except asyncio.TimeoutError:
                # Não é abandono: a busca segue até o teto de
                # espera e entrega nas tags. O fecho avisa uma vez
                # (demorou mais de 30 s / chegou tardia, com a
                # fonte real) -- presetar ``aviso_capa`` aqui
                # escondia o motivo do fallback.
                plano.capa_demorou_antes_audio = True
            except asyncio.CancelledError:
                evento_cancelar.set()
                raise
            except Exception:
                pass  # capa é extra: falha vira aviso único de quem busca
        # Preparação visível (capa salva, booklet) antes da primeira
        # largada, na ordem do qobuz.
        if antes_do_audio is not None and not dry_run and not evento_cancelar.is_set():
            try:
                # Preparação grava cover.jpg/booklet (disco): fora
                # do laço, aguardada na mesma ordem de antes.
                await rodar("disco", antes_do_audio)
            except asyncio.CancelledError:
                evento_cancelar.set()
                raise
            except Exception:
                pass  # preparação é extra: nunca derruba o download
        try:
            _marco_debug(
                "pool-downloads-inicio",
                f"faixas={len(plano.faixas)} workers={trabalhadores} pipeline={pipeline}",
            )
            if pipeline and _vaga_rede is not None and _vaga_post is not None:
                resultados: list[Any] = await _rodar_pipeline()
            else:
                resultados = await run_pool(plano.faixas, worker, workers=trabalhadores)
        except asyncio.CancelledError:
            evento_cancelar.set()
            for tarefa in tarefas_prefetch + tarefas_letra:
                tarefa.cancel()
            raise
        finally:
            if futuro_capas is not None and not futuro_capas.done():
                # Só espera o resto do prazo se alguém precisou da
                # capa ou se o cover.jpg ainda falta; existente com
                # capa manual/Apple não espera busca à toa. No
                # cancelamento, sair é o pedido: não espera.
                cover_falta = bool(
                    settings.save_cover_file and not os.path.isfile(os.path.join(plano.pasta, "cover.jpg"))
                )
                if not evento_cancelar.is_set() and (capa_necessaria or cover_falta):
                    restante = prazo_capas - time.monotonic()
                    if restante > 0:
                        try:
                            capas = await asyncio.wait_for(
                                asyncio.wrap_future(futuro_capas), timeout=restante
                            )
                            if capas and not plano.capas:
                                plano.capas = capas
                        except Exception:
                            _avisar_capa_abandonada()
                    else:
                        _avisar_capa_abandonada()
            elif futuro_capas is not None and futuro_capas.done() and not futuro_capas.cancelled():
                try:
                    capas_prontas = futuro_capas.result()
                except Exception:
                    capas_prontas = {}
                if capas_prontas and not plano.capas:
                    plano.capas = capas_prontas
        saida: list[ResultadoItem] = []
        for item in resultados:
            if isinstance(item, Exception):
                raise DownloadError(str(item)) from item
            saida.append(item)

        if tarefas_letra:
            # Entregas já rodaram sobrepostas; aqui só espera as
            # restantes (falha de letra nunca muda o download).
            try:
                await asyncio.gather(*tarefas_letra, return_exceptions=True)
            except asyncio.CancelledError:
                evento_cancelar.set()  # nativa/cascata não gravam após Ctrl+C
                for tarefa in tarefas_letra:
                    tarefa.cancel()
                raise
        if not dry_run:
            # Sondar cada arquivo e renomear/mover a pasta é disco
            # em série: fora do laço (cancelar aqui não interrompe
            # a movimentação no meio -- ela termina na thread).
            await rodar("disco", _pasta_qualidade_real, settings, plano, saida)
            # Auditoria completa + marcador honesto aqui também
            # (quem chama baixar_plano direto não depende da
            # sentinela): falta/falha marca [INCOMPLETE], marcador
            # só sai com tudo provado. Retry fecha pela sentinela
            # em gravar_capa_e_sentinela (pendência anterior conta).
            if plano.tipo_destino in ("album", "playlist") and _colecao_inteira(plano):
                await rodar("disco", lambda: auditar_completude(settings, plano, saida, album=False))
                completo = (
                    _resultados_completos(saida)
                    and not plano.incompletudes
                    and len(saida) == len(plano.faixas)
                    and len(plano.colecao_completa) <= len(plano.faixas)
                )
                # Desmarcar só no fecho final (gravar_capa_e_sentinela),
                # com cover/booklet auditados; aqui só marca.
                if not completo and saida and _pode_marcar(plano) and not (settings.preview or plano.preview):
                    await rodar("disco", _renomear_com_marcador, plano, saida, settings)
        return saida
    finally:
        if manipulador_anterior is not None:
            try:
                signal.signal(signal.SIGINT, manipulador_anterior)
            except (ValueError, OSError):
                pass
        if tarefa_demora is not None:
            tarefa_demora.cancel()
            tarefa_atual = asyncio.current_task()
            # ``cancelling()`` é 3.11+; no 3.10 o Ctrl+C chega
            # como KeyboardInterrupt pelo manipulador, não aqui.
            contar_cancelamentos = getattr(tarefa_atual, "cancelling", None)
            cancelamentos_antes = contar_cancelamentos() if contar_cancelamentos else 0
            try:
                await tarefa_demora
            except asyncio.CancelledError:
                # Só o cancelamento do próprio tick é esperado;
                # Ctrl+C novo nesta espera propaga (devin PR #53:
                # suprimir devolvia o lote como se nada fosse e o
                # CLI rodava relatórios/hooks pós-download).
                if contar_cancelamentos and contar_cancelamentos() > cancelamentos_antes:
                    raise
        if motor_letra is not None:
            # Pré-buscas órfãs (faixa que falhou/existente completo)
            # não seguram a saída: cancela a espera e fecha o motor
            # do lote (fios daemon não gravam nada).
            for caixa in prefetch_caixas.values():
                caixa["abandonar"].set()
            # Não cancela: quem está na fila vê o abandono e sai;
            # quem segura vaga de consulta em curso solta ao fim
            # dela. Ninguém aguarda essas tarefas na saída.
            try:
                from deezer_dl.letras.servico import fechar_motor

                # Fechar a sessão pode esperar o pool de conexões:
                # fora do laço e blindado -- a thread termina o
                # fechamento mesmo se o laço sair, mas o
                # cancelamento propaga: suprimir aqui engolia o
                # Ctrl+C do fecho e o CLI seguia p/ relatórios e
                # hooks como se o lote tivesse terminado bem
                # (devin PR #53).
                await asyncio.shield(rodar("letras", fechar_motor, motor_letra, sessao_letra))
            except Exception:
                pass
