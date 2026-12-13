from datetime import date

import pytest

from glidersearch.harvest import parse_date
from glidersearch.regions import region_for_summary
from glidersearch.harvest import harvest
from glidersearch.source import FileSource
from glidersearch.vocab import fallback_groups

from .conftest import FIXTURES, TODAY


@pytest.mark.parametrize("raw,expected", [
    ("2021-02-14 14:39:00", date(2021, 2, 14)),
    (20210214, date(2021, 2, 14)),
    ("07-MAR-24", date(2024, 3, 7)),
    ("2026-10-05", date(2026, 10, 5)),
    (None, None), ("", None), ("not a date", None),
])
def test_parse_date_handles_every_format_the_api_uses(raw, expected):
    assert parse_date(raw) == expected


def by_id(deployments, i):
    return next(d for d in deployments if d.id == i)


async def test_missing_end_date_is_not_treated_as_ongoing(deployments):
    # HECLA 3 / Unit_1068 has planned dates only (spring 2024). It must not look "still running".
    d = by_id(deployments, 644)
    assert d.start_date == date(2024, 3, 7)
    assert d.end_date == date(2024, 5, 31)
    assert d.dates_are_planned is True


async def test_actual_dates_win_over_planned(deployments):
    d = by_id(deployments, 708)
    assert (d.start_date, d.end_date, d.dates_are_planned) == (date(2025, 10, 28), date(2026, 3, 6), False)


async def test_regions_come_from_campaign_text(deployments):
    assert by_id(deployments, 708).region_key == "north_sea"
    assert by_id(deployments, 553).region_key == "scotia_sea"       # Southern Ocean + South Georgia
    assert by_id(deployments, 755).region_key == "ligurian_sea"     # "Nice, France"
    assert by_id(deployments, 537).region_key == "loch_ness"        # only in the campaign name
    assert by_id(deployments, 374).region_key == "ne_atlantic"


def test_region_alias_needs_whole_words():
    assert region_for_summary("A nice deployment with no place named") is None


async def test_harvest_used_nvs(harvested):
    assert harvested.vocab_source == "nvs"
    assert harvested.group_labels["P02:NTRA"] == "Nitrate concentration parameters in the water column"


async def test_only_the_real_nitrate_sensor_counts_as_nitrate(deployments):
    # NVS: NTLOCF01 -> P02:NTRA and C67:NUTS; nothing else in the snapshot is in either group
    assert {d.id for d in deployments if "P02:NTRA" in d.concepts} == {755}
    assert {d.id for d in deployments if "C67:NUTS" in d.concepts} == {755}


async def test_raw_fluorometer_counts_are_not_chlorophyll(deployments):
    # NVS puts FCNTRW01 (raw counts) in P02:FVLT, calibrated CPHLPR01 in P02:CPWC
    bellatrix = next(d for d in deployments if d.id == 368)          # raw counts only
    doombar = next(d for d in deployments if d.id == 553)            # calibrated chl-a
    assert "P02:FVLT" in bellatrix.concepts and "P02:CPWC" not in bellatrix.concepts
    assert "P02:CPWC" in doombar.concepts


async def test_housekeeping_groups_are_not_indexed(deployments):
    # depth, position, time, attitude, and the nitrate sensor's own thermometer (P02:TMES)
    for d in deployments:
        assert not {"P02:AHGT", "P02:ALAT", "P02:AYMD", "P02:HEAD", "P02:TMES"} & set(d.concepts)


async def test_nvs_down_falls_back_to_p01_labels():
    class Down:
        async def broader(self, codes):
            raise ConnectionError("NVS unreachable")

    result = await harvest(FileSource(FIXTURES), Down(), today=TODAY)
    assert result.vocab_source.startswith("fallback")
    assert {d.id for d in result.deployments if "P02:NTRA" in d.concepts} == {755}


def test_fallback_never_reads_concentration_as_nitrate():
    # the original bug: 'NTRA' is a substring of 'coNcenTRAtion'
    keys = [k for k, _ in fallback_groups("Concentration of chlorophyll-a {chl-a CAS 479-61-8} per unit volume")]
    assert "P02:NTRA" not in keys and "P02:CPWC" in keys
    assert fallback_groups("Temperature of nitrate (+nitrite) determination") == []


async def test_harvest_generates_terms_and_names(harvested):
    terms = {t.term: t.key for t in harvested.terms}
    assert terms["nitrate"] == "P02:NTRA" and terms["nutrients"] == "C67:NUTS"
    assert harvested.names["P02:NTRA"] == "Nitrate"
    m = next(m for d in harvested.deployments if d.id == 755 for m in d.measured if m["key"] == "P02:NTRA")
    assert m == {"key": "P02:NTRA", "label": "Nitrate concentration parameters in the water column", "name": "Nitrate"}


async def test_no_contact_details_are_indexed(deployments):
    for d in deployments:
        blob = str(d.to_dict()).lower()
        assert "@" not in blob


async def test_sensors_keep_maker_type_serial_and_nvs_codes(deployments):
    bellatrix = next(d for d in deployments if d.id == 368)
    optode = next(x for x in bellatrix.sensor_details if x["name"] == "Oxygen optode 4831")
    assert optode == {"model": "Aanderaa 4831 oxygen optode", "name": "Oxygen optode 4831", "maker": "Aanderaa",
                      "type": "dissolved gas sensors", "serial": "286", "l22": "TOOL1239", "l05": "351"}


async def test_unknown_serials_stay_empty_rather_than_guessed(deployments):
    dolomite = next(d for d in deployments if d.id == 708)
    assert all(x["serial"] is None for x in dolomite.sensor_details)
