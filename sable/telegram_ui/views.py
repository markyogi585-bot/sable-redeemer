"""Rendered text for every screen. Keep HTML simple — telegram is picky."""

from __future__ import annotations

import time
from typing import Any

from ..engine import Engine
from ..store import Store
from ..utils import human_age, human_duration


def _esc(text: Any) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main_text(engine: Engine, store: Store) -> str:
    settings = store.get_settings()
    state = "🟢 <b>RUNNING</b>" if engine.running else "🔴 <b>IDLE</b>"
    snap = engine.stats.snapshot()
    local_ok, local_reason = engine.solver.local_ready()
    solver = "{} · {}".format(
        engine.solver.mode, "browser ready" if local_ok else "browser blocked")
    return (
        "🖤 <b>Sable Claim Engine</b> v2\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "status  {}\n"
        "panels  <b>{}</b>   workers  <b>{}</b>   keys  <b>{}</b>\n"
        "claims  <b>{}</b>   balance  <b>{:.0f}</b>\n"
        "solver  {}\n"
        "this run  ✅{} ❌{} ⏭{}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<i>single check: seedha 10-digit number bhejo</i>"
    ).format(
        state, len(settings["panels"]), settings["workers"],
        len(engine.solver.keys()), store.count_vouchers(),
        store.total_balance(), solver, snap["wins"], snap["fails"], snap["skipped"],
    )


def panels_text(store: Store, page: int, per_page: int = 6) -> str:
    panels = store.get_settings().get("panels", [])
    if not panels:
        return "📋 <b>Panels</b>\n\nkoi panel nahi. ➕ add dabao."
    stats = store.panel_stats()
    start = page * per_page
    slice_ = panels[start:start + per_page]
    lines = ["📋 <b>Panels</b> ({}) — page {}\n".format(
        len(panels), page + 1)]
    for offset, panel in enumerate(slice_):
        info = stats.get(panel, {})
        label = panel.split("//", 1)[-1].split(".", 1)[0][:24]
        seen = info.get("last_seen")
        seen_txt = human_age((time.time() - seen) / 60) if seen else "never"
        lines.append("{}. <code>{}</code>\n    {} numbers · seen {}".format(
            start + offset + 1, _esc(label), info.get("phones", 0), seen_txt))
    lines.append("\n❌ = delete that panel")
    return "\n".join(lines)


def keys_text(engine: Engine) -> str:
    local_ok, local_reason = engine.solver.local_ready()
    states = engine.solver.states()
    head = (
        "🔑 <b>Solver</b>\n"
        "mode: <b>{}</b>\n"
        "local browser: <b>{}</b> ({})\n"
        "external keys: <b>{}</b> (optional)\n\n"
    ).format(engine.solver.mode, "ready" if local_ok else "blocked",
             _esc(local_reason), len(states))
    if not states:
        return head + "no external key — local solver will be used."
    lines = [head + "keys:"]
    for index, state in enumerate(states, 1):
        balance = "{:.2f}".format(state.balance) if state.balance >= 0 else "?"
        status = "ok"
        if state.cooldown_until > time.time():
            status = "cooling {:.0f}s".format(state.cooldown_until - time.time())
        elif state.fails:
            status = "{} fails".format(state.fails)
        lines.append(
            "{}. <code>{}…</code>\n    💰 {} · ✅ {} · {}".format(
                index, state.key[:12], balance, state.solves, status))
    lines.append("\n🗑 button = remove · keys are only a fallback")
    return "\n".join(lines)


def claims_text(store: Store, page: int, per_page: int = 5) -> str:
    total = store.count_vouchers()
    if not total:
        return "🎟 <b>Claims</b>\n\nabhi koi claim nahi."
    rows = store.recent_vouchers(limit=per_page, offset=page * per_page)
    lines = ["🎟 <b>Claims</b> — {} total · page {}\n".format(
        total, page + 1)]
    for row in rows:
        lines.append(
            "📱 <code>{}</code>\n   🎟 <code>{}</code> · 💰 {} · {}".format(
                _esc(row["mobile"]), _esc(row["code"] or "-"),
                _esc(row["balance"] or "-"), _esc(row["created_at"])))
    return "\n".join(lines)


