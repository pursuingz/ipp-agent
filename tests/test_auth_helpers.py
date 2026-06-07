from telecom_agent.campus.auth import build_saml_login_url, CERBERE_FIELDS, ManualLoginRequired


def test_build_saml_login_url():
    url = build_saml_login_url("https://moodle.ip-paris.fr", "ABC123")
    assert url == ("https://moodle.ip-paris.fr/auth/saml2/login.php"
                   "?idp=ABC123&passive=off")


def test_cerbere_field_names():
    assert CERBERE_FIELDS == {"username": "#identifiant", "password": "#mdp"}


def test_manual_login_required_is_exception():
    assert issubclass(ManualLoginRequired, Exception)
