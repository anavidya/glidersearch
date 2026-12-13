"""MCP server: lets Claude (or any MCP client) search BODC glider deployments.

The server is a thin, read-only client of the glidersearch HTTP API, so it needs no
database access and every call gets the API's caching, validation and rate limits.
Claude does the language understanding; these tools take structured arguments.

Run:   glidersearch-mcp                      (stdio, for Claude Desktop / Claude Code)
       glidersearch-mcp --transport streamable-http --port 8001   (shared, over HTTP)
Config: GS_API_URL (default http://localhost:8000), GS_API_KEY (optional, sent as X-API-Key)
"""

from __future__ import annotations

import argparse
import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

INSTRUCTIONS = """\
Search the British Oceanographic Data Centre (BODC) catalogue of ocean glider and AUV deployments:
which deployment measured what, where, when, and with which sensors. Metadata only: to get data,
give the user each deployment's metadata_url (BODC's page, with download links).

How to use the tools well:
- Use search_deployments with structured arguments. Before guessing keys, call list_parameters
  (NERC Vocabulary Server groups, e.g. P02:NTRA = nitrate, P02:DOXY = dissolved oxygen,
  C67:NUTS = all nutrients), list_regions (e.g. north_sea) or list_sensors (maker, model,
  NVS L22/L05 codes) once and reuse what they return.
- Dates select deployments that were in the water at any time in the window (overlap), not ones
  that started in it. Every parameter listed must have been measured. A region includes the
  smaller regions inside it (southern_ocean includes scotia_sea).
- Regions come from campaign descriptions, not positions; they are approximate.
- dates_are_planned = true means BODC has no actual dates and planned ones were used: say so.
- If nothing matches, widen one condition at a time (dates, region, a parameter) and tell the user
  which condition you relaxed, rather than presenting near-misses as matches.
- For programme, project, ship or glider names (FMRI, AASI, MOGli, "Cheesy"), use the text argument.
- Always link the deployments you mention to their metadata_url.
"""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                            open_world_hint=True)


class ApiError(ToolError):
    """An API error turned into a message Claude can act on. A ToolError, so the SDK passes the
    text to the client (any other exception is reported only as a generic crash)."""


def _compact(d: dict) -> dict[str, Any]:
    """One deployment, small enough to list many of: what Claude needs to answer and to cite."""
    measured = d.get("parameters_measured") or []
    return {
        "id": d["id"],
        "platform": (d.get("platform") or {}).get("name"),
        "platform_type": (d.get("platform") or {}).get("type"),
        "campaign": d.get("campaign"),
        "start_date": d.get("start_date"),
        "end_date": d.get("end_date"),
        "dates_are_planned": d.get("dates_are_planned"),
        "region": (d.get("region") or {}).get("name"),
        "measured": [m.get("name") for m in measured if not str(m.get("key", "")).startswith("C67:")],
        "sensors": d.get("sensors") or [],
        "metadata_url": (d.get("links") or {}).get("metadata"),
    }


