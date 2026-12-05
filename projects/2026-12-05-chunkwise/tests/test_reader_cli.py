import json
from pathlib import Path

from chunkwise.chunkers import Chunk
from chunkwise.cli import main
from chunkwise.reader import candidates, read

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_reader_prefers_identifier_row_and_first_item():
    doc = "| `timeout_ms` | 5ms | x |\n| `pool_size` | 7 | y |\n1. Check logs first.\n2. Restart.\nThe pool is big. It is fast."
    ch = Chunk("d", 0, [(0, len(doc))], doc, "Guide > Cache")
    assert read("default pool_size for the cache?", [ch], {"d": doc}).text.startswith("| `pool_size`")
    assert read("first troubleshooting step for the cache?", [ch], {"d": doc}).text == "1. Check logs first."
    sents = [c.text for c in candidates(ch, doc)]
    assert "The pool is big." in sents and "It is fast." in sents
    assert read("anything", [], {}) is None


def _run(capsys, *argv):
    assert main(list(argv)) == 0
    return capsys.readouterr().out


def test_sample_eval_outputs_match(capsys):
    corpus = str(SAMPLES / "corpus")
    for name, extra in [("structure_crumbs", ["--crumbs"]), ("fixed", ["--method", "fixed"])]:
        args = ["eval", "--corpus", corpus, "--size", "128"] + (extra if name == "fixed" else ["--method", "structure", *extra])
        got = json.loads(_run(capsys, *args))
        assert got == json.loads((SAMPLES / f"expected_eval_{name}.json").read_text())


def test_sample_chunks_match(capsys):
    got = json.loads(_run(capsys, "chunk", str(SAMPLES / "corpus" / "kestrel.md"), "--method", "structure",
                          "--size", "128", "--crumbs", "--json"))
    assert got == json.loads((SAMPLES / "expected_chunks_kestrel.json").read_text())


def test_ask_and_answer_eval_mock(capsys):
    corpus = str(SAMPLES / "corpus")
    out = json.loads(_run(capsys, "ask", "In Osprey, what does `timeout_ms` default to for the message broker?",
                          "--corpus", corpus, "--crumbs"))
    assert "2635ms" in out["answer"] and out["mode"] == "mock" and out["context_tokens"] <= 400
    out = json.loads(_run(capsys, "answer-eval", "--corpus", corpus, "--crumbs", "--limit", "10"))
    assert out["n"] == 10 and 0 <= out["accuracy"] <= 1


def test_generate(tmp_path, capsys):
    _run(capsys, "generate", "--split", "test", "--docs", "2", "--out", str(tmp_path))
    assert len(list(tmp_path.glob("*.md"))) == 2
    assert len((tmp_path / "questions.jsonl").read_text().splitlines()) == 60
