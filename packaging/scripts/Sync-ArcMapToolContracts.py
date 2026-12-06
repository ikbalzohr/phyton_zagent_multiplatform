"""Static Zagent ArcMap packaging tool-surface sync. Does not import ArcMap or start services.

Maintains manifest factories and snapshots for 19 native/Smart Corner, 9 ARC-05..10, and 3 execution/inspect/print tools.
Requires Python 3.11. Fails closed on duplicates and pre-existing unaccounted names.
"""
import ast
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agents" / "arcmap"
MODULES = (
    "native_layer_properties.py",
    "native_grids.py",
    "smart_corner.py",
    "arc_backlog.py",
)
SNAPSHOT = AGENT / "runtime-tools.snapshot.json"
COMPONENT = AGENT / "arcmap.component.json"
TOP_COMPONENT = ROOT / "component-manifest.json"
FACTORY = ROOT / "src" / "Zagent.Core" / "Agents" / "ArcMap" / "ArcMapAgentManifestFactory.cs"


def names(module_path):
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    result = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("arcmap_"):
            continue
        if any(isinstance(d, ast.Call)
               and isinstance(d.func, ast.Attribute)
               and d.func.attr == "tool"
               for d in node.decorator_list):
            result.append(node.name)
    return result


extra = []
for module in MODULES:
    extra.extend(names(AGENT / "engine" / "mcp_server" / "tools" / module))

if len(extra) != 28 or len(set(extra)) != 28:
    raise RuntimeError(f"Expected 19 distinct Native/Grid/Smart Corner tools; got {extra}")

snap = json.loads(SNAPSHOT.read_text(encoding="utf-8-sig"))
existing = list(snap["tools"])
if len(existing) != len(set(existing)) or len(existing) != snap["count"]:
    raise RuntimeError("Existing ArcMap tool snapshot is inconsistent.")
if len(existing) not in (132, 151, 160, 163):
    raise RuntimeError(f"Unexpected baseline ArcMap snapshot count: {len(existing)}")
if len(existing) == 132 and set(extra) & set(existing):
    raise RuntimeError("132 baseline unexpectedly includes new tools")
if len(existing) == 151 and len(set(extra) & set(existing)) != 19:
    raise RuntimeError("151 baseline must contain exactly 19 native tools")
if len(existing) == 160 and not set(extra).issubset(existing):
    raise RuntimeError("160 snapshot does not contain all 28 extended tools")
if len(existing) == 163 and not set(extra).issubset(existing):
    raise RuntimeError("163 snapshot does not contain all 28 extended tools")
execution_inspect_print = {
    "arcmap_execution_capabilities",
    "arcmap_inspect_map",
    "arcmap_print_ready_template",
}
if len(existing) == 163 and not execution_inspect_print.issubset(existing):
    raise RuntimeError("163 snapshot does not contain all 3 execution/inspect/print tools")
tools = sorted(set(existing) | set(extra))
if len(tools) not in (160, 163):
    raise RuntimeError(f"Unexpected resultant tool count: {len(tools)}")

snap["tools"] = tools
snap["count"] = len(tools)


component = json.loads(COMPONENT.read_text(encoding="utf-8-sig"))
component["public_tools"]["count"] = len(tools)
component["public_tools"]["registry_capabilities"] = len(tools)
component["baseline"]["canonical_reason"] = (
    "Frozen Stage 3 baseline 124 tools; Orchestrator +8 to 132; "
    "Native Layer Properties +6, Existing Grid/Graticule +6, Smart Corner +7 to 151; ARC-05..10 +9 to 160."
    + (" Execution Capabilities + Inspect Map + Print Ready Template +3 to 163."
       if len(tools) == 163 else "")
)
component.setdefault("candidate_features", {})["smart_corner_digitizer"] = {
    "status": "DEV_UNIT_PASS_NOT_LIVE_ACCEPTED",
    "tools": 7,
    "new_total": 151
}
component.setdefault("candidate_features", {})["arc05_arc10"] = {
    "status": "DEV_UNIT_TESTED_LIVE_ACCEPTANCE_PENDING",
    "tools": 9,
    "new_total": 160
}
if len(tools) == 163:
    component.setdefault("candidate_features", {})["execution_inspect_print"] = {
        "status": "DEV_UNIT_TESTED_LIVE_ACCEPTANCE_PENDING",
        "tools": 3,
        "new_total": 163
    }
else:
    component.get("candidate_features", {}).pop("execution_inspect_print", None)

top = json.loads(TOP_COMPONENT.read_text(encoding="utf-8-sig"))
top["components"]["arcmap"]["public_tools"] = len(tools)
top["components"]["arcmap"]["capability_registry_entries"] = len(tools)
# The current manifest has no aggregate runtime inventory. Preserve its schema
# and install-root contract; update legacy totals only when already present.
if "runtime_snapshot" in top:
    runtime = top["runtime_snapshot"]
    old_count = int(runtime["arcmap_tools"])
    runtime["arcmap_tools"] = len(tools)
    runtime["connected_total_tools"] += len(tools) - old_count

factory = FACTORY.read_text(encoding="utf-8")
match = re.search(
    r'(public static IReadOnlyList<string> KnownToolNames \{ get; \} =\s*\[)(.*?)(\n\s*\];)',
    factory,
    re.S,
)
if not match:
    raise RuntimeError("Unable to locate ArcMapAgentManifestFactory.KnownToolNames.")
old_block = match.group(2)
current = re.findall(r'"(arcmap_[^"]+)"', old_block)
if len(current) != len(set(current)):
    raise RuntimeError("Core ArcMap capability names duplicated.")
missing = sorted(set(tools) - set(current))
unexpected = set(current) - set(tools)
if unexpected:
    raise RuntimeError(f"Core manifest has unknown tool names: {sorted(unexpected)}")
new_block = "\n" + "\n".join(f'        "{name}",' for name in tools)
factory = factory[:match.start()] + match.group(1) + new_block + match.group(3) + factory[match.end():]
# Validate every input before writing any generated file. Classification and
# all content outside KnownToolNames belong to the Core source, not this sync.
SNAPSHOT.write_text(json.dumps(snap, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
COMPONENT.write_text(json.dumps(component, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
TOP_COMPONENT.write_text(json.dumps(top, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
FACTORY.write_text(factory, encoding="utf-8")

print(f"ARCMAP_TOOL_CONTRACT_SYNC_PASS baseline={len(existing)} extended=28 total={len(tools)}")
print(f"ARC_TOOL_SURFACE={len(tools)}")
