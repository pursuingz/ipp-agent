"""Localized post-install guidance, shared by the Windows and Unix installers."""
from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from telecom_agent.i18n import language_context, t


def print_install_summary(python_executable: str, *, platform: str,
                          setup_exit: int | None = None, default_path: bool | None = None) -> None:
    command = (f'& "{python_executable}"' if platform == "windows"
               else shlex.quote(python_executable))
    print()
    print(t("install.setup_incomplete" if setup_exit else "install.complete"))
    if default_path is False:
        print(t("instances.launch_hint"))
    elif default_path is True and setup_exit == 0:
        print(t("install.windows_path" if platform == "windows" else "install.unix_path"))
        print("  telecom-agent")
        return
    print(t("install.direct"))
    suffix = " setup" if setup_exit != 0 else ""
    print(f"  {command} -m telecom_agent{suffix}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", required=True)
    parser.add_argument("--platform", choices=("windows", "unix"), required=True)
    parser.add_argument("--setup-exit", type=int)
    parser.add_argument("--path-configured", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from telecom_agent.instances import InstanceError, _read, runtime_instance
    language = "en"
    try:
        instance = runtime_instance()
        if instance:
            language = _read(Path(instance["data_dir"]) / "config.json").get("language", "en")
    except (OSError, InstanceError):
        pass
    with language_context(language if language in {"en", "fr", "zh"} else "en"):
        print_install_summary(args.python, platform=args.platform, setup_exit=args.setup_exit,
                              default_path=args.path_configured)


if __name__ == "__main__":
    main()
