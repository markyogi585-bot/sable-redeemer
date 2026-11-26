"""SQLite persistence: vouchers, attempts, device cache, settings.

Everything that must survive a redeploy lives here. WAL is on so the
telegram thread and the scan threads can read/write concurrently without
"database is locked" surprises.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

DEFAULT_SETTINGS: dict[str, Any] = {
    "panels": [],
    "solver_keys": [],
    "workers": 100,
    "otp_wait": 35,
    "max_age_min": 90,
    "round_delay": 0,
    "retry_ttl_min": 360,
}

TERMINAL_STATUS = {"claimed", "registered"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS vouchers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    mobile     TEXT NOT NULL,
    user_key   TEXT,
    code       TEXT,
    balance    TEXT,
    link       TEXT,
    panel      TEXT,
    raw        TEXT,
    details    TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_vouchers_mobile ON vouchers(mobile);
CREATE INDEX IF NOT EXISTS idx_vouchers_created ON vouchers(created_at DESC);

CREATE TABLE IF NOT EXISTS attempts (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    mobile  TEXT NOT NULL,
    panel   TEXT,
    status  TEXT NOT NULL,
    note    TEXT,
    ts      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attempts_mobile ON attempts(mobile, ts DESC);

CREATE TABLE IF NOT EXISTS devices (
    panel     TEXT NOT NULL,
    client_id TEXT NOT NULL,
    phone     TEXT NOT NULL,
    score     REAL DEFAULT 0,
    age_min   REAL,
    seen_at   REAL NOT NULL,
    PRIMARY KEY (panel, client_id, phone)
);
CREATE INDEX IF NOT EXISTS idx_devices_panel ON devices(panel);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    chat_id    INTEGER PRIMARY KEY,
    username   TEXT,
    first_seen REAL NOT NULL,
    last_seen  REAL NOT NULL,
    messages   INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    level TEXT NOT NULL,
    msg   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);

CREATE TABLE IF NOT EXISTS amazon_accounts (
    phone      TEXT PRIMARY KEY,
    password   TEXT,
    name       TEXT,
    email      TEXT,
    status     TEXT NOT NULL DEFAULT 'free',
    vouchers   INTEGER DEFAULT 0,
    last_used  REAL,
    note       TEXT
);

CREATE TABLE IF NOT EXISTS redemptions (
    code          TEXT PRIMARY KEY,
    mobile        TEXT,
    amazon_phone  TEXT,
    gplay_target  TEXT,
    amount        TEXT,
    status        TEXT NOT NULL,
    balance       TEXT,
    note          TEXT,
    ts            REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_redemptions_ts ON redemptions(ts DESC);
"""

