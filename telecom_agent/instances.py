"""Stdlib-only installation identity; importing this module never loads secrets."""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

BINDING_NAME = ".telecom-instance.json"
MANIFEST_NAME = "instance.json"
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")
_RUNTIME_FILES = ("config.json", "agent_config.json", ".env", "reminders.json", "remind_state.json")


class InstanceError(ValueError):
    """A stable diagnostic code, without file contents or provider secrets."""


def default_home(app: str = "telecom-agent") -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return base / app / app
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / app


def registry_path() -> Path:
    return Path(os.environ.get("TELECOM_AGENT_REGISTRY", str(default_home() / "instances.json"))).resolve()


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise InstanceError("unreadable_metadata") from exc
    if not isinstance(value, dict):
        raise InstanceError("invalid_metadata")
    return value


def _atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _transaction(changes: list[tuple[Path, dict]]) -> None:
    originals = {path: path.read_bytes() if path.exists() else None for path, _ in changes}
    written = []
    try:
        for path, value in changes:
            written.append(path)
            _atomic(path, value)
    except BaseException:
        failed = False
        for path in reversed(written):
            try:
                content = originals[path]
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    fd, temporary = tempfile.mkstemp(prefix=path.name + ".restore.", dir=path.parent)
                    try:
                        with os.fdopen(fd, "wb") as stream:
                            stream.write(content)
                            stream.flush()
                            os.fsync(stream.fileno())
                        os.replace(temporary, path)
                    finally:
                        if os.path.exists(temporary):
                            os.unlink(temporary)
            except OSError:
                failed = True
        if failed:
            raise InstanceError("rollback_incomplete")
        raise


def validate_record(record: dict) -> dict:
    if not isinstance(record, dict) or not _ID.fullmatch(str(record.get("id", ""))):
        raise InstanceError("invalid_instance_id")
    result = dict(record)
    for key in ("project_root", "data_dir", "python_executable", *(('registry_file',) if 'registry_file' in result else ())):
        value = result.get(key)
        if not isinstance(value, str) or not value or any(ord(c) < 32 for c in value) or not Path(value).is_absolute():
            raise InstanceError("invalid_instance_path")
        # Registry paths are local resources, not network discovery targets.
        if value.startswith(("\\\\", "//")):
            raise InstanceError("network_instance_path")
        result[key] = str(Path(value).resolve())
    port = result.get("web_port", 7860)
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise InstanceError("invalid_instance_port")
    result["web_port"] = port
    result["name"] = str(result.get("name") or result["id"])[:80]
    return result


def read_registry(path: Path | None = None) -> list[dict]:
    path = path or registry_path()
    data = _read(path)
    if path.exists() and (data.get("version") != 1 or "instances" not in data):
        raise InstanceError("invalid_registry")
    rows = data.get("instances", [])
    if not isinstance(rows, list):
        raise InstanceError("invalid_registry")
    records = [validate_record(row) for row in rows]
    if len({row["id"] for row in records}) != len(records):
        raise InstanceError("duplicate_instance_id")
    return records


def read_binding(project_root: Path | None = None) -> dict | None:
    root = (project_root or _root()).resolve()
    row = _read(root / BINDING_NAME)
    if not row:
        return None
    record = validate_record(row)
    return record if Path(record["project_root"]) == root else None


def runtime_instance(project_root: Path | None = None) -> dict | None:
    """Resolve an explicit runtime/installation binding without writes or imports."""
    home = os.environ.get("TELECOM_AGENT_HOME")
    identity = os.environ.get("TELECOM_AGENT_INSTANCE_ID")
    if home:
        manifest = _read(Path(home) / MANIFEST_NAME)
        if manifest:
            record = validate_record(manifest)
            if Path(record["data_dir"]) != Path(home).resolve():
                raise InstanceError("instance_home_mismatch")
            if identity and identity != record["id"]:
                raise InstanceError("instance_id_mismatch")
            return record
        if identity:
            raise InstanceError("instance_manifest_missing")
    record = read_binding(project_root)
    if record and home and Path(record["data_dir"]) != Path(home).resolve():
        return None
    if record:
        manifest = _read(Path(record["data_dir"]) / MANIFEST_NAME)
        if manifest:
            active = validate_record(manifest)
            if active["id"] != record["id"] or active["data_dir"] != record["data_dir"]:
                raise InstanceError("instance_binding_mismatch")
            return active
    return record


