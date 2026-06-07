import base64
from telecom_agent.campus.launch import build_launch_url, parse_launch_token


def test_build_launch_url():
    url = build_launch_url("https://moodle.ip-paris.fr", passport="0.123")
    assert url.startswith("https://moodle.ip-paris.fr/admin/tool/mobile/launch.php?")
    assert "service=moodle_mobile_app" in url
    assert "passport=0.123" in url
    assert "urlscheme=moodle" in url


def _enc(parts):
    return base64.b64encode(":::".join(parts).encode()).decode()


def test_parse_triple():
    tok = _enc(["sig", "WSTOKEN", "priv"])
    assert parse_launch_token(f"moodle://token={tok}") == "WSTOKEN"


def test_parse_query_form():
    tok = _enc(["sig", "WSTOKEN", "priv"])
    assert parse_launch_token(f"moodle://host/?foo=bar&token={tok}") == "WSTOKEN"


def test_parse_single_element():
    tok = base64.b64encode(b"ONLYTOKEN").decode()
    assert parse_launch_token(f"moodle://token={tok}") == "ONLYTOKEN"


def test_parse_no_token_returns_empty():
    assert parse_launch_token("https://moodle.ip-paris.fr/?error=1") == ""
