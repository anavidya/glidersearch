# glidersearch

Ask Claude *"which deployments measured nitrate in the North Sea in December 2025?"* and get
the answer in one step, instead of opening every glider deployment's metadata page in the
[BODC deployment catalogue](https://platforms.bodc.ac.uk/deployment-catalogue/).

Two parts: a REST **API** over a small metadata index, and an **MCP server** that
gives Claude (or any MCP client) tools to search it. Claude reads the question; the API runs
an ordinary, testable database query.

It **keeps no data**: only a small metadata index (dates, region, platform, sensors,
parameter codes), harvested from BODC's public metadata API. Every result links back
to BODC's own metadata page and downloads.

```
$ curl 'localhost:8000/v1/search?q=nitrate+in+the+North+Sea+in+December+2025'
{
  "answer": "No deployments that measured nitrate in the North Sea between 2025-12-01 and
             2025-12-31. Closest: 2 without requiring nitrate; 1 measuring nitrate at any
             time or place. Note: may be recorded as nitrate+nitrite (NO3+NO2).",
  "interpretation": {"time": {"from": "2025-12-01", "to": "2025-12-31"},
                     "region": {"key": "north_sea", ...}, "parameters": [{"key": "nitrate", ...}],
                     "parser": "rules"},
  "nearest": [{"relaxed": "without requiring nitrate", "deployment_ids": [708, 698]},
              {"relaxed": "measuring nitrate at any time or place", "deployment_ids": [755]}]
}
```

## How it works

1. **Harvest**: `inventory/campaigns` + `deployments/info/{id}` from
   `api.linked-systems.uk/api/meta/v2/` (303 deployments in about 11 s), normalised into
   one Postgres row each. Contact names and e-mails are dropped.
2. **Interpret**: through the MCP server, Claude turns the question into structured
   filters (time window, region key, NVS parameter keys, platform, sensor) and calls
   `/v1/deployments`; unknown keys are rejected with a hint to look them up. Plain-English
   `/v1/search` (the search page, the MCP `ask` tool) uses a deterministic rule parser.
3. **Search**: an ordinary SQL query (GIN on parameters, GiST on the date range), so every
   result can be traced to the filter shown in `interpretation`.
4. **Explain**: if nothing matches, relax one condition at a time and say which.

**What each deployment measured comes from the NERC Vocabulary Server.** Every
parameter in the metadata has a P01 code; at harvest time one SPARQL query per 100 codes
asks NVS for each code's broader P02 group (e.g. `NTLOCF01` → `P02:NTRA`, nitrate) and
C67 group (→ `C67:NUTS`, nutrients). Those group keys are what the index stores and what
search matches, so:
- raw fluorometer counts (`P02:FVLT`) are kept apart from calibrated chlorophyll (`P02:CPWC`);
- a sensor's own housekeeping (e.g. the nitrate analyser's thermometer, `P02:TMES`) never
  counts as a measurement;
- new sensor types become searchable on the next harvest, with no code change.

**The words a question can use also come from NVS** (`vocab.build_terms`, stored in
`vocab_terms`). For every glider-relevant P02 group, the harvester collects the S27
chemical-entity labels ("nitrate", "chlorophyll-a", "oxygen") and S06 property labels
("temperature", "practical salinity", "pH") of its P01 terms, the group's own label
("optical backscatter", "currents") and C67 labels ("nutrients"). Rules: labels used by
fewer than 2 (S27) or 5 (S06) terms are ignored; a label used by 3+ groups
("concentration", "raw signal") names none; calibrated groups beat raw-output groups; a
single word also matches a phrase ending in it if only one group ends that way and the
word is in that group's label ("backscatter", "conductivity").

