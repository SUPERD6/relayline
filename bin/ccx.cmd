@echo off
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>nul || (echo ccx needs Python 3.11 or newer, available on PATH as "python" 1>&2 & exit /b 1)
python -X utf8 "%~dp0..\ccx.py" %*
