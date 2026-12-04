"""简单界面：把折页 PDF 或文件夹拖进窗口（或拖到程序图标上），输出到 PDF 同目录的“<文件名>_整车尺寸图”子文件夹。"""
from __future__ import annotations

import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from . import __version__

import logging
import traceback

日志文件 = (Path.home() / "Library" / "Logs" / "整车尺寸图.log") if sys.platform == "darwin" else (Path.home() / "整车尺寸图.log")
日志文件.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(filename=str(日志文件), level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
log = logging.getLogger("dimtool.gui")

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # noqa: BLE001 —— 没有拖放库时仍可用“选择文件”
    TkinterDnD = None
    log.warning("拖放库加载失败：%s", traceback.format_exc())


提示 = "把折页 PDF 或文件夹拖到这里"


class 应用:
    def __init__(self):
        try:
            self.root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()
            self.拖放 = TkinterDnD is not None
        except Exception:  # noqa: BLE001 —— tkdnd 原生库加载失败时退回普通窗口
            log.warning("拖放初始化失败，退回普通窗口：%s", traceback.format_exc())
            self.root, self.拖放 = tk.Tk(), False
        self.root.report_callback_exception = lambda *a: log.error("界面回调出错：%s", "".join(traceback.format_exception(*a)))
        self.root.title("整车尺寸图提取")
        self.root.geometry("760x640")
        self.q: queue.Queue = queue.Queue()
        self.忙 = False
        self.最近输出: list[str] = []
        self._界面()
        if sys.platform == "darwin":
            # 拖到 Dock / Finder 中的程序图标上
            self.root.createcommand("::tk::mac::OpenDocument", lambda *ps: self.开始(list(ps)))
        self.root.after(100, self._取消息)
        threading.Thread(target=self._检查环境, daemon=True).start()
        log.info("界面启动：v%s，Tk %s，拖放%s", __version__, tk.TkVersion, "可用" if self.拖放 else "不可用")

    def _界面(self):
        pad = {"padx": 16, "pady": 6}
        # 拖放区只接收拖放，不响应点击：macOS 上松开鼠标会产生一次点击，绑定点击会多弹出选择窗口
        self.区 = tk.Label(self.root, text=提示, relief="groove", bd=2, height=6, font=("PingFang SC", 16))
        self.区.pack(fill="x", **pad)
        选 = tk.Frame(self.root)
        选.pack(fill="x", padx=16)
        ttk.Button(选, text="选择文件…", command=self._选择).pack(side="left")
        ttk.Button(选, text="选择文件夹…", command=self._选文件夹).pack(side="left", padx=8)
        if self.拖放:
            self.区.drop_target_register(DND_FILES)
            self.区.dnd_bind("<<Drop>>", lambda e: self.开始(self.root.tk.splitlist(e.data)))
        # 不设选项：拖进来就开始。装有 Illustrator 时自动另存 .ai，否则只出 PDF/SVG
        self.要AI = False
        self.环境好 = threading.Event()
        self.格式 = tk.Label(self.root, text="输出格式：检测中…", anchor="w")
        self.格式.pack(fill="x", **pad)
        self.进度 = ttk.Progressbar(self.root, mode="determinate")
        self.进度.pack(fill="x", **pad)
        self.日志 = tk.Text(self.root, height=16, wrap="word", font=("PingFang SC", 13), spacing1=2)
        self.日志.pack(fill="both", expand=True, **pad)
        粗 = ("PingFang SC", 13, "bold")
        self.日志.tag_configure("细节", foreground="#8a8a8e")
        self.日志.tag_configure("文件", font=粗)
        self.日志.tag_configure("标题", font=("PingFang SC", 15, "bold"), spacing1=10)
        self.日志.tag_configure("好", foreground="#1a7f37", font=粗)
        self.日志.tag_configure("坏", foreground="#c62828", font=粗)
        self.日志.tag_configure("提醒", foreground="#b26a00", font=粗)
        self.日志.tag_configure("链接", underline=True)
        底 = tk.Frame(self.root)
        底.pack(fill="x", **pad)
        self.开按钮 = ttk.Button(底, text="打开输出文件夹", command=self._打开输出, state="disabled")
        self.开按钮.pack(side="right")
        tk.Label(底, text=f"v{__version__}", fg="gray").pack(side="left")

    def _检查环境(self):
        log.info("开始检查环境")
        from . import illustrator
        log.info("已导入 illustrator 模块")
        from .fonts import 找字体
        try:
            self.q.put(("log", f"字体：{找字体()}"))
        except FileNotFoundError as e:
            self.q.put(("log", f"⚠ {e}"))
        有 = illustrator.可用()
        self.要AI = 有
        self.q.put(("ai", 有))
        if 有:
            self.q.put(("log", "已检测到 Adobe Illustrator：会自动另存为 .ai（处理时 Illustrator 会自动打开，请勿操作）"))
        else:
            self.q.put(("log", "未检测到 Adobe Illustrator：只输出 PDF/SVG（可在 Illustrator 中打开后另存为 .ai）"))
        self.环境好.set()

    def _选择(self):
        ps = filedialog.askopenfilenames(title="选择折页 PDF", filetypes=[("PDF", "*.pdf")])
        if ps:
            self.开始(list(ps))

    def _选文件夹(self):
        d = filedialog.askdirectory(title="选择包含折页 PDF 的文件夹")
        if d:
            self.开始([d])

    def 开始(self, 路径们):
        log.info("收到文件：%s", list(路径们))
        if self.忙:
            self._写("正在处理，请稍候再拖入。")
            return
        self.忙 = True
        self.开按钮.config(state="disabled")
        self.区.config(text="处理中…")
        self.进度.config(value=0)
        threading.Thread(target=self._工作, args=(路径们,), daemon=True).start()

    def _工作(self, 路径们):
        from .pipeline import 批量处理
        self.环境好.wait(30)  # 刚打开就拖入时，等环境检测（是否有 Illustrator）完成
        try:
            rs = 批量处理(路径们, 生成AI=self.要AI, 日志=lambda s: self.q.put(("log", s)),
                      进度=lambda i, n: self.q.put(("进度", i / n * 100)))
            成 = [r for r in rs if r.成功]
            if rs:
                self.q.put(("汇总", rs))
            else:
                self.q.put(("log", "没有找到 PDF 文件。"))
            self.q.put(("完成", [r.输出目录 for r in 成]))
        except Exception as e:  # noqa: BLE001
            self.q.put(("log", f"出错：{e}"))
            self.q.put(("完成", []))

    def _取消息(self):
        self._轮 = getattr(self, "_轮", 0) + 1
        if self._轮 == 1:
            log.info("消息循环第 %d 轮，队列 %d 条", self._轮, self.q.qsize())
        try:
            while True:
                k, v = self.q.get_nowait()
                if k == "log":
                    self._写(v)
                elif k == "ai":
                    self.格式.config(text="输出格式：.ai + PDF + SVG（已检测到 Illustrator）" if v
                                   else "输出格式：PDF + SVG（未检测到 Illustrator）")
                elif k == "汇总":
                    self._汇总(v)
                elif k == "进度":
                    self.进度.config(value=v)
                elif k == "完成":
                    self.忙 = False
                    self.最近输出 = v
                    self.区.config(text=提示)
                    self.开按钮.config(state="normal" if v else "disabled")
        except queue.Empty:
            pass
        self.root.after(100, self._取消息)

    def _写(self, s, tag=None):
        log.info(s)
        if tag is None:  # 过程信息：文件名加粗，步骤细节淡化
            tag = "文件" if s.startswith("[") else "细节" if s.startswith("  ") else ()
        self.日志.insert("end", s + "\n", tag)
        self.日志.see("end")

    def _汇总(self, rs):
        """处理完后把每份的结果按好坏着色列出；点一行打开该份的核验报告。"""
        行们 = [_结论(r) for r in rs]
        成 = sum(1 for r, (t, _) in zip(rs, 行们) if r.成功 and t != "坏")
        有提醒 = sum(1 for r, (t, _) in zip(rs, 行们) if r.成功 and t == "提醒")
        坏 = sum(1 for t, _ in 行们 if t == "坏")
        无图 = sum(1 for r, (t, _) in zip(rs, 行们) if not r.成功 and t == "提醒")
        self._写("———— 处理结果 ————", "标题")
        概 = f"共 {len(rs)} 份：成功 {成} 份" + (f"（其中 {有提醒} 份有提醒）" if 有提醒 else "")
        if 坏:
            概 += f"，有问题 {坏} 份"
        if 无图:
            概 += f"，未找到尺寸图 {无图} 份"
        self._写(概, "坏" if 坏 else "好")
        for i, (r, (t, 文)) in enumerate(zip(rs, 行们)):
            报告 = Path(r.输出目录) / "核验报告.html" if r.输出目录 else None
            if 报告 and 报告.exists():
                链 = f"报告{id(r)}"
                self._写(文, (t, "链接", 链))
                self.日志.tag_bind(链, "<Button-1>", lambda e, p=str(报告): _打开(p))
                self.日志.tag_bind(链, "<Enter>", lambda e: self.日志.config(cursor="hand2"))
                self.日志.tag_bind(链, "<Leave>", lambda e: self.日志.config(cursor=""))
            else:
                self._写(文, t)
        self._写("点击上面任一行可打开该份的核验报告；输出文件在每份 PDF 旁边的“…_整车尺寸图”文件夹。", "细节")

    def _打开输出(self):
        for d in self.最近输出[:5]:
            if sys.platform == "darwin":
                subprocess.run(["open", d])
            elif sys.platform == "win32":
                import os
                os.startfile(d)  # noqa: S606

    def 运行(self, 初始路径=None):
        if 初始路径:
            self.root.after(500, lambda: self.开始(初始路径))
        self.root.mainloop()


def _结论(r) -> tuple[str, str]:
    """一份 PDF 的结论：(好/坏/提醒, 一行说明)。"""
    名 = Path(r.源文件).name
    if not r.成功:
        if "没有找到整车尺寸图" in r.错误 or "不像整车尺寸图" in r.错误:
            return "提醒", f"!  {名} —— 未找到整车尺寸图，已跳过"
        return "坏", f"✗  {名} —— 出错：{r.错误}"
    未过 = [o.名称 for o in r.输出们 if not o.核验.get("通过")]
    if 未过:
        return "坏", f"✗  {名} —— 核验未通过：{'、'.join(未过)}，请看报告"
    文 = f"✓  {名} —— 第 {r.页码} 页，替换 {len(r.替换)} 处文字，核验通过"
    ai错 = [o.名称 for o in r.输出们 if o.核验.get("ai错误")]
    ai = [o for o in r.输出们 if o.ai]
    if ai错:
        return "坏", 文 + f"；.ai 另存失败：{'、'.join(ai错)}"
    if ai:
        文 += f"，已存 {len(ai)} 个 .ai"
    警 = [x for x in r.跳过 if x.startswith("警告")]
    if 警:
        return "坏", 文 + "；有原字形未删净，请看报告"
    斜 = sum(1 for x in r.跳过 if x.startswith("斜排"))
    if 斜:
        return "提醒", 文 + f"；斜排文字 {斜} 处未转换（保持原样）"
    return "好", 文


def _打开(p: str):
    if sys.platform == "darwin":
        subprocess.run(["open", p])
    elif sys.platform == "win32":
        import os
        os.startfile(p)  # noqa: S606


def main():
    参数 = [a for a in sys.argv[1:] if not a.startswith("-psn_")]  # macOS 旧式启动参数
    应用().运行(参数 or None)


if __name__ == "__main__":
    main()
