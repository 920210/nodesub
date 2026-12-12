@echo off
chcp 65001 >nul
cd /d "%~dp0"
set XRAY_BIN=D:\V2Sub采集工具_独立版_源码+exe\v2rayN\bin\xray\xray.exe
set MAX_TOTAL=3000
set MAX_ALIVE=200
set BATCH=100
set TEST_TIMEOUT=4
python scripts\collect.py >> collect.log 2>&1
git add docs >> collect.log 2>&1
git -c user.name=920210 -c user.email=920210@users.noreply.github.com commit -q -m "auto: refresh nodes %date% %time%" >> collect.log 2>&1
git push -q origin master >> collect.log 2>&1
echo done %date% %time% >> collect.log
