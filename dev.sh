#!/usr/bin/env bash
# MolTrace 本地预览服务器（网页 + 分子解析，需要本机 Postgres 与已生成的切片）
# 用法：./dev.sh [端口]   默认 8000
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
exec .venv/bin/python -m web.server --port "${1:-8000}"
