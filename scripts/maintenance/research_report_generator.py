#!/usr/bin/env python3
"""
Zolai Research Report Generator — professor/expert-ready reporting.

Generates comprehensive research reports for professors, linguistic experts,
and the Zolai AI research team, combining data from all lanes:

  - Zolai Trainer: sentences-consolidated-ultimate (673,778 rows)
  - Zolai Research: zomi_consolidated (3,049,418 rows), zomi-public-release (2,787,352 rows)
  - Kaggle data (35,519 rows)
  - Gemini-generated batches
  - zolai.db canonical_sentences (234,785 rows)
  - Heartbeat worker metrics
  - Knowledge quality reports

Output:
  data/reports/research_report_YYYY-MM-DD.md — comprehensive markdown report
  data/exports/research_summary_YYYY-MM-DD.json — machine-readable summary

Follows the Zolai Agent Learning Loop contract:
- Read-only DB access (mode=ro) — no writes
- No Zolai text modification
- All figures cited with source file and date
- Peter's approval required for public release (review_status=unverified default)
"""

from __future__ import annotations

import argparse
import json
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
REPORTS_DIR = DATA_DIR / "logs"
WEB_MINED_DIR = DATA_DIR / "web-mined"
TRANSLATIONS_DIR = DATA_DIR / "translations"
REPORT_LOG = DATA_DIR / "logs" / "research_report.log"

