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


def show_feature_checks(instance: dict, *, say=print, detailed: bool = False) -> None:
    from telecom_agent.capabilities import capability_catalog, capability_status
    snapshot = capability_status()
    if not detailed:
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


def service_name(name: str) -> str:
    return t(f"instances.service.{name}")


def configure_services(instance: dict, args, *, read=input, say=print, outcomes: dict | None = None) -> bool:
    """Return False on cancellation. No implicit all-service installation."""
    pending = list(instance.get("pending_services", []))
    if outcomes is not None:
        outcomes.update(services={}, pending=bool(pending))

    def record(name, key):
        if outcomes is not None:
            outcomes["services"][name] = key

    def warn_pending(*, force=False):
        if pending and (outcomes is None or force):
            say(t("instances.pending_tasks"))
            if outcomes is not None:
                outcomes["pending_warned"] = True

    if getattr(args, "skip_launchd", False):
        warn_pending()
        return True
    if getattr(args, "assume_yes", False):
        say(t("instances.services_interactive"))
        warn_pending()
        return True
    from telecom_agent.scheduler import available_service_names
    names = tuple(getattr(args, "services", None) or (*available_service_names(), "web"))
    snapshot = _status(service_names=names, instance=instance)
    if snapshot.get("complete") is not True:
        say(t("instances.service_unknown", name=", ".join(map(service_name, names))))
        if not snapshot.get("services"):
            for name in names:
                record(name, "instances.status_unknown")
            warn_pending()
            return True
    states = {row["name"]: row for row in snapshot.get("services", [])}
    incomplete = []

    def warn_incomplete():
        if incomplete:
            say(t("instances.service_done", name=", ".join(incomplete), state=t("instances.status_incomplete")))
            incomplete.clear()

    for name in names:
        label = service_name(name)
        state = states.get(name)
        if (not state or type(state.get("installed")) is not bool
                or state.get("error_code") not in (None, "path_mismatch")):
            say(t("instances.service_unknown", name=label))
            record(name, "instances.status_unknown")
            continue
        sources = [row for row in pending if row.get("name") == name]
        if len(sources) > 1:
            say(t("instances.service_unknown", name=label))
            record(name, "instances.status_unknown")
            continue
        source = sources[0] if sources else None
        needs_windowless = state.get("installed") and state.get("windowless") is False
        if (state.get("installed") and state.get("enabled") and state.get("path_matches")
                and not source and not needs_windowless):
            say(t("instances.service_done", name=label, state=t("instances.status_ready")))
            record(name, "instances.status_ready")
            continue
        if not _prerequisites(name):
            if source or state.get("installed") or getattr(args, "services", None):
                incomplete.append(label)
                record(name, "instances.status_incomplete")
            continue
        if source:
            say(t("instances.service_takeover"))
        elif state.get("installed"):
            ownership = ("instances.path_matches" if state.get("path_matches") is True else
                         "instances.path_mismatch" if state.get("path_matches") is False else "instances.status_unknown")
            say(t("instances.service_existing", name=label, state=t(ownership)))
        if needs_windowless:
            say(t("instances.service_windowless_repair"))
        if name == "remind-check":
            if source:
                say(t("instances.service_reminders_existing"))
            else:
                say(t("instances.service_reminders", seconds=getattr(args, "remind_interval", 60)))
        elif name == "web":
            say(t("instances.service_web"))
        if getattr(args, "write_daemons_only", False):
            say(t("instances.service_write_only"))
        try:
            answer = read(t("instances.service_prompt", name=label)).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            warn_incomplete()
            warn_pending(force=True)
            raise
        if answer in {"quit", "exit", "退出", "quitter", "annuler"}:
            warn_incomplete()
            warn_pending(force=True)
            return False
        if answer not in {"y", "yes", "是", "确认", "o", "oui", "继续"}:
            say(t("instances.service_skip", name=label))
            record(name, "instances.status_skipped")
            continue
        try:
            payload = _install(service_names=(name,), instance=instance,
                python_executable=Path(instance["python_executable"]),
                remind_interval=getattr(args, "remind_interval", 60),
                daily_report_time=getattr(args, "daily_report_time", (22, 0)),
                load=not getattr(args, "write_daemons_only", False),
                preserve_schedule=bool(source or state.get("installed")),
                replace_existing={name: source} if source else {})
            changed = next((row for row in payload.get("services", []) if row.get("name") == name), {})
            success = changed.get("success") is True
        except (OSError, RuntimeError, ValueError):
            say(t("instances.service_done", name=label, state=t("instances.service_change_unknown")))
            record(name, "instances.service_change_unknown")
            continue
        result_key = ("instances.service_definitions" if getattr(args, "write_daemons_only", False)
                      else "instances.service_saved") if success else "instances.service_change_unknown"
        say(t("instances.service_done", name=label, state=t(result_key)))
        record(name, result_key)
        if success and source:
            remaining = [row for row in pending if row != source]
            try:
                instance = _save_instance(instance, pending_services=remaining, takeover_pending=bool(remaining))
            except (OSError, RuntimeError, ValueError):
                say(t("instances.service_done", name=label, state=t("instances.service_record_failed")))
                record(name, "instances.service_record_failed")
            else:
                pending = remaining
                if outcomes is not None:
                    outcomes["pending"] = bool(pending)
    warn_incomplete()
    warn_pending()
    return True
