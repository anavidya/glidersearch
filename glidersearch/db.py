"""Postgres storage for the metadata index.

One row per deployment. Search uses:
  * a GIN index on `concepts` (what was measured),
  * a GiST index on the `period` date range (when),
  * a plain index on `region_key` (where),
and keyset pagination on (start, id) so deep pages stay fast.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from .harvest import HarvestResult
from .vocab import Vocabulary, build_sensor_terms

SCHEMA = """
CREATE TABLE IF NOT EXISTS deployments (
    id                integer PRIMARY KEY,
    campaign          text NOT NULL,
    project           text,
    summary           text NOT NULL DEFAULT '',
    platform_name     text,
    platform_type     text,
    platform_model    text,
    start_date        date,
    end_date          date,
    dates_are_planned boolean NOT NULL DEFAULT false,
    active            boolean NOT NULL DEFAULT false,
    region_key        text,
    region_name       text,
    sensors           text[] NOT NULL DEFAULT '{}',
    parameters        jsonb NOT NULL DEFAULT '[]',
    concepts          text[] NOT NULL DEFAULT '{}',   -- NVS group keys: P02:NTRA, C67:NUTS ...
    measured          jsonb NOT NULL DEFAULT '[]',    -- [{key, label}] for display
    sort_start        date GENERATED ALWAYS AS (COALESCE(start_date, DATE '0001-01-01')) STORED,
    period            daterange GENERATED ALWAYS AS
                        (daterange(COALESCE(start_date, DATE '0001-01-01'), COALESCE(end_date + 1, 'infinity'::date))) STORED
);
-- upgrade path for indexes created before NVS groups were added
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS measured jsonb NOT NULL DEFAULT '[]';

-- sensors: full details for display, plus search columns
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS sensor_details jsonb NOT NULL DEFAULT '[]';
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS sensor_search text NOT NULL DEFAULT '';   -- maker/model/type, lower-case
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS sensor_serials text[] NOT NULL DEFAULT '{}';
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS sensor_l22 text[] NOT NULL DEFAULT '{}';  -- NVS instrument models
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS sensor_l05 text[] NOT NULL DEFAULT '{}';  -- NVS device categories
CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- free text: words a question names that are not a date, place, parameter or sensor
-- (programmes like FMRI, projects, ship and glider names); generated, so it is always in step
ALTER TABLE deployments ADD COLUMN IF NOT EXISTS text_search text GENERATED ALWAYS AS (lower(
    campaign || ' | ' || coalesce(project, '') || ' | ' || summary || ' | ' || coalesce(platform_name, '')
)) STORED;
CREATE INDEX IF NOT EXISTS deployments_text_trgm ON deployments USING gin (text_search gin_trgm_ops);
-- trigram index: "legato", "optode 4831", even "legatto" find a sensor without an exact name
CREATE INDEX IF NOT EXISTS deployments_sensor_trgm ON deployments USING gin (sensor_search gin_trgm_ops);
CREATE INDEX IF NOT EXISTS deployments_sensor_serials ON deployments USING gin (sensor_serials);
CREATE INDEX IF NOT EXISTS deployments_sensor_l22 ON deployments USING gin (sensor_l22);
CREATE INDEX IF NOT EXISTS deployments_sensor_l05 ON deployments USING gin (sensor_l05);
CREATE INDEX IF NOT EXISTS deployments_concepts_gin ON deployments USING gin (concepts);
CREATE INDEX IF NOT EXISTS deployments_period_gist ON deployments USING gist (period);
CREATE INDEX IF NOT EXISTS deployments_region ON deployments (region_key);
CREATE INDEX IF NOT EXISTS deployments_sort ON deployments (sort_start DESC, id DESC);

-- Every NVS group present in the index, with its label and how many deployments have it.
-- This is the search vocabulary: /v1/parameters, the parser's allowed values, validation.
CREATE TABLE IF NOT EXISTS vocab_groups (
    key         text PRIMARY KEY,
    label       text NOT NULL,
    deployments integer NOT NULL
);
ALTER TABLE vocab_groups ADD COLUMN IF NOT EXISTS name text;

-- Words that point at a group, generated from NVS labels (see vocab.build_terms).
-- source: S27 | S06 | P02 | C67 | head | override
CREATE TABLE IF NOT EXISTS vocab_terms (
    term      text PRIMARY KEY,
    group_key text NOT NULL,
    source    text NOT NULL
);

