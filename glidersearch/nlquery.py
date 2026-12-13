"""Turn a scientist's question into a structured, checkable filter.

RuleParser is deterministic and needs no network: dates, NVS-derived parameter terms, regions,
platforms and sensor words, with fuzzy matching for typos. Anything it cannot place becomes free
text, so nothing is silently dropped. It serves /v1/search (the search page and the MCP `ask`
tool). Through the MCP server, Claude reads the question itself and calls /v1/deployments with
structured filters, so this parser is not involved there.

The search itself is an ordinary database query, so every result can be traced to a filter.
"""

from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass, field
from datetime import date

from . import regions, vocab
from .db import Filter
from .vocab import Vocabulary

log = logging.getLogger(__name__)

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
SEASONS = {"spring": (3, 5), "summer": (6, 8), "autumn": (9, 11), "fall": (9, 11)}
PLATFORMS = {
    "slocum": "slocum", "seaglider": "seaglider", "sea glider": "seaglider",
    "alr": "Autosub Long Range", "autosub long range": "Autosub Long Range", "waveglider": "waveglider",
    "wave glider": "waveglider",
}


@dataclass
class ParsedQuery:
    question: str
    start: date | None = None
    end: date | None = None
    region: str | None = None                 # region key as asked
    concepts: list[str] = field(default_factory=list)
    platform_types: list[str] = field(default_factory=list)
    sensor: str | None = None                 # sensor words, e.g. "rbr legato"; every word must match
    text: list[str] = field(default_factory=list)    # free-text words: campaign / project / summary
    notes: list[str] = field(default_factory=list)   # assumptions made, shown to the user
    parser: str = "rules"

    def to_filter(self) -> Filter:
        return Filter(start=self.start, end=self.end, region_keys=expand_region(self.region),
                      concepts=list(self.concepts), platform_types=list(self.platform_types), sensor=self.sensor,
                      text=list(self.text))

    def describe(self, vocabulary: Vocabulary | None = None) -> dict:
        r = regions.BY_KEY.get(self.region) if self.region else None
        return {
            "time": {"from": self.start.isoformat() if self.start else None,
                     "to": self.end.isoformat() if self.end else None},
            "region": {"key": r.key, "name": r.name} if r else None,
            "parameters": [{"key": c, "name": vocabulary.name(c) if vocabulary else c,
                            "nvs_label": vocabulary.labels.get(c) if vocabulary else None,
                            "note": vocab.note_for(c)}
                           for c in self.concepts],
            "platform_types": self.platform_types,
            "sensor": self.sensor,
            "text": self.text,
            "notes": self.notes,
            "parser": self.parser,
        }


def expand_region(key: str | None) -> list[str]:
    """A region and every smaller region inside it: 'Mediterranean' includes the Ligurian Sea."""
    if not key or key not in regions.BY_KEY:
        return []
    outer = regions.BY_KEY[key]
    return [r.key for r in regions.REGIONS if r.key == key or outer.contains(r)]


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


_MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))


@dataclass
class TimeMatch:
    start: date | None
    end: date | None
    span: tuple[int, int]          # the characters of the question that were used
    note: str | None = None        # an assumption worth telling the user, e.g. the year


