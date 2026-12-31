@echo off
title SimNight Remote - start with iRacing
:: Stops SimNightRemote starting with iRacing.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-with-iracing.ps1" -App SimNightRemote -Mode Off
pause
