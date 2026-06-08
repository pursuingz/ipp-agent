"""tests/test_grades_collect.py — TDD tests for collect_grades() aggregator (T3)."""
from __future__ import annotations

from telecom_agent.campus.schools import School
from telecom_agent.campus.synapses import SynapsesAuthError, SynapsesError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _school(school_id: str, priority: int = 1) -> School:
    return School(
        id=school_id,
        enabled=True,
        priority=priority,
        sso="cerbere",
        moodle_base_url=f"https://moodle.{school_id}.example",
        moodle_saml_idp=None,
        synapses_base_url=f"https://synapses.{school_id}.example",
        synapses_saml_idp="https://idp.example/saml2/idp",
    )


def _grade(school_id: str, code: str) -> dict:
    return {
        "platform": "SynapseS",
        "school": school_id,
        "code": code,
        "title": "Course",
        "period": "P1",
        "domain": "Informatique",
        "state": "Validé",
        "coeff": "1.0",
        "note_initial": "12.0",
        "note": "12.0",
        "note_transposed": "C",
        "ects": "5/5",
    }


# ---------------------------------------------------------------------------
# Test 1: Union across two schools — order preserved (no sort)
# ---------------------------------------------------------------------------

def test_union_two_schools_order_preserved(monkeypatch):
    school_a = _school("school-a")
    school_b = _school("school-b")

    canned_grades = {
        "school-a": [_grade("school-a", "A1"), _grade("school-a", "A2")],
        "school-b": [_grade("school-b", "B1")],
    }

    def fake_load_session(school_id):
        return {"cookies": {f"synapses.{school_id}.example": {"x": "1"}}}

    def fake_synapses_grades(school, session):
        return list(canned_grades[school.id])

    monkeypatch.setattr(
        "telecom_agent.campus.grades.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.grades.synapses_grades", fake_synapses_grades
    )

    from telecom_agent.campus.grades import collect_grades

    result = collect_grades(schools=[school_a, school_b])

    assert len(result) == 3
    codes = [r["code"] for r in result]
    assert codes == ["A1", "A2", "B1"], "union preserves school + table order"


# ---------------------------------------------------------------------------
# Test 2: Per-school error isolation — SynapsesAuthError
# ---------------------------------------------------------------------------

def test_auth_error_skips_school(monkeypatch, capsys):
    school_a = _school("school-auth-err")
    school_b = _school("school-ok")

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_grades(school, session):
        if school.id == "school-auth-err":
            raise SynapsesAuthError("no SynapseS session cookies for 'school-auth-err'")
        return [_grade("school-ok", "OK1")]

    monkeypatch.setattr(
        "telecom_agent.campus.grades.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.grades.synapses_grades", fake_synapses_grades
    )

    from telecom_agent.campus.grades import collect_grades

    result = collect_grades(schools=[school_a, school_b])

    assert len(result) == 1
    assert all(r["school"] == "school-ok" for r in result)

    captured = capsys.readouterr()
    assert "school-auth-err" in captured.out


# ---------------------------------------------------------------------------
# Test 3: Per-school error isolation — SynapsesError is also caught
# ---------------------------------------------------------------------------

def test_synapses_error_skips_school(monkeypatch, capsys):
    school_a = _school("school-err")
    school_b = _school("school-ok")

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_grades(school, session):
        if school.id == "school-err":
            raise SynapsesError("response was not a table")
        return [_grade("school-ok", "OK1")]

    monkeypatch.setattr(
        "telecom_agent.campus.grades.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.grades.synapses_grades", fake_synapses_grades
    )

    from telecom_agent.campus.grades import collect_grades

    result = collect_grades(schools=[school_a, school_b])

    assert len(result) == 1
    assert result[0]["school"] == "school-ok"

    captured = capsys.readouterr()
    assert "school-err" in captured.out


# ---------------------------------------------------------------------------
# Test 4: Empty schools list → []
# ---------------------------------------------------------------------------

def test_empty_schools_list(monkeypatch):
    call_log: list = []

    def fake_load_session(school_id):
        call_log.append(school_id)
        return {}

    def fake_synapses_grades(school, session):
        call_log.append(school.id)
        return []

    monkeypatch.setattr(
        "telecom_agent.campus.grades.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.grades.synapses_grades", fake_synapses_grades
    )

    from telecom_agent.campus.grades import collect_grades

    result = collect_grades(schools=[])

    assert result == []
    assert call_log == []


# ---------------------------------------------------------------------------
# Test 5: schools=None uses the config accessor
# ---------------------------------------------------------------------------

def test_none_uses_config_accessor(monkeypatch):
    school = _school("cfg-school")
    config_calls: list = []

    class FakeCfg:
        def enabled_schools(self):
            config_calls.append(True)
            return [school]

    def fake_load_session(school_id):
        return {"cookies": {}}

    def fake_synapses_grades(school_obj, session):
        return [_grade(school_obj.id, "C1")]

    monkeypatch.setattr(
        "telecom_agent.campus.grades.load_session", fake_load_session
    )
    monkeypatch.setattr(
        "telecom_agent.campus.grades.synapses_grades", fake_synapses_grades
    )

    import telecom_agent.config as config_mod
    monkeypatch.setattr(config_mod, "cfg", FakeCfg())

    from telecom_agent.campus.grades import collect_grades

    result = collect_grades(schools=None)

    assert config_calls == [True], "cfg.enabled_schools() must have been called"
    assert len(result) == 1
    assert result[0]["school"] == "cfg-school"
