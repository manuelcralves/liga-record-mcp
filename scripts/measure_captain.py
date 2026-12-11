"""Does the model's armband beat the simple rules a manager would use instead?

§10.3(l) doubles the captain's points, and the model gives the armband to the
starter with the most expected points for the round. Over rounds 6-13 of
2026/27 that made 56 where always-Pavlidis made 63, the whole gap in round 13
(Suárez 3, Pavlidis 21). In round 14 it chose a defender, Bednarek, at 4.84
against Suárez's 4.80 and Pavlidis's 4.67, and was overruled. Eight rounds, one
of them worth 18, cannot say whether the rule is right; two seasons can.

THE RULES, fixed in docs/REVISAO-2026-12-11-capitao.md before the first run:

    M    the model: the most expected points in the eleven, `best_eleven`'s own
    A    the eleven's top-projected forward
    B1   the eleven's forward with the best season number, the ledger's
         `season_rate`: the model's season value, without this week's opponent
    B2   the eleven's forward with the most points per match played this
         season, on three matches at least, otherwise A
    C    never a defender or keeper: the most expected points among the
         eleven's midfielders and forwards
    D    always the same striker: the squad's top-projected forward at
         matchday 6, all season, and A on the days he is not in the eleven

ONE PAIR, ONE DIFFERENCE. The eleven is named once a round by `best_eleven`,
and §11 brings the substitutes on once; each rule only chooses who wears the
armband among those eleven. So two rules' rounds differ by exactly what their
two armbands scored, §11.5's hand-off included, and nothing else can move: no
season branches, and `season_report.py`'s 74-point floor does not apply.

THE SEASONS. 2025/26 and 2024/25, matchdays 6-34, each round forecast only from
the rounds before it with the production estimator, valuation + fixture +
recency, through `projection_halves` and `priced_views` as the transfer
backtest builds it.

THE SQUADS, held all season, 64 a season: the model's opening twenty-three,
Manuel's, and near-optimal twenty-threes, each the opening pick solved again
with every man's season value multiplied by a seeded factor between 0.7 and
1.3. The random legal squads of `starting_squads` are not used: their forwards
are often bench-level, and "always a forward" would lose there for the wrong
reason.

TWO WORLDS, as `measure_insured_eleven.py`: nobody knows who will play, which
peeks at nothing and is where the decision is read; and knows who is out, the
far side of the real bulletin.

THE INTERVAL. The squads share players and one weekend's goals reach every
squad at once, so the 29 x 64 squad-rounds of a season are far from that many
independent answers. Each interval resamples the matchdays and the squads
together, which charges for both.

THE BAR, written before the first run: a rule replaces the model's armband
only if it beats it in both seasons and both worlds, and its pooled 90%
interval in the nobody-knows world is above zero.

    python scripts/measure_captain.py
    python scripts/measure_captain.py --live      (the ledger only, no network)
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from backtest_transfers import (  # noqa: E402
    MATCHDAYS,
    blended,
    prepare,
    priced_views,
    projection_halves,
)
from liga_record_mcp.backtest import ABSENT, appeared, play_round  # noqa: E402
from liga_record_mcp.models import (  # noqa: E402
    FIRST_SCORING_MATCHDAY,
    Player,
    Position,
    Selection,
    Squad,
)
from liga_record_mcp.optimise import best_eleven, best_squad_under_budget  # noqa: E402
from liga_record_mcp.rules import simulate_autosubs  # noqa: E402
from liga_record_mcp.source import LigaRecordClient  # noqa: E402
from replay_valuation import rows_by_round, season_so_far  # noqa: E402

LEDGER = ROOT / "data" / "projections.json"

#: The seasons replayed. Each remembers what `replay_valuation` lets it.
SEASONS = (
    ("2025/26", ROOT / "data" / "last-season.json"),
    ("2024/25", ROOT / "data" / "season-2024-25.json"),
)

#: The rules measured against the model, in the order they are printed.
ARMS = ("A", "B1", "B2", "C", "D")

#: What the manager knows of absences before the round. The first decides.
WORLDS = (("nobody knows", False), ("knows who is out", True))

#: B2's floor: on fewer matches than this a points-per-match is not yet a rate.
MIN_MATCHES = 3

#: How far a near-optimal squad's values stray from the model's: 1 plus or minus.
SPREAD = 0.3

#: Projection gap between the model's man and the rule's, by upper bound.
GAPS = ((0.5, "<0.5"), (1.0, "0.5-1"), (float("inf"), "1+"))

#: How far below every fit man `play_round` ranks one known to be out.
KNOWN_OUT = 1000.0

#: The coverage of every interval printed.
LEVEL = 0.90


def pick(
    arm: str,
    starters: Sequence[str],
    position: Mapping[str, Position],
    forecast: Mapping[str, float],
    season: Mapping[str, float],
    rate: Mapping[str, float | None],
    striker: str | None,
) -> str:
    """Who wears the armband under one rule, from the eleven already named.

    Every tie goes to the higher forecast and then the id, so a run repeats.
    """

    def best(pool: Sequence[str], key: Callable[[str], float]) -> str:
        return max(pool, key=lambda i: (key(i), forecast[i], i))

    forwards = [i for i in starters if position[i] is Position.FWD]
    if not forwards:
        # §6.13 has no shape without one, so this is a broken sheet.
        raise ValueError("an eleven without a forward")
    top_forward = best(forwards, lambda i: forecast[i])
    if arm == "A":
        return top_forward
    if arm == "B1":
        return best(forwards, lambda i: season.get(i, ABSENT))
    if arm == "B2":
        rated = [i for i in forwards if rate.get(i) is not None]
        return best(rated, lambda i: rate[i]) if rated else top_forward
    if arm == "C":
        outfield = [i for i in starters if position[i] in (Position.MID, Position.FWD)]
        return best(outfield, lambda i: forecast[i])
    if arm == "D":
        return striker if striker in starters else top_forward
    raise ValueError(f"no rule called {arm!r}")


def armband(
    captain: str, came_on: Mapping[str, str], actual: Mapping[str, float]
) -> float:
    """What the armband scored: §11.5 hands it to whoever came on for him.

    A captain who did not play and was not replaced keeps it, and his -1 is
    doubled like anything else.
    """
    return actual.get(came_on.get(captain, captain), ABSENT)


def per_match(record: Mapping[str, Mapping[str, Any]]) -> dict[str, float | None]:
    """Points per match played, from `season_so_far`; None under MIN_MATCHES."""
    return {
        i: row["points"] / row["played"] if row["played"] >= MIN_MATCHES else None
        for i, row in record.items()
    }


def one_round(
    squad_ids: Sequence[str],
    market: Mapping[str, Player],
    history: Mapping[str, Mapping[int, float]],
    matchday: int,
    forecast: Mapping[str, float],
    *,
    knows: bool,
    season: Mapping[str, float],
    rate: Mapping[str, float | None],
    striker: str | None,
) -> dict[str, Any]:
    """One squad's round: every rule's armband on the same eleven.

    The sheet and the substitutions are built the way `play_round` builds them
    and checked against it to the point, because a measurement of a copy would
    be a measurement of something else.
    """
    actual = {i: history.get(i, {}).get(matchday, ABSENT) for i in squad_ids}
    expected = {i: forecast.get(i, ABSENT) for i in squad_ids}
    if knows:
        expected = {
            i: (v if appeared(history, i, matchday) else v - KNOWN_OUT)
            for i, v in expected.items()
        }
    rows = [
        {"id": i, "position": market[i].position, "value": market[i].value}
        for i in squad_ids
    ]
    sheet = best_eleven(rows, expected)
    if sheet is None:
        raise ValueError("this squad cannot field a legal XI")
    starters = list(sheet["starters"])
    result = simulate_autosubs(
        Squad(team_id=0, team_name="replay", players=tuple(market[i] for i in squad_ids)),
        Selection(
            starters=tuple(starters),
            bench=tuple(sheet["bench"]),
            captain=sheet["captain"],
            coach_id="replay",
        ),
        [i for i in starters if not appeared(history, i, matchday)],
    )
    came_on = {swap.out_id: swap.in_id for swap in result.substitutions}

    total = sum(actual[came_on.get(i, i)] for i in starters) + armband(
        sheet["captain"], came_on, actual
    )
    harness = play_round(
        squad_ids, market, history, matchday, forecast=forecast, knows_availability=knows
    )["points"]
    if abs(total - harness) > 1e-9:
        raise AssertionError(f"matchday {matchday}: {total} here, {harness} in play_round")

    position = {i: market[i].position for i in starters}
    picks = {"M": sheet["captain"]}
    for arm in ARMS:
        picks[arm] = pick(arm, starters, position, expected, season, rate, striker)
    every = [armband(i, came_on, actual) for i in starters]
    return {
        "picks": picks,
        "scored": {arm: armband(c, came_on, actual) for arm, c in picks.items()},
        "gap": {arm: expected[picks["M"]] - expected[c] for arm, c in picks.items()},
        "random": mean(every),
        "hindsight": max(every),
        "captain": (position[picks["M"]], expected[picks["M"]], actual[picks["M"]]),
    }


def squads(
    season: Mapping[str, float],
    rows: Sequence[Mapping[str, Any]],
    mine: Sequence[str],
    paths: int,
    seed: int,
) -> list[tuple[str, tuple[str, ...]]]:
    """The twenty-threes a season is played with, the same for every rule.

    `season` is each man's season value before the first scoring round. The
    model's own pick comes first and Manuel's second; the rest re-solve the
    model's with every value moved by a seeded factor, and a draw that repeats
    a squad already held is drawn again, so no squad counts twice.
    """
    whole = len(MATCHDAYS)
    model = best_squad_under_budget(rows, {i: v * whole for i, v in season.items()})
    if model is None:
        raise SystemExit("the market cannot field a legal twenty-three")
    found = [("the model's opening 23", tuple(model["players"])), ("Manuel's 23", tuple(mine))]
    held = {frozenset(ids) for _, ids in found}
    rng = random.Random(seed)
    for _ in range(20 * paths):
        if len(found) >= paths:
            break
        moved = {i: v * whole * rng.uniform(1 - SPREAD, 1 + SPREAD) for i, v in season.items()}
        drawn = best_squad_under_budget(rows, moved)
        if drawn is None or frozenset(drawn["players"]) in held:
            continue
        held.add(frozenset(drawn["players"]))
        found.append((f"near-optimal {len(found) - 1}", tuple(drawn["players"])))
    if len(found) < paths:
        raise SystemExit(f"only {len(found)} distinct squads in {20 * paths} draws")
    return found


def measure_season(
    path: Path, live: Mapping[str, Player], paths: int, seed: int
) -> dict[str, Any]:
    """Every squad through every round of one season, in both worlds."""
    history, minutes, cells, table, market, rows, mine = prepare(live, path)
    halves = projection_halves("valuation", history, minutes, cells, path)
    forecast, _, _ = priced_views(halves, table, 1)
    season = {m: blended(halves[m][0], halves[m][1]) for m in MATCHDAYS}
    by_round = rows_by_round(json.loads(path.read_text(encoding="utf-8"))["players"])
    rates = {
        m: per_match(season_so_far(by_round, first=1, upto=m, every_round=True))
        for m in MATCHDAYS
    }
    starts = squads(season[MATCHDAYS[0]], rows, mine, paths, seed)

    grids: dict[str, list[list[dict[str, Any]]]] = {}
    for world, knows in WORLDS:
        grid = []
        for _, squad_ids in starts:
            forwards = [i for i in squad_ids if market[i].position is Position.FWD]
            striker = max(
                forwards, key=lambda i: (forecast[MATCHDAYS[0]].get(i, ABSENT), i)
            )
            grid.append(
                [
                    one_round(
                        squad_ids, market, history, m, forecast[m], knows=knows,
                        season=season[m], rate=rates[m], striker=striker,
                    )
                    for m in MATCHDAYS
                ]
            )
        grids[world] = grid
    return {"grids": grids, "players": len(market), "squads": len(starts)}


def resamples(
    squads_n: int, rounds_n: int, draws: int, rng: random.Random
) -> list[tuple[Counter, Counter]]:
    """The two-way bootstrap's draws: squads and matchdays, each with replacement."""
    return [
        (
            Counter(rng.randrange(squads_n) for _ in range(squads_n)),
            Counter(rng.randrange(rounds_n) for _ in range(rounds_n)),
        )
        for _ in range(draws)
    ]


