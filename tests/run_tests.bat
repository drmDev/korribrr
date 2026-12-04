@echo off
setlocal
cd /d "%~dp0.."

set "PY="
call :try ".venv\Scripts\python.exe"
if not defined PY call :try "py -3"
if not defined PY call :try "python"
if not defined PY call :try "python3"

if not defined PY (
    echo.
    echo ERROR: Python 3 was not found on this computer.
    echo Install Python 3 from https://www.python.org/downloads/ and try again.
    echo.
    pause
    exit /b 1
)

%PY% -m unittest discover -s tests -t . -v
set "CODE=%ERRORLEVEL%"
echo.
pause
exit /b %CODE%

:try
%~1 -c "import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0
