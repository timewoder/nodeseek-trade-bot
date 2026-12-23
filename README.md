# NodeSeek Trade Bot

**简体中文** · [English](README.en.md) · [MIT](LICENSE)

把 [NodeSeek 公开 RSS](https://rss.nodeseek.com/) 中的交易区新帖发到一个或多个 Telegram 频道、群组。默认每 **5 秒**检查一次，无关键词过滤。运行中可以修改间隔、收件群组和机器人 Token。

> 本项目的灵感来源于现有的 Telegram 交易信息推送频道，代码独立实现，仅供学习与交流。代码的使用和分发以 [MIT 许可证](LICENSE) 为准，允许商用。

- 只读公开 RSS，无需 NodeSeek 账号、Cookie、域名或入站端口。
- 按目标和帖子 ID 独立去重。SQLite 保存进度和待发消息，重启后继续。
- 使用 Python 标准库。支持 Docker Compose 后台运行，也可以在终端直接运行。

**通知示例**（虚构数据，时间为 UTC+8）

```text
NodeSeek 🚀

标题: 示例：转让闲置开发服务器
作者: DemoAuthor
时间: 2026-12-22 08:08:24

链接: https://www.nodeseek.com/post-123-1
```

Telegram 决定是否生成链接预览。群权限和原网页的可访问性都会影响预览。

## 快速安装

建议在能访问 `rss.nodeseek.com` 和 `api.telegram.org` 的 Linux 服务器上使用 Docker Compose v2。准备好 Git、Bash 和 [Docker Engine 与 Compose 插件](https://docs.docker.com/engine/install/)。使用有权运行 Docker 的同一个系统用户执行后续命令。

### 1. 准备 Telegram 机器人

1. 在 Telegram 中打开 [@BotFather](https://t.me/BotFather)，发送 `/newbot`，按照提示创建机器人并保存 Token。
2. 推送到频道时，把机器人设为管理员并勾选「发布消息」。推送到群组时，邀请机器人进群并允许发送文字。
3. 记下公开目标的 `@用户名` 或群组、频道的负数 ID。私有目标也可以在下一步查找。请勿把 Token 放进命令、截图、仓库或 Issue。

### 2. 下载并启动

```bash
git clone https://github.com/timewoder/nodeseek-trade-bot.git
cd nodeseek-trade-bot
bash start.sh
```

使用 ZIP 时，解压后在包含 `start.sh` 的目录运行 `bash start.sh` 即可。

1. 程序先预览 RSS。按提示粘贴 Token 并回车，输入时屏幕不显示字符。
2. 输入 `@用户名` 或负数 ID。也可直接回车查找最近互动过的目标。列表为空时，在群里发送 `/start@你的机器人用户名`，或在频道发一条消息，再回车重试。
3. 核对目标名称和 ID。输入 `y` 可继续添加，完成后输入 `n`。间隔留空采用默认值 5 秒。
4. 输入 `y` 确认。接着可选择是否向**所有已选目标**发送一条可见的静音测试消息。若试发报错，先修复权限再重新配置。

使用 Docker 时，脚本会启动后台容器并配置自动重启。SSH 断开后仍可运行。没有检测到 Docker Compose 时，脚本改用 Python 前台模式，关闭终端可能会停止同步。

### 3. 确认持续运行

```bash
bash start.sh status
bash start.sh logs
```

隔十几秒再次运行 `status`，确认「上次成功检查」时间在更新。`logs` 跟踪容器日志，按 Ctrl+C 退出日志查看。用 `docker compose ps` 确认容器运行状态。

**只收到一条【测试】是怎么回事？** 试发只执行一次。新目标第一次成功读取 RSS 时，机器人记录已有帖子并跳过历史消息。此后有新的公开交易帖才会推送。`status` 显示的「RSS 最新发帖」涵盖所有版块，可能早于当前时间。

## 随时修改配置

```bash
bash start.sh config
```

| 选项 | 操作 | 快捷命令 |
| --- | --- | --- |
| 1 | 修改检查间隔，接受 5–900 的整数秒 | `bash start.sh interval 10` |
| 2 | 添加、移除或替换频道和群组 | `bash start.sh targets` |
| 3 | 隐藏输入新 Token 并验证所有目标的权限 | `bash start.sh token` |
| 0 | 退出菜单 | `bash start.sh help` 查看帮助 |

每次编辑一项。保存后运行中的机器人自动读取新配置，无需重启。已发出的网络请求可能仍会完成。已停止的机器人需要单独执行 `bash start.sh run`。

- 恢复 5 秒可执行 `bash start.sh interval 5`。间隔从上一次请求结束后计算。
- 只剩一个目标时选择「替换」。删除目标后，原有记录仍保留，重新添加相同 ID 时会沿用其历史记录和待发队列。
- 更换机器人前，先把新机器人加入所有目标并授予权限。验证失败时配置文件保持原样。若旧 Token 已被撤销，需尽快配置有效 Token。
- 再次运行 `bash start.sh` 打开菜单。`bash start.sh setup` 会重新走完整向导，确认后替换目标列表并启动服务。

## 运行与维护

| 命令 | 用途 |
| --- | --- |
| `bash start.sh check` | 只读 RSS 并预览最近交易帖，不发消息、不改同步进度 |
| `bash start.sh status` | 查看配置间隔、上次成功检查时间、每个目标的已发和待发数量 |
| `bash start.sh run` | 用现有配置启动，Docker 模式会重建容器 |
| `bash start.sh logs` | 跟踪 Docker 最近日志 |
| `bash start.sh stop` | 停止 Docker 容器，保留数据 |

### Python 前台运行

Linux 或 macOS 需要带 SQLite 和 TLS 支持的 Python 3.9 或更高版本，建议使用 3.12。无需安装 pip 包。在项目目录执行以下命令。

```bash
python3 -B bot.py setup
python3 -B -u bot.py run
```

`setup` 单独运行时只配置。`run` 持续监听，按 Ctrl+C 停止。在另一个终端进入相同目录，可执行 `python3 -B bot.py config`、`python3 -B bot.py interval 5`、`python3 -B bot.py status` 等。请只运行一个实例。长期运行建议使用 Docker。

### 更新与迁移

Git 安装的 Docker 版本可在项目目录执行以下命令。更新前先停止服务并私下备份整个 `data/`。

```bash
bash start.sh stop
git pull --ff-only
bash start.sh run
bash start.sh status
```

从旧 ZIP 版本迁移时，先停止旧实例，备份原目录。把旧版完整的 `data/` 复制到全新项目目录，确认所有者与运行用户一致，然后用 `bash start.sh run` 启动。既有间隔会保留，可再运行 `bash start.sh interval 5`。Python 模式请按 Ctrl+C 停止旧进程，更新后执行 `python3 -B -u bot.py run`。

`data/settings.json` 保存明文 Token、数字目标 ID 和间隔。`data/trade.sqlite3` 保存去重记录和待发内容。脚本以受限权限写入配置，Git 忽略整个 `data/`。备份和日志也可能含有敏感信息，分享前请脱敏。若 Token 泄露，请立即在 BotFather 撤销并重新设置。

## 排查问题

| 现象 | 建议 |
| --- | --- |
| 只收到测试，检查时间不变 | 查看 `docker compose ps` 和 `bash start.sh logs`。若只运行了 Python 的 `setup`，还需要执行 `run`。 |
| 查不到群或频道 | 确认机器人已加入并有新互动。已有 Webhook 或其他程序读取更新时，直接输入用户名或 ID。向导不会删除 Webhook。 |
| Telegram 400 / 401 / 403 | 检查目标 ID、Token 和发言权限。若普通群升级为超级群，请替换为新的群 ID。 |
| RSS 错误、429 或待发送积压 | 用 `check` 验证网络，适当调大间隔。程序会延迟重试，单个目标限流时其他目标仍可发送。 |

5 秒是正常检查间隔。RSS 更新、缓存、网络延迟和限流都会影响实际到达时间。仅能推送公开 RSS 中可识别的交易帖。停机过久、间隔过长或更新过快可能让帖子移出 RSS 窗口。Telegram 已收取消息但响应丢失时，重试可能产生重复消息。请遵守来源站点和 Telegram 的使用规则。

## 开发与许可

```bash
python3 -B -m unittest -v
```

测试使用模拟响应和临时数据库，不会向真实聊天发送消息。本项目为非官方工具，采用 [MIT 许可证](LICENSE)。
