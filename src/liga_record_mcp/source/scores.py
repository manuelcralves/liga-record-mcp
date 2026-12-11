"""This season, read from the weekly score emails — one file per round.

WHY THIS EXISTS. On 15 September 2026 Liga Record put every player's
`points_total` back to zero for the official phase: 542 players of 542 carried
exactly their matchday-6 score, and Pavlidis went from 40 to 9. Everything that
read a season out of that total — `points_total / matches` and
`points_total + (available - appearances)` — quietly began to see nine points
in six matches, and nothing errored.

The weekly email is the one source that says which round its numbers belong to,
and it scores every player for that round alone. So the season is built from
`data/pontuacoes/<round>.json`, round by round, and the site's total is kept
only as a cross-check: `consistency_problems` names every way the two disagree,
and the ledger refuses to record while there are any.

HOW A ROUND IS READ.

  * A club in `adiados` or `anulados_15_3` had no match worth reading: all its
    players read 0 whether or not they took the field, so the round counts for
    none of them.
  * -1 is §10.3(i)'s mark for a player who was not used: available, not played
    — unless the round file names him in `jogaram`, below.
  * Every other score, 0 included, is a player who played. Zero is a real
    score — Lekovic made 0 for E. Amadora on matchday 6.
  * A player absent from a round's email was not on the league's list that
    round, and the round does not count for him.

A MAN WHO PLAYED CAN NET -1 TOO, and it is not rare. A keeper who concedes two
on a mark of 3 makes exactly -1, and so does a defender who concedes three on a
2. Checked against zerozero's minutes, 23 men who took the field in rounds 6
and 7 scored -1 in the emails — about 4% of those who played — and every one
of them read as dropped. In the two rebuilt seasons it is 6-10% of a keeper's
appearances and 5-7% of a defender's; a midfielder or a forward gets there
only with a red card. Diogo Costa conceded two at Santa Clara on
5 December, netted -1, and went into round 14 at 0.645 to play instead of
0.982.

The email cannot tell the two apart, so the round file says it, by hand, as it
does for §15.3: `jogaram` maps each "name|club" key, as the email writes it, to
where it was seen. A list of keys is read too. `load_official_rounds` refuses
an entry that is not in the round, that did not score exactly -1 (any other
score already reads as a match), or whose club had no match.

What to write there comes from `minus_ones_to_check`, which names the clubs
whose every keeper reads -1 in a match the club played — one of them was in
goal — and the squad's defenders who read -1 behind a defence that let in
three. It points and never decides: the press says who played.

MEASURED, AND WORTH SAYING PLAINLY: in aggregate this buys nothing. Reading
every played -1 correctly is worth +0.0041 and +0.0022 of correlation on the
two rebuilt seasons, about the +0.003 bar, and most of it is in outfield men
the email gives no handle on. The keepers alone — what a list kept by hand can
reach — are worth -0.0000 and +0.0014. What the list buys is the one man it
names, who otherwise loses a third of his chance of playing for two rounds
running. Inferring "played" from the result instead, by striking any -1 the
score made possible, lost 0.0031 on 2024/25 and was refused.
`scripts/measure_played_minus_one.py` repeats all of it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ..models import Fixture, Position
from ..stats import UNUSED_PENALTY
from .base import SquadSourceError


def score_key(name: str, club: str) -> str:
    """How the email files key a player. Names repeat across clubs: matchday 6
    had two Samu, two Robinho, two Pedro Santos and two João Carvalho."""
    return f"{name}|{club}"


def load_official_rounds(
    directory: str | Path, *, first_round: int
) -> dict[int, dict[str, Any]]:
    """Every round filed in `directory` from `first_round` on, keyed by round.

    Files are named by round number. Anything else in the folder, and every
    round before `first_round`, is left alone: the trial rounds were filed for
    the squad only and describe a points table the site has since erased. A
    file that cannot be read, or that claims to be a different round from its
    name, fails loudly — a season quietly short of a round is the failure this
    module exists to prevent.
    """
    folder = Path(directory)
    rounds: dict[int, dict[str, Any]] = {}
    if not folder.is_dir():
        return rounds
    for file in sorted(folder.glob("*.json")):
        if not file.stem.isdigit() or int(file.stem) < first_round:
            continue
        try:
            doc = json.loads(file.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SquadSourceError(f"{file} is not valid JSON: {exc}") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("jogadores"), dict):
            raise SquadSourceError(f"{file} has no 'jogadores' table")
        if int(doc.get("ronda", -1)) != int(file.stem):
            raise SquadSourceError(
                f"{file} says it is round {doc.get('ronda')}, not {file.stem}"
            )
        _check_played_anyway(file, doc)
        rounds[int(file.stem)] = doc
    return rounds


def _check_played_anyway(file: Path, doc: Mapping[str, Any]) -> None:
    """Refuse a `jogaram` entry that cannot be what it claims.

    It is written by hand, so it is checked the way the module checks the rest
    of a round: loudly. A name that is not in the round is a typo, and a typo
    would quietly do nothing. A score other than -1 already reads as a match,
    so listing it means the wrong man or the wrong round. And a club without a
    match had no keeper in goal for anyone to see.
    """
    listed = doc.get("jogaram")
    if listed is None:
        return
    if not isinstance(listed, (list, dict)):
        raise SquadSourceError(
            f"{file}: 'jogaram' must list name|club keys, not be a "
            f"{type(listed).__name__}"
        )
    table = doc["jogadores"]
    without = _without_a_match(doc)
    for key in listed:
        if not isinstance(key, str):
            raise SquadSourceError(
                f"{file}: 'jogaram' lists {key!r}, which is not a name|club key"
            )
        if key not in table:
            raise SquadSourceError(
                f"{file}: '{key}' is in 'jogaram' but not in the round's players"
            )
        if table[key] != UNUSED_PENALTY:
            raise SquadSourceError(
                f"{file}: '{key}' is in 'jogaram' with {table[key]}, not "
                f"{UNUSED_PENALTY} — any other score already reads as a match"
            )
        if key.split("|", 1)[1] in without:
            raise SquadSourceError(
                f"{file}: '{key}' is in 'jogaram' but his club had no match "
                "this round"
            )


def _entry(doc: Mapping[str, Any], name: str, club: str) -> tuple[str, int] | None:
    """One player's (club, score) in one round's email, or None.

    By name and club first. A player who has since moved between Portuguese
    clubs is filed under his old club in the rounds before the move, so a name
    that appears exactly once in the round is taken as him. A name shared by
    two players is never guessed.
    """
    table = doc["jogadores"]
    key = score_key(name, club)
    if key in table:
        return club, table[key]
    prefix = f"{name}|"
    found = [k for k in table if k.startswith(prefix)]
    if len(found) == 1:
        return found[0][len(prefix):], table[found[0]]
    return None


def _without_a_match(doc: Mapping[str, Any]) -> set[str]:
    return set(doc.get("adiados") or ()) | set(doc.get("anulados_15_3") or ())


def played_anyway(doc: Mapping[str, Any]) -> set[str]:
    """The keys the round file says took the field and netted -1."""
    return set(doc.get("jogaram") or ())


def email_reading(
    doc: Mapping[str, Any], name: str, club: str
) -> tuple[int, bool] | None:
    """His score in one round's email and whether he took the field, or None
    when the round does not count for him: he is not in it, or his club had no
    match worth reading. A -1 is an absence unless `jogaram` names him."""
    found = _entry(doc, name, club)
    if found is None or found[0] in _without_a_match(doc):
        return None
    where, score = found
    took_part = score != UNUSED_PENALTY or score_key(name, where) in played_anyway(doc)
    return score, took_part


def email_score(doc: Mapping[str, Any], name: str, club: str) -> int | None:
    """His score in one round's email, or None when the round does not count
    for him: he is not in it, or his club had no match worth reading."""
    reading = email_reading(doc, name, club)
    return None if reading is None else reading[0]


def season_records(
    market: Mapping[str, Any], rounds: Mapping[int, Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Appearances and points-when-playing per player, in the shape
    `advice.valuation` reads: `played`, `points`, `available` and `rounds`.

    `rounds` maps every round he was available for to whether he played, in
    round order. The chance of playing leans on the last two of them, so the
    order is the information: three games in five is the same total whether he
    lost his place last week or has just won it back.
    """
    out: dict[str, dict[str, Any]] = {}
    for player in market.values():
        played = available = points = 0
        took_part: dict[int, bool] = {}
        for number, doc in sorted(rounds.items()):
            reading = email_reading(doc, player.name, player.club)
            if reading is None:
                continue
            score, on_the_field = reading
            available += 1
            took_part[number] = on_the_field
            if not on_the_field:
                continue
            played += 1
            points += score
        if available:
            out[player.id] = {
                "played": played,
                "points": points,
                "available": available,
                "rounds": took_part,
            }
    return out


