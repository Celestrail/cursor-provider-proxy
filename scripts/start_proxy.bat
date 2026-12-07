@echo off
REM Start cursor-provider-proxy on port 18083
REM This script is called from the Windows Startup folder

cd /d "__PROXY_HOME__"

python proxy.py >> proxy.watchdog.out.log 2>> proxy.watchdog.err.log

