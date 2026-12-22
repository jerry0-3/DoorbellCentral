"""Cryptographic helpers for password hashing, API token hashing, and Admin JWTs."""

import hashlib
import hmac
import secrets
import time
from typing import Optional

import jwt

PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def hash_password(password: str) -> str:
    """Hashes an admin password with scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    n, r, p = 16384, 8, 1
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32
    )
    return f"scrypt${n}${r}${p}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifies a plaintext password against a stored scrypt hash in constant time."""
    try:
        scheme, n_s, r_s, p_s, salt_hex, derived_hex = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(derived_hex)
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


def hash_token(token: str) -> str:
    """Computes SHA-256 hex digest of a high-entropy token (device token or gate secret)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token_hash(token: str, expected_hash: str) -> bool:
    """Constant-time check between a raw token and its stored SHA-256 hash."""
    return hmac.compare_digest(hash_token(token), expected_hash)


def generate_secret_token(nbytes: int = 32) -> str:
    """Generates a cryptographically secure URL-safe random token."""
    return secrets.token_urlsafe(nbytes)


def generate_pairing_code() -> str:
    """Generates a human-friendly one-time pairing code (e.g. 'ABCD-EFGH')."""
    part1 = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(4))
    return f"{part1}-{part2}"


def normalize_pairing_code(code: str) -> str:
    """Normalizes user-entered pairing code (uppercase, stripped, formatted XXXX-XXXX)."""
    cleaned = "".join(ch for ch in code.upper() if ch.isalnum())
    if len(cleaned) == 8:
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return code.strip().upper()


def create_admin_jwt(secret: str, ttl_hours: int = 168) -> str:
    """Issues an HS256 JWT for an authenticated Admin Panel session."""
    now = int(time.time())
    payload = {
        "sub": "admin",
        "role": "admin",
        "iat": now,
        "exp": now + int(ttl_hours * 3600),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_admin_jwt(token: Optional[str], secret: str) -> bool:
    """Validates an Admin Panel JWT token."""
    if not token:
        return False
    try:
        decoded = jwt.decode(token, secret, algorithms=["HS256"])
        return decoded.get("role") == "admin"
    except jwt.PyJWTError:
        return False
