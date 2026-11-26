"""Telegram UI — thin layer over the Engine. All business logic lives in sable/."""

from __future__ import annotations

import csv
import io
import re
import threading
import time
from typing import Any, Callable

import telebot
from telebot import types
from telebot.apihelper import ApiTelegramException

from ..client import ApiError
from ..config import Config
from ..engine import Engine
from ..solver import SolverError
from ..store import Store
from ..utils import extract_panels, normalize_phone
from . import keyboards as kb
from . import views


def _esc(text: Any) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


SETTING_RULES: dict[str, tuple[int, int, str]] = {
    "workers": (1, 500, "workers (1-500):"),
    "otp_wait": (15, 600, "otp wait seconds (15-600):"),
    "max_age_min": (5, 10080, "max device age minutes (5-10080):"),
    "round_delay": (0, 3600, "round delay seconds (0-3600):"),
    "retry_ttl_min": (0, 10080, "retry ttl minutes (0-10080):"),
}


class BotApp:
    def __init__(self, cfg: Config, engine: Engine, store: Store):
        self.cfg = cfg
        self.engine = engine
        self.store = store
        self.bot = telebot.TeleBot(cfg.token, threaded=True, num_threads=16)
        self.states: dict[int, dict[str, Any]] = {}
        self._state_lock = threading.Lock()
        self._dash_tokens: dict[int, object] = {}
        self._last_chat: int | None = cfg.owner_id or None
        self.engine.notifier = self._notify_owner
        self.engine.on_panel_done = self._on_panel_done
        self._register()

    # ── helpers ──────────────────────────────────────────────────────────
    def _allowed(self, user_id: int) -> bool:
        return not self.cfg.owner_id or user_id == self.cfg.owner_id

    def _state(self, uid: int) -> dict[str, Any]:
        with self._state_lock:
            return dict(self.states.get(uid, {}))

    def _set_state(self, uid: int, **data: Any) -> None:
        with self._state_lock:
            self.states[uid] = data

    def _pop_state(self, uid: int) -> dict[str, Any] | None:
        with self._state_lock:
            return self.states.pop(uid, None)

    def _send(self, chat_id: int, text: str, markup=None) -> Any:
        try:
            return self.bot.send_message(
                chat_id, text, parse_mode="HTML", reply_markup=markup,
                disable_web_page_preview=True)
        except ApiTelegramException:
            return None

    def _edit(self, chat_id: int, message_id: int, text: str, markup=None) -> None:
        try:
            self.bot.edit_message_text(
                text, chat_id, message_id, parse_mode="HTML",
                reply_markup=markup, disable_web_page_preview=True)
        except ApiTelegramException:
            pass

    def _notify_owner(self, text: str) -> None:
        target = self.cfg.owner_id or self._last_chat
        if not target:
            return
        try:
            self.bot.send_message(target, text, parse_mode="HTML",
                                  disable_web_page_preview=True)
        except ApiTelegramException:
            pass

    def _on_panel_done(self, idx: int, total: int, panel: str, delta_wins: int) -> None:
        target = self.cfg.owner_id or self._last_chat
        if not target:
            return
        label = self.engine.reader.label(panel)
        total_claims = self.store.count_vouchers()
        msg = (
            "📊 <b>Progress [{}/{}]</b>\n"
            "🗂 <code>{}</code>\n"
            "🔥 Is panel me wins: <b>{}</b> · Total saved: <b>{}</b>"
        ).format(idx, total, _esc(label), delta_wins, total_claims)
        self._send(target, msg)
        if delta_wins > 0:
            self._send_export(target, "txt")

    def _bg(self, fn: Callable[..., Any], *args: Any) -> None:
        threading.Thread(target=fn, args=args, daemon=True).start()

    # ── registration ─────────────────────────────────────────────────────
    def _register(self) -> None:
        handlers = {
            ("start", "menu"): self.cmd_start,
            ("help",): self.cmd_help,
            ("id",): self.cmd_id,
            ("stats",): self.cmd_stats,
            ("panels",): self.cmd_panels,
            ("keys",): self.cmd_keys,
            ("claims",): self.cmd_claims,
            ("export",): self.cmd_export,
            ("check",): self.cmd_check,
            ("auto",): self.cmd_auto,
            ("broadcast",): self.cmd_broadcast,
            ("users",): self.cmd_users,
        }
        for names, fn in handlers.items():
            self.bot.message_handler(commands=list(names))(fn)
        self.bot.message_handler(func=lambda m: True)(self.on_text)
        self.bot.callback_query_handler(func=lambda c: True)(self.on_cb)

    # ── commands ─────────────────────────────────────────────────────────
    def cmd_start(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._last_chat = message.chat.id
        self.store.touch_user(message.chat.id, message.from_user.username or "")
        self._send(message.chat.id, views.main_text(self.engine, self.store),
                   kb.main_kb(self.engine, self.store))

    def cmd_help(self, message: types.Message) -> None:
        self._send(message.chat.id, views.help_text(), kb.back_kb())

    def cmd_id(self, message: types.Message) -> None:
        self._send(message.chat.id, "id: <code>{}</code>".format(message.from_user.id))

    def cmd_stats(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._send(message.chat.id, views.stats_text(self.engine, self.store),
                   kb.back_kb())

    def cmd_panels(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._send(message.chat.id, views.panels_text(self.store, 0),
                   kb.panels_kb(self.store, 0))

    def cmd_keys(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._send(message.chat.id, views.keys_text(self.engine), kb.keys_kb(self.engine))

    def cmd_claims(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        total = self.store.count_vouchers()
        self._send(message.chat.id, views.claims_text(self.store, 0),
                   kb.claims_kb(total, 0))

    def cmd_export(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._send_export(message.chat.id, "txt")

    def cmd_check(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            self._send(message.chat.id, "usage: <code>/check 9876543210</code>")
            return
        phone = normalize_phone(parts[1])
        if not phone:
            self._send(message.chat.id, "❌ 10-digit number chahiye")
            return
        self._begin_check(message.chat.id, message.from_user.id, phone)

    def cmd_broadcast(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            self._set_state(message.from_user.id, step="broadcast_text")
            self._send(message.chat.id, "📣 broadcast text bhejo (HTML allowed):")
            return
        self._broadcast_worker(message.chat.id, parts[1])

    def cmd_users(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        self._send(message.chat.id, "👥 users: <b>{}</b>".format(
            self.store.user_count()))

    def cmd_auto(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            self._send(message.chat.id, "usage: <code>/auto 9876543210</code>")
            return
        phone = normalize_phone(parts[1])
        if not phone:
            self._send(message.chat.id, "❌ 10-digit number chahiye")
            return
        self._send(message.chat.id, "🔎 panel me number dhoondh raha hoon...")
        self._bg(self._auto_worker, message.chat.id, phone)

    # ── text ─────────────────────────────────────────────────────────────
    def on_text(self, message: types.Message) -> None:
        if not self._allowed(message.from_user.id):
            return
        uid, chat = message.from_user.id, message.chat.id
        self._last_chat = chat
        self.store.touch_user(chat, message.from_user.username or "")
        text = (message.text or "").strip()
        if not text:
            return
        state = self._state(uid)
        step = state.get("step")

        if step == "broadcast_text":
            self._pop_state(uid)
            self._set_state(uid, step="broadcast_confirm", text=text)
            self._send(chat, "📣 <b>preview</b>\n━━━━━━━━━━━━\n" + text[:3500],
                       kb.broadcast_kb())
            return

        if step == "panel_add":
            self._handle_panel_add(chat, uid, text)
            return
        if step == "key_add":
            self._handle_key_add(chat, uid, text)
            return
        if step == "claim_search":
            self._handle_claim_search(chat, uid, text)
            return
        if step and step.startswith("set:"):
            self._handle_setting(chat, uid, step.split(":", 1)[1], text)
            return
        if step == "check_otp":
            self._handle_otp(chat, uid, state, text)
            return

        urls = extract_panels(text)
        if urls:
            self._add_panels(chat, urls)
            self._bg(self._panel_report_worker, chat, urls)
            return

        phone = normalize_phone(text)
        if phone:
            self._begin_check(chat, uid, phone)
            return
        self._send(chat, views.main_text(self.engine, self.store),
                   kb.main_kb(self.engine, self.store))

    # ── callbacks ────────────────────────────────────────────────────────
    def _answer(self, call: types.CallbackQuery, text: str | None = None) -> None:
        try:
            self.bot.answer_callback_query(call.id, text or "")
        except ApiTelegramException:
            pass

    def on_cb(self, call: types.CallbackQuery) -> None:
        if not self._allowed(call.from_user.id):
            self._answer(call, "private bot")
            return
        chat = call.message.chat.id
        message_id = call.message.message_id
        self._last_chat = chat
        self.store.touch_user(chat, call.from_user.username or "")
        toast = self._dispatch_cb(call, call.data or "", chat, message_id)
        self._answer(call, toast)

    def _dispatch_cb(self, call: types.CallbackQuery, data: str,
                     chat: int, message_id: int) -> str | None:
        if data == "noop":
            return None

        if data == "menu":
            self._edit(chat, message_id, views.main_text(self.engine, self.store),
                       kb.main_kb(self.engine, self.store))
            return None

        if data == "dash":
            self._send(chat, self.engine.dashboard())
            return None

        if data == "start_scan":
            if self.engine.running:
                return "already running"
            if not self.store.get_settings().get("panels"):
                return "add a panel first"
            self.engine.start()
            self._spawn_dashboard(chat)
            return "started"

        if data == "stop_scan":
            self.engine.stop()
            self._dash_tokens.pop(chat, None)
            self._edit(chat, message_id, views.main_text(self.engine, self.store),
                       kb.main_kb(self.engine, self.store))
            return "stopping"

        if data == "stats":
            self._edit(chat, message_id, views.stats_text(self.engine, self.store),
                       kb.back_kb())
            return None

        if data == "settings":
            self._edit(chat, message_id, views.settings_text(self.store.get_settings()),
                       kb.settings_kb(self.store.get_settings()))
            return None

        if data.startswith("set:"):
            key = data.split(":", 1)[1]
            if key in SETTING_RULES:
                self._set_state(call.from_user.id, step="set:" + key)
                self._send(chat, SETTING_RULES[key][2])
            return None

        if data == "workers":
            self._set_state(call.from_user.id, step="set:workers")
            self._send(chat, SETTING_RULES["workers"][2])
            return None

        if data == "panels" or data.startswith("panels:"):
            page = int(data.split(":", 1)[1]) if ":" in data else 0
            self._edit(chat, message_id, views.panels_text(self.store, page),
                       kb.panels_kb(self.store, page))
            return None

        if data == "broadcast":
            self._set_state(call.from_user.id, step="broadcast_text")
            self._send(chat, "📣 broadcast text bhejo (HTML allowed):")
            return None

        if data == "bc_yes":
            state = self._state(call.from_user.id)
            text = state.get("text", "")
            self._pop_state(call.from_user.id)
            if not text:
                return "nothing to send"
            self._bg(self._broadcast_worker, chat, text)
            return "sending…"

        if data == "bc_no":
            self._pop_state(call.from_user.id)
            self._send(chat, "✖️ broadcast cancelled")
            return None

        if data == "panel_check":
            self._bg(self._panel_report_worker, chat, None)
            return "checking…"

        if data == "panel_add":
            self._set_state(call.from_user.id, step="panel_add")
            self._send(chat, "Firebase URL(s) bhejo — ek line me ek, jitne chahe.")
            return None

        if data == "panel_clear":
            self.store.update_settings(panels=[])
            self._edit(chat, message_id, views.panels_text(self.store, 0),
                       kb.panels_kb(self.store, 0))
            return "cleared"

        if data.startswith("panel_del:"):
            index = int(data.split(":", 1)[1])
            panels = list(self.store.get_settings().get("panels", []))
            removed = None
            if 0 <= index < len(panels):
                removed = panels.pop(index)
                self.store.update_settings(panels=panels)
            self._edit(chat, message_id, views.panels_text(self.store, 0),
                       kb.panels_kb(self.store, 0))
            return "removed {}".format(removed.split("//", 1)[-1]) if removed else "not found"

        if data == "keys":
            self._edit(chat, message_id, views.keys_text(self.engine),
                       kb.keys_kb(self.engine))
            return None

        if data == "key_add":
            self._set_state(call.from_user.id, step="key_add")
            self._send(chat, "SolverCF key(s) bhejo — space ya comma se multiple.")
            return None

        if data == "key_reset":
            self.engine.solver.reset_keys()
            self._edit(chat, message_id, views.keys_text(self.engine),
                       kb.keys_kb(self.engine))
            return "reset"

        if data == "key_bal":
            self._bg(self._refresh_balances, chat, message_id)
            return "checking…"

        if data.startswith("key_del:"):
            index = int(data.split(":", 1)[1])
            removed = self.engine.solver.remove_key(index)
            self._edit(chat, message_id, views.keys_text(self.engine),
                       kb.keys_kb(self.engine))
            return "key removed" if removed else "not found"

        if data == "claims" or data.startswith("claims:"):
            page = int(data.split(":", 1)[1]) if ":" in data else 0
            total = self.store.count_vouchers()
            self._edit(chat, message_id, views.claims_text(self.store, page),
                       kb.claims_kb(total, page))
            return None

        if data in ("export_txt", "export_csv"):
            self._bg(self._send_export, chat, "csv" if data.endswith("csv") else "txt")
            return "building…"

        if data == "claim_search":
            self._set_state(call.from_user.id, step="claim_search")
            self._send(chat, "number ya code ka part bhejo:")
            return None

        if data == "check":
            self._send(chat, "📱 10-digit number bhejo (ya /check 9876543210)")
            return None

        if data == "check_cancel":
            self._pop_state(call.from_user.id)
            self._edit(chat, message_id, "✖️ cancelled")
            return None

        if data == "claim_now":
            self._send(chat, "otp bhejo, claim khud ho jayega")
            return None
        return None

    # ── panel / key / search handlers ────────────────────────────────────
    def _handle_panel_add(self, chat: int, uid: int, text: str) -> None:
        urls = extract_panels(text)
        self._pop_state(uid)
        if not urls:
            self._send(chat, "❌ valid firebase URL nahi mila")
            return
        self._add_panels(chat, urls)
        self._bg(self._panel_report_worker, chat, urls)

    def _add_panels(self, chat: int, urls: list[str]) -> int:
        panels = list(self.store.get_settings().get("panels", []))
        added = [u for u in urls if u not in panels]
        if added:
            panels.extend(added)
            self.store.update_settings(panels=panels)
            self._send(chat, "✅ {} added · total {}".format(len(added), len(panels)))
        else:
            self._send(chat, "ℹ️ already added · total {}".format(len(panels)))
        return len(added)

    def _panel_report_worker(self, chat: int, panels: list[str] | None = None) -> None:
        targets = panels or list(self.store.get_settings().get("panels", []))
        if not targets:
            self._send(chat, "📋 koi panel nahi")
            return
        message = self._send(chat, "🔍 real check: {} panel(s)...".format(len(targets)))
        results = self.engine.inspect_panels(targets)
        text = views.panel_report_text(results)
        if message is not None:
            self._edit(chat, message.message_id, text, kb.panels_kb(self.store, 0))
        else:
            self._send(chat, text, kb.panels_kb(self.store, 0))

    def _handle_key_add(self, chat: int, uid: int, text: str) -> None:
        keys = [k.strip() for k in re.split(r"[\s,]+", text) if len(k.strip()) > 20]
        added = self.engine.solver.add_keys(keys)
        self._send(chat, "✅ {} key added · total {}".format(
            added, len(self.engine.solver.keys())))
        self._pop_state(uid)

    def _handle_claim_search(self, chat: int, uid: int, text: str) -> None:
        needle = re.sub(r"\D", "", text) or text.strip()
        rows = self.store.search_vouchers(needle)
        self._pop_state(uid)
        if not rows:
            self._send(chat, "🔎 kuch nahi mila")
            return
        lines = ["🔎 <b>Results</b> ({})\n".format(len(rows))]
        for row in rows:
            lines.append("📱 <code>{}</code> · 🎟 <code>{}</code> · 💰 {}".format(
                _esc(row["mobile"]), _esc(row["code"] or "-"),
                _esc(row["balance"] or "-")))
        self._send(chat, "\n".join(lines), kb.back_kb())

    def _handle_setting(self, chat: int, uid: int, key: str, text: str) -> None:
        if not text.isdigit() or key not in SETTING_RULES:
            self._send(chat, "❌ number chahiye")
            self._pop_state(uid)
            return
        low, high, _ = SETTING_RULES[key]
        value = int(text)
        if not low <= value <= high:
            self._send(chat, "❌ {} - {} ke beech".format(low, high))
            self._pop_state(uid)
            return
        self.store.update_settings(**{key: value})
        self._pop_state(uid)
        self._send(chat, "✅ {} = {}".format(key, value),
                   kb.settings_kb(self.store.get_settings()))

    def _refresh_balances(self, chat: int, message_id: int) -> None:
        self.engine.solver.refresh_all()
        self._edit(chat, message_id, views.keys_text(self.engine),
                   kb.keys_kb(self.engine))

    @staticmethod
    def _extract_otp(text: str) -> str:
        """Pull the OTP out of anything the user pastes."""
        direct = re.search(r"\b(\d{4,8})\b", text or "")
        if direct:
            return direct.group(1)
        digits = re.sub(r"\D", "", text or "")
        if 4 <= len(digits) <= 8:
            return digits
        return ""

    # ── single check flow ────────────────────────────────────────────────
    def _begin_check(self, chat: int, uid: int, phone: str) -> None:
        self._send(chat, "🔄 turnstile + otp +91{} ...".format(phone))
        self._bg(self._begin_check_worker, chat, uid, phone)

    def _begin_check_worker(self, chat: int, uid: int, phone: str) -> None:
        try:
            client = self.engine.begin_manual(phone)
        except (ApiError, SolverError, ValueError) as exc:
            self._send(chat, "❌ <code>{}</code>".format(_esc(str(exc)[:300])))
            return
        self._set_state(uid, step="check_otp", phone=phone, client=client)
        self._send(chat, "✅ OTP bheja +91{}\n\nOTP bhejo:".format(phone), kb.otp_kb())

    def _handle_otp(self, chat: int, uid: int, state: dict[str, Any], text: str) -> None:
        otp = self._extract_otp(text)
        if not otp:
            self._send(chat, "otp bhejo (4-8 digit):", kb.otp_kb())
            return
        client = state.get("client")
        phone = state.get("phone")
        if not client or not phone:
            self._pop_state(uid)
            self._send(chat, "❌ session gone, dobara bhejo")
            return
        self._pop_state(uid)
        self._send(chat, "🔄 verify + claim...")
        self._bg(self._finish_check_worker, chat, client, phone, otp)

    def _finish_check_worker(self, chat: int, client: Any, phone: str, otp: str) -> None:
        try:
            result = self.engine.finish_manual(client, phone, otp)
        except (ApiError, ValueError) as exc:
            self._send(chat, "❌ <code>{}</code>".format(_esc(str(exc)[:300])))
            return
        lines = [
            "🎉 <b>Claim done</b>",
            "📱 <code>{}</code>".format(phone),
            "🎟 <code>{}</code>".format(_esc(result["code"] or "-")),
            "💰 <b>{}</b>".format(_esc(result["balance"] or "-")),
        ]
        if result["link"]:
            lines.append("🔗 <a href=\"{}\">giftcard</a>".format(result["link"]))
        if result["duplicate"]:
            lines.append("<i>already tha db me</i>")
        self._send(chat, "\n".join(lines), kb.back_kb())

    def _auto_worker(self, chat: int, phone: str) -> None:
        status = self.engine.auto_claim(phone)
        if status == "claimed":
            self._send(chat, "✅ +91{} claimed — claims dekho".format(phone), kb.back_kb())
        elif status == "not_found":
            self._send(chat, "❌ number kisi live panel device me nahi mila")
        else:
            self._send(chat, "⚠️ status: {}".format(_esc(status)))

    # ── broadcast ────────────────────────────────────────────────────────
    def _broadcast_worker(self, chat: int, text: str) -> None:
        users = self.store.all_users()
        message = self._send(chat, "📣 sending to {} users…".format(len(users)))
        ok = fail = 0
        for user_id in users:
            try:
                self.bot.send_message(
                    user_id, text, parse_mode="HTML",
                    disable_web_page_preview=True)
                ok += 1
            except ApiTelegramException:
                try:
                    self.bot.send_message(user_id, text,
                                          disable_web_page_preview=True)
                    ok += 1
                except ApiTelegramException:
                    fail += 1
            time.sleep(0.05)
        summary = "📣 <b>broadcast done</b>\n✅ {} · ❌ {}".format(ok, fail)
        if message is not None:
            self._edit(chat, message.message_id, summary)
        else:
            self._send(chat, summary)

    # ── export ───────────────────────────────────────────────────────────
    def _send_export(self, chat: int, kind: str) -> None:
        rows = self.store.export_rows()
        if not rows:
            self._send(chat, "📂 koi claim nahi")
            return
        stamp = time.strftime("%Y%m%d_%H%M")
        if kind == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["mobile", "code", "balance", "link", "panel", "created_at"])
            for row in rows:
                writer.writerow([row["mobile"], row["code"], row["balance"],
                                 row["link"], row["panel"], row["created_at"]])
            data = buffer.getvalue().encode()
            name = "claims_{}.csv".format(stamp)
        else:
            data = "\n".join(
                "{} | {} | {} | {} | {}".format(
                    row["mobile"], row["code"] or "-", row["balance"] or "-",
                    row["link"] or "-", row["created_at"])
                for row in rows
            ).encode()
            name = "claims_{}.txt".format(stamp)
        try:
            self.bot.send_document(
                chat, io.BytesIO(data), visible_file_name=name, caption=name)
        except ApiTelegramException as exc:
            self._send(chat, "❌ export failed: {}".format(_esc(str(exc)[:120])))

    # ── live dashboard ───────────────────────────────────────────────────
    def _spawn_dashboard(self, chat: int) -> None:
        token = object()
        self._dash_tokens[chat] = token
        self._bg(self._dashboard_loop, chat, token)

    def _dashboard_loop(self, chat: int, token: object) -> None:
        message = self._send(chat, self.engine.dashboard())
        if message is None:
            return
        while self._dash_tokens.get(chat) is token and self.engine.running:
            time.sleep(2)
            self._edit(chat, message.message_id, self.engine.dashboard())
        self._edit(chat, message.message_id, self.engine.dashboard(),
                   kb.main_kb(self.engine, self.store))
        self._dash_tokens.pop(chat, None)

    # ── run ──────────────────────────────────────────────────────────────
    def run(self) -> None:
        while True:
            try:
                try:
                    self.bot.remove_webhook()
                except ApiTelegramException:
                    pass
                self.bot.infinity_polling(
                    timeout=15, long_polling_timeout=10, skip_pending=True)
                return
            except ApiTelegramException as exc:
                if getattr(exc, "error_code", None) == 401:
                    print("[bot] TELEGRAM_BOT_TOKEN invalid (401) — "
                          "set a real token in Railway variables", flush=True)
                    time.sleep(60)
                    continue
                print("[bot] telegram error: {}".format(exc), flush=True)
                time.sleep(15)


__all__ = ["BotApp"]
