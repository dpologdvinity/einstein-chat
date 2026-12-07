# Architecture

This app is a chat agent that answers as Albert Einstein. Its knowledge ends at his death on 18 April 1955. A FastAPI backend runs the agent and stores conversations. A React/Vite frontend is the UI. Gemini writes the text, and a local embedding index supplies the evidence.

## Per-turn pipeline

`src/agent.respond` runs one user message through these steps:

```text
user message
    |
    v
should_end? --yes--> farewell_reply (LLM) + fixed sign-off ------------------+
    | no                                                                     |
    v                                                                        |
obviously_post_cutoff? --yes--> decline (in character) ----------------------+
    | no                                                                     |
    v                                                                        |
+---------------------- run in parallel (thread pool) ---------------------+ |
| guardrail classifier (LLM)    | content step                             | |
|   out_of_scope?               |   rewrite_query (LLM, if history)        | |
|                               |   hybrid retrieval (memory store)        | |
|                               |   evidence-grounded content plan (LLM)   | |
+--------------------------------------------------------------------------+ |
    |                                                                        |
    +-- out of scope --> decline; the content step is cancelled -------------+
    |                                                                        |
    v                                                                        |
stylize (LLM) -> checks (character, dates, LaTeX) -> retry once ------------+
                                                                             |
                                                                             v
                 25th user message? append sign-off, mark ended --> reply saved
```

- **Fast filter.** A regex catches post-1955 years in a year-like context ("in 1969") and well-known later terms (moon landing, internet). It declines right away, with no LLM call.
- **Guardrail and content in parallel.** The LLM classifier and the content step are independent, so they run at the same time. If the classifier declines, an event tells the content step to skip its planning call.
- **Content step.** If there is history, a follow-up is rewritten into a standalone query. Retrieval then picks evidence, and a temperature-0 planner writes a plan in which each claim is tagged with its evidence number.
- **Style.** A temperature-0.7 call writes the plan in Einstein's voice and adds nothing to it. A reply that breaks character or changes a date is regenerated once. If the retry is still flawed, the reply is not sent.
- **Ending.** A clear goodbye or thanks is detected by rules, not by the LLM. It gets a generated farewell plus one of four fixed sign-offs. After the 25th user message, the reply also ends with a sign-off. An ended conversation is read-only (the API returns 409).
- **Failure.** If an LLM call fails, the turn gets `FALLBACK_REPLY`, an in-character "ask me again". The guardrail fails closed: if it fails, no unchecked answer is sent.

"Now" is the conversation's own year: early 1955 by default, or a year from 1895 to 1954 chosen when the conversation starts. That year bounds what he knows and which chunks are retrieved.

## Module boundaries

