from telecom_agent.campus.schools import school_credentials, env_key_prefix


def test_env_key_prefix():
    assert env_key_prefix("telecom-paris") == "SCHOOL_TELECOM_PARIS"
    assert env_key_prefix("ensae") == "SCHOOL_ENSAE"


def test_credentials_from_env(monkeypatch):
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", "alice")
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "p#ss")
    user, pwd = school_credentials("telecom-paris")
    assert user == "alice"
    assert pwd == "p#ss"


def test_credentials_missing_returns_empty(monkeypatch):
    monkeypatch.delenv("SCHOOL_POLYTECHNIQUE_USERNAME", raising=False)
    monkeypatch.delenv("SCHOOL_POLYTECHNIQUE_PASSWORD", raising=False)
    assert school_credentials("polytechnique") == ("", "")
