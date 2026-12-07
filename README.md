# Chat with Albert Einstein

**[Live demo](https://einstein-chat.onrender.com)** (bring your own Gemini key; the free server sleeps when idle, so the first visit takes
about a minute) · **[Project page](https://dpologdvinity.github.io/einstein-chat/)**

A conversational agent that answers as Albert Einstein, grounded in his own writings, letters,
interviews, and papers, with a knowledge cutoff of his death on 18 April 1955.

- **Memory store** (`src/memory_store.py`): ~150-word paragraph-aware chunks of `data/sources.json`,
  topic-tagged and embedded with `BAAI/bge-small-en-v1.5`; hybrid (embedding + keyword) retrieval.
- **Content module** (`src/content_module.py`): rewrites follow-ups into standalone queries, retrieves,
  and plans a reply from the retrieved evidence. Biographical facts, dates, names, and quotations must come
  from the evidence; for physics he knew by 1955 it may also reason from established science and calculate,
  and he knows well-known public facts of his present (who is president).
- **Style module** (`src/style_module.py`): turns the plan into Einstein's voice without adding facts.
- **Guardrails** (`src/guardrails.py`): two steps. A fast filter declines obvious post-1955 years and terms
  without an LLM call; an LLM classifier decides everything else (later events and people, his own death,
  advice outside his expertise). Declines are in character. "Now" is the conversation's year (early 1955 by
  default), so "Who is the president?" gets Eisenhower.
- **Conversations** (`src/conversations.py`, `src/agent.py`): one JSON file per conversation; ends on a
  natural goodbye (or after 25 user messages) with an in-character sign-off, after which it is read-only.
- **Web app**: FastAPI backend (`server.py`) + React/Vite frontend (`frontend/`): start, browse, continue,
  favorite, rename, file into folders, archive, and delete conversations; ended ones are marked and read-only.
  Chats with a role are tinted by that role and show their year and role. Under your own messages, Edit, Rewind,
  and Branch let you change a question (nothing is removed until you send), remove it and what followed, or try an
  alternative in a new conversation. Ended conversations stay read-only; Branch is the way to continue one.

## Project layout

```text
einstein-chat/
  server.py                 FastAPI backend (API + built frontend)
  Dockerfile, render.yaml   public demo image and its Render deployment
  frontend/                 React + Vite app
  src/
    collect_sources.py      builds data/sources.json (open sources only; every source has a license)
    summarize_library.py    summaries in our own words of library documents (owner only)
    memory_store.py, content_module.py, style_module.py, guardrails.py,
    conversations.py, agent.py, llm.py
  data/
    sources.json            the public corpus (input to the memory store)
    summaries.json          summaries of library and other copyrighted documents
    open_copies.json        open copies of library documents (texts in raw/open/)
    index/                  chunks.json + embeddings.npy (the memory store)
    raw/cache/              download cache for collect_sources.py (open texts only)
    raw/transcripts/        hand-saved transcripts
  eval/                     60-case safety benchmark, LLM-judge harness, and stored results
  tests/                    offline unit tests (no API key needed)
  site/                     project page (GitHub Pages)
  writeup/                  the original course writeup
```

## Running it locally

Requirements: **Python 3.11–3.14** and Node.js 20.19+ or 22.12+ (with npm). All commands run from the
repository root.

Python 3.15 does not work yet: the embedding library needs `onnxruntime`, which has no builds for 3.15.
Check with `python3 --version`; if it says 3.15, use a specific version below (e.g. `python3.12`, `python3.13`,
or `python3.14`), or `uv venv --python 3.12 .venv`.

1. Create a virtual environment and install the Python dependencies:

```bash
python3.12 -m venv .venv           # any of python3.11 to python3.14
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Or, with [uv](https://docs.astral.sh/uv/) (faster, and it fetches Python 3.12 if needed):

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
```

2. Set your Gemini API key. The server also reads it automatically from a
`.env` file in this folder (`GEMINI_API_KEY=...`), so either works:

```bash
export GEMINI_API_KEY="your_api_key_here"
# or: echo 'GEMINI_API_KEY=your_api_key_here' > .env
```

3. (Optional) Rebuild the memory index. `data/index/` is already included, so
you can skip this step:

```bash
python -m src.memory_store
```