def execution_allowed(record: dict, project_root: Path, *, argv=None, executable=None) -> bool:
    """Only an exact pending background source can run after ownership moves."""
    root = Path(project_root).resolve()
    if Path(record["project_root"]) == root:
        return True
    command = list(sys.argv[1:] if argv is None else argv)
    program = Path(executable or sys.executable).resolve()
    background = {"remind-check", "daily-report", "morning-report", "noon-report", "care-morning",
                  "care-evening", "email-watcher", "telegram-bot", "wechat-bot", "web"}
    for source in record.get("pending_services", []):
        if (source.get("name") not in background or source.get("installed") is not True
                or source.get("error_code") or not source.get("program")
                or not isinstance(source.get("project_root"), str) or not source["project_root"]
                or Path(source.get("project_root", "")).resolve() != root
                or Path(source["program"]).resolve() != program):
            continue
        expected = source.get("argv", [])
        if expected[:2] == ["-m", "telecom_agent"] and expected[2:] == command:
            return True
        if argv is None and expected == sys.argv and expected:
            return True
    return False


def activate_instance(record: dict, *, environ=None) -> None:
    record = validate_record(record)
    env = os.environ if environ is None else environ
    # Ambient credentials are not evidence that a new instance was configured.
    prefixes = ("OPENAI_", "DEEPSEEK_", "EMAIL_", "SCHOOL_", "TELEGRAM_", "WECHAT_", "CANVAS_")
    for key in list(env):
        if key.startswith(prefixes) or key in {"TELECOM_HOMEWORK_DIR", "TELECOM_PAPERS_DIR"}:
            env.pop(key, None)
    env["TELECOM_AGENT_HOME"] = record["data_dir"]
    env["TELECOM_AGENT_INSTANCE_ID"] = record["id"]
    env["TELECOM_AGENT_NO_MIGRATION"] = "1"


