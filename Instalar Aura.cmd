@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup_windows.ps1"
if errorlevel 1 (
    echo.
    echo La instalacion no pudo completarse. Revisa el mensaje anterior.
    pause
    exit /b 1
)
endlocal
