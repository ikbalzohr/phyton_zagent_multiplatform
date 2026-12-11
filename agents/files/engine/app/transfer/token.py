"""Signed transfer tokens (HMAC-SHA256, canonical JSON, base64url).

Shared by the minting MCP tools (Files engine) and the serving routes.
The Router has an identical derivation; the key is never the raw internal
token, it is domain-separated from it."""
from __future__ import annotations

import hashlib
import hmac
import os
import time
import uuid

from app.allowlist import protocol as p

TRANSFER_DOMAIN = "zagent.transfer.v1"
TOKEN_TTL_SECONDS = 900


def transfer_signing_key() -> bytes:
    token = os.environ.get("ZAGENT_INTERNAL_TOKEN", "")
    if len(token) < 32 or any(ch.isspace() for ch in token):
        raise PermissionError("TRANSFER_NOT_CONFIGURED")
    return hmac.new(token.encode("utf-8"), TRANSFER_DOMAIN.encode("utf-8"), hashlib.sha256).digest()


def mint_token(payload: dict) -> str:
    raw = p.canonical(payload)
    sig = hmac.new(transfer_signing_key(), raw, hashlib.sha256).digest()
    return p.b64(raw) + "." + p.b64(sig)


def new_token_payload(op: str, profile_id: str, path: str, sha256: str, max_bytes: int) -> dict:
    now = int(time.time())
    return {
        "v": 1,
        "op": op,
        "profile_id": profile_id,
        "path": path,
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
        "jti": uuid.uuid4().hex,
        "sha256": sha256,
        "max_bytes": int(max_bytes),
    }
