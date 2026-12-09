@echo off
rem SYNTRIX one-click update.
rem Checks for a newer RustDesk release. If there is one, it downloads it, applies every SYNTRIX patch
rem (hide_cm fixes and hidden-by-default actions), builds and verifies the new version.
rem If SYNTRIX is already up to date it stops after a few seconds. Extra options are passed through.
setlocal
cd /d "%~dp0"
title SYNTRIX update
set "script=%~dp0Run-Update.ps1"
if exist "%~dp0maintenance\Run-Update.ps1" set "script=%~dp0maintenance\Run-Update.ps1"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%script%" %*
set "code=%errorlevel%"
echo.
pause
exit /b %code%
