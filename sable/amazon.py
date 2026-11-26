"""Amazon India gift-card redemption → Google Play recharge.

The claimer already produces ₹10 Amazon claim codes. This module spends
them: one voucher per Amazon account, login/OTP reusing the same Firebase
panel the claimer watches, then the balance is pushed into Google Play
through Amazon Pay.

Nothing here guesses silently. Every screen change is logged, every failure
drops a screenshot into `data/amazon_shots/`, and a code is only marked
burned after Amazon accepts it.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import Config
from .defaults import (
    DEFAULT_BRIGHTDATA_COUNTRY,
    DEFAULT_BRIGHTDATA_CUSTOMER,
    DEFAULT_BRIGHTDATA_KEY,
    DEFAULT_BRIGHTDATA_MODE,
    DEFAULT_BRIGHTDATA_PASS,
    DEFAULT_BRIGHTDATA_UNLOCKER_PASS,
    DEFAULT_BRIGHTDATA_UNLOCKER_ZONE,
    DEFAULT_BRIGHTDATA_ZONE,
)
from .firebase import Device, PanelReader
from .logbus import LogBus
from .store import Store

REDEEM_URL = "https://www.amazon.in/gc/redeem"
REGISTER_URL = (
    "https://www.amazon.in/ap/register"
    "?openid.return_to=https%3A%2F%2Fwww.amazon.in%2Fgc%2Fredeem"
)
GPLAY_URL = "https://www.amazon.in/apay/detail/google-play-recharge"
BALANCE_URL = "https://www.amazon.in/gp/css/gc/payment"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

EMAIL_SEL = ("#ap_email_login", "#ap_email", "input[name='email']")
CONTINUE_SEL = (
    "#continue", "input#continue", "input[name='continue']", "button#continue",
    "input[type='submit'][aria-labelledby='continue-announce']",
)
PASSWORD_SEL = ("#ap_password", "input[name='password'][type='password']")
SIGNIN_SEL = (
    "#signInSubmit", "input#signInSubmit", "button:has-text('Sign in')",
    "input[type='submit'][aria-labelledby='signInSubmit-announce']",
)
OTP_SEL = (
    "#auth-mfa-otpcode", "#cvf-input-code", "input[name='otpCode']",
    "input[autocomplete='one-time-code']", "input[name='code']",
    "input[placeholder*='OTP' i]",
)
OTP_BUTTON_SEL = (
    "#auth-login-via-otp-btn input",
    "input[aria-labelledby='auth-login-via-otp-btn-announce']",
    "#auth-login-via-otp-btn",
)
OTP_SUBMIT_SEL = (
    "#auth-signin-button", "#cvf-submit-otp-button",
    "input[aria-labelledby='cvf-submit-otp-button-announce']",
    "button:has-text('Submit code')",
    "button:has-text('Create')", "button:has-text('Verify')",
    "button:has-text('Sign in')", "button:has-text('Continue')",
    "input[type='submit']",
)
REG_NAME_SEL = ("#ap_customer_name", "input[name='customerName']")
REG_PHONE_SEL = ("#ap_phone_number", "#ap_email", "input[name='phoneNumber']")
REG_PASS_SEL = ("#ap_password", "input[name='password']")
CLAIM_SEL = (
    "#claim-code-input", "input[name='claimCode']", "input[name='claim-code']",
    "#claim-input-container input[type='text']",
    "input[aria-label*='claim' i]", "input[placeholder*='claim' i]",
    "input[placeholder*='Enter code' i]", "input.input-tag",
)
CLAIM_SUBMIT_SEL = (
    "tux-button.add-gift-card-button",
    "tux-button:has-text('Add to Amazon Pay Balance')",
    "button:has-text('Add to Amazon Pay Balance')",
    "#claim-submit", "#claim-submit-button",
    "input[type='submit'][value*='Add' i]",
    "button:has-text('Add to your balance')", "button:has-text('Add')",
    "button.tux-button.primary",
    "input[type='submit']",
)
GPLAY_AMOUNT_SEL = (
    "input[name='customer-detail-widget']",
    "input[type='decimal']",
    "input[type='number']",
    "input.input-tag",
)

MONEY_RE = re.compile(r"₹\s*([\d,]+(?:\.\d{1,2})?)")


class AmazonError(RuntimeError):
    pass


@dataclass
class RedeemResult:
    code: str
    amazon_phone: str
    status: str
    balance: str = ""
    gplay: str = ""
    amount: str = ""
    note: str = ""


_BD_CACHE: dict[tuple[str, str], tuple[str, str]] = {}


def resolve_brightdata(api_key: str = DEFAULT_BRIGHTDATA_KEY,
                       zone_name: str = DEFAULT_BRIGHTDATA_ZONE) -> tuple[str, str]:
    """Resolve (customer_id, zone_password) from BrightData API with cached fallbacks."""
    key = (api_key or DEFAULT_BRIGHTDATA_KEY).strip()
    zone = (zone_name or DEFAULT_BRIGHTDATA_ZONE).strip()
    cache_k = (key, zone)
    if cache_k in _BD_CACHE:
        return _BD_CACHE[cache_k]

    if key == DEFAULT_BRIGHTDATA_KEY:
        customer = DEFAULT_BRIGHTDATA_CUSTOMER
        pw = DEFAULT_BRIGHTDATA_PASS if zone == DEFAULT_BRIGHTDATA_ZONE else (
            DEFAULT_BRIGHTDATA_UNLOCKER_PASS if zone == DEFAULT_BRIGHTDATA_UNLOCKER_ZONE else ""
        )
        if pw:
            _BD_CACHE[cache_k] = (customer, pw)
            return customer, pw

    customer = DEFAULT_BRIGHTDATA_CUSTOMER
    pw = ""
    if key:
        import requests
        headers = {"Authorization": "Bearer {}".format(key)}
        try:
            r = requests.get("https://api.brightdata.com/status", headers=headers, timeout=8)
            if r.status_code == 200:
                customer = r.json().get("customer") or customer
        except Exception:
            pass
        try:
            r2 = requests.get("https://api.brightdata.com/zone?zone={}".format(zone), headers=headers, timeout=8)
            if r2.status_code == 200:
                passwords = r2.json().get("password", [])
                if passwords:
                    pw = str(passwords[0])
        except Exception:
            pass

    if not pw:
        if zone == DEFAULT_BRIGHTDATA_ZONE:
            pw = DEFAULT_BRIGHTDATA_PASS
        elif zone == DEFAULT_BRIGHTDATA_UNLOCKER_ZONE:
            pw = DEFAULT_BRIGHTDATA_UNLOCKER_PASS

    _BD_CACHE[cache_k] = (customer, pw)
    return customer, pw


class AmazonRedeemer:
    def __init__(self, cfg: Config, store: Store, reader: PanelReader,
                 log: LogBus, headed: bool = False, manual_login: bool = False,
                 timeout_ms: int = 45000,
                 brightdata_mode: str | None = None,
                 brightdata_key: str | None = None,
                 brightdata_zone: str | None = None,
                 brightdata_country: str | None = None):
        self.cfg = cfg
        self.store = store
        self.reader = reader
        self.log = log
        self.headed = headed
        self.manual_login = manual_login
        self.timeout = max(5000, timeout_ms)
        self.shots = cfg.data_dir / "amazon_shots"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.profiles = cfg.data_dir / "amazon_profiles"
        self.profiles.mkdir(parents=True, exist_ok=True)

        mode = (
            brightdata_mode if brightdata_mode is not None
            else getattr(cfg, "brightdata_mode", DEFAULT_BRIGHTDATA_MODE)
        )
        self.brightdata_mode = (mode or "browser").strip().lower()
        self.brightdata_key = (
            brightdata_key if brightdata_key is not None
            else getattr(cfg, "brightdata_key", DEFAULT_BRIGHTDATA_KEY)
        ).strip()
        self.brightdata_zone = (
            brightdata_zone if brightdata_zone is not None
            else getattr(cfg, "brightdata_zone", DEFAULT_BRIGHTDATA_ZONE)
        ).strip()
        self.brightdata_country = (
            brightdata_country if brightdata_country is not None
            else getattr(cfg, "brightdata_country", DEFAULT_BRIGHTDATA_COUNTRY)
        ).strip().lower()

    def _state_file(self, phone: str) -> Path:
        return self._profile_dir(phone) / "storage_state.json"

    def _brightdata_ws_endpoint(self) -> str:
        customer, password = resolve_brightdata(self.brightdata_key, self.brightdata_zone)
        zone_target = self.brightdata_zone
        if self.brightdata_country:
            zone_target = "{}-country-{}".format(zone_target, self.brightdata_country)
        return "wss://brd-customer-{}-zone-{}:{}@brd.superproxy.io:9222".format(
            customer, zone_target, password)

    def _brightdata_proxy_dict(self) -> dict[str, str]:
        customer, password = resolve_brightdata(self.brightdata_key, self.brightdata_zone)
        zone_target = self.brightdata_zone
        if self.brightdata_country:
            zone_target = "{}-country-{}".format(zone_target, self.brightdata_country)
        return {
            "server": "http://brd.superproxy.io:22225",
            "username": "brd-customer-{}-zone-{}".format(customer, zone_target),
            "password": password,
        }

    # ── public ───────────────────────────────────────────────────────────
    def redeem(self, code: str, phone: str, password: str = "", gplay: str = "",
               convert: bool = True, amount: str = "10",
               panel: str | None = None, device_id: str = "") -> RedeemResult:
        code = (code or "").strip().upper()
        if not code:
            raise AmazonError("empty claim code")
        if self.store.voucher_used(code):
            raise AmazonError("voucher {} already redeemed".format(code))

        from playwright.sync_api import sync_playwright

        result = RedeemResult(code=code, amazon_phone=phone, status="failed",
                              gplay=gplay, amount=amount)
        with sync_playwright() as pw:
            browser = None
            is_cdp = False
            state_file = self._state_file(phone)

            if self.brightdata_mode == "browser":
                ws_url = self._brightdata_ws_endpoint()
                self.log.info("🌐 BrightData Scraping Browser CDP connecting (zone={}, country={})".format(
                    self.brightdata_zone, self.brightdata_country or "any"))
                try:
                    browser = pw.chromium.connect_over_cdp(ws_url)
                    is_cdp = True
                    ctx_kwargs: dict[str, Any] = {
                        "viewport": {"width": 1280, "height": 900},
                        "locale": "en-IN",
                        "timezone_id": "Asia/Kolkata",
                        "user_agent": UA,
                    }
                    if state_file.exists() and state_file.stat().st_size > 10:
                        ctx_kwargs["storage_state"] = str(state_file)
                    ctx = browser.new_context(**ctx_kwargs)
                except Exception as exc:
                    self.log.error("BrightData Scraping Browser failed ({}), falling back to local Chromium".format(exc))
                    is_cdp = False
                    browser = None

            if browser is None:
                proxy = None
                if self.brightdata_mode == "proxy":
                    proxy = self._brightdata_proxy_dict()
                    self.log.info("🌐 BrightData HTTP proxy active (zone={}, country={})".format(
                        self.brightdata_zone, self.brightdata_country or "any"))
                ctx = pw.chromium.launch_persistent_context(
                    str(self._profile_dir(phone)),
                    proxy=proxy,
                    headless=not self.headed,
                    viewport={"width": 1280, "height": 900},
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                    user_agent=UA,
                    ignore_default_args=["--enable-automation"],
                    args=["--disable-blink-features=AutomationControlled",
                          "--no-first-run", "--no-default-browser-check"],
                )

            try:
                ctx.add_init_script(
                    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.set_default_timeout(self.timeout)

                if self.manual_login:
                    self.log.info("🔐 manual login: browser open, finish sign-in by hand")
                    self._goto(page, "https://www.amazon.in/")
                    input("press Enter once you are signed in> ")
                else:
                    self._login(page, phone, password, panel, device_id)

                self._shot(page, "logged-in")
                if is_cdp:
                    try:
                        ctx.storage_state(path=str(state_file))
                    except Exception:
                        pass

                self._submit_code(page, code)
                result.status = "redeemed"
                result.balance = self._balance(page)
                self.log.info("🎟 {} redeemed | balance={}".format(
                    code, result.balance or "?"))
                # the code is burned the moment Amazon accepts it — persist now
                self.store.record_redemption(
                    code, self._voucher_mobile(code), phone, gplay, amount,
                    "redeemed", result.balance, "code accepted")
                self.store.retire_amazon_account(phone, "{} → redeemed".format(code))

                if convert:
                    try:
                        self._convert_gplay(page, gplay or phone, amount)
                        result.status = "converted"
                        self.store.record_redemption(
                            code, self._voucher_mobile(code), phone,
                            gplay or phone, amount, "converted",
                            result.balance, "google play recharge done")
                        self.log.info("🎮 {} → Google Play {} (₹{})".format(
                            code, gplay or phone, amount))
                    except Exception as exc:  # noqa: BLE001
                        result.note = "redeemed, convert failed: {}".format(str(exc)[:200])
                        self.log.error("convert failed: {}".format(str(exc)[:160]))

                self._append_used(result)
                return result
            except Exception as exc:
                try:
                    self._shot(page, "failure")
                except Exception:
                    pass
                self.store.record_redemption(
                    code, self._voucher_mobile(code), phone, gplay, amount,
                    "failed", "", str(exc)[:400])
                self.log.error("amazon {} failed: {}".format(code, str(exc)[:200]))
                raise
            finally:
                if is_cdp:
                    try:
                        ctx.storage_state(path=str(state_file))
                    except Exception:
                        pass
                try:
                    ctx.close()
                except Exception:
                    pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass

    # ── login ────────────────────────────────────────────────────────────
    def _login(self, page, phone: str, password: str, panel: str | None,
               device_id: str = "") -> None:
        self._goto(page, REDEEM_URL)
        if self._logged_in(page):
            self.log.info("🔓 session reused for +91{}".format(phone))
            return

        # snapshot the inbox BEFORE any OTP request so the fresh SMS is the only hit
        panel_name, device = self._device_for(phone, panel, device_id)
        before = self.reader.snapshot(panel_name, device.client_id) if (
            panel_name and device) else set()

        field = self._visible(page, EMAIL_SEL, 20000)
        if field is None:
            if self._logged_in(page):
                return
            raise AmazonError("sign-in field not found at {}".format(page.url))
        field.fill(phone)
        self._click(page, CONTINUE_SEL)
        page.wait_for_timeout(2500)

        for step in range(8):
            if self._logged_in(page):
                self.log.info("🔓 logged in +91{} (step {})".format(phone, step))
                return

            otp_field = self._visible(page, OTP_SEL, 3000)
            if otp_field is not None:
                if self._switch_whatsapp_to_sms(page):
                    continue
                if not device:
                    raise AmazonError("OTP required but no firebase device carries +91{}".format(phone))
                otp = self._wait_otp(panel_name, device, page, before=before)
                if not otp:
                    raise AmazonError("no Amazon OTP arrived from firebase")
                otp_field.fill(otp)
                if not self._click(page, OTP_SUBMIT_SEL):
                    otp_field.press("Enter")
                page.wait_for_timeout(3500)
                continue

            pw_field = self._visible(page, PASSWORD_SEL, 2500)
            if pw_field is not None:
                # OTP first — no password, ever, unless the OTP path is missing
                if self._click(page, OTP_BUTTON_SEL):
                    self.log.info("📨 requested OTP on +91{}".format(phone))
                    page.wait_for_timeout(3000)
                    continue
                if password:
                    pw_field.fill(password)
                    self._click(page, SIGNIN_SEL)
                    page.wait_for_timeout(3500)
                    continue
                if not device:
                    raise AmazonError(
                        "password required for +91{} and no firebase device for OTP"
                        .format(phone))
                self._recover_password(page, phone, panel_name, device)
                return

            body = self._body(page).lower()
            if ("enter the characters" in body or "type the characters" in body
                    or page.locator("#auth-captcha-guess, input[name='cvf_captcha_input']").count() > 0):
                if self.brightdata_mode == "browser":
                    self.log.info("🤖 CAPTCHA detected — BrightData Scraping Browser auto-solving, waiting...")
                    page.wait_for_timeout(8000)
                    body = self._body(page).lower()
                if ("enter the characters" in body or "type the characters" in body
                        or page.locator("#auth-captcha-guess, input[name='cvf_captcha_input']").count() > 0):
                    raise AmazonError("Amazon CAPTCHA required")
            if ("cannot find" in body or "not find an account" in body
                    or "no account found" in body or "incorrect" in body
                    or "new to amazon" in body
                    or "proceed to create an account" in body):
                self.log.info("🆕 no account for +91{} — registering".format(phone))
                if "proceed to create an account" in body:
                    self._click_text(page, (r"proceed to create an account",), timeout=3000)
                    page.wait_for_timeout(2500)
                self._register(page, phone, password, panel_name, device)
                return

            reg = self._visible(page, REG_NAME_SEL, 2500)
            if reg is not None:
                self._register(page, phone, password, panel_name, device)
                return

            if self._click_text(page, (r"^continue$", r"^sign in$", r"^next$")):
                page.wait_for_timeout(2500)
                continue

            page.wait_for_timeout(2000)

        if not self._logged_in(page):
            raise AmazonError("login did not complete: {}".format(page.url))

    def _register(self, page, phone: str, password: str, panel: str | None,
                  device: Device | None) -> None:
        password = password or "Sable#{}".format(phone[-4:])
        if self._visible(page, REG_NAME_SEL, 2500) is None:
            self._goto(page, REGISTER_URL)
            page.wait_for_timeout(2000)

        name = self._visible(page, REG_NAME_SEL, 12000)
        if name is None:
            raise AmazonError("registration form not found")
        name.fill("Sable User")
        phone_field = self._visible(page, REG_PHONE_SEL, 3000)
        if phone_field is not None:
            phone_field.fill(phone)
        pass_field = self._visible(page, REG_PASS_SEL, 3000)
        if pass_field is not None:
            pass_field.fill(password)
        self._click(page, CONTINUE_SEL)
        page.wait_for_timeout(3000)

        if device and panel:
            otp_field = self._visible(page, OTP_SEL, 8000)
            if otp_field is not None:
                otp = self._wait_otp(panel, device, page)
                if otp:
                    otp_field.fill(otp)
                    self._click(page, OTP_SUBMIT_SEL)
                    page.wait_for_timeout(4000)

        self.store.add_amazon_account(phone, password, "Sable User")
        if not self._logged_in(page):
            raise AmazonError("registration did not complete: {}".format(page.url))
        self.log.info("🆕 registered +91{}".format(phone))

    def _recover_password(self, page, phone: str, panel: str, device: Device) -> None:
        """Existing account, no password on file — take it over with the OTP
        the firebase device is already receiving, then save the new password."""
        if not self._click_text(page, (r"forgot (your )?password", r"forgot password")):
            raise AmazonError("password required and no forgot-password link on page")
        page.wait_for_timeout(3000)

        for _ in range(8):
            if self._logged_in(page):
                return
            field = self._visible(page, ("#ap_email", "#ap_email_login",
                                         "input[name='email']"), 3000)
            if field is not None:
                try:
                    if not field.input_value():
                        field.fill(phone)
                except Exception:
                    pass
                self._click(page, CONTINUE_SEL)
                page.wait_for_timeout(3000)
                continue

            otp_field = self._visible(page, OTP_SEL, 4000)
            if otp_field is not None:
                if self._switch_whatsapp_to_sms(page):
                    continue
                otp = self._wait_otp(panel, device, page)
                if not otp:
                    raise AmazonError("no OTP for password reset")
                otp_field.fill(otp)
                if not self._click(page, OTP_SUBMIT_SEL):
                    otp_field.press("Enter")
                page.wait_for_timeout(4000)
                continue

            fields = page.locator("input[type='password']")
            visible = [fields.nth(i) for i in range(fields.count())
                       if fields.nth(i).is_visible()]
            if visible:
                new_password = "Sable#{}x9".format(phone[-4:])
                for element in visible[:2]:
                    try:
                        element.fill(new_password)
                    except Exception:
                        pass
                self._click(page, ("#continue", "input#continue",
                                   "button:has-text('Save changes')",
                                   "button:has-text('Continue')",
                                   "input[type='submit']"))
                page.wait_for_timeout(4000)
                self.store.add_amazon_account(phone, new_password, "Sable User")
                self.log.info("🔑 password reset +91{}".format(phone))
                if self._logged_in(page) or "signin" not in page.url:
                    return
                continue

            page.wait_for_timeout(1500)

        raise AmazonError("password recovery did not complete: {}".format(page.url))

    # ── redeem ───────────────────────────────────────────────────────────
    def _submit_code(self, page, code: str) -> None:
        self._goto(page, REDEEM_URL)
        page.wait_for_timeout(2500)

        field = self._visible(page, CLAIM_SEL, 15000)
        if field is None:
            self._goto(page, REDEEM_URL)
            page.wait_for_timeout(3000)
            field = self._visible(page, CLAIM_SEL, 15000)
        if field is None:
            raise AmazonError("claim-code input not found: {}".format(page.url))

        field.fill(code)
        page.wait_for_timeout(400)
        if not self._click(page, CLAIM_SUBMIT_SEL):
            field.press("Enter")
        page.wait_for_timeout(5000)
        self._shot(page, "code-submitted")

        try:
            err_alert = page.locator("#gc-claim-error-alert, .a-alert-error")
            for idx in range(min(err_alert.count(), 5)):
                if err_alert.nth(idx).is_visible():
                    msg = re.sub(r"\s+", " ", err_alert.nth(idx).inner_text() or "").strip()
                    raise AmazonError("redeem rejected: {}".format(msg or "error alert shown"))
        except AmazonError:
            raise
        except Exception:
            pass

        body = self._body(page)
        low = body.lower()
        if ("enter the characters" in low or "confirm you are human" in low
                or page.locator("input[name='cvf_captcha_input']").count() > 0):
            if self.brightdata_mode == "browser":
                self.log.info("🤖 CAPTCHA on claim page — BrightData auto-solving, waiting...")
                page.wait_for_timeout(8000)
                body = self._body(page)
                low = body.lower()
            if ("enter the characters" in low or "confirm you are human" in low
                    or page.locator("input[name='cvf_captcha_input']").count() > 0):
                raise AmazonError("Amazon CAPTCHA required on claim page")
        bad = ("already been redeemed", "already redeemed", "invalid claim code",
               "not a valid claim code", "claim code is invalid", "expired",
               "we're sorry")
        if any(token in low for token in bad):
            snippet = re.sub(r"\s+", " ", body)[:220]
            raise AmazonError("redeem rejected: {}".format(snippet))
        ok_tokens = ("added to your", "has been added", "successfully redeemed",
                     "gift card applied", "voucher applied", "thank you")
        if not any(token in low for token in ok_tokens):
            snippet = re.sub(r"\s+", " ", body)[:220]
            raise AmazonError("redeem unconfirmed: {}".format(snippet))

    def _balance(self, page) -> str:
        try:
            self._goto(page, BALANCE_URL)
            page.wait_for_timeout(2500)
            body = self._body(page)
            match = re.search(
                r"(?:your gift card balance|amazon pay balance|gift card balance|added gift cards)[^\d₹]{0,40}₹\s*([\d,]+(?:\.\d{1,2})?)",
                body, re.I)
            if match:
                return match.group(1).replace(",", "")
        except Exception:
            pass
        return ""

    # ── google play ──────────────────────────────────────────────────────
    def _convert_gplay(self, page, target: str, amount: str) -> None:
        self._goto(page, GPLAY_URL)
        page.wait_for_timeout(4000)
        self._shot(page, "gplay-open")

        if not self._logged_in(page):
            raise AmazonError("lost session on Google Play page")

        filled = self._fill_by_hint(
            page, target, ("google play", "email", "mobile", "account", "recharge", "user"))
        if not filled:
            self.log.warn("google-play account field not found — continuing")

        picked = self._pick_amount(page, amount)
        if not picked:
            self.log.warn("₹{} amount tile not found — trying default".format(amount))

        self._shot(page, "gplay-filled")
        if not self._advance(page, ("buy now", "recharge", "proceed", "continue",
                                    "pay now", "add to cart", "buy", "next")):
            self._shot(page, "gplay-stuck")
            raise AmazonError("no forward button on Google Play page")

        page.wait_for_timeout(3000)
        self._shot(page, "checkout")

        self._choose_balance(page)
        self._advance(page, ("use this payment method", "continue", "proceed",
                             "pay", "place your order", "confirm"))
        page.wait_for_timeout(5000)
        self._shot(page, "payment")

        if not self._advance(page, ("place your order", "pay now", "confirm",
                                    "complete order", "pay")):
            self.log.warn("final pay button not found — check the screenshot")

        page.wait_for_timeout(6000)
        self._shot(page, "gplay-done")
        body = self._body(page).lower()
        if any(token in body for token in ("order placed", "thank you", "success",
                                           "recharge successful", "order confirmed")):
            return
        snippet = re.sub(r"\s+", " ", body)[:220]
        raise AmazonError("google play recharge unconfirmed: {}".format(snippet))

    # ── playwright helpers ───────────────────────────────────────────────
    def _profile_dir(self, phone: str) -> Path:
        safe = re.sub(r"\D", "", phone) or "default"
        path = self.profiles / safe
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _goto(self, page, url: str, tries: int = 2) -> None:
        last: Exception | None = None
        for attempt in range(tries):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=self.timeout)
                return
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < tries - 1:
                    page.wait_for_timeout(1500)
        raise AmazonError("navigation failed {}: {}".format(url, str(last)[:160]))

    def _shot(self, page, tag: str) -> None:
        try:
            path = self.shots / "{}-{}.png".format(
                time.strftime("%Y%m%d_%H%M%S"), tag)
            page.screenshot(path=str(path), full_page=True)
            self.log.info("📸 {}".format(path.name))
        except Exception:
            pass

    def _visible(self, page, selectors: Sequence[str], timeout: int = 5000):
        deadline = time.time() + timeout / 1000.0
        while time.time() < deadline:
            for sel in selectors:
                try:
                    loc = page.locator(sel)
                    count = min(loc.count(), 10)
                    for idx in range(count):
                        item = loc.nth(idx)
                        if item.is_visible():
                            return item
                except Exception:
                    continue
            page.wait_for_timeout(200)
        return None

    def _click(self, page, selectors: Sequence[str]) -> bool:
        loc = self._visible(page, selectors, 8000)
        if loc is None:
            return False
        try:
            loc.click(timeout=8000)
            return True
        except Exception:
            try:
                loc.evaluate("el => el.click()")
                return True
            except Exception:
                return False

    def _click_text(self, page, patterns: Sequence[str], timeout: int = 5000) -> bool:
        deadline = time.time() + timeout / 1000.0
        while time.time() < deadline:
            for pattern in patterns:
                for role in ("button", "link"):
                    try:
                        loc = page.get_by_role(role, name=re.compile(pattern, re.I)).first
                        if loc.count() and loc.is_visible():
                            loc.click(timeout=5000)
                            return True
                    except Exception:
                        continue
                try:
                    loc = page.get_by_text(re.compile(pattern, re.I)).first
                    if loc.count() and loc.is_visible():
                        loc.click(timeout=5000)
                        return True
                except Exception:
                    continue
            page.wait_for_timeout(250)
        return False

    def _advance(self, page, patterns: Sequence[str]) -> bool:
        return self._click_text(page, patterns, 8000)

    def _fill_by_hint(self, page, value: str, hints: Sequence[str]) -> bool:
        try:
            inputs = page.locator(
                "input[type='text'], input[type='email'], input[type='tel'], "
                "input:not([type])")
            count = inputs.count()
        except Exception:
            return False
        for index in range(count):
            el = inputs.nth(index)
            try:
                if not el.is_visible():
                    continue
                blob = " ".join(filter(None, [
                    el.get_attribute("placeholder") or "",
                    el.get_attribute("aria-label") or "",
                    el.get_attribute("name") or "",
                    el.get_attribute("id") or "",
                ])).lower()
                if any(hint in blob for hint in hints):
                    el.fill(value)
                    return True
            except Exception:
                continue
        return False

    def _pick_amount(self, page, amount: str) -> bool:
        exact_pat = re.compile(r"^₹\s*{}$".format(re.escape(amount)))
        for role in ("button", "link"):
            try:
                loc = page.get_by_role(role, name=exact_pat).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=5000)
                    return True
            except Exception:
                continue

        amt_input = self._visible(page, GPLAY_AMOUNT_SEL, 3000)
        if amt_input is not None:
            try:
                amt_input.click(timeout=3000)
                amt_input.fill(str(amount))
                amt_input.press("Tab")
                page.wait_for_timeout(400)
                return True
            except Exception:
                pass

        for text in ("₹{}".format(amount), "₹ {}".format(amount),
                     "INR {}".format(amount), "Rs. {}".format(amount)):
            try:
                loc = page.get_by_text(text, exact=True).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=5000)
                    return True
            except Exception:
                continue
        try:
            selects = page.locator("select")
            for index in range(selects.count()):
                sel = selects.nth(index)
                if not sel.is_visible():
                    continue
                sel.select_option(label=re.compile(amount))
                return True
        except Exception:
            pass
        return False

    def _choose_balance(self, page) -> bool:
        for sel in (
            "input[type='radio'][value*='balance' i]",
            "input[type='checkbox'][name*='balance' i]",
            "label:has-text('Amazon Pay balance')",
            "label:has-text('Amazon Pay Balance')",
            "span:has-text('Amazon Pay balance')",
        ):
            try:
                loc = page.locator(sel)
                for idx in range(min(loc.count(), 5)):
                    item = loc.nth(idx)
                    if item.is_visible():
                        item.click(timeout=5000)
                        return True
            except Exception:
                continue
        return False

    def _logged_in(self, page) -> bool:
        url = page.url or ""
        if any(seg in url for seg in ("/ap/signin", "/ap/register", "/ap/cvf/", "/ax/claim/")):
            return False
        try:
            field = page.locator("#ap_email_login").first
            if field.count() and field.is_visible():
                return False
        except Exception:
            pass
        try:
            return page.locator(
                "#claim-code-input, #claim-input-container, input[name='claimCode'], "
                "#nav-link-accountList, #nav-hamburger-menu").count() > 0
        except Exception:
            return False

    def _switch_whatsapp_to_sms(self, page) -> bool:
        body = self._body(page).lower()
        if "verify with whatsapp" in body or "on whatsapp" in body:
            if self._click_text(page, (r"verify with sms", r"send.*sms", r"text message"),
                                timeout=3000):
                self.log.info("📲 switched WhatsApp OTP → SMS")
                page.wait_for_timeout(3000)
                return True
        return False

    @staticmethod
    def _body(page) -> str:
        try:
            return page.inner_text("body")
        except Exception:
            return ""

    # ── firebase OTP ─────────────────────────────────────────────────────
    def _device_for(self, phone: str, panel: str | None,
                    device_id: str = "") -> tuple[str | None, Device | None]:
        if device_id:
            panels = [panel] if panel else list(self.store.get_settings().get("panels", []))
            chosen = panel or (panels[0] if panels else None)
            if chosen:
                return chosen, Device(panel=chosen, client_id=device_id,
                                      phones=[(phone, 100.0)])
        panels = [panel] if panel else list(self.store.get_settings().get("panels", []))
        for candidate in panels:
            if not candidate:
                continue
            try:
                devices = self.reader.devices(candidate, 10 ** 6)
            except Exception:
                continue
            for device in devices:
                if any(phone == number for number, _ in device.phones):
                    self.log.info("📡 OTP source: {} / {}".format(
                        self.reader.label(candidate), device.client_id[:10]))
                    return candidate, device
        return None, None

    def _wait_otp(self, panel: str, device: Device, page, timeout: int | None = None,
                  before: set[str] | None = None) -> str | None:
        timeout = timeout or max(60, self.cfg.otp_wait)
        if before is None:
            before = self.reader.snapshot(panel, device.client_id)
        deadline = time.time() + timeout
        resent = False
        while time.time() < deadline:
            hits = self.reader.scan_new(panel, device.client_id, before)
            if hits:
                preferred = [h for h in hits if "amazon" in h.body.lower()]
                chosen = (preferred or hits)[0]
                self.log.info("📩 otp {} (score {})".format(chosen.code, chosen.score))
                return chosen.code
            if not resent and time.time() > deadline - timeout / 2:
                resent = True
                try:
                    self._click_text(page, (r"resend", r"send again", r"get a new code"),
                                     timeout=2500)
                except Exception:
                    pass
            time.sleep(1.5)
        return None

    # ── misc ─────────────────────────────────────────────────────────────
    def _voucher_mobile(self, code: str) -> str:
        row = self.store.voucher_by_code(code)
        return row["mobile"] if row else ""

    def _append_used(self, result: RedeemResult) -> None:
        path = self.cfg.data_dir / "used_vouchers.txt"
        line = "{} | {} | {} | {} | {} | {}\n".format(
            result.code, result.amazon_phone, result.status,
            result.amount or "-", result.gplay or "-",
            time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


def pick_fresh_numbers(reader: PanelReader, store: Store, max_age_min: float = 12,
                       limit: int = 8, panels: Sequence[str] | None = None,
                       workers: int = 24) -> list[tuple[str, str, str]]:
    """Return [(phone, panel, client_id)] sorted freshest-first.

    Devices churn within minutes, so this must run in the same process as the
    redeem — pick and spend without a gap.
    """
    from concurrent.futures import ThreadPoolExecutor

    targets = list(panels) if panels else list(
        store.get_settings().get("panels", []))
    targets = [p for p in targets if p]

    def probe(panel: str) -> list[tuple[float, float, str, str, str]]:
        try:
            devices = reader.devices(panel, max_age_min)
        except Exception:
            return []
        out: list[tuple[float, float, str, str, str]] = []
        for device in devices:
            if device.age_min is None or device.age_min > max_age_min:
                continue
            for phone, score in device.phones[:2]:
                out.append((device.age_min, score, panel, phone, device.client_id))
        return out

    rows: list[tuple[float, float, str, str, str]] = []
    if targets:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(targets)))) as pool:
            for found in pool.map(probe, targets):
                rows.extend(found)

    rows.sort(key=lambda row: (row[0], -row[1]))
    seen: set[str] = set()
    picked: list[tuple[str, str, str]] = []
    for _, _, panel, phone, client_id in rows:
        if phone in seen:
            continue
        seen.add(phone)
        picked.append((phone, panel, client_id))
        if len(picked) >= limit:
            break
    return picked


__all__ = ["AmazonRedeemer", "AmazonError", "RedeemResult", "pick_fresh_numbers", "resolve_brightdata"]
