"""Signed file transfer broker routes (public, token-authenticated).

GET  /broker/files/download?token=... -> streams file bytes from Files engine.
POST /broker/files/upload?token=...   -> streams request body to Files engine.

Auth is the signed token in the URL (not OAuth). The Router validates the
token (HMAC + expiry + single-use jti) then proxies to the Files engine
internal /transfer/* routes with the internal token. No OAuth state is
required on these paths (middleware leaves them alone); the route handler
is the only auth gate."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlunsplit

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from .access import AuthorizationError
from .identity import internal_token

TRANSFER_DOMAIN = "zagent.transfer.v1"
TOKEN_TTL_SECONDS = 900
MAX_NONCES = 4096


def transfer_signing_key() -> bytes:
    token = internal_token()
    return hmac.new(token.encode("utf-8"), TRANSFER_DOMAIN.encode("utf-8"), hashlib.sha256).digest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError("INVALID_BASE64URL")
    raw = base64.b64decode(text + "=" * ((-len(text)) % 4), altchars=b"-_", validate=True)
    if b64(raw) != text:
        raise ValueError("INVALID_BASE64URL")
    return raw


def _claim_jti(runtime_dir: Path, jti: str) -> None:
    """Persistent single-use claim; a restart never reaccepts a used token."""
    directory = runtime_dir / "transfer_nonces"
    directory.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in directory.iterdir()) >= MAX_NONCES:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    nonce_path = directory / (hashlib.sha256(jti.encode("ascii")).hexdigest() + ".nonce")
    try:
        with nonce_path.open("xb") as stream:
            stream.write(b"1")
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)


def verify_token(token: str, runtime_dir: Path) -> dict:
    if not isinstance(token, str) or "." not in token:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    payload_b64, sig_b64 = token.split(".", 1)
    try:
        raw = unb64(payload_b64)
        sig = unb64(sig_b64)
    except ValueError:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    expected = hmac.new(transfer_signing_key(), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, sig):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload, dict):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    required = {"v", "op", "profile_id", "path", "iat", "exp", "jti", "sha256", "max_bytes"}
    if set(payload) != required:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if payload.get("v") != 1 or payload.get("op") not in ("download", "upload"):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload.get("profile_id"), str) or not payload["profile_id"]:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload.get("path"), str) or not payload["path"] or ".." in Path(payload["path"]).parts:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload.get("jti"), str) or not re.fullmatch(r"[0-9a-f]{32}", payload["jti"]):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", payload["sha256"]):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not isinstance(payload.get("max_bytes"), int) or isinstance(payload.get("max_bytes"), bool) or payload["max_bytes"] < 1:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    now = int(time.time())
    iat = payload.get("iat")
    exp = payload.get("exp")
    if not isinstance(iat, int) or isinstance(iat, bool) or not isinstance(exp, int) or isinstance(exp, bool):
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    if not iat <= now < exp <= iat + TOKEN_TTL_SECONDS:
        raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
    _claim_jti(runtime_dir, payload["jti"])
    return payload


class RouterTransfer:
    def __init__(self, server):
        self.s = server
        self._runtime = getattr(server, "_runtime", Path(__file__).resolve().parents[1] / "runtime")

    def _files_state(self):
        s = self.s
        candidates = [v for v in s.registry.enabled_states() if v.service["id"] in {"zagent_files", "zagent_files_v3"}]
        if len(candidates) != 1:
            raise AuthorizationError("TRANSFER_NOT_READY", 503)
        state = candidates[0]
        from urllib.parse import urlparse
        p = urlparse(state.service["url"])
        if p.scheme != "http" or p.hostname not in {"127.0.0.1", "127.0.0.3", "::1"} or p.username or p.password or p.query or p.fragment:
            raise AuthorizationError("TRANSFER_NOT_READY", 503)
        return state, urlunsplit((p.scheme, p.netloc, "", "", ""))

    def _files_target(self, base: str, path: str) -> str:
        return base.rstrip("/") + path


def install_routes(server):
    route = RouterTransfer(server)
    app = server.app
    runtime_dir = route._runtime

    @app.get("/broker/files/download")
    async def broker_files_download(request: Request):
        try:
            token = request.query_params.get("token", "")
            payload = verify_token(token, runtime_dir)
            if payload["op"] != "download":
                raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
            state, base = route._files_state()
            target = route._files_target(base, "/transfer/download")
            client = server.registry._client(state)
            body = {"profile_id": payload["profile_id"], "path": payload["path"], "sha256": payload["sha256"]}
            async with client.stream("POST", target, json=body, headers={"X-Zagent-Internal-Token": internal_token(), "Content-Type": "application/json"}, timeout=120, follow_redirects=False) as resp:
                if resp.status_code != 200:
                    raise AuthorizationError("TRANSFER_REQUEST_DENIED", 403)
                headers = {"Cache-Control": "no-store"}
                if resp.headers.get("content-disposition"):
                    headers["Content-Disposition"] = resp.headers["content-disposition"]
                if resp.headers.get("content-length"):
                    headers["Content-Length"] = resp.headers["content-length"]
                async def _gen():
                    async for chunk in resp.aiter_bytes(1024 * 1024):
                        yield chunk
                return StreamingResponse(_gen(), media_type="application/octet-stream", headers=headers)
        except AuthorizationError as exc:
            return JSONResponse({"error": {"code": exc.code if hasattr(exc, "code") else "TRANSFER_TOKEN_DENIED"}}, status_code=getattr(exc, "status", 403))
        except Exception:
            return JSONResponse({"error": {"code": "TRANSFER_REQUEST_DENIED"}}, status_code=403)

    @app.post("/broker/files/upload")
    async def broker_files_upload(request: Request):
        try:
            token = request.query_params.get("token", "")
            payload = verify_token(token, runtime_dir)
            if payload["op"] != "upload":
                raise AuthorizationError("TRANSFER_TOKEN_DENIED", 403)
            state, base = route._files_state()
            target = route._files_target(base, "/transfer/upload")
            client = server.registry._client(state)
            headers = {
                "X-Zagent-Internal-Token": internal_token(),
                "X-Transfer-Profile": payload["profile_id"],
                "X-Transfer-Path": payload["path"],
                "X-Transfer-Sha256": payload["sha256"],
                "X-Transfer-Max-Bytes": str(payload["max_bytes"]),
                "X-Transfer-Upload-Id": payload["jti"],
                "Content-Type": "application/octet-stream",
            }
            async with client.stream("POST", target, content=request.stream(), headers=headers, timeout=120, follow_redirects=False) as resp:
                data = bytearray()
                async for chunk in resp.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 1024 * 1024:
                        raise AuthorizationError("TRANSFER_REQUEST_DENIED", 403)
                if resp.status_code != 200:
                    try:
                        err = json.loads(bytes(data).decode("utf-8"))
                        code = err.get("error", "TRANSFER_REQUEST_DENIED")
                    except Exception:
                        code = "TRANSFER_REQUEST_DENIED"
                    status = 400 if code in ("TRANSFER_TOO_LARGE", "TRANSFER_SHA_MISMATCH") else 403
                    return JSONResponse({"error": code}, status_code=status)
                try:
                    result = json.loads(bytes(data).decode("utf-8"))
                except Exception:
                    raise AuthorizationError("TRANSFER_REQUEST_DENIED", 403)
                return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except AuthorizationError as exc:
            return JSONResponse({"error": {"code": exc.code if hasattr(exc, "code") else "TRANSFER_TOKEN_DENIED"}}, status_code=getattr(exc, "status", 403))
        except Exception:
            return JSONResponse({"error": {"code": "TRANSFER_REQUEST_DENIED"}}, status_code=403)