#: Goals a defender's club must let in before his -1 can be a match. A
#: defender who plays nets -1 on a mark of 2 behind three conceded, or a 3
#: behind four. Of the 154 defender appearances ending on -1 in the two rebuilt
#: seasons, 150 came behind three or more (scripts/measure_played_minus_one.py).
DEFENDER_MINUS_ONE_CONCEDED = 3


class ToCheck(NamedTuple):
    """The -1s of one round that may be a man who played, for the press to settle."""

    round_number: int
    #: Club, as the email names it, to its listed keepers. Every one of them
    #: reads -1 in a match the club played, and a match has a keeper.
    keepers: dict[str, list[str]]
    #: (name, club, goals the club let in) for a squad defender reading -1.
    defenders: list[tuple[str, str, int]]


def minus_ones_to_check(
    market: Mapping[str, Any],
    rounds: Mapping[int, Mapping[str, Any]],
    round_number: int,
    *,
    squad: Iterable[Any] = (),
    conceded: Mapping[str, int] | None = None,
) -> ToCheck:
    """Where a -1 in `round_number` may be a match, so `jogaram` can say so.

    It points and never decides. Two cases, and they are not equally sure:

      * KEEPERS, every club. When all of a club's keepers on the list read -1
        in a match the club played, one of them was in goal: that is proof,
        not a guess. In rounds 6-13 it fired 15 times, every one of them
        behind exactly two conceded, which is how a keeper nets -1 on a 3. A
        club none of whose listed keepers has ever taken the field is left
        out: its man in goal is not on the market, and the line would repeat
        every week with nothing anyone could write. On September's market,
        Académico Viseu's three listed keepers had never played, and it named
        them every round.
      * DEFENDERS, the squad's only. A -1 behind a defence that let in
        `DEFENDER_MINUS_ONE_CONCEDED` or more is only possible: 31-39% of such
        readings were a match in the rebuilt seasons, and the rest a man who
        did not play. Hunted across the market that is noise; in the 23 it is a man
        the eleven and the transfer are about to be priced on. Without
        `conceded` this half is skipped.

    A -1 already in `jogaram` is settled and never named again. Midfielders
    and forwards are not looked at: their -1 on the pitch takes a red card.
    """
    doc = rounds[round_number]
    without = _without_a_match(doc)
    named = played_anyway(doc)

    keepers_on_list = [p for p in market.values() if p.position is Position.GK]
    plays_in_goal: set[str] = set()
    for player in keepers_on_list:
        for other in rounds.values():
            found = _entry(other, player.name, player.club)
            if found is None or found[0] in _without_a_match(other):
                continue
            where, score = found
            if score != UNUSED_PENALTY or score_key(player.name, where) in played_anyway(other):
                plays_in_goal.add(where)

    by_club: dict[str, list[tuple[str, int]]] = {}
    for player in keepers_on_list:
        found = _entry(doc, player.name, player.club)
        if found is None or found[0] in without:
            continue
        where, score = found
        by_club.setdefault(where, []).append((player.name, score))
    keepers = {
        club: sorted(name for name, _ in listed)
        for club, listed in sorted(by_club.items())
        if club in plays_in_goal
        and all(score == UNUSED_PENALTY for _, score in listed)
        and not any(score_key(name, club) in named for name, _ in listed)
    }

    defenders: list[tuple[str, str, int]] = []
    if conceded is not None:
        for player in squad:
            if player.position is not Position.DEF:
                continue
            found = _entry(doc, player.name, player.club)
            if found is None or found[0] in without:
                continue
            where, score = found
            if score != UNUSED_PENALTY or score_key(player.name, where) in named:
                continue
            let_in = conceded.get(where)
            if let_in is not None and let_in >= DEFENDER_MINUS_ONE_CONCEDED:
                defenders.append((player.name, where, let_in))
    return ToCheck(round_number, keepers, defenders)


