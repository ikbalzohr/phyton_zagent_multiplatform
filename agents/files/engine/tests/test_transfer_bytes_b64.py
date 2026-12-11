"""Binary transfer: files_write_bytes_b64, chunked upload, read_bytes_b64 offset."""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

import pytest

from app.core import fsops


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    approved = tmp_path / "approved"
    approved.mkdir()

    def scoped(path, profile=None):
        requested = Path(str(path))
        candidate = (requested if requested.is_absolute() else approved / requested).resolve()
        if candidate != approved and approved not in candidate.parents:
            raise PermissionError("OUTSIDE_PROFILE")
        return candidate

    monkeypatch.setattr(fsops, "resolve", scoped)
    monkeypatch.setattr(fsops, "root", lambda: approved)
    monkeypatch.setattr(fsops, "rel", lambda path, profile=None: str(Path(path).resolve().relative_to(approved)))
    monkeypatch.setattr(fsops, "require_write", lambda profile=None: {"name": "test", "mode": "read-write"})
    monkeypatch.setattr(fsops, "guard_no_links", lambda path: None)
    monkeypatch.setattr(fsops, "guard_secret", lambda path: None)
    monkeypatch.setattr(fsops, "guard_subtree", lambda path, allow_internal=False: None)
    monkeypatch.setattr(fsops, "guard_private_profile_target", lambda path: None)
    monkeypatch.setattr(fsops, "backup_before_overwrite", lambda path, reason: None)
    return approved


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_write_bytes_b64_round_trip(workspace):
    data = bytes(range(256)) * 40
    out = fsops.write_bytes_b64("blob.bin", _b64(data))
    assert out["bytes"] == len(data)
    assert out["sha256"] == _sha(data)
    back = fsops.read_bytes_b64("blob.bin")
    assert back["bytes"] == len(data)
    assert base64.b64decode(back["content_b64"]) == data
    assert back["total_bytes"] == len(data)
    assert back["offset"] == 0


def test_write_bytes_b64_invalid_base64_rejected(workspace):
    with pytest.raises(ValueError):
        fsops.write_bytes_b64("bad.bin", "!!!not-base64!!!")
    assert not (workspace / "bad.bin").exists()


def test_write_bytes_b64_expected_sha256_mismatch_rejected(workspace):
    fsops.write_bytes_b64("v.bin", _b64(b"v1"))
    with pytest.raises(ValueError):
        fsops.write_bytes_b64("v.bin", _b64(b"v2"), expected_sha256="0" * 64)
    assert (workspace / "v.bin").read_bytes() == b"v1"


def test_read_bytes_b64_offset_and_length(workspace):
    data = bytes(range(256)) * 4
    fsops.write_bytes_b64("s.bin", _b64(data))
    first = fsops.read_bytes_b64("s.bin", offset=0, length=100)
    assert first["bytes"] == 100
    assert first["total_bytes"] == len(data)
    assert base64.b64decode(first["content_b64"]) == data[:100]
    mid = fsops.read_bytes_b64("s.bin", offset=100, length=100)
    assert base64.b64decode(mid["content_b64"]) == data[100:200]
    tail = fsops.read_bytes_b64("s.bin", offset=1000)
    assert base64.b64decode(tail["content_b64"]) == data[1000:]
    with pytest.raises(ValueError):
        fsops.read_bytes_b64("s.bin", offset=len(data) + 1)
    with pytest.raises(ValueError):
        fsops.read_bytes_b64("s.bin", offset=0, length=len(data) + 1)


def test_chunked_upload_round_trip(workspace):
    data = os.urandom(2 * 1024 * 1024 + 512 * 1024)
    chunk_size = fsops._CHUNK_SIZE
    total = (len(data) + chunk_size - 1) // chunk_size
    assert total == 3
    init = fsops.write_bytes_b64_chunk("big.bin", "init", total_chunks=total, expected_sha256=_sha(data))
    upload_id = init["upload_id"]
    assert init["next_index"] == 0
    for idx in range(total):
        chunk = data[idx * chunk_size:(idx + 1) * chunk_size]
        out = fsops.write_bytes_b64_chunk("big.bin", "append", upload_id=upload_id, chunk_index=idx, chunk_b64=_b64(chunk))
        assert out["next_index"] == idx + 1
    done = fsops.write_bytes_b64_chunk("big.bin", "finalize", upload_id=upload_id)
    assert done["bytes"] == len(data)
    assert done["sha256"] == _sha(data)
    assert (workspace / "big.bin").read_bytes() == data


def test_chunked_upload_out_of_order_rejected(workspace):
    data = os.urandom(2 * 1024 * 1024 + 10)
    total = 3
    init = fsops.write_bytes_b64_chunk("o.bin", "init", total_chunks=total, expected_sha256=_sha(data))
    upload_id = init["upload_id"]
    with pytest.raises(ValueError):
        fsops.write_bytes_b64_chunk("o.bin", "append", upload_id=upload_id, chunk_index=1, chunk_b64=_b64(data[:10]))


def test_chunked_upload_wrong_final_hash_leaves_target_unchanged(workspace):
    fsops.write_bytes_b64("t.bin", _b64(b"original"))
    data = os.urandom(1024)
    chunk_size = fsops._CHUNK_SIZE
    total = 1
    init = fsops.write_bytes_b64_chunk("t.bin", "init", total_chunks=total, expected_sha256="f" * 64)
    upload_id = init["upload_id"]
    fsops.write_bytes_b64_chunk("t.bin", "append", upload_id=upload_id, chunk_index=0, chunk_b64=_b64(data))
    with pytest.raises(ValueError):
        fsops.write_bytes_b64_chunk("t.bin", "finalize", upload_id=upload_id)
    assert (workspace / "t.bin").read_bytes() == b"original"


def test_chunked_upload_abort_removes_part(workspace):
    data = os.urandom(100)
    init = fsops.write_bytes_b64_chunk("a.bin", "init", total_chunks=1, expected_sha256=_sha(data))
    upload_id = init["upload_id"]
    out = fsops.write_bytes_b64_chunk("a.bin", "abort", upload_id=upload_id)
    assert out["aborted"] is True
    assert not (workspace / "a.bin").exists()
    assert not list(workspace.glob("a.bin.part-*"))


def test_path_traversal_rejected(workspace):
    with pytest.raises(PermissionError):
        fsops.write_bytes_b64("../escape.bin", _b64(b"x"))
