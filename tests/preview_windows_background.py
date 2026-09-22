"""Real pythonw smoke check; isolated fake state, no network or OS task changes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


CHILD = r'''
import ctypes
import json
from pathlib import Path
import socket
import subprocess
import sys

root, runtime, result = map(Path, sys.argv[1:])
sys.path.insert(0, str(root))
import dotenv
dotenv.load_dotenv = lambda *a, **k: False

def forbidden(*a, **k):
    raise AssertionError("External operation forbidden in smoke check")

socket.socket.connect = forbidden
subprocess.run = forbidden
from telecom_agent import instances
instances.read_binding = lambda *a, **k: None
from telecom_agent.bootstrap import main
from telecom_agent import terminal_ui

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GetConsoleWindow.restype = ctypes.c_void_p
window = kernel.GetConsoleWindow()
sys.stdout = sys.stderr = None
terminal_ui.print_json({"smoke": True})
code = main(["remind-check", "--test"])
result.write_text(json.dumps({"console_window": window, "exit_code": code,
    "state_written": (runtime / "remind_state.json").exists()}), encoding="utf-8")
raise SystemExit(code)
'''


def main():
    if sys.platform != "win32":
        raise SystemExit("Windows only")
    root = Path(__file__).resolve().parents[1]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise SystemExit("Use the project Windows virtual environment")
    runtime = root / (".test_runtime_pythonw_" + uuid.uuid4().hex)
    runtime.mkdir()
    config = {"language": "en", "language_selected": True, "schools": [],
              "ddl_deadline_guard_enabled": False, "telegram_enabled": False}
    (runtime / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (runtime / "reminders.json").write_text('{"reminders": []}', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith((
        "TELECOM_", "OPENAI_", "DEEPSEEK_", "EMAIL_", "SCHOOL_", "TELEGRAM_", "WECHAT_", "CANVAS_"))}
    env.update(TELECOM_AGENT_HOME=str(runtime), TELECOM_AGENT_NO_MIGRATION="1",
               TELECOM_AGENT_REGISTRY=str(runtime / "registry.json"),
               TELECOM_AGENT_LEGACY_SJTU_HOME=str(runtime / "legacy"))
    for index in range(3):
        result = runtime / f"result-{index}.json"
        completed = subprocess.run(
            [str(pythonw), "-I", "-B", "-c", CHILD, str(root), str(runtime), str(result)],
            env=env, cwd=runtime, timeout=30,
        )
        assert completed.returncode == 0, f"pythonw failed: {completed.returncode}"
        data = json.loads(result.read_text(encoding="utf-8"))
        assert not data["console_window"], data
        assert data["exit_code"] == 0 and not data["state_written"], data
        print(f"pythonw run {index + 1}: PASS (no console, reminder test completed)")
    print("3 real pythonw checks passed; no notifications or OS task changes.")


if __name__ == "__main__":
    main()
