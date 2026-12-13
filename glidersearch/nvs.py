"""Look up NERC Vocabulary Server groupings for P01 parameter codes.

Every parameter in the BODC metadata carries a P01 code. In NVS each P01 term is
skos:broader-linked to a P02 "parameter discovery" group (e.g. NTLOCF01 ->
P02:NTRA "Nitrate concentration parameters in the water column") and sometimes
to a coarser C67 group (-> C67:NUTS "nutrients"). Those groups are what the
search indexes, so "what was measured" comes from the vocabulary itself.

One SPARQL query per batch of codes: ~75 codes for the whole catalogue.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

import httpx

P01 = "http://vocab.nerc.ac.uk/collection/P01/current/"

QUERY = """PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?p ?b ?bl WHERE {{
  VALUES ?p {{ {values} }}
  ?p skos:broader ?b . ?b skos:prefLabel ?bl .
  FILTER(CONTAINS(STR(?b), "/P02/") || CONTAINS(STR(?b), "/C67/"))
}}"""

# For each P02 group: the S27 (chemical entity) and S06 (property) labels its P01 terms are built
# from, with how many P01 terms use each. This is where the search terms come from (vocab.build_terms).
# Groups come from the index plus every P02 group NVS links to the OceanGliders OG1 vocabulary,
# so "is this label generic?" is judged across all glider parameters, not just what is indexed.
GLIDER_GROUPS = """{{ VALUES ?g {{ {values} }} }} UNION {{
    ?og skos:inScheme|^skos:member <http://vocab.nerc.ac.uk/collection/OG1/current/> .
    ?x owl:sameAs|^owl:sameAs ?og . ?x skos:broader ?g . FILTER(CONTAINS(STR(?g), "/P02/current/")) }}"""

TERMS_QUERY = """PREFIX skos: <http://www.w3.org/2004/02/skos/core#> PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT ?g ?coll ?l (COUNT(DISTINCT ?p) AS ?n) WHERE {{
  {groups}
  ?p skos:broader ?g . FILTER(CONTAINS(STR(?p), "/P01/current/"))
  ?p skos:broader ?e . ?e skos:prefLabel ?l .
  BIND(IF(CONTAINS(STR(?e), "/S27/"), "S27", IF(CONTAINS(STR(?e), "/S06/"), "S06", "x")) AS ?coll)
  FILTER(?coll != "x" && (LANG(?l) = "" || LANGMATCHES(LANG(?l), "en")))
}} GROUP BY ?g ?coll ?l"""

LABELS_QUERY = """PREFIX skos: <http://www.w3.org/2004/02/skos/core#> PREFIX owl: <http://www.w3.org/2002/07/owl#>
SELECT DISTINCT ?g ?l WHERE {{ {groups} ?g skos:prefLabel ?l .
  FILTER(LANG(?l) = "" || LANGMATCHES(LANG(?l), "en")) }}"""

# BODC's sensor model names are L22 (instrument models) preferred labels, and its instrument types are
# L05 (device categories) labels, so sensors are linked to NVS by exact (case-insensitive) label match.
INSTRUMENTS_QUERY = """PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?t ?c WHERE {{
  VALUES ?t {{ {values} }}
  <http://vocab.nerc.ac.uk/collection/{collection}/current/> skos:member ?c .
  ?c skos:prefLabel ?l . FILTER(LCASE(STR(?l)) = ?t)
}}"""

Groups = dict[str, list[tuple[str, str]]]   # P01 code -> [(group key e.g. "P02:NTRA", label)]
Codes = dict[str, str]                      # lower-case label -> code, e.g. "rbr legato3 ctd" -> "TOOL1745"
TermRows = tuple[list[list], dict[str, str]]  # ([group, "S27"|"S06", label, n], {group: prefLabel})


class VocabSource(Protocol):
    async def broader(self, p01_codes: list[str]) -> Groups: ...
    async def terms(self, group_keys: list[str]) -> TermRows: ...
    async def instruments(self, models: list[str], types: list[str]) -> tuple[Codes, Codes]: ...


def group_uri(key: str) -> str:
    collection, code = key.split(":", 1)
    return f"http://vocab.nerc.ac.uk/collection/{collection}/current/{code}/"


def _valid_key(key: str) -> bool:
    parts = key.split(":")
    return len(parts) == 2 and all(p.isalnum() and len(p) <= 16 for p in parts)


def group_key(uri: str) -> str:
    """http://vocab.nerc.ac.uk/collection/P02/current/NTRA/ -> P02:NTRA"""
    parts = [p for p in uri.rstrip("/").split("/") if p]
    return f"{parts[-3]}:{parts[-1]}"


