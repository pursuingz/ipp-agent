import importlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import dotenv
import platformdirs
import pytest

from telecom_agent import instances


@pytest.fixture
def isolated_paths(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "runtime"
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    monkeypatch.setattr(os, "environ", {
        "USERPROFILE": str(tmp_path / "user"),
        "HOME": str(tmp_path / "user"),
        "TELECOM_AGENT_HOME": str(home),
        "TELECOM_AGENT_LEGACY_SJTU_HOME": str(legacy),
        "TELECOM_AGENT_REGISTRY": str(tmp_path / "registry.json"),
    })
    monkeypatch.setattr(platformdirs, "user_data_dir", lambda app: str(tmp_path / "defaults" / app))
    source = Path(__file__).resolve().parents[1] / "telecom_agent" / "paths.py"

    def load():
        spec = importlib.util.spec_from_file_location("telecom_agent._paths_import_test", source)
        module = importlib.util.module_from_spec(spec)
        module.__file__ = str(project / "telecom_agent" / "paths.py")
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    def managed(*, owner=None, explicit=True):
        home.mkdir()
        record = {
            "id": "i-paths-test", "name": "Paths test", "web_port": 7860,
            "project_root": str(owner or project), "data_dir": str(home),
            "python_executable": str((owner or project) / ".venv" / "python"),
        }
        (home / instances.MANIFEST_NAME).write_text(json.dumps(record), encoding="utf-8")
        if not explicit:
            os.environ.pop("TELECOM_AGENT_HOME")
            (project / instances.BINDING_NAME).write_text(json.dumps(record), encoding="utf-8")
        return record

    return SimpleNamespace(project=project, home=home, legacy=legacy, load=load, managed=managed)


def test_app_name_and_env_override(isolated_paths):
    paths = isolated_paths.load()
    assert paths.APP_NAME == "telecom-agent"
    assert paths.DATA_DIR == isolated_paths.home
    assert paths.CONFIG_PATH == isolated_paths.home / "config.json"


def test_legacy_sjtu_data_migrated(isolated_paths):
    (isolated_paths.legacy / "config.json").write_text(json.dumps({"k": 1}), encoding="utf-8")
    paths = isolated_paths.load()
    paths.ensure_runtime_layout()
    assert (isolated_paths.home / "config.json").read_text(encoding="utf-8") == json.dumps({"k": 1})


def test_managed_home_does_not_migrate_legacy_credentials(isolated_paths):
    (isolated_paths.legacy / "agent_config.json").write_text('{"api_key":"synthetic-legacy"}')
    os.environ["TELECOM_AGENT_NO_MIGRATION"] = "1"
    paths = isolated_paths.load()
    paths.ensure_runtime_layout()
    assert not paths.AGENT_CONFIG_PATH.exists()


@pytest.mark.parametrize("explicit", [True, False])
def test_managed_home_isolated_before_dotenv(isolated_paths, monkeypatch, explicit):
    record = isolated_paths.managed(explicit=explicit)
    (isolated_paths.home / ".env").write_text("OPENAI_API_KEY=synthetic-selected\n", encoding="utf-8")
    os.environ.update(OPENAI_API_KEY="synthetic-inherited", SCHOOL_TEST_PASSWORD="synthetic-inherited",
                      TELECOM_PAPERS_DIR=str(isolated_paths.legacy / "papers"))
    load_dotenv = dotenv.load_dotenv

    def selected_dotenv(path, **kwargs):
        assert "OPENAI_API_KEY" not in os.environ
        assert "SCHOOL_TEST_PASSWORD" not in os.environ
        assert os.environ.get("TELECOM_AGENT_NO_MIGRATION") == "1"
        assert os.environ.get("TELECOM_AGENT_INSTANCE_ID") == record["id"]
        assert path == isolated_paths.home / ".env"
        return load_dotenv(path, **kwargs)

    monkeypatch.setattr(dotenv, "load_dotenv", selected_dotenv)
    paths = isolated_paths.load()
    assert os.environ["OPENAI_API_KEY"] == "synthetic-selected"
    assert paths.PAPERS_DIR == isolated_paths.home / "papers"


def test_explicit_managed_home_disables_implicit_migration(isolated_paths):
    isolated_paths.managed()
    (isolated_paths.legacy / "agent_config.json").write_text('{"api_key":"synthetic-legacy"}')
    (isolated_paths.project / ".env").write_text("EMAIL_PASSWORD=synthetic-legacy\n", encoding="utf-8")
    paths = isolated_paths.load()
    assert not paths.AGENT_CONFIG_PATH.exists()
    assert not paths.ENV_PATH.exists()
    assert os.environ.get("TELECOM_AGENT_NO_MIGRATION") == "1"


@pytest.mark.parametrize("problem", ["corrupt", "identity", "home"])
def test_explicit_managed_metadata_rejected_before_side_effects(isolated_paths, monkeypatch, problem):
    record = isolated_paths.managed()
    manifest = isolated_paths.home / instances.MANIFEST_NAME
    if problem == "corrupt":
        manifest.write_text("broken", encoding="utf-8")
    elif problem == "identity":
        os.environ["TELECOM_AGENT_INSTANCE_ID"] = "i-other"
    else:
        manifest.write_text(json.dumps({**record, "data_dir": str(isolated_paths.legacy)}), encoding="utf-8")
    loads = []
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: loads.append(args))
    with pytest.raises(instances.InstanceError):
        isolated_paths.load()
    assert loads == []
    assert not (isolated_paths.home / "logs").exists()


@pytest.mark.parametrize("explicit", [True, False])
def test_old_owner_rejected_before_dotenv_or_layout(isolated_paths, monkeypatch, explicit):
    record = isolated_paths.managed(owner=isolated_paths.project.parent / "new-owner")
    if not explicit:
        os.environ.pop("TELECOM_AGENT_HOME")
        old_binding = {**record, "project_root": str(isolated_paths.project)}
        (isolated_paths.project / instances.BINDING_NAME).write_text(json.dumps(old_binding), encoding="utf-8")
    loads = []
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: loads.append(args))
    with pytest.raises(instances.InstanceError, match="instance_owner_mismatch"):
        isolated_paths.load()
    assert loads == []
    assert not (isolated_paths.home / "logs").exists()


def test_authorized_pending_old_execution_can_initialize(isolated_paths, monkeypatch):
    record = isolated_paths.managed(owner=isolated_paths.project.parent / "new-owner")
    argv = [str(isolated_paths.project / "scripts" / "remind_check.py"), "--test"]
    record["pending_services"] = [{
        "name": "remind-check", "installed": True, "program": sys.executable,
        "project_root": str(isolated_paths.project), "argv": argv,
    }]
    (isolated_paths.home / instances.MANIFEST_NAME).write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", argv)
    paths = isolated_paths.load()
    assert paths.DATA_DIR == isolated_paths.home
    assert os.environ.get("TELECOM_AGENT_NO_MIGRATION") == "1"


def test_cached_paths_import_preserves_loaded_credentials(isolated_paths, monkeypatch):
    isolated_paths.managed()
    (isolated_paths.home / ".env").write_text("OPENAI_API_KEY=synthetic-selected\n", encoding="utf-8")
    paths = isolated_paths.load()

    def unexpected_activation(*args, **kwargs):
        pytest.fail("cached paths import activated the instance again")

    monkeypatch.setattr(instances, "activate_instance", unexpected_activation)
    assert importlib.import_module(paths.__name__) is paths
    assert os.environ["OPENAI_API_KEY"] == "synthetic-selected"
