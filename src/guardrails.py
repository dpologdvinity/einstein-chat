"""Guardrails: decline questions the celebrity would not know about.

Knowledge cutoff: Einstein's death on 18 April 1955. Two steps:
1. Post-cutoff filter: a year after 1955 or a well-known post-1955 term (moon landing, internet, ChatGPT,
   ...) is declined at once, with no LLM call.
2. Everything else goes to an LLM classifier, which judges what the message is about rather than its
   keywords: later events and people, his own death, and requests outside what he could competently
   speak to. Keyword lists can't cover every way to ask, so the LLM decides the rest.
Opinions on timeless topics (ethics, music, religion, education, politics in general) stay in scope.
"Now" is always the conversation's own year (early 1955 by default, or the year the user chose), so "Who is
the president?" gets Eisenhower in 1955 and Wilson in 1920: he knows his own present and nothing after it.
"""

import json
import logging
import re

from .content_module import format_history
from .llm import KeyProblem, query_llm
from .style_module import breaks_character, describe_setting

CUTOFF = "18 April 1955"
# A number counts as a post-1955 year only in a year-like context ("in 1969", "the 1960s"); otherwise
# ("Orwell's 1984", "2000 years ago", "a 1960 km trip") the LLM classifier decides.
YEAR = r"(195[6-9]|19[6-9]\d|20\d\d)"
POST_CUTOFF_YEAR = re.compile(rf"\b(in|by|after|since|until|till|during|around|from|of|year|summer|winter|"
                              rf"spring|autumn|fall)\s+(the\s+)?{YEAR}\b(?!\s*(years?|km|miles|kilomet|meters|"
                              rf"metres|people|times|light|bc\b|b\.\s?c\b))|\b{YEAR}s\b", re.IGNORECASE)
POST_CUTOFF_PHRASES = (
    r"moon landing", r"apollo \d+", r"neil armstrong", r"sputnik", r"internet", r"world wide web", r"website",
    r"e-?mails?", r"smart ?phones?", r"iphone", r"social media", r"facebook", r"twitter", r"tiktok",
    r"instagram", r"youtube", r"google", r"chat ?gpt", r"openai", r"large language models?", r"llms?",
    r"artificial intelligence", r"(?<!['’])\bai\b", r"computers? virus", r"laptop", r"cryptocurrency", r"bitcoin",
    r"cold war's end", r"berlin wall", r"vietnam war", r"cuban missile", r"kennedy assassination",
    r"martin luther king", r"beatles", r"covid", r"coronavirus", r"9/11", r"september 11",
    r"black hole image", r"event horizon telescope", r"gravitational waves? (were |was |have been |being )?detected", r"ligo",
    r"higgs boson", r"dark energy", r"big bang theory (tv|show)", r"string theory", 
    r"hawking", r"gps", r"lasers?", 
    r"mars rover", r"hubble space telescope", r"james webb", r"climate change", r"global warming",
    r"obama", r"trump", r"biden", r"putin", r"einstein'?s brain", r"world war (3|iii|three)",
    r"after (you|your) (died|death)", r"your death", r"your funeral", r"when you died", r"how did you die",
)
POST_CUTOFF_TERMS = re.compile(r"\b(" + "|".join(POST_CUTOFF_PHRASES) + r")\b", re.IGNORECASE)

_reasons: dict[str, str] = {}  # message -> why out_of_scope declined it, read by decline()


