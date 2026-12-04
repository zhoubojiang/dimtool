"""macOS：用 AppleScript 驱动 Adobe Illustrator，把可编辑 PDF 批量另存为真正的 .ai。

做法：生成一段 ExtendScript（JSX），由 osascript 交给 Illustrator 执行：
打开 PDF → 另存为 .ai（保留 PDF 兼容，便于本工具回读核验）→ 统计可编辑文字对象和字体 → 关闭。
第一次运行时 macOS 会询问“是否允许本程序控制 Adobe Illustrator”，需点“好”。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf as fitz

BUNDLE_ID = "com.adobe.illustrator"


def 可用() -> bool:
    if sys.platform != "darwin":
        return False
    r = subprocess.run(["mdfind", f"kMDItemCFBundleIdentifier == '{BUNDLE_ID}'"], capture_output=True, text=True)
    return bool(r.stdout.strip())


def _js串(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)  # JSON 字符串字面量在 ExtendScript 里同样合法


JSX模板 = r"""#target illustrator
var 任务 = [%(jobs)s];
var 结果路径 = %(out)s;
var 旧 = app.userInteractionLevel;
app.userInteractionLevel = UserInteractionLevel.DONTDISPLAYALERTS;
var 行 = [];
function esc(s) { return String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, " "); }
for (var i = 0; i < 任务.length; i++) {
  var src = 任务[i][0], dst = 任务[i][1];
  try {
    app.preferences.PDFFileOptions.pageToOpen = 1;
    var doc = app.open(new File(src));
    var so = new IllustratorSaveOptions();
    so.pdfCompatible = true;
    so.compressed = true;
    so.embedICCProfile = false;
    so.fontSubsetThreshold = 100.0;
    doc.saveAs(new File(dst), so);
    var n = doc.textFrames.length, 字体 = {}, 列表 = [];
    for (var k = 0; k < n; k++) {
      try { 字体[doc.textFrames[k].textRange.characterAttributes.textFont.name] = 1; } catch (e2) { 字体["?"] = 1; }
    }
    for (var f in 字体) 列表.push('"' + esc(f) + '"');
    doc.close(SaveOptions.DONOTSAVECHANGES);
    行.push('{"src":"' + esc(src) + '","ok":true,"文字对象":' + n + ',"字体":[' + 列表.join(",") + ']}');
  } catch (e) {
    try { app.activeDocument.close(SaveOptions.DONOTSAVECHANGES); } catch (e3) {}
    行.push('{"src":"' + esc(src) + '","ok":false,"错误":"' + esc(e) + '"}');
  }
}
app.userInteractionLevel = 旧;
var fo = new File(结果路径); fo.encoding = "UTF-8"; fo.open("w"); fo.write("[" + 行.join(",") + "]"); fo.close();
"""


def 另存AI(对: list[tuple[str, str]], 超时秒: int = 3600) -> list[dict]:
    """对：[(pdf, ai), ...]。返回每个文件的结果。"""
    tmp = Path(tempfile.mkdtemp(prefix="dimtool_"))
    jsx, out = tmp / "saveas_ai.jsx", tmp / "结果.json"
    jobs = ",".join(f"[{_js串(a)},{_js串(b)}]" for a, b in 对)
    jsx.write_text(JSX模板 % {"jobs": jobs, "out": _js串(str(out))}, encoding="utf-8-sig")
    脚本 = (f'with timeout of {超时秒} seconds\n'
          f'tell application id "{BUNDLE_ID}" to do javascript (POSIX file "{jsx}" as alias)\n'
          f'end timeout')
    r = subprocess.run(["osascript", "-e", 脚本], capture_output=True, text=True)
    if out.exists():
        return json.loads(out.read_text(encoding="utf-8"))
    raise RuntimeError(f"Illustrator 执行失败：{r.stderr.strip() or r.stdout.strip()}")


def 批量另存AI(结果们, 日志=print) -> None:
    from .verify import 核验
    if not 可用():
        日志("未检测到 Adobe Illustrator（或不是 macOS），只输出 PDF/SVG；可在 Illustrator 中直接打开 PDF 另存为 .ai。")
        return
    对, 索引 = [], {}
    for r in 结果们:
        for o in r.输出们:
            ai = str(Path(o.pdf).with_suffix(".ai"))
            对.append((o.pdf, ai))
            索引[o.pdf] = (r, o, ai)
    if not 对:
        return
    日志(f"调用 Illustrator 另存 {len(对)} 个 .ai …")
    for item in 另存AI(对):
        r, o, ai = 索引[item["src"]]
        if not item.get("ok"):
            日志(f"  {Path(ai).name}：失败 {item.get('错误')}")
            o.核验["ai错误"] = item.get("错误")
            continue
        o.ai = ai
        o.核验["ai文字对象"] = item.get("文字对象")
        o.核验["ai字体"] = item.get("字体")
        # 回读 .ai（PDF 兼容内容）与可编辑 PDF 比较；Illustrator 重新生成的内容可能有细微差别，仅作参考
        try:
            新 = fitz.open(o.pdf)[0]
            k = 核验(新, fitz.open(ai, filetype="pdf")[0], _文字框(新))
            o.核验["ai区域外差异像素"] = k.区域外差异像素
        except Exception as e:  # noqa: BLE001
            o.核验["ai回读"] = f"无法回读：{e}"
        日志(f"  {Path(ai).name}：完成，可编辑文字 {item.get('文字对象')} 个，字体 {item.get('字体')}")


class _框:
    def __init__(self, 文字, 字形):
        self.文字, self.字形 = 文字, 字形


def _文字框(page):
    """页面上所有文字的范围（核验时作为文字区域）。"""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for sp in l["spans"]:
                if sp["text"].strip():
                    out.append(_框(sp["text"], fitz.Rect(sp["bbox"])))
    return out
