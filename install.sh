#!/bin/bash
# Install and start the pinger as a launchd agent (starts at login, restarts on crash).
set -euo pipefail
cd "$(dirname "$0")"
LABEL=com.tanz.telegram-pinger
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"

mkdir -p logs "$HOME/Library/LaunchAgents"
# If it's already loaded, unload first so the new plist takes effect.
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
cp "$LABEL.plist" "$DEST"
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed and started $LABEL. Run ./status.sh to check it."
