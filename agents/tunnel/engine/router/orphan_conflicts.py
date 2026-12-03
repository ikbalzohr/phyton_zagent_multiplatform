"""Conservative, service-scoped quarantine for interrupted MCP tasks.

An old installation-wide scheduler lease is NOT evidence that every agent
mutates the same resource. Quarantine only a resource family that might have
overlapping effects. Unknown services and multi-agent workflows fail closed.

Historical task records and their audit trail are never edited here.

Softening (2026-12-03): an orphan that is stale (older than
STALE_ORPHAN_SECONDS) or a reviewed safe read never blocks a new task. Only
a recent uncertain writer still quarantines its own family.
"""
from __future__ import annotations

import json
import time
from typing import Mapping, Any

# Each family owns mutable state independently. QGIS currently executes through
# Files owner-command authority and may touch files in approved profiles.
_FAMILY = {
    "zagent_files": "files",
    "zagent_files_v3": "files",
    "zagent_qgis": "files",
    "zagent_arcmap": "arcmap",
    "zagent_web": "browser",
}

# Explicit, reviewed no-effect probes only: do not infer read-only from a
# task's scheduler access_mode (legacy commands were all scheduled as write).
_SAFE_PROBES = {
    ("zagent_arcmap", "arcmap_ping"): (frozenset({"arcmap:inspect", "arcmap:execute"}), "arcmap"),
    # CURRENT MXD metadata only; no save, edit, refresh or export.
    ("zagent_arcmap", "arcmap_get_status"): (
        frozenset({"arcmap:inspect", "arcmap:execute"}), "arcmap"),
    ("zagent_arcmap", "arcmap_execution_capabilities"): (
        frozenset({"arcmap:inspect", "arcmap:execute"}), "arcmap"),
    ("zagent_arcmap", "arcmap_stage3_health"): (
        frozenset({"arcmap:inspect", "arcmap:execute"}), "arcmap"),
}

# An orphan older than this is no longer plausibly still running anywhere.
# It stops blocking new tasks and may be auto-failed on Router startup or
# cleared through the stale-writer recovery plan. Recent orphans still block.
STALE_ORPHAN_SECONDS = 3600


def _orphan_timestamp(row: Mapping[str, Any]) -> float | None:
    """First numeric timestamp, preferring updated_at, then started_at, then created_at.

    Missing or non-numeric timestamps return None so callers fail closed.
    """
    for key in ("updated_at", "started_at", "created_at"):
        value = row.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def is_stale_orphan(row: Mapping[str, Any], now: float | None = None) -> bool:
    """True only when a numeric timestamp proves the orphan is older than STALE_ORPHAN_SECONDS.

    Missing, non-numeric or future timestamps fail closed (False).
    """
    stamp = _orphan_timestamp(row)
    if stamp is None:
        return False
    current = time.time() if now is None else now
    if not isinstance(current, (int, float)) or isinstance(current, bool):
        return False
    return float(current) - stamp > STALE_ORPHAN_SECONDS


def nonblocking_probe(row: Mapping[str, Any]) -> bool:
    """True only for a canonically identified, reviewed no-effect probe."""
    expected = _SAFE_PROBES.get((row.get("service_id"), row.get("tool_name")))
    if not expected:
        return False
    try:
        context = json.loads(row.get("execution_context_json") or "{}")
        args = json.loads(row.get("arguments_json") or "{}")
    except (ValueError, TypeError):
        return False
    scopes, kind = expected
    resources = context.get("effective_resources")
    return (
        type(context.get("context_version")) is int
        and context["context_version"] == 1
        and context.get("public_tool") == row.get("tool_name")
        and context.get("required_scope") in scopes
        and isinstance(resources, list)
        and len(resources) == 1
        and isinstance(resources[0], dict)
        and resources[0].get("kind") == kind
        and isinstance(context.get("installation_id"), str)
        and row.get("resource_key") == "installation:" + context["installation_id"]
        and resources[0].get("resource_id") == row["resource_key"]
        and row.get("target_device_id")
        and context.get("device_id") == row.get("target_device_id") == row.get("executed_on")
        and args == {}
    )


