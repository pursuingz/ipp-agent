"""tests/test_cli_schedule_grades.py — TDD tests for the `schedule` + `grades`
CLI subcommands (T4).

Patch strategy mirrors test_cli_ddl.py: `collect_schedule` / `collect_grades`
are imported at module level in `telecom_agent.cli`, so the patch target is
`telecom_agent.cli.collect_schedule` / `telecom_agent.cli.collect_grades`.
`cfg.enabled_schools` is patched on `telecom_agent.cli.cfg`.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone

import telecom_agent.cli as cli
from telecom_agent.campus.schools import School

_TZ_PARIS = timezone(timedelta(hours=2))  # Europe/Paris summer — fine for tests


def _school(sid: str = "telecom") -> School:
    return School(
        id=sid,
        enabled=True,
        priority=0,
        sso="cerbere",
        moodle_base_url=None,
        moodle_saml_idp=None,
        synapses_base_url="https://synapses.example.com",
        synapses_saml_idp="https://idp.example.com/saml2/idp",
    )


def _event(school="telecom", title="CSC_4IG01_TP", room="4B01", hour=8,
           etype="Cours magistral", description="Computer graphics") -> dict:
    start = datetime(2025, 9, 15, hour, 30, tzinfo=_TZ_PARIS)
    return {
        "platform": "SynapseS",
        "school": school,
        "title": title,
        "start": start,
        "end": start + timedelta(hours=1, minutes=30),
        "room": room,
        "type": etype,
        "description": description,
    }


def _grade(school="telecom", code="CSC_4IG01_TP", title="Computer graphics",
           period="S1-P1", coeff="", note="12.6", ects="2.5/2.5") -> dict:
    return {
        "platform": "SynapseS",
        "school": school,
        "code": code,
        "title": title,
        "period": period,
        "domain": "INF",
        "state": "",
        "coeff": coeff,
        "note_initial": note,
        "note": note,
        "note_transposed": "B",
        "ects": ects,
    }


def _args(**kw) -> argparse.Namespace:
    defaults = {"school": None, "from_date": None, "to_date": None}
    defaults.update(kw)
    return argparse.Namespace(**defaults)


# ---------------------------------------------------------------------------
# Parser wiring
# ---------------------------------------------------------------------------


def test_parser_schedule_args():
    parser = cli.build_parser()
    args = parser.parse_args(["schedule", "--school", "x", "--from", "2025-09-15", "--to", "2025-09-19"])
    assert args.school == "x"
    assert args.from_date == date(2025, 9, 15)
    assert args.to_date == date(2025, 9, 19)
    assert args.func is cli._cmd_schedule


def test_parser_grades_args():
    parser = cli.build_parser()
    args = parser.parse_args(["grades", "--school", "y"])
    assert args.school == "y"
    assert args.func is cli._cmd_grades


def test_parser_schedule_bad_date():
    parser = cli.build_parser()
    import pytest
    with pytest.raises(SystemExit):
        parser.parse_args(["schedule", "--from", "15/09/2025"])


# ---------------------------------------------------------------------------
# schedule
# ---------------------------------------------------------------------------


def test_cmd_schedule_non_empty(monkeypatch, capsys):
    items = [
        _event("telecom", "CSC_4IG01_TP", "4B01", 8),
        _event("telecom", "RE", None, 12, etype="événement RE", description=""),
        _event("eurecom", "NET_01", "B12", 10),
    ]
    monkeypatch.setattr(cli, "collect_schedule", lambda **kw: items)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom"), _school("eurecom")])

    rc = cli._cmd_schedule(_args())
    assert rc == 0
    out = capsys.readouterr().out
    assert "CSC_4IG01_TP" in out or "Computer graphics" in out
    assert "4B01" in out
    assert "telecom" in out
    assert "eurecom" in out
    # the room-less event renders a dash placeholder, never raises
    re_line = next(l for l in out.splitlines() if "RE" in l and "événement" in l)
    assert "—" in re_line


def test_cmd_schedule_empty(monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect_schedule", lambda **kw: [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school()])
    rc = cli._cmd_schedule(_args())
    assert rc == 0
    assert "No classes" in capsys.readouterr().out


def test_cmd_schedule_window_passthrough(monkeypatch):
    captured: dict = {}

    def fake(schools=None, *, start=None, end=None):
        captured.update(schools=schools, start=start, end=end)
        return []

    monkeypatch.setattr(cli, "collect_schedule", fake)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom")])

    cli._cmd_schedule(_args(from_date=date(2025, 9, 15), to_date=date(2025, 9, 19)))
    assert captured["start"] == date(2025, 9, 15)
    assert captured["end"] == date(2025, 9, 19)


def test_cmd_schedule_unknown_school(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "collect_schedule", lambda **kw: called.append(kw) or [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom")])
    rc = cli._cmd_schedule(_args(school="nope"))
    assert rc == 1
    assert called == []
    assert "nope" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# grades
# ---------------------------------------------------------------------------


def test_cmd_grades_non_empty(monkeypatch, capsys):
    rows = [
        _grade("telecom", "CSC_4IG01_TP", "Computer graphics", note="12.6", ects="2.5/2.5"),
        _grade("telecom", "CSC_4IG05_TP", "HCI", note="", ects=""),  # ungraded
        _grade("eurecom", "NET_01", "Networks", note="15.0", ects="5/5"),
    ]
    monkeypatch.setattr(cli, "collect_grades", lambda **kw: rows)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom"), _school("eurecom")])

    rc = cli._cmd_grades(_args())
    assert rc == 0
    out = capsys.readouterr().out
    assert "CSC_4IG01_TP" in out
    assert "Computer graphics" in out
    assert "Networks" in out
    assert "eurecom" in out
    # ungraded row still prints (with a dash placeholder), never raises
    hci_line = next(l for l in out.splitlines() if "CSC_4IG05_TP" in l)
    assert "—" in hci_line


def test_cmd_grades_empty(monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect_grades", lambda **kw: [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school()])
    rc = cli._cmd_grades(_args())
    assert rc == 0
    assert "No grades" in capsys.readouterr().out


def test_cmd_grades_known_school_filter(monkeypatch):
    captured: dict = {}
    telecom, eurecom = _school("telecom"), _school("eurecom")

    def fake(schools=None):
        captured["schools"] = schools
        return []

    monkeypatch.setattr(cli, "collect_grades", fake)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [telecom, eurecom])

    rc = cli._cmd_grades(_args(school="telecom"))
    assert rc == 0
    assert captured["schools"] == [telecom]
