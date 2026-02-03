@echo off
REM Run TextureExtractor using a virtualenv if present, or system Python otherwise.
REM Usage: scripts\run_windows.bat

rem Move to repository root
pushd "%~dp0\.."

rem Activate .venv if available
if exist ".venv\Scripts\activate.bat" (
    echo Activating virtualenv .venv...
    call ".venv\Scripts\activate.bat"
) else (
    echo No .venv found — using system Python.
)

rem Install requirements if present
if exist "requirements.txt" (
    echo Installing Python requirements...
    python -m pip install -r requirements.txt
    if %errorlevel% neq 0 (
        echo Failed to install requirements.
        pause
        popd
        exit /b %errorlevel%
    )
)

rem Ensure tkinterdnd2 is available for drag-and-drop support; install if missing
python -c "import tkinterdnd2" >nul 2>&1
if %errorlevel% neq 0 (
    echo tkinterdnd2 not found — attempting to install...
    python -m pip install tkinterdnd2
    if %errorlevel% neq 0 (
        echo Failed to install tkinterdnd2. Drag & drop support may not be available.
    ) else (
        echo tkinterdnd2 installed.
    )
) else (
    echo tkinterdnd2 present.
)

echo Running TextureExtractor...
python "src\app.py"

echo Exiting...
pause
popd