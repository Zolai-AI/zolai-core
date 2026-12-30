#!/usr/bin/env python3
"""Audit Gemini-derived language candidates and apply guarded corrections.

The default ``audit`` and ``check-candidate`` modes are read-only. ``apply``
accepts only a manifest produced by this script, verifies every expected-before
value inside one transaction, and rolls the complete batch back on drift.

Corpus and Bible occurrences are reported as attestation only. They never
establish a gloss, part of speech, or human verification by themselves.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from zolai.data import db
from zolai.shared.clock import stamp

SCRIPT_VERSION = "1.0"
DEFAULT_DB = Path("/home/ubuntu/zolai-ai/data/zolai.db")
DEFAULT_DRAFTS = Path("/home/ubuntu/zolai-ai/_drafts")
DEFAULT_MANIFEST = Path(
    "/var/tmp/opencode/zolai-audit-2026-12-30/correction-manifest.json"
)
TOKEN_RE = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*")
EN_TOKEN_RE = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*")

ACCEPTED_PEANUT = frozenset({"myaepee", "leibe"})
DOCTOR_TERMS = frozenset({"siavuan", "siavuanpa", "siavuan-nu"})
LEAF_TERMS = frozenset({"singteh", "nahteh"})
FORBIDDEN_TERMS = frozenset({"tunni", "zatui-siavuan"})
EVIDENCE_CLASSES = (
    "dictionary_gloss_support",
    "dictionary_pos_support",
    "parallel_semantic_support",
    "crawled_attestation_only",
    "bible_attestation_only",
    "conflicting_gloss",
    "conflicting_pos",
    "unsupported",
    "provenance_gap",
)

REQUIRED_SCHEMA = {
    "foundation_staging_sentences": {
        "id", "text", "translation", "pos_tags", "source_hash", "created_at"
    },
    "dictionary": {
        "id", "zolai", "english", "english_clean", "pos", "source",
        "is_deleted", "review_status", "pos_evidence", "source_type", "creator",
    },
    "data_audit_log": {
        "table_name", "row_id", "field", "old_value", "new_value",
        "changed_at", "reason",
    },
}


class AuditRefused(RuntimeError):
    """Raised when schema, provenance, or expected state is unsafe."""


def normalize_text(value: Any) -> str:
    """Normalize for comparisons and dedup without changing stored text."""
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def exact_tokens(value: Any) -> tuple[str, ...]:
    """Return normalized word tokens; substrings such as khainiang never match."""
    return tuple(match.group(0).casefold() for match in TOKEN_RE.finditer(str(value or "")))


def has_exact_token(value: Any, token: str) -> bool:
    return normalize_text(token) in set(exact_tokens(value))


def normalized_dedup(rows: Iterable[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Keep the first row per NFKC/case/whitespace-normalized key."""
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        normalized = normalize_text(row.get(key))
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(row)
    return result


def connect_read_only(path: Path) -> db.DBConnection:
    conn = db.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA query_only=ON")
    return conn


def inspect_schema(conn: db.DBConnection) -> dict[str, list[str]]:
    """Inspect required schema and fail closed on any missing table or column."""
    result: dict[str, list[str]] = {}
    names = db.table_names(conn)
    errors: list[str] = []
    for table, required in REQUIRED_SCHEMA.items():
        if table not in names:
            errors.append(f"missing required table {table}")
            continue
        columns = db.table_columns(conn, table)
        result[table] = columns
        missing = sorted(required - set(columns))
        if missing:
            errors.append(f"{table} missing columns: {', '.join(missing)}")
    if errors:
        raise AuditRefused("; ".join(errors))
    return result


