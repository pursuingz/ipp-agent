"""Choose runtime ownership before importing config, dotenv or campus clients."""
from __future__ import annotations

import argparse
import os
import shlex
import sys
from pathlib import Path

from telecom_agent import instances


def _message(key: str, language: str, **values) -> str:
    from telecom_agent.i18n import t
    return t("instances." + key, lang=language, **values)


def _language(read, write) -> str:
    write("Welcome to Telecom Agent!\nPlease choose your preferred language:\n\n"
          "1. 简体中文\n2. English\n3. Français\n")
    choices = {"1": "zh", "2": "en", "3": "fr", "": "en"}
    while True:
        answer = read("Enter 1, 2 or 3 [2]: ").strip()
        if answer in choices:
            return choices[answer]
        write("Please enter 1, 2 or 3.")


def prepare_setup(project_root: Path | None = None, *, registry_file: Path | None = None,
                  interactive: bool | None = None, input_fn=None, output_fn=None) -> dict:
    root = (project_root or Path(__file__).resolve().parent.parent).resolve()
    read, write = input_fn or input, output_fn or print
    if interactive is None:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    language = "en"
    try:
        bound = instances.read_binding(root)
        if bound:
            manifest = instances._read(Path(bound["data_dir"]) / instances.MANIFEST_NAME)
            if manifest:
                manifest = instances.validate_record(manifest)
            if manifest and Path(manifest["project_root"]) != root:
                write(_message("moved", language, path=manifest["project_root"]))
                return {"action": "reuse", "instance": manifest}
            return {"action": "current", "instance": bound}
        if interactive:
            language = _language(read, write)
        found = instances.discover_instances(project_root=root, registry_file=registry_file)
        if found["complete"] and not found["instances"]:
            # This common path intentionally has no inventory report or conflict menu.
            record = instances.create_instance(root, registry_file=registry_file, language=language,
                                               default_launch=True, first_install=True)
            return {"action": "new", "instance": record}
        write(_message("found", language))
        for index, item in enumerate(found["instances"], 1):
            write(_message("row", language, index=index, name=item["name"],
                           project=item["project_root"], data=item["data_dir"]))
        if not found["complete"]:
            write(_message("unknown", language))
        if not interactive:
            write(_message("interactive_required", language))
            return {"action": "blocked"}
        write(_message("choices", language))
        while True:
            action = read(_message("choose", language)).strip().casefold()
            if action in {"", "4", "quit", "exit", "退出", "quitter"}:
                return {"action": "exit"}
            if action in {"1", "2", "3"}:
                break
            write(_message("invalid_choice", language))
        existing = None
        if action in {"1", "2"}:
            if not found["instances"] or (action == "2" and not found["complete"]):
                write(_message("cannot_takeover", language))
                return {"action": "blocked"}
            existing = found["instances"][0]
            if len(found["instances"]) > 1:
                while True:
                    index = read(_message("select_existing", language)).strip()
                    if index.casefold() in {"", "quit", "exit", "退出", "quitter"}:
                        return {"action": "exit"}
                    if index.isdigit() and 1 <= int(index) <= len(found["instances"]):
                        existing = found["instances"][int(index) - 1]
                        break
                    write(_message("invalid_choice", language))
        if action == "1":
            if existing.get("installation_known") is False:
                write(_message("legacy_no_program", language, path=existing["data_dir"]))
                return {"action": "blocked"}
            python = Path(existing["python_executable"])
            if python.name.casefold() == "pythonw.exe" and python.with_name("python.exe").is_file():
                python = python.with_name("python.exe")
            command = ("& '" + str(python).replace("'", "''") + "'" if sys.platform == "win32"
                       else shlex.quote(str(python))) + " -m telecom_agent"
            write(_message("reuse", language, path=existing["project_root"], command=command))
            return {"action": "reuse", "instance": existing}
        write(_message("takeover_plan" if action == "2" else "new_plan", language))
        if read(_message("confirm", language)).strip().casefold() not in {"y", "yes", "是", "确认", "o", "oui"}:
            return {"action": "exit"}
        record = instances.create_instance(root, registry_file=registry_file, language=language,
                                           existing=existing if action == "2" else None, default_launch=action == "2",
                                           recover_registry=action == "3")
        return {"action": "takeover" if action == "2" else "new", "instance": record}
    except (EOFError, KeyboardInterrupt):
        write(_message("cancelled", language))
        return {"action": "exit"}
    except (OSError, instances.InstanceError):
        write(_message("failed", language))
        return {"action": "blocked"}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--instance-home")
    parser.add_argument("--instance-id")
    parser.add_argument("--prepare-install", action="store_true")
    options, remaining = parser.parse_known_args(argv)
    try:
        if bool(options.instance_home) != bool(options.instance_id):
            raise instances.InstanceError("incomplete_instance_selector")
        if options.instance_home:
            os.environ["TELECOM_AGENT_HOME"] = options.instance_home
            os.environ["TELECOM_AGENT_INSTANCE_ID"] = options.instance_id
        record = instances.runtime_instance()
        command_parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
        command_parser.add_argument("--lang", action="append")
        command_parser.add_argument("command", nargs="?")
        command_parser.add_argument("delegated", nargs=argparse.REMAINDER)
        command_args, _ = command_parser.parse_known_args(remaining)
        is_setup = options.prepare_install or command_args.command == "setup"
        help_requested = any(flag in remaining for flag in ("--help", "-h", "--version"))
        if not options.prepare_install and (is_setup or help_requested):
            from telecom_agent.i18n import language_context
            language = (command_args.lang or [None])[-1]
            if language not in {"en", "fr", "zh"}:
                saved = instances._read(Path(record["data_dir"]) / "config.json") if record else {}
                language = saved.get("language", "en")
            with language_context(language):
                from telecom_agent.cli import build_parser
                validation = build_parser()
                try:
                    validated, unknown = validation.parse_known_args(remaining)
                    if unknown and not hasattr(validated, "script_args"):
                        validation.parse_args(remaining)
                except SystemExit as exc:
                    return int(exc.code or 0)
                if help_requested:
                    validation.print_help()
                    return 0
        explicit_home = bool(os.environ.get("TELECOM_AGENT_HOME"))
        if is_setup and not options.instance_home and not explicit_home:
            result = prepare_setup()
            if result["action"] in {"exit", "reuse", "blocked"}:
                return (20 if options.prepare_install else 0) if result["action"] != "blocked" else 2
            record = result["instance"]
        elif record:
            root = Path(__file__).resolve().parent.parent
            if not instances.execution_allowed(record, root, argv=argv):
                print(_message("moved", "en", path=record["project_root"]))
                return 2
        elif not explicit_home and not any(flag in remaining for flag in ("--help", "-h", "--version")):
            print(_message("setup_required", "en"))
            return 2
        if record:
            instances.activate_instance(record)
        if options.prepare_install:
            return 0
    except (OSError, instances.InstanceError):
        print(_message("failed", "en"))
        return 2
    from telecom_agent.cli import main as cli_main
    return cli_main(remaining)


def confirm_default_launch() -> bool:
    """Installer consent; no PATH or other system configuration is changed here."""
    record = instances.runtime_instance()
    if (not record or not record.get("default_launch") or not record.get("setup_completed")
            or not os.environ.get("TELECOM_AGENT_SETUP_SESSION")
            or record.get("setup_session") != os.environ["TELECOM_AGENT_SETUP_SESSION"]
            or not (sys.stdin and sys.stdin.isatty())):
        return False
    config = instances._read(Path(record["data_dir"]) / "config.json")
    language = config.get("language", "en")
    try:
        answer = input(_message("default_prompt", language)).strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes", "是", "确认", "o", "oui"}


if __name__ == "__main__":
    raise SystemExit(main())
