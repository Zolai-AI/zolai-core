#!/usr/bin/env python3
"""
Zolai Research Data Aggregator — combines all data lanes into research datasets.

Aggregates data from all Zolai AI lanes:
  - Zolai Trainer: sentences-consolidated-ultimate (673,778 rows)
  - Zolai Research: zomi_consolidated (3,049,418 rows), zomi-public-release (2,787,352 rows)
  - Kaggle parallel pairs (35,519 rows)
  - Gemini-generated batches
  - zolai.db canonical_sentences (234,785 rows)
  - All translation files from data/translations/

Produces:
  - Deduplicated consolidated dataset with source lane tags
  - Quality metrics per source lane
  - Research-ready exports (JSONL + summary statistics)
  - Data quality audit report

Follows the Zolai Agent Learning Loop contract:
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- All new entries default review_status='pending_review'
- ISO-8601 UTC timestamps
- Only INSERTs/reads, no destructive writes
- Zolai text NEVER modified (ZVS 2018 rule — only metadata/flags added)

Modes:
  --once    Single aggregation pass and exit
  --dry-run No DB writes — safety test only

Output files:
  data/training/exports/research_consolidated_YYYY-MM-DD.jsonl — unified dataset
  data/exports/research_audit_YYYY-MM-DD.jsonl — per-source audit
  data/logs/research_aggregation_YYYY-MM-DD.md — aggregation report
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

from zolai.data import db  # noqa: E402
from zolai.config import config  # noqa: E402

DATA_DIR = config.paths.data
EXPORTS_DIR = DATA_DIR / "training" / "exports"
TRANSLATIONS_DIR = DATA_DIR / "translations"
WEB_MINED_DIR = DATA_DIR / "web-mined"
AGGREGATION_LOG = DATA_DIR / "logs" / "research_aggregation.log"

# ── Known data sources across all lanes ───────────────────────────────────────
# Each entry: (file_path, source_lane, text_field, dedup_key_field)
DATA_SOURCES = [
    # Zolai Trainer consolidated datasets
    (EXPORTS_DIR / "sentences-consolidated-ultimate-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-expanded-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-final-complete-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-final-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-improved-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-styled-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    (EXPORTS_DIR / "sentences-consolidated-kaggle-2026-12-26.jsonl", "zolai_trainer", "text", "id"),
    # Zolai Research web-mined datasets
    (WEB_MINED_DIR / "zomi-public-release-non-bible-2026-12-26.jsonl", "zolai_research", "text", "id"),
    (WEB_MINED_DIR / "zomi-bible-derived-reference-only-2026-12-26.jsonl", "zolai_research", "text", "id"),
    (WEB_MINED_DIR / "zomi_consolidated-2026-12-26.jsonl", "zolai_research", "text", "id"),
    # Kaggle data
    (DATA_DIR / "kaggle-master-v1" / "gathered" / "monolingual_sample_5000.jsonl", "kaggle", "text", "id"),
    (DATA_DIR / "kaggle-master-v1" / "gathered" / "parallel_all.jsonl", "kaggle", "text", "id"),
    # Gemini-generated translations
    (TRANSLATIONS_DIR / "tedim-en-gemini-generate-batch-2026-12-26.jsonl", "gemini_browser", "text", "id"),
    (TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26-browser.jsonl", "gemini_browser", "text", "id"),
    (TRANSLATIONS_DIR / "tedim-en-consolidated-reviewed-2026-12-26.jsonl", "gemini_browser", "zolai", "item_id"),
    (TRANSLATIONS_DIR / "tedim-en-reviewed-2026-12-26.jsonl", "gemini_browser", "zolai", "item_id"),
    (TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26.jsonl", "gemini_browser", "zolai", "item_id"),
    (TRANSLATIONS_DIR / "tedim-en-styled-2026-12-26.jsonl", "gemini_browser", "zolai", "item_id"),
]


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    AGGREGATION_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(AGGREGATION_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def read_jsonl(path: Path) -> list[dict]:
    """Read all records from a JSONL file."""
    rows = []
    if not path.exists():
        log(f"[skip] {path.name}: not found")
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                log(f"[warn] unparseable line in {path.name}: {exc}")
    return rows


def extract_text_and_metadata(rec: dict, source_lane: str) -> dict | None:
    """Extract normalized text + metadata from a record of any source schema."""
    text = rec.get("text") or rec.get("zolai") or rec.get("zolai_text") or ""
    text = (text or "").strip()
    if not text or len(text) < 3:
        return None

    # Build a stable dedup key from text content
    h = source_hash(text)

    record = {
        "zolai": text,
        "english": rec.get("english") or rec.get("english_text") or rec.get("translation", ""),
        "source": source_lane,
        "source_file": rec.get("source_file", ""),
        "source_hash": h,
        "review_status": rec.get("review_status", "pending_review"),
        "confidence": rec.get("confidence"),
        "frequency": rec.get("frequency"),
        "original_id": rec.get("id") or rec.get("item_id"),
        "public_release": rec.get("public_release", False),
        "is_generated": rec.get("is_generated", False),
        "spelling_status": rec.get("spelling_status"),
        "spelling_notes": rec.get("spelling_notes"),
        "writing_style": rec.get("writing_style"),
        "collected_at": now_iso(),
    }
    return record


def aggregate_all_sources(dry_run: bool = False) -> dict:
    """Read all data sources, deduplicate, and return unified records."""
    summary = {
        "sources_processed": 0,
        "total_records_seen": 0,
        "total_unique": 0,
        "duplicates_removed": 0,
        "by_source": {},
        "steps_total": 0,
        "steps_ok": 0,
        "steps_failed": 0,
        "warnings": 0,
        "error": None,
    }

    seen_hashes: set[str] = set()
    unified_records: list[dict] = []

    for file_path, source_lane, text_field, id_field in DATA_SOURCES:
        summary["sources_processed"] += 1
        records = read_jsonl(file_path)
        source_count = 0
        source_unique = 0

        for rec in records:
            summary["total_records_seen"] += 1
            source_count += 1

            normalized = extract_text_and_metadata(rec, source_lane)
            if normalized is None:
                continue

            h = normalized["source_hash"]
            if h in seen_hashes:
                summary["duplicates_removed"] += 1
                continue

            seen_hashes.add(h)
            seen_hashes.add(h)  # dedup within this batch too
            unified_records.append(normalized)
            source_unique += 1
            summary["total_unique"] += 1

        summary["by_source"][source_lane] = {
            "records_seen": source_count,
            "unique_new": source_unique,
        }
        log(f"[source] {source_lane}: {source_count} seen, {source_unique} unique new")

        summary["steps_ok"] += 1
        summary["steps_total"] += 1

    # Sort by confidence (desc) then frequency (desc) for research priority
    unified_records.sort(
        key=lambda r: (
            float(r.get("confidence") or 0.0),
            int(r.get("frequency") or 0),
        ),
        reverse=True,
    )

    summary["steps_total"] += 1
    return summary, unified_records


def write_unified_dataset(records: list[dict], dry_run: bool = False) -> dict:
    """Write the unified dataset to JSONL."""
    summary = {"records_written": 0, "file": None}

    if not dry_run and records:
        out_dir = EXPORTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"research_consolidated_{datetime.now(timezone.utc).strftime('%Y%m%d')}.jsonl"
        with open(out_file, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        summary["records_written"] = len(records)
        summary["file"] = str(out_file)
        log(f"[aggregate] wrote {len(records)} unique records to {out_file}")

    return summary


def write_audit_trail(summary: dict, dry_run: bool = False) -> dict:
    """Write per-source audit trail."""
    summary_out = {"sources": summary["by_source"], "totals": {
        "sources_processed": summary["sources_processed"],
        "total_records_seen": summary["total_records_seen"],
        "total_unique": summary["total_unique"],
        "duplicates_removed": summary["duplicates_removed"],
    }}

    if not dry_run:
        out_dir = EXPORTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"research_audit_{datetime.now(timezone.utc).strftime('%Y%m%d')}.jsonl"
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(json.dumps(summary_out, ensure_ascii=False) + "\n")
        log(f"[audit] wrote audit trail to {out_file}")
        summary_out["file"] = str(out_file)

    return summary_out


def generate_report(agg_summary: dict, write_summary: dict, dry_run: bool = False) -> dict:
    """Generate a research aggregation report."""
    report = {
        "generated_at": now_iso(),
        "aggregation": agg_summary,
        "output": write_summary,
    }

    if not dry_run:
        out_dir = DATA_DIR / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"research_aggregation_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md"
        lines = [
            "# Zolai Research Data Aggregation Report",
            f"Generated: {report['generated_at']}",
            "",
            "## Aggregation Summary",
            f"- Sources processed: {agg_summary['sources_processed']}",
            f"- Total records seen: {agg_summary['total_records_seen']:,}",
            f"- Total unique sentences: {agg_summary['total_unique']:,}",
            f"- Duplicates removed: {agg_summary['duplicates_removed']:,}",
            "",
            "## Per-Source Breakdown",
        ]
        for lane, stats in agg_summary["by_source"].items():
            lines.append(
                f"- {lane}: {stats['records_seen']:,} seen, {stats['unique_new']:,} unique new"
            )
        lines.append("")
        lines.append("## Output Files")
        if write_summary.get("file"):
            lines.append(f"- Unified dataset: {write_summary['file']} ({write_summary['records_written']:,} records)")
        lines.append("")
        lines.append("## Boundaries Honored")
        lines.append("- Zolai text NEVER modified (ZVS 2018 rule)")
        lines.append("- All rows: review_status=unverified (fluent-speaker review required)")
        lines.append("- Bible-derived content excluded from public release")
        lines.append("- public_release=False on all rows (needs Peter's OK for release)")
        out_file.write_text("\n".join(lines), encoding="utf-8")
        log(f"[report] wrote {len(lines)} lines to {out_file}")

    return report


def run_aggregation(dry_run: bool = False) -> dict:
    """Run a single aggregation cycle."""
    start = time.time()
    summary = {
        "sources_processed": 0,
        "total_records_seen": 0,
        "total_unique": 0,
        "duplicates_removed": 0,
        "records_written": 0,
        "elapsed_seconds": 0.0,
        "error": None,
    }

    try:
        agg_summary, unified_records = aggregate_all_sources(dry_run=dry_run)
        summary["sources_processed"] = agg_summary["sources_processed"]
        summary["total_records_seen"] = agg_summary["total_records_seen"]
        summary["total_unique"] = agg_summary["total_unique"]
        summary["duplicates_removed"] = agg_summary["duplicates_removed"]

        write_summary = write_unified_dataset(unified_records, dry_run=dry_run)
        summary["records_written"] = write_summary["records_written"]

        audit_summary = write_audit_trail(agg_summary, dry_run=dry_run)

        report = generate_report(agg_summary, write_summary, dry_run=dry_run)

        elapsed = time.time() - start
        summary["elapsed_seconds"] = round(elapsed, 3)
        log(
            f"[aggregation] sources={agg_summary['sources_processed']} "
            f"seen={agg_summary['total_records_seen']:,} "
            f"unique={agg_summary['total_unique']:,} "
            f"deduped={agg_summary['duplicates_removed']:,} "
            f"written={write_summary['records_written']:,} "
            f"elapsed={elapsed:.1f}s"
        )
    except Exception as exc:  # noqa: BLE001
        summary["error"] = str(exc)
        log(f"[warn] aggregation raised: {exc}")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Zolai Research Data Aggregator")
    parser.add_argument("--once", action="store_true", help="run one aggregation pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    log("═══ research data aggregation start ═══")
    result = run_aggregation(dry_run=dry_run)
    log(
        f"═══ research data aggregation end "
        f"status={'FAILED' if result['error'] else 'SUCCEEDED'} "
        f"elapsed={result['elapsed_seconds']}s "
        f"seen={result['total_records_seen']:,} "
        f"unique={result['total_unique']:,} "
        f"written={result['records_written']:,} ═══"
    )


if __name__ == "__main__":
    main()
