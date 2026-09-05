"""tests/test_cli_ddl.py — TDD tests for the `ddl` CLI subcommand (T5).

Monkeypatch strategy
--------------------
`collect_ddls` is imported at module level in `telecom_agent.cli` (not inside
the function body), so the correct patch target is `telecom_agent.cli.collect_ddls`.
This lets monkeypatch replace the name in the cli module's namespace directly,
which is the standard "patch where it's used" pattern.

`cfg.enabled_schools` is patched on the ConfigStore singleton exposed as
`telecom_agent.cli.cfg` (same singleton imported at the top of cli.py).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta

import pytest

import telecom_agent.cli as cli
from telecom_agent.campus.schools import School

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TZ_PARIS = timezone(timedelta(hours=2))  # Europe/Paris (summer offset) — good enough for tests


def _school(sid: str = "telecom") -> School:
    return School(
        id=sid,
        enabled=True,
        priority=0,
        sso="saml",
        moodle_base_url="https://moodle.example.com",
        moodle_saml_idp=None,
        synapses_base_url=None,
        synapses_saml_idp=None,
    )


def _item(
    school: str = "telecom",
    course: str = "Maths",
    name: str = "HW1",
    due_offset_days: int = 1,
    submitted: bool = False,
) -> dict:
    due = datetime(2026, 6, 10, 18, 0, 0, tzinfo=_TZ_PARIS) + timedelta(days=due_offset_days)
    return {
        "platform": "Moodle",
        "school": school,
        "course": course,
        "name": name,
        "due": due,
        "submitted": submitted,
        "url": f"https://moodle.example.com/assign/{name}",
        "cmid": 1,
        "assignid": 2,
    }


def _args(**kw) -> argparse.Namespace:
    """Build a Namespace mimicking what argparse would produce for `ddl`."""
    defaults = {"school": None, "all": False}
    defaults.update(kw)
    return argparse.Namespace(**defaults)


# ---------------------------------------------------------------------------
# Parser test
# ---------------------------------------------------------------------------


def test_parser_ddl_args():
    parser = cli.build_parser()
    args = parser.parse_args(["ddl", "--school", "x", "--all"])
    assert args.school == "x"
    assert args.all is True
    assert args.func is cli._cmd_ddl


def test_parser_ddl_help_describes_default_window(capsys):
    parser = cli.build_parser()

    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["ddl", "--help"])

    assert exc_info.value.code == 0
    help_text = capsys.readouterr().out.lower()
    assert "include all past assignments" in help_text
    assert "upcoming assignments" in help_text
    assert "last 15 days" in help_text


# ---------------------------------------------------------------------------
# Case 1: non-empty items — report content
# ---------------------------------------------------------------------------


def test_cmd_ddl_non_empty(monkeypatch, capsys):
    items = [
        _item("telecom", "Maths", "HW1", due_offset_days=1, submitted=False),
        _item("telecom", "Physics", "Lab2", due_offset_days=2, submitted=True),
        _item("eurecom", "Networks", "Quiz3", due_offset_days=3, submitted=False),
    ]
    monkeypatch.setattr(cli, "collect_ddls", lambda **kw: items)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom"), _school("eurecom")])

    rc = cli._cmd_ddl(_args())

    assert rc == 0
    out = capsys.readouterr().out

    # each item's due, school, course, name must appear
    assert "HW1" in out
    assert "Lab2" in out
    assert "Quiz3" in out
    assert "Maths" in out
    assert "Physics" in out
    assert "Networks" in out
    assert "telecom" in out
    assert "eurecom" in out

    # submitted mark: Lab2 is submitted, HW1 is not
    # find lines and check marks
    lines = [l for l in out.splitlines() if l.strip()]
    hw1_line = next(l for l in lines if "HW1" in l)
    lab2_line = next(l for l in lines if "Lab2" in l)
    assert "✓" not in hw1_line
    assert "✓" in lab2_line

    # due dates appear
    assert "2026-06-11" in out  # HW1
    assert "2026-06-12" in out  # Lab2


# ---------------------------------------------------------------------------
# Case 2: empty items
# ---------------------------------------------------------------------------


def test_cmd_ddl_empty_items(monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect_ddls", lambda **kw: [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school()])

    rc = cli._cmd_ddl(_args())

    assert rc == 0
    out = capsys.readouterr().out
    assert out.strip() == "No upcoming or recently overdue Moodle assignments found."


def test_cmd_ddl_empty_items_with_all_flag(monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect_ddls", lambda **kw: [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school()])

    rc = cli._cmd_ddl(_args(**{"all": True}))

    assert rc == 0
    out = capsys.readouterr().out
    assert "No" in out


# ---------------------------------------------------------------------------
# Case 3: --school <unknown> → error, collect_ddls NOT called
# ---------------------------------------------------------------------------


def test_cmd_ddl_unknown_school(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "collect_ddls", lambda **kw: called.append(kw) or [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school("telecom")])

    rc = cli._cmd_ddl(_args(school="unknown-school"))

    assert rc == 1
    assert called == [], "collect_ddls must not be called when school id is not found"
    out = capsys.readouterr().out
    assert "unknown-school" in out


# ---------------------------------------------------------------------------
# Case 4: --school <known> → collect_ddls receives filtered list
# ---------------------------------------------------------------------------


def test_cmd_ddl_known_school_filter(monkeypatch):
    captured: dict = {}
    telecom = _school("telecom")
    eurecom = _school("eurecom")

    def fake_collect(schools=None, *, include_past=False):
        captured["schools"] = schools
        captured["include_past"] = include_past
        return []

    monkeypatch.setattr(cli, "collect_ddls", fake_collect)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [telecom, eurecom])

    rc = cli._cmd_ddl(_args(school="telecom"))

    assert rc == 0
    assert captured["schools"] == [telecom]
    assert captured["include_past"] is False


# ---------------------------------------------------------------------------
# Case 5: --all → collect_ddls receives include_past=True
# ---------------------------------------------------------------------------


def test_cmd_ddl_all_flag(monkeypatch):
    captured: dict = {}

    def fake_collect(schools=None, *, include_past=False):
        captured["include_past"] = include_past
        return []

    monkeypatch.setattr(cli, "collect_ddls", fake_collect)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [_school()])

    cli._cmd_ddl(_args(**{"all": True}))

    assert captured["include_past"] is True


# ---------------------------------------------------------------------------
# Case 6: no enabled schools at all
# ---------------------------------------------------------------------------


def test_cmd_ddl_no_enabled_schools(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "collect_ddls", lambda **kw: called.append(kw) or [])
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [])

    rc = cli._cmd_ddl(_args())

    assert rc == 1
    assert called == []
    out = capsys.readouterr().out
    assert out.strip()  # some message printed
