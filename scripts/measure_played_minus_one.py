"""What a played -1 costs the model, and what reading it back is worth.

§10.3(i) pays a man who was not used -1, and a man who played can net -1 too —
a keeper conceding two on a mark of 3, a defender conceding three on a 2. The
weekly email cannot tell them apart, so the season the model reads (from
matchday 6, `source/scores.py`) takes every -1 for an absence. Diogo Costa
conceded two at Santa Clara on 5 December 2026 and went into round 14 at 0.645
to play instead of 0.982.

The two rebuilt seasons know who played, from zerozero's minutes. So each is
replayed four ways, differing only in how the current season's rounds from 6
on are read, and scored on the same player-rounds against what happened:

    truth                     who played, as zerozero says
    email                     every played -1 read as an absence, as today
    email, keepers fixed      the same, but every keeper read right — what
                              `jogaram` and the keeper check can reach
    email, ambiguous struck   the inference refused on 11/12/2026: a -1 his
                              club's result made possible for a man who
                              played (keeper: two conceded, defender: three)
                              is no round at all

Twice: through `advice.valuation`, the model that advises (recent rule, this
season from round 1, as `replay_valuation.py` replays it), and through the
harness's own estimators (`measure_projection_accuracy.py`).

THE ANSWER, 11/12/2026, r over matchdays 7-34:

                                 2025/26     2024/25
    truth                         0.5200      0.5226
    email                         0.5158      0.5204
    email, keepers fixed          0.5158      0.5218
    email, ambiguous struck       0.5172      0.5173

Reading every played -1 right is worth +0.0041 and +0.0022, about the +0.003
bar, and most of it is not the keepers: read right alone, they are worth
-0.0000 and +0.0014 in aggregate, though their own Brier falls from 0.085 to
0.075 and from 0.096 to 0.077. The inference loses 0.0031 on 2024/25 and was
refused. The harness tells the same story over matchdays 6-34: every -1 read
right gains +0.0018 to +0.0039, the keepers alone -0.0006 to +0.0012.

AND HOW OFTEN A -1 IS AMBIGUOUS. A keeper who played nets -1 only behind
exactly two conceded — 25% and 45% of the keepers' -1s there were a match, and
none at 0, 1 or 3+. A defender, behind three or more: 39% and 31%.

    python scripts/measure_played_minus_one.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import measure_projection_accuracy as harness  # noqa: E402
import replay_valuation as replay  # noqa: E402
from liga_record_mcp.advice import valuation  # noqa: E402
from liga_record_mcp.backtest import adjusted_projection, two_part_projection  # noqa: E402
from liga_record_mcp.models import FIRST_SCORING_MATCHDAY, LAST_MATCHDAY, Position  # noqa: E402
from liga_record_mcp.source.last_season import archive_records  # noqa: E402
from liga_record_mcp.source.scores import DEFENDER_MINUS_ONE_CONCEDED  # noqa: E402
from liga_record_mcp.stats import UNUSED_PENALTY  # noqa: E402

DATA = ROOT / "data"
ABSENT = float(UNUSED_PENALTY)

#: Where the emails begin. Rounds 1-5 of this season are zerozero's rebuild in
#: the live model, which knows who played, so only these are misread.
EMAILS_FROM = FIRST_SCORING_MATCHDAY

#: The fewest goals conceded behind which a played -1 is possible — the line
#: the refused inference struck at. Midfielders and forwards need a red card.
REACHABLE = {Position.GK: 2, Position.DEF: DEFENDER_MINUS_ONE_CONCEDED}

EMAIL = "email"
KEEPERS = "email, keepers fixed"
STRUCK = "email, ambiguous struck"


def as_the_email_reads(
    season: Mapping[str, Mapping[int, Mapping[str, Any]]],
    positions: Mapping[str, Position],
    *,
    keepers_known: bool = False,
) -> dict[str, dict[int, Mapping[str, Any]]]:
    """The season with every played -1 from `EMAILS_FROM` on read as an absence.

    With `keepers_known`, every one but the keepers'. A copy: the rows passed
    in are left as they were.
    """
    out: dict[str, dict[int, Mapping[str, Any]]] = {}
    for player_id, rows in season.items():
        keeper = positions[player_id] is Position.GK
        copied: dict[int, Mapping[str, Any]] = {}
        for number, row in rows.items():
            if (
                number >= EMAILS_FROM
                and row.get("used")
                and float(row["points"]) == ABSENT
                and not (keepers_known and keeper)
            ):
                row = {**row, "used": False}
            copied[number] = row
        out[player_id] = copied
    return out


def minutes_as_the_email_reads(
    points: Mapping[str, Mapping[int, float]],
    minutes: Mapping[str, Mapping[int, int]],
    cells: Mapping[str, tuple[str, str]],
    *,
    keepers_known: bool = False,
) -> dict[str, dict[int, int]]:
    """The harness's minutes with every played -1 from `EMAILS_FROM` on zeroed.

    The harness reads "he played" from minutes, so zeroing them is how it reads
    a round the way the email does.
    """
    out = {player_id: dict(by_round) for player_id, by_round in minutes.items()}
    for player_id, by_round in points.items():
        keeper = cells.get(player_id, ("", ""))[1] == Position.GK.value
        for number, value in by_round.items():
            if (
                number >= EMAILS_FROM
                and value == ABSENT
                and out.get(player_id, {}).get(number, 0) > 0
                and not (keepers_known and keeper)
            ):
                out[player_id][number] = 0
    return out


def conceded_by_round(loaded: Mapping[str, Mapping[str, Any]]) -> dict[tuple[str, int], int]:
    """Goals each club let in, by (club, round), from any row of the rebuild."""
    out: dict[tuple[str, int], int] = {}
    for player in loaded.values():
        for match in player.get("matches") or ():
            if not match.get("absent"):
                out.setdefault((match["club"], int(match["round"])), match["conceded"])
    return out


def struck_where_ambiguous(
    season: Mapping[str, Mapping[int, Mapping[str, Any]]],
    positions: Mapping[str, Position],
    conceded: Mapping[tuple[str, int], int],
    *,
    first: int,
    upto: int,
) -> dict[str, dict[str, Any]]:
    """`replay.season_so_far` over every round, but a -1 from `EMAILS_FROM` on
    that his club's result made possible for a man who played is no round."""
    out: dict[str, dict[str, Any]] = {}
    for player_id, rows in season.items():
        need = REACHABLE.get(positions[player_id])
        took_part: dict[int, bool] = {}
        points = 0.0
        for number in range(first, upto):
            row = rows.get(number)
            used = row is not None and bool(row.get("used"))
            if number >= EMAILS_FROM and not used and need is not None:
                club = (row or {}).get("club") or replay.club_before(rows, number)
                let_in = conceded.get((club, number))
                if let_in is not None and let_in >= need:
                    continue
            took_part[number] = used
            if used:
                points += float(row["points"])
        if took_part:
            out[player_id] = {
                "played": sum(took_part.values()),
                "points": points,
                "available": len(took_part),
                "rounds": took_part,
            }
    return out


