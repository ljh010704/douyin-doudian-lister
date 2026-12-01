"""CDP 浏览器操作封装：连接已登录 Chrome，提供页面操作、网络观察、文件上传等能力。

依赖：requests, websocket-client
约定：Chrome 以 --remote-debugging-port=9222 启动；本模块只读观察页面，不伪造签名、不绕过风控。
"""

import base64
import json
import os
import time
from urllib.parse import urlparse

import requests
import websocket

BASE = "http://127.0.0.1:9222"


def configure(cdp_base=None):
    """更新 CDP 地址（从 config.json 的 browser.cdp_base 读取）。"""
    global BASE
    if cdp_base:
        BASE = str(cdp_base).rstrip("/")
    return BASE


def is_available():
    try:
        requests.get(f"{BASE}/json/version", timeout=3)
        return True
    except Exception:
        return False


def tabs():
    try:
        return [t for t in requests.get(f"{BASE}/json/list", timeout=5).json()
                if t.get("type") == "page"]
    except Exception:
        return []


def open_tab(url):
    """新开标签页并返回 target 信息。"""
    r = requests.put(f"{BASE}/json/new?{url}", timeout=10)
    r.raise_for_status()
    return r.json()


def close_tab(target_id):
    try:
        requests.get(f"{BASE}/json/close/{target_id}", timeout=5)
    except Exception:
        pass


CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
PROFILE_DIR = os.path.expandvars(r"%USERPROFILE%\chrome-cdp-profile")


def _cdp_port():
    try:
        return urlparse(BASE).port or 9222
    except Exception:
        return 9222


def _spawn_detached(cmd):
    """独立拉起浏览器进程，避免关闭/重启上货助手时连带杀掉 Chrome。"""
    import subprocess
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        detached = getattr(subprocess, "DETACHED_PROCESS", 0)
        new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
        try:
            return subprocess.Popen(cmd, creationflags=detached | new_group | breakaway, **kwargs)
        except OSError:
            return subprocess.Popen(cmd, creationflags=detached | new_group, **kwargs)
    return subprocess.Popen(cmd, start_new_session=True, **kwargs)


def ensure_browser(timeout=40, cdp_base=None):
    """确保调试浏览器在线；不在就独立拉起来。返回是否可用。"""
    if cdp_base:
        configure(cdp_base)
    if is_available():
        return True
    exe = next((p for p in CHROME_PATHS if os.path.exists(p)), None)
    if not exe:
        return False
    port = _cdp_port()
    _spawn_detached([exe, f"--remote-debugging-port={port}", "--disable-gpu",
                     "--restore-last-session",
                     f"--user-data-dir={PROFILE_DIR}", "https://www.douyin.com"])
    for _ in range(timeout):
        time.sleep(1)
        if is_available():
            time.sleep(3)
            return True
    return False


