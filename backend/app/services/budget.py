"""Soft execution budget. Only elapsed_ms crosses a process boundary."""

from threading import Event
from time import monotonic

LIMIT_MS = 300_000


class BudgetExceeded(Exception):
    pass


class TurnBudget:
    def __init__(self, previous_ms: int):
        self.previous_ms = previous_ms
        self.started = monotonic()
        self.cancelled = Event()

    def elapsed_ms(self):
        return self.previous_ms + int((monotonic() - self.started) * 1000)

    def remaining(self):
        return max(0, LIMIT_MS - self.elapsed_ms()) / 1000

    def check(self):
        if self.cancelled.is_set() or not self.remaining():
            self.cancelled.set()
            raise BudgetExceeded()
