@echo off
cd /d "%~dp0"
set ENV_FILE=.env_local
echo ==========================================
echo   FYORGYN MANAGER - AMBIENTE LOCAL (5433)
echo ==========================================
echo Cleaning up ghost browser sessions...
taskkill /F /IM chromedriver.exe /T 2>nul
echo Starting GUI connected to LOCAL DB (.env_local)...
C:\Python314\python.exe gui.py
pause
