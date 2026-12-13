import json
from urllib.parse import parse_qs

import httpx

from glidersearch.nvs import NVSClient, group_key


def binding(p01, group, label):
    return {"p": {"value": f"http://vocab.nerc.ac.uk/collection/P01/current/{p01}/"},
            "b": {"value": f"http://vocab.nerc.ac.uk/collection/{group.replace(':', '/current/')}/"},
            "bl": {"value": label}}


async def test_one_sparql_query_per_batch_and_parsed_groups():
    queries = []

    def handler(request):
        q = parse_qs(request.content.decode())["query"][0]
        queries.append(q)
        assert request.headers["accept"] == "application/sparql-results+json"
        rows = [binding("NTLOCF01", "P02:NTRA", "Nitrate concentration parameters in the water column"),
                binding("NTLOCF01", "C67:NUTS", "nutrients")]
        return httpx.Response(200, json={"results": {"bindings": [r for r in rows if r["p"]["value"] in q]}})

    client = NVSClient(batch=2, transport=httpx.MockTransport(handler))
    out = await client.broader(["NTLOCF01", "TEMPST01", "PSALST01", "NTLOCF01"])
    assert len(queries) == 2                                   # 3 distinct codes, batch of 2
    assert "<http://vocab.nerc.ac.uk/collection/P01/current/NTLOCF01/>" in queries[0]
    assert out["NTLOCF01"] == [("P02:NTRA", "Nitrate concentration parameters in the water column"),
                               ("C67:NUTS", "nutrients")]
    assert out["TEMPST01"] == []                               # asked, nothing returned


async def test_codes_that_could_break_the_query_are_never_sent():
    sent = []

    def handler(request):
        sent.append(parse_qs(request.content.decode())["query"][0])
        return httpx.Response(200, json={"results": {"bindings": []}})

    client = NVSClient(transport=httpx.MockTransport(handler))
    await client.broader(["TEMPST01", "X> } DROP ALL #", ""])
    assert "DROP" not in sent[0] and "TEMPST01" in sent[0]


def test_group_key():
    assert group_key("http://vocab.nerc.ac.uk/collection/P02/current/NTRA/") == "P02:NTRA"
    assert group_key("http://vocab.nerc.ac.uk/collection/C67/current/NUTS/") == "C67:NUTS"
