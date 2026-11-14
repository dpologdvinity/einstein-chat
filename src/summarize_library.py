"""Summaries in our own words of the library documents, for the public index.

The library texts (Einstein on Politics, The Human Side, Einstein on Peace, the Einstein Collection, the 1925 travel
diaries, Shankland's conversations) come from Columbia's licensed databases and may not be redistributed. So the public
index holds, for each such document without an open copy, a short summary written by Gemini at temperature 0: its
facts, dates, names, recipient, and argument, with no quotations. A copy check rejects any summary that shares an
8-word run with the original; a rejected draft is retried once with the copied run named, then dropped.

Summaries are stored as source kind "Summary" (reference text, never treated as Einstein's own words) with license
"own-summary" and a citation of the book and item.

Run locally only (it needs the library files):  python -m src.summarize_library [--limit N] [--ids 12,40]
It reads data/raw/library/sources_full.json (written by src.collect_sources when the library files are present) and
data/open_copies.json, and writes data/summaries.json, resuming where a previous run stopped.
"""

import argparse
import json
import re
import time
from collections.abc import Callable
from pathlib import Path

from .llm import KeyQuota

ROOT = Path(__file__).resolve().parent.parent
FULL_SOURCES = ROOT / "data" / "raw" / "library" / "sources_full.json"  # the full build, licensed text included
OPEN_COPIES = ROOT / "data" / "open_copies.json"  # library documents that have an open copy (no summary needed)
SUMMARIES = ROOT / "data" / "summaries.json"

COPY_RUN = 8  # words in a row shared with the original: copied, not summarized
MIN_WORDS, MAX_WORDS = 60, 200
PART_WORDS = 1500  # longer documents (the Einstein on Peace chapters) are summarized part by part
QUOTED = re.compile(r"[\"“”„«»]([^\"“”„«»]+)[\"“”„«»]")

LLM = Callable[..., str]


def words(text: str) -> list[str]:
    return [w.lower() for w in cased_words(text)]


def cased_words(text: str) -> list[str]:
    """Words with their case; the later parts of a hyphenated word take the first part's capital ("Co-operation")."""
    out = []
    for compound in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", text.replace("’", "'").replace("'", "")):
        first, *rest = compound.split("-")
        out += [first] + [w[:1].upper() + w[1:] if first[0].isupper() else w for w in rest]
    return out


NAME_LINKS = {"of", "for", "and", "the", "a", "an", "in", "on", "at", "to", "de", "du", "von", "van", "und", "der"}


def is_name(run: list[str]) -> bool:
    """A run whose every content word is capitalized is a name or title ("Women's International League for Peace and
    Freedom"), which a summary has to repeat, not copied wording."""
    content = [w for w in run if w.lower() not in NAME_LINKS]
    return bool(content) and all(w[0].isupper() or w[0].isdigit() for w in content)


def copied_run(summary: str, original: str, n: int = COPY_RUN) -> str | None:
    """The first run of n words (ignoring case and punctuation) that the summary shares with the original, unless it
    is a name."""
    source = words(original)
    runs = {tuple(source[i:i + n]) for i in range(len(source) - n + 1)}
    mine = cased_words(summary)
    for i in range(len(mine) - n + 1):
        run = mine[i:i + n]
        if tuple(w.lower() for w in run) in runs and not is_name(run):
            return " ".join(w.lower() for w in run)
    return None


def problems(summary: str, original: str) -> list[str]:
    """Why a summary can't be used (empty if it can)."""
    found = []
    count = len(summary.split())
    if not MIN_WORDS <= count <= MAX_WORDS:
        found.append(f"it has {count} words; write {MIN_WORDS} to {MAX_WORDS} words")
    if any(len(q.split()) >= 3 for q in QUOTED.findall(summary)):
        found.append("it contains a quotation; paraphrase instead of quoting")
    run = copied_run(summary, original)
    if run:
        found.append(f'it copies the original\'s wording ("{run}"); say it in different words')
    return found


def prompt(item: dict, feedback: list[str] | None = None) -> str:
    retry = ""
    if feedback:
        retry = "\nYour previous summary could not be used because " + "; and ".join(feedback) + ".\n"
    return f"""You write short factual summaries of historical documents for a reference index about Albert Einstein.

Document: {item['title']} ({item['source']}, {item.get('year') or 'undated'})
Published in: {item['url']}

Summarize this document in {MIN_WORDS}-{MAX_WORDS} words of plain English, in the third person ("Einstein writes...").
Keep the facts: dates, places, names, who wrote to whom, and the argument or position Einstein takes and his reasons.
Rules:
- Use entirely your own words. Never quote, and never reuse a phrase of six or more words from the document.
- No quotation marks. No opinions of your own, nothing that is not in the document, and no later history.
- If the document is in German, write the summary in English.
{retry}
Document text:
{item['text']}

Summary:"""


