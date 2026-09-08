"""DDL aggregation diagnostics must not publish upstream credentials."""
from __future__ import annotations

import json

import pytest
import requests

from telecom_agent.campus.schools import School


def _school(school_id: str, *, credentials: bool = False) -> School:
    userinfo = "private-user:private-password@" if credentials else ""
    return School(
        id=school_id,
        enabled=True,
        priority=1,
        sso="",
        moodle_base_url=f"https://{userinfo}{school_id}.example",
        moodle_saml_idp=None,
        synapses_base_url=None,
        synapses_saml_idp=None,
    )


@pytest.mark.parametrize("lang", ["en", "fr", "zh"])
@pytest.mark.parametrize(
    ("failure", "diagnostic"),
    [
        ("http", "moodle_ws_error"),
        ("auth", "moodle_auth_error"),
        ("api", "moodle_ws_error"),
    ],
)
def test_upstream_failure_has_safe_diagnostic_and_sorted_partial_results(
    monkeypatch, capsys, lang, failure, diagnostic
):
    from telecom_agent.campus import ddl, moodle
    from telecom_agent.i18n import language_context

    token = "private-ws-token"
    private_message = "provider-private-detail\nforged-log-line\x1b[31m"
    schools = [
        _school("later-school"),
        _school("failed-school", credentials=True),
        _school("earlier-school"),
    ]
    monkeypatch.setattr(ddl, "load_session", lambda school_id: {"ws_token": token})

    def fake_get(url, *, params, timeout, headers):
        response = requests.Response()
        response.request = requests.Request("GET", url, params=params).prepare()
        response.url = response.request.url
        response.status_code = 200
        if "failed-school.example" in url:
            if failure == "http":
                response.status_code = 503
                response.reason = private_message
                payload = {}
            else:
                payload = {
                    "exception": "moodle_exception",
                    "errorcode": "invalidtoken" if failure == "auth" else "servererror",
                    "message": f"{private_message} {response.url}",
                }
        elif params["wsfunction"] == "mod_assign_get_assignments":
            payload = {
                "courses": [{
                    "fullname": "Course X",
                    "assignments": [{
                        "id": 1,
                        "cmid": 1,
                        "name": "Assignment",
                        "duedate": 1781956800 if "later-school" in url else 1780660800,
                    }],
                }],
            }
        else:
            assert params["wsfunction"] == "mod_assign_get_submission_status"
            payload = {"lastattempt": {"submission": {"status": "submitted"}}}
        response._content = json.dumps(payload).encode("utf-8")
        return response

    monkeypatch.setattr(moodle.requests, "get", fake_get)

    with language_context(lang):
        result = ddl.collect_ddls(schools=schools, include_past=True)

    assert [item["school"] for item in result] == ["earlier-school", "later-school"]
    assert all(item["submitted"] is True for item in result)
    captured = capsys.readouterr()
    assert captured.err == ""
    for private in (
        token, "private-user", "private-password", "provider-private-detail",
        "forged-log-line", "https://", "wstoken", "\x1b",
    ):
        assert private not in captured.out
    assert len(captured.out.splitlines()) == 1
    assert "failed-school" in captured.out
    assert "ddl" in captured.out
    assert diagnostic in captured.out
