"""Patch only the hash-pinned, private comtypes 1.2.1 build candidate.

Restore Python 2 GUID truthiness and ASCII-safe generated docstrings.
No system Python, COM registration, ArcMap document or generated wrapper is changed.
"""
import base64
import csv
import hashlib
import sys
from pathlib import Path

REVISION = "comtypes-1.2.1-py27-arcobjects-v1"


def record_hash(data):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")


def patch(root):
    record = root / "comtypes-1.2.1.dist-info" / "RECORD"
    with record.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    by_path = {row[0]: row for row in rows}
    assert len(by_path) == len(rows)
    changes = {
        "comtypes/GUID.py": (
            "    def __bool__(self):\n        return self != GUID_null\n",
            "    def __bool__(self):\n        return self != GUID_null\n\n"
            "    __nonzero__ = __bool__  # Python 2 GUID truthiness\n",
        ),
        "comtypes/tools/codegenerator.py": (
            "        return '%s\"\"\"%s\"\"\"' % (indent, repled)\n",
            "        result = '%s\"\"\"%s\"\"\"' % (indent, repled)\n"
            "        if sys.version_info[0] == 2 and isinstance(result, unicode):\n"
            "            return result.encode('ascii', 'backslashreplace')\n"
            "        return result\n",
        ),
    }
    prepared = {}
    for name, (old, new) in changes.items():
        path = root / name
        raw = path.read_bytes()
        row = by_path[name]
        if row[1:] != [record_hash(raw), str(len(raw))]:
            raise RuntimeError("Unexpected upstream wheel RECORD: " + name)
        text = raw.decode("utf-8")
        # Preserve upstream line ending convention; wheel files may use CRLF.
        line_end = "\r\n" if "\r\n" in text else "\n"
        text = text.replace("\r\n", "\n")
        if text.count(old) != 1:
            raise RuntimeError("Unexpected upstream compatibility anchor: " + name)
        prepared[name] = text.replace(old, new).replace("\n", line_end).encode("utf-8")
    for name, data in prepared.items():
        (root / name).write_bytes(data)
        by_path[name][1:] = [record_hash(data), str(len(data))]
    with record.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(rows)
    print("ARCMAP_VENDOR27_COMPAT_PATCH_PASS " + REVISION)


if __name__ == "__main__":
    patch(Path(sys.argv[1]).resolve(strict=True))
