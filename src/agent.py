"""Agent: wire guardrails, content, style, and sign-off into one turn."""

import contextvars
import logging
import random
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from .content_module import content_step, format_history
from .conversations import Conversation
from .guardrails import decline, obviously_post_cutoff, out_of_scope
from .llm import KeyProblem, LLMError, query_llm
from .memory_store import MemoryStore
from .style_module import STYLE_SPEC, describe_setting, stylize

MAX_USER_TURNS = 25  # Einstein answers the 25th user message and signs off in the same reply
# The guardrail check and the content step are independent LLM calls, so they run concurrently; the
# content result is simply discarded when the guardrail declines.
_POOL = ThreadPoolExecutor(max_workers=16)  # two tasks per turn; a slow or rate-limited key holds them

# "Cheers" and "that's all" only at the end of a phrase: "Cheers to that!" and "That is all very interesting." go on.
FAREWELL = re.compile(r"\b(thanks?|thank you|thx|cheers(?!\s+(to|for)\b)|danke( schön| sehr)?|bye|goodbye|good-bye|bye-bye|farewell|"
                      r"good ?night|(?<!to )see you( later| soon)?|(?<!\w\s)so long|take care|auf wiedersehen|"
                      r"(that'?s|that is) all( for (now|today|tonight))?(?!\s*\w)|"
                      r"i'?m done|i am done|i (have|need|must) to go|i must go|gotta go|talk (to you )?later)\b")
# Words that can surround a farewell without making it a new request ("Thank you so much, professor!").
FILLER = re.compile(r"\b(ok(ay)?|so|much|very|a lot|professor|einstein|dr|mr|sir|my|dear|friend|for|everything|"
                    r"your|the|this|that|time|chat|talk|conversation|answers?|help|again|really|well|and|then|all|"
                    r"it|was|is|has|been|a|an|pleasure|great|wonderful|lovely|amazing|perfect|helpful|interesting|"
                    r"fun|nice|good|you|have|day|evening|i|me|enjoyed|learned|lot|oh|ah|alright|indeed|"
                    r"truly|best|regards|wishes|myself|yourself|of|to|with|albert|no|not|now|today|tonight)\b")
CONTINUATION = re.compile(r"\b(but|tell|explain|calculate|compute|derive|solve|show|give|describe|define|write|list|"
                          r"what|why|how|who|when|where|which|one more|another|question|"
                          r"more|about|could|would|can|yes|yeah|sure|please|continue|elaborate|proceed|go on|"
                          r"wrong|nonsense)\b")
# Unmistakable goodbyes; plain thanks isn't enough when Einstein has just asked something.
GOODBYE = re.compile(r"\b(bye|goodbye|good-bye|bye-bye|farewell|good ?night|(?<!to )see you|(?<!\w\s)so long|auf wiedersehen|"
                     r"i'?m done|i am done|i (have|need|must) to go|i must go|gotta go|talk (to you )?later)\b")

# The user's own goodbye opens the message as an interjection ("Goodbye, I enjoyed...", "Thanks, bye!") or closes
# it after punctuation ("Nice talking to you, bye!"); one in the middle, or used as a word, is not a farewell ("My
# friend said goodbye yesterday", "Goodbye is such a sad word", "Nice to see you!", "I have admired you for so long").
_AFTER_GOODBYE = r"(\s+(professor|einstein|sir|my friend|everyone|then|now|for now|later|soon|again|tomorrow))?"
OPENS_WITH_GOODBYE = re.compile(r"^((ok(ay)?|well|alright|right|so|oh|thanks?|thank you( so much| very much)?|many thanks|"
                                r"danke|dear professor|professor)[\s,.!]+)*" + GOODBYE.pattern + _AFTER_GOODBYE
                                + r"\s*($|[,.!;])")
CLOSES_WITH_GOODBYE = re.compile(r"(^|[,.!;:]\s*|\b(i'?ll|i will|i shall|and|you)\s+)(" + GOODBYE.pattern + ")" + _AFTER_GOODBYE + r"\W*$")
# A goodbye someone else said, or the word itself: "she said goodbye", "I hate saying goodbye".
NARRATED = re.compile(r"\b(said|says|saying|sad|the word)\s+(goodbye|bye|farewell)\b")
# "I don't want to say goodbye", "I won't leave yet": a negated farewell is not one.
NEGATED = re.compile(r"\b(don'?t|do not|doesn'?t|not|never|won'?t|can'?t|cannot)\b(\s+\w+){0,3}\s+"
                     r"(goodbye|bye|farewell|leave|go)\b")

# Thanks for something already said ("Thank you so much for explaining relativity!").
THANKS_FOR = re.compile(r"^(ok(ay)?,? )?(thanks?|thank you|many thanks|danke)( so much| very much| a lot)?"
                        r"(,? (professor|einstein|dr\.? einstein|albert))?,? for\b")

FALLBACK_REPLY = ("Forgive me, my thoughts have wandered off like a cat chasing a sunbeam. "
                  "Would you be so kind as to ask me that once more?")

CLOSING_FALLBACK = ("Forgive me, my thoughts have wandered off like a cat chasing a sunbeam, and after such a long "
                    "talk I think this old head needs a rest.")

SIGNOFFS = [
    "Now I must return to my equations, and perhaps to my violin. Goodbye, and thank you.",
    "Never lose a holy curiosity. Goodbye!",
    "Keep asking questions; that is the whole secret. With warm regards, A. Einstein.",
    "Now my pipe is cold and the equations are waiting. Farewell, and stay curious.",
]