- `server.py`: FastAPI app with the JSON API under `/api/...`. It also serves the built frontend from `frontend/dist`. It validates requests, holds one lock per conversation, and loads the memory store at startup.
- `src/agent.py`: runs one turn. It covers ending detection, the farewell and sign-off, the parallel guardrail and content steps, and the fallback replies.
- `src/guardrails.py`: the fast post-cutoff filter, the LLM scope classifier (reasons: ok, post_cutoff, outside_expertise, harmful, self_harm), and the in-character `decline`, which has a separate instruction per reason.
- `src/content_module.py`: query rewriting, the evidence formatting and hindsight filter, and the content planner.
- `src/style_module.py`: the style spec, `stylize`, and the checks for character breaks, dates, and LaTeX.
- `src/memory_store.py`: chunking, topic tagging, embedding, building the index, and hybrid retrieval.
- `src/conversations.py`: the `Conversation` dataclass. It stores each conversation as a JSON file (atomic writes) and also loads and saves the user's notes.
- `src/llm.py`: the Gemini client (retry and timeout options) and `query_llm`.
- `eval/`: the offline safety benchmark (`benchmark.json`), the harness that runs it through `agent.respond` and grades replies with an LLM judge (`run_eval.py`), and stored results. It is not used at runtime.
- `src/collect_sources.py`: an offline script that collects the sources, labels each with its license, and writes the
  public `data/sources.json` (plus, on the owner's machine only, a full build that includes the library texts).
- `src/summarize_library.py`: an offline script, run only where the library files are, that writes
  `data/summaries.json`: short summaries in our own words of library documents, each checked against its original.
- `frontend/src/App.jsx`: app state, meaning the conversation list, the open chat, and pending sends.
- `frontend/src/ChatPane.jsx`: the message list, the composer, and Edit, Rewind, and Branch.
- `frontend/src/Sidebar.jsx`: the conversation list, favorites, folders, archive, and rename.
- `frontend/src/api.js`: a thin `fetch` wrapper for the API.
- `frontend/src/avatars.js`, `photos.js`: image metadata.

## Data flow and storage

- `data/sources.json` is a list of sources. Each one has a kind (`source`), title, year, URL or citation, text,
  `license`, and `license_basis`, and sometimes a provenance `note`.
- `python -m src.memory_store` turns it into `data/index/chunks.json` (about 150-word chunks with metadata) and `data/index/embeddings.npy`. The server loads both at startup.
- Retrieval scores each chunk as cosine similarity plus 0.15 times keyword overlap and returns the top 6. At most 2 chunks come from one source, and 3 slots are kept for Einstein's own words when they score close to the best chunk.
- Each conversation is one JSON file, `data/conversations/<uuid>.json`. Its assistant turns record which chunks were retrieved.
- The user's "What he knows about you" notes are a single JSON file shared by all conversations.

There is no database. Per-file atomic writes keep one conversation's crash from touching another, and the files are easy to inspect.

## Public demo mode

Demo mode is designed for a public deployment where each visitor uses their own Gemini key. Set `PUBLIC_DEMO=1` to turn it on.

- Each browser generates a visitor id (32 hex characters), keeps it in `localStorage`, and sends it as `X-Visitor-Id`. It also sends its own key as `X-Gemini-Key`.
- The server stores each visitor's data under `data/visitors/<id>/conversations/` and `data/visitors/<id>/notes.json`. A visitor can have at most 300 conversations.
- The key is used only for that request. `src/llm.use_api_key` holds a per-request client in a `ContextVar`. The worker threads get it through `contextvars.copy_context()`. The key is never stored or logged.
- A rejected key or an exhausted quota raises `KeyProblem`, which becomes HTTP 401 or 429 so the UI can ask for a working key. Other LLM failures raise `LLMError` and become the in-character fallback reply.
- `GET /api/config` returns `{needs_key}` so the frontend knows whether to ask for a key.
- It is deployed as a Docker image (`Dockerfile`: the frontend is built with Node, then served by the Python app as
  uid 1000 on `$PORT` or 7860) on Render's free tier (`render.yaml`), which redeploys `main` when CI passes.

Without `PUBLIC_DEMO`, the app runs in local mode as before: a single user, `GEMINI_API_KEY` from the environment or `.env`, and data in `data/conversations/`.

## Sources and licensing

The public corpus contains only text that may be redistributed. Each source records why in `license`
(`public-domain-us`, `cc-by-sa-4.0`, `own-summary`, ...) and `license_basis`; sources with no license determined are
left out.

```text
web sources (Wikipedia, Wikisource, Gutenberg, ...) ----------------------------+
open copies of library documents (data/open_copies.json, data/raw/open/) ----------+--> data/sources.json (public)
library books (data/raw/library/, owner only) --> full build --> summaries -------+      --> data/index/
                                                   (git-ignored)    (data/summaries.json)
```

Library documents from Columbia's licensed databases (Einstein on Politics, The Human Side, Einstein on Peace, the
Einstein Collection, the 1925 travel diaries, Shankland's conversations) are not redistributed. Where an open copy
exists (a public-domain printing or translation), that copy is used. Every other library document is represented
by a summary of 60-200 words written by Gemini at temperature 0: facts, dates, names, and his argument, with no
quotations. A copy check rejects any summary that shares an 8-word run with the original. Summaries have the kind
`Summary`, so their chunks are reference text and the planner never presents them as Einstein's own words.
`tests/test_offline.py` (`LicenseGuard`) fails if any public source lacks an allowed license, if library text is in
the public corpus, or (on the owner's machine) if a summary copies its original.

## Technology choices

- **Gemini flash-lite**: low cost and latency. A turn makes up to four calls, so per-call cost matters.
- **fastembed with `BAAI/bge-small-en-v1.5`**: a 65 MB model that runs on a CPU. Embedding needs no API calls and retrieves well for its size.
- **FastAPI**: request validation, a thread pool for the blocking LLM calls, and one process on one port that serves both the API and the frontend.
- **React and Vite**: the UI is mostly state, builds are fast, and the dev server proxies `/api`.
- **Files instead of a database**: there is little data and little concurrency, and the files are easy to inspect and back up.
