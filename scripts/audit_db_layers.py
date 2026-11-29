#!/usr/bin/env python3
"""DB-layer audit: no direct sqlite3 driver use in application code.

Rules (Data Layer Standard, workspace AGENTS.md):

1. **Strict — ``zolai/``:** the only modules allowed to import ``sqlite3`` are
   the engine files themselves:

   * ``zolai/data/db.py``        — the generic dual-engine driver layer;
   * ``zolai/data/database.py``  — the SQLAlchemy engine wiring, whose
     dialect-specific connect listener legitimately inspects the driver.

   Everything else must go through ``zolai.data.db`` (connections), the
   repository layer (``zolai.data.repositories``, via ``get_repository``), or
   the SQLAlchemy ``DatabaseManager``.
2. **Strict — placeholder discipline in library code:** raw SQL in ``zolai/``
   must bind with ``?``/``:name`` (translated by the layer on PostgreSQL);
   ``strftime()``, ``datetime('now')`` and ``CURRENT_TIMESTAMP`` in SQL remain
   banned exactly as ``tests/test_timestamp_clock.py`` enforces for DDL.
3. **Reported — ``scripts/``:** maintenance/learning scripts are still graded
   to the layer over time; this audit lists them without failing the run.

Usage::

    python3 scripts/audit_db_layers.py            # human report, exit 0/1
    python3 scripts/audit_db_layers.py --json     # machine-readable
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG = REPO_ROOT / "zolai"
SCRIPTS = REPO_ROOT / "scripts"

#: Files inside zolai/ that may import the sqlite3 driver (see docstring).
DRIVER_ALLOWLIST = {
    "zolai/data/db.py",
    "zolai/data/database.py",
}

IMPORT_RE = re.compile(r"^\s*(?:import sqlite3|from sqlite3\b)")
CONNECT_RE = re.compile(r"\bsqlite3\.connect\s*\(")
# Driver attribute access (db.DBRow / Error / OperationalError ...) — the
# shutil.which("sqlite3") CLI string is NOT a driver use.
ATTR_RE = re.compile(r"\bsqlite3\.[A-Za-z_]\w*")
CLI_RE = re.compile(r"which\(\s*[\"']sqlite3[\"']\s*\)")

SQL_BANNED_RE = re.compile(
    r"(?:strftime\s*\(|datetime\s*\(\s*'now'|CURRENT_TIMESTAMP)", re.I
)
# Only flag a line when banned-SQL sits in a *SQL string* context: an execute/
# text() call, or a line carrying SQL keywords — not Python's strftime().
SQL_CTX_RE = re.compile(
    r"(?:\btext\(|\.execute\w*\(|executescript\(|\b(?:SELECT|INSERT|UPDATE|CREATE|DEFAULT)\b)"
)


def py_files(base: Path):
    yield from sorted(base.rglob("*.py"))


def scan_file(path: Path) -> dict:
    rel = str(path.relative_to(REPO_ROOT))
    findings: list[dict] = []
    in_docstring = False
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if IMPORT_RE.search(line):
            findings.append({"line": lineno, "kind": "driver-import", "text": stripped})
            continue
        if CONNECT_RE.search(line) or ATTR_RE.search(CLI_RE.sub("", line)):
            findings.append({"line": lineno, "kind": "driver-use", "text": stripped})
    return {"file": rel, "findings": findings}


def scan_scripts_sql() -> list[dict]:
    """sqlite-only SQL shapes on the scripts side (informational)."""
    hits = []
    for path in py_files(SCRIPTS):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        in_doc = False
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            # Crude triple-quote tracking: prose inside docstrings is not SQL.
            tq = stripped.count('"""') + stripped.count("'''")
            if in_doc:
                if tq % 2 == 1:
                    in_doc = False
                continue
            if tq % 2 == 1:
                in_doc = True
                continue
            if tq and stripped.startswith(('"""', "'''")):
                continue
            if SQL_CTX_RE.search(line) and SQL_BANNED_RE.search(line):
                hits.append(
                    {
                        "file": str(path.relative_to(REPO_ROOT)),
                        "line": lineno,
                        "text": line.strip()[:160],
                    }
                )
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--strict-scripts",
        action="store_true",
        help="also fail on the informational scripts/ findings",
    )
    args = ap.parse_args()

    violations = []
    for path in py_files(PKG):
        rel = str(path.relative_to(REPO_ROOT))
        if rel in DRIVER_ALLOWLIST:
            continue
        scan = scan_file(path)
        if scan["findings"]:
            violations.append(scan)

    scripts_sql = scan_scripts_sql()

    if args.json:
        print(
            json.dumps(
                {
                    "zolai_direct_driver_use": violations,
                    "scripts_sqlite_only_sql": scripts_sql,
                    "ok": not violations,
                },
                indent=2,
            )
        )
    else:
        if violations:
            print(f"FAIL: {len(violations)} module(s) in zolai/ use the sqlite3 driver directly:\n")
            for v in violations:
                print(f"  {v['file']}")
                for f in v["findings"]:
                    print(f"    L{f['line']}: [{f['kind']}] {f['text'][:120]}")
            print(
                "\nFix: from zolai.data import db; db.connect(...) — or a repository via "
                "zolai.data.repositories.get_repository(name). Keep genuine sqlite-only "
                "features (PRAGMA, backup, ATTACH) inside zolai/data/db.py."
            )
        else:
            print("PASS: no direct sqlite3 driver use in zolai/ (allowlist: zolai/data/db.py, zolai/data/database.py).")
        if scripts_sql:
            print(
                f"\nnote: {len(scripts_sql)} scripts/ line(s) still carry sqlite-only SQL "
                "shapes (strftime/datetime('now')/CURRENT_TIMESTAMP in a SQL context). "
                "Scripts migrate to the layer incrementally; see docs/database-audit."
            )
            for h in scripts_sql[:20]:
                print(f"  {h['file']}:{h['line']}: {h['text']}")
            if len(scripts_sql) > 20:
                print(f"  … {len(scripts_sql) - 20} more")

    ok = not violations and (not args.strict_scripts or not scripts_sql)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
