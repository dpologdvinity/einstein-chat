"""Collect public sources about Albert Einstein into data/sources.json.

Run from the repository root:  python -m src.collect_sources

Sources:
  - Wikipedia and Wikiquote (plain-text API), minus sections about events after his death
  - His own books on Project Gutenberg (public domain): Relativity, Sidelights on
    Relativity (two lectures), About Zionism
  - Papers, lectures, and letters on Wikisource; papers from other open copies
  - Open copies of documents that are also in licensed editions (data/open_copies.json)
  - Summaries in our own words of licensed and other copyrighted documents (data/summaries.json)
  - On the owner's machine only: the licensed library books in data/raw/library/, which go into the
    full build (data/raw/library/sources_full.json) used to write the summaries, never into sources.json

Every source gets a license and license_basis (see WEB_LICENSES and license_of); only
PUBLIC_LICENSES reach data/sources.json.

Pages that need a real browser are scraped once with the Firecrawl CLI, and PDFs are
converted once with pdftotext. Both are cached in data/raw/, so later runs need neither.
"""

import html
import json
import logging
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import requests

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OUT_PATH = DATA_DIR / "sources.json"
RAW_DIR = DATA_DIR / "raw"
CACHE_DIR = RAW_DIR / "cache"              # downloads made by this script; safe to delete
LIBRARY_DIR = RAW_DIR / "library"          # books/chapters from the user's library access
TRANSCRIPTS_DIR = RAW_DIR / "transcripts"  # transcripts saved by hand
HEADERS = {"User-Agent": "Mozilla/5.0 (einstein-chat corpus builder; https://github.com/dpologdvinity/einstein-chat)"}
MIN_WORDS = 50  # anything shorter means extraction failed

WIKIPEDIA = ["Albert Einstein", "Political views of Albert Einstein",
             "Religious and philosophical views of Albert Einstein", "Einstein–Szilard letter",
             "Annus mirabilis papers", "Mileva Marić", "Elsa Einstein", "Bohr–Einstein debates",
             "Einstein's thought experiments", "Special relativity", "General relativity",
             "Theory of relativity", "Mass–energy equivalence", "Twin paradox", "Gravitational redshift",
             "Cosmological constant", "Static universe", "Einstein's static universe",
             "Friedmann–Einstein universe", "Einstein–de Sitter universe", "Einstein–Cartan theory",
             "Einstein–de Haas effect", "Einstein–Podolsky–Rosen paradox", "Einstein's unsuccessful investigations",
             "Relativity priority dispute", "General relativity priority dispute", "Einstein–Bergson debate",
             "Einstein's Blackboard", "Olympia Academy", "Tea leaf paradox", "Russell–Einstein Manifesto",
             "List of awards and honors received by Albert Einstein",
             # Pages from Category:Albert Einstein selected as things he knew (triaged by subagent):
             "Brownian motion", "Über die von der molekularkinetischen Theorie der Wärme geforderte Bewegung von in ruhenden Flüssigkeiten suspendierten Teilchen", "Photoelectric effect", "Bose–Einstein statistics",
             "Bose–Einstein condensate", "Einstein solid", "Einstein relation (kinetic theory)", "Einstein refrigerator",
             "Einstein field equations", "Einstein–Hilbert action", "Einstein–Infeld–Hoffmann equations", "Einstein–Rosen metric",
             "Einstein synchronisation", "Einstein family", "Einsteinhaus", "Albert Einstein House",
             "Einstein–Oppenheimer relationship", "Emergency Committee of Atomic Scientists", "Manifesto to the Europeans", "Why Socialism?",
             "Relativity: The Special and the General Theory", "The Meaning of Relativity", "The Evolution of Physics", "The World as I See It (book)",
             "The Einstein Theory of Relativity", "Die Grundlagen der Einsteinschen Relativitäts-Theorie", "The Beginning or the End", "Lorentz transformation",
             "Minkowski spacetime", "Equivalence principle", "Mach's principle", "Lorentz ether theory",
             "History of special relativity", "History of general relativity", "History of the twin paradox", "Length contraction",
             "Time dilation", "Relativity of simultaneity", "Principle of relativity", "Postulates of special relativity",
             "Spacetime", "Gravitational time dilation", "Lense–Thirring precession", "Hole argument",
             "General covariance", "Ehrenfest paradox", "Born rigidity", "Moving magnet and conductor problem",
             "Emission theory (relativity)", "Electromagnetic mass", "Mass in special relativity", "Sagnac effect",
             "Eddington experiment", "Vulcan (hypothetical planet)", "Relativistic Doppler effect", "Velocity-addition formula",
             "Light-dragging effects", "Absolute space and time", "Criticism of the theory of relativity", "Deutsche Physik",
             "Gunnar Nordström", "Max Abraham", "Marcel Grossmann", "Georges Lemaître",
             "Johannes Stark", "Philipp Lenard", "Paul Weyland", "Ernst Gehrcke",
             "Dayton Miller", "Herbert E. Ives", "Joseph Larmor", "Walther Ritz",
             "Édouard Guillaume", "Peter Bergmann",
]
# Not used: "Brain of Albert Einstein" and "World Year of Physics 2005" (entirely posthumous),
# "Zebra Puzzle" (first published 1962; its attribution to Einstein is a myth).
# Top-level sections that are about events after Apr 18, 1955, or aren't prose.
WIKI_DROP = {"Death", "Legacy", "In popular culture", "Awards and honors", "Honors",
             "Publications", "Scientific publications", "See also", "Notes", "Explanatory notes",
             "References", "Works cited", "Sources", "Citations", "General and cited sources",
             "External links", "Further reading", "Bibliography", "Quotes about Einstein", "Textbooks",
             "Footnotes", "Primary sources", "Literature", "Remarks", "Notes and references",
             "References and notes", "References and external links", "Selected publications",
             "Published works", "Printed references", "Journals", "News"}
