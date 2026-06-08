"""Regression tests for cli._force_utf8_stdio (Windows gbk console safety).

A legacy Windows console (cp936/gbk) cannot encode the French accents in
Télécom course names nor the ✓/— glyphs in the DDL report; the CLI switches
stdout/stderr to UTF-8 at startup so printing them never raises.
"""
from __future__ import annotations

import sys

from telecom_agent import cli


class _FakeStream:
    """Stand-in for a TextIO stream that records reconfigure() calls."""

    def __init__(self, *, has_reconfigure=True, raises=None):
        self.calls: list[dict] = []
        self._raises = raises
        if not has_reconfigure:
            # Remove the attribute so getattr(..., "reconfigure", None) is None.
            self.reconfigure = None  # type: ignore[assignment]

    def reconfigure(self, **kwargs):  # noqa: D401 - test double
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises


def test_reconfigures_streams_to_utf8(monkeypatch):
    out, err = _FakeStream(), _FakeStream()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    cli._force_utf8_stdio()

    assert out.calls == [{"encoding": "utf-8"}]
    assert err.calls == [{"encoding": "utf-8"}]


def test_stream_without_reconfigure_is_skipped(monkeypatch):
    # A stream lacking .reconfigure (e.g. some redirected pipes) must not raise.
    out = _FakeStream(has_reconfigure=False)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", _FakeStream())

    cli._force_utf8_stdio()  # must not raise


def test_reconfigure_failure_is_swallowed(monkeypatch):
    # A detached/unsupported stream whose reconfigure raises is tolerated.
    out = _FakeStream(raises=OSError("detached"))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", _FakeStream(raises=ValueError("bad")))

    cli._force_utf8_stdio()  # must not raise
