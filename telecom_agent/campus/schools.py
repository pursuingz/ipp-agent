"""telecom_agent/campus/schools.py — typed School registry parsed from config."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class School:
    id: str
    enabled: bool
    priority: int
    sso: str
    moodle_base_url: str | None
    moodle_saml_idp: str | None
    synapses_base_url: str | None
    synapses_saml_idp: str | None


def parse_school(school_id: str, raw: dict) -> School:
    raw = raw or {}
    moodle = raw.get("moodle") or {}
    synapses = raw.get("synapses") or {}
    return School(
        id=school_id,
        enabled=bool(raw.get("enabled", False)) and not bool(raw.get("configuration_only", False)),
        priority=int(raw.get("priority", 999)),
        sso=str(raw.get("sso", "")),
        moodle_base_url=(moodle.get("base_url") or None),
        moodle_saml_idp=(moodle.get("saml_idp") or None),
        synapses_base_url=(synapses.get("base_url") or None),
        synapses_saml_idp=(synapses.get("saml_idp") or None),
    )


def env_key_prefix(school_id: str) -> str:
    return "SCHOOL_" + school_id.upper().replace("-", "_")


def school_credentials(school_id: str) -> tuple[str, str]:
    prefix = env_key_prefix(school_id)
    return (
        os.environ.get(f"{prefix}_USERNAME", "").strip(),
        os.environ.get(f"{prefix}_PASSWORD", ""),  # do NOT strip password
    )
