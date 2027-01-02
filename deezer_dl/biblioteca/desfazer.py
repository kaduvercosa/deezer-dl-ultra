"""Undo retroativo de ``tags``/``lyrics`` por snapshot bruto.

Antes da gravação, snapshot dos quadros/átomos/comentários brutos
(não da visão "easy": UFID, COMM com nota, USLT com idioma, TXXX com
caixa original e freeform binário voltam como estavam), das capas e
dos sidecars ``.lrc``/``.ttml`` em bytes (cp1252/CRLF/BOM intactos).
O snapshot também vai p/ um arquivo pendente write-ahead: queda dura
(SIGTERM/app morto no iOS) não perde o undo do que já gravou -- a
próxima execução recupera o pendente p/ o diário. ``--undo``
restaura o último lote da raiz sem sobrescrever edição posterior
(resumo do estado pós-gravação, ignorando playcount POPM); lote
parcial mantém só os pendentes p/ retry. Dry-run nunca grava.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import tempfile
import time
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4Tags

from deezer_dl.biblioteca.local import (
    _chave_caminho,
    _tags,
    anexar_journal,
    gravar_json_atomico,
    ler_journal,
    letra_embutida,
    reescrever_journal,
)
from deezer_dl.nucleo.explicito import atualizar_m3u_colecao, variantes_nome

_SIDECARS = (".lrc", ".ttml")
_MAX_LOTES_POR_RAIZ = 20


def _hash_arquivo(caminho: str) -> str:
    h = hashlib.sha256()
    try:
        with open(caminho, "rb") as fh:
            for bloco in iter(lambda: fh.read(1 << 20), b""):
                h.update(bloco)
    except OSError:
        return ""
    return h.hexdigest()


def _capas(caminho: str) -> list[dict[str, Any]]:
    """Todas as capas embutidas, com metadados (legado/compatibilidade)."""
    minusculo = caminho.lower()
    capas: list[dict[str, Any]] = []
    try:
        if minusculo.endswith(".flac"):
            from mutagen.flac import FLAC

            for foto in FLAC(caminho).pictures:
                capas.append(
                    {
                        "dados_b64": base64.b64encode(foto.data).decode("ascii"),
                        "mime": foto.mime or "image/jpeg",
                        "tipo": int(foto.type) if foto.type is not None else 3,
                        "desc": foto.desc or "",
                        "largura": int(foto.width or 0),
                        "altura": int(foto.height or 0),
                        "profundidade": int(foto.depth or 0),
                        "cores": int(foto.colors or 0),
                    }
                )
        elif minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio = MP3(caminho)
            # O mutagen infere tags=None; em runtime é ID3/MP4Tags ou None.
            tags_mp3: ID3 | None = audio.tags
            quadros: list[Any] = tags_mp3.getall("APIC") if tags_mp3 else []
            for quadro in quadros:
                capas.append(
                    {
                        "dados_b64": base64.b64encode(quadro.data).decode("ascii"),
                        "mime": quadro.mime or "image/jpeg",
                        "tipo": int(quadro.type) if quadro.type is not None else 3,
                        "desc": quadro.desc or "",
                    }
                )
        elif minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4

            audio_mp4_capa = MP4(caminho)
            tags_capa: MP4Tags | None = audio_mp4_capa.tags
            lista = tags_capa.get("covr") if tags_capa else None
            capas_mp4: list[Any] = list(lista or [])
            for capa_mp4 in capas_mp4:
                capas.append(
                    {
                        "dados_b64": base64.b64encode(bytes(capa_mp4)).decode("ascii"),
                        "mime": "image/png"
                        if int(getattr(capa_mp4, "imageformat", 13)) == 14
                        else "image/jpeg",
                        "tipo": 3,
                        "desc": "",
                    }
                )
    except Exception:
        return capas
    return capas


def _comentarios(caminho: str) -> list[dict[str, Any]]:
    """Quadros COMM do MP3 com descrição/idioma e todos os textos."""
    if not caminho.lower().endswith(".mp3"):
        return []
    try:
        from mutagen.mp3 import MP3

        audio = MP3(caminho)
        tags_mp3: ID3 | None = audio.tags
        quadros: list[Any] = tags_mp3.getall("COMM") if tags_mp3 else []
        return [
            {
                "desc": q.desc or "",
                "lang": q.lang or "por",
                "texto": str(q.text[0]) if q.text else "",
                "textos": [str(v) for v in q.text],
            }
            for q in quadros
        ]
    except Exception:
        return []


# -- snapshot bruto ---------------------------------------------------


def _serializar_valor(valor: Any) -> Any:
    if isinstance(valor, bytes):
        return {"__bytes_b64": base64.b64encode(valor).decode("ascii")}
    if isinstance(valor, tuple):
        return {"__tupla": [_serializar_valor(v) for v in valor]}
    if isinstance(valor, list):
        return [_serializar_valor(v) for v in valor]
    if isinstance(valor, (str, int, float, bool)) or valor is None:
        return valor
    # Enum (Encoding/PictureType) e afins viram o valor inteiro.
    bruto = getattr(valor, "value", None)
    if isinstance(bruto, int):
        return bruto
    return str(valor)


def _desserializar_valor(valor: Any) -> Any:
    if isinstance(valor, dict) and "__bytes_b64" in valor:
        return base64.b64decode(str(valor["__bytes_b64"]))
    if isinstance(valor, dict) and "__tupla" in valor:
        return tuple(_desserializar_valor(v) for v in valor["__tupla"])
    if isinstance(valor, list):
        return [_desserializar_valor(v) for v in valor]
    return valor


def _snapshot_bruto(caminho: str) -> dict[str, Any]:
    """Estado bruto dos metadados, fiel quadro a quadro/átomo a átomo."""
    minusculo = caminho.lower()
    try:
        if minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio = MP3(caminho)
            quadros: list[dict[str, Any]] = []
            tags_mp3: ID3 | None = audio.tags
            if tags_mp3:
                for quadro in tags_mp3.values():
                    attrs = {
                        str(k): _serializar_valor(v)
                        for k, v in vars(quadro).items()
                        if not str(k).startswith("_")
                    }
                    quadros.append({"id": str(quadro.FrameID), "attrs": attrs})
            return {"formato": "mp3", "quadros": quadros}
        if minusculo.endswith((".flac", ".opus", ".ogg")):
            from deezer_dl.biblioteca.local import _audio_vorbis

            audio_v = _audio_vorbis(caminho)
            comentarios = {str(k): [str(v) for v in valores] for k, valores in audio_v.items()}
            bruto: dict[str, Any] = {"formato": "vorbis", "comentarios": comentarios}
            if minusculo.endswith(".flac"):
                bruto["capas"] = _capas(caminho)
            return bruto
        if minusculo.endswith((".m4a", ".mp4")):
            from mutagen.mp4 import MP4, MP4Cover

            audio_mp4 = MP4(caminho)
            atomos: dict[str, Any] = {}
            tags_mp4: MP4Tags | None = audio_mp4.tags
            if tags_mp4:
                for chave, valores in tags_mp4.items():
                    lista = valores if isinstance(valores, list) else [valores]
                    atomos[str(chave)] = [
                        {
                            "__capa_b64": base64.b64encode(bytes(v)).decode("ascii"),
                            "formato": int(getattr(v, "imageformat", 13)),
                        }
                        if isinstance(v, MP4Cover)
                        else _serializar_valor(v)
                        for v in lista
                    ]
            return {"formato": "mp4", "atomos": atomos}
    except Exception:
        return {}
    return {}


def _restaurar_bruto(caminho: str, bruto: dict[str, Any]) -> None:
    formato = bruto.get("formato")
    if formato == "mp3":
        from mutagen.id3 import Frames
        from mutagen.mp3 import MP3

        audio = MP3(caminho)
        tags_mp3: ID3 | None = audio.tags
        if tags_mp3 is None:
            audio.add_tags()
            tags_mp3 = audio.tags
        assert tags_mp3 is not None
        # Playcount do player (POPM) posterior não é edição do lote:
        # preserva o atual em vez de voltar ao do snapshot.
        popm_atual = [q for q in tags_mp3.getall("POPM")]
        for chave in list(tags_mp3.keys()):
            del tags_mp3[chave]
        for item in bruto.get("quadros") or []:
            classe = Frames.get(str(item.get("id") or ""))
            if classe is None:
                continue
            attrs = {k: _desserializar_valor(v) for k, v in (item.get("attrs") or {}).items()}
            tags_mp3.add(classe(**attrs))
        if popm_atual:
            for quadro in list(tags_mp3.getall("POPM")):
                del tags_mp3[quadro.HashKey]
            for quadro in popm_atual:
                tags_mp3.add(quadro)
        audio.save()
        return
    if formato == "vorbis":
        from deezer_dl.biblioteca.local import _audio_vorbis

        audio_v = _audio_vorbis(caminho)
        for chave in list(audio_v.keys()):
            del audio_v[chave]
        for chave, valores in (bruto.get("comentarios") or {}).items():
            if valores:
                audio_v[str(chave)] = [str(v) for v in valores]
        if caminho.lower().endswith(".flac"):
            from mutagen.flac import Picture

            # Só FLAC tem pictures; o protocolo Vorbis não promete.
            audio_flac: Any = audio_v
            audio_flac.clear_pictures()
            for item in bruto.get("capas") or []:
                foto = Picture()
                foto.type = int(item["tipo"]) if item.get("tipo") is not None else 3
                foto.mime = str(item.get("mime") or "image/jpeg")
                foto.desc = str(item.get("desc") or "")
                foto.width = int(item.get("largura") or 0)
                foto.height = int(item.get("altura") or 0)
                foto.depth = int(item.get("profundidade") or 0)
                foto.colors = int(item.get("cores") or 0)
                foto.data = base64.b64decode(str(item["dados_b64"]))
                audio_flac.add_picture(foto)
        audio_v.save()
        return
    if formato == "mp4":
        from mutagen.mp4 import MP4, MP4Cover

        audio_mp4 = MP4(caminho)
        tags_mp4: MP4Tags | None = audio_mp4.tags
        if tags_mp4 is None:
            audio_mp4.add_tags()
            tags_mp4 = audio_mp4.tags
        assert tags_mp4 is not None
        # Contagem de reprodução posterior fica (átomo pcst do iTunes).
        pcst_atual = tags_mp4.get("pcst")
        for chave in list(tags_mp4.keys()):
            del tags_mp4[chave]
        for chave, valores in (bruto.get("atomos") or {}).items():
            restaurados = []
            for valor in valores or []:
                if isinstance(valor, dict) and "__capa_b64" in valor:
                    restaurados.append(
                        MP4Cover(
                            base64.b64decode(str(valor["__capa_b64"])),
                            imageformat=int(valor.get("formato") or 13),
                        )
                    )
                else:
                    restaurados.append(_desserializar_valor(valor))
            if restaurados:
                tags_mp4[str(chave)] = restaurados
        if pcst_atual is not None:
            tags_mp4["pcst"] = pcst_atual
        audio_mp4.save()


def _sidecars_bytes(caminho: str) -> dict[str, list[dict[str, str]]]:
    """Sidecars existentes (qualquer caixa) em bytes, por extensão."""
    pasta = os.path.dirname(caminho) or "."
    base = os.path.splitext(os.path.basename(caminho))[0].casefold()
    saida: dict[str, list[dict[str, str]]] = {ext: [] for ext in _SIDECARS}
    try:
        nomes = sorted(os.listdir(pasta))
    except OSError:
        return saida
    for nome in nomes:
        tronco, ext = os.path.splitext(nome)
        if tronco.casefold() == base and ext.casefold() in _SIDECARS:
            alvo = os.path.join(pasta, nome)
            try:
                with open(alvo, "rb") as fh:
                    dados = fh.read()
            except OSError:
                continue
            saida[ext.casefold()].append({"nome": nome, "b64": base64.b64encode(dados).decode("ascii")})
    return saida


def snapshot_arquivos(arquivos: list[str]) -> dict[str, dict[str, Any]]:
    """Estado atual (bruto/tags/capa/letra/sidecars) de cada candidato."""
    estado: dict[str, dict[str, Any]] = {}
    for caminho in arquivos:
        absoluto = os.path.abspath(caminho)
        sidecars: dict[str, str | None] = {}
        for ext in _SIDECARS:
            alvo = os.path.splitext(absoluto)[0] + ext
            try:
                with open(alvo, encoding="utf-8", errors="replace") as fh:
                    sidecars[ext] = fh.read()
            except OSError:
                sidecars[ext] = None
        capas = _capas(absoluto)
        estado[absoluto] = {
            "caminho": absoluto,
            "tags": _tags(absoluto),
            "letra": letra_embutida(absoluto, incluir_ttml=True),
            "capa_b64": capas[0]["dados_b64"] if capas else "",
            "capas": capas,
            "comentarios": _comentarios(absoluto),
            "sidecars": sidecars,
            "sidecars_bytes": _sidecars_bytes(absoluto),
            "bruto": _snapshot_bruto(absoluto),
        }
    return estado


def _mudou(antes: dict[str, Any], caminho: str) -> bool:
    agora = snapshot_arquivos([caminho])[os.path.abspath(caminho)]
    if antes.get("bruto") or agora.get("bruto"):
        return antes.get("bruto") != agora.get("bruto") or antes.get("sidecars_bytes") != agora.get(
            "sidecars_bytes"
        )
    return any(
        antes.get(chave) != agora.get(chave)
        for chave in ("tags", "letra", "capa_b64", "capas", "comentarios", "sidecars")
    )


def _resumo_estado(caminho: str) -> str:
    """Resumo do estado gerenciado (sem playcount) p/ trava do undo."""
    bruto = _snapshot_bruto(caminho)
    if bruto.get("formato") == "mp3":
        bruto = {
            **bruto,
            "quadros": [q for q in bruto.get("quadros") or [] if q.get("id") != "POPM"],
        }
    elif bruto.get("formato") == "mp4":
        atomos = {k: v for k, v in (bruto.get("atomos") or {}).items() if k != "pcst"}
        bruto = {**bruto, "atomos": atomos}
    canonico = json.dumps(bruto, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _destino_renomeado(
    absoluto: str, renomeados: dict[str, str] | None, estado: dict[str, Any] | None = None
) -> str:
    """Destino do renomeio só-marcador (mapa ou variante irmã única).

    Sem mapa (queda dura antes do fechamento), o pendente só tem o
    caminho antigo: a variante 🅴/[E]/sem existente ao lado, única,
    é o destino; ambíguo ou ausente mantém o original.
    """
    if renomeados:
        for origem, destino in renomeados.items():
            if os.path.abspath(origem) == absoluto and os.path.isfile(destino):
                return os.path.abspath(destino)
    if os.path.isfile(absoluto):
        return absoluto
    pasta, nome = os.path.split(absoluto)
    tronco, ext = os.path.splitext(nome)
    existentes = [
        os.path.join(pasta, variante + ext)
        for variante in variantes_nome(tronco)
        if os.path.isfile(os.path.join(pasta, variante + ext))
    ]
    if len(existentes) != 1:
        return absoluto
    # Vizinha só-marcador sem prova é outra gravação: só aceita com
    # DEEZER_ID ou ISRC do snapshot iguais aos da candidata.
    tags_antes = (estado or {}).get("tags") or {}
    id_antes = str((tags_antes.get("deezer_id") or [""])[0]).strip()
    isrc_antes = str((tags_antes.get("isrc") or [""])[0]).strip().upper().replace("-", "")
    if not id_antes and not isrc_antes:
        return absoluto
    tags_candidata = _tags(existentes[0])
    id_candidata = str((tags_candidata.get("deezer_id") or [""])[0]).strip()
    isrc_candidata = str((tags_candidata.get("isrc") or [""])[0]).strip().upper().replace("-", "")
    if (id_antes and id_candidata == id_antes) or (
        isrc_antes and isrc_candidata == isrc_antes and not id_candidata
    ):
        return existentes[0]
    return absoluto


def gravar_lote(
    diario: str,
    raiz: str,
    antes: dict[str, dict[str, Any]],
    *,
    apenas: set[str] | None = None,
    renomeados: dict[str, str] | None = None,
) -> int:
    """Fecha o lote: só arquivos que mudaram (e foram tocados) entram.

    Renomeio só-marcador entra mesmo sem mudança de tag: o registro
    guarda ``caminho`` (destino) e ``caminho_original`` p/ o undo
    restaurar tags, nome e sidecars.
    """
    mudados = []
    for caminho, estado in antes.items():
        absoluto = os.path.abspath(caminho)
        if apenas is not None and absoluto not in {os.path.abspath(c) for c in apenas}:
            continue
        destino = _destino_renomeado(absoluto, renomeados, estado)
        if os.path.isfile(destino) and (destino != absoluto or _mudou(estado, destino)):
            depois_sidecars = _sidecars_bytes(destino)
            tocados = [
                ext
                for ext in _SIDECARS
                if (estado.get("sidecars_bytes") or {}).get(ext) != depois_sidecars.get(ext)
                # Renomeio: sidecar que já morava no destino (sem
                # origem) é preexistente, não nasceu no lote -- o
                # undo não pode apagá-lo.
                and not (destino != absoluto and not (estado.get("sidecars_bytes") or {}).get(ext))
            ]
            mudados.append(
                {
                    **estado,
                    "caminho": destino,
                    **({"caminho_original": absoluto} if destino != absoluto else {}),
                    "sha256_depois": _hash_arquivo(destino),
                    "resumo_depois": _resumo_estado(destino),
                    "sidecars_tocados": tocados,
                    "sidecars_depois": {
                        ext: [
                            hashlib.sha256(base64.b64decode(item["b64"])).hexdigest()
                            for item in depois_sidecars.get(ext, [])
                        ]
                        for ext in _SIDECARS
                    },
                }
            )
    if not mudados:
        return 0
    registro = {"quando": time.time(), "raiz": os.path.abspath(raiz), "arquivos": mudados}
    anexar_journal(diario, registro)
    _podar_diario(diario)
    return len(mudados)


def _podar_diario(diario: str) -> None:
    """Teto de lotes por raiz (diário não cresce sem fim)."""
    lotes = ler_journal(diario)
    if len(lotes) <= _MAX_LOTES_POR_RAIZ:
        return
    por_raiz: dict[str, int] = {}
    manter: list[dict[str, object]] = []
    for lote in reversed(lotes):
        chave = _chave_caminho(str(lote.get("raiz") or ""))
        por_raiz[chave] = por_raiz.get(chave, 0) + 1
        if por_raiz[chave] <= _MAX_LOTES_POR_RAIZ:
            manter.append(lote)
    try:
        reescrever_journal(diario, list(reversed(manter)))
    except OSError:
        pass  # poda é higiene; diário válido continua


def _caminho_pendente(diario: str) -> str:
    return diario + ".pendente.json"


def _recuperar_pendente(diario: str) -> int:
    """Lote interrompido (queda dura) entra no diário na próxima vez."""
    pendente = _caminho_pendente(diario)
    if not os.path.isfile(pendente):
        return 0
    try:
        with open(pendente, encoding="utf-8") as fh:
            dados = json.load(fh)
    except (OSError, ValueError):
        return 0
    gravados = 0
    if isinstance(dados, dict) and isinstance(dados.get("antes"), dict):
        gravados = gravar_lote(diario, str(dados.get("raiz") or ""), dados["antes"])
    try:
        os.remove(pendente)
    except OSError:
        pass
    return gravados


class FecharUndo(Protocol):
    """Fechador devolvido por ``registrar_fechamento``."""

    def __call__(self, apenas: set[str] | None = None, renomeados: dict[str, str] | None = None) -> int: ...


def registrar_fechamento(diario: str, raiz: str, antes: dict[str, dict[str, Any]]) -> FecharUndo:
    """Write-ahead + fechamento idempotente (Ctrl-C e queda dura).

    O snapshot vai p/ ``<diario>.pendente.json`` antes de qualquer
    gravação; fechar converte o que mudou em lote e apaga o
    pendente. Se o processo morrer sem fechar, a próxima execução
    recupera o pendente. Pré-voo: diário gravável antes de tocar na
    biblioteca, senão o comando falha sem alterar nada.
    """
    _recuperar_pendente(diario)
    os.makedirs(os.path.dirname(os.path.abspath(diario)), exist_ok=True)
    with open(diario, "a", encoding="utf-8"):
        pass
    gravar_json_atomico(
        _caminho_pendente(diario),
        {"quando": time.time(), "raiz": os.path.abspath(raiz), "antes": antes},
    )
    estado: dict[str, Any] = {"fechado": False, "gravados": 0, "antes": antes}

    def fechar(apenas: set[str] | None = None, renomeados: dict[str, str] | None = None) -> int:
        if not estado["fechado"]:
            estado["fechado"] = True
            try:
                estado["gravados"] = gravar_lote(
                    diario, raiz, estado["antes"], apenas=apenas, renomeados=renomeados
                )
            finally:
                # Watch fecha lote a cada varredura: sem liberar o
                # callback/snapshot, capas acumulam na memória.
                atexit.unregister(_fechar_no_atexit)
                estado["antes"] = {}
            try:
                os.remove(_caminho_pendente(diario))
            except OSError:
                pass
        return int(estado["gravados"])

    def _fechar_no_atexit() -> None:
        try:
            fechar()
        except Exception as exc:  # lote interrompido: avisa, não some
            from deezer_dl.ui.apresentacao import emitir_aviso

            emitir_aviso(f"Undo: diário não gravado ({diario}): {exc}")

    atexit.register(_fechar_no_atexit)
    return fechar


def _gravar_bytes_atomico(caminho: str, dados: bytes) -> None:
    """Publica via temporário+replace: hardlink fora do lote intacto.

    Symlink é preservado: quem recebe os bytes é o destino dele.
    O modo do arquivo existente é reaplicado no temporário.
    """
    alvo = os.path.realpath(caminho) if os.path.islink(caminho) else caminho
    pasta = os.path.dirname(os.path.abspath(alvo))
    try:
        fd, temporario = tempfile.mkstemp(dir=pasta, prefix=".dzdl-undo-", suffix=".tmp")
    except OSError:
        # Pasta compartilhada sem criação, mas arquivo gravável:
        # escreve no lugar só sem hardlink (senão vazaria p/ fora).
        if os.path.isfile(alvo) and os.stat(alvo).st_nlink <= 1:
            with open(alvo, "wb") as fh:
                fh.write(dados)
            return
        raise
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(dados)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(temporario, os.stat(alvo).st_mode & 0o7777)
        except OSError:
            pass
        os.replace(temporario, alvo)
    except BaseException:
        try:
            os.remove(temporario)
        except OSError:
            pass
        raise


def _restaurar_legado(caminho: str, estado: dict[str, Any]) -> None:
    """Restaura lote antigo (snapshot easy, sem bruto)."""
    tags: dict[str, list[str]] = {
        str(k).upper(): [str(v) for v in valores] for k, valores in (estado.get("tags") or {}).items()
    }
    letra = str(estado.get("letra") or "")
    if letra and "LYRICS" not in tags:
        tags["LYRICS"] = [letra]
    capas_estado: list[dict[str, Any]] = list(estado.get("capas") or [])
    if not capas_estado and estado.get("capa_b64"):
        capas_estado = [{"dados_b64": estado["capa_b64"], "mime": "", "tipo": 3, "desc": ""}]
    minusculo = caminho.lower()
    if minusculo.endswith((".flac", ".opus", ".ogg")):
        from deezer_dl.biblioteca.local import _audio_vorbis

        audio = _audio_vorbis(caminho)
        for chave in list(audio.keys()):
            del audio[chave]
        for chave, valores in tags.items():
            if valores:
                audio[chave] = valores
        if minusculo.endswith(".flac"):
            from mutagen.flac import Picture

            # Só FLAC tem pictures; o protocolo Vorbis não promete.
            audio_flac: Any = audio
            audio_flac.clear_pictures()
            for item in capas_estado:
                dados = base64.b64decode(str(item["dados_b64"]))
                foto = Picture()
                foto.type = int(item["tipo"]) if item.get("tipo") is not None else 3
                foto.mime = str(
                    item.get("mime") or ("image/png" if dados.startswith(b"\x89PNG") else "image/jpeg")
                )
                foto.desc = str(item.get("desc") or "")
                foto.width = int(item.get("largura") or 0)
                foto.height = int(item.get("altura") or 0)
                foto.depth = int(item.get("profundidade") or 0)
                foto.colors = int(item.get("cores") or 0)
                foto.data = dados
                audio_flac.add_picture(foto)
        audio.save()
        return
    if minusculo.endswith(".mp3"):
        from mutagen.id3 import (
            APIC,
            COMM,
            TALB,
            TCOM,
            TCON,
            TCOP,
            TDRC,
            TIT2,
            TPE1,
            TPE2,
            TPOS,
            TPUB,
            TRCK,
            TSO2,
            TSOA,
            TSOP,
            TSOT,
            TXXX,
            USLT,
        )
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        id3: ID3 | None = audio_mp3.tags
        if id3 is None:
            audio_mp3.add_tags()
            id3 = audio_mp3.tags
        assert id3 is not None
        simples = {
            "TITLE": TIT2,
            "ARTIST": TPE1,
            "ALBUMARTIST": TPE2,
            "ALBUM": TALB,
            "DATE": TDRC,
            "GENRE": TCON,
            "COMPOSER": TCOM,
            "LABEL": TPUB,
            "COPYRIGHT": TCOP,
            "TITLESORT": TSOT,
            "ALBUMSORT": TSOA,
            "ARTISTSORT": TSOP,
            "ALBUMARTISTSORT": TSO2,
        }
        for quadro_id in [c.__name__ for c in simples.values()] + ["TRCK", "TPOS", "COMM", "USLT", "APIC"]:
            id3.delall(quadro_id)
        for chave in [str(k)[5:] for k in list(id3.keys()) if str(k).upper().startswith("TXXX:")]:
            id3.delall(f"TXXX:{chave}")
        for chave, classe in simples.items():
            if tags.get(chave):
                id3.add(classe(encoding=3, text=tags[chave]))

        def _par_texto(numero_chave: str, total_chave: str) -> str:
            numero = (tags.get(numero_chave) or [""])[0]
            total = (tags.get(total_chave) or [""])[0]
            if "/" in numero and not total:
                numero, total = numero.split("/", 1)
            return f"{numero}/{total}" if total else numero

        if _par_texto("TRACKNUMBER", "TRACKTOTAL"):
            id3.add(TRCK(encoding=3, text=_par_texto("TRACKNUMBER", "TRACKTOTAL")))
        if _par_texto("DISCNUMBER", "DISCTOTAL"):
            id3.add(TPOS(encoding=3, text=_par_texto("DISCNUMBER", "DISCTOTAL")))
        tratadas = set(simples) | {
            "TRACKNUMBER",
            "TRACKTOTAL",
            "DISCNUMBER",
            "DISCTOTAL",
            "COMMENT",
            "LYRICS",
            "ORGANIZATION",
        }
        for chave, valores in tags.items():
            if chave not in tratadas and valores:
                id3.add(TXXX(encoding=3, desc=chave, text=valores))
        comentarios = list(estado.get("comentarios") or [])
        if comentarios:
            for item in comentarios:
                textos = item.get("textos") or [str(item.get("texto") or "")]
                id3.add(
                    COMM(
                        encoding=3,
                        lang=str(item.get("lang") or "por"),
                        desc=str(item.get("desc") or ""),
                        text=[str(v) for v in textos],
                    )
                )
        else:
            for texto in tags.get("COMMENT", []):
                id3.add(COMM(encoding=3, lang="por", desc="", text=texto))
        if tags.get("LYRICS"):
            id3.add(USLT(encoding=3, lang="por", desc="", text=tags["LYRICS"][0]))
        for item in capas_estado:
            dados = base64.b64decode(str(item["dados_b64"]))
            id3.add(
                APIC(
                    encoding=3,
                    mime=str(
                        item.get("mime") or ("image/png" if dados.startswith(b"\x89PNG") else "image/jpeg")
                    ),
                    type=int(item["tipo"]) if item.get("tipo") is not None else 3,
                    desc=str(item.get("desc") or ""),
                    data=dados,
                )
            )
        audio_mp3.save()
        return
    if minusculo.endswith((".m4a", ".mp4")):
        from mutagen.mp4 import MP4, MP4Cover

        from deezer_dl.tags.escrita import _ATOMOS_MP4

        audio_mp4 = MP4(caminho)
        mp4_tags: MP4Tags | None = audio_mp4.tags
        if mp4_tags is None:
            audio_mp4.add_tags()
            mp4_tags = audio_mp4.tags
        assert mp4_tags is not None
        for atomo in [*_ATOMOS_MP4.values(), "covr", "trkn", "disk"]:
            if atomo in mp4_tags:
                del mp4_tags[atomo]
        for chave in [k for k in list(mp4_tags.keys()) if str(k).startswith("----:")]:
            del mp4_tags[chave]
        for chave, atomo in _ATOMOS_MP4.items():
            if tags.get(chave):
                mp4_tags[atomo] = tags[chave]
        tratadas = set(_ATOMOS_MP4) | {"TRACKNUMBER", "TRACKTOTAL", "DISCNUMBER", "DISCTOTAL"}
        for chave, valores in tags.items():
            if chave not in tratadas and valores:
                mp4_tags[f"----:com.apple.iTunes:{chave}"] = [v.encode("utf-8") for v in valores]

        def _par(numero_chave: str, total_chave: str) -> list[tuple[int, int]]:
            numero = (tags.get(numero_chave) or ["0"])[0]
            total = (tags.get(total_chave) or ["0"])[0]
            if "/" in numero and total in ("", "0"):
                numero, total = numero.split("/", 1)
            par = (
                int(numero) if numero.strip().isdecimal() else 0,
                int(total) if total.strip().isdecimal() else 0,
            )
            return [par] if par != (0, 0) else []

        if _par("TRACKNUMBER", "TRACKTOTAL"):
            mp4_tags["trkn"] = _par("TRACKNUMBER", "TRACKTOTAL")
        if _par("DISCNUMBER", "DISCTOTAL"):
            mp4_tags["disk"] = _par("DISCNUMBER", "DISCTOTAL")
        if capas_estado:
            mp4_tags["covr"] = [
                MP4Cover(
                    base64.b64decode(str(item["dados_b64"])),
                    imageformat=MP4Cover.FORMAT_PNG
                    if str(item.get("mime")) == "image/png"
                    else MP4Cover.FORMAT_JPEG,
                )
                for item in capas_estado
            ]
        audio_mp4.save()


def ler_lote(diario: str, raiz: str) -> list[str]:
    """Caminhos do último lote da raiz (``lyrics --undo-list``)."""
    if not os.path.isfile(diario):
        return []
    raiz_chave = _chave_caminho(os.path.realpath(raiz))
    alvo: dict[str, Any] | None = None
    for lote in ler_journal(diario):
        if isinstance(lote.get("arquivos"), list) and (
            _chave_caminho(os.path.realpath(str(lote.get("raiz") or ""))) == raiz_chave
        ):
            alvo = lote
    if alvo is None:
        return []
    return [
        os.path.abspath(str(estado.get("caminho") or ""))
        for estado in alvo["arquivos"]
        if isinstance(estado, dict) and estado.get("caminho")
    ]


def _atualizar_m3u_undo(antigo: str, novo: str) -> list[str]:
    """Linha do playlist.m3u (pasta ou ancestral) acompanha o nome."""
    return atualizar_m3u_colecao(antigo, novo)


def desfazer(
    diario: str,
    raiz: str,
    *,
    dry_run: bool = False,
    forcar: bool = False,
    limite: int | None = None,
) -> tuple[list[str], list[str]]:
    """Restaura o último lote da raiz; devolve (restaurados, erros).

    Parcial não trava: quem já restaurou sai do lote e o retry só
    tenta os pendentes (sem precisar de ``--force`` por cima de
    edição legítima). ``limite`` restaura no máximo N e mantém o
    resto no diário.
    """
    if not dry_run:
        _recuperar_pendente(diario)
    if not os.path.isfile(diario):
        return [], [f"diário de undo não encontrado: {diario} (nada para desfazer)"]
    lotes = [lote for lote in ler_journal(diario) if isinstance(lote.get("arquivos"), list)]
    if dry_run and os.path.isfile(_caminho_pendente(diario)):
        # Prévia enxerga o lote interrompido sem gravar nada.
        try:
            with open(_caminho_pendente(diario), encoding="utf-8") as fh:
                pendente = json.load(fh)
            if isinstance(pendente, dict) and isinstance(pendente.get("antes"), dict):
                mudados = [
                    estado
                    for caminho, estado in pendente["antes"].items()
                    if os.path.isfile(caminho) and _mudou(estado, caminho)
                ]
                if mudados:
                    lotes.append(
                        {"quando": pendente.get("quando"), "raiz": pendente.get("raiz"), "arquivos": mudados}
                    )
        except (OSError, ValueError):
            pass
    raiz_chave = _chave_caminho(os.path.realpath(raiz))
    indice_alvo = -1
    alvo: dict[str, Any] | None = None
    for indice, lote in enumerate(lotes):
        if _chave_caminho(os.path.realpath(str(lote.get("raiz") or ""))) == raiz_chave:
            indice_alvo, alvo = indice, lote
    if alvo is None:
        return [], ["nenhum lote de undo para esta pasta (nada para desfazer)"]
    arquivos_lote: list[dict[str, Any]] = [estado for estado in alvo["arquivos"] if isinstance(estado, dict)]
    escolhidos = arquivos_lote[: max(0, limite)] if limite is not None else arquivos_lote
    pendentes: list[dict[str, Any]] = list(arquivos_lote[len(escolhidos) :])
    restaurados: list[str] = []
    erros: list[str] = []
    sidecars_vistos: set[str] = set()
    for estado in escolhidos:
        caminho = os.path.abspath(str(estado.get("caminho") or ""))
        if not caminho or not os.path.isfile(caminho):
            erros.append(f"{caminho}: arquivo não está mais lá (undo pulado)")
            pendentes.append(estado)
            continue
        if not forcar:
            resumo_esperado = str(estado.get("resumo_depois") or "")
            if resumo_esperado and _resumo_estado(caminho) != resumo_esperado:
                erros.append(
                    f"{caminho}: editado depois da gravação; undo pulado (use --force p/ sobrescrever)"
                )
                pendentes.append(estado)
                continue
            if not resumo_esperado:
                esperado = str(estado.get("sha256_depois") or "")
                if esperado and _hash_arquivo(caminho) != esperado:
                    erros.append(
                        f"{caminho}: editado depois da gravação; undo pulado (use --force p/ sobrescrever)"
                    )
                    pendentes.append(estado)
                    continue
            tocados = estado.get("sidecars_tocados")
            exts_conferir = tocados if isinstance(tocados, list) else list(_SIDECARS)
            sidecar_editado = ""
            atuais = _sidecars_bytes(caminho)
            for ext in exts_conferir:
                hashes_atuais = sorted(
                    hashlib.sha256(base64.b64decode(item["b64"])).hexdigest()
                    for item in atuais.get(str(ext), [])
                )
                hashes_depois = sorted(
                    str(h) for h in (estado.get("sidecars_depois") or {}).get(str(ext), []) if h
                )
                # Diário antigo guardava hash único/None por extensão.
                bruto_depois = (estado.get("sidecars_depois") or {}).get(str(ext))
                if isinstance(bruto_depois, str):
                    hashes_depois = [bruto_depois]
                elif bruto_depois is None and "sidecars_depois" in estado:
                    hashes_depois = []
                hashes_antes = sorted(
                    hashlib.sha256(base64.b64decode(str(item["b64"]))).hexdigest()
                    for item in (estado.get("sidecars_bytes") or {}).get(str(ext), [])
                    if isinstance(item, dict) and item.get("b64")
                )
                # Sidecar compartilhado já restaurado pelo irmão do
                # mesmo lote: atual == antes não é edição externa.
                if hashes_atuais != hashes_depois and hashes_atuais != hashes_antes:
                    sidecar_editado = os.path.splitext(caminho)[0] + str(ext)
                    break
            if sidecar_editado:
                erros.append(
                    f"{sidecar_editado}: letra externa editada depois; undo pulado "
                    "(use --force p/ sobrescrever)"
                )
                pendentes.append(estado)
                continue
        _original_bruto = str(estado.get("caminho_original") or "")
        original = os.path.abspath(_original_bruto) if _original_bruto else ""
        if original and original != caminho and os.path.lexists(original):
            erros.append(f"{original}: destino do undo já existe; undo pulado")
            pendentes.append(estado)
            continue
        if not forcar and original and original != caminho:
            # Sidecar que volta p/ o nome original: arquivo criado
            # depois no caminho original (edição nova do usuário)
            # não pode ser sobrescrito pelos bytes do snapshot.
            pasta_sc = os.path.dirname(caminho) or "."
            atuais_sc = _sidecars_bytes(caminho)
            nomes_atuais = {
                _chave_caminho(os.path.join(pasta_sc, str(item["nome"])))
                for itens in atuais_sc.values()
                for item in itens
            }
            conflito_sc = ""
            if isinstance(estado.get("sidecars_bytes"), dict):
                for itens in estado["sidecars_bytes"].values():
                    for item in itens or []:
                        if not isinstance(item, dict) or not item.get("nome"):
                            continue
                        alvo_sc = os.path.join(pasta_sc, str(item["nome"]))
                        if _chave_caminho(alvo_sc) in nomes_atuais:
                            continue
                        if os.path.isfile(alvo_sc):
                            try:
                                with open(alvo_sc, "rb") as fh_sc:
                                    conteudo_sc = fh_sc.read()
                            except OSError:
                                conteudo_sc = b""
                            if conteudo_sc != base64.b64decode(str(item.get("b64") or "")):
                                conflito_sc = alvo_sc
                                break
                    if conflito_sc:
                        break
            if conflito_sc:
                erros.append(
                    f"{conflito_sc}: letra externa criada depois no nome original; "
                    "undo pulado (use --force p/ sobrescrever)"
                )
                pendentes.append(estado)
                continue
        restaurados.append(original or caminho)
        if dry_run:
            continue
        try:
            if estado.get("bruto"):
                _restaurar_bruto(caminho, estado["bruto"])
            else:
                _restaurar_legado(caminho, estado)
            if isinstance(estado.get("sidecars_bytes"), dict):
                atuais = _sidecars_bytes(caminho)
                pasta = os.path.dirname(caminho) or "."
                tocados = estado.get("sidecars_tocados")
                exts_restaurar = (
                    [str(e) for e in tocados if str(e) in _SIDECARS]
                    if isinstance(tocados, list)
                    else list(_SIDECARS)
                )
                for ext in exts_restaurar:
                    originais = estado["sidecars_bytes"].get(ext, [])
                    nomes_originais = {_chave_caminho(os.path.join(pasta, str(i["nome"]))) for i in originais}
                    for item in atuais.get(ext, []):
                        alvo_sc = os.path.join(pasta, item["nome"])
                        chave_sc = _chave_caminho(alvo_sc)
                        if chave_sc in sidecars_vistos or chave_sc in nomes_originais:
                            continue
                        os.remove(alvo_sc)
                        sidecars_vistos.add(chave_sc)
                    for item in originais:
                        alvo_sc = os.path.join(pasta, str(item["nome"]))
                        chave_sc = _chave_caminho(alvo_sc)
                        if chave_sc in sidecars_vistos:
                            continue
                        _gravar_bytes_atomico(alvo_sc, base64.b64decode(str(item["b64"])))
                        sidecars_vistos.add(chave_sc)
            else:
                for ext, texto in (estado.get("sidecars") or {}).items():
                    alvo_sidecar = os.path.splitext(caminho)[0] + str(ext)
                    if _chave_caminho(alvo_sidecar) in sidecars_vistos:
                        continue
                    sidecars_vistos.add(_chave_caminho(alvo_sidecar))
                    if texto is None:
                        if os.path.isfile(alvo_sidecar):
                            os.remove(alvo_sidecar)
                    else:
                        _gravar_bytes_atomico(
                            alvo_sidecar, str(texto).replace("\n", os.linesep).encode("utf-8")
                        )
            if original and original != caminho:
                # Nome volta por último; sidecars já restaurados com
                # o nome original, M3U acompanha a linha exata.
                os.rename(caminho, original)
                erros.extend(_atualizar_m3u_undo(caminho, original))
        except Exception as exc:
            restaurados.pop()
            erros.append(f"{caminho}: {exc}")
            pendentes.append(estado)
    if not dry_run:
        restantes = [lote for i, lote in enumerate(lotes) if i != indice_alvo]
        if pendentes:
            restantes.append({**alvo, "arquivos": pendentes})
        try:
            reescrever_journal(diario, restantes)
        except OSError as exc:
            erros.append(f"diário de undo não atualizado ({diario}): {exc}")
    return restaurados, erros
