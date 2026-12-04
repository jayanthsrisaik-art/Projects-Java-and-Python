import random

import pytest

from runoff.bench import random_ballot
from runoff.oracle import oracle_count
from runoff.tabulate import (EXHAUSTED, OVERVOTE, SKIPPED, Rules, current_choice,
                             simple_ballots, tabulate)

C3 = ["A", "B", "C"]


def m(*ranks):
    """m("A", "", "B|C") -> [("A",), (), ("B", "C")]"""
    return [tuple(x for x in r.split("|") if x) for r in ranks]


def test_majority_in_first_round_matches_plurality():
    res = tabulate(simple_ballots([["A"]] * 6 + [["B"]] * 3 + [["C"]] * 2), C3)
    assert res.winner == "A" and len(res.rounds) == 1
    assert res.plurality_winner == "A"
    assert res.rounds[0].threshold == 6


def test_transfers_change_the_winner():
    # A leads first choices but B wins once C's voters transfer.
    ballots = [["A"]] * 8 + [["B", "C"]] * 7 + [["C", "B"]] * 4
    res = tabulate(simple_ballots(ballots), C3)
    assert res.plurality_winner == "A"
    assert res.winner == "B"
    r1 = res.rounds[0]
    assert r1.eliminated == "C" and r1.transfers == {"B": 4}
    assert res.rounds[1].tallies == {"A": 8, "B": 11}


def test_exactly_half_is_not_a_majority():
    # 5 of 10 is not > 50%: the count continues.
    ballots = [["A"]] * 5 + [["B", "A"]] * 3 + [["C", "B"]] * 2
    res = tabulate(simple_ballots(ballots), C3)
    assert res.rounds[0].eliminated == "C"
    assert res.rounds[1].tallies == {"A": 5, "B": 5}
    # 5-5 with two left: B goes by the previous-round rule (B had 3 < A's 5)
    assert res.rounds[1].tiebreak == {"method": "previous_round", "tied": ["A", "B"],
                                      "decided_by_round": 1}
    assert res.rounds[1].transfers == {"A": 3, "no_more_rankings": 2}
    assert len(res.rounds) == 3 and res.rounds[2].tallies == {"A": 8}
    assert res.winner == "A"


def test_exhausted_ballots_leave_the_denominator():
    ballots = [["A"]] * 4 + [["B"]] * 3 + [["C"]] * 2   # C ballots exhaust
    res = tabulate(simple_ballots(ballots), C3)
    last = res.rounds[-1]
    assert last.continuing_ballots == 7 and last.threshold == 4
    assert last.exhausted[EXHAUSTED] == 2
    assert res.winner == "A"


def test_overvote_exhausts_when_reached_not_before():
    b = m("A", "B|C", "C")
    assert current_choice(b, {"A", "B", "C"}, Rules()) == "A"
    assert current_choice(b, {"B", "C"}, Rules()) == OVERVOTE


def test_skip_rules():
    b = m("A", "", "B")
    assert current_choice(b, {"B"}, Rules(max_skips=1)) == "B"
    assert current_choice(b, {"B"}, Rules(max_skips=0)) == SKIPPED
    b2 = m("A", "", "", "B")
    assert current_choice(b2, {"B"}, Rules(max_skips=1)) == SKIPPED
    assert current_choice(b2, {"B"}, Rules(max_skips=2)) == "B"
    assert current_choice(b2, {"B"}, Rules(max_skips=None)) == "B"
    # trailing blanks are just the end of the ballot, not a skip violation
    assert current_choice(m("A", "", "", ""), {"B"}, Rules(max_skips=1)) == EXHAUSTED


def test_duplicate_ranking_is_ignored_and_does_not_count_as_skip():
    b = m("A", "A", "", "B")
    assert current_choice(b, {"B"}, Rules(max_skips=1)) == "B"


def test_blank_ballots_are_undervotes_not_exhausted():
    res = tabulate([m(""), m(), m("A")] + [m("B")] * 0, ["A", "B"])
    assert res.undervotes == 2 and res.ballots_total == 3
    assert sum(res.rounds[0].exhausted.values()) == 0
    assert res.winner == "A"


def test_lot_is_deterministic_and_depends_on_seed():
    ballots = simple_ballots([["A"], ["B"], ["C"]])
    winners = set()
    for seed in ["x", "y", "z", "w", "v", "u"]:
        r1 = tabulate(ballots, C3, Rules(tiebreak_seed=seed))
        r2 = tabulate(ballots, C3, Rules(tiebreak_seed=seed))
        assert r1.to_dict() == r2.to_dict()
        assert r1.rounds[0].tiebreak["method"] == "lot"
        winners.add(r1.winner)
    assert len(winners) > 1


def test_single_candidate_and_no_ballots():
    assert tabulate([], ["Solo"]).winner == "Solo"
    res = tabulate([], ["A", "B"], Rules(tiebreak_seed="s"))
    assert res.winner in {"A", "B"}
    assert res.rounds[0].tiebreak["method"] == "lot"


def test_unknown_candidate_and_reserved_names_rejected():
    with pytest.raises(ValueError):
        tabulate([m("Z")], C3)
    with pytest.raises(ValueError):
        tabulate([], ["overvote", "A"])
    with pytest.raises(ValueError):
        tabulate([], ["A", "A"])


def test_condorcet_and_pairwise():
    # Centre-squeeze: B is everyone's second choice and beats A and C head-to-head,
    # but has the fewest first choices and is eliminated first.
    ballots = [["A", "B", "C"]] * 4 + [["C", "B", "A"]] * 3 + [["B", "C", "A"]] * 2
    res = tabulate(simple_ballots(ballots), C3)
    assert res.condorcet_winner == "B"
    assert res.winner == "C"
    assert res.pairwise["B"]["A"] == 5 and res.pairwise["A"]["B"] == 4


def test_ballot_count_is_conserved_every_round():
    rng = random.Random(5)
    for _ in range(200):
        cands = [f"C{j}" for j in range(rng.randint(2, 6))]
        ballots = [random_ballot(rng, cands) for _ in range(rng.randint(1, 30))]
        res = tabulate(ballots, cands, Rules(max_skips=rng.choice([0, 1, None])))
        counted = res.ballots_total - res.undervotes
        for r in res.rounds:
            assert r.continuing_ballots + sum(r.exhausted.values()) == counted
        for a, b in zip(res.rounds, res.rounds[1:]):
            # a candidate's pile never shrinks while they are continuing
            for c, v in b.tallies.items():
                assert v >= a.tallies[c]
            assert sum(a.transfers.values()) == a.tallies[a.eliminated]


@pytest.mark.parametrize("seed", range(4))
def test_matches_independent_oracle(seed):
    rng = random.Random(100 + seed)
    for i in range(250):
        cands = [f"C{j}" for j in range(rng.randint(1, 6))]
        ballots = [random_ballot(rng, cands) for _ in range(rng.randint(0, 35))]
        ms = rng.choice([0, 1, 2, None])
        res = tabulate(ballots, cands, Rules(max_skips=ms, tiebreak_seed=str(i)))
        win, rounds = oracle_count(ballots, cands, max_skips=ms, seed=str(i))
        assert res.winner == win
        assert [(r.tallies, r.exhausted, r.eliminated) for r in res.rounds] == rounds