POST_CUTOFF_SECTION = re.compile(r"present|195[6-9]|19[6-9]\d|20\d\d")
# Per-article sections (any heading level) that are mainly about post-1955 developments.
WIKI_DROP_SECTIONS: dict[str, set[str]] = {
    "Albert Einstein": {"Legacy", "Non-scientific", "Scientific recognition", "Death"},
    "Einstein–Podolsky–Rosen paradox": {"Bell's theorem", "Steering"},
    "General relativity": {"Orbital decay", "Geodetic precession and frame-dragging", "Astrophysical applications",
                           "Gravitational lensing", "Gravitational-wave astronomy",
                           "Black holes and other compact objects", "Cosmology",
                           "Exotic solutions: time travel, warp drives", "Advanced concepts",
                           "Relationship with quantum theory", "Current status"},
    "General relativity priority dispute": {"Historians on Hilbert's point of view",
                                            "Did Einstein develop the field equations independently?", "Scholars",
                                            "In popular works by famous physicists"},
    "Gravitational redshift": {"Astronomical observations", "Terrestrial tests"},
    "Einstein–Bergson debate": {"Legacy", "Scholarship"},
    "Bohr–Einstein debates": {"Confirmatory experiments"},
    "Cosmological constant": {"Density parameter Ω", "Equation of state", "Value", "Predictions",
                              "Quantum field theory", "Anthropic principle", "Failure to detect dark energy"},
    "Einstein–Cartan theory": {"Avoidance of singularities", "Other"},
    "Mass–energy equivalence": {"Efficiency", "Alternative version", "Einstein's equation written"},
    "Russell–Einstein Manifesto": {"Press conference, 9 July 1955", "The beginnings of the Pugwash Conferences"},
    "Relativity priority dispute": {"Gerald Holton (1960)", "G. H. Keswani (1965)", "Arthur I. Miller (1973)",
                                    "Abraham Pais (1982)", "Elie Zahar (1983)", "John Stachel (1995)",
                                    "Peter Galison (2002)", "Anatoly Alexeevich Logunov on special relativity (2004)",
                                    "Harvey R. Brown (2005)", "Roger Cerf (2006)", "Shaul Katzir (2005)",
                                    "Scott Walter (2005, 2007)"},
    "Special relativity": {"Measurement versus visual appearance", "Dewan–Beran–Bell spaceship paradox"},
    "Theory of relativity": {"Modern applications"},
    "Static universe": {"Requirements of a static infinite model"},
    "Brownian motion": {"Narrow escape"},
    "Photoelectric effect": {"Spacecraft", "Night vision devices", "Photoelectron spectroscopy", "Models of photoemission from solids", "21st century", "Moon dust"},
    "Bose–Einstein statistics": {"Interdisciplinary applications"},
    "Bose–Einstein condensate": {"Current research", "Applications", "Velocity-distribution data graph", "Gross–Pitaevskii equation", "Dark matter", "In fiction", "Numerical solution", "Other", "Weaknesses of Gross–Pitaevskii model", "Dilute atomic gases", "Continuous Bose–Einstein condensation", "Quasiparticles", "Dipolar Bose–Einstein condensates", "Isotopes", "Peculiar properties", "Superfluidity of BEC and Landau criterion", "Attractive interactions", "In solid state physics", "In zero gravity", "Fundamental research", "Quantized vortices"},
    "Einstein synchronisation": {"Literature"},
    "Minkowski spacetime": {"Generalized Minkowski spacetime"},
    "Equivalence principle": {"Tests of the strong equivalence principle", "Proposed tests", "Tests of the Einstein equivalence principle"},
    "Mach's principle": {"Variations in the statement of the principle"},
    "Lorentz ether theory": {"Later activity"},
    "History of general relativity": {"Golden age", "Alternative theories"},
    "Length contraction": {"Visual effects"},
    "Time dilation": {"Combined effect of velocity and gravitational time dilation", "In fiction"},
    "Spacetime": {"Asymptotic symmetries"},
    "Gravitational time dilation": {"Experimental confirmation"},
    "Lense–Thirring precession": {"Experimental verification", "Astrophysical setting", "Astrophysical tests"},
    "Hole argument": {"Sources", "Implications of background independence for some theories of quantum gravity"},
    "Ehrenfest paradox": {"Resolution of the paradox"},
    "Born rigidity": {"Alternatives"},
    "Emission theory (relativity)": {"Terrestrial sources"},
    "Electromagnetic mass": {"Self-energy"},
    "Mass in special relativity": {"Popular science and textbooks"},
    "Sagnac effect": {"Zero-area Sagnac interferometer and gravitational wave detection", "Applications", "Practical uses", "Zero point calibration", "Ring lasers", "Fibre optic gyroscopes versus ring laser gyroscopes", "Lock-in"},
    "Relativistic Doppler effect": {"Time dilation measurements", "Direct measurement of transverse Doppler effect"},
    "Velocity-addition formula": {"Relativistic particle collisions"},
    "Criticism of the theory of relativity": {"Status of criticism"},
    "Georges Lemaître": {"Namesakes", "Final years"},
    "Philipp Lenard": {"Cultural references"},
}
# Post-1955 terms that appear in sentences without a year; such sentences are dropped from
# Wikipedia text, as are sentences naming a year from 1956 on. (Wikiquote is exempt: its
# later years are citations of posthumous books, not later events.)
# "black hole" (1967) and "wormhole" (1957) are kept: Einstein would say "Schwarzschild
# singularity" and "Einstein–Rosen bridge". "Virgo" is not listed (the galaxy cluster predates 1955).
POST_CUTOFF_TERMS: list[str] = [
    "Bell's theorem", "Bell inequality", "Bell inequalities", "Bell test", "John Stewart Bell",
    "Bell's spaceship paradox", "Aspect's experiment", "Alain Aspect", "Geneva experiment", "loopholes",
    "no-cloning theorem", "quantum steering", "quantum information", "quantum computing", "quantum encryption",
    "third quantum revolution", "LIGO", "GEO 600", "gravitational-wave astronomy", "binary pulsar", "pulsar",
    "PSR B1913+16", "PSR J0737", "Hulse", "quasar", "BL Lac", "M87", "Sagittarius A*", "supermassive black hole",
    "Event Horizon Telescope", "black hole", "wormhole", "ergosphere", "Kerr metric", "Kerr solution",
    "Kruskal–Szekeres", "Penrose–Hawking", "Hawking", "black hole mechanics", "naked singularit",
    "numerical relativity", "Maldacena", "string theory", "loop quantum gravity", "Wheeler–deWitt",
    "ADM formalism", "Brans–Dicke", "f(R) gravity", "Alcubierre", "warp drive", "golden age of general relativity",
    "Shapiro time delay", "post-Newtonian (PPN)", "Gravity Probe B", "LAGEOS", "Mars Global Surveyor",
    "lunar laser ranging", "Global Positioning System", "GPS", "GLONASS", "Pound–Rebka", "Pound, Rebka",
    "Mössbauer", "hydrogen maser", "Terrell", "Hughes–Drever", "Lorentz violation", "laser", "dark energy",
    "cold dark matter", "Lambda-CDM", "ΛCDM", "accelerating universe", "accelerating expansion",
    "accelerated expansion", "cosmic inflation", "inflaton", "quintessence", "cosmic microwave background",
    "WMAP", "Planck Collaboration", "Supernova Cosmology Project", "High-Z Supernova",
    "cosmological constant problem", "holographic principle", "multiverse", "anthropic principle",
    "string theory landscape", "Big Bounce", "black hole cosmology", "chronometric cosmology", "Mario Livio",
    "Einstein–Cartan–Sciama–Kibble", "Sciama", "Kibble", "Standard Model", "grand unification",
    "Callan–Rubakov", "instanton", "Parker Solar Probe", "BCS theory", "electroweak", "Person of the Century",
    "Albert Einstein Memorial", "Albert Einstein Peace Prize", "Albert Einstein Medal", "World Year of Physics",
    "Einstein Year", "einsteinium", "Walhalla", "New Jersey Hall of Fame", "Walk of Fame", "Pugwash",
    "Suez Crisis", "Constitution for the Federation of Earth", "Antiques Roadshow", "Einstein Papers Project",
    "Kip Thorne", "Walter Isaacson", "Lee Smolin",
    "atomic clock", "artificial satellite", "spacecraft", "NASA", "Juno spacecraft", "Viking 1", "Vulcanoid", "Hafele–Keating", "Gravity Probe", "Nordtvedt", "parameterized post-Newtonian", "GW170817", "Roger Penrose", "M-theory", "AdS/CFT", "Quantum Chromodynamics", "quark", "Higgs", "Robertson–Mansouri–Sexl", "LHC", "JILA", "Ketterle", "Wieman", "ultracold", "Nimtz", "Okun", "American Prometheus", "After the death of Einstein", "National Register of Historic Places", "Martin Rees", "Erdős number", "event horizon",
]
POST_CUTOFF_YEAR = re.compile(r"\b(195[6-9]|19[6-9]\d|20\d\d)s?\b")

# (page or tuple of pages joined into one source, title, kind, year). Papers keep their
# prose; each inline formula becomes "[formula]" and displayed equations are dropped.
WIKISOURCE = [
    ("Translation:On a Heuristic Point of View about the Creation and Conversion of Light",
     "On a Heuristic Point of View about the Creation and Conversion of Light (light quanta)", "Paper", 1905),
    ("On the Electrodynamics of Moving Bodies (1920 edition)",
     "On the Electrodynamics of Moving Bodies (special relativity)", "Paper", 1905),
    ("Translation:The Development of Our Views on the Composition and Essence of Radiation",
     "The Development of Our Views on the Composition and Essence of Radiation (Salzburg lecture)", "Speech", 1909),
    ("Translation:The Field Equations of Gravitation", "The Field Equations of Gravitation", "Paper", 1915),
    ("The Foundation of the Generalised Theory of Relativity",
     "The Foundation of the Generalised Theory of Relativity", "Paper", 1916),
    ("Translation:The Bad Nauheim Debate", "The Bad Nauheim Debate on relativity", "Conversation", 1920),
    (tuple(f"The Meaning of Relativity/Lecture {n}" for n in range(1, 5)),
     "The Meaning of Relativity (Princeton lectures)", "Book", 1921),
    ("Translation:Dialog about Objections against the Theory of Relativity",
     "Dialog about Objections against the Theory of Relativity", "Essay", 1918),
    ("Time, Space, and Gravitation", "Time, Space, and Gravitation (The Times of London)", "Essay", 1919),
    ("A Brief Outline of the Development of the Theory of Relativity",
     "A Brief Outline of the Development of the Theory of Relativity (Nature)", "Essay", 1921),
    ("Albert Einstein to Franklin D. Roosevelt - August 2, 1939",
     "Letter to President Roosevelt on atomic bombs", "Letter", 1939),
    (("Albert Einstein to Stephen Brunauer - May 17, 1943", "Albert Einstein to Stephen Brunauer - June 18, 1943", "Albert Einstein to Stephen Brunauer - June 29, 1943", "Albert Einstein to Stephen Brunauer - July 30, 1943", "Albert Einstein to Stephen Brunauer - August 13, 1943", "Albert Einstein to Stephen Brunauer - August 22, 1943", "Albert Einstein to Stephen Brunauer - September 1, 1943", "Albert Einstein to Stephen Brunauer - January 4, 1944", "Albert Einstein to Stephen Brunauer - October 15, 1944"),
     "Letters to Stephen Brunauer on Navy research", "Letter", 1943),
]

# Paragraphs that are Wikisource/archive metadata or repeated letterhead, not his text.
WIKISOURCE_NOTICES = ("From:", "From the National Archives", "Originally published", "German original",
                      "Translation:", "This work is a translation", "This page provides invalid license",
                      "Pages with invalid license", "THE INSTITUTE FOR ADVANCED STUDY")

GUTENBERG = "https://www.gutenberg.org/cache/epub/{0}/pg{0}.txt"
# (book id, title, kind, year, first line, start of what follows the text)
GUTENBERG_TEXTS = [
    (30155, "Relativity: The Special and General Theory", "Book", 1916,
     "The present book is intended", "_K_ = co-ordinate system"),
    (7333, "Ether and the Theory of Relativity (Leiden address)", "Speech", 1920,
     "How does it come about that alongside", "GEOMETRY AND EXPERIENCE"),
    (7333, "Geometry and Experience (Prussian Academy address)", "Speech", 1921,
     "One reason why mathematics enjoys", "End of Project Gutenberg"),
]
ABOUT_ZIONISM = 79647  # split into its numbered pieces by about_zionism()

