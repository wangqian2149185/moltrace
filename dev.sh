#!/usr/bin/env bash
# MolTrace 本地预览服务器
# 用法：./dev.sh [端口]   默认 8000
set -euo pipefail

PORT="${1:-8000}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "MolTrace dev server"
echo "  M0 原型:   http://localhost:${PORT}/prototype/index.html"
echo "  M1 开发版: http://localhost:${PORT}/web/index.html"
echo "  Ctrl-C 停止"
echo

exec python3 -m http.server "${PORT}" --directory "${ROOT}"
