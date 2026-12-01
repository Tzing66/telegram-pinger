# telegram-pinger

just something i made this one time. a little telegram bot that sends a message every couple of minutes.

runs on cloudflare workers (`worker/`). messages live in `messages.txt`, one per line.

```bash
cd worker && npx wrangler deploy
```

the python stuff in the root is an older version that ran on my mac.
