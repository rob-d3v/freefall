"""Kill switch: Esc pressed `presses` times (default twice) within `window_s` stops everything. Pure logic + flag."""

from __future__ import annotations

import threading


class KillSwitch:
    def __init__(self, window_s: float = 1.0, presses: int = 2):
        self.window_s = window_s
        self.presses = max(1, int(presses))
        self._escs: list[float] = []
        self._stopped = threading.Event()
        self.reason: str | None = None

    def on_escape(self, t: float) -> bool:
        """Feed an Esc key-down at time t (seconds). True if this triggers the stop."""
        self._escs = [e for e in self._escs if 0 <= t - e <= self.window_s] + [t]
        if len(self._escs) >= self.presses:
            self.trigger("Esc pressed twice" if self.presses == 2 else f"Esc pressed {self.presses}x")
            self._escs = []
            return True
        return False

    def trigger(self, reason: str) -> None:
        if not self._stopped.is_set():
            self.reason = reason
            self._stopped.set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()
