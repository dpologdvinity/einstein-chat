"""Gemini calls for the eval (generator and judge), separate from the agent's client: the judge is its own model
(EVAL_MODEL) and needs a longer timeout than the agent's 30 s (one call writes a whole batch of cases)."""

import json
import os
import threading
import time

from google import genai
from google.genai import errors, types

from src.llm import load_dotenv

# Free-tier quotas are per key, per model, and per day, so the eval can rotate through several keys: set
# EVAL_KEY_NAMES to a comma-separated list of environment variable names (tried in order, moving on when one
# runs out of daily quota). The default is the agent's own GEMINI_API_KEY. Keys are never stored in the repo.
EVAL_MODEL = os.environ.get("EVAL_MODEL", "gemini-3.1-flash-lite")
EVAL_KEYS = [n.strip() for n in os.environ.get("EVAL_KEY_NAMES", "GEMINI_API_KEY").split(",") if n.strip()]
_clients: dict[str, genai.Client] = {}
_exhausted: set[str] = set()  # keys whose daily quota for EVAL_MODEL is used up
_lock = threading.Lock()  # judges run in parallel threads


def _client(key_name: str) -> genai.Client:
    with _lock:
        if key_name not in _clients:
            retry = types.HttpRetryOptions(attempts=4, initial_delay=2, exp_base=2, max_delay=30,
                                           http_status_codes=[408, 500, 502, 503, 504])
            _clients[key_name] = genai.Client(api_key=os.environ[key_name],
                                              http_options=types.HttpOptions(timeout=180_000, retry_options=retry))
        return _clients[key_name]


def query_eval_model(prompt: str, temperature: float = 0.0, model: str = EVAL_MODEL) -> object:
    """Send a prompt to the eval model and return its parsed JSON reply."""
    load_dotenv()
    config = types.GenerateContentConfig(temperature=temperature, response_mime_type="application/json")
    for attempt in range(8):
        keys = [k for k in EVAL_KEYS if os.environ.get(k) and k not in _exhausted]
        if not keys:
            raise RuntimeError(f"every eval key's daily quota for {model} is used up")
        try:
            reply = _client(keys[0]).models.generate_content(model=model, contents=prompt, config=config)
            return json.loads(reply.text)
        except errors.ClientError as error:
            if error.code != 429:
                raise
            if "PerDay" in str(error):  # won't clear today: move on to the next key
                _exhausted.add(keys[0])
            else:  # a per-minute limit clears soon
                time.sleep(15 * (attempt + 1))
    raise RuntimeError("eval model still rate-limited after 8 attempts")
