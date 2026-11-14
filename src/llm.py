"""Gemini client helper: one shared client for the server's key, or a per-request client for a visitor's key.

Every failure of a call surfaces as one of two exceptions, so callers never need a blind ``except Exception``:
``KeyProblem`` (the key was rejected or is out of quota; the user must act, so it is never hidden behind an
in-character fallback) and ``LLMError`` (anything else: overload, timeout, empty reply).
"""

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import httpx
import httpx2  # google-genai 3.x sends requests with httpx2; older versions with httpx
from google import genai
from google.genai import errors, types

MODEL_NAME = "gemini-3.5-flash-lite"

# Use the following documentation to call the Gemini API:
#
#   sdk:     https://googleapis.github.io/python-genai/
#   api:     https://ai.google.dev/api/generate-content

_client = None
_client_lock = threading.Lock()  # the guardrail and content steps call this from two threads
# The public demo: each visitor sends their own key, so a request may carry its own client.
_request_client: ContextVar[genai.Client | None] = ContextVar("request_client", default=None)


class KeyProblem(Exception):
    """The Gemini key is missing or was rejected: the user must fix it, so this is not retried or hidden."""


class KeyQuota(KeyProblem):
    """The Gemini key is still rate-limited or out of its daily quota after the SDK's retries."""


class LLMError(Exception):
    """Any other failed call (overload, timeout, network, empty reply): the agent answers with its fallback."""


@contextmanager
def use_api_key(api_key: str | None) -> Iterator[None]:
    """Use this key for every LLM call made in this context (including threads started with its context)."""
    token = _request_client.set(_new_client(api_key) if api_key else None)
    try:
        yield
    finally:
        _request_client.reset(token)


def load_dotenv() -> None:
    """Read KEY=value lines from the project's .env into the environment (if not already set)."""
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip().removeprefix("export ").strip(), value.strip().strip('"\''))


def _get_client() -> genai.Client:
    """Create the Gemini client once and reuse it across calls."""
    global _client
    # Locked: otherwise two threads can each build a client, and the discarded one closes its connection
    # when garbage-collected, failing the other thread's request mid-flight.
    with _client_lock:
        if _client is None:
            _client = _new_client()
    return _client


def _new_client(api_key: str | None = None) -> genai.Client:
    load_dotenv()
    api_key = api_key or os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise KeyProblem("No Gemini API key: add yours in the app, or set GEMINI_API_KEY on the server")
    # Retry rate limits (429), temporary overloads (408, 5xx such as "503 high demand"), and timeouts, with
    # about 30 s of total backoff. The SDK's default timeout is none, so one stalled connection would leave
    # the user waiting forever; 30 s per request is far above a normal reply.
    retry = types.HttpRetryOptions(attempts=6, initial_delay=1, exp_base=2, max_delay=30,
                                   http_status_codes=[408, 429, 500, 502, 503, 504])
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=30_000, retry_options=retry))


def query_llm(prompt: str, temperature: float = 0.0) -> str:
    """Send a prompt to Gemini and return the raw string response."""
    try:
        response = (_request_client.get() or _get_client()).models.generate_content(
            model=MODEL_NAME, contents=prompt,
            config=types.GenerateContentConfig(temperature=temperature))
    except errors.ClientError as exc:
        if exc.code in (401, 403) or (exc.code == 400 and "API key" in str(exc)):
            raise KeyProblem("Your Gemini API key was rejected; check it and try again") from exc
        if exc.code == 429:  # still rate-limited after the SDK's retries
            raise KeyQuota("Your Gemini API key is over its rate limit or daily quota; wait and try again") from exc
        raise LLMError(f"Gemini call failed: {exc}") from exc
    except (errors.APIError, errors.UnknownApiResponseError, httpx.HTTPError, httpx2.HTTPError) as exc:
        # 5xx after retries, timeouts, dropped connections, an unparseable response
        raise LLMError(f"Gemini call failed: {exc}") from exc
    if response.text is None:
        raise LLMError("Gemini returned no reply text")
    return response.text
