"""Which -1s may be a man who played: the check that points and never decides.

A keeper who concedes two on a mark of 3 nets -1, and so does a defender who
concedes three on a 2. The email reads them as dropped until `jogaram` in the
round file says otherwise, and this is what tells whoever fills it in where to
look. Every rule here has a case it catches and a case it must leave alone,
because a line that names the wrong thing every week stops being read.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from helpers import make_player

from liga_record_mcp.models import Fixture, Position
from liga_record_mcp.source.scores import ToCheck, minus_ones_to_check

ROOT = Path(__file__).resolve().parents[1]


def keeper(pid, name, club):
    return make_player(pid, Position.GK, 500_000, name=name, club=club)


def defender(pid, name, club):
    return make_player(pid, Position.DEF, 500_000, name=name, club=club)


def round_doc(number, jogadores, adiados=(), jogaram=None):
    doc = {"ronda": number, "jogadores": dict(jogadores), "adiados": list(adiados)}
    if jogaram is not None:
        doc["jogaram"] = jogaram
    return doc


PORTO = {
    "dc": keeper("dc", "Diogo Costa", "FC Porto"),
    "cr": keeper("cr", "Cláudio Ramos", "FC Porto"),
}


def porto_rounds(*, diogo=-1, adiados=(), jogaram=None):
    """Round 12 he kept goal and scored 3; round 13 both keepers read -1."""
    return {
        12: round_doc(12, {"Diogo Costa|FC Porto": 3, "Cláudio Ramos|FC Porto": -1}),
        13: round_doc(
            13,
            {"Diogo Costa|FC Porto": diogo, "Cláudio Ramos|FC Porto": -1},
            adiados=adiados,
            jogaram=jogaram,
        ),
    }


# --- keepers: proof, for every club --------------------------------------------


def test_a_club_whose_every_keeper_reads_minus_one_is_named():
    """Santa Clara 2-2 FC Porto: one of them was in goal, and it was Diogo Costa."""
    found = minus_ones_to_check(PORTO, porto_rounds(), 13)
    assert found.keepers == {"FC Porto": ["Cláudio Ramos", "Diogo Costa"]}
    assert found.round_number == 13


def test_a_keeper_who_scored_settles_it():
    assert minus_ones_to_check(PORTO, porto_rounds(diogo=2), 13).keepers == {}


def test_a_keeper_already_in_jogaram_settles_it():
    rounds = porto_rounds(jogaram={"Diogo Costa|FC Porto": "A Bola, 05/12"})
    assert minus_ones_to_check(PORTO, rounds, 13).keepers == {}


def test_a_club_without_a_match_is_not_named():
    assert minus_ones_to_check(PORTO, porto_rounds(adiados=["FC Porto"]), 13).keepers == {}


def test_a_club_whose_match_was_voided_is_not_named():
    rounds = porto_rounds()
    rounds[13]["anulados_15_3"] = {"FC Porto": "jogado depois da ronda seguinte"}
    assert minus_ones_to_check(PORTO, rounds, 13).keepers == {}


def test_a_club_whose_listed_keepers_never_play_is_not_named():
    """Its man in goal is not on the market: nobody could ever answer the line."""
    market = {
        "a": keeper("a", "Marcos Lavín", "Académico Viseu"),
        "b": keeper("b", "Juan Soriano", "Académico Viseu"),
    }
    both = {"Marcos Lavín|Académico Viseu": -1, "Juan Soriano|Académico Viseu": -1}
    rounds = {12: round_doc(12, both), 13: round_doc(13, both)}
    assert minus_ones_to_check(market, rounds, 13).keepers == {}


def test_a_keeper_whose_only_match_was_in_jogaram_counts_as_playing():
    """A club seen in goal only through `jogaram` is still a club whose keeper plays."""
    rounds = {
        12: round_doc(
            12,
            {"Diogo Costa|FC Porto": -1, "Cláudio Ramos|FC Porto": -1},
            jogaram=["Diogo Costa|FC Porto"],
        ),
        13: round_doc(13, {"Diogo Costa|FC Porto": -1, "Cláudio Ramos|FC Porto": -1}),
    }
    assert minus_ones_to_check(PORTO, rounds, 13).keepers == {
        "FC Porto": ["Cláudio Ramos", "Diogo Costa"]
    }


def test_an_outfield_minus_one_is_not_a_keeper_case():
    market = {**PORTO, "np": defender("np", "Nehuén Pérez", "FC Porto")}
    rounds = porto_rounds(diogo=2)
    rounds[13]["jogadores"]["Nehuén Pérez|FC Porto"] = -1
    assert minus_ones_to_check(market, rounds, 13).keepers == {}


# --- defenders: only possible, so only the squad's ------------------------------

JAVI = defender("js", "Javi Sánchez", "Arouca")


def arouca(score=-1, jogaram=None):
    return {13: round_doc(13, {"Javi Sánchez|Arouca": score}, jogaram=jogaram)}


def test_a_squad_defender_behind_three_conceded_is_named():
    """Sp. Braga 3-2 Arouca: he played, and netted -1 on the email."""
    found = minus_ones_to_check(
        {"js": JAVI}, arouca(), 13, squad=[JAVI], conceded={"Arouca": 3}
    )
    assert found.defenders == [("Javi Sánchez", "Arouca", 3)]


def test_two_conceded_is_not_enough_for_a_defender():
    found = minus_ones_to_check(
        {"js": JAVI}, arouca(), 13, squad=[JAVI], conceded={"Arouca": 2}
    )
    assert found.defenders == []


def test_a_defender_outside_the_squad_is_not_named():
    found = minus_ones_to_check({"js": JAVI}, arouca(), 13, squad=[], conceded={"Arouca": 3})
    assert found.defenders == []


def test_a_defender_in_jogaram_is_not_named_again():
    found = minus_ones_to_check(
        {"js": JAVI},
        arouca(jogaram={"Javi Sánchez|Arouca": "Dia de Jogo"}),
        13,
        squad=[JAVI],
        conceded={"Arouca": 3},
    )
    assert found.defenders == []


def test_a_defender_who_scored_is_not_named():
    found = minus_ones_to_check(
        {"js": JAVI}, arouca(score=1), 13, squad=[JAVI], conceded={"Arouca": 3}
    )
    assert found.defenders == []


def test_without_the_results_no_defender_is_named():
    found = minus_ones_to_check({"js": JAVI}, arouca(), 13, squad=[JAVI])
    assert found.defenders == []


def test_a_squad_midfielder_is_not_named():
    """His -1 on the pitch takes a red card."""
    xeka = make_player("x", Position.MID, 500_000, name="Xeka", club="Estoril")
    found = minus_ones_to_check(
        {"x": xeka},
        {13: round_doc(13, {"Xeka|Estoril": -1})},
        13,
        squad=[xeka],
        conceded={"Estoril": 3},
    )
    assert found.defenders == []


# --- the line the routine keeps -------------------------------------------------


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "check_minus_ones", ROOT / "scripts" / "check_minus_ones.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_line_says_where_to_look_and_where_to_write(script):
    found = ToCheck(
        13,
        {"Casa Pia": ["Patrick Sequeira"], "FC Porto": ["Cláudio Ramos", "Diogo Costa"]},
        [("Javi Sánchez", "Arouca", 3)],
    )
    line = script.describe(found)
    assert "\n" not in line, "the routine keeps one line of each step"
    for expected in ("jornada 13", "Casa Pia", "FC Porto", "Javi Sánchez (Arouca sofreu 3)"):
        assert expected in line
    assert "jogaram" in line and "data/pontuacoes/13.json" in line


def test_a_round_with_nothing_to_check_says_so(script):
    assert script.describe(ToCheck(13, {}, [])) == "jornada 13: nenhum -1 por confirmar"


def test_goals_let_in_reads_both_sides_of_played_matches_only(script):
    fixtures = [
        Fixture(round_number=13, home="Sp. Braga", away="Arouca", home_goals=3, away_goals=2),
        Fixture(round_number=13, home="Estoril", away="Marítimo"),
        Fixture(round_number=12, home="Arouca", away="Nacional", home_goals=0, away_goals=5),
    ]
    assert script.goals_let_in(fixtures, 13) == {"Sp. Braga": 2, "Arouca": 3}


def test_the_routine_runs_it():
    spec = importlib.util.spec_from_file_location("routine", ROOT / "scripts" / "routine.py")
    routine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routine)
    step = next((s for s in routine.STEPS if s.slug == "jogaram"), None)
    assert step is not None, "nothing names the -1s to confirm on a timer"
    assert "scripts/check_minus_ones.py" in step.command
    assert not step.needs_league, "it reads the public market and the round files"
    assert routine.STEPS[-1].slug == "pendentes", "the pending decisions stay last"
