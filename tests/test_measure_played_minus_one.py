"""The measurement behind `jogaram`: what each reading changes, and what it leaves.

Its answer — reading every played -1 right is worth about the +0.003 bar, the
keepers alone nothing in aggregate, the inference a loss — is only as good as
the readings it compares. So the parts that could quietly lie are pinned: only
the email's rounds are misread, the keepers' reading spares exactly the
keepers, nothing passed in is changed, and the refused inference strikes only
the -1s a result makes possible.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from liga_record_mcp.models import Position

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def measure():
    spec = importlib.util.spec_from_file_location(
        "measure_played_minus_one", ROOT / "scripts" / "measure_played_minus_one.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row(number, *, used, points, club="Arouca"):
    return {"round": number, "used": used, "points": points, "club": club}


def rows_for(*rows):
    return {r["round"]: r for r in rows}


# --- the replay's reading ---------------------------------------------------------


def test_a_played_minus_one_from_round_six_reads_as_an_absence(measure):
    season = {"d": rows_for(row(6, used=True, points=-1), row(7, used=True, points=2))}
    read = measure.as_the_email_reads(season, {"d": Position.DEF})
    assert read["d"][6]["used"] is False
    assert read["d"][7]["used"] is True, "a score other than -1 is a match in the email"


def test_rounds_before_the_emails_are_left_as_zerozero_has_them(measure):
    """Rounds 1-5 are the rebuild in the live model, which knows who played."""
    season = {"d": rows_for(row(5, used=True, points=-1), row(6, used=True, points=-1))}
    read = measure.as_the_email_reads(season, {"d": Position.DEF})
    assert read["d"][5]["used"] is True
    assert read["d"][6]["used"] is False


def test_the_keepers_reading_spares_the_keepers_and_no_one_else(measure):
    season = {
        "gk": rows_for(row(6, used=True, points=-1)),
        "d": rows_for(row(6, used=True, points=-1)),
    }
    positions = {"gk": Position.GK, "d": Position.DEF}
    read = measure.as_the_email_reads(season, positions, keepers_known=True)
    assert read["gk"][6]["used"] is True
    assert read["d"][6]["used"] is False


def test_the_season_passed_in_is_left_alone(measure):
    """Every reading is built from the same truth; one must not leak into the next."""
    original = row(6, used=True, points=-1)
    measure.as_the_email_reads({"d": {6: original}}, {"d": Position.DEF})
    assert original["used"] is True


# --- the harness's reading --------------------------------------------------------


def test_the_harness_reading_zeroes_the_minutes_of_a_played_minus_one(measure):
    # Matchday 0 is the archive's round 34, laid out on negative matchdays.
    points = {"gk": {0: -1.0, 5: -1.0, 6: -1.0, 7: 3.0}, "d": {6: -1.0, 7: -1.0}}
    minutes = {"gk": {0: 90, 5: 90, 6: 90, 7: 90}, "d": {6: 90, 7: 0}}
    cells = {"gk": ("Arouca", "GK"), "d": ("Arouca", "DEF")}

    read = measure.minutes_as_the_email_reads(points, minutes, cells)
    assert read == {"gk": {0: 90, 5: 90, 6: 0, 7: 90}, "d": {6: 0, 7: 0}}
    assert minutes["gk"][6] == 90, "the minutes passed in are left alone"

    kept = measure.minutes_as_the_email_reads(points, minutes, cells, keepers_known=True)
    assert kept == {"gk": {0: 90, 5: 90, 6: 90, 7: 90}, "d": {6: 0, 7: 0}}


# --- the refused inference --------------------------------------------------------

CONCEDED = {("Arouca", 5): 2, ("Arouca", 6): 2, ("Arouca", 7): 3, ("Arouca", 8): 1}


def test_the_inference_strikes_only_the_minus_ones_a_result_allows(measure):
    unused = [row(n, used=False, points=-1) for n in (5, 6, 7, 8)]
    season = {
        "gk": rows_for(*unused),
        "d": rows_for(row(5, used=True, points=4), *unused[1:]),
        "m": rows_for(*unused),
    }
    positions = {"gk": Position.GK, "d": Position.DEF, "m": Position.MID}
    current = measure.struck_where_ambiguous(
        season, positions, CONCEDED, first=1, upto=9
    )

    # A keeper behind two or more is no round; behind one, still an absence,
    # and before the emails always what it was.
    assert sorted(current["gk"]["rounds"]) == [1, 2, 3, 4, 5, 8]
    # A defender needs three.
    assert current["d"]["rounds"] == {
        1: False, 2: False, 3: False, 4: False, 5: True, 6: False, 8: False
    }
    assert (current["d"]["played"], current["d"]["points"]) == (1, 4.0)
    # A midfielder's -1 on the pitch takes a red card: never struck.
    assert sorted(current["m"]["rounds"]) == list(range(1, 9))


def test_a_round_he_played_is_never_struck(measure):
    season = {"gk": rows_for(row(6, used=True, points=3))}
    current = measure.struck_where_ambiguous(
        season, {"gk": Position.GK}, CONCEDED, first=6, upto=7
    )
    assert current["gk"] == {"played": 1, "points": 3.0, "available": 1, "rounds": {6: True}}


# --- how often a -1 is ambiguous --------------------------------------------------


def test_the_count_reads_a_round_the_way_the_email_does(measure):
    season = {
        "gk": rows_for(
            row(1, used=True, points=-1),   # played, behind two: the ambiguous kind
            row(2, used=False, points=-1),  # dropped, behind none
            row(3, used=True, points=5),    # reads 5: not a -1 at all
            row(4, used=False, points=-1),  # no match on file for his club
        )
    }
    conceded = {("Arouca", 1): 2, ("Arouca", 2): 0, ("Arouca", 3): 4}
    counts = measure.minus_one_readings(season, {"gk": Position.GK}, conceded, Position.GK)
    assert dict(counts) == {(2, True): 1, (0, False): 1}
    assert measure.share_of_appearances(season, {"gk": Position.GK}, Position.GK) == (2, 1)


def test_goals_conceded_come_from_rows_of_a_match(measure):
    loaded = {
        "a": {"matches": [
            {"club": "Arouca", "round": 6, "conceded": 3},
            {"club": "Arouca", "round": 7, "conceded": 0, "absent": True},
        ]},
        "b": {"matches": [{"club": "Arouca", "round": 7, "conceded": 1}]},
    }
    assert measure.conceded_by_round(loaded) == {("Arouca", 6): 3, ("Arouca", 7): 1}
