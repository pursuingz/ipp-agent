"""Campus summaries localize while school IDs, payloads and probe states do not."""
from dataclasses import replace
from unittest.mock import Mock

import pytest

from telecom_agent import i18n
from telecom_agent.campus import auth, ddl, grades, moodle, schedule, status, synapses
from telecom_agent.campus.schools import parse_school


@pytest.fixture(autouse=True)
def local_language(monkeypatch):
    monkeypatch.setattr(i18n, "_current", "en")
    monkeypatch.setattr(i18n, "_catalogs", {})
    monkeypatch.setattr(auth, "school_credentials", lambda _: ("", ""))
    monkeypatch.setattr(moodle.requests, "get", Mock(side_effect=AssertionError("No network")))


@pytest.fixture
def school():
    return parse_school("test-school", {"enabled": True, "sso": "cerbere", "moodle": {"base_url": "https://moodle.invalid", "saml_idp": "test-idp"}, "synapses": {"base_url": "https://synapses.invalid"}})


@pytest.mark.parametrize("lang,credentials,token,cookies", [
    ("en", "missing credentials", "no Moodle WS token", "no SynapseS session cookies"),
    ("fr", "Identifiants manquants", "Aucun jeton Moodle WS", "Aucun cookie de session SynapseS"),
    ("zh", "缺少登录凭证", "缺少 Moodle WS token", "缺少 SynapseS 会话 cookie"),
])
def test_campus_preflight_messages(lang, credentials, token, cookies, school):
    i18n.set_language(lang)
    with pytest.raises(auth.ManualLoginRequired) as error:
        auth.login_school(school)
    assert credentials in str(error.value)
    assert "SCHOOL_TEST_SCHOOL_USERNAME/PASSWORD" in str(error.value)
    with pytest.raises(moodle.MoodleAuthError) as error:
        moodle.moodle_ddls(school, {})
    assert token in str(error.value) and "telecom-agent login --school test-school" in str(error.value)
    with pytest.raises(synapses.SynapsesAuthError) as error:
        synapses.synapses_grades(school, {})
    assert cookies in str(error.value)


@pytest.mark.parametrize("module,collect,fetch,error", [
    (ddl, "collect_ddls", "moodle_ddls", moodle.MoodleWSError),
    (schedule, "collect_schedule", "synapses_schedule", synapses.SynapsesError),
    (grades, "collect_grades", "synapses_grades", synapses.SynapsesError),
])
@pytest.mark.parametrize("lang,summary", [("en", "skipping"), ("fr", "ignorée"), ("zh", "跳过")])
def test_aggregation_summaries_preserve_details_and_continue(monkeypatch, capsys, school, module, collect, fetch, error, lang, summary):
    i18n.set_language(lang)
    monkeypatch.setattr(module, "load_session", lambda _: {})
    original = {"due": 1, "start": 1, "course": "原始课程 / Économie", "school": "second"}
    monkeypatch.setattr(module, fetch, Mock(side_effect=[error("Original API 502"), [original]]))
    assert getattr(module, collect)([school, replace(school, id="second")]) == [original]
    output = capsys.readouterr().out
    assert summary in output and "test-school" in output
    if module is ddl:
        assert "moodle_ws_error" in output
        assert "Original API 502" not in output
    else:
        assert "Original API 502" in output


@pytest.mark.parametrize("lang,summary", [("en", "Moodle request failed"), ("fr", "Échec de la requête Moodle"), ("zh", "Moodle 请求失败")])
def test_moodle_network_summary_and_probe_identifier(monkeypatch, school, lang, summary):
    i18n.set_language(lang)
    monkeypatch.setattr(moodle.requests, "get", Mock(side_effect=moodle.requests.ConnectionError("Original timeout")))
    with pytest.raises(moodle.MoodleWSError) as error:
        moodle._ws_call(school.moodle_base_url, "synthetic", "core_webservice_get_site_info")
    assert summary in str(error.value) and "Original timeout" in str(error.value)
    assert status._probe_moodle(school, {"ws_token": "synthetic"}) == "error"
    assert status._probe_moodle(school, {}) == "missing"
