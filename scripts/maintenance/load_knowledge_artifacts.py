#!/usr/bin/env python3
"""
Zolai Knowledge & Linguistic Artifact Loader (engineering lane).

Imports all teammate-produced knowledge/linguistic data files into the canonical
DB (/home/ubuntu/zolai-ai/data/zolai.db) so they are queryable and usable by the
system, not just sitting as loose JSONL/Markdown files.

Loads:
  * data/translations/*.jsonl        -> canonical_sentences + translations table
  * data/training/exports/sentences-consolidated-*.jsonl -> canonical_sentences
  * data/context/*.md                -> knowledge_claims (context pack summary)
  * data/context/model-readiness-*.md -> knowledge_claims

Writes follow the Zolai Agent Learning Loop contract
(docs/ZOLAI_AGENT_LEARNING_LOOP.md):
- Canonical DB via zolai.data.db.connect() — NEVER direct sqlite3
- All new entries pending human review (translation left empty / review_status unverified)
- ISO-8601 UTC timestamps via zolai.data.db.now_iso()
- De-duplicated by source_hash / content_hash (idempotent re-runs)
- Only INSERTs (no destructive writes)

Modes:
  --once    Single load pass (default)
  --dry-run No DB writes — safety test

Heartbeat log: data/logs/knowledge-loader.log
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from zolai.data import db  # noqa: E402  (dual-engine connect, no direct sqlite3)
from zolai.config import config  # noqa: E402  (canonical paths)

DATA_DIR = config.paths.data
TRANSLATIONS_DIR = DATA_DIR / "translations"
EXPORTS_DIR = DATA_DIR / "training" / "exports"
CONTEXT_DIR = DATA_DIR / "context"
LOADER_LOG = DATA_DIR / "logs" / "knowledge-loader.log"

VERSION = 1


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    LOADER_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOADER_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def content_hash(a: str, b: str) -> str:
    return hashlib.sha256((a + "\0" + b).encode("utf-8")).hexdigest()[:16]


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:  # noqa: BLE001
                log(f"[warn] skip unparseable line in {path.name}: {exc}")
    return rows


def load_sentences(conn, dry_run: bool, existing: set[str]) -> dict:
    """Load sentence artifacts into canonical_sentences. Returns summary dict."""
    summary = {
        "files": 0,
        "rows_seen": 0,
        "inserted": 0,
        "skipped_duplicate": 0,
        "skipped_no_text": 0,
    }

    sentence_files = [
        EXPORTS_DIR / "sentences-consolidated-improved-2026-12-26.jsonl",
        EXPORTS_DIR / "sentences-consolidated-styled-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-consolidated-reviewed-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-reviewed-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-styled-2026-12-26.jsonl",
    ]

    rows_to_insert: list[tuple] = []
    now = now_iso()

    for fp in sentence_files:
        if not fp.exists():
            log(f"[info] not found, skipping: {fp.name}")
            continue
        summary["files"] += 1
        records = read_jsonl(fp)
        log(f"[info] {fp.name}: {len(records)} records")

        for rec in records:
            summary["rows_seen"] += 1
            # Normalize the Zolai text field across file schemas.
            text = rec.get("zolai") or rec.get("text") or ""
            text = (text or "").strip()
            if not text:
                summary["skipped_no_text"] += 1
                continue
            h = source_hash(text)
            if h in existing:
                summary["skipped_duplicate"] += 1
                continue
            existing.add(h)

            translation = rec.get("translation_en") or rec.get("translation") or rec.get("english") or ""
            source = rec.get("source") or rec.get("source_note") or fp.stem
            evidence = {
                "item_id": rec.get("item_id") or rec.get("id"),
                "source": source,
                "source_file": fp.name,
                "spelling_status": rec.get("spelling_status"),
                "spelling_notes": rec.get("spelling_notes"),
                "review_status": rec.get("review_status"),
                "style": rec.get("style") or rec.get("writing_style"),
                "public_release": rec.get("public_release", False),
                "is_generated": rec.get("is_generated", False),
            }
            evidence = {k: v for k, v in evidence.items() if v is not None}

            rows_to_insert.append((
                text,
                json.dumps([], ensure_ascii=False),      # tokens — later NLP pass
                json.dumps([], ensure_ascii=False),      # pos_tags — later NLP pass
                json.dumps({"source_file": fp.name, "source": source}, ensure_ascii=False),
                translation,                              # may be empty = pending review
                VERSION,
                h,
                None,                                     # verified_at — pending human review
                None,                                     # verified_by — pending human review
                json.dumps([evidence], ensure_ascii=False),
                now,
            ))
            summary["inserted"] += 1

    if dry_run:
        log(f"[dry-run] would insert {summary['inserted']} sentences")
        return summary

    if rows_to_insert:
        conn.executemany(
            """INSERT INTO canonical_sentences
               (text, tokens, pos_tags, grammar, translation, version,
                source_hash, verified_at, verified_by, evidence_ids, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows_to_insert,
        )
        conn.commit()

    return summary


