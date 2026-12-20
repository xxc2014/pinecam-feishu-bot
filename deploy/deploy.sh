#!/usr/bin/env bash
# 把「松果CAM 伪装机器人」v1.1.1 推到设备并执行板端安装脚本
# 用法：bash deploy.sh            （默认 192.168.2.75 / root / sipeed）
#       HOST=192.168.2.x USER_=root PASS=xxx bash deploy.sh
set -euo pipefail

HOST="${HOST:-192.168.2.75}"
USER_="${USER_:-root}"
PASS="${PASS:-sipeed}"
DIR="$(cd "$(dirname "$0")" && pwd)"
ZIP="$DIR/pinecam_feishu_bot_v1.1.1.zip"
SCRIPT="$DIR/install_on_device.sh"
REMOTE_DIR="/root"

OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
      -o ConnectTimeout=8 -o ServerAliveInterval=15 -o LogLevel=ERROR)
export SSHPASS="$PASS"

rssh() { sshpass -e ssh "${OPTS[@]}" "$USER_@$HOST" "$@"; }

echo "==> 1/4 连接 $USER_@$HOST 并确认环境"
rssh 'uname -a; python3 --version; echo "HOME=$HOME"; ls -ld /maixapp/apps 2>/dev/null || echo "no /maixapp/apps"; command -v app_store app_store_cli maixtool unzip 2>/dev/null; true'

echo "==> 2/4 传输安装包与安装脚本到 $REMOTE_DIR/"
sshpass -e ssh "${OPTS[@]}" "$USER_@$HOST" "cat > $REMOTE_DIR/$(basename "$ZIP")" < "$ZIP"
sshpass -e ssh "${OPTS[@]}" "$USER_@$HOST" "cat > $REMOTE_DIR/$(basename "$SCRIPT")" < "$SCRIPT"
rssh "ls -la $REMOTE_DIR/pinecam_feishu_bot_v1.1.1.zip $REMOTE_DIR/install_on_device.sh"

echo "==> 3/4 设备端安装（app_store install → 手动解压 → 依赖 → 界面预览自检）"
rssh "cd $REMOTE_DIR && bash install_on_device.sh $REMOTE_DIR/pinecam_feishu_bot_v1.1.1.zip"

echo "==> 4/4 应用目录校验"
rssh 'sed -n "s/^version:[[:space:]]*//p" /maixapp/apps/pinecam_feishu_bot/app.yaml; ls -la /maixapp/apps/pinecam_feishu_bot | head -30; command -v app_store >/dev/null 2>&1 && app_store list 2>/dev/null | grep -i pinecam || echo "(无 app_store list 或未列出，重启设备后刷新应用列表)"'
echo "==> 部署脚本执行完毕"
