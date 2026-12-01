"""Send a message to one Telegram chat every INTERVAL_SECONDS.

The recipient can /stop, /start and /status. State survives restarts via state.json.
"""
import asyncio
import json
import logging
import os
import random
import sys
from datetime import datetime, time, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import Update
from telegram.error import NetworkError, RetryAfter, TimedOut
from telegram.ext import Application, CommandHandler, ContextTypes, filters

BASE = Path(__file__).resolve().parent
STATE_FILE = Path(os.getenv("STATE_FILE", BASE / "state.json"))  # Docker points this at a volume
LOG_DIR = BASE / "logs"


# ---------- config ----------

def load_config() -> dict:
    load_dotenv(BASE / ".env")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("CHAT_ID", "").strip()
    missing = [name for name, val in (("TELEGRAM_BOT_TOKEN", token), ("CHAT_ID", chat_id)) if not val]
    if missing:
        sys.exit(f"Missing in .env: {', '.join(missing)}. Copy .env.example to .env and fill them in.")
    try:
        chat_id = int(chat_id)
    except ValueError:
        sys.exit(f"CHAT_ID must be a number, got {chat_id!r}")
    try:
        interval = int(os.getenv("INTERVAL_SECONDS", "120"))
    except ValueError:
        sys.exit("INTERVAL_SECONDS must be a whole number of seconds")
    if interval < 1:
        sys.exit("INTERVAL_SECONDS must be at least 1")
    try:
        tz = ZoneInfo(os.getenv("TIMEZONE", "Asia/Kolkata").strip() or "Asia/Kolkata")
    except Exception:
        sys.exit(f"Unknown TIMEZONE {os.getenv('TIMEZONE')!r}")
    messages_file = BASE / (os.getenv("MESSAGES_FILE", "messages.txt").strip() or "messages.txt")
    try:
        messages = list(dict.fromkeys(  # dedupe, keep order
            line.strip() for line in messages_file.read_text().splitlines() if line.strip()
        ))
    except FileNotFoundError:
        sys.exit(f"Messages file not found: {messages_file}")
    if not messages:
        sys.exit(f"{messages_file.name} has no messages (one per line)")
    return {
        "token": token,
        "chat_id": chat_id,
        "interval": interval,
        "messages": messages,
        "quiet": parse_quiet_hours(os.getenv("QUIET_HOURS", "").strip()),
        "tz": tz,
    }


def parse_quiet_hours(value: str) -> tuple[time, time] | None:
    """'23-07' or '23:30-07:00' -> (start, end). Empty -> None."""
    if not value:
        return None
    try:
        start, end = value.split("-")
        return tuple(
            time.fromisoformat(part if ":" in part else f"{int(part):02d}:00")
            for part in (start.strip(), end.strip())
        )
    except ValueError:
        sys.exit(f"QUIET_HOURS must look like 23-07 or 23:30-07:00, got {value!r}")


def in_quiet_hours(now: datetime, quiet: tuple[time, time] | None) -> bool:
    if not quiet:
        return False
    start, end = quiet
    t = now.time()
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # window crosses midnight


# ---------- state ----------

def load_state() -> dict:
    state = {"paused": False, "count": 0, "last_sent": None, "queue": [], "last_message": None}
    try:
        state.update(json.loads(STATE_FILE.read_text()))
    except FileNotFoundError:
        pass
    except (json.JSONDecodeError, OSError) as e:
        logging.warning("Could not read %s (%s); starting fresh", STATE_FILE.name, e)
    return state


def save_state(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)  # atomic, so a crash mid-write can't corrupt it


