import email.message
import http.client
import io
import json
import unittest
import urllib.error
from unittest import mock

from getjobot.telegram import Telegram, TelegramError, split_message

TOKEN = "123:SECRET-TOKEN"


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


class SplitTest(unittest.TestCase):
    def test_short_text_is_one_part_and_blank_text_is_none(self) -> None:
        self.assertEqual(split_message(" one\n"), ["one"])
        self.assertEqual(split_message(" \n"), [])

    def test_cut_at_a_line_end(self) -> None:
        first, second = "a" * 4000, "b c " * 50 + "end"
        self.assertEqual(split_message(f"{first}\n{second}"), [first, second])

    def test_cut_at_a_space_when_there_is_no_line_end(self) -> None:
        self.assertEqual(split_message("a" * 4000 + " " + "b" * 200), ["a" * 4000, "b" * 200])

    def test_text_without_spaces_loses_nothing_and_counts_emoji_twice(self) -> None:
        text = "x" + "😀" * 5000
        parts = split_message(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(0 < units(part) <= 4096 for part in parts))

    def test_lone_surrogate_does_not_break_it(self) -> None:
        self.assertEqual(len(split_message("\ud800" * 5000)), 2)


class CallTest(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("urllib.request.urlopen")
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = Telegram(TOKEN, 42)
        self.answer([])

    def answer(self, *results: object) -> None:
        self.urlopen.side_effect = [io.BytesIO(json.dumps({"ok": True, "result": r}).encode()) for r in results]

    def sent(self) -> list[tuple[str, dict]]:
        requests = [call.args[0] for call in self.urlopen.call_args_list]
        return [(request.full_url.rsplit("/", 1)[1], json.loads(request.data)) for request in requests]

    def failure(self, error: Exception) -> TelegramError:
        self.urlopen.side_effect = error
        with self.assertRaises(TelegramError) as raised:
            self.client.poll()
        self.assertNotIn("SECRET", str(raised.exception))
        self.assertTrue(raised.exception.__suppress_context__)
        return raised.exception

    def test_poll_asks_for_messages_only_and_waits_longer_than_telegram(self) -> None:
        self.assertEqual(self.client.poll(), [])
        self.assertEqual(self.sent(), [("getUpdates", {"timeout": 50, "allowed_updates": ["message"]})])
        self.assertGreater(self.urlopen.call_args.kwargs["timeout"], 50)

    def test_confirm_asks_from_the_next_update(self) -> None:
        self.client.confirm(7)
        self.assertEqual(self.sent(), [("getUpdates", {"offset": 8, "timeout": 0, "limit": 1})])

    def test_forget_waiting_confirms_the_newest(self) -> None:
        self.answer([{"update_id": 9}], [])
        self.client.forget_waiting()
        self.assertEqual([parameters["offset"] for _, parameters in self.sent()], [-1, 10])

    def test_forget_waiting_with_nothing_waiting(self) -> None:
        self.client.forget_waiting()
        self.assertEqual(len(self.sent()), 1)

    def test_send_goes_to_the_one_chat_as_plain_text(self) -> None:
        self.answer({}, {})
        self.client.send("a" * 4000 + "\n" + "b" * 200)
        self.assertEqual([(method, p["chat_id"], p["text"][0]) for method, p in self.sent()],
                         [("sendMessage", 42, "a"), ("sendMessage", 42, "b")])
        self.assertNotIn("parse_mode", self.sent()[0][1])
        self.assertTrue(self.sent()[0][1]["link_preview_options"]["is_disabled"])

    def test_http_errors(self) -> None:
        def error(code: int, body: bytes = b"") -> Exception:
            return urllib.error.HTTPError(f"https://x/bot{TOKEN}/getUpdates", code, TOKEN, email.message.Message(),
                                          io.BytesIO(body))
        for code in (401, 404, 409):
            self.assertTrue(self.failure(error(code)).stop, code)
        self.assertFalse(self.failure(error(502, b"not json")).stop)
        limited = self.failure(error(429, b'{"ok": false, "parameters": {"retry_after": 17}}'))
        self.assertEqual((limited.stop, limited.retry_after), (False, 17))

    def test_network_errors_and_bad_replies(self) -> None:
        for error in (urllib.error.URLError(TOKEN), TimeoutError(TOKEN), ValueError(TOKEN)):
            self.assertFalse(self.failure(error).stop)
        self.urlopen.side_effect = [io.BytesIO(b"not json")]
        with self.assertRaises(TelegramError):
            self.client.poll()

    def test_malformed_token_never_shows(self) -> None:
        self.urlopen.side_effect = http.client.InvalidURL("SECRET TOKEN")
        with self.assertRaises(TelegramError) as raised:
            Telegram("SECRET TOKEN\n", 42).poll()
        self.assertNotIn("SECRET", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
