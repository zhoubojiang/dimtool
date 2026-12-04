"""处理流程：一份折页 PDF → 整车尺寸图 / 侧视图 / 俯视图 的可编辑 PDF、SVG（以及 .ai）+ 核验报告。"""
from __future__ import annotations

import json
import re
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pymupdf as fitz

from . import report
from .extract import 保存, 存SVG, 裁出
from .locate import 定位
from .textify import 文字化
from .verify import 核验, 对照图

日志函数 = Callable[[str], None]


@dataclass
class 输出项:
    名称: str
    pdf: str
    svg: str
    预览: str
    原图: str
    ai: str | None = None
    核验: dict = field(default_factory=dict)


@dataclass
class 处理结果:
    源文件: str
    成功: bool
    输出目录: str = ""
    页码: int = 0
    选页理由: str = ""
    输出们: list[输出项] = field(default_factory=list)
    替换: list[dict] = field(default_factory=list)
    已是文字: list[str] = field(default_factory=list)
    跳过: list[str] = field(default_factory=list)
    说明: list[str] = field(default_factory=list)
    错误: str = ""
    用时: float = 0


def 型号(stem: str) -> str:
    m = re.search(r"[A-Z]{2,}\d[0-9A-Z]*(?:-\d+)?", stem)
    return m.group(0) if m else re.sub(r"[\\/:*?\"<>|\s]+", "_", stem)


def 处理(pdf: str | Path, 输出根: str | Path | None = None, 指定页: int | None = None,
       日志: 日志函数 = print) -> 处理结果:
    pdf = Path(pdf)
    t0 = time.time()
    结果 = 处理结果(str(pdf), False)
    try:
        src = fitz.open(pdf)
        loc = 定位(src, 指定页)
        结果.页码, 结果.选页理由, 结果.说明 = loc.页码 + 1, loc.选页理由, list(loc.说明)
        日志(f"  第 {loc.页码 + 1} 页：{loc.选页理由}")
        前缀 = 型号(pdf.stem)
        out = Path(输出根) if 输出根 else pdf.parent / f"{pdf.stem}_整车尺寸图"
        (out / "中间文件").mkdir(parents=True, exist_ok=True)
        (out / "核验").mkdir(exist_ok=True)
        结果.输出目录 = str(out)
        (out / "错误详情.txt").unlink(missing_ok=True)  # 清掉上一次失败留下的
        原页文字 = src[loc.页码].get_text()

        # 整图：裁出 → 识别并替换文字
        原图, box = 裁出(src, loc.页码, loc.整图)
        保存(原图, out / "中间文件" / f"{前缀}_整车尺寸图_原图.pdf")
        编辑, _ = 裁出(src, loc.页码, loc.整图)
        日志("  识别尺寸文字（OCR）…")
        tx = 文字化(编辑[0], 原页文字=原页文字)
        结果.替换 = [{"文字": p.文字, "方向": f"斜 {p.角度:.0f}°" if p.角度 is not None else "竖" if p.竖排 else "横", "来源": p.来源, "置信度": round(p.置信度, 3),
                    "字号": round(p.字号, 2), "水平缩放": round(p.水平缩放, 3),
                    "位置": [round(v, 1) for v in p.字形]} for p in tx.替换]
        结果.已是文字, 结果.跳过 = tx.已是文字, tx.跳过
        日志(f"  替换 {len(tx.替换)} 处；原本就是文字 {len(tx.已是文字)} 处；跳过 {len(tx.跳过)} 处")

        def 输出(名, 原doc, 新doc, 替换):
            stem = f"{前缀}_{名}"
            p_pdf, p_svg, p_png = out / f"{stem}.pdf", out / f"{stem}.svg", out / "核验" / f"{stem}_预览.png"
            p_原 = out / "中间文件" / f"{stem}_原图.pdf"
            保存(新doc, p_pdf)
            保存(原doc, p_原)
            存SVG(新doc[0], p_svg)
            新doc[0].get_pixmap(dpi=110).save(p_png)
            k = 核验(原doc[0], 新doc[0], 替换, out / "核验" / f"{stem}_差异.png")
            项 = 输出项(名, str(p_pdf), str(p_svg), str(p_png), str(p_原), 核验={
                "通过": k.通过, "区域外差异像素": k.区域外差异像素, "区域内差异像素": k.区域内差异像素,
                "最大偏差pt": round(k.最大偏差, 3), "差异图": k.差异图,
                "无墨迹": [d.文字 for d in k.偏差们 if d.偏差pt is None]})
            日志(f"  {名}：核验{'通过' if k.通过 else '未通过'}（文字区外差异 {k.区域外差异像素} 像素，"
               f"字形最大偏差 {k.最大偏差:.2f}pt）")
            结果.输出们.append(项)

        输出("整车尺寸图", 原图, 编辑, tx.替换)
        (out / "核验" / "替换对照").mkdir(exist_ok=True)
        for i, (p, 记录) in enumerate(zip(tx.替换, 结果.替换), 1):
            记录["对照图"] = 对照图(原图[0], 编辑[0], p.字形, out / "核验" / "替换对照" / f"{i:02d}.png")
        # 分视图：从整图（原图 / 已替换）再裁一次，坐标换算到整图页面
        for v in loc.视图们:
            r = v.rect - (box.x0, box.y0, box.x0, box.y0)
            原v, _ = 裁出(原图, 0, r)
            新v, vbox = 裁出(编辑, 0, r)
            替换v = [_平移(p, vbox) for p in tx.替换 if p.字形.intersects(vbox)]
            输出(v.名称, 原v, 新v, 替换v)
        结果.成功 = True
    except Exception as e:  # noqa: BLE001 —— 批量处理时单个文件失败不影响其他文件
        结果.错误 = f"{type(e).__name__}: {e}"
        日志(f"  失败：{结果.错误}")
        (Path(结果.输出目录) / "错误详情.txt").write_text(traceback.format_exc(), encoding="utf-8") if 结果.输出目录 else None
    结果.用时 = round(time.time() - t0, 1)
    if 结果.输出目录:
        Path(结果.输出目录, "结果.json").write_text(json.dumps(_可序列化(结果), ensure_ascii=False, indent=2), encoding="utf-8")
    return 结果


