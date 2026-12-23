#!/usr/bin/env python3
"""NodeSeek Trade Bot · interactive configuration and worker entry point."""
import argparse
import fcntl
import getpass
import json
import logging
import os
import re
import signal
import sqlite3
import sys
import tempfile
import threading
import warnings
from contextlib import contextmanager
from pathlib import Path

from delivery import Queue, serve
from nodeseek import Problem, Telegram, TG_TYPES, clean, fetch

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CONFIG = DATA / "settings.json"
DB = DATA / "trade.sqlite3"
DEFAULT_INTERVAL = 5
MIN_INTERVAL = 5
MAX_INTERVAL = 900


def validate(cfg):
    if not isinstance(cfg, dict):
        raise Problem("配置格式有误 / Invalid configuration")
    ids = cfg.get("targets")
    if (not isinstance(ids, list) or not ids
            or not all(type(i) is int and -(2**52) < i < 0 for i in ids)):
        raise Problem("至少选择一个频道或群组 / Select at least one channel or group")
    seconds = cfg.get("interval", DEFAULT_INTERVAL)
    if type(seconds) is not int or not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
        raise Problem(f"检查间隔必须是整数 / Interval must be {MIN_INTERVAL}–{MAX_INTERVAL} seconds")
    return Telegram(cfg.get("token")), list(dict.fromkeys(ids)), seconds


def load_config():
    if not CONFIG.is_file():
        raise Problem("请先配置 / Run bash start.sh setup first")
    try:
        return validate(json.loads(CONFIG.read_text(encoding="utf-8")))
    except (ValueError, UnicodeError):
        raise Problem("配置文件无法解析 / Invalid settings.json") from None


def write_config(token, ids, interval):
    """Keep the last good config if validation or a write fails."""
    _, targets, interval = validate(dict(token=token, targets=ids, interval=interval))
    cfg = dict(token=token, targets=targets, interval=interval)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=DATA, encoding="utf-8", delete=False) as out:
            tmp = Path(out.name)
            json.dump(cfg, out, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, CONFIG)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


@contextmanager
def exclusive(name):
    with (DATA / name).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem(f"已有进程在使用 / Already in use: {name}") from None
        yield


def yes(prompt):
    return input(prompt + " [y/N] ").strip().casefold() in ("y", "yes", "是")


def read_token():
    if not sys.stdin.isatty():
        raise Problem("请使用交互终端 / A terminal is required to enter a token")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            value = getpass.getpass("BotFather Token（隐藏输入 / hidden） > ").strip()
        except getpass.GetPassWarning:
            raise Problem("无法隐藏输入 / Cannot disable terminal echo") from None
    return Telegram(value)


def seconds_input(current, value=None):
    if value is None:
        value = input(f"检查间隔 / Poll interval (5–900 s) [{current}] > ").strip()
        if not value:
            return current
    if not re.fullmatch(r"[0-9]{1,3}", value) or not MIN_INTERVAL <= int(value) <= MAX_INTERVAL:
        raise Problem("请输入 5–900 之间的整数 / Enter 5–900 seconds")
    return int(value)


def describe(chat):
    kind = chat["type"]
    return f"{TG_TYPES[kind]} / {kind}  {clean(chat.get('title', ''), 100)}  ·  {chat['id']}"


def choose(api, bot_id):
    while True:
        ref = input("\n输入 @用户名、负数 ID，或回车查找 / @username, negative ID or Enter to discover\n> ").strip()
        try:
            if not ref:
                options = api.discover()
                if not options:
                    print("先加机器人，在群里发 /start@机器人用户名 或在频道发帖后重试。")
                    print("Add the bot, send /start@YourBot in the group or post in the channel, then retry.")
                    continue
                for i, chat in enumerate(options, 1):
                    print(f"  {i}. {describe(chat)}")
                val = input("选择序号 / Select a number (Enter to go back) > ").strip()
                if not re.fullmatch(r"[0-9]{1,5}", val) or not 1 <= int(val) <= len(options):
                    continue
                ref = options[int(val) - 1]["id"]
            elif re.fullmatch(r"-[1-9][0-9]{0,15}", ref):
                ref = int(ref)
            elif not re.fullmatch(r"@[A-Za-z0-9_]{3,64}", ref):
                print("例如 / Example: @my_channel or -1001234567890")
                continue
            return api.verify(ref, bot_id)
        except Problem as exc:
            if exc.code in (401, 429) or exc.retry:
                raise
            print(exc)


def preview(posts):
    matches = [p for p in posts if p.trade]
    print(f"RSS · {len(matches)} 交易帖 / trade posts · {len(posts)} 总计 / total")
    if matches:
        post = matches[-1]
        print(f"\nNodeSeek 🚀\n\n标题: {post.title}\n作者: {post.author}\n时间: {post.time}\n\n链接: {post.url}\n")
        return post
    print("当前没有交易帖 / No trade posts in this feed window")
    return None


