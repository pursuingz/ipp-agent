"""Read-only setup argument declarations, with runtime dispatch deferred."""
from __future__ import annotations

import argparse
import sys

from telecom_agent.i18n import t
from telecom_agent.scheduler import available_service_names


def _run_setup(args: argparse.Namespace) -> int:
    from telecom_agent.setup_wizard import run_setup_wizard
    return run_setup_wizard(args)


def register_setup_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser], parse_hhmm) -> None:
    parser = subparsers.add_parser(
        "setup",
        help=t("setup.cli.description"),
    )
    parser.add_argument("--yes", dest="assume_yes", action="store_true", help=t("setup.cli.yes"))
    parser.add_argument("--school", nargs="?", const="", default=None, help=t("onboarding.cli.school"))
    parser.add_argument("--email", action="store_true", help=t("onboarding.cli.email"))
    parser.add_argument(
        "--skip-playwright-install",
        action="store_true",
        help=t("setup.cli.skip_playwright"),
    )
    parser.add_argument(
        "--skip-credential-prompts",
        action="store_true",
        help=t("setup.cli.skip_credentials"),
    )
    parser.add_argument(
        "--skip-launchd",
        action="store_true",
        help=t("setup.cli.skip_launchd"),
    )
    parser.add_argument(
        "--write-daemons-only",
        action="store_true",
        help=t("setup.cli.write_only"),
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=t("setup.cli.output_dir"),
    )
    parser.add_argument(
        "--python-executable",
        default=sys.executable,
        help=t("setup.cli.python"),
    )
    parser.add_argument(
        "--services",
        nargs="+",
        choices=available_service_names(),
        help=t("setup.cli.services"),
    )
    parser.add_argument(
        "--daily-report-time",
        type=parse_hhmm,
        default=(22, 0),
        help=t("setup.cli.report_time"),
    )
    parser.add_argument(
        "--remind-interval",
        type=int,
        default=60,
        help=t("setup.cli.remind_interval"),
    )
    parser.add_argument(
        "--telegram-throttle",
        type=int,
        default=10,
        help=t("setup.cli.telegram_throttle"),
    )
    parser.add_argument("--school-username", default="", help=t("setup.cli.school_username"))
    parser.add_argument("--email-username", default="", help=t("setup.cli.email_username"))
    parser.add_argument("--llm-base-url", default="", help=t("setup.cli.llm_url"))
    parser.add_argument("--llm-api-key", default="", help=t("setup.cli.llm_key"))
    parser.add_argument("--llm-model", default="", help=t("setup.cli.llm_model"))
    parser.set_defaults(func=_run_setup)
