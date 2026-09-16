"""Concise setup output with isolated storage and simulated external boundaries."""
from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


def isolate(monkeypatch, root):
    for key in list(os.environ):
        if key.startswith(("TELECOM_", "OPENAI_", "DEEPSEEK_", "EMAIL_",
                           "SCHOOL_", "TELEGRAM_", "WECHAT_", "CANVAS_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(root / "data"))
    monkeypatch.setenv("TELECOM_AGENT_REGISTRY", str(root / "registry" / "instances.json"))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(root / "legacy"))
    monkeypatch.setenv("TELECOM_AGENT_NO_MIGRATION", "1")
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: False)


@pytest.fixture
def isolated(monkeypatch):
    root = Path(tempfile.mkdtemp(prefix=".test_runtime_concise_unit_", dir=Path(__file__).resolve().parents[1]))
    isolate(monkeypatch, root)
    from telecom_agent import i18n
    monkeypatch.setattr(i18n, "_current", "en")
    return root


def service_context(monkeypatch, root, *, pending=False):
    from telecom_agent import setup_features as features
    item = {"id": "i-preview", "name": "Preview", "project_root": str(root / "app"),
            "python_executable": str(root / "app" / "python.exe"),
            "data_dir": str(root / "data"), "web_port": 7862,
            "setup_completed": True, "pending_services": []}
    if pending:
        item["pending_services"] = [
            {"name": name, "installed": True, "enabled": False,
             "task_name": "PRIVATE-OLD-TASK-" + name, "program": "old-python.exe"}
            for name in ("remind-check", "daily-report", "morning-report", "noon-report", "care-morning", "care-evening")]
        item["takeover_pending"] = True
    args = SimpleNamespace(services=["remind-check", "web"], skip_launchd=False,
                           assume_yes=False, remind_interval=60, daily_report_time=(22, 0),
                           write_daemons_only=False)
    calls = []
    monkeypatch.setattr(features, "_status", lambda **kw: {"complete": True, "services": [
        {"name": name, "installed": False, "enabled": False, "path_matches": None}
        for name in kw["service_names"]]})
    monkeypatch.setattr(features, "_prerequisites", lambda name: name in {"remind-check", "web"})
    monkeypatch.setattr(features, "_install", lambda **kw: calls.append(kw) or {
        "services": [{"name": kw["service_names"][0], "success": True}]})
    monkeypatch.setattr(features, "_save_instance", lambda row, **kw: {**row, **kw})
    return SimpleNamespace(item=item, args=args, calls=calls, features=features)


def configure(context, answers, **kwargs):
    output = []
    replies = iter(answers)

    def read(prompt):
        output.append(prompt)
        return next(replies)

    ok = context.features.configure_services(context.item, context.args,
                                             read=read, say=output.append, **kwargs)
    return ok, "\n".join(output)


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
def test_old_reminder_skip_explains_consent_without_internal_state(isolated, monkeypatch, lang):
    from telecom_agent import i18n
    context = service_context(monkeypatch, isolated, pending=True)
    context.args.services = ["remind-check"]
    with i18n.language_context(lang):
        ok, output = configure(context, [""])
        assert ok and not context.calls
        assert "None" not in output and "PRIVATE-OLD-TASK" not in output
        assert "remind-check" not in output
        assert i18n.t("instances.pending_tasks") in output
        assert i18n.t("instances.service.remind-check") in output
        assert i18n.t("instances.service_takeover") in output
        assert "60" not in output


@pytest.mark.parametrize("write_only", [False, True])
def test_web_result_never_claims_activation_or_delivery(isolated, monkeypatch, write_only):
    context = service_context(monkeypatch, isolated)
    context.args.services = ["web"]
    context.args.write_daemons_only = write_only
    ok, output = configure(context, ["y"])
    assert ok and len(context.calls) == 1
    assert context.calls[0]["load"] is (not write_only)
    assert "login" in output.lower()
    assert "notification" not in output.lower()
    assert "enabled" not in output.lower()
    assert ("definitions saved" if write_only else "activation not verified") in output