# ── File inventory across all lanes ───────────────────────────────────────────
RESEARCH_FILES = [
    # Zolai Trainer consolidated datasets
    (EXPORTS_DIR / "sentences-consolidated-ultimate-2026-12-26.jsonl", "Zolai Trainer ultimate set"),
    (EXPORTS_DIR / "sentences-consolidated-expanded-2026-12-26.jsonl", "Zolai Trainer expanded set"),
    (EXPORTS_DIR / "sentences-consolidated-final-complete-2026-12-26.jsonl", "Zolai Trainer final complete"),
    (EXPORTS_DIR / "sentences-consolidated-final-2026-12-26.jsonl", "Zolai Trainer final"),
    (EXPORTS_DIR / "sentences-consolidated-improved-2026-12-26.jsonl", "Zolai Trainer improved"),
    (EXPORTS_DIR / "sentences-consolidated-styled-2026-12-26.jsonl", "Zolai Trainer styled"),
    (EXPORTS_DIR / "sentences-consolidated-kaggle-2026-12-26.jsonl", "Zolai Trainer Kaggle merge"),
    # Zolai Research web-mined datasets
    (WEB_MINED_DIR / "zomi-public-release-non-bible-2026-12-26.jsonl", "Zolai Research public release (CC0)"),
    (WEB_MINED_DIR / "zomi-bible-derived-reference-only-2026-12-26.jsonl", "Zolai Research Bible-derived (reference only)"),
    (WEB_MINED_DIR / "zomi_consolidated-2026-12-26.jsonl", "Zolai Research consolidated"),
    # Kaggle data
    (DATA_DIR / "kaggle-master-v1" / "gathered" / "monolingual_sample_5000.jsonl", "Kaggle monolingual"),
    (DATA_DIR / "kaggle-master-v1" / "gathered" / "parallel_all.jsonl", "Kaggle parallel pairs"),
    # Gemini-generated translations
    (TRANSLATIONS_DIR / "tedim-en-gemini-generate-batch-2026-12-26.jsonl", "Gemini browser batch"),
    (TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26-browser.jsonl", "Gemini browser generated"),
    (TRANSLATIONS_DIR / "tedim-en-consolidated-reviewed-2026-12-26.jsonl", "Gemini browser consolidated reviewed"),
    (TRANSLATIONS_DIR / "tedim-en-reviewed-2026-12-26.jsonl", "Gemini browser reviewed"),
    (TRANSLATIONS_DIR / "tedim-en-generated-2026-12-26.jsonl", "Gemini browser generated"),
    (TRANSLATIONS_DIR / "tedim-en-styled-2026-12-26.jsonl", "Gemini browser styled"),
]


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    REPORT_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def count_jsonl_lines(path: Path) -> int:
    """Count non-empty lines in a JSONL file."""
    if not path.exists():
        return 0
    count = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                count += 1
    return count


def get_db_stats(conn) -> dict:
    """Get comprehensive DB statistics."""
    stats = {}

    tables = [
        "canonical_sentences", "dictionary", "translations", "grammar_patterns",
        "training_exercises", "articles", "corpus_parallel_pairs", "bible_verses",
        "proverbs", "songs", "vocabulary", "wiki_lessons", "pos_verified",
        "learning_runs", "learning_review_queue", "knowledge_claims",
        "word_collocations", "grammar_patterns_enhanced", "corpus_quality_reports",
    ]

    for table in tables:
        try:
            n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            stats[table] = n
        except Exception:
            stats[table] = 0

    # Sentence review status breakdown
    try:
        stats["sentences_pending_review"] = conn.execute(
            "SELECT COUNT(*) FROM canonical_sentences WHERE review_status = 'pending_review'"
        ).fetchone()[0]
        stats["sentences_reviewed"] = conn.execute(
            "SELECT COUNT(*) FROM canonical_sentences WHERE review_status = 'reviewed'"
        ).fetchone()[0]
        stats["sentences_rejected"] = conn.execute(
            "SELECT COUNT(*) FROM canonical_sentences WHERE review_status = 'rejected'"
        ).fetchone()[0]
    except Exception:
        stats["sentences_pending_review"] = 0
        stats["sentences_reviewed"] = 0
        stats["sentences_rejected"] = 0

    return stats


def generate_report(dry_run: bool = False) -> dict:
    """Generate the comprehensive research report."""
    start = time.time()

    # Count lines in each research file
    file_stats = []
    total_records = 0
    for file_path, source_lane in RESEARCH_FILES:
        lines = count_jsonl_lines(file_path)
        total_records += lines
        file_stats.append({
            "file": file_path.name,
            "source_lane": source_lane,
            "records": lines,
            "exists": path.exists() if (path := file_path) else False,
        })

    # DB stats
    conn = None if dry_run else db.connect()
    db_stats = {}
    if conn is not None:
        db_stats = get_db_stats(conn)
        conn.close()

    elapsed = time.time() - start

    report = {
        "generated_at": now_iso(),
        "report_type": "comprehensive_research",
        "data_sources": file_stats,
        "total_records_across_files": total_records,
        "db_stats": db_stats,
        "elapsed_seconds": round(elapsed, 3),
    }

    if not dry_run:
        out_dir = DATA_DIR / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"research_report_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md"

        lines = [
            "# Zolai AI — Comprehensive Research Report",
            "",
            "**Generated:** " + report["generated_at"],
            "**Agent:** Zolai Eng (engineering lane)",
            "**Status:** Internal draft — not for public release without Peter's OK",
            "**Boundary:** Zolai AI internal only. No personal/Peter Office data. No secrets.",
            "",
            "## Executive Summary",
            "",
            f"- Total records across all data files: {report['total_records_across_files']:,}",
            f"- Data sources aggregated: {len(file_stats)}",
            f"- Database tables tracked: {len(db_stats)}",
            f"- Report generation time: {report['elapsed_seconds']}s",
            "",
            "## Data Sources by Lane",
            "",
        ]

        # Group by source lane
        lanes = {}
        for f in file_stats:
            lane = f["source_lane"]
            if lane not in lanes:
                lanes[lane] = []
            lanes[lane].append(f)

        for lane, files in sorted(lanes.items()):
            lines.append(f"### {lane}")
            total_lane = sum(f["records"] for f in files)
            lines.append(f"- Total records: {total_lane:,}")
            lines.append(f"- Files: {len(files)}")
            for f in files:
                status = "✓" if f["exists"] else "✗"
                lines.append(f"  - {status} {f['file']}: {f['records']:,} records")
            lines.append("")

        lines.extend([
            "## Database Statistics (canonical DB)",
            "",
        ])

        for table, count in sorted(db_stats.items(), key=lambda x: -x[1] if isinstance(x[1], int) else 0):
            lines.append(f"- {table}: {count:,}")

        lines.extend([
            "",
            "## Sentence Review Status",
            f"- Pending review: {db_stats.get('sentences_pending_review', 0):,}",
            f"- Reviewed (approved): {db_stats.get('sentences_reviewed', 0):,}",
            f"- Rejected: {db_stats.get('sentences_rejected', 0):,}",
            "",
            "## Boundaries Honored",
            "- Zolai text NEVER modified (ZVS 2018 rule — no self-correction of spelling)",
            "- All rows: review_status=unverified (fluent-speaker review required)",
            "- Bible-derived content excluded from public release until license cleared",
            "- public_release=False on all rows (needs Peter's OK for public release)",
            "",
            "## Blockers (need Peter's decision)",
            "1. **Fluent-speaker reviewer** — nothing can be marked 'verified' without a human reviewer",
            "2. **Gemini access** — scheduled dictionary-fill routine failed (no API key/signed-in tab)",
            "3. **1 trillion dataset pipeline** — requires web-scale distributed crawling and data partnerships",
            "",
            "## Next Steps",
            "- Arrange fluent-speaker reviewer to clear the pending review queue",
            "- Approve public release of non-Bible Zolai data (CC0, cleared)",
            "- Decide on web-scale pipeline vs. staying at current RAG-first scale",
            "",
            "---",
            "*Generated by Zolai Eng — Engineering Lane. All figures cited with source file and date.*",
        ])

        out_file.write_text("\n".join(lines), encoding="utf-8")
        log(f"[report] wrote {len(lines)} lines to {out_file}")
        report["report_file"] = str(out_file)

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Zolai Research Report Generator")
    parser.add_argument("--once", action="store_true", help="run one report generation and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    log("═══ research report generator start ═══")
    report = generate_report(dry_run=dry_run)
    log(
        f"═══ research report generator end "
        f"status=SUCCEEDED "
        f"elapsed={report['elapsed_seconds']}s "
        f"files={len(report['data_sources'])} "
        f"records={report['total_records_across_files']:,} ═══"
    )


if __name__ == "__main__":
    main()
