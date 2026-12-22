"""
Fill missing Zolai dictionary fields (pos, english_clean, myanmar, confidence)
using Gemini, writing proposals directly to the canonical `dictionary` table.

Usage:
  python scripts/dictionary/fill_missing_vocab_gemini.py [--dry-run] [--batch 15] [--limit 50] [--db-path PATH]

Environment:
  ZOLAI_DB_PATH   canonical dictionary DB (default /home/ubuntu/zolai-ai/data/zolai.db)
  GEMINI_API_KEY  Gemini API key (required for live runs; never printed or committed)

Writes proposals only (never auto-verified):
  review_status='pending_review', pos_evidence='gemini_browser'
Existing rows: only empty fields are filled — never overwritten.
ZVS 2018 compliance: headwords are flagged zvs_compliance_status='pending'
until a human reviewer confirms them (no unverified 'verified' label).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from zolai.data import db
from zolai.shared.clock import stamp

DEFAULT_DB_PATH = Path("/home/ubuntu/zolai-ai/data/zolai.db")
MODEL = "gemini-2.5-flash-lite"


def resolve_db_path(db_path: Path) -> Path:
    """Resolve the target dictionary DB.

    Defaults to the canonical store. If ``ZOLAI_DB_PATH`` points at a file that
    does not exist or lacks a ``dictionary`` table (e.g. the deleted/empty
    checkout store ``zolai-core/data/zolai.db``), fall back to the canonical
    path with a warning so writes never land in the wrong store.
    """
    target = db_path
    try:
        con = db.connect(target)
        cur = con.cursor()
        cur.execute("SELECT 1 FROM dictionary LIMIT 1")
        con.close()
        return target
    except Exception as exc:
        if target == DEFAULT_DB_PATH:
            sys.stderr.write(f"WARNING: canonical DB {target} unreadable: {exc}\n")
            return target
        sys.stderr.write(
            f"WARNING: {target} is not a valid dictionary DB ({exc}); falling back to canonical {DEFAULT_DB_PATH}\n"
        )
        return DEFAULT_DB_PATH


SYSTEM = """You are a Zolai (Tedim Chin) linguistic expert.
For each Zolai headword given, provide a dictionary entry as JSON.
Rules:
- Tedim Zolai Standard (ZVS 2018) dialect only.
- topa (lord/master) is VALID — do not flag it.
- If a word is a proper noun (name/place), set pos="proper_noun" and english=[].
- If unsure, set confidence=0.5.
- Return a JSON array, one entry per headword.

