@echo off
rem Find python.exe on PATH only. A bare `python` here would make cmd.exe look in the current directory first, and that
rem is often an untrusted task repo with its own python.exe / python.bat (#754). The `~$PATH:` form skips the current
rem directory itself, but an EMPTY PATH entry (a leading `;`, a `;;` in the middle, often from joining the system and
rem the user PATH) or a `.` entry resolves to it, so a python.exe found in the current directory is refused below.
rem The helper variables are cleared on the last line (cmd.exe expands the line before running it), so ccx and the
rem programs it starts get the environment they were given.
rem cmd.exe ends the command line of a batch file at its first line break, so the arguments below lack the rest of a text of
rem several lines. ccx gets the whole line beside it (CCX_CMDLINE, taken out of the environment again) and puts the rest back, or
rem refuses (#1837, ccx/cmdline.py). Read with delayed expansion, which is off again below: it would eat a `!` there.
setlocal EnableDelayedExpansion
set "CCX_CMDLINE=?"
set "CCX_CMDLINE=!CMDCMDLINE!"
setlocal DisableDelayedExpansion
set "CCX_PY="
for %%P in (python.exe) do set "CCX_PY=%%~$PATH:P"
if not defined CCX_PY (echo ccx needs Python 3.11 or newer, available on PATH as python.exe; a python.bat/python.cmd shim is not used here, run "python ccx.py" instead 1>&2 & exit /b 1)
set "CCX_PYDIR="
for %%D in ("%CCX_PY%") do set "CCX_PYDIR=%%~dpD"
set "CCX_CWD=%CD%"
if not "%CCX_CWD:~-1%"=="\" set "CCX_CWD=%CCX_CWD%\"
if /i "%CCX_PYDIR%"=="%CCX_CWD%" echo ccx will not run the python.exe in the current directory, %CCX_PY% : an empty or "." entry in PATH points there. Fix PATH, or run "python ccx.py" 1>&2 & exit /b 1
"%CCX_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>nul || (echo ccx needs Python 3.11 or newer, available on PATH as python.exe 1>&2 & exit /b 1)
set "CCX_PY=" & set "CCX_PYDIR=" & set "CCX_CWD=" & "%CCX_PY%" -X utf8 "%~dp0..\ccx.py" %*
