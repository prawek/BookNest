@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto missing
if not exist "frontend\dist\index.html" goto missing
if not exist "voices\ru_RU-denis-medium.onnx" goto missing
if not exist "voices\en_US-ljspeech-medium.onnx" goto missing
if not exist "voices\ru_RU-denis-medium.onnx.json" goto missing
if not exist "voices\en_US-ljspeech-medium.onnx.json" goto missing
echo Open http://127.0.0.1:8000 in your browser.
".venv\Scripts\python.exe" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
pause
exit /b
:missing
echo Please run setup_booknest.bat first.
pause
exit /b 1