def blocks_service(row: Mapping[str, Any], target_service: str, now: float | None = None) -> bool:
    """Determine whether an interrupted operation may affect this service.

    A valid historical no-effect probe never quarantines commands. A stale
    orphan or a reviewed safe read never quarantines either: neither can
    still be running, and a read has no effect to duplicate. Writers and
    ambiguous observations still block their own resource family while
    recent. Workflows, unrecognized services and unknown families
    conservatively block everyone.
    """
    if nonblocking_probe(row):
        return False
    if is_stale_orphan(row, now) or is_safe_read_orphan(row):
        return False
    source_service = row.get("service_id")
    source = _FAMILY.get(source_service)
    target = _FAMILY.get(target_service)
    if source is None or target is None:
        return True
    tool = row.get("tool_name")
    # A mismatched persisted service/tool pair has no trustworthy domain.
    # Conservatively quarantine it instead of trusting the service label.
    prefix = "qgis_" if source_service == "zagent_qgis" else (
        "files_" if source == "files" else
        "arcmap_" if source == "arcmap" else "web_")
    if not isinstance(tool, str) or not tool.startswith(prefix):
        return True
    return source == target

# Explicitly reviewed, non-mutating Files tools.  Never infer observational
# semantics from a "read" prefix or caller-provided scheduler access_mode.
_FILES_OBSERVATIONS = frozenset({
    "files_ping", "files_runtime_info", "files_get_root",
    "files_exists", "files_list", "files_tree", "files_stat",
    "files_read", "files_read_bytes_b64", "files_search", "files_hash",
    "files_diff", "files_backup_list", "files_syntax_check",
    "files_project_instructions", "files_workspace_status",
    "files_workspace_list", "files_operation_status", "files_operation_list",
    "files_capabilities", "files_allowlist_list",
})


def is_safe_read_orphan(row: Mapping[str, Any]) -> bool:
    """True for an orphaned reviewed read: a canonical no-effect probe, or a
    Files observation tool executed with files:read / effective read access.

    This is a gate/startup classification only. It never authorizes a replay
    and never edits the historical row. Any unparseable context fails closed.
    """
    if nonblocking_probe(row):
        return True
    if row.get("service_id") not in {"zagent_files", "zagent_files_v3"}:
        return False
    if row.get("tool_name") not in _FILES_OBSERVATIONS:
        return False
    try:
        context = json.loads(row.get("execution_context_json") or "{}")
    except (ValueError, TypeError):
        return False
    if not isinstance(context, dict):
        return False
    return (context.get("effective_access") == "read"
            and context.get("required_scope") == "files:read")


def safe_read_target(service: str, tool: str, context: Mapping[str, Any]) -> bool:
    """Permit independently authorized observations despite an uncertain write.

    This only relaxes the *orphan conflict* gate. Live OAuth/grant, mapping,
    profile-generation, device and deadline validation still execute normally.
    The historical task and its quarantine for writes remain untouched.
    """
    if (not isinstance(context, Mapping)
            or type(context.get("context_version")) is not int
            or context["context_version"] != 1
            or context.get("public_tool") != tool):
        return False
    resources = context.get("effective_resources")
    if (not isinstance(resources, list) or len(resources) != 1
            or not isinstance(resources[0], dict)
            or not isinstance(context.get("installation_id"), str)
            or not context["installation_id"]
            or not isinstance(context.get("device_id"), str)
            or not context["device_id"]):
        return False
    resource = resources[0]
    if service in {"zagent_files", "zagent_files_v3"}:
        return (
            tool in _FILES_OBSERVATIONS
            and context.get("required_scope") == "files:read"
            and context.get("effective_access") == "read"
            and resource.get("kind") == "files"
            and isinstance(resource.get("resource_id"), str)
            and bool(resource["resource_id"])
            and isinstance(resource.get("profile_id"), str)
            and bool(resource["profile_id"])
        )
    if service == "zagent_arcmap" and tool in {"arcmap_ping", "arcmap_get_status", "arcmap_execution_capabilities", "arcmap_stage3_health"}:
        return (
            context.get("required_scope") in {"arcmap:inspect", "arcmap:execute"}
            and resource == {
                "kind": "arcmap",
                "resource_id": "installation:" + context["installation_id"],
            }
        )
    return False