def should_end(user_message: str, history: list[dict]) -> bool:
    """Determine if the conversation should end: the message is a farewell or thanks and asks for
    nothing more ("Thanks! Now tell me about your violin" and "no thanks, tell me more" continue)."""
    message = re.sub(r"\b(dr|mr|mrs|ms|prof)\.", r"\1", user_message.lower().strip())  # "Dr." starts no new sentence
    if ("?" in message or not FAREWELL.search(message) or CONTINUATION.search(message)
            or NEGATED.search(message) or NARRATED.search(message)):
        return False
    goodbye = bool(OPENS_WITH_GOODBYE.match(message) or CLOSES_WITH_GOODBYE.search(message))
    last_reply = next((t["content"] for t in reversed(history) if t["role"] == "assistant"), "")
    if last_reply.rstrip().endswith("?") and not goodbye:
        return False  # "Thanks!" in answer to his question accepts it rather than leaving
    # "Thanks for explaining relativity!" ends; "Thanks for that; derive the formula next" and "Thanks for that.
    # Calculate the time dilation." ask for more (a second sentence after the thanks is a new request).
    thanks_only = (THANKS_FOR.match(message) and len(message.split()) <= 8
                   and not re.search(r"[;:]|[.!?]\s*[a-z]|\b(next|now|also|then)\b", message))
    if goodbye or thanks_only:
        return True
    rest = FILLER.sub(" ", FAREWELL.sub(" ", message))
    return not re.findall(r"[a-zà-ÿ']+", rest)


def at_turn_limit(history: list[dict]) -> bool:
    return sum(t["role"] == "user" for t in history) + 1 >= MAX_USER_TURNS


def add_signoff(response: str) -> str:
    """Add a signoff to the response."""
    return f"{response.rstrip()}\n\n{random.choice(SIGNOFFS)}"


def farewell_reply(user_message: str, history: list[dict], ctx: dict | None = None) -> str:
    # A goodbye skips the guardrail, so a goodbye that mentions something after his time is not shown to the model.
    said = "(says goodbye)" if obviously_post_cutoff(user_message) else user_message
    prompt = f"""{STYLE_SPEC}
{describe_setting(ctx)}The user is ending the conversation. Write Einstein's brief, warm goodbye (25-60 words) that thanks them
and lightly refers back to what you talked about. Add no new facts. Plain text, no markdown. No final sign-off line,
and leave curiosity, asking questions, his pipe, his violin, and his equations out: the sign-off added after covers those.

Conversation:
{format_history(history, 4)}
User: {said}

Einstein's goodbye:"""
    try:
        return query_llm(prompt, temperature=0.7).strip()
    except LLMError:  # a KeyProblem is not caught: the visitor must fix their key
        return "It has been a real pleasure to think together with you."


def respond(memory: MemoryStore, conversation: Conversation, user_message: str, notes: str = "") -> str:
    """Run one turn of the agent, add it to the conversation, and mark the conversation ended if it is over.
    `notes` is what the user has told Einstein about themselves (shared across conversations)."""
    if conversation.ended:
        raise ValueError("This conversation has ended and is read-only.")
    history = list(conversation.turns)
    # A chosen year of 1955 means the default, early 1955: his knowledge ends with his death on 18 April 1955,
    # not at the end of that year.
    year = conversation.year if conversation.year and conversation.year < 1955 else None
    ctx = {"year": year, "role": conversation.role, "notes": notes}
    sources: list[dict] = []
    ending = should_end(user_message, history)
    if ending:
        reply = add_signoff(farewell_reply(user_message, history, ctx))
    elif obviously_post_cutoff(user_message):  # instant rule check: no content step needed
        reply = decline(user_message, ctx)
    else:
        cancelled = threading.Event()
        # Each thread runs in a copy of this context, so it uses the same (visitor's) API key.
        guard = _POOL.submit(contextvars.copy_context().run, out_of_scope, user_message, history, ctx)
        content = _POOL.submit(contextvars.copy_context().run, content_step, memory, user_message, history, cancelled, ctx)
        try:
            if guard.result():
                cancelled.set()  # the content step skips its planning call
                reply = decline(user_message, ctx)
            else:
                step = content.result()
                reply = stylize(step["content_plan"], ctx)
                sources = [{"title": c["metadata"]["title"], "year": c["metadata"].get("year"), "topic": c["topic"]}
                           for c in step["retrieved_chunks"]]
        except KeyProblem:  # the user's key: they must fix it, so say so instead of "ask me again"
            cancelled.set()
            raise
        except Exception:  # an LLM call failed (rate limit, empty response): stay in character
            logging.getLogger(__name__).exception("Agent turn failed; sending the fallback reply")
            cancelled.set()  # e.g. the guardrail failed: don't let the content step keep spending calls
            reply = FALLBACK_REPLY
    if not ending and at_turn_limit(history):  # a long conversation: answer this message, then sign off
        if reply == FALLBACK_REPLY:  # the conversation is ending, so don't ask the user to try again
            reply = CLOSING_FALLBACK
        reply, ending = add_signoff(reply), True
    conversation.turns.append({"role": "user", "content": user_message})
    conversation.turns.append({"role": "assistant", "content": reply, "sources": sources})
    if ending:
        conversation.ended = True
    return reply
