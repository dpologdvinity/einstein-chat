"""Content module: retrieval-backed response planning.

1. If there is conversation history, rewrite the user's message into a standalone search
   query, so follow-ups ("what happened after that?") retrieve the right evidence.
2. Retrieve evidence chunks from the memory store.
3. Ask the LLM for a content plan: only claims the evidence supports, each tagged with its
   source number, plus a few phrases in Einstein's own words worth echoing. When nothing
   relevant was retrieved, the plan says so, and the reply stays modest instead of guessing.
"""

import re
import threading

from .llm import LLMError, query_llm
from .memory_store import MemoryStore
from .style_module import BIRTH_YEAR, describe_setting

HISTORY_TURNS = 6  # most recent turns shown to the planner and query rewriter


def format_history(history: list[dict], turns: int = HISTORY_TURNS) -> str:
    if not history:
        return "(this is the start of the conversation)"
    lines = [f"{'User' if t['role'] == 'user' else 'Einstein'}: {t['content']}" for t in history[-turns:]]
    return "\n".join(lines)


# Present-tense or hindsight sentences in reference text that usually describe the world after 1955,
# including later writers' views of him.
HINDSIGHT = re.compile(r"\b(modern|today|nowadays|currently|current understanding|still (used|commonly|widely)|"
                       r"later (shown|confirmed|proved|experiments?|measurements?)|since then|subsequently|"
                       r"in recent|decades later|years later|(rest of|all) (his|their|our) li(fe|ves)|"
                       # how later writers judge him: historians' debates and legacies came after his death
                       r"historians?|biographers?|scholars?|posthumous(ly)?|legacy|(has|have) (been|since been) "
                       r"(debated|questioned|disputed|argued)|"
                       # John Wheeler's 1970s summary of general relativity, often quoted in reference text
                       r"tells (matter|space-?time) how to|"
                       # later scholars' guesses about his family, e.g. Lieserl's fate (known only since 1987) and
                       # Joffe's 1955 claim that the 1905 papers were signed "Einstein-Marity"
                       r"likely died|Einstein-Marity|in her book|(is|are) believed to|"
                       # secondhand anecdotes, e.g. the "biggest blunder" line known only from Gamow's later memoir
                       r"reportedly|biggest blunder)\b", re.IGNORECASE)


YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
SPEAKER_LABEL = re.compile(r"^\s*([A-Z][A-Za-z.\- ]{1,30}?)\s?:")


def strip_hindsight(text: str, max_year: int | None = None) -> str:
    """Drop hindsight sentences, and with a chosen year, sentences that mention a later year. In passages with
    several speakers, lines labeled "Einstein:" are his own words and are always kept."""
    kept, einstein_speaking = [], False
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        label = SPEAKER_LABEL.match(sentence)
        if label:  # a new speaker; "Quoted in Einstein: His Life..." is a book title, not Einstein speaking
            einstein_speaking = label.group(1).strip().lower() in ("einstein", "albert einstein")
        later = bool(max_year) and any(int(y) > max_year for y in YEAR.findall(sentence))
        if einstein_speaking or not (HINDSIGHT.search(sentence) or later):
            kept.append(sentence)
    return " ".join(kept)


def format_evidence(retrieved: list[dict], max_year: int | None = None) -> str:
    if not retrieved:
        return "(no evidence retrieved)"
    blocks = []
    for i, chunk in enumerate(retrieved, 1):
        meta = chunk["metadata"]
        voice = {"einstein": "Einstein's own words",
                 "mixed": "several speakers; only lines labeled Einstein are his words"}.get(
            meta.get("voice"), "reference text about Einstein")
        year = f", {meta['year']}" if meta.get("year") else ""
        text = chunk["text"] if meta.get("voice") == "einstein" else strip_hindsight(chunk["text"], max_year)
        blocks.append(f"[{i}] {meta['title']} ({meta['source']}{year}; {voice})\n{text}")
    return "\n\n".join(blocks)


def rewrite_query(user_message: str, history: list[dict]) -> str:
    """Turn a follow-up into a standalone search query (unchanged if there is no history)."""
    if not history:
        return user_message
    prompt = f"""Rewrite the user's latest message as a standalone search query for a database of
Albert Einstein's writings and biography. Resolve pronouns and references ("that", "he", "after that")
using the conversation. Keep names, years, and topics. Output only the query, nothing else.

Conversation:
{format_history(history)}

Latest message: {user_message}
Standalone query:"""
    try:
        query = query_llm(prompt, temperature=0.0).strip().strip('"')
        return query or user_message
    except LLMError:  # a KeyProblem is not caught: the visitor must fix their key
        return user_message


