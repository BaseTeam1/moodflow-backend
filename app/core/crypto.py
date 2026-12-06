"""AES-256-GCM encryption for user notes and chat content.

Stored format: nonce (12 bytes) || ciphertext || GCM tag (16 bytes), in a single BYTEA column.
`aad` (associated data) binds a ciphertext to its owner: pass the user's UUID bytes, so a value
copied into another user's row fails to decrypt.
"""
import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

NONCE_SIZE = 12
TAG_SIZE = 16

_aesgcm = AESGCM(base64.b64decode(settings.ENCRYPTION_KEY))


class DecryptionError(Exception):
    """Ciphertext is corrupted, was encrypted with another key, or belongs to another owner."""


def encrypt_bytes(data: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_SIZE)
    return nonce + _aesgcm.encrypt(nonce, data, aad)


def decrypt_bytes(blob: bytes, aad: bytes) -> bytes:
    if len(blob) < NONCE_SIZE + TAG_SIZE:
        raise DecryptionError("Ciphertext is too short.")
    try:
        return _aesgcm.decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], aad)
    except InvalidTag as e:
        raise DecryptionError("Unable to decrypt value.") from e


def encrypt(plaintext: str, aad: bytes) -> bytes:
    return encrypt_bytes(plaintext.encode("utf-8"), aad)


def decrypt(blob: bytes, aad: bytes) -> str:
    try:
        return decrypt_bytes(blob, aad).decode("utf-8")
    except UnicodeDecodeError as e:
        raise DecryptionError("Unable to decrypt value.") from e
