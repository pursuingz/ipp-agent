"""Packaged school defaults, scoped account storage, and passive readiness."""
from __future__ import annotations

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from dotenv import dotenv_values
from dotenv.parser import parse_stream

from telecom_agent import paths
from telecom_agent.campus.schools import School, env_key_prefix, parse_school
from telecom_agent.config import ConfigStore


_TELECOM_MOODLE_URL = "https://moodle.ip-paris.fr"
_TELECOM_MOODLE_IDP = "f607987e0e3724673e8a34118d96dae5"
_LEGACY_TELECOM_MOODLE_IDP = "9db0de7988a4bf8cac68ddab968afc00"

_DEFAULT_SCHOOLS = {
    "telecom-paris": {
        "enabled": True,
        "priority": 1,
        "sso": "cerbere",
        "moodle": {
            "base_url": _TELECOM_MOODLE_URL,
            "saml_idp": _TELECOM_MOODLE_IDP,
        },
        "synapses": {
            "base_url": "https://synapses.telecom-paris.fr",
            "saml_idp": "https://cerbere.telecom-paris.fr/saml2/idp",
        },
    },
    "polytechnique": {
        "enabled": False,
        "priority": 2,
        "sso": "cerbere",
        "moodle": {"base_url": "https://moodle.ip-paris.fr", "saml_idp": ""},
        "synapses": None,
    },
    "ensta-paris": {"enabled": False, "priority": 3},
    "ensae": {"enabled": False, "priority": 4},
    "telecom-sudparis": {"enabled": False, "priority": 5},
}
_SCHOOL_NAMES = {
    "telecom-paris": "T\u00e9l\u00e9com Paris",
    "polytechnique": "\u00c9cole Polytechnique",
    "ensta-paris": "ENSTA Paris",
    "ensae": "ENSAE Paris",
    "telecom-sudparis": "T\u00e9l\u00e9com SudParis",
}
_WRITE_LOCK = threading.RLock()
_DOTENV_ESCAPES = str.maketrans({
    "\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t",
    "\a": "\\a", "\b": "\\b", "\f": "\\f", "\v": "\\v",
})


def default_schools() -> dict:
    """Return independent defaults without reading a repository-root example."""
    return deepcopy(_DEFAULT_SCHOOLS)


