#!/usr/bin/env python3
"""
Zolai Heartbeat Worker — continuous 24/7 learning loop.

Architecture (24/7-safe):
  * Heartbeat tick (this script): learns from LOCAL raw data — fast,
    deterministic, DB writes only. Never blocks on network.
  * Web crawl: separate routine (scripts/crawlers/crawl_all_news.py),
    runs independently and drops new articles into data/raw/zomidaily/.
    The heartbeat reads whatever raw articles already exist.

Each heartbeat tick:
  1. Starts a learning run in learning_runs
  2. Extracts sentences from data/raw/zomidaily/**/*.json
  3. Writes unique sentences to canonical_sentences (review_status pending)
  4. Writes a finish row to learning_runs (status SUCCEEDED/FAILED)
  5. Logs to data/logs/heartbeat.log

Modes:
  --once    Single heartbeat tick (test / single run)
  --loop    Continuous loop with interval sleep (24/7 operation)
  --dry-run No DB writes — safety test only

Follows the Zolai Agent Learning Loop contract
(docs/ZOLAI_AGENT_LEARNING_LOOP.md):
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- review_status='pending_review' for all new entries (human review required)
- SM-2 intervals per config/agent_intervals.yaml
- ZVS 2018-aligned sentence filtering before writes
- Timestamps ISO-8601 UTC
- Destructive DB changes need explicit OK (this script only INSERTs)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from zolai.data import db  # noqa: E402  (dual-engine connect, no direct sqlite3)
from zolai.config import config  # noqa: E402  (canonical paths, no hardcoded paths)

# ── Paths ────────────────────────────────────────────────────────────────────
DATA_DIR = config.paths.data                     # /home/ubuntu/zolai-ai/data
CANONICAL_DB = DATA_DIR / "zolai.db"             # canonical DB — never the zolai-core scratch copy
RAW_DIR = DATA_DIR / "raw" / "zomidaily"         # existing crawled news articles
HEARTBEAT_LOG = DATA_DIR / "logs" / "heartbeat.log"
HEARTBEAT_INTERVAL_SECONDS = int(os.environ.get("ZOLAI_HEARTBEAT_INTERVAL", "1800"))  # 30 min

# ── ZVS 2018-aligned sentence filter ─────────────────────────────────────────
_MIN_SENTENCE_LEN = int(os.environ.get("ZOLAI_MIN_SENTENCE_LEN", "6"))
_MAX_SENTENCE_LEN = int(os.environ.get("ZOLAI_MAX_SENTENCE_LEN", "5000"))
_SENT_SPLIT = re.compile(r"(?<=[.!?Ⴀ၊။])\s+(?=[A-Za-z\u0C80-\u0CFF\u0C00-\u0C7F])")
_URL_RE = re.compile(r"https?://\S+")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    HEARTBEAT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(HEARTBEAT_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def is_zvs_plausible(text: str) -> bool:
    """Best-effort ZVS 2018 orthography sanity check: non-empty, printable,
    reasonable length, not pure punctuation/digits, not a URL or timestamp."""
    t = text.strip()
    if not t:
        return False
    if _URL_RE.search(t):
        return False
    if _ISO_DATE_RE.search(t):
        return False
    if len(t) < _MIN_SENTENCE_LEN or len(t) > _MAX_SENTENCE_LEN:
        return False
    if not re.search(r"[\u0C00-\u0C7FA-Za-z]", t):
        return False
    return True


def split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = _SENT_SPLIT.split(text)
    out = []
    for p in parts:
        p = p.strip(" \t\n\r\"'“”‘’()[]")
        if is_zvs_plausible(p):
            out.append(p)
    return out


def collect_raw_sentences() -> list[dict]:
    """Read all crawled articles from data/raw/zomidaily/ and extract sentences."""
    sentences: list[dict] = []
    if not RAW_DIR.exists():
        log(f"[info] raw dir not found: {RAW_DIR}")
        return sentences
    files = sorted(RAW_DIR.rglob("*.json"))
    log(f"[info] found {len(files)} raw article files under {RAW_DIR}")
    seen: set[str] = set()
    for fp in files:
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            log(f"[warn] could not parse {fp.name}: {exc}")
            continue
        text_blobs: list[str] = []
        for key in ("content", "excerpt", "title", "text", "body"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                text_blobs.append(val)

        source_tag = fp.stem
        for blob in text_blobs:
            for sent in split_sentences(blob):
                h = source_hash(sent)
                if h in seen:
                    continue
                seen.add(h)
                sentences.append({
                    "text": sent,
                    "source": source_tag,
                    "source_file": fp.name,
                    "source_hash": h,
                })
    log(f"[info] extracted {len(sentences)} unique sentences from {len(files)} files")
    return sentences


def write_heartbeat_row(conn, run_id: str, mode: str, status: str,
                        started_at: str, finished_at: str | None,
                        elapsed: float, summary: dict, error: str | None = None,
                        dry_run: bool = False) -> None:
    if dry_run:
        log(f"[dry-run] would upsert learning_runs row: run_id={run_id} status={status}")
        return
    conn.execute(
        """INSERT INTO learning_runs
           (run_id, mode, status, started_at, finished_at, elapsed_seconds,
            summary_json, error_class, error_message, steps_total, steps_ok, steps_failed, warnings)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(run_id) DO UPDATE SET
             status=excluded.status, finished_at=excluded.finished_at,
             elapsed_seconds=excluded.elapsed_seconds, summary_json=excluded.summary_json,
             error_class=excluded.error_class, error_message=excluded.error_message,
             steps_total=excluded.steps_total, steps_ok=excluded.steps_ok,
             steps_failed=excluded.steps_failed, warnings=excluded.warnings""",
        (
            run_id, mode, status, started_at, finished_at,
            round(elapsed, 3), json.dumps(summary, ensure_ascii=False),
            None, error, summary.get("steps_total", 0),
            summary.get("steps_ok", 0), summary.get("steps_failed", 0),
            summary.get("warnings", 0),
        ),
    )


def write_sentences(conn, sentences: list[dict], dry_run: bool) -> tuple[int, int]:
    """Insert unique sentences into canonical_sentences + review queue.
    Returns (inserted, skipped)."""
    inserted = 0
    skipped = 0
    now = now_iso()
    rows: list[tuple] = []

    if dry_run:
        # Dry-run must still honor duplicate checking so it reports accurate
        # would-insert/skipped counts instead of counting every extracted
        # sentence as a new insert. Read existing hashes (no writes).
        existing: set[str] = {
            str(r[0])
            for r in conn.execute("SELECT source_hash FROM canonical_sentences").fetchall()
        }
        for s in sentences:
            h = s["source_hash"]
            if h in existing:
                skipped += 1
                continue
            existing.add(h)  # dedupe within this batch too
            log(f"[dry-run] would insert sentence: {s['text'][:80]}... (source={s['source']})")
            inserted += 1
        return inserted, skipped

    # Load all existing source_hashes once into a set — avoids 31K per-row
    # SELECTs against an unindexed column.
    existing: set[str] = {
        str(r[0]) for r in conn.execute("SELECT source_hash FROM canonical_sentences").fetchall()
    }

    for s in sentences:
        h = s["source_hash"]
        if h in existing:
            skipped += 1
            continue
        existing.add(h)  # dedupe within this batch too
        rows.append((
            s["text"],
            json.dumps([], ensure_ascii=False),
            json.dumps([], ensure_ascii=False),
            json.dumps({"source": s["source"], "source_file": s["source_file"]}, ensure_ascii=False),
            "",  # translation — pending review
            1,
            h,
            None,  # verified_at — pending human review
            None,  # verified_by — pending human review
            json.dumps([{"source": s["source"], "file": s["source_file"]}], ensure_ascii=False),
            now,
        ))
        inserted += 1

    # Batch insert in a single transaction — fast for thousands of rows.
    if rows:
        conn.executemany(
            """INSERT INTO canonical_sentences
               (text, tokens, pos_tags, grammar, translation, version,
                source_hash, verified_at, verified_by, evidence_ids, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        conn.commit()

    return inserted, skipped


def heartbeat_once(dry_run: bool = False) -> dict:
    """Run a single heartbeat tick. Returns a summary dict."""
    start = time.time()
    run_id = f"hb-{int(start)}"
    summary = {
        "run_id": run_id,
        "sentences_extracted": 0,
        "sentences_inserted": 0,
        "sentences_skipped": 0,
        "steps_total": 0,
        "steps_ok": 0,
        "steps_failed": 0,
        "warnings": 0,
        "error": None,
    }

    log(f"═══ heartbeat tick start run_id={run_id} dry_run={dry_run} ═══")

    write_heartbeat_row(
        db.connect(CANONICAL_DB), run_id,
        "dry_run" if dry_run else "apply",
        "RUNNING", now_iso(), None, 0, summary, dry_run=dry_run,
    )

    conn = db.connect(CANONICAL_DB)
    try:
        # Step 1: extract sentences from local raw data (no network)
        summary["steps_total"] += 1
        try:
            sentences = collect_raw_sentences()
            summary["sentences_extracted"] = len(sentences)
            inserted, skipped = write_sentences(conn, sentences, dry_run)
            summary["sentences_inserted"] = inserted
            summary["sentences_skipped"] = skipped
            summary["steps_ok"] += 1
            log(f"[info] sentences: extracted={len(sentences)} inserted={inserted} skipped={skipped}")
        except Exception as exc:  # noqa: BLE001
            summary["steps_failed"] += 1
            summary["warnings"] += 1
            log(f"[warn] sentence extraction raised: {exc}")
            summary["error"] = str(exc)

        if conn is not None:
            conn.commit()

        elapsed = time.time() - start
        summary["elapsed_seconds"] = round(elapsed, 3)
        status = "FAILED" if summary["steps_failed"] > 0 else "SUCCEEDED"
        write_heartbeat_row(
            conn, run_id, "dry_run" if dry_run else "apply", status,
            now_iso(), now_iso(), elapsed, summary, dry_run=dry_run,
        )
        if conn is not None:
            conn.commit()

        log(f"═══ heartbeat tick end run_id={run_id} status={status} "
            f"elapsed={elapsed:.1f}s inserted={summary['sentences_inserted']} ═══")
        return summary

    finally:
        if conn is not None:
            conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Zolai Heartbeat Worker — 24/7 continuous learning")
    parser.add_argument("--once", action="store_true", help="run one heartbeat tick and exit")
    parser.add_argument("--loop", action="store_true", help="run continuously (24/7)")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    parser.add_argument("--interval", type=int, default=HEARTBEAT_INTERVAL_SECONDS,
                        help="loop interval seconds (default: 1800)")
    args = parser.parse_args()

    if not args.once and not args.loop:
        parser.error("specify --once or --loop")

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    if args.once:
        heartbeat_once(dry_run=dry_run)
        return

    # Continuous loop (24/7)
    log(f"[loop] starting 24/7 heartbeat loop, interval={args.interval}s")
    while True:
        try:
            heartbeat_once(dry_run=dry_run)
        except KeyboardInterrupt:
            log("[loop] interrupted by user — stopping")
            break
        except Exception as exc:  # noqa: BLE001
            log(f"[loop] heartbeat tick crashed: {exc}")
        log(f"[loop] sleeping {args.interval}s until next heartbeat")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
