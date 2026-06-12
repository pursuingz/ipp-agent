from __future__ import annotations

import argparse

import telecom_agent.cli as cli


def test_disconnected_bot_subcommands_removed():
    """Phase 5: feishu/qq bots + news-digest are disconnected.

    The script files stay on disk, but the CLI no longer registers these
    subcommands. wechat-bot, telegram-bot and email-watcher remain
    (email-watcher was re-wired as a resident Telegram-push service).
    """
    parser = cli.build_parser()
    # argparse exits with SystemExit(2) on an unknown subcommand.
    for gone in ("qq-bot", "feishu-bot", "news-digest"):
        try:
            parser.parse_args([gone])
            raise AssertionError(f"{gone} should no longer be a valid subcommand")
        except SystemExit as exc:
            assert exc.code != 0

    for kept in ("wechat-bot", "telegram-bot", "email-watcher"):
        args = parser.parse_args([kept])
        assert args.command == kept

    # The dead dispatch helpers are gone too.
    assert not hasattr(cli, "_cmd_qq_bot")
    assert not hasattr(cli, "_cmd_feishu_bot")


def test_cmd_install_parse_backends_dispatch(monkeypatch):
    called: dict[str, object] = {}

    def _fake_run_script(name: str, script_args):
        called["name"] = name
        called["args"] = list(script_args or [])
        return 0

    monkeypatch.setattr(cli, "_run_script", _fake_run_script)

    rc = cli._cmd_install_parse_backends(
        argparse.Namespace(backend="pdf_ocr", upgrade=True)
    )
    assert rc == 0
    assert called["name"] == "install_parse_backends"
    assert called["args"] == ["--backend", "pdf_ocr", "--upgrade"]
