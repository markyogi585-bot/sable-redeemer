"""Woohoo HTTP client with retries and clear error surface."""

from __future__ import annotations

import json
import time
from typing import Any

import requests

from .config import Config
from .crypto import sign, unwrap
from .utils import DEFAULT_UA


class ApiError(RuntimeError):
    pass


RETRY_STATUS = {429, 500, 502, 503, 504}


class WoohooClient:
    def __init__(self, cfg: Config, mobile: str | None = None):
        self.cfg = cfg
        self.mobile = mobile
        self.user_key: str | None = None
        self.data_key: str | None = None
        self.token: str | None = None
        self.http = requests.Session()
        self.http.verify = False
        self.http.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": DEFAULT_UA,
        })

    # ── plumbing ─────────────────────────────────────────────────────────
    def set_ua(self, ua: str) -> None:
        if ua:
            self.http.headers["User-Agent"] = ua

    def _auth(self) -> dict[str, str]:
        return {"Authorization": "Bearer {}".format(self.token)} if self.token else {}

    def _decode(self, resp: requests.Response) -> Any:
        if resp.status_code >= 400:
            text = resp.text[:300]
            try:
                text = json.dumps(unwrap(resp.json()))[:300]
            except (ValueError, TypeError):
                pass
            raise ApiError("HTTP {}: {}".format(resp.status_code, text))
        try:
            return unwrap(resp.json())
        except ValueError as exc:
            raise ApiError("non-json: {}".format(resp.text[:200])) from exc

    def _post(self, url: str, body: dict[str, Any], headers: dict[str, str] | None = None,
              attempts: int = 3) -> Any:
        last: Exception | None = None
        for i in range(attempts):
            try:
                resp = self.http.post(
                    url, json=body, headers=headers or {}, timeout=self.cfg.http_timeout
                )
                if resp.status_code in RETRY_STATUS and i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
                return self._decode(resp)
            except requests.RequestException as exc:
                last = exc
                if i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
        raise ApiError("network: {}".format(last))

    def _get(self, url: str, attempts: int = 3) -> Any:
        last: Exception | None = None
        for i in range(attempts):
            try:
                resp = self.http.get(
                    url, headers=self._auth(), timeout=self.cfg.http_timeout
                )
                if resp.status_code in RETRY_STATUS and i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
                return self._decode(resp)
            except requests.RequestException as exc:
                last = exc
                if i < attempts - 1:
                    time.sleep(0.8 * (i + 1))
                    continue
        raise ApiError("network: {}".format(last))

    def _signed(self, path: str, fields: dict[str, Any]) -> Any:
        if not (self.user_key and self.data_key):
            raise ApiError("client not registered")
        return self._post(
            self.cfg.base + path,
            {"data": sign(self.user_key, self.data_key, fields)},
            headers=self._auth(),
        )

    # ── api ──────────────────────────────────────────────────────────────
    def create_user(self) -> dict[str, Any]:
        body = self._post(self.cfg.base + "/api/users", {})
        self.user_key = body.get("userKey")
        self.data_key = body.get("dataKey")
        if not (self.user_key and self.data_key):
            raise ApiError("no userKey/dataKey in response")
        return body

    def send_otp(self, turnstile: str, resend: bool = False) -> Any:
        path = "/api/users/{}/{}".format(
            "resend-otp" if resend else "get-otp", self.user_key
        )
        return self._signed(path, {"mobile": self.mobile, "turnstileToken": turnstile})

    def verify_otp(self, otp: str) -> dict[str, Any]:
        body = self._signed(
            "/api/users/verify-otp/{}".format(self.user_key), {"otp": str(otp)}
        )
        self.token = body.get("accessToken") or body.get("token")
        if not self.token:
            raise ApiError("no accessToken in verify response")
        return body

    def reward_details(self) -> dict[str, Any]:
        return self._get("{}/api/users/reward-details/{}".format(self.cfg.base, self.user_key))

    def claim(self) -> Any:
        return self._signed("/api/users/claim/{}".format(self.user_key), {})


__all__ = ["WoohooClient", "ApiError"]
