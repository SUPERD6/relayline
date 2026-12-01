@echo off
rem Find python.exe on PATH only. A bare `python` here would make cmd.exe look in the current directory first, and that
rem is often an untrusted task repo with its own python.exe / python.bat (#754). The `~$PATH:` form searches PATH alone.
rem The helper variable is cleared on the last line (cmd.exe expands the line before running it), so ccx and the
rem programs it starts get the environment they were given.
setlocal
set "CCX_PY="
for %%P in (python.exe) do set "CCX_PY=%%~$PATH:P"
if not defined CCX_PY (echo ccx needs Python 3.11 or newer, available on PATH as python.exe 1>&2 & exit /b 1)
"%CCX_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>nul || (echo ccx needs Python 3.11 or newer, available on PATH as python.exe 1>&2 & exit /b 1)
set "CCX_PY=" & "%CCX_PY%" -X utf8 "%~dp0..\ccx.py" %*