@pytest.mark.parametrize("result", [
    {"success": True}, {"success": True, "load_success": False},
    {"success": True, "start_success": False}, {"success": False},
])
def test_disabled_takeover_or_failed_start_never_claims_ready(isolated, monkeypatch, result):
    context = service_context(monkeypatch, isolated, pending=True)
    context.args.services = ["remind-check"]
    monkeypatch.setattr(context.features, "_install", lambda **kw: {
        "services": [{"name": "remind-check", **result}]})
    ok, output = configure(context, ["y"])
    assert ok
    assert "enabled" not in output.lower()
    assert "notification delivery" not in output.lower()
    assert ("activation not verified" if result["success"] else "incomplete") in output


@pytest.mark.parametrize("relevant", [False, True])
def test_unconfigured_optional_services_only_warn_when_relevant(isolated, monkeypatch, relevant):
    from telecom_agent import scheduler
    context = service_context(monkeypatch, isolated)
    context.args.services = ["telegram-bot"] if relevant else None
    monkeypatch.setattr(scheduler, "available_service_names", lambda: ("telegram-bot",))
    ok, output = configure(context, [] if relevant else [""])
    assert ok and not context.calls
    assert ("Telegram" in output) is relevant
    assert "telegram-bot" not in output


def test_unknown_pending_state_retains_warning_and_never_prompts(isolated, monkeypatch):
    context = service_context(monkeypatch, isolated, pending=True)
    monkeypatch.setattr(context.features, "_status", lambda **kw: {"complete": False, "services": []})
    ok, output = configure(context, [])
    assert ok and not context.calls
    assert "Keep the old installation" in output
    assert "Cannot safely verify" in output
    assert "remind-check" not in output


@pytest.mark.parametrize("first", [True, False])
def test_default_checks_execute_without_catalog_dump(isolated, monkeypatch, first):
    from telecom_agent import capabilities, setup_features
    checked, output = [], []
    monkeypatch.setattr(capabilities, "capability_status", lambda: checked.append(True) or {})
    item = {"name": "Preview", "data_dir": "PRIVATE-DATA", "web_port": 7862,
            "first_install": first, "setup_completed": not first}
    setup_features.show_feature_checks(item, say=output.append)
    assert checked == [True]
    assert output == []


def conversation_context(monkeypatch, root, *, pending=False, fresh=False):
    from telecom_agent import capabilities, instances, setup_wizard as wizard
    from telecom_agent.campus import accounts, setup_flow
    context = service_context(monkeypatch, root, pending=pending)
    parser = argparse.ArgumentParser()
    wizard.register_setup_parser(parser.add_subparsers(), lambda value: (22, 0))
    context.args = parser.parse_args(["setup"])
    context.item.update(first_install=fresh, setup_completed=not fresh)
    status = {"config_file_exists": True, "agent": {
        "configured": not fresh, "model": "test-model" if not fresh else None,
        "base_url": "https://example.invalid"}}
    context.status = status
    context.checked = []
    monkeypatch.setattr(instances, "runtime_instance", lambda *a: context.item)
    monkeypatch.setattr(instances, "update_instance", lambda row, **kw: row.update(kw) or row)
    monkeypatch.setattr(wizard, "_maybe_create_skeleton_config", lambda: None)
    monkeypatch.setattr(wizard, "_doctor_status", lambda: status)
    monkeypatch.setattr(wizard, "_agent_config_status", lambda: status["agent"])
    monkeypatch.setattr(wizard, "_apply_agent_config_updates", lambda updates: None)
    monkeypatch.setattr(wizard, "_apply_credential_updates", lambda updates: None)
    monkeypatch.setattr(wizard.SetupConversation, "_telecom_creds_complete", lambda self: not fresh)
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: ([{
        "name": "HEALTHY-DEPENDENCY", "ok": True, "detail": "PRIVATE-DEPENDENCY-PATH"}], []))
    monkeypatch.setattr(wizard, "_check_playwright_chromium", lambda: {
        "ok": True, "detail": "PRIVATE-CHROMIUM-PATH", "path": "PRIVATE-CHROMIUM-PATH"})
    monkeypatch.setattr(wizard, "describe_runtime_paths", lambda: {
        "data_dir": "PRIVATE-DATA", "agent_config_path": "PRIVATE-AGENT",
        "config_path": "PRIVATE-CONFIG", "env_path": "PRIVATE-ENV"})
    monkeypatch.setattr(capabilities, "capability_status", lambda: context.checked.append(True) or {})
    monkeypatch.setattr(accounts, "campus_readiness", lambda: {"schools": [{
        "id": "telecom-paris", "supported": True, "services_configured": True,
        "credentials_configured": not fresh}]})
    monkeypatch.setattr(accounts, "school_choices", lambda: [{"id": "telecom-paris",
        "name": "Telecom Paris", "supported": True, "enabled": True, "account_configured": not fresh,
        "email_configured": not fresh}])
    monkeypatch.setattr(setup_flow, "school_choices", accounts.school_choices)

    def forbidden(*a, **kw):
        pytest.fail("Unexpected live operation")

    monkeypatch.setattr(wizard, "_install_playwright_chromium", forbidden)
    monkeypatch.setattr(wizard, "_install_background_services", forbidden)
    monkeypatch.setattr(wizard, "_test_llm_connection", forbidden)
    monkeypatch.setattr(wizard.SetupConversation, "_test_email_login", forbidden)
    monkeypatch.setattr(wizard.SetupConversation, "launch_main_agent", forbidden)
    context.conversation = wizard.SetupConversation(context.args)
    return context


