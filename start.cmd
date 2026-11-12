@echo off
setlocal
title group-quiz server
cd /d "%~dp0"

if not exist "app.py" (
  echo.
  echo [ERROR] app.py not found. Put start.cmd in the project root.
  echo.
  pause
  exit /b 1
)

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo [ERROR] python not found in PATH. Install Python or add it to PATH.
  echo.
  pause
  exit /b 1
)

REM For phone / LAN access, remove REM from the next line.
REM set "HOST=0.0.0.0"
if not defined HOST set "HOST=127.0.0.1"
if not defined PORT set "PORT=8787"

REM Keep this in sync with ACCESS_CODE in gq/auth.py (server reads gq/auth.py; this var is display-only).
set "ACCESS_CODE=gq-59782950608fc70f"

if "%HOST%"=="0.0.0.0" (set "OPEN_HOST=127.0.0.1") else (set "OPEN_HOST=%HOST%")

echo.
echo   group-quiz / group site
echo   Local: http://%OPEN_HOST%:%PORT%/?k=%ACCESS_CODE%
if "%HOST%"=="0.0.0.0" echo   LAN:   http://^<this-pc-ip^>:%PORT%/?k=%ACCESS_CODE%
echo   Pass:  %ACCESS_CODE%
echo   Stop:  Ctrl+C, or close this window
echo.

python app.py
set "EXITCODE=%ERRORLEVEL%"

echo.
if "%EXITCODE%"=="0" (
  echo Server stopped.
) else (
  echo Server exited with code %EXITCODE%. Check the error above.
)
pause
exit /b %EXITCODE%
