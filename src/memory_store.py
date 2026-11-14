"""Memory store: ingest sources -> chunk -> index -> retrieve.

Sources come from data/sources.json (built by src/collect_sources.py). Each source is
split into ~150-word chunks along paragraph boundaries, tagged with a topic by keyword
rules, and embedded with BAAI/bge-small-en-v1.5 (fastembed). Retrieval combines
embedding similarity with keyword overlap, and limits how many chunks one source can
contribute so a single long book can't crowd out everything else.
"""

import json
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SOURCES_PATH = Path(__file__).resolve().parent.parent / "data" / "sources.json"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "  # bge v1.5 query instruction

CHUNK_WORDS = 150       # target chunk size
MAX_CHUNK_WORDS = 220   # paragraphs are packed into a chunk until it would pass this
OVERLAP_WORDS = 30      # overlap when a single long paragraph has to be split

TOP_K = 6
PER_SOURCE_LIMIT = 2    # at most this many chunks from one source per query
KEYWORD_WEIGHT = 0.15   # weight of keyword overlap relative to cosine similarity
MIN_OWN_VOICE = 3       # reserve this many of the top-k slots for chunks in Einstein's own words...
OWN_VOICE_MARGIN = 0.12 # ...as long as they score within this margin of the best chunk

# Sources in Einstein's own words, as opposed to reference text written about him.
# Wikiquote mixes his quotes with editors' commentary; Narrative is the editors' text of Einstein on Peace.
REFERENCE_KINDS = {"Wikipedia", "Wikiquote", "Narrative", "Summary"}  # summaries: our words, not his

# Topic rules: the topic whose keywords appear most often in a chunk wins.
TOPICS = {
    "special relativity": ["special relativity", "simultaneity", "velocity of light", "speed of light", "lorentz",
                           "ether", "aether", "inertial system", "inertial frame", "moving bodies", "michelson",
                           "time dilation", "length contraction", "twin", "clock", "e = mc", "mass and energy"],
    "general relativity": ["general relativity", "gravitation", "gravitational", "equivalence principle",
                           "curvature", "riemann", "field equations", "geodesic", "mercury", "eclipse",
                           "bending of light", "red shift", "redshift", "tensor", "space-time", "spacetime"],
    "cosmology": ["cosmolog", "universe", "cosmological constant", "expansion", "hubble", "de sitter",
                  "friedmann", "static universe", "nebulae"],
    "quantum theory": ["quantum", "planck", "photon", "light quanta", "bohr", "heisenberg", "uncertainty",
                       "probability", "statistical", "dice", "wave function", "epr", "complete description",
                       "radiation", "photoelectric", "schrödinger", "born", "causality"],
    "unified field theory": ["unified field", "field theory", "generalized theory", "non-symmetric", "affine",
                             "teleparallel", "distant parallelism", "five-dimensional", "kaluza"],
    "atoms and statistical physics": ["brownian", "molecular", "molecule", "atom", "diffusion", "viscosity",
                                      "specific heat", "fluctuation", "bose", "thermodynamic", "entropy"],
    "science and philosophy": ["epistemolog", "philosoph", "theory of knowledge", "concepts", "logic",
                               "free invention", "intuition", "experience", "reality", "method", "hume", "kant",
                               "mach", "spinoza", "positivis", "imagination"],
    "religion": ["religio", "god", "cosmic religious", "church", "prayer", "pray", "faith", "belief",
                 "spinoza's god", "theolog", "bible", "personal god", "mystery", "mysterious"],
    "war and peace": ["war", "pacifis", "peace", "disarmament", "military", "conscription", "army", "league of nations",
                      "world government", "international", "conscientious", "armament"],
    "nuclear weapons": ["atomic bomb", "atom bomb", "nuclear", "uranium", "hydrogen bomb", "h-bomb", "roosevelt",
                        "szilard", "hiroshima", "fission", "chain reaction", "atomic energy"],
    "jews, zionism, and israel": ["zionis", "jewish", "jews", "jew", "palestine", "israel", "hebrew university",
                                  "anti-semit", "antisemit", "arab", "weizmann"],
    "politics and society": ["socialism", "capitalism", "economic", "democracy", "freedom", "liberty", "state",
                             "government", "nationalism", "minorities", "racism", "negro", "civil rights",
                             "mccarthy", "intellectuals", "individual", "society"],
    "nazis and germany": ["nazi", "hitler", "germany", "german", "prussian academy", "fascis", "third reich",
                          "berlin"],
    "education and youth": ["education", "school", "teacher", "student", "pupil", "children", "university",
                            "learning", "curiosity"],
    "family and personal life": ["wife", "elsa", "mileva", "son", "sons", "eduard", "hans albert", "margot",
                                 "daughter", "sister", "maja", "mother", "father", "my dear", "violin", "music",
                                 "mozart", "sailing", "health", "pipe", "dearest"],
    "career and travels": ["patent office", "bern", "zurich", "prague", "princeton", "institute for advanced study",
                           "nobel prize", "professor", "lecture", "voyage", "ship", "trip", "visit", "journey",
                           "argentina", "brazil", "japan", "america", "pasadena", "caltech"],
    "colleagues and scientists": ["newton", "maxwell", "planck", "lorentz", "ehrenfest", "besso", "born",
                                  "bohr", "curie", "kepler", "galileo", "faraday", "hilbert", "minkowski",
                                  "infeld", "freud", "tagore", "michelson"],
}


