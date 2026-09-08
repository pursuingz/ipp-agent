"""Validate the installed entrypoint boundary in a fresh, isolated interpreter."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


_HELP = r'''
import importlib.abc
import json
import os
import sys
from pathlib import Path

class NoRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {"telecom_agent.paths", "telecom_agent.config", "dotenv", "telecom_agent.setup_wizard"}:
            raise AssertionError("runtime imported before selection: " + fullname)

def no_writes(event, args):
    if event in {"os.mkdir", "os.remove", "os.rename", "os.rmdir", "subprocess.Popen", "socket.connect", "socket.bind"}:
        raise AssertionError("read-only command had side effects: " + event)
    if event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        raise AssertionError("read-only command wrote a file")

sys.meta_path.insert(0, NoRuntime())
sys.addaudithook(no_writes)
from telecom_agent import bootstrap, instances
root = Path(os.environ["TEST_ROOT"])
bootstrap.__file__ = str(root / "telecom_agent" / "bootstrap.py")
instances._root = lambda: root
bootstrap.prepare_setup = lambda: (_ for _ in ()).throw(AssertionError("help/invalid arguments started setup"))
if sys.argv[1] == '["install-footer"]':
    from telecom_agent.install_messages import main
    main(["--python", sys.executable, "--platform", "windows"])
    raise SystemExit(0)
raise SystemExit(bootstrap.main(json.loads(sys.argv[1])))
'''


@pytest.mark.parametrize("argv,expected", [
    (["--help"], 0), (["--version"], 0), (["setup", "--help"], 0),
    (["--lang=fr", "setup", "--help"], 0), (["setup", "--invalid"], 2),
    (["install-footer"], 0),
])
def test_actual_bootstrap_help_is_read_only(tmp_path, argv, expected):
    env = {key: value for key, value in os.environ.items()
           if key in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME", "TEST_ROOT"):
        env[key] = str(tmp_path / key.lower())
    env.update(TELECOM_AGENT_REGISTRY=str(tmp_path / "registry.json"),
               PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-B", "-c", _HELP, json.dumps(argv)],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True,
        encoding="utf-8", timeout=30)
    assert result.returncode == expected, result.stderr
    assert list(tmp_path.iterdir()) == []
