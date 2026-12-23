#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PYTHONUTF8=1

usage() {
    cat <<'HELP'
NodeSeek Trade Bot  ·  bash start.sh [command]
  setup          初始化并运行 / Set up and start
  config         配置菜单 / Configure a running or stopped bot
  interval [N]   检查间隔 / Poll interval in seconds (5–900)
  targets        添加、移除或替换频道和群 / Add, remove or replace destinations
  token          隐藏输入新 Token / Replace token at a hidden prompt
  check          只预览 RSS / Preview RSS without sending
  status         最近检查和队列 / Last poll and queues
  run            启动或重建 / Start or recreate the worker
  logs | stop    Docker 日志或停止 / Docker logs or stop
HELP
}

if [[ $# -eq 0 ]]; then
    if [[ -f data/settings.json ]]; then set -- config; else set -- setup; fi
fi
action="$1"
case "$action" in
    help|-h|--help) usage; exit 0 ;;
    setup|config|targets|token|check|status|run|logs|stop|interval) ;;
    *) usage >&2; exit 2 ;;
esac
if [[ $# -gt 1 ]] && [[ "$action" != interval || $# -ne 2 || ! "$2" =~ ^[0-9]{1,3}$ ]]; then
    usage >&2
    exit 2
fi
if [[ "$action" == run && ! -f data/settings.json ]]; then
    echo '请先配置 / Run bash start.sh setup first' >&2
    exit 1
fi

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    if ! docker info >/dev/null 2>&1; then
        echo '请启动 Docker 并检查权限 / Start Docker and check permissions.' >&2
        exit 1
    fi
    export BOT_USER="$(id -u):$(id -g)"
    mkdir -p data
    case "$action" in
        setup)
            docker compose run --rm --no-deps bot setup
            docker compose up -d --force-recreate bot
            docker compose ps
            echo '同步状态 / Status → bash start.sh status'
            ;;
        check|status) docker compose run --rm --no-deps -T bot "$action" ;;
        interval)
            if [[ $# -eq 2 ]]; then
                docker compose run --rm --no-deps -T bot interval "$2"
            else
                docker compose run --rm --no-deps bot interval
            fi
            ;;
        config|targets|token) docker compose run --rm --no-deps bot "$action" ;;
        logs) docker compose logs --tail 60 -f bot ;;
        stop) docker compose stop bot ;;
        run) docker compose up -d --force-recreate bot ;;
    esac
else
    if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys,sqlite3,ssl; sys.exit(sys.version_info < (3,9))' 2>/dev/null; then
        echo '需要 / Requires Docker Compose v2 or Python 3.9+ with SQLite and TLS.' >&2
        exit 1
    fi
    case "$action" in
        setup)
            echo 'Python 前台模式，保持终端打开 / Python foreground mode. Keep the terminal open.'
            python3 -B bot.py setup
            exec python3 -B -u bot.py run
            ;;
        logs|stop) echo '日志在运行窗口，按 Ctrl+C 停止 / Logs appear in the worker terminal. Ctrl+C stops it.' ;;
        *) exec python3 -B -u bot.py "$@" ;;
    esac
fi
