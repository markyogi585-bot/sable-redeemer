"""Firebase panel reader.

Given a Realtime-Database URL, it discovers the root collection
(clients / devices / users ...), finds online devices, ranks their phone
numbers by confidence and recency, and can watch the SMS nodes for OTPs.

Everything here is read-only and defensive: a malformed node never raises,
it just yields nothing.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from .config import Config
from .logbus import LogBus
from .otp import OtpHit, extract_otp, rank_hits
from .utils import human_age, normalize_phone

ONLINE_FIELDS = ("status", "online", "isOnline", "connected", "active")
ONLINE_TRUE = {"true", "1", "online", "connected", "active", "yes"}
ROOT_KEYS = ("clients", "devices", "users", "Clients", "Devices", "client",
             "device", "phones", "mobiles", "accounts")
SMS_PATHS = ("messages", "sms", "inbox", "Sms", "SMS", "callLogs", "calls",
             "notifications", "receivedSms", "smsList", "msg", "Message")

PHONE_PATTERNS = (
    (re.compile(r"(?:phone|mobile|number|mob|no)[\s:]*(?:\+?91[\s-]?)?([6-9]\d{9})", re.I), 15),
    (re.compile(r"\b(?:\+91|91)?([6-9]\d{9})\b"), 10),
    (re.compile(r"[^0-9]([6-9]\d{9})[^0-9]"), 5),
)
BODY_FIELDS = ("body", "message", "text", "content", "msg", "sms", "description")


@dataclass(slots=True)
class Device:
    panel: str
    client_id: str
    phones: list[tuple[str, float]] = field(default_factory=list)
    age_min: float | None = None

    @property
    def best_phone(self) -> str | None:
        return self.phones[0][0] if self.phones else None


class PanelReader:
    def __init__(self, cfg: Config, log: LogBus):
        self.cfg = cfg
        self.log = log
        self._local = threading.local()
        self._root_cache: dict[str, tuple[str, float]] = {}
        self._root_lock = threading.Lock()
        self._sms_path_cache: dict[str, list[str]] = {}

    # ── plumbing ─────────────────────────────────────────────────────────
    def _session(self) -> requests.Session:
        sess = getattr(self._local, "sess", None)
        if sess is None:
            sess = requests.Session()
            sess.verify = False
            sess.headers.update({"Accept": "application/json"})
            self._local.sess = sess
        return sess

    def _get(self, url: str, timeout: float = 10.0) -> Any:
        try:
            resp = self._session().get(url, timeout=timeout)
            if resp.status_code != 200:
                return None
            return resp.json()
        except (requests.RequestException, ValueError):
            return None

    @staticmethod
    def label(panel: str) -> str:
        try:
            return panel.split("//", 1)[1].split(".", 1)[0][:22]
        except IndexError:
            return panel[:22]

    # ── discovery ────────────────────────────────────────────────────────
    def discover_root(self, panel: str) -> tuple[str | None, dict[str, Any] | None]:
        with self._root_lock:
            cached = self._root_cache.get(panel)
        if cached and time.time() - cached[1] < 120:
            key = cached[0]
            data = self._get("{}{}.json".format(panel, key), timeout=12)
            if isinstance(data, dict) and data:
                return key, data

        for key in ROOT_KEYS:
            data = self._get("{}{}.json".format(panel, key), timeout=12)
            if isinstance(data, dict) and data:
                with self._root_lock:
                    self._root_cache[panel] = (key, time.time())
                return key, data
        return None, None

    # ── device helpers ───────────────────────────────────────────────────
    @staticmethod
    def _is_online(dev: dict[str, Any]) -> bool:
        for name in ONLINE_FIELDS:
            value = dev.get(name)
            if value is None:
                continue
            if isinstance(value, bool):
                return value
            if isinstance(value, int):
                return value == 1
            if str(value).strip().lower() in ONLINE_TRUE:
                return True
        return False

    @staticmethod
    def _phone_from_fields(dev: dict[str, Any]) -> str | None:
        sims = dev.get("sims", [])
        if isinstance(sims, dict):
            sims = list(sims.values())
        if isinstance(sims, list):
            for sim in sims[:3]:
                if isinstance(sim, dict):
                    for name in ("phoneNumber", "phone", "number", "mobNo", "mob"):
                        phone = normalize_phone(sim.get(name))
                        if phone:
                            return phone
        for name in ("mobNo", "mob", "phoneNumber", "phone", "number", "mobile"):
            phone = normalize_phone(dev.get(name))
            if phone:
                return phone
        return None

    @staticmethod
    def _phones_from_messages(messages: Any, top_n: int = 10) -> list[tuple[str, float]]:
        counts: dict[str, float] = {}
        items = messages.values() if isinstance(messages, dict) else (
            messages if isinstance(messages, list) else []
        )
        for msg in items:
            if not isinstance(msg, dict):
                continue
            text = ""
            for name in BODY_FIELDS:
                if msg.get(name):
                    text = str(msg[name])
                    break
            if not text:
                continue
            for pattern, weight in PHONE_PATTERNS:
                for match in pattern.findall(text):
                    phone = normalize_phone(match)
                    if phone:
                        counts[phone] = counts.get(phone, 0.0) + weight
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
        return [(phone, min(score, 60.0)) for phone, score in ranked]

    @staticmethod
    def _message_timestamp(msg: dict[str, Any]) -> float:
        for name in ("timestamp", "date", "time", "receivedAt", "createdAt",
                     "received_at", "ts", "sentAt"):
            value = msg.get(name)
            if value is None:
                continue
            if isinstance(value, (int, float)):
                return float(value) / (1000.0 if float(value) > 1e11 else 1.0)
            try:
                return float(str(value))
            except ValueError:
                continue
        return 0.0

    def recency_minutes(self, panel: str, client_id: str) -> float | None:
        data = self._get("{}messages/{}.json?shallow=true".format(panel, client_id), timeout=6)
        if not isinstance(data, dict) or not data:
            return None
        numeric = [int(k) for k in data if str(k).isdigit()]
        if not numeric:
            return None
        return (time.time() * 1000 - max(numeric)) / 60000.0

    # ── public ───────────────────────────────────────────────────────────
    def devices(self, panel: str, max_age_min: int | None = None) -> list[Device]:
        max_age = max_age_min or self.cfg.max_age_min
        root_key, raw = self.discover_root(panel)
        if not raw:
            self.log.warn("{}: no root collection".format(self.label(panel)))
            return []

        devices = {cid: dev for cid, dev in raw.items() if isinstance(dev, dict)}
        online = {cid: dev for cid, dev in devices.items() if self._is_online(dev)}
        if not online:
            online = devices
        self.log.info("{}: {}/{} online [{}]".format(
            self.label(panel), len(online), len(devices), root_key))
        if not online:
            return []

        candidates = online

        # Stage 1: recency check (used for sorting newest-first, never drops active devices)
        live: dict[str, tuple[dict[str, Any], float | None]] = {}
        live_lock = threading.Lock()

        def check(item: tuple[str, dict[str, Any]]) -> None:
            cid, dev = item
            age = self.recency_minutes(panel, cid)
            with live_lock:
                live[cid] = (dev, age)

        self._parallel(check, list(candidates.items()), workers=64)

        # Stage 2: phone extraction, parallel (fields + client_id + SMS)
        out: list[Device] = []
        out_lock = threading.Lock()

        def collect(item: tuple[str, tuple[dict[str, Any], float | None]]) -> None:
            cid, (dev, age) = item
            phones: list[tuple[str, float]] = []
            cid_phone = normalize_phone(cid)
            if cid_phone:
                phones.append((cid_phone, 100.0))
            direct = self._phone_from_fields(dev)
            if direct and all(direct != p for p, _ in phones):
                phones.append((direct, 100.0))
            for v in dev.values():
                if isinstance(v, (str, int)):
                    p = normalize_phone(v)
                    if p and all(p != existing for existing, _ in phones):
                        phones.append((p, 90.0))
                elif isinstance(v, dict):
                    for subv in v.values():
                        if isinstance(subv, (str, int)):
                            p = normalize_phone(subv)
                            if p and all(p != existing for existing, _ in phones):
                                phones.append((p, 85.0))
            for path in ("messages", "sms", "inbox"):
                try:
                    messages = self._get('{}{}/{}.json?orderBy="$key"&limitToLast=40'.format(panel, path, cid), timeout=6)
                    if isinstance(messages, dict):
                        for phone, score in self._phones_from_messages(messages):
                            if all(phone != p for p, _ in phones):
                                phones.append((phone, score))
                        break
                except Exception:
                    pass
            if not phones:
                return
            phones.sort(key=lambda kv: kv[1], reverse=True)
            with out_lock:
                out.append(Device(panel=panel, client_id=cid, phones=phones, age_min=age))

        self._parallel(collect, list(live.items()), workers=64)
        out.sort(key=lambda d: (d.age_min if d.age_min is not None else 1e9))
        total_phones = sum(len(d.phones) for d in out)
        self.log.info("{}: {} devices / {} numbers".format(
            self.label(panel), len(out), total_phones))
        return out

    def inspect(self, panel: str) -> dict[str, Any]:
        """Fast honest snapshot of a panel."""
        started = time.time()
        result: dict[str, Any] = {
            "panel": panel, "label": self.label(panel), "ok": False,
            "error": "", "root": None, "devices": 0, "online": 0,
            "fresh": 0, "phones": 0, "newest_min": None, "elapsed": 0.0,
        }
        root_key, raw = self.discover_root(panel)
        result["root"] = root_key
        if not raw:
            result["error"] = "no readable root (rules/auth?)"
            result["elapsed"] = round(time.time() - started, 2)
            return result

        devices = {cid: dev for cid, dev in raw.items() if isinstance(dev, dict)}
        online = {cid: dev for cid, dev in devices.items() if self._is_online(dev)}
        if not online:
            online = devices

        phones: set[str] = set()
        for cid, dev in online.items():
            cid_p = normalize_phone(cid)
            if cid_p:
                phones.add(cid_p)
            direct = self._phone_from_fields(dev)
            if direct:
                phones.add(direct)
            for v in dev.values():
                if isinstance(v, (str, int)):
                    p = normalize_phone(v)
                    if p:
                        phones.add(p)
                elif isinstance(v, dict):
                    for subv in v.values():
                        if isinstance(subv, (str, int)):
                            p = normalize_phone(subv)
                            if p:
                                phones.add(p)

        result.update({
            "ok": True,
            "devices": len(devices),
            "online": len(online),
            "fresh": len(online),
            "phones": len(phones),
            "newest_min": None,
            "elapsed": round(time.time() - started, 2),
        })
        return result

    def _message_index(self, panel: str) -> set[str]:
        data = self._get("{}messages.json?shallow=true".format(panel), timeout=10)
        if isinstance(data, dict):
            return set(data.keys())
        return set()

    def _parallel(self, fn, items: list[Any], workers: int = 32) -> None:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if not items:
            return
        with ThreadPoolExecutor(max_workers=min(workers, max(1, len(items)))) as pool:
            futures = [pool.submit(fn, item) for item in items]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception:
                    pass

    # ── OTP watching ─────────────────────────────────────────────────────
    def _active_sms_paths(self, panel: str) -> tuple[str, ...]:
        with self._root_lock:
            cached = self._sms_path_cache.get(panel)
        if cached:
            return tuple(cached)
        return SMS_PATHS

    def snapshot(self, panel: str, client_id: str) -> set[str]:
        keys: set[str] = set()
        found_paths: list[str] = []
        for path in self._active_sms_paths(panel):
            data = self._get(
                "{}{}/{}.json?shallow=true".format(panel, path, client_id), timeout=5
            )
            if isinstance(data, dict):
                keys.update(data.keys())
                found_paths.append(path)
        if found_paths:
            with self._root_lock:
                self._sms_path_cache[panel] = found_paths
        return keys

    def scan_new(self, panel: str, client_id: str, before: set[str]) -> list[OtpHit]:
        hits: list[OtpHit] = []
        seen: set[str] = set()
        for path in self._active_sms_paths(panel):
            data = self._get(
                '{}{}/{}.json?orderBy="$key"&limitToLast=40'.format(
                    panel, path, client_id), timeout=6
            )
            if not isinstance(data, dict):
                continue
            for key, msg in data.items():
                if key in before or not isinstance(msg, dict):
                    continue
                body = ""
                for name in BODY_FIELDS:
                    if msg.get(name):
                        body = str(msg[name])
                        break
                code = extract_otp(body)
                if not code or code in seen:
                    continue
                seen.add(code)
                order = int(str(key).lstrip("-")) if str(key).lstrip("-").isdigit() else 0
                hits.append(OtpHit(code=code, body=body,
                                   ts=self._message_timestamp(msg), order=order))
        return rank_hits(hits)


__all__ = ["PanelReader", "Device", "SMS_PATHS"]