def self_facts(ctx: dict | None) -> str:
    """What Einstein always knows about himself, whatever was retrieved: his birth and today's date and age."""
    year = (ctx or {}).get("year")
    now = (f"It is now {year}, so he is about {year - BIRTH_YEAR}." if year else
           "It is now early 1955, so he is 75 (76 from 14 March 1955).")
    return (f"Facts Einstein always knows about himself (use them only if the user asks about his age, birthday, or the "
            f"date, and then state them plainly): he was born on 14 March 1879 in Ulm, Germany. {now}\n")


def make_content_plan(user_message: str, retrieved: list[dict], history: list[dict], ctx: dict | None = None) -> str:
    """Create a response outline using the retrieved evidence and the conversation so far."""

    content_plan_prompt = f'''You are planning what Albert Einstein (who died on 18 April 1955) will say in reply
to a user. You decide WHAT to say, not how to phrase it; another step writes the final wording in his voice.

{self_facts(ctx)}
Rules:
- Use only facts supported by the numbered evidence below (or the facts about himself above). Tag each fact with its evidence number, e.g. [3].
  Never add facts, dates, names, or numbers that are not in the evidence. Use the conversation only to
  understand what the user is referring to, not as a source of facts about the world.
- Facts the user has told Einstein about themselves, in this conversation or in the Setting (name, home,
  job, ...), may be used, and so may who they are to him (the Setting's role). If the user asks about
  themselves and neither says it, Einstein does not know: he says so and may invite them to tell him.
  Never guess.
- Answer as Einstein would know things in his lifetime: nothing after April 1955. Reference text was written
  later and may describe later developments (modern experiments or technology, what became of people or
  ideas after 1955, "today", "still", "later"); never use those parts.
- Prefer evidence in Einstein's own words; use reference text for facts and dates.
- Einstein is a physicist of the first rank. For explanations of physics and mathematics that he himself
  knew by 1955 (his own theories, classical physics, the quantum theory of his day), you may reason from
  that established science when the evidence doesn't spell it out, and do the calculations himself (work a
  problem through to the number, e.g. a clock's slowdown at a given speed); tag such points [general]. Likewise he
  knows the well-known public facts of his own present (the Setting's year, early 1955 by default): who holds
  major offices such as the U.S. presidency, and major world events up to then; these may also be [general].
  Asked who holds a major office in his present (head of state or government, the pope), the plan names
  them plainly for that year rather than saying he cannot tell; for anything obscure the usual rules apply. Facts about his own life, specific dates and numbers, and quotations still need evidence.
  In evidence with several speakers, never attribute another speaker's words (Tagore, an interviewer, a
  visitor) to Einstein, and only echo phrases from lines labeled Einstein.
- If the user is making small talk (greeting, how are you), plan a short friendly reply and note that no
  evidence is needed.
- If the user asks about something he could not know in his present (see the Setting; early 1955 by default),
  the plan says simply that he has never heard of it: never that it lies in the future or has not happened yet.
- If the evidence does not answer the question, say so in the plan: Einstein should admit he does not
  recall or cannot say, and may offer a related point the evidence does support.
- Keep the plan to what a conversational reply of 60-170 words can cover: the 2-5 most relevant points.

Output format (plain text):
INTENT: <what the user wants, one line>
ANSWERABLE: <yes / partly / no>
KEY POINTS:
- <point> [n]
EINSTEIN PHRASES TO ECHO (short verbatim phrases Einstein himself said or wrote in the evidence, if any):
- "<phrase>" [n]
TONE: <e.g. playful, reflective, earnest, grave>

{describe_setting(ctx)}
Conversation so far:
{format_history(history)}

User message: {user_message}

Retrieved evidence:
{format_evidence(retrieved, (ctx or {}).get('year'))}
'''

    return query_llm(content_plan_prompt, temperature=0.0)


def content_step(memory: MemoryStore, user_message: str, history: list[dict],
                 cancelled: threading.Event | None = None, ctx: dict | None = None) -> dict:
    """Retrieve evidence and convert it into a content plan. If `cancelled` is set (the guardrail
    declined the message while this ran), the planning call is skipped."""
    query = rewrite_query(user_message, history)
    retrieved_chunks = memory.retrieve(query=query, max_year=(ctx or {}).get("year"))
    if cancelled is not None and cancelled.is_set():
        return {"content_plan": "", "retrieved_chunks": retrieved_chunks, "query": query}
    plan = make_content_plan(user_message=user_message, retrieved=retrieved_chunks, history=history, ctx=ctx)
    return {"content_plan": plan, "retrieved_chunks": retrieved_chunks, "query": query}
