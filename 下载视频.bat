@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist "bili_dl.exe" (
  "bili_dl.exe" %*
) else (
  where python >nul 2>nul
  if errorlevel 1 goto nopy
  python "bili_dl.py" %*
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
