"""Phase 2: signed transfer links (minting + token)."""
import hashlib
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.transfer import token as transfer_token
from app.transfer import mint as transfer_mint
from app.core import fsops


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("ZAGENT_INTERNAL_TOKEN", "x" * 40)
    monkeypatch.setenv("ZAGENT_DEVICE_ID", "dev")
    monkeypatch.setenv("ZAGENT_INSTALLATION_ID", "inst")
    monkeypatch.setenv("ZAGENT_FILES_ENGINE_ROOT", str(tmp_path / "engine"))
    monkeypatch.setenv("ZAGENT_FILES_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("ZAGENT_FILES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ZAGENT_FILES_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("ZAGENT_FILES_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ZAGENT_FILES_BACKUP_ROOT", str(tmp_path / "backup"))
    monkeypatch.setenv("ZAGENT_FILES_UPDATE_STATE_ROOT", str(tmp_path / "upd"))
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "settings.json").write_text('{"host":"127.0.0.1","port":8011,"secret_names":[".env"],"public_base_url":"https://zagent.ikbalzohr.web.id"}', encoding="utf-8")
    (cfg / "profiles.json").write_text('{"schema_version":"2.0","active_profile":"A","profiles":[]}', encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    profile = {"name": "A", "root": str(root), "mode": "read-write", "execution": "disabled", "enabled": True, "authorized_by_user": True}
    monkeypatch.setattr(fsops, "resolve", lambda path, profile=None: (root / path).resolve())
    monkeypatch.setattr(fsops, "rel", lambda p, profile=None: Path(p).name)
    monkeypatch.setattr(fsops, "require_write", lambda profile=None: None)
    monkeypatch.setattr(fsops, "guard_no_links", lambda p: None)
    monkeypatch.setattr(fsops, "guard_secret", lambda p: None)
    monkeypatch.setattr(fsops, "guard_subtree", lambda p, profile=None: None)
    monkeypatch.setattr(fsops, "guard_private_profile_target", lambda p: None)
    monkeypatch.setattr(fsops, "backup_before_overwrite", lambda p, reason=None: None)
    import app.transfer.mint as _mint
    monkeypatch.setattr(_mint, "active_profile", lambda: profile)
    yield


def test_token_roundtrip(tmp_path):
    payload = transfer_token.new_token_payload("download", "A", "file.bin", "a" * 64, 123)
    signed = transfer_token.mint_token(payload)
    assert "." in signed
    raw_b64, sig_b64 = signed.split(".", 1)
    import base64, hmac as _hmac
    raw = base64.urlsafe_b64decode(raw_b64 + "=" * ((-len(raw_b64)) % 4))
    sig = base64.urlsafe_b64decode(sig_b64 + "=" * ((-len(sig_b64)) % 4))
    expected = _hmac.new(transfer_token.transfer_signing_key(), raw, hashlib.sha256).digest()
    assert _hmac.compare_digest(expected, sig)
    import json as _json
    decoded = _json.loads(raw.decode("utf-8"))
    assert decoded["op"] == "download"
    assert decoded["profile_id"] == "A"
    assert decoded["exp"] - decoded["iat"] == 900


def test_token_key_is_derived_not_raw():
    key = transfer_token.transfer_signing_key()
    assert key != ("x" * 40).encode("utf-8")
    assert len(key) == 32


def test_create_download_link(tmp_path):
    data = bytes(range(256)) * 10
    f = tmp_path / "root" / "file.bin"
    f.write_bytes(data)
    result = transfer_mint.create_download_link("file.bin")
    assert result["url"].startswith("https://zagent.ikbalzohr.web.id/broker/files/download?token=")
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    assert result["bytes"] == len(data)
    assert result["profile_id"] == "A"


def test_create_download_link_missing_file(tmp_path):
    with pytest.raises(Exception):
        transfer_mint.create_download_link("nope.bin")


def test_create_upload_link(tmp_path):
    sha = hashlib.sha256(b"hello").hexdigest()
    result = transfer_mint.create_upload_link("up.bin", sha, 1000)
    assert result["url"].startswith("https://zagent.ikbalzohr.web.id/broker/files/upload?token=")
    assert result["sha256"] == sha
    assert result["max_bytes"] == 1000


def test_create_upload_link_bad_sha(tmp_path):
    with pytest.raises(ValueError):
        transfer_mint.create_upload_link("up.bin", "zz", 1000)
