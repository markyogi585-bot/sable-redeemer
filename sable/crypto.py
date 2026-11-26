"""Request signing for the woohoo API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import random
from typing import Any

from .utils import NOISE, b64, now_ms


def sign(user_key: str, data_key: str, fields: dict[str, Any] | None = None,
         ts: str | None = None) -> str:
    """Build the signed `data` blob the API expects.

    Layout: b64(ts) . b64(json) . <noiseLen><cut> <sig[:cut]><noise><sig[cut:]>
    The signature is HMAC-SHA256 of the message using dataKey[4:18].
    """
    ts = ts or now_ms()
    payload: dict[str, Any] = {"t": ts, "userKey": str(user_key)}
    payload.update(fields or {})
    message = "{}.{}".format(
        b64(ts),
        b64(json.dumps(payload, separators=(",", ":"))),
    )
    digest = hmac.new(
        data_key[4:18].encode(), message.encode(), hashlib.sha256
    ).hexdigest()
    signature = base64.b64encode(digest.encode()).decode()
    noise_len = random.randint(0, 9)
    cut = random.randint(0, 9)
    noise = "".join(random.choice(NOISE) for _ in range(noise_len))
    return "{}.{}{}{}{}{}".format(
        message, noise_len, cut, signature[:cut], noise, signature[cut:]
    )


def unwrap(payload: Any) -> Any:
    """Decode a `{"resp": "<base64 json>"}` envelope if present."""
    if isinstance(payload, dict) and isinstance(payload.get("resp"), str):
        try:
            return json.loads(base64.b64decode(payload["resp"]).decode())
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("resp decode: {}".format(exc)) from exc
    return payload


__all__ = ["sign", "unwrap"]
