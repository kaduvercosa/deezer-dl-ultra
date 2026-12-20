"""Exceções do deezer-dl-ultra, em pt-BR e sem traceback cru na tela."""


class DeezerUltraError(Exception):
    """Erro esperado do programa (mostrado sem traceback)."""


class ConfigError(DeezerUltraError):
    """Configuração inválida ou pasta inutilizável."""


class AuthError(DeezerUltraError):
    """Login ausente, expirado ou recusado."""


class NaoVerificadoError(DeezerUltraError):
    """Caminho sem endpoint/campo verificado na API pública oficial."""


class StreamProtegidoError(DeezerUltraError):
    """Stream completo protegido: sem descriptografia neste programa."""


class DownloadError(DeezerUltraError):
    """Falha de um item do lote (não derruba os vizinhos)."""
