#!/bin/bash
# run.sh — Mental Model Collaboration Engine 启动脚本
# 用法: bash run.sh [port]
cd "$(dirname "$0")"

PORT="${1:-8850}"

# 检查 config.json 是否存在
if [ ! -f config.json ]; then
  echo "配置文件不存在，从模板复制…"
  cp config.example.json config.json
  echo "请编辑 config.json 填入 API Key 后重新运行。"
  echo "（留空 API Key 将进入 Mock 模式）"
fi

echo "启动服务…"
echo "  端口: $PORT"
echo "  页面: http://localhost:$PORT"
echo "  按 Ctrl+C 停止"
echo ""

python3 scripts/server.py "$PORT"
