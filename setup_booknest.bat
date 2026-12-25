@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto deps
py -3.12 -m venv .venv
if errorlevel 1 python -m venv .venv
if errorlevel 1 goto failed
:deps
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install -r backend/requirements.txt
if errorlevel 1 goto failed
"%PY%" -m pip install "numpy<3"
if errorlevel 1 goto failed
"%PY%" -m pip install "torch==2.6.0" --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 goto failed
"%PY%" -m backend.app.silero install
if errorlevel 1 goto failed
"%PY%" -m backend.app.speech_engine
if errorlevel 1 goto failed
pushd frontend
call npm.cmd install
if errorlevel 1 goto failed
call npm.cmd run build
if errorlevel 1 goto failed
popd
echo Ready. Launch start_booknest.bat.
pause
exit /b 0
:failed
echo Setup failed. See the error above.
pause
exit /b 1