@dataclass
class MemoryChunk:
    """Single memory chunk stored in the index."""

    text: str
    topic: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryStore:
    """Container for memory chunks and retrieval interface."""

    chunks: list[MemoryChunk] = field(default_factory=list)
    embeddings: np.ndarray | None = None   # row i is the normalized embedding of chunks[i]
    _doc_freq: Counter = field(default_factory=Counter, repr=False)

    def __post_init__(self) -> None:
        for chunk in self.chunks:
            self._doc_freq.update(set(tokens(chunk.text)))

    def keyword_scores(self, query: str) -> np.ndarray:
        """IDF-weighted overlap between the query's words and each chunk, scaled to [0, 1]."""
        terms = set(tokens(query))
        n = len(self.chunks)
        idf = {t: math.log(1 + n / (1 + self._doc_freq[t])) for t in terms}
        scores = np.array([sum(idf[t] for t in terms & set(tokens(c.text))) for c in self.chunks], dtype=np.float32)
        top = scores.max() if len(scores) else 0
        return scores / top if top > 0 else scores

    def retrieve(self, query: str, k: int = TOP_K, max_year: int | None = None) -> list[dict]:
        """Return the most relevant chunks for a given user query (skipping texts dated after max_year)."""
        if not self.chunks or self.embeddings is None:
            return []
        query_vec = embed([QUERY_PREFIX + query])[0]
        scores = self.embeddings @ query_vec + KEYWORD_WEIGHT * self.keyword_scores(query)
        ranked = np.argsort(-scores)
        best = scores[ranked[0]]
        chosen, per_source = [], Counter()

        def take(i: int) -> None:
            chosen.append(i)
            per_source[self.chunks[i].metadata["title"]] += 1

        def allowed(i: int) -> bool:
            year = self.chunks[i].metadata.get("year")
            return (i not in chosen and per_source[self.chunks[i].metadata["title"]] < PER_SOURCE_LIMIT
                    # With a chosen year, his undated texts could be from later, so only dated ones (and
                    # reference text, which the planner is told to limit to that year) are used.
                    and not (max_year and (year > max_year if year else self.chunks[i].metadata["voice"] != "reference")))

        # Reference text (Wikipedia, editors' narrative) often scores highest, so keep some slots for
        # his own words: they carry his opinions and phrasing, which the style module echoes.
        for i in ranked:
            if len(chosen) >= k or sum(self.chunks[j].metadata["voice"] == "einstein" for j in chosen) >= MIN_OWN_VOICE:
                break
            if scores[i] < best - OWN_VOICE_MARGIN:
                break
            if self.chunks[i].metadata["voice"] == "einstein" and allowed(i):
                take(i)
        for i in ranked:
            if len(chosen) >= k:
                break
            if allowed(i):
                take(i)
        chosen.sort(key=lambda i: -scores[i])
        return [{"text": self.chunks[i].text, "topic": self.chunks[i].topic, "score": round(float(scores[i]), 4),
                 "metadata": self.chunks[i].metadata} for i in chosen]


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "did", "do", "does", "for", "from", "had",
    "has", "have", "he", "her", "his", "how", "i", "if", "in", "into", "is", "it", "its", "me", "my", "no",
    "not", "of", "on", "or", "our", "she", "so", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "to", "was", "we", "were", "what", "when", "where", "which", "who", "why",
    "will", "with", "would", "you", "your", "about", "after", "all", "also", "any", "been", "being", "more",
    "most", "much", "one", "only", "other", "over", "some", "such", "very", "just", "like",
}


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z'-]+", text.lower()) if w not in STOPWORDS and len(w) > 2]