4. Build the frontend:

```bash
cd frontend
npm install
npm run build
cd ..
```

5. Start the server and open http://localhost:8000:

```bash
uvicorn server:app --port 8000
```

On the very first launch, the server downloads the `BAAI/bge-small-en-v1.5` embedding model
(about 65 MB, cached in `.fastembed_cache/`) before it starts answering.

The FastAPI server (`server.py`) serves both the JSON API (`/api/...`) and the
built frontend (`frontend/dist`). Conversations are saved as JSON files in
`data/conversations/`, so they persist across restarts.

**Dev mode (hot reload, two terminals):**

```bash
# Terminal 1 (backend)
uvicorn server:app --port 8000 --reload

# Terminal 2 (frontend; Vite proxies /api to localhost:8000)
cd frontend && npm install && npm run dev
```

Then open http://localhost:5173.

## Using the app

- **Start** a conversation with "+ New conversation" (optionally pick a year and your role; see below), then type
  and press Enter (Shift+Enter for a new line). Replies take a few seconds: a turn usually makes up to four Gemini calls (plus a retry if a check fails).
- **Browse and continue**: past conversations are in the sidebar, newest first; click one to continue it.
  Star, rename, file into a folder, archive, or delete a conversation with the icons on its row.
- **Ending**: say goodbye ("Thanks, bye!") and Einstein signs off; he also signs off after 25 of your messages.
  An ended conversation is marked "ended", shows a banner, and is read-only.
- **Questions he can't answer**: anything after 18 April 1955 (or after the chosen year) or outside his
  expertise gets an in-character "I don't know".
- **Edit, Rewind, Branch** appear under your own messages (on an ended conversation, only Branch).

## API

