"""Adoção do diário de erros do ultra-core (#100), com shim.

Com núcleo novo, ``diario()`` devolve o ``DiarioErros``
compartilhado (``diario_erros.json`` ao lado do
``apple_cover_erros.json`` intacto; ``ULTRA_DIARIO_ERROS=off``
desliga). Com o núcleo antigo instalado (0.10.6, sem o módulo),
devolve um diário nulo: capa/letra/download seguem iguais, sem
aprender -- nunca quebra por versão do núcleo.

Uso: ``decisao`` antes de repetir fonte que já falhou,
``registrar_falha``/``registrar_sucesso``/``registrar_fallback``
depois, ``ordenar_fontes`` sem rebaixar qualidade. Motivos são
sanitizados pelo núcleo; aqui nunca entra segredo/URL assinada.
"""

from __future__ import annotations

import importlib
from typing import Any


class _DiarioNulo:
    """Mesma superfície, sem efeito (núcleo antigo)."""

    def decisao(self, operacao: str, fonte: str, chave: str, **_kw: Any) -> Any:
        class _Decisao:
            pular = False

        return _Decisao()

    def ordenar_fontes(self, operacao: str, fontes: Any, chave: str) -> list[str]:
        return list(fontes)

    def registrar_falha(self, *_a: Any, **_kw: Any) -> bool:
        return False

    def registrar_sucesso(self, *_a: Any, **_kw: Any) -> bool:
        return False

    def registrar_fallback(self, *_a: Any, **_kw: Any) -> bool:
        return False


_diario: Any = None
_tentou = False


def diario() -> Any:
    """Diário compartilhado do núcleo, ou o nulo no núcleo antigo."""
    global _diario, _tentou
    if not _tentou:
        _tentou = True
        try:
            # Dinâmico para manter compatibilidade com núcleos sem o módulo.
            modulo = importlib.import_module("ultra_core.diario_erros")

            from deezer_dl.configuracao.settings import pasta_config_padrao

            _diario = modulo.diario_compartilhado(pasta_config_padrao)
        except Exception:
            _diario = _DiarioNulo()
    return _diario


def chave(*partes: Any) -> str:
    """Chave segura do núcleo; no antigo, junção simples sem segredo."""
    try:
        modulo = importlib.import_module("ultra_core.diario_erros")

        return str(modulo.chave_segura(*partes))
    except Exception:
        return "|".join(str(p or "").strip().lower() for p in partes)


def reiniciar() -> None:
    """Esquece o diário cacheado (testes; troca de pasta/env)."""
    global _diario, _tentou
    _diario = None
    _tentou = False
    try:
        modulo = importlib.import_module("ultra_core.diario_erros")

        modulo.reiniciar_diarios_compartilhados()
    except Exception:
        pass
