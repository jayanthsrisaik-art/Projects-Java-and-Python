import json
import subprocess
import sys

from conftest import ROOT


def test_cli_materialize_matches_expected():
    out = subprocess.run([sys.executable, "-m", "cartsync", "materialize", "samples/two_phones_offline.json"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == json.loads((ROOT / "samples/two_phones_offline.expected.json").read_text())


def test_cli_rejects_invalid(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps([{"id": "a:1", "item": "a:1", "hlc": "x", "kind": "add", "delta": 1}]))
    r = subprocess.run([sys.executable, "-m", "cartsync", "materialize", str(f)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 2 and "invalid op" in r.stderr
