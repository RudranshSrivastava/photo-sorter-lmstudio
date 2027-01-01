@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONUTF8=1"
pushd "%~dp0" || exit /b 1
set "CHECK=import sys,PIL,pillow_heif; sys.exit(not sys.version_info >= (3, 10))"

if defined PHOTO_SORTER_PYTHON (
    set "SORTER_PY=%PHOTO_SORTER_PYTHON%"
    goto run
)

for %%P in (".venv\Scripts\python.exe") do (
    if exist "%%~P" (
        "%%~P" -c "%CHECK%" >nul 2>nul
        if not errorlevel 1 (
            set "SORTER_PY=%%~P"
            goto run
        )
    )
)

py -3 -c "%CHECK%" >nul 2>nul
if not errorlevel 1 (
    py -3 scripts\start_windows.py %*
    if errorlevel 1 goto failure
    goto success
)

python -c "%CHECK%" >nul 2>nul
if not errorlevel 1 (
    python scripts\start_windows.py %*
    if errorlevel 1 goto failure
    goto success
)

goto dependencies

:run
"%SORTER_PY%" -c "%CHECK%" >nul 2>nul
if errorlevel 1 goto dependencies
"%SORTER_PY%" scripts\start_windows.py %*
if errorlevel 1 goto failure

:success
popd
exit /b 0

:dependencies
echo Install Python 3.10 or newer and the packages in requirements.txt, or set
echo PHOTO_SORTER_PYTHON to a Python executable with those packages installed.
echo See README.md for setup instructions.

:failure
popd
if defined PHOTO_SORTER_NO_PAUSE exit /b 1
pause
exit /b 1
