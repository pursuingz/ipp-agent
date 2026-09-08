"""Packaged capability facts and passive, credential-free runtime evidence.

The catalog has no runtime imports. Status only inspects an already selected
runtime; it never bootstraps paths, migrates files, probes a provider or delivers
a notification. None means unknown, not absent, disabled or unsupported.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

from telecom_agent.i18n import get_language, t


_CLIENTS = ("cli", "web", "telegram", "wechat")
_PLATFORMS = ("win32", "darwin", "linux")


def _fact(commands=(), tools=(), *, support="supported", clients=_CLIENTS,
          prerequisites="local", limitations="passive", **extra):
    return dict(commands=commands, tools=tools, support=support, clients=clients,
                platforms=_PLATFORMS, prerequisites=prerequisites,
                limitations=limitations, **extra)


# Exact command/tool membership is deliberate: regression tests compare it
# against the public CLI and tool registry without importing them here.
_FACTS = {
    "llm": _fact(("chat",), prerequisites="llm", limitations="validation"),
    "campus_login": _fact(("login",), prerequisites="campus", limitations="sessions"),
    "ddls": _fact(("ddl",), ("get_ddls",), prerequisites="campus", limitations="moodle"),
    "schedule": _fact(("schedule",), ("get_schedule",), prerequisites="campus", limitations="synapses"),
    "grades": _fact(("grades",), ("get_grades",), prerequisites="campus", limitations="synapses"),
    "email": _fact(tools=("read_emails", "search_emails", "send_email"), prerequisites="email", limitations="email"),
    "files": _fact(tools=("list_assignment_files", "read_assignment_file"), prerequisites="files", limitations="files"),
    "parsing": _fact(tools=("parse_local_file", "parse_local_files"), prerequisites="files", limitations="parsing"),
    "ocr": _fact(("install-parse-backends",), ("install_parse_backend",), prerequisites="ocr", limitations="optional"),
    "asr": _fact(("install-parse-backends",), prerequisites="asr", limitations="optional"),
    "python": _fact(tools=("execute_python",), clients=("cli",), prerequisites="terminal", limitations="python"),
    "web_fetch": _fact(tools=("fetch_url",), prerequisites="network", limitations="web_fetch"),
    "reminders": _fact(("remind-check",), ("add_reminder", "list_reminders", "remove_reminder"),
                       prerequisites="notifications", limitations="delivery", channels=("desktop", "telegram")),
    "daily_report": _fact(("daily-report",), prerequisites="telegram", limitations="delivery", channels=("telegram",)),
    "care": _fact(("care-check",), prerequisites="telegram", limitations="delivery", channels=("telegram",)),
    "email_watcher": _fact(("email-watcher",), prerequisites="email_telegram", limitations="delivery", channels=("telegram",)),
    "telegram": _fact(("telegram-bot",), ("setup_telegram",), prerequisites="telegram", limitations="bot"),
    "wechat": _fact(("wechat-bot",), ("setup_wechat",), prerequisites="wechat", limitations="wechat"),
    "web": _fact(("web",), prerequisites="web", limitations="python"),
    "skills": _fact(("add-skill", "list-skills", "manage-skill"), ("add_skill", "create_skill", "list_skills", "manage_skill"), limitations="skills"),
    "mcp_client": _fact(("add-mcp-server",), ("add_mcp_server",), prerequisites="mcp", limitations="mcp"),
    "mcp_server": _fact(("mcp",), clients=("mcp",), limitations="mcp_server", exposed_tools=("get_ddls", "get_schedule")),
    "profile": _fact(tools=("get_user_profile", "update_user_profile"), limitations="profile"),
    "maintenance": _fact(("setup", "doctor", "install-daemons", "update"), clients=("cli",), limitations="maintenance"),
    "capability_facts": _fact(tools=("check_setup", "get_capability_details")),
    "wechat_reminders": _fact(support="unsupported", clients=("wechat",), limitations="not_wired"),
    "additional_school_mailboxes": _fact(support="configuration_only", limitations="not_wired"),
    "canvas_homework": _fact(support="deferred", clients=(), limitations="not_wired"),
    "overleaf": _fact(support="disconnected", clients=(), limitations="not_wired"),
    "legacy_sjtu": _fact(support="disconnected", clients=(), limitations="not_wired"),
}
_SERVICES = {
    "reminders": ("remind-check",), "daily_report": ("daily-report", "morning-report", "noon-report"),
    "care": ("care-morning", "care-evening"), "email_watcher": ("email-watcher",),
    "telegram": ("telegram-bot",), "wechat": ("wechat-bot",), "web": ("web",),
}
_ERROR_CODES = {"permission_denied", "invalid_data", "check_failed", "check_unavailable",
                "incomplete_check", "runtime_not_initialized", "path_mismatch", "unknown_capability"}


def _language(lang=None):
    if lang in ("en", "fr", "zh"):
        return lang
    # get_language may import ConfigStore/paths in a cold process.
    if "telecom_agent.paths" in sys.modules:
        try:
            return get_language()
        except Exception:
            pass
    return "en"


def capability_catalog(*, lang=None) -> dict:
    """Return independent, localized facts keyed by stable capability ID."""
    language = _language(lang)
    result = {}
    for name, fact in _FACTS.items():
        item = {key: list(value) if isinstance(value, tuple) else value for key, value in fact.items()}
        item.update(id=name, label=t(f"capabilities.label.{name}", lang=language),
                    description=t(f"capabilities.description.{name}", lang=language),
                    prerequisites=t(f"capabilities.requires.{fact['prerequisites']}", lang=language),
                    limitations=t(f"capabilities.limits.{fact['limitations']}", lang=language))
        result[name] = item
    return result


def capability_summary(*, lang=None) -> str:
    """Compact shared prompt section, without runtime status or long manuals."""
    language = _language(lang)
    groups = {}
    for name, fact in _FACTS.items():
        groups.setdefault(fact["support"], []).append(name)
    lines = [t("capabilities.summary.title", lang=language)]
    lines.extend(f"{support}: {', '.join(names)}." for support, names in groups.items())
    lines.append(t("capabilities.summary.rules", lang=language))
    return "\n\n## " + "\n".join(lines)


class _CheckError(Exception):
    def __init__(self, code):
        self.code = code


def _error_code(exc):
    if isinstance(exc, _CheckError):
        return exc.code
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return "invalid_data"
    if isinstance(exc, (ImportError, AttributeError)):
        return "check_unavailable"
    return "check_failed"


def _safe_url(value):
    """Origins only: even path segments can contain provider credentials."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            return None
        host = parsed.hostname
        if ":" in host:
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port is not None else ""
        return f"{parsed.scheme}://{host}{port}"
    except ValueError:
        return None


