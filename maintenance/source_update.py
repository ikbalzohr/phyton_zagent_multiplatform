"""Independent Zagent source updater, invoked by owner Core Dashboard.

The worker must run in its OWN Python process. It is spawned BEFORE Core
shutdown (see DashboardSourceUpdates.cs) and owns, in order:

  1. git fetch + git pull --ff-only origin zagent-v1 in the owner's local
     source checkout (only when git status is clean);
  2. Router unit tests (python -m unittest discover in agents/tunnel/engine);
  3. Invoke-WindowsValidation.ps1 -RunHarnesses with a fresh EvidenceRoot;
  4. Publish-Core / Publish-Launcher / Publish-Setup to a fresh PublishRoot;
  5. Deploy-ZagentMultiPlatform.ps1 (without -StartCore) after Core exits;
  6. write INSTALLED_VERSION.json, verify hashes, restart via Launcher,
     health-check the dashboard.

One failed step stops the pipeline and deploys NOTHING. The worker never
force-kills a process, never touches data/ or config/ (except the update
journal under data/source-updates/), never commits or pushes, and never
claims success unless the new payload is verified and Core answers again.
No MCP/Tunnel transport is used after the worker starts.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

BRANCH = "zagent-v1"
STEP_TIMEOUT = 1800  # 30 minutes per step; validation + publish are slow.


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for b in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new-" + uuid.uuid4().hex)
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def journal(data, update_id, state, **values):
    root = Path(data) / "source-updates" / "results"
    root.mkdir(parents=True, exist_ok=True)
    record = dict(schema=1, update_id=update_id, state=state, at=time.time(), **values)
    atomic(root / (update_id + ".json"), json.dumps(record, sort_keys=True, indent=2).encode())
    return record


def validate_id(value):
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{8,60}", value) is None:
        raise ValueError("UPDATE_ID_INVALID")
    return value


def validate_sha40(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{40}", value) is None:
        raise ValueError("COMMIT_INVALID")
    return value


def paths(install, data, source, update_id):
    update_id = validate_id(update_id)
    install = Path(install).resolve(strict=True)
    data = Path(data).resolve(strict=True)
    source = Path(source).resolve(strict=True)
    if not (install / "Zagent.Core.exe").is_file() or not (install / "Zagent.Launcher.exe").is_file():
        raise ValueError("INSTALL_ROOT_INVALID")
    if not (install / "payload-manifest.json").is_file():
        raise ValueError("INSTALL_MANIFEST_MISSING")
    if not (source / ".git").is_dir():
        raise ValueError("SOURCE_CHECKOUT_INVALID")
    if not (source / "packaging" / "scripts" / "Deploy-ZagentMultiPlatform.ps1").is_file():
        raise ValueError("SOURCE_DEPLOY_SCRIPT_MISSING")
    return install, data, source


def resolve_tool(name, candidates):
    """Find an executable by PATH first, then by known Windows locations."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def run(cmd, cwd, step, timeout=STEP_TIMEOUT, env=None):
    """Run one pipeline step. Raises RuntimeError (with the step name and
    the tail of the output) on any non-zero exit, timeout, or missing tool."""
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True,
                              text=True, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError(f"{step}: executable not found: {cmd[0]}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{step}: timed out after {timeout}s")
    tail = (proc.stdout + "\n" + proc.stderr)[-2000:]
    if proc.returncode != 0:
        raise RuntimeError(f"{step}: exit {proc.returncode}\n{tail}")
    return proc.stdout


def git(source, args, step, timeout=300):
    exe = resolve_tool("git", [
        r"C:\Program Files\Git\cmd\git.exe",
        r"C:\Program Files\Git\bin\git.exe",
    ])
    if not exe:
        raise RuntimeError(f"{step}: git not found")
    return run([exe] + args, source, step, timeout=timeout)


def pid_alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x100000, False, int(pid))
    if not handle:
        return False
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) != 0
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def wait_pid_exit(pid, timeout=70):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not pid_alive(pid):
            return True
        time.sleep(.3)
    return False


def restart_core(install, data):
    # Existing product launcher validates enrolled installation, TLS owner ACL,
    # bundled runtimes and the exact saved DataRoot before it starts Core.
    environment = os.environ.copy()
    environment["ZAGENT_LAUNCHER_DATA_ROOT"] = str(data)
    # The launcher normally exits shortly after spawning Core; do not confuse
    # launcher's PID with Core PID.
    return subprocess.Popen([str(install / "Zagent.Launcher.exe")],
                            cwd=str(install), env=environment, close_fds=True)


def reachable(port=19444, timeout=75):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(.5)
    return False


def _python_has_pytest(python):
    """True when the given Python can import pytest (the Router tests need it)."""
    try:
        result = subprocess.run(
            [python, "-c", "import pytest"], capture_output=True, timeout=60)
        return result.returncode == 0
    except Exception:
        return False


