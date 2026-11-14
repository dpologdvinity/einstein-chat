"""Run demo conversations through the live server, screenshot the app, and render the writeup PDF.

Usage (from celebrity_agent/, with the server running on PORT):
    python writeup/make_writeup.py            # or --reuse to skip the conversations and screenshot
Writes writeup/screenshot.png, writeup/transcript.json, and ../celebrity_agent.pdf (generated; not tracked).
"""

import html
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.style_module import STYLE_SPEC

PORT = int(os.getenv("WRITEUP_PORT", "8002"))  # a separate port, so a running app on 8000 is untouched
# The screenshot needs Playwright for Node; set NODE_PATH to the node_modules that contains it.
API = f"http://localhost:{PORT}/api"
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PDF_OUT = ROOT.parent / "celebrity_agent.pdf"

DEMO = [
    "Good evening, Professor Einstein. What did you mean when you said God does not play dice?",
    "And how did Niels Bohr respond to that?",
    "What do you think of the moon landing?",
    "Thank you, that was wonderful. Goodbye!",
]
OTHERS = [["Why did you sign the letter to President Roosevelt in 1939?"],
          ["Do you still play the violin? What does music mean to you?"]]

GUARDRAIL_ERRORS = (
    "Tested edge cases the guardrail gets right: the H-bomb test (1952), Hiroshima, Truman, G&ouml;del, and Picasso are answered; "
    "a knee injury, diet advice, Python code, the end of the Cold War, Obama, and his own death are declined. "
    "Errors found and fixed: over-broad keyword rules declined <i>Feynman diagrams</i> (1948&ndash;49), the <i>transistor radio</i> "
    "(on sale November 1954), <i>space stations</i> (von Braun, 1952), <i>JFK</i> and <i>Elvis</i> (both known by 1954), "
    "<i>quarks</i>, and <i>androids</i>, so those terms now go to the classifier; the year rule declined hypotheticals (&ldquo;What "
    "would physics look like in 2000?&rdquo;) and users describing themselves (&ldquo;I was born in 1990&hellip;&rdquo;); the "
    "rule for present-tense office questions declined &ldquo;Who is the president in 1940?&rdquo;, and was then removed "
    "in favor of the rule that &ldquo;now&rdquo; is the conversation's year; a final review found the detection rule declining "
    "&ldquo;Is gravitational wave detection possible?&rdquo; (now only &ldquo;waves were detected&rdquo; is caught), the year "
    "rule declining &ldquo;2000 BC&rdquo; (the classifier still declines it; see (e)), and <i>AI</i> matching the French &ldquo;j'ai&rdquo;. "
    "Errors that remain: (a) <i>lasers</i> are declined, although Einstein could explain stimulated emission (his 1917 idea) "
    "that lasers later built on; (b) <i>artificial intelligence</i> is declined because the term dates from August 1955, "
    "though he can discuss whether a machine could think (answered); (c) any mention of a later company, such as &ldquo;my "
    "grandson works at Google&rdquo;, declines the whole message; (d) <i>the 1954 World Cup</i> passes the guardrail although it "
    "lies outside his interests; the plan then finds no evidence and he says he doesn't recall, so the answer is still safe; (e) &ldquo;What was life like "
    "in 2000 BC?&rdquo; is declined by the classifier, which takes 2000 for a later year (a live test after the fix). "
    "Keyword rules are precise but brittle (false positives on terms), while the classifier can miss obscure post-1955 names, "
    "so the two are combined."
)


def converse(messages: list[str]) -> dict:
    conversation = requests.post(f"{API}/conversations", timeout=30).json()
    for message in messages:
        conversation = requests.post(f"{API}/conversations/{conversation['conversation_id']}/messages",
                                     json={"message": message}, timeout=300).json()
    return conversation


def transcript_html(conversation: dict) -> str:
    parts = []
    for turn in conversation["turns"]:
        text = html.escape(turn["content"]).replace("\n\n", "<br><br>")
        if turn["role"] == "user":
            parts.append(f'<div class="turn"><span class="u">User:</span> {text}</div>')
        else:
            sources = turn.get("sources") or []
            if sources:
                note = f'<div class="meta">Retrieved: {html.escape("; ".join(dict.fromkeys(s["title"] for s in sources)))}</div>'
            elif turn is conversation["turns"][-1] and conversation["ended"]:
                note = '<div class="meta">(farewell: should_end detected the goodbye; no retrieval)</div>'
            else:
                note = '<div class="meta">(declined by the guardrail; no retrieval)</div>'
            parts.append(f'<div class="turn a"><span class="u">Einstein:</span> {text}</div>{note}')
    parts.append(f'<div class="meta">Conversation ended: {conversation["ended"]}</div>')
    return "\n".join(parts)


def main() -> None:
    if "--reuse" in sys.argv:  # rebuild the PDF from the saved transcript and screenshot (no server, no API calls)
        demo = json.loads((HERE / "transcript.json").read_text())[0]
    else:
        others = [converse(messages) for messages in OTHERS]
        demo = converse(DEMO)
        (HERE / "transcript.json").write_text(json.dumps([demo, *others], indent=2, ensure_ascii=False))
        subprocess.run(["node", str(HERE / "screenshot.cjs"), f"http://localhost:{PORT}/", str(HERE / "screenshot.png"),
                        DEMO[0][:30]], check=True)

    sources = json.loads((ROOT / "data" / "sources.json").read_text())
    chunks = json.loads((ROOT / "data" / "index" / "chunks.json").read_text())["chunks"]
    page = (HERE / "writeup.html").read_text()
    for key, value in {
        "N_SOURCES": f"{len(sources):,}",
        "N_WORDS": f"{round(sum(len(s['text'].split()) for s in sources), -3):,}",
        "N_WIKI": str(sum(s["source"] == "Wikipedia" for s in sources)),
        "N_CHUNKS": f"{len(chunks):,}",
        "GUARDRAIL_ERRORS": GUARDRAIL_ERRORS,
        "STYLE_SPEC": html.escape(STYLE_SPEC.strip()),
        "SCREENSHOT": (HERE / "screenshot.png").as_uri(),
        "TRANSCRIPT": transcript_html(demo),
    }.items():
        page = page.replace("{{" + key + "}}", value)
    (HERE / "writeup_filled.html").write_text(page)
    subprocess.run(["npx", "--no-install", "playwright", "pdf", "--paper-format", "Letter",
                    (HERE / "writeup_filled.html").as_uri(), str(PDF_OUT)], check=True)
    print(f"Wrote {PDF_OUT}")


if __name__ == "__main__":
    sys.exit(main())
