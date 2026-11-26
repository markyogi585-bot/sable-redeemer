"""Runtime configuration, loaded once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .defaults import (
    DEFAULT_BASE, DEFAULT_MAX_AGE_MIN, DEFAULT_OTP_WAIT, DEFAULT_OWNER_ID,
    DEFAULT_PORT, DEFAULT_ROUND_DELAY, DEFAULT_SITEKEY, DEFAULT_SOLVER,
    DEFAULT_SOLVER_KEYS, DEFAULT_TOKEN, DEFAULT_WORKERS,
    DEFAULT_BRIGHTDATA_KEY, DEFAULT_BRIGHTDATA_ZONE, DEFAULT_BRIGHTDATA_COUNTRY,
    DEFAULT_BRIGHTDATA_MODE,
)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _list(name: str, default: list[str]) -> list[str]:
    raw = _env(name)
    if not raw:
        return list(default)
    parts = raw.replace("\n", ",").split(",")
    return [p.strip() for p in parts if p.strip()]


@dataclass(slots=True)
class Config:
    token: str
    owner_id: int
    base: str
    site_key: str
    solver_base: str
    solver_create: str
    solver_result: str
    solver_balance: str
    default_keys: list[str]
    data_dir: Path
    workers: int
    otp_wait: int
    otp_resend_at: int
    solver_timeout: int
    solver_mode: str
    local_timeout: int
    local_headless: bool
    chrome_path: str
    max_age_min: int
    round_delay: int
    retry_ttl_min: int
    http_timeout: int
    port: int
    brightdata_key: str = DEFAULT_BRIGHTDATA_KEY
    brightdata_zone: str = DEFAULT_BRIGHTDATA_ZONE
    brightdata_country: str = DEFAULT_BRIGHTDATA_COUNTRY
    brightdata_mode: str = DEFAULT_BRIGHTDATA_MODE
    verbose: bool = False

    # ── derived paths ────────────────────────────────────────────────────
    @property
    def db_path(self) -> Path:
        return self.data_dir / "sable.db"

    @property
    def log_path(self) -> Path:
        return self.data_dir / "run.log"

    @property
    def claims_txt(self) -> Path:
        return self.data_dir / "claims.txt"

    @property
    def vouchers_txt(self) -> Path:
        return self.data_dir / "vouchers.txt"

    @classmethod
    def _data_dir(cls) -> Path:
        import shutil
        raw = _env("DATA_DIR") or _env("RAILWAY_VOLUME_MOUNT_PATH")
        candidates = [Path(raw)] if raw else [Path("/data"), Path("/app/data"), Path.cwd() / "data"]
        chosen = None
        for candidate in candidates:
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                probe = candidate / ".write-test"
                probe.write_text("ok")
                probe.unlink()
                chosen = candidate
                break
            except OSError:
                continue
        if chosen is None:
            chosen = Path.cwd() / "data"
            chosen.mkdir(parents=True, exist_ok=True)

        if chosen != Path.cwd() / "data" and not (chosen / "sable.db").exists():
            legacy = Path.cwd() / "data" / "sable.db"
            if legacy.exists():
                try:
                    shutil.copy2(legacy, chosen / "sable.db")
                except Exception:
                    pass
        print("[config] data_dir:", chosen, flush=True)
        return chosen

    @classmethod
    def load(cls) -> "Config":
        data_dir = cls._data_dir()
        solver_base = _env("SOLVER_BASE", DEFAULT_SOLVER).rstrip("/")
        return cls(
            token=_env("TELEGRAM_BOT_TOKEN", DEFAULT_TOKEN),
            owner_id=_int("OWNER_ID", DEFAULT_OWNER_ID),
            base=_env("WOOHOO_BASE", DEFAULT_BASE).rstrip("/"),
            site_key=_env("WOOHOO_SITEKEY", DEFAULT_SITEKEY),
            solver_base=solver_base,
            solver_create=solver_base + "/token/extension/createTask",
            solver_result=solver_base + "/token/extension/getTaskResult",
            solver_balance=solver_base + "/token/extension/getBalance",
            default_keys=_list("SOLVERCF_KEYS", DEFAULT_SOLVER_KEYS),
            data_dir=data_dir,
            workers=max(1, min(_int("WORKERS", DEFAULT_WORKERS), 500)),
            otp_wait=max(15, _int("OTP_WAIT", DEFAULT_OTP_WAIT)),
            otp_resend_at=max(0, _int("OTP_RESEND_AT", 0)),
            solver_timeout=max(15, _int("SOLVER_TIMEOUT", 45)),
            solver_mode=_env("SOLVER_MODE", "auto").lower() or "auto",
            local_timeout=max(10, _int("LOCAL_SOLVER_TIMEOUT", 20)),
            local_headless=_bool("LOCAL_SOLVER_HEADLESS", True),
            chrome_path=_env("CHROME_PATH"),
            max_age_min=max(5, _int("MAX_AGE_MIN", DEFAULT_MAX_AGE_MIN)),
            round_delay=max(0, _int("ROUND_DELAY", DEFAULT_ROUND_DELAY)),
            retry_ttl_min=max(0, _int("RETRY_TTL_MIN", 360)),
            http_timeout=max(5, _int("HTTP_TIMEOUT", 25)),
            port=_int("PORT", DEFAULT_PORT),
            brightdata_key=_env("BRIGHTDATA_API_KEY", DEFAULT_BRIGHTDATA_KEY),
            brightdata_zone=_env("BRIGHTDATA_ZONE", DEFAULT_BRIGHTDATA_ZONE),
            brightdata_country=_env("BRIGHTDATA_COUNTRY", DEFAULT_BRIGHTDATA_COUNTRY),
            brightdata_mode=_env("BRIGHTDATA_MODE", DEFAULT_BRIGHTDATA_MODE).lower(),
            verbose=_bool("VERBOSE", False),
        )


__all__ = ["Config"]
