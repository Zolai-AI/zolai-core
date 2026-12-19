#!/usr/bin/env python3
"""
Score Burmese dictionary entries using Tara 2.0 /v1/score API.
Flags entries with high bits_per_byte (unnatural/broken Burmese).
Skips headwords already scored in existing staging files.
Supports resumable batch scoring with progress tracking and retry logic.

Usage:
    python tara_score_burmese.py [--limit 100] [--batch-size 20]
                                 [--out cleansing_staging.jsonl]
                                 [--state scoring_state.json]
                                 [--retry 3] [--db /path/to/zolai.db]
"""

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import urllib.request
import urllib.error

BASE_URL = "https://aungkomyint-tara2-tools.hf.space/v1/score"
DEFAULT_BATCH_SIZE = 20
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2  # seconds, multiplied by attempt number
SLEEP_BETWEEN_BATCHES = 0.5  # be gentle with the free API


def load_scored_headwords(out_path: Path) -> set[str]:
    """Load headwords already scored from previous staging files."""
    scored = set()
    if not out_path.exists():
        return scored
    with open(out_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                hw = entry.get("headword", "")
                if hw:
                    scored.add(hw)
            except json.JSONDecodeError:
                pass
    return scored


def load_state(state_path: Path) -> dict:
    """Load progress state file for resumable scoring."""
    default = {
        "scored_headwords": [],
        "failed_batches": [],
        "last_cursor": 0,
        "total_scored": 0,
        "total_flagged": 0,
        "updated_at": None,
    }
    if not state_path.exists():
        return default
    try:
        with open(state_path, encoding="utf-8") as f:
            data = json.load(f)
            # Merge with defaults to keep schema forward-compatible
            for key, val in default.items():
                data.setdefault(key, val)
            return data
    except (json.JSONDecodeError, OSError) as e:
        print(f"Warning: could not read state file {state_path}: {e}")
        return default


def save_state(state_path: Path, state: dict) -> None:
    """Persist progress state for resumption."""
    state["updated_at"] = datetime.now().isoformat()
    tmp = state_path.with_suffix(state_path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(state_path)


def score_texts(texts: list[str], timeout: int = 60) -> list[dict]:
    """Send a batch of texts to Tara 2.0 /v1/score."""
    payload = json.dumps({"input": texts}).encode("utf-8")
    req = urllib.request.Request(
        BASE_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        return body["data"]


def main():
    parser = argparse.ArgumentParser(
        description="Score Burmese dictionary entries using Tara 2.0 API"
    )
    parser.add_argument(
        "--limit", type=int, default=100,
        help="Max new entries to score in this run",
    )
    parser.add_argument(
        "--batch-size", type=int, default=DEFAULT_BATCH_SIZE,
        help="Entries per API batch (default: 20)",
    )
    parser.add_argument(
        "--out", default="cleansing_staging.jsonl",
        help="Output staging file (JSONL, appended)",
    )
    parser.add_argument(
        "--state", default="scoring_state.json",
        help="Progress state file for resumable scoring",
    )
    parser.add_argument(
        "--retry", type=int, default=MAX_RETRIES,
        help="Max retries per failed batch (default: 3)",
    )
    parser.add_argument(
        "--db", default="/home/ubuntu/zolai-ai/zolai-core/data/zolai.db",
        help="Path to dictionary SQLite DB",
    )
    args = parser.parse_args()

    out_path = Path(args.out)
    state_path = Path(args.state)
    db_path = args.db

    # --- Load already-scored headwords from staging file ---
    scored_headwords = load_scored_headwords(out_path)
    print(f"Already scored: {len(scored_headwords)} headwords")

    # --- Load progress state ---
    state = load_state(state_path)
    last_cursor = state.get("last_cursor", 0)
    total_scored = state.get("total_scored", 0)
    total_flagged = state.get("total_flagged", 0)
    print(
        f"Resuming from cursor: {last_cursor}, "
        f"total scored: {total_scored}, total flagged: {total_flagged}"
    )

    # --- Open DB ---
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # --- Fetch new entries to score ---
    # Excludes headwords already in the staging file.
    placeholders = ",".join("?" for _ in scored_headwords) if scored_headwords else "''"
    params = list(scored_headwords) + [args.limit] if scored_headwords else [args.limit]
    rows = conn.execute(
        f"""
        SELECT zolai, myanmar, english, pos, source
        FROM dictionary
        WHERE myanmar IS NOT NULL AND myanmar != ''
          AND myanmar NOT LIKE '%?%'
          AND zolai NOT IN ({placeholders})
        ORDER BY length(myanmar) DESC
        LIMIT ?
    """,
        params,
    ).fetchall()
    conn.close()

    print(f"Found {len(rows)} new entries with Myanmar text to score.")

    results = []
    scored = 0
    flagged = 0
    failed_batches = list(state.get("failed_batches", []))

    for i in range(0, len(rows), args.batch_size):
        batch = rows[i : i + args.batch_size]
        texts = [row["myanmar"] for row in batch]
        batch_num = i // args.batch_size
        cursor = last_cursor + i

        # --- Score with retries ---
        success = False
        scores = None
        for attempt in range(args.retry + 1):
            try:
                scores = score_texts(texts)
                success = True
                break
            except Exception as e:
                if attempt < args.retry:
                    wait = RETRY_BACKOFF_BASE * (attempt + 1)
                    print(
                        f"  Batch {batch_num} attempt {attempt + 1} failed: {e}, "
                        f"retrying in {wait}s..."
                    )
                    time.sleep(wait)
                else:
                    print(
                        f"  Batch {batch_num} FAILED after {args.retry + 1} attempts: {e}"
                    )
                    failed_batches.append(
                        {
                            "batch": batch_num,
                            "cursor": cursor,
                            "headwords": [row["zolai"] for row in batch],
                            "error": str(e),
                            "attempted_at": datetime.now().isoformat(),
                        }
                    )

        if not success:
            continue

        # --- Record results ---
        for row, score in zip(batch, scores):
            bpb = score.get("bits_per_byte", 0)
            entry = {
                "headword": row["zolai"],
                "myanmar": row["myanmar"],
                "english": row["english"],
                "pos": row["pos"],
                "source": row["source"],
                "bits_per_byte": bpb,
                "nll": score.get("nll"),
                "tokens": score.get("tokens"),
                "tara_score": score,
                "flag": "garbled_burmese" if bpb > 2.5 else "ok",
                "status": "pending_review",
                "scored_at": datetime.now().isoformat(),
            }
            results.append(entry)
            scored += 1
            total_scored += 1
            if bpb > 2.5:
                flagged += 1
                total_flagged += 1

        # --- Progress reporting ---
        print(
            f"  Batch {batch_num}: scored {len(batch)} entries "
            f"(cursor={cursor}), run total: {scored} new, {flagged} flagged"
        )

        time.sleep(SLEEP_BETWEEN_BATCHES)

    # --- Append results to staging file ---
    with open(out_path, "a", encoding="utf-8") as f:
        for entry in results:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # --- Update and persist state ---
    new_headwords = {e["headword"] for e in results}
    state["scored_headwords"] = sorted(scored_headwords | new_headwords)
    state["failed_batches"] = failed_batches
    state["last_cursor"] = last_cursor + len(rows)
    state["total_scored"] = total_scored
    state["total_flagged"] = total_flagged
    save_state(state_path, state)

    # --- Persist failed batches for review ---
    if failed_batches:
        failed_path = Path("failed_batches.json")
        with open(failed_path, "w", encoding="utf-8") as f:
            json.dump(failed_batches, f, ensure_ascii=False, indent=2)
        print(f"\nFailed batches saved to {failed_path} ({len(failed_batches)} batches)")

    # --- Summary ---
    print(f"\nScored {scored} new entries. Flagged {flagged} as potentially garbled (bits_per_byte > 2.5).")
    print(f"Total scored: {total_scored}, Total flagged: {total_flagged}")
    print(f"Staging file: {out_path}")
    print(f"State file: {state_path}")
    print("\nTop flagged entries in this run:")
    for entry in sorted(results, key=lambda x: -x["bits_per_byte"])[:10]:
        print(f"  {entry['headword']}: bpb={entry['bits_per_byte']:.3f} | {entry['myanmar'][:60]}...")


if __name__ == "__main__":
    main()
