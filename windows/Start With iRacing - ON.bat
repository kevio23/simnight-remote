@echo off
title SimNight Remote - start with iRacing
:: SimNightRemote waits minimised from sign-in and starts when you join an iRacing session.
:: No admin rights needed. Undo: "Start With iRacing - OFF.bat".
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-with-iracing.ps1" -App SimNightRemote -Mode On
pause
