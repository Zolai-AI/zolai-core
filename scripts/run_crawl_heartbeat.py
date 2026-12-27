"""Run the Zolai crawler as a heartbeat job.

Loads persisted seeds from config/seeds.json (so good seeds accumulate across
heartbeats), crawls genre-diverse Zolai content (news, story, proverb, letter,
essay, poem, self-improvement/motivation/advice, core language), saves new Zolai
records to data/raw/crawled.jsonl with SQLite dedup, and feeds newly-discovered
Zolai terms back into the seed store for the next run.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from zolai.crawler.engine import (  # noqa: E402
    CrawlEngine,
    DEFAULT_SEEDS,
    SeedManager,
    Paths,
)

WRITING_STYLE_SEEDS = [
    "Zolai news today",
    "Zolai short story",
    "Zolai proverb",
    "Zolai letter",
    "Zolai essay",
    "Zolai poem",
    "Zolai self improvement",
    "Zolai motivation",
    "Zolai advice",
    "Zolai daily life",
    "Zomi Khanggui literature",
    "Zolai grammar lesson",
]


def main() -> None:
    paths = Paths()
    seed_manager = SeedManager(paths)

    # Seed set: persisted user seeds + writing-style additions, de-duplicated.
    persisted = seed_manager.get_seeds(include_defaults=False) or list(DEFAULT_SEEDS)
    extra = [s for s in WRITING_STYLE_SEEDS if s.lower() not in {x.lower() for x in persisted}]
    seeds = list(dict.fromkeys(persisted + extra))

    # Persist any newly-added writing-style seeds so heartbeats reuse them.
    for s in extra:
        seed_manager.add_seed(s)

    engine = CrawlEngine()
    try:
        total = {"saved": 0, "found": 0, "skipped": 0, "errors": 0}
        for seed in seeds:
            stats = engine.crawl_seed(seed, max_results=6)
            for k in total:
                total[k] += stats[k]

        # Feed newly-discovered Zolai terms back into the seed store.
        output = paths.data_raw / "crawled.jsonl"
        new_seeds = 0
        if output.exists():
            for line in output.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                found = seed_manager.extract_seeds_from_text(line, max_results=3)
                for s in found:
                    if seed_manager.add_seed(s):
                        new_seeds += 1

        print(f"Crawl heartbeat complete: {total['saved']} new Zolai records saved")
        print(f"Seeds: {len(seeds)} | found: {total['found']} | "
              f"skipped: {total['skipped']} | errors: {total['errors']} | "
              f"new seeds added: {new_seeds}")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
