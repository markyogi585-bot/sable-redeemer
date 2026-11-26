"""Log bus: ring buffer for the live dashboard + rotating file on disk."""

from __future__ import annotations

import collections
import sys
import threading
import time
from pathlib import Path


class LogBus:
    def __init__(self, path: Path, size: int = 60, echo: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._buf: collections.deque[str] = collections.deque(maxlen=size)
        self._lock = threading.Lock()
        self.echo = echo

    def write(self, msg: str, level: str = "info") -> None:
        stamp = time.strftime("%H:%M:%S")
        line = "{} | {}".format(stamp, msg)
        with self._lock:
            self._buf.append(line)
        if self.echo:
            print(line, flush=True)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def info(self, msg: str) -> None:
        self.write(msg, "info")

    def warn(self, msg: str) -> None:
        self.write("⚠️ " + msg, "warn")

    def error(self, msg: str) -> None:
        self.write("❌ " + msg, "error")

    def tail(self, n: int = 12) -> list[str]:
        with self._lock:
            return list(self._buf)[-n:]

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


__all__ = ["LogBus"]