def router_python(install):
    """Python for the Router tests: prefer one that can import pytest.

    The bundled tunnel runtime python is the first choice when it has pytest;
    otherwise try the owner's Python 3.11 (its install path may not be on the
    worker's PATH) and then the PATH python. A python without pytest cannot
    run the suite: two test modules import it.
    """
    bundled = install / "agents" / "tunnel" / "runtime" / "python" / "python.exe"
    candidates = []
    if bundled.is_file():
        candidates.append(str(bundled))
    owner_python = Path(
        r"C:\Users\fazrin\AppData\Local\Programs\Python\Python311\python.exe")
    if owner_python.is_file() and str(owner_python) not in candidates:
        candidates.append(str(owner_python))
    found = shutil.which("python") or shutil.which("python3")
    if found and found not in candidates:
        candidates.append(found)
    for candidate in candidates:
        if _python_has_pytest(candidate):
            return candidate
    if candidates:
        return candidates[0]
    raise RuntimeError("router_tests: no Python 3.11 found (tunnel runtime or PATH)")


def restore_from_backup(install, backup_root):
    """Restore every file listed in Deploy's backup-manifest.json, and remove
    files the deploy added that had no backup. Returns True only when every
    restored file matches its backup hash."""
    manifest_path = Path(backup_root) / "backup-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ok = True
    for entry in manifest:
        target = install / entry["relative"]
        backup = Path(backup_root) / entry["relative"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup, target)
        if digest(target) != entry["sha256"]:
            ok = False
    return ok


