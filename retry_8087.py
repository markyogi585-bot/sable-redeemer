"""Focused retry: 8087943605 (known to receive Amazon OTP) + redeem."""

from __future__ import annotations

import re
import time

import requests
from playwright.sync_api import sync_playwright

PANEL = "https://diyabati-cc67f-default-rtdb.firebaseio.com/"
DEVICE = "d5562ba0be121407"
PHONE = "8087943605"
CODE = "4GAQWK7AJR4JDE"
PROFILE = "/tmp/opencode/live/profile-" + PHONE
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")


def inbox():
    try:
        r = requests.get(
            PANEL + "messages/%s.json?orderBy=\"$key\"&limitToLast=15" % DEVICE,
            timeout=12)
        if r.status_code == 200 and isinstance(r.json(), dict):
            return r.json()
    except Exception:
        pass
    return {}


def max_key(data: dict) -> str:
    return max([k for k in data if k.isdigit()] or ["0"])


def amazon_otp_after(data: dict, after: str) -> str | None:
    for key, msg in data.items():
        if not key.isdigit() or key <= after:
            continue
        body = ""
        if isinstance(msg, dict):
            for field in ("body", "message", "text", "content", "msg"):
                if msg.get(field):
                    body = str(msg[field])
                    break
        if "amazon" not in body.lower():
            continue
        match = re.search(r"\b(\d{6})\b", body)
        if match:
            return match.group(1)
    return None


with sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        PROFILE, headless=True, user_agent=UA, locale="en-IN",
        timezone_id="Asia/Kolkata", viewport={"width": 1280, "height": 900},
        ignore_default_args=["--enable-automation"],
        args=["--disable-blink-features=AutomationControlled", "--no-first-run"])
    ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(30000)

    page.goto("https://www.amazon.in/gc/redeem",
              wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(3000)

    if page.locator("#ap_email_login").count():
        page.fill("#ap_email_login", PHONE)
        page.click("#continue")
        page.wait_for_timeout(4500)

    before = max_key(inbox())
    print("inbox max key before:", before)

    otp_button = page.locator(
        "#auth-login-via-otp-btn input, "
        "input[aria-labelledby='auth-login-via-otp-btn-announce']")
    if otp_button.count() and otp_button.first.is_visible():
        print("requesting OTP")
        otp_button.first.click()
        page.wait_for_timeout(6000)

    otp_input = page.locator("#cvf-input-code, input[name='code']")
    if not (otp_input.count() and otp_input.first.is_visible()):
        print("no OTP input; url=", page.url)
        print("body:", " ".join(page.inner_text("body").split())[:300])
        ctx.close()
        raise SystemExit(1)

    otp = None
    for i in range(75):  # up to 150s
        data = inbox()
        otp = amazon_otp_after(data, before)
        if otp:
            print("OTP:", otp, "after", i * 2, "s")
            break
        if i and i % 15 == 0:
            print("  waiting...", i * 2, "s")
        time.sleep(2)

    if not otp:
        print("NO AMAZON OTP in 150s")
        ctx.close()
        raise SystemExit(1)

    otp_input.first.fill(otp)
    submit = page.locator(
        "#cvf-submit-otp-button, form input[type='submit'], "
        "button:has-text('Continue')")
    if submit.count():
        submit.first.click()
    else:
        otp_input.first.press("Enter")
    page.wait_for_timeout(8000)
    print("after OTP url:", page.url)
    print("body:", " ".join(page.inner_text("body").split())[:300])

    claim = page.locator(
        "#claim-code-input, input[name='claimCode'], "
        "#claim-input-container input[type='text']")
    if claim.count() and claim.first.is_visible():
        claim.first.fill(CODE)
        page.wait_for_timeout(500)
        cs = page.locator(
            "#claim-submit, input[type='submit'][value*='Add' i], "
            "button:has-text('Add to your balance'), button:has-text('Add')")
        if cs.count():
            cs.first.click()
        else:
            claim.first.press("Enter")
        page.wait_for_timeout(8000)
        print("after claim url:", page.url)
        print("body:", " ".join(page.inner_text("body").split())[:400])
        page.screenshot(path="/tmp/opencode/live/claim-result.png", full_page=True)
    else:
        print("NO CLAIM INPUT")

    ctx.close()
