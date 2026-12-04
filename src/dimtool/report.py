"""生成每份 PDF 的核验报告（HTML，单文件，图片用相对路径）。"""
from __future__ import annotations

import html
import os
from pathlib import Path


def _rel(p, base: Path) -> str:
    return Path(os.path.relpath(p, base)).as_posix() if p else ""


CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--mute:#6e6e73;--line:#e3e3e6;--ok:#1a7f37;--bad:#c62828;--warn:#9a6700;--card:#f6f6f8}
@media (prefers-color-scheme:dark){:root{--bg:#1c1c1e;--fg:#f2f2f7;--mute:#a1a1a6;--line:#38383a;--ok:#4cc26a;--bad:#ff6b6b;--warn:#e3b341;--card:#2c2c2e}}
body{margin:0;padding:24px 16px;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:1100px;margin:auto}h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
.mute{color:var(--mute)}.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}.warn{color:var(--warn)}
table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{color:var(--mute);font-weight:500}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}
.card{background:var(--card);border-radius:8px;padding:10px}.card img{width:100%;background:#fff;border-radius:4px}
code{font-size:12px}ul{padding-left:20px}
"""


def 写报告(r, path: Path) -> None:
    base = path.parent
    e = html.escape
    h = [f"<!doctype html><html lang='zh'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>整车尺寸图核验报告</title><style>{CSS}</style></head><body><main>",
         f"<h1>整车尺寸图核验报告</h1><div class='mute'>{e(Path(r.源文件).name)} · 用时 {r.用时}s</div>"]
    if not r.成功:
        h.append(f"<p class='bad'>处理失败：{e(r.错误)}</p></main></body></html>")
        path.write_text("".join(h), encoding="utf-8")
        return
    全过 = all(o.核验.get("通过") for o in r.输出们)
    h.append(f"<p>尺寸图所在页：第 {r.页码} 页（{e(r.选页理由)}）。替换为可编辑文字 <b>{len(r.替换)}</b> 处，"
             f"原本就是文字 {len(r.已是文字)} 处。像素核验："
             + ("<span class='ok'>全部通过</span>（文字区域以外差异为 0）" if 全过 else "<span class='bad'>有未通过项</span>")
             + "</p>")
    if r.说明:
        h.append("<ul>" + "".join(f"<li class='warn'>{e(x)}</li>" for x in r.说明) + "</ul>")
    h.append("<h2>输出文件</h2><table><tr><th>图</th><th>文件</th><th>文字区外差异像素</th><th>字形最大偏差</th><th>Illustrator</th></tr>")
    for o in r.输出们:
        k = o.核验
        文件 = " · ".join(f"<a href='{_rel(p, base)}'>{Path(p).suffix[1:].upper()}</a>" for p in (o.ai, o.pdf, o.svg) if p)
        ai = ""
        if o.ai:
            ai = f"可编辑文字 {k.get('ai文字对象')} 个，字体 {e(', '.join(k.get('ai字体') or []))}"
            if "ai区域外差异像素" in k:
                ai += f"；回读文字区外差异 {k['ai区域外差异像素']} 像素（参考）"
        elif k.get("ai错误"):
            ai = f"<span class='bad'>另存失败：{e(k['ai错误'])}</span>"
        else:
            ai = "<span class='mute'>未生成</span>"
        h.append(f"<tr><td>{e(o.名称)}</td><td>{文件}</td>"
                 f"<td class='{'ok' if k.get('通过') else 'bad'}'>{k.get('区域外差异像素')}</td>"
                 f"<td>{k.get('最大偏差pt')} pt</td><td>{ai}</td></tr>")
    h.append("</table><p class='mute'>差异图：淡色为输出图，蓝色为文字区域内的变化（文字替换，属预期），红色为文字区域外的变化（应当没有）。</p><div class='cards'>")
    for o in r.输出们:
        if o.核验.get("差异图"):
            h.append(f"<div class='card'><div>{e(o.名称)}</div><a href='{_rel(o.核验['差异图'], base)}'>"
                     f"<img src='{_rel(o.核验['差异图'], base)}' alt='{e(o.名称)}差异图'></a></div>")
    h.append("</div><h2>替换明细</h2><p class='mute'>对照图左为原图（转曲图形），右为替换后的可编辑文字。</p>"
             "<table><tr><th>文字</th><th>对照</th><th>方向</th><th>来源</th><th>置信度</th><th>字号</th><th>水平缩放</th><th>位置（pt）</th></tr>")
    for x in r.替换:
        图 = f"<img src='{_rel(x['对照图'], base)}' style='max-height:60px;max-width:260px;background:#fff'>" if x.get("对照图") else ""
        h.append(f"<tr><td><b>{e(x['文字'])}</b></td><td>{图}</td><td>{x['方向']}</td><td>{e(x['来源'])}</td><td>{x['置信度']}</td>"
                 f"<td>{x['字号']}</td><td>{x['水平缩放']}</td><td><code>{x['位置']}</code></td></tr>")
    h.append("</table>")
    if r.已是文字:
        h.append(f"<h2>原本就是可编辑文字（未改动）</h2><p>{e('、'.join(r.已是文字))}</p>")
    if r.跳过:
        h.append("<h2>未替换 / 需人工核对</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in r.跳过) + "</ul>")
    h.append("<p class='mute'>说明：识别不到的转曲文字保持原样（仍是图形，不影响外观），请在 Illustrator 中人工核对上表“需人工核对”项。</p>")
    h.append("</main></body></html>")
    path.write_text("".join(h), encoding="utf-8")