Entry format:
{"zolai":"word","english":["trans1","trans2"],"pos":"noun|verb|adj|particle|proper_noun","english_clean":"brief cleaned meaning","myanmar":"Myanmar translation or empty","confidence":0.6,"dialect":"tedim","zvs_compliant":true}"""


def load_key() -> str | None:
    """Read the Gemini key from the environment only (never from a tracked file)."""
    return os.environ.get("GEMINI_API_KEY", "").strip() or None


def call_gemini(headwords: list[str], key: str) -> list[dict]:
    payload = json.dumps(
        {
            "system_instruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"parts": [{"text": "Define these Zolai headwords: " + ", ".join(headwords)}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }
    ).encode()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={key}",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        data = json.loads(r.read())
    raw = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw)


def candidate_rows(conn, limit: int) -> list[dict]:
    """Existing dictionary rows missing at least one translation field."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT id, zolai, pos, english_clean, myanmar, confidence
        FROM dictionary
        WHERE (pos IS NULL OR pos = '')
           OR (english_clean IS NULL OR english_clean = '')
           OR (myanmar IS NULL OR myanmar = '')
           OR (confidence IS NULL)
        ORDER BY id
        LIMIT ?
    """,
        (limit,),
    )
    columns = [d[0] for d in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def _english_text(entry: dict) -> str:
    translations = entry.get("english") or []
    clean = (entry.get("english_clean") or "").strip()
    if clean:
        return clean
    return ", ".join(str(t).strip() for t in translations if isinstance(t, str) and t.strip())


def upsert(entry: dict, conn) -> bool:
    """Fill only empty fields of an existing row; insert brand-new headwords."""
    cur = conn.cursor()
    hw = (entry.get("zolai") or "").strip()
    if not hw:
        return False
    cur.execute(
        "SELECT id, pos, english, english_clean, myanmar, confidence FROM dictionary WHERE zolai = ?",
        (hw,),
    )
    row = cur.fetchone()
    now = stamp()
    values = {
        "zolai": hw,
        "english": _english_text(entry),
        "english_clean": entry.get("english_clean") or "",
        "myanmar": entry.get("myanmar") or "",
        "pos": entry.get("pos") or "",
        "confidence": float(entry.get("confidence") or 0.5),
    }
    if row:
        row_id, old_pos, old_en_gloss, old_en, old_my, old_conf = row
        updates, params = [], []
        if (old_pos is None or old_pos == "") and values["pos"]:
            updates.append("pos = ?")
            params.append(values["pos"])
            updates.append("pos_evidence = ?")
            params.append("gemini_browser")
        if (old_en_gloss is None or old_en_gloss == "") and values["english"]:
            updates.append("english = ?")
            params.append(values["english"])
        if (old_en is None or old_en == "") and values["english_clean"]:
            updates.append("english_clean = ?")
            params.append(values["english_clean"])
        if (old_my is None or old_my == "") and values["myanmar"]:
            updates.append("myanmar = ?")
            params.append(values["myanmar"])
        if old_conf is None and values["confidence"]:
            updates.append("confidence = ?")
            params.append(values["confidence"])
        updates.append("review_status = ?")
        params.append("pending_review")
        updates.append("source = ?")
        params.append("gemini_vocab")
        updates.append("creator = ?")
        params.append("gemini_fill_script")
        updates.append("zvs_compliance_status = ?")
        params.append("pending")
        updates.append("updated_at = ?")
        params.append(now)
        params.append(row_id)
        cur.execute(f"UPDATE dictionary SET {', '.join(updates)} WHERE id = ?", params)
        return True
    cur.execute(
        """
        INSERT INTO dictionary (zolai, english, english_clean, myanmar, pos, pos_evidence,
            review_status, confidence, source, creator, source_type,
            zvs_compliance_status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
        (
            values["zolai"],
            values["english"],
            values["english_clean"],
            values["myanmar"],
            values["pos"],
            "gemini_browser",
            "pending_review",
            values["confidence"],
            "gemini_vocab",
            "gemini_fill_script",
            "gemini",
            "pending",
            now,
            now,
        ),
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Fill missing Zolai dictionary fields via Gemini.")
    parser.add_argument("--dry-run", action="store_true", help="show what would be done, no writes")
    parser.add_argument("--batch", type=int, default=15, help="Gemini batch size")
    parser.add_argument("--limit", type=int, default=50, help="max candidate rows to consider")
    parser.add_argument("--db-path", type=Path, default=None, help="canonical dictionary DB path")
    args = parser.parse_args()

    db_path = resolve_db_path(args.db_path or Path(os.environ.get("ZOLAI_DB_PATH", str(DEFAULT_DB_PATH))))
    key = load_key()
    print(f"Target dictionary DB: {db_path}")

    if not args.dry_run and not key:
        sys.stderr.write("ERROR: GEMINI_API_KEY is not set. Export it and rerun, or use --dry-run.\n")
        return 2

    conn = db.connect(db_path)
    try:
        candidates = candidate_rows(conn, args.limit)
        print(f"Candidate rows missing translation fields: {len(candidates)} (db={db_path})")
        for c in candidates[:25]:
            print(
                f"  id={c['id']} zolai={c['zolai']!r} pos={c['pos']!r} "
                f"english_clean={c['english_clean']!r} myanmar={c['myanmar']!r} "
                f"confidence={c['confidence']!r}"
            )
        if args.dry_run:
            print("Dry run: no writes performed.")
            return 0

        total_filled = 0
        for i in range(0, len(candidates), args.batch):
            batch = candidates[i : i + args.batch]
            headwords = [c["zolai"] for c in batch]
            try:
                entries = call_gemini(headwords, key)
            except Exception as e:
                sys.stderr.write(f"\n  Gemini error at batch {i}: {e} — stopping\n")
                break
            by_headword = {str(e.get("zolai", "")).strip().lower(): e for e in entries if e.get("zolai")}
            for c in batch:
                entry = by_headword.get(c["zolai"].lower())
                if entry:
                    if upsert(entry, conn):
                        total_filled += 1
            conn.commit()
            done = min(i + args.batch, len(candidates))
            sys.stdout.write(f"\r  [{done}/{len(candidates)}] filled={total_filled}  ")
            sys.stdout.flush()
            time.sleep(1.2)
        print()
        print(f"Filled: {total_filled}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