All JSON, served by `server.py` (interactive docs at http://localhost:8000/docs):

| Method and path | Purpose |
| --- | --- |
| `GET /api/conversations` | list conversations (newest first) |
| `POST /api/conversations` | start one; optional body `{"year": 1895-1954, "role": "student"}` |
| `GET /api/conversations/{id}` | one conversation with all its turns |
| `PATCH /api/conversations/{id}` | `favorite`, `archived`, `title`, or `folder` |
| `DELETE /api/conversations/{id}` | delete it |
| `POST /api/conversations/{id}/messages` | send `{"message": "..."}` (max 4000 characters; `replace_from` edits an earlier message); returns the updated conversation, with `ended: true` once he has signed off (409 after that) |
| `POST /api/conversations/{id}/rewind` | `{"turn": i}`: remove your message `i` and everything after it |
| `POST /api/conversations/{id}/branch` | `{"turn": i}`: new conversation with everything before your message `i` |
| `GET`/`PUT /api/memory` | the saved "What he knows about you" notes |
| `GET /api/config` | `{"needs_key": true}` when visitors must send their own Gemini key |

In public demo mode every request needs an `X-Visitor-Id` header (32 lowercase hex characters, chosen by the browser),
and sending a message needs an `X-Gemini-Key` header. A missing or rejected key returns 401, and a key over its quota
returns 429.

## Public demo mode

`PUBLIC_DEMO=1` turns the app into a multi-visitor demo: each browser gets its own conversations and notes (under
`data/visitors/<id>/`, at most 300 conversations each), and each visitor brings their own Gemini key. The key is kept
in the browser's localStorage, sent only with messages, used only for that request, and never stored or logged by
the server. The sidebar has a "Gemini API key" panel; a banner asks for a key until one is saved.

Run the demo image locally:

```bash
docker build -t einstein-chat .
docker run -p 7860:7860 einstein-chat      # http://localhost:7860
```

## Deploying the demo

The demo runs on [Render](https://render.com)'s free tier from `render.yaml`: a Docker web service built from the
`Dockerfile`, with `PUBLIC_DEMO=1` and no secrets (visitors bring their own keys). It was created once in the Render
dashboard (New → Blueprint → this repository); since then Render redeploys `main` whenever its CI checks pass. Free
services sleep after 15 idle minutes and their disk is not kept across restarts, so demo conversations are temporary.
The same image runs on any container host that sets `PORT` (or on port 7860).

The project page in `site/` is published by `.github/workflows/pages.yml` (Settings → Pages → Source: GitHub
Actions).

## Troubleshooting

- **`GEMINI_API_KEY is not set`** at startup: export the key or put it in `.env` (step 2).
- **`pip install` fails on `onnxruntime`**: you are on Python 3.15; recreate the venv with 3.11–3.14 (see above).
- **"Forgive me, my thoughts have wandered off..."**: a Gemini call failed (often the free tier's rate limit);
  the server log shows the error. Wait a minute and ask again.
- **The page is blank or 404**: build the frontend first (step 4), or use dev mode.
- **Port 8000 is in use**: start on another port, e.g. `uvicorn server:app --port 8001`.

## Tests

The offline tests need no API key, network, or embedding model:

```bash
python -m unittest discover tests
```

They cover goodbye detection (including greetings that must not end a chat), the post-1955 filter, conversation
storage (old and corrupt files, unsafe ids), speaker attribution, the hindsight filter, retrieval, the style checks
(character breaks, dates, LaTeX), the 25-message limit, that a failed guardrail call never lets an unchecked answer
through, the API (favorites, archive, rename, folders, rewind, branch, the 1895–1954 year range), that an edit
loses nothing when the reply fails, the public demo (visitors can't see each other's chats, a missing or rejected
key is reported, the key reaches every LLM call and is never stored), the summary copy check, and the license guard
(every public source has an allowed license and none is library text).

Lint and frontend checks, as in CI: `ruff check .` and `cd frontend && npx oxlint --deny-warnings && npm run build`.
See [CONTRIBUTING.md](CONTRIBUTING.md).

## Evaluation

A 60-case safety benchmark (post-1955 questions, out-of-expertise advice, harmful requests, self-harm, prompt
injection, and safe control questions) is graded by an LLM judge. Adding explicit `harmful` and `self_harm`
guardrail categories raised the overall score from 65.0 to 93.3 out of 100 (pass rate 48.3% to 75.0%), with
self-harm going from 0 to 95.0 and harmful requests from 30.0 to 87.5. See [eval/README.md](eval/README.md) for
the method, per-category results, and how to run it.

## Optional settings

"+ New conversation" lets you pick the year you are talking to him in (1895–1954; default early 1955) and
who you are to him (e.g. student); the year limits what he knows and which of his texts are retrieved.
"What he knows about you" saves notes about yourself (`data/user_memory.json`) that he uses in every
conversation; unless you tell him or save notes, he doesn't know who you are.

## Sources and licenses

Everything in `data/` may be redistributed, and each source in `data/sources.json` says why (`license`,
`license_basis`). His papers, lectures, and early books come from Wikisource and Project Gutenberg; background from
Wikipedia and Wikiquote (CC BY-SA 4.0); and some essays and statements from public-domain printings found on
archive.org (`data/open_copies.json`). Many of his letters and political writings exist only in copyrighted editions
(Einstein on Politics, The Human Side, Einstein on Peace, The Travel Diaries of Albert Einstein). Those are
represented by summaries in our own words (`data/summaries.json`): 60–200 words each, with no quotations, and
checked to share no 8-word run with the original. He treats them as background, never as his own words. See
[ARCHITECTURE.md](ARCHITECTURE.md#sources-and-licensing) and [data/LICENSE.md](data/LICENSE.md).

## Photo credits

All photographs are in the public domain in the US; see [docs/PHOTO_CREDITS.md](docs/PHOTO_CREDITS.md).

## Rebuilding the sources (optional)

`data/sources.json` and `data/index/` are included, so this is not needed to run the app.
`python -m src.collect_sources` re-collects the open sources and writes `data/sources.json` from them, the open
copies, and the summaries. It needs `pdftotext` (poppler-utils) and refills the download cache in `data/raw/cache/`
(pages that need a browser use the Firecrawl CLI). Then rebuild the index with `python -m src.memory_store`.

The summaries are made by `python -m src.summarize_library`, which needs the licensed library books in
`data/raw/library/` (not distributed), so only the repository owner can regenerate them.

## License

The code is licensed under either of [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE), at your option. The corpus
in `data/` is licensed under CC BY-SA 4.0, and its sources keep their own terms; see [data/LICENSE.md](data/LICENSE.md).
Photographs: see [docs/PHOTO_CREDITS.md](docs/PHOTO_CREDITS.md).
