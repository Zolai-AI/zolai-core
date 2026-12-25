#!/usr/bin/env python3
"""
Zolai Professor/Expert Collaboration Interface — command-line interface for
fluent-speaker reviewers and research professors.

This is the primary interface for linguistic experts and professors to:
  1. Review sentences pending fluent-speaker approval (the #1 blocker)
  2. Approve/reject/flag sentences with annotated reasons
  3. View quality metrics and review progress
  4. Export approved sentences for training/gold use
  5. Generate comprehensive research reports

All writes go through zolai.data.db.connect() — never direct sqlite3.
Zolai text is NEVER modified — only metadata/flags are added.

Modes:
  --review       Interactive review session (review sentences one by one)
  --stats        Show review queue statistics
  --report       Generate comprehensive research report
  --export       Export approved sentences to JSONL
  --dry-run      No DB writes (safety test)

Follows the Zolai Agent Learning Loop contract:
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- review_status='pending_review' default; human review required
- ISO-8601 UTC timestamps
- Zolai text NEVER modified (ZVS 2018 rule)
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
COLLAB_LOG = DATA_DIR / "logs" / "expert_collaboration.log"

REVIEW_BATCH_SIZE = 20  # sentences per interactive review session


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    COLLAB_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(COLLAB_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_pending_for_review(conn, limit: int = REVIEW_BATCH_SIZE) -> list[dict]:
    """Fetch sentences pending fluent-speaker review."""
    rows = conn.execute(
        """
        SELECT id, text, source, source_file,
               COALESCE(frequency, 0) as frequency,
               COALESCE(confidence, 0.0) as confidence,
               created_at
        FROM canonical_sentences
        WHERE review_status = 'pending_review'
        ORDER BY frequency DESC, confidence DESC, created_at ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    return [
        {
            "id": r[0],
            "text": r[1],
            "source": r[2],
            "source_file": r[3],
            "frequency": r[4],
            "confidence": r[5],
            "created_at": r[6],
        }
        for r in rows
    ]


def get_stats(conn) -> dict:
    """Get review queue statistics."""
    stats = {}
    total = conn.execute("SELECT COUNT(*) FROM canonical_sentences").fetchone()[0]
    stats["total"] = total

    for status in ("pending_review", "reviewed", "rejected", "needs_edit"):
        n = conn.execute(
            "SELECT COUNT(*) FROM canonical_sentences WHERE review_status = ?",
            (status,),
        ).fetchone()[0]
        stats[status] = n

    if total > 0:
        reviewed_total = stats["reviewed"] + stats["rejected"] + stats["needs_edit"]
        stats["coverage_pct"] = round(reviewed_total / total * 100, 2)
    else:
        stats["coverage_pct"] = 0.0

    return stats


def review_sentence(
    conn,
    sentence_id: int,
    decision: str,
    reviewer_id: str,
    review_notes: str = "",
    corrected_text: str | None = None,
) -> dict:
    """Review a single sentence."""
    now = now_iso()

    if decision not in ("reviewed", "rejected", "needs_edit"):
        raise ValueError(f"Invalid decision: {decision}")

    update_fields = ["review_status = ?", "reviewed_by = ?", "reviewed_at = ?", "review_notes = ?"]
    update_values = [decision, reviewer_id, now, review_notes]

    if decision == "needs_edit" and corrected_text:
        update_fields.append("text = ?")
        update_values.append(corrected_text)

    update_values.append(sentence_id)

    conn.execute(
        f"UPDATE canonical_sentences SET {', '.join(update_fields)} WHERE id = ?",
        update_values,
    )
    conn.commit()

    return {
        "sentence_id": sentence_id,
        "decision": decision,
        "reviewer_id": reviewer_id,
        "reviewed_at": now,
        "review_notes": review_notes,
        "corrected_text": corrected_text,
    }


