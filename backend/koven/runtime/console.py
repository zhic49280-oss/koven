"""Minimal Docker/BuildKit-style aligned console logger for CLI install/update steps."""

from __future__ import annotations

import sys
import time
from typing import TextIO

__all__ = ["StepConsole"]


class StepConsole:
    """Renders compact `[i/n] scope action ... done (t)` lines with quiet sub-details."""

    def __init__(
        self,
        total: int,
        *,
        stream: TextIO | None = None,
        err_stream: TextIO | None = None,
        verbose: bool = False,
        scope_width: int = 16,
        label_width: int = 34,
    ) -> None:
        self.total = max(1, total)
        self._out = stream if stream is not None else sys.stdout
        self._err = err_stream if err_stream is not None else sys.stderr
        self.verbose = verbose
        self._scope_width = scope_width
        self._label_width = label_width
        self._index = 0
        self._started_at = time.monotonic()

    def _next_prefix(self, scope: str) -> str:
        self._index += 1
        idx = min(self._index, self.total)
        return f"[{idx}/{self.total}] {scope:<{self._scope_width}}"

    def header(self, title: str) -> None:
        print(title, file=self._out, flush=True)

    def detail(self, text: str, *, err: bool = False) -> None:
        target = self._err if err else self._out
        print(f"  -> {text}", file=target, flush=True)

    def start_timer(self) -> float:
        return time.monotonic()

    def done(self, scope: str, action: str, *, started_at: float | None = None) -> None:
        prefix = self._next_prefix(scope)
        padded = f"{action} ".ljust(self._label_width, ".")
        if started_at is None:
            print(f"{prefix} {padded} done", file=self._out, flush=True)
        else:
            elapsed = max(0.0, time.monotonic() - started_at)
            print(f"{prefix} {padded} done ({elapsed:.1f}s)", file=self._out, flush=True)

    def skip(self, scope: str, reason: str) -> None:
        prefix = self._next_prefix(scope)
        print(f"{prefix} skipped ({reason})", file=self._out, flush=True)

    def fail(
        self,
        scope: str,
        reason: str,
        *,
        started_at: float | None = None,
        err: bool = True,
    ) -> None:
        prefix = self._next_prefix(scope)
        target = self._err if err else self._out
        if started_at is None:
            print(f"{prefix} failed: {reason}", file=target, flush=True)
        else:
            elapsed = max(0.0, time.monotonic() - started_at)
            print(f"{prefix} failed ({elapsed:.1f}s): {reason}", file=target, flush=True)

    def finish_ok(self, summary: str) -> None:
        elapsed = max(0.0, time.monotonic() - self._started_at)
        print(f"✓ {summary} ({elapsed:.1f}s)", file=self._out, flush=True)

    def finish_partial(self, summary: str) -> None:
        elapsed = max(0.0, time.monotonic() - self._started_at)
        print(f"✓ {summary} (partial, {elapsed:.1f}s)", file=self._out, flush=True)

    def finish_fail(self, summary: str) -> None:
        elapsed = max(0.0, time.monotonic() - self._started_at)
        print(f"✗ {summary} ({elapsed:.1f}s)", file=self._err, flush=True)
