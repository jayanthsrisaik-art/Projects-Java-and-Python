from hierbridge.inputs import CHANGE_COLUMNS, parse_changes

_counter = [0]


def ch(node, parent=None, eff="2026-01-01", status="active", name="", merged=None, rec=None, cid=None):
    _counter[0] += 1
    return {"change_id": cid or f"c{_counter[0]}", "node_id": node, "parent_id": parent or "",
            "name": name, "status": status, "merged_into": merged or "",
            "effective_date": eff, "recorded_date": rec or eff}


def parse(rows):
    return parse_changes((i + 2, {k: r.get(k, "") for k in CHANGE_COLUMNS}) for i, r in enumerate(rows))