def replay_readings(season, positions, archive, conceded, rounds: range):
    """Each reading's scored player-rounds, in `replay_valuation`'s shape."""
    readings = {
        "truth": season,
        EMAIL: as_the_email_reads(season, positions),
        KEEPERS: as_the_email_reads(season, positions, keepers_known=True),
    }
    scored: dict[str, list[replay.Scored]] = {name: [] for name in (*readings, STRUCK)}
    for upto in rounds:
        players = {
            player_id: SimpleNamespace(
                club=replay.club_before(rows, upto), position=positions[player_id]
            )
            for player_id, rows in season.items()
        }
        truths = {}
        for player_id, rows in season.items():
            row = rows.get(upto)
            truths[player_id] = (
                (float(row["points"]), bool(row.get("used"))) if row is not None else (ABSENT, False)
            )
        currents = {
            name: replay.season_so_far(reading, first=1, upto=upto, every_round=True)
            for name, reading in readings.items()
        }
        currents[STRUCK] = struck_where_ambiguous(
            readings[EMAIL], positions, conceded, first=1, upto=upto
        )
        for name, current in currents.items():
            view = valuation(players, archive, current, recency=True)
            for player_id, (truth, used) in truths.items():
                entry = view[player_id]
                scored[name].append(
                    (player_id, upto, truth, entry["expected"], entry["playing"], used)
                )
    return scored


def minus_one_readings(season, positions, conceded, position: Position) -> Counter:
    """(goals conceded, played?) over every -1 a man of `position` reads in a
    round his club played, the way the email reads it: no row is a -1."""
    counts: Counter = Counter()
    for player_id, rows in season.items():
        if positions[player_id] is not position:
            continue
        for number in range(1, LAST_MATCHDAY + 1):
            row = rows.get(number)
            club = (row or {}).get("club") or replay.club_before(rows, number)
            if (club, number) not in conceded:
                continue
            used = row is not None and bool(row.get("used"))
            if used and float(row["points"]) != ABSENT:
                continue
            let_in = conceded[(club, number)]
            counts[(min(let_in, 3), used)] += 1
    return counts


def share_of_appearances(season, positions, position: Position) -> tuple[int, int]:
    """(appearances, of them ending on -1) for the men of `position`."""
    played = minus_one = 0
    for player_id, rows in season.items():
        if positions[player_id] is not position:
            continue
        for row in rows.values():
            if row.get("used"):
                played += 1
                minus_one += float(row["points"]) == ABSENT
    return played, minus_one


