"""CLI language contracts, with isolated preferences and fake external services."""
from __future__ import annotations

import argparse
import importlib
import json
import shutil
import site
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter
from types import SimpleNamespace

import pytest

from telecom_agent import cli, config, i18n, paths


@pytest.fixture(autouse=True)
def isolated_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(paths, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(config.ConfigStore, "_instance", None)
    store = config.ConfigStore()
    monkeypatch.setattr(config, "cfg", store)
    monkeypatch.setattr(cli, "cfg", store)
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(i18n, "_catalogs", {})
    monkeypatch.setattr(cli, "_force_utf8_stdio", lambda: None)
    return store


@pytest.mark.parametrize("language,usage,heading,description", [
    ("en", "usage:", "options:", "Deployable CLI for Telecom Agent."),
    ("fr", "utilisation :", "options :", "Interface en ligne de commande de Telecom Agent."),
    ("zh", "用法：", "选项:", "Telecom Agent 命令行工具。"),
])
@pytest.mark.parametrize("explicit", [False, True])
def test_language_is_initialized_before_help(
    language, usage, heading, description, explicit, isolated_cli, capsys,
):
    isolated_cli.update({"language": "en" if explicit else language, "language_selected": True})
    before = paths.CONFIG_PATH.read_bytes()
    argv = ["--lang", language, "--help"] if explicit else ["--help"]
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert usage in out
    assert heading in out
    assert description in out
    assert "--lang {en,fr,zh}" in out
    assert "install-daemons" in out
    assert paths.CONFIG_PATH.read_bytes() == before


@pytest.mark.parametrize("language,command,snippet", [
    ("en", "ddl", "include all past assignments"),
    ("fr", "ddl", "inclure tous les devoirs passés"),
    ("zh", "ddl", "包含所有历史作业"),
    ("fr", "schedule", "date de début"),
    ("zh", "schedule", "开始日期"),
    ("fr", "update", "git pull"),
    ("zh", "update", "跳过 git pull"),
    ("fr", "add-mcp-server", "identifiant court du serveur MCP"),
    ("zh", "install-daemons", "后端选择"),
])
def test_subcommand_help_is_localized(language, command, snippet, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([f"--lang={language}", command, "--help"])
    assert exc.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert snippet in out
    if language == "fr":
        assert "utilisation :" in out
        assert "afficher cette aide et quitter" in out
    elif language == "zh":
        assert "用法：" in out
        assert "显示此帮助并退出" in out


def test_setup_registered_parser_inherits_localized_headings(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--lang", "fr", "setup", "--help"])
    out = capsys.readouterr().out
    assert "utilisation :" in out
    assert "options :" in out
    assert "afficher cette aide et quitter" in out


def test_transient_override_resets_on_next_main_call(isolated_cli, capsys):
    isolated_cli.update({"language": "fr", "language_selected": True, "schools": {}})
    before = paths.CONFIG_PATH.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(["--lang", "zh", "--help"])
    assert "选项:" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "options :" in capsys.readouterr().out
    assert paths.CONFIG_PATH.read_bytes() == before


def test_help_still_exits_before_later_incomplete_option(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--lang", "fr", "--help", "--lang"])
    assert exc.value.code == 0
    assert "Interface en ligne de commande" in capsys.readouterr().out


def test_incomplete_repeated_option_keeps_recognized_language(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--lang", "fr", "--lang"])
    assert exc.value.code == 2
    assert "arguments invalides" in capsys.readouterr().err


@pytest.mark.parametrize("argv,diagnostic", [
    (["--lang", "de"], "de"),
    (["--lang"], "--lang"),
    (["bogus-command"], "bogus-command"),
    (["schedule", "--from", "2026-99-01"], "2026-99-01"),
    (["web", "--port", "invalid"], "invalid"),
    (["grades", "--unknown"], "--unknown"),
    (["add-skill"], "name"),
])
@pytest.mark.parametrize("language,summary,details", [
    ("fr", "arguments invalides", "Détails"),
    ("zh", "参数无效", "详细信息"),
])
def test_parse_errors_have_localized_summary_and_original_identifiers(
    argv, diagnostic, language, summary, details, isolated_cli, capsys,
):
    isolated_cli.update({"language": language})
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert summary in err
    assert details in err
    assert diagnostic in err
    assert "usage:" not in err


def test_language_override_does_not_consume_passthrough_arguments(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run_module", lambda name, args: print(json.dumps(args)) or 0)
    assert cli.main(["--lang", "fr", "chat", "--", "--lang", "zh"]) == 0
    assert json.loads(capsys.readouterr().out) == ["--", "--lang", "zh"]
    assert i18n.get_language() == "fr"


def test_localized_parser_does_not_mutate_standard_argparse(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--lang", "fr", "--help"])
    capsys.readouterr()
    help_text = argparse.ArgumentParser(prog="other-app").format_help()
    assert help_text.startswith("usage: other-app")
    assert "show this help message and exit" in help_text


@pytest.mark.parametrize("language,snippets", [
    ("en", ("Due", "School", "When", "Room", "Period", "Grade")),
    ("fr", ("Échéance", "École", "Horaire", "Salle", "Période", "Note")),
    ("zh", ("截止时间", "学校", "时间", "教室", "学期", "成绩")),
])
def test_query_headers_localized_and_original_content_preserved(language, snippets, monkeypatch, capsys):
    i18n.set_language(language)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [SimpleNamespace(id="telecom_paris")])
    start = datetime(2026, 9, 7, 10, 30, tzinfo=timezone(timedelta(hours=2)))
    monkeypatch.setattr(cli, "collect_ddls", lambda **_: [{
        "due": start, "submitted": True, "school": "telecom_paris",
        "course": "Réseaux 原始课程", "name": "Devoir 原始作业", "url": "https://example.test/assign/1",
    }])
    monkeypatch.setattr(cli, "collect_schedule", lambda **_: [{
        "start": start, "end": start + timedelta(hours=2), "school": "telecom_paris",
        "room": "B42", "description": "Réseaux 原始课程", "title": "CSC_1", "type": "Cours magistral",
    }])
    monkeypatch.setattr(cli, "collect_grades", lambda **_: [{
        "code": "CSC_1", "period": "S1-P1", "coeff": "2", "note": "17/20",
        "ects": "5/5", "school": "telecom_paris", "title": "Réseaux 原始课程",
    }])
    args = argparse.Namespace(school=None)
    for command in (cli._cmd_ddl, cli._cmd_schedule, cli._cmd_grades):
        assert command(args) == 0
    out = capsys.readouterr().out
    for snippet in (*snippets, "telecom_paris", "Réseaux 原始课程", "Devoir 原始作业",
                    "Cours magistral", "CSC_1", "17/20", "https://example.test/assign/1"):
        assert snippet in out
    assert "2026-09-07 10:30–12:30" in out
    assert "Mon " not in out and "Sep " not in out


@pytest.mark.parametrize("command,collector,fr,zh", [
    ("ddl", "collect_ddls", "Aucun devoir Moodle à venir ou récemment en retard.", "没有即将到期或最近逾期的 Moodle 作业。"),
    ("schedule", "collect_schedule", "Aucun cours dans la période sélectionnée.", "所选时间段内没有课程。"),
    ("grades", "collect_grades", "Aucune note trouvée.", "未找到成绩。"),
])
@pytest.mark.parametrize("language", ["fr", "zh"])
def test_empty_results_follow_language(command, collector, fr, zh, language, monkeypatch, capsys):
    i18n.set_language(language)
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [SimpleNamespace(id="telecom_paris")])
    monkeypatch.setattr(cli, collector, lambda **_: [])
    assert getattr(cli, f"_cmd_{command}")(argparse.Namespace(school=None)) == 0
    assert capsys.readouterr().out.strip() == (fr if language == "fr" else zh)


@pytest.mark.parametrize("command", ["login", "ddl", "schedule", "grades"])
@pytest.mark.parametrize("school", [None, "unknown-school"])
def test_school_configuration_errors_are_localized(command, school, monkeypatch, capsys):
    i18n.set_language("fr")
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [])
    assert getattr(cli, f"_cmd_{command}")(argparse.Namespace(school=school)) == 1
    out = capsys.readouterr().out
    assert "Aucune école" in out
    if school:
        assert school in out
    else:
        assert "telecom-agent setup --school" in out


@pytest.mark.parametrize("token,state", [("do-not-print-this-token", "défini"), ("", "VIDE")])
def test_login_status_is_localized_without_exposing_tokens(token, state, monkeypatch, capsys):
    from telecom_agent.campus import auth

    i18n.set_language("fr")
    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [SimpleNamespace(id="telecom_paris")])
    monkeypatch.setattr(auth, "login_school", lambda *_args, **_kwargs: {
        "ws_token": token, "cookies": {"moodle.example.test": []},
    })
    assert cli._cmd_login(argparse.Namespace(school=None, show=False)) == (0 if token else 1)
    out = capsys.readouterr().out
    assert "Connexion à telecom_paris" in out
    if token:
        assert f"ws_token={state}" in out
        assert "domaines des cookies" in out and "moodle.example.test" in out
    else:
        assert "ws_token=" not in out
    assert "do-not-print-this-token" not in out
    if not token:
        assert "avertissement" in out


def test_top_level_failure_has_localized_summary_and_diagnostic(monkeypatch, capsys):
    def fail(_):
        raise RuntimeError("upstream diagnostic XYZ-17")

    monkeypatch.setattr(cli, "_cmd_grades", fail)
    assert cli.main(["--lang", "fr", "grades"]) == 1
    err = capsys.readouterr().err
    assert "Échec de la commande" in err
    assert "Détails : upstream diagnostic XYZ-17" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("exception,snippet", [
    ("ManualLoginRequired", "connexion manuelle requise"),
    ("RuntimeError", "échec"),
])
def test_login_errors_preserve_underlying_diagnostics(exception, snippet, monkeypatch, capsys):
    from telecom_agent.campus import auth

    i18n.set_language("fr")
    error = auth.ManualLoginRequired if exception == "ManualLoginRequired" else RuntimeError

    def fail(*args, **kwargs):
        raise error("SSO diagnostic ABC")

    monkeypatch.setattr(cli.cfg, "enabled_schools", lambda: [SimpleNamespace(id="telecom_paris")])
    monkeypatch.setattr(auth, "login_school", fail)
    assert cli._cmd_login(argparse.Namespace(school=None)) == 1
    out = capsys.readouterr().out
    assert snippet in out and "SSO diagnostic ABC" in out


def test_script_resolution_error_is_localized(capsys):
    i18n.set_language("zh")
    assert cli._run_script("missing_cli_test_script_4821") == 1
    err = capsys.readouterr().err
    assert "未找到" in err and "已尝试路径" in err
    assert "missing_cli_test_script_4821.py" in err


def test_content_file_failure_has_localized_summary(tmp_path, capsys):
    i18n.set_language("fr")
    path = tmp_path / "missing-content.md"
    assert cli._cmd_add_skill(argparse.Namespace(content="", content_file=str(path))) == 1
    err = capsys.readouterr().err
    assert "Impossible de lire --content-file" in err
    assert "Détails" in err and "missing-content.md" in err


def test_daemon_failure_has_localized_summary(monkeypatch, capsys):
    def fail(**kwargs):
        raise RuntimeError("unsupported service ABC")

    monkeypatch.setattr(cli, "install_daemons", fail)
    assert cli.main(["--lang", "zh", "install-daemons", "--write-only"]) == 1
    err = capsys.readouterr().err
    assert "后台服务安装失败" in err
    assert "详细信息：unsupported service ABC" in err


@pytest.mark.parametrize("language", ["en", "fr", "zh"])
def test_doctor_json_keeps_machine_keys_and_original_data(language, monkeypatch, capsys):
    import agent

    i18n.set_language(language)
    monkeypatch.setattr(cli, "describe_runtime_paths", lambda: {"data_dir": "raw-path"})
    monkeypatch.setattr(agent, "tool_check_setup", lambda: {"campus": {"telecom_paris": {"ready": True}}})
    monkeypatch.setattr(cli, "_probe_all_schools", lambda: {"telecom_paris": {"moodle": "diagnostic 原文"}})
    assert cli._cmd_doctor(argparse.Namespace(check=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload) == {"version", "paths", "setup", "campus_probe"}
    assert payload["paths"] == {"data_dir": "raw-path"}
    assert payload["setup"] == {"campus": {"telecom_paris": {"ready": True}}}
    assert payload["campus_probe"] == {"telecom_paris": {"moodle": "diagnostic 原文"}}


@pytest.mark.parametrize("function,value,snippet", [
    ("_parse_hhmm", "30:00", "HH:MM"),
    ("_parse_ymd", "not-a-date", "YYYY-MM-DD"),
    ("_parse_kv_items", ["invalid"], "KEY=VALUE"),
    ("_parse_kv_items", ["=value"], "value"),
])
def test_cli_validation_uses_selected_language(function, value, snippet):
    i18n.set_language("zh")
    with pytest.raises((ValueError, argparse.ArgumentTypeError)) as exc:
        getattr(cli, function)(value)
    message = str(exc.value)
    assert snippet in message
    assert any("\u4e00" <= char <= "\u9fff" for char in message)


@pytest.mark.parametrize("branch,snippet,expected_rc", [
    ("missing_git", "Git est introuvable", 1),
    ("not_repo", "n'est pas un dépôt Git", 1),
    ("fetch_failed", "Impossible de contacter le dépôt distant", 1),
    ("up_to_date", "La version est déjà à jour", 0),
    ("pull_failed", "aucune commande modifiant l'historique", 1),
    ("install_failed", "Échec de l'installation des dépendances", 1),
    ("success", "Mise à jour terminée", 0),
])
def test_update_messages_localized_with_no_real_update(branch, snippet, expected_rc, monkeypatch, capsys):
    i18n.set_language("fr")
    monkeypatch.setattr(shutil, "which", lambda _: None if branch == "missing_git" else "fake-git")
    monkeypatch.setattr(site, "getsitepackages", lambda: [])
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        words = command[1:]
        stdout = b""
        rc = 0
        if words == ["rev-parse", "--is-inside-work-tree"]:
            rc = int(branch == "not_repo")
        elif words == ["rev-parse", "HEAD"]:
            stdout = b"local"
        elif words[:1] == ["rev-parse"]:
            stdout = b"local" if branch == "up_to_date" else b"remote"
        elif words[:1] == ["fetch"]:
            rc = int(branch == "fetch_failed")
        elif words[:1] == ["rev-list"]:
            stdout = b"1"
        elif words[:1] == ["log"]:
            stdout = b"abc123 original commit title"
        elif words[:1] == ["pull"]:
            rc = int(branch == "pull_failed")
        elif words[:3] == ["-m", "pip", "install"]:
            rc = int(branch == "install_failed")
        else:
            pytest.fail(f"Unexpected external command: {command!r}")
        return SimpleNamespace(returncode=rc, stdout=stdout, stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    rc = cli._cmd_update(argparse.Namespace(skip_git=False, upgrade_deps=False, update_playwright=False))
    assert rc == expected_rc
    out = capsys.readouterr().out
    assert "Version actuelle" in out
    assert snippet in out
    assert not any(word in {"reset", "rebase", "push"} for command in calls for word in command)
    if branch in {"pull_failed", "install_failed", "success"}:
        assert ["fake-git", "pull", "--ff-only"] in calls
        assert "original commit title" in out
    if branch == "pull_failed":
        assert not any("pip" in command for command in calls)


@pytest.mark.parametrize("language,playwright,pth,complete", [
    ("en", "Updating Playwright Chromium", "Refreshed .pth file", "Update complete"),
    ("fr", "Mise à jour de Playwright Chromium", "Fichier .pth actualisé", "Mise à jour terminée"),
    ("zh", "正在更新 Playwright Chromium", "已刷新 .pth 文件", "更新完成"),
])
def test_optional_update_messages_keep_commands_and_isolate_pth(
    language, playwright, pth, complete, tmp_path, monkeypatch, capsys,
):
    i18n.set_language(language)
    monkeypatch.setattr(shutil, "which", lambda _: "fake-git")
    monkeypatch.setattr(site, "getsitepackages", lambda: [str(tmp_path)])
    monkeypatch.setattr(cli.sys, "platform", "win32")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert cli._cmd_update(argparse.Namespace(skip_git=True, upgrade_deps=True, update_playwright=True)) == 0
    out = capsys.readouterr().out
    assert playwright in out and pth in out and complete in out
    assert calls == [
        ["fake-git", "rev-parse", "--is-inside-work-tree"],
        [cli.sys.executable, "-m", "pip", "install", "-e", str(paths.PROJECT_ROOT), "--quiet", "--upgrade"],
        [cli.sys.executable, "-m", "playwright", "install", "chromium"],
    ]
    assert (tmp_path / "telecom_agent_editable_path.pth").read_text(encoding="utf-8") == str(paths.PROJECT_ROOT) + "\n"


def test_update_nonfatal_diagnostics_and_pending_version_are_localized(monkeypatch, capsys):
    i18n.set_language("fr")
    monkeypatch.setattr(shutil, "which", lambda _: "fake-git")
    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))

    def fail(*args):
        raise OSError("read-only XYZ")

    monkeypatch.setattr(site, "getsitepackages", fail)
    monkeypatch.setattr(importlib, "reload", fail)
    assert cli._cmd_update(argparse.Namespace(skip_git=True, upgrade_deps=False, update_playwright=False)) == 0
    out = capsys.readouterr().out
    assert "Impossible d'écrire le fichier .pth (non bloquant)" in out
    assert "Détails : read-only XYZ" in out
    assert "disponible après réouverture du terminal" in out


@pytest.mark.parametrize("language", ["en", "fr", "zh"])
def test_all_cli_help_surfaces_resolve_catalog_keys(language):
    i18n.set_language(language)
    parser = cli.build_parser()
    commands = next(action.choices for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    for command_parser in [parser, *commands.values()]:
        help_text = command_parser.format_help()
        assert "cli.help." not in help_text
        assert "cli.parser." not in help_text


def test_cli_catalogs_have_matching_keys_and_placeholders():
    directory = Path(cli.__file__).parent / "locales"
    catalogs = {}
    for language in ("en", "fr", "zh"):
        path = directory / f"cli.{language}.json"
        assert path.exists(), f"Missing CLI catalog: {path.name}"
        catalogs[language] = json.loads(path.read_text(encoding="utf-8"))
    assert catalogs["en"].keys() == catalogs["fr"].keys() == catalogs["zh"].keys()
    for key in catalogs["en"]:
        fields = []
        for language in catalogs:
            value = catalogs[language][key]
            assert value and key.startswith("cli.")
            fields.append({field for _, field, _, _ in Formatter().parse(value) if field is not None})
        assert fields[0] == fields[1] == fields[2], key
