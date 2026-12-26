"""Undo retroativo de ``tags``/``lyrics`` por snapshot de metadados.

Antes da gravação, snapshot das tags/capa/letra embutida e dos
sidecars ``.lrc``/``.ttml`` dos candidatos; no fim, só quem mudou
entra no diário (JSONL no perfil). ``--undo`` restaura o último
lote da raiz, sem sobrescrever edição posterior (hash pós-gravação
confere; ``--force`` sobrescreve mesmo assim). Dry-run nunca grava
diário nem restaura. Organize já tem undo próprio (diário de
movimentos); este é o de conteúdo.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import time
from typing import Any

from deezer_dl.biblioteca.local import _tags, letra_embutida

_SIDECARS = (".lrc", ".ttml")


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
    """Todas as capas embutidas (não só a primeira), com metadados."""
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
                    }
                )
        elif minusculo.endswith(".mp3"):
            from mutagen.mp3 import MP3

            audio = MP3(caminho)
            quadros: list[Any] = audio.tags.getall("APIC") if audio.tags else []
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
            lista = audio_mp4_capa.tags.get("covr") if audio_mp4_capa.tags else None
            for capa_mp4 in list(lista or []):  # type: ignore[var-annotated]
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


def _comentarios(caminho: str) -> list[dict[str, str]]:
    """Quadros COMM do MP3 com descrição/idioma (identidade do quadro)."""
    if not caminho.lower().endswith(".mp3"):
        return []
    try:
        from mutagen.mp3 import MP3

        audio = MP3(caminho)
        quadros: list[Any] = audio.tags.getall("COMM") if audio.tags else []
        return [
            {"desc": q.desc or "", "lang": q.lang or "por", "texto": str(q.text[0]) if q.text else ""}
            for q in quadros
        ]
    except Exception:
        return []


def snapshot_arquivos(arquivos: list[str]) -> dict[str, dict[str, Any]]:
    """Estado atual (tags/capa/letra/sidecars) de cada candidato."""
    estado: dict[str, dict[str, Any]] = {}
    for caminho in arquivos:
        sidecars: dict[str, str | None] = {}
        for ext in _SIDECARS:
            alvo = os.path.splitext(caminho)[0] + ext
            try:
                with open(alvo, encoding="utf-8", errors="replace") as fh:
                    sidecars[ext] = fh.read()
            except OSError:
                sidecars[ext] = None
        capas = _capas(caminho)
        estado[caminho] = {
            "caminho": caminho,
            "tags": _tags(caminho),
            "letra": letra_embutida(caminho),
            "capa_b64": capas[0]["dados_b64"] if capas else "",
            "capas": capas,
            "comentarios": _comentarios(caminho),
            "sidecars": sidecars,
        }
    return estado


def _mudou(antes: dict[str, Any], caminho: str) -> bool:
    agora = snapshot_arquivos([caminho])[caminho]
    return any(
        antes.get(chave) != agora.get(chave)
        for chave in ("tags", "letra", "capa_b64", "capas", "comentarios", "sidecars")
    )


def gravar_lote(diario: str, raiz: str, antes: dict[str, dict[str, Any]]) -> int:
    """Fecha o lote: só arquivos que mudaram entram no diário."""
    mudados = []
    for caminho, estado in antes.items():
        if os.path.isfile(caminho) and _mudou(estado, caminho):
            sidecars_depois = {
                ext: (_hash_arquivo(os.path.splitext(caminho)[0] + ext) or None) for ext in _SIDECARS
            }
            mudados.append(
                {**estado, "sha256_depois": _hash_arquivo(caminho), "sidecars_depois": sidecars_depois}
            )
    if not mudados:
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(diario)), exist_ok=True)
    registro = {"quando": time.time(), "raiz": os.path.abspath(raiz), "arquivos": mudados}
    with open(diario, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return len(mudados)


def registrar_fechamento(diario: str, raiz: str, antes: dict[str, dict[str, Any]]):
    """Fecha o lote mesmo se interrompido (Ctrl-C) após gravações.

    Devolve ``fechar()`` idempotente; registrado no atexit para o
    diário não ficar sem o que já foi gravado quando o lote aborta.
    """
    # Pré-voo: diário gravável ANTES de alterar arquivo; se não der,
    # o comando falha sem tocar na biblioteca (undo garantido).
    os.makedirs(os.path.dirname(os.path.abspath(diario)), exist_ok=True)
    with open(diario, "a", encoding="utf-8"):
        pass
    estado = {"fechado": False, "gravados": 0}

    def fechar() -> int:
        if not estado["fechado"]:
            estado["fechado"] = True
            estado["gravados"] = gravar_lote(diario, raiz, antes)
        return int(estado["gravados"])

    def _fechar_no_atexit() -> None:
        try:
            fechar()
        except Exception as exc:  # lote interrompido: avisa, não some
            from deezer_dl.ui.apresentacao import emitir_aviso

            emitir_aviso(f"Undo: diário não gravado ({diario}): {exc}")

    atexit.register(_fechar_no_atexit)
    return fechar


def _restaurar_tags(caminho: str, estado: dict[str, Any]) -> None:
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

            audio.clear_pictures()
            for item in capas_estado:
                dados = base64.b64decode(str(item["dados_b64"]))
                foto = Picture()
                foto.type = int(item["tipo"]) if item.get("tipo") is not None else 3
                foto.mime = str(
                    item.get("mime") or ("image/png" if dados.startswith(b"\x89PNG") else "image/jpeg")
                )
                foto.desc = str(item.get("desc") or "")
                foto.data = dados
                audio.add_picture(foto)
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
            TXXX,
            USLT,
        )
        from mutagen.mp3 import MP3

        audio_mp3 = MP3(caminho)
        if audio_mp3.tags is None:
            audio_mp3.add_tags()
        assert audio_mp3.tags is not None
        id3 = audio_mp3.tags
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
        }
        for quadro_id in [c.__name__ for c in simples.values()] + ["TRCK", "TPOS", "COMM", "USLT", "APIC"]:
            id3.delall(quadro_id)
        for chave in [str(k)[5:] for k in list(id3.keys()) if str(k).upper().startswith("TXXX:")]:
            id3.delall(f"TXXX:{chave}")
        for chave, classe in simples.items():
            if tags.get(chave):
                id3.add(classe(encoding=3, text=tags[chave]))
        numero = (tags.get("TRACKNUMBER") or [""])[0]
        total = (tags.get("TRACKTOTAL") or [""])[0]
        if numero or total:
            id3.add(TRCK(encoding=3, text=f"{numero}/{total}" if total else numero))
        disco = (tags.get("DISCNUMBER") or [""])[0]
        total_discos = (tags.get("DISCTOTAL") or [""])[0]
        if disco or total_discos:
            id3.add(TPOS(encoding=3, text=f"{disco}/{total_discos}" if total_discos else disco))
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
                id3.add(
                    COMM(
                        encoding=3,
                        lang=str(item.get("lang") or "por"),
                        desc=str(item.get("desc") or ""),
                        text=str(item.get("texto") or ""),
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
        if audio_mp4.tags is None:
            audio_mp4.add_tags()
        assert audio_mp4.tags is not None
        mp4_tags = audio_mp4.tags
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
            numero = (tags.get(numero_chave) or ["0"])[0].split("/")[0]
            total = (tags.get(total_chave) or ["0"])[0]
            par = (int(numero) if numero.isdigit() else 0, int(total) if total.isdigit() else 0)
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


def desfazer(
    diario: str, raiz: str, *, dry_run: bool = False, forcar: bool = False
) -> tuple[list[str], list[str]]:
    """Restaura o último lote da raiz; devolve (restaurados, erros)."""
    if not os.path.isfile(diario):
        return [], [f"diário de undo não encontrado: {diario} (nada para desfazer)"]
    lotes: list[dict[str, Any]] = []
    with open(diario, encoding="utf-8") as fh:
        for linha in fh:
            try:
                dados = json.loads(linha)
            except ValueError:
                continue
            if isinstance(dados, dict) and isinstance(dados.get("arquivos"), list):
                lotes.append(dados)
    alvo = next(
        (
            lote
            for lote in reversed(lotes)
            if os.path.abspath(str(lote.get("raiz") or "")) == os.path.abspath(raiz)
        ),
        None,
    )
    if alvo is None:
        return [], ["nenhum lote de undo para esta pasta (nada para desfazer)"]
    restaurados: list[str] = []
    erros: list[str] = []
    sidecars_vistos: set[str] = set()  # .lrc compartilhado (mp3+flac): uma vez só
    for estado in alvo["arquivos"]:
        caminho = str(estado.get("caminho") or "")
        if not caminho or not os.path.isfile(caminho):
            erros.append(f"{caminho}: arquivo não está mais lá (undo pulado)")
            continue
        esperado = str(estado.get("sha256_depois") or "")
        if esperado and not forcar and _hash_arquivo(caminho) != esperado:
            erros.append(f"{caminho}: editado depois da gravação; undo pulado (use --force p/ sobrescrever)")
            continue
        sidecar_editado = ""
        if not forcar:
            for ext, hash_depois in (estado.get("sidecars_depois") or {}).items():
                alvo_sc = os.path.splitext(caminho)[0] + str(ext)
                if alvo_sc in sidecars_vistos:
                    continue
                atual_sc = _hash_arquivo(alvo_sc) or None
                if atual_sc != (hash_depois or None):
                    sidecar_editado = alvo_sc
                    break
        if sidecar_editado:
            erros.append(
                f"{sidecar_editado}: letra externa editada depois; undo pulado (use --force p/ sobrescrever)"
            )
            continue
        restaurados.append(caminho)
        if dry_run:
            continue
        try:
            _restaurar_tags(caminho, estado)
            for ext, texto in (estado.get("sidecars") or {}).items():
                alvo_sidecar = os.path.splitext(caminho)[0] + str(ext)
                if alvo_sidecar in sidecars_vistos:
                    continue
                sidecars_vistos.add(alvo_sidecar)
                if texto is None:
                    if os.path.isfile(alvo_sidecar):
                        os.remove(alvo_sidecar)
                else:
                    with open(alvo_sidecar, "w", encoding="utf-8") as fh:
                        fh.write(str(texto))
        except Exception as exc:
            restaurados.pop()
            erros.append(f"{caminho}: {exc}")
    if not dry_run and restaurados and not erros:
        restantes = [lote for lote in lotes if lote is not alvo]
        with open(diario, "w", encoding="utf-8") as fh:
            for lote in restantes:
                fh.write(json.dumps(lote, ensure_ascii=False) + "\n")
    return restaurados, erros
