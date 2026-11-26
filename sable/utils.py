"""Small, dependency-free helpers shared by every module."""

from __future__ import annotations

import base64
import json
import random
import re
import string
import time
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")

NOISE = string.ascii_letters + string.digits
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

_DIGITS = re.compile(r"\D")
FIREBASE_RE = re.compile(
    r"(?:https?://)?([a-z0-9][a-z0-9\-]*\.(?:firebaseio\.com|firebasedatabase\.app))"
    r"(?:/[^\s\"'<>]*)?",
    re.I,
)


def normalize_phone(text: Any) -> str | None:
    """Return a bare 10-digit Indian mobile number, or None."""
    digits = _DIGITS.sub("", str(text or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return None


def extract_panels(text: str) -> list[str]:
    """Pull every firebase database URL out of arbitrary text."""
    found: list[str] = []
    for match in FIREBASE_RE.finditer(text or ""):
        url = "https://{}/".format(match.group(1).lower())
        if url not in found:
            found.append(url)
    return found


def now_ms() -> str:
    return str(int(time.time() * 1000))


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def chunk(items: list[T], size: int) -> Iterable[list[T]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def human_age(minutes: float | None) -> str:
    if minutes is None:
        return "?"
    if minutes < 1:
        return "<1m"
    if minutes < 60:
        return "{:.0f}m".format(minutes)
    if minutes < 1440:
        return "{:.1f}h".format(minutes / 60)
    return "{:.1f}d".format(minutes / 1440)


def human_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "{}h {}m".format(h, m)
    if m:
        return "{}m {}s".format(m, s)
    return "{}s".format(s)


def safe_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def html_escape(text: Any) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def rand_token(n: int = 6) -> str:
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def retry(times: int = 3, delay: float = 0.6, backoff: float = 2.0,
          exceptions: tuple[type[BaseException], ...] = (Exception,),
          on_error: Callable[[BaseException, int], None] | None = None) -> Callable:
    """Tiny retry decorator — no dependency, keeps the hot path readable."""

    def wrapper(fn: Callable[..., T]) -> Callable[..., T]:
        def inner(*args: Any, **kwargs: Any) -> T:
            wait = delay
            last: BaseException | None = None
            for attempt in range(1, times + 1):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:  # noqa: BLE001
                    last = exc
                    if on_error:
                        on_error(exc, attempt)
                    if attempt < times:
                        time.sleep(wait)
                        wait *= backoff
            raise last  # type: ignore[misc]

        return inner

    return wrapper


__all__ = [
    "NOISE", "DEFAULT_UA", "normalize_phone", "now_ms", "b64", "chunk",
    "clamp", "human_age", "human_duration", "safe_json", "html_escape", "extract_panels",
    "rand_token", "retry",
]
