"""Small shared helpers for instance-scoped scheduler operations."""

import os
import re
import shlex
from pathlib import Path

from .discovery import user_scope


def resolve_instance(instance):
    if instance is not None:
        return instance
    try:
        from telecom_agent.instances import runtime_instance
    except ModuleNotFoundError as exc:
        if exc.name != "telecom_agent.instances":
            raise
        return None
    return runtime_instance()


def validate_instance(instance):
    if not isinstance(instance, dict) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", instance.get("id", "")):
        raise ValueError("invalid_instance")
    for key in ("data_dir", "project_root", "python_executable"):
        value = instance.get(key)
        if not isinstance(value, str) or not Path(value).is_absolute() or any(c in value for c in '\r\n\x00'):
            raise ValueError("invalid_instance")
    if type(instance.get("web_port")) is not int or not 1 <= instance["web_port"] <= 65535:
        raise ValueError("invalid_instance")


def command_arguments(instance, subcommand):
    argv = ["-m", "telecom_agent"]
    if instance is not None:
        argv += ["--instance-home", instance["data_dir"], "--instance-id", instance["id"]]
    argv += shlex.split(subcommand)
    if instance is not None and argv[-1:] == ["web"]:
        argv += ["--no-browser"]
    if instance is not None and "web" in argv:
        argv += ["--port", str(instance["web_port"])]
    return argv


def unix_name(prefix, instance, name):
    return f"{prefix}{user_scope(str(os.getuid()))}-{instance['id']}-{name}"


def unsupported(platform, service_names, code="unsupported"):
    return {"platform": platform, "complete": False, "error_code": code,
            "errors": [{"error_code": code}], "removed": [],
            "services": [{"name": name, "installed": None, "enabled": None,
                          "program": None, "arguments": None, "path_matches": None,
                          "error_code": code, "success": False, "complete": False} for name in service_names]}
