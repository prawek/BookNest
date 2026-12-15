@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r backend/requirements.txt
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m backend.app.piper_speech --download
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m backend.app.silero_ru
if errorlevel 1 exit /b 1
pushd frontend
call npm.cmd install
if errorlevel 1 (
  popd
  exit /b 1
)
call npm.cmd run build
if errorlevel 1 (
  popd
  exit /b 1
)
popd
echo Setup is complete. Run start_booknest.bat.
pause
