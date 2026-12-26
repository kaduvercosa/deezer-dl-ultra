"""Progresso dos retroativos (``tags``/``lyrics``): resume/incremental.

Mesmo contrato dos irmãos: guarda, por pasta e por modo, a
assinatura (mtime + tamanho) de cada arquivo já processado.

* ``--resume``: continua execução interrompida, pulando o que ela
  já tinha terminado (arquivo alterado depois é refeito);
* ``--incremental``: só processa arquivo novo ou alterado desde a
  última execução daquele modo na pasta.

O estado mora na pasta de config do perfil
(``<config>/progresso_retroativo/<hash>.json`` + diário ``.jsonl``
append-only, um evento por arquivo concluído: queda no meio não
perde o que já foi marcado, e a última linha rasgada é tolerada).
Dry-run nunca grava progresso. Estado corrompido/ausente = tudo é
processado de novo, sem erro.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading

logger = logging.getLogger(__name__)

DIR_NAME = "progresso_retroativo"
VERSION = 1
_COMPACTAR_MINIMO = 512


def _assinatura(caminho: str) -> list[int] | None:
    try:
        info = os.stat(caminho)
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def _gravar_atomico(caminho: str, texto: str) -> None:
    pasta = os.path.dirname(caminho) or "."
    os.makedirs(pasta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".~tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(texto)
        os.replace(tmp, caminho)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class Progresso:
    """Estado de uma pasta + modo (``tags``, ``lyrics``...)."""

    def __init__(self, caminho_estado: str, raiz: str, modo: str):
        self.caminho_estado = caminho_estado
        self.caminho_diario = caminho_estado[: -len(".json")] + ".jsonl"
        self.raiz = os.path.realpath(raiz)
        self.modo = modo
        self.arquivos: dict[str, list[int]] = {}
        # Tentados sem concluir (ex.: catálogo falhou): continuam
        # elegíveis, mas vão p/ o fim da fila do próximo lote
        # --limit, senão ocupam as vagas p/ sempre (devin PR #13).
        self.tentados: set[str] = set()
        self.completo = True  # sem estado anterior = nada pendente
        self.conhecido = False
        self._pular_ligado = False
        self._seq_snapshot = 0
        self._seq = 0
        self._linhas_diario = 0
        self._trava = threading.Lock()
        self._carregar()

    @classmethod
    def abrir(cls, pasta_config: str, raiz: str, modo: str) -> Progresso:
        # Symlink/caixa da mesma pasta = mesmo estado (APFS/Windows).
        raiz_real = os.path.normcase(os.path.realpath(raiz)).casefold()
        digest = hashlib.sha256(f"{raiz_real}\0{modo}".encode("utf-8")).hexdigest()[:16]
        return cls(os.path.join(pasta_config, DIR_NAME, digest + ".json"), raiz, modo)

    # -- leitura ------------------------------------------------------
    def _carregar(self) -> None:
        try:
            with open(self.caminho_estado, encoding="utf-8") as fh:
                dados = json.load(fh)
        except (OSError, ValueError):
            dados = None
        if (
            isinstance(dados, dict)
            and dados.get("version") == VERSION
            and dados.get("root") == self.raiz
            and dados.get("mode") == self.modo
            and isinstance(dados.get("files"), dict)
        ):
            self.arquivos = {
                k: v
                for k, v in dados["files"].items()
                if isinstance(k, str) and isinstance(v, list) and len(v) == 2
            }
            tentados = dados.get("tentados")
            if isinstance(tentados, list):
                self.tentados = {k for k in tentados if isinstance(k, str)}
            self.completo = bool(dados.get("complete", False))
            self.conhecido = True
            seq_bruto = dados.get("seq")
            self._seq_snapshot = seq_bruto if isinstance(seq_bruto, int) else 0
            self._seq = self._seq_snapshot
        try:
            with open(self.caminho_diario, encoding="utf-8") as fh:
                linhas = fh.readlines()
        except OSError:
            linhas = []
        self._linhas_diario = len(linhas)
        for linha in linhas:
            try:
                evento = json.loads(linha)
            except ValueError:
                continue  # última linha rasgada de uma queda
            if not isinstance(evento, dict):
                continue
            seq = evento.get("seq")
            if not isinstance(seq, int) or seq <= self._seq_snapshot:
                continue
            self._seq = max(self._seq, seq)
            self._aplicar(evento)

    def _aplicar(self, evento: dict) -> None:
        op = evento.get("op")
        if op == "start":
            if not evento.get("keep"):
                self.arquivos = {}
                self.tentados = set()
            self.completo = False
            self.conhecido = True
        elif op == "mark":
            chave, assinatura = evento.get("key"), evento.get("sig")
            if isinstance(chave, str) and isinstance(assinatura, list) and len(assinatura) == 2:
                self.arquivos[chave] = assinatura
                self.tentados.discard(chave)
                self.conhecido = True
        elif op == "tentar":
            chave = evento.get("key")
            if isinstance(chave, str):
                self.tentados.add(chave)
                # Tentativa sem concluir invalida o "feito" antigo:
                # --force que falhou não pode virar sucesso no
                # incremental seguinte.
                self.arquivos.pop(chave, None)
                self.conhecido = True
        elif op == "finish":
            self.completo = True
            self.conhecido = True

    def _chave(self, caminho: str) -> str:
        try:
            return os.path.normcase(os.path.relpath(os.path.realpath(caminho), self.raiz)).casefold()
        except ValueError:  # outro drive no Windows
            return os.path.normcase(os.path.realpath(caminho)).casefold()

    # -- consulta -----------------------------------------------------
    @property
    def interrompido(self) -> bool:
        """True se a última execução desta pasta/modo não chegou ao fim."""
        return self.conhecido and not self.completo

    def ligar_pulo(self) -> None:
        self._pular_ligado = True

    def ja_tentado(self, caminho: str) -> bool:
        """Tentado sem concluir: elegível, mas atrás dos novos."""
        return self._chave(caminho) in self.tentados

    def ja_feito(self, caminho: str) -> bool:
        if not self._pular_ligado:
            return False
        salvo = self.arquivos.get(self._chave(caminho))
        return salvo is not None and salvo == _assinatura(caminho)

    def filtrar(self, caminhos: list[str]) -> tuple[list[str], int]:
        """``(a_processar, pulados)`` conforme resume/incremental."""
        if not self._pular_ligado:
            return list(caminhos), 0
        restantes = [c for c in caminhos if not self.ja_feito(c)]
        return restantes, len(caminhos) - len(restantes)

    # -- gravação -----------------------------------------------------
    def _anexar(self, evento: dict) -> None:
        self._seq += 1
        evento = {"seq": self._seq, **evento}
        try:
            os.makedirs(os.path.dirname(self.caminho_diario) or ".", exist_ok=True)
            prefixo = ""
            try:
                if os.path.getsize(self.caminho_diario) > 0:
                    with open(self.caminho_diario, "rb") as fh:
                        fh.seek(-1, os.SEEK_END)
                        if fh.read(1) != b"\n":
                            prefixo = "\n"
            except OSError:
                prefixo = ""
            with open(self.caminho_diario, "a", encoding="utf-8") as fh:
                fh.write(prefixo + json.dumps(evento, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._linhas_diario += 1
        except OSError as exc:
            logger.warning("Não foi possível salvar o progresso retroativo: %s", exc)

    def comecar(self, manter_feitos: bool) -> None:
        """Começa uma execução (marca não concluída).

        ``manter_feitos=False`` (execução completa) zera a lista, para
        um ``--resume`` depois só considerar o que ESTA execução fez.
        """
        with self._trava:
            if not manter_feitos:
                self.arquivos = {}
                self.tentados = set()
            self.completo = False
            self.conhecido = True
            self._anexar({"op": "start", "keep": bool(manter_feitos)})

    def marcar(self, caminho: str) -> None:
        assinatura = _assinatura(caminho)
        if assinatura is None:
            return
        with self._trava:
            self.arquivos[self._chave(caminho)] = assinatura
            self.tentados.discard(self._chave(caminho))
            self._anexar({"op": "mark", "key": self._chave(caminho), "sig": assinatura})
            if self._linhas_diario > max(_COMPACTAR_MINIMO, 2 * len(self.arquivos)):
                self._compactar()

    def marcar_tentado(self, caminho: str) -> None:
        """Tentativa sem conclusão: fila anda, retry fica, feito cai."""
        with self._trava:
            chave = self._chave(caminho)
            ja_tentado = chave in self.tentados
            tinha_feito = self.arquivos.pop(chave, None) is not None
            self.tentados.add(chave)
            self.conhecido = True
            if not ja_tentado or tinha_feito:
                self._anexar({"op": "tentar", "key": chave})

    def terminar(self) -> None:
        with self._trava:
            self.completo = True
            self.conhecido = True
            self._anexar({"op": "finish"})
            self._compactar()

    def _compactar(self) -> None:
        payload = {
            "version": VERSION,
            "root": self.raiz,
            "mode": self.modo,
            "complete": self.completo,
            "seq": self._seq,
            "files": self.arquivos,
            "tentados": sorted(self.tentados),
        }
        try:
            _gravar_atomico(self.caminho_estado, json.dumps(payload, ensure_ascii=False))
        except OSError as exc:
            logger.warning("Não foi possível salvar o progresso retroativo: %s", exc)
            return  # diário intacto: nada se perde
        self._seq_snapshot = self._seq
        try:
            with open(self.caminho_diario, "w", encoding="utf-8"):
                pass
            self._linhas_diario = 0
        except OSError:
            pass
