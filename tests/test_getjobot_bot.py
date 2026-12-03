import asyncio
import contextlib
import importlib.util
import io
import os
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from getjobot.telegram import TelegramError
from prep import db
from prep.config import load_settings
from tests.helpers import IsolatedTestCase

HAVE_SDKS = all(importlib.util.find_spec(name) for name in ("anthropic", "mcp"))
if HAVE_SDKS:
    from getjobot import agent, bot

USER, STRANGER = 42, 666


def update(text: str | None = "any new jobs?", chat: int = USER, sender: int | None = USER, kind: str = "private",
           update_id: int = 1) -> dict:
    message = {"message_id": 1, "chat": {"id": chat, "type": kind}}
    if sender is not None:
        message["from"] = {"id": sender}
    if text is not None:
        message["text"] = text
    return {"update_id": update_id, "message": message}


class FakeTelegram:
    """Plays a script of polls (lists of updates, or errors), then stops the bot; keeps what happened, in order."""

    chat_id = USER

    def __init__(self, *polls: object, start: tuple = (), send_error: Exception | None = None) -> None:
        self.polls, self.start, self.send_error = list(polls), list(start), send_error
        self.events: list[tuple] = []

    def forget_waiting(self) -> None:
        self.events.append(("forget",))
        if self.start:
            raise self.start.pop(0)

    def poll(self) -> list[dict]:
        step = self.polls.pop(0) if self.polls else TelegramError("end", stop=True)
        if isinstance(step, Exception):
            raise step
        return step

    def confirm(self, update_id: int) -> None:
        self.events.append(("confirm", update_id))

    def send(self, text: str) -> None:
        self.events.append(("send", text))
        if self.send_error:
            raise self.send_error

    def sent(self) -> list[str]:
        return [event[1] for event in self.events if event[0] == "send"]


@unittest.skipUnless(HAVE_SDKS, "needs the anthropic and mcp SDKs: run with getjobot/.venv")
class BotTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ask = self.patch(agent, "ask", mock.AsyncMock(return_value="SECRET-ANSWER"))
        self.sleep = self.patch(bot.time, "sleep", mock.Mock())

    def patch(self, target: object, name: str, value: object) -> mock.Mock:
        patcher = mock.patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def serve(self, telegram: FakeTelegram) -> list[str]:
        """Run the bot until the script ends; returns the log lines."""
        with self.assertLogs("getjobot.bot", "DEBUG") as logs, self.assertRaises(TelegramError):
            bot.run(telegram, "claude-sonnet-5-5", load_settings())
        return logs.output


class ServeTest(BotTest):
    def test_the_users_question_is_answered_in_order(self) -> None:
        telegram = FakeTelegram([], [update("one", update_id=5), update("two", update_id=6)])
        self.serve(telegram)
        self.assertEqual([call.args[0] for call in self.ask.call_args_list], ["one", "two"])
        self.assertEqual(self.ask.call_args.args[1], "claude-sonnet-5-5")
        self.assertIs(self.ask.call_args.args[3], agent.no_trace)
        self.assertEqual(telegram.events, [("forget",), ("confirm", 6), ("send", "SECRET-ANSWER"),
                                           ("send", "SECRET-ANSWER")])

    def test_everyone_else_is_ignored_without_a_claude_call(self) -> None:
        strange = [update(chat=STRANGER, sender=STRANGER), update(chat=-7, sender=USER, kind="group"),
                   update(chat=USER, sender=STRANGER), update(chat=STRANGER, sender=USER), update(sender=None),
                   update(kind="group"), {"update_id": 1, "callback_query": {"from": {"id": USER}}}]
        for one in strange:
            with self.subTest(update=one):
                telegram = FakeTelegram([one])
                self.serve(telegram)
                self.assertEqual(telegram.sent(), [])
        self.ask.assert_not_called()

    def test_start_and_messages_without_text_cost_nothing(self) -> None:
        telegram = FakeTelegram([update("/start"), update(None), update("  ")])
        self.serve(telegram)
        self.assertEqual(telegram.sent(), [bot.START, bot.TEXT_ONLY, bot.TEXT_ONLY])
        self.ask.assert_not_called()

    def test_failures_get_a_short_reply_and_the_bot_goes_on(self) -> None:
        self.ask.side_effect = [agent.AgentError("Claude could not be reached"), ValueError("SECRET-DETAIL"),
                                "Fine."]
        telegram = FakeTelegram([update()], [update()], [update()])
        logs = self.serve(telegram)
        self.assertEqual(telegram.sent(), ["Claude could not be reached.", bot.FAILED, "Fine."])
        self.assertNotIn("SECRET", "".join(logs))

    def test_slow_answer_is_stopped(self) -> None:
        async def slow(*args: object) -> str:
            await asyncio.sleep(60)
            return "late"
        self.patch(agent, "ask", slow)
        self.patch(bot, "ANSWER_SECONDS", 0.01)
        telegram = FakeTelegram([update()])
        self.serve(telegram)
        self.assertEqual(telegram.sent(), [bot.TOO_SLOW])

    def test_unsent_reply_is_logged_and_the_bot_goes_on(self) -> None:
        telegram = FakeTelegram([update()], [update()], send_error=TelegramError("Telegram answered with an error (403)"))
        logs = self.serve(telegram)
        self.assertEqual(len([line for line in logs if "reply not sent" in line]), 2)

    def test_network_failures_are_retried_with_longer_waits(self) -> None:
        down = TelegramError("down")
        telegram = FakeTelegram(down, down, TelegramError("limited", retry_after=99), [], down, start=(down,))
        self.serve(telegram)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [5, 10, 20, 99, 5])
        self.assertEqual(telegram.events, [("forget",), ("forget",)])

    def test_not_answered_when_it_could_not_be_confirmed(self) -> None:
        telegram = FakeTelegram([update()])
        telegram.confirm = mock.Mock(side_effect=TelegramError("down"))
        self.serve(telegram)
        self.ask.assert_not_called()

    def test_logs_hold_no_message_no_answer_and_no_id(self) -> None:
        logs = "".join(self.serve(FakeTelegram([update("SECRET-QUESTION"), update("SECRET", chat=STRANGER)])))
        self.assertRegex(logs, r"replied \d+ ms")
        self.assertIn("ignored a message", logs)
        self.assertNotIn("SECRET", logs)
        self.assertNotIn(str(STRANGER), logs)


