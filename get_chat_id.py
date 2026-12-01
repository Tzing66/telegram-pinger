"""Print every chat that has messaged the bot, so you can pick the right CHAT_ID."""
import json
import os
import sys
import urllib.request

from dotenv import load_dotenv

load_dotenv()
token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
if not token:
    sys.exit("TELEGRAM_BOT_TOKEN is missing from .env")

url = f"https://api.telegram.org/bot{token}/getUpdates"
try:
    with urllib.request.urlopen(url, timeout=15) as resp:
        data = json.load(resp)
except Exception as e:
    # Don't echo the URL: it contains the token.
    sys.exit(f"getUpdates failed: {type(e).__name__}")

if not data.get("ok"):
    sys.exit(f"Telegram error: {data.get('description')}")

chats = {}
for update in data["result"]:
    for key in ("message", "edited_message", "channel_post", "my_chat_member"):
        chat = (update.get(key) or {}).get("chat")
        if chat:
            name = chat.get("title") or " ".join(
                p for p in (chat.get("first_name"), chat.get("last_name")) if p
            )
            if chat.get("username"):
                name += f" (@{chat['username']})"
            chats[chat["id"]] = (chat.get("type"), name)

if not chats:
    print("No chats found. Ask the recipient to open the bot and press Start, then run this again.")
for chat_id, (kind, name) in chats.items():
    print(f"{chat_id}\t{kind}\t{name}")
