"""Internal file transfer routes (Router-only). Loopback + internal token.

Co-hosted on the Files engine listener via mcp.custom_route, like the
allowlist routes. These are NOT MCP tools and never appear in the catalog.
Byte streaming only; no base64, no 1 MB body cap.
"""
from __future__ import annotations

import hashlib
import logging

logger = logging.getLogger(__name__)
import hmac
import json
import os
from pathlib import Path

from starlette.responses import JSONResponse, StreamingResponse

from app.core import fsops

CHUNK = 1024 * 1024


def _internal(request):
    if not request.client or request.client.host not in ("127.0.0.1", "127.0.0.3", "::1"):
        raise PermissionError("TRANSFER_REQUEST_DENIED")
    expected = os.environ.get("ZAGENT_INTERNAL_TOKEN", "")
    actual = request.headers.get("x-zagent-internal-token", "")
    if not expected or not hmac.compare_digest(expected, actual):
        raise PermissionError("TRANSFER_REQUEST_DENIED")


def _profile(profile_id):
    from app.profiles.manager import get_profile
    profile = get_profile(profile_id)
    if not profile or profile.get("enabled") is not True or profile.get("authorized_by_user") is not True:
        raise PermissionError("TRANSFER_PROFILE_NOT_APPROVED")
    return profile


def _read_json_body(request, raw: bytes):
    if len(raw) > 1024 * 1024:
        raise PermissionError("TRANSFER_REQUEST_DENIED")
    try:
        body = json.loads(raw.decode("utf-8"))
    except Exception:
        raise PermissionError("TRANSFER_REQUEST_DENIED")
    if not isinstance(body, dict):
        raise PermissionError("TRANSFER_REQUEST_DENIED")
    return body


def _file_chunks(path: Path):
    with path.open("rb") as f:
        while True:
            data = f.read(CHUNK)
            if not data:
                break
            yield data


def register_routes(mcp):
    """Same Core-owned listener, explicit loopback+internal token on EVERY route."""

    @mcp.custom_route("/transfer/download", methods=["POST"], include_in_schema=False)
    async def download(request):
        try:
            _internal(request)
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 1024 * 1024:
                    raise PermissionError("TRANSFER_REQUEST_DENIED")
            body = _read_json_body(request, bytes(raw))
            profile = _profile(str(body.get("profile_id", "")))
            rel_path = str(body.get("path", ""))
            if not rel_path or ".." in Path(rel_path).parts:
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            target = fsops.resolve(rel_path, profile)
            fsops.guard_secret(target)
            fsops.guard_no_links(target)
            if not target.is_file():
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            expected_sha = str(body.get("sha256", "")).lower()
            if expected_sha:
                actual_sha = fsops.sha256_file(target)
                if actual_sha.lower() != expected_sha:
                    raise PermissionError("TRANSFER_REQUEST_DENIED")
            size = target.stat().st_size
            filename = target.name
            return StreamingResponse(
                _file_chunks(target),
                media_type="application/octet-stream",
                headers={
                    "Content-Length": str(size),
                    "Content-Disposition": 'attachment; filename="' + filename.replace('"', "") + '"',
                    "Cache-Control": "no-store",
                },
            )
        except Exception:
            logger.exception("transfer download failed")
            return JSONResponse({"error": "TRANSFER_REQUEST_DENIED"}, status_code=403)

    @mcp.custom_route("/transfer/upload", methods=["POST"], include_in_schema=False)
    async def upload(request):
        try:
            _internal(request)
            profile = _profile(request.headers.get("x-transfer-profile", ""))
            rel_path = request.headers.get("x-transfer-path", "")
            expected_sha = request.headers.get("x-transfer-sha256", "").lower()
            max_bytes_raw = request.headers.get("x-transfer-max-bytes", "")
            upload_id = request.headers.get("x-transfer-upload-id", "")
            if not rel_path or ".." in Path(rel_path).parts or not expected_sha or not max_bytes_raw or not upload_id:
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            import re as _re
            if not _re.fullmatch(r"[0-9a-f]{32}", upload_id):
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            try:
                max_bytes = int(max_bytes_raw)
            except ValueError:
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            if max_bytes < 1:
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            if profile.get("mode") != "read-write":
                raise PermissionError("TRANSFER_REQUEST_DENIED")
            target = fsops.resolve(rel_path, profile)
            fsops.guard_secret(target)
            part = target.parent / (target.name + ".part-" + upload_id)
            fsops.guard_no_links(part)
            target.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            written = 0
            with part.open("wb") as out:
                async for chunk in request.stream():
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError("TRANSFER_TOO_LARGE")
                    hasher.update(chunk)
                    out.write(chunk)
            actual_sha = hasher.hexdigest()
            if actual_sha.lower() != expected_sha:
                try:
                    part.unlink(missing_ok=True)
                except Exception:
                    pass
                raise ValueError("TRANSFER_SHA_MISMATCH")
            raw = part.read_bytes()
            backup_id = fsops.backup_before_overwrite(target, "pre_transfer_upload")
            target.parent.mkdir(parents=True, exist_ok=True)
            fsops._atomic_write(target, raw)
            try:
                part.unlink(missing_ok=True)
            except Exception:
                pass
            return JSONResponse(
                {"path": fsops.rel(target, profile), "bytes": len(raw), "sha256": fsops.sha256_bytes(raw), "backup_id": backup_id},
                headers={"Cache-Control": "no-store"},
            )
        except ValueError as exc:
            code = str(exc)
            if code in ("TRANSFER_TOO_LARGE", "TRANSFER_SHA_MISMATCH"):
                return JSONResponse({"error": code}, status_code=400)
            return JSONResponse({"error": "TRANSFER_REQUEST_DENIED"}, status_code=403)
        except Exception:
            logger.exception("transfer upload failed")
            return JSONResponse({"error": "TRANSFER_REQUEST_DENIED"}, status_code=403)
