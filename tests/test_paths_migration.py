import importlib
import json


def test_app_name_and_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    import telecom_agent.paths as paths
    importlib.reload(paths)
    assert paths.APP_NAME == "telecom-agent"
    assert paths.DATA_DIR == tmp_path
    assert paths.CONFIG_PATH == tmp_path / "config.json"


def test_legacy_sjtu_data_migrated(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy-sjtu"
    legacy.mkdir()
    (legacy / "config.json").write_text(json.dumps({"k": 1}), encoding="utf-8")

    new_home = tmp_path / "new-home"
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(new_home))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(legacy))

    import telecom_agent.paths as paths
    importlib.reload(paths)
    paths.ensure_runtime_layout()
    assert (new_home / "config.json").read_text(encoding="utf-8") == json.dumps({"k": 1})
