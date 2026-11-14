"""FastAPI backend for the Einstein celebrity agent.

Run:  uvicorn server:app --port 8000
"""

import logging
import os
import re
import shutil
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import agent
from src.conversations import (
    Conversation,
    create_conversation,
    delete_conversation,
    list_conversations,
    load_conversation,
    load_notes,
    save_conversation,
    save_notes,
)
from src.llm import KeyProblem, KeyQuota, load_dotenv, use_api_key
from src.memory_store import embed, load_memory_store

ROOT = Path(__file__).resolve().parent
INDEX_DIR = "data/index"
STORE_DIR = "data/conversations"
NOTES_PATH = "data/user_memory.json"  # what the user has told Einstein about themselves
FRONTEND_DIST = ROOT / "frontend" / "dist"
VISITORS_DIR = "data/visitors"
# Public demo: every visitor brings their own Gemini key (sent with each message, never stored), and each browser
# gets its own conversations and notes. Off by default: running it yourself works as before.
PUBLIC_DEMO = os.getenv("PUBLIC_DEMO") == "1"
MAX_CONVERSATIONS = 300  # per visitor in the demo, so one browser can't fill the disk
MAX_VISITORS = 2000  # visitor folders in the demo; new browsers are turned away beyond this
VISITOR_IDLE_DAYS = 30  # a visitor folder untouched this long is removed at startup


class RateLimiter:
    """At most `limit` events per key in any `window` seconds (in memory, per server process)."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and now - events[0] > self.window:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            return True


VISITOR_ID = re.compile(r"[0-9a-f]{32}")
# Visitor ids cost nothing to make, so the demo also limits how fast each one can create, branch, and send.
visitor_limit = RateLimiter(limit=20, window=60)


load_dotenv()
os.chdir(ROOT)  # data/ paths are relative to the project root

state: dict = {}


def remove_idle_visitors(days: float) -> int:
    """Delete demo visitor folders in which nothing has changed for `days` days; returns how many were removed."""
    root = Path(VISITORS_DIR)
    if not root.is_dir():
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for folder in root.iterdir():
        if folder.is_dir() and VISITOR_ID.fullmatch(folder.name):
            newest = max((p.stat().st_mtime for p in folder.rglob("*")), default=folder.stat().st_mtime)
            if max(newest, folder.stat().st_mtime) < cutoff:
                shutil.rmtree(folder)
                removed += 1
    return removed


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not PUBLIC_DEMO and not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("GEMINI_API_KEY is not set: export it or put GEMINI_API_KEY=... in .env")
    if PUBLIC_DEMO:
        removed = remove_idle_visitors(VISITOR_IDLE_DAYS)
        logging.getLogger(__name__).info("Removed %d idle visitor folders", removed)
    state["memory"] = load_memory_store(INDEX_DIR)
    embed(["warm-up"])  # load (and on first run, download) the embedding model before serving
    yield
    state.clear()


app = FastAPI(title="Albert Einstein LLM Agent", lifespan=lifespan)


class MessageIn(BaseModel):
    message: str = Field(max_length=4000)
    # Editing: the index of the user's message this one replaces (it and everything after it are dropped,
    # but only once the new reply has succeeded, so a failed edit loses nothing).
    replace_from: int | None = Field(default=None, ge=0)


class NewConversation(BaseModel):
    # 1895: he is 16. Up to 1954: no year means early 1955, his last months (he died on 18 April 1955).
    year: int | None = Field(default=None, ge=1895, le=1954)
    role: str = Field(default="", max_length=80)


class Notes(BaseModel):
    notes: str = Field(max_length=2000)


class ConversationUpdate(BaseModel):
    favorite: bool | None = None
    archived: bool | None = None
    title: str | None = Field(default=None, max_length=80)
    folder: str | None = Field(default=None, max_length=40)  # "" moves it out of any folder


class TurnRef(BaseModel):
    turn: int = Field(ge=0)  # index of one of the user's messages in the conversation


def to_summary(c: Conversation) -> dict:
    return {
        "conversation_id": c.conversation_id,
        "title": c.display_title(),
        "created_at": c.created_at,
        "ended": c.ended,
        "favorite": c.favorite,
        "archived": c.archived,
        "year": c.year,
        "role": c.role,
        "folder": c.folder,
        "turn_count": len(c.turns),
    }


def to_full(c: Conversation) -> dict:
    return {
        "conversation_id": c.conversation_id,
        "title": c.display_title(),
        "created_at": c.created_at,
        "ended": c.ended,
        "favorite": c.favorite,
        "archived": c.archived,
        "year": c.year,
        "role": c.role,
        "folder": c.folder,
        "turns": c.turns,
    }


@dataclass
class Visitor:
    store: str  # conversation folder
    notes: str  # notes file




def visitor(x_visitor_id: Annotated[str | None, Header()] = None) -> Visitor:
    """Whose conversations a request touches: one shared store locally, one per browser in the public demo."""
    if not PUBLIC_DEMO:
        return Visitor(STORE_DIR, NOTES_PATH)
    if not x_visitor_id or not VISITOR_ID.fullmatch(x_visitor_id):  # also keeps the id from naming another path
        raise HTTPException(status_code=400, detail="Missing or malformed X-Visitor-Id header")
    return Visitor(f"{VISITORS_DIR}/{x_visitor_id}/conversations", f"{VISITORS_DIR}/{x_visitor_id}/notes.json")


VisitorDep = Annotated[Visitor, Depends(visitor)]


def slow_down_if_too_fast(v: Visitor) -> None:
    if PUBLIC_DEMO and not visitor_limit.allow(v.store):
        raise HTTPException(status_code=429, detail="Too many requests; wait a minute and try again")


def room_for_another_or_error(v: Visitor) -> None:
    """In the demo: the visitor's rate limit, their conversation cap, and (for a new browser) the visitor cap."""
    if not PUBLIC_DEMO:
        return
    slow_down_if_too_fast(v)
    store = Path(v.store)
    if store.is_dir() and len(list(store.glob("*.json"))) >= MAX_CONVERSATIONS:
        raise HTTPException(status_code=429, detail="Too many conversations; delete some first")
    root = Path(VISITORS_DIR)
    if not store.parent.is_dir() and root.is_dir() and sum(1 for _ in root.iterdir()) >= MAX_VISITORS:
        raise HTTPException(status_code=503, detail="The demo is full right now; please try again later")