def build_server(api_url: str | None = None, api_key: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> MCPServer:
    api_url = (api_url or os.environ.get("GS_API_URL") or "http://localhost:8000").rstrip("/")
    api_key = api_key or os.environ.get("GS_API_KEY")
    headers = {"Accept": "application/json", "User-Agent": "glidersearch-mcp/0.1"}
    if api_key:
        headers["X-API-Key"] = api_key
    http = httpx.AsyncClient(base_url=api_url, headers=headers, timeout=30.0, transport=transport)

    async def get(path: str, params: dict | None = None) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v not in (None, "", [])}
        try:
            r = await http.get(path, params=clean)
        except httpx.HTTPError as exc:
            raise ApiError(f"Cannot reach the glidersearch API at {api_url} ({type(exc).__name__}). "
                           "Check GS_API_URL and that the API is running.") from exc
        if r.status_code == 200:
            return r.json()
        try:
            detail = r.json().get("detail") or r.text
        except ValueError:
            detail = r.text
        hints = {
            422: " Call list_parameters, list_regions or list_sensors for valid values.",
            429: f" Rate limited; retry after {r.headers.get('Retry-After', 'a few')} seconds.",
            503: "",
        }
        raise ApiError(f"{r.status_code}: {detail}{hints.get(r.status_code, '')}")

    server = MCPServer(name="glidersearch", title="BODC glider deployment search",
                       instructions=INSTRUCTIONS, version="0.1.0")

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "Find glider/AUV deployments by structured conditions; all given conditions must hold. "
        "Returns newest first, with a cursor for the next page. "
        "start/end: ISO dates (YYYY-MM-DD); a deployment matches if it was in the water at any time "
        "between them (either may be omitted). region: key from list_regions. parameters: NVS group "
        "keys from list_parameters (e.g. ['P02:NTRA']), all required. platform_types: slocum, "
        "seaglider, 'Autosub Long Range', waveglider. sensor: words in a sensor's maker/model/type "
        "(e.g. 'aanderaa optode', 'rbr legato'). sensor_type: NVS L05 code (e.g. '130' CTD). "
        "sensor_model: NVS L22 code (e.g. 'TOOL1745'). serial: one physical sensor unit. "
        "text: words that must appear in campaign name/project/summary/glider name (e.g. ['FMRI'])."))
    async def search_deployments(start: str | None = None, end: str | None = None, region: str | None = None,
                                 parameters: list[str] | None = None, platform_types: list[str] | None = None,
                                 sensor: str | None = None, sensor_type: str | None = None,
                                 sensor_model: str | None = None, serial: str | None = None,
                                 text: list[str] | None = None, limit: int = 20,
                                 cursor: str | None = None) -> dict[str, Any]:
        body = await get("/v1/deployments", {
            "start": start, "end": end, "region": region, "parameter": parameters or [],
            "platform_type": platform_types or [], "sensor": sensor, "sensor_type": sensor_type,
            "sensor_model": sensor_model, "serial": serial, "text": text or [],
            "limit": max(1, min(limit, 100)), "cursor": cursor})
        return {"total": body["total"], "next_cursor": body["next_cursor"],
                "deployments": [_compact(d) for d in body["items"]]}

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "Everything recorded about one deployment: every parameter (NVS P01 code, OG1 name, label, "
        "unit), every sensor (maker, model, type, serial, NVS L22/L05 codes and links), campaign "
        "summary and the BODC metadata_url."))
    async def get_deployment(deployment_id: int) -> dict[str, Any]:
        d = await get(f"/v1/deployments/{deployment_id}")
        out = _compact(d)
        out.update({
            "project": d.get("project"),
            "active": d.get("active"),
            "platform_model": (d.get("platform") or {}).get("model"),
            "summary": d.get("summary"),
            "parameter_groups": d.get("parameters_measured"),
            "parameters": d.get("parameters"),
            "sensor_details": d.get("sensor_details"),
        })
        return out

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "The parameter groups that can be searched: NERC Vocabulary Server P02 groups (specific, e.g. "
        "P02:NTRA nitrate, P02:CPWC chlorophyll pigment, P02:FVLT raw fluorometer output) and C67 "
        "groups (broad, e.g. C67:NUTS nutrients), with how many deployments measured each and the "
        "everyday words that map to them. Use the keys in search_deployments(parameters=...)."))
    async def list_parameters(include_unmeasured: bool = False) -> dict[str, Any]:
        rows = await get("/v1/parameters", {"indexed_only": "false" if include_unmeasured else "true"})
        return {"parameters": [{"key": p["key"], "name": p["name"], "nvs_label": p["nvs_label"],
                                "deployments": p["deployments"],
                                "words": [t["term"] for t in p.get("terms") or []][:12]} for p in rows]}

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "The region keys search_deployments accepts, with names and rough bounding boxes "
        "[west, south, east, north]. Regions are taken from campaign descriptions, not positions."))
    async def list_regions() -> dict[str, Any]:
        return {"regions": await get("/v1/regions")}

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "Every sensor model used by any deployment: maker, model name, instrument type, NVS L22 "
        "(instrument model) and L05 (device category) codes, and how many deployments and distinct "
        "units used it. Use l22 as sensor_model, l05 as sensor_type, or words as sensor."))
    async def list_sensors() -> dict[str, Any]:
        rows = await get("/v1/sensors")
        return {"sensors": [{k: s.get(k) for k in ("name", "maker", "type", "l22", "l05", "deployments", "units")}
                            for s in rows]}

    @server.tool(annotations=READ_ONLY, structured_output=True, description=(
        "Ask the service's own plain-English search, e.g. 'nitrate in the North Sea in December 2025'. "
        "Returns its one-line answer, how it read the question (check this), matches, and the closest "
        "matches when nothing fits. Prefer search_deployments when you can state the conditions yourself."))
    async def ask(question: str, limit: int = 20) -> dict[str, Any]:
        body = await get("/v1/search", {"q": question, "limit": max(1, min(limit, 50))})
        return {"answer": body["answer"], "interpretation": body["interpretation"], "total": body["total"],
                "deployments": [_compact(d) for d in body["items"]], "nearest": body["nearest"]}

    server._http = http          # kept for closing in tests and on shutdown
    return server


def main() -> None:
    p = argparse.ArgumentParser(prog="glidersearch-mcp", description="MCP server for BODC glider deployment search")
    p.add_argument("--api-url", help="glidersearch API base URL (default: $GS_API_URL or http://localhost:8000)")
    p.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8001)
    args = p.parse_args()
    import logging
    logging.getLogger("httpx").setLevel(logging.WARNING)   # no per-request lines in the client's MCP log
    server = build_server(api_url=args.api_url)
    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
