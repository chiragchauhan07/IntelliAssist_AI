import os
from http.client import HTTPException as NetworkError
from http.client import HTTPSConnection

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from psycopg import Connection

from app.config import settings
from app.llm.gemini import PRIMARY_MODEL


def _cipher() -> AESGCM:
    try:
        return AESGCM(bytes.fromhex(settings.key_encryption_secret))
    except ValueError:
        raise HTTPException(503, "Personal key storage is unavailable.") from None


def check_key(key: str) -> None:
    # Verify model access without sending a document or generating an answer.
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(422, "Paste a valid Gemini API key.")
    client = HTTPSConnection("generativelanguage.googleapis.com", timeout=10)
    try:
        client.request(
            "GET", f"/v1beta/models/{PRIMARY_MODEL}", headers={"x-goog-api-key": key}
        )
        status = client.getresponse().status
    except (OSError, NetworkError):
        raise HTTPException(503, "Could not verify the key. Try again.") from None
    finally:
        client.close()
    if status in (400, 401, 403):
        raise HTTPException(
            422, "Google rejected the key. Check the key and its access."
        )
    if status != 200:
        raise HTTPException(503, "Google could not verify the key. Try again later.")


def save_key(db: Connection, user: str, key: str) -> None:
    nonce = os.urandom(12)
    # A ciphertext copied to a different account must fail authentication.
    sealed = nonce + _cipher().encrypt(nonce, key.encode(), user.encode())
    db.execute(
        "INSERT INTO gemini_keys VALUES (%s,%s) ON CONFLICT (user_id) "
        "DO UPDATE SET encrypted_key=excluded.encrypted_key",
        (user, sealed),
    )


def load_key(db: Connection, user: str) -> str | None:
    row = db.execute(
        "SELECT encrypted_key FROM gemini_keys WHERE user_id=%s", (user,)
    ).fetchone()
    if not row:
        return None
    sealed = row[0]
    try:
        return _cipher().decrypt(sealed[:12], sealed[12:], user.encode()).decode()
    except InvalidTag:
        raise HTTPException(503, "Replace your Gemini key in Settings.") from None
