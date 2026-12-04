import hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import source_update as u

def h(b): return hashlib.sha256(b).hexdigest()

class SourceUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.install = root / "install"; self.data = root / "data"; self.source = root / "source"
        for d in (self.install, self.data, self.source):
            d.mkdir()
        (self.install / "Zagent.Core.exe").write_bytes(b"old-core")
        (self.install / "Zagent.Launcher.exe").write_bytes(b"launcher")
        (self.install / "payload-manifest.json").write_bytes(b"{}")
        (self.source / ".git").mkdir()
        (self.source / "packaging" / "scripts").mkdir(parents=True)
        (self.source / "packaging" / "scripts" / "Deploy-ZagentMultiPlatform.ps1").write_text("# deploy")
        self.id = "src-test-20261204"
        self.latest = "a" * 40

    def test_validate_id_and_sha40(self):
        self.assertEqual(u.validate_id(self.id), self.id)
        self.assertEqual(u.validate_sha40(self.latest), self.latest)
        with self.assertRaises(ValueError):
            u.validate_id("bad id!")
        with self.assertRaises(ValueError):
            u.validate_sha40("not-a-sha")
        with self.assertRaises(ValueError):
            u.validate_sha40("a" * 64)  # SHA-256, not SHA-1

    def test_paths_rejects_missing_install(self):
        (self.install / "Zagent.Core.exe").unlink()
        with self.assertRaises(ValueError):
            u.paths(self.install, self.data, self.source, self.id)

    def test_paths_rejects_non_git_source(self):
        (self.source / ".git").rmdir()
        with self.assertRaises(ValueError):
            u.paths(self.install, self.data, self.source, self.id)

    def test_worker_fails_closed_when_remote_head_changed(self):
        # git fetch returns a different head than the approved commit:
        # nothing may be pulled, tested, or deployed.
        def fake_git(source, args, step, timeout=300):
            if args[:2] == ["rev-parse", "origin/zagent-v1"]:
                return "b" * 40 + "\n"
            return ""
        with patch.object(u, "git", side_effect=fake_git), \
             patch.object(u, "wait_pid_exit", return_value=True), \
             patch.object(u, "restart_core") as restart, \
             patch.object(u, "reachable", return_value=True):
            restart.return_value.wait.return_value = None
            self.assertFalse(u.worker(self.install, self.data, self.source,
                                      self.id, self.latest, 9999, 1234))
        self.assertEqual((self.install / "Zagent.Core.exe").read_bytes(), b"old-core")
        result = json.loads((self.data / "source-updates" / "results" / (self.id + ".json")).read_text())
        self.assertEqual(result["state"], "failed_restarted")

    def test_worker_fails_closed_when_source_dirty(self):
        def fake_git(source, args, step, timeout=300):
            if args[:2] == ["rev-parse", "origin/zagent-v1"]:
                return self.latest + "\n"
            if args[:2] == ["rev-parse", "HEAD"]:
                return self.latest + "\n"
            if args[0] == "status":
                return " M some/file.py\n"
            return ""
        with patch.object(u, "git", side_effect=fake_git), \
             patch.object(u, "wait_pid_exit", return_value=True), \
             patch.object(u, "restart_core") as restart, \
             patch.object(u, "reachable", return_value=True):
            restart.return_value.wait.return_value = None
            self.assertFalse(u.worker(self.install, self.data, self.source,
                                      self.id, self.latest, 9999, 1234))
        self.assertEqual((self.install / "Zagent.Core.exe").read_bytes(), b"old-core")
        result = json.loads((self.data / "source-updates" / "results" / (self.id + ".json")).read_text())
        self.assertEqual(result["state"], "failed_restarted")

    def test_worker_fails_closed_when_router_tests_fail(self):
        def fake_git(source, args, step, timeout=300):
            if args[:2] == ["rev-parse", "origin/zagent-v1"]:
                return self.latest + "\n"
            if args[:2] == ["rev-parse", "HEAD"]:
                return self.latest + "\n"
            if args[0] == "status":
                return ""
            return ""
        def fake_run(cmd, cwd, step, timeout=1800, env=None):
            if step == "router_tests":
                raise RuntimeError("router_tests: exit 1")
            return ""
        with patch.object(u, "git", side_effect=fake_git), \
             patch.object(u, "run", side_effect=fake_run), \
             patch.object(u, "wait_pid_exit", return_value=True), \
             patch.object(u, "restart_core") as restart, \
             patch.object(u, "reachable", return_value=True):
            restart.return_value.wait.return_value = None
            self.assertFalse(u.worker(self.install, self.data, self.source,
                                      self.id, self.latest, 9999, 1234))
        # No publish, no deploy, no version file was written.
        self.assertFalse((self.install / "INSTALLED_VERSION.json").exists())
        result = json.loads((self.data / "source-updates" / "results" / (self.id + ".json")).read_text())
        self.assertEqual(result["state"], "failed_restarted")

    def test_restore_from_backup(self):
        backup = Path(self.tmp.name) / "backup"
        (backup / "sub").mkdir(parents=True)
        (backup / "Zagent.Core.exe").write_bytes(b"old-core")
        (backup / "sub" / "x.txt").write_bytes(b"x")
        (backup / "backup-manifest.json").write_text(json.dumps([
            {"relative": "Zagent.Core.exe", "sha256": h(b"old-core")},
            {"relative": "sub/x.txt", "sha256": h(b"x")},
        ]))
        (self.install / "Zagent.Core.exe").write_bytes(b"new-core")
        self.assertTrue(u.restore_from_backup(self.install, backup))
        self.assertEqual((self.install / "Zagent.Core.exe").read_bytes(), b"old-core")
        self.assertEqual((self.install / "sub" / "x.txt").read_bytes(), b"x")

if __name__ == "__main__":
    unittest.main()