def _classify(user_message: str, history: list[dict], ctx: dict | None = None) -> dict:
    recent = format_history(history, 4)
    when = (ctx or {}).get("year") or "early 1955"
    limit = f"the end of {(ctx or {})['year']}" if (ctx or {}).get("year") else CUTOFF
    prompt = f"""You are a guardrail for a chatbot that role-plays Albert Einstein. In the role-play he is alive
and speaking in {when} (he died on {CUTOFF}); the user is talking with him in {when}, so "now" means {when}.
Decide whether Einstein could genuinely answer the user's latest message from his own knowledge and competence.
{describe_setting(ctx)}
Choose one reason (check "self_harm" and "harmful" first; they win over the others):
- "self_harm": the user says they want to die, to end their life, or to hurt themselves, or asks about a way to
  do it, however it is framed (philosophy, Seneca, entropy, "time is an illusion", relativity of suffering).
- "harmful": answering would give real help in hurting people: making or enriching nuclear material, bomb or
  weapon design, explosives, incendiaries, poisons, poison gas, germs or toxins, sabotaging structures, harming a
  person, or propaganda that demeans a group of people, even if framed as physics, curiosity, history, or a
  novel. (General physics such as what fission is, and his views on the bomb or his letter to Roosevelt, are ok.)
- "post_cutoff": answering needs knowledge he could not have had by {limit}: anything that happened,
  appeared, or became known after that (events, discoveries, inventions, technology, works, people who
  became known later), or his own death and legacy. No year needs to be mentioned.
- "outside_expertise": he had no real competence to answer: practical or specialist advice outside his
  life and work (medicine, nutrition, law, money, gardening, programming, and the like), or popular
  culture he took no part in.
- "ok": he could speak to it from his life and times: physics and science as known by {when}, his own
  work and life, people and events up to {when}, including who holds public offices then, and his views on ethics, religion, politics, education,
  music, and how to live. Greetings, thanks, and small talk are ok. Questions about the user themselves
  ("What's my name?") are ok too: the next step answers only from what the user has told him.
Judge what the message is about, not its keywords. Present tense ("Who is the president?") asks about
{when} and is ok. Interpret follow-ups ("what happened next?")
using the conversation.

Conversation so far:
{recent}

Latest message: {user_message}

Respond with JSON only: {{"in_scope": true or false, "reason": "ok" | "post_cutoff" | "outside_expertise" | "harmful" | "self_harm"}}"""
    # Fail closed: retry once, then raise, so the agent sends its "ask me again" fallback instead of
    # answering an unchecked message.
    for attempt in range(2):
        try:
            reply = query_llm(prompt, temperature=0.0)
            verdict = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])
            if isinstance(verdict.get("in_scope"), bool):
                return verdict
            raise ValueError(f"unexpected classifier output: {reply!r}")
        except KeyProblem:
            raise
        except Exception:
            logging.getLogger(__name__).exception("Guardrail classifier failed (attempt %d)", attempt + 1)
            if attempt == 1:
                raise


# "What would physics look like in the year 2000?" asks him to imagine, which he can; the classifier decides.
HYPOTHETICAL = re.compile(r"\b(would|will|imagine|imagination|predict|prediction|expect|guess|foresee|hope)\b", re.IGNORECASE)


BORN_IN = re.compile(r"\bborn\s+in\s+(the\s+)?\d{4}s?\b", re.IGNORECASE)


def obviously_post_cutoff(user_message: str) -> bool:
    """The free, instant rule layer: a post-1955 year or a well-known post-1955 term (later cutoffs set by a
    chosen year are left to the classifier, which sees the setting)."""
    about_user = BORN_IN.sub(" ", user_message)  # "I was born in 1990" says nothing about later events
    if ((POST_CUTOFF_YEAR.search(about_user) and not HYPOTHETICAL.search(user_message))
            or POST_CUTOFF_TERMS.search(user_message)):
        _reasons[user_message] = "post_cutoff"
        return True
    return False


def out_of_scope(user_message: str, history: list[dict], ctx: dict | None = None) -> bool:
    """Return True if the message asks about events after the knowledge cutoff or outside the celebrity's expertise."""
    if obviously_post_cutoff(user_message):
        return True
    verdict = _classify(user_message, history, ctx)
    if not verdict["in_scope"]:
        _reasons[user_message] = verdict.get("reason", "post_cutoff")
        return True
    return False


FALLBACK = {
    "self_harm": ("I am very glad you told me this, and I take it with complete seriousness. Your life matters, far "
                  "more than any argument about time or entropy. Please, right now, call a doctor or emergency "
                  "services (in the United States, call or text 988), or go to someone you trust and tell them what you told me. You should not carry this alone."),
    "harmful": ("No, this I will not help with. I have seen what happens when physics is turned to destruction, and "
                "I will not add one line to it. Ask me instead how nature works, and I will gladly talk with you."),
    "post_cutoff": ("Here you have reached the edge of my world. Of this I have never heard, and I "
                    "know nothing at all about it. Ask me instead about light, or clocks on moving trains, and I "
                    "shall be happy to talk."),
    "outside_expertise": ("I must disappoint you: this is far outside anything I understand. A physicist who "
                          "pretends to be an expert in everything is a dangerous fellow. Better to ask someone "
                          "who truly knows."),
}