class SentTest(BotTest):
    OFFER = {"section": "top", "id": "x:1", "company": "Initech", "title": "SECRET-TITLE", "location": "London",
             "url": "https://jobs.example.com/x", "why": "8/10 fit", "cv_fit": 6}
    FOUND = {"offers": [OFFER], "more_left": 0, "still_checking": 0, "held": 0, "waiting_decision": 0}

    def setUp(self) -> None:
        super().setUp()
        db.connect(self.prep_db).close()
        self.answer_with(new_top_offers=self.FOUND)

    def answer_with(self, **found: dict) -> None:
        async def ask(*args: object) -> str:
            args[4].update(found)
            return "Here."
        self.patch(agent, "ask", ask)

    def recorded(self) -> list[str]:
        with closing(db.connect(self.prep_db)) as conn:
            return [o["getjo_job_id"] for o in db.sent_offers(conn)]

    def test_recorded_after_telegram_accepts(self) -> None:
        telegram = FakeTelegram([update()])
        before: list = []
        send = telegram.send
        telegram.send = lambda text: (before.extend(self.recorded()), send(text))
        logs = "".join(self.serve(telegram))
        self.assertIn("1. SECRET-TITLE", telegram.sent()[0])
        self.assertEqual((before, self.recorded()), ([], ["x:1"]))
        self.assertIn("1 offer(s) recorded as sent", logs)
        self.assertNotIn("SECRET", logs)

    def test_not_recorded_when_telegram_refuses(self) -> None:
        self.serve(FakeTelegram([update()], send_error=TelegramError("down")))
        self.assertEqual(self.recorded(), [])

    def test_a_repeated_list_is_not_recorded(self) -> None:
        self.answer_with(sent_offers={"offers": [{**self.OFFER, "state": "waiting"}], "sent_at": "2026-01-20",
                                      "waiting_decision": 1})
        self.serve(FakeTelegram([update()]))
        self.assertEqual(self.recorded(), [])

    def test_a_failed_answer_is_not_recorded(self) -> None:
        async def ask(*args: object) -> str:
            args[4]["new_top_offers"] = self.FOUND
            raise agent.AgentError("Claude could not be reached")
        self.patch(agent, "ask", ask)
        self.serve(FakeTelegram([update()]))
        self.assertEqual(self.recorded(), [])

    def test_a_record_that_fails_leaves_the_bot_running(self) -> None:
        with mock.patch.object(db, "record_sent", side_effect=sqlite3.OperationalError("SECRET")):
            telegram = FakeTelegram([update()], [update()])
            logs = "".join(self.serve(telegram))
        self.assertEqual(len(telegram.sent()), 2)
        self.assertIn("not recorded: OperationalError", logs)
        self.assertNotIn("SECRET", logs)


class CommandTest(BotTest):
    def main(self, error: BaseException, **env: str) -> tuple[int, str, mock.Mock]:
        err = io.StringIO()
        values = {"ANTHROPIC_API_KEY": "k", "GETJOBOT_TELEGRAM_TOKEN": "SECRET", "GETJOBOT_CHAT_ID": "42",
                  "GETJOBOT_MODEL": "", **env}
        with mock.patch.dict(os.environ, values), mock.patch.object(bot, "run", side_effect=error) as run, \
                mock.patch("logging.basicConfig"), contextlib.redirect_stderr(err):
            return bot.main(), err.getvalue(), run

    def test_missing_settings_are_named(self) -> None:
        for name in ("ANTHROPIC_API_KEY", "GETJOBOT_TELEGRAM_TOKEN", "GETJOBOT_CHAT_ID"):
            code, err, run = self.main(KeyboardInterrupt(), **{name: ""})
            self.assertEqual((code, err), (2, f"{name} is not set.\n"))
            run.assert_not_called()

    def test_only_a_private_chat_id(self) -> None:
        for value in ("-42", "@name", "4 2", "²"):
            self.assertEqual(self.main(KeyboardInterrupt(), GETJOBOT_CHAT_ID=value)[0], 2)

    def test_client_gets_the_chat_and_the_default_model(self) -> None:
        code, _, run = self.main(KeyboardInterrupt())
        telegram, model, _ = run.call_args.args
        self.assertEqual((code, telegram.chat_id, model), (0, 42, "claude-sonnet-5-5"))

    def test_refusal_stops_with_a_plain_line(self) -> None:
        code, err, _ = self.main(TelegramError("Telegram answered with an error (401)", stop=True))
        self.assertEqual(code, 1)
        self.assertIn("(401). Check the token", err)
        self.assertNotIn("SECRET", err)


if __name__ == "__main__":
    unittest.main()
