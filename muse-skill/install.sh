#!/usr/bin/env bash
# 一键安装并启动：验活采集 + 自动循环 + 订阅网页
# 用法：bash install.sh [端口，默认 8787] [间隔秒，默认 600]
set -euo pipefail
cd "$(dirname "$0")"

PORT="${1:-${PORT:-8787}}"
INTERVAL="${2:-${INTERVAL:-600}}"
DIR="$PWD"

command -v python3 >/dev/null || { echo "缺少 python3，请先安装 python3"; exit 1; }
mkdir -p logs docs

echo "==> 1/4 检查 xray / python..."
python3 run.py prepare

echo "==> 2/4 当前已有采集结果："
python3 run.py status

if [ "${INSTALL_NO_START:-0}" = "1" ]; then
  echo "==> INSTALL_NO_START=1，跳过启动"
  exit 0
fi

echo "==> 3/4 启动自动采集循环（每 ${INTERVAL} 秒一轮，端口 ${PORT}）..."
pkill -f "$DIR/run.py loop" 2>/dev/null || true
pkill -f "run.py loop" 2>/dev/null || true
sleep 1
nohup python3 -u "$DIR/run.py" loop --port "$PORT" --interval "$INTERVAL" > "$DIR/logs/loop.out" 2>&1 &
sleep 3

echo "==> 4/4 状态："
pgrep -af "run.py loop" || { echo "启动失败，看日志：$DIR/logs/loop.out"; exit 1; }
echo
echo "订阅链接（把 <公网地址> 换成 Muse/Altare 面板给你的访问地址，并放行 ${PORT} 端口）："
echo "  Base64 订阅： http://<公网地址>:${PORT}/sub.txt"
echo "  Clash 订阅：  http://<公网地址>:${PORT}/clash.yaml"
echo "  网页看板：    http://<公网地址>:${PORT}/"
echo
echo "本机验证： curl -s http://127.0.0.1:${PORT}/data.json | head -c 200"
echo "查看日志： tail -f $DIR/logs/loop.out"
echo "查看状态： python3 $DIR/run.py status"
echo "停止循环： pkill -f \"$DIR/run.py loop\""
echo "提示：首轮采集约 5~10 分钟，期间 docs/ 里已有上一轮种子结果可直接用，采集完成后会自动刷新。"