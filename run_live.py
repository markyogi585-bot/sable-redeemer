"""Pick the freshest live number and redeem the voucher in one process."""

from __future__ import annotations

import concurrent.futures as cf
import sys

sys.path.insert(0, "/tmp/opencode/wohoo")

from sable.amazon import AmazonError, AmazonRedeemer
from sable.config import Config
from sable.firebase import PanelReader
from sable.logbus import LogBus
from sable.store import Store

CODE = "4GAQWK7AJR4JDE"
PANEL_FILE = "/tmp/opencode/wohoo/seed_panels.txt"

cfg = Config.load()
store = Store(cfg.db_path)
log = LogBus(cfg.log_path, echo=True)
reader = PanelReader(cfg, log)

panels = [line.strip() for line in open(PANEL_FILE) if line.strip()][:80]


def probe(panel):
    try:
        devices = reader.devices(panel, 15)
    except Exception:
        return []
    out = []
    for device in devices:
        if device.age_min is None or device.age_min > 12:
            continue
        for phone, score in device.phones[:2]:
            out.append((device.age_min, score, panel, phone, device.client_id))
    return out


candidates = []
with cf.ThreadPoolExecutor(24) as pool:
    for found in pool.map(probe, panels):
        candidates.extend(found)

candidates.sort(key=lambda c: (c[0], -c[1]))
print("candidates:", len(candidates))
for cand in candidates[:8]:
    print("  age={:.1f}m score={:.0f} +91{} {}".format(
        cand[0], cand[1], cand[3], PanelReader.label(cand[2])))

redeemer = AmazonRedeemer(cfg, store, reader, log, headed=False, timeout_ms=40000)

for age, score, panel, phone, client_id in candidates[:6]:
    if store.voucher_used(CODE):
        print("voucher already used — stopping")
        break
    print("\n=== trying +91{} on {} ===".format(phone, PanelReader.label(panel)))
    try:
        result = redeemer.redeem(CODE, phone, convert=False, panel=panel)
    except AmazonError as exc:
        print("  failed:", str(exc)[:180])
        continue
    except Exception as exc:  # noqa: BLE001
        print("  crash:", str(exc)[:180])
        continue
    print("  RESULT:", result)
    break
