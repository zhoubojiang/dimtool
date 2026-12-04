"""把“转成轮廓”的尺寸数字、标注字母换成可编辑文字。

步骤：高分辨率渲染 → RapidOCR 识别（正向一次、旋转 90° 一次，用于竖排）→ 只保留尺寸类文字
     → 取文字框内的小图形（填充或描边）得到字形范围和颜色 → 删除这些图形
     → 在原位置写入 Arial Narrow 文字，用水平缩放让墨迹宽度与原字形一致。
孤立的单个字母文字检测找不到，另把与尺寸文字同色的小图形聚成团逐团识别，并做字高、宽高比校验。
"""
from __future__ import annotations

import collections
import math
import functools
import re
from dataclasses import dataclass, field

import numpy as np
import pymupdf as fitz

from .fonts import 找字体

ZOOM = 8  # 576 dpi，小字也能认清
保留 = re.compile(r"^\(?\d{1,5}\)?$|^[A-Z]\d?$|^R\d{2,5}$|^\d{1,3}°$")
标注字母 = set("ABCDEFGHIJ")
字体名 = "ArialNarrow"  # 嵌入 PDF 的字体名，用 PostScript 名，Illustrator 打开时能匹配本机字体

_引擎们: dict = {}


def 引擎(仅识别: bool = False):
    """完整 OCR 与“只识别”各用一个实例：RapidOCR 调用时传 use_det=False 会改掉实例状态，混用会出错。"""
    if 仅识别 not in _引擎们:
        from rapidocr import RapidOCR
        params = {"Global.log_level": "error"}
        if 仅识别:
            params.update({"Global.use_det": False, "Global.use_cls": False, "Global.use_rec": True})
        _引擎们[仅识别] = RapidOCR(params=params)
    return _引擎们[仅识别]


@dataclass
class 替换项:
    文字: str
    置信度: float
    竖排: bool
    字形: fitz.Rect           # 原轮廓字形的范围
    颜色: tuple
    来源: str = "检测"         # 检测 / 单字母补认
    字号: float = 0
    水平缩放: float = 1
    描边: bool = False
    角度: float | None = None  # 斜排文字：基线方向（页面坐标，度，y 向下为正）
    斜排参数: tuple | None = None  # 斜排文字：文字坐标系下的墨迹范围 (原点, u0, v0, u1, v1)
    字形们: list = field(default_factory=list)  # 斜排文字：逐个字形的范围（逐个删除，避免误删同框的线）


@dataclass
class 文字化结果:
    替换: list[替换项] = field(default_factory=list)
    已是文字: list[str] = field(default_factory=list)
    跳过: list[str] = field(default_factory=list)


def _图像(page, m, clip=None):
    pix = page.get_pixmap(matrix=m, clip=clip, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, ::-1].copy()


ZOOM_DET = 6   # 分块检测用的放大倍数
块像素 = 1200  # 每块边长上限（像素）：RapidOCR 会把大图缩到 2000 以内，分块可保住小字，也省内存
重叠 = 40      # 块间重叠（pt），大于一个尺寸数字的长度


