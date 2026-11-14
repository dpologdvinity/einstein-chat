"""Conversation store: create, list, load, and save conversations.

Each conversation is one JSON file, ``<store_dir>/<conversation_id>.json``.
Turns are dicts ``{"role": "user" | "assistant", "content": str}``; assistant turns also carry ``sources``
(title, year, and topic of each retrieved chunk).
"""

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

TITLE_MAX_CHARS = 60


@dataclass
class Conversation:
    """One conversation between a user and the agent."""

    conversation_id: str
    turns: list[dict] = field(default_factory=list)
    ended: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    title: str = ""
    favorite: bool = False
    archived: bool = False  # hidden in the sidebar's Archive section, kept on disk
    year: int | None = None  # optional year the conversation takes place in (default: early 1955)
    role: str = ""  # optional: who the user is to Einstein ("student", "neighbor")
    folder: str = ""  # optional sidebar folder

    def display_title(self) -> str:
        """Title derived from the first user message, or a placeholder."""
        if self.title:
            return self.title
        for turn in self.turns:
            if turn.get("role") == "user" and turn.get("content", "").strip():
                text = " ".join(turn["content"].split())
                return text if len(text) <= TITLE_MAX_CHARS else text[: TITLE_MAX_CHARS - 1] + "…"
        return "New conversation"


def _path(conversation_id: str, store_dir: str) -> Path:
    # Guard against path traversal: IDs are uuid4 hex.
    if not conversation_id or not all(c in "0123456789abcdef" for c in conversation_id):
        raise FileNotFoundError(f"Invalid conversation id: {conversation_id!r}")
    return Path(store_dir) / f"{conversation_id}.json"


def create_conversation(store_dir: str = "data/conversations", year: int | None = None, role: str = "") -> Conversation:
    """Start a new, empty conversation and save it."""
    conversation = Conversation(conversation_id=uuid.uuid4().hex, year=year, role=role)
    save_conversation(conversation, store_dir)
    return conversation


def list_conversations(store_dir: str = "data/conversations") -> list[Conversation]:
    """Return every saved conversation, newest first."""
    directory = Path(store_dir)
    if not directory.exists():
        return []
    conversations = []
    for path in directory.glob("*.json"):
        try:
            conversations.append(load_conversation(path.stem, store_dir))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue  # skip corrupt or foreign files
    conversations.sort(key=lambda c: c.created_at, reverse=True)
    return conversations


def load_conversation(conversation_id: str, store_dir: str = "data/conversations") -> Conversation:
    """Load one saved conversation. Raises FileNotFoundError if missing."""
    with open(_path(conversation_id, store_dir), encoding="utf-8") as f:
        data = json.load(f)
    known = Conversation.__dataclass_fields__.keys()
    return Conversation(**{k: v for k, v in data.items() if k in known})


def save_conversation(conversation: Conversation, store_dir: str = "data/conversations") -> None:
    """Write a conversation to disk atomically (temp file + os.replace)."""
    os.makedirs(store_dir, exist_ok=True)
    if not conversation.title:
        title = conversation.display_title()
        if title != "New conversation":
            conversation.title = title
    target = _path(conversation.conversation_id, store_dir)
    fd, tmp = tempfile.mkstemp(dir=store_dir, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(conversation), f, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def delete_conversation(conversation_id: str, store_dir: str = "data/conversations") -> None:
    """Delete a saved conversation. Raises FileNotFoundError if missing."""
    _path(conversation_id, store_dir).unlink()


def load_notes(path: str = "data/user_memory.json") -> str:
    """What the user has told Einstein about themselves; shared by all conversations."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("notes", "")
    except (OSError, ValueError, AttributeError):
        return ""


def save_notes(notes: str, path: str = "data/user_memory.json") -> None:
    """Write atomically, so a reply being generated never reads a half-written file."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=Path(path).parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"notes": notes}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