CREATE TABLE IF NOT EXISTS index_meta (
    key   text PRIMARY KEY,
    value text NOT NULL
);
"""

COLUMN_NAMES = (
    "id", "campaign", "project", "summary", "platform_name", "platform_type", "platform_model", "start_date",
    "end_date", "dates_are_planned", "active", "region_key", "region_name", "sensors", "parameters", "concepts",
    "measured", "sensor_details", "sensor_search", "sensor_serials", "sensor_l22", "sensor_l05",
)
# Composed with psycopg.sql, so identifiers are quoted by the driver and every value stays a bind parameter.
COLUMNS = sql.SQL(", ").join(sql.Identifier(c) for c in COLUMN_NAMES)
SELECT = sql.SQL("SELECT {} FROM deployments").format(COLUMNS)


@dataclass
class Filter:
    start: date | None = None              # window the deployment must overlap
    end: date | None = None
    region_keys: list[str] = field(default_factory=list)   # any of these
    concepts: list[str] = field(default_factory=list)      # all of these
    platform_types: list[str] = field(default_factory=list)
    campaign: str | None = None
    sensor: str | None = None          # free text over maker / model / type, every word must match
    sensor_type: str | None = None     # NVS L05 code, e.g. "130" (CTD)
    sensor_model: str | None = None    # NVS L22 code, e.g. "TOOL1745" (RBR Legato3 CTD)
    serial: str | None = None          # one physical unit
    text: list[str] = field(default_factory=list)   # every word must appear in campaign/project/summary/name

    def cache_key(self) -> str:
        raw = json.dumps(self.__dict__, default=str, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


def sensor_search_text(details: list[dict]) -> str:
    """What the sensor filter searches: maker, model, short name and type of every sensor, lower-case."""
    parts = [x.get(k) for x in details for k in ("maker", "model", "name", "type")]
    return " | ".join(p.lower() for p in parts if p)


def encode_cursor(row: dict) -> str:
    raw = json.dumps([row["start_date"].isoformat() if row["start_date"] else None, row["id"]])
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[date, int]:
    pad = "=" * (-len(cursor) % 4)
    start, dep_id = json.loads(base64.urlsafe_b64decode(cursor + pad))
    return (date.fromisoformat(start) if start else date(1, 1, 1)), int(dep_id)


class Store:
    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 10):
        self.pool = AsyncConnectionPool(dsn, min_size=min_size, max_size=max_size, open=False,
                                        kwargs={"row_factory": dict_row})

    async def open(self) -> None:
        await self.pool.open()
        async with self.pool.connection() as conn:
            await conn.execute(SCHEMA)

    async def close(self) -> None:
        await self.pool.close()

    async def replace_all(self, result: HarvestResult) -> str:
        """Swap in a fresh harvest in one transaction; returns the new index version."""
        deployments = result.deployments
        # the version covers everything search depends on, so a vocabulary change also
        # invalidates ETags and cached answers
        payload = json.dumps({"deployments": [d.to_dict() for d in deployments],
                              "terms": sorted((t.term, t.key, t.source) for t in result.terms),
                              "names": result.names, "labels": result.vocab_labels}, sort_keys=True)
        version = hashlib.sha256(payload.encode()).hexdigest()[:12]
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM deployments")
            await conn.execute("DELETE FROM vocab_groups")
            await conn.execute("DELETE FROM vocab_terms")
            async with conn.cursor() as cur:
                await cur.executemany(
                    sql.SQL("INSERT INTO deployments ({}) VALUES ({})").format(
                        COLUMNS, sql.SQL(", ").join(sql.Placeholder() * len(COLUMN_NAMES))),
                    [(d.id, d.campaign, d.project, d.summary, d.platform_name, d.platform_type, d.platform_model,
                      d.start_date, d.end_date, d.dates_are_planned, d.active, d.region_key, d.region_name,
                      d.sensors, Jsonb([p.__dict__ for p in d.parameters]), d.concepts, Jsonb(d.measured),
                      Jsonb(d.sensor_details), sensor_search_text(d.sensor_details),
                      sorted({x["serial"] for x in d.sensor_details if x["serial"]}),
                      sorted({x["l22"] for x in d.sensor_details if x["l22"]}),
                      sorted({x["l05"] for x in d.sensor_details if x["l05"]}))
                     for d in deployments],
                )
                counts: dict[str, int] = {}
                for d in deployments:
                    for k in d.concepts:
                        counts[k] = counts.get(k, 0) + 1
                # every group a search term can point at, including ones no deployment has yet
                # (so "phosphate" gets an honest "none" with a proper name, not a raw key)
                all_keys = set(counts) | {t.key for t in result.terms}
                await cur.executemany(
                    "INSERT INTO vocab_groups (key, label, deployments, name) VALUES (%s, %s, %s, %s)",
                    [(k, result.vocab_labels.get(k) or result.group_labels.get(k, k), counts.get(k, 0),
                      result.names.get(k)) for k in sorted(all_keys)])
                await cur.executemany(
                    "INSERT INTO vocab_terms (term, group_key, source) VALUES (%s, %s, %s)",
                    [(t.term, t.key, t.source) for t in result.terms])
            await conn.execute(
                "INSERT INTO index_meta (key, value) VALUES ('version', %s), ('harvested_at', now()::text), ('vocab_source', %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (version, result.vocab_source))
        return version

    async def version(self) -> str:
        async with self.pool.connection() as conn:
            row = await (await conn.execute("SELECT value FROM index_meta WHERE key = 'version'")).fetchone()
        return row["value"] if row else "empty"

    async def get(self, dep_id: int) -> dict | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute(SELECT + sql.SQL(" WHERE id = %s"), (dep_id,))
            return await cur.fetchone()

    async def get_many(self, ids: list[int]) -> list[dict]:
        """Rows for several ids in one query, returned in the order asked."""
        if not ids:
            return []
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                SELECT + sql.SQL(" WHERE id = ANY(%s)"), (ids,))).fetchall()
        by_id = {r["id"]: r for r in rows}
        return [by_id[i] for i in ids if i in by_id]

    async def count(self, f: Filter) -> int:
        where, args = self._where(f)
        async with self.pool.connection() as conn:
            row = await (await conn.execute(sql.SQL("SELECT count(*) AS n FROM deployments WHERE ") + where, args)).fetchone()
        return row["n"]

    async def search(self, f: Filter, limit: int = 20, cursor: str | None = None) -> tuple[list[dict], str | None]:
        where, args = self._where(f)
        if cursor:
            c_start, c_id = decode_cursor(cursor)
            where = where + sql.SQL(" AND (sort_start, id) < (%s, %s)")
            args += [c_start, c_id]
        query = SELECT + sql.SQL(" WHERE ") + where + sql.SQL(" ORDER BY sort_start DESC, id DESC LIMIT %s")
        args.append(limit + 1)
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(query, args)).fetchall()
        next_cursor = encode_cursor(rows[limit - 1]) if len(rows) > limit else None
        return rows[:limit], next_cursor

    @staticmethod
    def _where(f: Filter) -> tuple[sql.Composable, list]:
        """WHERE clause from fixed fragments only; user input only ever arrives as bind parameters."""
        where, args = ["TRUE"], []
        if f.start or f.end:
            where.append("period && daterange(%s, %s, '[]')")
            args += [f.start or date(1, 1, 1), f.end or date(9999, 12, 31)]
        if f.region_keys:
            where.append("region_key = ANY(%s)")
            args.append(f.region_keys)
        if f.concepts:
            where.append("concepts @> %s")
            args.append(f.concepts)
        if f.platform_types:
            where.append("lower(platform_type) = ANY(%s)")
            args.append([p.lower() for p in f.platform_types])
        if f.campaign:
            where.append("campaign ILIKE %s")
            args.append(f"%{f.campaign}%")
        for word in (f.sensor or "").lower().split():
            # substring, or close enough to a word in it (pg_trgm word similarity, default 0.6)
            where.append("(sensor_search ILIKE %s OR %s <%% sensor_search)")
            args += [f"%{word}%", word]
        for word in f.text:
            where.append("text_search ILIKE %s")
            args.append(f"%{word.lower()}%")
        if f.sensor_type:
            where.append("%s = ANY(sensor_l05)")
            args.append(f.sensor_type)
        if f.sensor_model:
            where.append("%s = ANY(sensor_l22)")
            args.append(f.sensor_model)
        if f.serial:
            where.append("%s = ANY(sensor_serials)")
            args.append(f.serial)
        return sql.SQL(" AND ").join(sql.SQL(w) for w in where), args

    async def groups(self) -> dict[str, dict]:
        """Groups in the index: {key: {"label", "name", "deployments"}}, most common first."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT key, label, name, deployments FROM vocab_groups ORDER BY deployments DESC, key")).fetchall()
        return {r["key"]: {"label": r["label"], "name": r["name"], "deployments": r["deployments"]} for r in rows}

    async def vocabulary(self) -> Vocabulary:
        """What search understands. Offline defaults if NVS terms were never harvested."""
        groups = await self.groups()
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("SELECT term, group_key, source FROM vocab_terms")).fetchall()
        labels = {k: g["label"] for k, g in groups.items()}
        names = {k: g["name"] for k, g in groups.items() if g["name"]}
        sensor_terms = build_sensor_terms(await self.sensors())
        if not rows:
            off = Vocabulary.offline()
            return Vocabulary(labels=labels, names={**off.names, **names}, terms=off.terms, sources=off.sources,
                              sensor_terms=sensor_terms)
        return Vocabulary(labels=labels, names=names, terms={r["term"]: r["group_key"] for r in rows},
                          sources={r["term"]: r["source"] for r in rows}, sensor_terms=sensor_terms)

    async def sensors(self) -> list[dict]:
        """Every sensor model in the index: maker, type, NVS codes, deployment and unit counts."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT x->>'model' AS model, x->>'name' AS name, x->>'maker' AS maker, x->>'type' AS type,
                       x->>'l22' AS l22, x->>'l05' AS l05,
                       count(DISTINCT id) AS deployments, count(DISTINCT x->>'serial') AS units
                FROM deployments, jsonb_array_elements(sensor_details) x
                GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY deployments DESC, name""")).fetchall()
        return rows

    async def meta(self) -> dict[str, str]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("SELECT key, value FROM index_meta")).fetchall()
        return {r["key"]: r["value"] for r in rows}