def _read_text(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8", newline="") as source:
            return source.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise OSError("Could not read account configuration.") from None


def _config_snapshot() -> tuple[str | None, dict]:
    text = _read_text(paths.CONFIG_PATH)
    if text is None:
        return None, {}
    try:
        raw = json.loads(text)
    except ValueError:
        raise OSError("Existing school configuration is not valid JSON.") from None
    if not isinstance(raw, dict):
        raise OSError("Existing school configuration must be a JSON object.")
    return text, raw


def validate_account_config() -> None:
    """Validate existing JSON and key ownership without loading any credentials."""
    _, raw = _config_snapshot()
    _validate_account_keys(_registry(raw))


def _validate_account_keys(registry: dict) -> None:
    owners = {}
    for school_id in dict.fromkeys([*_DEFAULT_SCHOOLS, *registry]):
        for key in _account_keys(school_id, registry).values():
            if key in owners:
                raise ValueError("Conflicting school account keys in the school registry.")
            owners[key] = school_id


class LoginRepairChanged(ValueError):
    """The selected school or confirmed configuration is no longer current."""


def needs_school_login_repair(school: School) -> bool:
    """Match only the enabled, supported, obsolete packaged Moodle entry."""
    return (
        school.id == "telecom-paris"
        and school.enabled
        and school.sso == "cerbere"
        and school.moodle_base_url in (_TELECOM_MOODLE_URL, _TELECOM_MOODLE_URL + "/")
        and school.moodle_saml_idp == _LEGACY_TELECOM_MOODLE_IDP
    )


def _login_repair_snapshot(school: School) -> tuple[str, dict]:
    text, raw = _config_snapshot()
    registry = raw.get("schools")
    if text is None or not isinstance(registry, dict):
        raise ValueError("Existing school registry is missing or invalid.")
    _validate_account_keys(registry)
    for entry in registry.values():
        if not isinstance(entry, dict) or any(
            entry.get(service) is not None and not isinstance(entry[service], dict)
            for service in ("moodle", "synapses")
        ):
            raise ValueError("Existing school settings are not mappings.")
    entry = registry.get(school.id)
    if (not needs_school_login_repair(school) or entry is None
            or entry.get("enabled") is not True
            or parse_school(school.id, entry) != school):
        raise LoginRepairChanged("School configuration changed; restart login.")
    return text, raw


def school_login_repair_snapshot(school: School) -> str:
    """Validate before prompting; keep this opaque snapshot out of user output."""
    with _WRITE_LOCK:
        text, _ = _login_repair_snapshot(school)
        return text


def repair_school_login(school: School, snapshot: str) -> tuple[School, Path]:
    """After explicit confirmation, back up and replace only the old Moodle IdP."""
    with _WRITE_LOCK, ConfigStore()._rlock:
        store = ConfigStore()
        text, raw = _login_repair_snapshot(school)
        if text != snapshot:
            raise LoginRepairChanged("School configuration changed; restart login.")
        # An exclusively created, durable backup keeps exact original formatting.
        # Retain it even on failure; never overwrite an earlier recovery snapshot.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", delete=False,
            prefix=f"{paths.CONFIG_PATH.name}.moodle-login.", suffix=".bak",
            dir=paths.CONFIG_PATH.parent,
        ) as target:
            backup = Path(target.name)
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        store.reload_if_changed()
        current_text, _ = _login_repair_snapshot(school)
        if current_text != text:
            raise LoginRepairChanged("School configuration changed; restart login.")
        # A same-mtime external edit must not let ConfigStore's cache lose data.
        store._data = deepcopy(raw)
        store._mtime = paths.CONFIG_PATH.stat().st_mtime
        registry = deepcopy(raw["schools"])
        registry[school.id]["moodle"]["saml_idp"] = _TELECOM_MOODLE_IDP
        store.update({"schools": registry})
        return parse_school(school.id, registry[school.id]), backup


def _config() -> tuple[ConfigStore, dict]:
    # ConfigStore deliberately falls back to {}; that is unsafe for onboarding writes.
    validate_account_config()
    store = ConfigStore()
    try:
        store.reload_if_changed()
        return store, store.raw()
    except (OSError, UnicodeError):
        raise OSError("Could not read school settings.") from None


def ensure_default_schools() -> bool:
    """Initialize only an absent registry; a present empty value is intentional."""
    with _WRITE_LOCK, ConfigStore()._rlock:
        store, raw = _config()
        if "schools" in raw:
            return False
        _persist_account(store, default_schools(), {})
        return True


def _registry(raw: dict) -> dict:
    schools = raw.get("schools", {})
    return schools if isinstance(schools, dict) else {}


def _account_keys(school_id: str, registry: dict) -> dict:
    if not isinstance(school_id, str) or (
        school_id not in _DEFAULT_SCHOOLS and school_id not in registry
    ):
        raise ValueError("Unknown school ID.")
    prefix = env_key_prefix(school_id)
    if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", prefix):
        raise ValueError("School ID cannot be used for account storage.")
    email_prefix = "EMAIL" if school_id == "telecom-paris" else f"{prefix}_EMAIL"
    return {
        "school_username": f"{prefix}_USERNAME",
        "school_password": f"{prefix}_PASSWORD",
        "email_username": f"{email_prefix}_USERNAME",
        "email_password": f"{email_prefix}_PASSWORD",
    }


def _env_text() -> str | None:
    return _read_text(paths.ENV_PATH)


def _settings(keys: dict, persisted: dict) -> dict:
    return {
        field: (persisted[key] or "") if key in persisted else os.environ.get(key, "")
        for field, key in keys.items()
    }


def account_settings(school_id: str) -> dict:
    """Read all four secret fields, preferring literal persisted values. Do not log."""
    _, raw = _config()
    keys = _account_keys(school_id, _registry(raw))
    persisted = dotenv_values(stream=io.StringIO(_env_text() or ""), interpolate=False)
    return _settings(keys, persisted)


