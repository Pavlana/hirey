"""The Telegram bot: questions from the user's own chat, answered by the agent loop.

    getjobot/.venv/bin/python -m getjobot.bot

Long polling only: the bot calls Telegram and opens no port. A message counts only when its chat
and its sender are the one id in GETJOBOT_CHAT_ID; every other message is dropped without a reply.
Logs go to stderr: tool names, timings and error types, never messages, the chat id or the token.
"""

import asyncio
import logging
import os
import sys
import time
from typing import Any

from getjobot import agent
from getjobot.telegram import Telegram, TelegramError
from prep.config import Settings, load_settings

log = logging.getLogger("getjobot.bot")

ANSWER_SECONDS = 300
FIRST_WAIT_SECONDS = 5
LONGEST_WAIT_SECONDS = 60

START = "Ask about new job offers or your applications. Each message is a separate question."
TEXT_ONLY = "Please ask in text."
TOO_SLOW = "I stopped: the answer took too long. Try again later."
FAILED = "Something went wrong. Try again later."


def from_user(message: dict[str, Any], chat_id: int) -> bool:
    """True for a message the user wrote in their private chat with the bot."""
    chat, sender = message.get("chat") or {}, message.get("from") or {}
    return chat.get("type") == "private" and chat.get("id") == chat_id and sender.get("id") == chat_id


def reply_to(message: dict[str, Any], model: str, settings: Settings) -> str:
    """The reply to one message; a question without text, or /start, is not sent to Claude."""
    question = (message.get("text") or "").strip()
    if not question:
        return TEXT_ONLY
    if question.split()[0] == "/start":
        return START
    try:
        return asyncio.run(asyncio.wait_for(agent.ask(question, model, settings, agent.no_trace), ANSWER_SECONDS))
    except agent.AgentError as e:
        log.error("no answer: %s", e)
        return f"{e}."
    except TimeoutError:
        log.error("no answer: timed out")
        return TOO_SLOW
    except Exception as e:  # the bot keeps running, and a traceback may hold the question
        log.error("no answer: %s", type(e).__name__)
        return FAILED


def handle(telegram: Telegram, update: dict[str, Any], model: str, settings: Settings) -> None:
    message = update.get("message") or {}
    if not from_user(message, telegram.chat_id):
        log.info("ignored a message")
        return
    started = time.perf_counter()
    answer = reply_to(message, model, settings)
    try:
        telegram.send(answer)
    except TelegramError as e:
        log.error("reply not sent: %s", e)
        return
    log.info("replied %.0f ms", (time.perf_counter() - started) * 1000)


def serve_once(telegram: Telegram, model: str, settings: Settings) -> None:
    """Wait for messages and answer them. They are confirmed first: after a crash a question is lost, never
    asked (and paid for) twice."""
    updates = telegram.poll()
    if updates:
        telegram.confirm(updates[-1]["update_id"])
    for update in updates:
        handle(telegram, update, model, settings)


def run(telegram: Telegram, model: str, settings: Settings) -> None:
    """Serve until Telegram refuses for good (raises TelegramError). Other failures are retried."""
    ready, wait = False, FIRST_WAIT_SECONDS
    while True:
        try:
            if not ready:
                telegram.forget_waiting()
                ready = True
                log.info("waiting for messages")
            serve_once(telegram, model, settings)
            wait = FIRST_WAIT_SECONDS
        except TelegramError as e:
            if e.stop:
                raise
            log.warning("%s; trying again", e)
            time.sleep(max(wait, e.retry_after))
            wait = min(wait * 2, LONGEST_WAIT_SECONDS)


def main() -> int:
    agent.set_up_logging()
    for name in ("ANTHROPIC_API_KEY", "GETJOBOT_TELEGRAM_TOKEN", "GETJOBOT_CHAT_ID"):
        if not os.environ.get(name):
            print(f"{name} is not set.", file=sys.stderr)
            return 2
    chat_id = os.environ["GETJOBOT_CHAT_ID"]
    if not (chat_id.isascii() and chat_id.isdigit()):
        print("GETJOBOT_CHAT_ID must be the number of a private chat.", file=sys.stderr)
        return 2
    telegram = Telegram(os.environ["GETJOBOT_TELEGRAM_TOKEN"], int(chat_id))
    try:
        run(telegram, agent.model_name(), load_settings())
    except TelegramError as e:
        print(f"{e}. Check the token, and that no other program or webhook reads this bot's messages.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
