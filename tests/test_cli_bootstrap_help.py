"""Fresh-process CLI parsing must not initialize any runtime or provider."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


_READ_ONLY_PARSE = r'''
import importlib.abc
import json
import os
import sys

class NoRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        blocked = ("telecom_agent.paths", "telecom_agent.config", "telecom_agent.campus",
                   "telecom_agent.setup_wizard", "dotenv")
        if any(fullname == name or fullname.startswith(name + ".") for name in blocked):
            raise AssertionError("parser imported runtime: " + fullname)

def no_side_effects(event, args):
    if event in {"os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.system",
                 "subprocess.Popen", "socket.connect", "socket.bind"}:
        raise AssertionError("parser side effect: " + event)
    if event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        raise AssertionError("parser opened a file for writing")

sys.meta_path.insert(0, NoRuntime())
sys.addaudithook(no_side_effects)
from telecom_agent import cli, i18n
if sys.argv[1] == "import":
    print("imported without runtime")
elif sys.argv[1] == "bootstrap":
    from pathlib import Path
    from telecom_agent import bootstrap, instances
    project = Path(os.environ["HOME"]) / "project"
    instances._root = lambda: project
    bootstrap.__file__ = str(project / "telecom_agent" / "bootstrap.py")
    def no_setup():
        raise AssertionError("help/validation entered instance selection")
    bootstrap.prepare_setup = no_setup
    raise SystemExit(bootstrap.main(json.loads(sys.argv[2])))
else:
    with i18n.language_context(sys.argv[1]):
        args = cli.build_parser().parse_args(json.loads(sys.argv[2]))
        print(json.dumps({"command": args.command, "lang": args.lang,
                          "dispatch_ready": callable(args.func)}))
'''


def _parse(tmp_path, argv, language="en"):
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    for name in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME"):
        env[name] = str(tmp_path / name.lower())
    env["TELECOM_AGENT_REGISTRY"] = str(tmp_path / "registry.json")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", "-c", _READ_ONLY_PARSE, language, json.dumps(argv)],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True,
        encoding="utf-8", timeout=30,
    )


def test_import_cli_has_no_runtime_dependencies(tmp_path):
    result = _parse(tmp_path, [], language="import")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("language", ["en", "fr", "zh"])
@pytest.mark.parametrize("argv", [["--help"], ["--version"], ["setup", "--help"],
                                  ["install-daemons", "--help"], ["ddl", "--help"]])
def test_help_and_version_are_read_only(tmp_path, argv, language):
    result = _parse(tmp_path, argv, language)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv", [["setup", "--unknown"], ["--lang=invalid", "setup"],
                                  ["setup", "--daily-report-time", "invalid"],
                                  ["setup", "--services", "invalid"]])
def test_invalid_setup_arguments_fail_without_runtime(tmp_path, argv):
    result = _parse(tmp_path, argv)
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv", [["--lang=fr", "setup", "--skip-launchd"],
                                  ["--lang", "fr", "setup", "--services", "remind-check"]])
def test_setup_can_be_fully_parsed_before_instance_selection(tmp_path, argv):
    result = _parse(tmp_path, argv, "fr")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"command": "setup", "lang": "fr", "dispatch_ready": True}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv,exit_code", [
    (["--help"], 0), (["--version"], 0), (["setup", "--help"], 0),
    (["--lang=fr", "setup", "--help"], 0),
    (["setup", "--unknown"], 2), (["--lang=invalid", "setup"], 2),
])
def test_bootstrap_help_and_validation_use_real_read_only_parser(tmp_path, argv, exit_code):
    result = _parse(tmp_path, argv, "bootstrap")
    assert result.returncode == exit_code, result.stderr
    assert "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []
