"""运行 python3 -B -m unittest -v。全部用例离线，绝不向真实聊天发消息。"""
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.response
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch, Mock

import bot
import delivery
import nodeseek as ns

FAKE = "12345678:" + "x"*35
TITLE = "示例：转让闲置开发服务器"
EXAMPLE = """<item>
<title><![CDATA[示例：转让闲置开发服务器]]></title>
<link>https://www.nodeseek.com/post-123-1</link>
<guid isPermaLink="false">123</guid>
<category><![CDATA[trade]]></category>
<dc:creator><![CDATA[DemoAuthor]]></dc:creator>
<pubDate>Tue, 22 Dec 2026 00:08:24 GMT</pubDate>
</item>"""
DAILY = EXAMPLE.replace("123","121").replace("trade","daily").replace("08:24","07:16")
NEW = EXAMPLE.replace("123","128").replace("08:24","19:48")
G = -1001234567890
C = -1001234567891


def xml(*items):
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<channel><category>trade</category>' + "".join(items) + '</channel></rss>').encode()


class FeedTests(unittest.TestCase):
    def test_message_format(self):
        daily, t = ns.parse(xml(EXAMPLE, DAILY))
        self.assertFalse(daily.trade)
        self.assertTrue(t.trade)
        self.assertEqual(t.pid, 123)
        link = "https://www.nodeseek.com/post-123-1"
        self.assertEqual(t.message(), f'<i>NodeSeek 🚀</i>\n\n标题: {TITLE}\n作者: DemoAuthor\n'
                         f'时间: 2026-12-22 08:08:24\n\n链接: <a href="{link}">{link}</a>')

    def test_multiple_categories_and_escaping(self):
        row = EXAMPLE.replace(TITLE,"A & B <a> \n 低价").replace('DemoAuthor','<i>&')
        row = row.replace("<category>", "<category>daily</category><category>")
        p, = ns.parse(xml(row, row))
        self.assertTrue(p.trade)
        self.assertIn("A &amp; B &lt;a&gt; 低价",p.message())
        self.assertIn("&lt;i&gt;&amp;",p.message())

    def test_bad_data(self):
        for raw in [xml(), b'<html>error</html>', b'<!DOCTYPE x><x/>', b'not xml',
                    xml(EXAMPLE.replace('www.nodeseek.com','www.nodeseek.com.evil.example')),
                    xml(EXAMPLE.replace("Tue, 22 Dec 2026","xxx"))]:
            with self.assertRaises(ns.Problem):
                ns.parse(raw)

    def test_isolate_bad_row(self):
        wrong = EXAMPLE.replace("www.nodeseek.com","example.com")
        self.assertEqual([x.pid for x in ns.parse(xml(wrong,NEW))],[128])

    @patch("nodeseek.request")
    def test_cache(self, request):
        request.side_effect = [(200,{"ETag":'"v1"'},xml(EXAMPLE)),(304,{},b""),(429,{"Retry-After":"99"},b"")]
        posts, headers = ns.fetch()
        self.assertEqual(len(posts),1)
        self.assertEqual(headers,{"If-None-Match":'"v1"'})
        self.assertEqual(ns.fetch(headers),(None,headers))
        with self.assertRaises(ns.Problem) as err:
            ns.fetch(headers)
        self.assertEqual(err.exception.retry,99)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "test.db"
        self.q = delivery.Queue(self.db)
        self.api = Mock()

    def tearDown(self):
        self.q.close()
        self.temp.cleanup()

    def restart(self):
        self.q.close()
        self.q = delivery.Queue(self.db)

    def test_first_run_filter_edit_restart(self):
        self.q.ingest([C], ns.parse(xml(DAILY,EXAMPLE)), 1)
        self.assertFalse(self.q.deliver_one(C,self.api,1))
        self.restart()
        changed = NEW.replace("trade","daily").replace("128","125")
        self.assertEqual(self.q.ingest([C], ns.parse(xml(NEW,changed,EXAMPLE)), 2),{C:1})
        self.assertTrue(self.q.deliver_one(C,self.api,2))
        self.restart()
        self.q.ingest([C], ns.parse(xml(NEW.replace(TITLE,"改过标题"),EXAMPLE)), 3)
        self.q.ingest([C],None,4)
        self.assertFalse(self.q.deliver_one(C,self.api,100))
        self.api.send.assert_called_once()
        self.assertTrue(self.api.send.call_args.args[2].endswith("128-1"))

    def test_empty_trade_baseline_then_same_second(self):
        self.q.ingest([C], ns.parse(xml(DAILY)), 1)
        twin = EXAMPLE.replace("123","124")
        self.assertEqual(self.q.ingest([C],ns.parse(xml(twin,EXAMPLE,DAILY)),2),{C:2})
        self.q.deliver_one(C,self.api,2)
        self.assertFalse(self.q.deliver_one(C,self.api,3))
        self.q.deliver_one(C,self.api,6)
        self.assertEqual([c.args[2].split("-")[1] for c in self.api.send.call_args_list],["123","124"])

    def test_independent_destinations_and_flood_wait(self):
        self.q.ingest([G,C],ns.parse(xml(DAILY)),10)
        self.q.ingest([G,C],ns.parse(xml(EXAMPLE,DAILY)),11)
        self.api.send.side_effect = [ns.Problem("429", retry=80, code=429),{},{}]
        self.assertFalse(self.q.deliver_one(G,self.api,12))
        self.assertTrue(self.q.deliver_one(C,self.api,12))
        self.restart()
        self.assertFalse(self.q.deliver_one(G,self.api,91))
        self.assertTrue(self.q.deliver_one(G,self.api,92))
        self.assertFalse(self.q.deliver_one(C,self.api,92))
        self.assertEqual([c.args[0] for c in self.api.send.call_args_list],[G,C,G])

    def test_new_target_no_history_and_rss_rollback(self):
        self.q.ingest([G],ns.parse(xml(EXAMPLE)),1)
        self.assertEqual(self.q.ingest([G,C],ns.parse(xml(EXAMPLE,NEW)),2),{G:1,C:0})
        old = DAILY.replace("daily","trade")
        self.assertEqual(self.q.ingest([G,C],ns.parse(xml(old,EXAMPLE)),3),{G:0,C:0})

    @patch("delivery.fetch")
    def test_loop_with_failure_then_recovery(self, fetch):
        stop = Mock()
        stop.is_set.return_value = False
        calls = {"n":0}
        def step(_):
            calls["n"] += 1
            if calls["n"] == 3:
                stop.is_set.return_value = True
        stop.wait.side_effect = step
        fetch.side_effect = [(ns.parse(xml(DAILY)),{}),ns.Problem("网络中断"),(ns.parse(xml(EXAMPLE,DAILY)),{})]
        with patch("delivery.time.monotonic",side_effect=[0,0,31,31,92,92]):
            delivery.serve(self.api,self.q,[G],30,stop)
        self.api.send.assert_called_once()


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.api = ns.Telegram(FAKE)

    @patch("nodeseek.OPEN.open")
    def test_roundtrip_with_http_responses(self, op):
        def reply(payload):
            return urllib.response.addinfourl(io.BytesIO(payload),{},ns.RSS,200)
        op.side_effect = [
            reply(xml(DAILY)),reply(xml(EXAMPLE,DAILY)),
            urllib.error.HTTPError("https://api.telegram.org/",429,"retry",{},
                io.BytesIO(b'{"error_code":429,"parameters":{"retry_after":75}}')),
            reply(b'{"ok":true,"result":{"message_id":45}}')]
        store = delivery.Queue(":memory:")
        try:
            store.ingest([C],ns.fetch()[0],1)
            store.ingest([C],ns.fetch()[0],2)
            self.assertFalse(store.deliver_one(C,self.api,3))
            self.assertFalse(store.deliver_one(C,self.api,77))
            self.assertTrue(store.deliver_one(C,self.api,78))
            self.assertEqual(op.call_count,4)
            self.assertIn("08:08:24",json.loads(op.call_args.args[0].data)["text"])
        finally:
            store.close()

    def test_group_and_channel_with_silent_test(self):
        a = {"id":C, "title":"例子频道", "type":"channel"}
        b = {"id":G, "title":"例子群", "type":"group"}
        with tempfile.TemporaryDirectory() as folder, patch.object(bot,"DATA",Path(folder)), \
             patch.object(bot,"CONFIG",Path(folder)/"settings.json"), \
             patch("bot.fetch",return_value=(ns.parse(xml(EXAMPLE)),{})), \
             patch("bot.sys.stdin.isatty",return_value=True), \
             patch("bot.getpass.getpass",return_value=FAKE), \
             patch("builtins.input",side_effect=["@sample","y",str(G),"n","10","y","y"]), \
             patch.object(ns.Telegram,"call",side_effect=[
                {"id":123,"username":"TestBot"},a,{"status":"administrator","can_post_messages":True},
                b,{"status":"member"},{},{}]) as api, redirect_stdout(io.StringIO()):
            bot.setup()
            _, targets, _ = bot.load_config()
            self.assertEqual(targets,[C,G])
            for call, chat in zip(api.call_args_list[-2:],targets):
                self.assertEqual(call.args[0],"sendMessage")
                self.assertTrue(call.kwargs["disable_notification"])
                self.assertEqual(call.kwargs["chat_id"],chat)
                self.assertIn("【测试】",call.kwargs["text"])

    def test_cancel_keeps_existing_config(self):
        ch = {"id":G, "title":"例子群", "type":"supergroup"}
        with tempfile.TemporaryDirectory() as folder, patch.object(bot,"DATA",Path(folder)), \
             patch.object(bot,"CONFIG",Path(folder)/"settings.json"), \
             patch("bot.fetch",return_value=(ns.parse(xml(DAILY)),{})), \
             patch("bot.sys.stdin.isatty",return_value=True), \
             patch("builtins.input",side_effect=["y",str(G),"n","","n"]), \
             patch.object(ns.Telegram,"call",side_effect=[
                 {"id":123,"username":"TestBot"},ch,{"status":"member"}]) as api, \
             redirect_stdout(io.StringIO()):
            bot.write_config(FAKE,[C],60)
            with self.assertRaises(ns.Problem):
                bot.setup()
            self.assertEqual(bot.load_config()[1:],([C],60))
            self.assertEqual(api.call_count,3)

    @patch("nodeseek.request")
    def test_bot_payload(self, req):
        req.return_value = (200,{},b'{"ok":true,"result":{"message_id":50}}')
        p, = ns.parse(xml(EXAMPLE))
        self.api.send(C,p.message(),p.url)
        request = req.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(body["parse_mode"],"HTML")
        self.assertEqual(body["chat_id"],C)
        self.assertEqual(body["link_preview_options"]["url"],p.url)
        self.assertFalse(body["disable_notification"])

    @patch("nodeseek.request")
    def test_rate_limit(self, req):
        req.return_value = (429,{},b'{"ok":false,"error_code":429,"parameters":{"retry_after":120}}')
        with self.assertRaises(ns.Problem) as err:
            self.api.send(G,"test")
        self.assertEqual(err.exception.retry,120)

    @patch("nodeseek.OPEN.open")
    def test_no_token_in_error(self, op):
        op.side_effect = urllib.error.URLError("failed " + FAKE)
        with self.assertRaises(ns.Problem) as err:
            self.api.call("getMe")
        self.assertNotIn(FAKE,str(err.exception))

    def test_discover(self):
        group = {"type":"supergroup","id":G}
        channel = {"type":"channel","id":C}
        self.api.call = Mock(side_effect=[{"url":""},[
            {"message":{"chat":{"type":"private","id":123}}},
            {"channel_post":{"chat":channel}},
            {"my_chat_member":{"chat":group}},
            {"message":{"chat":group}}]])
        self.assertEqual(self.api.discover(),[group,channel])

    def test_no_webhook_change(self):
        self.api.call = Mock(return_value={"url":"https://example.org/hook"})
        with self.assertRaises(ns.Problem):
            self.api.discover()
        self.api.call.assert_called_once_with("getWebhookInfo")

    def test_reject_no_post_rights(self):
        for ch, me in [({"type":"channel","id":C},{"status":"administrator","can_post_messages":False}),
                       ({"type":"group","id":G,"permissions":{"can_send_messages":False}},{"status":"member"}),
                       ({"type":"supergroup","id":G},{"status":"left"})]:
            self.api.call = Mock(side_effect=[ch,me])
            with self.assertRaises(ns.Problem):
                self.api.verify(ch["id"],123)

    def test_setup_with_discovery(self):
        ch = {"type":"channel","id":C,"title":"测试频道"}
        with tempfile.TemporaryDirectory() as folder, patch.object(bot,"DATA",Path(folder)), \
             patch.object(bot,"CONFIG",Path(folder)/"settings.json"), \
             patch("bot.fetch",return_value=(ns.parse(xml(EXAMPLE)),{})), \
             patch("bot.sys.stdin.isatty",return_value=True), \
             patch("bot.getpass.getpass",return_value=FAKE), \
             patch("builtins.input",side_effect=["","1","n","","y","n"]), \
             patch.object(ns.Telegram,"call",side_effect=[
                 {"id":123,"username":"TestBot"},{"url":""},[{"my_chat_member":{"chat":ch}}],
                 ch,{"status":"administrator","can_post_messages":True}]) as api, \
             redirect_stdout(io.StringIO()) as log:
            bot.setup()
            _, targets, secs = bot.load_config()
            self.assertEqual((targets,secs),([C],5))
            self.assertEqual(api.call_count,5)
            self.assertNotIn(FAKE,log.getvalue())
            self.assertEqual(bot.CONFIG.stat().st_mode & 0o077,0)


if __name__ == "__main__":
    unittest.main()
