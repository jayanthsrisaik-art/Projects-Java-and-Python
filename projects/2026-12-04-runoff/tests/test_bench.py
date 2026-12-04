from runoff.bench import check_counts, main, spatial


def test_quick_bench_runs(capsys):
    assert main(["--quick"]) == 0
    out = capsys.readouterr().out
    assert "mismatches=0" in out
    assert "store: 60 concurrent requests for 20 tokens -> accepted 20, ballots stored 20, extra ballots 0" in out


def test_cross_check_exercises_both_tiebreak_paths():
    c = check_counts(200, seed=9)
    assert c["mismatches"] == 0
    assert c["tiebreaks"]["previous_round"] > 0 and c["tiebreaks"]["lot"] > 0


def test_spatial_is_reproducible():
    assert spatial(10, 51, 4, 4, seed=1) == spatial(10, 51, 4, 4, seed=1)
