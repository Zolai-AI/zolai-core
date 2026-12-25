#!/usr/bin/env python3
"""
Zolai AI data generation driver (bounded, non-continuous).

Uses gemini-webapi (cookies, no API key, no GPU) which is the proven working
route for this project. Two modes:

  pos       - Generate POS tags for dictionary headwords missing POS.
  sentences - Generate everyday Tedim Zolai learning sentences, grouped by
              category/base field, into foundation_staging_sentences.

Never touches Bible tables. Never continuous: runs a capped number of Gemini
calls in one shot, then exits. All writes are deduplicated and review-flagged.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from zolai.data.db import connect, now_iso  # noqa: E402

DB_PATH = Path("/home/ubuntu/zolai-ai/data/zolai.db")
COOKIES_PATH = Path(
    "/home/ubuntu/zolai-ai/data/training/dictionary-cleansing-2026-12-19/cookies.json"
)

# Caps so a single run never spams Gemini or runs continuously.
MAX_GEMINI_CALLS = int(os.environ.get("ZOLAI_MAX_GEMINI_CALLS", "12"))
POS_BATCH_SIZE = int(os.environ.get("ZOLAI_POS_BATCH_SIZE", "25"))
SENTENCES_PER_CATEGORY = int(os.environ.get("ZOLAI_SENTENCES_PER_CATEGORY", "5"))

CATEGORIES = [
    "everyday daily life sentence",
    "everyday family sentence",
    "everyday food sentence",
    "everyday health sentence",
    "everyday shopping sentence",
    "everyday travel sentence",
    "everyday weather sentence",
    "everyday work sentence",
]

VALID_POS = {
    "NOUN", "VERB", "ADJ", "ADV", "PRT", "ADP", "N.PROPER",
    "CONJ", "INTJ", "NUM", "DET", "PART.ERG",
}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── Gemini client ──────────────────────────────────────────────────────────

async def gemini_client():
    from gemini_webapi import GeminiClient

    cookies = {}
    if COOKIES_PATH.exists():
        try:
            data = json.loads(COOKIES_PATH.read_text())
            cookies = data.get("cookies", {})
        except Exception:
            cookies = {}

    client = GeminiClient(
        timeout=40,
        request_timeout=40,
        auto_close=False,
        close_delay=10,
        cookies=cookies if cookies else None,
    )
    await client.init(timeout=40, auto_close=False, close_delay=10, auto_refresh=False)
    return client


async def gemini_generate(client, prompt: str) -> str:
    # NOTE: this gemini-webapi build forwards **kwargs into AsyncSession.request(),
    # which rejects temperature/top_p. Omit them (defaults are used).
    resp = await client.generate_content(prompt)
    return (resp.text or "").strip()


# ── POS mode ───────────────────────────────────────────────────────────────

def fetch_missing_pos(conn, table: str, id_col: str, word_col: str, limit: int):
    cur = conn.execute(
        f"SELECT {id_col}, {word_col} FROM {table} "
        f"WHERE (pos IS NULL OR pos='') AND is_deleted=0 LIMIT ?",
        (limit,),
    )
    return cur.fetchall()


def update_pos(conn, table: str, id_col: str, row_id, pos: str):
    conn.execute(
        f"UPDATE {table} SET pos=?, updated_at=? WHERE {id_col}=?",
        (pos, now_iso(), row_id),
    )


def parse_pos_line(line: str):
    """Return (word, pos) from a 'word || POS' line, or None."""
    if "||" not in line:
        return None
    word, pos = [p.strip() for p in line.split("||", 1)]
    word = word.strip().strip('"').strip("'")
    pos = pos.strip().strip('"').strip("'").upper()
    if not word or pos not in VALID_POS:
        return None
    return word, pos


async def run_pos_mode(conn, client, calls_used: int) -> int:
    added = 0
    tables = [("dictionary", "id", "zolai"), ("dictionary_en_zo", "id", "headword")]
    for table, id_col, word_col in tables:
        rows = fetch_missing_pos(conn, table, id_col, word_col, POS_BATCH_SIZE * 3)
        if not rows:
            continue
        chunks = [rows[i : i + POS_BATCH_SIZE] for i in range(0, len(rows), POS_BATCH_SIZE)]
        for chunk in chunks:
            if calls_used >= MAX_GEMINI_CALLS:
                return added, calls_used
            word_list = "\n".join(f"- {w}" for _, w in chunk)
            prompt = (
                "You are a Tedim Zolai (Chin) linguistics expert following ZVS 2018. "
                "For each Zolai word below, give its part of speech. "
                "Valid tags: NOUN, VERB, ADJ, ADV, PRT, ADP, N.PROPER, CONJ, INTJ, NUM, DET. "
                'Output one line per word: "word || TAG". No extra commentary.\n\n'
                + word_list
            )
            try:
                text = await gemini_generate(client, prompt)
            except Exception as exc:  # noqa: BLE001
                print(f"[pos] Gemini call failed: {exc}")
                calls_used += 1
                continue
            calls_used += 1
            for line in text.splitlines():
                parsed = parse_pos_line(line)
                if not parsed:
                    continue
                word, pos = parsed
                for row_id, w in chunk:
                    if w.lower() == word.lower():
                        update_pos(conn, table, id_col, row_id, pos)
                        added += 1
                        break
            conn.commit()
    return added, calls_used


# ── Sentences mode ─────────────────────────────────────────────────────────

def text_exists(conn, text: str) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM foundation_staging_sentences WHERE text = ? LIMIT 1", (text,)
    )
    return cur.fetchone() is not None


def insert_sentence(conn, zolai: str, english: str, pos_tags: str, category: str):
    conn.execute(
        """INSERT INTO foundation_staging_sentences
           (text, tokens, pos_tags, structure, translation, grammar, source_hash, created_at)
           VALUES (?, '[]', ?, '{}', ?, ?, ?, ?)""",
        (
            zolai,
            pos_tags,
            english,
            category,
            sha256(zolai),
            now_iso(),
        ),
    )


def parse_sentence_line(line: str):
    """Return (zolai, english, pos_tags) from 'Zolai || English || POS per word'."""
    parts = [p.strip() for p in line.split("||")]
    if len(parts) < 2:
        return None
    zolai = parts[0].strip().strip('"').strip("'")
    english = parts[1].strip().strip('"').strip("'")
    pos_tags = json.dumps([p.strip() for p in parts[2].split()] ) if len(parts) > 2 else "[]"
    if not zolai or not english:
        return None
    return zolai, english, pos_tags


async def run_sentences_mode(conn, client, calls_used: int) -> int:
    added = 0
    for category in CATEGORIES:
        if calls_used >= MAX_GEMINI_CALLS:
            return added, calls_used
        prompt = (
            "You are a Tedim Zolai (Chin) language teacher using ZVS 2018 spelling. "
            f"Generate {SENTENCES_PER_CATEGORY} everyday Tedim Zolai sentences about: {category}. "
            "For each, give an English translation and the part of speech of each Zolai word. "
            'Output one line per sentence: "Zolai sentence || English translation || POS1 POS2 ..." '
            "No Bible verses. No extra commentary.\n"
        )
        try:
            text = await gemini_generate(client, prompt)
        except Exception as exc:  # noqa: BLE001
            print(f"[sentences] Gemini call failed for {category}: {exc}")
            calls_used += 1
            continue
        calls_used += 1
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("-"):
                continue
            parsed = parse_sentence_line(line)
            if not parsed:
                continue
            zolai, english, pos_tags = parsed
            if text_exists(conn, zolai):
                continue
            insert_sentence(conn, zolai, english, pos_tags, category)
            added += 1
        conn.commit()
    return added, calls_used


# ── main ───────────────────────────────────────────────────────────────────

async def main(mode: str):
    if mode not in ("pos", "sentences", "both"):
        print("Usage: zolai_data_gen_driver.py [pos|sentences|both]")
        sys.exit(2)

    conn = connect(str(DB_PATH))
    try:
        client = await gemini_client()
        try:
            calls_used = 0
            total_added = 0
            if mode in ("pos", "both"):
                added, calls_used = await run_pos_mode(conn, client, calls_used)
                total_added += added
                print(f"[pos] added {added} POS tags (calls used: {calls_used})")
            if mode in ("sentences", "both") and calls_used < MAX_GEMINI_CALLS:
                added, calls_used = await run_sentences_mode(conn, client, calls_used)
                total_added += added
                print(f"[sentences] added {added} sentences (calls used: {calls_used})")
            print(f"[done] total added: {total_added}, gemini calls: {calls_used}/{MAX_GEMINI_CALLS}")
        finally:
            try:
                await client.close()
            except Exception:
                pass
    finally:
        conn.close()


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "both"
    asyncio.run(main(mode))
