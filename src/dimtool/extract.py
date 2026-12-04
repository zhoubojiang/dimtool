"""把页面上的一块区域裁成单独的一页：删除批注、区域外的文字和图形，页面尺寸贴合图形范围。"""
from __future__ import annotations

import pymupdf as fitz

PAD = 6  # 图形四周留白（pt）


def 裁出(src: fitz.Document, pno: int, rect: fitz.Rect, pad: float = PAD) -> tuple[fitz.Document, fitz.Rect]:
    """返回 (单页文档, 裁剪框)。裁剪框是原页面坐标；新页面坐标 = 原坐标 - 裁剪框左上角。"""
    doc = fitz.open()
    doc.insert_pdf(src, from_page=pno, to_page=pno)
    page = doc[0]
    for a in list(page.annots()):
        page.delete_annot(a)
    W, H = page.rect.width, page.rect.height
    box = fitz.Rect(rect.x0 - pad, rect.y0 - pad, rect.x1 + pad, rect.y1 + pad) & page.rect
    # 不与范围相交的文字块整块删除（参数表、页眉等）
    for b in page.get_text("dict")["blocks"]:
        r = fitz.Rect(b["bbox"])
        if not r.intersects(rect):
            page.add_redact_annot(r)
    # 范围外四条边带：完全落在其中的矢量图形一并删除（不只是裁剪隐藏）
    for strip in (fitz.Rect(0, 0, W, box.y0), fitz.Rect(0, box.y1, W, H),
                  fitz.Rect(0, box.y0, box.x0, box.y1), fitz.Rect(box.x1, box.y0, W, box.y1)):
        if not strip.is_empty:
            page.add_redact_annot(strip)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)
    # MediaBox 用 PDF 坐标（y 轴向上），需要换算；同时清掉 CropBox 等，使 Illustrator 画板正好贴合
    mb = page.mediabox
    page.set_mediabox(fitz.Rect(mb.x0 + box.x0, mb.y1 - box.y1, mb.x0 + box.x1, mb.y1 - box.y0))
    return doc, box


def 保存(doc: fitz.Document, path) -> None:
    doc.save(str(path), garbage=3, deflate=True)


def 存SVG(page: fitz.Page, path, 字体名: str = "ArialNarrow") -> None:
    """文字保留为 <text>；font-family 改成 Illustrator / 浏览器认识的家族名。"""
    svg = page.get_svg_image(text_as_path=False)
    svg = svg.replace(f"font-family=\"{字体名}\"", "font-family=\"Arial Narrow\"")
    svg = svg.replace(f"font-family:{字体名}", "font-family:'Arial Narrow'")
    from pathlib import Path
    Path(path).write_text(svg, encoding="utf-8")
