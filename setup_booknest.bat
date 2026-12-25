@echo off
cd /d "%~dp0"
docker build -t booknest .
pause
