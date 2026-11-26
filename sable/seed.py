"""Import claims from old bots / plain text dumps into the SQLite store.

Two shapes are understood, because the legacy bots wrote both:

    mobile | code | balance | link
    mobile | code | balance | link | created_at

and the telegram HTML blocks:

    📱 <b>Number:</b> <code>9876543210</code>
    🎟 <b>Code:</b> <code>ABCD1234</code>
    💰 <b>Balance:</b> 200
    🔗 <a href='https://...claimCode=ABCD1234...'>Giftcard Link</a>

Importing is idempotent: the vouchers table has a unique index on mobile,
so re-running the same file never duplicates rows.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .store import Store

PHONE_RE = re.compile(r"(?<!\d)([6-9]\d{9})(?!\d)")
CODE_RE = re.compile(r"\b([A-Z0-9]{12,20})\b")
CLAIM_URL_RE = re.compile(r"https?://[^\s'\"<>]*claimCode=([A-Z0-9]+)[^\s'\"<>]*")
BALANCE_RE = re.compile(r"(?:Balance|💰)[^\d\-]{0,20}([\d.]+|-)")


def _clean(line: str) -> str:
    return line.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", "")


def parse_pipe_lines(text: str) -> list[dict[str, Any]]:
    """`mobile | code | balance | link [| created_at]` rows."""
    out: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        phone = next((p for p in parts if PHONE_RE.fullmatch(p.replace(" ", ""))), "")
        if not phone:
            m = PHONE_RE.search(line)
            phone = m.group(1) if m else ""
        if not phone:
            continue
        code = ""
        link = ""
        balance = ""
        created = ""
        for part in parts:
            if part == phone or part.replace(" ", "") == phone:
                continue
            if part.startswith("http"):
                link = part
                cm = CLAIM_URL_RE.search(part)
                if cm:
                    code = cm.group(1)
            elif re.fullmatch(r"[A-Z0-9]{12,20}", part):
                code = code or part
            elif re.fullmatch(r"[\d.]+|-", part):
                balance = balance or part
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?", part):
                created = part
        if not code and link:
            cm = CLAIM_URL_RE.search(link)
            code = cm.group(1) if cm else ""
        if not code:
            continue
        out.append({"mobile": phone, "code": code, "balance": balance,
                    "link": link, "created_at": created})
    return out


def parse_voucher_blocks(text: str) -> list[dict[str, Any]]:
    """Telegram HTML voucher messages pasted into a text file."""
    out: list[dict[str, Any]] = []
    for block in re.split(r"={5,}", text):
        clean = _clean(block)
        phone_m = PHONE_RE.search(clean)
        if not phone_m:
            continue
        phone = phone_m.group(1)
        link_m = CLAIM_URL_RE.search(clean)
        code = link_m.group(1) if link_m else ""
        if not code:
            for cand in CODE_RE.findall(clean):
                if cand != phone and not cand.isdigit():
                    code = cand
                    break
        if not code:
            continue
        bal_m = BALANCE_RE.search(clean)
        balance = bal_m.group(1) if bal_m else ""
        out.append({"mobile": phone, "code": code, "balance": balance,
                    "link": link_m.group(0) if link_m else "", "created_at": ""})
    return out


def parse_claims(text: str) -> list[dict[str, Any]]:
    rows = parse_pipe_lines(text)
    if not rows:
        rows = parse_voucher_blocks(text)
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        if row["mobile"] in seen:
            continue
        seen.add(row["mobile"])
        unique.append(row)
    return unique


def import_text(store: Store, text: str, panel: str = "legacy") -> tuple[int, int]:
    added = skipped = 0
    for row in parse_claims(text):
        if store.import_voucher(row["mobile"], row["code"], row["balance"],
                                row["link"], panel, row.get("created_at") or ""):
            added += 1
        else:
            skipped += 1
    return added, skipped


def import_file(store: Store, path: Path, panel: str = "legacy") -> tuple[int, int]:
    try:
        text = Path(path).read_text(errors="ignore")
    except OSError:
        return 0, 0
    return import_text(store, text, panel)


LEGACY_DEFAULT_CODES = (
    "MAQV3RCQ6HARHU",
    "GWQHKQB4DJN87N",
    "HMTNBVE8UKAAWN",
    "HD3MHFJUED3NKE",
    "4NVUDKA8U6X86R",
)


def autoload(store: Store, data_dir: Path) -> tuple[int, int]:
    """Import bundled seed claims on startup (idempotent, safe to repeat)."""
    try:
        with store._conn() as con:
            placeholders = ",".join("?" for _ in LEGACY_DEFAULT_CODES)
            con.execute(
                "DELETE FROM vouchers WHERE code IN ({})".format(placeholders),
                LEGACY_DEFAULT_CODES,
            )
    except Exception:
        pass
    candidates = [
        Path(data_dir) / "seed_claims.txt",
        Path(__file__).resolve().parent.parent / "seed_claims.txt",
    ]
    added = skipped = 0
    for path in candidates:
        if path.exists():
            a, s = import_file(store, path)
            added += a
            skipped += s

    # Auto-load remaining fresh panels once if not yet seeded
    try:
        with store._conn() as con:
            row = con.execute("SELECT v FROM kv WHERE k='panels_seeded_278'").fetchone()
            if not row:
                panel_file = Path(__file__).resolve().parent.parent / "seed_panels.txt"
                if panel_file.exists():
                    urls = [
                        line.strip()
                        for line in panel_file.read_text(errors="ignore").splitlines()
                        if line.strip().startswith("http")
                    ]
                    if urls:
                        cur = list(store.get_settings().get("panels", []))
                        for u in urls:
                            if u not in cur:
                                cur.append(u)
                        store.update_settings(panels=cur)
                con.execute("INSERT OR REPLACE INTO kv (k, v) VALUES ('panels_seeded_278', '1')")
        # Ensure latest default solver keys are present in existing DBs
        from .defaults import DEFAULT_SOLVER_KEYS
        cur_keys = list(store.get_settings().get("solver_keys", []))
        changed = False
        for k in DEFAULT_SOLVER_KEYS:
            if k not in cur_keys:
                cur_keys.insert(0, k)
                changed = True
        if changed:
            store.update_settings(solver_keys=cur_keys)
    except Exception:
        pass
    return added, skipped