Hand-written, and marked as ours in `vocab.py`: 11 informal words NVS will never hold
(sst, chl, o2, par, light, fluorescence...), 6 blocked terms (e.g. "nitrogen", which NVS
files under suspended material), housekeeping groups, two notes, and an offline term list
used only if NVS has never been reachable. `/v1/parameters` shows every term with its
source. If NVS is down during a harvest, P01 labels are mapped to the same keys instead
(`index_meta.vocab_source` records which was used).

**Nothing in a question is silently dropped.** The rule parser records which words each
condition used. Leftover words are tried as misspelt sensor or parameter names ("optade" →
optode, "temprature" → temperature, said so in the answer), and what is still left becomes free
text that must appear in the campaign name, project, summary or glider name (`?text=FMRI`), so
programme, project and ship names work. Dates without a year assume the most recent one and
say so. A question with no usable condition says that instead of "Found 305 deployments".

Known limit: every parameter named is required ("phosphate or nitrate" searches for both).

## Sensors

Every deployment keeps its sensors' maker, model, instrument type and serial number, linked to
NVS: model names are **L22** instrument models (e.g. "RBR Legato3 CTD" = `TOOL1745`) and types
are **L05** device categories (e.g. "dissolved gas sensors" = `351`), matched by exact label.

- `/v1/deployments?sensor=rbr legato` free text over maker/model/type (every word must match;
  a pg_trgm index also catches misspellings like "legatto")
- `?sensor_type=351` (L05), `?sensor_model=TOOL1745` (L22), `?serial=286` (one physical unit:
  every deployment that used it)
- `/v1/sensors` lists every sensor model with maker, type, NVS links and deployment/unit counts
- Plain English: "Aanderaa optodes since 2020", "deployments with an RBR Legato in the North Sea".
  Sensor words (makers, L05 types, distinctive model words) are generated from the harvest.

## Use it from Claude (MCP server)

