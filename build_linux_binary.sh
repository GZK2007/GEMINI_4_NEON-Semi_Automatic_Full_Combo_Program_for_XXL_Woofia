#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if ! command -v pyinstaller >/dev/null 2>&1; then
    echo "[错误] 未找到 pyinstaller，请先在 Python 环境中安装:"
    echo "  pip install pyinstaller"
    exit 1
fi

pyinstaller \
    --noconfirm \
    --clean \
    --onefile \
    --console \
    --name "XXL_WOOFIA_AutoPlayer" \
    --add-data "charts:charts" \
    auto_player.py

echo
echo "[完成] 独立 Linux 可执行文件已生成: $SCRIPT_DIR/dist/XXL_WOOFIA_AutoPlayer"