# a voucher counts as burned only once Amazon accepted the code
REDEEM_TERMINAL = {"redeemed", "converted"}


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init()

    # ── connection ───────────────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA busy_timeout=30000")
            self._local.con = con
        return con

    def _init(self) -> None:
        with self._conn() as con:
            con.executescript(SCHEMA)
        self._init_settings()

    # ── settings (kv json) ───────────────────────────────────────────────
    def _init_settings(self) -> None:
        current = self.get_settings()
        for key, default in DEFAULT_SETTINGS.items():
            if key not in current:
                current[key] = default
        self.save_settings(current)

    def get_settings(self) -> dict[str, Any]:
        con = self._conn()
        row = con.execute("SELECT v FROM kv WHERE k='settings'").fetchone()
        data: dict[str, Any] = {}
        if row:
            try:
                data = json.loads(row["v"])
            except (ValueError, TypeError):
                data = {}
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return merged

    def save_settings(self, settings: dict[str, Any]) -> None:
        payload = json.dumps({k: settings[k] for k in DEFAULT_SETTINGS if k in settings})
        with self._conn() as con:
            con.execute(
                "INSERT INTO kv (k, v) VALUES ('settings', ?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (payload,),
            )

    def update_settings(self, **patch: Any) -> dict[str, Any]:
        settings = self.get_settings()
        settings.update({k: v for k, v in patch.items() if k in DEFAULT_SETTINGS})
        self.save_settings(settings)
        return settings

    # ── vouchers ─────────────────────────────────────────────────────────
    def add_voucher(self, mobile: str, user_key: str, code: str, balance: str,
                    link: str, panel: str, raw: Any, details: Any) -> bool:
        try:
            with self._conn() as con:
                con.execute(
                    "INSERT INTO vouchers (mobile,user_key,code,balance,link,panel,raw,"
                    "details,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (mobile, str(user_key or ""), code or "", balance or "", link or "",
                     panel or "", json.dumps(raw, ensure_ascii=False)[:20000],
                     json.dumps(details, ensure_ascii=False)[:8000],
                     time.strftime("%Y-%m-%d %H:%M:%S")),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def import_voucher(self, mobile: str, code: str, balance: str, link: str,
                       panel: str = "legacy", created_at: str = "") -> bool:
        """Insert a historical claim; skips if that number is already stored."""
        try:
            with self._conn() as con:
                con.execute(
                    "INSERT INTO vouchers (mobile,user_key,code,balance,link,panel,raw,"
                    "details,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (mobile, "", code or "", balance or "", link or "", panel or "legacy",
                     "", "", created_at or time.strftime("%Y-%m-%d %H:%M:%S")),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def voucher_exists(self, mobile: str) -> bool:
        row = self._conn().execute(
            "SELECT 1 FROM vouchers WHERE mobile=? LIMIT 1", (mobile,)
        ).fetchone()
        return bool(row)

    def recent_vouchers(self, limit: int = 15, offset: int = 0) -> list[sqlite3.Row]:
        return list(self._conn().execute(
            "SELECT mobile,code,balance,link,panel,created_at FROM vouchers "
            "ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall())

    def search_vouchers(self, needle: str, limit: int = 20) -> list[sqlite3.Row]:
        like = "%{}%".format(needle)
        return list(self._conn().execute(
            "SELECT mobile,code,balance,link,panel,created_at FROM vouchers "
            "WHERE mobile LIKE ? OR code LIKE ? ORDER BY id DESC LIMIT ?",
            (like, like, limit),
        ).fetchall())

    def count_vouchers(self) -> int:
        row = self._conn().execute("SELECT COUNT(*) AS c FROM vouchers").fetchone()
        return int(row["c"])

    def total_balance(self) -> float:
        rows = self._conn().execute(
            "SELECT balance FROM vouchers WHERE balance != ''"
        ).fetchall()
        total = 0.0
        for row in rows:
            digits = "".join(ch for ch in str(row["balance"]) if ch.isdigit() or ch == ".")
            try:
                total += float(digits)
            except ValueError:
                continue
        return total

    def export_rows(self) -> list[sqlite3.Row]:
        return list(self._conn().execute(
            "SELECT mobile,code,balance,link,panel,created_at FROM vouchers ORDER BY id"
        ).fetchall())

    # ── attempts ─────────────────────────────────────────────────────────
    def record_attempt(self, mobile: str, panel: str, status: str, note: str = "") -> None:
        with self._conn() as con:
            con.execute(
                "INSERT INTO attempts (mobile,panel,status,note,ts) VALUES (?,?,?,?,?)",
                (mobile, panel or "", status, note[:400], time.time()),
            )

    def last_attempt(self, mobile: str) -> sqlite3.Row | None:
        return self._conn().execute(
            "SELECT status,ts,note FROM attempts WHERE mobile=? ORDER BY ts DESC LIMIT 1",
            (mobile,),
        ).fetchone()

    def should_skip(self, mobile: str, ttl_min: int) -> str | None:
        """Return a reason string when this number is not worth touching."""
        if self.voucher_exists(mobile):
            return "already claimed (db)"
        last = self.last_attempt(mobile)
        if not last:
            return None
        if last["status"] in TERMINAL_STATUS:
            return "terminal: {}".format(last["status"])
        if ttl_min <= 0:
            return None
        age_min = (time.time() - float(last["ts"])) / 60.0
        if age_min < ttl_min:
            return "recent fail ({:.0f}m ago: {})".format(age_min, last["status"])
        return None

    def attempts_count(self, status: str | None = None) -> int:
        if status:
            row = self._conn().execute(
                "SELECT COUNT(*) AS c FROM attempts WHERE status=?", (status,)
            ).fetchone()
        else:
            row = self._conn().execute("SELECT COUNT(*) AS c FROM attempts").fetchone()
        return int(row["c"])

    def status_breakdown(self) -> dict[str, int]:
        rows = self._conn().execute(
            "SELECT status, COUNT(*) AS c FROM attempts GROUP BY status"
        ).fetchall()
        return {row["status"]: int(row["c"]) for row in rows}

    # ── device cache ─────────────────────────────────────────────────────
    def remember_devices(self, panel: str, devices: Iterable[tuple[str, str, float, float]]) -> None:
        now = time.time()
        with self._conn() as con:
            con.executemany(
                "INSERT INTO devices (panel,client_id,phone,score,age_min,seen_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(panel,client_id,phone) DO UPDATE SET "
                "score=excluded.score, age_min=excluded.age_min, seen_at=excluded.seen_at",
                [(panel, cid, phone, score, age, now) for cid, phone, score, age in devices],
            )

    def cached_phones(self, panel: str, max_age_min: float) -> list[tuple[str, float]]:
        cutoff = time.time() - max_age_min * 60
        rows = self._conn().execute(
            "SELECT phone, MAX(score) AS s FROM devices WHERE panel=? AND seen_at>=? "
            "GROUP BY phone ORDER BY s DESC", (panel, cutoff),
        ).fetchall()
        return [(row["phone"], float(row["s"] or 0)) for row in rows]

    def panel_stats(self) -> dict[str, dict[str, Any]]:
        rows = self._conn().execute(
            "SELECT panel, COUNT(DISTINCT phone) AS phones, MAX(seen_at) AS last_seen "
            "FROM devices GROUP BY panel"
        ).fetchall()
        return {
            row["panel"]: {"phones": int(row["phones"]), "last_seen": float(row["last_seen"] or 0)}
            for row in rows
        }

    # ── amazon accounts ──────────────────────────────────────────────────
    def add_amazon_account(self, phone: str, password: str = "", name: str = "",
                           email: str = "") -> bool:
        try:
            with self._conn() as con:
                con.execute(
                    "INSERT INTO amazon_accounts (phone,password,name,email,status) "
                    "VALUES (?,?,?,?, 'free') ON CONFLICT(phone) DO UPDATE SET "
                    "password=excluded.password, name=excluded.name, email=excluded.email",
                    (phone, password or "", name or "", email or ""),
                )
            return True
        except sqlite3.Error:
            return False

    def amazon_account(self, phone: str) -> sqlite3.Row | None:
        return self._conn().execute(
            "SELECT phone,password,name,email,status,vouchers,last_used,note "
            "FROM amazon_accounts WHERE phone=?", (phone,)
        ).fetchone()

    def free_amazon_account(self) -> sqlite3.Row | None:
        return self._conn().execute(
            "SELECT phone,password,name,email,status,vouchers,last_used,note "
            "FROM amazon_accounts WHERE status='free' ORDER BY last_used IS NULL DESC, "
            "last_used ASC LIMIT 1"
        ).fetchone()

    def amazon_accounts(self) -> list[sqlite3.Row]:
        return list(self._conn().execute(
            "SELECT phone,status,vouchers,last_used,note FROM amazon_accounts "
            "ORDER BY status, last_used DESC"
        ).fetchall())

    def remove_amazon_account(self, phone: str) -> bool:
        with self._conn() as con:
            cur = con.execute("DELETE FROM amazon_accounts WHERE phone=?", (phone,))
        return cur.rowcount > 0

    def retire_amazon_account(self, phone: str, note: str = "") -> None:
        """One voucher per account — after a successful redeem the account is done."""
        with self._conn() as con:
            con.execute(
                "UPDATE amazon_accounts SET status='used', vouchers=vouchers+1, "
                "last_used=?, note=? WHERE phone=?",
                (time.time(), note[:400], phone),
            )

    def block_amazon_account(self, phone: str, note: str = "") -> None:
        with self._conn() as con:
            con.execute(
                "UPDATE amazon_accounts SET status='blocked', last_used=?, note=? "
                "WHERE phone=?", (time.time(), note[:400], phone),
            )

    # ── redemptions ──────────────────────────────────────────────────────
    def record_redemption(self, code: str, mobile: str, amazon_phone: str,
                          gplay: str, amount: str, status: str,
                          balance: str = "", note: str = "") -> None:
        with self._conn() as con:
            con.execute(
                "INSERT INTO redemptions (code,mobile,amazon_phone,gplay_target,amount,"
                "status,balance,note,ts) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(code) DO UPDATE SET amazon_phone=excluded.amazon_phone, "
                "gplay_target=excluded.gplay_target, amount=excluded.amount, "
                "status=excluded.status, balance=excluded.balance, "
                "note=excluded.note, ts=excluded.ts",
                (code, mobile or "", amazon_phone or "", gplay or "", amount or "",
                 status, balance or "", note[:600], time.time()),
            )

    def redemption(self, code: str) -> sqlite3.Row | None:
        return self._conn().execute(
            "SELECT code,amazon_phone,gplay_target,amount,status,balance,note,ts "
            "FROM redemptions WHERE code=?", (code,)
        ).fetchone()

    def voucher_used(self, code: str) -> bool:
        row = self.redemption(code)
        return bool(row and row["status"] in REDEEM_TERMINAL)

    def unused_vouchers(self, limit: int = 50) -> list[sqlite3.Row]:
        return list(self._conn().execute(
            "SELECT v.mobile,v.code,v.balance,v.link,v.created_at FROM vouchers v "
            "LEFT JOIN redemptions r ON r.code = v.code "
            "WHERE v.code != '' AND (r.status IS NULL OR r.status NOT IN "
            "('redeemed','converted')) ORDER BY v.id DESC LIMIT ?", (limit,)
        ).fetchall())

    def voucher_by_code(self, code: str) -> sqlite3.Row | None:
        return self._conn().execute(
            "SELECT mobile,code,balance,link,created_at FROM vouchers WHERE code=? LIMIT 1",
            (code,),
        ).fetchone()

    def redemption_counts(self) -> dict[str, int]:
        rows = self._conn().execute(
            "SELECT status, COUNT(*) AS c FROM redemptions GROUP BY status"
        ).fetchall()
        return {row["status"]: int(row["c"]) for row in rows}

    # ── users / broadcast ────────────────────────────────────────────────
    def touch_user(self, chat_id: int, username: str = "") -> None:
        now = time.time()
        try:
            with self._conn() as con:
                con.execute(
                    "INSERT INTO users (chat_id,username,first_seen,last_seen,messages) "
                    "VALUES (?,?,?,?,1) ON CONFLICT(chat_id) DO UPDATE SET "
                    "username=excluded.username, last_seen=excluded.last_seen, "
                    "messages=messages+1",
                    (int(chat_id), username or "", now, now),
                )
        except sqlite3.Error:
            pass

    def all_users(self) -> list[int]:
        rows = self._conn().execute(
            "SELECT chat_id FROM users ORDER BY last_seen DESC"
        ).fetchall()
        return [int(row["chat_id"]) for row in rows]

    def user_count(self) -> int:
        row = self._conn().execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"])

    # ── events ───────────────────────────────────────────────────────────
    def add_event(self, level: str, msg: str) -> None:
        try:
            with self._conn() as con:
                con.execute(
                    "INSERT INTO events (ts,level,msg) VALUES (?,?,?)",
                    (time.time(), level, msg[:1000]),
                )
                con.execute(
                    "DELETE FROM events WHERE id < (SELECT MAX(id) - 2000 FROM events)"
                )
        except sqlite3.Error:
            pass

    def recent_events(self, limit: int = 20) -> list[sqlite3.Row]:
        return list(self._conn().execute(
            "SELECT ts,level,msg FROM events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall())

    def close(self) -> None:
        con = getattr(self._local, "con", None)
        if con is not None:
            con.close()
            self._local.con = None


__all__ = ["Store", "DEFAULT_SETTINGS", "TERMINAL_STATUS", "REDEEM_TERMINAL"]
