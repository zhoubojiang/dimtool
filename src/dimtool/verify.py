"""像素核验：文字化前后各渲染一次逐像素比较。

- 文字区域（被替换字形的范围外扩 MARGIN）以外：差异像素必须为 0，否则说明误删了图形。
- 文字区域内：比较原字形与新文字的墨迹范围，给出四边最大偏差（pt）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pymupdf as fitz

DPI = 300
MARGIN = 0.6  # pt：字形范围外扩，容纳抗锯齿


@dataclass
class 单项偏差:
    文字: str
    偏差pt: float | None  # None：区域内找不到墨迹
    范围: fitz.Rect


@dataclass
class 核验结果:
    区域外差异像素: int
    区域内差异像素: int
    总像素: int
    偏差们: list[单项偏差] = field(default_factory=list)
    差异图: str | None = None

    @property
    def 通过(self) -> bool:
        return self.区域外差异像素 == 0

    @property
    def 最大偏差(self) -> float:
        v = [d.偏差pt for d in self.偏差们 if d.偏差pt is not None]
        return max(v) if v else 0.0


def _渲染(page: fitz.Page, dpi=DPI) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, alpha=False, colorspace=fitz.csRGB)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)


def _墨迹框(img: np.ndarray):
    g = img.astype(np.int16).mean(axis=2)
    边 = np.concatenate([g[0], g[-1], g[:, 0], g[:, -1]])
    背景 = np.median(边)
    ink = np.abs(g - 背景) > 60
    ys, xs = np.nonzero(ink)
    if len(xs) == 0:
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def 核验(原: fitz.Page, 新: fitz.Page, 替换: list, 差异图路径=None, dpi=DPI) -> 核验结果:
    a, b = _渲染(原, dpi), _渲染(新, dpi)
    if a.shape != b.shape:
        raise ValueError(f"页面尺寸不一致：{a.shape} vs {b.shape}")
    s = dpi / 72
    diff = np.any(a != b, axis=2)
    mask = np.zeros(diff.shape, bool)
    偏差们 = []
    for p in 替换:
        if getattr(p, "角度", None) is not None:
            # 斜排文字：文字区为沿文字方向的斜矩形，外接框里穿过的尺寸线不算文字区
            import cv2
            from .textify import 斜排框
            o, u0, v0, u1, v1 = p.斜排参数
            角 = 斜排框(o, p.角度, u0, v0, u1, v1, MARGIN)
            poly = np.array([[q.x * s, q.y * s] for q in 角], np.float32)
            局 = np.zeros(diff.shape, np.uint8)
            cv2.fillPoly(局, [np.round(poly).astype(np.int32)], 1)
            局 = cv2.dilate(局, np.ones((3, 3), np.uint8)) > 0
            mask |= 局
            ys, xs = np.nonzero(局)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            白 = ~局[y0:y1, x0:x1]
            aa, bb = a[y0:y1, x0:x1].copy(), b[y0:y1, x0:x1].copy()
            aa[白], bb[白] = 255, 255
            ka, kb = _墨迹框(aa), _墨迹框(bb)
        else:
            r = p.字形 + (-MARGIN, -MARGIN, MARGIN, MARGIN)
            x0, y0 = max(int(r.x0 * s), 0), max(int(r.y0 * s), 0)
            x1, y1 = min(int(np.ceil(r.x1 * s)), diff.shape[1]), min(int(np.ceil(r.y1 * s)), diff.shape[0])
            mask[y0:y1, x0:x1] = True
            ka, kb = _墨迹框(a[y0:y1, x0:x1]), _墨迹框(b[y0:y1, x0:x1])
        if ka is None or kb is None:
            偏差们.append(单项偏差(p.文字, None, p.字形))
        else:
            偏差们.append(单项偏差(p.文字, max(abs(u - v) for u, v in zip(ka, kb)) / s, p.字形))
    外 = int(np.count_nonzero(diff & ~mask))
    内 = int(np.count_nonzero(diff & mask))
    res = 核验结果(外, 内, int(diff.size), 偏差们)
    if 差异图路径:
        # 淡化的新图 + 文字区域内差异标蓝 + 区域外差异标红（应当没有）
        g = (b.astype(np.float32) * 0.35 + 255 * 0.65).astype(np.uint8)
        g[diff & mask] = (40, 110, 255)
        g[diff & ~mask] = (255, 0, 0)
        if 外:  # 红点太小看不见：膨胀一下
            import cv2
            red = cv2.dilate((diff & ~mask).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
            g[red] = (255, 0, 0)
        pix = fitz.Pixmap(fitz.csRGB, g.shape[1], g.shape[0], g.tobytes(), False)
        pix.save(str(差异图路径))
        res.差异图 = str(差异图路径)
    return res


def 对照图(原: fitz.Page, 新: fitz.Page, rect: fitz.Rect, path, 边距: float = 4, 放大: float = 8) -> str:
    """同一位置替换前（左）、替换后（右）的截图并排，供人工核对。"""
    clip = (rect + (-边距, -边距, 边距, 边距)) & 原.rect
    m = fitz.Matrix(放大, 放大)
    a = 原.get_pixmap(matrix=m, clip=clip, alpha=False, colorspace=fitz.csRGB)
    b = 新.get_pixmap(matrix=m, clip=clip, alpha=False, colorspace=fitz.csRGB)
    A = np.frombuffer(a.samples, np.uint8).reshape(a.h, a.w, 3)
    B = np.frombuffer(b.samples, np.uint8).reshape(b.h, b.w, 3)
    h = min(A.shape[0], B.shape[0])
    sep = np.full((h, 6, 3), 200, np.uint8)
    img = np.ascontiguousarray(np.concatenate([A[:h], sep, B[:h]], axis=1))
    pix = fitz.Pixmap(fitz.csRGB, img.shape[1], img.shape[0], img.tobytes(), False)
    pix.save(str(path))
    return str(path)
