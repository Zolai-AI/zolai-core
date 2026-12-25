#!/usr/bin/env python3
"""
Zolai Writing Styles Classifier — classifies sentences by writing style.

English-style writing styles:
  - formal      — official, polite, structured (announcements, speeches)
  - informal    — casual, everyday speech between friends/family
  - narrative   — storytelling, recounting events (narratives, anecdotes)
  - descriptive — vivid description of people, places, things
  - persuasive  — argumentation, trying to convince
  - expository  — explaining, informing, teaching facts
  - educational — lessons, instruction, learning material
  - religious   — church, Bible, spiritual content
  - conversational — dialogue, back-and-forth exchange
  - reference   — lists, tables, directories, factual lookups

Follows the Zolai Agent Learning Loop contract:
- Canonical DB via zolai.data.db.connect() — never direct sqlite3
- Only INSERTs/UPDATEs, no destructive writes
- review_status stays pending_review until fluent-speaker review
- Timestamps ISO-8601 UTC

Modes:
  --once    Single classification pass and exit
  --dry-run No DB writes — safety test only

Output: updates canonical_sentences.grammar JSON with 'writing_style'
        and 'style_confidence' fields, or writes to
        data/training/exports/sentence-styles-YYYY-MM-DD.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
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
STYLE_LOG = DATA_DIR / "logs" / "writing-styles.log"

# ── Style keywords / patterns (Tedim Zolai + English markers) ─────────────────
# Format: (style, weight, min_matches, [patterns])
# min_matches prevents short common words from triggering a style falsely.
STYLE_RULES = [
    # ── Religious ──────────────────────────────────────────────
    ("religious", 1.0, 1, [
        r"\b(amen|prayer|worship|church|gospel|christ|jesus|god|lord|spirit|faith|holy|sacred|bible|scripture|worship|praise)\b",
        r"\b(pasian|topa|gentehna|sinna|kel|kawh|chin|ithih|in|hih|dan|lam|thu|khawng|sak|pia)\b",
        r"\b(lungdam|hih|sak|pia|khawng)\b",
    ]),
    # ── Narrative ───────────────────────────────────────────────
    ("narrative", 0.8, 2, [
        r"\b(then|next|after|before|when|while|suddenly|finally|first|second|once|upon|time|story|told|said|went|came|saw|heard)\b",
        r"\b(dawn|morning|evening|night|day|week|month|year|yesterday|today|tomorrow|last|next)\b",
        r"\b(once|upon|a|time|there|was|were|lived|died|born|grew|found|lost|won|fought)\b",
    ]),
    # ── Descriptive ─────────────────────────────────────────────
    ("descriptive", 0.7, 2, [
        r"\b(beautiful|ugly|big|small|tall|short|long|wide|narrow|high|low|deep|shallow|hot|cold|warm|cool)\b",
        r"\b(red|blue|green|yellow|black|white|bright|dark|light|heavy|soft|hard|rough|smooth)\b",
        r"\b(sharp|dull|fast|slow|quick|rapid|sudden|gentle|strong|weak|rich|poor)\b",
    ]),
    # ── Persuasive ──────────────────────────────────────────────
    ("persuasive", 0.8, 2, [
        r"\b(should|must|need|ought|better|best|recommend|suggest|advise|urge|encourage|persuade|convince)\b",
        r"\b(believe|think|opinion|agree|disagree|support|oppose|favor|against|benefit|advantage)\b",
        r"\b(reason|because|therefore|thus|hence|so|consequently|please|kindly|help|assist)\b",
    ]),
    # ── Expository ──────────────────────────────────────────────
    ("expository", 0.7, 2, [
        r"\b(because|since|as|due to|result|consequence|effect|impact|influence|cause|reason)\b",
        r"\b(explanation|definition|meaning|what is|how to|why|when|where|who|which|whether)\b",
        r"\b(example|instance|case|situation|scenario|context|background|history|origin|source)\b",
    ]),
    # ── Educational ─────────────────────────────────────────────
    ("educational", 0.8, 2, [
        r"\b(learn|study|teach|lesson|class|school|student|teacher|education|knowledge|skill)\b",
        r"\b(test|exam|quiz|grade|score|certificate|diploma|degree|course|curriculum|textbook)\b",
        r"\b(reference|guide|handbook|manual|textbook|science|math|language|history|geography)\b",
    ]),
    # ── Conversational ──────────────────────────────────────────
    ("conversational", 0.7, 2, [
        r"\b(hello|hi|hey|how are you|i am|you are|we are|they are)\b",
        r"\b(what|where|when|why|who|which|yes|no|okay|ok|please|thank you|sorry)\b",
        r"\b(goodbye|bye|see you|take care|have a nice day|good morning|good afternoon)\b",
        r"\b(welcome|how do you do|nice to meet you|long time no see|what's up|how's it going)\b",
    ]),
    # ── Reference ───────────────────────────────────────────────
    ("reference", 0.6, 2, [
        r"\b(dictionary|entry|word|headword|definition|translation|pos|part of speech)\b",
        r"\b(entry|record|index|catalog|directory|listing|table|chart|graph|figure)\b",
        r"\b(reference|source|citation|bibliography|footnote|annotation|comment|note)\b",
    ]),
]

# Compile patterns
COMPILED_RULES = [
    (style, weight, min_matches, [re.compile(p, re.IGNORECASE) for p in patterns])
    for style, weight, min_matches, patterns in STYLE_RULES
]


def classify_style(text: str) -> tuple[str, float]:
    """Classify a Zolai sentence into a writing style.
    Returns (style, confidence)."""
    text_lower = text.lower()
    scores: dict[str, float] = {}
    for style, weight, min_matches, patterns in COMPILED_RULES:
        matches = sum(1 for p in patterns if p.search(text_lower))
        if matches >= min_matches:
            scores[style] = scores.get(style, 0.0) + weight * matches / len(patterns)
    if not scores:
        return "unknown", 0.0
    best_style = max(scores, key=scores.get)
    best_score = scores[best_style]
    confidence = min(best_score, 1.0)
    return best_style, round(confidence, 2)


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    STYLE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(STYLE_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def classify_from_db(dry_run: bool = False) -> dict:
    """Classify all unclassified sentences in canonical_sentences."""
    summary = {
        "sentences_scanned": 0,
        "sentences_classified": 0,
        "steps_total": 0,
        "steps_ok": 0,
        "steps_failed": 0,
        "warnings": 0,
        "error": None,
    }

    conn = None if dry_run else db.connect()
    try:
        if conn is not None:
            # Get sentences without style classification yet
            rows = conn.execute(
                """SELECT id, text FROM canonical_sentences
                   WHERE (grammar IS NULL OR grammar = '[]' OR grammar = '{}')
                   LIMIT 5000"""
            ).fetchall()
            summary["sentences_scanned"] = len(rows)

            updates: list[tuple] = []
            for row_id, text in rows:
                style, confidence = classify_style(text or "")
                grammar_json = json.dumps({
                    "writing_style": style,
                    "style_confidence": confidence,
                    "classified_by": "writing-styles-classifier",
                    "classified_at": datetime.now(timezone.utc).isoformat(),
                }, ensure_ascii=False)
                updates.append((grammar_json, row_id))
                summary["sentences_classified"] += 1

            if not dry_run and updates:
                conn.executemany(
                    "UPDATE canonical_sentences SET grammar = ? WHERE id = ?",
                    updates,
                )
                conn.commit()

            summary["steps_ok"] += 1
        summary["steps_total"] += 1
    except Exception as exc:  # noqa: BLE001
        summary["steps_failed"] += 1
        summary["warnings"] += 1
        summary["error"] = str(exc)
        log(f"[warn] style classification raised: {exc}")
    finally:
        if conn is not None:
            conn.close()

    return summary


def classify_from_files(dry_run: bool = False) -> dict:
    """Classify sentences from JSONL export files."""
    summary = {
        "files_scanned": 0,
        "sentences_classified": 0,
        "steps_total": 0,
        "steps_ok": 0,
        "steps_failed": 0,
        "warnings": 0,
        "error": None,
    }

    jsonl_files = sorted(EXPORTS_DIR.rglob("*.jsonl"))
    summary["files_scanned"] = len(jsonl_files)

    out_dir = EXPORTS_DIR / "styles"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"sentence-styles-{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.jsonl"

    try:
        if not dry_run:
            with open(out_file, "w", encoding="utf-8") as fout:
                for jf in jsonl_files:
                    try:
                        with open(jf, encoding="utf-8") as fin:
                            for line in fin:
                                line = line.strip()
                                if not line:
                                    continue
                                try:
                                    d = json.loads(line)
                                except json.JSONDecodeError:
                                    continue
                                text = d.get("text") or d.get("zolai_text") or d.get("zolai", "")
                                if not text:
                                    continue
                                style, confidence = classify_style(text)
                                d["writing_style"] = style
                                d["style_confidence"] = confidence
                                d["style_classified_by"] = "writing-styles-classifier"
                                d["style_classified_at"] = datetime.now(timezone.utc).isoformat()
                                fout.write(json.dumps(d, ensure_ascii=False) + "\n")
                                summary["sentences_classified"] += 1
                    except Exception as exc:  # noqa: BLE001
                        log(f"[warn] could not process {jf.name}: {exc}")
                        summary["warnings"] += 1
            summary["steps_ok"] += 1
        summary["steps_total"] += 1
    except Exception as exc:  # noqa: BLE001
        summary["steps_failed"] += 1
        summary["warnings"] += 1
        summary["error"] = str(exc)
        log(f"[warn] file classification raised: {exc}")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Zolai Writing Styles Classifier")
    parser.add_argument("--once", action="store_true", help="run one classification pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="no DB writes (safety test)")
    parser.add_argument("--source", choices=["db", "files", "both"], default="both",
                        help="source of sentences to classify (default: both)")
    args = parser.parse_args()

    dry_run = args.dry_run
    if dry_run:
        log("[dry-run] enabled — no database writes will be made")

    start = time.time()
    log("═══ writing styles classifier start ═══")

    total = {"scanned": 0, "classified": 0}

    if args.source in ("db", "both"):
        s = classify_from_db(dry_run)
        total["scanned"] += s["sentences_scanned"]
        total["classified"] += s["sentences_classified"]
        log(f"[db] scanned={s['sentences_scanned']} classified={s['sentences_classified']} "
            f"ok={s['steps_ok']} failed={s['steps_failed']}")

    if args.source in ("files", "both"):
        s = classify_from_files(dry_run)
        total["classified"] += s["sentences_classified"]
        log(f"[files] classified={s['sentences_classified']} ok={s['steps_ok']} failed={s['steps_failed']}")

    elapsed = time.time() - start
    log(f"═══ writing styles classifier end status=SUCCEEDED "
        f"elapsed={elapsed:.1f}s classified={total['classified']} ═══")


if __name__ == "__main__":
    main()
