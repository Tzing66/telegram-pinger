// Telegram pinger on Cloudflare Workers.
// - A cron trigger sends a random message from messages.txt every 2 minutes.
// - Telegram calls this worker's URL (webhook) for /stop, /start and /status.
// - State (paused, count, rotation queue) lives in D1 so it survives redeploys.
import messagesText from "../../messages.txt";

const MESSAGES = [...new Set(messagesText.split("\n").map((s) => s.trim()).filter(Boolean))];
const TZ = "Asia/Kolkata";

// ---------- state ----------

async function loadState(env) {
  const row = await env.DB.prepare("SELECT value FROM state WHERE key = 'state'").first();
  return {
    paused: false,
    count: 0,
    last_sent: null,
    last_message: null,
    queue: [],
    started: null,
    ...(row ? JSON.parse(row.value) : {}),
  };
}

async function saveState(env, state) {
  await env.DB.prepare(
    "INSERT INTO state (key, value) VALUES ('state', ?1) ON CONFLICT(key) DO UPDATE SET value = ?1",
  )
    .bind(JSON.stringify(state))
    .run();
}

// Shuffle bag: every message is used once, in random order, before any repeats.
// A new round never starts with the message that ended the previous one.
function nextMessage(state) {
  let queue = state.queue.filter((m) => MESSAGES.includes(m)); // messages.txt may have changed
  if (queue.length === 0) {
    queue = [...MESSAGES];
    for (let i = queue.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [queue[i], queue[j]] = [queue[j], queue[i]];
    }
    if (queue.length > 1 && queue[0] === state.last_message) {
      const swap = 1 + Math.floor(Math.random() * (queue.length - 1));
      [queue[0], queue[swap]] = [queue[swap], queue[0]];
    }
  }
  state.queue = queue;
  return queue[0];
}

// ---------- time ----------

function fmtTime(date) {
  const hm = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  return `${hm.format(date)} IST`;
}

// QUIET_HOURS like "23-07" or "23:30-07:00", in IST. Empty = always send.
function inQuietHours(date, quiet) {
  if (!quiet) return false;
  const toMin = (s) => {
    const [h, m = "0"] = s.trim().split(":");
    return Number(h) * 60 + Number(m);
  };
  const [start, end] = quiet.split("-").map(toMin);
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(date);
  const now = Number(parts.find((p) => p.type === "hour").value) * 60 +
    Number(parts.find((p) => p.type === "minute").value);
  return start <= end ? now >= start && now < end : now >= start || now < end;
}

// ---------- telegram ----------

async function tg(env, method, body) {
  const res = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

async function sendPing(env) {
  const state = await loadState(env);
  const now = new Date();
  if (!state.started) state.started = now.toISOString();
  if (state.paused) return;
  if (inQuietHours(now, env.QUIET_HOURS)) {
    console.log("Quiet hours, skipping");
    return;
  }

  // Peek now, pop only after a successful send, so a failed send retries the same message.
  const text = nextMessage(state);
  let res;
  try {
    res = await tg(env, "sendMessage", { chat_id: env.CHAT_ID, text });
  } catch (e) {
    console.log(`Network problem, will try next tick: ${e}`);
    return;
  }
  if (!res.ok) {
    // 429 (rate limit) and other errors: skip this tick; the next one is 2 minutes away.
    console.log(`Telegram error ${res.error_code}: ${res.description}`);
    return;
  }

  state.queue.shift();
  state.last_message = text;
  state.count += 1;
  state.last_sent = now.toISOString();
  await saveState(env, state);
  console.log(`Sent ${JSON.stringify(text)}`);
}

async function handleCommand(env, message) {
  // Accept commands only from the configured chat.
  if (String(message.chat?.id) !== String(env.CHAT_ID)) return;
  const command = (message.text || "").trim().split(/\s+/)[0].split("@")[0].toLowerCase();
  const state = await loadState(env);
  let reply;

  if (command === "/stop") {
    state.paused = true;
    await saveState(env, state);
    reply = "Paused. Send /start to resume.";
  } else if (command === "/start") {
    state.paused = false;
    await saveState(env, state);
    reply = "Resumed.";
  } else if (command === "/status") {
    reply = [
      `Status: ${state.paused ? "paused" : "running"}`,
      `Total sent: ${state.count}`,
      `Last sent: ${state.last_sent ? fmtTime(new Date(state.last_sent)) : "never"}`,
      `Running since: ${state.started ? new Date(state.started).toLocaleString("en-GB", { timeZone: TZ }) + " IST" : "not started"}`,
    ].join("\n");
  } else {
    return;
  }
  await tg(env, "sendMessage", { chat_id: message.chat.id, text: reply });
}

// ---------- entry points ----------

export default {
  async scheduled(event, env, ctx) {
    await sendPing(env);
  },

  async fetch(request, env) {
    // Only Telegram knows the webhook secret, so anyone else hitting the URL is ignored.
    if (
      request.method !== "POST" ||
      request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET
    ) {
      return new Response("Not found", { status: 404 });
    }
    try {
      const update = await request.json();
      if (update.message) await handleCommand(env, update.message);
    } catch (e) {
      console.log(`Webhook error: ${e}`);
    }
    // Always 200, otherwise Telegram keeps re-sending the same update.
    return new Response("ok");
  },
};
