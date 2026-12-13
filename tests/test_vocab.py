"""The term-generation rules, run on real NVS answers (tests/fixtures/nvs_terms.json)."""

import json

import pytest

from glidersearch.vocab import HOUSEKEEPING, OVERRIDE_ADD, OVERRIDE_BLOCK, Vocabulary, build_terms

from .conftest import FIXTURES


@pytest.fixture(scope="module")
def built():
    doc = json.loads((FIXTURES / "nvs_terms.json").read_text())
    return build_terms(doc["members"], doc["labels"])


@pytest.fixture(scope="module")
def voc(built):
    terms, names = built
    return Vocabulary(names=names, terms={t.term: t.key for t in terms}, sources={t.term: t.source for t in terms})


def test_most_terms_come_from_nvs(built):
    terms, _ = built
    from_nvs = [t for t in terms if t.source != "override"]
    assert len(from_nvs) > 5 * len(OVERRIDE_ADD)


def test_generic_properties_name_no_group(voc):
    # "Concentration" is used by 8 groups and "Raw signal" by 5: neither may point at one of them
    assert "concentration" not in voc.terms and "raw signal" not in voc.terms


def test_blocked_terms_are_absent(voc):
    assert not OVERRIDE_BLOCK & set(voc.terms)


def test_no_term_points_at_housekeeping(voc):
    assert not HOUSEKEEPING & set(voc.terms.values())


def test_low_count_labels_are_ignored(voc):
    # "Depth" appears on only 2 irradiance P01 terms; it must not make "depth" mean irradiance
    assert "depth" not in voc.terms


def test_calibrated_beats_raw(voc):
    # "oxygen" is the S27 entity of 112 DOXY terms and 2 raw-sensor (OXYC) terms
    assert voc.terms["oxygen"] == "P02:DOXY"


@pytest.mark.parametrize("term,key,source", [
    ("nitrate", "P02:NTRA", "S27"), ("nitrate+nitrite", "P02:NTRA", "S27"), ("phosphate", "P02:PHOS", "S27"),
    ("chlorophyll-a", "P02:CPWC", "S27"), ("ph", "P02:ALKY", "S06"), ("salinity", "P02:PSAL", "S06"),
    ("turbidity", "P02:TSED", "S06"), ("currents", "P02:RFVL", "P02"), ("nutrients", "C67:NUTS", "C67"),
    ("backscatter", "P02:OPBS", "head"), ("conductivity", "P02:CNDC", "head"), ("irradiance", "P02:VSRW", "head"),
    ("sst", "P02:TEMP", "override"), ("par", "P02:VSRW", "override"),
])
def test_where_terms_come_from(voc, term, key, source):
    assert (voc.terms[term], voc.sources[term]) == (key, source)


def test_head_words_only_when_in_the_groups_own_label(voc):
    # "state" ends "saturation state" (TCO2) but is not in TCO2's label; "demand" likewise for DOXY
    assert "state" not in voc.terms and "demand" not in voc.terms


@pytest.mark.parametrize("key,name", [
    ("P02:NTRA", "Nitrate"), ("P02:ALKY", "pH"), ("P02:RFVL", "Currents"), ("P02:TSED", "Turbidity"),
    ("P02:OPBS", "Optical backscatter"), ("P02:TCO2", "Total inorganic carbon"), ("C67:NUTS", "Nutrients"),
])
def test_display_names(built, key, name):
    assert built[1][key] == name


@pytest.mark.parametrize("text,expected", [
    ("nitrate in the North Sea dec 2025", ["P02:NTRA"]),
    ("chlorophyll fluorescence", ["P02:CPWC", "P02:FVLT"]),
    ("PAR or irradiance", ["P02:VSRW"]),
    ("phosphates", ["P02:PHOS"]),                     # plural
    ("chl-a and o2", ["P02:CPWC", "P02:DOXY"]),
    ("nitrate+nitrite", ["P02:NTRA"]),                # longest phrase wins, no double count
    ("nitrogen", []),                                  # blocked
    ("oxygenated water", []),                          # whole words only
])
def test_matching(voc, text, expected):
    assert voc.find(text) == expected


def test_offline_vocabulary_still_understands_the_basics():
    v = Vocabulary.offline()
    assert v.find("nitrate and oxygen") == ["P02:NTRA", "P02:DOXY"]


SENSORS = [
    {"model": "RBR Legato3 CTD", "name": "RBR Legato3 CTD", "maker": "RBR", "type": "CTD"},
    {"model": "Aanderaa 4831 oxygen optode", "name": "Oxygen optode 4831", "maker": "Aanderaa",
     "type": "dissolved gas sensors"},
    {"model": "WET Labs {Sea-Bird WETLabs} ECO Puck Triplet FLBBCD-SLC scattering fluorescence sensor",
     "name": "WETLabs ECO Puck Triplet FLBBCD-SLC scattering fluorescence sensor", "maker": "WET Labs",
     "type": "radiometers"},
    {"model": "Teledyne Webb Research Slocum G3S Glider Navigation data logger",
     "name": "Teledyne Webb Research Slocum G3S Glider Navigation data logger",
     "maker": "Teledyne Webb Research", "type": "data loggers"},
]


def test_sensor_words_come_from_the_harvest():
    from glidersearch.vocab import build_sensor_terms
    t = build_sensor_terms(SENSORS)
    for word in ["rbr", "legato3", "legato", "aanderaa", "optode", "flbbcd-slc", "flbbcd", "ctd", "radiometer",
                 "wet labs", "teledyne webb research", "teledyne"]:
        assert word in t, word
    # generic words, parameter words, platform words and maker fragments are not sensor words
    for word in ["sensor", "oxygen", "slocum", "glider", "labs", "webb", "4831", "data"]:
        assert word not in t, word


def test_find_sensor():
    from glidersearch.vocab import build_sensor_terms
    v = Vocabulary(sensor_terms=build_sensor_terms(SENSORS))
    assert v.find_sensor("deployments with an RBR Legato in the North Sea") == "rbr legato"
    assert v.find_sensor("Aanderaa optodes since 2020") == "aanderaa optode"
    assert v.find_sensor("oxygen in the North Sea") is None
