#!/bin/bash
# BillBot – Start für macOS
#
# Doppelklick im Finder öffnet das Menü im Terminal.
# Mit Argumenten läuft BillBot direkt ohne Menü, z. B. für cron/launchd:
#   ./start-mac.command --abrufen alle
#   ./start-mac.command web            Web-Oberfläche (so startet sie "BillBot.command")
#
# Beim ersten Start (und wenn sich requirements.txt ändert) wird die
# Python-Umgebung in ~/.billbot-venv eingerichtet – bewusst außerhalb von OneDrive.

set -u
cd "$(dirname "$0")" || exit 2
VENV="${BILLBOT_VENV:-$HOME/.billbot-venv}"
PY="$VENV/bin/python"

einrichten() {
    if ! command -v python3 >/dev/null 2>&1; then
        echo "Python 3 fehlt. Bitte installieren: https://www.python.org/downloads/macos/"
        echo "(oder im Terminal: xcode-select --install)"
        return 1
    fi
    if [ ! -x "$PY" ]; then
        echo "== Richte Python-Umgebung in $VENV ein (einmalig) =="
        python3 -m venv "$VENV" || return 1
    fi
    local stempel="$VENV/.requirements.sha"
    local neu
    neu="$(shasum requirements.txt | cut -d' ' -f1)"
    if [ ! -f "$stempel" ] || [ "$(cat "$stempel")" != "$neu" ]; then
        echo "== Installiere Pakete =="
        "$PY" -m pip install --upgrade pip -q || return 1
        "$PY" -m pip install -r requirements.txt -q || return 1
        echo "== Installiere Browser Chromium (einmalig, ca. 150 MB) =="
        "$PY" -m playwright install chromium || return 1
        echo "$neu" > "$stempel"
    fi
    if [ ! -f .env ] && [ -f beispiel.env ]; then
        cp beispiel.env .env
        echo "Hinweis: .env aus beispiel.env angelegt – Zugangsdaten dort eintragen."
    fi
}

billbot() {
    "$PY" billbot.py "$@"
    local code=$?
    case $code in
        0) echo "-> fertig" ;;
        1) echo "-> Fehler bei mindestens einem Portal oder LP2 (siehe protokoll/)" ;;
        2) echo "-> Aufruf oder Konfiguration falsch" ;;
        3) echo "-> Anmeldung von Hand nötig: Menüpunkt 5" ;;
    esac
    return $code
}

portal_fragen() {
    echo "Portale: ups, dhl_express, dhl_paket, dhl_freight" >&2
    read -r -p "Portal: " p
    echo "$p"
}

einrichten || { read -r -p "Einrichtung fehlgeschlagen. Enter zum Schließen."; exit 2; }

# Direktaufruf (Aufgabenplanung): kein Menü
if [ "${1:-}" = "web" ]; then
    shift
    echo "BillBot-Oberfläche läuft. Zum Beenden dieses Fenster schließen (oder Ctrl+C)."
    exec "$PY" billbot_web.py "$@"
fi
if [ $# -gt 0 ]; then
    "$PY" billbot.py "$@"
    exit $?
fi

while true; do
    echo
    echo "=============== BillBot ==============="
    echo " W  Web-Oberfläche öffnen"
    echo " 1  Demo ansehen (Web-Oberfläche mit Test-Portal)"
    echo " 2  Alle Portale abrufen"
    echo " 3  Ein Portal abrufen (Browser sichtbar)"
    echo " 4  Manuell: selbst klicken, Downloads ablegen"
    echo " 5  Anmelden (Captcha / Zwei-Faktor)"
    echo " 6  Klickpfade aufzeichnen (Recorder)"
    echo " 7  Offene LP2-Einträge nachholen"
    echo " 8  Ordner mit Rechnungen öffnen"
    echo " 9  Tests ausführen"
    echo " 0  Ende"
    read -r -p "Auswahl: " w
    case "$w" in
        w|W) echo "Zum Beenden Ctrl+C."; "$PY" billbot_web.py ;;
        1) echo "Zum Beenden Ctrl+C."; "$PY" billbot_web.py --demo ;;
        2) billbot --abrufen alle ;;
        3) p="$(portal_fragen)"; billbot --abrufen "$p" --sichtbar ;;
        4) p="$(portal_fragen)"; billbot --manuell "$p" ;;
        5) p="$(portal_fragen)"; billbot --anmelden "$p" ;;
        6) p="$(portal_fragen)"; billbot --aufzeichnen "$p" ;;
        7) billbot --nachholen ;;
        8) mkdir -p rechnungen && open rechnungen ;;
        9) "$PY" -m pytest -q tests ;;
        0|"") exit 0 ;;
        *) echo "Bitte 0–9 eingeben." ;;
    esac
done