# (url, title, kind, year, first paragraph, last paragraph)
WEB_PAGES = [
    ("https://speakola.com/ideas/albert-einstein-principles-of-research-1918",
     "Principles of Research (address for Max Planck's 60th birthday)", "Speech", 1918,
     "In the temple of science", "The longing to behold this pre-established harmony"),
    ("https://news.lettersofnote.com/p/do-scientists-pray",
     "Letter to Phyllis, a sixth-grader: Do scientists pray?", "Letter", 1936,
     "We have brought up the question", "But also, everyone who is seriously involved"),
    ("https://www.sigmaxi.org/home/the-negro-question-by-albert-einstein",
     "The Negro Question (Pageant)", "Essay", 1946,
     "I am writing as one who has lived among you", "I am writing as one who has lived among you"),
    ("https://www.jewishvirtuallibrary.org/offering-the-presidency-of-israel-to-albert-einstein",
     "Statement declining the presidency of Israel", "Letter", 1952,
     "I am deeply moved by the offer", "I am deeply moved by the offer"),
    ("http://culture.wursten.be/europes-danger-europes-hope-einstein-1933/",
     "Europe's Danger, Europe's Hope (Royal Albert Hall speech)", "Speech", 1933,
     "When I speak of Europe", "Only through perils and upheavals"),
    ("https://www.gutenberg.org/cache/epub/69572/pg69572-images.html",
     "Fundamental Ideas and Problems of the Theory of Relativity (Nobel lecture, Gothenburg)", "Speech", 1923,
     "If we consider that part of the theory of relativity", "As regards the red shift"),
    ("https://speakola.com/ideas/albert-einstein-radio-show-1930",
     "Opening address for the Berlin Radio Exhibition", "Speech", 1930,
     "Ladies and Gentlemen who are present", "With this attitude look at the results"),
    ("http://sirisaacnewton.info/writings/opticks-by-sir-isaac-newton/",
     "Foreword to Newton's Opticks", "Essay", 1931, "Fortunate Newton", "Fortunate Newton"),
    ("https://pugwash.org/1955/07/09/statement-manifesto/",
     "Russell–Einstein Manifesto (co-signed April 11, 1955)", "Statement", 1955,
     "We are speaking on this occasion", "In view of the fact that in any future world war"),
]
TAGORE_URL = "https://www.organism.earth/library/document/nature-of-reality"

# (raw file slug, url, title, kind, year, first line, last line)
FIRECRAWL = [
    ("why_socialism_1949", "https://monthlyreview.org/articles/why-socialism/",
     "Why Socialism? (Monthly Review)", "Essay", 1949,
     "Is it advisable for one who is not an expert", "our age of transition"),
]

# Printouts from the user's library ebook (ProQuest Ebook Central) of The Albert Einstein
# Collection, Vol. 1 (Open Road, 2016), saved in data/raw/. Every page repeats these lines.
PROQUEST_HEADERS = ("Copyright ©", "Ebook pages", "Einstein, Albert.", "ProQuest Ebook Central", "Created from ")
PROQUEST_CITATION = "The Albert Einstein Collection, Vol. 1 (Open Road, 2016), ProQuest Ebook Central docID 4653511"
PROQUEST_BOOK = LIBRARY_DIR / "world_as_i_see_it.pdf"  # The World As I See It, Alan Harris translation
# Two short pieces in the book have no heading; they're found by their opening words.
HEADLESS_ESSAYS = {"The True Value of a Human Being", "Popper-LynkÆus"}
# Essays printed one per file, named essay_<number in the book>_<title>_<year>.pdf; new
# files following that pattern are picked up automatically.
PROQUEST_ESSAYS_DIR = LIBRARY_DIR / "essays_in_humanism"

# Chapter PDFs from the user's library access to The Travel Diaries of Albert Einstein:
# South America, 1925 (Princeton University Press, 2023), in data/raw/. Only his own words
# are used: the diary and his letters/statements among the "Additional Texts" (letters to
# him, the editor's introduction, notes, and index are skipped).
TRAVEL_DIARIES_DIR = LIBRARY_DIR / "travel_diaries_1925"
TRAVEL_DIARIES_CITATION = ("The Travel Diaries of Albert Einstein: South America, 1925, "
                           "ed. Ze'ev Rosenkranz (Princeton University Press, 2023)")
RUNNING_HEAD = re.compile(r"(tr ?av ?el di ?ary|argentina, uruguay, br ?a ?zil|Additional Texts|\d+)")

# EPUBs from the user's library access (De Gruyter, via Columbia University Libraries).
# Einstein on Politics (Rowe & Schulmann, Princeton UP, 2007): each of his documents starts
# with a "sec2" title and "sec3" archive citation; the editors' commentary uses other classes.
POLITICS_EPUB = LIBRARY_DIR / "einstein_on_politics.epub"
POLITICS_CITATION = ("Einstein on Politics, ed. David E. Rowe and Robert Schulmann (Princeton University "
                     "Press, 2007), doi:10.1515/9781400848287")
POLITICS_EDITORIAL = {"block1", "block1i", "sec1", "chap_num", "chap_tit", "image", "indent1"}
# The Human Side (Dukas & Hoffmann, Princeton UP, 1979): sections separated by a rule, each an
# editors' lead-in followed by block-quoted ("blocki*") excerpts of his writing.
HUMAN_SIDE_EPUB = LIBRARY_DIR / "the_human_side.epub"
HUMAN_SIDE_CITATION = ("Albert Einstein, The Human Side, ed. Helen Dukas and Banesh Hoffmann (Princeton "
                       "University Press, 1979), doi:10.1515/9781400848126")
SMALL_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}

# Duplicates: the same document collected from more than one book or site. When one
# source's wording is mostly (DUPLICATE_OVERLAP) inside another, the shorter is dropped if the
# other is much longer (an excerpt); otherwise the better source (SOURCE_PREFERENCE) is kept.
DUPLICATE_OVERLAP = 0.6
EXCERPT_RATIO = 1.3
# Different translations of the same text can't be matched by wording: dropped title -> kept title.
TRANSLATION_DUPLICATES = {
    "Europe's Danger, Europe's Hope (Royal Albert Hall speech)": "Einstein on Politics: Speech in Royal Albert Hall, 3 October 1933",
    "Science and Civilization": "Einstein on Politics: Speech in Royal Albert Hall, 3 October 1933",
    "The World As I See It: Religion and Science": "Einstein on Politics: Religion and Science",
    "The World As I See It: The Institute for Intellectual Co-Operation": "Einstein on Politics: The Institute for Intellectual Cooperation",
    "The World As I See It: The International of Science": "Einstein on Politics: Internationalism of Science, ca. 1922",
    "The World As I See It: The Liberty of Doctrine—Á Propos of the Gumbel Case": "Einstein on Politics: On Academic Freedom: the Gumbel Case",
    "Einstein on Politics: Dialogue About Objections to the Theory of Relativity": "Dialog about Objections against the Theory of Relativity",
    "Letter to Phyllis, a sixth-grader: Do scientists pray?": "The Human Side, chapter 3, item 8",
}
REFERENCE_KINDS = {"Wikipedia", "Wikiquote", "Narrative", "Summary"}  # they quote or retell other sources

# Transcripts saved by hand in data/raw/: (file, url, title, kind, year, first line, last
# line, note on provenance and verification).
LOCAL = [
    ("interview_1940_i_am_an_american.md", "https://www.youtube.com/watch?v=2WpkQCNMT2s",
     "Radio interview on science, nationalism, and democracy (\"I Am an American\", spoken recording)",
     "Interview", 1940, "Dr. Einstein, you are a scientist", "your chosen country",
     ("Transcript of the broadcast recording, supplied by the user (an identical transcript of a second "
      "upload, -H5IjQkC8HM, was also supplied). Verified as the 22 June 1940 'I Am an American' "
      "interview: its distinctive passages ('science itself is not a liberator', 'a razor in the hands "
      "of a child') match the edited printed text in Einstein on Politics, which is worded differently.")),
]

# Narrative transcripts from library copies, saved in data/raw/library/: (file, url, title, kind, year, note).
NARRATIVE_TRANSCRIPTS = [
    ("conversations_shankland_1950_1954.md", "R. S. Shankland, Am. J. Phys. 31, 47 (1963) and 41, 895 (1973)",
     "Conversations with R. S. Shankland, 1950–1954 (Michelson-Morley, relativity, quantum theory)",
     "Conversation", 1950,
     ("Notes Shankland wrote immediately after five visits with Einstein in Princeton (1950-1954), "
      "published in 1963, plus his 1973 recollections; Einstein's words are mostly reported speech. "
      "Cleaned from the user's library OCR copy: footnotes, running heads, and the 1974 addendum removed.")),
]

# Einstein on Peace (Nathan & Norden, 1960), chapter PDFs from HeinOnline via the user's library.
# Mostly the editors' narrative, quoting letters by Einstein and others alike, which OCR can't tell
# apart, so it is labeled "Narrative" (reference material, not his voice). Chapters 1-18 only:
# files are named by their first page; front matter and the notes/index (p0644+) are skipped.
EINSTEIN_ON_PEACE_DIR = LIBRARY_DIR / "einstein_on_peace"
EINSTEIN_ON_PEACE_CITATION = ("Einstein on Peace, ed. Otto Nathan and Heinz Norden (Simon and Schuster, 1960), "
                              "via HeinOnline")
