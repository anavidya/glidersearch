"""Search vocabulary: which words point at which NVS parameter group.

Almost all of it is generated from the NERC Vocabulary Server at harvest time
(`build_terms`). For each P02 group in the index, NVS supplies:
  * S27 chemical-entity labels of its P01 terms   -> "nitrate", "oxygen", "chlorophyll-a"
  * S06 property labels of its P01 terms          -> "temperature", "practical salinity", "pH"
  * the group's own label, as a phrase            -> "optical backscatter", "currents"
  * C67 group labels                               -> "nutrients", "pigments"

The only hand-written parts are below, each marked as ours and kept short:
OVERRIDE_ADD (informal words NVS will never hold), OVERRIDE_BLOCK (NVS-true but
misleading for search), NOTES, HOUSEKEEPING, and an offline fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- ours, by hand

# Position, time, attitude and bookkeeping: on every glider, never what anyone searches for.
HOUSEKEEPING = {"P02:AHGT", "P02:ALAT", "P02:AYMD", "P02:HEAD", "P02:TMES", "P02:ENGP", "P02:ACYC"}

# Informal words NVS does not contain. Keys checked against NVS on 2026-12-09.
OVERRIDE_ADD: dict[str, str] = {
    "sst": "P02:TEMP",
    "chl": "P02:CPWC", "chla": "P02:CPWC", "chl-a": "P02:CPWC",
    "o2": "P02:DOXY",
    "no3": "P02:NTRA",
    "cdom": "P02:HMSB", "fdom": "P02:HMSB",
    "par": "P02:VSRW", "light": "P02:VSRW",
    "fluorescence": "P02:FVLT",
}

# True in NVS (particulate nitrogen is filed under suspended material), wrong for search:
# someone typing "nitrogen" means nitrate, not sediment.
OVERRIDE_BLOCK = {"nitrogen", "abundance", "mass concentration",
                  # generic English that would otherwise become stand-alone head words
                  "matter", "material", "potential"}

NOTES: dict[str, str] = {
    "P02:NTRA": "may be recorded as nitrate+nitrite (NO3+NO2)",
    "P02:CPWC": "calibrated pigment concentration; raw fluorometer counts are listed separately",
}

# Used only when NVS has never been reachable (no generated terms in the index).
OFFLINE_TERMS: dict[str, str] = {
    "nitrate": "P02:NTRA", "nutrients": "C67:NUTS", "oxygen": "P02:DOXY", "chlorophyll": "P02:CPWC",
    "temperature": "P02:TEMP", "salinity": "P02:PSAL", "conductivity": "P02:CNDC", "density": "P02:SIGT",
    "backscatter": "P02:OPBS", "organic matter": "P02:HMSB", "irradiance": "P02:VSRW",
}

# ---------------------------------------------------------------- generated from NVS

PRIORITY = {"S27": 4, "S06": 3, "P02": 2, "C67": 1}


@dataclass(frozen=True)
class Term:
    term: str      # lower-case phrase
    key: str       # group, e.g. "P02:NTRA"
    source: str    # S27 | S06 | P02 | C67 | head | override


def _strip(label: str) -> str:
    """'pH (total scale)' -> 'ph'; lower-case, parentheses removed."""
    return re.sub(r"\s+", " ", re.sub(r"\s*\([^)]*\)\s*", " ", label)).strip().lower()


def _p02_phrases(label: str) -> list[str]:
    """'Horizontal velocity of the water column (currents)' -> ['horizontal velocity', 'currents']"""
    aliases = [a.strip().lower() for a in re.findall(r"\(([^)]+)\)", label)]
    core = _strip(label)
    core = re.sub(r"\b(concentration parameters|parameters|concentrations?|measurements)\b", "", core)
    core = re.sub(r"\b(of|in) (the )?(water column|water bodies)\b", "", core)
    core = re.sub(r"^(water body|of)\s+", "", re.sub(r"\s+", " ", core).strip())
    return [p for p in [core, *aliases] if len(p) > 2]


def _is_raw(label: str | None) -> bool:
    return bool(label) and label.lower().startswith("raw ")


def build_terms(members: list[list], labels: dict[str, str]) -> tuple[list[Term], dict[str, str]]:
    """Generate (terms, display names) from NVS answers.

    members: [group key, "S27"|"S06", label, number of P01 terms using it]
    labels:  group key -> preferred label (P02 and C67 groups)
    """
    cand: list[tuple[str, str, str, int, str]] = []        # term, key, source, n, original label
    for key, coll, label, n in members:
        if key in HOUSEKEEPING:
            continue
        t = _strip(label)
        if coll == "S27" and n >= 2 and len(label) < 45:
            cand.append((t, key, "S27", n, label))
        elif coll == "S06" and n >= 5 and len(t.split()) <= 3:
            cand.append((t, key, "S06", n, label))

    # a property used across 3+ groups ("concentration", "raw signal") names none of them
    groups_per: dict[str, set[str]] = {}
    for t, key, *_ in cand:
        groups_per.setdefault(t, set()).add(key)
    generic = {t for t, g in groups_per.items() if len(g) >= 3}
    cand = [c for c in cand if c[0] not in generic]

    for key, label in labels.items():
        if key in HOUSEKEEPING:
            continue
        if key.startswith("C67:"):
            cand.append((label.lower(), key, "C67", 1, label))
        else:
            cand += [(p, key, "P02", 1, p) for p in _p02_phrases(label)]

    def score(c):  # calibrated before raw, then vocabulary priority, then how many P01 terms use it
        return (0 if _is_raw(labels.get(c[1])) else 1, PRIORITY[c[2]], c[3])

    best: dict[str, tuple] = {}
    for c in cand:
        if c[0] in OVERRIDE_BLOCK:
            continue
        if c[0] not in best or score(c) > score(best[c[0]]):
            best[c[0]] = c

    terms = [Term(t, c[1], c[2]) for t, c in best.items()]

    # head words: "backscatter" alone finds "optical backscatter" when only one group ends that way,
    # and only if the word is in that group's own NVS label (so "state" never stands for TCO2)
    heads: dict[str, set[str]] = {}
    for t in list(best):
        words = t.replace(",", " ").split()
        if len(words) > 1:
            heads.setdefault(words[-1], set()).add(best[t][1])
    terms += [Term(w, next(iter(ks)), "head") for w, ks in heads.items()
              if len(ks) == 1 and w not in best and w not in OVERRIDE_BLOCK and len(w) > 3
              and re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", labels.get(next(iter(ks)), "").lower())]

    terms += [Term(t, k, "override") for t, k in OVERRIDE_ADD.items() if t not in best]

    # display names: best chemical name, else the group's own alias, else best property, else phrase
    names: dict[str, str] = {}
    for key, label in labels.items():
        mine = [c for c in best.values() if c[1] == key]

        def pick(*sources):
            rows = sorted((c for c in mine if c[2] in sources), key=lambda c: -c[3])
            if not rows:
                return None
            near_top = [c for c in rows if c[3] >= rows[0][3] / 2]
            return re.sub(r"\s*\([^)]*\)", "", min(near_top, key=lambda c: len(c[4]))[4]).strip()

        aliases = [a for a in re.findall(r"\(([^)]+)\)", label) if a.islower()] if key.startswith("P02:") else []
        phrases = _p02_phrases(label) if key.startswith("P02:") else [label]
        short = phrases[0] if phrases and len(phrases[0].split()) <= 2 else None
        name = (aliases[0] if aliases else None) or short or pick("S27", "S06") or \
            (phrases[0] if phrases else label)
        names[key] = name[:1].upper() + name[1:] if name[:2].islower() else name
    return terms, names


# ---------------------------------------------------------------- sensors

# Words in sensor model names that say nothing about which sensor it is.
SENSOR_STOP = {
    "sensor", "sensors", "glider", "gliders", "data", "logger", "loggers", "navigation", "payload", "scattering",
    "fluorescence", "underwater", "triplet", "puck", "eco", "moored", "profiler", "research", "instruments",
    "oceanography", "centre", "center", "national", "long", "range", "unpumped", "sail", "and", "the", "for",
    "with", "type", "meter", "measurement", "series", "absolute", "transmitter", "scientific", "maritime",
    "water", "temperature", "pressure", "gas", "dissolved", "nutrient", "nitrate", "nitrite", "oxygen", "par",
    # platform words: questions treat these as the platform type, not a sensor
    "slocum", "seaglider", "autosub", "alr", "waveglider",
    # too short to be safe
    "loc",
}


def build_sensor_terms(sensors: list[dict]) -> dict[str, str]:
    """Words a question can use to name a sensor, generated from the harvested sensors.

    term -> the text the sensor filter searches for. Sources: maker names ("aanderaa", "rbr",
    "sea-bird"), NVS L05 instrument types ("ctd", "radiometer"), and distinctive model words
    ("optode", "legato3" / "legato", "gpctd", "flbbcd-slc" / "flbbcd", "lab-on-chip").
    """
    terms: dict[str, str] = {}

    def add(t: str, search: str | None = None):
        t = t.strip().lower()
        if len(t) >= 3 and not t.isdigit() and t not in SENSOR_STOP:
            terms.setdefault(t, search or t)

    maker_words = {w for x in sensors for w in re.split(r"[\s{}()]+", (x.get("maker") or "").lower()) if w}

    for x in sensors:
        maker = re.sub(r"[{}()]", " ", x.get("maker") or "").strip()
        if maker:
            add(maker)
            first = maker.split()[0]
            if len(first) >= 4:
                add(first)
        stype = (x.get("type") or "").strip().lower()
        if stype:
            add(stype)
            if stype.endswith("s"):
                add(stype[:-1], stype[:-1])                 # "radiometer" finds "radiometers"
        for text in (x.get("model"), x.get("name")):
            for tok in re.split(r"[\s{}()\[\],]+", text or ""):
                tok = tok.lower()
                if not tok or tok in SENSOR_STOP or tok in maker_words or tok.isdigit() or len(tok) < 3:
                    continue                                 # makers are added whole, not word by word
                add(tok)
                base = re.sub(r"\d+$", "", tok)            # legato3 -> legato
                if base != tok and len(base) >= 4 and base.isalpha():
                    add(base)
                head = tok.split("-")[0]                     # flbbcd-slc -> flbbcd
                if head != tok and len(head) >= 4 and head.isalnum() and not head.isdigit():
                    add(head)
    return terms


# ---------------------------------------------------------------- matching

@dataclass
class Vocabulary:
    """What the search understands, loaded from the index (or offline defaults)."""

    labels: dict[str, str] = field(default_factory=dict)   # key -> NVS label, groups in the index
    names: dict[str, str] = field(default_factory=dict)    # key -> short display name
    terms: dict[str, str] = field(default_factory=dict)    # term -> key
    sources: dict[str, str] = field(default_factory=dict)  # term -> where it came from
    sensor_terms: dict[str, str] = field(default_factory=dict)   # sensor word -> text the sensor filter uses
    _rx: re.Pattern | None = field(default=None, repr=False)
    _sensor_rx: re.Pattern | None = field(default=None, repr=False)

    def __post_init__(self):
        self._rx = self._compile(self.terms)
        self._sensor_rx = self._compile(self.sensor_terms)

    @staticmethod
    def _compile(words) -> re.Pattern | None:
        words = sorted(words, key=len, reverse=True)   # longest phrase wins
        return re.compile(r"(?<![a-z0-9])(" + "|".join(map(re.escape, words)) + r")(?:e?s)?(?![a-z0-9+-])",
                          re.IGNORECASE) if words else None

    @classmethod
    def offline(cls) -> "Vocabulary":
        terms = {**OFFLINE_TERMS, **OVERRIDE_ADD}
        return cls(terms=terms, sources={t: "offline" for t in terms},
                   names={k: t.capitalize() for t, k in OFFLINE_TERMS.items()})

    def find(self, text: str) -> list[str]:
        """Group keys named in free text, in order, longest phrase first, no duplicates."""
        out: list[str] = []
        for m in (self._rx.finditer(text or "") if self._rx else []):
            key = self.terms[m.group(1).lower()]
            if key not in out:
                out.append(key)
        return out

    def find_sensor(self, text: str) -> str | None:
        """The sensor words in a question, joined ("rbr legato"), or None. Each word must match."""
        hits: list[str] = []
        for m in (self._sensor_rx.finditer(text or "") if self._sensor_rx else []):
            t = self.sensor_terms[m.group(1).lower()]
            if t not in hits:
                hits.append(t)
        return " ".join(hits) or None

    def spans(self, text: str) -> list[tuple[int, int]]:
        """Where parameter and sensor words appear in the text."""
        out = []
        for rx in (self._rx, self._sensor_rx):
            if rx:
                out += [m.span() for m in rx.finditer(text or "")]
        return out

    def close_sensor(self, word: str) -> str | None:
        """A sensor word spelled differently: 'optade' -> 'optode', 'andrea' -> 'aanderaa'."""
        return _close(word, self.sensor_terms, 0.7)

    def close_term(self, word: str) -> str | None:
        """A parameter word spelled differently: 'temprature' -> 'temperature'."""
        return _close(word, self.terms, 0.8)

    def name(self, key: str) -> str:
        return self.names.get(key) or self.labels.get(key) or key

    def searchable(self) -> dict[str, str]:
        """Groups a question can search: in the index, not housekeeping."""
        return {k: v for k, v in (self.labels or {k: self.name(k) for k in set(self.terms.values())}).items()
                if k not in HOUSEKEEPING}

    def terms_for(self, key: str) -> list[dict]:
        return [{"term": t, "source": self.sources.get(t)} for t, k in sorted(self.terms.items()) if k == key]


def _close(word: str, choices, cutoff: float) -> str | None:
    import difflib

    word = word.lower()
    if len(word) < 5 or not choices:
        return None
    hit = difflib.get_close_matches(word, list(choices), n=1, cutoff=cutoff)
    return hit[0] if hit else None


def note_for(key: str) -> str | None:
    return NOTES.get(key)


def normalise_key(value: str) -> str:
    """Accept 'P02:NTRA', 'p02:ntra' or bare 'NTRA' (P02 assumed)."""
    v = value.strip().upper()
    return v if ":" in v else f"P02:{v}"


# ---------------------------------------------------------------- harvest fallback

# When NVS is unreachable during a harvest: P01 label patterns -> the same group keys.
_FALLBACK = (
    ("P02:NTRA", r"^concentration of nitrate"),
    ("C67:NUTS", r"^concentration of (nitrate|nitrite|phosphate|silicate)"),
    ("P02:DOXY", r"^(concentration|saturation) of oxygen"),
    ("P02:CPWC", r"^concentration of chlorophyll"),
    ("P02:FVLT", r"^raw signal \(counts\) of instrument output by .*fluorometer"),
    ("P02:TEMP", r"^temperature of the water body"),
    ("P02:PSAL", r"salinity of the water body"),
    ("P02:CNDC", r"^electrical conductivity of the water body"),
    ("P02:SIGT", r"^sigma-t"),
    ("P02:HMSB", r"coloured dissolved organic matter"),
    ("P02:OPBS", r"scattering coefficient"),
    ("P02:VSRW", r"irradiance"),
)
_FALLBACK_RE = [(k, re.compile(p, re.IGNORECASE)) for k, p in _FALLBACK]


def fallback_groups(label: str | None) -> list[tuple[str, str]]:
    if not label:
        return []
    return [(k, k) for k, rx in _FALLBACK_RE if rx.search(label)]
