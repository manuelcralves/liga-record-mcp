"""The captain measurement: each rule's pick, the §11.5 hand-off, the live record.

`scripts/measure_captain.py` decides whether the model keeps choosing the
armband, so the parts that could quietly lie are pinned: who each rule hands
it to, what the armband scores when its wearer does not play, the interval on
a grid with nothing to resample, and the record of rounds 6-13 that started
the question — 56 for the model's captains, 63 for always-Pavlidis.
"""

from __future__ import annotations

import importlib.util
import json
import random
from pathlib import Path

import pytest

from liga_record_mcp.models import Position

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def captain():
    spec = importlib.util.spec_from_file_location(
        "measure_captain", ROOT / "scripts" / "measure_captain.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: A round-14 eleven in miniature: the defender projected highest, two
#: strikers just behind him, a midfielder, and a keeper.
STARTERS = ["gk", "bednarek", "suarez", "pavlidis", "mid"]
POSITION = {
    "gk": Position.GK,
    "bednarek": Position.DEF,
    "suarez": Position.FWD,
    "pavlidis": Position.FWD,
    "mid": Position.MID,
}
FORECAST = {"gk": 2.5, "bednarek": 4.84, "suarez": 4.80, "pavlidis": 4.67, "mid": 4.2}
SEASON = {"gk": 2.4, "bednarek": 4.1, "suarez": 4.9, "pavlidis": 5.0, "mid": 3.9}
RATE = {"gk": 3.0, "bednarek": 5.0, "suarez": 6.0, "pavlidis": 7.5, "mid": 4.0}


def picked(captain, arm, *, rate=RATE, striker="pavlidis", starters=STARTERS):
    return captain.pick(arm, starters, POSITION, FORECAST, SEASON, rate, striker)


def test_each_rule_hands_the_armband_to_its_own_man(captain):
    assert picked(captain, "A") == "suarez"  # the top-projected forward
    assert picked(captain, "B1") == "pavlidis"  # the better season number
    assert picked(captain, "B2") == "pavlidis"  # the more points per match
    assert picked(captain, "C") == "suarez"  # the defender is passed over
    assert picked(captain, "D") == "pavlidis"  # the same striker as ever


def test_a_rate_on_too_few_matches_does_not_count(captain):
    # Pavlidis's rate is unknown, so Suárez is the only forward rated.
    assert picked(captain, "B2", rate={**RATE, "pavlidis": None}) == "suarez"
    # With no forward rated at all, B2 falls back to the top-projected one.
    assert picked(captain, "B2", rate={"suarez": None, "pavlidis": None}) == "suarez"


def test_the_same_striker_out_of_the_eleven_gives_way_to_the_top_forward(captain):
    without_him = [i for i in STARTERS if i != "pavlidis"]
    assert picked(captain, "D", starters=without_him) == "suarez"


def test_a_tie_goes_to_the_higher_forecast(captain):
    even = {"suarez": 5.0, "pavlidis": 5.0}
    assert captain.pick("B1", STARTERS, POSITION, FORECAST, even, RATE, None) == "suarez"


def test_the_armband_passes_to_whoever_comes_on(captain):
    actual = {"pavlidis": -1.0, "sub": 6.0, "suarez": 3.0}
    came_on = {"pavlidis": "sub"}
    assert captain.armband("pavlidis", came_on, actual) == 6.0
    assert captain.armband("suarez", came_on, actual) == 3.0
    # Not replaced, he keeps it, and his -1 is doubled like any other score.
    assert captain.armband("pavlidis", {}, actual) == -1.0


def test_an_interval_with_nothing_to_resample_is_the_value_itself(captain):
    grid = [[1.5] * 29 for _ in range(8)]
    draws = captain.resamples(8, 29, 50, random.Random(1))
    means = [captain.resampled_mean(grid, draw) for draw in draws]
    assert captain.interval(means) == pytest.approx((1.5, 1.5))


def test_the_interval_leaves_out_as_many_draws_on_each_side(captain):
    # 2000 draws at 90%: 100 below the interval and 100 above, not 99 and 100.
    assert captain.interval([float(n) for n in range(2000)]) == (100.0, 1899.0)


def test_resampling_keeps_the_multiplicities(captain):
    # Squad 0 drawn twice, squad 1 once; matchday 1 drawn three times.
    grid = [[0.0, 2.0], [4.0, 8.0]]
    draw = ({0: 2, 1: 1}, {1: 3})
    assert captain.resampled_mean(grid, draw) == pytest.approx((2 * 2.0 + 8.0) / 3)


def test_the_live_record_is_the_ledgers(captain):
    ledger = json.loads((ROOT / "data" / "projections.json").read_text(encoding="utf-8"))
    rounds = [r for r in captain.live_rounds(ledger) if 6 <= r["round"] <= 13]
    assert [r["round"] for r in rounds] == list(range(6, 14))
    totals = captain.live_totals(rounds)
    assert totals["M"] == 56
    assert totals["D"] == 63  # the same striker is Pavlidis, top forward at round 6
    # Every model captain of these rounds was the top-projected forward.
    assert totals["A"] == totals["C"] == 56
