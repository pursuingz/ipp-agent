"""Render mocked EN/FR/ZH setup transcripts; never access accounts or OS tasks."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile

import pytest

from test_setup_presentation import conversation_context, isolate, scripted_conversation


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix=".test_runtime_concise_transcript_", dir=Path(__file__).resolve().parents[1]))
    for language in ("en", "fr", "zh"):
        for fresh in (True, False):
            with pytest.MonkeyPatch.context() as patch:
                isolate(patch, root)
                from telecom_agent import bootstrap, i18n, instances
                from telecom_agent.install_messages import print_install_summary

                context = conversation_context(patch, root, pending=not fresh, fresh=fresh)
                buffer = StringIO()
                with i18n.language_context(language), redirect_stdout(buffer):
                    assert scripted_conversation(context, patch, fresh=fresh) == 0
                setup_text = buffer.getvalue()
                # The installer asks for PATH consent only; no PATH writer is called.
                if not fresh:
                    context.item.update(default_launch=True, setup_session="preview")
                    patch.setenv("TELECOM_AGENT_SETUP_SESSION", "preview")
                    patch.setattr(instances, "_read", lambda path: {"language": language})
                    patch.setattr(sys.stdin, "isatty", lambda: True)

                    def consent(prompt):
                        print(prompt + "y")
                        return "y"

                    patch.setattr("builtins.input", consent)
                    with i18n.language_context(language), redirect_stdout(buffer):
                        assert bootstrap.confirm_default_launch()
                        print_install_summary("/mock/python", platform="windows", setup_exit=0, default_path=True)
                text = buffer.getvalue()
                assert "PRIVATE-" not in text and "None" not in text
                assert [call["service_names"] for call in context.calls] == [("web",)]
                if not fresh:
                    assert len(context.item["pending_services"]) == 6
                name = f"{'fresh' if fresh else 'reused'}-{language}.txt"
                (root / name).write_text(text, encoding="utf-8")
                lines = lambda value: sum(bool(line.strip()) for line in value.splitlines())
                print(f"{name}: setup={lines(setup_text)}, with installer={lines(text)} nonblank lines")
    print(f"TRANSCRIPTS={root}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
