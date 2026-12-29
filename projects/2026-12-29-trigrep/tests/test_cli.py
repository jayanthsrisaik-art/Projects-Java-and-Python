import json
from pathlib import Path

from trigrep.cli import main

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_index_search_update_flow(tmp_path, capsys):
    root = tmp_path / "r"
    root.mkdir()
    (root / "a.py").write_text("def retry_order():\n    pass\n")
    out = tmp_path / "i.tgi"
    assert main(["index", str(root), "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["docs"] == 1

    assert main(["search", str(out), r"retry_\w+\("]) == 0
    assert capsys.readouterr().out == "a.py:1:def retry_order():\n"

    assert main(["search", str(out), "nomatch"]) == 1
    assert main(["search", str(out), "(bad"]) == 2
    capsys.readouterr()

    (root / "b.py").write_text("RETRY_ORDER = 3\n")
    assert main(["update", str(out)]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert (rep["added"], rep["unchanged"], rep["docs"]) == (1, 1, 2)
    assert main(["search", str(out), "-i", "-l", "retry_order", "--trust-index"]) == 0
    assert capsys.readouterr().out == "a.py\nb.py\n"
    assert main(["search", str(out), "-c", "retry_order"]) == 0
    assert capsys.readouterr().out == "1\n"


def test_explain(capsys):
    assert main(["explain", "UPDATE (ledger|audit) SET"]) == 0
    out = capsys.readouterr().out
    assert "plan:    planned" in out
    assert "'led'" in out and "'aud'" in out


def run_sample_queries(index_path: Path) -> str:
    """Reproduce samples/expected_output.txt from samples/queries.txt."""
    import contextlib
    import io

    chunks = []
    for line in (SAMPLES / "queries.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        flags, _, pattern = line.partition(" ")
        args = ["search", str(index_path), pattern]
        if flags != "-":
            args[2:2] = flags.split(",")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(args)
        chunks.append(f"$ trigrep search {' '.join(args[2:])}\n{buf.getvalue()}[exit {code}]\n")
    return "\n".join(chunks)


def test_samples_match_expected_output(tmp_path, capsys):
    out = tmp_path / "samples.tgi"
    assert main(["index", str(SAMPLES / "repo"), "-o", str(out)]) == 0
    capsys.readouterr()
    got = run_sample_queries(out)
    expected = (SAMPLES / "expected_output.txt").read_text(encoding="utf-8")
    assert got == expected
