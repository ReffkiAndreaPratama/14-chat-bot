"""Chat bot runner.

Modes:
  python bot.py demo                 scripted conversation against the core
  python bot.py simulate "/roll 20"  one-shot simulated message (telegram user)
  python bot.py telegram             live Telegram long-poll (TELEGRAM_TOKEN)
  python bot.py discord              reminder ticker for webhook mode
                                     (DISCORD_WEBHOOK_URL); inbound events are
                                     expected from a gateway bridge — see README

State persists to bot_state.json next to this file (override with BOT_STATE).
"""

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

from bot_core import Bot, JsonStore

ROOT = Path(__file__).resolve().parent


def make_bot():
    state = os.environ.get("BOT_STATE", str(ROOT / "bot_state.json"))
    return Bot(store=JsonStore(state), rng=random.Random())


def msg(text, user_name="tama", user_id=42, platform="telegram", chat_id=42):
    return {"platform": platform, "chat_id": chat_id, "user_id": user_id,
            "user_name": user_name, "text": text}


def run_demo():
    bot = Bot(store=JsonStore(), rng=random.Random(7))
    script = [
        "/start", "/ping", "/echo hello bot", "/roll 20",
        "/todo add water the plants", "/todo add ship the release",
        "/todo list", "/todo done 1", "/todo list",
        "/remind 0.001 stretch break",
        "/stats", "/bogus",
    ]
    import time as _time
    for line in script:
        for reply in bot.handle(msg(line)):
            print(f"you> {line}\nbot> {reply['text']}\n")
    _time.sleep(0.2)
    due = bot.tick()
    print(f"tick() delivered {len(due)} reminder(s): {[d['text'] for d in due]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Multi-platform chat bot.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo")
    p = sub.add_parser("simulate")
    p.add_argument("text")
    sub.add_parser("telegram")
    sub.add_parser("discord")
    args = parser.parse_args(argv)

    if args.command == "demo":
        run_demo()
        return 0
    if args.command == "simulate":
        bot = make_bot()
        for reply in bot.handle(msg(args.text)):
            print(reply["text"])
        return 0
    if args.command == "telegram":
        token = os.environ.get("TELEGRAM_TOKEN")
        if not token:
            print("error: TELEGRAM_TOKEN env var is required", file=sys.stderr)
            return 2
        from adapters import TelegramAdapter
        adapter = TelegramAdapter(token)
        bot = make_bot()
        print("Telegram bot polling… Ctrl+C to stop")
        try:
            while True:
                for incoming in adapter.poll_once():
                    for reply in bot.handle(incoming):
                        adapter.send(reply)
                for reply in bot.tick():
                    adapter.send(reply)
        except KeyboardInterrupt:
            print("\nbye")
        return 0
    if args.command == "discord":
        webhook = os.environ.get("DISCORD_WEBHOOK_URL")
        if not webhook:
            print("error: DISCORD_WEBHOOK_URL env var is required", file=sys.stderr)
            return 2
        from adapters import DiscordAdapter
        adapter = DiscordAdapter(webhook_url=webhook)
        bot = make_bot()
        print("Discord reminder ticker running… Ctrl+C to stop")
        try:
            while True:
                for reply in bot.tick():
                    adapter.send(reply)
                time.sleep(5)
        except KeyboardInterrupt:
            print("\nbye")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
