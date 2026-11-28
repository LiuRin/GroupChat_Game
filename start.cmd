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

REM Display-only: resolve the access code the same way gq/auth.py does
REM (env GQ_ACCESS_CODE -> gq\secrets_local.py -> placeholder CHANGE_ME).
if not defined ACCESS_CODE (
  if exist "gq\secrets_local.py" (
    for /f "usebackq tokens=2 delims== " %%A in (`findstr /b "ACCESS_CODE" "gq\secrets_local.py"`) do set "ACCESS_CODE=%%~A"
  )
)
if not defined ACCESS_CODE set "ACCESS_CODE=CHANGE_ME"

if "%HOST%"=="0.0.0.0" (set "OPEN_HOST=127.0.0.1") else (set "OPEN_HOST=%HOST%")

echo.
echo   group-quiz / group site
echo   Local: http://%OPEN_HOST%:%PORT%/?k=%ACCESS_CODE%
if "%HOST%"=="0.0.0.0" echo   LAN:   http://^<this-pc-ip^>:%PORT%/?k=%ACCESS_CODE%
echo   Pass:  %ACCESS_CODE%
if "%ACCESS_CODE%"=="CHANGE_ME" echo   [HINT] Gate is on the placeholder. Set GQ_SECRET/GQ_ACCESS_CODE or create gq\secrets_local.py (see gq\secrets_local.example.py).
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
