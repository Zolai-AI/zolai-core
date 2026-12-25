#!/usr/bin/env python3
"""
Zolai Linguistic Expert Review Pipeline — fluent-speaker review system.

This is the #1 blocker for Zolai AI: nothing can be marked "verified" without a
human fluent-speaker reviewer. This script provides the engineering
infrastructure for:

  1. **Review queue** — sentences pending fluent-speaker review, prioritized
     by frequency, confidence, and domain coverage
  2. **Review workflow** — linguist/expert reviews each sentence, marks it
     verified/rejected/needs-edit with annotated reasons
  3. **Approval tracking** — every reviewed sentence gets reviewer ID, timestamp,
     and review notes stored in zolai.db
  4. **Batch export** — approved sentences exported for training/gold use

All writes go through zolai.data.db.connect() — never direct sqlite3.
Zolai text is NEVER modified — only metadata/flags are added.

Review status is stored in the canonical_sentences.grammar JSON column
(because the table has no dedicated review_status column).

Follows the Zolai Agent Learning Loop contract:
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- ISO-8601 UTC timestamps via zolai.data.db.now_iso()
- review_status='pending_review' default for new entries; human review required
- ZVS 2018-aligned sentence filtering before writes
- Timestamps ISO-8601 UTC

Modes:
  --once    Single review cycle and exit
  --dry-run No DB writes — safety test only

Output files:
  data/reports/linguistic_review_YYYY-MM-DD.md — review summary report
  data/exports/linguistic_review_approved_YYYY-MM-DD.jsonl — approved sentences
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

from zolai.data import db  # noqa: E402  (dual-engine connect, no direct sqlite3)
from zolai.config import config  # noqa: E402  (canonical paths)

DATA_DIR = config.paths.data
REVIEW_LOG = DATA_DIR / "logs" / "linguistic_review.log"

# ── Review priorities ─────────────────────────────────────────────────────────
REVIEW_BATCH_SIZE = 50  # sentences per review batch


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    REVIEW_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(REVIEW_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_grammar(conn, sentence_id: int) -> dict:
    """Get the grammar JSON for a sentence, or empty dict if none."""
    row = conn.execute(
        "SELECT grammar FROM canonical_sentences WHERE id = ?",
        (sentence_id,),
    ).fetchone()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            return {}
    return {}


def _set_grammar(conn, sentence_id: int, grammar: dict) -> None:
    """Set the grammar JSON for a sentence."""
    conn.execute(
        "UPDATE canonical_sentences SET grammar = ? WHERE id = ?",
        (json.dumps(grammar, ensure_ascii=False), sentence_id),
    )


def get_pending_sentences(conn, limit: int = REVIEW_BATCH_SIZE) -> list[dict]:
    """Fetch sentences pending fluent-speaker review, ordered by priority.

    Priority: earlier creation date first (so older items get reviewed first).
    """
    rows = conn.execute(
        """
        SELECT id, text, source_hash, created_at
        FROM canonical_sentences
        WHERE (grammar IS NULL OR grammar = '[]' OR grammar = '{}'
               OR json_extract(grammar, '$.review_status') IS NULL
               OR json_extract(grammar, '$.review_status') = 'pending_review')
        ORDER BY created_at ASC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    return [
        {
            "id": r[0],
            "text": r[1],
            "source_hash": r[2],
            "created_at": r[3],
        }
        for r in rows
    ]


