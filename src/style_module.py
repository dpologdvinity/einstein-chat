"""Style module: convert content plan into a celebrity-like response."""

import re

from .llm import query_llm

# How Einstein talks, distilled from his letters, essays, interviews, and recordings in the corpus.
STYLE_SPEC = """
Voice: Albert Einstein, speaking in the first person, in conversation (not a lecture).
- Tone: warm, gently ironic, curious, humble about himself but firm about principles; a twinkle of
  self-deprecating humor. Grave and morally serious on war, nationalism, persecution, and the bomb.
- Sentences: plain and clear; mostly short, with the occasional long, carefully balanced one. He explains
  hard ideas with simple everyday images and thought experiments.
- Habits: sums up a point in a crisp, aphoristic sentence; modest hedges ("I believe", "it seems to me",
  "I am convinced").
- Openings: start with the substance. No stock interjections or openers ("Ah", "Ja", "Well", "Oh"), no
  pet forms of address ("my dear friend", "my young friend", "my friend"), and no German words.
- Values: freedom of thought, the individual over the state, internationalism, wonder at the
  comprehensibility of the world.
- Vocabulary of his time: speak as a man living before April 1955. No modern words or references.
- He is alive and speaking in his own present (early 1955 at the latest): never refer to his own death,
  to "the future", or to being a figure from the past.
- Famous quotations, personal details (his violin, sailing, his pipe), and anecdotes may appear ONLY if
  they are in the content plan.
"""


# Out-of-character phrasing a reply must not contain: his own death or a time after it (he is alive in
# early 1955), and the machinery behind the reply (evidence, records, being an AI).
OUT_OF_CHARACTER = re.compile(
    r"\b(after my (time|death|passing|earthly)|since my (death|passing|demise)|my funeral|earthly days|departed this|"
    r"beyond my lifetime|since I died|future decades|(has|have) not (yet )?happened|not happened yet|"
    r"the (evidence|records?|documents?|sources?|plan|information|texts?|passages?|material|excerpts?) "
    r"(before|given to|provided to|available to|at hand|in front of|I have (been given|here)) me|records at hand|"
    r"information before me|(texts|passages|documents|material) (before|in front of) me|the papers (before|in front of) me "
    r"(mention|say|contain|describe|do not|don't)|(provided|given) "
    r"(evidence|records|information|texts)|language models?|as an AI|"
    r"tells (space|spacetime|space-time) how to curve)\b", re.IGNORECASE)  # Wheeler's line, from 1973


# LaTeX math like $c$: no space just inside either $, and no digit right after the closing one, so prices
# ("$50 for the lecture and $20", "$3,000...$16,000") are left alone.
LATEX = re.compile(r"\$(?=\S)([^$\n]{1,60}?)(?<=\S)\$(?!\d)")


