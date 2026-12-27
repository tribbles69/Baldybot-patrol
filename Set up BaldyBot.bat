@echo off
cd /d "%~dp0"
if not exist "patrol.py" (
  echo Extract the whole ZIP first, then run this from the extracted folder.
  pause
  exit /b 1
)
where py >nul 2>nul
if errorlevel 1 (
  echo Python isn't installed. Installing it now...
  winget install -e --id Python.Python.3.12 --scope user
  echo.
  echo When that has finished, close this window and double-click "Set up BaldyBot" again.
  pause
  exit /b
)
py -3 laptop.py --install
pause
