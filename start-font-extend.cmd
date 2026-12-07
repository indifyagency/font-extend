@echo off
setlocal
set "FONT_EXTEND_RUNTIME=%~dp0runtime\python.exe"
if not exist "%FONT_EXTEND_RUNTIME%" (
    echo The Windows runtime is missing. Extract the entire Font Extend ZIP. 1>&2
    exit /b 1
)
"%FONT_EXTEND_RUNTIME%" -I -X utf8 "%~dp0bootstrap.py"
exit /b %errorlevel%