class Page:
    def __init__(self, url_part=None, target_id=None, ws_url=None):
        self._target = None
        if ws_url:
            self.target_id = target_id
            self.url = None
            self.title = None
            self.ws = websocket.create_connection(
                ws_url, timeout=120, max_size=80 * 1024 * 1024)
            self._id = 0
            self._events = []
            self._event_seq = 0
            self._max_events = 500
            return
        ts = tabs()
        if target_id:
            # target 列表可能存在短暂延迟，重试若干次
            for _ in range(10):
                ts = tabs()
                t = next((x for x in ts if x.get("id") == target_id), None)
                if t:
                    break
                time.sleep(0.5)
            else:
                t = None
        elif url_part:
            t = next((x for x in ts if url_part in (x.get("url") or "")), None)
        else:
            t = ts[0] if ts else None
        if not t:
            # 没有任何页面标签：开一个空白页兜底（并发批量时常见）
            try:
                info = open_tab("about:blank")
                time.sleep(1.5)
                tid = info.get("id")
                for _ in range(10):
                    t = next((x for x in tabs() if x.get("id") == tid), None)
                    if t:
                        break
                    time.sleep(0.5)
            except Exception:
                t = None
        if not t:
            raise RuntimeError(f"未找到页面: url_part={url_part}, target_id={target_id}")
        self.target_id = t["id"]
        self.url = t.get("url")
        self.title = t.get("title")
        self.ws = websocket.create_connection(
            t["webSocketDebuggerUrl"], timeout=120, max_size=80 * 1024 * 1024)
        self._id = 0
        self._events = []
        self._event_seq = 0
        self._max_events = 500

    def reconnect(self):
        """页面跳转/WS 失效后重连同一标签页。"""
        try:
            self.ws.close()
        except Exception:
            pass
        t = None
        for _ in range(20):
            t = next((x for x in tabs() if x.get("id") == self.target_id), None)
            if t:
                break
            time.sleep(0.5)
        if not t:
            raise RuntimeError(f"重连失败: target {self.target_id} 已不存在")
        self.url = t.get("url")
        self.title = t.get("title")
        self.ws = websocket.create_connection(
            t["webSocketDebuggerUrl"], timeout=120, max_size=80 * 1024 * 1024)
        self._id = 0
        self._events = []
        self._event_seq = 0

    def _append_event(self, msg):
        self._event_seq += 1
        self._events.append((self._event_seq, msg))
        if len(self._events) > self._max_events:
            self._events = self._events[-self._max_events:]

    def _wait_for_event(self, method_name, after_seq, timeout=10):
        """主动消费 WS 推送直到收到指定事件，避免竞态死等。"""
        for seq, ev in self._events:
            if seq > after_seq and ev.get("method") == method_name:
                return ev
        deadline = time.time() + timeout
        old_timeout = getattr(self.ws, "gettimeout", lambda: 120)()
        try:
            while time.time() < deadline:
                rem = max(0.05, min(0.5, deadline - time.time()))
                if hasattr(self.ws, "settimeout"):
                    self.ws.settimeout(rem)
                try:
                    raw = self.ws.recv()
                except (websocket.WebSocketTimeoutException, TimeoutError):
                    continue
                msg = json.loads(raw)
                if "method" in msg:
                    self._append_event(msg)
                    if msg.get("method") == method_name:
                        return msg
        finally:
            if hasattr(self.ws, "settimeout"):
                try:
                    self.ws.settimeout(old_timeout if old_timeout is not None else 120)
                except Exception:
                    pass
        return None

    def call(self, method, **params):
        try:
            return self._call_once(method, **params)
        except (websocket.WebSocketConnectionClosedException,
                ConnectionResetError, OSError):
            # 页面跳转/刷新会断开 WS：重连后重试一次
            self.reconnect()
            return self._call_once(method, **params)

    def _call_once(self, method, **params):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self._append_event(msg)

    def eval(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                      awaitPromise=True, userGesture=True)
        if "exceptionDetails" in r:
            return {"__error__": str(r["exceptionDetails"])[:500]}
        return r.get("result", {}).get("value")

    def navigate(self, url, wait=3):
        self.call("Page.enable")
        self.call("Page.navigate", url=url)
        time.sleep(wait)

    def cookies(self, url=None):
        """读取 cookie。url 指定时用 Network.getCookies；否则用 Storage.getCookies 读全局。"""
        if url:
            self.call("Network.enable")
            return self.call("Network.getCookies", urls=[url]).get("cookies", [])
        try:
            return self.call("Storage.getCookies").get("cookies", [])
        except Exception:
            self.call("Network.enable")
            return self.call("Network.getCookies").get("cookies", [])

    def enable_network(self):
        self.call("Network.enable")

    def drain_events(self):
        events = [ev for _, ev in self._events]
        self._events = []
        return events

    def screenshot(self, path, beyond=False):
        r = self.call("Page.captureScreenshot", format="png",
                      captureBeyondViewport=beyond, fromSurface=True)
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
        return path

    def upload_files(self, selector_or_index, files):
        """给指定 file input 设置文件。支持 CSS 选择器或 document.querySelectorAll 索引。

        注意：新版 Chrome 对 DOM.setFileInputFiles 增加了文件授权校验——
        渲染进程未被浏览器授权过的文件路径会触发 bad message（reason 123），
        渲染进程被直接杀死（RESULT_CODE_KILLED_BAD_MESSAGE）。
        因此必须先启用 Page.setInterceptFileChooserDialog 并触发 file input
        点击，让浏览器进程完成正规授权后，再对弹出的 backendNodeId 设置文件。
        """
        if isinstance(selector_or_index, int):
            target = f"document.querySelectorAll('input[type=file]')[{selector_or_index}]"
        else:
            sel = json.dumps(selector_or_index)
            target = f"document.querySelector({sel})"

        self.call("Page.enable")
        after_seq = self._event_seq
        self.call("Page.setInterceptFileChooserDialog", enabled=True)
        try:
            clicked = self.eval(
                f"(() => {{ const el = {target};"
                f" if (!el) return 'not-found'; el.click(); return 'ok'; }})()")
            if clicked != "ok":
                raise RuntimeError(f"未找到上传控件: {selector_or_index}")
            ev = self._wait_for_event("Page.fileChooserOpened", after_seq, timeout=10)
            if not ev:
                raise RuntimeError("文件选择器拦截未触发 (Page.fileChooserOpened)")
            backend = ev["params"].get("backendNodeId")
            self.call("DOM.setFileInputFiles", files=files, backendNodeId=backend)
            time.sleep(0.5)
        finally:
            try:
                self.call("Page.setInterceptFileChooserDialog", enabled=False)
            except Exception:
                pass

    def upload_files_by_element(self, js_finder, files):
        """点击任意元素触发文件选择器并上传（用于隐藏 input 的方块式上传区）。
        js_finder: 返回目标元素的 JS 表达式（如 "document.querySelector(...)"）。
        """
        self.call("Page.enable")
        after_seq = self._event_seq
        self.call("Page.setInterceptFileChooserDialog", enabled=True)
        try:
            clicked = self.eval(
                f"(() => {{ const el = {js_finder};"
                f" if (!el) return 'not-found';"
                f" el.scrollIntoView({{block:'center'}}); el.click(); return 'ok'; }})()")
            if clicked != "ok":
                raise RuntimeError("未找到上传元素")
            ev = self._wait_for_event("Page.fileChooserOpened", after_seq, timeout=10)
            if not ev:
                raise RuntimeError("文件选择器拦截未触发")
            backend = ev["params"].get("backendNodeId")
            self.call("DOM.setFileInputFiles", files=files, backendNodeId=backend)
            time.sleep(0.5)
        finally:
            try:
                self.call("Page.setInterceptFileChooserDialog", enabled=False)
            except Exception:
                pass

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
