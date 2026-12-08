"""Tests for the chat bot core and platform adapters (no network).

Run: python -m unittest discover -s tests -v
"""

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot_core import Bot, JsonStore  # noqa: E402
from adapters import DiscordAdapter, TelegramAdapter  # noqa: E402


def msg(text, user_id=42, user_name="tama", platform="telegram", chat_id=42):
    return {"platform": platform, "chat_id": chat_id, "user_id": user_id,
            "user_name": user_name, "text": text}


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self._payload = payload or {}
        self.status = status

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CaptureOpener:
    def __init__(self, payload=None):
        self.requests = []
        self.payload = payload or {"ok": True}

    def __call__(self, req, timeout=10):
        body = json.loads(req.data.decode()) if req.data else None
        self.requests.append({"url": req.full_url, "body": body})
        return FakeResponse(self.payload)


class CoreBotTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.bot = Bot(store=JsonStore(), rng=random.Random(7), now_fn=self.clock)

    def say(self, text, **kwargs):
        replies = self.bot.handle(msg(text, **kwargs))
        self.assertEqual(len(replies), 1)
        return replies[0]["text"]

    def test_basic_commands(self):
        self.assertIn("Hello, tama", self.say("/start"))
        self.assertEqual(self.say("/ping"), "pong")
        self.assertEqual(self.say("/echo hello there"), "hello there")
        self.assertIn("/roll", self.say("/help"))

    def test_unknown_command_and_plain_text(self):
        self.assertIn("Unknown command", self.say("/bogus"))
        self.assertIn("/help", self.say("just chatting"))

    def test_roll_bounds_and_determinism(self):
        text = self.say("/roll 6")
        rolled = int(text.split("rolled a ")[1].split(" ")[0])
        self.assertTrue(1 <= rolled <= 6)
        self.assertIn("between 2 and 1000", self.say("/roll 1"))
        self.assertIn("whole number", self.say("/roll banana"))
        # Same seed, fresh bot -> same first roll.
        clone = Bot(store=JsonStore(), rng=random.Random(7), now_fn=self.clock)
        self.assertEqual(clone.handle(msg("/roll 6"))[0]["text"], text)

    def test_todo_flow(self):
        self.say("/todo add water the plants")
        self.say("/todo add ship it")
        listing = self.say("/todo list")
        self.assertIn("water the plants", listing)
        self.assertIn("1. [ ]", listing)
        self.say("/todo done 1")
        listing = self.say("/todo list")
        self.assertIn("1. [x]", listing)
        self.assertIn("No such item", self.say("/todo done 99"))
        self.say("/todo clear")
        self.assertIn("empty", self.say("/todo list"))

    def test_todos_are_per_user(self):
        self.say("/todo add tama task", user_id=42)
        other = self.say("/todo list", user_id=99)
        self.assertIn("empty", other)
        mine = self.say("/todo list", user_id=42)
        self.assertIn("tama task", mine)

    def test_reminders_fire_when_due(self):
        self.say("/remind 5 stretch")
        self.assertEqual(self.bot.tick(), [])
        self.clock.now += 4 * 60
        self.assertEqual(self.bot.tick(), [])
        self.clock.now += 2 * 60
        due = self.bot.tick()
        self.assertEqual(len(due), 1)
        self.assertIn("stretch", due[0]["text"])
        self.assertEqual(self.bot.tick(), [])  # delivered once

    def test_reminder_list_and_forget(self):
        self.say("/remind 5 alpha")
        self.say("/remind 10 beta")
        listing = self.say("/reminders")
        self.assertIn("alpha", listing)
        self.assertIn("beta", listing)
        self.say("/forget 1")
        listing = self.say("/reminders")
        self.assertNotIn("alpha", listing)
        self.assertIn("beta", listing)

    def test_reminder_validation(self):
        self.assertIn("Minutes must be a number", self.say("/remind later maybe"))
        self.assertIn("between 0 and 43200", self.say("/remind 999999 far future"))

    def test_stats_count_activity(self):
        self.say("/ping")
        self.say("hello")
        stats = self.say("/stats")
        self.assertIn("messages: 3", stats)
        self.assertIn("commands: 2", stats)

    def test_store_persists_todos(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            bot = Bot(store=JsonStore(path), rng=random.Random(1), now_fn=self.clock)
            bot.handle(msg("/todo add durable task"))
            reloaded = Bot(store=JsonStore(path), rng=random.Random(1), now_fn=self.clock)
            text = reloaded.handle(msg("/todo list"))[0]["text"]
            self.assertIn("durable task", text)


class AdapterTests(unittest.TestCase):
    def test_telegram_parse_and_send(self):
        opener = CaptureOpener()
        adapter = TelegramAdapter("TOKEN", opener=opener)
        update = {"update_id": 5, "message": {
            "chat": {"id": 777}, "from": {"id": 42, "first_name": "tama"},
            "text": "/ping"}}
        parsed = adapter.parse_update(update)
        self.assertEqual(parsed["platform"], "telegram")
        self.assertEqual(parsed["chat_id"], 777)
        self.assertEqual(parsed["text"], "/ping")
        adapter.send({"chat_id": 777, "text": "pong"})
        req = opener.requests[-1]
        self.assertIn("api.telegram.org/botTOKEN/sendMessage", req["url"])
        self.assertEqual(req["body"], {"chat_id": 777, "text": "pong"})

    def test_telegram_ignores_non_text_updates(self):
        adapter = TelegramAdapter("T", opener=CaptureOpener())
        self.assertIsNone(adapter.parse_update({"update_id": 1, "edited_message": {"text": "x"}}))
        self.assertIsNone(adapter.parse_update({"update_id": 2, "message": {"chat": {"id": 1}}}))

    def test_discord_parse_ignores_bots(self):
        adapter = DiscordAdapter(webhook_url="https://discord.com/api/webhooks/x/y",
                                 opener=CaptureOpener())
        event = {"t": "MESSAGE_CREATE", "d": {
            "channel_id": "999", "content": "/roll",
            "author": {"id": "7", "username": "tama", "bot": False}}}
        parsed = adapter.parse_message(event)
        self.assertEqual(parsed["user_name"], "tama")
        bot_event = {"t": "MESSAGE_CREATE", "d": {
            "channel_id": "999", "content": "/roll",
            "author": {"id": "8", "username": "otherbot", "bot": True}}}
        self.assertIsNone(adapter.parse_message(bot_event))
        self.assertIsNone(adapter.parse_message({"t": "READY", "d": {}}))

    def test_discord_webhook_send(self):
        opener = CaptureOpener()
        adapter = DiscordAdapter(webhook_url="https://discord.com/api/webhooks/1/abc", opener=opener)
        adapter.send({"chat_id": "999", "text": "pong"})
        self.assertEqual(opener.requests[-1]["body"]["content"], "pong")

    def test_end_to_end_telegram_round_trip(self):
        opener = CaptureOpener()
        adapter = TelegramAdapter("TOKEN", opener=opener)
        bot = Bot(store=JsonStore(), rng=random.Random(3))
        update = {"update_id": 9, "message": {
            "chat": {"id": 5}, "from": {"id": 42, "first_name": "tama"},
            "text": "/echo round trip"}}
        incoming = adapter.parse_update(update)
        for reply in bot.handle(incoming):
            adapter.send(reply)
        self.assertEqual(opener.requests[-1]["body"]["text"], "round trip")


if __name__ == "__main__":
    unittest.main()
