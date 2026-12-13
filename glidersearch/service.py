"""Search logic shared by the REST API and the MCP server."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from . import regions, vocab
from .db import Filter, Store
from .nlquery import ParsedQuery
from .vocab import Vocabulary


def nvs_link(collection: str, code: str | None) -> str | None:
    return f"https://vocab.nerc.ac.uk/collection/{collection}/current/{code}/" if code else None


def present(row: dict, viewer_url: str) -> dict:
    """The public shape of a deployment."""
    return {
        "id": row["id"],
        "campaign": row["campaign"],
        "project": row["project"],
        "platform": {"name": row["platform_name"], "type": row["platform_type"], "model": row["platform_model"]},
        "start_date": row["start_date"].isoformat() if row["start_date"] else None,
        "end_date": row["end_date"].isoformat() if row["end_date"] else None,
        "dates_are_planned": row["dates_are_planned"],
        "active": row["active"],
        "region": {"key": row["region_key"], "name": row["region_name"]} if row["region_key"] else None,
        "parameters_measured": [{"key": m["key"], "name": m.get("name") or m["label"],
                                 "nvs_label": m["label"]} for m in row.get("measured") or []],
        "sensors": row["sensors"],
        "summary": row["summary"],
        "links": {"metadata": viewer_url.format(id=row["id"])},
    }


def present_full(row: dict, viewer_url: str) -> dict:
    out = present(row, viewer_url)
    out["parameters"] = row["parameters"]
    out["sensor_details"] = [{**x, "l22_url": nvs_link("L22", x.get("l22")), "l05_url": nvs_link("L05", x.get("l05"))}
                             for x in row.get("sensor_details") or []]
    return out


async def nearest_matches(store: Store, pq: ParsedQuery, f: Filter, limit: int = 5,
                          vocabulary: Vocabulary | None = None) -> list[dict]:
    """When nothing matches, relax one condition at a time and say which one."""
    tries: list[tuple[str, Filter]] = []

    if f.start or f.end:
        s = (f.start or date(1, 1, 1)) - timedelta(days=90)
        e = (f.end or date(9999, 12, 31)) + timedelta(days=90)
        tries.append(("within 3 months either side of the dates asked", replace(f, start=s, end=e)))
        tries.append(("at any time", replace(f, start=None, end=None)))
    if f.region_keys:
        tries.append(("in any region", replace(f, region_keys=[])))
    for c in f.concepts:
        rest = [x for x in f.concepts if x != c]
        tries.append((f"without requiring {_name(c, vocabulary).lower()}", replace(f, concepts=rest)))
    if f.platform_types:
        tries.append(("on any platform type", replace(f, platform_types=[])))
    if f.sensor:
        tries.append((f"with any sensor, not just '{f.sensor}'", replace(f, sensor=None)))
    if f.text:
        tries.append((f"not requiring the text '{' '.join(f.text)}'", replace(f, text=[])))
    if f.concepts and (f.start or f.end or f.region_keys):
        names = " and ".join(_name(c, vocabulary).lower() for c in f.concepts)
        tries.append((f"measuring {names} at any time or place", Filter(concepts=list(f.concepts))))
    if f.sensor and (f.start or f.end or f.region_keys or f.concepts):
        tries.append((f"with a '{f.sensor}' sensor at any time or place", Filter(sensor=f.sensor)))

    asked = regions.BY_KEY.get(pq.region) if pq.region else None
    out = []
    for why, relaxed in tries:
        rows, _ = await store.search(relaxed, limit=50)
        if not rows:
            continue
        if asked and not relaxed.region_keys:   # closest regions first
            rows.sort(key=lambda r: asked.distance_deg(regions.BY_KEY[r["region_key"]])
                      if r["region_key"] in regions.BY_KEY else 1e9)
        out.append({"relaxed": why, "count": len(rows), "deployment_ids": [r["id"] for r in rows[:limit]]})
    return out


def _day(d) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


def _name(key: str, vocabulary: Vocabulary | None) -> str:
    return vocabulary.name(key) if vocabulary else key


def answer_text(pq: ParsedQuery, total: int, near: list[dict], vocabulary: Vocabulary | None = None) -> str:
    """A one-paragraph plain-English answer, written from the filter and counts only."""
    verbs, where_when = [], []
    if pq.concepts:
        verbs.append("measured " + " and ".join(_name(c, vocabulary).lower() for c in pq.concepts))
    if pq.sensor:
        verbs.append(f"used a sensor matching '{pq.sensor}'")
    if pq.text:
        verbs.append(("mentions " if total == 1 else "mention ") + " and ".join(f"'{w}'" for w in pq.text)
                     + " in " + ("its" if total == 1 else "their") + " campaign details")
    if pq.platform_types:
        where_when.append("on " + " or ".join(pq.platform_types) + " platforms")
    if pq.region:
        where_when.append("in the " + regions.BY_KEY[pq.region].name)
    if pq.start or pq.end:
        where_when.append(
            f"between {_day(pq.start) if pq.start else 'any date'} and {_day(pq.end) if pq.end else 'now'}")
    noun = "deployment" if total == 1 else "deployments"
    if not verbs and not where_when and not pq.platform_types:
        # nothing to search on: say so rather than "Found 305 deployments"
        return (f"Nothing in the question could be used as a search condition, so this is every deployment "
                f"in the index ({total}). Try naming a parameter, place, date, sensor or campaign.")
    asked = " ".join([noun] + ([f"that {' and '.join(verbs)}"] if verbs else []) + where_when)
    if total:
        msg = f"Found {total} {asked}."
    else:
        msg = f"No {asked}."
        if near:
            msg += " Closest: " + "; ".join(f"{n['count']} {n['relaxed']}" for n in near[:3]) + "."
    notes = [n for c in pq.concepts if (n := vocab.note_for(c))]
    if notes:
        msg += " Note: " + "; ".join(notes) + "."
    if pq.notes:
        msg += " Notes: " + "; ".join(pq.notes) + "."
    return msg
