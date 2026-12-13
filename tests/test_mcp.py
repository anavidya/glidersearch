"""The MCP server, exercised through a real MCP client session against the real test API."""

import json

import pytest
from httpx import ASGITransport
from mcp.client.client import Client

from glidersearch.mcp_server import build_server

from .conftest import make_client


@pytest.fixture
async def server(store):
    """The MCP server, talking to the real test API in-process. Each test opens its own client
    session: an MCP session must start and end in the same task."""
    app = make_client()
    async with app.router.lifespan_context(app):
        srv = build_server(api_url="http://test", transport=ASGITransport(app=app))
        yield srv
        await srv._http.aclose()


def data(result):
    """A tool's structured result (falls back to parsing its text content)."""
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


async def test_tools_are_listed_read_only_with_instructions(server):
    async with Client(server) as mcp:
        await _test_tools_are_listed_read_only_with_instructions(mcp)


async def _test_tools_are_listed_read_only_with_instructions(mcp):
    tools = {t.name: t for t in (await mcp.list_tools()).tools}
    assert set(tools) == {"search_deployments", "get_deployment", "list_parameters", "list_regions",
                          "list_sensors", "ask"}
    assert all(t.annotations.read_only_hint for t in tools.values())
    assert "metadata_url" in mcp.instructions and "list_parameters" in mcp.instructions


async def test_search_by_sensor_and_date(server):
    async with Client(server) as mcp:
        await _test_search_by_sensor_and_date(mcp)


async def _test_search_by_sensor_and_date(mcp):
    r = data(await mcp.call_tool("search_deployments", {"sensor": "aanderaa optode", "start": "2020-01-01"}))
    assert r["total"] == 2
    assert [d["id"] for d in r["deployments"]] == [755, 698]
    first = r["deployments"][0]
    assert first["metadata_url"].endswith("DeploymentId=755") and "Oxygen optode 4831" in first["sensors"]


async def test_search_by_nvs_group_region_and_text(server):
    async with Client(server) as mcp:
        await _test_search_by_nvs_group_region_and_text(mcp)


async def _test_search_by_nvs_group_region_and_text(mcp):
    r = data(await mcp.call_tool("search_deployments", {"parameters": ["P02:CPWC"], "region": "north_sea",
                                                         "start": "2024-01-01", "end": "2024-12-31"}))
    assert {d["id"] for d in r["deployments"]} == {631, 644}
    r = data(await mcp.call_tool("search_deployments", {"text": ["FMRI"]}))
    assert [d["id"] for d in r["deployments"]] == [755]


async def test_paging_with_cursor(server):
    async with Client(server) as mcp:
        await _test_paging_with_cursor(mcp)


async def _test_paging_with_cursor(mcp):
    page1 = data(await mcp.call_tool("search_deployments", {"limit": 4}))
    page2 = data(await mcp.call_tool("search_deployments", {"limit": 4, "cursor": page1["next_cursor"]}))
    assert page1["total"] == 11 and len(page1["deployments"]) == 4
    assert not {d["id"] for d in page1["deployments"]} & {d["id"] for d in page2["deployments"]}


async def test_get_deployment_has_codes_and_links(server):
    async with Client(server) as mcp:
        await _test_get_deployment_has_codes_and_links(mcp)


async def _test_get_deployment_has_codes_and_links(mcp):
    d = data(await mcp.call_tool("get_deployment", {"deployment_id": 368}))
    optode = next(s for s in d["sensor_details"] if s["serial"] == "286")
    assert optode["l22"] == "TOOL1239" and optode["l22_url"].endswith("/L22/current/TOOL1239/")
    assert any(p["p01"] == "PSALST01" for p in d["parameters"])


async def test_reference_tools(server):
    async with Client(server) as mcp:
        await _test_reference_tools(mcp)


async def _test_reference_tools(mcp):
    params = data(await mcp.call_tool("list_parameters", {}))["parameters"]
    nitrate = next(p for p in params if p["key"] == "P02:NTRA")
    assert nitrate["deployments"] == 1 and "nitrate" in nitrate["words"]
    regions = {r["key"] for r in data(await mcp.call_tool("list_regions", {}))["regions"]}
    assert {"north_sea", "southern_ocean"} <= regions
    sensors = data(await mcp.call_tool("list_sensors", {}))["sensors"]
    assert any(s["l22"] == "TOOL1745" and s["maker"] == "RBR" for s in sensors)


async def test_ask_returns_interpretation_and_nearest(server):
    async with Client(server) as mcp:
        await _test_ask_returns_interpretation_and_nearest(mcp)


async def _test_ask_returns_interpretation_and_nearest(mcp):
    r = data(await mcp.call_tool("ask", {"question": "nitrate in the North Sea in December 2025"}))
    assert r["total"] == 0 and r["interpretation"]["parameters"][0]["key"] == "P02:NTRA"
    assert any(n["deployment_ids"] == [755] for n in r["nearest"])


async def test_bad_input_comes_back_as_an_actionable_error(server):
    async with Client(server) as mcp:
        await _test_bad_input_comes_back_as_an_actionable_error(mcp)


async def _test_bad_input_comes_back_as_an_actionable_error(mcp):
    result = await mcp.call_tool("search_deployments", {"region": "atlantis"})
    assert result.is_error
    text = result.content[0].text
    assert "atlantis" in text and "list_regions" in text


async def test_unreachable_api_is_explained():
    server = build_server(api_url="http://127.0.0.1:9")      # nothing listens on port 9
    async with Client(server) as client:
        result = await client.call_tool("list_regions", {})
    await server._http.aclose()
    assert result.is_error and "Cannot reach the glidersearch API" in result.content[0].text
