"""Installer footers use the preference without running the installer."""
import pytest

from telecom_agent import i18n


@pytest.mark.parametrize("language,expected", [
    ("en", "Installation complete."),
    ("fr", "Installation terminée."),
    ("zh", "安装完成。"),
])
def test_installer_summary_uses_selected_language(language, expected, capsys, monkeypatch):
    from telecom_agent.install_messages import print_install_summary

    monkeypatch.setattr(i18n, "_current", language)
    print_install_summary("D:\\User Space\\.venv\\Scripts\\python.exe", platform="windows", setup_exit=0)
    output = capsys.readouterr().out
    assert expected in output
    assert '& "D:\\User Space\\.venv\\Scripts\\python.exe" -m telecom_agent' in output
    assert "telecom-agent" in output
    if language == "fr":
        assert "rouvrez PowerShell" in output
    elif language == "zh":
        assert "重新打开 PowerShell" in output


def test_failed_setup_is_not_reported_as_success(capsys, monkeypatch):
    from telecom_agent.install_messages import print_install_summary

    monkeypatch.setattr(i18n, "_current", "en")
    print_install_summary("/path with spaces/python", platform="unix", setup_exit=1)
    output = capsys.readouterr().out
    assert "Setup did not finish" in output
    assert "Installation complete." not in output
    assert "'/path with spaces/python' -m telecom_agent setup" in output


def test_no_setup_footer_points_to_configuration(capsys, monkeypatch):
    from telecom_agent.install_messages import print_install_summary

    monkeypatch.setattr(i18n, "_current", "fr")
    print_install_summary("/tmp/python", platform="unix")
    output = capsys.readouterr().out
    assert "telecom-agent setup" in output
    assert "nouveau terminal" in output


def test_independent_footer_does_not_claim_default_path(capsys, monkeypatch):
    from telecom_agent.install_messages import print_install_summary
    monkeypatch.setattr(i18n, "_current", "en")
    print_install_summary("/test/.venv/bin/python", platform="unix", setup_exit=0, default_path=False)
    output = capsys.readouterr().out
    assert "No global PATH entry was changed" in output
    assert "\n  telecom-agent\n" not in output
    assert "/test/.venv/bin/python -m telecom_agent" in output