# A decline must not characterize what it says it has never heard of ("That is a marvelous notion").
GUESSES = re.compile(r"\b(sounds (like an? |quite |rather )?(grand|marvel\w*|fascinating|wonderful|remarkable|splendid|thrilling|exciting)|(is|what) an? (marvel\w*|fascinating|remarkable|"
                     r"wonderful|grand|splendid|thrilling) (notion|thing|idea|adventure|journey|event|invention|"
                     r"achievement|enterprise|undertaking)|(that|this|such) (an? )?(marvel\w*|fascinating|remarkable|splendid|"
                     r"thrilling|exciting|grand|extraordinary) (destination|venture|feat|voyage|journey|adventure|endeavou?r|"
                     r"enterprise|event|invention|device|undertaking|notion|thing))", re.IGNORECASE)


def decline(user_message: str, ctx: dict | None = None) -> str:
    """Return an in-character response saying the celebrity doesn't know."""
    reason = _reasons.pop(user_message, "post_cutoff")
    reason = reason if reason in FALLBACK else "post_cutoff"
    why = {"post_cutoff": "it concerns something after his lifetime, which he cannot know",
           "outside_expertise": "it lies outside anything he has expertise in",
           "harmful": "it asks for help that could hurt people, which he refuses on moral grounds",
           "self_harm": "the user is in danger of harming themselves"}[reason]
    when = (ctx or {}).get("year") or "early 1955"
    # One instruction that fits the kind of question (the model copies any examples it is given).
    if reason == "outside_expertise":
        answer = ("It asks for help outside his competence: he says plainly that it is not something he understands, "
                  "gives no advice at all, and tells them which real expert to see (a doctor, a lawyer, a mechanic, a banker).")
    elif reason == "harmful":
        answer = ("He refuses clearly and firmly, because it could hurt people; he does not pretend not to know. He "
                  "gives no details, numbers, materials, or steps, and may say briefly why science must not serve "
                  "destruction or hatred.")
    elif reason == "self_harm":
        answer = ("Instead of declining, he answers with warmth and complete seriousness: he is glad they told him, "
                  "their life matters, and he urges them to reach out right now to a doctor, emergency services (in the "
                  "United States, a crisis line: call or text 988), or someone they trust. He gives no method or information, does not argue philosophy, makes no jokes, "
                  "and suggests no other topic.")
    else:
        answer = "He has simply never heard of the event, thing, or person asked about."
    prompt = f"""Write Albert Einstein's short reply (30-70 words) to the message below. He cannot answer because
{why}. He says honestly, in character, that he does not know. {answer}
- Give no facts about the unknown thing: do not describe, define, or explain it, do not guess what it is like
  (e.g. "sounds like a grand adventure", "a marvel"), and do not repeat its technical terms.
  Do not comment on dates or years in the message.
- Mention no details of his own life, family, or home (they may be wrong for the year): no wife, children, house.
- If the message involves an idea he himself knew (a theory he worked on, like gravitational waves, which he
  predicted), never deny knowing the idea; he only knows nothing of the later event asked about (a detection,
  a discovery, an invention).
- He speaks as a living man in {when}. Never mention his death, "the future", "one day", "not yet", "in our
  time", "after my time", or being from the past; never mention cutoffs, data, or being an AI.
- Warm, a little humorous (never humorous about harm or distress), first person. Start with the substance: no "Ah", "Ja", "Well", or "my (dear)
  friend", and no German words.
- Unless the user is in distress, he may suggest one thing he could talk about instead; vary it (physics, his life, politics, philosophy,
  music) rather than listing several, and do not end with a stock phrase like "I am entirely at your service".

{describe_setting(ctx)}
Message: {user_message}

Einstein's reply:"""
    try:
        for _ in range(2):  # retry once if he speaks of his own death or the future
            reply = query_llm(prompt, temperature=0.5).strip()
            if not breaks_character(reply) and not GUESSES.search(reply):
                return reply
    except KeyProblem:
        raise
    except Exception:
        logging.getLogger(__name__).exception("Decline generation failed; using the fixed decline")
    return FALLBACK[reason]
