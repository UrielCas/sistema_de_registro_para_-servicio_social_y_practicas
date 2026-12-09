@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================================
echo   INSTALADOR - Control de Asistencia por Reconocimiento Facial - Windows
echo   Ayuntamiento - Servicio Social y Practicas Profesionales
echo ============================================================================
echo.

REM 1. Buscar Python 3.12 / 3.11 / 3.10 compatible (evitar 3.13+ donde numpy/onnxruntime pueden fallar)
set "PYTHON_CMD="
where py >nul 2>&1
if errorlevel 1 goto :check_python_default
py -3.12 -c "import sys; raise SystemExit(0)" >nul 2>&1
if not errorlevel 1 set "PYTHON_CMD=py -3.12"
if not "%PYTHON_CMD%"=="" goto :python_found
py -3.11 -c "import sys; raise SystemExit(0)" >nul 2>&1
if not errorlevel 1 set "PYTHON_CMD=py -3.11"
if not "%PYTHON_CMD%"=="" goto :python_found
py -3.10 -c "import sys; raise SystemExit(0)" >nul 2>&1
if not errorlevel 1 set "PYTHON_CMD=py -3.10"
if not "%PYTHON_CMD%"=="" goto :python_found

:check_python_default
where python >nul 2>&1
if not errorlevel 1 goto :check_python_ver
goto :try_py_launcher

:check_python_ver
python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info < (3, 13) else 1)" >nul 2>&1
if not errorlevel 1 set "PYTHON_CMD=python"
if not "%PYTHON_CMD%"=="" goto :python_found

:try_py_launcher
where py >nul 2>&1
if errorlevel 1 goto :python_missing
py -3 -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info < (3, 13) else 1)" >nul 2>&1
if not errorlevel 1 set "PYTHON_CMD=py -3"
if not "%PYTHON_CMD%"=="" goto :python_found

:python_missing
echo [ERROR] Se requiere Python 3.10, 3.11 o 3.12 (64-bit).
echo         (Python 3.13/3.14 no es compatible con numpy/insightface sin compilador C++.)
echo.
echo Ejecuta primero python-3.12.10-amd64.exe incluido en esta carpeta.
echo IMPORTANTE: Marca la casilla "Add python.exe to PATH" durante la instalacion.
echo.
pause
exit /b 1

:python_found
echo [OK] Python compatible detectado:
%PYTHON_CMD% --version
echo.

REM 2. Crear archivo .env a partir de .env.example si no existe
if exist ".env" goto :skip_env
if not exist ".env.example" goto :skip_env
copy /y ".env.example" ".env" >nul
%PYTHON_CMD% -c "import secrets, pathlib; p=pathlib.Path(\".env\"); t=p.read_text(encoding=\"utf-8\"); p.write_text(t.replace(\"cambia-esta-clave-secreta-por-una-muy-larga-y-aleatoria-2026\", secrets.token_hex(32)), encoding=\"utf-8\")" >nul 2>&1
echo [OK] Archivo .env creado con clave secreta aleatoria.
:skip_env

REM 3. Crear entorno virtual venv si no existe (o recrearlo si tiene Python >= 3.13)
if not exist "venv\Scripts\python.exe" goto :create_venv
"venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info < (3, 13) else 1)" >nul 2>&1
if not errorlevel 1 goto :venv_exists
echo [AVISO] El entorno virtual existente usa una version de Python incompatible. Recreando...
rmdir /s /q venv

:create_venv
echo [PASO 1/5] Creando entorno virtual en carpeta venv...
%PYTHON_CMD% -m venv venv
if errorlevel 1 goto :venv_error
goto :venv_ready

:venv_exists
echo [PASO 1/5] Entorno virtual venv ya existe. Reutilizando...
goto :venv_ready

:venv_error
echo [ERROR] No se pudo crear el entorno virtual venv.
pause
exit /b 1

:venv_ready
REM 4. Activar venv y actualizar pip
call "venv\Scripts\activate.bat"
echo.
echo [PASO 2/5] Actualizando pip, setuptools y wheel...
python -m pip install --upgrade pip setuptools wheel
if errorlevel 1 echo [AVISO] No se pudo actualizar pip, continuando...

REM 5. Instalar dependencias desde requirements.txt
echo.
echo [PASO 3/5] Instalando dependencias de requirements.txt - espera unos minutos...
pip install -r requirements.txt
if errorlevel 1 goto :pip_error
goto :pip_ok

:pip_error
echo.
echo [ERROR] Fallo la instalacion de alguna dependencia.
echo         Verifica tu conexion a Internet y que la ruta no tenga espacios ni acentos.
echo         Ruta recomendada: C:\ChecadorServicioSocial
echo.
pause
exit /b 1

:pip_ok
REM 6. Inicializar base de datos SQLite y modelo facial
echo.
echo [PASO 4/5] Inicializando base de datos SQLite y modelo facial...
python init_db.py --preload-model
if errorlevel 1 goto :db_error
goto :db_ok

:db_error
echo [ERROR] Hubo un problema al inicializar la base de datos.
pause
exit /b 1

:db_ok
REM 7. Crear acceso directo con el logo de Poza Rica en el Escritorio
echo.
echo [PASO 5/5] Creando acceso directo con logo en el Escritorio...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $sc = $ws.CreateShortcut((Join-Path $desk 'Checador Servicio Social.lnk')); $sc.TargetPath = (Join-Path (Get-Location) 'iniciar_checador_silencioso.vbs'); $sc.WorkingDirectory = (Get-Location).Path; $sc.IconLocation = (Join-Path (Get-Location) 'icono_checador.ico'); $sc.Description = 'Checador de Asistencia - Servicio Social'; $sc.Save()" >nul 2>&1
if errorlevel 1 (
    echo [AVISO] No se pudo crear el acceso directo automatico; puedes usar iniciar_checador_silencioso.vbs.
) else (
    echo [OK] Acceso directo "Checador Servicio Social" creado en el Escritorio.
)

echo.
echo ============================================================================
echo   INSTALACION COMPLETADA EXITOSAMENTE
echo ============================================================================
echo   Checador / Kiosco     : http://127.0.0.1:8000
echo   Panel Administrativo  : http://127.0.0.1:8000/admin
echo   Usuario / Clave admin : admin / admin123
echo   PIN respaldo sin cam. : 1234
echo   Dias habiles activos  : Lunes a Viernes
echo.
echo   Para iniciar, haz doble clic en el icono "Checador Servicio Social" del Escritorio.
echo ============================================================================
echo.
pause
exit /b 0
