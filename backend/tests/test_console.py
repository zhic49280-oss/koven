"""Tests for BuildKit-style ``StepConsole`` formatting."""

from __future__ import annotations

import io
import time

from koven.runtime.console import StepConsole


def test_step_console_formats_aligned_steps_skip_detail_and_summary() -> None:
    out = io.StringIO()
    err = io.StringIO()
    console = StepConsole(4, stream=out, err_stream=err)

    t0 = time.monotonic() - 0.1
    console.done("home", "initializing workspace", started_at=t0)
    console.detail("4 directories ready")
    console.skip("desktop", "--no-desktop")
    console.fail("runtime/node", "network error", started_at=t0)
    console.done("verify", "koven --version -> 0.2.25")
    console.finish_ok("Koven ready")

    text = out.getvalue()
    assert "[1/4] home" in text
    assert "done (" in text
    assert "  -> 4 directories ready" in text
    assert "[2/4] desktop          skipped (--no-desktop)" in text
    assert "[4/4] verify" in text
    assert "✓ Koven ready (" in text
    assert "[3/4] runtime/node     failed (" in err.getvalue()