# Chapter titles from the book's contents, keyed by first page. Chapter 18 (p. 615, "The Threat
# of Universal Annihilation, 1955") is skipped: it is narrated around his death throughout.
EINSTEIN_ON_PEACE_CHAPTERS = {
    1: "The Reality of War (1914-1918)", 27: "Revolution in Germany: Hope and Disillusionment (1919-1923)",
    58: "International Co-operation and the League of Nations (1922-1927)", 90: "War Resistance I (1928-1931)",
    127: "War Resistance II (1931-1932)", 166: "The Eve of Fascism in Germany (1932-1933)",
    214: "Advent of Nazism and Advocacy of Military Preparedness. Departure from Europe (1933)",
    244: "Arrival in America. Rearmament and Collective Security (1933-1939)",
    286: "Birth of the Atomic Age (1939-1940)", 309: "The Second World War (1939-1945)",
    335: "The Threat of Atomic Weapons (1945)", 369: "Militancy (1946)",
    400: "The Need for a Supranational Organization (1947)", 458: "The Struggle for Mankind's Survival (1948)",
    509: "Total Disarmament or None (1949-1950)", 541: "The Fight for Intellectual Freedom (1951-1952)",
    575: "Twilight (1953-1954)",
}
# Sentences that narrate his death or what came after it.
DEATH_REFERENCE = re.compile(r"\b(his|Einstein's) death\b|\bhe died\b|\bdied on April\b|\bposthum|"
                             r"\bwas to live only\b|\bdid not live to\b", re.IGNORECASE)

AIP_URL = "https://history.aip.org/exhibits/einstein/einstein.pdf"
# (clip heading in the exhibit, title, year). The exhibit transcribes each recording.
AIP_CLIPS = [
    ("Einstein Explains the Equivalence of Energy and Matter",
     "Recorded explanation of E = mc² (film Atomic Physics)", 1948),
    ("Einstein Speaks on the Fate of the European Jews",
     "Recorded speech on the fate of the European Jews", 1945),
    ("Einstein Speaks on Nuclear Weapons and World Peace",
     "Recorded speech on nuclear weapons and world peace", 1945),
]
# (raw text slug, url, title, year, first line or None). Formulas come through pdftotext
# as noise; prose is fine.
PAPER_PDFS = [
    ("molecular_dimensions_1905", "https://vinaire.me/wp-content/uploads/2023/02/einstein_molecular_dimensions_1905-1.pdf",
     "A New Determination of Molecular Dimensions (doctoral thesis)", 1905, None),
    ("brownian_motion_1905", "https://www.mit.edu/~kardar/research/seminars/motility/eins_brownian.pdf",
     "On the Movement of Small Particles Suspended in a Stationary Liquid (Brownian motion)", 1905,
     "ON THE MOVEMENT O F SMALL PARTICLES"),  # skip the 1956 Dover edition's front matter
    ("quantum_theory_of_radiation_1917", "https://www.informationphilosopher.com/solutions/scientists/einstein/1917_Radiation.pdf",
     "On the Quantum Theory of Radiation", 1917, None),
]
# Other PDFs: (raw text slug, url, title, kind, year, first words, last words). Scanned
# book pages carry all-caps running heads and page numbers, which are dropped.
PDF_TEXTS = [
    ("physics_and_reality_1936", "https://www.informationphilosopher.com/solutions/scientists/einstein/Physics_and_Reality.pdf",
     "Physics and Reality (Journal of the Franklin Institute)", "Essay", 1936,
     "It has often been said, and certainly not without justification",
     "rests upon prejudice."),
    ("epr_1935", "https://inters.org/files/einsteinetal1935.pdf",
     "Can Quantum-Mechanical Description of Physical Reality Be Considered Complete? (EPR, with Podolsky and Rosen)",
     "Paper", 1935, "In a complete theory there is an element", "such a theory is possible."),
]
METHOD_URL = "https://www.informationphilosopher.com/solutions/scientists/einstein/Method_of_Theoretical_Physics.pdf"
AUTOBIO_URL = "https://archive.org/download/EinsteinAutobiography/EinsteinAutobiography_djvu.txt"

PARAGRAPH = re.compile(r"<p([^>]*)>(.*?)</p>", re.DOTALL)


# Licensing. The public corpus (data/sources.json) holds only text that may be redistributed, and every source
# records why in "license" and "license_basis". Library text (licensed databases via Columbia University
# Libraries) is kept only in the local full build, data/raw/library/sources_full.json (git-ignored), from which
# src/summarize_library.py writes summaries in our own words (data/summaries.json). Open copies of library
# documents that were found elsewhere are listed in data/open_copies.json, their texts in data/raw/open/.
FULL_PATH = LIBRARY_DIR / "sources_full.json"
SUMMARIES_PATH = DATA_DIR / "summaries.json"
OPEN_COPIES_PATH = DATA_DIR / "open_copies.json"
OPEN_DIR = RAW_DIR / "open"
PUBLIC_LICENSES = {"public-domain-us", "cc-by-sa-4.0", "cc-by-sa-3.0", "cc-by-4.0", "us-government-work",
                   "own-summary"}
LIBRARY_CITATIONS = (POLITICS_CITATION, HUMAN_SIDE_CITATION, EINSTEIN_ON_PEACE_CITATION, PROQUEST_CITATION,
                     TRAVEL_DIARIES_CITATION, *(url for _, url, *_ in NARRATIVE_TRANSCRIPTS))
# Audited sources: url -> (license, basis), checked before the per-site rules below. "copyrighted" sources stay out
# of the public corpus and are summarized instead (src/summarize_library.py). Any other url not covered by a site
# rule is "unknown" and also stays out. Basis: a renewal and edition audit of each text, November 2026.
_PD_COWPER = ("public-domain-us", ("A. D. Cowper's translation in Investigations on the Theory of the Brownian Movement "
              "(Methuen, 1926; Dover 1956 is an unaltered reprint), published 1926; scan: "
              "https://archive.org/details/investigationont0000albe"))
_AIP = ("copyrighted", ("transcribed in AIP's exhibit Einstein: Image and Impact (all rights reserved), "
        "with permission of the Einstein Estate"))
WEB_LICENSES: dict[str, tuple[str, str]] = {
    "https://www.youtube.com/watch?v=2WpkQCNMT2s": (
        "public-domain-us", ("1940 'I'm an American' broadcast produced by the US Immigration and Naturalization "
        "Service (a US government work); Einstein's spoken text was unpublished, and unpublished works by authors "
        "who died in 1955 are public domain in the US since 2026")),
    "https://speakola.com/ideas/albert-einstein-principles-of-research-1918": (
        "copyrighted", "Alan Harris's translation in The World As I See It (1934), renewed in 1962"),
    "https://www.jewishvirtuallibrary.org/offering-the-presidency-of-israel-to-albert-einstein": (
        "copyrighted", ("1952 statement printed in renewed newspapers and anthologies; status unclear, so treated as "
        "copyrighted")),
    "https://www.gutenberg.org/cache/epub/69572/pg69572-images.html": (
        "copyrighted", ("the English text is the 1967 Elsevier translation of the 1923 Nobel lecture (the 1923 "
        "printing was German), so Project Gutenberg's clearance does not cover it")),
    "https://speakola.com/ideas/albert-einstein-radio-show-1930": (
        "copyrighted", "a modern uncredited translation of the 1930 German speech"),
    "http://sirisaacnewton.info/writings/opticks-by-sir-isaac-newton/": (
        "copyrighted", "foreword to Opticks (1931): public domain in the US from 1 January 2027"),
    "https://pugwash.org/1955/07/09/statement-manifesto/": (
        "copyrighted", "Russell-Einstein Manifesto (London, 1955), drafted by Bertrand Russell; restored US copyright"),
    TAGORE_URL: ("copyrighted", ("Modern Review (Calcutta, January 1931) version: public domain in the US from 1 "
                 "January 2027")),
    AIP_URL: _AIP,
    "https://vinaire.me/wp-content/uploads/2023/02/einstein_molecular_dimensions_1905-1.pdf": _PD_COWPER,
    "https://www.mit.edu/~kardar/research/seminars/motility/eins_brownian.pdf": _PD_COWPER,
    "https://www.informationphilosopher.com/solutions/scientists/einstein/1917_Radiation.pdf": (
        "copyrighted", "B. L. van der Waerden's translation in Sources of Quantum Mechanics (1967)"),
    "https://www.informationphilosopher.com/solutions/scientists/einstein/Physics_and_Reality.pdf": (
        "copyrighted", ("the revised translation in Ideas and Opinions (1954, renewed); the public-domain 1936 "
        "translation is used instead (data/open_copies.json)")),
    "https://en.wikisource.org/wiki/Albert_Einstein_to_Franklin_D._Roosevelt_-_August_2,_1939": (
        "copyrighted", ("public-domain status disputed: co-drafted with Leo Szilard (d. 1964), and Wikisource's "
                        "public-domain tag on the page is itself flagged; the letter is summarized instead")),
    "https://inters.org/files/einsteinetal1935.pdf": (
        "public-domain-us", ("Physical Review 47, 777 (1935), written in English; the issue's copyright was not "
        "renewed")),
    METHOD_URL: ("copyrighted", ("Herbert Spencer Lecture (Clarendon Press, Oxford, 1933); restored US copyright "
                 "until 2028")),
    AUTOBIO_URL: ("copyrighted", ("Notes for an Autobiography (Saturday Review of Literature, 1949, and the Schilpp "
                  "volume), both renewed")),
}