def get_or_404(conversation_id: str, store: str) -> Conversation:
    try:
        return load_conversation(conversation_id, store)
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):  # missing or corrupt file
        raise HTTPException(status_code=404, detail="Conversation not found")


# One lock per conversation, so two tabs sending to the same conversation at once take turns
# instead of each saving its own copy and losing the other's turn.
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def conversation_lock(conversation_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(conversation_id, threading.Lock())


@app.get("/api/conversations")
def api_list_conversations(v: VisitorDep) -> list[dict]:
    # A chat rewound to empty keeps its title and stays listed; a fresh one has neither and stays hidden.
    return [to_summary(c) for c in list_conversations(v.store) if c.turns or c.title]


@app.post("/api/conversations")
def api_create_conversation(v: VisitorDep, body: NewConversation | None = None) -> dict:
    body = body or NewConversation()
    room_for_another_or_error(v)
    return to_full(create_conversation(v.store, year=body.year, role=body.role.strip()))


@app.get("/api/config")
def api_config() -> dict:
    """Tells the frontend whether visitors must bring their own Gemini key."""
    return {"needs_key": PUBLIC_DEMO or not os.getenv("GEMINI_API_KEY")}


@app.get("/api/memory")
def api_get_notes(v: VisitorDep) -> dict:
    return {"notes": load_notes(v.notes)}


@app.put("/api/memory")
def api_save_notes(body: Notes, v: VisitorDep) -> dict:
    save_notes(body.notes.strip(), v.notes)
    return {"notes": body.notes.strip()}


@app.get("/api/conversations/{conversation_id}")
def api_get_conversation(conversation_id: str, v: VisitorDep) -> dict:
    return to_full(get_or_404(conversation_id, v.store))


@app.patch("/api/conversations/{conversation_id}")
def api_update_conversation(conversation_id: str, body: ConversationUpdate, v: VisitorDep) -> dict:
    """Favorite, archive, rename, or file a conversation in a folder (allowed after it has ended)."""
    title = " ".join(body.title.split()) if body.title is not None else None
    if title == "":
        raise HTTPException(status_code=422, detail="Title must not be empty")
    get_or_404(conversation_id, v.store)
    with conversation_lock(conversation_id):
        conversation = get_or_404(conversation_id, v.store)
        if body.favorite is not None:
            conversation.favorite = body.favorite
        if body.archived is not None:
            conversation.archived = body.archived
        if title is not None:
            conversation.title = title
        if body.folder is not None:
            conversation.folder = " ".join(body.folder.split())
        save_conversation(conversation, v.store)
    return to_summary(conversation)


def user_turn_or_422(conversation: Conversation, turn: int) -> None:
    if turn >= len(conversation.turns) or conversation.turns[turn]["role"] != "user":
        raise HTTPException(status_code=422, detail="turn must be the index of one of your messages")


@app.post("/api/conversations/{conversation_id}/rewind")
def api_rewind(conversation_id: str, body: TurnRef, v: VisitorDep) -> dict:
    """Remove one of the user's messages and everything after it (also used to edit a message: rewind, then
    send the new text). Ended conversations are read-only, so they can only be branched, not rewound."""
    get_or_404(conversation_id, v.store)
    with conversation_lock(conversation_id):
        conversation = get_or_404(conversation_id, v.store)
        if conversation.ended:
            raise HTTPException(status_code=409, detail="This conversation has ended and is read-only; branch it instead")
        user_turn_or_422(conversation, body.turn)
        conversation.turns = conversation.turns[:body.turn]
        save_conversation(conversation, v.store)
    return to_full(conversation)


@app.post("/api/conversations/{conversation_id}/branch")
def api_branch(conversation_id: str, body: TurnRef, v: VisitorDep) -> dict:
    """Start a new conversation with everything before one of the user's messages, so another question can be
    tried there; the original is untouched."""
    original = get_or_404(conversation_id, v.store)
    user_turn_or_422(original, body.turn)
    room_for_another_or_error(v)
    branch = create_conversation(v.store, year=original.year, role=original.role)
    branch.turns = [dict(t) for t in original.turns[:body.turn]]
    branch.folder = original.folder
    branch.title = f"{original.display_title()[:60]} (branch)"
    save_conversation(branch, v.store)
    return to_full(branch)


@app.delete("/api/conversations/{conversation_id}")
def api_delete_conversation(conversation_id: str, v: VisitorDep) -> dict:
    get_or_404(conversation_id, v.store)
    with conversation_lock(conversation_id):  # waits for an in-flight reply, which then can't be re-saved
        get_or_404(conversation_id, v.store)
        delete_conversation(conversation_id, v.store)
    return {"deleted": conversation_id}


@app.post("/api/conversations/{conversation_id}/messages")
def api_send_message(conversation_id: str, body: MessageIn, v: VisitorDep,
                     x_gemini_key: Annotated[str | None, Header(max_length=200)] = None) -> dict:
    # Sync endpoint: FastAPI runs it in a threadpool, so the blocking LLM call is fine.
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message must not be empty")
    slow_down_if_too_fast(v)
    get_or_404(conversation_id, v.store)  # 404 before waiting on the lock
    with conversation_lock(conversation_id):
        conversation = get_or_404(conversation_id, v.store)  # reload: another request may have just saved
        if conversation.ended:
            raise HTTPException(status_code=409, detail="This conversation has ended and is read-only")
        if body.replace_from is not None:
            user_turn_or_422(conversation, body.replace_from)
            conversation.turns = conversation.turns[:body.replace_from]  # in memory only until the reply succeeds
        if PUBLIC_DEMO and not x_gemini_key:
            raise HTTPException(status_code=401, detail="No Gemini API key was sent with this message")
        try:
            with use_api_key(x_gemini_key):  # the visitor's key for this request only; never stored or logged
                reply = agent.respond(state["memory"], conversation, message, load_notes(v.notes))
        except KeyQuota as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except KeyProblem as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except Exception as exc:  # a bug: log the traceback, but don't show its text to the visitor
            logging.getLogger(__name__).exception("Agent turn failed")
            raise HTTPException(status_code=500, detail="Einstein could not answer; try again") from exc
        if body.replace_from is not None and reply == agent.FALLBACK_REPLY:  # a failed edit keeps the original
            raise HTTPException(status_code=503, detail="Einstein could not answer; your edit was not applied. Try again.")
        save_conversation(conversation, v.store)
    return to_full(conversation)


if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
