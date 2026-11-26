@echo off
setlocal enabledelayedexpansion
title Sable Redeemer - One-Click Automated Setup for Windows RDP

echo ========================================================
echo    Sable Redeemer - Automated Setup for Windows RDP
echo ========================================================
echo.

:: 1. Check Python installation
where python >nul 2>nul
if %ERRORLEVEL% equ 0 (
    echo [OK] Python is already installed:
    python --version
) else (
    echo [*] Python not detected. Downloading Python 3.11.9 for Windows...
    powershell -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; (New-Object System.Net.WebClient).DownloadFile('https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe', '$env:TEMP\python_installer.exe')"
    if exist "%TEMP%\python_installer.exe" (
        echo [*] Installing Python silently with PATH enabled...
        "%TEMP%\python_installer.exe" /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
        timeout /t 5 >nul
        del "%TEMP%\python_installer.exe"
        set "PATH=%ProgramFiles%\Python311;%ProgramFiles%\Python311\Scripts;%LocalAppData%\Programs\Python\Python311;%LocalAppData%\Programs\Python\Python311\Scripts;%PATH%"
    ) else (
        echo [!] Failed to download Python. Please install Python manually from python.org.
        pause
        exit /b 1
    )
)

echo.
echo [*] Upgrading pip and installing required dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if %ERRORLEVEL% neq 0 (
    echo [!] Pip install failed. Retrying with --user flag...
    python -m pip install --user -r requirements.txt
)

echo.
echo [*] Installing Playwright Chromium browser...
python -m playwright install chromium

echo.
echo [*] Importing 580+ Firebase panels into database...
python -c "from sable.config import Config; from sable.store import Store; cfg = Config.load(); store = Store(cfg.db_path); panels = [l.strip() for l in open('seed_panels.txt') if l.strip()]; store.update_settings(panels=panels); print(f'Successfully loaded {len(panels)} Firebase panels into database!')"

echo.
echo ========================================================
echo               Running System Diagnostics
echo ========================================================
python cli.py doctor

echo.
echo ========================================================
echo      SETUP COMPLETE! Everything is ready to redeem.
echo ========================================================
echo.
echo Quick commands:
echo   - Redeem with BrightData auto:
echo       python cli.py redeem --code NQDU6TKYVKD4NP --auto
echo.
echo   - Redeem with specific number:
echo       python cli.py redeem --code NQDU6TKYVKD4NP --phone 9876543210
echo.
pause
