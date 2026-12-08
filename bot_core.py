"""Platform-agnostic chat bot core.

One brain, many mouths: Telegram and Discord adapters (adapters.py) translate
platform payloads into IncomingMessage objects and turn OutgoingMessage
objects back into API calls. All behaviour — commands, per-user todos,
reminders, stats — lives here, behind injected clock and RNG, so the whole
bot is testable without any network.
"""

import json
import random
import time
from pathlib import Path

HELP_TEXT = """Commands:
  /start — greeting
  /help — this text
  /ping — is the bot alive?
  /echo <text> — repeat text back
  /roll [sides] — roll a die (default 6)
  /todo add <text> · /todo list · /todo done <n> · /todo clear
  /remind <minutes> <text> — remind me in N minutes
  /forget <n> — cancel reminder n (see /reminders)
  /reminders — list pending reminders
  /stats — bot statistics"""


class JsonStore:
    """Tiny JSON state: per-user todos and pending reminders."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.data = {"todos": {}, "reminders": []}
        if self.path and self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass

    def save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    # todos keyed "platform:user_id"
    def todos_for(self, key):
        return self.data.setdefault("todos", {}).setdefault(key, [])

    def reminders(self):
        return self.data.setdefault("reminders", [])


class Bot:
    def __init__(self, store=None, rng=None, now_fn=time.time):
        self.store = store or JsonStore()
        self.rng = rng or random.Random()
        self.now_fn = now_fn
        self.stats = {"messages": 0, "commands": 0, "reminders_set": 0}

    # -- entry point -------------------------------------------------------
    def handle(self, message: dict) -> list[dict]:
        """message: {platform, chat_id, user_id, user_name, text} -> replies."""
        self.stats["messages"] += 1
        text = str(message.get("text", "")).strip()
        reply_text = self._dispatch(message, text)
        return [{"platform": message["platform"], "chat_id": message["chat_id"], "text": reply_text}]

    def _dispatch(self, message, text):
        if not text.startswith("/"):
            return "Hi! I respond to commands — try /help."
        self.stats["commands"] += 1
        parts = text[1:].split(None, 1)
        command = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""
        handler = {
            "start": self._cmd_start,
            "help": lambda m, a: HELP_TEXT,
            "ping": lambda m, a: "pong",
            "echo": self._cmd_echo,
            "roll": self._cmd_roll,
            "todo": self._cmd_todo,
            "remind": self._cmd_remind,
            "reminders": self._cmd_reminders,
            "forget": self._cmd_forget,
            "stats": self._cmd_stats,
        }.get(command)
        if handler is None:
            return f"Unknown command /{command}. Try /help."
        return handler(message, args)

    # -- commands ------------------------------------------------------------
    def _cmd_start(self, message, args):
        name = message.get("user_name") or "there"
        return f"Hello, {name}! I'm a tiny bot with todos and reminders. /help shows what I can do."

    def _cmd_echo(self, message, args):
        return args if args else "(nothing to echo — try /echo hello)"

    def _cmd_roll(self, message, args):
        sides = 6
        if args:
            try:
                sides = int(args.split()[0])
            except ValueError:
                return "Usage: /roll [sides] — sides must be a whole number."
            if sides < 2 or sides > 1000:
                return "Sides must be between 2 and 1000."
        return f"🎲 You rolled a {self.rng.randint(1, sides)} (d{sides})."

    def _user_key(self, message):
        return f"{message['platform']}:{message['user_id']}"

    def _cmd_todo(self, message, args):
        todos = self.store.todos_for(self._user_key(message))
        parts = args.split(None, 1)
        sub = parts[0].lower() if parts else ""
        rest = parts[1] if len(parts) > 1 else ""
        if sub == "add":
            if not rest.strip():
                return "Usage: /todo add <text>"
            todos.append({"text": rest.strip(), "done": False, "created_at": self.now_fn()})
            self.store.save()
            return f"Added. ({len(todos)} item(s) on your list)"
        if sub == "list":
            if not todos:
                return "Your list is empty. /todo add <text> to begin."
            lines = []
            for i, todo in enumerate(todos, start=1):
                mark = "x" if todo["done"] else " "
                lines.append(f"{i}. [{mark}] {todo['text']}")
            return "Your list:\n" + "\n".join(lines)
        if sub == "done":
            try:
                index = int(rest.split()[0]) - 1
            except (ValueError, IndexError):
                return "Usage: /todo done <number from /todo list>"
            if index < 0 or index >= len(todos):
                return "No such item."
            todos[index]["done"] = True
            self.store.save()
            return f"Done: {todos[index]['text']}"
        if sub == "clear":
            todos.clear()
            self.store.save()
            return "List cleared."
        return "Usage: /todo add|list|done|clear"

    def _cmd_remind(self, message, args):
        parts = args.split(None, 1)
        if len(parts) < 2:
            return "Usage: /remind <minutes> <text>"
        try:
            minutes = float(parts[0])
        except ValueError:
            return "Minutes must be a number, e.g. /remind 5 stretch"
        if minutes <= 0 or minutes > 60 * 24 * 30:
            return "Minutes must be between 0 and 43200 (30 days)."
        due = self.now_fn() + minutes * 60
        self.store.reminders().append({
            "platform": message["platform"],
            "chat_id": message["chat_id"],
            "user_id": message["user_id"],
            "text": parts[1].strip(),
            "due": due,
        })
        self.store.save()
        self.stats["reminders_set"] += 1
        return f"Reminder set for {minutes:g} minute(s) from now."

    def pending_for(self, message):
        key = self._user_key(message)
        platform = message["platform"]
        return [r for r in self.store.reminders()
                if r["platform"] == platform and f"{platform}:{r['user_id']}" == key]

    def _cmd_reminders(self, message, args):
        mine = self.pending_for(message)
        if not mine:
            return "No pending reminders."
        now = self.now_fn()
        lines = []
        for r in mine:
            left = max(0, int((r["due"] - now) // 60))
            lines.append(f"- in ~{left} min: {r['text']}")
        return "Pending reminders:\n" + "\n".join(lines)

    def _cmd_forget(self, message, args):
        mine = self.pending_for(message)
        try:
            index = int(args.split()[0]) - 1
        except (ValueError, IndexError):
            return "Usage: /forget <number from /reminders>"
        if index < 0 or index >= len(mine):
            return "No such reminder."
        target = mine[index]
        self.store.reminders().remove(target)
        self.store.save()
        return f"Cancelled: {target['text']}"

    def _cmd_stats(self, message, args):
        return (f"messages: {self.stats['messages']}, commands: {self.stats['commands']}, "
                f"reminders set: {self.stats['reminders_set']}")

    # -- scheduler -------------------------------------------------------------
    def tick(self) -> list[dict]:
        """Pop due reminders and return outgoing messages for them."""
        now = self.now_fn()
        due = [r for r in self.store.reminders() if r["due"] <= now]
        if not due:
            return []
        self.store.data["reminders"] = [r for r in self.store.reminders() if r["due"] > now]
        self.store.save()
        return [{"platform": r["platform"], "chat_id": r["chat_id"],
                 "text": f"⏰ Reminder: {r['text']}"} for r in due]
