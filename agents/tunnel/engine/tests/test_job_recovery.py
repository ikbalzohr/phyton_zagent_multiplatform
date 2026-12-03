"""No-blind-replay and neutral ownership journal regression source. NOT_RUN."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from router.access import owner_key
from router.orchestration import Orchestrator, TaskJournal


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_restart_quarantines_uncertain_and_queued_tasks(self):
        with tempfile.TemporaryDirectory() as root:
            journal = TaskJournal(Path(root) / "tasks.db")
            # Recent + started: a genuinely uncertain writer stays orphaned.
            # (Rows without started_at, safe reads, or stale rows are
            # auto-failed instead; see the next test.)
            now = time.time()
            for state in ("queued", "running", "cancelling"):
                await journal.create({
                    "task_id": state, "session_id": owner_key("p", "w"),
                    "request_id": "r", "trace_id": "tr", "service_id": "files",
                    "tool_name": "write", "arguments_json": "{}",
                    "resource_key": "installation:a", "access_mode": "write",
                    "priority": 2, "state": state, "created_at": now, "updated_at": now,
                    "started_at": now})
            self.assertEqual(await journal.recover_incomplete(), [])
            for row in await journal.list():
                self.assertEqual(row["state"], "orphaned")
                self.assertEqual(row["error"], "RECOVERY_REQUIRED")
            journal.conn.close()

    async def test_restart_auto_fails_never_started_safe_read_and_stale_tasks(self):
        with tempfile.TemporaryDirectory() as root:
            journal = TaskJournal(Path(root) / "tasks.db")
            now = time.time()
            old = now - 7200
            # Never started: no effect could have run.
            await journal.create({
                "task_id": "never", "session_id": owner_key("p", "w"),
                "request_id": "r", "trace_id": "tr", "service_id": "zagent_files",
                "tool_name": "files_exec_command", "arguments_json": "{}",
                "resource_key": "installation:a", "access_mode": "write",
                "priority": 2, "state": "running", "created_at": now, "updated_at": now})
            # Safe read interrupted after starting.
            safe_context = {"context_version": 1, "public_tool": "files_read",
                            "required_scope": "files:read", "effective_access": "read",
                            "installation_id": "a", "device_id": "device"}
            await journal.create({
                "task_id": "safe", "session_id": owner_key("p", "w"),
                "request_id": "r", "trace_id": "tr", "service_id": "zagent_files",
                "tool_name": "files_read", "arguments_json": "{}",
                "execution_context_json": json.dumps(safe_context),
                "resource_key": "installation:a", "access_mode": "read",
                "priority": 2, "state": "running", "created_at": now, "updated_at": now,
                "started_at": now, "target_device_id": "device", "executed_on": "device"})
            # Stale uncertain writer.
            await journal.create({
                "task_id": "stale", "session_id": owner_key("p", "w"),
                "request_id": "r", "trace_id": "tr", "service_id": "zagent_files",
                "tool_name": "files_exec_command", "arguments_json": "{}",
                "resource_key": "installation:a", "access_mode": "write",
                "priority": 2, "state": "running", "created_at": old, "updated_at": old,
                "started_at": old})
            self.assertEqual(await journal.recover_incomplete(), [])
            states = {row["task_id"]: row for row in await journal.list()}
            self.assertEqual(states["never"]["state"], "failed")
            self.assertEqual(states["never"]["error"], "RECOVERY_REQUIRED_NEVER_STARTED")
            self.assertEqual(states["safe"]["state"], "failed")
            self.assertEqual(states["safe"]["error"], "RECOVERY_REQUIRED_SAFE_READ_AUTO_FAILED")
            self.assertEqual(states["stale"]["state"], "failed")
            self.assertEqual(states["stale"]["error"], "STALE_ORPHAN_AUTO_FAILED")
            for row in states.values():
                self.assertIsNotNone(row["recovered_at"])
            journal.conn.close()

    async def test_public_job_uses_neutral_ownership_not_legacy_binding(self):
        with tempfile.TemporaryDirectory() as root:
            async def executor(*_args):
                return {"ok": True}
            orchestrator = Orchestrator(executor, Path(root) / "tasks.db")
            context = {"principal_id": "p", "workspace_id": "w", "operation_id": "op"}
            receipt = await orchestrator.submit("files", "stat", {}, {
                "session_id": owner_key("p", "w"), "execution_context": context})
            public = (await orchestrator.status(receipt["task_id"]))["task"]
            self.assertEqual(public["principal_id"], "p")
            self.assertEqual(public["workspace_id"], "w")
            self.assertNotIn("operator_alias", public)
            self.assertNotIn("execution_context_json", public)
            orchestrator.journal.conn.close()


if __name__ == "__main__":
    unittest.main()
