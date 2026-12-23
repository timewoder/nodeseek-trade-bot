# NodeSeek Trade Bot

[简体中文](README.md) · **English** · [MIT](LICENSE)

Send new trade posts from the [public NodeSeek RSS feed](https://rss.nodeseek.com/) to one or more Telegram channels or groups. The bot checks every **5 seconds** by default, with no keyword filter. Change the interval, destinations or bot token while the worker runs.

> Existing Telegram channels that share trade alerts inspired this project. The code was written independently and is shared for learning and discussion. The [MIT License](LICENSE) governs use and distribution, including commercial use.

- Reads public RSS. No NodeSeek account, cookies, domain or inbound port required.
- Tracks each post ID separately for each destination. SQLite keeps pending messages and delivery history across restarts.
- Uses the Python standard library. Run in the background with Docker Compose or in a terminal with Python.

**Example notification** with fictional data. Notifications use Chinese labels for title, author, time (UTC+8) and link.

```text
NodeSeek 🚀

标题: 示例：转让闲置开发服务器
作者: DemoAuthor
时间: 2026-12-22 08:08:24

链接: https://www.nodeseek.com/post-123-1
```

Telegram generates the link preview when possible. Group permissions and page availability may affect it.

## Quick start

For unattended use, choose a Linux server with outbound access to `rss.nodeseek.com` and `api.telegram.org`. Install Git, Bash and [Docker Engine with the Compose v2 plugin](https://docs.docker.com/engine/install/). Run all commands as the same user with access to Docker.

### 1. Prepare a Telegram bot

1. Open [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts. Keep the token private.
2. For a channel, make the bot an administrator with **Post Messages** enabled. For a group, invite the bot and allow it to send text messages.
3. Have the public `@username` or negative numeric chat ID ready. The wizard can also discover private destinations. Keep tokens out of shell commands, screenshots, commits and issues.

### 2. Download and start

```bash
git clone https://github.com/timewoder/nodeseek-trade-bot.git
cd nodeseek-trade-bot
bash start.sh
```

For a ZIP download, extract it and run `bash start.sh` in the directory containing the script.

1. The wizard previews the RSS feed. Paste the token at the hidden prompt and press Enter. No characters appear while you type.
2. Enter a public `@username` or a negative chat ID. Alternatively, press Enter to list recent interactions. If the list is empty, send `/start@YourBotUsername` in the group or publish a channel post, then try again.
3. Check the name and ID. Answer `y` to add another destination or `n` to finish. Press Enter for the default interval of 5 seconds.
4. Confirm with `y`. You can send one visible, silent test message to **every selected destination**. If a test fails, fix the permissions and run setup again.

With Docker, the script starts a background service with a restart policy. You can disconnect SSH. Without Docker Compose, the script runs Python in the foreground and closing the terminal may stop delivery.

### 3. Verify ongoing polling

```bash
bash start.sh status
bash start.sh logs
```

Repeat `status` after 10–15 seconds. **Last poll** should advance. Use Ctrl+C to leave the Docker log viewer and `docker compose ps` to check the container.

**Only one message marked 【测试】?** The test runs once. On its first successful poll for a new destination, the bot records existing posts and skips that history. Future trade posts trigger notifications. **Latest post** in the status report covers all categories and can be older than the last successful poll.

## Change settings

```bash
bash start.sh config
```

| Option | Action | Shortcut |
| --- | --- | --- |
| 1 | Set the interval to an integer from 5 to 900 seconds | `bash start.sh interval 10` |
| 2 | Add, remove or replace channels and groups | `bash start.sh targets` |
| 3 | Enter a new token privately and check access to all destinations | `bash start.sh token` |
| 0 | Exit the menu | `bash start.sh help` lists commands |

The menu saves one change per invocation. A running worker picks up saved changes automatically. Requests already in flight may still complete. If the worker is stopped, start it with `bash start.sh run`.

- Run `bash start.sh interval 5` to restore the default. The interval starts when the previous request finishes.
- Use **Replace** for your only destination. Removing a chat retains its history. Adding the same ID again resumes its previous delivery records and pending queue.
- Before switching bots, add the new bot to all destinations and grant the required permissions. Failed validation leaves the previous settings file intact. If the previous token was revoked, install a valid replacement promptly.
- Running `bash start.sh` again opens the settings menu. `bash start.sh setup` reruns the full wizard, replaces the destination list on confirmation and starts the service.

## Operations

| Command | Purpose |
| --- | --- |
| `bash start.sh check` | Preview RSS without sending or updating progress |
| `bash start.sh status` | Show configured interval, last successful check and per-chat sent and pending counts |
| `bash start.sh run` | Start with existing settings, recreating the container in Docker mode |
| `bash start.sh logs` | Follow recent Docker logs |
| `bash start.sh stop` | Stop the Docker container and retain local data |

### Foreground Python mode

On Linux or macOS, use Python 3.9+ with SQLite and TLS support. Python 3.12 is recommended. No pip packages are required. Run the following from the project directory.

```bash
python3 -B bot.py setup
python3 -B -u bot.py run
```

The Python `setup` command only configures the bot. The `run` command keeps polling until you press Ctrl+C. From a second terminal in the same directory, use `python3 -B bot.py config`, `python3 -B bot.py interval 5` or `python3 -B bot.py status`. Keep a single worker running. Docker is recommended for unattended use.

### Updates and migration

For a Git checkout running with Docker, stop the service and make a private backup of the entire `data/` directory before pulling updates.

```bash
bash start.sh stop
git pull --ff-only
bash start.sh run
bash start.sh status
```

To migrate from an older ZIP, stop the old worker and back up its directory. Copy the entire original `data/` into a fresh checkout, preserve ownership for the service user and run `bash start.sh run`. The old interval is retained. Use `bash start.sh interval 5` to change it. For Python, stop the old process with Ctrl+C and restart with `python3 -B -u bot.py run` after updating.

`data/settings.json` stores the token in plain text, numeric target IDs and the interval. `data/trade.sqlite3` holds delivery records and queued messages. The tool writes settings with restricted permissions. Git ignores `data/`. Backups and logs can contain sensitive information. Redact them before sharing. Revoke an exposed token in BotFather and install a replacement immediately.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Only the test message arrived and Last poll is stale | Inspect `docker compose ps` and `bash start.sh logs`. If you ran Python `setup` alone, start `run` too. |
| Discovery finds no chats | Confirm membership and recent activity. With a webhook or another update consumer, enter the username or ID directly. Discovery leaves webhooks intact. |
| Telegram 400 / 401 / 403 | Check the destination ID, token and permissions. Replace the old chat ID if a group was upgraded to a supergroup. |
| RSS errors, 429 or growing queue | Check connectivity with `check` and consider a longer interval. The worker backs off and retries. A rate-limited chat has its own retry timer. |

The default 5-second interval is a polling setting. Feed freshness, caching, network latency and rate limits affect delivery time. Only recognizable trade entries in the public RSS feed can be delivered. Long outages, long intervals or rapid posting can push entries out of the feed window. If Telegram accepts a message but the response is lost, a retry may deliver a duplicate. Respect the source site's and Telegram's usage rules.

## Development and license

```bash
python3 -B -m unittest -v
```

Tests use simulated responses and temporary databases. They send no real messages. This unofficial project is distributed under the [MIT License](LICENSE).
