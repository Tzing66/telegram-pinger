#!/bin/bash
# Stop the pinger and remove it from launchd (it won't start at login any more).
set -uo pipefail
LABEL=com.tanz.telegram-pinger
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "Stopped $LABEL." || echo "$LABEL was not running."
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Removed the launchd plist."
