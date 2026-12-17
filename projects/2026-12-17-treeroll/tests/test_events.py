import pytest

from treeroll.events import InputError, read_events, read_facts


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return p


@pytest.mark.parametrize("row, msg", [
    ("a,,2024-01-01,move", "action must be"),
    ("a,b,2024-01-01,retire", "must not name a parent"),
    ("a,a,2024-01-01,set", "own parent"),
    ("a,,2024-13-01,set", "bad date"),
    (",b,2024-01-01,set", "empty node_id"),
])
def test_bad_event_rows(tmp_path, row, msg):
    p = _write(tmp_path, "e.csv", "node_id,parent_id,valid_from,action\n" + row + "\n")
    with pytest.raises(InputError, match=msg):
        read_events(p)


def test_events_parse_and_root(tmp_path):
    p = _write(tmp_path, "e.csv", "node_id,parent_id,valid_from,action\nr,,2024-01-01,SET\n"
                                  "a,r,2024-01-02,set\na,,2024-02-01,retire\n")
    e = read_events(p)
    assert e[0].parent is None and e[0].action == "set" and e[0].line == 2
    assert e[2].action == "retire"


def test_facts_need_integer_cents(tmp_path):
    p = _write(tmp_path, "f.csv", "node_id,date,amount_cents\na,2024-01-01,12.50\n")
    with pytest.raises(InputError, match="integer"):
        read_facts(p)
    with pytest.raises(InputError, match="need columns"):
        read_facts(_write(tmp_path, "g.csv", "node,date,amount\n"))