def _ocr(page, rot):
    """分块识别，返回页面坐标的文字框。压在块内侧边缘上的结果视为半截，丢弃（相邻块会完整识别）。"""
    R = page.rect
    T = 块像素 / ZOOM_DET
    步 = T - 重叠
    xs = [R.x0 + i * 步 for i in range(max(1, int((R.width - 重叠) // 步) + 1))]
    ys = [R.y0 + i * 步 for i in range(max(1, int((R.height - 重叠) // 步) + 1))]
    out = []
    for x in xs:
        for y in ys:
            clip = fitz.Rect(x, y, min(x + T, R.x1), min(y + T, R.y1))
            if clip.is_empty:
                continue
            m = fitz.Matrix(ZOOM_DET, ZOOM_DET).prerotate(rot)
            r = 引擎()(_图像(page, m, clip))
            if r.txts is None:
                continue
            inv = ~m
            tl = (clip * m).tl
            for box, t, s in zip(r.boxes, r.txts, r.scores):
                t = t.replace(" ", "").replace("（", "(").replace("）", ")").replace("º", "°")
                if not 保留.match(t) or s < 0.6:
                    continue
                pts = [fitz.Point(px + tl.x, py + tl.y) * inv for px, py in box]
                rc = fitz.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
                边 = 1.5
                if (rc.x0 < clip.x0 + 边 and clip.x0 > R.x0) or (rc.x1 > clip.x1 - 边 and clip.x1 < R.x1) or                    (rc.y0 < clip.y0 + 边 and clip.y0 > R.y0) or (rc.y1 > clip.y1 - 边 and clip.y1 < R.y1):
                    continue
                (ax, ay), (bx, by) = box[0], box[1]  # 文字框上边（图像坐标）
                斜 = abs(math.degrees(math.atan2(by - ay, bx - ax)))
                out.append({"t": t, "s": float(s), "rc": rc, "竖排": rot != 0, "倾斜": min(斜, abs(180 - 斜)),
                            "四角": pts})  # 页面坐标：左上、右上、右下、左下（按文字方向）
    return out


def _去重(items):
    items.sort(key=lambda i: (-len(i["t"]), -i["s"]))
    keep = []
    for it in items:
        if any((it["rc"] & k["rc"]).get_area() > 0.3 * min(it["rc"].get_area(), k["rc"].get_area()) for k in keep):
            continue
        keep.append(it)
    return keep


def _色(d):
    c = d.get("fill") if d.get("fill") is not None else d.get("color")
    return tuple(round(v, 3) for v in c) if c else None


def _字形图形(drawings, box):
    """完全落在框内的小图形：有填充的轮廓，或描边画成的字母（D、G、I 之类）。"""
    return [d for d in drawings if (d.get("fill") is not None or d.get("color") is not None)
            and d["rect"] in box and d["rect"].width < box.width + 0.1 and d["rect"].height < box.height + 0.1
            # 排除贴着文字的尺寸线：短边很细、长边超过字高
            and not (min(d["rect"].width, d["rect"].height) < 0.35 and max(d["rect"].width, d["rect"].height) > 2.0)]


def _已有文字(page):
    spans = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                if s["text"].strip():
                    spans.append((fitz.Rect(s["bbox"]), s["text"].strip()))
    return spans


def _画(pg, d, m: fitz.Matrix):
    """把一个图形按矩阵 m 变换后用黑色画到 pg 上（矩形按四边形画，旋转后不变形）。"""
    sh = pg.new_shape()
    for it in d["items"]:
        k = it[0]
        if k == "l":
            sh.draw_line(it[1] * m, it[2] * m)
        elif k == "c":
            sh.draw_bezier(it[1] * m, it[2] * m, it[3] * m, it[4] * m)
        elif k == "re":
            sh.draw_quad(fitz.Rect(it[1]).quad * m)
        elif k == "qu":
            sh.draw_quad(it[1] * m)
    sh.finish(fill=(0, 0, 0) if d.get("fill") is not None else None,
              color=(0, 0, 0) if d.get("color") is not None else None,
              width=max(d.get("width") or 0, 0.3), even_odd=bool(d.get("even_odd")), closePath=bool(d.get("closePath")))
    sh.commit()


def _干净图(drawings, clip: fitz.Rect, rot: int):
    """只把这几个图形用黑色画到白底上再渲染，避开轮胎、车身等背景干扰。"""
    doc = fitz.open()
    pg = doc.new_page(width=clip.width, height=clip.height)
    off = fitz.Matrix(1, 0, 0, 1, -clip.x0, -clip.y0)
    for d in drawings:
        sh = pg.new_shape()
        for it in d["items"]:
            k = it[0]
            if k == "l":
                sh.draw_line(it[1] * off, it[2] * off)
            elif k == "c":
                sh.draw_bezier(it[1] * off, it[2] * off, it[3] * off, it[4] * off)
            elif k == "re":
                sh.draw_rect(it[1] * off)
            elif k == "qu":
                sh.draw_quad(it[1] * off)
        填 = (0, 0, 0) if d.get("fill") is not None else None
        描 = (0, 0, 0) if d.get("color") is not None else None
        sh.finish(fill=填, color=描, width=max(d.get("width") or 0, 0.3), even_odd=bool(d.get("even_odd")),
                  closePath=bool(d.get("closePath")))
        sh.commit()
    return _图像(pg, fitz.Matrix(ZOOM, ZOOM).prerotate(rot))


def _应有字母(原页文字: str) -> set[str]:
    """参数表里的标注字母，如“D(mm)”“I(°)”“H1(mm)”。"""
    return {m.group(1) for m in re.finditer(r"(?<![A-Za-z])([A-Z])\d?\s*[(（]", 原页文字)} & 标注字母


def _补认标注字母(page, drawings, 计划: list[替换项], 结果: 文字化结果, 应有: set[str] | None):
    if not 计划:
        return []
    文字色 = collections.Counter(p.颜色 for p in 计划).most_common(1)[0][0]
    字高参考 = _中位字高(计划)
    已用 = [p.字形 for p in 计划]
    已有字母 = {p.文字[0] for p in 计划 if p.文字[0].isalpha()}
    已有字母 |= {t.strip()[0] for _, t in _已有文字(page) if re.fullmatch(r"[A-Z]\d?", t.strip())}
    允许 = (应有 - 已有字母) if 应有 else 标注字母 - 已有字母
    if not 允许:
        return []
    小 = [d for d in drawings if _近色(_色(d), 文字色) and d["rect"].width < 字高参考 * 1.5
         and d["rect"].height < 字高参考 * 1.5 and not any(d["rect"].intersects(u) for u in 已用)]
    索引 = _网格([d for d in drawings if d["rect"].width < 字高参考 * 3 and d["rect"].height < 字高参考 * 3])
    团 = _聚团(小, 0.8)  # [[范围, 图形们], ...]
    候选 = collections.defaultdict(list)
    for g, ds in 团:
        长, 短 = max(g.width, g.height), min(g.width, g.height)
        if not (字高参考 * 0.6 < 长 < 字高参考 * 1.4):
            continue
        # 团必须是孤立的：周围 0.3pt 内没有其他图形（排除车身上的短线、零件）
        外扩 = g + (-0.3, -0.3, 0.3, 0.3)
        if any(id(d) not in {id(x) for x in ds} and d["rect"].intersects(外扩) and d["rect"] not in g
               for d in 索引.附近(外扩)):
            continue
        竖 = g.width > g.height * 1.1  # 字母都是高大于宽；宽大于高说明是竖排
        色 = collections.Counter(_色(d) for d in ds).most_common(1)[0][0]
        描边 = all(d.get("fill") is None for d in ds)
        if 短 < 长 * 0.15:
            # 一条细杠：只可能是 I，OCR 对它没有区分力；要求参数表里有 I，且全图只有一处（见下方唯一性检查）
            if "I" in 允许 and 应有 and abs(长 - 字高参考) <= max(0.6, 字高参考 * 0.15):
                竖 = g.width > g.height
                候选["I"].append(替换项("I", 0.0, 竖, g, 色, "单字母补认（细杠形状）", 描边=描边))
            continue
        clip = g + (-1.2, -1.2, 1.2, 1.2)
        最好 = None
        for rot in ((90, 270) if 竖 else (0,)):
            r = 引擎(仅识别=True)(_干净图(ds, clip, rot), use_det=False, use_cls=False, use_rec=True)
            if r.txts:
                t, s = r.txts[0].strip(), float(r.scores[0])
                if t in 允许 and s > 0.9 and (最好 is None or s > 最好[1]):
                    最好 = (t, s, rot)
        if not 最好:
            continue
        # 形状校验：字高与尺寸数字接近，宽高比符合该字母
        高, 宽 = (g.width, g.height) if 竖 else (g.height, g.width)
        最小宽高比 = {"J": 0.3}.get(最好[0], 0.5)
        if not (abs(高 - 字高参考) <= max(0.6, 字高参考 * 0.15) and 宽 / 高 >= 最小宽高比):
            结果.跳过.append(f"形状不符，舍弃疑似字母 {最好[0]} @{[round(v, 1) for v in g]}")
            continue
        候选[最好[0]].append(替换项(最好[0], 最好[1], 竖, g, 色, "单字母补认", 描边=描边))
    新 = []
    for t, lst in 候选.items():
        if len(lst) > 1:  # 多处候选：只留颜色与尺寸数字完全相同的
            同色 = [x for x in lst if x.颜色 == 文字色]
            lst = 同色 if len(同色) == 1 else lst
        if 应有 and len(lst) > 1:
            结果.跳过.append(f"字母 {t} 有 {len(lst)} 处候选，无法确定，未替换：" +
                          "、".join(str([round(v, 1) for v in x.字形]) for x in lst))
            continue
        新 += lst
    return 新


class _网格:
    """小图形的空间索引，按 5pt 网格分桶。"""
    def __init__(self, ds, 格=5.0):
        self.格, self.桶 = 格, collections.defaultdict(list)
        for d in ds:
            for k in self._格子(d["rect"]):
                self.桶[k].append(d)

    def _格子(self, r):
        g = self.格
        for i in range(int(r.x0 // g), int(r.x1 // g) + 1):
            for j in range(int(r.y0 // g), int(r.y1 // g) + 1):
                yield i, j

    def 附近(self, r):
        见 = set()
        for k in self._格子(r):
            for d in self.桶.get(k, ()):
                if id(d) not in 见:
                    见.add(id(d))
                    yield d


def _聚团(ds, 间距):
    """相距不超过“间距”的图形连成一团（并查集 + 网格，避免两两比较）。"""
    父 = list(range(len(ds)))

    def 根(i):
        while 父[i] != i:
            父[i] = 父[父[i]]
            i = 父[i]
        return i
    网 = collections.defaultdict(list)
    格 = 5.0
    for i, d in enumerate(ds):
        r = d["rect"] + (-间距, -间距, 间距, 间距)
        for gx in range(int(r.x0 // 格), int(r.x1 // 格) + 1):
            for gy in range(int(r.y0 // 格), int(r.y1 // 格) + 1):
                for j in 网[(gx, gy)]:
                    if 根(i) != 根(j) and r.intersects(ds[j]["rect"]):
                        父[根(i)] = 根(j)
                网[(gx, gy)].append(i)
    组 = {}
    for i, d in enumerate(ds):
        g = 组.setdefault(根(i), [fitz.Rect(), []])
        g[0].include_rect(d["rect"])
        g[1].append(d)
    return list(组.values())


@functools.lru_cache(maxsize=512)
def _墨迹(字体文件: str, t: str) -> tuple[float, float, float, float]:
    """把字符串渲染一次，量出真实墨迹相对基线起点的范围（em）。"""
    fs, z = 100.0, 2.0
    doc = fitz.open()
    pg = doc.new_page(width=len(t) * fs + 2 * fs, height=3 * fs)
    pg.insert_font(fontname="F", fontfile=字体文件)
    o = fitz.Point(fs, 2 * fs)
    pg.insert_text(o, t, fontsize=fs, fontname="F")
    pix = pg.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False, colorspace=fitz.csGRAY)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w)
    ys, xs = np.nonzero(a < 128)
    return (float(xs.min() / z - o.x) / fs, float(ys.min() / z - o.y) / fs,
            float((xs.max() + 1) / z - o.x) / fs, float((ys.max() + 1) / z - o.y) / fs)


def _并(ds) -> fitz.Rect:
    u = fitz.Rect()
    for d in ds:
        u.include_rect(d["rect"])
    return u


def _字高(t: str, u: fitz.Rect, 竖: bool) -> float:
    h = u.width if 竖 else u.height
    return h * 0.716 / 0.93 if "(" in t or ")" in t else h


def _按字高筛(g, 竖: bool, 字高: float):
    """在横向（竖排时为 x 方向）开一个字高宽的窗口，留下窗口里面积最大的那批图形。"""
    def 区间(d):
        r = d["rect"]
        return (r.x0, r.x1) if 竖 else (r.y0, r.y1)
    最好, 最大 = None, 0
    宽 = 字高 * 1.12
    for d in g:
        lo = 区间(d)[0]
        内 = [e for e in g if 区间(e)[0] >= lo - 0.05 and 区间(e)[1] <= lo + 宽]
        面积 = sum(e["rect"].width * e["rect"].height for e in 内)
        if 面积 > 最大:
            最好, 最大 = 内, 面积
    return 最好


def _近色(c, 参考, 容差=0.3):
    """颜色相近：同一套尺寸标注里，数字是深棕填充、字母可能是黑色描边。"""
    if c is None or 参考 is None or len(c) != len(参考):
        return False
    return sum((a - b) ** 2 for a, b in zip(c, 参考)) ** 0.5 <= 容差


def _路径点(d) -> list[fitz.Point]:
    """图形路径上的点（曲线按参数采样，不用控制点，免得量出的范围偏大）。"""
    ps = []
    for it in d["items"]:
        k = it[0]
        if k == "l":
            ps += [it[1], it[2]]
        elif k == "c":
            p0, p1, p2, p3 = it[1:5]
            for i in range(11):
                t = i / 10
                a, b, c, e = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
                ps.append(fitz.Point(a * p0.x + b * p1.x + c * p2.x + e * p3.x, a * p0.y + b * p1.y + c * p2.y + e * p3.y))
        elif k == "re":
            r = it[1]
            ps += [r.tl, r.tr, r.br, r.bl]
        elif k == "qu":
            q = it[1]
            ps += [q.ul, q.ur, q.lr, q.ll]
    return ps


def _控制点框(d) -> fitz.Rect:
    r = fitz.Rect(d["rect"])
    for it in d["items"]:
        for q in it[1:]:
            if isinstance(q, fitz.Point):
                r.include_point(q)
    return r


def 斜排框(o: fitz.Point, 角度: float, u0, v0, u1, v1, 外扩=0.0) -> list[fitz.Point]:
    """文字坐标系（原点 o、基线方向为 角度）中的矩形，换回页面坐标的四个角。"""
    a = math.radians(角度)
    eu, ev = fitz.Point(math.cos(a), math.sin(a)), fitz.Point(-math.sin(a), math.cos(a))
    return [o + eu * u + ev * v for u, v in ((u0 - 外扩, v0 - 外扩), (u1 + 外扩, v0 - 外扩),
                                              (u1 + 外扩, v1 + 外扩), (u0 - 外扩, v1 + 外扩))]


def _斜排字形(page, it, drawings, 字体文件, 中, 结果) -> 替换项 | None:
    """斜着写的尺寸文字（如沿半径线标注的 R12150）：在文字自身的坐标系里量字形，按同样角度写回。"""
    P = it["四角"]
    o = P[0]
    e = P[1] - P[0]
    L = abs(e)
    if L < 1:
        return None
    eu = e / L
    ev = fitz.Point(-eu.y, eu.x)
    H = abs((P[3] - P[0]).x * ev.x + (P[3] - P[0]).y * ev.y)
    pad = 0.15 * H

    def 投(p):
        q = p - o
        return q.x * eu.x + q.y * eu.y, q.x * ev.x + q.y * ev.y

    def 在框内(d):
        for p in _路径点(d):
            u, v = 投(p)
            if not (-pad <= u <= L + pad and -pad <= v <= H + pad):
                return False
        return True

    区 = it["rc"] + (-pad, -pad, pad, pad)
    内 = [d for d in drawings if d["rect"] in 区 and 在框内(d)]
    g = [d for d in 内 if (d.get("fill") is not None or d.get("color") is not None)
         and not (min(d["rect"].width, d["rect"].height) < 0.35 and max(d["rect"].width, d["rect"].height) > 2.0
                  and d.get("fill") is None)]
    填 = [d for d in g if d.get("fill") is not None]
    if 填:
        主色 = collections.Counter(_色(d) for d in 填).most_common(1)[0][0]
        g = [d for d in 填 if _色(d) == 主色]
    位置 = [round(v, 1) for v in it["rc"]]
    if not g:
        结果.跳过.append(f"未找到轮廓（斜排）：{it['t']} @{位置}")
        return None
    uv = [投(p) for d in g for p in _路径点(d)]
    u0, u1 = min(a for a, _ in uv), max(a for a, _ in uv)
    v0, v1 = min(b for _, b in uv), max(b for _, b in uv)
    高 = (v1 - v0) * (0.716 / 0.93 if "(" in it["t"] else 1)
    if 中 and abs(高 - 中) > 中 * 0.25:
        结果.跳过.append(f"字高不符（斜排，{高:.1f}pt，常规 {中:.1f}pt），疑似误认：{it['t']} @{位置}")
        return None
    x0, y0, x1, y1 = _墨迹(字体文件, it["t"])
    长宽比 = ((u1 - u0) / (v1 - v0)) / ((x1 - x0) / (y1 - y0))
    if not 0.6 <= 长宽比 <= 1.5:
        结果.跳过.append(f"长宽比不符（斜排，为标准字形的 {长宽比:.2f} 倍），疑似误认：{it['t']} @{位置}")
        return None
    其他 = [d for d in 内 if all(d is not x for x in g)]
    if len(其他) > 2:
        结果.跳过.append(f"字形范围内夹有 {len(其他)} 个其他图形，判定不是文字（斜排）：{it['t']} @{位置}")
        return None
    角度 = math.degrees(math.atan2(eu.y, eu.x))
    # OCR 的方向分类会把倒着的文字转正后识别，但框的角点顺序不变：两个方向都试，取识别结果对得上的
    if not _方向对(page, g, o, 角度, u0, v0, u1, v1, it["t"]):
        if _方向对(page, g, o, 角度 + 180, u0, v0, u1, v1, it["t"]):
            # 反向：文字坐标系原点移到对角，u、v 取反
            o = o + eu * (u0 + u1) + ev * (v0 + v1)
            角度 += 180
        else:
            结果.跳过.append(f"斜排文字方向无法确定，未处理：{it['t']} @{位置}")
            return None
    色 = collections.Counter(_色(d) for d in g).most_common(1)[0][0]
    描边 = all(d.get("fill") is None for d in g)
    u = _并(g)
    字形们 = [_控制点框(d) for d in g]  # MuPDF 按含控制点的范围判断是否被删除框盖住
    return 替换项(it["t"], it["s"], False, u, 色, 描边=描边, 角度=角度 % 360,
                斜排参数=(o, u0, v0, u1, v1), 字形们=字形们)


def _方向对(page, g, o, 角度, u0, v0, u1, v1, t) -> bool:
    """把字形转成水平（按给定方向）单独渲染，只识别不检测，看能否读出同样的文字。"""
    a = math.radians(角度)
    doc = fitz.open()
    H = v1 - v0
    pg = doc.new_page(width=(u1 - u0) + 2 * H, height=3 * H)
    外 = _并(g)
    中心 = fitz.Point((外.x0 + 外.x1) / 2, (外.y0 + 外.y1) / 2)
    # 页面变换：平移到原点 → 旋转 -角度 → 平移到新页中心
    m = fitz.Matrix(1, 0, 0, 1, -中心.x, -中心.y) * fitz.Matrix(math.cos(-a), math.sin(-a), -math.sin(-a), math.cos(-a), 0, 0) \
        * fitz.Matrix(1, 0, 0, 1, pg.rect.width / 2, pg.rect.height / 2)
    for d in g:
        _画(pg, d, m)
    img = _图像(pg, fitz.Matrix(ZOOM, ZOOM))
    r = 引擎(仅识别=True)(img)
    txt = (r.txts or [""])[0].replace(" ", "") if r.txts else ""
    return txt == t


def _中位字高(计划):
    hs = sorted(p.字形.width if p.竖排 else p.字形.height for p in 计划)
    return hs[len(hs) // 2]


def 文字化(page: fitz.Page, 字体文件: str | None = None, 原页文字: str = "") -> 文字化结果:
    """原地修改 page（单页文档的那一页），返回替换明细。原页文字：原始整页文字，用来读参数表里的标注字母。"""
    结果 = 文字化结果()
    字体文件 = 字体文件 or 找字体()
    items = _ocr(page, 0) + _ocr(page, 90)
    # 正向识别只信横排框，旋转识别只信竖排框（单个字母两种都可）
    items = [i for i in items if len(i["t"]) == 1 or (i["rc"].width > i["rc"].height) != i["竖排"]]
    items = _去重(items)
    drawings = page.get_drawings()
    已有 = _已有文字(page)
    计划: list[替换项] = []
    预备 = []
    斜排 = []
    for it in items:
        if any((r & it["rc"]).get_area() > 0.5 * it["rc"].get_area() and t.replace(" ", "") == it["t"] for r, t in 已有):
            结果.已是文字.append(it["t"])
            continue
        if it.get("倾斜", 0) > 12 and len(it["t"]) > 1:
            斜排.append(it)
            continue
        box = it["rc"] + (-0.6, -0.6, 0.6, 0.6)
        g = _字形图形(drawings, box)
        填 = [d for d in g if d.get("fill") is not None]
        if 填:  # 轮廓字形都是填充图形；同框里的车身描边线不要
            主色 = collections.Counter(_色(d) for d in 填).most_common(1)[0][0]
            g = [d for d in 填 if _色(d) == 主色]
        if not g:
            结果.跳过.append(f"未找到轮廓：{it['t']} @{[round(v, 1) for v in it['rc']]}")
            continue
        竖排 = it["竖排"]
        if len(it["t"]) == 1:  # 单个字符两个方向都可能被识别出来，按字形判断：字母数字都是高大于宽
            u = _并(g)
            竖排 = u.width > u.height * 1.1
        预备.append((it, g, 竖排))
    # 字高一致性：尺寸文字字高基本相同。偏差大的先按常规字高开窗口重新筛字形（排除框进来的箭头等），
    # 仍不符的视为误认的零件
    高们 = sorted(_字高(it["t"], _并(g), 竖) for it, g, 竖 in 预备)
    中 = 高们[len(高们) // 2] if 高们 else 0
    for it, g, 竖 in 预备:
        u = _并(g)
        if len(预备) >= 3 and abs(_字高(it["t"], u, 竖) - 中) > 中 * 0.25:
            g2 = _按字高筛(g, 竖, 中 * (0.93 / 0.716 if "(" in it["t"] else 1))
            if g2 and abs(_字高(it["t"], _并(g2), 竖) - 中) <= 中 * 0.25:
                g, u = g2, _并(g2)
            else:
                结果.跳过.append(f"字高不符（{_字高(it['t'], u, 竖):.1f}pt，常规 {中:.1f}pt），疑似误认："
                              f"{it['t']} @{[round(v, 1) for v in u]}")
                continue
        x0, y0, x1, y1 = _墨迹(字体文件, it["t"])
        长宽比 = ((u.height / u.width) if 竖 else (u.width / u.height)) / ((x1 - x0) / (y1 - y0))
        if it["t"] != "I" and not 0.6 <= 长宽比 <= 1.5:
            结果.跳过.append(f"长宽比不符（为标准字形的 {长宽比:.2f} 倍），疑似误认：{it['t']} @{[round(v, 1) for v in u]}")
            continue
        色 = collections.Counter(_色(d) for d in g).most_common(1)[0][0]
        描边 = all(d.get("fill") is None for d in g)
        p = 替换项(it["t"], it["s"], 竖, u, 色, 描边=描边)
        # 删除范围内若还有不属于字形的图形，会被一并删除：记下来供人工核对
        内 = {id(d) for d in g}
        其他 = [d for d in drawings if id(d) not in 内 and d["rect"] in u + (-0.15, -0.15, 0.15, 0.15)]
        if len(其他) > 2:  # 真正的尺寸文字范围内不会夹着别的图形（如配重块上形似“2525”的槽口）
            结果.跳过.append(f"字形范围内夹有 {len(其他)} 个其他图形，判定不是文字：{it['t']} @{[round(v, 1) for v in u]}")
            continue
        if 其他:
            结果.跳过.append(f"提示：{it['t']} 的字形范围内另有 {len(其他)} 个小图形随文字一并删除，请核对 @{[round(v, 1) for v in u]}")
        计划.append(p)
    # 检测到的单个字母：须是参数表列出的标注字母，且图中还没有同名的真实文字（排除后视镜被认成 A 之类）
    应有 = _应有字母(原页文字)
    已文字字母 = {t.strip()[0] for _, t in 已有 if re.fullmatch(r"[A-Z]\d?", t.strip())}  # 文字层里已有的 A、H1 等
    合格 = []
    for p in 计划:
        if len(p.文字) == 1 and p.文字.isalpha() and ((应有 and p.文字 not in 应有) or p.文字 in 已文字字母):
            结果.跳过.append(f"单个字母 {p.文字} 不在参数表中或图中已有同名文字，判定为误认 @{[round(v, 1) for v in p.字形]}")
            continue
        合格.append(p)
    计划 = 合格
    for it in 斜排:
        p = _斜排字形(page, it, drawings, 字体文件, 中, 结果)
        if p:
            计划.append(p)
    计划 += _补认标注字母(page, drawings, 计划, 结果, 应有)
    if not 计划:
        return 结果

    # 删除字形图形（只删完全被框住的图形，穿过的尺寸线保留）
    删 = dict(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
             text=fitz.PDF_REDACT_TEXT_NONE)
    for p in 计划:
        if not p.字形们:
            page.add_redact_annot(p.字形 + (-0.15, -0.15, 0.15, 0.15))
    page.apply_redactions(**删)
    # 斜排文字的外接框较大，逐个字形删，免得误删框内的别的线。
    # 删除框互相重叠时 MuPDF 会漏删，所以一个一个地删
    for p in 计划:
        for r in p.字形们:
            page.add_redact_annot(r + (-0.15, -0.15, 0.15, 0.15))
            page.apply_redactions(**删)
    # 删净检查：删除框里不应再有图形。新文字盖在残留字形上时像素核验看不出来，所以单独查
    框们 = [r + (-0.15, -0.15, 0.15, 0.15) for p in 计划 for r in (p.字形们 or [p.字形])]
    残 = [d["rect"] for d in page.get_drawings() if any(d["rect"] in b for b in 框们)]
    if 残:
        结果.跳过.append(f"警告：有 {len(残)} 个原字形未删净，新文字可能与原图形重叠，请核对 "
                       f"@{[[round(v, 1) for v in r] for r in 残[:5]]}")

    page.insert_font(fontname=字体名, fontfile=字体文件)
    for p in 计划:
        u, t = p.字形, p.文字
        x0, y0, x1, y1 = _墨迹(字体文件, t)  # 以基线起点为原点、单位 em、y 向下
        if p.角度 is not None:
            o, u0, v0, u1, v1 = p.斜排参数
            fs = (v1 - v0) / (y1 - y0)
            sx = (u1 - u0) / ((x1 - x0) * fs)
            if not 0.5 <= sx <= 1.6:
                sx = 1.0
            a = math.radians(p.角度)
            eu, ev = fitz.Point(math.cos(a), math.sin(a)), fitz.Point(-math.sin(a), math.cos(a))
            bu, bv = (u0 + u1) / 2 - (x0 + x1) / 2 * fs * sx, v1 - y1 * fs  # 基线起点（文字坐标）
            pt = o + eu * bu + ev * bv
            c, s = math.cos(a), math.sin(a)
            m = fitz.Matrix(sx, 0, 0, 1, 0, 0) * fitz.Matrix(c, -s, s, c, 0, 0)
            page.insert_text(pt, t, fontsize=fs, fontname=字体名, color=p.颜色, morph=(pt, m))
            p.字号, p.水平缩放 = fs, sx
            continue
        字高 = u.width if p.竖排 else u.height  # 竖排时字形宽度方向是字高
        字长 = u.height if p.竖排 else u.width
        fs = 字高 / (y1 - y0)
        sx = 字长 / ((x1 - x0) * fs)
        if t == "I" or not 0.5 <= sx <= 1.6:  # 细杠 I 宽度无参考意义；超出范围说明测量异常，不缩放
            sx = 1.0
        if p.竖排:
            # rotate=90：文字自下而上；文字的 x 轴对应页面 -y，y 轴（向下）对应页面 +x
            pt = fitz.Point(u.x1 - y1 * fs, (u.y0 + u.y1) / 2 + (x0 + x1) / 2 * fs * sx)
            m = fitz.Matrix(1, 0, 0, sx, 0, 0)
            page.insert_text(pt, t, fontsize=fs, fontname=字体名, color=p.颜色, rotate=90, morph=(pt, m))
        else:
            pt = fitz.Point((u.x0 + u.x1) / 2 - (x0 + x1) / 2 * fs * sx, u.y1 - y1 * fs)
            m = fitz.Matrix(sx, 0, 0, 1, 0, 0)
            page.insert_text(pt, t, fontsize=fs, fontname=字体名, color=p.颜色, morph=(pt, m))
        p.字号, p.水平缩放 = fs, sx
    结果.替换 = 计划
    return 结果