def license_of(source: dict) -> tuple[str, str]:
    """(license, basis) for one collected source, from where it came from."""
    url = source["url"]
    if url in WEB_LICENSES:
        return WEB_LICENSES[url]
    if url in LIBRARY_CITATIONS:
        return "library", "licensed library database; not for redistribution"
    if "wikipedia.org/" in url or "wikiquote.org/" in url:
        return "cc-by-sa-4.0", "Wikimedia project text, CC BY-SA 4.0 (attribution: the page history)"
    if "wikisource.org/wiki/Translation:" in url:
        return "cc-by-sa-4.0", "Wikisource user translation, CC BY-SA 4.0"
    if "wikisource.org/" in url:
        return "public-domain-us", "Wikisource text marked public domain in the US"
    if "gutenberg.org/" in url:
        return "public-domain-us", "Project Gutenberg edition, public domain in the US"
    return "unknown", "no license determined; kept out of the public corpus"


def with_licenses(sources: list[dict]) -> list[dict]:
    """The sources with their license fields filled in (already-set fields, e.g. on open copies, are kept)."""
    out = []
    for source in sources:
        if "license" not in source:
            license, basis = license_of(source)
            source = {**source, "license": license, "license_basis": basis}
        out.append(source)
    return out


def public_sources(full: list[dict], summaries: list[dict], open_copies: list[dict]) -> list[dict]:
    """The redistributable corpus: open sources, then summaries of library documents, then open copies of them."""
    return [s for s in full + summaries + open_copies if s.get("license") in PUBLIC_LICENSES]


def fetch(url: str, **params) -> requests.Response:
    for attempt in range(4):
        time.sleep(1 + 15 * attempt)  # be polite to the hosts; back off when throttled
        try:
            response = requests.get(url, params=params or None, headers=HEADERS, timeout=60)
            response.raise_for_status()
            if response.encoding == "ISO-8859-1":  # requests' guess when no charset is sent
                response.encoding = response.apparent_encoding
            return response
        except requests.RequestException:
            if attempt == 3:
                raise
    raise AssertionError("unreachable")


def clean(fragment: str) -> str:
    """Strip tags, decode entities, and collapse whitespace."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def paragraphs(page: str) -> list[str]:
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.DOTALL)
    page = re.sub(r"<img[^>]*data-tex[^>]*>", " [formula] ", page)  # Gutenberg HTML formulas
    return [text for _, body in PARAGRAPH.findall(page) if (text := clean(body))]


def between(text: str, first: str, until: str | None) -> str:
    """Text from `first` up to (not including) the next `until` after it."""
    start = text.index(first)
    end = text.index(until, start + len(first)) if until else len(text)
    return text[start:end]


def reflow(text: str) -> str:
    """Join hard-wrapped lines into paragraphs (blank lines separate paragraphs) and
    rejoin words hyphenated across lines."""
    paras = []
    for block in re.split(r"\n\s*\n", text):
        block = re.sub(r"-\s*\n\s*(?=[a-z])", "", block.strip())
        if block := re.sub(r"\s+", " ", block).replace("_", ""):
            paras.append(block)
    return "\n\n".join(paras)


def strip_wiki_math(text: str) -> str:
    """Plain-text extracts render each formula as one MathML token per indented line
    followed by its LaTeX ({\\displaystyle ...}). Replace the whole thing with [formula]."""
    while (start := text.find("{\\displaystyle")) != -1:
        depth, end = 0, start
        for end in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                break
        text = text[:start] + "[formula]" + text[end + 1:]
    text = re.sub(r"(?m)^[ \t]+(?!\[formula\])\S{0,15}[ \t]*\n", "", text)  # token-per-line MathML
    return re.sub(r"\s*\n\s*\[formula\]\s*\n\s*", " [formula] ", text)


def without_post_cutoff_sentences(text: str) -> str:
    terms = re.compile("|".join(rf"\b{re.escape(t)}\b" for t in POST_CUTOFF_TERMS), re.IGNORECASE) if POST_CUTOFF_TERMS else None
    paras = []
    for para in text.split("\n\n"):
        heading = ""
        while para.startswith("="):  # a section's first paragraph follows its heading line(s)
            line, _, para = para.partition("\n")
            if not POST_CUTOFF_YEAR.search(line):  # e.g. "Sequence of events 1915–1998"
                heading += line + "\n"
        if heading:
            paras.append(heading.strip())
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(\[])", para):
            if POST_CUTOFF_YEAR.search(sentence):
                break  # the rest of the paragraph usually continues the post-1955 topic
            if not (terms and terms.search(sentence)):
                kept.append(sentence)
        if kept:
            paras.append(" ".join(kept))
    return "\n\n".join(paras)


def mediawiki(host: str, title: str) -> str:
    """A Wikipedia or Wikiquote article as plain text, minus WIKI_DROP top-level sections,
    sections whose heading names a post-1955 period, and the article's WIKI_DROP_SECTIONS
    (at any level, with their subsections). Wikipedia text also loses post-1955 sentences."""
    cached = CACHE_DIR / "wiki" / f"{host.split('.')[1]}_{re.sub(r'[^A-Za-z0-9]+', '_', title)}.json"
    if cached.exists():
        data = json.loads(cached.read_text())
    else:
        data = fetch(f"https://{host}/w/api.php", action="query", prop="extracts", explaintext=1,
                     format="json", formatversion=2, titles=title, redirects=1).json()
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data))
    article_drops = WIKI_DROP_SECTIONS.get(title, set())
    kept, dropping_level = [], None  # heading level of the section being dropped
    for block in re.split(r"\n(?=={2,} )", data["query"]["pages"][0]["extract"]):
        if header := re.match(r"(={2,}) (.*?) \1", block):
            level, name = len(header.group(1)), header.group(2)
            if dropping_level is not None and level <= dropping_level:
                dropping_level = None
            if dropping_level is None and (name in article_drops or (level == 2 and (
                    name in WIKI_DROP or POST_CUTOFF_SECTION.search(name)))):
                dropping_level = level
        if dropping_level is None:
            kept.append(block.strip())
    text = strip_wiki_math("\n\n".join(kept))
    return without_post_cutoff_sentences(text) if host == "en.wikipedia.org" else text


def wikisource(pages: str | tuple[str, ...]) -> str:
    texts = []
    for page in (pages,) if isinstance(pages, str) else pages:
        data = fetch("https://en.wikisource.org/w/api.php", action="parse", page=page, prop="text",
                     format="json", formatversion=2).json()
        body = data["parse"]["text"].split('class="licenseContainer', 1)[0]  # license ends the page
        body = re.sub(r'<sup[^>]*class="[^"]*reference.*?</sup>', "", body, flags=re.DOTALL)
        body = re.sub(r"<math.*?</math>", " [formula] ", body, flags=re.DOTALL)
        texts += [re.sub(r"(\[formula\][\s,]*)+", "[formula] ", p) for p in paragraphs(body)
                  if not p.startswith(WIKISOURCE_NOTICES)]
    return "\n\n".join(texts)


def gutenberg(book: int, first: str, until: str) -> str:
    text = fetch(GUTENBERG.format(book)).text.replace("\r\n", "\n")
    return reflow(between(text, first, until))


def about_zionism() -> list[dict]:
    """About Zionism (1930), one source per piece. Each of the book's three parts holds
    numbered pieces, "(1)", "(2)", ..., most ending in a year line such as "(1921)"."""
    text = fetch(GUTENBERG.format(ABOUT_ZIONISM)).text.replace("\r\n", "\n")
    text = between(text, "ASSIMILATION AND NATIONALISM", "SELECT BIBLIOGRAPHY")
    pieces = []
    for part in re.split(r"\n\s*(?=ASSIMILATION AND NATIONALISM|THE JEWS AND PALESTINE|JEW AND ARAB)\n?", text):
        heading, _, body = part.strip().partition("\n")
        for number, piece in re.findall(r"\n\s*\((\d{1,2})\)\s*\n(.*?)(?=\n\s*\(\d{1,2}\)\s*\n|\Z)", "\n" + body, re.DOTALL):
            year = re.findall(r"\b(19[0-3]\d)\b", piece)
            pieces.append({"source": "Essay", "title": f"About Zionism: {headline_case(heading.strip())}, piece {number}",
                           "url": GUTENBERG.format(ABOUT_ZIONISM), "year": int(year[-1]) if year else 1930,
                           "text": reflow(re.sub(r"\n\s*\((19\d\d)\)\s*(?=\n|$)", "", piece))})
    return pieces


def web_page(url: str, first: str, last: str) -> str:
    """Paragraphs from the one containing `first` through the last one containing `last`."""
    paras = paragraphs(fetch(url).text)
    start = next(i for i, p in enumerate(paras) if first in p)
    end = max(i for i, p in enumerate(paras) if last in p)
    paras[start] = paras[start][paras[start].index(first):]  # some pages run headings into the text
    return "\n\n".join(paras[start:end + 1])


def tagore() -> str:
    """The 1930 Einstein-Tagore conversation. Each turn is a <section> naming its speaker."""
    page = fetch(TAGORE_URL).text
    turns, current = [], None
    for name, body in re.findall(r'class="talk-name">\s*(.*?)\s*</p>(.*?)</section>', page, re.DOTALL):
        speaker = "Einstein" if "Einstein" in name else clean(name)
        for para in paragraphs(body):
            turns.append(para if speaker == current else f"{speaker}: {para}")
            current = speaker
    return "\n\n".join(dict.fromkeys(turns))  # the page repeats one paragraph


def cached_text(slug: str, url: str) -> str:
    """Text of a PDF (via pdftotext) or plain-text download, cached in data/raw/."""
    path = CACHE_DIR / f"{slug}.txt"
    if not path.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        response = fetch(url)
        if url.endswith(".pdf"):
            with tempfile.NamedTemporaryFile(suffix=".pdf") as pdf:
                pdf.write(response.content)
                pdf.flush()
                subprocess.run(["pdftotext", pdf.name, str(path)], check=True)
        else:
            path.write_text(response.text)
    return path.read_text()


def pdf_paragraphs(lines: list[str], short: int = 65) -> str:
    """pdftotext output has no blank lines between paragraphs; a line shorter than `short`
    that ends in sentence punctuation is taken as a paragraph's last line."""
    paras, current = [], []
    for line in lines:
        line = line.strip()
        if not line or line.isdigit():  # page numbers
            continue
        current.append(line)
        if len(line) < short and line[-1] in '.?!:"\'':
            paras.append(re.sub(r"-\s+(?=[a-z])", "", " ".join(current)))
            current = []
    if current:
        paras.append(" ".join(current))
    return "\n\n".join(paras)


