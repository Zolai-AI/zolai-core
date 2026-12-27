"""Build data/tongdot_search_words.txt from existing Zolai sources.

Extracts candidate Zolai headwords from training sentences, eval gold files,
vocab disagreement reports, and rvasia_tedim titles. Used as input for
fetch_tongdot_dictionary.py.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DATA = Path("data")
words: set[str] = set()

# 1. Training generated sentences: has 'word' field + zolai sentence
for name in [
    "generated_sentences_v1.jsonl",
    "generated_sentences_v2.jsonl",
    "generated_sentences_validated.jsonl",
    "generated_sentences_for_validation.jsonl",
]:
    p = DATA / "training" / name
    if not p.exists():
        continue
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            w = str(obj.get("word", "")).strip()
            if w:
                words.add(w)
            z = str(obj.get("zolai", "")).strip()
            if z:
                first = z.split()[0].strip(".,!?;:")
                if first:
                    words.add(first)

# 2. Eval gold files: tokens' text
for name in ["pos_gold_v0.jsonl", "morph_gold_v0.jsonl", "grammar_gold_v0.jsonl"]:
    p = DATA / "eval" / name
    if not p.exists():
        continue
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            for tok in obj.get("tokens", []):
                t = str(tok.get("text", "")).strip()
                if t:
                    words.add(t)

# 3. Vocab disagreement reports: headword field
for p in (DATA / "reports").glob("*.jsonl"):
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            hw = str(obj.get("headword", "")).strip()
            if hw:
                words.add(hw)

# 4. rvasia_tedim titles: extract plausible words
p = DATA / "rvasia_tedim.jsonl"
if p.exists():
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            title = str(obj.get("title", ""))
            for w in title.split():
                w = w.strip(".,!?:;()'\"")
                if w and len(w) > 1 and not w[0].isdigit():
                    words.add(w)

# Filter: keep plausible Zolai words (letters + apostrophe, at least 2 chars,
# containing at least one letter)
clean: set[str] = set()
for w in words:
    w2 = re.sub(r"^[^A-Za-z']+|[^A-Za-z']+$", "", w)
    if w2 and len(w2) >= 2 and re.search(r"[A-Za-z]", w2):
        clean.add(w2.lower())

out_path = DATA / "tongdot_search_words.txt"
out_path.parent.mkdir(parents=True, exist_ok=True)
with out_path.open("w", encoding="utf-8") as fh:
    for w in sorted(clean):
        fh.write(w + "\n")

print(f"Total unique words: {len(clean)}")
print(f"Wrote {out_path}")