def _rows(conn: db.DBConnection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [db.row_to_dict(row) for row in conn.execute(sql, params).fetchall()]


def _table_rows(
    conn: db.DBConnection,
    table: str,
    wanted: Iterable[str],
) -> list[dict[str, Any]]:
    if table not in db.table_names(conn):
        return []
    columns = [column for column in wanted if column in db.table_columns(conn, table)]
    if not columns:
        return []
    selected = ", ".join(f'"{column}"' for column in columns)
    return _rows(conn, f'SELECT {selected} FROM "{table}"')


def _english_terms(value: Any) -> set[str]:
    return {match.group(0).casefold() for match in EN_TOKEN_RE.finditer(str(value or ""))}


def terminology_violations(zolai: Any, english: Any) -> list[str]:
    """Apply Peter's binding terminology rules using exact-token matching."""
    tokens = exact_tokens(zolai)
    token_set = set(tokens)
    english_terms = _english_terms(english)
    violations: list[str] = []
    if "tunni" in token_set:
        violations.append("Tunni is forbidden; use Tuni")
    if "zatui-siavuan" in token_set:
        violations.append("zatui-siavuan is forbidden for doctor")
    if "doctor" in english_terms and not token_set.intersection(DOCTOR_TERMS):
        violations.append("doctor requires Siavuan, siavuanpa, or siavuan-nu")
    if "peanut" in english_terms or "peanuts" in english_terms:
        if "khaini" in token_set:
            violations.append("khaini must never be mapped to peanut")
        elif not token_set.intersection(ACCEPTED_PEANUT):
            violations.append("peanut requires pending-review myaepee or leibe")
    if "leaves" in english_terms and "door" not in english_terms:
        leaf_positions = [i for i, token in enumerate(tokens) if token in LEAF_TERMS]
        if not leaf_positions:
            violations.append("leaves requires singteh or nahteh")
        elif ("with" in english_terms or "in" in english_terms) and not any(
            i + 1 < len(tokens) and tokens[i + 1] == "tawh" for i in leaf_positions
        ):
            violations.append("with/in leaves requires singteh tawh or nahteh tawh")
    return violations


def check_candidate(zolai: str, english: str, pos: str | None = None) -> dict[str, Any]:
    violations = terminology_violations(zolai, english)
    tokens = set(exact_tokens(zolai))
    accepted_pending = bool(
        ({"peanut", "peanuts"} & _english_terms(english))
        and tokens.intersection(ACCEPTED_PEANUT)
    )
    return {
        "zolai": zolai,
        "english": english,
        "pos": pos,
        "tokens": sorted(tokens),
        "accepted": not violations,
        "review_status": "pending_review" if accepted_pending or pos else None,
        "pos_status": "pending_review" if pos else "not_proposed",
        "violations": violations,
    }


def collect_evidence(conn: db.DBConnection) -> dict[str, Any]:
    """Load compact evidence indexes. Occurrence indexes never imply semantics."""
    dictionary: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in _table_rows(
        conn,
        "dictionary",
        ("id", "zolai", "english", "english_clean", "pos", "pos_evidence", "source", "is_deleted"),
    ):
        if not row.get("is_deleted"):
            dictionary[normalize_text(row.get("zolai"))].append(row)

    parallel: set[tuple[str, str]] = set()
    for row in _table_rows(conn, "translations", ("source", "target", "direction")):
        source = normalize_text(row.get("source"))
        target = normalize_text(row.get("target"))
        direction = normalize_text(row.get("direction"))
        pair = (target, source) if direction.startswith("en") else (source, target)
        parallel.add(pair)

    bible_tokens: set[str] = set()
    for row in _table_rows(
        conn,
        "bible_verses",
        ("zo_tdb77", "zo_tedim2010", "zo_tedim1932", "zo_hcl06", "zo_fcl"),
    ):
        for value in row.values():
            bible_tokens.update(exact_tokens(value))

    crawl_tokens: set[str] = set()
    for table, columns in (
        ("articles", ("title", "content", "excerpt")),
        ("foundation_raw_corpus", ("payload",)),
    ):
        for row in _table_rows(conn, table, columns):
            for value in row.values():
                crawl_tokens.update(exact_tokens(value))

    return {
        "dictionary": dictionary,
        "parallel": parallel,
        "bible_tokens": bible_tokens,
        "crawl_tokens": crawl_tokens,
    }


def classify_candidate(row: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    zolai = str(row.get("text") or row.get("zolai") or "")
    english = str(row.get("translation") or row.get("english") or "")
    tokens = set(exact_tokens(zolai))
    violations = terminology_violations(zolai, english)
    classes: set[str] = set()
    details: list[dict[str, Any]] = []

    if not row.get("source_hash") and row.get("kind") == "staging_sentence":
        classes.add("provenance_gap")
    if (normalize_text(zolai), normalize_text(english)) in evidence["parallel"]:
        classes.add("parallel_semantic_support")

    english_terms = _english_terms(english)
    for token in sorted(tokens):
        entries = evidence["dictionary"].get(token, [])
        if entries:
            gloss_supported = False
            for entry in entries:
                gloss_terms = _english_terms(entry.get("english")) | _english_terms(entry.get("english_clean"))
                if english_terms & gloss_terms:
                    gloss_supported = True
                    classes.add("dictionary_gloss_support")
                if entry.get("pos") and entry.get("pos_evidence") != "gemini_browser":
                    classes.add("dictionary_pos_support")
                details.append({
                    "token": token,
                    "dictionary_id": entry.get("id"),
                    "gloss": entry.get("english_clean") or entry.get("english"),
                    "pos": entry.get("pos"),
                    "source": entry.get("source"),
                })
            if (
                not gloss_supported
                and english_terms
                and row.get("kind") != "staging_sentence"
            ):
                classes.add("conflicting_gloss")
        if token in evidence["bible_tokens"]:
            classes.add("bible_attestation_only")
        if token in evidence["crawl_tokens"]:
            classes.add("crawled_attestation_only")

    semantic = classes.intersection({"parallel_semantic_support"})
    if row.get("kind") != "staging_sentence":
        semantic.update(classes.intersection({"dictionary_gloss_support"}))
    if not semantic:
        classes.add("unsupported")
    status = "reject" if violations else "supported_pending_review" if semantic else "attested_only" if classes.intersection(
        {"bible_attestation_only", "crawled_attestation_only"}
    ) else "unsupported"
    return {
        **row,
        "zolai": zolai,
        "english": english,
        "tokens": sorted(tokens),
        "evidence_classes": sorted(classes),
        "evidence": details,
        "violations": violations,
        "decision": status,
        "human_verified": False,
    }


def audit_database(conn: db.DBConnection) -> dict[str, Any]:
    schema = inspect_schema(conn)
    evidence = collect_evidence(conn)
    records: list[dict[str, Any]] = []
    staging = _rows(
        conn,
        "SELECT id, text, translation, pos_tags, source_hash, created_at "
        "FROM foundation_staging_sentences ORDER BY id",
    )
    for row in staging:
        row["kind"] = "staging_sentence"
        records.append(classify_candidate(row, evidence))

    referenced = {token for record in records for token in record["tokens"]}
    placeholders = ",".join("?" for _ in referenced) or "''"
    params = tuple(sorted(referenced))
    gemini_rows = _rows(
        conn,
        "SELECT id, zolai, english, english_clean, pos, pos_evidence, source, creator, "
        "review_status, is_deleted FROM dictionary WHERE is_deleted = 0 AND ("
        "lower(coalesce(pos_evidence,'')) = 'gemini_browser' OR "
        "lower(coalesce(source,'')) LIKE '%gemini%' OR "
        "lower(coalesce(creator,'')) LIKE '%gemini%' OR "
        f"lower(trim(zolai)) IN ({placeholders})) ORDER BY id",
        params,
    )
    for row in gemini_rows:
        row["kind"] = "dictionary_pos_or_referenced_term"
        row["text"] = row.get("zolai")
        row["translation"] = row.get("english_clean") or row.get("english")
        row["source_hash"] = row.get("source")
        records.append(classify_candidate(row, evidence))

    return {
        "script_version": SCRIPT_VERSION,
        "generated_at": stamp(),
        "schema": schema,
        "records": records,
        "counts": {
            "staging_sentences": len(staging),
            "dictionary_candidates": len(gemini_rows),
            "total_candidates": len(records),
            "decisions": dict(Counter(record["decision"] for record in records)),
            "evidence_classes": dict(
                Counter(label for record in records for label in record["evidence_classes"])
            ),
            "violations": sum(bool(record["violations"]) for record in records),
        },
    }


def _snapshot(row: dict[str, Any], columns: Iterable[str]) -> dict[str, Any]:
    return {column: row.get(column) for column in columns}


def build_manifest(conn: db.DBConnection, audit: dict[str, Any], db_path: Path) -> dict[str, Any]:
    operations: list[dict[str, Any]] = []
    for record in audit["records"]:
        if record["kind"] != "staging_sentence" or not record["violations"]:
            continue
        if int(record["id"]) == 1251:
            raise AuditRefused("protected row 1251 unexpectedly failed terminology rules")
        before_columns = ("id", "text", "translation", "pos_tags", "source_hash", "created_at")
        operations.append({
            "action": "delete",
            "table": "foundation_staging_sentences",
            "key": {"id": int(record["id"])},
            "expected_before": _snapshot(record, before_columns),
            "reason": "; ".join(record["violations"]),
        })

    dictionary_rows = _rows(
        conn,
        "SELECT id, zolai, english, english_clean, pos, pos_evidence, source, source_type, "
        "creator, review_status, is_deleted FROM dictionary WHERE is_deleted = 0",
    )
    by_term = {normalize_text(row["zolai"]): row for row in normalized_dedup(dictionary_rows, "zolai")}

    leibe = by_term.get("leibe")
    if leibe:
        gloss = _english_terms(leibe.get("english")) | _english_terms(leibe.get("english_clean"))
        if "peanut" not in gloss and "peanuts" not in gloss:
            raise AuditRefused("existing leibe has a conflicting non-peanut sense; refusing overwrite")
        changes = {}
        for column, value in {
            "review_status": "pending_review",
            "source_type": "owner_correction",
            "creator": "peter_source_correction",
        }.items():
            if leibe.get(column) in (None, "", "unknown") and leibe.get(column) != value:
                changes[column] = value
        if changes:
            operations.append({
                "action": "update",
                "table": "dictionary",
                "key": {"id": int(leibe["id"])},
                "expected_before": _snapshot(leibe, leibe.keys()),
                "set": changes,
                "reason": "Peter-source peanut term; pending review, not fluent-speaker verified",
            })

    myaepee = by_term.get("myaepee")
    if myaepee:
        gloss = _english_terms(myaepee.get("english")) | _english_terms(myaepee.get("english_clean"))
        if not ({"peanut", "peanuts"} & gloss):
            raise AuditRefused("existing myaepee has a conflicting non-peanut sense; refusing overwrite")
    else:
        operations.append({
            "action": "insert",
            "table": "dictionary",
            "dedup": {"column": "zolai", "normalized": "myaepee"},
            "values": {
                "zolai": "myaepee",
                "english": "peanut",
                "english_clean": "peanut",
                "pos": "",
                "pos_evidence": "unknown",
                "source": "peter_correction",
                "source_type": "owner_correction",
                "creator": "peter_source_correction",
                "review_status": "pending_review",
                "zvs_compliance_status": "pending",
                "confidence": None,
                "created_at": stamp(),
                "updated_at": stamp(),
            },
            "reason": "Peter-source Myanmar loan မြေပဲ; pending review, not fluent-speaker verified",
        })

    khaini = by_term.get("khaini")
    if khaini and khaini.get("pos") and khaini.get("pos_evidence") == "gemini_browser":
        operations.append({
            "action": "update",
            "table": "dictionary",
            "key": {"id": int(khaini["id"])},
            "expected_before": _snapshot(khaini, khaini.keys()),
            "set": {"pos": "", "pos_evidence": "unknown", "review_status": "pending_review"},
            "reason": "remove unsupported Gemini-only khaini POS derived from rejected usage",
        })

    return {
        "manifest_version": 1,
        "script_version": SCRIPT_VERSION,
        "generated_at": stamp(),
        "database": str(db_path.resolve()),
        "database_size": db_path.stat().st_size,
        "operations": operations,
        "rollback": "Restore deleted/updated rows from each expected_before object; delete inserted rows by normalized dedup key.",
    }


def _where(values: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses, params = [], []
    for column, value in values.items():
        clauses.append(f'"{column}" IS ?')
        params.append(value)
    return " AND ".join(clauses), params


def apply_manifest(db_path: Path, manifest: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    if manifest.get("manifest_version") != 1 or manifest.get("script_version") != SCRIPT_VERSION:
        raise AuditRefused("unsupported manifest or script version")
    if Path(str(manifest.get("database", ""))).resolve() != db_path.resolve():
        raise AuditRefused("manifest database path does not match apply target")

    conn = db.connect(db_path, timeout=60, isolation_level=None)
    applied: list[dict[str, Any]] = []
    try:
        inspect_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            for operation in manifest.get("operations", []):
                table = operation["table"]
                action = operation["action"]
                if table not in {"foundation_staging_sentences", "dictionary"}:
                    raise AuditRefused(f"table {table} is not writable by this gate")
                if action in {"delete", "update"}:
                    where, params = _where(operation["expected_before"])
                    matches = int(conn.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE {where}', params
                    ).fetchone()[0])
                    if matches != 1:
                        raise AuditRefused(
                            f"expected-before drift for {table} {operation['key']}: matched {matches}"
                        )
                    key_where, key_params = _where(operation["key"])
                    if action == "delete":
                        conn.execute(f'DELETE FROM "{table}" WHERE {key_where}', key_params)
                    else:
                        updates = operation["set"]
                        set_sql = ", ".join(f'"{column}" = ?' for column in updates)
                        conn.execute(
                            f'UPDATE "{table}" SET {set_sql} WHERE {key_where}',
                            [*updates.values(), *key_params],
                        )
                    row_id = int(next(iter(operation["key"].values())))
                    old_value = json.dumps(operation["expected_before"], ensure_ascii=False, sort_keys=True)
                    new_value = "DELETED" if action == "delete" else json.dumps(operation["set"], ensure_ascii=False, sort_keys=True)
                elif action == "insert":
                    dedup = operation["dedup"]
                    existing = conn.execute(
                        f'SELECT id FROM "{table}" WHERE lower(trim("{dedup["column"]}")) = ?',
                        (dedup["normalized"],),
                    ).fetchall()
                    if existing:
                        raise AuditRefused(f"normalized dedup drift for {dedup['normalized']}")
                    values = operation["values"]
                    columns = list(values)
                    placeholders = ", ".join("?" for _ in columns)
                    cursor = conn.execute(
                        f'INSERT INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in columns)}) '
                        f"VALUES ({placeholders})",
                        list(values.values()),
                    )
                    row_id = int(cursor.lastrowid)
                    old_value = ""
                    new_value = json.dumps(values, ensure_ascii=False, sort_keys=True)
                else:
                    raise AuditRefused(f"unsupported action {action}")
                conn.execute(
                    "INSERT INTO data_audit_log "
                    "(table_name, row_id, field, old_value, new_value, changed_at, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (table, row_id, "gemini_evidence_gate", old_value, new_value, stamp(), operation["reason"]),
                )
                applied.append({"action": action, "table": table, "row_id": row_id})
            if dry_run:
                conn.execute("ROLLBACK")
            else:
                conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return {"dry_run": dry_run, "would_apply" if dry_run else "applied": applied}


def write_outputs(
    audit: dict[str, Any],
    manifest: dict[str, Any],
    jsonl_path: Path,
    schema_path: Path,
    health_path: Path,
    manifest_path: Path,
) -> None:
    for path in (jsonl_path, schema_path, health_path, manifest_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for record in audit["records"]:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    schema_lines = [
        "# Gemini staging schema check — 2026-12-30", "", "Status: PASS (fail-closed required schema present).", "",
    ]
    for table, columns in audit["schema"].items():
        schema_lines.append(f"- `{table}`: {len(columns)} columns; required columns present")
    schema_lines.extend(["", "Violations: 0.", ""])
    schema_path.write_text("\n".join(schema_lines), encoding="utf-8")

    counts = audit["counts"]
    health_lines = [
        "# Dataset health — 2026-12-30", "",
        "Gemini staging remains candidate data. No row in this report is fluent-speaker verified.", "",
        f"- Staging sentences audited: {counts['staging_sentences']}",
        f"- Dictionary/POS or referenced-term candidates audited: {counts['dictionary_candidates']}",
        f"- Terminology violations: {counts['violations']}",
        f"- Planned guarded mutations: {len(manifest['operations'])}",
        "", "## Decisions", "",
    ]
    for label, count in sorted(counts["decisions"].items()):
        health_lines.append(f"- `{label}`: {count}")
    health_lines.extend(["", "## Evidence classes", ""])
    for label in EVIDENCE_CLASSES:
        health_lines.append(f"- `{label}`: {counts['evidence_classes'].get(label, 0)}")
    health_lines.extend([
        "", "Bible and crawled occurrence classes are attestation only. They do not support meaning, POS, or human verification.",
        "", "Licensing: dictionary, Bible, crawl, and generated-source licenses remain mixed or incomplete; NEEDS REVIEW before export or publication.",
        "", "Split leakage: not evaluated because this pass does not rewrite training exports; NEEDS REVIEW before training use.", "",
    ])
    health_path.write_text("\n".join(health_lines), encoding="utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    audit_parser = sub.add_parser("audit", help="read-only audit and report/manifest generation")
    audit_parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    audit_parser.add_argument("--jsonl", type=Path, default=DEFAULT_DRAFTS / "gemini-staging-audit-2026-12-30.jsonl")
    audit_parser.add_argument("--schema-report", type=Path, default=DEFAULT_DRAFTS / "schema-check-2026-12-30.md")
    audit_parser.add_argument("--health-report", type=Path, default=DEFAULT_DRAFTS / "dataset-health-2026-12-30.md")
    audit_parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    check_parser = sub.add_parser("check-candidate", help="check one candidate without DB writes")
    check_parser.add_argument("zolai")
    check_parser.add_argument("english")
    check_parser.add_argument("--pos")
    apply_parser = sub.add_parser("apply", help="dry-run or atomically apply a generated manifest")
    apply_parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    apply_parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    apply_parser.add_argument("--execute", action="store_true", help="commit; default rolls back as dry-run")
    args = parser.parse_args(argv)
    try:
        if args.mode == "check-candidate":
            print(json.dumps(check_candidate(args.zolai, args.english, args.pos), ensure_ascii=False, indent=2))
            return 0
        if args.mode == "apply":
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            print(json.dumps(apply_manifest(args.db, manifest, dry_run=not args.execute), ensure_ascii=False, indent=2))
            return 0
        conn = connect_read_only(args.db)
        try:
            audit = audit_database(conn)
            manifest = build_manifest(conn, audit, args.db)
        finally:
            conn.close()
        write_outputs(audit, manifest, args.jsonl, args.schema_report, args.health_report, args.manifest)
        print(json.dumps({"counts": audit["counts"], "manifest_operations": len(manifest["operations"])}, indent=2))
        return 0
    except (AuditRefused, db.Error, OSError, json.JSONDecodeError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