_embedding_model = None
_embedding_lock = threading.Lock()
MODEL_CACHE = Path(__file__).resolve().parent.parent / ".fastembed_cache"  # survives /tmp being cleared


def embed(texts: list[str]) -> np.ndarray:
    """Normalized embeddings, one row per text."""
    global _embedding_model
    from fastembed import TextEmbedding

    with _embedding_lock:
        if _embedding_model is None:
            _embedding_model = TextEmbedding(model_name=EMBED_MODEL, cache_dir=str(MODEL_CACHE))
    vectors = np.asarray(list(_embedding_model.embed(texts, batch_size=64)), dtype=np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)


def split_paragraph(paragraph: str) -> list[str]:
    """Split one long paragraph into overlapping windows of about CHUNK_WORDS words."""
    words = paragraph.split()
    step = CHUNK_WORDS - OVERLAP_WORDS
    return [" ".join(words[i:i + CHUNK_WORDS]) for i in range(0, max(1, len(words) - OVERLAP_WORDS), step)]


def chunk_text(text: str) -> list[str]:
    """Pack whole paragraphs into chunks of up to MAX_CHUNK_WORDS words (aiming for
    CHUNK_WORDS), so speaker turns, letters, and arguments stay together."""
    chunks, current = [], []
    for paragraph in (p.strip() for p in text.split("\n\n")):
        if not paragraph:
            continue
        if len(paragraph.split()) > MAX_CHUNK_WORDS:
            if current:
                chunks.append("\n\n".join(current))
                current = []
            chunks.extend(split_paragraph(paragraph))
            continue
        if current and len(" ".join(current + [paragraph]).split()) > MAX_CHUNK_WORDS:
            chunks.append("\n\n".join(current))
            current = []
        current.append(paragraph)
        if len(" ".join(current).split()) >= CHUNK_WORDS:
            chunks.append("\n\n".join(current))
            current = []
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def keyword_pattern(keyword: str) -> re.Pattern:
    """Keywords match at a word start ("zionis" matches "Zionism", "ether" doesn't match "whether");
    short ones (<= 4 letters, like "son" or "war") must match a whole word."""
    end = r"\b" if len(keyword) <= 4 else ""
    return re.compile(rf"\b{re.escape(keyword)}{end}")


TOPIC_PATTERNS = {topic: [keyword_pattern(k) for k in keywords] for topic, keywords in TOPICS.items()}


def tag_topic(text: str, title: str) -> str:
    """The topic whose keywords occur most often in the chunk (title counts too)."""
    haystack = f"{title} {text}".lower()
    counts = {topic: sum(len(p.findall(haystack)) for p in patterns) for topic, patterns in TOPIC_PATTERNS.items()}
    topic, count = max(counts.items(), key=lambda item: item[1])
    return topic if count else "general"


# Speaker labels in dialogues and transcripts ("Tagore:", "INTERVIEWER:"); salutations and Wikiquote
# variant headings look the same but are not speakers.
SPEAKER = re.compile(r"^\s*([A-Z][A-Za-z.\- ]{1,30}):", re.MULTILINE)
NOT_SPEAKERS = re.compile(r"^(dear|variant|wording|unsourced|note|source|p\.)", re.IGNORECASE)
MIXED_KINDS = {"Conversation", "Interview"}  # other people speak or narrate (Tagore, Shankland, interviewers)


def speakers(text: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group(1).strip()) for m in SPEAKER.finditer(text) if not NOT_SPEAKERS.match(m.group(1))]


