@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist "cookie.txt" (
  echo [bili-dl] cookie.txt not found in this folder.
  echo Paste the browser Cookie header into cookie.txt as one line, then run again.
  pause
  exit /b 1
)
if exist "bili_dl.exe" (
  "bili_dl.exe" --cookie-file "cookie.txt" %*
) else (
  where python >nul 2>nul
  if errorlevel 1 goto nopy
  python "bili_dl.py" --cookie-file "cookie.txt" %*
)
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" echo [bili-dl] exit code %RC%
pause
exit /b %RC%
:nopy
echo Python 3 not found. Install Python 3.8+ or use bili_dl.exe in this folder.
pause
exit /b 1
