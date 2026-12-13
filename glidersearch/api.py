"""HTTP API: versioned REST under /v1."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, Field

from . import regions, vocab
from .config import Settings, get_settings
from .db import Filter, Store
from .nlquery import ParsedQuery, RuleParser
from .ratelimit import RateLimiter
from .vocab import Vocabulary
from .service import answer_text, nearest_matches, present, present_full

log = logging.getLogger(__name__)


# ---------- response models (these drive the OpenAPI document) ----------

class PlatformOut(BaseModel):
    name: str | None
    type: str | None
    model: str | None


class RegionOut(BaseModel):
    key: str
    name: str


class MeasuredOut(BaseModel):
    key: str = Field(description="NVS group, e.g. P02:NTRA or C67:NUTS")
    name: str
    nvs_label: str | None


class DeploymentOut(BaseModel):
    id: int
    campaign: str
    project: str | None
    platform: PlatformOut
    start_date: date | None
    end_date: date | None = Field(description="Null only for an active deployment")
    dates_are_planned: bool = Field(description="True when actual start or end dates were missing")
    active: bool
    region: RegionOut | None = Field(description="Derived from the campaign summary; no coordinates in source")
    parameters_measured: list[MeasuredOut]
    sensors: list[str]
    summary: str
    links: dict[str, str]


class ParameterOut(BaseModel):
    p01: str | None
    og1: str | None
    label: str | None
    unit: str | None


class SensorOut(BaseModel):
    model: str | None = Field(description="Model name as in NVS L22")
    name: str | None
    maker: str | None
    type: str | None = Field(description="Instrument type as in NVS L05")
    serial: str | None
    l22: str | None = Field(description="NVS L22 instrument model code")
    l05: str | None = Field(description="NVS L05 device category code")
    l22_url: str | None
    l05_url: str | None


class DeploymentDetail(DeploymentOut):
    parameters: list[ParameterOut]
    sensor_details: list[SensorOut]


class Page(BaseModel):
    items: list[DeploymentOut]
    next_cursor: str | None = Field(description="Pass as ?cursor= for the next page; null on the last page")
    total: int


class NearMatch(BaseModel):
    relaxed: str
    count: int
    deployment_ids: list[int]


class SearchOut(BaseModel):
    question: str
    answer: str
    interpretation: dict
    total: int
    items: list[DeploymentOut]
    nearest: list[NearMatch]


# ---------- index readiness ----------

EMPTY_INDEX = ("The search index is empty: no harvest has been stored yet. "
               "Run `glidersearch harvest` (with Docker: `docker compose run --rm harvest`), then try again.")


class IndexEmpty(Exception):
    """Raised instead of answering from an empty index, where "no results" would be misleading."""

    def __str__(self) -> str:
        return EMPTY_INDEX


async def require_index(app) -> str:
    version = await app.state.store.version()
    if version == "empty":
        raise IndexEmpty()
    return version


# ---------- app wiring ----------

def create_app(settings: Settings | None = None, store: Store | None = None, parser=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.store = store or Store(settings.database_url)
        await app.state.store.open()
        app.state.limiter = RateLimiter()
        app.state.parser = parser or RuleParser()
        yield
        await app.state.store.close()

    app = FastAPI(
        title="Glider deployment search",
        version="1.0.0",
        description="Find the right BODC glider deployment without opening every metadata page. "
                    "Holds metadata only; data downloads stay with BODC.",
        lifespan=lifespan,
    )

    # ----- rate limiting on every request -----
    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        if request.url.path in ("/", "/health", "/ready", "/docs", "/openapi.json", "/redoc") \
                or request.url.path.startswith("/static/"):
            return await call_next(request)
        s: Settings = request.app.state.settings
        client = request.headers.get("x-api-key") or (request.client.host if request.client else "anon")
        client = hashlib.sha256(client.encode()).hexdigest()[:16]   # never store raw keys or IPs
        costly = request.url.path.startswith("/v1/search")
        bucket, limit = ("search", s.search_rate_limit_per_minute) if costly else ("api", s.rate_limit_per_minute)
        decision = request.app.state.limiter.hit(client, bucket, limit)
        if not decision.allowed:
            return problem(429, "Too many requests", f"Limit is {limit} per minute for this endpoint.",
                           headers=decision.headers())
        response = await call_next(request)
        response.headers.update(decision.headers())
        return response

    @app.exception_handler(HTTPException)
    async def http_problem(request: Request, exc: HTTPException):
        return problem(exc.status_code, "Request failed", str(exc.detail))

    @app.exception_handler(IndexEmpty)
    async def index_empty(request: Request, exc: IndexEmpty):
        return problem(503, "Index not ready", EMPTY_INDEX, headers={"Cache-Control": "no-store"})

    # ----- endpoints -----
    @app.get("/health", tags=["ops"])
    async def health(request: Request):
        """Liveness: the process is up. `ready` says whether there is anything to search."""
        version = await request.app.state.store.version()
        return {"status": "ok", "ready": version != "empty", "index_version": version}

    @app.get("/ready", tags=["ops"])
    async def ready(request: Request):
        """Readiness probe: 503 until a harvest has been stored (for load balancers / Kubernetes)."""
        version = await require_index(request.app)
        meta = await request.app.state.store.meta()
        return {"ready": True, "index_version": version, "harvested_at": meta.get("harvested_at"),
                "vocab_source": meta.get("vocab_source")}

    @app.get("/v1/deployments", response_model=Page, tags=["deployments"],
             summary="List deployments matching structured filters")
    async def list_deployments(
        request: Request, response: Response,
        start: Annotated[date | None, Query(description="Window start (deployment must overlap it)")] = None,
        end: Annotated[date | None, Query(description="Window end")] = None,
        region: Annotated[str | None, Query(description="Region key, see /v1/regions")] = None,
        parameter: Annotated[list[str] | None, Query(
            description="NVS group key(s), e.g. P02:NTRA or NTRA; all must match. See /v1/parameters")] = None,
        platform_type: Annotated[list[str] | None, Query()] = None,
        sensor: Annotated[str | None, Query(max_length=100,
            description="Words in the sensor's maker, model or type, e.g. 'rbr legato', 'optode'")] = None,
        sensor_type: Annotated[str | None, Query(max_length=20,
            description="NVS L05 device category code, e.g. 130 (CTD); see /v1/sensors")] = None,
        sensor_model: Annotated[str | None, Query(max_length=20,
            description="NVS L22 instrument model code, e.g. TOOL1745; see /v1/sensors")] = None,
        serial: Annotated[str | None, Query(max_length=50, description="One physical sensor unit")] = None,
        text: Annotated[list[str] | None, Query(max_length=50,
            description="Word(s) that must appear in the campaign, project, summary or glider name, e.g. FMRI")] = None,
        limit: Annotated[int | None, Query(ge=1)] = None,
        cursor: str | None = None,
    ):
        s: Settings = request.app.state.settings
        if region and region not in regions.BY_KEY:
            raise HTTPException(422, f"Unknown region '{region}'. See /v1/regions.")
        parameter = [vocab.normalise_key(p) for p in parameter or []]
        known = await request.app.state.store.groups()
        bad = [p for p in parameter if p not in known]
        if bad:
            raise HTTPException(422, f"Unknown parameter(s) {bad}. See /v1/parameters.")
        from .nlquery import expand_region

        f = Filter(start=start, end=end, region_keys=expand_region(region), concepts=parameter or [],
                   platform_types=platform_type or [], sensor=sensor, sensor_type=sensor_type,
                   sensor_model=sensor_model, serial=serial, text=[w for w in text or [] if w.strip()][:5])
        not_modified = await conditional(request, response)
        if not_modified:
            return not_modified
        store: Store = request.app.state.store
        limit = min(limit or s.page_size_default, s.page_size_max)
        try:
            rows, nxt = await store.search(f, limit=limit, cursor=cursor)
        except (ValueError, json.JSONDecodeError):
            raise HTTPException(400, "Invalid cursor.")
        total = await store.count(f)
        return {"items": [present(r, s.metadata_viewer_url) for r in rows], "next_cursor": nxt, "total": total}

    @app.get("/v1/deployments/{dep_id}", response_model=DeploymentDetail, tags=["deployments"],
             summary="One deployment with its full parameter list")
    async def get_deployment(dep_id: int, request: Request, response: Response):
        not_modified = await conditional(request, response)
        if not_modified:
            return not_modified
        row = await request.app.state.store.get(dep_id)
        if not row:
            raise HTTPException(404, f"No deployment {dep_id}.")
        return present_full(row, request.app.state.settings.metadata_viewer_url)

    @app.get("/v1/search", response_model=SearchOut, tags=["search"],
             summary="Ask in plain English", description="e.g. *nitrate in the North Sea in December 2025*")
    async def search(request: Request,
                     q: Annotated[str, Query(min_length=3, max_length=300)],
                     limit: Annotated[int, Query(ge=1, le=50)] = 20):
        return await run_search(request.app, q, limit)

    @app.get("/v1/sensors", tags=["reference"], summary="Every sensor model in the index")
    async def list_sensors(request: Request, response: Response):
        not_modified = await conditional(request, response)
        if not_modified:
            return not_modified
        from .service import nvs_link

        return [{**r, "l22_url": nvs_link("L22", r["l22"]), "l05_url": nvs_link("L05", r["l05"])}
                for r in await request.app.state.store.sensors()]

    @app.get("/v1/regions", tags=["reference"])
    async def list_regions(response: Response):
        response.headers["Cache-Control"] = "public, max-age=86400"
        return [{"key": r.key, "name": r.name, "bbox": r.bbox} for r in regions.REGIONS]

    @app.get("/v1/parameters", tags=["reference"])
    async def list_parameters(request: Request, response: Response,
                              indexed_only: Annotated[bool, Query(
                                  description="Only groups at least one deployment measured")] = True):
        await require_index(request.app)
        response.headers["Cache-Control"] = f"public, max-age={request.app.state.settings.cache_max_age}"
        voc = await get_vocabulary(request.app)
        groups = await request.app.state.store.groups()
        return [{"key": k, "name": voc.name(k), "nvs_label": g["label"], "nvs_url": nvs_url(k),
                 "deployments": g["deployments"], "terms": voc.terms_for(k), "note": vocab.note_for(k)}
                for k, g in groups.items() if g["deployments"] or not indexed_only]

    # ----- the search page: static files, same origin as the API -----
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(static_dir / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
                                       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                       "base-uri 'none'; form-action 'self'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Cache-Control": "no-cache",
        })

    return app


def nvs_url(key: str) -> str:
    collection, code = key.split(":", 1)
    return f"https://vocab.nerc.ac.uk/collection/{collection}/current/{code}/"


def problem(status: int, title: str, detail: str, headers: dict | None = None) -> JSONResponse:
    """RFC 9457 problem details."""
    return JSONResponse({"type": "about:blank", "title": title, "status": status, "detail": detail},
                        status_code=status, media_type="application/problem+json", headers=headers)


async def conditional(request: Request, response: Response) -> Response | None:
    """ETag = index version + URL. Unchanged index -> 304, no database work."""
    version = await require_index(request.app)
    tag = 'W/"' + hashlib.sha256(f"{version}|{request.url.path}?{request.url.query}".encode()).hexdigest()[:20] + '"'
    max_age = request.app.state.settings.cache_max_age
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": f"public, max-age={max_age}"})
    response.headers["ETag"] = tag
    response.headers["Cache-Control"] = f"public, max-age={max_age}"
    return None


async def get_vocabulary(app: FastAPI) -> Vocabulary:
    """The search vocabulary, reloaded from Postgres only when the index version changes."""
    version = await app.state.store.version()
    cached = getattr(app.state, "vocabulary", None)
    if cached is None or cached[0] != version:
        app.state.vocabulary = (version, await app.state.store.vocabulary())
    return app.state.vocabulary[1]


async def run_search(app: FastAPI, q: str, limit: int) -> dict:
    """Parse, query, and fall back to nearest matches."""
    s: Settings = app.state.settings
    store: Store = app.state.store
    await require_index(app)

    # parsing is CPU work (regexes, fuzzy matching): keep it off the event loop
    voc = await get_vocabulary(app)
    pq: ParsedQuery = await asyncio.to_thread(app.state.parser.parse, q, None, voc)
    f = pq.to_filter()
    rows, _ = await store.search(f, limit=limit)
    total = await store.count(f)
    near = [] if total else await nearest_matches(store, pq, f, vocabulary=voc)
    body = {
        "question": q,
        "answer": answer_text(pq, total, near, voc),
        "interpretation": pq.describe(voc),
        "total": total,
        "items": [present(r, s.metadata_viewer_url) for r in rows],
        "nearest": near,
    }
    return body