def consistency_problems(
    market: Mapping[str, Any],
    rounds: Mapping[int, Mapping[str, Any]],
    fixtures: Iterable[Fixture],
    *,
    first_round: int,
) -> list[str]:
    """Why a projection must not be recorded from this data — empty if it may.

    Two checks, in order:

      * every official round that already has a match played must have its
        email on file. Without it the season is short a round the site has
        already added to its totals;
      * every player's `points_total` on the site must equal the sum of his
        scores in those emails. It did on 15/09/2026, for 542 of 542. A whole market exactly one round
        behind the emails is accepted: it is the known lag of the site, below. If that
        stops, either a round is missing or the site has changed what its total
        means again — and it has done that once without warning.

    Totals are compared only once the rounds are complete: with a round
    missing, every player who played in it would be listed, and the one line
    that matters would be lost among five hundred.
    """
    problems: list[str] = []
    scored = sorted(
        {f.round_number for f in fixtures if f.played and f.round_number >= first_round}
    )
    missing = [r for r in scored if r not in rounds]
    if missing:
        problems.append(
            "falta o email da(s) jornada(s) "
            + ", ".join(str(r) for r in missing)
            + " em data/pontuacoes/ — já têm jogos disputados"
        )
        return problems

    # Every score the site adds, the email adds too, postponed and voided
    # clubs included. `season_records` skips those rounds because they say
    # nothing about who played. This check asks a different question, whether
    # the emails add up to the total the site shows, so it counts them. Both
    # carry 0 for such a club today and agree. If the site ever pays a
    # postponed match late, as §15.3 allows for one postponed after the lock,
    # this is the check that should notice, which is why it does not skip them.
    latest = max(rounds) if rounds else None
    through_latest: dict[str, int] = {}
    through_previous: dict[str, int] = {}
    for player in market.values():
        total = before = 0
        for number, doc in rounds.items():
            found = _entry(doc, player.name, player.club)
            if found is None:
                continue
            total += found[1]
            if number != latest:
                before += found[1]
        through_latest[player.id] = total
        through_previous[player.id] = before

    # THE SITE CAN BE ONE ROUND BEHIND ITS OWN EMAILS. It publishes a round
    # days before it folds the points into `points_total` (the reason
    # `round_is_published` exists in record_projection.py), and on 25/08/2026
    # it was still serving the previous round after round 3 had been played
    # and emailed. A whole market exactly one round behind is that lag, not a
    # fault: the season is read from the emails, so nothing the projection
    # uses is stale, and refusing would fail the scheduled job at every run
    # until the site caught up, possibly past the lock. Two rounds behind, or
    # players disagreeing about how far behind the site is, is refused.
    def all_agree(expected: dict[str, int]) -> bool:
        return all(p.points_total == expected[p.id] for p in market.values())

    if all_agree(through_latest) or all_agree(through_previous):
        return problems

    wrong = [
        f"{p.name} ({p.club}): site {p.points_total}, emails {through_latest[p.id]}"
        for p in market.values()
        if p.points_total != through_latest[p.id]
    ]
    shown = "; ".join(wrong[:8]) + (" …" if len(wrong) > 8 else "")
    problems.append(
        f"{len(wrong)} jogador(es) com o total do site diferente da soma dos "
        f"emails: {shown}"
    )
    return problems