def _平移(p, box: fitz.Rect):
    from dataclasses import replace
    d = (box.x0, box.y0, box.x0, box.y0)
    斜 = None
    if p.斜排参数:
        o, *uv = p.斜排参数
        斜 = (o - box.tl, *uv)
    return replace(p, 字形=p.字形 - d, 字形们=[r - d for r in p.字形们], 斜排参数=斜)


def _可序列化(o):
    from dataclasses import asdict
    return asdict(o)


def 收集PDF(路径们) -> list[Path]:
    out = []
    for p in map(Path, 路径们):
        if p.is_dir():
            out += sorted(x for x in p.rglob("*.pdf") if "_整车尺寸图" not in str(x.parent) and not x.name.startswith("._"))
        elif p.suffix.lower() == ".pdf":
            out.append(p)
    return out


def 批量处理(路径们, 指定页=None, 生成AI: bool = False, 日志: 日志函数 = print,
         进度: Callable[[int, int], None] | None = None) -> list[处理结果]:
    pdfs = 收集PDF(路径们)
    结果们 = []
    for i, p in enumerate(pdfs, 1):
        日志(f"[{i}/{len(pdfs)}] {p.name}")
        r = 处理(p, 指定页=指定页, 日志=日志)
        结果们.append(r)
        if 进度:
            进度(i, len(pdfs))
    if 生成AI:
        from . import illustrator
        illustrator.批量另存AI(结果们, 日志)
    for r in 结果们:
        if r.输出目录:
            report.写报告(r, Path(r.输出目录) / "核验报告.html")
    return 结果们