def summarize(item: dict, llm: LLM) -> str | None:
    """A usable summary of one document, or None if two drafts both failed the checks."""
    feedback = None
    for _ in range(2):
        draft = " ".join(llm(prompt(item, feedback), temperature=0.0).split())
        feedback = problems(draft, item["text"])
        if not feedback:
            return draft
    return None


def summarize_patiently(item: dict, llm: LLM, sleep: Callable[[float], None] = time.sleep,
                        waits: tuple[float, ...] = (60,) * 10) -> str | None:
    """summarize(), waiting out the free tier's per-minute limit; a quota that outlasts every wait is raised."""
    for wait in (*waits, None):
        try:
            return summarize(item, llm)
        except KeyQuota:
            if wait is None:
                raise
            sleep(wait)
    return None


def parts(item: dict, limit: int = PART_WORDS) -> list[dict]:
    """Split a long document at paragraph breaks into parts of at most about `limit` words (2000 at most)."""
    if len(item["text"].split()) <= limit:
        return [item]
    chunks, current = [], []
    for para in re.split(r"\n\s*\n", item["text"]):
        if current and len(" ".join(current + [para]).split()) > limit:
            chunks.append(current)
            current = []
        current.append(para)
    chunks.append(current)
    pieces = []
    for paragraphs in chunks:  # a single huge paragraph is cut by words so no part exceeds 2000 words
        text = "\n\n".join(paragraphs).split()
        pieces += [" ".join(text[i:i + 2000]) for i in range(0, len(text), 2000)]
    return [{**item, "text": text, "title": f"{item['title']} (part {n})"} for n, text in enumerate(pieces, 1)]


def summary_source(item: dict, summary: str) -> dict:
    """The public source record for one summary."""
    return {"source": "Summary", "title": f"{item['title']} (summary)", "url": item["url"], "year": item.get("year"),
            "text": summary, "license": "own-summary",
            "note": f"Summary in our own words (no quotations) of a {item['source'].lower()} published in "
                    f"{item['url']}. Written with Gemini; checked to share no {COPY_RUN}-word run with the original."}


def library_items(full: list[dict], open_titles: set[str]) -> list[dict]:
    """The documents to summarize: library or other copyrighted text without an open copy, long ones in parts."""
    items = [s for s in full if s.get("license") in ("library", "copyrighted") and s["title"] not in open_titles]
    return [part for item in items for part in parts(item)]


def prune(done: list[dict], items: list[dict]) -> list[dict]:
    """Drop summaries of documents that are no longer summarized (e.g. an open copy was found for them)."""
    wanted = {f"{item['title']} (summary)" for item in items}
    return [s for s in done if s["title"] in wanted]


def main() -> None:
    from .llm import query_llm

    parser = argparse.ArgumentParser(description="Summarize the library documents in our own words.")
    parser.add_argument("--limit", type=int, help="summarize at most this many new documents")
    parser.add_argument("--ids", help="comma-separated indexes into the list of documents to summarize")
    args = parser.parse_args()

    full = json.loads(FULL_SOURCES.read_text())
    copies = json.loads(OPEN_COPIES.read_text()) if OPEN_COPIES.exists() else []
    open_titles = {title for c in copies for title in c["library_titles"]}
    items = library_items(full, open_titles)
    if args.ids:
        items = [items[int(i)] for i in args.ids.split(",")]
    done = json.loads(SUMMARIES.read_text()) if SUMMARIES.exists() else []
    if not args.ids:
        kept = prune(done, items)
        if len(kept) < len(done):
            print(f"Pruned {len(done) - len(kept)} summaries of documents that are no longer summarized")
        done = kept
    have = {s["title"] for s in done}
    todo = [i for i in items if f"{i['title']} (summary)" not in have][:args.limit]
    print(f"{len(items)} documents, {len(items) - len(todo)} already summarized, {len(todo)} to do")
    dropped = []
    for n, item in enumerate(todo, 1):
        summary = summarize_patiently(item, query_llm)
        if summary is None:
            dropped.append(item["title"])
            print(f"DROPPED {item['title'][:80]}: both drafts failed the checks")
            continue
        done.append(summary_source(item, summary))
        SUMMARIES.write_text(json.dumps(done, indent=2, ensure_ascii=False))  # saved as it goes, so a rerun resumes
        print(f"{n:>4}/{len(todo)}  {len(summary.split()):>3} words  {item['title'][:80]}")
    print(f"\n{len(done)} summaries in {SUMMARIES.relative_to(ROOT)}; {len(dropped)} dropped")


if __name__ == "__main__":
    main()
