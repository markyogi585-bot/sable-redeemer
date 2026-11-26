# Sable Redeemer - RDP Setup & Execution Guide

This package contains the complete Amazon voucher redemption & Google Play recharge engine with BrightData Scraping Browser integration and 580+ active Firebase panels.

---

## 🤖 Instructions for Antigravity AI on RDP

If you are running Antigravity (or Claude / Cursor / Codex) on the RDP, provide this single prompt to the agent:

```text
Please set up and run sable_redeemer:
1. Ensure Python 3.10+ and requirements from requirements.txt are installed.
2. Run `playwright install chromium`.
3. Load panels from seed_panels.txt into sable.db.
4. Run `python cli.py doctor` to verify BrightData and network status.
5. Execute voucher redeem for NQDU6TKYVKD4NP:
   `python cli.py redeem --code NQDU6TKYVKD4NP --auto`
```

---

## ⚡ Quick One-Click Setup (Manual)

### Windows RDP:
1. Double-click **`setup_windows.bat`**.
   - It will automatically check/download Python if missing.
   - Install all required libraries (`playwright`, `requests`, etc.).
   - Install Playwright Chromium.
   - Import 580+ Firebase panels into the local SQLite database.
   - Run `python cli.py doctor` to verify health.
2. Double-click **`run_redeem.bat`** to start redeeming vouchers!

### Linux RDP / VPS:
```bash
chmod +x setup_linux.sh
./setup_linux.sh
```

---

## 🛠️ CLI Commands & Usage

### 1. Check System Health & BrightData Connection
```bash
python cli.py doctor
```
*Expected: BrightData status shows `active (customer: hl_ea19b5e3)` and Woohoo/Telegram network checks pass.*

### 2. Redeem Voucher (Automated with BrightData & Firebase OTP)
```bash
python cli.py redeem --code NQDU6TKYVKD4NP --auto --tries 5 --max-age 30
```

### 3. Redeem Voucher with a Specific Phone Number
```bash
python cli.py redeem --code NQDU6TKYVKD4NP --phone 9876543210 --password "YourPassword"
```

### 4. Interactive Headed Mode (Opens Browser Window on RDP Screen)
```bash
python cli.py redeem --code NQDU6TKYVKD4NP --manual-login --headed
```

### 5. Disable BrightData (Use purely local IP)
```bash
python cli.py redeem --no-brightdata --code NQDU6TKYVKD4NP --phone 9876543210
```

---

## 📁 Package Contents
- `sable/amazon.py` - BrightData CDP Scraping Browser (`wss://...:9222`) & Amazon redemption automation.
- `sable/cli.py` - CLI commands with `--brightdata` flags.
- `sable/config.py` & `sable/defaults.py` - Configuration and BrightData API key bindings (`b0e1047e-573a-4f24-8f31-4117d716305c`).
- `seed_panels.txt` - 582 curated, unique Firebase panels.
- `setup_windows.bat` & `setup_linux.sh` - Automated installation scripts.
- `run_redeem.bat` - Interactive Windows launcher.