def proquest_lines(path: Path) -> list[str]:
    text = subprocess.run(["pdftotext", str(path), "-"], check=True, capture_output=True, text=True).stdout
    return [line.strip() for line in text.splitlines() if not line.strip().startswith(PROQUEST_HEADERS)]


def proquest_text(lines: list[str]) -> str:
    """Paragraphs from ProQuest printout lines (~125 characters wide), with the book's
    all-caps opening words ("IT IS RIGHT IN principle") put in sentence case."""
    text = pdf_paragraphs(lines, short=100)

    def sentence_case(match: re.Match) -> str:
        words = match.group(1).split()
        if words[0] == "DEAR":  # a letter's salutation: "DEAR PROFESSOR FREUD," -> "Dear Professor Freud,"
            return " ".join(w.capitalize() for w in words) + " "
        # Keep "I" and proper nouns (words the essay capitalizes mid-sentence) capitalized.
        cased = [w if w == "I" else w.capitalize() if i == 0 or re.search(
                     rf"[a-z,] {re.escape(w.strip(',.').capitalize())}\b", text) else w.lower()
                 for i, w in enumerate(words)]
        return " ".join(cased) + " "

    return re.sub(r"^((?:[A-Z][A-Z’'—,.-]*\s+)+)(?=[“\"‘']?[A-Z]?[a-z])", sentence_case, text)


def normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("æ", "ae"))


def find_heading(lines: list[str], title: str, start: int) -> tuple[int, int]:
    """(heading line, first body line) of the next heading matching `title` at or after
    `start`. Headings may differ in case or wrap onto two lines."""
    target = normalized(title)
    for i in range(start, len(lines)):
        if normalized(lines[i]) == target:
            return i, i + 1
        if i + 1 < len(lines) and lines[i] and normalized(lines[i] + lines[i + 1]) == target:
            return i, i + 2
        if title in HEADLESS_ESSAYS and normalized(lines[i]).startswith(target):
            return i, i
    raise ValueError(f"heading not found: {title}")


def world_as_i_see_it() -> list[dict]:
    """The World As I See It, one source per essay, split using the book's own table of
    contents (editor's prefaces and introduction skipped)."""
    lines = proquest_lines(PROQUEST_BOOK)
    toc_start = lines.index("Contents") + 1
    toc_end = [i for i, line in enumerate(lines) if line == "Preface to the Original Edition"][1]
    toc = [line for line in lines[toc_start:toc_end] if line]
    parts = {re.sub(r"^[IV]+\s+", "", t) for t in toc if re.match(r"[IV]+\s", t)} | {"I", "II", "III", "IV"}
    titles = [t for t in toc if not re.match(r"[IV]+\s", t) and not t.startswith(("Preface", "Introduction"))]
    position = max(i for i, line in enumerate(lines) if line == "Introduction to the Abridged Edition")
    spans = []
    for title in titles:  # titles appear in order, so search forward from the last one
        heading, body = find_heading(lines, title, position + 1)
        spans.append((title, heading, body))
        position = heading
    essays = []
    for (title, _, body), next_heading in zip(spans, [h for _, h, _ in spans[1:]] + [len(lines)]):
        text_lines = [line for line in lines[body:next_heading] if line not in parts]
        essays.append({"source": "Essay", "title": f"The World As I See It: {title.replace('Æ', 'æ')}",
                       "url": PROQUEST_CITATION, "year": 1934, "text": proquest_text(text_lines)})
    return essays


def proquest_essays() -> list[dict]:
    """Essays printed one per file. Each file starts with a numbered heading ("7. Science
    and Civilization") and may run onto the next essay's heading, where it's cut."""
    essays = []
    for path in sorted(PROQUEST_ESSAYS_DIR.glob("essay_*.pdf")):
        named = re.fullmatch(r"essay_\d+_(.+)_(\d{4})\.pdf", path.name)
        title, year = headline_case(named.group(1).replace("_", " ")), int(named.group(2))
        lines = proquest_lines(path)
        headings = [i for i, line in enumerate(lines) if re.match(r"\d+\.\s+[A-Z]", line)]
        body = lines[headings[0] + 1:headings[1] if len(headings) > 1 else len(lines)]
        essays.append({"source": "Essay", "title": title, "url": PROQUEST_CITATION, "year": year,
                       "text": proquest_text(body)})
    return essays


def book_chapter_lines(path: Path) -> list[str]:
    """Lines of a typeset book chapter: page breaks, running heads, and page numbers
    removed, and lines broken by hyphenation rejoined. A hyphen followed by a soft hyphen
    is a real hyphen ("Hamburg-style"); a bare soft hyphen is a line-wrap break."""
    text = subprocess.run(["pdftotext", str(path), "-"], check=True, capture_output=True, text=True).stdout
    text = text.replace("\f", "").replace("-\u00ad\n", "-").replace("\u00ad\n", "").replace("\u00ad", "")
    return [line.strip() for line in text.splitlines() if not RUNNING_HEAD.fullmatch(line.strip())]


def strip_footnote_numbers(text: str) -> str:
    """Remove superscript note numbers that pdftotext glues to words: "station.2", "appeared,5"."""
    letter = r"[^\W\d_]"  # any Unicode letter ("Marić135")
    return re.sub(rf"(?<={letter})\d{{1,3}}\b|(?<=[.;!?)\]’”])\d{{1,3}}\b|(?<={letter},)\d{{1,3}}\b", "", text)


def travel_diary() -> str:
    """The 1925 diary, one paragraph per dated entry ("5 March.", "8.") or paragraph within it."""
    lines = book_chapter_lines(TRAVEL_DIARIES_DIR / "diary.pdf")
    lines = [line for line in lines[lines.index("5 March."):] if line]
    paras, current = [], []
    for line in lines:
        if re.fullmatch(r"\d{1,2}\.( [A-Z][a-z]+\.)?", line) and current:  # a new dated entry
            paras.append(" ".join(current))
            current = []
        current.append(line)
        if len(line) < 55 and line[-1] in '.?!:"”' and not re.fullmatch(r"\d{1,2}\.( [A-Z][a-z]+\.)?", line):
            paras.append(" ".join(current))
            current = []
    if current:
        paras.append(" ".join(current))
    return strip_footnote_numbers("\n\n".join(paras))


def travel_diary_texts() -> list[dict]:
    """His letters and statements from the book's "Additional Texts", one source each.
    Texts headed "From ..." are letters to him and are skipped."""
    lines = book_chapter_lines(TRAVEL_DIARIES_DIR / "additional_texts.pdf")
    starts = [i for i, line in enumerate(lines) if re.match(r"TEXT \d+\. ", line)]
    texts = []
    for start, end in zip(starts, starts[1:] + [len(lines)]):
        heading, body = lines[start], lines[start + 1:end]
        if body and body[0][:1].islower():  # heading wrapped onto a second line
            heading, body = heading + " " + body[0], body[1:]
        number, title = re.match(r"TEXT (\d+)\. (.+)", strip_footnote_numbers(heading)).groups()
        if title.startswith("From "):
            continue
        kind = ("Letter" if title.startswith("To ") else "Speech" if "Address" in title
                else "Essay" if title.startswith("“") else "Statement")
        year = re.search(r"\b(192[3-5])\b", " ".join(body[:3]))
        texts.append({"source": kind, "title": f"South America trip, text {number}: {title}",
                      "url": TRAVEL_DIARIES_CITATION, "year": int(year.group(1)) if year else 1925,
                      "text": strip_footnote_numbers(pdf_paragraphs(body, short=55))})
    return texts


def epub_blocks(epub: Path, chapter_pattern: str) -> list[tuple[str, str]]:
    """(class, text) for every block element of the chapters whose file names match."""
    blocks = []
    with zipfile.ZipFile(epub) as book:
        for name in sorted(n for n in book.namelist() if re.search(chapter_pattern, n)):
            page = book.read(name).decode()
            for tag, attrs, inner in re.findall(r"<(p|div)([^>]*)>(.*?)</\1>", page[page.find("<body"):], re.DOTALL):
                css = re.search(r'class="([^"]+)"', attrs)
                inner = re.sub(r"</?(span|i|b|em|strong|small|sup|sub|a)\b[^>]*>", "", inner)  # small caps, drop caps
                blocks.append((css.group(1) if css else tag, clean(inner)))
    return blocks


