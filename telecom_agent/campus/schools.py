"""telecom_agent/campus/schools.py — typed School registry parsed from config."""
from __future__ import annotations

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


def parse_school(school_id: str, raw: dict) -> School:
    raw = raw or {}
    moodle = raw.get("moodle") or {}
    synapses = raw.get("synapses") or {}
    return School(
        id=school_id,
        enabled=bool(raw.get("enabled", False)),
        priority=int(raw.get("priority", 999)),
        sso=str(raw.get("sso", "")),
        moodle_base_url=(moodle.get("base_url") or None),
        moodle_saml_idp=(moodle.get("saml_idp") or None),
        synapses_base_url=(synapses.get("base_url") or None),
    )
