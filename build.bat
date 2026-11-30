@echo off
setlocal

rem プロジェクトルートへ移動
cd /d "%~dp0"

echo ============================================================
echo  MeteorDetect Desktop - PyInstaller Build (--onedir)
echo ============================================================
echo.

set "VENV_DIR=.venv"
set "VENV_PYTHON=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PYTHON%" (
    echo [1/4] Creating virtual environment in %VENV_DIR% ...
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3.12 -m venv "%VENV_DIR%"
        if errorlevel 1 (
            echo Fallback: creating venv with default python ...
            python -m venv "%VENV_DIR%"
        )
    ) else (
        python -m venv "%VENV_DIR%"
    )
    if errorlevel 1 goto :fail
) else (
    echo [1/4] Reusing existing virtual environment: %VENV_DIR%
)

echo [2/4] Installing dependencies from requirements.txt ...
"%VENV_PYTHON%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%VENV_PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 goto :fail

echo [3/4] Running PyInstaller with MeteorDetect.spec ...
"%VENV_PYTHON%" -m PyInstaller --clean --noconfirm MeteorDetect.spec
if errorlevel 1 goto :fail

echo [4/4] Build completed successfully!
echo.
echo Output folder : %CD%\dist\MeteorDetectDesktop\
echo Executable    : %CD%\dist\MeteorDetectDesktop\MeteorDetectDesktop.exe
echo.
pause
exit /b 0

:fail
echo.
echo [ERROR] Build failed. Check the messages above.
echo.
pause
exit /b 1
