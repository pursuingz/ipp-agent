"""Reachable CLI and agent surfaces must describe the Telecom fork."""
from __future__ import annotations

import argparse
import importlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from telecom_agent import cli
from telecom_agent.agent import tools

chat_loop_module = importlib.import_module("telecom_agent.agent.chat_loop")


def _setup_parser():
    parser = cli.build_parser()
    subparsers_action = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    return subparsers_action.choices["setup"]


def test_setup_help_exposes_telecom_credentials_not_canvas():
    help_text = _setup_parser().format_help()

    assert "--school-username" in help_text
    assert "--email-username" in help_text
    assert "--school-password" not in help_text
    assert "--email-password" not in help_text
    assert "canvas" not in help_text.lower()


def test_check_setup_does_not_advertise_canvas(monkeypatch, tmp_path):
    from telecom_agent import config, instances, paths, scheduler

    config_path = tmp_path / "config.json"
    monkeypatch.setattr(paths, "CONFIG_PATH", config_path)
    monkeypatch.setattr(paths, "AGENT_CONFIG_PATH", tmp_path / "agent_config.json")
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    monkeypatch.setattr(config, "_load_env", lambda: None)
    monkeypatch.setattr(instances, "runtime_instance", lambda: None)
    monkeypatch.setattr(scheduler, "daemon_status", lambda **kwargs: {"complete": False, "services": []})
    paths.atomic_write_json(paths.AGENT_CONFIG_PATH, {
        "api_key": "key", "model": "model", "base_url": "https://api.example"
    })

    result = tools.tool_check_setup()

    assert set(result) == {"agent", "campus", "config_file_exists", "checked_at", "evidence"}
    assert result["agent"]["configured"] is True
    assert result["agent"]["base_url"] == "https://api.example"
    assert result["agent"]["model"] == "model"
    assert result["agent"]["verified"] is None
    assert result["campus"] == {}
    assert result["config_file_exists"] is False
    assert result["checked_at"] == result["evidence"]["checked_at"]
    assert result["evidence"]["check_mode"] == "passive"
    assert result["evidence"]["complete"] is False
    assert result["evidence"]["capabilities"]["canvas_homework"]["support"] == "deferred"
    assert result["evidence"]["capabilities"]["legacy_sjtu"]["support"] == "disconnected"
    assert "canvas" not in result


def test_school_credentials_do_not_create_canvas_config(monkeypatch, tmp_path):
    env_path = tmp_path / ".env"
    config_path = tmp_path / "config.json"
    monkeypatch.setattr(tools, "ENV_PATH", env_path)
    monkeypatch.setattr(tools, "CONFIG_PATH", config_path)
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_USERNAME", raising=False)
    monkeypatch.delenv("SCHOOL_TELECOM_PARIS_PASSWORD", raising=False)

    result = tools.tool_save_credentials(
        school_id="telecom-paris",
        school_username="student-26",
        school_password="secret",
    )

    assert result["success"] is True
    assert "SCHOOL_TELECOM_PARIS_USERNAME=student-26" in env_path.read_text(encoding="utf-8")
    assert not config_path.exists()


def test_update_never_rebases_after_fast_forward_failure(monkeypatch, capsys):
    calls = []

    def completed(returncode=0, stdout=b"", stderr=b""):
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    def fake_run(command, **kwargs):
        calls.append(list(command))
        args = list(command)[1:]
        if args == ["rev-parse", "--is-inside-work-tree"]:
            return completed(stdout=b"true\n")
        if args == ["rev-parse", "HEAD"]:
            return completed(stdout=b"local\n")
        if args[:3] == ["fetch", "--quiet", "--no-tags"]:
            return completed()
        if args == ["rev-parse", "@{u}"]:
            return completed(stdout=b"remote\n")
        if args[:2] == ["rev-list", "--count"]:
            return completed(stdout=b"1\n")
        if args[:2] == ["log", "--oneline"]:
            return completed(stdout=b"abcd Telecom update\n")
        if args == ["pull", "--ff-only"]:
            return completed(returncode=1, stdout="", stderr="diverged")
        raise AssertionError(f"unexpected command: {command}")

    monkeypatch.setattr("shutil.which", lambda name: "git")
    monkeypatch.setattr(subprocess, "run", fake_run)

    rc = cli._cmd_update(
        SimpleNamespace(skip_git=False, upgrade_deps=False, update_playwright=False)
    )

    output = capsys.readouterr().out.lower()
    assert rc == 1
    assert not any("--rebase" in command for command in calls)
    assert "reset --hard" not in output
    assert "telecom-agent" in output


def test_package_and_chat_labels_are_telecom_only():
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    package_init = (root / "telecom_agent" / "__init__.py").read_text(encoding="utf-8")
    chat_source = (root / "telecom_agent" / "agent" / "chat_loop.py").read_text(encoding="utf-8")

    assert "SJTU campus agent" not in pyproject
    assert "SJTU Agent package" not in package_init
    assert "sjtu-agent" not in chat_source
    assert "SJTU DDL Agent" not in chat_source