def scripted_conversation(context, monkeypatch, *, fresh=False):
    from telecom_agent import i18n
    skip, no, yes = {"en": ("skip", "n", "y"), "fr": ("passer", "non", "oui"),
                     "zh": ("跳过", "否", "是")}[i18n.get_language()]
    replies = iter([skip, skip, no, "", yes] if fresh else [no, "", yes, skip])

    def read(prompt=""):
        answer = next(replies)
        print(prompt + (answer or "<Enter>"))
        return answer

    monkeypatch.setattr("builtins.input", read)
    return context.conversation.run()


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize("fresh", [True, False])
def test_scripted_compact_transcript(isolated, monkeypatch, capsys, lang, fresh):
    from telecom_agent import i18n
    context = conversation_context(monkeypatch, isolated, pending=not fresh, fresh=fresh)
    with i18n.language_context(lang):
        assert scripted_conversation(context, monkeypatch, fresh=fresh) == 0
        output = capsys.readouterr().out
        assert context.checked
        assert "PRIVATE-" not in output and "HEALTHY-DEPENDENCY" not in output
        assert "None" not in output
        assert output.count("telecom-agent setup --school") == 1
        assert output.count("telecom-agent setup --email") == 1
        assert output.count(i18n.t("setup.finish.summary")) == 1
        assert i18n.t("setup.role.assistant") not in output
        assert len([line for line in output.splitlines() if line.strip()]) <= 25
        if not fresh:
            assert i18n.t("instances.pending_tasks") in output
            assert i18n.t("setup.summary.model_saved") in output
        assert [call["service_names"] for call in context.calls] == [("web",)]


def test_requested_status_includes_paths_dependencies_and_catalog(isolated, monkeypatch, capsys):
    from telecom_agent import capabilities
    context = conversation_context(monkeypatch, isolated)
    context.conversation.show_status(context.status)
    output = capsys.readouterr().out
    assert "PRIVATE-DATA" in output
    assert "HEALTHY-DEPENDENCY" in output and "PRIVATE-CHROMIUM-PATH" in output
    assert context.checked
    for fact in capabilities.capability_catalog().values():
        assert fact["description"] in output


def test_automatic_default_is_compact_and_never_prompts(isolated, monkeypatch, capsys):
    from telecom_agent import setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated)
    context.args.assume_yes = True
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("automatic input"))
    assert wizard._run_automatic_setup(context.args) == 0
    output = capsys.readouterr().out
    assert "PRIVATE-" not in output and "HEALTHY-DEPENDENCY" not in output
    assert context.checked and not context.calls
    assert output.count("telecom-agent setup --school") == 1
    assert output.count("telecom-agent setup --email") == 1


