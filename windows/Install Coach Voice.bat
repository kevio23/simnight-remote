@echo off
:: Puts the coach's natural voice in place from SimNight-voice.zip in your Downloads
:: folder (or next to this file). Data files only: no program is installed, no admin rights.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-voice.ps1"
echo.
pause