def show_replay(data: Path, label, season_name, archive_name, *, draws: int) -> None:
    loaded = json.loads((data / season_name).read_text(encoding="utf-8"))["players"]
    season = replay.rows_by_round(loaded)
    positions = {i: Position(loaded[i]["position"]) for i in season}
    archive = archive_records(data, names=(archive_name,)) if archive_name else {}
    conceded = conceded_by_round(loaded)
    rounds = range(replay.FIRST_PREDICTED, LAST_MATCHDAY + 1)
    keepers = {i for i in season if positions[i] is Position.GK}

    print(f"\n{label}, archive {archive_name or 'none'} — advice.valuation, recent rule")
    print(
        f"  {'reading':<26}{'r 7-12':>9}{'r 13-34':>9}{'r 7-34':>9}"
        f"{'error':>8}{'brier':>8}{'GK r':>8}{'GK brier':>10}"
    )
    scored = replay_readings(season, positions, archive, conceded, rounds)
    for name, rows in scored.items():
        whole = replay.summary(rows, 7, 34)
        gk = replay.summary(replay.only(rows, keepers), 7, 34)
        print(
            f"  {name:<26}{replay.summary(rows, 7, 12)['r']:>9.4f}"
            f"{replay.summary(rows, 13, 34)['r']:>9.4f}{whole['r']:>9.4f}"
            f"{whole['error']:>8.3f}{whole['brier']:>8.4f}{gk['r']:>8.4f}{gk['brier']:>10.4f}"
        )
    for better in ("truth", KEEPERS, STRUCK):
        cells = []
        for window, low, high in (("7-12", 7, 12), ("7-34", 7, 34)):
            gain = (
                replay.summary(scored[better], low, high)["r"]
                - replay.summary(scored[EMAIL], low, high)["r"]
            )
            spread = replay.gain_interval(scored[better], scored[EMAIL], low, high, draws=draws)
            cells.append(f"{window} {gain:+.4f} (90%: {spread[0]:+.4f} to {spread[1]:+.4f})")
        print(f"  {better} over {EMAIL}: " + "   ".join(cells))

    for position in (Position.GK, Position.DEF):
        played, minus_one = share_of_appearances(season, positions, position)
        print(
            f"  {position.value}: {minus_one} of {played} appearances ended on -1 "
            f"({minus_one / played:.1%})"
        )
        counts = minus_one_readings(season, positions, conceded, position)
        print(f"  {position.value} reading -1 where the club played, by goals conceded:")
        for let_in in range(4):
            played, absent = counts[(let_in, True)], counts[(let_in, False)]
            if played + absent:
                band = f"{let_in}+" if let_in == 3 else str(let_in)
                print(
                    f"    {band:>3}: {played + absent:5d} readings, "
                    f"{played:4d} played ({played / (played + absent):.1%})"
                )


def show_harness(data: Path, season_name: str, archive_name: str | None) -> None:
    points, minutes, cells, _, table, cards = harness.load(
        data / season_name, data / archive_name if archive_name else None
    )
    readings = {
        "truth": minutes,
        EMAIL: minutes_as_the_email_reads(points, minutes, cells),
        KEEPERS: minutes_as_the_email_reads(points, minutes, cells, keepers_known=True),
    }
    estimators = {
        "plays x returns": lambda mins, upto: two_part_projection(points, mins, cells, upto=upto),
        "fixture + bans": lambda mins, upto: adjusted_projection(
            points, mins, cells, upto=upto, fixtures=table, cards=cards
        ),
    }
    print(
        f"\n{season_name}, archive {archive_name or 'none'} — the harness, "
        f"r over {harness.FIRST_PREDICTED}-{LAST_MATCHDAY}"
    )
    for estimator, build in estimators.items():
        r = {}
        for reading, mins in readings.items():
            pairs = []
            for matchday in range(harness.FIRST_PREDICTED, LAST_MATCHDAY + 1):
                view = build(mins, matchday)
                pairs.extend((by_round[matchday], view[i]) for i, by_round in points.items())
            r[reading] = replay.correlation(pairs)
        print(
            f"  {estimator:<16}"
            + "".join(f"  {reading} {value:.4f}" for reading, value in r.items())
            + f"   all fixed {r['truth'] - r[EMAIL]:+.4f}   keepers {r[KEEPERS] - r[EMAIL]:+.4f}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--draws", type=int, default=replay.DRAWS, help="bootstrap resamples")
    parser.add_argument(
        "--data",
        type=Path,
        default=DATA,
        help="the folder holding the rebuilt seasons; they are gitignored, so "
        "a worktree must point at the main checkout's data/",
    )
    args = parser.parse_args()
    for label, season_name, archive_name in replay.SEASONS:
        if not (args.data / season_name).is_file():
            raise SystemExit(
                f"no {args.data / season_name} — run scripts/build_last_season.py first"
            )
        show_replay(args.data, label, season_name, archive_name, draws=args.draws)
    show_harness(args.data, "last-season.json", None)
    show_harness(args.data, "last-season.json", "season-2024-25.json")
    show_harness(args.data, "season-2024-25.json", None)


if __name__ == "__main__":
    main()
