@echo off
rem BillBot - Start fuer Windows
rem
rem Doppelklick oeffnet die Web-Oberflaeche im Browser.
rem Mit Argumenten laeuft BillBot direkt, z. B. in der Aufgabenplanung:
rem   start-windows.bat --abrufen alle
rem   start-windows.bat demo           Web-Oberflaeche mit eingebautem Test-Portal
rem
rem Beim ersten Start (und wenn sich requirements.txt aendert) wird die
rem Python-Umgebung in %LOCALAPPDATA%\billbot-venv eingerichtet - ausserhalb von OneDrive.

setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
if defined BILLBOT_VENV (set "VENV=%BILLBOT_VENV%") else (set "VENV=%LOCALAPPDATA%\billbot-venv")
set "PY=%VENV%\Scripts\python.exe"

call :einrichten
if errorlevel 1 (
    echo Einrichtung fehlgeschlagen.
    if "%~1"=="" pause
    exit /b 2
)

if /i "%~1"=="demo" (
    echo BillBot-Demo laeuft. Zum Beenden dieses Fenster schliessen.
    "%PY%" billbot_web.py --demo
    exit /b !errorlevel!
)
if /i "%~1"=="web" goto oberflaeche
if "%~1"=="" goto oberflaeche
goto direkt

:oberflaeche
echo BillBot-Oberflaeche laeuft. Zum Beenden dieses Fenster schliessen.
"%PY%" billbot_web.py
set "RC=!errorlevel!"
if not "!RC!"=="0" pause
exit /b !RC!

:direkt
rem Direktaufruf (Aufgabenplanung)
"%PY%" billbot.py %*
exit /b !errorlevel!

:einrichten
set "PYBASIS="
where py >nul 2>&1 && set "PYBASIS=py -3"
if not defined PYBASIS (
    where python >nul 2>&1 && set "PYBASIS=python"
)
if not defined PYBASIS (
    echo Python 3 fehlt. Bitte installieren: https://www.python.org/downloads/windows/
    echo Beim Setup "Add python.exe to PATH" anhaken.
    exit /b 1
)
if not exist "%PY%" (
    echo == Richte Python-Umgebung in %VENV% ein ^(einmalig^) ==
    %PYBASIS% -m venv "%VENV%" || exit /b 1
)
set "NEU="
for /f "delims=" %%H in ('certutil -hashfile requirements.txt SHA1 ^| findstr /v ":"') do (
    if not defined NEU set "NEU=%%H"
)
set "NEU=%NEU: =%"
set "ALT="
if exist "%VENV%\.requirements.sha" set /p ALT=<"%VENV%\.requirements.sha"
if not "%ALT%"=="%NEU%" (
    echo == Installiere Pakete ==
    "%PY%" -m pip install --upgrade pip -q || exit /b 1
    "%PY%" -m pip install -r requirements.txt -q || exit /b 1
    echo == Installiere Browser Chromium ^(einmalig, ca. 150 MB; nur falls weder Chrome noch Edge da sind^) ==
    "%PY%" -m playwright install chromium || exit /b 1
    >"%VENV%\.requirements.sha" echo %NEU%
)
exit /b 0
