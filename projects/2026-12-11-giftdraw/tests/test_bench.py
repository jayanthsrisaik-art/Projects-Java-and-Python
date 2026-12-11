import contextlib
import io

from giftdraw import bench


def test_quick_benchmark_runs_and_giftdraw_never_fails():
    with contextlib.redirect_stdout(io.StringIO()):
        report = bench.main(["--quick", "--seed", "1"])
    for heading in ("## Uniformity", "## Names-in-a-hat baseline", "## Changes after the draw", "## Draw time"):
        assert heading in report
    hat_rows = [line for line in report.splitlines() if line.startswith("| 10 |") or line.startswith("| 100 |")]
    assert hat_rows and all(line.rstrip().endswith("| 0 |") for line in hat_rows)  # giftdraw failures column
