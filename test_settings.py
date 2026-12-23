"""Offline configuration and live-reload checks. No real Telegram or RSS requests."""
import io
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

import bot
import delivery
import nodeseek as ns

OLD = "12345678:" + "x" * 35
NEW = "87654321:" + "y" * 35
GROUP, CHANNEL = -1001234567890, -1001234567891


def chat(target):
    return {"id": target, "type": "channel" if target == CHANNEL else "group", "title": "Demo"}


class SettingsTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for key, value in (("DATA", folder), ("CONFIG", folder / "settings.json"),
                           ("DB", folder / "trade.sqlite3")):
            stack.enter_context(patch.object(bot, key, value))
        self.log = stack.enter_context(redirect_stdout(io.StringIO()))
        self.api_call = stack.enter_context(patch.object(ns.Telegram, "call",
                                                       return_value={"username": "DemoBot", "id": 12}))
        bot.write_config(OLD, [GROUP], 30)

    def configure(self, *answers, command="config"):
        with patch("builtins.input", side_effect=answers):
            bot.configure(command)

    def test_bounds_and_old_config(self):
        self.assertEqual(bot.validate({"targets": [GROUP], "token": OLD})[2], 5)
        for i in [4, True, 901, -1, 5.1, "5"]:
            with self.assertRaises(ns.Problem):
                bot.write_config(OLD, [GROUP], i)
        for entry in ["0", "4", "901", "five", "5.5"]:
            with self.assertRaises(ns.Problem):
                bot.configure("interval", entry)
        self.assertEqual(bot.load_config()[2], 30)
        bot.configure("interval", "900")
        self.assertEqual(bot.load_config()[2], 900)

    def test_interval_menu_preserves_token_and_chats(self):
        self.configure("1", "5")
        api, targets, seconds = bot.load_config()
        self.assertEqual((api.token, targets, seconds), (OLD, [GROUP], 5))
        self.assertNotIn(OLD, self.log.getvalue())
        self.api_call.assert_not_called()

    def test_add_remove_replace(self):
        with patch.object(ns.Telegram, "verify", return_value=chat(CHANNEL)):
            self.configure("2", "1", "@demo_channel", "y")
            self.assertEqual(bot.load_config()[1], [GROUP, CHANNEL])
            self.configure("2", "2", "2", "y")
            self.assertEqual(bot.load_config()[1], [GROUP])
            self.configure("2", "3", "1", str(CHANNEL), "y")
            self.assertEqual(bot.load_config()[1:], ([CHANNEL], 30))

    def test_keep_one_and_cancel(self):
        initial = bot.current_settings()
        with self.assertRaises(ns.Problem):
            self.configure("2", command="targets")
        with patch.object(ns.Telegram, "verify", return_value=chat(CHANNEL)):
            self.configure("1", "@demo_channel", "n", command="targets")
        with patch.object(ns.Telegram, "verify", return_value=chat(GROUP)):
            with self.assertRaises(ns.Problem):
                self.configure("1", str(GROUP), command="targets")
        self.assertEqual(bot.current_settings(), initial)

    def test_rotation_verifies_every_chat(self):
        bot.write_config(OLD, [GROUP, CHANNEL], 45)
        with patch("bot.read_token", return_value=ns.Telegram(NEW)), \
             patch.object(ns.Telegram, "verify", side_effect=lambda target, _: chat(target)) as verify:
            self.configure("3", "y")
        self.assertEqual(verify.call_args_list, [call(GROUP, 12), call(CHANNEL, 12)])
        api, targets, seconds = bot.load_config()
        self.assertEqual((api.token, targets, seconds), (NEW, [GROUP, CHANNEL], 45))
        for value in (OLD, NEW):
            self.assertNotIn(value, self.log.getvalue())

    def test_rotation_failure_keeps_original_file(self):
        bot.write_config(OLD, [GROUP, CHANNEL], 5)
        initial = bot.CONFIG.read_bytes()
        with patch("bot.read_token", return_value=ns.Telegram(NEW)), \
             patch.object(ns.Telegram, "verify", side_effect=[chat(GROUP), ns.Problem("403")]):
            with self.assertRaises(ns.Problem):
                self.configure(command="token")
        self.assertEqual(bot.CONFIG.read_bytes(), initial)

    def test_failed_write_keeps_original_file(self):
        with patch("bot.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                bot.configure("interval", "5")
        self.assertEqual(list(bot.DATA.iterdir()), [bot.CONFIG])
        self.assertEqual(bot.load_config()[2], 30)

    def test_editor_lock(self):
        with bot.exclusive("settings.lock"):
            with self.assertRaises(ns.Problem):
                with bot.exclusive("settings.lock"):
                    self.fail("parallel edits must be excluded")

    def test_hidden_input_requires_terminal(self):
        with patch("bot.sys.stdin.isatty", return_value=False), patch("bot.getpass.getpass") as read:
            with self.assertRaises(ns.Problem):
                bot.read_token()
            read.assert_not_called()

    def test_worker_switches_settings_without_restart(self):
        stop = Mock()
        stop.is_set.return_value = False
        first = ns.Post(1, "first", "Demo", 1, True)
        second = ns.Post(2, "second", "Demo", 2, True)
        third = ns.Post(3, "third", "Demo", 3, True)
        cache = {"If-None-Match": '"one"'}

        def step(_):
            if stop.wait.call_count == 1:
                bot.write_config(NEW, [CHANNEL], 5)
            elif stop.wait.call_count == 3:
                stop.is_set.return_value = True

        stop.wait.side_effect = step
        with patch("bot.threading.Event", return_value=stop), patch("bot.signal.signal"), \
             patch("delivery.time.monotonic", side_effect=[0, 0, 5, 5, 10, 10]), \
             patch("delivery.fetch", side_effect=[([first], cache), ([first, second], cache),
                                                  ([first, second, third], {})]) as fetch, \
             patch.object(ns.Telegram, "send", autospec=True) as send:
            bot.run()
        self.assertEqual(fetch.call_args_list, [call({}), call({}), call(cache)])
        send.assert_called_once()
        api, target, _, url = send.call_args.args
        self.assertEqual((api.token, target, url), (NEW, CHANNEL, third.url))

    def test_removed_chat_is_skipped_after_slow_fetch(self):
        queue, stop, api = Mock(), Mock(), Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda _: setattr(stop.is_set, "return_value", True)
        refresh = Mock(side_effect=[None, (api, [CHANNEL], 5)])
        with patch("delivery.fetch", return_value=([], {})):
            delivery.serve(api, queue, [GROUP], 5, stop, refresh)
        queue.deliver_one.assert_not_called()

    def test_bad_settings_pause_then_recover(self):
        queue, stop, api = Mock(), Mock(), Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda _: setattr(stop.is_set, "return_value", stop.wait.call_count >= 2)
        load = Mock(side_effect=[ns.Problem("Invalid"), (api, [CHANNEL], 5), None])
        with patch("delivery.fetch", return_value=([], {})), self.assertLogs(level="ERROR"):
            delivery.serve(api, queue, [GROUP], 5, stop, load)
        queue.deliver_one.assert_called_once_with(CHANNEL, api)


if __name__ == "__main__":
    unittest.main()
