"""Auditoria do arquivo já existente: integridade, capa e letra.

Existente não é sinônimo de completo (relato do Eduardo): capa do
Deezer quando a prioridade é Apple HQ, letra de provedor sem
sincronia, gênero/data faltando, prévia de 30s ou arquivo truncado/
corrompido fingindo faixa completa -- tudo isso era pulado como
pronto. Este módulo só **audita** (quem completa é o downloader):

- áudio: tamanho, codec/extensão, bits/taxa/bitrate e duração
  sondados (mutagen + ffprobe quando disponível) contra o catálogo
  (duração e ``filesize_*`` do gateway quando há; não há manifest/
  hash gravado pelo programa, então tamanho esperado é o do
  catálogo, nunca inventado). Decode inteiro com ffmpeg ``-xerror``
  quando ``verify_after_download`` está ligado ou a sonda levanta
  suspeita; sem ffmpeg, degrada honesto dizendo o método -- ausência
  de ferramenta nunca vira "corrompido", e ferramenta presente sem
  decode também não é vendido como decode conferido.
- capa: origem registrada no COMMENT, bytes embutidos (hash contra
  a capa buscada) e dimensões reais do JPEG/PNG.
- letra: saídas da matriz formato x local com sincronia provada no
  conteúdo e origem registrada (provedor sem sincronia é alvo de
  upgrade; letra sem origem pode ser edição manual e fica).
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

from ultra_core.demora import vigiar
from ultra_core.qualidade import sondar_qualidade

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.capa import ordem_fontes
from deezer_dl.downloads.verificacao import decodificar_audio, sondar_ffprobe
from deezer_dl.tags import escrita as tags_escrita


@dataclass
class IntegridadeAudio:
    """Veredito do áudio existente.

    ``estado``: ``integro`` (sonda/duração/tamanho conferem),
    ``incerto`` (sem prova bastante; não rebaixa sozinho),
    ``truncado``/``previa``/``corrompido`` (prova de que não é a
    faixa completa; ``rebaixar=True``).
    """

    estado: str = "integro"
    motivo: str = ""
    metodo: str = ""
    duracao: float | None = None
    esperada: float | None = None
    tamanho: int = 0
    codec: str = ""
    qualidade: str = ""

    @property
    def rebaixar(self) -> bool:
        return self.estado in ("truncado", "previa", "corrompido")


@dataclass
class AuditoriaCapa:
    estado: str = "ausente"  # apple | deezer | desconhecida | ausente
    origem: str = ""
    dimensoes: str = ""
    presente: bool = False


@dataclass
class AuditoriaLetra:
    estado: str = "ausente"  # sincronizada | sem_sincronia | ausente | desligada
    origem: str = ""
    provedor_sem_sync: bool = False
    saidas: list[dict[str, Any]] = field(default_factory=list)


def _duracao_texto(segundos: float | None) -> str:
    if not segundos:
        return "?"
    total = int(round(segundos))
    return f"{total // 60}:{total % 60:02d}"


def _tamanho_esperado(faixa: Faixa, codec: str, bitrate_kbps: float | None) -> int:
    if codec == "FLAC":
        return int(faixa.filesize_flac or 0)
    if codec == "MP3":
        if bitrate_kbps and bitrate_kbps >= 256:
            return int(faixa.filesize_mp3_320 or 0)
        return int(faixa.filesize_mp3_128 or 0)
    return 0


_CACHE_AUDITORIA: dict[tuple, IntegridadeAudio] = {}


def auditar_audio(settings: Settings, faixa: Faixa, caminho: str) -> IntegridadeAudio:
    """Auditoria com cache por arquivo intacto (mtime+tamanho).

    ``_precisa_audio`` e o worker auditavam o mesmo existente duas
    vezes (ffprobe/decode dobrados no iPhone). Arquivo alterado
    muda a chave e é reauditado.
    """
    try:
        st = os.stat(caminho)
        chave = (
            caminho,
            st.st_mtime_ns,
            st.st_size,
            faixa.id,
            faixa.duracao_segundos,
            settings.preview,
            settings.verify_after_download,
        )
    except OSError:
        chave = None
    if chave is not None and chave in _CACHE_AUDITORIA:
        return _CACHE_AUDITORIA[chave]
    resultado = _auditar_audio_sem_cache(settings, faixa, caminho)
    if chave is not None:
        if len(_CACHE_AUDITORIA) > 512:
            _CACHE_AUDITORIA.clear()
        _CACHE_AUDITORIA[chave] = resultado
    return resultado


def _auditar_audio_sem_cache(settings: Settings, faixa: Faixa, caminho: str) -> IntegridadeAudio:
    """Integridade do arquivo existente contra o catálogo.

    Prévia pedida (``settings.preview``) aceita prévia completa;
    pedido completo nunca aceita prévia/truncado/corrompido como
    pronto. Duração muito maior que a do catálogo é ``incerto``
    (pode ser outra versão), não motivo p/ apagar sozinho.
    """
    auditoria = IntegridadeAudio(esperada=faixa.duracao_segundos or None)
    try:
        auditoria.tamanho = os.path.getsize(caminho)
    except OSError as exc:
        auditoria.estado = "corrompido"
        auditoria.motivo = f"arquivo ilegível ({type(exc).__name__})"
        return auditoria
    if auditoria.tamanho == 0:
        auditoria.estado = "corrompido"
        auditoria.motivo = "arquivo vazio (0 bytes)"
        return auditoria
    extensao = os.path.splitext(caminho)[1].upper().lstrip(".")
    auditoria.codec = extensao
    qualidade_tag = tags_escrita.qualidade_do_comentario(tags_escrita.ler_comentario(caminho))
    if not settings.preview and "prévia" in qualidade_tag.lower():
        auditoria.estado = "previa"
        auditoria.motivo = "prévia de 30s no lugar da faixa completa"
        auditoria.metodo = "COMMENT"
        return auditoria
    # Sonda mutagen: codec/bits/taxa/bitrate/duração do arquivo real.
    duracao: float | None = None
    bitrate_kbps: float | None = None
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(caminho, easy=False)
    except Exception:
        audio = None
    if audio is None or getattr(audio, "info", None) is None:
        auditoria.estado = "corrompido"
        auditoria.motivo = "arquivo não reconhecido como áudio"
        auditoria.metodo = "sonda"
        return auditoria
    info = audio.info
    duracao = float(info.length) if getattr(info, "length", None) else None
    if getattr(info, "bitrate", None):
        bitrate_kbps = float(info.bitrate) / 1000.0
    sonda = sondar_qualidade(caminho)
    if sonda is not None and sonda.conhecida:
        auditoria.qualidade = sonda.rotulo_curto
        if sonda.formato:
            auditoria.codec = sonda.formato
    # ffprobe só quando prova algo que a sonda não provou:
    # verificação ligada ou duração ausente. Rodar sempre custava
    # um subprocesso por existente no a-Shell (sonda fase 2).
    metodo = "sonda+duração"
    ffprobe, motivo_ffprobe = (None, "")
    if settings.verify_after_download or not duracao:
        ffprobe, motivo_ffprobe = sondar_ffprobe(caminho, ffmpeg_location=settings.ffmpeg_location)
    if ffprobe:
        metodo = "ffprobe+duração"
        if ffprobe.get("duracao"):
            duracao = float(ffprobe["duracao"])
        if ffprobe.get("codec"):
            auditoria.codec = str(ffprobe["codec"])
        if ffprobe.get("bitrate"):
            bitrate_kbps = float(ffprobe["bitrate"]) / 1000.0
    auditoria.duracao = duracao
    auditoria.metodo = metodo
    codec = auditoria.codec.upper()
    esperado_codec = {"FLAC": "FLAC", "MP3": "MP3", "OPUS": "OPUS", "M4A": "", "MP4": ""}.get(extensao, "")
    if esperado_codec and codec and codec != esperado_codec:
        auditoria.estado = "corrompido"
        auditoria.motivo = f"codec {codec} em arquivo .{extensao.lower()}"
        return auditoria
    esperada = auditoria.esperada
    if settings.preview and esperada:
        # Prévia oficial é 30s: comparar com a duração cheia
        # acusaria toda prévia íntegra de truncada.
        esperada = min(30.0, esperada)
    suspeita = ""
    if duracao and esperada:
        if not settings.preview and duracao <= 35 and esperada >= 60:
            auditoria.estado = "previa"
            auditoria.motivo = (
                f"duração {_duracao_texto(duracao)} de {_duracao_texto(esperada)} "
                "(prévia/truncado, sem marca no COMMENT)"
            )
            return auditoria
        if duracao < esperada - max(10.0, 0.15 * esperada):
            auditoria.estado = "truncado"
            auditoria.motivo = f"duração {_duracao_texto(duracao)} de {_duracao_texto(esperada)}"
            return auditoria
        if duracao > esperada + max(30.0, 0.5 * esperada):
            suspeita = (
                f"duração {_duracao_texto(duracao)} maior que a do catálogo "
                f"({_duracao_texto(esperada)}); pode ser outra versão"
            )
    # Prévia íntegra não tem o tamanho da faixa completa.
    tamanho_esperado = 0 if settings.preview else _tamanho_esperado(faixa, codec, bitrate_kbps)
    if tamanho_esperado and auditoria.tamanho < 0.85 * tamanho_esperado:
        auditoria.estado = "truncado"
        auditoria.motivo = (
            f"tamanho {auditoria.tamanho / 1e6:.1f} MB de "
            f"{tamanho_esperado / 1e6:.1f} MB do catálogo".replace(".", ",")
        )
        return auditoria
    if not duracao:
        suspeita = suspeita or "sonda sem duração p/ conferir com o catálogo"
    if settings.preview and duracao and duracao < 20 and auditoria.esperada and auditoria.esperada >= 60:
        auditoria.estado = "truncado"
        auditoria.motivo = f"prévia truncada ({_duracao_texto(duracao)})"
        return auditoria
    # Decode inteiro: config de verificação ligada ou suspeita.
    if settings.verify_after_download or suspeita:
        with vigiar(
            "verificando integridade do existente",
            servico="ffmpeg",
            item=f"{faixa.artista} — {faixa.titulo}".strip(" —"),
        ):
            decodificou, motivo_decode = decodificar_audio(caminho, ffmpeg_location=settings.ffmpeg_location)
        if decodificou is False:
            auditoria.estado = "corrompido"
            auditoria.motivo = motivo_decode
            auditoria.metodo = "ffmpeg -xerror"
            return auditoria
        if decodificou is True:
            auditoria.metodo = "ffmpeg -xerror+duração"
            if suspeita and "outra versão" in suspeita:
                auditoria.estado = "incerto"
                auditoria.motivo = suspeita
            return auditoria
        # Sem ffmpeg/timeout: degrada honesto, sem inventar corrupção.
        auditoria.metodo = f"{metodo} (sem decode: {motivo_decode})"
        if suspeita:
            auditoria.estado = "incerto"
            auditoria.motivo = suspeita
        return auditoria
    if ffprobe is None and motivo_ffprobe:
        auditoria.metodo = f"{metodo} (ffprobe indisponível)"
    # Suspeita aqui é vazia: com suspeita, o bloco de decode acima
    # já retornou (incerto/corrompido/degradado).
    return auditoria


def dimensoes_imagem(dados: bytes) -> str:
    """``3000×3000`` de JPEG/PNG pelos cabeçalhos, sem Pillow."""
    if dados.startswith(b"\x89PNG\r\n\x1a\n") and len(dados) >= 24:
        largura, altura = struct.unpack(">II", dados[16:24])
        return f"{largura}×{altura}" if largura and altura else ""
    if dados.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 9 < len(dados):
            if dados[pos] != 0xFF:
                break
            marcador = dados[pos + 1]
            if marcador in (0xC0, 0xC1, 0xC2):
                altura, largura = struct.unpack(">HH", dados[pos + 5 : pos + 9])
                return f"{largura}×{altura}" if largura and altura else ""
            tamanho = struct.unpack(">H", dados[pos + 2 : pos + 4])[0]
            if tamanho < 2:
                break
            pos += 2 + tamanho
    return ""


def capa_embutida_bytes(caminho: str) -> bytes:
    """Bytes da capa embutida (FLAC/MP3/Opus/M4A), ``b""`` se ausente."""
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            fotos = FLAC(caminho).pictures
            return bytes(fotos[0].data) if fotos else b""
        if minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio_mp3 = MP3(caminho)
            # O mutagen infere tags=None; em runtime é ID3/MP4Tags ou None.
            tags_mp3: ID3 | None = audio_mp3.tags
            quadros: list[Any] = tags_mp3.getall("APIC") if tags_mp3 else []
            return bytes(quadros[0].data) if quadros else b""
        if minusculo.endswith((".opus", ".ogg")):
            import base64

            from deezer_dl.biblioteca.local import _audio_vorbis

            valores = _audio_vorbis(caminho).get("METADATA_BLOCK_PICTURE") or []
            if not valores:
                return b""
            bloco = base64.b64decode(valores[0])
            # Bloco Picture do FLAC: tipo/mime/descrição/dimensões.
            pos = 4
            for _ in range(2):
                tamanho = struct.unpack(">I", bloco[pos : pos + 4])[0]
                pos += 4 + tamanho
            pos += 16
            tamanho = struct.unpack(">I", bloco[pos : pos + 4])[0]
            return bloco[pos + 4 : pos + 4 + tamanho]
        if minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio_mp4 = MP4(caminho)
            tags_brutas: MP4Tags | None = audio_mp4.tags
            tags_mp4: dict[str, Any] = dict(tags_brutas or {})
            capas = tags_mp4.get("covr") or []
            return bytes(capas[0]) if capas else b""
    except Exception:
        return b""
    return b""


def auditar_capa(
    settings: Settings,
    caminho: str,
    *,
    capa_buscada: bytes | None = None,
    origem_buscada: str = "",
) -> AuditoriaCapa:
    """Origem provada da capa embutida.

    COMMENT manda (origem registrada quando embutiu); sem registro,
    hash igual ao da capa buscada prova a fonte; diferente é
    desconhecida/personalizada e nunca é trocada sem ``--force``.
    """
    dados = capa_embutida_bytes(caminho)
    auditoria = AuditoriaCapa(presente=bool(dados), dimensoes=dimensoes_imagem(dados))
    if not dados:
        return auditoria
    origem = tags_escrita.origem_do_comentario(caminho, "capa")
    auditoria.origem = origem
    baixo = origem.lower()
    if baixo.startswith("apple"):
        auditoria.estado = "apple"
    elif baixo.startswith("deezer"):
        auditoria.estado = "deezer"
    elif capa_buscada and hashlib.sha256(dados).digest() == hashlib.sha256(capa_buscada).digest():
        auditoria.origem = origem_buscada
        auditoria.estado = "apple" if origem_buscada.lower().startswith("apple") else "deezer"
    else:
        auditoria.estado = "desconhecida"
    return auditoria


def capa_precisa_completar(settings: Settings, auditoria: AuditoriaCapa) -> bool:
    """Capa existente não atende à prioridade configurada atual?"""
    if not settings.embed_art:
        return False
    fontes = ordem_fontes(settings)
    if not auditoria.presente:
        return True
    if fontes and fontes[0] == "apple" and auditoria.estado != "apple":
        return True
    return False


def auditar_letra(settings: Settings, caminho: str) -> AuditoriaLetra:
    """Estado da letra nas saídas pedidas pela config atual."""
    if not settings.lyrics:
        return AuditoriaLetra(estado="desligada")
    from deezer_dl.letras.servico import (
        origem_letra_registrada,
        provedor_sem_sync_saida,
        saidas_letra,
    )

    saidas = saidas_letra(settings, caminho)
    origem = origem_letra_registrada(caminho)
    auditoria = AuditoriaLetra(
        origem=origem,
        provedor_sem_sync=any(
            s["existe"]
            and not s["sincronizada"]
            and provedor_sem_sync_saida(origem, s["formato"], s["local"])
            for s in saidas
        ),
        saidas=saidas,
    )
    if all(s["existe"] and s["sincronizada"] for s in saidas):
        auditoria.estado = "sincronizada"
    elif any(not s["existe"] for s in saidas) and any(s["existe"] for s in saidas):
        auditoria.estado = "parcial"
    elif any(s["existe"] for s in saidas):
        auditoria.estado = "sem_sincronia"
    else:
        auditoria.estado = "ausente"
    return auditoria
