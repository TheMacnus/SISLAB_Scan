@echo off
setlocal
set "INTERPRETE=%APPDATA%\uv\python\cpython-3.15.2-windows-x86_64-none\python.exe"
if not exist "%INTERPRETE%" (
    echo No se encontro el interprete de Python de este equipo.
    echo Consulta README.md para ejecutar el programa con otro Python.
    exit /b 1
)
set "PYTHONPATH=%~dp0.venv\Lib\site-packages"
if /i "%~1"=="--crear-admin" (
    "%INTERPRETE%" "%~dp0crear_admin.py"
    exit /b
)
if /i "%~1"=="--servidor" (
    "%INTERPRETE%" "%~dp0servidor.py"
    exit /b
)
if /i "%~1"=="--preparar-portal" (
    "%INTERPRETE%" "%~dp0compartir.py" --preparar
    exit /b
)
if /i "%~1"=="--compartir" (
    "%INTERPRETE%" "%~dp0compartir.py"
    exit /b
)
if /i "%~1"=="--compartir-vpn" (
    "%INTERPRETE%" "%~dp0compartir.py" --vpn
    exit /b
)
if /i "%~1"=="--restablecer-clave-portal" (
    "%INTERPRETE%" "%~dp0compartir.py" --restablecer
    exit /b
)
if /i "%~1"=="--verificar" (
    pushd "%~dp0"
    "%INTERPRETE%" -c "import main; print('Python, Tkinter y PyMySQL disponibles')"
    exit /b
)
"%INTERPRETE%" "%~dp0main.py"