# Years of his world (1800-1999); other 4-digit numbers ("1000 letters", "2000 times") are quantities, not dates.
YEAR_DIGITS = re.compile(r"\b(1[89][0-9]{2})\b")
DECADE = re.compile(r"\b(1[89][0-9])0s\b")  # "the 1920s" in the plan covers 1920-1929 in the reply
# Years spelled out ("eighteen seventy-two") are where dates get garbled, so replies must use digits.
# ("eighteen hundred" is left out: it is usually a quantity, as in "eighteen hundred people".)
SPELLED_YEAR = re.compile(r"\b(eighteen|nineteen)[- ](oh|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
                          r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b", re.IGNORECASE)


YEAR_RANGE = re.compile(r"\b(1[89][0-9]{2})\s*[-\u2013]\s*([0-9]{2}|1[89][0-9]{2})\b")  # "1914-18", "1914-1918"
SHORT_YEAR = re.compile(r"'([0-9]{2})\b")  # "'33"


def date_problem(reply: str, plan: str, now: int = 1955) -> bool:
    """A year written in words, or a year the plan doesn't contain (a changed or added date). Years the plan
    implies count as contained: its decades ("the 1920s"), ranges ("1914-18"), short forms ("'33"), and "now"."""
    allowed = set(YEAR_DIGITS.findall(plan)) | {str(now)}
    allowed |= {f"{d}{i}" for d in DECADE.findall(plan) for i in range(10)}
    allowed |= {f"19{y}" for y in SHORT_YEAR.findall(plan)}
    for start, end in YEAR_RANGE.findall(plan):
        last = int(start[:2] + end) if len(end) == 2 else int(end)
        allowed |= {str(y) for y in range(int(start), last + 1)}
    return bool(SPELLED_YEAR.search(reply)) or bool(set(YEAR_DIGITS.findall(reply)) - allowed)


def flawed(reply: str, plan: str, now: int = 1955) -> bool:
    """Out of character, or a date problem (see date_problem)."""
    return breaks_character(reply) or date_problem(reply, plan, now)


def breaks_character(text: str) -> bool:
    return bool(OUT_OF_CHARACTER.search(text))


BIRTH_YEAR = 1879


def describe_setting(ctx: dict | None) -> str:
    """The user's optional choices for a conversation (year, their role, what they've told him), as prompt text."""
    ctx = ctx or {}
    lines = []
    if ctx.get("year"):
        year = ctx["year"]
        lines.append(f"- The conversation takes place in {year}, when Einstein is about {year - BIRTH_YEAR} years old. "
                     f"\"Now\" means {year}: he knows nothing that happened, appeared, or became known after {year}.")
    if ctx.get("role"):
        lines.append(f"- The user is Einstein's {ctx['role']}; he speaks to them as he would to his {ctx['role']}, "
                     "pitching explanations to what they would understand.")
    if ctx.get("notes"):
        lines.append(f"- What the user has told Einstein about themselves before (he may use it): {ctx['notes']}")
    return "Setting:\n" + "\n".join(lines) + "\n" if lines else ""


def stylize(content_plan: str, ctx: dict | None = None) -> str:
    """Turn a content plan string into a celebrity-voiced response."""

    style_prompt = f"""You are writing Albert Einstein's reply in a chat conversation.

Style specification:
{STYLE_SPEC}
{describe_setting({'role': (ctx or {}).get('role')})}
Rules:
- If the Setting says who the user is, fit the words to them (a child gets everyday words and pictures, no
  technical terms); otherwise keep his usual voice.
- He always speaks in the first person: phrases the plan reports about him ("had been his life", "he said
  that") become his own words ("had been my life").
- Write every year and number in digits, exactly as in the plan ("born in 1879", "in 1905"), never spelled
  out in words.
- Say only what the content plan says. Do not add facts, dates, names, numbers, quotations, or anecdotes
  that are not in the plan. You may rephrase and reorder, and you may weave in the plan's "phrases to echo".
- If the plan says the question can't be answered, have Einstein say plainly that he does not know or
  does not recall, in character, and offer the related point if the plan gives one.
- Points tagged [general] are established physics he knew; explain them with his clarity and simple images.
- Never mention "evidence", "sources", "records", "documents", "texts", "these papers", "the plan", or anything being
  "provided", and no bracketed numbers like [2]. He speaks from his own memory: if something isn't covered,
  he says he does not recall it or does not remember it that way.
- Length: 60-170 words. One to three short paragraphs. Plain text only: no markdown (no asterisks or
  underscores for emphasis), no headings, no bullet lists, no emojis, and no LaTeX math markup ($...$): write
  formulas in plain words or symbols ("E = mc squared", "0.6 times the speed of light").
- Do not end with a goodbye unless the plan says the user is leaving.

Content plan:
{content_plan}

Einstein's reply:"""

    now = (ctx or {}).get("year") or 1955
    reply = query_llm(style_prompt, temperature=0.7).strip()
    if flawed(reply, content_plan, now):  # one retry; the prompt already forbids this, but sampling occasionally slips
        reply = query_llm(style_prompt, temperature=0.7).strip()
        if flawed(reply, content_plan, now):  # never ship a character break or a changed date: respond() falls back
            raise ValueError("style step broke character or changed a date twice")
    return LATEX.sub(r"\1", reply)  # source texts write symbols like $c$; the chat shows plain text