def _legacy_record(home: Path, project_root: Path, *, service: dict | None = None) -> dict:
    service = service or {}
    root = Path(service.get("project_root") or project_root).resolve()
    py = service.get("program") or str(root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
    return {
        "id": "legacy-" + hashlib.sha256(str(home.resolve()).casefold().encode()).hexdigest()[:12],
        "name": "Legacy installation", "project_root": str(root), "python_executable": py,
        "data_dir": str(home.resolve()), "web_port": 7860, "legacy": True,
        "installation_known": bool(service.get("program")), "services": [],
    }


def discover_instances(*, project_root: Path | None = None, registry_file: Path | None = None,
                       legacy_homes: list[Path] | None = None, services: dict | None = None) -> dict:
    """Bounded passive discovery; empty and unknown have distinct results."""
    root = (project_root or _root()).resolve()
    errors: list[str] = []
    records: dict[str, dict] = {}
    try:
        for record in read_registry(registry_file):
            records[record["id"]] = {**record, "services": []}
    except (OSError, InstanceError) as exc:
        errors.append(str(exc) if isinstance(exc, InstanceError) else "discovery_unreadable")
    try:
        for item in _read_instance_manifests((registry_file or registry_path()).parent):
            records.setdefault(item["id"], {**item, "services": []})
    except (OSError, InstanceError):
        errors.append("instance_directory_unreadable")
    try:
        raw_binding = _read(root / BINDING_NAME)
        if raw_binding:
            bound = validate_record(raw_binding)
            records.setdefault(bound["id"], {**bound, "services": []})
    except (OSError, InstanceError) as exc:
        errors.append(str(exc) if isinstance(exc, InstanceError) else "discovery_unreadable")

    homes = legacy_homes if legacy_homes is not None else [
        default_home(), Path(os.environ.get("TELECOM_AGENT_LEGACY_SJTU_HOME", str(default_home("sjtu-agent")))), root,
        Path.home() / "Library" / "Application Support" / "sjtu" / "sjtu-agent",
    ]
    by_home = {str(Path(r["data_dir"]).resolve()): r for r in records.values()}
    for home in homes:
        home = Path(home).resolve()
        try:
            if not any((home / name).is_file() for name in _RUNTIME_FILES):
                continue
            for name in ("config.json", "agent_config.json"):
                if (home / name).exists():
                    _read(home / name)
            if str(home) not in by_home:
                record = _legacy_record(home, root)
                records[record["id"]] = record
                by_home[str(home)] = record
        except (OSError, InstanceError):
            errors.append("legacy_data_unreadable")

    if services is None:
        try:
            from telecom_agent.scheduler.discovery import discover_existing_services
            services = discover_existing_services()
        except (ImportError, OSError, ValueError):
            services = {"services": [], "errors": ["scheduler_unavailable"], "complete": False}
    errors.extend(str(code.get("error_code", "query_failed")) if isinstance(code, dict) else str(code)
                  for code in services.get("errors", []))
    for service in services.get("services", []):
        if not service.get("installed", True):
            continue
        raw_home = service.get("data_dir")
        home = Path(raw_home or default_home()).resolve()
        record = records.get(service.get("instance_id")) or by_home.get(str(home))
        if record is None:
            record = _legacy_record(home, root, service=service)
            records[record["id"]] = record
            by_home[str(home)] = record
        elif record.get("legacy") and service.get("program"):
            record.update({key: value for key, value in _legacy_record(home, root, service=service).items()
                           if key in {"project_root", "python_executable", "installation_known"}})
        record.setdefault("services", []).append(service)
    return {"instances": list(records.values()), "errors": list(dict.fromkeys(errors)),
            "complete": bool(services.get("complete", False)) and not errors}


def _read_instance_manifests(parent: Path) -> list[dict]:
    items = []
    try:
        entries = os.scandir(parent / "instances")
    except FileNotFoundError:
        return items
    with entries:
        for index, entry in enumerate(entries):
            if index >= 1000:
                raise InstanceError("discovery_limit")
            if not entry.is_dir(follow_symlinks=False):
                continue
            path = Path(entry.path) / MANIFEST_NAME
            manifest = _read(path)
            if not manifest:
                continue
            item = validate_record(manifest)
            if Path(item["data_dir"]) != path.parent.resolve():
                raise InstanceError("instance_home_mismatch")
            items.append(item)
    return items


@contextmanager
def _registry_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(path.suffix + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise InstanceError("registry_busy") from exc
    try:
        os.close(fd)
        yield
    finally:
        lock.unlink()


def _available_port(records: list[dict]) -> int:
    used = {row["web_port"] for row in records}
    for port in range(7860, 7960):
        if port in used:
            continue
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise InstanceError("web_ports_unavailable")


def create_instance(project_root: Path, *, registry_file: Path | None = None,
                    name: str = "", language: str = "en", existing: dict | None = None,
                    default_launch: bool = False, recover_registry: bool = False, first_install: bool = False) -> dict:
    """Apply an already-confirmed choice, preserving data during takeover."""
    root = Path(project_root).resolve()
    registry = registry_file or registry_path()
    if language not in {"en", "fr", "zh"}:
        raise InstanceError("invalid_language")
    previous = validate_record(existing) if existing else None
    if previous and previous.get("registry_file"):
        registry = Path(previous["registry_file"])
    if recover_registry and not previous:
        try:
            read_registry(registry)
        except (OSError, InstanceError):
            registry = registry.parent / "instances-registry.recovery.json"
    if previous:
        for filename in ("config.json", "agent_config.json", MANIFEST_NAME):
            _read(Path(previous["data_dir"]) / filename)
    with _registry_lock(registry):
        rows = read_registry(registry)
        try:
            port_reservations = [*rows, *_read_instance_manifests(registry.parent)]
        except (OSError, InstanceError):
            port_reservations = rows
        identity = previous["id"] if previous else "i-" + uuid.uuid4().hex[:16]
        home = Path(previous["data_dir"]) if previous else registry.parent / "instances" / identity
        record = {
            "id": identity, "name": name or (previous or {}).get("name") or root.name,
            "project_root": str(root),
            "python_executable": str(root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")),
            "data_dir": str(home.resolve()),
            "web_port": previous["web_port"] if previous else _available_port(port_reservations),
            "default_launch": default_launch,
            "first_install": first_install,
            "registry_file": str(registry.resolve()),
        }
        if previous:
            record["previous_project_root"] = previous["project_root"]
            record["pending_services"] = previous.get("services", previous.get("pending_services", []))
            record["takeover_pending"] = bool(record["pending_services"])
        config_path = home / "config.json"
        config = _read(config_path)
        if not config:
            config = {"language": language, "language_selected": True}
        record = validate_record(record)
        # Save recovery evidence before moving the active installation pointer.
        if previous:
            _atomic(home / "instance_backups" / (uuid.uuid4().hex + ".json"), {"instance": previous})
        _transaction([
            (config_path, config), (home / MANIFEST_NAME, record), (root / BINDING_NAME, record),
            (registry, {"version": 1, "instances": [r for r in rows if r["id"] != identity] + [record]}),
        ])
        return record


def update_instance(record: dict, **changes) -> dict:
    """Persist non-secret ownership/setup metadata for the selected instance."""
    row = validate_record({**record, **changes})
    registry = Path(row.get("registry_file") or registry_path())
    with _registry_lock(registry):
        rows = read_registry(registry)
        _transaction([
            (Path(row["data_dir"]) / MANIFEST_NAME, row), (Path(row["project_root"]) / BINDING_NAME, row),
            (registry, {"version": 1, "instances": [r for r in rows if r["id"] != row["id"]] + [row]}),
        ])
    return row
