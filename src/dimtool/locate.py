"""定位尺寸图：选页 + 在页内找出侧视图、俯视图的范围。

选页：在矢量图形较多的页里，按“宽度超过页面 1/4 的大图形组”的图形数打分（排除图标、表格），
     页面含“整机尺寸 / DIMENSIONS”等关键词的得分加权 3 倍，取最高分。
找图：把矢量图形画成低分辨率掩膜（每个图形按外接框膨胀 GAP），连通域即一组相连的图形；
     图形数量最多的几个连通域就是车辆视图（含连着的尺寸线和数字），表格、图标、页眉被排除。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np
import pymupdf as fitz

关键词 = re.compile(r"整[机機车車]尺寸|DIMENSION", re.I)  # “运输尺寸”“外形尺寸”常出现在别的页，不算
宽组比例 = 0.25  # 车辆视图的宽度至少是页面宽度的 1/4（跨页样册约 0.35–0.4）
SCALE = 2.0  # 掩膜分辨率：每 pt 2 像素
GAP = 3.0    # 图形之间相距小于 GAP pt 视为相连
最少图形数 = 5000  # 整车视图通常有上万个矢量图形；海报、说明牌只有几百上千


@dataclass
class 视图:
    名称: str
    rect: fitz.Rect
    图形数: int


@dataclass
class 定位结果:
    页码: int  # 从 0 起
    选页理由: str
    整图: fitz.Rect
    视图们: list[视图] = field(default_factory=list)
    说明: list[str] = field(default_factory=list)


def 有效图形(page: fitz.Page, drawings=None) -> list[fitz.Rect]:
    """去掉整页背景、页面边框之类的大图形。"""
    W, H = page.rect.width, page.rect.height
    out = []
    for d in drawings if drawings is not None else page.get_cdrawings():  # cdrawings 快得多，rect 为元组
        r = fitz.Rect(d["rect"])
        if r.is_empty and r.width == 0 and r.height == 0:
            continue
        if r.width > W * 0.9 or r.height > H * 0.9 or r.width * r.height > W * H * 0.25:
            continue
        out.append(fitz.Rect(r))
    return out


def 大组(page: fitz.Page):
    """返回 (有效图形, 宽度达标的图形组, 全部图形组)。"""
    rects = 有效图形(page)
    组们 = 连通分组(page, rects) if rects else []
    return rects, [g for g in 组们 if g[0].width >= page.rect.width * 宽组比例], 组们


def 选页(doc: fitz.Document, 指定页: int | None = None) -> tuple[int, str]:
    if 指定页 is not None:
        if not 0 <= 指定页 < len(doc):
            raise ValueError(f"指定的第 {指定页 + 1} 页不存在（共 {len(doc)} 页）")
        return 指定页, "用户指定"
    统计 = [(p.number, len(p.get_cdrawings()), bool(关键词.search(p.get_text()))) for p in doc]
    候选 = sorted((s for s in 统计 if s[1] >= 最少图形数), key=lambda s: -s[1])[:12]
    最好 = None
    for pno, n, kw in 候选:
        分 = sum(g[1] for g in 大组(doc[pno])[1])
        if 分 < 最少图形数:
            continue
        加权 = 分 * (3 if kw else 1)
        if 最好 is None or 加权 > 最好[0]:
            最好 = (加权, pno, 分, kw)
    if 最好 is None:
        最多 = max(统计, key=lambda s: s[1]) if 统计 else (0, 0, False)
        raise ValueError(f"没有找到整车尺寸图（矢量图形最多的第 {最多[0] + 1} 页只有 {最多[1]} 个图形，或都是小图标）；"
                         "如尺寸图是图片则无法处理，也可指定页码重试")
    _, pno, 分, kw = 最好
    return pno, (f"含“整机尺寸/DIMENSIONS”字样，" if kw else "未找到“整机尺寸”字样，") + f"车辆视图图形 {分} 个，得分最高"


def 连通分组(page: fitz.Page, rects: list[fitz.Rect]):
    W, H = page.rect.width, page.rect.height
    mask = np.zeros((int(H * SCALE) + 2, int(W * SCALE) + 2), np.uint8)
    for r in rects:
        x0, y0 = int((r.x0 - GAP / 2) * SCALE), int((r.y0 - GAP / 2) * SCALE)
        x1, y1 = int((r.x1 + GAP / 2) * SCALE) + 1, int((r.y1 + GAP / 2) * SCALE) + 1
        cv2.rectangle(mask, (max(x0, 0), max(y0, 0)), (x1, y1), 255, -1)
    n, labels = cv2.connectedComponents(mask, connectivity=8)
    组 = {}
    for r in rects:
        c = r.tl + (r.br - r.tl) * 0.5
        lab = labels[min(int(c.y * SCALE), labels.shape[0] - 1), min(int(c.x * SCALE), labels.shape[1] - 1)]
        if lab == 0:
            continue
        g = 组.setdefault(lab, [fitz.Rect(), 0])
        g[0].include_rect(r)
        g[1] += 1
    return sorted(组.values(), key=lambda g: -g[1])


def 定位(doc: fitz.Document, 指定页: int | None = None) -> 定位结果:
    pno, 理由 = 选页(doc, 指定页)
    page = doc[pno]
    rects, 宽组, 组们 = 大组(page)
    if not 宽组 or 宽组[0][1] < 最少图形数:
        raise ValueError(f"第 {pno + 1} 页没有足够大的矢量图形组，不像整车尺寸图（可能没有尺寸图，或尺寸图是图片）")
    最大 = 宽组[0][1]
    主 = [g for g in 宽组 if g[1] >= 最大 * 0.15]
    说明 = []
    # 主视图附近的零散小组（孤立的数字、字母）也算进来
    范围 = fitz.Rect()
    for g in 主:
        范围.include_rect(g[0])
    附近 = 范围 + (-15, -15, 15, 15)
    零散 = [g[0] for g in 组们 if g not in 主 and g[0].width < 30 and g[0].height < 30 and g[0].intersects(附近)]
    零散 += [r for r in 标注文字(page) if r.intersects(附近)]  # 本来就是文字的尺寸、字母
    整图 = fitz.Rect(范围)
    for r in 零散:
        整图.include_rect(r)
    结果 = 定位结果(pno, 理由, 整图, 说明=说明)

    主 = sorted(主, key=lambda g: g[0].y0)
    if len(主) >= 2:
        # 多个大组：按纵向位置合并成上、下两部分（同一行的组合在一起）
        上, 下 = 拆上下([g[0] for g in 主])
        if 上 is None:
            说明.append("主要图形左右排列，未拆分侧视图/俯视图")
        else:
            for r in 零散:
                (上 if 距离(r, 上) <= 距离(r, 下) else 下).include_rect(r)
            结果.视图们 = [视图("侧视图", 上, 0), 视图("俯视图", 下, 0)]
    else:
        上, 下 = 拆上下(rects_in(rects, 整图))
        if 上 is None:
            说明.append("图形上下相连，未找到可拆分的空白，只输出整图")
        else:
            for r in 零散:
                (上 if 距离(r, 上) <= 距离(r, 下) else 下).include_rect(r)
            结果.视图们 = [视图("侧视图", 上, 0), 视图("俯视图", 下, 0)]
    for v in 结果.视图们:
        v.图形数 = sum(1 for r in rects if r in v.rect + (-0.5, -0.5, 0.5, 0.5))
    if len(主) > 2:
        说明.append(f"找到 {len(主)} 组主要图形，已按上下位置合并为两部分，请核对")
    return 结果


标注 = re.compile(r"^[()（）A-Z0-9°º.\s]{1,8}$")


def 标注文字(page: fitz.Page) -> list[fitz.Rect]:
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for sp in l["spans"]:
                t = sp["text"].strip()
                if t and 标注.match(t):
                    out.append(fitz.Rect(sp["bbox"]))
    return out


def rects_in(rects, area):
    return [r for r in rects if r.intersects(area) and r.height < area.height * 0.6]


def 距离(a: fitz.Rect, b: fitz.Rect) -> float:
    dx = max(b.x0 - a.x1, a.x0 - b.x1, 0)
    dy = max(b.y0 - a.y1, a.y0 - b.y1, 0)
    return (dx * dx + dy * dy) ** 0.5


def 拆上下(rects: list[fitz.Rect], 最小空白: float = 8):
    """按最大纵向空白把一组矩形拆成上、下两部分。"""
    ys = sorted((r.y0, r.y1) for r in rects)
    best, cut, reach = 0.0, None, ys[0][1]
    for y0, y1 in ys[1:]:
        if y0 - reach > best:
            best, cut = y0 - reach, (reach + y0) / 2
        reach = max(reach, y1)
    if cut is None or best <= 最小空白:
        return None, None
    上, 下 = fitz.Rect(), fitz.Rect()
    for r in rects:
        (上 if r.y1 <= cut else 下).include_rect(r)
    return 上, 下
