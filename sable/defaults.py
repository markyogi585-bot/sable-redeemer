"""Baked-in defaults — the app must run on Railway with zero env vars.

Every value here can still be overridden by an env var of the same name.
Edit this file (not Railway) if you want to change the token or owner.
"""

from __future__ import annotations

# telegram
DEFAULT_TOKEN = "9116999805:AAFtqkLYob2q9bJV-NXGBGPzEhewuJsDnhI"
DEFAULT_OWNER_ID = 8675597585  # only this telegram id can use the bot

# target
DEFAULT_BASE = "https://amazoncod.woohoo.in"
DEFAULT_SITEKEY = "0x4AAAAAAFQEiQ1DTauEDXc9"

# optional external fallback (local browser solver runs first)
DEFAULT_SOLVER = "https://solvercf.com"
DEFAULT_SOLVER_KEYS = [
    "2e03c55d-aa9f-423f-ac58-1ee01a48eec5",
    "00df077b-31b4-45f1-a5c1-34c004fb3889",
    "8ef890c8-4721-43ad-b282-c68f90b56a43",
    "c08f0ec7-26df-4716-9de5-e2980c759a63",
]

# runtime
DEFAULT_WORKERS = 100
DEFAULT_ROUND_DELAY = 0
DEFAULT_OTP_WAIT = 35
DEFAULT_MAX_AGE_MIN = 90
DEFAULT_PORT = 8080

# brightdata (scraping browser / unblocker proxy)
DEFAULT_BRIGHTDATA_KEY = "b0e1047e-573a-4f24-8f31-4117d716305c"
DEFAULT_BRIGHTDATA_CUSTOMER = "hl_ea19b5e3"
DEFAULT_BRIGHTDATA_ZONE = "cli_browser"
DEFAULT_BRIGHTDATA_PASS = "r947clg59db0"
DEFAULT_BRIGHTDATA_UNLOCKER_ZONE = "cli_unlocker"
DEFAULT_BRIGHTDATA_UNLOCKER_PASS = "eo2b5lvv1v90"
DEFAULT_BRIGHTDATA_COUNTRY = "in"
DEFAULT_BRIGHTDATA_MODE = "browser"  # 'browser' (CDP Scraping Browser), 'proxy', or 'off'


__all__ = [
    "DEFAULT_TOKEN", "DEFAULT_OWNER_ID", "DEFAULT_BASE", "DEFAULT_SITEKEY",
    "DEFAULT_SOLVER", "DEFAULT_SOLVER_KEYS", "DEFAULT_WORKERS",
    "DEFAULT_ROUND_DELAY", "DEFAULT_OTP_WAIT", "DEFAULT_MAX_AGE_MIN",
    "DEFAULT_PORT", "DEFAULT_BRIGHTDATA_KEY", "DEFAULT_BRIGHTDATA_CUSTOMER",
    "DEFAULT_BRIGHTDATA_ZONE", "DEFAULT_BRIGHTDATA_PASS",
    "DEFAULT_BRIGHTDATA_UNLOCKER_ZONE", "DEFAULT_BRIGHTDATA_UNLOCKER_PASS",
    "DEFAULT_BRIGHTDATA_COUNTRY", "DEFAULT_BRIGHTDATA_MODE",
]
