"""tests/test_session_store.py — per-school session + WS-token store (Task 3)."""
import importlib


def test_save_and_load_session(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    import telecom_agent.campus.session as session
    importlib.reload(session)

    session.save_session(
        "telecom-paris",
        cookies={"moodle.ip-paris.fr": {"MoodleSession": "abc"},
                 "synapses.telecom-paris.fr": {"ENT-SESSION": "x", "TPTauth": "y"}},
        ws_token="TOKEN123",
    )
    loaded = session.load_session("telecom-paris")
    assert loaded["ws_token"] == "TOKEN123"
    assert loaded["cookies"]["moodle.ip-paris.fr"]["MoodleSession"] == "abc"
    assert "saved_at" in loaded


def test_load_missing_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    import telecom_agent.campus.session as session
    importlib.reload(session)
    assert session.load_session("nope") == {}