def settings_text(settings: dict) -> str:
    return (
        "⚙️ <b>Settings</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👷 workers        <b>{}</b>\n"
        "⏳ otp wait        <b>{}s</b>\n"
        "📅 max device age  <b>{}</b>\n"
        "🔁 round delay     <b>{}s</b>\n"
        "🕐 retry ttl       <b>{}m</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<i>tap a value to change it</i>"
    ).format(
        settings["workers"], settings["otp_wait"], human_age(settings["max_age_min"]),
        settings["round_delay"], settings["retry_ttl_min"],
    )


def stats_text(engine: Engine, store: Store) -> str:
    snap = engine.stats.snapshot()
    breakdown = store.status_breakdown()
    top = ", ".join("{}={}".format(k, v) for k, v in sorted(breakdown.items())[:6]) or "-"
    return (
        "📈 <b>Stats</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "state      {}\n"
        "uptime     {}\n"
        "rounds     {}\n"
        "numbers    {}\n"
        "✅ wins    {}  ({} / hr)\n"
        "❌ fails   {}\n"
        "⏭ skipped {}\n"
        "🚫 already {}\n"
        "🎟 claims  {}  (₹{:.0f})\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "attempts: {}\n"
        "solver keys: {}"
    ).format(
        "🟢 running" if engine.running else "🔴 idle",
        human_duration(snap["elapsed"]), snap["rounds"], snap["numbers_seen"],
        snap["wins"], snap["rate"], snap["fails"], snap["skipped"],
        snap["already"], store.count_vouchers(), store.total_balance(),
        _esc(top), len(engine.solver.keys()),
    )


def panel_report_text(results: list[dict]) -> str:
    if not results:
        return "🔍 <b>Panel check</b>\n\nkoi panel nahi."
    lines = ["🔍 <b>Real panel check</b>", "━━━━━━━━━━━━━━━━━━━━"]
    for index, item in enumerate(results, 1):
        label = _esc(item.get("label") or item.get("panel", "?"))
        if not item.get("ok"):
            lines.append("{}. <code>{}</code>\n   ❌ {}".format(
                index, label, _esc(item.get("error") or "unreadable")))
            continue
        online = item.get("online", 0)
        fresh = item.get("fresh", 0)
        if online == 0:
            status = "☠️ DEAD (0 online)"
        elif fresh == 0:
            status = "😴 online but no fresh sms"
        else:
            status = "✅ LIVE"
        newest = item.get("newest_min")
        newest_txt = human_age(newest) if newest is not None else "-"
        lines.append(
            "{}. <code>{}</code> — {}\n"
            "   root {} · devices {} · online <b>{}</b>\n"
            "   fresh <b>{}</b> · numbers <b>{}</b> · newest {}\n"
            "   {}s".format(
                index, label, status, _esc(item.get("root") or "-"),
                item.get("devices", 0), online, fresh,
                item.get("phones", 0), newest_txt, item.get("elapsed", "?")))
    return "\n".join(lines)


def help_text() -> str:
    return (
        "🖤 <b>Sable Claim Engine</b>\n\n"
        "<b>commands</b>\n"
        "/start — menu\n"
        "/stats — live stats\n"
        "/panels — panel list\n"
        "/keys — solver keys\n"
        "/claims — last claims\n"
        "/export — claims.txt\n"
        "/check &lt;number&gt; — manual claim\n"
        "/auto &lt;number&gt; — auto claim from panel\n"
        "/id — your telegram id\n\n"
        "<b>quick</b>\n"
        "just send a 10-digit number → OTP flow."
    )


__all__ = [
    "main_text", "panels_text", "keys_text", "claims_text",
    "settings_text", "stats_text", "help_text", "panel_report_text",
]
