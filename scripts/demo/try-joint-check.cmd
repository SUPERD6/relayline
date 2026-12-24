@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
set "ERRORLEVEL="
echo relayline   /   Try a joint check
echo Two scripted workers. Local Git only. No model calls.
echo.
python.exe -I -S -B "%~dp0joint_check.py"
if not "%ERRORLEVEL%"=="0" (
    echo.
    echo Demo failed. Check the message above.
    echo Use Python 3.11 or newer and Git on PATH, and extract the entire source ZIP.
    pause
    exit /b 1
)
echo.
pause
exit /b 0
