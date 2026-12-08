"""Platform adapters: Telegram Bot API and Discord, over urllib.

Each adapter converts platform payloads into the core bot's IncomingMessage
shape and sends OutgoingMessage replies through the platform HTTP API. HTTP
goes through an injectable `opener` (urllib.request.urlopen by default) so
tests can capture requests without any network.
"""

import json
import urllib.request


def _post_json(opener, url, payload, timeout=10):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json"},
    )
    with opener(req, timeout=timeout) as resp:
        raw = resp.read()
        return json.loads(raw.decode("utf-8")) if raw else {}


# ------------------------------------------------------------------- telegram

class TelegramAdapter:
    def __init__(self, token, opener=None):
        self.token = token
        self.opener = opener or urllib.request.urlopen
        self.api = f"https://api.telegram.org/bot{token}"
        self._offset = 0

    def parse_update(self, update: dict) -> dict | None:
        """Telegram update -> IncomingMessage, or None for non-messages."""
        message = update.get("message")
        if not message or "text" not in message:
            return None  # edits, stickers, service events: not commands
        sender = message.get("from", {})
        return {
            "platform": "telegram",
            "chat_id": message["chat"]["id"],
            "user_id": sender.get("id"),
            "user_name": sender.get("first_name", ""),
            "text": message["text"],
        }

    def send(self, outgoing: dict) -> dict:
        return _post_json(self.opener, f"{self.api}/sendMessage", {
            "chat_id": outgoing["chat_id"],
            "text": outgoing["text"],
        })

    def poll_once(self, timeout=25) -> list[dict]:
        """One long-poll round; returns parsed incoming messages."""
        url = f"{self.api}/getUpdates?timeout={timeout}&offset={self._offset}"
        req = urllib.request.Request(url, method="GET")
        with self.opener(req, timeout=timeout + 10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        incoming = []
        for update in payload.get("result", []):
            self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
            parsed = self.parse_update(update)
            if parsed:
                incoming.append(parsed)
        return incoming


# ------------------------------------------------------------------- discord

class DiscordAdapter:
    """Discord via webhook sends + message-event parsing.

    A full gateway client needs a websocket library; this adapter covers the
    webhook-out and inbound-event-in halves honestly, which is everything the
    core bot needs once events are delivered (e.g. by a gateway bridge).
    """

    def __init__(self, webhook_url=None, bot_token=None, opener=None):
        self.webhook_url = webhook_url
        self.bot_token = bot_token
        self.opener = opener or urllib.request.urlopen

    def parse_message(self, event: dict) -> dict | None:
        """Discord MESSAGE_CREATE event -> IncomingMessage or None (bots ignored)."""
        if event.get("t") != "MESSAGE_CREATE":
            return None
        data = event.get("d", {})
        author = data.get("author", {})
        if author.get("bot"):
            return None
        return {
            "platform": "discord",
            "chat_id": data.get("channel_id"),
            "user_id": author.get("id"),
            "user_name": author.get("username", ""),
            "text": data.get("content", ""),
        }

    def send(self, outgoing: dict) -> dict:
        if self.webhook_url:
            return _post_json(self.opener, self.webhook_url, {
                "content": outgoing["text"],
                "thread_name": None,
            })
        if self.bot_token:
            url = f"https://discord.com/api/v10/channels/{outgoing['chat_id']}/messages"
            data = json.dumps({"content": outgoing["text"]}).encode("utf-8")
            req = urllib.request.Request(url, data=data, method="POST", headers={
                "Content-Type": "application/json",
                "Authorization": f"Bot {self.bot_token}",
            })
            with self.opener(req, timeout=10) as resp:
                raw = resp.read()
                return json.loads(raw.decode("utf-8")) if raw else {}
        raise RuntimeError("DiscordAdapter needs webhook_url or bot_token")
