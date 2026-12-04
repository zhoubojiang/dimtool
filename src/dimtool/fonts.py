"""查找本机的 Arial Narrow 字体文件（字体有版权，不随程序分发）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

候选 = [
    # macOS：系统自带（Supplemental）、Office 安装、用户字体
    "/System/Library/Fonts/Supplemental/Arial Narrow.ttf",
    "/Library/Fonts/Arial Narrow.ttf",
    "~/Library/Fonts/Arial Narrow.ttf",
    "/Applications/Microsoft Word.app/Contents/Resources/DFonts/Arial Narrow.ttf",
    # Windows
    r"C:\Windows\Fonts\ARIALN.TTF",
    r"~\AppData\Local\Microsoft\Windows\Fonts\ARIALN.TTF",
]


def 找字体() -> str:
    env = os.environ.get("DIMTOOL_FONT")
    if env and Path(env).is_file():
        return env
    for c in 候选:
        p = Path(os.path.expanduser(c))
        if p.is_file():
            return str(p)
    # 兜底：在常见字体目录里按文件名搜
    目录 = ["/System/Library/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts")] if sys.platform == "darwin" \
        else [r"C:\Windows\Fonts"]
    for d in 目录:
        for p in Path(d).rglob("*"):
            n = p.name.lower().replace(" ", "")
            if n in ("arialnarrow.ttf", "arialn.ttf"):
                return str(p)
    raise FileNotFoundError("找不到 Arial Narrow 字体。请安装该字体，或设置环境变量 DIMTOOL_FONT 指向字体文件。")
