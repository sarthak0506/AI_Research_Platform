import json

from app.observability.events import RunEvent, format_sse


def test_format_sse_has_id_event_and_json_data() -> None:
    event = RunEvent(id="1-0", type="node_completed", run_id="r1", ts="t", data={"node": "plan"})
    text = format_sse(event)
    assert text.startswith("id: 1-0\nevent: node_completed\ndata: ")
    assert text.endswith("\n\n")
    payload = json.loads(text.split("data: ", 1)[1])
    assert payload == {
        "id": "1-0",
        "type": "node_completed",
        "run_id": "r1",
        "ts": "t",
        "data": {"node": "plan"},
    }