@pytest.mark.parametrize("automatic", [False, True])
def test_compact_output_keeps_dependency_and_browser_failures(isolated, monkeypatch, capsys, automatic):
    from telecom_agent import setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated)
    context.args.assume_yes = automatic
    monkeypatch.setattr(wizard, "_dependency_checks", lambda: ([{
        "name": "broken-dependency", "ok": False, "detail": "import diagnostic"}], ["import diagnostic"]))
    code = wizard._run_automatic_setup(context.args) if automatic else context.conversation.run()
    assert code == 1
    assert "import diagnostic" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["quit", EOFError(), KeyboardInterrupt()])
def test_cancel_keeps_pending_warning_even_with_summary_collector(isolated, monkeypatch, answer):
    from telecom_agent import i18n
    context = service_context(monkeypatch, isolated, pending=True)
    context.args.services = ["web"]
    outcomes = {}
    output = []

    def read(prompt):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    if isinstance(answer, BaseException):
        with pytest.raises(type(answer)):
            context.features.configure_services(context.item, context.args, read=read, say=output.append, outcomes=outcomes)
    else:
        assert not context.features.configure_services(context.item, context.args, read=read, say=output.append, outcomes=outcomes)
    assert not context.calls
    assert outcomes["pending"] is True
    assert i18n.t("instances.pending_tasks") in output


@pytest.mark.parametrize("mode", ["skip", "automatic", "unknown", "prerequisites", "disabled_skip", "mismatch_skip", "write_only"])
def test_outcome_collector_never_invents_enabled_state(isolated, monkeypatch, capsys, mode):
    from telecom_agent import setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated, pending=True)
    context.args.services = ["web"]
    answers = []
    if mode == "skip":
        context.args.skip_launchd = True
    elif mode == "automatic":
        context.args.assume_yes = True
    elif mode == "unknown":
        monkeypatch.setattr(context.features, "_status", lambda **kw: {"complete": False, "services": []})
    elif mode == "prerequisites":
        monkeypatch.setattr(context.features, "_prerequisites", lambda name: False)
    elif mode in {"disabled_skip", "mismatch_skip"}:
        monkeypatch.setattr(context.features, "_status", lambda **kw: {"complete": True, "services": [{
            "name": "web", "installed": True, "enabled": mode == "mismatch_skip",
            "path_matches": mode == "disabled_skip", "error_code": "path_mismatch" if mode == "mismatch_skip" else None}]})
        answers = [""]
    else:
        context.args.write_daemons_only = True
        answers = ["y"]
    outcomes = {}
    assert configure(context, answers, outcomes=outcomes)[0]
    wizard._print_outcome_summary(context.status, {"ok": True}, outcomes=outcomes, instance=context.item)
    output = capsys.readouterr().out
    assert "Keep the old installation" in output
    assert "enabled" not in output.lower() and "disabled" not in output.lower()
    assert "definitions saved only" in output if mode == "write_only" else not context.calls


def test_known_enabled_service_remains_honest_and_is_not_reinstalled(isolated, monkeypatch):
    context = service_context(monkeypatch, isolated)
    context.args.services = ["web"]
    monkeypatch.setattr(context.features, "_status", lambda **kw: {"complete": True, "services": [{
        "name": "web", "installed": True, "enabled": True, "path_matches": True}]})
    ok, output = configure(context, [])
    assert ok and not context.calls
    assert "enabled, executable and data path match" in output


def test_install_exception_leaves_old_task_pending(isolated, monkeypatch):
    context = service_context(monkeypatch, isolated, pending=True)
    context.args.services = ["remind-check"]

    def fail(**kwargs):
        raise RuntimeError("PRIVATE-INSTALL-ERROR")

    monkeypatch.setattr(context.features, "_install", fail)
    outcomes = {}
    ok, output = configure(context, ["y"], outcomes=outcomes)
    assert ok and outcomes["pending"] is True
    assert "PRIVATE-INSTALL-ERROR" not in output
    assert "may have changed" in output
    assert "It was not changed" not in output


def test_saved_campus_summary_has_login_next_step(isolated, monkeypatch, capsys):
    from telecom_agent import setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated)
    wizard._print_outcome_summary(context.status, {"ok": True})
    output = capsys.readouterr().out
    assert output.count("telecom-agent login") == 1


