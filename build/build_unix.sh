#!/usr/bin/env bash
# 在 macOS / Linux 上打包成单文件可执行程序
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== CioLookup 打包 ==="
python3 -m pip install --upgrade pip -q
python3 -m pip install -q -r requirements-build.txt
python3 tools/make_logo.py
python3 -m PyInstaller --noconfirm --clean --distpath dist --workpath build/_work build/CioLookup.spec

echo
ls -lh dist/CioLookup* 2>/dev/null || ls -lh dist/
echo
echo "产物在 dist/ 下，可单独拷走运行。"
