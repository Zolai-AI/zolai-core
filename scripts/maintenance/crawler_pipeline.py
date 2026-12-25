#!/usr/bin/env python3
"""
Zolai Crawler Pipeline — runs all available crawlers and converts output
into individual JSON files the heartbeat worker can ingest.

Pipeline:
  1. Run crawl_all_news.py (ZomiDaily + Tongsan WordPress API)
  2. Run zomidaily_master.py (ZomiDaily master scraper)
  3. Run fetch_rvasia_tedim.py (RVAsia Catholic readings)
  4. Run tedim_hymn_scraper.py (Tedim hymns)
  5. Run fetch_tongdot_dictionary.py (TongDot dictionary)
  6. Convert all JSONL output → individual JSON files in data/raw/zomidaily/
  7. Run heartbeat_worker.py --once to load sentences into canonical_sentences

Follows the Zolai Agent Learning Loop contract:
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- Only INSERTs into canonical_sentences (heartbeat worker does this)
- No destructive writes
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from zolai.data import db  # noqa: E402
from zolai.config import config  # noqa: E402

CRAWLERS_DIR = PROJECT_ROOT / "scripts" / "crawlers"
DATA_DIR = config.paths.data
RAW_DIR = DATA_DIR / "raw" / "zomidaily"
CRAWL_OUTPUT_DIR = PROJECT_ROOT / "data" / "history" / "crawls"
PIPELINE_LOG = DATA_DIR / "logs" / "crawler-pipeline.log"

# ── Crawler scripts to run (in order) ────────────────────────────────────────
CRAWLER_SCRIPTS = [
    {"name": "crawl_all_news.py",      "args": [], "output": CRAWL_OUTPUT_DIR / "zomidaily_live_crawl.jsonl"},
    {"name": "zomidaily_master.py",    "args": ["--pages", "10"], "output": CRAWL_OUTPUT_DIR / "zomidaily_live_crawl.jsonl"},
    {"name": "fetch_rvasia_tedim.py",  "args": [], "output": CRAWL_OUTPUT_DIR / "rvasia_tedim.jsonl"},
    {"name": "tedim_hymn_scraper.py",  "args": [], "output": CRAWL_OUTPUT_DIR / "tedim_hymns.jsonl"},
    {"name": "fetch_tongdot_dictionary.py", "args": [], "output": CRAWL_OUTPUT_DIR / "tongdot_dictionary.jsonl"},
]


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    PIPELINE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(PIPELINE_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_crawler(script_name: str, args: list[str]) -> tuple[int, str, str]:
    """Run a crawler script. Returns (returncode, stdout, stderr)."""
    script = CRAWLERS_DIR / script_name
    if not script.exists():
        log(f"[skip] {script_name}: not found")
        return -1, "", f"not found: {script}"
    log(f"[run] {script_name} {' '.join(args)}")
    try:
        result = subprocess.run(
            [sys.executable, str(script)] + args,
            capture_output=True, text=True, timeout=600,
            cwd=str(PROJECT_ROOT),
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timeout after 600s"
    except Exception as exc:  # noqa: BLE001
        return -1, "", str(exc)


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def convert_jsonl_to_individual(jsonl_path: Path, source_tag: str) -> int:
    """Convert a JSONL crawler output file into individual JSON files
    in the heartbeat input directory (data/raw/zomidaily/)."""
    if not jsonl_path.exists():
        log(f"[skip] {jsonl_path}: not found")
        return 0

    articles_dir = RAW_DIR / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)

    # Load existing IDs to avoid duplicates
    existing: set[str] = set()
    for f in articles_dir.glob("*.json"):
        existing.add(f.stem)

    written = 0
    skipped = 0
    with open(jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Build a unique ID from the record
            pid = str(obj.get("id", obj.get("wp_id", obj.get("post_id", ""))))
            if not pid:
                pid = source_hash(json.dumps(obj, ensure_ascii=False)[:200])

            if pid in existing:
                skipped += 1
                continue
            existing.add(pid)

            # Extract text content
            content = obj.get("content", "") or obj.get("text", "") or obj.get("body", "")
            title = obj.get("title", "") or obj.get("title", {}).get("rendered", "") if isinstance(obj.get("title"), dict) else obj.get("title", "")
            full_text = f"{title}\n{content}".strip() if title else content

            if not full_text or len(full_text) < 10:
                continue

            record = {
                "id": pid,
                "title": title,
                "content": full_text,
                "source": source_tag,
                "source_file": jsonl_path.name,
                "link": obj.get("link", ""),
                "date": obj.get("date", ""),
                "scraped_at": datetime.now(timezone.utc).isoformat(),
                "word_count": len(full_text.split()),
            }

            out_path = articles_dir / f"{pid}.json"
            with open(out_path, "w", encoding="utf-8") as out:
                json.dump(record, out, ensure_ascii=False, indent=2)
            written += 1

    log(f"[convert] {jsonl_path.name}: {written} new, {skipped} skipped → {articles_dir}")
    return written


def run_heartbeat_once(dry_run: bool = False) -> dict:
    """Run the heartbeat worker once to load sentences into the DB."""
    from scripts.maintenance.heartbeat_worker import heartbeat_once  # noqa: E402
    return heartbeat_once(dry_run=dry_run)


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Zolai Crawler Pipeline")
    parser.add_argument("--once", action="store_true", help="run one pipeline pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    parser.add_argument("--skip-heartbeat", action="store_true", help="skip heartbeat step after crawling")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    log("═══ crawler pipeline start ═══")

    total_new = 0
    for crawler in CRAWLER_SCRIPTS:
        rc, stdout, stderr = run_crawler(crawler["name"], crawler["args"])
        if rc != 0:
            log(f"[warn] {crawler['name']} exited with code {rc}")
            if stderr:
                for line in stderr.strip().splitlines()[-5:]:
                    log(f"  stderr: {line[:200]}")
        # Convert output regardless of return code (partial output may exist)
        total_new += convert_jsonl_to_individual(crawler["output"], crawler["name"])

    log(f"[pipeline] total new articles: {total_new}")

    # Run heartbeat to load new sentences into DB
    if not args.skip_heartbeat:
        log("[run] heartbeat worker (loading new sentences into DB)")
        hb_summary = run_heartbeat_once(dry_run=dry_run)
        log(f"[heartbeat] extracted={hb_summary['sentences_extracted']} "
            f"inserted={hb_summary['sentences_inserted']} "
            f"skipped={hb_summary['sentences_skipped']} "
            f"status={hb_summary.get('status', 'unknown')}")

    elapsed = time.time() - time.time()  # placeholder
    log("═══ crawler pipeline end ═══")


if __name__ == "__main__":
    main()
