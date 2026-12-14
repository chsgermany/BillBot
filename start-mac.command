#!/bin/bash
# BillBot – Start für macOS
#
# Doppelklick im Finder öffnet die Web-Oberfläche im Browser.
# Mit Argumenten läuft BillBot direkt, z. B. für cron/launchd:
#   ./start-mac.command --abrufen alle
#   ./start-mac.command demo           Web-Oberfläche mit eingebautem Test-Portal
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
}

einrichten || { read -r -p "Einrichtung fehlgeschlagen. Enter zum Schließen."; exit 2; }

case "${1:-}" in
    ""|web)
        echo "BillBot-Oberfläche läuft. Zum Beenden dieses Fenster schließen (oder Ctrl+C)."
        exec "$PY" billbot_web.py ;;
    demo)
        echo "BillBot-Demo läuft. Zum Beenden dieses Fenster schließen (oder Ctrl+C)."
        exec "$PY" billbot_web.py --demo ;;
    *)
        # Direktaufruf (cron/launchd)
        exec "$PY" billbot.py "$@" ;;
esac