def next_message(state: dict, messages: list[str]) -> str:
    """Shuffle bag: every message is used once, in random order, before any repeats.

    The remaining queue lives in state.json so a restart doesn't reset the round.
    A new round never starts with the message that ended the previous one.
    """
    # Drop anything no longer in messages.txt (the file may have been edited).
    queue = [m for m in state["queue"] if m in messages]
    if not queue:
        queue = messages[:]
        random.shuffle(queue)
        if len(queue) > 1 and queue[0] == state["last_message"]:
            swap = random.randrange(1, len(queue))
            queue[0], queue[swap] = queue[swap], queue[0]
    state["queue"] = queue
    return queue[0]


# ---------- logging ----------

def setup_logging() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(LOG_DIR / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=3)
    stream_handler = logging.StreamHandler(sys.stdout)
    for h in (file_handler, stream_handler):
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[file_handler, stream_handler])
    # httpx logs every request URL at INFO, and the URL contains the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


log = logging.getLogger("pinger")


# ---------- bot ----------

def fmt_time(dt: datetime) -> str:
    return dt.strftime("%H:%M %Z")


async def send_ping(context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg, state = context.bot_data["cfg"], context.bot_data["state"]
    now = datetime.now(cfg["tz"])
    if state["paused"]:
        return
    if in_quiet_hours(now, cfg["quiet"]):
        log.info("Quiet hours, skipping")
        return

    # Peek now, pop only after a successful send, so a failed send retries the same message.
    text = next_message(state, cfg["messages"])
    for attempt in (1, 2):
        try:
            await context.bot.send_message(cfg["chat_id"], text)
            break
        except RetryAfter as e:
            wait = e.retry_after
            wait = wait.total_seconds() if isinstance(wait, timedelta) else float(wait)
            log.warning("Rate limited, sleeping %.0fs (attempt %d)", wait, attempt)
            await asyncio.sleep(wait)
        except (TimedOut, NetworkError) as e:
            log.warning("Network problem, will try next tick: %s", e)
            return
        except Exception:
            log.exception("Unexpected error sending ping; will try next tick")
            return
    else:
        return

    state["queue"].pop(0)
    state["last_message"] = text
    state["count"] += 1
    state["last_sent"] = now.isoformat()
    save_state(state)
    log.info("Sent %r", text)


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.bot_data["state"]
    state["paused"] = True
    save_state(state)
    log.info("Paused by /stop")
    await update.effective_message.reply_text("Paused. Send /start to resume.")


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.bot_data["state"]
    state["paused"] = False
    save_state(state)
    log.info("Resumed by /start")
    await update.effective_message.reply_text("Resumed.")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg, state = context.bot_data["cfg"], context.bot_data["state"]
    last = state["last_sent"]
    last = fmt_time(datetime.fromisoformat(last).astimezone(cfg["tz"])) if last else "never"
    uptime = datetime.now(cfg["tz"]) - context.bot_data["started"]
    hours, rem = divmod(int(uptime.total_seconds()), 3600)
    await update.effective_message.reply_text(
        f"Status: {'paused' if state['paused'] else 'running'}\n"
        f"Total sent: {state['count']}\n"
        f"Last sent: {last}\n"
        f"Uptime: {hours}h {rem // 60}m"
    )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.warning("Handler error: %s", context.error)


def main() -> None:
    setup_logging()
    cfg = load_config()
    state = load_state()

    app = Application.builder().token(cfg["token"]).build()
    app.bot_data.update(cfg=cfg, state=state, started=datetime.now(cfg["tz"]))

    only_recipient = filters.Chat(chat_id=cfg["chat_id"])
    app.add_handler(CommandHandler("stop", cmd_stop, filters=only_recipient))
    app.add_handler(CommandHandler("start", cmd_start, filters=only_recipient))
    app.add_handler(CommandHandler("status", cmd_status, filters=only_recipient))
    app.add_error_handler(on_error)

    app.job_queue.run_repeating(send_ping, interval=cfg["interval"], first=5)
    log.info(
        "Starting: chat=%s interval=%ss paused=%s count=%s",
        cfg["chat_id"], cfg["interval"], state["paused"], state["count"],
    )
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
