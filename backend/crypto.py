"""Encrypting small secrets: stored AniList tokens, and the "state" of the connection flow (#37).

Both use Fernet (from the `cryptography` library): it encrypts a short text with one key and signs
it, so a changed or forged value is rejected, and it records when the value was made, so it can be
given a maximum age. The key is TOKEN_ENCRYPTION_KEY, a secret that lives in Render's settings and
in backend/.env, never in Git. A leaked database alone doesn't reveal the tokens without it.

Make a key once with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

import os

from cryptography.fernet import Fernet, InvalidToken


class EncryptionNotConfigured(Exception):
    """TOKEN_ENCRYPTION_KEY is missing or isn't a valid Fernet key."""


def _fernet() -> Fernet:
    # Read at the moment of use (not at import), so tests and a changed setting take effect.
    key = os.getenv("TOKEN_ENCRYPTION_KEY", "")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as error:
        raise EncryptionNotConfigured("TOKEN_ENCRYPTION_KEY is missing or invalid") from error


def encrypt(text: str, purpose: str) -> str:
    """Encrypt `text`. The purpose is sealed inside, so a value made for one job (say, the flow's
    state) can't be accepted for another (say, a stored token) even though the key is the same."""
    return _fernet().encrypt(f"{purpose}:{text}".encode()).decode()


def decrypt(value: str, purpose: str, max_age_seconds: int | None = None) -> str | None:
    """The original text, or None if the value was altered, was made with another key or for
    another purpose, or is older than max_age_seconds."""
    try:
        plain = _fernet().decrypt(value.encode(), ttl=max_age_seconds).decode()
    except (InvalidToken, ValueError):
        return None
    prefix = f"{purpose}:"
    return plain[len(prefix):] if plain.startswith(prefix) else None