def _complete(settings: dict, prefix: str) -> bool:
    return bool(
        settings[f"{prefix}_username"].strip()
        and settings[f"{prefix}_password"].strip()
    )


def school_choices() -> list[dict]:
    """List built-ins and configured IDs without initializing or enabling any."""
    _, raw = _config()
    registry = _registry(raw)
    persisted = dotenv_values(stream=io.StringIO(_env_text() or ""), interpolate=False)
    rows = []
    for school_id in dict.fromkeys([*_DEFAULT_SCHOOLS, *registry]):
        config = registry.get(school_id)
        config = config if isinstance(config, dict) else {}
        settings = _settings(_account_keys(school_id, registry), persisted)
        rows.append({
            "id": school_id,
            "name": config.get("name") or _SCHOOL_NAMES.get(school_id, school_id),
            "supported": school_id == "telecom-paris",
            "enabled": bool(config.get("enabled", False)) and not config.get("configuration_only", False),
            "account_configured": _complete(settings, "school"),
            "email_configured": _complete(settings, "email"),
        })
    return rows


def _updated_registry(
    raw: dict, school_id: str, edit_school: bool, enable: bool, configuration_only: bool,
) -> dict | None:
    if not edit_school and not configuration_only:
        return None
    original = raw.get("schools", {})
    if not isinstance(original, dict):
        raise ValueError("Existing school registry is not a mapping.")
    registry = deepcopy(original)
    if school_id not in registry:
        registry[school_id] = deepcopy(_DEFAULT_SCHOOLS[school_id]) if edit_school else {}
        if edit_school:
            registry[school_id]["enabled"] = False
    if configuration_only:
        if not isinstance(registry[school_id], dict):
            raise ValueError("Existing school settings are not a mapping.")
        registry[school_id]["configuration_only"] = True
    if enable and school_id == "telecom-paris":
        if not isinstance(registry[school_id], dict):
            raise ValueError("Existing school settings are not a mapping.")
        registry[school_id]["enabled"] = True
    return registry if registry != original else None


def _updated_env(original: str, updates: dict) -> str:
    remaining = dict(updates)
    result = []
    for binding in parse_stream(io.StringIO(original)):
        if binding.error:
            raise OSError("Existing account settings could not be parsed.")
        if binding.key in updates:
            value = updates[binding.key].translate(_DOTENV_ESCAPES)
            result.append(f'{binding.key}="{value}"\n')
            remaining.pop(binding.key, None)
        else:
            result.append(binding.original.string)
    text = "".join(result)
    if remaining and text and not text.endswith(("\n", "\r")):
        text += "\n"
    for key, value in remaining.items():
        text += f'{key}="{value.translate(_DOTENV_ESCAPES)}"\n'
    return text


def _stage_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", delete=False,
            prefix=f".{path.name.lstrip('.')}.", suffix=".tmp", dir=path.parent,
        ) as target:
            staged = Path(target.name)
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        return staged
    except BaseException:
        if staged is not None:
            staged.unlink(missing_ok=True)
        raise


def _restore_snapshot(path: Path, original: str | None, backup: Path | None) -> None:
    if _read_text(path) == original:
        return
    if original is None:
        # Only the file newly created by this transaction is removed on rollback.
        path.unlink(missing_ok=True)
    else:
        os.replace(backup, path)


def _restore_config(
    store: ConfigStore, original: str | None, before: dict, after: dict,
    backup: Path | None,
) -> None:
    current_text, current = _config_snapshot()
    if current != before:
        if current != after:
            raise OSError("School configuration changed during account persistence.")
        _restore_snapshot(paths.CONFIG_PATH, original, backup)
        current_text, current = _config_snapshot()
    # The caller holds ConfigStore's lock. Restore its cache without loading dotenv.
    store._data = current
    store._mtime = paths.CONFIG_PATH.stat().st_mtime if current_text is not None else 0.0


