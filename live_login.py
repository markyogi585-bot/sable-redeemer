"""Live: OTP login on Amazon + redeem 4GAQWK7AJR4JDE. Prints every step."""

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


def latest_amazon_otp(after_key: str = "0") -> tuple[str, str] | None:
    r = requests.get(
        PANEL + "messages/%s.json?orderBy=\"$key\"&limitToLast=12" % DEVICE,
        timeout=12)
    if r.status_code != 200 or not isinstance(r.json(), dict):
        return None
    best = None
    for key, msg in r.json().items():
        body = ""
        if isinstance(msg, dict):
            for field in ("body", "message", "text", "content", "msg"):
                if msg.get(field):
                    body = str(msg[field])
                    break
        if "amazon" not in body.lower():
            continue
        match = re.search(r"\b(\d{6})\b", body)
        if not match:
            continue
        if str(key) > after_key:
            best = (str(key), match.group(1))
    return best


def dump(page, tag: str) -> None:
    print("--- %s url=%s" % (tag, page.url))
    for sel in ("input", "button"):
        loc = page.locator(sel)
        for i in range(min(loc.count(), 20)):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                print("   %s id=%r name=%r type=%r" % (
                    sel, el.get_attribute("id"), el.get_attribute("name"),
                    el.get_attribute("type")))
            except Exception:
                pass
    print("   body:", " ".join(page.inner_text("body").split())[:300])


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
    dump(page, "entry")

    if page.locator("#ap_email_login").count():
        page.fill("#ap_email_login", PHONE)
        page.click("#continue")
        page.wait_for_timeout(4000)
        dump(page, "after-phone")

    otp_button = page.locator(
        "#auth-login-via-otp-btn input, "
        "input[aria-labelledby='auth-login-via-otp-btn-announce']")
    if otp_button.count() and otp_button.first.is_visible():
        print("clicking: Get an OTP on your phone")
        otp_button.first.click()
        page.wait_for_timeout(6000)
        dump(page, "after-otp-request")

    otp_input = page.locator("#cvf-input-code, input[name='code']")
    if otp_input.count() and otp_input.first.is_visible():
        found = None
        for attempt in range(30):
            found = latest_amazon_otp()
            if found:
                break
            time.sleep(2)
        print("otp from firebase:", found)
        if found:
            otp_input.first.fill(found[1])
            submit = page.locator(
                "#cvf-submit-otp-button, input[type='submit'][aria-labelledby], "
                "form input[type='submit'], button:has-text('Continue')")
            if submit.count():
                submit.first.click()
            else:
                otp_input.first.press("Enter")
            page.wait_for_timeout(7000)
            dump(page, "after-otp-submit")

    page.screenshot(path="/tmp/opencode/live/after-login.png", full_page=True)

    claim = page.locator(
        "#claim-code-input, input[name='claimCode'], "
        "#claim-input-container input[type='text']")
    print("claim input count:", claim.count())
    if claim.count() and claim.first.is_visible():
        claim.first.fill(CODE)
        page.wait_for_timeout(500)
        submit = page.locator(
            "#claim-submit, input[type='submit'][value*='Add' i], "
            "button:has-text('Add to your balance'), button:has-text('Add')")
        print("claim submit count:", submit.count())
        if submit.count():
            submit.first.click()
        else:
            claim.first.press("Enter")
        page.wait_for_timeout(7000)
        dump(page, "after-claim")
        page.screenshot(path="/tmp/opencode/live/after-claim.png", full_page=True)
    else:
        print("NO CLAIM INPUT — login probably failed")
        dump(page, "final")

    ctx.close()
