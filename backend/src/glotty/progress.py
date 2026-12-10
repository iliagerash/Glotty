"""
Progress lines for long-running commands, rewritten in place on stdout:

    label: 23/156, 1 failed, 2m40s elapsed, ~15m26s left
    label: waiting, 1m12s elapsed

Errors printed while a line is showing should start with a newline so they
don't overwrite it.
"""

import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager


def duration(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}m{whole % 60:02d}s"


class Progress:
    """A counter: call tick() after each item (failed or not), done() at the end."""

    def __init__(self, total: int, label: str):
        self.total, self.label = total, label
        self.started = time.monotonic()
        self.finished = self.failed = 0
        self._draw()

    def _draw(self) -> None:
        elapsed = time.monotonic() - self.started
        left = ""
        if self.finished and self.finished < self.total:
            left = f", ~{duration(elapsed / self.finished * (self.total - self.finished))} left"
        failed = f", {self.failed} failed" if self.failed else ""
        sys.stdout.write(
            f"\r  {self.label}: {self.finished}/{self.total}{failed}, {duration(elapsed)} elapsed{left}   "
        )
        sys.stdout.flush()

    def tick(self, ok: bool = True) -> None:
        self.finished += 1
        if not ok:
            self.failed += 1
        self._draw()

    def done(self) -> None:
        self._draw()
        sys.stdout.write("\n")
        sys.stdout.flush()


def progress(total: int, label: str) -> Progress:
    return Progress(total, label)


@contextmanager
def waiting(label: str) -> Iterator[None]:
    """For one slow call: a line with the elapsed time, redrawn every second until the block ends."""
    started = time.monotonic()
    stop = threading.Event()

    def draw() -> None:
        sys.stdout.write(f"\r  {label}: waiting, {duration(time.monotonic() - started)} elapsed   ")
        sys.stdout.flush()

    def loop() -> None:
        while not stop.wait(1):
            draw()

    draw()
    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        draw()
        sys.stdout.write("\n")
        sys.stdout.flush()