def resampled_mean(grid: Sequence[Sequence[float]], draw: tuple[Counter, Counter]) -> float:
    """The grid's mean over one draw of squads and matchdays, multiplicities kept."""
    by_squad, by_round = draw
    total = sum(
        times * sum(again * grid[k][m] for m, again in by_round.items())
        for k, times in by_squad.items()
    )
    return total / (sum(by_squad.values()) * sum(by_round.values()))


def interval(means: Sequence[float]) -> tuple[float, float]:
    """The central LEVEL of the resampled means, as many draws left out each side.

    Rounded, not truncated: (1 - 0.9) / 2 is 0.0499... in floating point, and
    truncating it left 99 draws below the interval and 100 above.
    """
    ordered = sorted(means)
    tail = round((1 - LEVEL) / 2 * len(ordered))
    return ordered[tail], ordered[len(ordered) - 1 - tail]


def live_rounds(ledger: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every rule on the sheets Manuel filed, from the ledger's own numbers.

    The projections are the ones written before each lock, so nothing here
    knows the result. The model's man is the advised captain. B2 counts the
    ledger's own earlier rounds, a round played being one whose email did not
    say -1, the reading `stats.classify_appearance` makes. A round is left out
    until every starter filed has a score.
    """
    rounds = ledger["rounds"]
    numbers = sorted(int(n) for n in rounds)
    opening = rounds[str(FIRST_SCORING_MATCHDAY)]["players"]
    striker = max(
        (i for i, row in opening.items() if row["position"] == Position.FWD.value),
        key=lambda i: (opening[i]["projected"], i),
    )
    out = []
    for number in numbers:
        entry = rounds[str(number)]
        filed, advised, players = entry.get("filed"), entry.get("advised"), entry["players"]
        if number < FIRST_SCORING_MATCHDAY or not filed or not advised:
            continue
        starters = list(filed["starters"])
        if any(players[i].get("actual") is None for i in starters):
            continue
        actual = {
            i: ABSENT if row.get("actual") is None else float(row["actual"])
            for i, row in players.items()
        }
        squad = Squad(
            team_id=0,
            team_name="ledger",
            players=tuple(
                Player(
                    id=i, name=row["name"], position=Position(row["position"]),
                    club=row["club"], value=row["value"], initial_value=row["value"],
                )
                for i, row in players.items()
            ),
        )
        forecast = {i: float(players[i]["projected"]) for i in starters}
        model = advised["captain"]
        if model not in starters:
            model = max(starters, key=lambda i: (forecast[i], i))
        result = simulate_autosubs(
            squad,
            Selection(
                starters=tuple(starters), bench=tuple(filed["bench"]),
                captain=model, coach_id="ledger",
            ),
            [i for i in starters if actual[i] == ABSENT],
        )
        came_on = {swap.out_id: swap.in_id for swap in result.substitutions}

        rate: dict[str, float | None] = {}
        for i in starters:
            earlier = [
                float(rounds[str(n)]["players"][i]["actual"])
                for n in numbers
                if n < number
                and i in rounds[str(n)]["players"]
                and rounds[str(n)]["players"][i].get("actual") is not None
            ]
            played = [p for p in earlier if p != ABSENT]
            rate[i] = sum(played) / len(played) if len(played) >= MIN_MATCHES else None

        position = {i: Position(players[i]["position"]) for i in starters}
        season = {i: float(players[i]["season_rate"]) for i in starters}
        picks = {"M": model}
        for arm in ARMS:
            picks[arm] = pick(arm, starters, position, forecast, season, rate, striker)
        out.append(
            {
                "round": number,
                "picks": picks,
                "filed": filed.get("captain"),
                "scored": {arm: armband(c, came_on, actual) for arm, c in picks.items()},
                "names": {i: row["name"] for i, row in players.items()},
            }
        )
    return out


def live_totals(rounds: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """What each rule's armband added up to over the rounds given."""
    return {arm: sum(r["scored"][arm] for r in rounds) for arm in ("M", *ARMS)}


def print_live(rounds: Sequence[Mapping[str, Any]]) -> None:
    arms = ("M", *ARMS)
    print("2026/27 AS FILED (data/projections.json): what each rule's armband scored")
    print("  round " + "".join(f"{arm:<17}" for arm in arms))
    for r in rounds:
        cells = []
        for arm in arms:
            captain = r["picks"][arm]
            name = r["names"][captain][:12]
            cells.append(f"{name:<12}{r['scored'][arm]:>3.0f}  ")
        print(f"  {r['round']:<5} " + "".join(cells))
    totals = live_totals(rounds)
    print("  total " + "".join(f"{'':<12}{totals[arm]:>3.0f}  " for arm in arms))
    filed_differs = [r["round"] for r in rounds if r["filed"] != r["picks"]["M"]]
    print(
        "  the armband filed was the model's in every round"
        if not filed_differs
        else f"  the armband filed differed from the model's in rounds {filed_differs}"
    )


def gap_bin(gap: float) -> str:
    """The label of the bin a projection gap falls in."""
    return next(label for bound, label in GAPS if gap < bound)


def report(results: Mapping[str, Mapping[str, Any]], draws: int, seed: int) -> None:
    """Every season and world, then both seasons together, then the bar."""
    rng = random.Random(seed)
    # One set of resamples a season, shared by every rule and both worlds, so
    # the rules are compared on the same draws.
    drawn = {
        label: resamples(result["squads"], len(MATCHDAYS), draws, rng)
        for label, result in results.items()
    }
    means: dict[tuple[str, str, str], list[float]] = {}
    average: dict[tuple[str, str, str], float] = {}

    for label, result in results.items():
        for world, _ in WORLDS:
            grid = result["grids"][world]
            cells = [c for row in grid for c in row]
            print(f"\n{label}, {world}: {len(grid)} squads x {len(MATCHDAYS)} rounds")
            print(
                f"  the armband a round: model {mean(c['scored']['M'] for c in cells):.2f}, "
                f"a random starter {mean(c['random'] for c in cells):.2f}, "
                f"hindsight {mean(c['hindsight'] for c in cells):.2f}"
            )
            print(
                "  rule  a round  90% interval       a season  differs  when it differs"
                "      by gap  " + "  ".join(f"{label_:>12}" for _, label_ in GAPS)
            )
            for arm in ARMS:
                d = [[c["scored"][arm] - c["scored"]["M"] for c in row] for row in grid]
                means[(label, world, arm)] = [resampled_mean(d, draw) for draw in drawn[label]]
                average[(label, world, arm)] = mean(x for row in d for x in row)
                lo, hi = interval(means[(label, world, arm)])
                apart = [
                    (c["scored"][arm] - c["scored"]["M"], c["gap"][arm])
                    for c in cells
                    if c["picks"][arm] != c["picks"]["M"]
                ]
                when = f"{mean(x for x, _ in apart):+.2f} on {len(apart):>4}" if apart else "never"
                by_gap = []
                for _, name in GAPS:
                    inside = [x for x, g in apart if gap_bin(g) == name]
                    by_gap.append(
                        f"{mean(inside):+.2f} ({len(inside):>3})" if inside else f"{'-':>12}"
                    )
                print(
                    f"  {arm:<4}{average[(label, world, arm)]:+7.2f}  {lo:+6.2f} to {hi:+6.2f}  "
                    f"{average[(label, world, arm)] * len(MATCHDAYS):+8.1f}  "
                    f"{len(apart) / len(cells):6.0%}  {when:>17}          "
                    + "  ".join(f"{b:>12}" for b in by_gap)
                )
            if world == WORLDS[0][0]:
                print("  the model's captains by position: how many, projected, scored")
                for position in Position:
                    worn = [c["captain"] for c in cells if c["captain"][0] is position]
                    if worn:
                        print(
                            f"    {position.value:<4}{len(worn):>6}"
                            f"{mean(p for _, p, _ in worn):>8.2f}{mean(s for _, _, s in worn):>8.2f}"
                        )

    labels = list(results)
    sizes = {label: results[label]["squads"] * len(MATCHDAYS) for label in labels}
    pooled: dict[tuple[str, str], tuple[float, float]] = {}
    for world, _ in WORLDS:
        print(f"\nBOTH SEASONS, {world}")
        print("  rule  a round  90% interval       a season")
        for arm in ARMS:
            joined = [
                sum(means[(label, world, arm)][j] * sizes[label] for label in labels)
                / sum(sizes.values())
                for j in range(draws)
            ]
            centre = sum(average[(label, world, arm)] * sizes[label] for label in labels) / sum(
                sizes.values()
            )
            pooled[(world, arm)] = interval(joined)
            lo, hi = pooled[(world, arm)]
            print(
                f"  {arm:<4}{centre:+7.2f}  {lo:+6.2f} to {hi:+6.2f}  "
                f"{centre * len(MATCHDAYS):+8.1f}"
            )

    decides = WORLDS[0][0]
    print(
        "\nTHE BAR: positive in both seasons and both worlds, "
        f"and the pooled {decides} interval above zero"
    )
    print(
        "  rule  "
        + "  ".join(f"{label} {world[:6]:<6}" for label in labels for world, _ in WORLDS)
        + "   pooled interval"
    )
    for arm in ARMS:
        signs = [average[(label, world, arm)] for label in labels for world, _ in WORLDS]
        lo, hi = pooled[(decides, arm)]
        clears = all(x > 0 for x in signs) and lo > 0
        print(
            f"  {arm:<4}  "
            + "  ".join(f"{x:>+14.2f}" for x in signs)
            + f"   {lo:+.2f} to {hi:+.2f}   {'CLEARS' if clears else 'does not clear'}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--paths", type=int, default=64, help="squads a season")
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--draws", type=int, default=2000, help="bootstrap resamples")
    parser.add_argument(
        "--live",
        action="store_true",
        help="only the 2026/27 rounds in the ledger: no network, no season files",
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    print_live(live_rounds(json.loads(LEDGER.read_text(encoding="utf-8"))))
    if args.live:
        return

    for _, path in SEASONS:
        if not path.exists():
            # Read silently, a missing 2024/25 would also leave 2025/26 with
            # no archive to remember: a different model, not a smaller test.
            raise SystemExit(f"no {path}: copy it from the main checkout's data/")
    client = LigaRecordClient(timeout=60.0)
    live = {p.id: p.as_player() for position in Position for p in client.search(position)}
    results = {}
    for label, path in SEASONS:
        results[label] = measure_season(path, live, args.paths, args.seed)
        print(f"\n{label}: {results[label]['players']} players, {results[label]['squads']} squads")
    report(results, args.draws, args.seed)


if __name__ == "__main__":
    main()
