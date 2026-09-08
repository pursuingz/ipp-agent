"""Passive feature inventory and explicitly selected background setup."""
from __future__ import annotations

import os
from pathlib import Path

from telecom_agent.i18n import t


def _status(**kwargs):
    from telecom_agent.scheduler import daemon_status
    return daemon_status(**kwargs)


def _install(**kwargs):
    from telecom_agent.scheduler import install_daemons
    return install_daemons(**kwargs)


def _save_instance(row, **changes):
    from telecom_agent.instances import update_instance
    return update_instance(row, **changes)


def _prerequisites(name: str) -> bool:
    from telecom_agent.config import cfg
    cfg.reload_if_changed()
    telegram = bool(cfg.get("telegram_token") and cfg.get("telegram_allowed_ids") and cfg.get("telegram_enabled", True))
    if name in {"daily-report", "morning-report", "noon-report", "care-morning", "care-evening", "telegram-bot"}:
        return telegram
    if name == "email-watcher":
        return bool(telegram and os.environ.get("EMAIL_USERNAME") and os.environ.get("EMAIL_PASSWORD"))
    if name == "wechat-bot":
        return bool(cfg.get("wechat_bot_token") and cfg.get("wechat_enabled", True))
    return True


def show_feature_checks(instance: dict, *, say=print) -> None:
    from telecom_agent.capabilities import capability_catalog, capability_status
    snapshot = capability_status()
    if instance.get("first_install") and not instance.get("setup_completed"):
        return
    catalog = capability_catalog()
    say(t("instances.current", name=instance["name"], data=instance["data_dir"], port=instance["web_port"]))
    say(t("instances.feature_title"))
    for name, fact in catalog.items():
        state = snapshot.get("capabilities", {}).get(name, {})
        if fact["support"] in {"unsupported", "deferred", "disconnected"}:
            detail = fact["limitations"]
        elif state.get("background_ready") is True:
            detail = t("instances.status_ready")
        elif state.get("configured") is True:
            detail = t("instances.status_saved")
        elif state.get("state") == "available_with_prerequisites":
            detail = fact["prerequisites"]
        else:
            detail = t("instances.status_incomplete") + "; " + fact["prerequisites"]
        say(t("instances.feature_row", name=fact["description"], state=detail))


def configure_services(instance: dict, args, *, read=input, say=print) -> bool:
    """Return False on cancellation. No implicit all-service installation."""
    if getattr(args, "skip_launchd", False):
        return True
    if getattr(args, "assume_yes", False):
        say(t("instances.services_interactive"))
        return True
    from telecom_agent.scheduler import available_service_names
    names = tuple(getattr(args, "services", None) or (*available_service_names(), "web"))
    snapshot = _status(service_names=names, instance=instance)
    if snapshot.get("complete") is not True:
        say(t("instances.service_unknown", name=", ".join(names)))
        if not snapshot.get("services"):
            return True
    states = {row["name"]: row for row in snapshot.get("services", [])}
    pending = list(instance.get("pending_services", []))
    for name in names:
        state = states.get(name)
        if (not state or type(state.get("installed")) is not bool
                or state.get("error_code") not in (None, "path_mismatch")):
            say(t("instances.service_unknown", name=name))
            continue
        sources = [row for row in pending if row.get("name") == name]
        if len(sources) > 1:
            say(t("instances.service_unknown", name=name))
            continue
        source = sources[0] if sources else None
        if state.get("installed") or source:
            say(t("instances.service_existing", name=name, task=(source or state).get("task_name", name),
                  matches=state.get("path_matches")))
        if state.get("installed") and state.get("enabled") and state.get("path_matches") and not source:
            say(t("instances.service_done", name=name, state=t("instances.status_ready")))
            continue
        if not _prerequisites(name):
            say(t("instances.service_done", name=name, state=t("instances.status_incomplete")))
            continue
        answer = read(t("instances.service_prompt", name=name)).strip().casefold()
        if answer in {"quit", "exit", "退出", "quitter", "annuler"}:
            return False
        if answer not in {"y", "yes", "是", "确认", "o", "oui", "继续"}:
            say(t("instances.service_skip", name=name))
            continue
        try:
            payload = _install(service_names=(name,), instance=instance,
                python_executable=Path(instance["python_executable"]),
                remind_interval=getattr(args, "remind_interval", 60),
                daily_report_time=getattr(args, "daily_report_time", (22, 0)),
                load=not getattr(args, "write_daemons_only", False),
                preserve_schedule=bool(source),
                replace_existing={name: source} if source else {})
            changed = next((row for row in payload.get("services", []) if row.get("name") == name), {})
            success = changed.get("success") is True
            say(t("instances.service_done", name=name,
                  state=t("instances.service_saved") if success else t("instances.status_incomplete")))
            if success and source:
                pending = [row for row in pending if row != source]
                instance = _save_instance(instance, pending_services=pending, takeover_pending=bool(pending))
        except (OSError, RuntimeError, ValueError):
            say(t("instances.service_unknown", name=name))
    if pending:
        say(t("instances.pending_tasks"))
    return True
