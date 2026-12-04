#!/bin/bash
# 在 Apple Silicon Mac 上构建 整车尺寸图.app
# 前提：已安装带 Tk 的 Python 3.11–3.13（推荐 python.org 安装包；Homebrew 需另装 python-tk）
# 用法：cd 项目目录 && bash mac/build_mac.sh [python3 路径]
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${1:-}"
if [ -z "$PY" ] && [ -x "$HOME/.local/bin/uv" ]; then PY="$("$HOME/.local/bin/uv" python find 3.12 2>/dev/null || true)"; fi
PY="${PY:-python3}"

# 只检查能否导入（经 SSH 构建时没有图形会话，不能真的开窗口）
"$PY" -c "import sys, tkinter; assert sys.version_info >= (3, 11)" || {
  echo "需要带 Tk 的 Python 3.11+：可用 uv 安装（curl -LsSf https://astral.sh/uv/install.sh | sh && ~/.local/bin/uv python install 3.12）"; exit 1; }
[ -d .venv ] || "$PY" -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e ".[build]"

# 预先下载 OCR 模型，打包进 .app（设计师电脑无需联网）
python - <<'EOF'
import numpy as np
from rapidocr import RapidOCR
RapidOCR()(np.full((64, 256, 3), 255, np.uint8))
print("OCR 模型就绪")
EOF

# 自检（可选，设 SELFTEST=1）：命令行处理一份样本
if [ "${SELFTEST:-0}" = 1 ] && ls 样本/*.pdf >/dev/null 2>&1; then
  python -m dimtool "$(ls 样本/*.pdf | head -1)" || echo "⚠ 自检有未通过项，请看核验报告"
fi

cd mac
rm -rf build dist
pyinstaller --noconfirm dimtool.spec
# PyInstaller 已做 ad-hoc 签名；再整体签一次，避免 Apple Silicon 上因签名不完整而无法启动
codesign --force --deep --sign - "dist/整车尺寸图.app"
cd dist && ditto -c -k --keepParent "整车尺寸图.app" "整车尺寸图-mac-arm64.zip"
echo "完成：mac/dist/整车尺寸图.app 以及 mac/dist/整车尺寸图-mac-arm64.zip"
