# Chat Bot — Telegram + Discord

One bot brain, two platforms. Commands, per-user todos and scheduled reminders
live in a platform-agnostic core; Telegram and Discord adapters translate
payloads in and out over plain HTTP. Standard library only.

## Quick start

```sh
cd 14-chat-bot

python bot.py demo                              # scripted conversation, no tokens
python bot.py simulate "/roll 20"               # one-shot against saved state

# Live Telegram (long-poll):
TELEGRAM_TOKEN=123:abc python bot.py telegram

# Discord outgoing/reminders via webhook:
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/… python bot.py discord
```

## Commands

| Command | Behaviour |
| --- | --- |
| `/start`, `/help`, `/ping` | greeting, help text, liveness |
| `/echo <text>` | repeat back |
| `/roll [sides]` | dice roll, 2–1000 sides, seeded RNG |
| `/todo add …` / `list` / `done <n>` / `clear` | per-user lists, isolated by platform+user |
| `/remind <minutes> <text>` | schedule; fires via the ticker's `tick()` |
| `/reminders`, `/forget <n>` | inspect/cancel pending reminders |
| `/stats` | messages/commands/reminders counters |

State (todos + reminders) persists to `bot_state.json` (override: `BOT_STATE`).

## Architecture

```
bot_core.py    Bot: command dispatch, JsonStore, scheduler tick()
               Clock and RNG are injected -> fully deterministic in tests
adapters.py    TelegramAdapter (update parsing, sendMessage, getUpdates
               long-poll with offset tracking)
               DiscordAdapter (MESSAGE_CREATE parsing with bot-filter,
               webhook or bot-token sending)
bot.py         demo / simulate / telegram (live poll) / discord (ticker)
tests/         15 tests: core behaviour + adapters with a capturing fake HTTP
```

**Honest scoping:** Telegram runs fully live (Bot API long-poll needs no
webhook or public URL). Discord's official gateway requires a websocket
client library, so the adapter covers inbound-event parsing and both sending
paths (webhook and bot token) — plug any gateway bridge in front of
`parse_message` and the same core serves Discord chats.

## Tests

```sh
python -m unittest discover -s tests -v
```

15 tests: every command (incl. validation paths), dice determinism under a
seed, per-user todo isolation, reminder scheduling against a fake clock
(not due → due → delivered exactly once), listing/forgetting reminders,
JSON persistence, Telegram update parsing (non-text updates ignored) and
send payloads captured through a fake opener, Discord bot-message filtering,
and a full Telegram parse → core → send round trip.

```
Ran 15 tests — OK
```

## Design notes

**Adapters translate; the core decides.** Platform payloads are notoriously
shaped differently (Telegram `chat.id` ints vs Discord `channel_id` strings,
`author.bot` flags…). Normalising everything into one
`{platform, chat_id, user_id, user_name, text}` shape at the edge keeps all
business logic in one testable place — and lets a third platform join as one
more small file.

**Time is injected.** Reminders are where bots get flaky in tests. With
`now_fn` swappable, the test advances a fake clock past the due time and
asserts delivery count and exactly-once semantics — no sleeping, no flakes.

**Fail soft.** Unknown commands teach (`Try /help`), non-text updates are
dropped quietly, bot-authored Discord messages are ignored so bots can't
loop each other. A chat bot's worst bug is spam; every default here avoids it.

## Screenshot

CLI tool — `python bot.py demo` plays a scripted conversation;
`python bot.py telegram` with a real token makes it live in any chat.
