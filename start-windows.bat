@echo off
rem BillBot - Start fuer Windows
rem
rem Doppelklick oeffnet das Menue.
rem Mit Argumenten laeuft BillBot direkt ohne Menue, z. B. in der Aufgabenplanung:
rem   start-windows.bat --abrufen alle
rem   start-windows.bat web            Web-Oberflaeche (so startet sie "BillBot.bat")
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

if /i "%~1"=="web" (
    echo BillBot-Oberflaeche laeuft. Zum Beenden dieses Fenster schliessen.
    "%PY%" billbot_web.py %2 %3 %4 %5
    exit /b !errorlevel!
)

rem Direktaufruf (Aufgabenplanung): kein Menue
if not "%~1"=="" (
    "%PY%" billbot.py %*
    exit /b !errorlevel!
)

:menue
echo.
echo =============== BillBot ===============
echo  W  Web-Oberflaeche oeffnen
echo  1  Demo ansehen (Web-Oberflaeche mit Test-Portal)
echo  2  Alle Portale abrufen
echo  3  Ein Portal abrufen (Browser sichtbar)
echo  4  Manuell: selbst klicken, Downloads ablegen
echo  5  Anmelden (Captcha / Zwei-Faktor)
echo  6  Klickpfade aufzeichnen (Recorder)
echo  7  Offene LP2-Eintraege nachholen
echo  8  Ordner mit Rechnungen oeffnen
echo  9  Tests ausfuehren
echo  0  Ende
set "W="
set /p "W=Auswahl: "
if "%W%"=="" exit /b 0
if "%W%"=="0" exit /b 0
if /i "%W%"=="W" (
    echo Zum Beenden Strg+C.
    "%PY%" billbot_web.py
    goto menue
)
if "%W%"=="1" (
    echo Zum Beenden Strg+C.
    "%PY%" billbot_web.py --demo
    goto menue
)
if "%W%"=="2" ( call :billbot --abrufen alle & goto menue )
if "%W%"=="3" ( call :portal & call :billbot --abrufen !P! --sichtbar & goto menue )
if "%W%"=="4" ( call :portal & call :billbot --manuell !P! & goto menue )
if "%W%"=="5" ( call :portal & call :billbot --anmelden !P! & goto menue )
if "%W%"=="6" ( call :portal & call :billbot --aufzeichnen !P! & goto menue )
if "%W%"=="7" ( call :billbot --nachholen & goto menue )
if "%W%"=="8" (
    if not exist rechnungen mkdir rechnungen
    start "" explorer rechnungen
    goto menue
)
if "%W%"=="9" ( "%PY%" -m pytest -q tests & goto menue )
echo Bitte 0-9 eingeben.
goto menue

:portal
echo Portale: ups, dhl_express, dhl_paket, dhl_freight
set "P="
set /p "P=Portal: "
exit /b 0

:billbot
"%PY%" billbot.py %*
set "RC=%errorlevel%"
if "%RC%"=="0" echo -^> fertig
if "%RC%"=="1" echo -^> Fehler bei mindestens einem Portal oder LP2 (siehe protokoll\)
if "%RC%"=="2" echo -^> Aufruf oder Konfiguration falsch
if "%RC%"=="3" echo -^> Anmeldung von Hand noetig: Menuepunkt 5
exit /b %RC%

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
if not exist .env if exist beispiel.env (
    copy /y beispiel.env .env >nul
    echo Hinweis: .env aus beispiel.env angelegt - Zugangsdaten dort eintragen.
)
exit /b 0
