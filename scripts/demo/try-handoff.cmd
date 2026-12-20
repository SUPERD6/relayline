@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "ERRORLEVEL="
echo relayline   /   Local MCP handoff
echo Two scripted peers. No setup, accounts or model calls.
echo.
python.exe -I -S -B "%~dp0mcp_handoff.py"
if not "%ERRORLEVEL%"=="0" (
    echo.
    echo Demo failed. Check that Python 3.11 or newer is on PATH
    echo and that you extracted the entire source ZIP.
    pause
    exit /b 1
)
echo.
pause
exit /b 0
