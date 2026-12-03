"""The Telegram Bot API, two methods only, for one chat. Standard library.

The client is built with the one chat it may write to; send() takes no chat id. The token is part
of every URL, so errors are raised without the original one, which may hold the URL.
"""

import http.client
import json
import urllib.error
import urllib.request
from typing import Any

API = "https://api.telegram.org"
POLL_SECONDS = 50  # how long Telegram holds a getUpdates call when there is nothing new
CALL_SECONDS = 30
MAX_MESSAGE_UNITS = 4096  # Telegram's limit, counted in UTF-16 code units to be safe
STOP_CODES = (401, 404, 409)  # wrong token; wrong token; another program polls or a webhook is set


class TelegramError(Exception):
    """A call failed; the text is safe to log. `stop`: trying again cannot help."""

    def __init__(self, text: str, stop: bool = False, retry_after: int = 0) -> None:
        super().__init__(text)
        self.stop, self.retry_after = stop, retry_after


def split_message(text: str) -> list[str]:
    """The text in parts Telegram accepts, cut at a line end or a space when there is one."""
    parts = []
    rest = text.strip()
    while rest:
        encoded = rest.encode("utf-16-le", "replace")
        head = encoded[:MAX_MESSAGE_UNITS * 2].decode("utf-16-le", "ignore")
        if len(head) < len(rest):
            cut = max(head.rfind("\n"), 0) or max(head.rfind(" "), 0) or len(head)
            head = head[:cut]
        parts.append(head.rstrip())
        rest = rest[len(head):].lstrip()
    return parts


def http_error(error: urllib.error.HTTPError) -> TelegramError:
    try:
        retry_after = int(json.load(error)["parameters"]["retry_after"])
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        retry_after = 0
    return TelegramError(f"Telegram answered with an error ({error.code})", error.code in STOP_CODES, retry_after)


class Telegram:
    def __init__(self, token: str, chat_id: int) -> None:
        self.token, self.chat_id = token, chat_id

    def call(self, method: str, parameters: dict[str, Any], seconds: int = CALL_SECONDS) -> Any:
        try:
            request = urllib.request.Request(f"{API}/bot{self.token}/{method}", json.dumps(parameters).encode(),
                                             {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=seconds) as response:
                return json.load(response)["result"]
        except urllib.error.HTTPError as e:
            with e:
                raise http_error(e) from None
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:
            raise TelegramError(f"Telegram could not be reached ({type(e).__name__})") from None

    def poll(self) -> list[dict[str, Any]]:
        """Wait for updates that were not confirmed yet, oldest first; empty when none came."""
        return self.call("getUpdates", {"timeout": POLL_SECONDS, "allowed_updates": ["message"]},
                         POLL_SECONDS + CALL_SECONDS)

    def confirm(self, update_id: int) -> None:
        """Tell Telegram that this update and all before it are done: poll() never returns them again."""
        self.call("getUpdates", {"offset": update_id + 1, "timeout": 0, "limit": 1})

    def forget_waiting(self) -> None:
        """Drop everything sent while the bot was off."""
        waiting = self.call("getUpdates", {"offset": -1, "timeout": 0, "limit": 1})
        if waiting:
            self.confirm(waiting[-1]["update_id"])

    def send(self, text: str) -> None:
        for part in split_message(text):
            self.call("sendMessage", {"chat_id": self.chat_id, "text": part,
                                      "link_preview_options": {"is_disabled": True}})
