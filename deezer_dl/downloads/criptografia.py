"""Descriptografia Blowfish-CBC em faixas (BF_CBC_STRIPE) do Deezer.

Mesmo desenho do extra opcional ``crypto`` do ``qobuz-dl-ultra``: o módulo
sempre importa sem erro (inclusive no iPhone/a-Shell sem extensões C). O
backend é detectado em tempo de execução na seguinte ordem:

1. ``cryptography`` (C/OpenSSL, rápido — extra ``deezer-dl-ultra[crypto]``)
2. ``pycryptodome`` (``Crypto.Cipher.Blowfish``)
3. ``blowfish`` (Python puro, funciona no a-Shell sem compilação)

Se nenhum estiver instalado, ``descriptografar_bloco`` levanta
``StreamProtegidoError`` com instrução clara de instalação.

Formato ``BF_CBC_STRIPE`` (conforme ``jojo8356/Deezer-dl`` e clientes
abertos): em cada faixa de 6144 bytes (3 × 2048), apenas os primeiros
2048 bytes são cifrados com Blowfish-CBC (IV ``00 01 02 03 04 05 06 07``);
os 4096 bytes restantes vêm em claro.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Iterator
from typing import Callable

from deezer_dl.nucleo.exceptions import StreamProtegidoError

BLOCO_CRIPTO = 2048
TAMANHO_STRIPE = BLOCO_CRIPTO * 3  # 6144 bytes
IV_DEEZER = bytes(range(8))
_SECRET_PADRAO = b"g4el58wc0zvf9na1"
ENV_STREAM_SECRET = "DEEZER_DL_STREAM_SECRET"

_DecryptFn = Callable[[bytes, bytes], bytes]


def _segredo_stream() -> bytes:
    override = os.environ.get(ENV_STREAM_SECRET, "").strip()
    if override:
        bruto = override.encode("utf-8")
        if len(bruto) != 16:
            raise StreamProtegidoError(f"{ENV_STREAM_SECRET} deve ter exatamente 16 bytes")
        return bruto
    return _SECRET_PADRAO


def gerar_chave_blowfish(track_id: str, secret: bytes | None = None) -> bytes:
    """Deriva a chave Blowfish de 16 bytes a partir do ``SNG_ID`` da faixa."""
    if not track_id:
        raise StreamProtegidoError("track_id vazio ao derivar chave do stream")
    chave_base = _segredo_stream() if secret is None else secret
    if len(chave_base) != 16:
        raise StreamProtegidoError("chave base Blowfish inválida (esperados 16 bytes)")
    digest = hashlib.md5(str(track_id).encode("utf-8")).hexdigest().encode("ascii")
    return bytes(digest[i] ^ digest[i + 16] ^ chave_base[i] for i in range(16))


def _backend_cryptography() -> _DecryptFn | None:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, modes
    except ImportError:
        return None
    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
    except ImportError:
        try:
            from cryptography.hazmat.primitives.ciphers.algorithms import Blowfish
        except ImportError:
            return None

    def _decrypt(bloco: bytes, chave: bytes) -> bytes:
        decryptor = Cipher(Blowfish(chave), modes.CBC(IV_DEEZER)).decryptor()
        return decryptor.update(bloco) + decryptor.finalize()

    return _decrypt


def _backend_pycryptodome() -> _DecryptFn | None:
    try:
        from Crypto.Cipher import Blowfish as PyCryptoBlowfish  # type: ignore[import-not-found]
    except ImportError:
        return None

    def _decrypt(bloco: bytes, chave: bytes) -> bytes:
        cipher = PyCryptoBlowfish.new(chave, PyCryptoBlowfish.MODE_CBC, iv=IV_DEEZER)
        return bytes(cipher.decrypt(bloco))

    return _decrypt


def _backend_blowfish_puro() -> _DecryptFn | None:
    try:
        import blowfish  # type: ignore[import-not-found]
    except ImportError:
        return None

    def _decrypt(bloco: bytes, chave: bytes) -> bytes:
        cipher = blowfish.Cipher(chave)
        return b"".join(cipher.decrypt_cbc(bloco, IV_DEEZER))

    return _decrypt


def _resolver_backend() -> tuple[str, _DecryptFn | None]:
    for nome, fabrica in (
        ("cryptography", _backend_cryptography),
        ("pycryptodome", _backend_pycryptodome),
        ("blowfish", _backend_blowfish_puro),
    ):
        fn = fabrica()
        if fn is not None:
            return nome, fn
    return "", None


def backend_disponivel() -> str:
    """Nome do backend Blowfish disponível, ou string vazia."""
    nome, _fn = _resolver_backend()
    return nome


def exigir_backend() -> str:
    """Garante um backend disponível ou levanta erro claro de instalação."""
    nome = backend_disponivel()
    if not nome:
        raise StreamProtegidoError(
            "nenhum backend Blowfish instalado para descriptografar o stream do Deezer. "
            'Instale: pip install "deezer-dl-ultra[crypto]" '
            "(ou `pip install blowfish` no iPhone/a-Shell). "
            "Alternativa sem login: use --preview para a prévia oficial de 30s."
        )
    return nome


def descriptografar_bloco(bloco: bytes, chave: bytes) -> bytes:
    """Descriptografa um bloco múltiplo de 8 bytes com Blowfish-CBC."""
    if not bloco:
        return b""
    if len(bloco) % 8 != 0:
        raise StreamProtegidoError("bloco cifrado com tamanho inválido (não múltiplo de 8 bytes)")
    _nome, fn = _resolver_backend()
    if fn is None:
        exigir_backend()
        raise AssertionError("exigir_backend deveria ter levantado")
    return fn(bloco, chave)


def remover_padding_inicial(dados: bytes) -> bytes:
    """Remove bytes nulos de padding inicial, preservando contêineres MP4 (``ftyp``)."""
    if not dados or dados[0] != 0:
        return dados
    if len(dados) > 8 and dados[4:8] == b"ftyp":
        return dados
    dados_limpos = dados.lstrip(b"\x00")
    return dados_limpos if dados_limpos else dados


def descriptografar_stream(chunks: Iterable[bytes], chave: bytes) -> Iterator[bytes]:
    """Descriptografa em streaming um iterável de bytes no formato BF_CBC_STRIPE."""
    _nome, fn = _resolver_backend()
    if fn is None:
        exigir_backend()
        return

    buffer = bytearray()
    for pedaco in chunks:
        if not pedaco:
            continue
        buffer.extend(pedaco)
        while len(buffer) >= TAMANHO_STRIPE:
            stripe = bytes(buffer[:TAMANHO_STRIPE])
            del buffer[:TAMANHO_STRIPE]
            yield fn(stripe[:BLOCO_CRIPTO], chave) + stripe[BLOCO_CRIPTO:]

    if buffer:
        resto = bytes(buffer)
        if len(resto) >= BLOCO_CRIPTO:
            yield fn(resto[:BLOCO_CRIPTO], chave) + resto[BLOCO_CRIPTO:]
        else:
            yield resto


def descriptografar_bytes(
    dados: bytes,
    track_id: str,
    *,
    secret: bytes | None = None,
    remover_padding: bool = True,
) -> bytes:
    """Descriptografa um stream completo em memória (útil para testes e arquivos curtos)."""
    if not dados:
        return b""
    chave = gerar_chave_blowfish(track_id, secret=secret)
    saida = b"".join(descriptografar_stream([dados], chave))
    return remover_padding_inicial(saida) if remover_padding else saida
