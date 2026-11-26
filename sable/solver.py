"""Turnstile solver pool: balance-aware key selection, failover, cooldowns."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from .config import Config
from .local_solver import LocalSolverError, LocalTurnstileSolver
from .store import Store
from .utils import DEFAULT_UA


class SolverError(RuntimeError):
    pass


@dataclass
class KeyState:
    key: str
    balance: float = -1.0
    checked_at: float = 0.0
    fails: int = 0
    cooldown_until: float = 0.0
    solves: int = 0
    last_error: str = ""

    def usable(self) -> bool:
        return time.time() >= self.cooldown_until

    def healthy_balance(self) -> bool:
        return self.balance != 0


class SolverPool:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self._lock = threading.Lock()
        self._states: dict[str, KeyState] = {}
        self._rr = 0
        self._session = requests.Session()
        self._session.verify = False
        self.last_mode = "idle"
        self.last_error = ""
        self.local = LocalTurnstileSolver(
            headless=cfg.local_headless,
            timeout=cfg.local_timeout,
            chrome_path=cfg.chrome_path or None,
        )
        self._sync_keys()

    # ── key management ───────────────────────────────────────────────────
    def _sync_keys(self) -> None:
        keys = self.keys()
        with self._lock:
            for key in keys:
                self._states.setdefault(key, KeyState(key=key))
            for key in list(self._states):
                if key not in keys:
                    self._states.pop(key, None)

    def keys(self) -> list[str]:
        settings = self.store.get_settings()
        keys = [k for k in settings.get("solver_keys", []) if k]
        return keys or list(self.cfg.default_keys)

    def add_keys(self, new_keys: list[str]) -> int:
        settings = self.store.get_settings()
        current = list(settings.get("solver_keys", []))
        added = 0
        for key in new_keys:
            key = key.strip()
            if len(key) < 8 or key in current:
                continue
            current.append(key)
            added += 1
        settings["solver_keys"] = current
        self.store.save_settings(settings)
        self._sync_keys()
        return added

    def remove_key(self, index: int) -> str | None:
        settings = self.store.get_settings()
        current = list(settings.get("solver_keys", []))
        if not 0 <= index < len(current):
            return None
        removed = current.pop(index)
        settings["solver_keys"] = current
        self.store.save_settings(settings)
        self._sync_keys()
        return removed

    def reset_keys(self) -> None:
        self.store.update_settings(solver_keys=list(self.cfg.default_keys))
        self._sync_keys()

    def states(self) -> list[KeyState]:
        self._sync_keys()
        with self._lock:
            return [self._states[k] for k in self.keys() if k in self._states]

    # ── balance ──────────────────────────────────────────────────────────
    def refresh_balance(self, key: str, force: bool = False) -> float:
        with self._lock:
            state = self._states.get(key)
        if state and not force and state.checked_at and time.time() - state.checked_at < 60:
            return state.balance
        balance = -1.0
        try:
            resp = self._session.post(
                self.cfg.solver_balance, json={"clientKey": key}, timeout=15
            ).json()
            balance = float(resp.get("balance") or 0)
        except (requests.RequestException, ValueError, TypeError):
            balance = -1.0
        with self._lock:
            state = self._states.setdefault(key, KeyState(key=key))
            state.balance = balance
            state.checked_at = time.time()
        return balance

    def refresh_all(self) -> list[KeyState]:
        for key in self.keys():
            self.refresh_balance(key, force=True)
        return self.states()

    # ── selection ────────────────────────────────────────────────────────
    def _candidates(self) -> list[KeyState]:
        self._sync_keys()
        with self._lock:
            states = [self._states[k] for k in self.keys() if k in self._states]
        if not states:
            return []
        now = time.time()
        ready = [s for s in states if s.cooldown_until <= now]
        pool = ready or states
        pool.sort(key=lambda s: (s.balance <= 0 and s.balance != -1, -s.balance, s.fails))
        return pool

    def _pick(self) -> KeyState:
        pool = self._candidates()
        if not pool:
            raise SolverError("no solver keys configured")
        with self._lock:
            start = self._rr % len(pool)
            self._rr += 1
        for offset in range(len(pool)):
            state = pool[(start + offset) % len(pool)]
            balance = self.refresh_balance(state.key)
            if balance != 0:
                return state
        return pool[start % len(pool)]

    def _mark_fail(self, state: KeyState, reason: str) -> None:
        with self._lock:
            state.fails += 1
            state.last_error = reason[:200]
            if state.fails >= 2:
                state.cooldown_until = time.time() + min(120, 20 * state.fails)

    def _mark_ok(self, state: KeyState) -> None:
        with self._lock:
            state.solves += 1
            state.fails = 0
            state.last_error = ""

    # ── solver status ────────────────────────────────────────────────────
    def local_ready(self) -> tuple[bool, str]:
        ready = self.local.available()
        return ready, self.local.reason

    @property
    def mode(self) -> str:
        return self.cfg.solver_mode

    # ── solve ────────────────────────────────────────────────────────────
    def solve_turnstile(self) -> dict[str, str]:
        mode = self.cfg.solver_mode
        if mode == "local":
            try:
                result = self.local.solve(self.cfg.base + "/", self.cfg.site_key)
                self.last_mode, self.last_error = "local", ""
                return result
            except LocalSolverError as exc:
                self.last_error = str(exc)
                raise SolverError("local solver: {}".format(exc)) from exc

        errors: list[str] = []
        if self.keys():
            for _ in range(max(2, len(self.keys()))):
                state = self._pick()
                try:
                    return self._solve_with(state)
                except SolverError as exc:
                    errors.append(str(exc))
                    self._mark_fail(state, str(exc))
                    continue

        if mode == "auto":
            try:
                result = self.local.solve(self.cfg.base + "/", self.cfg.site_key)
                self.last_mode, self.last_error = "local", ""
                return result
            except LocalSolverError as exc:
                errors.append("local: {}".format(exc))

        detail = "; ".join(errors[-3:]) or "solver exhausted"
        self.last_error = detail
        raise SolverError(detail)

    def _solve_with(self, state: KeyState) -> dict[str, str]:
        task = {
            "type": "TurnstileTask",
            "websiteUrl": self.cfg.base + "/",
            "websiteKey": self.cfg.site_key,
        }
        try:
            created = self._session.post(
                self.cfg.solver_create,
                json={"clientKey": state.key, "task": task},
                timeout=25,
            ).json()
        except (requests.RequestException, ValueError) as exc:
            raise SolverError("create: {}".format(exc)) from exc

        if created.get("errorId") == 1:
            raise SolverError(str(created.get("errorDescription") or created)[:150])
        task_id = created.get("taskId")
        if not task_id:
            raise SolverError("no taskId in create response")

        deadline = time.time() + self.cfg.solver_timeout
        while time.time() < deadline:
            time.sleep(1.2)
            try:
                res = self._session.post(
                    self.cfg.solver_result,
                    json={"clientKey": state.key, "taskId": task_id},
                    timeout=20,
                ).json()
            except (requests.RequestException, ValueError):
                continue
            status = res.get("status")
            if status == "ready":
                solution = res.get("solution") or {}
                token = solution.get("token")
                if not token:
                    raise SolverError("empty turnstile token")
                self._mark_ok(state)
                self.last_mode = "external"
                return {"token": token, "ua": solution.get("userAgent") or DEFAULT_UA}
            if status in ("failed", "expired"):
                raise SolverError("task {}".format(status))
        raise SolverError("timeout after {}s".format(self.cfg.solver_timeout))


__all__ = ["SolverPool", "SolverError", "KeyState"]
