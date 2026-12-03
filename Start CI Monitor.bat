@echo off
title Pharma CI Monitor
cd /d "%~dp0"
set "CIMON_ROOT=%~dp0"
set "PYEXE=%~dp0runtime\python\python.exe"

if not exist "%~dp0runtime\ready.txt" (
  echo ============================================================
  echo  First start: setting up. This takes 1-3 minutes, only once.
  echo ============================================================
  powershell -NoProfile -ExecutionPolicy Bypass -Command "iex (Get-Content -Raw -LiteralPath (Join-Path $env:CIMON_ROOT 'setup\setup.ps1'))"
  if not exist "%~dp0runtime\ready.txt" (
    echo.
    echo Setup did not finish. See the message above.
    pause
    exit /b 1
  )
)

"%PYEXE%" "%~dp0app\main.py"
if errorlevel 1 pause
