"""上货助手 —— 抖音商品链接批量填到抖店发布页（不发布）。

用法：一行一个抖音分享链接，点「开始上货」，最多 5 个商品并行。
每个商品独立标签页：采集 → 开新发布页 → 上传图片 → 生成表单 → 填字段。
硬约束：永不填价格、永不点击「发布商品」。
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback

BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
os.chdir(BASE_DIR)
sys.path.insert(0, BASE_DIR)

# 打包成 windowed exe 后 stdout/stderr 为 None，兜底避免 print 崩溃
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import tkinter as tk
from tkinter import messagebox, ttk

import cdp_client
import doudian
import douyin

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
PROFILE_DIR = os.path.expandvars(r"%USERPROFILE%\chrome-cdp-profile")
MAX_PARALLEL = 2


def find_browser():
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


class QueueWriter:
    """把 print 输出转发到 GUI 日志区。"""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("log", s))

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self._build_ui()
        self.root.after(120, self._poll)

    # ---------- UI ----------
    def _build_ui(self):
        self.root.title(f"上货助手 · 抖音 → 抖店（不发布，最多 {MAX_PARALLEL} 个并行）")
        self.root.geometry("840x660")
        self.root.minsize(720, 560)
        try:
            ttk.Style().theme_use("vista")
        except Exception:
            pass

        top = ttk.Frame(self.root, padding=(14, 12, 14, 6))
        top.pack(fill="x")
        ttk.Label(top, text=f"抖音商品分享链接（一行一个，最多同时 {MAX_PARALLEL} 个）",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")

        self.url_text = tk.Text(top, height=4, font=("Consolas", 10), wrap="none",
                                relief="solid", borderwidth=1)
        self.url_text.pack(fill="x", pady=(5, 8))

        row = ttk.Frame(top)
        row.pack(fill="x")
        self.btn = ttk.Button(row, text="开始上货", command=self.start)
        self.btn.pack(side="left", ipadx=22, ipady=5)
        ttk.Button(row, text="清空", command=lambda: self.url_text.delete("1.0", "end")).pack(
            side="left", padx=(8, 0))
        ttk.Button(row, text="续填已开页面", command=self.resume).pack(side="left", padx=(8, 0))

        self.skip_ai = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="跳过 AI 解析（加速）",
                        variable=self.skip_ai).pack(side="left", padx=(16, 0))

        self.with_video = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="顺带生成主图视频",
                        variable=self.with_video).pack(side="left", padx=(10, 0))

        self.status_var = tk.StringVar(value="就绪。粘贴链接（每行一个）后点「开始上货」。")
        ttk.Label(self.root, textvariable=self.status_var, font=("Microsoft YaHei UI", 9),
                  foreground="#1a4d8f", padding=(14, 2)).pack(anchor="w")

        box = ttk.Frame(self.root, padding=(14, 4, 14, 10))
        box.pack(fill="both", expand=True)
        self.text = tk.Text(box, wrap="word", font=("Consolas", 9), bg="#fbfbfb",
                            relief="solid", borderwidth=1, state="disabled")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        ttk.Label(self.root,
                  text="只填非价格字段，停在发布前。勾选「跳过 AI 解析」可加快出表单，但商品规格/类目属性会空着，需手工补。\n"
                       "勾选「顺带生成主图视频」会在每个商品的 prepared 目录里多出一个 main_video.mp4（约 10 秒，需手工上传到主图视频位）。",
                  font=("Microsoft YaHei UI", 8), foreground="#666",
                  padding=(14, 0, 14, 10)).pack(anchor="w")

    # ---------- log ----------
    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._append(payload)
                elif kind == "status":
                    self.status_var.set(payload)
                elif kind == "done":
                    self._set_busy(False)
                    if payload:
                        messagebox.showinfo("完成", payload)
                elif kind == "error":
                    self._set_busy(False)
                    messagebox.showerror("出错", payload)
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _append(self, s):
        self.text.configure(state="normal")
        self.text.insert("end", s)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _set_busy(self, busy):
        self.busy = busy
        self.btn.configure(state="disabled" if busy else "normal",
                           text="正在上货…" if busy else "开始上货")

    def log(self, msg):
        self.q.put(("log", msg + "\n"))

    def _status(self, s):
        self.q.put(("status", s))

    # ---------- flow ----------
    def start(self):
        if self.busy:
            return
        links = [l.strip() for l in self.url_text.get("1.0", "end").splitlines() if l.strip()]
        if not links:
            messagebox.showwarning("缺少链接", "请先粘贴至少一个抖音商品分享链接（每行一个）。")
            return
        bad = [l for l in links if "douyin.com" not in l and "iesdouyin" not in l]
        if bad and not messagebox.askyesno(
                "确认链接", f"有 {len(bad)} 个链接看起来不是抖音商品链接，仍然继续？"):
            return
        if len(links) > 20 and not messagebox.askyesno(
                "数量较多", f"共 {len(links)} 个商品，确认全部处理？"):
            return
        skip_ai = bool(self.skip_ai.get())
        with_video = bool(self.with_video.get())
        self._set_busy(True)
        self._append("\n" + "=" * 64 + "\n")
        threading.Thread(target=self._batch, args=(links, skip_ai, with_video), daemon=True).start()

    def resume(self):
        """给已打开的发布页补填（人工选好标品/表单已生成后用）。"""
        if self.busy:
            return
        self._set_busy(True)
        self._append(chr(10) + "=" * 64 + chr(10))
        threading.Thread(target=self._resume_worker, daemon=True).start()

    def _resume_worker(self):
        old_stdout, old_stderr = sys.stdout, sys.stderr
        writer = QueueWriter(self.q)
        sys.stdout = sys.stderr = writer
        try:
            with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            self._status("续填中…")
            rows = doudian.resume_tabs(cfg)
            lines = [f"续填完成：{sum(1 for r in rows if r.get('state')=='form' and not r.get('error'))} / {len(rows)}"]
            for r in rows:
                lines.append(f"  #{r['tab']} {r.get('state','')} 待完善 {r.get('todo',0)} {r.get('error','')}")
            self.q.put(("done", chr(10).join(lines)))
        except Exception:
            tb = traceback.format_exc()
            self.log(tb)
            self.q.put(("error", "续填失败：" + tb.strip().splitlines()[-1]))
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr

    def _batch(self, links, skip_ai=False, with_video=False):
        old_stdout, old_stderr = sys.stdout, sys.stderr
        writer = QueueWriter(self.q)
        sys.stdout = sys.stderr = writer
        try:
            with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            cdp_base = (cfg.get("browser") or {}).get("cdp_base")
            if cdp_base:
                cdp_client.configure(cdp_base)
            self._status("准备浏览器…")
            self._ensure_browser(cdp_base=cdp_base)
            self._check_login()

            self.log(f"[批量] 共 {len(links)} 个商品，最多 {MAX_PARALLEL} 个并行")
            sem = threading.Semaphore(MAX_PARALLEL)
            collect_lock = threading.Lock()
            results = []
            lock = threading.Lock()

            def worker(idx, link):
                with sem:
                    self._one(idx, link, cfg, collect_lock, results, lock, skip_ai, with_video)
            threads = [threading.Thread(target=worker, args=(i, l), daemon=True)
                       for i, l in enumerate(links, 1)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            ok = [r for r in results if r.get("status") == "ok"]
            skipped = [r for r in results if r.get("status") == "skip"]
            failed = [r for r in results if r.get("status") == "error"]
            lines = [f"完成 {len(ok)} / 跳过 {len(skipped)} / 失败 {len(failed)}"]
            for r in sorted(results, key=lambda x: x["idx"]):
                lines.append(f"  #{r['idx']} {r['status']}：{r.get('msg', '')[:70]}")
            lines.append("")
            lines.append("到对应浏览器标签核对价格/营养成份后手动发布。")
            self._status(f"批量结束：成功 {len(ok)}，跳过 {len(skipped)}，失败 {len(failed)}")
            self.q.put(("done", "\n".join(lines)))
        except Exception:
            tb = traceback.format_exc()
            self.log(tb)
            self.q.put(("error", "批量执行失败，详见日志。\n\n" + tb.strip().splitlines()[-1]))
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr

    def _one(self, idx, link, cfg, collect_lock, results, lock, skip_ai=False, with_video=False):
        tag = f"[商品{idx}]"
        rec = {"idx": idx, "link": link, "status": "error", "msg": ""}
        page = None
        try:
            self.log(f"{tag} 采集: {link}")
            run_dir = os.path.join(BASE_DIR, cfg.get("workdir", "runs"),
                                   time.strftime("%Y%m%d_%H%M%S") + f"_{idx}")
            os.makedirs(run_dir, exist_ok=True)
            # 采集串行，避免多个抖音标签互相干扰
            with collect_lock:
                collected = douyin.collect(link, workdir=os.path.join(run_dir, "images"))
            if not (collected.get("logged_in") or {}).get("logged_in"):
                raise RuntimeError("采集失败：抖音未登录或链接无效")
            d = collected.get("page_data") or {}
            self.log(f"{tag} 标题: {d.get('title')}")
            with open(os.path.join(run_dir, "collected.json"), "w", encoding="utf-8") as f:
                json.dump(collected, f, ensure_ascii=False, indent=2)

            self.log(f"{tag} 开新标签页填表…")
            page = doudian.open_create_tab(cfg)
            result = doudian.run_fill(cfg, collected,
                                      os.path.join(run_dir, "prepared"), page=page,
                                      skip_ai_parse=skip_ai, with_video=with_video)
            result["product_id"] = collected.get("product_id")
            with open(os.path.join(run_dir, "fill_result.json"), "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            rec["status"] = "ok"
            rec["msg"] = "待完善: " + ("、".join(result.get("todo_items") or []) or "无")
            vid = result.get("video") or {}
            if vid.get("path"):
                rec["msg"] += f"｜视频 {vid['seconds']}s"
                self.log(f"{tag} 主图视频: {vid['path']}")
            elif vid.get("error"):
                self.log(f"{tag} 主图视频未生成: {vid['error']}")
            self.log(f"{tag} 完成，停在发布前")
        except doudian.SkipProduct as e:
            rec["status"] = "skip"
            rec["msg"] = f"跳过：{e.reason}"
            self.log(f"{tag} 跳过：{e.reason}")
        except Exception as e:
            rec["status"] = "error"
            rec["msg"] = str(e)[:120]
            self.log(f"{tag} 失败：{str(e)[:200]}")
            self.log(traceback.format_exc()[-800:])
        finally:
            if page is not None:
                page.close()
            with lock:
                results.append(rec)

    def _ensure_browser(self, cdp_base=None):
        if cdp_base:
            cdp_client.configure(cdp_base)
        if cdp_client.is_available():
            self.log("[环境] 调试浏览器已在运行")
            return
        exe = find_browser()
        if not exe:
            raise RuntimeError("没找到 Chrome 或 Edge，请先安装 Chrome。")
        self.log(f"[环境] 独立启动浏览器: {exe}")
        if cdp_client.ensure_browser(timeout=40, cdp_base=cdp_base):
            self.log("[环境] 浏览器已就绪")
            return
        raise RuntimeError("浏览器启动超时，请双击 start_chrome_debug.bat 后重试。")

    def _check_login(self):
        self._status("检查抖音登录态…")
        info = douyin.check_login()
        logged = bool(info.get("logged_in")) if isinstance(info, dict) else False
        if not logged:
            raise RuntimeError("抖音未登录。\n\n请在浏览器里登录 douyin.com 和抖店后台"
                               "（fxg.jinritemai.com），再重新点「开始上货」。")
        self.log("[登录] 抖音已登录")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
