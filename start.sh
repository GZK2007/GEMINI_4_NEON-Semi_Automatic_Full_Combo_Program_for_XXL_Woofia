#!/usr/bin/env bash
set -u

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -f "$SCRIPT_DIR/auto_player.py" ]; then
    echo "[错误] 未找到 auto_player.py！"
    echo "请确认已将整个项目完整解压到本地目录后再运行 start.sh。"
    exit 1
fi

PY_BIN=""
FOUND_OLD_PY=0

for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
        "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 7) else 2)" >/dev/null 2>&1
        rc=$?
        if [ "$rc" -eq 0 ]; then
            PY_BIN="$cand"
            break
        elif [ "$rc" -eq 2 ]; then
            FOUND_OLD_PY=1
        fi
    fi
done

if [ -z "$PY_BIN" ]; then
    echo "============================================================"
    if [ "$FOUND_OLD_PY" -eq 1 ]; then
        echo "[错误] 检测到的 Python 版本过低，本程序需要 Python 3.7 及以上版本。"
    else
        echo "[错误] 未检测到可用的 Python 3.7+ 环境！"
    fi
    echo "============================================================"
    echo
    echo "解决方法:"
    echo "  - Ubuntu / Debian: sudo apt update && sudo apt install -y python3"
    echo "  - Fedora:          sudo dnf install -y python3"
    echo "  - Arch Linux:      sudo pacman -S python"
    exit 1
fi

"$PY_BIN" "$SCRIPT_DIR/auto_player.py" "$@"
EXIT_CODE=$?

if [ "$EXIT_CODE" -ne 0 ]; then
    echo
    echo "[错误] 程序异常退出（退出码: $EXIT_CODE），请查看上方报错信息。"
fi

exit "$EXIT_CODE"
