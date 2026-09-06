"""Preserve synthetic passwords through the real mail tools, without networking."""

import imaplib
import os
import shutil
import smtplib
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import dotenv
import pytest


PASSWORDS = [
    pytest.param("  synthetic #'\"$ ${NOT_A_VARIABLE} \\pass\t  ", id="padded-symbols"),
    pytest.param(" \t ", id="whitespace-only"),
    pytest.param("synthetic-#'\"\\${NOT_A_VARIABLE}", id="literal-symbols"),
]


@pytest.fixture
def email_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    for key in list(os.environ):
        if key.startswith(("SCHOOL_", "EMAIL_", "OPENAI_", "DEEPSEEK_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TELECOM_AGENT_HOME", str(tmp_path))
    monkeypatch.setenv("TELECOM_AGENT_LEGACY_SJTU_HOME", str(tmp_path / "no-legacy"))
    monkeypatch.setenv("TELECOM_HOMEWORK_DIR", str(tmp_path / "assignments"))
    monkeypatch.setenv("TELECOM_PAPERS_DIR", str(tmp_path / "papers"))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)

    def forbidden(*args, **kwargs):
        pytest.fail("Email credential tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    # Imports must not migrate or load real credentials, even when run alone.
    with monkeypatch.context() as migration:
        migration.setattr(shutil, "copy2", lambda *args, **kwargs: None)
        from telecom_agent import config, i18n, paths

        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        monkeypatch.setattr(paths, "ENV_PATH", tmp_path / ".env")
        monkeypatch.setattr(paths, "CONFIG_PATH", tmp_path / "config.json")
        monkeypatch.setattr(paths, "AGENT_CONFIG_PATH", tmp_path / "agent_config.json")
        monkeypatch.setattr(config, "_load_env", lambda: None)
        monkeypatch.setattr(config.ConfigStore, "_instance", None)
        monkeypatch.setattr(i18n, "_current", "en")
        from telecom_agent.agent import tools

    return tools


@pytest.fixture
def transports(monkeypatch):
    imap = Mock(spec=imaplib.IMAP4_SSL)
    imap.select.return_value = ("OK", [b"0"])
    imap.uid.return_value = ("OK", [b""])
    imap.append.return_value = ("OK", [b"1"])
    imap_factory = Mock(return_value=imap)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", imap_factory)

    smtp = MagicMock(spec=smtplib.SMTP)
    smtp.__enter__.return_value = smtp
    smtp.sendmail.return_value = {}
    smtp_factory = Mock(return_value=smtp)
    monkeypatch.setattr(smtplib, "SMTP", smtp_factory)
    return SimpleNamespace(imap=imap, smtp=smtp, imap_factory=imap_factory, smtp_factory=smtp_factory)


@pytest.fixture(params=["mailbox", "school-missing-mailbox", "school-empty-mailbox"])
def configured_credentials(request, monkeypatch, email_tools, password):
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_USERNAME", "  synthetic-student  ")
    if request.param == "mailbox":
        monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", "unused-campus-password")
        monkeypatch.setenv("EMAIL_USERNAME", "  mailbox@example.invalid  ")
        monkeypatch.setenv("EMAIL_PASSWORD", password)
        return "mailbox@example.invalid"
    monkeypatch.setenv("SCHOOL_TELECOM_PARIS_PASSWORD", password)
    if request.param == "school-empty-mailbox":
        monkeypatch.setenv("EMAIL_USERNAME", "")
        monkeypatch.setenv("EMAIL_PASSWORD", "")
    return "synthetic-student@telecom-paris.fr"


@pytest.mark.parametrize("password", PASSWORDS)
def test_read_emails_passes_password_unchanged_to_imap_login(
    email_tools, transports, configured_credentials, password,
):
    result = email_tools.tool_read_emails(limit=1)

    assert result.get("returned") == 0
    transports.imap.login.assert_called_once_with(configured_credentials, password)


@pytest.mark.parametrize("password", PASSWORDS)
def test_send_email_passes_password_unchanged_to_smtp_and_sent_copy_login(
    email_tools, transports, configured_credentials, password,
):
    result = email_tools.tool_send_email(
        to="recipient@example.invalid", subject="Synthetic test", body="Synthetic body",
    )

    assert result.get("ok") is True
    assert result["appended_to_sent"] is True
    transports.smtp.login.assert_called_once_with(configured_credentials, password)
    transports.imap.login.assert_called_once_with(configured_credentials, password)


def test_missing_password_blocks_imap_login(email_tools, transports, monkeypatch):
    monkeypatch.setenv("EMAIL_USERNAME", "mailbox@example.invalid")

    assert "error" in email_tools.tool_read_emails(limit=1)
    transports.imap_factory.assert_not_called()


def test_missing_password_blocks_smtp_login(email_tools, transports, monkeypatch):
    monkeypatch.setenv("EMAIL_USERNAME", "mailbox@example.invalid")

    result = email_tools.tool_send_email(
        to="recipient@example.invalid", subject="Synthetic test", body="Synthetic body",
    )

    assert "error" in result
    transports.smtp_factory.assert_not_called()
    transports.imap_factory.assert_not_called()