def headline_case(title: str) -> str:
    """"LETTER TO HEINRICH ZANGGER, CA. 10 APRIL 1915" -> "Letter to Heinrich Zangger, ca. 10 April 1915"."""
    words = title.lower().split()
    return " ".join(w if (i and w in SMALL_WORDS) or w in ("ca.", "c.") else w.capitalize()
                    for i, w in enumerate(words))


def einstein_on_politics() -> list[dict]:
    documents, current = [], None
    for css, text in epub_blocks(POLITICS_EPUB, r"chapter\d+\.xhtml$"):
        if css == "sec2":
            title = headline_case(text)
            year = re.findall(r"\b(18[89]\d|19[0-5]\d)\b", text)
            kind = ("Letter" if title.startswith(("Letter", "Open Letter", "Reply", "To ")) else
                    "Interview" if "Interview" in title else "Statement" if title.startswith("Statement") else
                    "Speech" if re.search(r"Address|Speech|Radio|Broadcast", title) else "Essay")
            current = {"source": kind, "title": f"Einstein on Politics: {title}", "url": POLITICS_CITATION,
                       "year": int(year[-1]) if year else None, "paras": []}
            documents.append(current)
        elif css in POLITICS_EDITORIAL:
            current = None
        elif current is not None and css != "sec3" and text:
            current["paras"].append(text)
    return [{**{k: v for k, v in d.items() if k != "paras"}, "text": "\n\n".join(d["paras"])} for d in documents]


def human_side() -> list[dict]:
    """One source per section. His excerpts are the text; the editors' lead-ins are kept as
    bracketed notes because they say who wrote each excerpt, to whom, and when."""
    sections, current, chapter = [], [], 0
    blocks = epub_blocks(HUMAN_SIDE_EPUB, r"_chap_(0\d|1[0-3])\.xhtml$")  # chap_14 is the German originals
    for css, text in blocks + [("rule", "")]:
        if css == "chap":
            chapter += 1
        if css in ("rule", "chap") and any(c.startswith("blocki") or c == "top" for c, _ in current):
            sections.append((chapter if css == "rule" else chapter - 1, current))
        if css in ("rule", "chap"):
            current = []
        if css == "rule" or not text or css in ("image", "note"):
            continue
        if css == "chap":
            text = re.sub(r"^([A-Z]) (?=[A-Z]+\b)", r"\1", text)  # drop cap split from its word: "I N a"
        current.append((css, text))
    items, counts = [], Counter()
    for chapter, section in sections:
        counts[chapter] += 1
        def note(t: str) -> str:  # editors' notes, minus sentences about events after his death
            kept = [x for x in re.split(r"(?<=[.!?])\s+", t) if not POST_CUTOFF_YEAR.search(x) and not DEATH_REFERENCE.search(x)
                    and "Estate of Albert Einstein" not in x]
            return f"[Editors' note: {' '.join(kept)}]" if kept else ""
        text = "\n\n".join(p for p in (t if c.startswith("blocki") or c == "top" else note(t) for c, t in section) if p)
        quoted = "\n".join(t for c, t in section if c.startswith("blocki") or c == "top")
        lifetime_year = r"\b(18[89]\d|19[0-4]\d|195[0-5])\b"
        year = re.search(lifetime_year, quoted) or re.search(lifetime_year, text)
        items.append({"source": "Letter", "title": f"The Human Side, chapter {chapter}, item {counts[chapter]}",
                      "url": HUMAN_SIDE_CITATION, "year": int(year.group(1)) if year else None, "text": text})
    return items


def local_transcript(file: str, first: str, last: str) -> str:
    """A hand-saved markdown transcript whose speaker labels ("**Interviewer:**") sit on their
    own lines. Each label is attached to the paragraph after it; stage directions dropped."""
    lines = markdown_lines((TRANSCRIPTS_DIR / file).read_text())
    start = next(i for i, line in enumerate(lines) if first in line)
    end = max(i for i, line in enumerate(lines) if last in line)
    paras, speaker, current = [], None, None
    for line in lines[max(start - 1, 0):end + 1]:  # start - 1 keeps the first speaker label
        line = re.sub(r"^\([^)]*\)\s*", "", line)
        if not line:
            continue
        if line.endswith(":") and len(line) < 40:
            speaker = "Einstein" if "Einstein" in line else line[:-1]
            continue
        paras.append(line if speaker == current else f"{speaker}: {line}")
        current = speaker
    return "\n\n".join(paras)


def narrative_transcript(file: str) -> str:
    """A cleaned narrative transcript: headings ("## Visit 1, 4 February 1950") become their
    own paragraphs; the leading "Source:" line and blockquote marks are dropped."""
    paras = []
    for para in (LIBRARY_DIR / file).read_text().split("\n\n"):
        para = re.sub(r"^#+\s*|^>\s?", "", para.strip(), flags=re.MULTILINE).strip()
        if para and not para.startswith("Source:"):
            paras.append(re.sub(r"\s*\n\s*", " ", para))
    return "\n\n".join(paras)


def einstein_on_peace() -> list[dict]:
    """One source per chapter, with HeinOnline's cover page, running heads, and page numbers removed."""
    files = sorted(EINSTEIN_ON_PEACE_DIR.glob("einstein_on_peace_p*.pdf"))
    pages = [int(re.search(r"p(\d+)", f.name).group(1)) for f in files]
    chapters = []
    for path, first, following in zip(files, pages, pages[1:] + [None]):
        if first not in EINSTEIN_ON_PEACE_CHAPTERS:
            continue
        text = subprocess.run(["pdftotext", str(path), "-"], check=True, capture_output=True, text=True).stdout
        text = text.split("HeinOnline is a product", 1)[1].split("\n", 1)[1].replace("\f", "\n")
        lines = [line for line in text.splitlines()
                 if not re.fullmatch(r"\s*(EINSTEIN\s+ON\s+PEACE.*|[\d\W]{0,6}|.{0,2})\s*", line)]
        paras = []
        for para in reflow("\n".join(lines)).split("\n\n"):
            kept = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", para)
                    if not DEATH_REFERENCE.search(s) and not POST_CUTOFF_YEAR.search(s)]
            if kept:
                paras.append(" ".join(kept))
        paras = [without_post_cutoff_sentences("\n\n".join(paras))]  # post-1955 terms (LIGO, lasers, ...)
        chapters.append({"source": "Narrative",
                         "title": f"Einstein on Peace, pp. {first}–{following - 1}: {EINSTEIN_ON_PEACE_CHAPTERS[first]}",
                         "url": EINSTEIN_ON_PEACE_CITATION, "year": None, "text": "\n\n".join(paras)})
    return chapters


def aip_clip(heading: str) -> str:
    """A recorded clip's transcript: the quotation following the clip's heading in the
    exhibit body (the first occurrence of the heading is the table of contents)."""
    text = re.sub(r"\s+", " ", cached_text("aip_einstein_exhibit", AIP_URL))  # headings wrap
    after = text.index(heading, text.index(heading) + len(heading)) + len(heading)
    opening = text.index('"', after)
    quote = text[opening + 1:text.index('"', opening + 1)]
    return re.sub(r"\s+", " ", re.sub(r"http://www\.aip\.org\S*|Page \d+ of \d+", "", quote)).strip()


def pdf_paper(slug: str, url: str, first: str | None) -> str:
    text = pdf_paragraphs(cached_text(slug, url).splitlines())
    return text[text.index(first):] if first else text


def pdf_text(slug: str, url: str, first: str, last: str) -> str:
    text = cached_text(slug, url)
    start = text.index(first)
    body = text[start:text.index(last, start) + len(last)]
    lines = [line for line in body.splitlines()
             if not re.fullmatch(r"[A-Z][A-Z .,'’-]{8,}|\W*\d{1,3}\W*|.{0,3}", line.strip())]  # heads, page numbers
    return pdf_paragraphs(lines, short=50)


def method_lecture() -> str:
    """The 1933 Herbert Spencer lecture, minus JSTOR's cover page and footers."""
    text = cached_text("method_of_theoretical_physics", METHOD_URL)
    body = "If you " + between(text, "wish to learn from the theoretical physicist",
                               None).split("as solved.")[0] + "as solved."
    lines = [line for line in body.splitlines()
             if "JSTOR" not in line and "content downloaded" not in line and "~" not in line]
    return pdf_paragraphs(lines)


def autobiographical_notes() -> str:
    text = cached_text("autobiographical_notes", AUTOBIO_URL)
    return reflow(between(text, "HERE I sit", None).replace("HERE I sit", "Here I sit", 1))


def markdown_lines(markdown: str) -> list[str]:
    """Turn scraped markdown into plain lines, dropping link-only lines (nav, related
    stories), images, headings, and tables."""
    lines = []
    for line in markdown.splitlines():
        line = line.strip()
        if not line or re.match(r"(-\s*|\d+\.\s*)?!?\[", line) or line.startswith(("#", "|", "×")):
            continue
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"\*|__|(?<!\w)_|_(?!\w)|\\(?=[^\w\s])", "", line).strip()
        if len(line) > 1:
            lines.append(line.replace("’", "'"))
    return lines


