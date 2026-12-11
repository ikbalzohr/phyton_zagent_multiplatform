"""Windows behavioral fixtures: authored only; NEVER run/import on the VPS.

On the Windows owner host, from agents/tunnel/engine:
python -m unittest discover -s tests -p test_transfer_token.py -v
"""
import hashlib
import hmac
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ["ZAGENT_INTERNAL_TOKEN"] = "x" * 40

from router.transfer import b64, canonical, transfer_signing_key, verify_token
from router.access import AuthorizationError


def _mint(payload):
    raw = canonical(payload)
    sig = hmac.new(transfer_signing_key(), raw, hashlib.sha256).digest()
    return b64(raw) + "." + b64(sig)


def _payload(op="download", jti="a" * 32, exp_offset=900):
    now = int(time.time())
    return {
        "v": 1,
        "op": op,
        "profile_id": "appBridge",
        "path": "file.bin",
        "iat": now,
        "exp": now + exp_offset,
        "jti": jti,
        "sha256": "b" * 64,
        "max_bytes": 123,
    }


class TransferTokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_token_verifies(self):
        token = _mint(_payload(jti="a" * 32))
        out = verify_token(token, self.runtime)
        self.assertEqual(out["op"], "download")
        self.assertEqual(out["profile_id"], "appBridge")

    def test_reused_token_rejected(self):
        token = _mint(_payload(jti="b" * 32))
        verify_token(token, self.runtime)
        with self.assertRaises(AuthorizationError):
            verify_token(token, self.runtime)

    def test_tampered_payload_rejected(self):
        token = _mint(_payload(jti="c" * 32))
        raw_b64, sig_b64 = token.split(".", 1)
        tampered = _payload(jti="c" * 32, op="upload")
        tampered_token = b64(canonical(tampered)) + "." + sig_b64
        with self.assertRaises(AuthorizationError):
            verify_token(tampered_token, self.runtime)

    def test_tampered_signature_rejected(self):
        token = _mint(_payload(jti="d" * 32))
        raw_b64, sig_b64 = token.split(".", 1)
        bad = raw_b64 + "." + b64(b"\x00" * 32)
        with self.assertRaises(AuthorizationError):
            verify_token(bad, self.runtime)

    def test_expired_token_rejected(self):
        token = _mint(_payload(jti="e" * 32, exp_offset=-10))
        with self.assertRaises(AuthorizationError):
            verify_token(token, self.runtime)

    def test_wrong_op_rejected(self):
        token = _mint(_payload(jti="f" * 32, op="delete"))
        with self.assertRaises(AuthorizationError):
            verify_token(token, self.runtime)

    def test_path_traversal_rejected(self):
        p = _payload(jti="1" * 32)
        p["path"] = "../secret.txt"
        token = _mint(p)
        with self.assertRaises(AuthorizationError):
            verify_token(token, self.runtime)

    def test_missing_field_rejected(self):
        p = _payload(jti="2" * 32)
        del p["sha256"]
        token = _mint(p)
        with self.assertRaises(AuthorizationError):
            verify_token(token, self.runtime)

    def test_key_is_derived_not_raw(self):
        key = transfer_signing_key()
        self.assertNotEqual(key, ("x" * 40).encode("utf-8"))
        self.assertEqual(len(key), 32)


if __name__ == "__main__":
    unittest.main()
