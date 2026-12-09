@echo off
chcp 65001 >nul
echo ============================================================================
echo   Deteniendo Checador de Asistencia - Servicio Social
echo ============================================================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn' -and $_.CommandLine -match 'app\.main:app' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo [OK] El servidor del Checador se ha detenido correctamente.
echo.
pause
