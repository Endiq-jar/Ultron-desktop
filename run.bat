@echo off
setlocal EnableExtensions EnableDelayedExpansion
title ULTRON - Your Intelligent Windows Companion
cd /d "%~dp0"

echo ============================================================
echo   ULTRON - Windows Desktop AI Assistant
echo   Starting setup and launcher...
echo ============================================================
echo.

:: 1. Locate Python (prefer 64-bit Python 3.13+, then any 3.11+ interpreter)
set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    for %%P in ("py -3.13-64" "py -3-64" "py -3.13" "py -3.14" "py -3") do (
        if not defined PY_CMD (
            %%~P -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
            if !errorlevel!==0 set "PY_CMD=%%~P"
        )
    )
)

if not defined PY_CMD (
    where python >nul 2>&1
    if !errorlevel!==0 (
        python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [ERROR] Python 3.11+ ^(64-bit Python 3.13+ recommended^) was not found.
    echo Please install Python from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

echo [INFO] Using interpreter: %PY_CMD%
%PY_CMD% -c "import sys, platform; print('[INFO] Python', sys.version.split()[0], '(' + platform.architecture()[0] + ')')"

:: 2. Create virtual environment if missing
if not exist ".venv\Scripts\python.exe" (
    echo.
    echo [INFO] Creating virtual environment in .venv ...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

set "VENV_PY=.venv\Scripts\python.exe"

:: 3. Install core packages individually so an optional wheel never blocks startup
echo.
echo [INFO] Checking required packages...

"%VENV_PY%" -c "import requests" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing core dependency: requests ...
    "%VENV_PY%" -m pip install --upgrade pip --quiet
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [INFO] Retrying core 'requests' package individually...
        "%VENV_PY%" -m pip install "requests>=2.32.0,<3.0.0"
        if errorlevel 1 (
            echo.
            echo [ERROR] Required package 'requests' could not be installed.
            echo Check your internet connection or proxy settings and re-run run.bat.
            pause
            exit /b 1
        )
    )
)

"%VENV_PY%" -c "import keyring" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Installing optional keyring backend ^(Windows Credential Manager^)...
    "%VENV_PY%" -m pip install "keyring>=25.0.0,<26.0.0" --quiet
    if errorlevel 1 (
        echo [INFO] Skipping 'keyring' - ULTRON will use its built-in native Windows Credential Manager.
    )
)

:: Try psutil ONLY as a prebuilt binary wheel (never triggers Visual C++ build error)
"%VENV_PY%" -c "import psutil" >nul 2>&1
if errorlevel 1 (
    echo [INFO] Checking for prebuilt psutil wheel...
    "%VENV_PY%" -m pip install --only-binary=:all: "psutil>=6.0.0,<8.0.0" --quiet >nul 2>&1
    if errorlevel 1 (
        echo [INFO] No prebuilt psutil wheel for this Python build - using native Windows metrics API.
    ) else (
        echo [INFO] Installed prebuilt psutil wheel.
    )
)

:: 4. Validate tkinter availability
"%VENV_PY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Tkinter GUI library is missing from this Python installation.
    echo Re-run the Python installer and enable "tcl/tk and IDLE".
    pause
    exit /b 1
)

:: 5. Ensure runtime directories exist
if not exist "data" mkdir "data"
if not exist "data\config.json" (
    if exist "config.example.json" (
        copy /Y "config.example.json" "data\config.json" >nul
        echo [INFO] Initialized default data\config.json
    )
)

:: 6. Launch ULTRON
echo.
echo [INFO] Libraries Loaded
timeout /t 1 >nul
echo [INFO] Intalising ULTRON
timeout /t 1 >nul
dir C:\Users\TestUser1234\Desktop\localhost8000\ULTRON
echo [INFO] Python Loaded
echo [INFO] VENV Loaded
timeout /t 1 >nul
echo [INFO] Launching ULTRON...
timeout /t 1 >nul
echo [INFO] ULTRON has been launched!
echo [INFO] Don't Close this Command Window!!
"%VENV_PY%" main.py
set "EXIT_CODE=%errorlevel%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] ULTRON exited with code %EXIT_CODE%.
    echo Check data\logs\ultron.log for details.
    pause
)

endlocal
exit /b %EXIT_CODE%
