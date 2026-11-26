#!/usr/bin/env bash
set -e

echo "========================================================"
echo "    Sable Redeemer - Automated Setup for Linux RDP"
echo "========================================================"
echo

# 1. Package manager check & Python install
if ! command -v python3 &>/dev/null; then
    echo "[*] Installing Python3..."
    if command -v apt-get &>/dev/null; then
        sudo apt-get update && sudo apt-get install -y python3 python3-pip python3-venv
    elif command -v yum &>/dev/null; then
        sudo yum install -y python3 python3-pip
    fi
fi

echo "[OK] Python: $(python3 --version)"

# 2. Virtual environment setup (optional but recommended)
if [ ! -d "venv" ]; then
    python3 -m venv venv || true
fi
if [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
fi

# 3. Pip install
echo "[*] Installing dependencies..."
pip install --upgrade pip
pip install -r requirements.txt

# 4. Playwright install
echo "[*] Installing Playwright Chromium..."
playwright install chromium || python3 -m playwright install chromium
if command -v playwright &>/dev/null; then
    playwright install-deps chromium || true
fi

# 5. Load panels
echo "[*] Loading 580+ Firebase panels into database..."
python3 -c "from sable.config import Config; from sable.store import Store; cfg = Config.load(); store = Store(cfg.db_path); panels = [l.strip() for l in open('seed_panels.txt') if l.strip()]; store.update_settings(panels=panels); print(f'Loaded {len(panels)} Firebase panels into database!')"

# 6. Doctor check
echo
echo "========================================================"
echo "               Running System Diagnostics"
echo "========================================================"
python3 cli.py doctor

echo
echo "========================================================"
echo "      SETUP COMPLETE! Everything is ready to redeem."
echo "========================================================"
