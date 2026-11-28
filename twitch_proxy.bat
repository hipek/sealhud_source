@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1
if errorlevel 1 goto check_python

py -3.14 --version >nul 2>&1
if not errorlevel 1 goto launch_py314
py -3.13 --version >nul 2>&1
if not errorlevel 1 goto launch_py313

:check_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3, 13), (3, 14)) else 1)" >nul 2>&1
if errorlevel 1 goto no_supported_python
python backend\twitch_proxy\server.py
exit /b %ERRORLEVEL%

:launch_py314
py -3.14 backend\twitch_proxy\server.py
exit /b %ERRORLEVEL%

:launch_py313
py -3.13 backend\twitch_proxy\server.py
exit /b %ERRORLEVEL%

:no_python
echo Python 3.13 or 3.14 was not found. Install Python and enable the Python Launcher or add Python to PATH.
exit /b 1

:no_supported_python
echo Python was found, but version 3.13 or 3.14 is required.
exit /b 1