`glidersearch-mcp` is an MCP server that lets Claude search the catalogue for you: ask in
your own words ("Slocums with an Aanderaa optode in the North Sea last winter, and which ones
also measured chlorophyll?") and Claude calls the tools, reads the results and links each
deployment to its BODC page. It is a read-only client of the HTTP API above.

| Tool | What it does |
|---|---|
| `search_deployments` | structured search: dates (overlap), region, NVS parameter groups, platform, sensor words / L05 type / L22 model / serial, free text (e.g. FMRI); paged |
| `get_deployment` | everything about one deployment: parameters (P01/OG1), sensors (serial, L22/L05), summary, BODC link |
| `list_parameters`, `list_regions`, `list_sensors` | the valid keys, so Claude doesn't guess |
| `ask` | the API's own plain-English search, with its interpretation and nearest matches |

The server tells Claude how the search behaves (date overlap, every parameter required,
regions are approximate, planned dates, link every result) in its MCP instructions.

### Set it up

**1. Start the search API and load the catalogue** (once; the harvest takes about a minute):

```bash
git clone https://github.com/<owner>/glidersearch.git
cd glidersearch
docker compose up -d                              # or: podman compose up -d
docker compose exec api glidersearch harvest      # or: podman compose exec ...
```

Check it at http://localhost:8000/ready (`"ready": true`). Re-run the harvest for newer deployments.

**2. Give the MCP server its own small Python environment** (it needs only two packages):

```bash
python -m venv .venv
.venv/bin/python -m pip install "mcp>=2.3,<3" httpx        # Windows: .venv\Scripts\python
```

**3. Add it to your MCP client.**

Claude Desktop: open `claude_desktop_config.json`
(Windows `%APPDATA%\Claude\`, macOS `~/Library/Application Support/Claude/`), add the
`glidersearch` entry inside `mcpServers`, then fully quit and reopen Claude:

```json
{
  "mcpServers": {
    "glidersearch": {
      "command": "C:\\path\\to\\glidersearch\\.venv\\Scripts\\python.exe",
      "args": ["-m", "glidersearch.mcp_server"],
      "env": {
        "PYTHONPATH": "C:\\path\\to\\glidersearch",
        "GS_API_URL": "http://localhost:8000"
      }
    }
  }
}
```

On macOS/Linux use `/path/to/glidersearch/.venv/bin/python` and `/path/to/glidersearch`.
If the tools don't appear, read `%APPDATA%\Claude\logs\mcp-server-glidersearch.log`.

Claude Code:

```bash
claude mcp add glidersearch \
  --env PYTHONPATH=/path/to/glidersearch --env GS_API_URL=http://localhost:8000 \
  -- /path/to/glidersearch/.venv/bin/python -m glidersearch.mcp_server
```

Any other MCP client (VS Code, Cursor, ...) takes the same command, arguments and environment.

**4. Ask**, for example:

- *Which deployments carried an Aanderaa optode in the North Sea since 2020? Link them.*
- *Gliders that measured nitrate and chlorophyll during December 2025.*
- *List all FMRI deployments with their platforms and sensors.*

**Assistants that only accept a server URL** (web chat apps, Copilot Studio) need the server
hosted over HTTPS: `glidersearch-mcp --transport streamable-http --port 8001` behind a reverse
proxy. Not set up yet.

## Search page

Open **http://localhost:8000/** for a plain search page (no build step, no third-party
code, served by the API with a strict Content-Security-Policy). Ask a question, read the
answer, then remove any condition chip (when / where / measured) to widen the search; that
switches to the structured `/v1/deployments` endpoint with cursor paging. Each result links
to BODC's metadata page. `?q=` in the URL makes a search shareable.

## API

| | |
|---|---|
| `GET /v1/search?q=` | plain-English search |
| `GET /v1/deployments?start&end&region&parameter&platform_type&limit&cursor` | structured filters, keyset pagination |
| `GET /v1/deployments/{id}` | one deployment with its full parameter list (P01, OG1, units) |
| `GET /v1/regions`, `/v1/parameters` | the vocabularies the filters accept (parameters = NVS groups in the index, with labels, links and counts) |
| `/docs` | OpenAPI |

Health: `/health` is liveness (always 200, with `ready: true|false`); `/ready` returns 503
until a harvest has been stored. On an empty index every search endpoint and the search page
say so (503 with instructions) instead of answering "no deployments", which would be wrong.

Production behaviour:
- **Caching**: weak ETags tied to the index version (unchanged index gives 304 with no
  DB work); `Cache-Control` for CDNs.
- **Pagination**: opaque cursors on `(start_date, id)`, so deep pages cost the same as page 1.
- **Rate limiting**: fixed window per client (API key or hashed IP), kept in the API process;
  `RateLimit-*` headers, `429` + `Retry-After`. `/v1/search` has a lower limit.
  With several replicas each counts separately; one global limit would need a shared store.
- **Errors**: RFC 9457 `application/problem+json`.

## Run it

```bash
docker compose up -d db api
docker compose run --rm harvest           # live API; or: glidersearch harvest --fixtures tests/fixtures
open http://localhost:8000/docs
```

Other configuration is via `GS_*` environment variables (see `glidersearch/config.py`).

## Tests and checks

```bash
pip install -e ".[dev]" && pytest          # 131 tests, real Postgres
bandit -r glidersearch                     # 0 findings
```

CI (`.github/workflows/ci.yml`) runs the tests against Postgres, Bandit, `pip-audit`, and a
Trivy scan of the container image.

Tests use a snapshot of real API responses (`tests/fixtures/build_fixtures.py`, 11
deployments chosen to cover the awkward cases: two date formats, planned-only dates, a
lost glider, region named only in the campaign title).

## Known limits

- Regions come from campaign summary text, and boxes are coarse. Adding ERDDAP bounding
  boxes is the next step.
- Not yet: OAuth/OIDC (needed before hosting the MCP server for others), a generated
  Python SDK, cloud deployment with SLOs.

## How this was built

Built with an AI coding assistant (Claude), with every change reviewed by me before it
was kept. The build log is in the accompanying blog.