def _safe_text(value):
    if not isinstance(value, str):
        return value
    value = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", value)
    return re.sub(r"https?://[^\s<>\"']+", lambda match: _safe_url(match.group()) or "[redacted]", value, flags=re.IGNORECASE)


def _json_object(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, False
    if not isinstance(data, dict):
        raise _CheckError("invalid_data")
    return data, True


def _configured(value, checked_at):
    return dict(configured=value, verified=None, verified_at=None, checked_at=checked_at,
                state="unknown" if value is None else "configured_unverified" if value else "not_configured",
                error_code=None)


def _all_known(*values):
    if any(value is False for value in values):
        return False
    return True if all(value is True for value in values) else None


def _agent_status(paths, checked_at):
    data, _ = _json_object(paths.AGENT_CONFIG_PATH)
    if any(value is not None and not isinstance(value, str)
           for value in (data.get(key) for key in ("api_key", "model", "base_url", "provider"))):
        raise _CheckError("invalid_data")
    # Same precedence as load_agent_config, without importing chat_loop (which
    # loads dotenv and the agent engine). Damaged files do not become fallback.
    if not (data.get("api_key") and data.get("model")) and str(data.get("provider", "")).lower() != "custom":
        if os.environ.get("OPENAI_API_KEY", "").strip():
            data = dict(api_key=os.environ["OPENAI_API_KEY"], model=os.environ.get("OPENAI_MODEL", "gpt-4o").strip(),
                        base_url=os.environ.get("OPENAI_BASE_URL", ""))
        elif os.environ.get("DEEPSEEK_API_KEY", "").strip():
            data = dict(api_key=os.environ["DEEPSEEK_API_KEY"], model=os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-v4-flash",
                        base_url=os.environ.get("DEEPSEEK_BASE_URL", "") or "https://api.deepseek.com")
    model = data.get("model")
    if not isinstance(model, str) or model == data.get("api_key"):
        model = None
    return dict(_configured(bool(data.get("api_key") and data.get("model")), checked_at),
                base_url=_safe_url(data.get("base_url")), model=_safe_text(model) or None)


def _school_status(paths, sid, raw, checked_at):
    from telecom_agent.campus.schools import parse_school
    from telecom_agent.campus.status import session_status

    if not isinstance(raw, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
        raise _CheckError("invalid_data")
    school = parse_school(sid, raw)
    # The existing passive loader intentionally swallows corruption. Validate
    # before using it so that missing evidence is never reported as absence.
    session, _ = _json_object(paths.DATA_DIR / "sessions" / f"{sid}.json")
    cookies = session.get("cookies", {})
    if (not isinstance(session.get("ws_token", ""), str) or not isinstance(cookies, dict)
            or any(not isinstance(domain, str) or not isinstance(values, dict)
                   or any(not isinstance(key, str) or not isinstance(value, str) for key, value in values.items())
                   for domain, values in cookies.items())):
        raise _CheckError("invalid_data")
    passive = session_status(school)
    saved_at = passive.get("saved_at")
    if saved_at is not None:
        saved_at = datetime.fromisoformat(saved_at).isoformat()
    return dict(saved_at=saved_at, age_seconds=passive["age_seconds"],
                has_moodle_token=passive["has_moodle_token"], has_synapses_cookies=passive["has_synapses_cookies"],
                likely_stale=passive["likely_stale"], enabled=school.enabled,
                configured=bool(school.moodle_base_url or school.synapses_base_url),
                support="configuration_only" if raw.get("configuration_only") else "supported",
                sources=dict(moodle=_safe_url(school.moodle_base_url), synapses=_safe_url(school.synapses_base_url)),
                verified=None, verified_at=None, checked_at=checked_at, error_code=None)


def capability_status(*, lang=None) -> dict:
    """Snapshot passive configuration and task ownership, never live readiness.

    `complete` describes inspection completeness, not whether features work.
    Scheduler command lines and provider errors are intentionally not forwarded.
    """
    language = _language(lang)
    checked_at = datetime.now(timezone.utc).isoformat()
    errors = []

    def error(scope, code):
        code = code if isinstance(code, str) and code in _ERROR_CODES else "check_failed"
        item = dict(scope=scope, error_code=code, message=t(f"capabilities.error.{code}", lang=language), checked_at=checked_at)
        errors.append(item)
        return item

    def check(scope, fn, fallback):
        try:
            return fn()
        except Exception as exc:
            code = error(scope, _error_code(exc))["error_code"]
            return {**fallback, "error_code": code} if isinstance(fallback, dict) else fallback

    paths = sys.modules.get("telecom_agent.paths")
    catalog = capability_catalog(lang=language)
    states = {name: dict(_configured(None, checked_at), support=fact["support"],
                         label=fact["label"], description=fact["description"],
                         next_step=fact["prerequisites"]) for name, fact in catalog.items()}
    result = dict(checked_at=checked_at, check_mode="passive", complete=False, errors=errors,
                  instance=dict(state="unknown"), agent=dict(_configured(None, checked_at), base_url=None, model=None),
                  campus={}, config_file_exists=None, capabilities=states)

    def finish():
        for name, state in states.items():
            if state["support"] != "supported":
                state["state"] = state["support"]
                state["next_step"] = catalog[name]["limitations"]
            state["state_label"] = t(f"capabilities.state.{state['state']}", lang=language)
            state["next_action"] = state["next_step"]
        result["complete"] = not errors
        return result

    if paths is None:
        error("runtime", "runtime_not_initialized")
        return finish()

    def read_config():
        from telecom_agent.config import ConfigStore
        _, exists = _json_object(paths.CONFIG_PATH)
        result["config_file_exists"] = exists
        store = ConfigStore()
        store.reload_if_changed()
        return store.raw()

    config = check("config", read_config, None)
    result["agent"] = check("llm", lambda: _agent_status(paths, checked_at), result["agent"])
    states["llm"].update(result["agent"])

    def read_instance():
        from telecom_agent.instances import runtime_instance
        instance = runtime_instance()
        if instance is not None:
            if not isinstance(instance, dict) or not {"id", "name", "project_root", "python_executable", "data_dir", "web_port"} <= instance.keys():
                raise _CheckError("invalid_data")
            if (any(not isinstance(instance[key], str) for key in ("id", "name", "project_root", "python_executable", "data_dir"))
                    or type(instance["web_port"]) is not int or not 1 <= instance["web_port"] <= 65535):
                raise _CheckError("invalid_data")
            if os.path.normcase(os.path.abspath(instance["data_dir"])) != os.path.normcase(os.path.abspath(paths.DATA_DIR)):
                raise _CheckError("path_mismatch")
            instance = {key: instance[key] for key in ("id", "name", "project_root", "python_executable", "data_dir", "web_port")}
        return instance

    instance = check("instance", read_instance, False)
    if instance is not False:
        result["instance"] = dict(state="managed" if instance else "legacy",
                                  **{key: _safe_text(value) for key, value in (instance or {}).items()})

    def read_services():
        if instance is False:
            raise _CheckError("check_unavailable")
        from telecom_agent.scheduler import daemon_status
        snapshot = daemon_status(service_names=tuple(n for names in _SERVICES.values() for n in names), instance=instance)
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("services"), list):
            raise _CheckError("invalid_data")
        names = set()
        for service in snapshot["services"]:
            if (not isinstance(service, dict) or not isinstance(service.get("name"), str)
                    or service["name"] in names or not isinstance(service.get("error_code", ""), (str, type(None)))):
                raise _CheckError("invalid_data")
            names.add(service["name"])
        if snapshot.get("complete") is not True:
            failures = snapshot.get("errors")
            code = next((e.get("error_code") for e in failures if isinstance(e, dict)), None) if isinstance(failures, list) else None
            error("scheduler", code or "incomplete_check")
        return snapshot

    scheduler = check("scheduler", read_services, {})
    scheduler_error = next((e["error_code"] for e in errors if e["scope"] == "scheduler"), None)
    services = {s.get("name"): s for s in scheduler.get("services", []) if isinstance(s, dict)}
    for name, names in _SERVICES.items():
        items = []
        for service_name in names:
            service = services.get(service_name, {})
            code = service.get("error_code")
            if code:
                code = error(name, code)["error_code"]
            if not service:
                code = scheduler_error or error(name, "incomplete_check")["error_code"]
            item = dict(name=service_name, checked_at=checked_at, error_code=code)
            for key in ("installed", "enabled", "path_matches"):
                value = service.get(key)
                item[key] = value if type(value) is bool else None
            item["ready"] = _all_known(item["installed"], item["enabled"], item["path_matches"])
            if item["ready"] is None and not code:
                code = error(name, "incomplete_check")["error_code"]
                item["error_code"] = code
            if code and code != "path_mismatch":
                for key in ("installed", "enabled", "path_matches"):
                    item[key] = None
                item["ready"] = None
            items.append(item)
        states[name].update(background=items[0] if len(items) == 1 else items,
                            background_ready=_all_known(*(item["ready"] for item in items)))
        if any(item["path_matches"] is False for item in items):
            states[name]["state"] = "path_mismatch"
        elif any(item["installed"] is False for item in items):
            states[name]["state"] = "background_missing"
        elif any(item["enabled"] is False for item in items):
            states[name]["state"] = "background_disabled"
        elif states[name]["background_ready"] is True:
            states[name]["state"] = "background_ready"

    campus = result["campus"]
    if config is not None:
        def read_schools():
            schools = config.get("schools", {})
            if not isinstance(schools, dict):
                raise _CheckError("invalid_data")
            for sid, raw in schools.items():
                if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
                    error("campus", "invalid_data")
                    continue
                fallback = dict(_configured(None, checked_at), has_moodle_token=None, has_synapses_cookies=None, enabled=None)
                campus[sid] = check("campus", lambda: _school_status(paths, sid, raw, checked_at), fallback)
            return schools

        schools = check("campus", read_schools, None)
        active = [school for school in campus.values() if school.get("enabled")]
        for name, field in (("campus_login", "configured"), ("ddls", "has_moodle_token"),
                            ("schedule", "has_synapses_cookies"), ("grades", "has_synapses_cookies")):
            value = any(s.get(field) for s in active) if schools is not None else None
            if any(s.get("enabled") is None or s.get(field) is None for s in campus.values()):
                value = None
            states[name].update(_configured(value, checked_at))

        def configured_clients():
            ids = config.get("telegram_allowed_ids", [])
            if not isinstance(ids, list):
                raise _CheckError("invalid_data")
            if any(type(value) not in (int, str) or not re.fullmatch(r"-?[0-9]+", str(value)) for value in ids):
                raise _CheckError("invalid_data")
            recipients = bool(ids)
            states["telegram"].update(_configured(bool(config.get("telegram_token")) and recipients, checked_at),
                                      enabled=config.get("telegram_enabled", True) is True)
            states["wechat"].update(_configured(bool(config.get("wechat_bot_token")), checked_at),
                                    enabled=config.get("wechat_enabled", True) is True)

        check("channels", configured_clients, None)

        def read_extensions():
            servers = config.get("mcp_servers", {})
            skills = config.get("skills", {})
            if not isinstance(servers, dict) or not all(isinstance(s, dict) for s in servers.values()) or not isinstance(skills, dict):
                raise _CheckError("invalid_data")
            enabled = skills.get("enabled", [])
            if not isinstance(enabled, (list, str)):
                raise _CheckError("invalid_data")
            states["mcp_client"].update(_configured(bool(servers), checked_at), registered_count=len(servers),
                                        enabled_count=sum(s.get("enabled", True) is True for s in servers.values()))
            states["skills"].update(_configured(bool(enabled), checked_at),
                                    enabled_count=1 if isinstance(enabled, str) and enabled else len(enabled))

        check("extensions", read_extensions, None)

    address = os.environ.get("EMAIL_USERNAME") or os.environ.get("SCHOOL_TELECOM_PARIS_USERNAME", "")
    mailbox = bool(re.fullmatch(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+", address)
                   and (os.environ.get("EMAIL_PASSWORD") or os.environ.get("SCHOOL_TELECOM_PARIS_PASSWORD")))
    states["email"].update(_configured(mailbox, checked_at))

    def parsing_backends():
        from telecom_agent.parsing.router import _has_module

        modules = {module: _has_module(module) for module in
                   ("pypdf", "docx", "markitdown", "paddleocr", "pypdfium2", "whisper", "docling", "mineru")}
        routes = {"text": (), "html": (), "zip": (), "pptx": (), "pdf": ("pypdf",), "docx": ("docx",),
                  "markitdown": ("markitdown",), "paddleocr": ("paddleocr",),
                  "pdf_ocr": ("paddleocr", "pypdfium2"), "whisper": ("whisper",),
                  "docling": ("docling",), "mineru": ("mineru",), "video": ()}
        backends = {}
        for backend, required in routes.items():
            support = "disconnected" if backend in ("docling", "mineru") else "metadata_only" if backend == "video" else "supported"
            backends[backend] = dict(_configured(all(modules[m] for m in required), checked_at),
                                     support=support, modules={m: modules[m] for m in required}, model_assets_verified=None)
        states["parsing"]["backends"] = backends
        for name, names in (("ocr", ("paddleocr", "pdf_ocr")), ("asr", ("whisper",))):
            states[name].update(_configured(any(backends[n]["configured"] for n in names), checked_at),
                                backends={n: backends[n] for n in names})

    check("parsing", parsing_backends, None)
    for name in ("files", "parsing", "python", "web_fetch", "mcp_server", "profile", "maintenance", "capability_facts"):
        states[name]["state"] = "available_with_prerequisites"
    desktop = dict(_configured(sys.platform in _PLATFORMS, checked_at), supported=sys.platform in _PLATFORMS,
                   session_available=None, enabled=True)
    telegram = {key: states["telegram"].get(key) for key in ("configured", "enabled", "verified", "verified_at", "checked_at")}
    channels = dict(desktop=desktop, telegram=telegram,
                    wechat=dict(supported=False, configured=None, verified=None, error_code=None))
    for name in ("reminders", "daily_report", "care", "email_watcher"):
        states[name].update(channels={channel: channels[channel] for channel in catalog[name]["channels"]},
                            delivery=dict(accepted=None, accepted_at=None, delivered=None, delivered_at=None),
                            note=t("capabilities.status.delivery", lang=language))
    states["care"]["configured"] = states["telegram"]["configured"]
    states["daily_report"]["configured"] = states["telegram"]["configured"]
    states["email_watcher"]["configured"] = _all_known(mailbox, states["telegram"]["configured"])
    for name, fact in catalog.items():
        if fact["support"] != "supported":
            states[name]["state"] = fact["support"]
    for item in errors:
        if item["scope"] in states:
            states[item["scope"]]["error_code"] = item["error_code"]
    return finish()


def capability_details(name: str, *, lang=None) -> dict:
    """Return one exact fact and its passive evidence, or a safe lookup error."""
    language = _language(lang)
    catalog = capability_catalog(lang=language)
    if not isinstance(name, str) or name not in catalog:
        return dict(error_code="unknown_capability", error=t("capabilities.error.unknown_capability", lang=language),
                    checked_at=datetime.now(timezone.utc).isoformat(), available_names=list(catalog))
    snapshot = capability_status(lang=language)
    return dict(capability=catalog[name], status=snapshot["capabilities"][name], checked_at=snapshot["checked_at"],
                check_mode=snapshot["check_mode"], complete=snapshot["complete"], errors=snapshot["errors"])