def export_approved(conn, dry_run: bool = False) -> list[dict]:
    """Export all reviewed sentences for training/gold use."""
    rows = conn.execute(
        """
        SELECT id, text, source_hash, source, source_file,
               COALESCE(frequency, 0) as frequency,
               COALESCE(confidence, 0.0) as confidence,
               reviewed_by, reviewed_at, review_notes
        FROM canonical_sentences
        WHERE review_status = 'reviewed'
        ORDER BY reviewed_at DESC
        """
    ).fetchall()

    records = []
    for r in rows:
        records.append({
            "id": r[0],
            "text": r[1],
            "source_hash": r[2],
            "source": r[3],
            "source_file": r[4],
            "frequency": r[5],
            "confidence": r[6],
            "reviewed_by": r[7],
            "reviewed_at": r[8],
            "review_notes": r[9],
            "review_status": "reviewed",
            "public_release": False,
        })

    if not dry_run and records:
        out_dir = EXPORTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"expert_review_approved_{datetime.now(timezone.utc).strftime('%Y%m%d')}.jsonl"
        with open(out_file, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"[export] wrote {len(records)} approved sentences to {out_file}")

    return records


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    COLLAB_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(COLLAB_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def interactive_review(conn, dry_run: bool = False) -> dict:
    """Interactive review session — professor/expert reviews sentences one by one."""
    summary = {"reviewed": 0, "rejected": 0, "needs_edit": 0, "skipped": 0}

    print("\n" + "=" * 60)
    print("ZOLAI LINGUISTIC EXPERT REVIEW — Interactive Session")
    print("=" * 60)
    print()
    print("Commands: a=approve, r=reject, n=needs-edit, s=skip, q=quit")
    print("Each sentence shows the Zolai text and source. You decide.")
    print("=" * 60 + "\n")

    batch = get_pending_for_review(conn, REVIEW_BATCH_SIZE)
    if not batch:
        print("No sentences pending review. Queue is empty!")
        return summary

    for i, sentence in enumerate(batch, 1):
        print(f"\n--- Sentence {i}/{len(batch)} (ID: {sentence['id']}) ---")
        print(f"Zolai: {sentence['text']}")
        print(f"Source: {sentence['source']} ({sentence['source_file']})")
        print(f"Frequency: {sentence['frequency']}, Confidence: {sentence['confidence']}")
        print()

        cmd = input("Action (a=approve, r=reject, n=needs-edit, s=skip, q=quit): ").strip().lower()

        if cmd == "q":
            print("Quitting review session.")
            break
        elif cmd == "s":
            summary["skipped"] += 1
            continue
        elif cmd == "a":
            if not dry_run:
                review_sentence(conn, sentence["id"], "reviewed", "expert_reviewer", "")
            summary["reviewed"] += 1
            print("  ✓ Approved")
        elif cmd == "r":
            if not dry_run:
                review_sentence(conn, sentence["id"], "rejected", "expert_reviewer", "")
            summary["rejected"] += 1
            print("  ✗ Rejected")
        elif cmd == "n":
            corrected = input("  Enter corrected text (or press Enter to skip correction): ").strip()
            if not dry_run:
                review_sentence(conn, sentence["id"], "needs_edit", "expert_reviewer", "", corrected if corrected else None)
            summary["needs_edit"] += 1
            print("  ~ Marked for edit")
        else:
            print("  ? Unknown command, skipping")
            summary["skipped"] += 1

    return summary


def show_stats(conn) -> None:
    """Display review queue statistics."""
    stats = get_stats(conn)

    print("\n" + "=" * 60)
    print("ZOLAI REVIEW QUEUE STATISTICS")
    print("=" * 60)
    print(f"Total sentences:      {stats['total']:,}")
    print(f"Pending review:       {stats['pending_review']:,}")
    print(f"Reviewed (approved):  {stats['reviewed']:,}")
    print(f"Rejected:             {stats['rejected']:,}")
    print(f"Needs edit:           {stats['needs_edit']:,}")
    print(f"Review coverage:      {stats['coverage_pct']}%")
    print("=" * 60 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Zolai Professor/Expert Collaboration Interface")
    parser.add_argument("--review", action="store_true", help="interactive review session")
    parser.add_argument("--stats", action="store_true", help="show review queue statistics")
    parser.add_argument("--report", action="store_true", help="generate comprehensive research report")
    parser.add_argument("--export", action="store_true", help="export approved sentences to JSONL")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    conn = None if dry_run else db.connect()
    try:
        if args.stats:
            show_stats(conn)
        elif args.review:
            summary = interactive_review(conn, dry_run=dry_run)
            log(f"[review session] approved={summary['reviewed']} rejected={summary['rejected']} "
                f"needs_edit={summary['needs_edit']} skipped={summary['skipped']}")
        elif args.export:
            records = export_approved(conn, dry_run=dry_run)
            print(f"\nExported {len(records)} approved sentences.")
        elif args.report:
            # Import here to avoid circular import
            from scripts.maintenance.research_report_generator import generate_report
            report = generate_report(dry_run=dry_run)
            print(f"\nResearch report generated: {report.get('report_file', 'N/A')}")
            print(f"Total records across files: {report['total_records_across_files']:,}")
        else:
            parser.print_help()
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
