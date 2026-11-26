"""OTP extraction — ranked, not just regex-first-match.

Two numbers can be in the same SMS ("OTP 482913, valid 10 min"). The scorer
prefers explicit OTP keywords, 6-digit codes, and messages that mention the
brand, while punishing amounts and years.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

OTP_DIRECT = re.compile(r"(?:otp|code|pin|passcode|password|verification)\D{0,25}(\d{4,8})", re.I)
OTP_ANY = re.compile(r"\b(\d{4,8})\b")
BRAND_HINTS = ("woohoo", "amazon", "gift", "voucher", "claim")
OTP_HINTS = ("otp", "code", "pin", "verif", "passcode", "one time", "do not share")


def extract_otp(body: str | None) -> str | None:
    if not body:
        return None
    text = str(body)

    def plausible(code: str) -> bool:
        if len(code) == 4 and code.startswith("20"):
            return False
        if len(code) == 4 and 1900 <= int(code) <= 2099:
            return False
        return True

    match = OTP_DIRECT.search(text)
    if match and plausible(match.group(1)):
        return match.group(1)

    lowered = text.lower()
    brand = any(h in lowered for h in BRAND_HINTS)
    best: str | None = None
    best_score = -1
    for code in OTP_ANY.findall(text):
        if not plausible(code):
            continue
        score = 1
        if len(code) == 6:
            score += 4
        elif len(code) in (5, 7, 8):
            score += 2
        if brand:
            score += 2
        if re.search(r"[₹$]\s*" + re.escape(code), text):
            score -= 8
        if re.search(r"rs\.?\s*" + re.escape(code), text, re.I):
            score -= 8
        if score > best_score:
            best, best_score = code, score
    return best


@dataclass(slots=True)
class OtpHit:
    code: str
    body: str
    ts: float
    order: int

    @property
    def score(self) -> int:
        text = self.body.lower()
        score = 0
        if any(h in text for h in OTP_HINTS):
            score += 5
        if any(h in text for h in BRAND_HINTS):
            score += 3
        score += 2 if len(self.code) == 6 else 0
        return score


def rank_hits(hits: list[OtpHit]) -> list[OtpHit]:
    return sorted(hits, key=lambda h: (h.score, h.ts, h.order), reverse=True)


__all__ = ["extract_otp", "OtpHit", "rank_hits", "OTP_HINTS", "BRAND_HINTS"]
