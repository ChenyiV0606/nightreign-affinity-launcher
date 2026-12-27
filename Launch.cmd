@echo off
setlocal
cd /d "%SystemRoot%\System32" || exit /b 1
py.exe -3 -I -B -c "import sys; sys.exit(0 if sys.version_info >= (3,10) and sys.maxsize > 2**32 else 1)" >nul 2>&1
if not errorlevel 1 (
    py.exe -3 -I -B "%~dp0launcher.py" --launch
    goto result
)
python.exe -I -B -c "import sys; sys.exit(0 if sys.version_info >= (3,10) and sys.maxsize > 2**32 else 1)" >nul 2>&1
if errorlevel 1 (
    echo Install 64-bit Python 3.10 or newer from python.org and enable py or python on PATH.
    pause
    exit /b 1
)
python.exe -I -B "%~dp0launcher.py" --launch
:result
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
