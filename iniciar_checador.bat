@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================================
echo   Iniciando Checador de Asistencia - Servicio Social (Ayuntamiento)
echo ============================================================================
echo.

if not exist "venv\Scripts\python.exe" (
    echo [ERROR] No se encontro el entorno virtual "venv".
    echo         Ejecuta primero "instalar_windows.bat" para instalar el sistema.
    echo.
    pause
    exit /b 1
)

call "venv\Scripts\activate.bat"

REM Asegurar que la BD exista antes de levantar el servidor
python init_db.py >nul 2>&1

echo [INFO] Servidor local iniciando en http://127.0.0.1:8000
echo [INFO] El navegador se abrira automaticamente en unos segundos.
echo [INFO] Para detener el checador, cierra esta ventana o presiona Ctrl+C.
echo.

REM Abrir navegador automaticamente tras 3 segundos
start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:8000"

REM Iniciar servidor FastAPI / Uvicorn
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

echo.
echo [INFO] Servidor detenido.
pause
exit /b 0
