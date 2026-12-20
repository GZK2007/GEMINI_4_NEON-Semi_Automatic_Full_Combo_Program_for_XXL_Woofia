#!/usr/bin/env bash
set -euo pipefail

# 一次性配置 Linux uinput + evdev 免 sudo 权限（适用于 Wayland 与 X11）
# 用法: sudo ./setup_permissions.sh

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
    echo "[错误] 请使用 sudo 运行本脚本:"
    echo "  sudo $0"
    exit 1
fi

TARGET_USER="${SUDO_USER:-${1:-}}"
if [ -z "$TARGET_USER" ] || [ "$TARGET_USER" = "root" ]; then
    echo "[错误] 未能识别普通用户名，请显式传入用户名:"
    echo "  sudo $0 <你的Linux用户名>"
    exit 1
fi

if ! id "$TARGET_USER" >/dev/null 2>&1; then
    echo "[错误] 用户 '$TARGET_USER' 不存在。"
    exit 1
fi

echo "[1/4] 确保 input 用户组存在并将用户 '$TARGET_USER' 加入 input 组..."
if ! getent group input >/dev/null 2>&1; then
    groupadd -r input
fi
usermod -aG input "$TARGET_USER"

echo "[2/4] 配置开机自动加载 uinput 内核模块..."
mkdir -p /etc/modules-load.d
echo "uinput" > /etc/modules-load.d/xxl-woofia-uinput.conf
modprobe uinput || echo "[警告] modprobe uinput 失败（若 uinput 已编入内核可忽略）"

echo "[3/4] 写入 udev 规则 (/etc/udev/rules.d/99-xxl-woofia-uinput.rules)..."
mkdir -p /etc/udev/rules.d
cat > /etc/udev/rules.d/99-xxl-woofia-uinput.rules <<'EOF'
# Allow members of the "input" group to create virtual keyboards via /dev/uinput
KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
EOF

echo "[4/4] 重新加载 udev 规则..."
udevadm control --reload-rules
udevadm trigger --subsystem-match=misc --sysname-match=uinput || true
if [ -e /dev/uinput ]; then
    chgrp input /dev/uinput || true
    chmod 0660 /dev/uinput || true
fi

echo
echo "============================================================"
echo "[完成] 权限配置已完成！"
echo "  - 用户 '$TARGET_USER' 已加入 input 组"
echo "  - /dev/uinput 已授权给 input 组读写"
echo
echo "请【注销并重新登录桌面】使 input 组生效；"
echo "若想在当前终端立即测试，可执行:"
echo "  newgrp input"
echo "  ./start.sh --check"
echo "============================================================"