def _day(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


_ORD = r"(?:st|nd|rd|th)?"


def find_time(text: str, today: date) -> TimeMatch | None:
    """The date window in a question, and which part of the question said it."""
    t = text.lower()

    def hit(m, a, b, note=None):
        return TimeMatch(a, b, m.span(), note)

    # "dec 1st to 31st", "dec1st and 31st", "1 dec to 15 jan", "dec 1 - dec 31 2025"  (day level)
    m = re.search(rf"\b({_MONTH_RE})\.?\s*(\d{{1,2}}){_ORD}\b(?:\s*(?:-|–|to|and|until|through)\s*"
                  rf"(?:({_MONTH_RE})\.?\s*)?(\d{{1,2}}){_ORD}\b)?(?:,?\s+(\d{{4}}))?", t)
    m2 = re.search(rf"\b(\d{{1,2}}){_ORD}\s*(?:({_MONTH_RE})\.?\s*)?(?:-|–|to|and|until|through)\s*"
                   rf"(\d{{1,2}}){_ORD}\s+({_MONTH_RE})\b(?:,?\s+(\d{{4}}))?", t)
    if m2 and (not m or m2.start() < m.start()):
        d1, mo1, d2, mo2, y = int(m2[1]), MONTHS[m2[2] or m2[4]], int(m2[3]), MONTHS[m2[4]], m2[5]
        m = None
    elif m:
        mo1, d1, mo2, d2, y = MONTHS[m[1]], int(m[2]), MONTHS[m[3] or m[1]], int(m[4] or m[2]), m[5]
    if m or m2:
        note = None
        if y:
            y2 = int(y)
            y1 = y2 if (mo1, d1) <= (mo2, d2) else y2 - 1
        else:   # no year: the most recent such window that has already started
            y1 = today.year if (mo1, d1) <= (today.month, today.day) else today.year - 1
            y2 = y1 if (mo1, d1) <= (mo2, d2) else y1 + 1
            note = f"no year given, assumed {y1}" + (f"/{y2}" if y2 != y1 else "")
        return TimeMatch(_day(y1, mo1, d1), _day(y2, mo2, d2), (m or m2).span(), note)

    # "between march and may 2024", "from oct 2025 to jan 2026", "oct-dec 2025"
    m = re.search(rf"\b({_MONTH_RE})\.?\s*(\d{{4}})?\s*(?:-|–|to|and|until|through)\s*({_MONTH_RE})\.?\s*(\d{{4}})", t)
    if m:
        m1, y1, m2_, y2 = MONTHS[m[1]], m[2], MONTHS[m[3]], int(m[4])
        y1 = int(y1) if y1 else (y2 if m1 <= m2_ else y2 - 1)
        return hit(m, date(y1, m1, 1), _month_end(y2, m2_))

    # "december 2025", "dec 2025"
    m = re.search(rf"\b({_MONTH_RE})\.?\s+(\d{{4}})\b", t)
    if m:
        y, mo = int(m[2]), MONTHS[m[1]]
        return hit(m, date(y, mo, 1), _month_end(y, mo))

    # "summer 2024", "winter 2025" (winter = Dec of that year to Feb of the next)
    m = re.search(r"\b(spring|summer|autumn|fall|winter)\s+(\d{4})\b", t)
    if m:
        y = int(m[2])
        if m[1] == "winter":
            return hit(m, date(y, 12, 1), _month_end(y + 1, 2))
        a, b = SEASONS[m[1]]
        return hit(m, date(y, a, 1), _month_end(y, b))

    # "between 2019 and 2021", "2019-2021"
    m = re.search(r"\b(\d{4})\s*(?:-|–|to|and)\s*(\d{4})\b", t)
    if m:
        return hit(m, date(int(m[1]), 1, 1), date(int(m[2]), 12, 31))

    m = re.search(r"\bthis year\b", t)
    if m:
        return hit(m, date(today.year, 1, 1), date(today.year, 12, 31))
    m = re.search(r"\blast year\b", t)
    if m:
        return hit(m, date(today.year - 1, 1, 1), date(today.year - 1, 12, 31))
    m = re.search(r"\b(currently|right now|now|active)\b", t)
    if m:
        return hit(m, today, today)

    # open-ended: "since 2020", "after 2019", "before 2018"
    m = re.search(r"\b(since|after|from)\s+(19[89]\d|20\d\d)\b", t)
    if m:
        y = int(m[2])
        return hit(m, date(y + 1, 1, 1) if m[1] == "after" else date(y, 1, 1), None)
    m = re.search(r"\b(before|until|up to)\s+(19[89]\d|20\d\d)\b", t)
    if m:
        return hit(m, None, date(int(m[2]) - 1, 12, 31))

    # a bare month, no year: the most recent one that has started
    m = re.search(rf"\b(?:in|during)\s+({_MONTH_RE})\b(?!\.?\s*\d)", t)
    if m:
        mo = MONTHS[m[1]]
        y = today.year if mo <= today.month else today.year - 1
        return hit(m, date(y, mo, 1), _month_end(y, mo), f"no year given, assumed {y}")

    m = re.search(r"\b(19[89]\d|20\d\d)\b", t)
    if m:
        y = int(m[1])
        return hit(m, date(y, 1, 1), date(y, 12, 31))
    return None


def parse_time(text: str, today: date) -> tuple[date | None, date | None]:
    tm = find_time(text, today)
    return (tm.start, tm.end) if tm else (None, None)


# Words that carry no search condition of their own.
FILLER = set("""
a an the and or of in on at to for from by with without into near off over under between during within
all any every some each me my i we our you your us please show give list find get tell want need see
which what where when who whose how many much that this these those there here it its is are was were be
been being do does did done have has had can could would should will may might must
deployment deployments glider gliders platform platforms data dataset datasets record records
measure measured measures measuring measurement measurements collect collected collecting record recorded
use uses used using using carry carried carrying fitted equipped sensor sensors instrument instruments
also only just like such than then them they their about around across year years month months day days
everything anything something nothing everywhere anywhere available existing known
""".split())


def leftover_words(text: str, spans: list[tuple[int, int]]) -> list[str]:
    """Words of the question not used by any recognised condition, minus filler."""
    chars = list(text)
    for a, b in spans:
        for i in range(a, min(b, len(chars))):
            chars[i] = " "
    words = re.findall(r"[a-z0-9][a-z0-9+\-]*", "".join(chars).lower())
    return [w for w in words if w not in FILLER and not w.isdigit() and len(w) >= 2]


class RuleParser:
    """Deterministic parser. Every part of the question is either understood, matched fuzzily
    (and said so), or kept as free text, so nothing is silently dropped."""

    name = "rules"

    def parse(self, question: str, today: date | None = None, vocabulary: Vocabulary | None = None) -> ParsedQuery:
        today = today or date.today()
        vocabulary = vocabulary or Vocabulary.offline()
        notes: list[str] = []
        spans: list[tuple[int, int]] = []

        tm = find_time(question, today)
        if tm:
            spans.append(tm.span)
            if tm.note:
                notes.append(tm.note)
        found = regions.find_regions(question)
        spans += regions.region_spans(question)
        concepts = vocabulary.find(question)
        sensor_words = (vocabulary.find_sensor(question) or "").split()
        spans += vocabulary.spans(question)
        low = question.lower()
        platforms = []
        for k, v in PLATFORMS.items():
            for m in re.finditer(rf"\b{re.escape(k)}s?\b", low):
                spans.append(m.span())
                if v not in platforms:
                    platforms.append(v)

        # whatever is left: a misspelt sensor or parameter, or free text (project, ship, campaign names)
        text: list[str] = []
        for w in leftover_words(question, spans):
            if (s := vocabulary.close_sensor(w)):
                sensor_words.append(vocabulary.sensor_terms[s])
                notes.append(f"read '{w}' as sensor '{s}'")
            elif (t := vocabulary.close_term(w)):
                key = vocabulary.terms[t]
                if key not in concepts:
                    concepts.append(key)
                notes.append(f"read '{w}' as '{t}'")
            else:
                text.append(w)

        return ParsedQuery(question=question, start=tm.start if tm else None, end=tm.end if tm else None,
                           region=found[0].key if found else None, concepts=concepts,
                           platform_types=sorted(platforms), sensor=" ".join(dict.fromkeys(sensor_words)) or None,
                           text=list(dict.fromkeys(text)), notes=notes, parser=self.name)
