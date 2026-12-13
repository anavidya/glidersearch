from datetime import date

import pytest

from glidersearch.nlquery import RuleParser, expand_region, parse_time

TODAY = date(2026, 12, 9)


def test_the_example_question():
    pq = RuleParser().parse("deployment which measured during dec 2025 in northsea which collected nitrate", TODAY)
    # "northsea" (no space) is how people type it too
    assert (pq.start, pq.end) == (date(2025, 12, 1), date(2025, 12, 31))
    assert pq.region == "north_sea"
    assert pq.concepts == ["P02:NTRA"]


def test_north_sea_spelled_normally():
    pq = RuleParser().parse("nitrate in the North Sea in December 2025", TODAY)
    assert pq.region == "north_sea"
    assert pq.concepts == ["P02:NTRA"]


@pytest.mark.parametrize("text,start,end", [
    ("between march and may 2024", date(2024, 3, 1), date(2024, 5, 31)),
    ("from Oct 2025 to Jan 2026", date(2025, 10, 1), date(2026, 1, 31)),
    ("nov-feb 2026", date(2025, 11, 1), date(2026, 2, 28)),
    ("summer 2024", date(2024, 6, 1), date(2024, 8, 31)),
    ("winter 2025", date(2025, 12, 1), date(2026, 2, 28)),
    ("2019-2021", date(2019, 1, 1), date(2021, 12, 31)),
    ("in 2016", date(2016, 1, 1), date(2016, 12, 31)),
    ("last year", date(2025, 1, 1), date(2025, 12, 31)),
    ("since 2020", date(2020, 1, 1), None),
    ("after 2019", date(2020, 1, 1), None),
    ("before 2018", None, date(2017, 12, 31)),
    ("anything with oxygen", None, None),
])
def test_time_phrases(text, start, end):
    assert parse_time(text, TODAY) == (start, end)


def test_platforms():
    assert RuleParser().parse("seagliders in the Bay of Bengal", TODAY).platform_types == ["seaglider"]


def test_region_expansion_includes_sub_regions():
    assert "ligurian_sea" in expand_region("mediterranean")
    assert "scotia_sea" in expand_region("southern_ocean")
    assert expand_region("north_sea") == ["north_sea"]


def test_rule_parser_finds_sensor_words():
    from glidersearch.vocab import Vocabulary
    voc = Vocabulary(sensor_terms={"aanderaa": "aanderaa", "optode": "optode"})
    pq = RuleParser().parse("Aanderaa optodes since 2020", TODAY, voc)
    assert pq.sensor == "aanderaa optode" and pq.start == date(2020, 1, 1) and pq.end is None


# ---- nothing is silently dropped ----

@pytest.mark.parametrize("text,start,end,note", [
    ("between dec1st and 31st", date(2026, 12, 1), date(2026, 12, 31), "no year given, assumed 2026"),
    ("1st to 15th dec", date(2026, 12, 1), date(2026, 12, 15), "no year given, assumed 2026"),
    ("from 20 nov to 5 dec", date(2026, 11, 20), date(2026, 12, 5), "no year given, assumed 2026"),
    ("dec 1 - dec 31 2025", date(2025, 12, 1), date(2025, 12, 31), None),
    ("in march", date(2026, 3, 1), date(2026, 3, 31), "no year given, assumed 2026"),
    ("nitrate in December 2025", date(2025, 12, 1), date(2025, 12, 31), None),   # month+year still wins
])
def test_day_level_dates_and_missing_years(text, start, end, note):
    from glidersearch.nlquery import find_time
    tm = find_time(text, date(2026, 12, 10))
    assert (tm.start, tm.end, tm.note) == (start, end, note)


def test_unknown_words_become_free_text():
    pq = RuleParser().parse("All FMRI deployments", TODAY)
    assert pq.text == ["fmri"] and pq.concepts == [] and pq.region is None


def test_misspelt_sensor_words_are_matched_and_reported():
    from glidersearch.vocab import Vocabulary
    voc = Vocabulary(sensor_terms={"aanderaa": "aanderaa", "optode": "optode", "rbr": "rbr"})
    pq = RuleParser().parse("deployments which uses andrea optade between dec1st and 31st in north sea",
                            date(2026, 12, 10), voc)
    assert pq.sensor == "aanderaa optode" and pq.region == "north_sea" and pq.text == []
    assert (pq.start, pq.end) == (date(2026, 12, 1), date(2026, 12, 31))
    assert "read 'andrea' as sensor 'aanderaa'" in pq.notes and "read 'optade' as sensor 'optode'" in pq.notes


def test_filler_words_are_not_search_text():
    assert RuleParser().parse("show me everything please", TODAY).text == []


