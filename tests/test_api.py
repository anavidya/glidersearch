import pytest
from httpx import ASGITransport, AsyncClient

from .conftest import make_client


async def test_the_example_question_answers_no_and_offers_nearest(client):
    r = await client.get("/v1/search", params={"q": "nitrate in the North Sea in December 2025"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 0
    assert body["answer"].startswith("No deployments that measured nitrate in the North Sea")
    assert "nitrate+nitrite" in body["answer"]
    near = {n["relaxed"]: n["deployment_ids"] for n in body["nearest"]}
    # North Sea gliders that were out that month, but without nitrate
    assert set(near["without requiring nitrate"]) == {708, 698}
    # the one nitrate deployment in the catalogue, off Nice in 2026
    assert near["measuring nitrate at any time or place"] == [755]


async def test_search_answers_are_stable(client):
    q = {"q": "oxygen in the North Sea in 2025"}
    first = await client.get("/v1/search", params=q)
    second = await client.get("/v1/search", params=q)
    assert first.json() == second.json()
    assert [d["id"] for d in first.json()["items"]] == [698]


async def test_planned_only_dates_are_flagged(client):
    r = await client.get("/v1/deployments/698")
    d = r.json()
    assert d["dates_are_planned"] is True
    assert any(p["p01"] == "DOXYAAOP" for p in d["parameters"])
    assert d["links"]["metadata"].endswith("DeploymentId=698")


async def test_structured_filters(client):
    r = await client.get("/v1/deployments", params={"region": "north_sea", "start": "2024-01-01",
                                                    "end": "2024-12-31", "parameter": "CPWC"})
    assert {d["id"] for d in r.json()["items"]} == {631, 644}


async def test_region_includes_sub_regions(client):
    r = await client.get("/v1/deployments", params={"region": "southern_ocean"})
    assert {d["id"] for d in r.json()["items"]} == {553, 554}


async def test_cursor_pagination_walks_every_row_once_newest_first(client):
    seen, cursor = [], None
    while True:
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        body = (await client.get("/v1/deployments", params=params)).json()
        assert body["total"] == 11
        seen += [(d["start_date"], d["id"]) for d in body["items"]]
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 11 == len(set(seen))
    assert seen == sorted(seen, reverse=True)


async def test_bad_input_gets_problem_details(client):
    r = await client.get("/v1/deployments", params={"region": "atlantis"})
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/problem+json")
    assert (await client.get("/v1/deployments", params={"cursor": "garbage"})).status_code == 400
    assert (await client.get("/v1/deployments/99999")).status_code == 404


async def test_etag_gives_304_when_index_unchanged(client):
    first = await client.get("/v1/deployments", params={"region": "north_sea"})
    tag = first.headers["etag"]
    again = await client.get("/v1/deployments", params={"region": "north_sea"}, headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b""
    other = await client.get("/v1/deployments", params={"region": "bay_of_bengal"}, headers={"If-None-Match": tag})
    assert other.status_code == 200


async def test_rate_limit_returns_429_with_retry_after(store):
    app = make_client(search_rate_limit_per_minute=2)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            codes = [(await c.get("/v1/search", params={"q": f"oxygen {y}"})) for y in (2016, 2017, 2018)]
    assert [r.status_code for r in codes] == [200, 200, 429]
    assert codes[0].headers["ratelimit-remaining"] == "1"
    assert int(codes[2].headers["retry-after"]) > 0


async def test_rate_limits_are_per_client(store):
    app = make_client(search_rate_limit_per_minute=1)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            a = await c.get("/v1/search", params={"q": "oxygen 2016"}, headers={"X-API-Key": "alice"})
            b = await c.get("/v1/search", params={"q": "oxygen 2016"}, headers={"X-API-Key": "bob"})
    assert a.status_code == b.status_code == 200


async def test_openapi_documents_v1(client):
    spec = (await client.get("/openapi.json")).json()
    assert {"/v1/deployments", "/v1/deployments/{dep_id}", "/v1/search"} <= set(spec["paths"])


async def test_parameters_come_from_nvs(client):
    params = {p["key"]: p for p in (await client.get("/v1/parameters")).json()}
    assert params["P02:NTRA"]["nvs_label"] == "Nitrate concentration parameters in the water column"
    assert params["P02:NTRA"]["deployments"] == 1
    assert params["P02:NTRA"]["nvs_url"] == "https://vocab.nerc.ac.uk/collection/P02/current/NTRA/"
    assert "P02:AHGT" not in params                       # housekeeping not indexed
    terms = {t["term"]: t["source"] for t in params["P02:NTRA"]["terms"]}
    assert terms["nitrate"] == "S27" and terms["no3"] == "override"


async def test_unknown_parameter_rejected_and_bare_codes_accepted(client):
    assert (await client.get("/v1/deployments", params={"parameter": "P02:XXXX"})).status_code == 422
    r = await client.get("/v1/deployments", params={"parameter": ["DOXY", "p02:temp"]})
    assert {d["id"] for d in r.json()["items"]} == {368, 374, 698, 755}


async def test_measured_shows_nvs_labels(client):
    d = (await client.get("/v1/deployments/755")).json()
    nitrate = next(m for m in d["parameters_measured"] if m["key"] == "P02:NTRA")
    assert nitrate == {"key": "P02:NTRA", "name": "Nitrate",
                       "nvs_label": "Nitrate concentration parameters in the water column"}


async def test_nvs_generated_terms_drive_rule_search(client):
    # "phosphates", "backscatter" (head word) and "chl-a" (override) all resolve
    for q, key in [("backscatter in the Southern Ocean", "P02:OPBS"), ("chl-a in 2021", "P02:CPWC"),
                   ("any nutrients in 2026", "C67:NUTS")]:
        body = (await client.get("/v1/search", params={"q": q})).json()
        assert [p["key"] for p in body["interpretation"]["parameters"]] == [key], q
        assert body["total"] >= 1, q


async def test_groups_with_no_deployments_still_have_names(client):
    body = (await client.get("/v1/search", params={"q": "phosphate in 2026"})).json()
    assert body["total"] == 0
    assert "phosphate" in body["answer"].lower() and "p02:" not in body["answer"].lower()
    listed = {p["key"] for p in (await client.get("/v1/parameters")).json()}
    everything = {p["key"] for p in (await client.get("/v1/parameters", params={"indexed_only": "false"})).json()}
    assert "P02:PHOS" not in listed and "P02:PHOS" in everything


async def test_vocabulary_change_changes_the_version(harvested):
    from dataclasses import replace

    from glidersearch.db import Store

    from .conftest import DSN
    s = Store(DSN)
    await s.open()
    try:
        before = await s.replace_all(harvested)
        changed = await s.replace_all(replace(harvested, names={**harvested.names, "P02:NTRA": "NO3"}))
        assert before != changed
    finally:
        await s.replace_all(harvested)
        await s.close()


async def test_search_page_is_served_with_a_strict_csp(client):
    r = await client.get("/")
    assert r.status_code == 200 and "Glider deployment search" in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    js = await client.get("/static/app.js")
    assert js.status_code == 200 and "innerHTML" not in js.text.replace("never innerHTML", "")
    assert "ratelimit-limit" not in r.headers          # the page itself is not rate limited


@pytest.fixture
async def empty_client(store, monkeypatch):
    app = make_client()
    async with app.router.lifespan_context(app):
        async def empty():
            return "empty"
        monkeypatch.setattr(app.state.store, "version", empty)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c


async def test_empty_index_says_so_instead_of_no_results(empty_client):
    for path, params in [("/v1/search", {"q": "temperature in the north sea"}), ("/v1/deployments", {}),
                         ("/v1/deployments/708", {}), ("/v1/parameters", {}), ("/ready", {})]:
        r = await empty_client.get(path, params=params)
        assert r.status_code == 503, path
        assert "harvest" in r.json()["detail"] and r.headers["cache-control"] == "no-store"
    health = (await empty_client.get("/health")).json()
    assert health["status"] == "ok" and health["ready"] is False


async def test_ready_when_harvested(client):
    r = await client.get("/ready")
    assert r.status_code == 200 and r.json()["vocab_source"] == "nvs"


@pytest.mark.parametrize("params,ids", [
    ({"sensor": "optode"}, {368, 374, 698, 755}),
    ({"sensor": "legatto"}, {644}),                                   # misspelt, trigram match
    ({"sensor": "rbr ctd"}, {644}),                                    # every word must match
    ({"sensor": "aanderaa", "start": "2025-01-01"}, {698, 755}),      # combines with other filters
    ({"sensor_type": "351"}, {368, 374, 698, 755}),                   # NVS L05: dissolved gas sensors
    ({"sensor_model": "TOOL1745"}, {644}),                            # NVS L22: RBR Legato3 CTD
    ({"serial": "286"}, {368}),                                        # one physical unit
])
async def test_sensor_filters(client, params, ids):
    r = await client.get("/v1/deployments", params=params | {"limit": 50})
    assert {d["id"] for d in r.json()["items"]} == ids


async def test_sensors_endpoint_links_to_nvs(client):
    sensors = {s["name"]: s for s in (await client.get("/v1/sensors")).json()}
    gpctd = sensors["SBE Slocum Glider Payload (GPCTD) CTD"]
    assert gpctd["deployments"] == 6 and gpctd["l22"] == "TOOL1492" and gpctd["l05"] == "134"
    assert gpctd["l22_url"] == "https://vocab.nerc.ac.uk/collection/L22/current/TOOL1492/"


async def test_plain_english_sensor_question(client):
    body = (await client.get("/v1/search", params={"q": "Aanderaa optodes since 2020"})).json()
    assert body["interpretation"]["sensor"] == "aanderaa optode"
    assert {d["id"] for d in body["items"]} == {698, 755}
    assert "used a sensor matching 'aanderaa optode'" in body["answer"]


async def test_deployment_detail_has_sensor_details(client):
    d = (await client.get("/v1/deployments/368")).json()
    optode = next(x for x in d["sensor_details"] if x["serial"] == "286")
    assert optode["l22_url"].endswith("/L22/current/TOOL1239/")


async def test_programme_name_found_as_text(client):
    body = (await client.get("/v1/search", params={"q": "All FMRI deployments"})).json()
    assert body["interpretation"]["text"] == ["fmri"]
    assert [d["id"] for d in body["items"]] == [755]
    assert "mentions 'fmri'" in body["answer"]
    r = await client.get("/v1/deployments", params={"text": "FMRI"})
    assert [d["id"] for d in r.json()["items"]] == [755]


async def test_question_with_nothing_to_search_says_so(client):
    body = (await client.get("/v1/search", params={"q": "show me everything"})).json()
    assert body["answer"].startswith("Nothing in the question could be used as a search condition")
    assert body["total"] == 11


async def test_misspelt_question_end_to_end(client):
    q = "give me the deployments which uses andrea optade between dec1st and 31st in north sea"
    body = (await client.get("/v1/search", params={"q": q})).json()
    i = body["interpretation"]
    assert i["sensor"] == "aanderaa optode" and i["region"]["key"] == "north_sea"
    assert body["total"] == 0
    near = {n["relaxed"]: n["deployment_ids"] for n in body["nearest"]}
    assert near["at any time"] == [698]                       # Bottlenose: North Sea, Aanderaa optode
    assert "read 'andrea' as sensor 'aanderaa'" in body["answer"]