def firecrawl_page(slug: str, url: str, first: str | None, last: str | None) -> str:
    path = CACHE_DIR / f"{slug}.md"
    if not path.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["firecrawl", "scrape", url, "--only-main-content", "-o", str(path)],
                       check=True, capture_output=True)
    lines = markdown_lines(path.read_text())
    if first is None or last is None:
        return "\n\n".join(lines)
    start = next(i for i, line in enumerate(lines) if first in line)
    end = max(i for i, line in enumerate(lines) if last in line)
    # Sidebars like "Most Popular" repeat throughout a page; real lines don't.
    counts = Counter(lines)
    return "\n\n".join(line for line in lines[start:end + 1] if counts[line] < 3)


def source_preference(source: dict) -> int:
    """Lower is better: curated, titled, dated editions first; OCR'd PDFs and clips last."""
    url = source["url"]
    for rank, marker in enumerate([POLITICS_CITATION, HUMAN_SIDE_CITATION, TRAVEL_DIARIES_CITATION,
                                   "wikisource.org", "gutenberg.org", PROQUEST_CITATION]):
        if url == marker or (marker.endswith(".org") and marker in url):
            return rank
    return 7 if url.endswith((".pdf", ".txt")) or source["source"] == "Recording" else 6


def remove_duplicates(sources: list[dict]) -> list[dict]:
    titles = {s["title"] for s in sources}
    dropped = {}
    for drop, keep in TRANSLATION_DUPLICATES.items():
        matches = [t for t in titles if t.startswith(keep)]
        if drop in titles and matches:
            dropped[drop] = f"other translation of '{matches[0]}'"
    words = lambda t: re.findall(r"[a-z']+", t.lower().replace("’", "'"))
    shingles = {s["title"]: {" ".join(w[i:i + 6]) for w in [words(s["text"])] for i in range(len(w) - 6)}
                for s in sources if s["source"] not in REFERENCE_KINDS}
    candidates = [s for s in sources if s["title"] in shingles]
    for i, a in enumerate(candidates):
        for b in candidates[i + 1:]:
            if a["title"] in dropped or b["title"] in dropped:
                continue
            sa, sb = shingles[a["title"]], shingles[b["title"]]
            if not sa or not sb or len(sa & sb) / min(len(sa), len(sb)) < DUPLICATE_OVERLAP:
                continue
            small, large = sorted((a, b), key=lambda s: len(s["text"]))
            if len(large["text"]) >= EXCERPT_RATIO * len(small["text"]):
                dropped[small["title"]] = f"excerpt of '{large['title']}'"
            else:
                worse, better = sorted((a, b), key=lambda s: (source_preference(s), -len(s["text"])), reverse=True)
                dropped[worse["title"]] = f"same text as '{better['title']}'"
    for title, reason in sorted(dropped.items()):
        print(f"DUPLICATE {title[:70]}: {reason[:90]}")
    return [s for s in sources if s["title"] not in dropped]


def main() -> None:
    jobs: list[tuple[str, str, str, int | None, Callable[[], str]]] = [("Wikipedia", title, f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}", None,
             lambda t=title: mediawiki("en.wikipedia.org", t)) for title in WIKIPEDIA]
    jobs.append(("Wikiquote", "Albert Einstein quotes", "https://en.wikiquote.org/wiki/Albert_Einstein",
                 None, lambda: mediawiki("en.wikiquote.org", "Albert Einstein")))
    jobs += [(kind, title, GUTENBERG.format(book), year, lambda b=book, f=first, u=until: gutenberg(b, f, u))
             for book, title, kind, year, first, until in GUTENBERG_TEXTS]
    jobs += [(kind, title, "https://en.wikisource.org/wiki/" + (page if isinstance(page, str) else page[0]).replace(" ", "_"),
              year, lambda p=page: wikisource(p)) for page, title, kind, year in WIKISOURCE]
    jobs += [(kind, title, url, year, lambda u=url, f=first, l=last: web_page(u, f, l))
             for url, title, kind, year, first, last in WEB_PAGES]
    jobs.append(("Conversation", "Conversation with Rabindranath Tagore on the nature of reality",
                 TAGORE_URL, 1930, tagore))
    jobs += [(kind, title, url, year, lambda s=slug, u=url, f=first, l=last: firecrawl_page(s, u, f, l))
             for slug, url, title, kind, year, first, last in FIRECRAWL]
    jobs += [("Recording", title, AIP_URL, year, lambda h=heading: aip_clip(h))
             for heading, title, year in AIP_CLIPS]
    jobs += [("Paper", title, url, year, lambda s=slug, u=url, f=first: pdf_paper(s, u, f))
             for slug, url, title, year, first in PAPER_PDFS]
    jobs += [(kind, title, url, year, lambda s=slug, u=url, f=first, l=last: pdf_text(s, u, f, l))
             for slug, url, title, kind, year, first, last in PDF_TEXTS]
    jobs.append(("Speech", "On the Method of Theoretical Physics (Herbert Spencer Lecture, Oxford)",
                 METHOD_URL, 1933, method_lecture))
    jobs.append(("Book", "Autobiographical Notes", AUTOBIO_URL, 1946, autobiographical_notes))

    sources, failures = [], []
    library = LIBRARY_DIR.is_dir() and any(LIBRARY_DIR.iterdir())  # only on the owner's machine
    if library:
        for file, url, title, kind, year, note in NARRATIVE_TRANSCRIPTS:
            text = narrative_transcript(file)
            print(f"{len(text.split()):>7}  {kind:<12} {title}")
            sources.append({"source": kind, "title": title, "url": url, "year": year, "text": text, "note": note})
        jobs.append(("Diary", "Travel diary: Argentina, Uruguay, Brazil (5 March–11 May 1925)",
                     TRAVEL_DIARIES_CITATION, 1925, travel_diary))
    for file, url, title, kind, year, first, last, note in LOCAL:
        text = local_transcript(file, first, last)
        print(f"{len(text.split()):>7}  {kind:<12} {title}")
        sources.append({"source": kind, "title": title, "url": url, "year": year, "text": text, "note": note})
    loaders = [("About Zionism", about_zionism)]
    if library:
        loaders += [("The World As I See It", world_as_i_see_it), ("Essay printouts", proquest_essays),
                    ("Travel diary letters and statements", travel_diary_texts),
                    ("Einstein on Politics", einstein_on_politics), ("The Human Side", human_side),
                    ("Einstein on Peace", einstein_on_peace)]
    for name, loader in loaders:
        try:
            essays = loader()
            print(f"{sum(len(e['text'].split()) for e in essays):>7}  Essay        {name} ({len(essays)} essays)")
            sources += essays
        except Exception:  # keep going if one loader fails; the traceback says why
            logging.getLogger(__name__).exception("FAILED   %s", name)
            failures.append(name)
    for kind, title, url, year, get_text in jobs:
        try:
            text = get_text()
        except Exception:  # keep going if one site is down; the traceback says why
            logging.getLogger(__name__).exception("FAILED   %s", title)
            failures.append(title)
            continue
        words = len(text.split())
        if words < MIN_WORDS:
            print(f"SKIPPED  {title}: only {words} words")
            continue
        print(f"{words:>7}  {kind:<12} {title}")
        sources.append({"source": kind, "title": title, "url": url, "year": year, "text": text})

    sources = with_licenses(sources)
    if failures and "--force" not in sys.argv:  # don't silently replace the corpus with a smaller one
        print(f"\n{len(failures)} source(s) failed, so nothing was written (rerun with --force to write anyway).")
        return
    if library:  # the full build, licensed text included, stays on this machine (for src.summarize_library)
        full = remove_duplicates(sources)
        FULL_PATH.write_text(json.dumps(full, indent=2, ensure_ascii=False))
        print(f"\nWrote the full build: {len(full)} sources to {FULL_PATH.relative_to(DATA_DIR.parent)}")
    # Deduplicated without the library texts, so an open text is never dropped in favor of a library copy.
    public = public_sources(remove_duplicates([s for s in sources if s["license"] != "library"]),
                            load_json(SUMMARIES_PATH), open_copies())
    for source in sorted(sources, key=lambda s: s["title"]):
        if source["license"] not in PUBLIC_LICENSES | {"library"}:  # copyrighted or unknown
            print(f"LEFT OUT  {source['title'][:80]}: {source['license']}")
    OUT_PATH.write_text(json.dumps(public, indent=2, ensure_ascii=False))
    print(f"Wrote {len(public)} public sources, {sum(len(s['text'].split()) for s in public)} words to "
          f"{OUT_PATH.relative_to(DATA_DIR.parent)}")


def load_json(path: Path) -> list[dict]:
    return json.loads(path.read_text()) if path.exists() else []


def open_copies() -> list[dict]:
    """Open copies of library documents: data/open_copies.json lists them, data/raw/open/ holds their text."""
    copies = []
    for entry in load_json(OPEN_COPIES_PATH):
        if "file" not in entry:  # a library document covered by a source that is already collected
            continue
        text = (OPEN_DIR / entry["file"]).read_text().strip()
        copies.append({"source": entry["kind"], "title": entry["title"], "url": entry["url"], "year": entry["year"],
                       "text": text, "license": entry["license"], "license_basis": entry["license_basis"],
                       "note": entry.get("note", "")})
    return copies


if __name__ == "__main__":
    main()
