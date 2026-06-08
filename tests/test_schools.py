import telecom_agent.config as config_mod
from telecom_agent.campus.schools import School


SAMPLE = {
    "schools": {
        "telecom-paris": {"enabled": True, "priority": 1, "sso": "cerbere",
                          "moodle": {"base_url": "https://moodle.ip-paris.fr",
                                     "saml_idp": "9db0de7988a4bf8cac68ddab968afc00"},
                          "synapses": {"base_url": "https://synapses.telecom-paris.fr",
                                       "saml_idp": "https://cerbere.telecom-paris.fr/saml2/idp"}},
        "polytechnique": {"enabled": True, "priority": 2, "sso": "cerbere",
                          "moodle": {"base_url": "https://moodle.ip-paris.fr", "saml_idp": "x"},
                          "synapses": None},
        "ensta-paris": {"enabled": False, "priority": 3},
    }
}


def _store(monkeypatch, raw):
    store = config_mod.ConfigStore()
    monkeypatch.setattr(store, "get", lambda k, d=None: raw.get(k, d))
    return store


def test_schools_parsed(monkeypatch):
    store = _store(monkeypatch, SAMPLE)
    schools = store.schools()
    assert set(schools) == {"telecom-paris", "polytechnique", "ensta-paris"}
    tp = schools["telecom-paris"]
    assert isinstance(tp, School)
    assert tp.id == "telecom-paris"
    assert tp.enabled is True
    assert tp.sso == "cerbere"
    assert tp.moodle_base_url == "https://moodle.ip-paris.fr"
    assert tp.moodle_saml_idp == "9db0de7988a4bf8cac68ddab968afc00"
    assert tp.synapses_base_url == "https://synapses.telecom-paris.fr"
    assert tp.synapses_saml_idp == "https://cerbere.telecom-paris.fr/saml2/idp"
    assert schools["polytechnique"].synapses_base_url is None
    assert schools["polytechnique"].synapses_saml_idp is None


def test_enabled_schools_sorted_by_priority(monkeypatch):
    store = _store(monkeypatch, SAMPLE)
    enabled = store.enabled_schools()
    assert [s.id for s in enabled] == ["telecom-paris", "polytechnique"]  # ensta disabled, sorted by priority


def test_no_schools_returns_empty(monkeypatch):
    store = _store(monkeypatch, {})
    assert store.schools() == {}
    assert store.enabled_schools() == []
