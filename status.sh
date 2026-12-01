#!/bin/bash
# Show launchd's view of the job and the last 20 lines of the bot log.
cd "$(dirname "$0")"
LABEL=com.tanz.telegram-pinger
echo "=== launchctl ==="
launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | grep -E '^\s*(state|pid|runs|last exit code|program) =' \
  || echo "Not loaded (run ./install.sh)"
echo
echo "=== logs/bot.log (last 20 lines) ==="
tail -n 20 logs/bot.log 2>/dev/null || echo "No log yet"