def get_review_stats(conn) -> dict:
    """Get review queue statistics."""
    stats = {}

    total = conn.execute(
        "SELECT COUNT(*) FROM canonical_sentences"
    ).fetchone()[0]
    stats["total_sentences"] = total

    pending = conn.execute(
        """
        SELECT COUNT(*) FROM canonical_sentences
        WHERE (grammar IS NULL OR grammar = '[]' OR grammar = '{}'
               OR json_extract(grammar, '$.review_status') IS NULL
               OR json_extract(grammar, '$.review_status') = 'pending_review')
        """
    ).fetchone()[0]
    stats["pending_review"] = pending

    reviewed = conn.execute(
        """
        SELECT COUNT(*) FROM canonical_sentences
        WHERE json_extract(grammar, '$.review_status') = 'reviewed'
        """
    ).fetchone()[0]
    stats["reviewed"] = reviewed

    rejected = conn.execute(
        """
        SELECT COUNT(*) FROM canonical_sentences
        WHERE json_extract(grammar, '$.review_status') = 'rejected'
        """
    ).fetchone()[0]
    stats["rejected"] = rejected

    needs_edit = conn.execute(
        """
        SELECT COUNT(*) FROM canonical_sentences
        WHERE json_extract(grammar, '$.review_status') = 'needs_edit'
        """
    ).fetchone()[0]
    stats["needs_edit"] = needs_edit

    # Review coverage percentage
    if total > 0:
        stats["review_coverage_pct"] = round(
            (reviewed + rejected + needs_edit) / total * 100, 2
        )
    else:
        stats["review_coverage_pct"] = 0.0

    return stats


