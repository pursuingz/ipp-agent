"""Host-side approval boundary for the arbitrary Python tool."""
from __future__ import annotations

import json
from types import SimpleNamespace

from telecom_agent.agent import runner, tools


class _Spinner:
    def __init__(self):
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1


def _fail_subprocess(*args, **kwargs):
    raise AssertionError("subprocess must not run without host approval")


def test_execute_python_is_denied_by_default(monkeypatch):
    monkeypatch.setattr(tools.subprocess, "run", _fail_subprocess)

    result = json.loads(tools.run_tool("execute_python", {"code": "print('unsafe')"}))

    assert result["ok"] is False
    assert result["requires_confirmation"] is True
    assert "print('unsafe')" in result["code"]


def test_model_arguments_cannot_smuggle_host_approval(monkeypatch):
    monkeypatch.setattr(tools.subprocess, "run", _fail_subprocess)

    result = json.loads(
        tools.run_tool(
            "execute_python",
            {
                "code": "print('unsafe')",
                "allow_dangerous": True,
                "_host_approved": True,
            },
        )
    )

    assert result["requires_confirmation"] is True


def test_host_approved_dispatch_executes_python(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="approved\n", stderr="")

    monkeypatch.setattr(tools.subprocess, "run", fake_run)

    result = json.loads(
        tools.run_tool(
            "execute_python",
            {"code": "print('approved')", "timeout": 12},
            allow_dangerous=True,
        )
    )

    assert result["ok"] is True
    assert result["stdout"] == "approved"
    assert calls[0][1]["timeout"] == 12


def test_runner_denies_python_when_terminal_confirmation_is_unavailable(monkeypatch):
    calls = []
    spinner = _Spinner()

    monkeypatch.setattr(runner, "_can_prompt_for_python_confirmation", lambda: False)
    monkeypatch.setattr(
        runner,
        "_get_run_tool",
        lambda: lambda name, args, **kwargs: calls.append((name, args, kwargs)) or "denied",
    )

    result = runner._run_tool_call("execute_python", {"code": "print(1)"}, spinner)

    assert result == "denied"
    assert spinner.stop_calls == 1
    assert calls == [("execute_python", {"code": "print(1)"}, {"allow_dangerous": False})]


def test_runner_grants_host_approval_only_after_yes(monkeypatch, capsys):
    calls = []
    spinner = _Spinner()

    monkeypatch.setattr(runner, "_can_prompt_for_python_confirmation", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    monkeypatch.setattr(
        runner,
        "_get_run_tool",
        lambda: lambda name, args, **kwargs: calls.append((name, args, kwargs)) or "executed",
    )

    result = runner._run_tool_call("execute_python", {"code": "print('visible')"}, spinner)

    assert result == "executed"
    assert calls[0][2] == {"allow_dangerous": True}
    assert "print('visible')" in capsys.readouterr().out


def test_runner_keeps_host_approval_false_after_no(monkeypatch):
    calls = []

    monkeypatch.setattr(runner, "_can_prompt_for_python_confirmation", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    monkeypatch.setattr(
        runner,
        "_get_run_tool",
        lambda: lambda name, args, **kwargs: calls.append(kwargs) or "denied",
    )

    runner._run_tool_call("execute_python", {"code": "print(1)"}, _Spinner())

    assert calls == [{"allow_dangerous": False}]


def test_runner_rejects_terminal_control_characters(monkeypatch):
    calls = []

    monkeypatch.setattr(runner, "_can_prompt_for_python_confirmation", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    monkeypatch.setattr(
        runner,
        "_get_run_tool",
        lambda: lambda name, args, **kwargs: calls.append(kwargs) or "denied",
    )

    runner._run_tool_call("execute_python", {"code": "\x1b[2Jprint('hidden')"}, _Spinner())

    assert calls == [{"allow_dangerous": False}]
