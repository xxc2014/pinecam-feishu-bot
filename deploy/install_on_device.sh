#!/usr/bin/env bash
# 在松果 CAM / MaixCAM2 上命令行安装「松果CAM 伪装机器人」（v1.1.1，带板载小飞书界面）
# 用法：bash install_on_device.sh [/path/to/pinecam_feishu_bot_v1.1.1.zip]
#
# 设计要点（相对 v1.1.0 的修复）：
#   - 总是解压并覆盖应用目录，覆盖前整份备份；不再因为「已有 main.py」就跳过，
#     否则补了文件的升级包永远装不进去。
#   - 覆盖前先比对新旧版本号，覆盖后打印实际生效的版本，避免装了旧包还不自知。
#   - 依赖检查走 PYTHONPATH，import app 作为真实冒烟（不是只测 --preview）。
#   - 手动安装后刷新 /maixapp/apps/app.info（有 gen_app_info.py 就用）。
set -euo pipefail

APP_ID="pinecam_feishu_bot"
APP_DIR="/maixapp/apps/$APP_ID"
RUNTIME_DIR="${BOT_BASE_DIR:-$HOME/.pinecam_feishu_bot}"
DEPS_DIR="$RUNTIME_DIR/.deps"
ZIP="${1:-}"
APP_VERSION="1.1.1"

if [ -z "$ZIP" ]; then
  for cand in \
    "$HOME/pinecam_feishu_bot_v1.1.1.zip" \
    "/root/pinecam_feishu_bot_v1.1.1.zip" \
    "/maixapp/tmp/pinecam_feishu_bot_v1.1.1.zip" \
    "./pinecam_feishu_bot_v1.1.1.zip"; do
    if [ -f "$cand" ]; then ZIP="$cand"; break; fi
  done
fi
if [ -z "$ZIP" ]; then
  for cand in "$HOME"/pinecam_feishu_bot_v*.zip /root/pinecam_feishu_bot_v*.zip /maixapp/tmp/pinecam_feishu_bot_v*.zip; do
    if [ -f "$cand" ]; then ZIP="$cand"; break; fi
  done
fi

if [ -z "$ZIP" ] || [ ! -f "$ZIP" ]; then
  echo "找不到安装包 zip。请先把 pinecam_feishu_bot_v${APP_VERSION}.zip 拷到 /root/ 或 /maixapp/tmp/，再运行："
  echo "  bash $0 /root/pinecam_feishu_bot_v${APP_VERSION}.zip"
  exit 1
fi

echo "==> 安装包: $ZIP"
echo "==> 应用目录: $APP_DIR"
echo "==> 运行目录: $RUNTIME_DIR"

if [ ! -d /maixapp/apps ]; then
  echo "!! 找不到 /maixapp/apps，这台设备可能不是 MaixCAM / 松果 CAM 系统"
  exit 1
fi
if [ ! -w /maixapp/apps ] && [ "$(id -u)" != "0" ]; then
  echo "!! /maixapp/apps 不可写，请用 root 或 sudo 运行"
  exit 1
fi

# 0) 优先尝试官方 app_store_cli（MaixPy 文档给的本地安装命令）
if command -v app_store_cli >/dev/null 2>&1; then
  echo "==> 检测到 app_store_cli，尝试 app_store_cli install"
  if app_store_cli install "$ZIP"; then
    echo "==> app_store_cli install 返回成功"
  else
    echo "==> app_store_cli install 失败，改为手动解压安装"
  fi
elif command -v app_store >/dev/null 2>&1; then
  echo "==> 检测到 app_store，尝试 app_store install"
  if app_store install "$ZIP"; then
    echo "==> app_store install 返回成功"
  else
    echo "==> app_store install 失败，改为手动解压安装"
  fi
else
  echo "==> 没有 app_store_cli / app_store，使用手动解压安装"
fi

