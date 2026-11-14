# Contributing

## Local setup

You need Python 3.11 to 3.14. Python 3.15 will not work: `onnxruntime` has no builds for it yet. You also need Node.js 20.19+ or 22.12+.

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.lock -r requirements-dev.txt   # the exact versions CI uses

cd frontend && npm ci && cd ..
```

A plain `python -m venv .venv` followed by `pip install -r requirements.txt -r requirements-dev.txt` also works.

For local mode, put your Gemini key in `.env` (`GEMINI_API_KEY=...`). The file is gitignored.

## Running

```bash
cd frontend && npm run build && cd ..
uvicorn server:app --port 8000          # http://localhost:8000
```

For development with hot reload, use two terminals:

```bash
uvicorn server:app --port 8000 --reload
cd frontend && npm run dev              # http://localhost:5173, proxies /api
```

Public demo mode (per-visitor storage, each browser sends its own key):

```bash
PUBLIC_DEMO=1 uvicorn server:app --port 8000
```

## Branching

- Create a short-lived feature branch off `main` and open a pull request to `main`.
- CI must pass before you merge.

## Commit style

Use [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:`. A scope is optional (`fix(guardrails): ...`). Keep commits small and atomic, with one logical change each.

## Checks

These are the commands CI runs. Run them before you push:

```bash
ruff check .
python -m unittest discover tests
# with coverage, as in CI:
coverage run --source=src,server -m unittest discover tests && coverage report

cd frontend && npx oxlint --deny-warnings && npm run build
```

The unit tests run offline. They need no API key, no network access, and no embedding model.

`tests/e2e/demo.cjs` is a Playwright check of the public demo in a real browser (key banner, missing and rejected
keys, visitor isolation, console errors). Start `PUBLIC_DEMO=1 uvicorn server:app --port 8011` with the frontend
built, then run `node tests/e2e/demo.cjs http://localhost:8011/`. It needs no Gemini key.

## Tests

- Write tests for new logic first.
- Every bug fix starts with a test that fails because of the bug. Then fix the cause, and the test should pass.
- Do not skip tests or silence lint findings to get CI to pass.

## Data rules

- Never commit `.env`, API keys, or any other credentials.
- Never add text from licensed library databases (ProQuest, De Gruyter, HeinOnline, and so on). Such documents
  enter the corpus only as summaries in our own words, made by `python -m src.summarize_library`.
- Every source needs an allowed `license` and a `license_basis`. For a new web source, add its URL to
  `WEB_LICENSES` in `src/collect_sources.py`; sources without one are left out of the public corpus.
- After you change the sources, run `python -m src.collect_sources`, then rebuild the index with
  `python -m src.memory_store`.
