import json
from pathlib import Path

from streamshape import StreamGuard, check_text, run_tool_call
from streamshape.mock import ScriptedModel, token_chunks

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
TICKET = json.loads((SAMPLES / "schemas" / "create_ticket.json").read_text())
INVOICE = json.loads((SAMPLES / "schemas" / "record_invoice.json").read_text())
VALID_TICKET = (SAMPLES / "outputs" / "create_ticket_valid.json").read_text().strip()
VALID_INVOICE = (SAMPLES / "outputs" / "record_invoice_valid.json").read_text().strip()


def test_fields_arrive_once_and_final():
    events = []
    g = StreamGuard(INVOICE, on_field=events.append, field_depth=99)
    for c in token_chunks(VALID_INVOICE, 3):
        g.feed(c)
    r = g.finish()
    assert r.ok
    final = json.loads(VALID_INVOICE)
    paths = [e.path for e in events]
    assert len(paths) == len(set(paths))
    for e in events:
        v = final
        for p in e.path:
            v = v[p]
        assert e.value == v and type(e.value) is type(v)
    assert ("line_items", 1, "unit_price") in paths and ("total",) in paths


def test_field_event_marks_invalid_values():
    events = []
    g = StreamGuard(TICKET, on_field=events.append, stop_on_violation=False)
    g.feed('{"priority": "urgent", "title": "Fine title"}')
    g.finish()
    by = {e.path: e.valid for e in events}
    assert by == {("priority",): False, ("title",): True}


def test_on_text_streams_partial_strings():
    got = []
    g = StreamGuard(TICKET, on_text=lambda path, ch: got.append((path, ch)))
    g.feed('{"summary": "abc')
    assert got == [(("summary",), "a"), (("summary",), "b"), (("summary",), "c")]


def test_stops_reading_after_violation():
    g = StreamGuard(TICKET)
    assert g.feed('{"priority": "h')
    assert not g.feed('uge"')  # "hu" cannot become low/normal/high
    assert not g.feed(', "title": "x"}')
    r = g.finish()
    assert r.status == "invalid" and r.aborted and r.chars_received == len('{"priority": "h') + len('uge"')
    assert r.chars_to_detection == len('{"priority": "hu')


def test_truncated_reports_repair_and_missing_required():
    text = (SAMPLES / "outputs" / "record_invoice_truncated.json").read_text().rstrip("\n")
    r = check_text(INVOICE, text)
    assert r.status == "truncated" and not r.violations
    assert r.repair.value["line_items"][1] == {"description": "Freight", "quantity": 1}
    assert "$.total" in r.missing_required


def test_violation_in_truncated_stream_is_invalid_not_truncated():
    r = check_text(TICKET, '{"priority": "urgent", "title": "abc')
    assert r.status == "invalid"


def test_schema_violation_before_syntax_error_wins():
    r = check_text(TICKET, '{"priority": "urgent", oops')
    assert r.status == "invalid" and r.violations[0].rule == "enum"


def test_retry_loop_aborts_early_and_recovers():
    bad = '{"reasoning": "' + "x" * 500 + '", "customer_id": "C000001"}'
    model = ScriptedModel([bad, VALID_TICKET])
    out = run_tool_call(model, TICKET, "open a ticket")
    assert out.ok and out.value == json.loads(VALID_TICKET)
    assert len(out.attempts) == 2
    assert model.calls[0]["produced"] < 20  # generator was closed right after "rea"
    assert "not allowed" in model.calls[1]["feedback"][0]


def test_retry_loop_gives_up():
    model = ScriptedModel(['{"priority": "urgent"}'])
    out = run_tool_call(model, TICKET, "x", max_attempts=2)
    assert not out.ok and len(out.attempts) == 2 and out.value is None


def test_feedback_messages():
    assert "not valid JSON" in check_text(TICKET, "```json").feedback()
    assert "cut off" in check_text(TICKET, '{"title": "abc').feedback()
    assert "$.priority" in check_text(TICKET, '{"priority": 3}').feedback()