def test_legacy_automatic_summary_does_not_claim_services_unchanged(isolated, monkeypatch, capsys):
    from telecom_agent import instances, setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated)
    context.args.assume_yes = True
    monkeypatch.setattr(instances, "runtime_instance", lambda *a: None)
    monkeypatch.setattr(wizard, "_maybe_install_background_services", lambda args, status: True)
    assert wizard._run_automatic_setup(context.args) == 0
    output = capsys.readouterr().out
    assert "Background services unchanged" not in output
    assert "activation not checked" in output


@pytest.mark.parametrize("answer", ["quit", EOFError()])
def test_cancel_before_service_checks_keeps_known_takeover_warning(isolated, monkeypatch, capsys, answer):
    from telecom_agent import i18n
    context = conversation_context(monkeypatch, isolated, pending=True)

    def read(prompt=""):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", read)
    if isinstance(answer, BaseException):
        with pytest.raises(SystemExit) as exit_info:
            context.conversation.run()
        assert exit_info.value.code == 0
    else:
        assert context.conversation.run() == 0
    output = capsys.readouterr().out
    assert i18n.t("instances.pending_tasks") in output
    assert not context.calls
    assert i18n.t("setup.finish.summary") not in output


def test_quit_after_final_summary_does_not_repeat_takeover_warning(isolated, monkeypatch, capsys):
    from telecom_agent import i18n
    context = conversation_context(monkeypatch, isolated, pending=True)
    responses = iter(["n", "", "y", "quit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(responses))
    assert context.conversation.run() == 0
    assert capsys.readouterr().out.count(i18n.t("instances.pending_tasks")) == 1


@pytest.mark.parametrize("pending", [True, False])
@pytest.mark.parametrize("lang,label", [("en", "Desktop reminders"), ("fr", "Rappels sur ordinateur"), ("zh", "电脑定时提醒")])
def test_reminder_consent_distinguishes_preserved_and_new_schedule(isolated, monkeypatch, lang, label, pending):
    from telecom_agent import i18n
    context = service_context(monkeypatch, isolated, pending=pending)
    context.args.services = ["remind-check"]
    context.args.remind_interval = 137
    with i18n.language_context(lang):
        ok, output = configure(context, ["y"])
    assert ok and label in output
    assert ("137" in output) is (not pending)
    assert context.calls[0]["preserve_schedule"] is pending
    assert context.calls[0]["remind_interval"] == 137
    assert bool(context.calls[0]["replace_existing"]) is pending


@pytest.mark.parametrize("lang,skip", [("en", "skip"), ("fr", "passer"), ("zh", "跳过")])
def test_welcome_omits_library_name_and_finish_uses_local_control(isolated, monkeypatch, capsys, lang, skip):
    from telecom_agent import i18n
    context = conversation_context(monkeypatch, isolated, pending=True)
    with i18n.language_context(lang):
        assert scripted_conversation(context, monkeypatch) == 0
        output = capsys.readouterr().out
        assert "Playwright" not in output
        assert skip in i18n.t("setup.finish.offer")


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize("collect", [True, False])
def test_metadata_save_failure_does_not_claim_task_was_unchanged(isolated, monkeypatch, capsys, lang, collect):
    from telecom_agent import i18n, setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated, pending=True)
    context.args.services = ["remind-check"]
    context.item["pending_services"] = context.item["pending_services"][:1]
    old = context.item["pending_services"][0]
    saved = []

    def fail_save(row, **changes):
        saved.append(changes)
        raise OSError("PRIVATE-METADATA-ERROR")

    monkeypatch.setattr(context.features, "_save_instance", fail_save)
    outcomes = {} if collect else None
    with i18n.language_context(lang):
        ok, output = configure(context, ["y"], outcomes=outcomes)
        assert ok and len(context.calls) == 1
        assert context.calls[0]["replace_existing"] == {"remind-check": old}
        assert saved == [{"pending_services": [], "takeover_pending": False}]
        assert i18n.t("instances.service_unknown", name=context.features.service_name("remind-check")) not in output
        assert i18n.t("instances.service_record_failed") in output
        if collect:
            assert outcomes["pending"] is True
            assert outcomes["services"]["remind-check"] == "instances.service_record_failed"
            wizard._print_outcome_summary(context.status, {"ok": True}, outcomes=outcomes, instance=context.item)
            output += capsys.readouterr().out
        assert i18n.t("instances.pending_tasks") in output
        assert "PRIVATE-METADATA-ERROR" not in output


@pytest.mark.parametrize("result", ["raised", "empty", "missing_success"])
def test_post_install_unknown_result_never_claims_no_changes(isolated, monkeypatch, result):
    from telecom_agent import i18n
    context = service_context(monkeypatch, isolated, pending=True)
    context.args.services = ["remind-check"]

    def install(**kwargs):
        context.calls.append(kwargs)
        if result == "raised":
            raise RuntimeError("PRIVATE-INSTALL-ERROR")
        return {"services": [] if result == "empty" else [{"name": "remind-check"}]}

    monkeypatch.setattr(context.features, "_install", install)
    monkeypatch.setattr(context.features, "_save_instance", lambda *a, **kw: pytest.fail("unconfirmed result cleared pending task"))
    outcomes = {}
    ok, output = configure(context, ["y"], outcomes=outcomes)
    assert ok and len(context.calls) == 1
    assert outcomes["pending"] is True
    assert "It was not changed" not in output and "unchanged" not in outcomes["services"]["remind-check"]
    assert i18n.t("instances.service_change_unknown") in output
    assert outcomes["services"]["remind-check"] == "instances.service_change_unknown"
    assert "PRIVATE-INSTALL-ERROR" not in output


@pytest.mark.parametrize("answer", ["quit", EOFError(), KeyboardInterrupt()])
@pytest.mark.parametrize("relevance", ["existing", "selected", "pending"])
def test_cancel_flushes_relevant_prerequisite_warnings(isolated, monkeypatch, answer, relevance):
    from telecom_agent import i18n, scheduler
    context = service_context(monkeypatch, isolated)
    context.args.services = ["daily-report", "web"] if relevance == "selected" else None
    monkeypatch.setattr(scheduler, "available_service_names", lambda: ("daily-report",))
    if relevance == "pending":
        context.item["pending_services"] = [{"name": "daily-report", "task_name": "PRIVATE-OLD-TASK"}]
    monkeypatch.setattr(context.features, "_status", lambda **kw: {"complete": True, "services": [
        {"name": "daily-report", "installed": relevance == "existing", "enabled": False, "path_matches": True},
        {"name": "web", "installed": False}]})
    output, outcomes = [], {}

    def read(prompt):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    if isinstance(answer, BaseException):
        with pytest.raises(type(answer)):
            context.features.configure_services(context.item, context.args, read=read, say=output.append, outcomes=outcomes)
    else:
        assert not context.features.configure_services(context.item, context.args, read=read, say=output.append, outcomes=outcomes)
    warning = i18n.t("instances.service_done", name=context.features.service_name("daily-report"),
                     state=i18n.t("instances.status_incomplete"))
    assert output.count(warning) == 1
    assert not context.calls
    if relevance == "pending":
        assert i18n.t("instances.pending_tasks") in output


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize("configured", [True, False, None, "absent", "no_agent"])
def test_model_summary_preserves_tristate(isolated, monkeypatch, capsys, lang, configured):
    from telecom_agent import i18n, setup_wizard as wizard
    context = conversation_context(monkeypatch, isolated)
    status = dict(context.status)
    if configured == "no_agent":
        status.pop("agent")
    else:
        status["agent"] = {} if configured == "absent" else {"configured": configured}
    suffix = "saved" if configured is True else "missing" if configured is False else "unknown"
    with i18n.language_context(lang):
        wizard._print_outcome_summary(status, {"ok": True})
        output = capsys.readouterr().out
        assert i18n.t("setup.summary.model_" + suffix) in output
        if suffix == "unknown":
            assert i18n.t("setup.summary.model_missing") not in output
            assert i18n.t("setup.summary.model_saved") not in output
            assert "telecom-agent setup" not in output
