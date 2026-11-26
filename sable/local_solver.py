"""Local Cloudflare Turnstile solver — no third-party keys.

Runs a real Chromium through Playwright, renders the widget with the target
site key, and waits for the token. One browser + context is kept warm and
reused, so a solve is a page load, not a cold start.

If Playwright or Chromium is missing, `available()` says so — honestly —
and the solver pool falls back to whatever external keys are configured.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
)

STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-IN', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
window.chrome = { runtime: {} };
"""

LOAD_SCRIPT = """
() => new Promise((resolve) => {
  if (window.turnstile) return resolve(true);
  const s = document.createElement('script');
  s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  s.onload = () => resolve(true);
  s.onerror = () => resolve(false);
  document.head.appendChild(s);
  setTimeout(() => resolve(!!window.turnstile), 20000);
});
"""

SHELL_HTML = """
<html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body><div id="sable-ts-host" style="width:320px;height:80px"></div></body></html>
"""

RENDER_JS = """
(sitekey) => {
  if (!window.turnstile) return false;
  let host = document.getElementById('sable-ts-host');
  if (!host) {
    host = document.createElement('div');
    host.id = 'sable-ts-host';
    host.style.cssText = 'position:fixed;left:-9999px;top:0;';
    document.body.appendChild(host);
  }
  window.__sable_token = '';
  try {
    window.turnstile.render('#sable-ts-host', {
      sitekey: sitekey,
      callback: (token) => { window.__sable_token = token; },
      'error-callback': () => { window.__sable_error = 'widget error'; },
      'timeout-callback': () => { window.__sable_error = 'widget timeout'; }
    });
  } catch (e) {
    window.__sable_error = String(e);
    return false;
  }
  return true;
}
"""

READ_JS = """
() => {
  if (window.__sable_token) return window.__sable_token;
  const input = document.querySelector('[name="cf-turnstile-response"]');
  if (input && input.value) return input.value;
  const area = document.querySelector('textarea[name="cf-turnstile-response"]');
  if (area && area.value) return area.value;
  return window.__sable_error ? ('ERR:' + window.__sable_error) : '';
}
"""


class LocalSolverError(RuntimeError):
    pass


class LocalTurnstileSolver:
    def __init__(self, headless: bool = True, timeout: int = 20,
                 chrome_path: str | None = None, lanes: int = 1):
        self.headless = headless
        self.timeout = timeout
        self.chrome_path = chrome_path or None
        self.lanes = max(1, min(lanes, 8))
        self._lock = threading.Lock()
        self._queue: queue.Queue[tuple[str, str, threading.Event, dict[str, Any]]] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._checked: bool | None = None
        self._reason = ""

    # ── availability ─────────────────────────────────────────────────────
    def available(self, refresh: bool = False) -> bool:
        if self._checked is not None and not refresh:
            return self._checked
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError:
            self._checked, self._reason = False, "playwright not installed"
            return False
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                path = self.chrome_path or pw.chromium.executable_path
                if not path:
                    self._checked, self._reason = False, "chromium binary missing"
                    return False
                import os

                if not os.path.exists(path):
                    self._checked, self._reason = False, "chromium not downloaded"
                    return False
            self._checked, self._reason = True, "ready"
        except Exception as exc:  # noqa: BLE001
            self._checked, self._reason = False, "probe failed: {}".format(str(exc)[:120])
        return bool(self._checked)

    @property
    def reason(self) -> str:
        if self._checked is None:
            self.available()
        return self._reason

    # ── browser lifecycle ────────────────────────────────────────────────
    def _ensure_lanes(self) -> None:
        with self._lock:
            if self._threads:
                return
            self._stop.clear()
            for idx in range(self.lanes):
                t = threading.Thread(
                    target=self._lane_worker, name="ts-lane-{}".format(idx), daemon=True
                )
                t.start()
                self._threads.append(t)

    def _lane_worker(self) -> None:
        pw = browser = context = page = None

        def reset() -> None:
            nonlocal pw, browser, context, page
            for closer in (
                lambda: page and page.close(),
                lambda: context and context.close(),
                lambda: browser and browser.close(),
                lambda: pw and pw.stop(),
            ):
                try:
                    closer()
                except Exception:
                    pass
            pw = browser = context = page = None

        def ensure_page() -> Any:
            nonlocal pw, browser, context, page
            if page is not None:
                return page
            from playwright.sync_api import sync_playwright

            pw = sync_playwright().start()
            launch: dict[str, Any] = {
                "headless": self.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            }
            if self.chrome_path:
                launch["executable_path"] = self.chrome_path
            browser = pw.chromium.launch(**launch)
            context = browser.new_context(
                user_agent=MOBILE_UA,
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                viewport={"width": 412, "height": 915},
                is_mobile=True,
                has_touch=True,
                device_scale_factor=2.6,
            )
            context.add_init_script(STEALTH_JS)
            page = context.new_page()
            return page

        try:
            while not self._stop.is_set():
                try:
                    website_url, site_key, done, box = self._queue.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    p = ensure_page()
                    box["result"] = self._solve_on_page(p, website_url, site_key)
                except LocalSolverError as exc:
                    reset()
                    box["error"] = exc
                except Exception as exc:  # noqa: BLE001
                    reset()
                    box["error"] = LocalSolverError("browser: {}".format(str(exc)[:160]))
                finally:
                    done.set()
        finally:
            reset()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._threads.clear()

    # ── solve ────────────────────────────────────────────────────────────
    def solve(self, website_url: str, site_key: str) -> dict[str, str]:
        if not self.available():
            raise LocalSolverError(self._reason or "local solver unavailable")
        self._ensure_lanes()
        done = threading.Event()
        box: dict[str, Any] = {}
        self._queue.put((website_url, site_key, done, box))
        done.wait(timeout=self.timeout + 10)
        if not done.is_set():
            raise LocalSolverError("turnstile queue timeout")
        if "error" in box:
            raise box["error"]
        return box["result"]

    def _solve_on_page(self, page: Any, website_url: str, site_key: str) -> dict[str, str]:
        # land on the real origin so the sitekey's domain check passes, but
        # serve our own blank shell — no site JS, no async script tag conflict.
        origin_url = website_url.rstrip("/") + "/robots.txt"
        try:
            page.goto(origin_url, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        except Exception:
            page.goto(website_url, wait_until="commit", timeout=self.timeout * 1000)
        page.set_content(SHELL_HTML)

        if not page.evaluate(LOAD_SCRIPT):
            raise LocalSolverError("turnstile api.js blocked")
        if not page.evaluate(RENDER_JS, site_key):
            raise LocalSolverError("turnstile render failed")

        deadline = time.time() + self.timeout
        while time.time() < deadline:
            try:
                token = page.evaluate(READ_JS)
            except Exception:
                token = ""
            if isinstance(token, str):
                if token.startswith("ERR:"):
                    raise LocalSolverError(token[4:])
                if len(token) > 40:
                    return {"token": token, "ua": MOBILE_UA}
            time.sleep(0.7)
        raise LocalSolverError("turnstile token timeout ({}s)".format(self.timeout))


__all__ = ["LocalTurnstileSolver", "LocalSolverError", "MOBILE_UA"]