def _persist_account(store: ConfigStore, registry: dict | None, updates: dict) -> None:
    staged = env_backup = config_backup = None
    env_attempted = config_attempted = False
    original_env = updated_env = original_config = None
    before_config = after_config = {}
    previous_env = {key: os.environ.get(key) for key in updates}
    try:
        if registry is not None:
            original_config, before_config = _config_snapshot()
            after_config = {**before_config, "schools": registry}
            if original_config is not None:
                config_backup = _stage_file(paths.CONFIG_PATH, original_config)
        if updates:
            original_env = _env_text()
            updated_env = _updated_env(original_env or "", updates)
            if original_env is not None:
                env_backup = _stage_file(paths.ENV_PATH, original_env)
            staged = _stage_file(paths.ENV_PATH, updated_env)
        # Update JSON while dotenv still contains the old values, including when
        # ConfigStore reloads an empty cache. Publish process values only at the end.
        if registry is not None:
            config_attempted = True
            store.update({"schools": registry})
        if updates:
            env_attempted = True
            os.replace(staged, paths.ENV_PATH)
        os.environ.update(updates)
    except BaseException as error:
        recovery_failed = False
        if env_attempted:
            try:
                if _env_text() not in (original_env, updated_env):
                    raise OSError("Account credentials changed during persistence.")
                _restore_snapshot(paths.ENV_PATH, original_env, env_backup)
            except BaseException:
                env_backup = None
                recovery_failed = True
        if config_attempted:
            try:
                _restore_config(
                    store, original_config, before_config, after_config, config_backup,
                )
            except BaseException:
                config_backup = None
                recovery_failed = True
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if recovery_failed:
            # Keep recovery snapshots if restoration fails or another writer intervenes.
            raise OSError("Could not save account settings; recovery is required.") from None
        if isinstance(error, Exception):
            raise OSError("Could not save account settings.") from None
        raise type(error)() from None
    finally:
        for temporary in (staged, env_backup, config_backup):
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def save_account(
    school_id: str,
    *,
    school_username: str = "",
    school_password: str = "",
    email_username: str = "",
    email_password: str = "",
    enable: bool = False,
) -> None:
    """Keep blank fields and unrelated settings; enable only on explicit support."""
    with _WRITE_LOCK, ConfigStore()._rlock:
        store, raw = _config()
        keys = _account_keys(school_id, _registry(raw))
        values = {
            "school_username": school_username, "school_password": school_password,
            "email_username": email_username, "email_password": email_password,
        }
        if any(not isinstance(value, str) or "\0" in value for value in values.values()):
            raise ValueError("Account fields must be strings without null characters.")
        updates = {keys[field]: value for field, value in values.items() if value != ""}
        registry = _updated_registry(
            raw, school_id, bool(school_username or school_password or enable), enable,
            configuration_only=school_id != "telecom-paris" and bool(updates or enable),
        )
        _persist_account(store, registry, updates)


def _services_configured(config: dict) -> bool:
    if config.get("sso") != "cerbere":
        return False
    for name in ("moodle", "synapses"):
        service = config.get(name)
        if not isinstance(service, dict):
            return False
        if not all(isinstance(service.get(key), str) and service[key].strip()
                   for key in ("base_url", "saml_idp")):
            return False
    return True


def campus_readiness() -> dict:
    """Report local prerequisites only, never login/session/browser verification."""
    _, raw = _config()
    registry = _registry(raw)
    persisted = dotenv_values(stream=io.StringIO(_env_text() or ""), interpolate=False)
    rows = []
    for school_id, config in registry.items():
        if (not isinstance(config, dict) or not config.get("enabled", False)
                or config.get("configuration_only", False)):
            continue
        settings = _settings(_account_keys(school_id, registry), persisted)
        rows.append({
            "id": school_id,
            "supported": school_id == "telecom-paris",
            "services_configured": _services_configured(config),
            "credentials_configured": _complete(settings, "school"),
        })
    return {
        "schools": rows,
        "ready": bool(rows) and all(
            row["supported"] and row["services_configured"] and row["credentials_configured"]
            for row in rows
        ),
    }
