"""Sable CLI — run the engine without telegram, inspect state, export claims.

    python cli.py doctor
    python cli.py panels add <url> [<url> ...]
    python cli.py keys balance
    python cli.py run --workers 40
    python cli.py check 9876543210
    python cli.py export --csv out.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any

import requests

from .client import ApiError
from .config import Config
from .defaults import (
    DEFAULT_BRIGHTDATA_COUNTRY,
    DEFAULT_BRIGHTDATA_KEY,
    DEFAULT_BRIGHTDATA_MODE,
    DEFAULT_BRIGHTDATA_ZONE,
)
from .engine import Engine
from .firebase import PanelReader
from .logbus import LogBus
from .solver import SolverError, SolverPool
from .store import Store
from .utils import human_age, human_duration, normalize_phone


def _context(echo: bool = False) -> tuple[Config, Store, LogBus, Engine]:
    cfg = Config.load()
    store = Store(cfg.db_path)
    log = LogBus(cfg.log_path, echo=echo)
    engine = Engine(cfg, store, log, SolverPool(cfg, store), PanelReader(cfg, log))
    return cfg, store, log, engine


def _print(title: str) -> None:
    print("\n── {} {}".format(title, "─" * max(0, 50 - len(title))))


# ── doctor ───────────────────────────────────────────────────────────────
def cmd_doctor(args: argparse.Namespace) -> int:
    cfg, store, _, engine = _context()
    _print("env")
    print("base        :", cfg.base)
    print("solver      :", cfg.solver_base)
    print("data dir    :", cfg.data_dir)
    print("db          :", cfg.db_path, "(exists)" if cfg.db_path.exists() else "(new)")
    print("token       :", "set" if cfg.token else "MISSING")
    print("owner id    :", cfg.owner_id or "open")
    print("workers     :", store.get_settings()["workers"])

    _print("panels")
    panels = store.get_settings().get("panels", [])
    print("count       :", len(panels))
    for panel in panels[:10]:
        print(" -", PanelReader.label(panel))

    _print("solver keys")
    for state in engine.solver.states():
        print(" - {}… balance={} fails={}".format(
            state.key[:12], state.balance, state.fails))

    _print("db")
    print("claims      :", store.count_vouchers())
    print("balance     :", "{:.2f}".format(store.total_balance()))
    print("attempts    :", store.status_breakdown())

    _print("brightdata")
    print("mode        :", cfg.brightdata_mode)
    print("key         :", (cfg.brightdata_key[:8] + "…") if cfg.brightdata_key else "MISSING")
    print("zone        :", cfg.brightdata_zone)
    print("country     :", cfg.brightdata_country)
    try:
        from .amazon import resolve_brightdata
        cust, _ = resolve_brightdata(cfg.brightdata_key, cfg.brightdata_zone)
        print("account     : active (customer: {})".format(cust))
    except Exception as exc:  # noqa: BLE001
        print("account     : check failed ({})".format(str(exc)[:60]))

    _print("network")
    for label, url in (("woohoo", cfg.base), ("solver", cfg.solver_base)):
        started = time.time()
        try:
            resp = requests.get(url, timeout=10, verify=False)
            print(" {} : HTTP {} in {:.2f}s".format(label, resp.status_code, time.time() - started))
        except requests.RequestException as exc:
            print(" {} : FAIL {}".format(label, str(exc)[:80]))

    if cfg.token:
        try:
            resp = requests.get(
                "https://api.telegram.org/bot{}/getMe".format(cfg.token), timeout=10
            ).json()
            print(" telegram :", resp.get("result", {}).get("username", resp))
        except (requests.RequestException, ValueError) as exc:
            print(" telegram : FAIL {}".format(str(exc)[:80]))

    try:
        balances = engine.solver.refresh_all()
        _print("balances")
        for state in balances:
            print(" - {}… {}".format(state.key[:12], state.balance))
    except Exception as exc:  # noqa: BLE001
        print(" balance check failed:", exc)
    return 0


# ── panels ───────────────────────────────────────────────────────────────
def cmd_panels(args: argparse.Namespace) -> int:
    cfg, store, _, _ = _context()
    panels = list(store.get_settings().get("panels", []))
    if args.action == "add":
        added = 0
        for raw in args.urls:
            url = raw.strip()
            if "firebaseio.com" not in url and "firebasedatabase.app" not in url:
                print("skip (not firebase):", url)
                continue
            if not url.endswith("/"):
                url += "/"
            if url not in panels:
                panels.append(url)
                added += 1
        store.update_settings(panels=panels)
        print("added {} · total {}".format(added, len(panels)))
        return 0
    if args.action == "rm":
        if not 0 <= args.index < len(panels):
            print("index out of range")
            return 1
        removed = panels.pop(args.index)
        store.update_settings(panels=panels)
        print("removed", removed)
        return 0
    if args.action == "clear":
        store.update_settings(panels=[])
        print("cleared")
        return 0
    stats = store.panel_stats()
    if not panels:
        print("no panels")
        return 0
    for index, panel in enumerate(panels, 1):
        info = stats.get(panel, {})
        seen = info.get("last_seen")
        print("{:2d}. {}  numbers={}  seen={}".format(
            index, panel, info.get("phones", 0),
            human_age((time.time() - seen) / 60) if seen else "never"))
    return 0


# ── keys ─────────────────────────────────────────────────────────────────
def cmd_keys(args: argparse.Namespace) -> int:
    cfg, store, _, engine = _context()
    if args.action == "add":
        added = engine.solver.add_keys(args.keys)
        print("added {} · total {}".format(added, len(engine.solver.keys())))
        return 0
    if args.action == "reset":
        engine.solver.reset_keys()
        print("reset to env defaults")
        return 0
    if args.action == "balance":
        for state in engine.solver.refresh_all():
            print("{}…  balance={}  solves={}  fails={}".format(
                state.key[:12], state.balance, state.solves, state.fails))
        return 0
    for index, state in enumerate(engine.solver.states(), 1):
        print("{}. {}…  balance={}  solves={}  fails={}".format(
            index, state.key[:12], state.balance, state.solves, state.fails))
    return 0


# ── run ──────────────────────────────────────────────────────────────────
def cmd_run(args: argparse.Namespace) -> int:
    cfg, store, log, engine = _context(echo=True)
    if args.workers:
        store.update_settings(workers=args.workers)
    log.info("cli run | panels={} | workers={} | keys={}".format(
        len(store.get_settings()["panels"]),
        store.get_settings()["workers"], len(engine.solver.keys())))
    if args.once:
        snap = engine.run_once()
        print("done | wins={} fails={} skipped={} rounds={} uptime={}".format(
            snap["wins"], snap["fails"], snap["skipped"], snap["rounds"],
            human_duration(snap["elapsed"])))
        return 0
    engine.start()
    try:
        while engine.running:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nstopping...")
        engine.stop()
    finally:
        for _ in range(30):
            if not engine.running:
                break
            time.sleep(0.2)
        snap = engine.stats.snapshot()
        print("done | wins={} fails={} skipped={} rounds={} uptime={}".format(
            snap["wins"], snap["fails"], snap["skipped"], snap["rounds"],
            human_duration(snap["elapsed"])))
    return 0


# ── check ────────────────────────────────────────────────────────────────
def cmd_check(args: argparse.Namespace) -> int:
    cfg, store, log, engine = _context(echo=True)
    phone = normalize_phone(args.phone)
    if not phone:
        print("invalid number")
        return 1
    if args.auto:
        status = engine.auto_claim(phone, args.panel)
        print("status:", status)
        return 0 if status == "claimed" else 1
    try:
        client = engine.begin_manual(phone)
    except (ApiError, SolverError, ValueError) as exc:
        print("begin failed:", exc)
        return 1
    print("OTP sent to +91{}".format(phone))
    otp = input("otp> ").strip()
    try:
        result = engine.finish_manual(client, phone, otp, args.panel or "manual")
    except (ApiError, ValueError) as exc:
        print("claim failed:", exc)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


# ── stats / export ───────────────────────────────────────────────────────
def cmd_stats(args: argparse.Namespace) -> int:
    cfg, store, _, engine = _context()
    snap = engine.stats.snapshot()
    print("claims      :", store.count_vouchers())
    print("balance     :", "{:.2f}".format(store.total_balance()))
    print("attempts    :", store.status_breakdown())
    print("panels      :", len(store.get_settings()["panels"]))
    print("workers     :", store.get_settings()["workers"])
    print("last run    : wins={} fails={} skipped={} rounds={} uptime={}".format(
        snap["wins"], snap["fails"], snap["skipped"], snap["rounds"],
        human_duration(snap["elapsed"])))
    rows = store.recent_vouchers(10)
    if rows:
        _print("recent")
        for row in rows:
            print("{} | {} | {} | {}".format(
                row["mobile"], row["code"] or "-", row["balance"] or "-",
                row["created_at"]))
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    cfg, store, _, _ = _context()
    rows = store.export_rows()
    if not rows:
        print("no claims")
        return 1
    target = Path(args.out) if args.out else (
        cfg.data_dir / ("claims_{}.csv".format(time.strftime("%Y%m%d_%H%M"))))
    with open(target, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["mobile", "code", "balance", "link", "panel", "created_at"])
        for row in rows:
            writer.writerow([row["mobile"], row["code"], row["balance"],
                             row["link"], row["panel"], row["created_at"]])
    print("exported {} rows → {}".format(len(rows), target))
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from .seed import import_file

    cfg, store, _, _ = _context()
    before = store.count_vouchers()
    added = skipped = 0
    for raw in args.files:
        path = Path(raw)
        if not path.exists():
            print("skip, not found:", path)
            continue
        a, s = import_file(store, path, panel=args.panel)
        added += a
        skipped += s
        print("{} → +{} new, {} already known".format(path, a, s))
    print("total claims: {} (was {})".format(store.count_vouchers(), before))
    return 0 if added or skipped else 1


# ── amazon redeem ────────────────────────────────────────────────────────
def cmd_redeem(args: argparse.Namespace) -> int:
    from .amazon import AmazonError, AmazonRedeemer

    cfg, store, log, engine = _context(echo=True)

    if args.list:
        rows = store.unused_vouchers(100)
        if not rows:
            print("no unused vouchers")
            return 0
        for row in rows:
            print("{} | ₹{} | {} | {}".format(
                row["code"], row["balance"] or "-", row["mobile"],
                row["created_at"]))
        return 0

    code = (args.code or "").strip().upper()
    if not code:
        rows = store.unused_vouchers(1)
        if not rows:
            print("no unused voucher in db — pass --code")
            return 1
        code = rows[0]["code"]
        print("voucher     :", code, "(newest unused)")

    if store.voucher_used(code):
        print("already redeemed:", code)
        return 1

    brightdata_mode = "off" if args.no_brightdata else args.brightdata
    brightdata_key = args.brightdata_key or cfg.brightdata_key
    brightdata_zone = args.brightdata_zone or cfg.brightdata_zone
    brightdata_country = args.brightdata_country or cfg.brightdata_country

    redeemer = AmazonRedeemer(
        cfg, store, engine.reader, log,
        headed=args.headed, manual_login=args.manual_login,
        timeout_ms=max(15, args.timeout) * 1000,
        brightdata_mode=brightdata_mode,
        brightdata_key=brightdata_key,
        brightdata_zone=brightdata_zone,
        brightdata_country=brightdata_country)

    if args.auto:
        from .amazon import pick_fresh_numbers

        attempts = pick_fresh_numbers(
            engine.reader, store, max_age_min=args.max_age,
            limit=max(1, args.tries), panels=None)
        if not attempts:
            print("no fresh numbers online — add panels or raise --max-age")
            return 1
        print("candidates  :", len(attempts))
        for phone, panel, device_id in attempts:
            print("  +91{}  {}  {}".format(phone, panel, device_id[:10]))
    else:
        phone = normalize_phone(args.phone) if args.phone else None
        if not phone:
            account = store.free_amazon_account()
            if not account:
                print("no free amazon account — add one: account add <phone> [password]")
                return 1
            phone = account["phone"]
            print("account     :", phone, "(free slot)")
        attempts = [(phone, args.panel, args.device)]

    print("voucher     :", code)
    print("gplay       :", args.gplay or "(none)")
    print("convert     :", "no" if args.no_convert else "yes")
    print("brightdata  :", brightdata_mode, "· zone={} country={}".format(
        brightdata_zone, brightdata_country) if brightdata_mode != "off" else "(disabled)")
    print("mode        :", "headed" if args.headed else "headless",
          "| manual-login" if args.manual_login else "")

    for phone, panel, device_id in attempts:
        if store.voucher_used(code):
            print("voucher already redeemed — stopping")
            return 0
        account = store.amazon_account(phone)
        if account and account["status"] != "free":
            print("skip {}: account {}".format(phone, account["status"]))
            continue
        password = args.password or (account["password"] if account else "")
        print("\n=== +91{} on {} ===".format(phone, panel or "any panel"))
        try:
            result = redeemer.redeem(
                code, phone, password=password, gplay=args.gplay or phone,
                convert=not args.no_convert, amount=str(args.amount),
                panel=panel, device_id=device_id)
        except AmazonError as exc:
            print("failed      :", str(exc)[:300])
            continue
        except Exception as exc:  # noqa: BLE001
            print("crash       :", str(exc)[:300])
            continue
        print(json.dumps(result.__dict__, indent=2, ensure_ascii=False))
        return 0

    print("all attempts exhausted · screenshots:", cfg.data_dir / "amazon_shots")
    return 1


def cmd_account(args: argparse.Namespace) -> int:
    cfg, store, _, _ = _context()
    if args.action == "add":
        phone = normalize_phone(args.phone)
        if not phone:
            print("invalid number")
            return 1
        store.add_amazon_account(phone, args.password or "", args.name or "")
        print("saved", phone)
        return 0
    if args.action == "rm":
        phone = normalize_phone(args.phone)
        if not phone:
            print("invalid number")
            return 1
        print("removed" if store.remove_amazon_account(phone) else "not found", phone)
        return 0
    rows = store.amazon_accounts()
    if not rows:
        print("no accounts")
        return 0
    for row in rows:
        print("{}  {:8s}  vouchers={}  {}".format(
            row["phone"], row["status"], row["vouchers"], row["note"] or ""))
    return 0


# ── parser ───────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sable", description="Sable Claim Engine CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="health check").set_defaults(func=cmd_doctor)

    panels = sub.add_parser("panels", help="manage firebase panels")
    panels.add_argument("action", choices=["list", "add", "rm", "clear"])
    panels.add_argument("urls", nargs="*")
    panels.add_argument("--index", type=int, default=0)
    panels.set_defaults(func=cmd_panels)

    keys = sub.add_parser("keys", help="manage solver keys")
    keys.add_argument("action", choices=["list", "add", "balance", "reset"])
    keys.add_argument("keys", nargs="*")
    keys.set_defaults(func=cmd_keys)

    run = sub.add_parser("run", help="headless scan")
    run.add_argument("--workers", type=int, default=0)
    run.add_argument("--once", action="store_true", help="single pass then exit")
    run.set_defaults(func=cmd_run)

    check = sub.add_parser("check", help="claim one number")
    check.add_argument("phone")
    check.add_argument("--panel", default=None)
    check.add_argument("--auto", action="store_true")
    check.set_defaults(func=cmd_check)

    sub.add_parser("stats", help="db + run stats").set_defaults(func=cmd_stats)

    export = sub.add_parser("export", help="export claims to csv")
    export.add_argument("--out", default="")
    export.set_defaults(func=cmd_export)

    imp = sub.add_parser("import", help="import old claims (txt / voucher dump)")
    imp.add_argument("files", nargs="+")
    imp.add_argument("--panel", default="legacy")
    imp.set_defaults(func=cmd_import)

    redeem = sub.add_parser("redeem", help="spend an amazon voucher → google play")
    redeem.add_argument("--code", default="", help="claim code (default: newest unused)")
    redeem.add_argument("--phone", default="", help="amazon account mobile")
    redeem.add_argument("--password", default="")
    redeem.add_argument("--gplay", default="", help="google play account email/mobile")
    redeem.add_argument("--panel", default=None, help="firebase panel for the OTP")
    redeem.add_argument("--amount", default="10")
    redeem.add_argument("--timeout", type=int, default=45)
    redeem.add_argument("--headed", action="store_true")
    redeem.add_argument("--manual-login", action="store_true")
    redeem.add_argument("--no-convert", action="store_true")
    redeem.add_argument("--list", action="store_true")
    redeem.add_argument("--auto", action="store_true",
                        help="pick a fresh number from the panels automatically")
    redeem.add_argument("--tries", type=int, default=6)
    redeem.add_argument("--max-age", type=float, default=12.0,
                        help="max device age in minutes for --auto")
    redeem.add_argument("--device", default="", help="firebase client_id for the OTP")
    redeem.add_argument("--brightdata", choices=["browser", "proxy", "off"],
                        default=DEFAULT_BRIGHTDATA_MODE,
                        help="BrightData mode (default: browser [Scraping Browser])")
    redeem.add_argument("--no-brightdata", action="store_true",
                        help="disable BrightData and run local Chromium only")
    redeem.add_argument("--brightdata-key", default=DEFAULT_BRIGHTDATA_KEY,
                        help="BrightData API key (default: b0e1047e-573a-4f24-8f31-4117d716305c)")
    redeem.add_argument("--brightdata-zone", default=DEFAULT_BRIGHTDATA_ZONE,
                        help="BrightData zone name (default: cli_browser)")
    redeem.add_argument("--brightdata-country", default=DEFAULT_BRIGHTDATA_COUNTRY,
                        help="BrightData geo-targeting country code (default: in)")
    redeem.set_defaults(func=cmd_redeem)

    account = sub.add_parser("account", help="amazon account pool (one voucher each)")
    account.add_argument("action", choices=["add", "list", "rm"])
    account.add_argument("phone", nargs="?", default="")
    account.add_argument("--password", default="")
    account.add_argument("--name", default="")
    account.set_defaults(func=cmd_account)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
