"""SQLite 投递记录。一个目标的限流或失败不会把其他目标标为已发送。"""
import logging
import sqlite3
import time
from datetime import datetime

from nodeseek import CST, Problem, fetch


class Queue:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS targets(
                chat INTEGER PRIMARY KEY, since INTEGER NOT NULL,
                latest INTEGER NOT NULL, due INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS deliveries(
                chat INTEGER NOT NULL, pid INTEGER NOT NULL, published INTEGER NOT NULL,
                body TEXT, failures INTEGER NOT NULL DEFAULT 0, sent INTEGER,
                PRIMARY KEY(chat,pid));
            CREATE INDEX IF NOT EXISTS pending ON deliveries(chat,published,pid)
                WHERE body IS NOT NULL;
            CREATE TABLE IF NOT EXISTS health(
                id INTEGER PRIMARY KEY CHECK(id=1), polled INTEGER, latest INTEGER);
        """)

    def ingest(self, chats, posts, now):
        counts = {}
        with self.db:
            if posts is None:  # 304
                self.db.execute("UPDATE health SET polled=? WHERE id=1", (now,))
                return counts
            newest = posts[-1].stamp
            self.db.execute("INSERT OR REPLACE INTO health VALUES (1,?,?)", (now, newest))
            for chat in chats:
                cursor = self.db.execute("SELECT since,latest FROM targets WHERE chat=?", (chat,)).fetchone()
                if cursor is None:
                    self.db.execute("INSERT INTO targets(chat,since,latest) VALUES(?,?,?)", (chat,newest,newest))
                    logging.info("目标 %s 首次同步，已跳过历史帖子，等待新帖", chat)
                else:
                    if posts[0].stamp > cursor[1]:
                        logging.warning("目标 %s 的上次记录已离开 RSS 窗口，期间可能有遗漏", chat)
                    self.db.execute("UPDATE targets SET latest=max(latest,?) WHERE chat=?", (newest,chat))
                count = 0
                for post in posts:
                    if not post.trade:
                        continue
                    # 首轮记录现有交易帖。相同秒内后到的另一条新帖仍能进入队列。
                    body = post.message() if cursor and post.stamp >= cursor[0] else None
                    changed = self.db.execute(
                        "INSERT OR IGNORE INTO deliveries(chat,pid,published,body) VALUES (?,?,?,?)",
                        (chat,post.pid,post.stamp,body)).rowcount
                    if body and changed:
                        count += 1
                counts[chat] = count
        return counts

    def deliver_one(self, chat, api, now=None):
        current = int(time.time()) if now is None else now
        row = self.db.execute("""
            SELECT d.pid, d.body, d.failures FROM deliveries d
            JOIN targets t ON t.chat=d.chat WHERE d.chat=? AND d.body IS NOT NULL AND t.due<=?
            ORDER BY d.published,d.pid LIMIT 1""", (chat,current)).fetchone()
        if not row:
            return False
        pid, body, failures = row
        try:
            api.send(chat, body, f"https://www.nodeseek.com/post-{pid}-1")
        except Problem as e:
            delay = max(e.retry, min(1800, 10 * (2 ** min(failures, 8))))
            if e.code in (400,401,403,404):
                delay = max(delay, 300)
            when = int(time.time()) if now is None else now
            with self.db:
                self.db.execute("UPDATE deliveries SET failures=failures+1 WHERE chat=? AND pid=?", (chat,pid))
                self.db.execute("UPDATE targets SET due=? WHERE chat=?", (when+delay,chat))
            logging.warning("目标 %s 帖子 %s 发送失败，%s 秒后重试 · %s", chat,pid,delay,e)
            return False
        when = int(time.time()) if now is None else now
        with self.db:
            self.db.execute("UPDATE deliveries SET body=NULL,sent=? WHERE chat=? AND pid=?", (when,chat,pid))
            self.db.execute("UPDATE targets SET due=? WHERE chat=?", (when+4,chat))
        logging.info("已推送帖子 %s → %s", pid,chat)
        return True

    def status(self, chats):
        def display(t):
            return datetime.fromtimestamp(t,CST).strftime("%Y-%m-%d %H:%M:%S") if t else "暂无"
        health = self.db.execute("SELECT polled, latest FROM health WHERE id=1").fetchone()
        if health:
            print("上次成功检查 / Last poll", display(health[0]), "· RSS 最新发帖 / Latest post", display(health[1]), "(UTC+8)")
        else:
            print("还没有成功同步 RSS。 / No successful RSS check yet.")
        for chat in chats:
            sent, pending, last = self.db.execute(
                "SELECT count(sent),count(body),max(sent) FROM deliveries WHERE chat=?", (chat,)).fetchone()
            print(f"{chat}  已推送 / Sent {sent}  待发送 / Pending {pending}  上次发送 / Last sent {display(last)}")

    def close(self):
        self.db.close()


def serve(api, queue, chats, interval, stop, reload_config=None):
    logging.info("正在监听 NodeSeek 交易区 · %s 个目标 · 正常间隔 %s 秒", len(chats), interval)
    next_feed = errors = 0
    headers = {}
    last_success = None
    paused = False

    def refresh():
        nonlocal api, chats, interval, next_feed, headers, paused
        if reload_config is None:
            return True
        try:
            update = reload_config()
        except (Problem, OSError):
            if not paused:
                logging.error("配置不可用，暂停投递 / Invalid settings, delivery paused")
            paused = True
            return False
        if paused:
            logging.info("配置已恢复 / Settings restored")
            paused = False
        if update is not None:
            new_api, new_chats, new_interval = update
            if set(new_chats) - set(chats):
                # A new destination needs an initial snapshot even if the feed has not changed.
                headers = {}
            if not errors and last_success is not None:
                next_feed = last_success + new_interval
            api, chats, interval = new_api, new_chats, new_interval
            logging.info("已加载配置 / Reloaded · %s targets · %s s", len(chats), interval)
        return True

    while not stop.is_set():
        if not refresh():
            stop.wait(1)
            continue
        if time.monotonic() >= next_feed:
            try:
                posts, new_headers = fetch(headers)
                queue.ingest(chats, posts, int(time.time()))
                if errors:
                    logging.info("RSS 已恢复")
                headers, errors, wait = new_headers, 0, interval
            except Problem as e:
                errors += 1
                wait = max(e.retry, min(900, interval * (2 ** min(errors, 5))))
                logging.warning("%s，%s 秒后再检查", e, wait)
            finished = time.monotonic()
            if not errors:
                last_success = finished
            next_feed = finished + wait
        # A slow RSS request or Telegram call may outlive a destination change.
        for chat in chats:
            if stop.is_set() or not refresh():
                break
            if chat not in chats:
                continue
            queue.deliver_one(chat, api)
        stop.wait(1)