def _valid_code(code: str) -> bool:
    return code.isalnum() and len(code) <= 16   # P01 codes are 8 alphanumerics; never splice anything else


class NVSClient:
    def __init__(self, endpoint: str = "https://vocab.nerc.ac.uk/sparql/sparql", batch: int = 100,
                 timeout: float = 30.0, transport=None):
        self.endpoint = endpoint
        self.batch = batch
        self._client = httpx.AsyncClient(timeout=timeout, transport=transport,
                                         headers={"User-Agent": "glidersearch/0.1 (metadata index)"})

    async def _select(self, query: str) -> list[dict]:
        r = await self._client.post(self.endpoint, data={"query": query},
                                    headers={"Accept": "application/sparql-results+json"})
        r.raise_for_status()
        return r.json()["results"]["bindings"]

    async def terms(self, group_keys: list[str]) -> TermRows:
        keys = sorted({k for k in group_keys if _valid_key(k)})
        groups = GLIDER_GROUPS.format(values=" ".join(f"<{group_uri(k)}>" for k in keys))
        members = [[group_key(b["g"]["value"]), b["coll"]["value"], b["l"]["value"], int(b["n"]["value"])]
                   for b in await self._select(TERMS_QUERY.format(groups=groups))
                   if "/P02/" in b["g"]["value"]]
        labels = {group_key(b["g"]["value"]): b["l"]["value"]
                  for b in await self._select(LABELS_QUERY.format(groups=groups))}
        return members, labels

    async def instruments(self, models: list[str], types: list[str]) -> tuple[Codes, Codes]:
        """L22 codes for sensor model names, L05 codes for instrument types (exact label match)."""
        async def match(collection: str, labels: list[str]) -> Codes:
            wanted = sorted({lab.lower() for lab in labels if lab})
            out: Codes = {}
            for i in range(0, len(wanted), self.batch):
                values = " ".join(json.dumps(lab) for lab in wanted[i:i + self.batch])   # SPARQL string literals
                for b in await self._select(INSTRUMENTS_QUERY.format(values=values, collection=collection)):
                    out[b["t"]["value"]] = b["c"]["value"].rstrip("/").split("/")[-1]
            return out

        return await match("L22", models), await match("L05", types)

    async def broader(self, p01_codes: list[str]) -> Groups:
        codes = sorted({c for c in p01_codes if c and _valid_code(c)})
        out: Groups = {c: [] for c in codes}
        for i in range(0, len(codes), self.batch):
            values = " ".join(f"<{P01}{c}/>" for c in codes[i:i + self.batch])
            for b in await self._select(QUERY.format(values=values)):
                code = b["p"]["value"].rstrip("/").split("/")[-1]
                out.setdefault(code, []).append((group_key(b["b"]["value"]), b["bl"]["value"]))
        return out

    async def aclose(self) -> None:
        await self._client.aclose()


class FileVocab:
    """Saved NVS answers (tests, offline demos)."""

    def __init__(self, path: str | Path, terms_path: str | Path | None = None,
                 instruments_path: str | Path | None = None):
        self.rows = json.loads(Path(path).read_text())["rows"]
        self.term_doc = json.loads(Path(terms_path).read_text()) if terms_path else {"members": [], "labels": {}}
        self.instr_doc = json.loads(Path(instruments_path).read_text()) if instruments_path else {"L22": {}, "L05": {}}

    async def instruments(self, models: list[str], types: list[str]) -> tuple[Codes, Codes]:
        l22, l05 = self.instr_doc["L22"], self.instr_doc["L05"]
        return ({m.lower(): l22[m.lower()] for m in models if m and m.lower() in l22},
                {t.lower(): l05[t.lower()] for t in types if t and t.lower() in l05})

    async def terms(self, group_keys: list[str]) -> TermRows:
        # the saved answer already covers every glider group, like the live query
        return self.term_doc["members"], self.term_doc["labels"]

    async def broader(self, p01_codes: list[str]) -> Groups:
        wanted = set(p01_codes)
        out: Groups = {c: [] for c in wanted}
        for code, key, label in self.rows:
            if code in wanted:
                out[code].append((key, label))
        return out

    async def aclose(self) -> None:
        return None
