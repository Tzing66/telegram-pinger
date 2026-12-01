#!/bin/bash
# Send the bot token and webhook secret from ../.env to Cloudflare, then point Telegram at the worker.
# Nothing secret is printed.
set -euo pipefail
cd "$(dirname "$0")"
get() { grep "^$1=" ../.env | head -1 | cut -d= -f2- | tr -d '[:space:]'; }
TOKEN=$(get TELEGRAM_BOT_TOKEN)
SECRET=$(get WEBHOOK_SECRET)
URL="https://telegram-pinger.now-playing-worker.workers.dev"

printf '%s' "$TOKEN"  | npx wrangler secret put TELEGRAM_BOT_TOKEN >/dev/null && echo "✓ token saved to Cloudflare"
printf '%s' "$SECRET" | npx wrangler secret put WEBHOOK_SECRET >/dev/null && echo "✓ webhook secret saved to Cloudflare"

curl -s "https://api.telegram.org/bot${TOKEN}/setWebhook" \
  --data-urlencode "url=${URL}" \
  --data-urlencode "secret_token=${SECRET}" \
  --data-urlencode 'allowed_updates=["message"]' \
  --data "drop_pending_updates=true" | grep -q '"ok":true' && echo "✓ Telegram webhook set" || echo "✗ webhook failed"
