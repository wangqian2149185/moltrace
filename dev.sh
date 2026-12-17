#!/usr/bin/env bash
# MolTrace 本地预览服务器（网页 + 分子解析，需要本机 Postgres 与已生成的切片）
# 用法：./dev.sh [端口] [其他参数]   默认 8000，只监听本机
#   ./dev.sh 8001 --host 0.0.0.0   同一网络的其他设备也能访问（公共 Wi-Fi 下不要用）
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
port="${1:-8000}"
shift || true
exec .venv/bin/python -m web.server --port "$port" "$@"
