@echo off
start "UniVoice Backend" cmd /k "cd /d %~dp0backend && uvicorn main:app --reload"
start "UniVoice Frontend" cmd /k "cd /d %~dp0frontend && python -m http.server 3000"
timeout /t 2 /nobreak >nul
start http://localhost:3000