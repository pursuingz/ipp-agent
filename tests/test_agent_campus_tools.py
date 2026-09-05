"""tests/test_agent_campus_tools.py — the campus agent tools (Phase 5 T3).

`get_ddls` / `get_schedule` / `get_grades` are dispatched by
`telecom_agent.agent.tools.run_tool` and back onto the Phase 2–4 aggregators.
We monkeypatch the `collect_*` functions (patched where tools.py imports them,
i.e. inside their own campus modules, since tools.py imports them lazily inside
each tool fn) and assert the JSON the LLM receives.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import telecom_agent.agent.tools as tools
import telecom_agent.campus.ddl as ddl_mod
import telecom_agent.campus.schedule as sched_mod
import telecom_agent.campus.grades as grades_mod

_TZ = timezone(timedelta(hours=2))


def _schema_names():
    return {tf["function"]["name"] for tf in tools.TOOLS}


def test_campus_tools_registered_and_sjtu_ddl_gone():
    names = _schema_names()
    assert {"get_ddls", "get_schedule", "get_grades"} <= names
    assert "get_next_lab" not in names
    assert "get_all" not in names


def test_get_ddls_schema_describes_default_window():
    schema = next(
        tf["function"] for tf in tools.TOOLS
        if tf["function"]["name"] == "get_ddls"
    )
    include_past = schema["parameters"]["properties"]["include_past"]

    schema_description = schema["description"].lower()
    include_past_description = include_past["description"].lower()

    for description in (schema_description, include_past_description):
        assert "upcoming" in description
        assert "recently overdue" in description
        assert "15 days" in description
        assert "all past" in description
    assert "upcoming only" not in include_past_description


def test_get_ddls_dispatch(monkeypatch):
    due = datetime(2026, 3, 14, 17, 0, tzinfo=_TZ)
    monkeypatch.setattr(ddl_mod, "collect_ddls", lambda include_past=False: [
        {"platform": "Moodle", "school": "telecom-paris", "course": "CG",
         "name": "Lab 1", "due": due, "submitted": True,
         "url": "https://moodle/x", "cmid": 1, "assignid": 2},
    ])
    out = json.loads(tools.run_tool("get_ddls", {}))
    assert out["count"] == 1
    item = out["ddls"][0]
    assert item["due"] == "2026-03-14 17:00"
    assert item["submitted"] is True
    assert item["school"] == "telecom-paris"
    assert item["url"] == "https://moodle/x"


def test_get_ddls_include_past_passthrough(monkeypatch):
    captured = {}
    monkeypatch.setattr(ddl_mod, "collect_ddls",
                        lambda include_past=False: captured.update(include_past=include_past) or [])
    tools.run_tool("get_ddls", {"include_past": True})
    assert captured["include_past"] is True


def test_get_schedule_week_dispatch(monkeypatch):
    captured = {}
    event = {
        "platform": "SynapseS", "school": "telecom-paris",
        "title": "CSC_4IG01 (4B01)",
        "start": datetime(2025, 9, 15, 8, 30, tzinfo=_TZ),
        "end": datetime(2025, 9, 15, 10, 0, tzinfo=_TZ),
        "room": "4B01", "type": "Cours magistral", "description": "Computer graphics",
    }

    def fake(schools=None, *, start=None, end=None):
        captured.update(start=start, end=end)
        return [event]

    monkeypatch.setattr(sched_mod, "collect_schedule", fake)
    out = json.loads(tools.run_tool("get_schedule", {"query_type": "week", "week_offset": 0}))
    assert out["count"] == 1
    ev = out["events"][0]
    assert ev["room"] == "4B01"
    assert ev["course"] == "Computer graphics"  # description preferred over title
    assert ev["school"] == "telecom-paris"
    # week window is 7 days (Mon..Sun)
    assert captured["start"] is not None and captured["end"] is not None


def test_get_schedule_day_window(monkeypatch):
    captured = {}

    def fake(schools=None, *, start=None, end=None):
        captured.update(start=start, end=end)
        return []

    monkeypatch.setattr(sched_mod, "collect_schedule", fake)
    tools.run_tool("get_schedule", {"query_type": "day", "date": "2025-09-15"})
    assert str(captured["start"]) == "2025-09-15"
    assert str(captured["end"]) == "2025-09-15"  # day window is start==end


def test_get_grades_dispatch(monkeypatch):
    monkeypatch.setattr(grades_mod, "collect_grades", lambda schools=None: [
        {"platform": "SynapseS", "school": "telecom-paris", "code": "CSC_4IG01",
         "title": "Computer graphics", "period": "S1-P1", "domain": "INF",
         "state": "", "coeff": "", "note_initial": "12.6", "note": "12.6",
         "note_transposed": "B", "ects": "2.5/2.5"},
        {"platform": "SynapseS", "school": "telecom-paris", "code": "CSC_4IG05",
         "title": "HCI", "period": "S2-P3", "domain": "INF", "state": "",
         "coeff": "", "note_initial": "", "note": "", "note_transposed": "",
         "ects": ""},
    ])
    out = json.loads(tools.run_tool("get_grades", {}))
    assert out["count"] == 2
    assert out["grades"][0]["code"] == "CSC_4IG01"
    assert out["grades"][0]["note"] == "12.6"
    assert out["grades"][1]["note"] == ""  # ungraded course renders empty mark