def load_translations(conn, dry_run: bool, existing: set[str]) -> dict:
    """Load translation/QA pairs into the translations table."""
    summary = {
        "files": 0,
        "rows_seen": 0,
        "inserted": 0,
        "skipped_duplicate": 0,
    }

    translation_files = [
        TRANSLATIONS_DIR / "tedim-en-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-reviewed-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-styled-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "tedim-en-consolidated-reviewed-2026-12-26.jsonl",
        TRANSLATIONS_DIR / "qa-form-gemini-browser-2026-12-26.jsonl",
    ]

    rows_to_insert: list[tuple] = []
    now = now_iso()

    for fp in translation_files:
        if not fp.exists():
            log(f"[info] not found, skipping: {fp.name}")
            continue
        summary["files"] += 1
        records = read_jsonl(fp)
        log(f"[info] {fp.name}: {len(records)} records")

        for rec in records:
            summary["rows_seen"] += 1
            zolai = (rec.get("zolai") or rec.get("text") or "").strip()
            english = (rec.get("translation_en") or rec.get("english") or rec.get("answer") or "").strip()
            if not zolai and not english:
                continue
            h = content_hash(zolai, english)
            if h in existing:
                summary["skipped_duplicate"] += 1
                continue
            existing.add(h)

            reference = rec.get("item_id") or rec.get("id") or fp.stem
            rows_to_insert.append((
                zolai,
                english,
                "zolai->en",
                str(reference),
                0.5,            # confidence — pending fluent-speaker review
                None,           # myanmar — not available
                VERSION,
                now,
                now,
                h,
            ))
            summary["inserted"] += 1

    if dry_run:
        log(f"[dry-run] would insert {summary['inserted']} translations")
        return summary

    if rows_to_insert:
        conn.executemany(
            """INSERT INTO translations
               (source, target, direction, reference, confidence, myanmar,
                version, created_at, updated_at, content_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows_to_insert,
        )
        conn.commit()

    return summary


def load_context_claims(conn, dry_run: bool) -> dict:
    """Store context pack / model-readiness summaries as knowledge_claims."""
    summary = {"files": 0, "inserted": 0}
    now = now_iso()

    claims: list[tuple] = []

    context_pack = CONTEXT_DIR / "zolai-context-pack-2026-12-26.md"
    if context_pack.exists():
        summary["files"] += 1
        text = context_pack.read_text(encoding="utf-8")
        claims.append((
            "context_pack",
            "zolai-context-pack",
            "summary",
            text[:4000],  # object column; cap length
            0.8,
            "unreviewed",
            json.dumps([{"file": context_pack.name}], ensure_ascii=False),
            json.dumps([context_pack.name], ensure_ascii=False),
            "Daily Zolai context pack built by team; pending fluent-speaker review.",
            VERSION,
            now,
            now,
        ))

    readiness = CONTEXT_DIR / "model-readiness-2026-12-26.md"
    if readiness.exists():
        summary["files"] += 1
        text = readiness.read_text(encoding="utf-8")
        claims.append((
            "model_readiness",
            "zolai-model-readiness",
            "summary",
            text[:4000],
            0.5,
            "unreviewed",
            json.dumps([{"file": readiness.name}], ensure_ascii=False),
            json.dumps([readiness.name], ensure_ascii=False),
            "Model readiness checklist (~2/5); needs cultural context + round-trip verification.",
            VERSION,
            now,
            now,
        ))

    if dry_run:
        log(f"[dry-run] would insert {len(claims)} knowledge claims")
        return summary

    if claims:
        conn.executemany(
            """INSERT OR IGNORE INTO knowledge_claims
               (claim_type, subject, predicate, object, confidence, status,
                evidence_ids, source_ids, notes, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            claims,
        )
        conn.commit()

    summary["inserted"] = len(claims)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Load Zolai knowledge/linguistic artifacts into zolai.db")
    parser.add_argument("--once", action="store_true", help="run a single load pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    args = parser.parse_args()
    if not args.once:
        parser.error("specify --once")

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    start = time.time()
    log("═══ knowledge loader start ═══")

    conn = None if dry_run else db.connect()

    # Load existing hashes once (idempotent re-runs); empty set in dry-run.
    existing: set[str] | None = set() if dry_run else None
    if conn is not None and existing is None:
        existing = {
            str(r[0]) for r in conn.execute("SELECT source_hash FROM canonical_sentences").fetchall()
        } | {
            str(r[0]) for r in conn.execute("SELECT content_hash FROM translations").fetchall()
        }

    try:
        s_sent = load_sentences(conn, dry_run, existing)
        s_tr = load_translations(conn, dry_run, existing)
        s_kc = load_context_claims(conn, dry_run)

        elapsed = time.time() - start
        log(f"[result] sentences: files={s_sent['files']} seen={s_sent['rows_seen']} "
            f"inserted={s_sent['inserted']} dup={s_sent['skipped_duplicate']} "
            f"no_text={s_sent['skipped_no_text']}")
        log(f"[result] translations: files={s_tr['files']} seen={s_tr['rows_seen']} "
            f"inserted={s_tr['inserted']} dup={s_tr['skipped_duplicate']}")
        log(f"[result] knowledge claims: files={s_kc['files']} inserted={s_kc['inserted']}")
        log(f"═══ knowledge loader end status=SUCCEEDED elapsed={elapsed:.1f}s ═══")
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