def setup():
    print("NodeSeek 交易区 → Telegram · Trade posts only\n")
    sample = preview(fetch()[0])
    old = None
    interval = DEFAULT_INTERVAL
    if CONFIG.exists():
        try:
            old, targets, interval = load_config()
            print("本次选择将替换当前列表 / This replaces the following targets:", *targets)
        except Problem:
            print("旧配置不可用 / Existing settings are invalid")
    api = old if old and yes("沿用机器人？ / Keep current bot?") else read_token()
    me = api.call("getMe")
    print(f"已连接 / Connected: @{clean(me['username'])}")
    print("频道需开启「发布消息」，群组需允许发送文字。")
    print("Allow the bot to post in channels or send text in groups.")
    chosen = {}
    while True:
        chat = choose(api, me["id"])
        chosen[chat["id"]] = chat
        print("已选择 / Selected:", describe(chat))
        if not yes("再添加一个目标？ / Add another destination?"):
            break
    interval = seconds_input(interval)
    print(f"\n检查间隔 / Poll interval: {interval} s")
    for chat in chosen.values():
        print(" •", describe(chat))
    if not yes("确认保存并用于推送？ / Save these destinations?"):
        raise Problem("已取消，配置未更改 / Cancelled, settings unchanged")
    if yes("向以上所有目标发静音测试消息？ / Send a visible, silent test to every destination?"):
        for target in chosen:
            if sample:
                api.send(target, "<b>【测试】 Test</b>\n" + sample.message(), sample.url, silent=True)
            else:
                api.send(target, "【测试】 Test · NodeSeek 🚀", silent=True)
            print("已试发 / Test sent:", target)
    write_config(api.token, list(chosen), interval)
    print("配置已保存，请勿分享 data 目录。 / Saved. Keep data/ private.")


def change_targets(api, ids):
    print("1  添加 / Add     2  移除 / Remove     3  替换 / Replace     0  返回 / Cancel")
    action = input("> ").strip()
    if action in ("", "0"):
        return ids
    if action not in ("1", "2", "3"):
        raise Problem("选项无效 / Invalid choice")
    updated = ids.copy()
    if action in ("2", "3"):
        if action == "2" and len(ids) == 1:
            raise Problem("至少保留一个目标，请使用替换 / Replace the last destination instead")
        for index, target in enumerate(ids, 1):
            print(f"  {index}. {target}")
        val = input("选择原目标的序号 / Current destination number > ").strip()
        if not re.fullmatch(r"[0-9]{1,5}", val) or not 1 <= int(val) <= len(ids):
            raise Problem("序号无效 / Invalid number")
        updated.pop(int(val) - 1)
    if action in ("1", "3"):
        me = api.call("getMe")
        chat = choose(api, me["id"])
        if chat["id"] in ids:
            raise Problem("目标已存在 / Already configured")
        print(describe(chat))
        updated.append(chat["id"])
    print("原目标 / Before:", *ids)
    print("新目标 / After: ", *updated)
    return updated if yes("保存目标？ / Save destinations?") else ids


def change_token(ids):
    api = read_token()
    me = api.call("getMe")
    print(f"新机器人 / New bot: @{clean(me['username'])}")
    for target in ids:
        print(" ✓", describe(api.verify(target, me["id"])))
    if yes("保留以上目标并替换 Token？ / Replace token for these destinations?"):
        return api
    return None


def configure(action="config", value=None):
    api, ids, interval = load_config()
    print(f"间隔 / Interval: {interval} s   ·   目标 / Targets:", *ids)
    if action == "config":
        print("\n1  检查间隔 / Poll interval\n2  频道与群组 / Channels and groups"
              "\n3  更换 Token / Replace bot token\n0  退出 / Exit")
        choice = input("> ").strip()
        if choice in ("", "0"):
            return
        action = {"1": "interval", "2": "targets", "3": "token"}.get(choice)
    if action == "interval":
        seconds = seconds_input(interval, value)
        if seconds == interval:
            return
        interval = seconds
    elif action == "targets":
        updated = change_targets(api, ids)
        if updated == ids:
            return
        ids = updated
    elif action == "token":
        replacement = change_token(ids)
        if replacement is None:
            return
        api = replacement
    else:
        raise Problem("选项无效 / Invalid choice")
    write_config(api.token, ids, interval)
    print(f"已保存 / Saved · {interval} s · {len(ids)} 个目标 / destinations")
    print("运行中的机器人将自动加载。 / A running worker will reload this change.")


def current_settings():
    stat = CONFIG.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def run():
    version = current_settings() if CONFIG.exists() else None
    api, targets, interval = load_config()
    stop = threading.Event()

    def reload_if_changed():
        nonlocal version
        current = current_settings()
        if current != version:
            updated = load_config()
            version = current
            return updated
        return None

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with exclusive("run.lock"):
        queue = Queue(DB)
        try:
            serve(api, queue, targets, interval, stop, reload_if_changed)
        finally:
            queue.close()


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="NodeSeek Trade Bot · Telegram")
    parser.add_argument("action", nargs="?", default="run",
                        choices=["setup", "config", "interval", "targets", "token", "run", "check", "status"])
    parser.add_argument("seconds", nargs="?", help="interval only, 5–900")
    args = parser.parse_args()
    if args.seconds is not None and args.action != "interval":
        parser.error("Only interval accepts a value. Enter the token in the hidden prompt.")
    if args.action == "check":
        preview(fetch()[0])
        return
    DATA.mkdir(exist_ok=True, mode=0o700)
    if args.action == "run":
        run()
    elif args.action == "status":
        _, targets, interval = load_config()
        print(f"已配置间隔 / Configured interval: {interval} s")
        queue = Queue(DB)
        try:
            queue.status(targets)
        finally:
            queue.close()
    else:
        with exclusive("settings.lock"):
            if args.action == "setup":
                setup()
            else:
                configure(args.action, args.seconds)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("已取消 / Cancelled")
    except Problem as exc:
        sys.exit(str(exc))
    except (sqlite3.Error, OSError) as exc:
        sys.exit(f"检查 data/ 权限和磁盘空间 / Check data/ permissions and free space ({type(exc).__name__})")
