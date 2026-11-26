"""Voucher extraction from arbitrary claim payloads."""

from __future__ import annotations

import json
import re
from typing import Any

CODE_KEYS = ("code", "voucher", "coupon", "giftcard", "gift_card", "vouchercode",
             "claimcode", "pin")
BAL_KEYS = ("balance", "amount", "value", "denomination", "price", "rewardamount",
            "reward")
LINK_KEYS = ("link", "url", "claimurl", "redeem", "voucherurl", "redemptionlink",
             "giftcardlink", "amazonurl", "shorturl")
LINK_RE = re.compile(r'https?://[^\s"\'<>]+')


IGNORE_KEYS = {"statuscode", "status_code", "errorcode", "error_code",
               "responsecode", "response_code", "rescode", "httpstatus", "status"}


def harvest(node: Any, keys: tuple[str, ...]) -> str:
    """Depth-first search for the first scalar whose key matches."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.lower() in IGNORE_KEYS:
                continue
            if isinstance(value, (dict, list)):
                found = harvest(value, keys)
                if found:
                    return found
            elif isinstance(value, (str, int, float)) and any(
                token in key.lower() for token in keys
            ):
                return str(value)
    elif isinstance(node, list):
        for item in node:
            found = harvest(item, keys)
            if found:
                return found
    return ""


def find_link(node: Any) -> str:
    link = harvest(node, LINK_KEYS)
    if link.startswith("http"):
        return link
    try:
        blob = json.dumps(node, ensure_ascii=False)
    except (TypeError, ValueError):
        return link
    for match in LINK_RE.findall(blob):
        if any(token in match.lower() for token in
               ("amazon", "woohoo", "gift", "redeem", "claim")):
            return match
    return link


def extract_claim(body: Any, details: Any = None) -> tuple[str, str, str]:
    link = harvest(body, LINK_KEYS) or find_link(body)
    if not link and details:
        link = harvest(details, LINK_KEYS) or find_link(details)
    code = ""
    match = re.search(r"claimCode=([A-Za-z0-9]+)", link or "", re.I)
    if match:
        code = match.group(1)
    balance = harvest(details, BAL_KEYS) if details else ""
    if not balance:
        balance = harvest(body, BAL_KEYS)
    if not code:
        code = harvest(body, CODE_KEYS)
    if not code and details:
        code = harvest(details, CODE_KEYS)
    if code and code.isdigit() and len(code) <= 6 and not balance:
        balance, code = code, ""
    return code, balance, link


__all__ = ["extract_claim", "harvest", "find_link"]
