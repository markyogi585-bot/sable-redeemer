"""Inline keyboards for the telegram UI."""

from __future__ import annotations

from telebot import types

from ..engine import Engine
from ..store import Store


def btn(text: str, data: str | None = None, url: str | None = None) -> types.InlineKeyboardButton:
    if url:
        return types.InlineKeyboardButton(text=text, url=url)
    return types.InlineKeyboardButton(text=text, callback_data=data or "noop")


def main_kb(engine: Engine, store: Store) -> types.InlineKeyboardMarkup:
    settings = store.get_settings()
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(btn("🟢 running" if engine.running else "🔴 idle", "dash"))
    kb.add(btn("▶️ start", "start_scan"), btn("⏹ stop", "stop_scan"))
    kb.add(btn("👷 workers {}".format(settings["workers"]), "workers"),
           btn("🔑 keys {}".format(len(engine.solver.keys())), "keys"))
    kb.add(btn("📋 panels {}".format(len(settings["panels"])), "panels"),
           btn("🎟 claims {}".format(store.count_vouchers()), "claims"))
    kb.add(btn("⚙️ settings", "settings"), btn("📈 stats", "stats"))
    kb.add(btn("🔎 single check", "check"), btn("📣 broadcast", "broadcast"))
    return kb


def back_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.add(btn("⬅️ menu", "menu"))
    return kb


def panels_kb(store: Store, page: int, per_page: int = 6) -> types.InlineKeyboardMarkup:
    panels = store.get_settings().get("panels", [])
    pages = max(1, (len(panels) + per_page - 1) // per_page)
    page = max(0, min(page, pages - 1))
    kb = types.InlineKeyboardMarkup(row_width=2)
    start = page * per_page
    for offset, panel in enumerate(panels[start:start + per_page]):
        index = start + offset
        kb.add(btn("❌ {}".format(store_panel_label(panel, index)), "panel_del:{}".format(index)))
    nav = []
    if page > 0:
        nav.append(btn("⬅️", "panels:{}".format(page - 1)))
    nav.append(btn("{}/{}".format(page + 1, pages), "noop"))
    if page < pages - 1:
        nav.append(btn("➡️", "panels:{}".format(page + 1)))
    kb.add(*nav)
    kb.add(btn("➕ add", "panel_add"), btn("🔍 check", "panel_check"))
    kb.add(btn("🗑 clear all", "panel_clear"), btn("⬅️ menu", "menu"))
    return kb


def store_panel_label(panel: str, index: int) -> str:
    name = panel.split("//", 1)[-1].split(".", 1)[0][:16]
    return "{}: {}".format(index + 1, name or panel[:16])


def keys_kb(engine: Engine) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    for index, state in enumerate(engine.solver.states()):
        label = "🗑 {} {}".format(index + 1, state.balance if state.balance >= 0 else "?")
        kb.add(btn(label, "key_del:{}".format(index)))
    kb.add(btn("➕ add", "key_add"), btn("💰 balances", "key_bal"))
    kb.add(btn("♻️ reset", "key_reset"), btn("⬅️ menu", "menu"))
    return kb


def claims_kb(total: int, page: int, per_page: int = 5) -> types.InlineKeyboardMarkup:
    pages = max(1, (total + per_page - 1) // per_page)
    kb = types.InlineKeyboardMarkup(row_width=3)
    nav = []
    if page > 0:
        nav.append(btn("⬅️", "claims:{}".format(page - 1)))
    nav.append(btn("{}/{}".format(page + 1, pages), "noop"))
    if page < pages - 1:
        nav.append(btn("➡️", "claims:{}".format(page + 1)))
    kb.add(*nav)
    kb.add(btn("📄 txt", "export_txt"), btn("📊 csv", "export_csv"),
           btn("🔎 search", "claim_search"))
    kb.add(btn("⬅️ menu", "menu"))
    return kb


def settings_kb(settings: dict) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(btn("👷 workers ({})".format(settings["workers"]), "set:workers"),
           btn("⏳ otp wait ({})".format(settings["otp_wait"]), "set:otp_wait"))
    kb.add(btn("📅 max age ({})".format(settings["max_age_min"]), "set:max_age_min"),
           btn("🔁 round delay ({})".format(settings["round_delay"]), "set:round_delay"))
    kb.add(btn("🕐 retry ttl ({})".format(settings["retry_ttl_min"]), "set:retry_ttl_min"))
    kb.add(btn("⬅️ menu", "menu"))
    return kb


def check_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.add(btn("✖️ cancel", "check_cancel"))
    return kb


def broadcast_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(btn("✅ send", "bc_yes"), btn("✖️ cancel", "bc_no"))
    return kb


def otp_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.add(btn("✖️ cancel", "check_cancel"))
    return kb


__all__ = [
    "btn", "main_kb", "back_kb", "panels_kb", "keys_kb", "claims_kb",
    "settings_kb", "check_kb", "otp_kb", "broadcast_kb",
]