# 1) 手动安装：总是解压，和现有目录比对后再决定是否覆盖
#    注意：不能用「已有 main.py 就跳过」，否则升级包（例如补了缺失文件）永远装不进去。
_tree_sum() {
  (cd "$1" 2>/dev/null && find . -type f ! -path './__pycache__/*' | sort | xargs sha256sum 2>/dev/null)
}
_app_version() {
  # 从 app.yaml 里读 version，读不到就回 unknown
  sed -n 's/^version:[[:space:]]*//p' "$1" 2>/dev/null | head -1 | tr -d '\r'
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if command -v unzip >/dev/null 2>&1; then
  unzip -o -q "$ZIP" -d "$TMP"
else
  python3 - "$ZIP" "$TMP" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY
fi
SRC="$TMP"
if [ ! -f "$TMP/main.py" ]; then
  for d in "$TMP"/*/; do
    if [ -f "$d/main.py" ] && [ -f "$d/app.yaml" ]; then SRC="$d"; break; fi
  done
fi
if [ ! -f "$SRC/main.py" ] || [ ! -f "$SRC/app.yaml" ]; then
  echo "!! zip 里没有找到 main.py / app.yaml，安装包不完整"
  exit 1
fi

OLD_VERSION="$(_app_version "$APP_DIR/app.yaml")"
NEW_VERSION="$(_app_version "$SRC/app.yaml")"
echo "==> 版本：现有=${OLD_VERSION:-无} → 安装包=${NEW_VERSION:-unknown}"

if [ "$(_tree_sum "$SRC")" = "$(_tree_sum "$APP_DIR")" ]; then
  echo "==> 应用文件与安装包一致，无需覆盖"
else
  if [ -d "$APP_DIR" ] && [ -n "$(ls -A "$APP_DIR" 2>/dev/null)" ]; then
    BAK="${APP_DIR}.bak-$(date +%Y%m%d-%H%M%S)"
    cp -a "$APP_DIR" "$BAK"
    echo "==> 已备份旧版本到 $BAK"
    # 只保留最近 3 份备份，避免升级次数多了占满板子存储。
    # 用 awk 而不是 head -n -3：后者是 GNU 扩展，板上的 busybox 不支持。
    ls -d "${APP_DIR}.bak-"* 2>/dev/null | sort | awk -v keep=3 'NR <= keep {next} {print}' | while read -r old; do
      rm -rf "$old" && echo "==> 清理旧备份 $old"
    done
  fi
  mkdir -p "$APP_DIR"
  cp -a "$SRC/." "$APP_DIR/"
  echo "==> 已更新应用文件"
fi
rm -rf "$TMP"
trap - EXIT

if [ ! -f "$APP_DIR/main.py" ] || [ ! -f "$APP_DIR/app.yaml" ]; then
  echo "!! 安装后仍缺少 main.py / app.yaml，请检查 $APP_DIR"
  exit 1
fi
echo "==> 应用文件已就位（$(find "$APP_DIR" -type f ! -path '*/__pycache__/*' | wc -l) 个文件）："
ls -la "$APP_DIR"

# 2) 刷新应用列表索引（MaixCAM 手动复制应用后需重新生成 app.info）
if [ -f /maixapp/apps/gen_app_info.py ]; then
  if (cd /maixapp/apps && python3 gen_app_info.py) >/dev/null 2>&1; then
    echo "==> 已刷新 /maixapp/apps/app.info"
  else
    echo "==> gen_app_info.py 执行失败（应用列表没刷新时重启设备）"
  fi
else
  echo "==> 没有 /maixapp/apps/gen_app_info.py，跳过 app.info 刷新（应用列表没刷新时重启设备）"
fi

# 3) 运行目录与配置模板
mkdir -p "$RUNTIME_DIR"
[ -f "$RUNTIME_DIR/config.yaml" ] || cp "$APP_DIR/config.yaml" "$RUNTIME_DIR/config.yaml"
[ -f "$RUNTIME_DIR/.env.example" ] || cp "$APP_DIR/.env.example" "$RUNTIME_DIR/.env.example"
if [ ! -f "$RUNTIME_DIR/.env" ]; then
  cp "$RUNTIME_DIR/.env.example" "$RUNTIME_DIR/.env"
  chmod 600 "$RUNTIME_DIR/.env"
  echo "==> 已生成 $RUNTIME_DIR/.env（来自 .env.example）"
fi

# 4) 依赖：按 requirements.txt 装到运行目录的 .deps 下
cd "$APP_DIR"
echo "==> 检查 Python 依赖"
if ! PYTHONPATH="$DEPS_DIR" python3 -c "import lark_oapi, requests, yaml, dotenv, PIL" 2>/dev/null; then
  echo "==> 缺少依赖，安装到 $DEPS_DIR（需要联网，首次可能需要几分钟）"
  mkdir -p "$DEPS_DIR"
  if ! python3 -m pip install --disable-pip-version-check --target "$DEPS_DIR" -r "$APP_DIR/requirements.txt"; then
    echo "==> 默认源失败，改用阿里云镜像重试"
    python3 -m pip install --disable-pip-version-check --target "$DEPS_DIR" -r "$APP_DIR/requirements.txt" -i https://mirrors.aliyun.com/pypi/simple/
  fi
fi
if ! PYTHONPATH="$DEPS_DIR" python3 -c "import lark_oapi, requests, yaml, dotenv, PIL" 2>/dev/null; then
  echo "!! 依赖仍不完整：请检查网络/pip，然后手动执行："
  echo "   python3 -m pip install --target \"$DEPS_DIR\" -r \"$APP_DIR/requirements.txt\""
  exit 1
fi
echo "==> 依赖 OK"

# 5) 模块导入自检（真实入口，缺文件/缺依赖会在这里报出来，而不是首启才崩）
echo "==> 模块导入自检：import app"
if (cd "$APP_DIR" && PYTHONPATH="$DEPS_DIR" python3 -c "import app; print('import app ok')"); then
  echo "==> import app OK"
else
  echo "!! import app 失败：应用缺少模块或依赖，启动会报错（见上方 traceback）"
  exit 1
fi
echo "==> 生成界面预览自检：$RUNTIME_DIR/ui_preview"
PYTHONPATH="$DEPS_DIR" python3 "$APP_DIR/main.py" --preview "$RUNTIME_DIR/ui_preview" || echo "!! 界面预览生成失败（不影响启动，可稍后排查）"

# 6) 配置校验
if grep -Eq '^FEISHU_APP_ID=cli_[A-Za-z0-9]+' "$RUNTIME_DIR/.env" && ! grep -q '^FEISHU_APP_ID=cli_xxx' "$RUNTIME_DIR/.env"; then
  echo "==> 飞书密钥：已配置"
  BOT_BASE_DIR="$RUNTIME_DIR" PYTHONPATH="$DEPS_DIR" python3 "$APP_DIR/app.py" --check || true
else
  echo ""
  echo "==> 应用已装好，但还没填飞书密钥。下一步："
  echo "   1) 浏览器打开 qr.html，填 App ID + App Secret，生成二维码"
  echo "   2) 运行：PYTHONPATH=\"$DEPS_DIR\" python3 $APP_DIR/provision.py   （对准摄像头扫码；或 --image qr.png）"
  echo "   3) 编辑：$RUNTIME_DIR/.env  （填 MODEL_API_BASE、MODEL_API_KEY、模型名；OWNER_OPEN_ID 可留空）"
  echo "   4) 校验：BOT_BASE_DIR=$RUNTIME_DIR PYTHONPATH=$DEPS_DIR python3 $APP_DIR/app.py --check"
  echo "   5) 启动：PYTHONPATH=\"$DEPS_DIR\" python3 $APP_DIR/main.py   或从设备应用列表点开（出现小飞书界面）"
fi

# 7) 应用列表（尽力而为）
if command -v app_store >/dev/null 2>&1; then
  if app_store list 2>/dev/null | grep -q "$APP_ID"; then
    echo "==> 应用列表里已能看到 $APP_ID"
  fi
fi
echo "==> 完成。应用目录：$APP_DIR（v$(_app_version "$APP_DIR/app.yaml")）；运行目录：$RUNTIME_DIR；界面预览：$RUNTIME_DIR/ui_preview"
echo "==> 如果应用列表没刷新：重启设备，或重新进入应用列表查看「松果CAM 伪装机器人」"
