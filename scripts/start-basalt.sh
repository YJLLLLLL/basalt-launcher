#!/usr/bin/env bash
# Basalt 引擎启动脚本模板（Linux / macOS）
#
# 用法：
#   1. 复制成 start-basalt.sh，按你的部署改下面的 BASALT_BIN / MODEL / PORT / API_KEY
#   2. chmod +x start-basalt.sh && ./start-basalt.sh
#   3. 想让启动器界面直接拉起引擎，就在 basalt-launcher.json 里写：
#        "engine_cmd": "bash /opt/basalt/start-basalt.sh",
#        "engine_cwd": "/opt/basalt"
#      之后在启动器顶栏点「启动引擎 / 停止引擎」即可。
#
# 注意：脚本里的 API_KEY 是敏感信息，不要提交到公开仓库。
# 建议用环境变量传入：export BASALT_API_KEY=xxx，再由本脚本读取。

set -euo pipefail

BASALT_BIN="${BASALT_BIN:-/opt/basalt/bin/basalt}"
MODEL="${BASALT_MODEL:-/opt/basalt/models/your-model.basalt}"
HOST="${BASALT_HOST:-0.0.0.0}"
PORT="${BASALT_PORT:-8080}"
MAX_RUNNING="${BASALT_MAX_RUNNING:-3}"          # 并发槽位数，对应启动器里的 slots
API_KEY="${BASALT_API_KEY:-}"                   # 留空表示不开鉴权

if [ ! -x "$BASALT_BIN" ]; then
  echo "找不到引擎可执行文件：$BASALT_BIN（用 BASALT_BIN 环境变量指定）" >&2
  exit 1
fi

ARGS=(serve --host "$HOST" --port "$PORT" --max-running "$MAX_RUNNING" --model "$MODEL")
if [ -n "$API_KEY" ]; then
  ARGS+=(--api-key "$API_KEY")
fi

echo "启动 Basalt：${ARGS[*]}"
exec "$BASALT_BIN" "${ARGS[@]}"