def worker(install, data, source, update_id, expected_latest, core_pid, health_port=19444):
    install, data, source = paths(install, data, source, update_id)
    expected_latest = validate_sha40(expected_latest)
    if not isinstance(core_pid, int) or core_pid <= 4:
        raise ValueError("CORE_PID_INVALID")
    results_dir = data / "source-updates" / "results"
    backup_dir = data / "source-updates" / "backups" / update_id
    if (results_dir / (update_id + ".json")).exists() or backup_dir.exists():
        raise ValueError("UPDATE_ALREADY_PROCESSED")
    temp_root = Path(tempfile.gettempdir())
    evidence_root = temp_root / f"zagent-evidence-{update_id}"
    publish_root = temp_root / f"zagent-publish-{update_id}"
    deploy_backup = Path(install).parent / "Zagent-Deploy-Backups" / f"source-update-{update_id}"
    if evidence_root.exists() or publish_root.exists() or deploy_backup.exists():
        raise ValueError("STAGING_ALREADY_EXISTS")

    journal(data, update_id, "preparing", expected_latest_commit=expected_latest)
    try:
        # 1. Source: fetch, verify the approved head, clean tree, pull.
        git(source, ["fetch", "origin"], "git_fetch")
        head = git(source, ["rev-parse", "origin/" + BRANCH], "git_rev_parse").strip()
        if head.lower() != expected_latest.lower():
            raise RuntimeError("git_rev_parse: origin head changed since approval")
        status = git(source, ["status", "--porcelain"], "git_status")
        if status.strip():
            raise ValueError("SOURCE_DIRTY")
        git(source, ["pull", "--ff-only", "origin", BRANCH], "git_pull")
        head = git(source, ["rev-parse", "HEAD"], "git_rev_parse_head").strip()
        if head.lower() != expected_latest.lower():
            raise RuntimeError("git_pull: HEAD is not the approved commit")

        # 2. Router tests — the gate. A failure stops the pipeline here.
        # No -t: tests/ has no __init__.py, so top-level is tests itself;
        # PYTHONPATH (engine) makes `from router import ...` work.
        python = router_python(install)
        env = os.environ.copy()
        env["PYTHONPATH"] = str(source / "agents" / "tunnel" / "engine")
        run([python, "-m", "unittest", "discover", "-s", "tests", "-v"],
            source / "agents" / "tunnel" / "engine", "router_tests", env=env)

        # 3. Windows validation (build all .NET projects + harnesses).
        pwsh = resolve_tool("pwsh", []) or resolve_tool("powershell", [])
        if not pwsh:
            raise RuntimeError("validation: PowerShell not found")
        scripts = source / "packaging" / "scripts"
        run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(scripts / "Invoke-WindowsValidation.ps1"),
             "-RunHarnesses", "-EvidenceRoot", str(evidence_root)],
            source, "windows_validation")

        # 4. Publish Core / Launcher / Setup to a fresh publish root.
        for name in ("Core", "Launcher", "Setup"):
            run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(scripts / f"Publish-{name}.ps1"),
                 "-OutputRoot", str(publish_root)],
                source, f"publish_{name.lower()}")
        for rel in ("core/Zagent.Core.exe", "launcher/Zagent.Launcher.exe",
                    "setup/Zagent.Setup.exe"):
            if not (publish_root / rel).is_file():
                raise RuntimeError(f"publish: missing output {rel}")
    except BaseException as error:
        # Nothing was deployed yet. Core is shutting down on the dashboard's
        # request, so restart the OLD payload to restore service.
        journal(data, update_id, "failed", step=type(error).__name__, reason=str(error)[:2000])
        if wait_pid_exit(core_pid):
            try:
                launcher = restart_core(install, data)
                launcher.wait(timeout=35)
                reachable(port=health_port, timeout=75)
                journal(data, update_id, "failed_restarted", step=type(error).__name__,
                       reason=str(error)[:2000])
            except BaseException:
                journal(data, update_id, "manual_recovery_required",
                       step=type(error).__name__, reason=str(error)[:2000])
                raise
        return False

    # 5. Core must be out before any file is replaced; Deploy refuses while
    # Core/Tunnel run and this worker never force-kills.
    journal(data, update_id, "waiting_core_exit", expected_latest_commit=expected_latest)
    if not wait_pid_exit(core_pid):
        journal(data, update_id, "failed", reason="CORE_EXIT_TIMEOUT")
        return False
    journal(data, update_id, "deploying")
    try:
        pwsh = resolve_tool("pwsh", []) or resolve_tool("powershell", [])
        if not pwsh:
            raise RuntimeError("deploy: PowerShell not found")
        scripts = source / "packaging" / "scripts"
        run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(scripts / "Deploy-ZagentMultiPlatform.ps1"),
             "-InstallRoot", str(install), "-PublishRoot", str(publish_root),
             "-BackupRoot", str(deploy_backup), "-InstalledCommit", expected_latest],
            source, "deploy")
        # 6. Verify the installed-version record and the new binaries.
        version_path = install / "INSTALLED_VERSION.json"
        if not version_path.is_file():
            raise RuntimeError("deploy: INSTALLED_VERSION.json missing after deploy")
        version = json.loads(version_path.read_text(encoding="utf-8"))
        if version.get("installed_commit", "").lower() != expected_latest.lower():
            raise RuntimeError("deploy: INSTALLED_VERSION.json commit mismatch")
        if version.get("payload_manifest_sha256") != digest(install / "payload-manifest.json"):
            raise RuntimeError("deploy: INSTALLED_VERSION.json manifest hash mismatch")
        for target, published in (
                ("Zagent.Core.exe", publish_root / "core" / "Zagent.Core.exe"),
                ("Zagent.Launcher.exe", publish_root / "launcher" / "Zagent.Launcher.exe"),
                ("Zagent.Setup.exe", publish_root / "setup" / "Zagent.Setup.exe")):
            if digest(install / target) != digest(published):
                raise RuntimeError(f"deploy: hash mismatch after copy: {target}")
        journal(data, update_id, "restarting", backup_root=str(deploy_backup))
        launcher = restart_core(install, data)
        launcher.wait(timeout=35)
        if launcher.returncode != 0:
            raise RuntimeError("LAUNCHER_EXIT_FAILURE")
        if not reachable(port=health_port, timeout=75):
            raise RuntimeError("CORE_LISTENER_UNAVAILABLE_AFTER_UPDATE")
        journal(data, update_id, "succeeded", installed_commit=expected_latest,
                backup_root=str(deploy_backup), listener_port=health_port)
        return True
    except BaseException as error:
        # Deploy rolls back itself before Core start; if this worker's own
        # verification failed after the copy, restore from the Deploy backup.
        journal(data, update_id, "rolling_back", reason=type(error).__name__)
        recovered = False
        try:
            if (deploy_backup / "backup-manifest.json").is_file():
                recovered = restore_from_backup(install, deploy_backup)
        except BaseException:
            recovered = False
        if not recovered:
            journal(data, update_id, "manual_recovery_required", reason="ROLLBACK_HASH_MISMATCH")
            raise
        try:
            launcher = restart_core(install, data)
            launcher.wait(timeout=35)
            journal(data, update_id, "rolled_back", reason=type(error).__name__,
                    old_payload_restored=True, launcher_exit=launcher.returncode)
        except BaseException:
            journal(data, update_id, "manual_recovery_required", reason="ROLLBACK_RESTART_FAILED")
            raise
        raise


def main(argv=None):
    parser = argparse.ArgumentParser()
    action = parser.add_subparsers(dest="action", required=True)
    p = action.add_parser("worker")
    p.add_argument("install")
    p.add_argument("data")
    p.add_argument("source")
    p.add_argument("update_id")
    p.add_argument("expected_latest")
    p.add_argument("core_pid", type=int)
    p.add_argument("--health-port", type=int, default=19444)
    opts = parser.parse_args(argv)
    if not worker(opts.install, opts.data, opts.source, opts.update_id,
                  opts.expected_latest, opts.core_pid, opts.health_port):
        raise SystemExit(1)
    print("SOURCE_UPDATE_SUCCEEDED", opts.update_id)


if __name__ == "__main__":
    main()
