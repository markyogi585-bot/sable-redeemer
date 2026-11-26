@echo off
setlocal
title Sable Redeem Voucher
cls
echo ========================================================
echo                 Sable Amazon Redeemer
echo ========================================================
echo.
set /p CODE="Enter Voucher Code (Press ENTER for NQDU6TKYVKD4NP): "
if "%CODE%"=="" set CODE=NQDU6TKYVKD4NP

echo.
echo Select Mode:
echo   [1] Auto-pick fresh phone from 580+ Firebase panels (Default)
echo   [2] Enter specific phone number manually
echo   [3] Headed browser (show browser window on screen)
echo.
set /p CHOICE="Choose [1-3] (Default 1): "

if "%CHOICE%"=="2" (
    set /p PHONE="Enter Phone Number: "
    set /p PASS="Enter Amazon Password (or leave blank if OTP login): "
    if "%PASS%"=="" (
        python cli.py redeem --code %CODE% --phone %PHONE%
    ) else (
        python cli.py redeem --code %CODE% --phone %PHONE% --password %PASS%
    )
) else if "%CHOICE%"=="3" (
    python cli.py redeem --code %CODE% --headed --manual-login
) else (
    python cli.py redeem --code %CODE% --auto --tries 5 --max-age 30
)

echo.
pause