def is_mixed(source: dict) -> bool:
    """Other people's words are interleaved with Einstein's (dialogues, testimony, a visitor's notes)."""
    if source["source"] in MIXED_KINDS:
        return True
    # At least two other people who each speak more than once ("Tagore:", "CROSSMAN:"), so headings like
    # "Proof:" or "PART I:" in his own books and papers don't count as speakers.
    others = Counter(name for _, name in speakers(source["text"]) if "einstein" not in name.lower())
    return sum(count >= 2 for count in others.values()) >= 2


def attribute(chunk: str, source_text: str) -> tuple[str, str]:
    """For a chunk of a mixed source: keep who is speaking (a chunk that starts mid-turn gets the
    speaker's label), and call it Einstein's own words only if every speaker in it is Einstein."""
    start = source_text.find(chunk[:80])
    before = [(pos, name) for pos, name in speakers(source_text) if 0 <= pos < max(start, 0)]
    inside = speakers(chunk)
    # Starts mid-turn (same paragraph as the last label): restore that speaker's label.
    if before and not (inside and inside[0][0] < 3) and "\n\n" not in source_text[before[-1][0]:start]:
        chunk = f"{before[-1][1]}: {chunk}"
        inside = speakers(chunk)
    names = {name.lower() for _, name in inside}
    own = bool(names) and all("einstein" in n for n in names)
    return chunk, "einstein" if own else "mixed"


def make_chunks(sources: list[dict]) -> list[MemoryChunk]:
    chunks = []
    for source in sources:
        mixed = source["source"] not in REFERENCE_KINDS and is_mixed(source)
        for chunk_id, text in enumerate(chunk_text(source["text"])):
            if source["source"] in REFERENCE_KINDS:
                voice = "reference"
            elif mixed:
                text, voice = attribute(text, source["text"])
            else:
                voice = "einstein"
            metadata = {"source": source["source"], "title": source["title"], "url": source["url"],
                        "year": source.get("year"), "chunk_id": chunk_id, "voice": voice}
            if source.get("note"):
                metadata["note"] = source["note"]
            chunks.append(MemoryChunk(text=text, topic=tag_topic(text, source["title"]), metadata=metadata))
    return chunks


def build_memory_store(out_dir: str = "data/index") -> None:
    """Build the memory store from data/sources.json and save it to out_dir."""
    sources = json.loads(SOURCES_PATH.read_text())
    chunks = make_chunks(sources)
    out = Path(out_dir)
    # Reuse embeddings of chunks whose text is unchanged since the last build; embed only the rest.
    known: dict[str, np.ndarray] = {}
    if (out / "chunks.json").exists() and (out / "embeddings.npy").exists():
        old = json.loads((out / "chunks.json").read_text())["chunks"]
        old_vectors = np.load(out / "embeddings.npy")
        if len(old) == len(old_vectors):
            known = {c["text"]: v for c, v in zip(old, old_vectors)}
    new_texts = list(dict.fromkeys(c.text for c in chunks if c.text not in known))
    print(f"{len(sources)} sources -> {len(chunks)} chunks; embedding {len(new_texts)} new or changed chunks...")
    if new_texts:
        known.update(zip(new_texts, embed(new_texts)))
    embeddings = np.stack([known[c.text] for c in chunks])
    out.mkdir(parents=True, exist_ok=True)
    (out / "chunks.json").write_text(json.dumps(
        {"chunks": [{"text": c.text, "topic": c.topic, "metadata": c.metadata} for c in chunks]},
        indent=1, ensure_ascii=False))
    np.save(out / "embeddings.npy", embeddings)
    topics = Counter(c.topic for c in chunks)
    print(f"Saved {len(chunks)} chunks to {out}/ (topics: {dict(topics.most_common())})")


def load_memory_store(index_dir: str = "data/index") -> MemoryStore:
    """Load a memory store from disk."""
    index = Path(index_dir)
    records = json.loads((index / "chunks.json").read_text())["chunks"]
    chunks = [MemoryChunk(text=r["text"], topic=r["topic"], metadata=r["metadata"]) for r in records]
    return MemoryStore(chunks=chunks, embeddings=np.load(index / "embeddings.npy"))


def main() -> None:
    build_memory_store()


if __name__ == "__main__":
    main()
