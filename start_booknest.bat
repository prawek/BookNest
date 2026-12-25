@echo off
cd /d "%~dp0"
docker run --rm -p 127.0.0.1:10000:10000 -v booknest-data:/data -e DATABASE_URL=sqlite:////data/booknest.db booknest
pause
