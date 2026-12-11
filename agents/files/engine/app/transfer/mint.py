"""Mint signed transfer links (MCP tools call these).

Profile comes from the authenticated execution context (active profile),
never from a client-supplied argument."""
from __future__ import annotations

import json
from typing import Any, Dict

from app.core import fsops
from app.profiles.manager import active_profile
from app.transfer import token as transfer_token


def public_base_url() -> str:
    from app.paths import CONFIG_DIR
    try:
        settings = json.loads((CONFIG_DIR / "settings.json").read_text(encoding="utf-8"))
    except Exception:
        settings = {}
    base = str(settings.get("public_base_url") or "https://zagent.ikbalzohr.web.id").rstrip("/")
    return base


def create_download_link(path: str) -> Dict[str, Any]:
    profile = active_profile()
    target = fsops.resolve(path, profile)
    fsops.guard_secret(target)
    fsops.guard_no_links(target)
    if not target.is_file():
        raise ValueError("Path bukan file.")
    sha = fsops.sha256_file(target)
    size = target.stat().st_size
    rel_path = fsops.rel(target, profile)
    payload = transfer_token.new_token_payload(
        "download", profile["name"], rel_path, sha, size
    )
    signed = transfer_token.mint_token(payload)
    url = public_base_url() + "/broker/files/download?token=" + signed
    return {
        "url": url,
        "profile_id": profile["name"],
        "path": rel_path,
        "sha256": sha,
        "bytes": size,
        "expires_at": payload["exp"],
    }


def create_upload_link(path: str, expected_sha256: str, max_bytes: int) -> Dict[str, Any]:
    profile = active_profile()
    fsops.require_write(profile)
    if not expected_sha256 or len(str(expected_sha256)) != 64:
        raise ValueError("expected_sha256 harus 64 hex.")
    max_bytes = int(max_bytes)
    if max_bytes < 1:
        raise ValueError("max_bytes harus >= 1.")
    target = fsops.resolve(path, profile)
    fsops.guard_secret(target)
    rel_path = fsops.rel(target, profile)
    payload = transfer_token.new_token_payload(
        "upload", profile["name"], rel_path, str(expected_sha256).lower(), max_bytes
    )
    signed = transfer_token.mint_token(payload)
    url = public_base_url() + "/broker/files/upload?token=" + signed
    return {
        "url": url,
        "profile_id": profile["name"],
        "path": rel_path,
        "sha256": str(expected_sha256).lower(),
        "max_bytes": max_bytes,
        "expires_at": payload["exp"],
    }
