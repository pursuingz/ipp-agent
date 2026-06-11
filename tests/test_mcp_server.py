"""The campus MCP server must expose the telecom contract, not SJTU's.

Previously it imported the dead `ddl_checker`, returned a `platform` key, and
offered `get_next_lab` (SJTU physics labs) / `get_all`.  It now serves
get_ddls (school/url) + get_schedule from campus.collect_*, and deliberately
omits grades (sensitive) from the externally reachable surface.

`mcp` is not in the curated venv, so we stub `mcp.server.fastmcp` before
loading the module and exercise its pure serializers.
"""
import datetime
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from telecom_agent.campus.synapses import PARIS_TZ

ROOT = Path(__file__).resolve().parent.parent
MCP_PATH = ROOT / "scripts" / "mcp_server.py"


@pytest.fixture
def mcp_mod(monkeypatch):
    class FakeMCP:
        def __init__(self, *a, **k):
            self.settings = types.SimpleNamespace(port=0, host="")

        def tool(self, *a, **k):
            def deco(fn):
                return fn
            return deco

        def run(self, *a, **k):
            pass

    fake = types.ModuleType("mcp.server.fastmcp")
    fake.FastMCP = FakeMCP
    monkeypatch.setitem(sys.modules, "mcp", types.ModuleType("mcp"))
    monkeypatch.setitem(sys.modules, "mcp.server", types.ModuleType("mcp.server"))
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fake)

    spec = importlib.util.spec_from_file_location("mcp_server_under_test", MCP_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_serialize_ddl_uses_school_contract(mcp_mod):
    due = datetime.datetime(2026, 6, 20, 18, 0, tzinfo=PARIS_TZ)
    out = mcp_mod._serialize_ddl(
        {"school": "telecom-paris", "course": "Proba", "name": "TD1",
         "due": due, "submitted": False, "url": "http://m/td1"}
    )
    assert out["school"] == "telecom-paris"   # not the dead `platform`
    assert "platform" not in out
    assert out["url"] == "http://m/td1"
    assert out["due"].startswith("2026-06-20T18:00")


def test_serialize_event_reads_synapses_contract(mcp_mod):
    start = datetime.datetime(2026, 6, 9, 10, 15, tzinfo=PARIS_TZ)
    end = datetime.datetime(2026, 6, 9, 11, 45, tzinfo=PARIS_TZ)
    out = mcp_mod._serialize_event(
        {"start": start, "end": end, "room": "B312", "school": "telecom-paris",
         "title": "Proba", "description": "Probabilités", "type": "CM"}
    )
    assert out["course"] == "Probabilités"
    assert out["room"] == "B312"
    assert out["type"] == "CM"
    assert out["start"].startswith("2026-06-09T10:15")


def test_get_ddls_forwards_school_filter_and_serializes(mcp_mod, monkeypatch):
    captured = {}

    def fake_collect(schools=None, include_past=False):
        captured["schools"] = schools
        captured["include_past"] = include_past
        due = datetime.datetime(2026, 6, 20, 18, 0, tzinfo=PARIS_TZ)
        return [{"school": "telecom-paris", "course": "Proba", "name": "TD1",
                 "due": due, "submitted": False, "url": "http://m/td1"}]

    monkeypatch.setattr(mcp_mod, "_enabled_schools", lambda school="": [f"S:{school}"])
    monkeypatch.setattr("telecom_agent.campus.ddl.collect_ddls", fake_collect)

    out = mcp_mod.get_ddls(include_past=True, school="telecom-paris")

    assert captured["include_past"] is True
    assert captured["schools"] == ["S:telecom-paris"]
    assert out[0]["school"] == "telecom-paris"


def test_enabled_schools_filters_by_id(mcp_mod, monkeypatch):
    from telecom_agent.config import cfg

    class S:
        def __init__(self, sid):
            self.id = sid

    monkeypatch.setattr(cfg, "enabled_schools",
                        lambda: [S("telecom-paris"), S("polytechnique")])

    assert [s.id for s in mcp_mod._enabled_schools()] == ["telecom-paris", "polytechnique"]
    assert [s.id for s in mcp_mod._enabled_schools("polytechnique")] == ["polytechnique"]


def test_dead_sjtu_tools_removed(mcp_mod):
    # get_next_lab (physics labs) and get_all/_serialize_lab were SJTU-only.
    assert not hasattr(mcp_mod, "get_next_lab")
    assert not hasattr(mcp_mod, "get_all")
    assert not hasattr(mcp_mod, "_serialize_lab")
    # grades intentionally not exposed via MCP
    assert not hasattr(mcp_mod, "get_grades")
