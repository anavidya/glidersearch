"""Turn raw API responses into small, searchable deployment records.

Only metadata is kept: names, dates, region, platform, sensors and parameter
codes. No measurements, and no contact names or e-mail addresses.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

from .nvs import Groups, VocabSource
from .regions import region_for_summary
from .source import MetadataSource
from .vocab import HOUSEKEEPING, Term, build_terms, fallback_groups

log = logging.getLogger(__name__)


@dataclass
class Parameter:
    p01: str | None
    og1: str | None
    label: str | None
    unit: str | None


@dataclass
class Deployment:
    id: int
    campaign: str
    project: str | None
    summary: str
    platform_name: str | None
    platform_type: str | None
    platform_model: str | None
    start_date: date | None
    end_date: date | None
    dates_are_planned: bool          # True when actual dates were missing
    active: bool
    region_key: str | None
    region_name: str | None
    sensors: list[str] = field(default_factory=list)            # model names, for display
    sensor_details: list[dict] = field(default_factory=list)    # {model, name, maker, type, serial, l22, l05}
    parameters: list[Parameter] = field(default_factory=list)
    concepts: list[str] = field(default_factory=list)          # NVS group keys, e.g. "P02:NTRA"
    measured: list[dict] = field(default_factory=list)          # [{"key", "label", "name"}] for display

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start_date"] = self.start_date.isoformat() if self.start_date else None
        d["end_date"] = self.end_date.isoformat() if self.end_date else None
        return d


def parse_date(value) -> date | None:
    """The API spells dates several ways: '2021-02-14 14:39:00', 20210214, '07-MAR-24'."""
    if value in (None, "", 0):
        return None
    if isinstance(value, int):
        value = str(value)
    s = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y%m%d", "%d-%b-%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    log.warning("unparsed date %r", value)
    return None


def p01_code(urn: str | None) -> str | None:
    if not urn:
        return None
    parts = [p for p in urn.rstrip("/").split("/") if p]
    return parts[-1] if parts else None


def build_deployment(campaign: dict, dep: dict, info: dict | None, today: date | None = None,
                     groups: Groups | None = None) -> Deployment:
    """`groups` maps P01 code -> NVS groups; when None (NVS unreachable) P01 labels are used instead."""
    today = today or date.today()

    actual_start = parse_date(dep.get("deploymentStartDate"))
    actual_end = parse_date(dep.get("deploymentEndDate"))
    planned_start = parse_date(dep.get("deploymentPlannedStartDate"))
    planned_end = parse_date(dep.get("deploymentPlannedEndDate"))
    active = str(dep.get("activeDeployment", "0")) == "1"

    start = actual_start or planned_start
    # A missing end date does NOT mean "still running". Only an active
    # deployment is open-ended; otherwise fall back to the planned end.
    if actual_end:
        end = actual_end
    elif active:
        end = None
    else:
        end = planned_end
    planned = actual_start is None or (actual_end is None and not active)

    summary = (campaign.get("summaryReport") or "").strip()
    region = region_for_summary(f"{campaign.get('campaignName', '')}. {summary}")

    sensors: list[str] = []
    details: list[dict] = []
    params: dict[str, Parameter] = {}
    ptype = pmodel = None
    if info:
        pm = (info.get("PLATFORMMODEL") or [{}])[0]
        ptype, pmodel = pm.get("PLATFORM_TYPE"), pm.get("DDESC")
        for s in info.get("SENSORLIST") or []:
            model = (s.get("SENSORMODEL") or [{}])[0]
            if model.get("MODEL_NAME"):
                sensors.append(model["MODEL_NAME"])
            if model.get("SENSOR_MODEL") or model.get("MODEL_NAME"):
                inst = (s.get("SENSORINSTANCE") or [{}])[0]
                serial = inst.get("SENSOR_SERIAL_NO")
                details.append({
                    "model": model.get("SENSOR_MODEL"),      # = NVS L22 preferred label
                    "name": model.get("MODEL_NAME"),
                    "maker": model.get("SENSOR_MAKER"),
                    "type": model.get("INSTRUMENT_TYPE"),    # = NVS L05 preferred label
                    "serial": str(serial) if serial not in (None, "") else None,
                    "l22": None, "l05": None,                # filled in from NVS after the harvest
                })
            for p in s.get("PARAMETERLIST") or []:
                code = p01_code(p.get("SDN_PARAMETER_URN"))
                key = code or p.get("OG1_PARAMETER_URN") or ""
                if key and key not in params:
                    params[key] = Parameter(code, p.get("OG1_PARAMETER_URN"), p.get("PREFLABEL"), p.get("OG1_UOM_UM"))

    found: dict[str, str] = {}
    for p in params.values():
        pairs = (groups.get(p.p01) or []) if (groups is not None and p.p01) else fallback_groups(p.label)
        for key, label in pairs:
            if key not in HOUSEKEEPING:
                found.setdefault(key, label)
    concepts = sorted(found)

    return Deployment(
        id=int(dep["deploymentCode"]),
        campaign=campaign.get("campaignName", ""),
        project=campaign.get("shortProjectName"),
        summary=summary,
        platform_name=dep.get("platformDescription"),
        platform_type=ptype,
        platform_model=pmodel,
        start_date=start,
        end_date=end,
        dates_are_planned=planned,
        active=active,
        region_key=region.key if region else None,
        region_name=region.name if region else None,
        sensors=sorted(set(sensors)),
        sensor_details=details,
        parameters=list(params.values()),
        concepts=concepts,
        measured=[{"key": k, "label": found[k]} for k in concepts],
    )


@dataclass
class HarvestResult:
    deployments: list[Deployment]
    vocab_source: str                 # "nvs" or "fallback (P01 labels)"
    group_labels: dict[str, str]      # every group seen -> its NVS label
    terms: list[Term] = field(default_factory=list)       # search terms generated from NVS
    names: dict[str, str] = field(default_factory=dict)   # group -> short display name
    vocab_labels: dict[str, str] = field(default_factory=dict)  # every NVS group terms point at -> label


async def harvest(source: MetadataSource, vocab: VocabSource | None = None,
                  today: date | None = None) -> HarvestResult:
    campaigns = await source.campaigns()
    pairs = [(c, d) for c in campaigns for d in (c.get("deployments") or [])]

    async def fetch(d: dict) -> dict | None:
        try:
            return await source.deployment_info(str(d["deploymentCode"]))
        except Exception:  # one bad record must not sink the whole harvest
            log.exception("no info for deployment %s", d.get("deploymentCode"))
            return None

    infos = await asyncio.gather(*(fetch(d) for _, d in pairs))

    # one vocabulary lookup for every P01 code in the catalogue
    codes = sorted({_p01(p) for info in infos if info for s in info.get("SENSORLIST") or []
                    for p in s.get("PARAMETERLIST") or []} - {None})
    groups: Groups | None = None
    if vocab is not None:
        try:
            groups = await vocab.broader(codes)
        except Exception:
            log.exception("NVS lookup failed; falling back to P01 labels")

    out: list[Deployment] = []
    for (c, d), info in zip(pairs, infos):
        try:
            out.append(build_deployment(c, d, info, today, groups))
        except Exception:
            log.exception("skipping deployment %s", d.get("deploymentCode"))
    labels = {m["key"]: m["label"] for dep in out for m in dep.measured}

    # search terms and display names, generated from NVS labels (vocab.build_terms)
    terms: list[Term] = []
    names: dict[str, str] = {}
    all_labels: dict[str, str] = dict(labels)
    if vocab is not None and groups is not None:
        try:
            members, nvs_labels = await vocab.terms(sorted(labels))
            all_labels = {**nvs_labels, **labels}
            terms, names = build_terms(members, all_labels)
        except Exception:
            log.exception("NVS term lookup failed; search will use offline terms")
    for dep in out:
        for m in dep.measured:
            m["name"] = names.get(m["key"]) or m["label"]

    # link sensors to NVS: model name -> L22 instrument model, instrument type -> L05 device category
    if vocab is not None and groups is not None:
        try:
            l22, l05 = await vocab.instruments(
                sorted({x["model"] for dep in out for x in dep.sensor_details if x["model"]}),
                sorted({x["type"] for dep in out for x in dep.sensor_details if x["type"]}))
            for dep in out:
                for x in dep.sensor_details:
                    x["l22"] = l22.get((x["model"] or "").lower())
                    x["l05"] = l05.get((x["type"] or "").lower())
        except Exception:
            log.exception("NVS instrument lookup failed; sensors kept without L22/L05 codes")
    return HarvestResult(out, "nvs" if groups is not None else "fallback (P01 labels)", labels, terms, names,
                         all_labels)


def _p01(p: dict) -> str | None:
    return p01_code(p.get("SDN_PARAMETER_URN"))