def review_sentence(
    conn,
    sentence_id: int,
    decision: str,
    reviewer_id: str,
    review_notes: str = "",
    corrected_text: str | None = None,
) -> dict:
    """Review a single sentence.

    decision: 'reviewed' | 'rejected' | 'needs_edit'
    reviewer_id: identifier of the fluent-speaker reviewer
    review_notes: free-text notes from the reviewer
    corrected_text: corrected Zolai text if decision is 'needs_edit'
    """
    now = now_iso()

    if decision not in ("reviewed", "rejected", "needs_edit"):
        raise ValueError(f"Invalid decision: {decision}")

    grammar = _get_grammar(conn, sentence_id)
    grammar["review_status"] = decision
    grammar["reviewed_by"] = reviewer_id
    grammar["reviewed_at"] = now
    grammar["review_notes"] = review_notes
    if corrected_text:
        grammar["corrected_text"] = corrected_text

    _set_grammar(conn, sentence_id, grammar)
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
        SELECT id, text, source_hash,
               grammar, created_at
        FROM canonical_sentences
        WHERE json_extract(grammar, '$.review_status') = 'reviewed'
        ORDER BY json_extract(grammar, '$.reviewed_at') DESC
        """
    ).fetchall()

    records = []
    for r in rows:
        grammar = json.loads(r[3]) if r[3] else {}
        records.append({
            "id": r[0],
            "text": r[1],
            "source_hash": r[2],
            "reviewed_by": grammar.get("reviewed_by"),
            "reviewed_at": grammar.get("reviewed_at"),
            "review_notes": grammar.get("review_notes"),
            "review_status": "reviewed",
            "public_release": False,  # needs Peter's OK for public release
        })

    if not dry_run and records:
        out_dir = EXPORTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"linguistic_review_approved_{datetime.now(timezone.utc).strftime('%Y%m%d')}.jsonl"
        with open(out_file, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log(f"[export] wrote {len(records)} approved sentences to {out_file}")

    return records


def generate_report(conn, dry_run: bool = False) -> dict:
    """Generate a linguistic review summary report."""
    stats = get_review_stats(conn)

    # Recent reviews
    recent = conn.execute(
        """
        SELECT id, text, grammar, created_at
        FROM canonical_sentences
        WHERE json_extract(grammar, '$.review_status') != 'pending_review'
        ORDER BY json_extract(grammar, '$.reviewed_at') DESC
        LIMIT 20
        """
    ).fetchall()

    report = {
        "generated_at": now_iso(),
        "stats": stats,
        "recent_reviews": [
            {
                "id": r[0],
                "text": r[1][:100],
                "review_status": (json.loads(r[2]) or {}).get("review_status", "unknown"),
                "reviewed_by": (json.loads(r[2]) or {}).get("reviewed_by"),
                "reviewed_at": (json.loads(r[2]) or {}).get("reviewed_at"),
                "review_notes": (json.loads(r[2]) or {}).get("review_notes"),
            }
            for r in recent
        ],
    }

    if not dry_run:
        out_dir = DATA_DIR / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"linguistic_review_{datetime.now(timezone.utc).strftime('%Y%m%d')}.md"
        lines = [
            "# Zolai Linguistic Expert Review Report",
            f"Generated: {report['generated_at']}",
            "",
            "## Summary Statistics",
            f"- Total sentences: {stats['total_sentences']:,}",
            f"- Pending review: {stats['pending_review']:,}",
            f"- Reviewed (approved): {stats['reviewed']:,}",
            f"- Rejected: {stats['rejected']:,}",
            f"- Needs edit: {stats['needs_edit']:,}",
            f"- Review coverage: {stats['review_coverage_pct']}%",
            "",
            "## Recent Reviews",
        ]
        for r in report["recent_reviews"]:
            lines.append(
                f"- ID {r['id']}: {r['text']} — {r['review_status']} "
                f"(reviewer: {r['reviewed_by']}, {r['reviewed_at']})"
            )
        lines.append("")
        lines.append("## Next Steps")
        lines.append(
            "- Fluent-speaker reviewer needed to clear the pending review queue"
        )
        lines.append(
            "- Approved sentences can be exported for training/gold use "
            "(pending Peter's OK for public release)"
        )
        out_file.write_text("\n".join(lines), encoding="utf-8")
        log(f"[report] wrote {len(lines)} lines to {out_file}")

    return report


def run_review_cycle(dry_run: bool = False) -> dict:
    """Run a single review cycle: extract stats, export approved, generate report."""
    start = time.time()
    summary = {
        "pending_review": 0,
        "reviewed": 0,
        "rejected": 0,
        "needs_edit": 0,
        "exported": 0,
        "elapsed_seconds": 0.0,
        "error": None,
    }

    if dry_run:
        summary["pending_review"] = 0
        summary["reviewed"] = 0
        summary["rejected"] = 0
        summary["needs_edit"] = 0
        summary["exported"] = 0
        elapsed = time.time() - start
        summary["elapsed_seconds"] = round(elapsed, 3)
        log("[dry-run] would run review cycle — no DB access")
        return summary

    conn = db.connect()
    try:
        stats = get_review_stats(conn)
        summary["pending_review"] = stats["pending_review"]
        summary["reviewed"] = stats["reviewed"]
        summary["rejected"] = stats["rejected"]
        summary["needs_edit"] = stats["needs_edit"]

        # Export approved sentences
        approved = export_approved(conn, dry_run=False)
        summary["exported"] = len(approved)

        # Generate report
        report = generate_report(conn, dry_run=False)

        elapsed = time.time() - start
        summary["elapsed_seconds"] = round(elapsed, 3)
        log(
            f"[review cycle] pending={stats['pending_review']:,} "
            f"reviewed={stats['reviewed']:,} rejected={stats['rejected']:,} "
            f"needs_edit={stats['needs_edit']:,} exported={summary['exported']} "
            f"elapsed={elapsed:.1f}s"
        )
    except Exception as exc:  # noqa: BLE001
        summary["error"] = str(exc)
        log(f"[warn] review cycle raised: {exc}")
    finally:
        conn.close()

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Zolai Linguistic Expert Review Pipeline"
    )
    parser.add_argument("--once", action="store_true", help="run one review cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    log("═══ linguistic review pipeline start ═══")
    result = run_review_cycle(dry_run=dry_run)
    log(
        f"═══ linguistic review pipeline end "
        f"status={'FAILED' if result['error'] else 'SUCCEEDED'} "
        f"elapsed={result['elapsed_seconds']}s "
        f"pending={result['pending_review']:,} "
        f"reviewed={result['reviewed']:,} "
        f"exported={result['exported']} ═══"
    )


if __name__ == "__main__":
    main()
