"""Which of the newest round's -1s may be a man who played, in one line.

§10.3(i) pays a man who was not used -1, and a man who played can net -1 too:
a keeper conceding two on a mark of 3, a defender conceding three on a 2. The
email cannot tell them apart, so the season reads every -1 as an absence unless
the round file names him in `jogaram`. Diogo Costa conceded two at Santa Clara
on 5 December, netted -1, and went into round 14 at 0.645 to play instead of
0.982 — the third of his chance gone for two rounds, the window's length.

This says where to look, and never decides. It names every club whose listed
keepers all read -1 in a match the club played — one of them was in goal — and
the squad's defenders who read -1 behind a defence that let in three. Whoever
the press shows on the pitch goes into `jogaram` in data/pontuacoes/<round>.json,
with where it was seen. `scores.minus_ones_to_check` explains both rules.

ONE LINE, ON PURPOSE. The routine keeps only the last line of each step in
data/routine.log, so everything this has to say is in that line.

    python scripts/check_minus_ones.py
    python scripts/check_minus_ones.py --round 13
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from liga_record_mcp.models import FIRST_SCORING_MATCHDAY, Fixture, Position  # noqa: E402
from liga_record_mcp.source import (  # noqa: E402
    LigaRecordClient,
    ManualSquadSource,
    MarketError,
    SiteError,
    load_official_rounds,
)
from liga_record_mcp.source.scores import ToCheck, minus_ones_to_check  # noqa: E402

OFFICIAL_DIR = ROOT / "data" / "pontuacoes"
SQUAD_PATH = ROOT / "data" / "squad.yaml"


def goals_let_in(fixtures: Iterable[Fixture], round_number: int) -> dict[str, int]:
    """Goals each club conceded in that round's played matches.

    The most, for a club with two matches in one round — a postponed one
    rebucketed beside its own — since either could be the -1.
    """
    out: dict[str, int] = {}
    for fixture in fixtures:
        if fixture.round_number != round_number or not fixture.played:
            continue
        out[fixture.home] = max(out.get(fixture.home, 0), fixture.away_goals)
        out[fixture.away] = max(out.get(fixture.away, 0), fixture.home_goals)
    return out


def describe(found: ToCheck) -> str:
    """The one line: where to look, and where to write what is found."""
    number = found.round_number
    if not found.keepers and not found.defenders:
        return f"jornada {number}: nenhum -1 por confirmar"
    parts = []
    if found.keepers:
        parts.append(
            "na baliza do " + ", ".join(found.keepers) + " (todos os GR a -1)"
        )
    if found.defenders:
        parts.append(
            "defesas do plantel: "
            + ", ".join(f"{name} ({club} sofreu {let_in})" for name, club, let_in in found.defenders)
        )
    return (
        f"jornada {number}: confirmar na imprensa quem jogou — "
        + "; ".join(parts)
        + f". Quem jogou entra em «jogaram», data/pontuacoes/{number}.json"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--round",
        type=int,
        help="the round to look at; the newest email on file by default",
    )
    args = parser.parse_args()

    rounds = load_official_rounds(OFFICIAL_DIR, first_round=FIRST_SCORING_MATCHDAY)
    if not rounds:
        raise SystemExit(f"nenhum email em {OFFICIAL_DIR}")
    number = args.round if args.round is not None else max(rounds)
    if number not in rounds:
        raise SystemExit(f"a jornada {number} nao tem email em {OFFICIAL_DIR}")

    squad = ManualSquadSource(SQUAD_PATH).load().squad
    client = LigaRecordClient(timeout=60.0)
    try:
        market = {p.id: p for position in Position for p in client.search(position)}
        fixtures = client.fixtures()
    except (SiteError, MarketError) as exc:
        raise SystemExit(f"nao consegui ler o mercado e o calendario: {exc}")

    found = minus_ones_to_check(
        market,
        rounds,
        number,
        squad=squad.players,
        conceded=goals_let_in(fixtures, number),
    )
    print(describe(found))


if __name__ == "__main__":
    main()
