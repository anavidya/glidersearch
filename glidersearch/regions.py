"""Sea regions: names people use, rough bounding boxes, and how they nest.

The metadata API has no coordinates, so a deployment's region comes from its
campaign summary ("...in the North Sea..."). Boxes are deliberately coarse:
they are for "is this roughly there?", not for mapping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    key: str
    name: str
    bbox: tuple[float, float, float, float]  # west, south, east, north
    aliases: tuple[str, ...] = ()

    def contains(self, other: "Region", tol: float = 0.5) -> bool:
        w, s, e, n = self.bbox
        ow, os_, oe, on = other.bbox
        return ow >= w - tol and oe <= e + tol and os_ >= s - tol and on <= n + tol

    def distance_deg(self, other: "Region") -> float:
        """Rough gap between two boxes in degrees (0 when they touch or overlap)."""
        w, s, e, n = self.bbox
        ow, os_, oe, on = other.bbox
        dx = max(0.0, ow - e, w - oe)
        dy = max(0.0, os_ - n, s - on)
        return (dx * dx + dy * dy) ** 0.5


# Ordered so that more specific names are tried before broader ones.
REGIONS: tuple[Region, ...] = (
    Region("loch_ness", "Loch Ness", (-4.8, 57.1, -4.3, 57.5), ("loch ness",)),
    Region("ligurian_sea", "Ligurian Sea (off Nice)", (7.0, 43.0, 10.0, 44.5), ("nice, france", "ligurian", "villefranche")),
    Region("faroe_shetland", "Faroe-Shetland Channel", (-8.0, 59.5, -2.0, 62.5), ("faroe-shetland", "faroe shetland")),
    Region("north_sea", "North Sea", (-3.8, 51.0, 9.0, 61.5), ("north sea", "northsea", "jonsis", "orkney")),
    Region("english_channel", "English Channel", (-6.0, 48.5, 2.0, 51.2), ("english channel", "the channel")),
    Region("celtic_sea", "Celtic Sea", (-11.0, 48.5, -5.0, 52.0), ("celtic sea",)),
    Region("irish_sea", "Irish Sea", (-6.5, 52.0, -2.8, 55.0), ("irish sea",)),
    Region("weddell_sea", "Weddell Sea", (-60.0, -78.0, -10.0, -62.0), ("weddell",)),
    Region("scotia_sea", "Scotia Sea / South Georgia", (-60.0, -62.0, -25.0, -50.0), ("south georgia", "scotia sea", "a-68")),
    Region("bay_of_bengal", "Bay of Bengal", (80.0, 5.0, 95.0, 23.0), ("bay of bengal",)),
    Region("labrador_sea", "Labrador Sea", (-64.0, 53.0, -44.0, 66.0), ("labrador",)),
    Region("ne_atlantic", "North East Atlantic", (-30.0, 45.0, 0.0, 65.0),
           ("north east atlantic", "northeast atlantic", "ellett line", "rockall")),
    Region("mediterranean", "Mediterranean Sea", (-6.0, 30.0, 36.0, 46.0), ("mediterranean",)),
    Region("north_atlantic", "North Atlantic", (-80.0, 0.0, 0.0, 70.0), ("north atlantic",)),
    Region("arctic", "Arctic Ocean", (-180.0, 66.0, 180.0, 90.0), ("arctic",)),
    Region("southern_ocean", "Southern Ocean", (-180.0, -80.0, 180.0, -45.0), ("southern ocean", "antarctic")),
    Region("indian_ocean", "Indian Ocean", (20.0, -45.0, 120.0, 25.0), ("indian ocean",)),
    Region("atlantic", "Atlantic Ocean", (-80.0, -60.0, 20.0, 70.0), ("atlantic",)),
)

BY_KEY = {r.key: r for r in REGIONS}


def _pattern(alias: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])", re.IGNORECASE)


_ALIAS_PATTERNS = [(r, _pattern(a)) for r in REGIONS for a in (r.name.lower(), *r.aliases)]


def find_regions(text: str) -> list[Region]:
    """All regions named in a piece of text, most specific first, without ones they imply.

    "North Sea near the JONSIS line East of Orkney" -> [North Sea]
    "Southern Ocean ... South Georgia"              -> [Scotia Sea / South Georgia]
    """
    hits: list[Region] = []
    for region, pat in _ALIAS_PATTERNS:
        if region not in hits and pat.search(text or ""):
            hits.append(region)
    # drop broader regions that only restate a more specific hit
    return [r for r in hits if not any(o is not r and r.contains(o) for o in hits)]


def region_for_summary(summary: str) -> Region | None:
    found = find_regions(summary)
    return found[0] if found else None


def region_spans(text: str) -> list[tuple[int, int]]:
    """Where region names appear in the text (so the parser knows those words are used up)."""
    return [m.span() for _, pat in _ALIAS_PATTERNS for m in pat.finditer(text or "")]
