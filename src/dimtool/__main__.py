"""命令行：python -m dimtool <PDF或文件夹>... [--页 N] [--ai] [--gui]"""
from __future__ import annotations

import argparse
import sys


def main(argv=None):
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="dimtool", description="从产品折页 PDF 提取可编辑的整车尺寸图")
    ap.add_argument("路径", nargs="*", help="PDF 文件或文件夹")
    ap.add_argument("--页", type=int, help="尺寸图所在页码（从 1 起），默认自动查找")
    ap.add_argument("--ai", action="store_true", help="调用 Illustrator 另存为 .ai（仅 macOS）")
    ap.add_argument("--gui", action="store_true", help="打开图形界面")
    a = ap.parse_args(argv)
    if a.gui or not a.路径:
        from .gui import main as gui_main
        sys.argv = [sys.argv[0]] + a.路径
        return gui_main()
    from .pipeline import 批量处理
    rs = 批量处理(a.路径, 指定页=a.页 - 1 if a.页 else None, 生成AI=a.ai)
    失败 = [r for r in rs if not r.成功]
    未过 = [r for r in rs if r.成功 and not all(o.核验.get("通过") for o in r.输出们)]
    print(f"完成：{len(rs)} 份，失败 {len(失败)}，核验未通过 {len(未过)}")
    return 1 if 失败 or 未过 else 0


if __name__ == "__main__":
    sys.exit(main())
