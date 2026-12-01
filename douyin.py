"""抖音登录态检测与商品数据采集。

数据来源严格限定为：
1. 分享短链自身的公开元数据（无登录、无风控接口）；
2. 用户已登录浏览器页面自身渲染的 DOM（只读观察）。

不伪造 msToken/X-Bogus，不调用需鉴权的私有接口，不做批量抓取。
"""

import json
import os
import re
import time
from urllib.parse import urlparse, parse_qs, unquote

import requests

from cdp_client import Page, open_tab, close_tab, tabs

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def resolve_short_link(url, timeout=15):
    """解析 v.douyin.com 短链，返回最终 URL 与 goods_detail 公开元数据。"""
    r = requests.head(url, headers=HEADERS, allow_redirects=True, timeout=timeout)
    final_url = r.url
    qs = parse_qs(urlparse(final_url).query)
    goods = None
    if "goods_detail" in qs:
        try:
            goods = json.loads(unquote(qs["goods_detail"][0]))
        except Exception:
            goods = None
    return {
        "short_url": url,
        "final_url": final_url,
        "product_id": qs.get("id", [None])[0],
        "goods_detail": goods,
    }


def check_login():
    """检测抖音网页登录态。依据 login_time 等会话 cookie 与页面可见登录入口。"""
    p = None
    try:
        # 从浏览器全局 cookie 读取，不依赖是否有 douyin.com 标签
        p = Page()
        cookie_names = []
        try:
            cookies = p.cookies()  # 全局 cookie
            cookie_names = [c.get("name", "") for c in cookies
                            if "douyin" in (c.get("domain", "") or "")]
        except Exception:
            pass
        data = p.eval(r"""
        (() => {
          const t = document.body.innerText || '';
          const loginBtns = [...document.querySelectorAll('button,a,span,div')]
            .filter(e => e.children.length === 0 && /^(登录|登陆)$/.test((e.innerText||'').trim()));
          const names = document.cookie.split(';').map(x => x.trim().split('=')[0]);
          return {
            url: location.href,
            visibleLoginButton: loginBtns.length > 0,
            loginText: /登录|登陆/.test(t),
            cookieNames: names,
            hasSessionCookie: names.includes('login_time') || names.some(n => /^(sessionid|sessionid_ss|sid_tt|odin_tt|passport_auth)/.test(n)),
            bodySample: t.slice(0, 120)
          };
        })()
        """)
        if not isinstance(data, dict):
            return {"logged_in": None, "reason": "无法读取页面状态", "raw": data}
        all_names = set(cookie_names) | set(data.get("cookieNames", []))
        has_session = "login_time" in all_names or any(
            re.match(r"^(sessionid|sessionid_ss|sid_tt|odin_tt|passport_auth)", n)
            for n in all_names)
        # 只依据抖音域 cookie 判断；当前页面可能是任意站点，其登录按钮不相关
        logged = has_session
        return {
            "logged_in": logged,
            "reason": "抖音域会话 cookie 判断",
            "cookie_names": [n for n in sorted(all_names)
                             if re.search(r"session|odin|passport|login_time|msToken", n)],
            "visible_login_button": data.get("visibleLoginButton"),
            "url": data.get("url"),
        }
    finally:
        if p:
            p.close()


def open_product_page(final_url, wait=3, timeout=25, product_id=None):
    """在已有浏览器标签中导航到商品页并等待渲染完成。

    经验：用 CDP /json/new 新开的标签会被抖音反爬中间页拦截；复用用户已打开的
    标签（如 douyin.com）执行导航可正常渲染。故这里优先复用已有标签，返回
    (Page, target_id, reused)；reused=True 表示复用了已有标签，调用方不应关闭。
    """
    p = None
    reused = False
    target_id = None
    try:
        p = Page("douyin.com")
        reused = True
        target_id = p.target_id
    except RuntimeError:
        pass
    if p is None:
        # 兜底：若没有抖音标签，尝试任意非抖店后台标签
        for t in tabs():
            if "jinritemai.com/ffa" in (t.get("url") or ""):
                continue
            try:
                p = Page(target_id=t["id"])
                reused = True
                target_id = t["id"]
                break
            except RuntimeError:
                continue
    if p is None:
        t = open_tab(final_url)
        p = Page(ws_url=t["webSocketDebuggerUrl"], target_id=t["id"])
        target_id = t["id"]
        reused = False
        time.sleep(wait)
    else:
        p.navigate(final_url, wait=wait)

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            state = p.eval(r"""(() => {
              const text = document.body.innerText || '';
              return {
                hasTitle: text.includes('商品评价') || text.includes('加入购物车') ||
                          text.includes('去抢购'),
                mainCount: [...document.querySelectorAll('*')].filter(e =>
                  /800-800|resize_q:1080/.test(getComputedStyle(e).backgroundImage||'')).length,
                detailCount: [...document.querySelectorAll('img')].filter(i =>
                  (i.className||'').toString().includes('product-big-img')).length,
                blocked: /扫码|点此进入抖音查看商品信息|请使用抖音APP/.test(text.slice(0,80))
              };
            })()""")
            if isinstance(state, dict) and state.get("hasTitle") and \
                    not state.get("blocked") and \
                    (state.get("mainCount", 0) > 0 or state.get("detailCount", 0) > 0):
                return p, target_id, reused
        except Exception:
            pass
        time.sleep(1)
    return p, target_id, reused


EXTRACT_JS = r"""
(() => {
  const clean = s => (s||'').trim();
  const text = document.body.innerText || '';

  // 标题：优先取与商品主标题一致的 h1/h2/带 title 类的文本，排除导航文案
  const bad = /打开抖音|购物实惠|立即打开|去抖音APP|商品评价|请使用抖音APP扫码|扫码|登录/;
  let title = '';
  for (const sel of ['h1','h2','[class*=title]']) {
    for (const e of document.querySelectorAll(sel)) {
      const s = clean(e.innerText);
      if (s.length >= 8 && s.length <= 100 && !bad.test(s)) { title = s; break; }
    }
    if (title) break;
  }
  if (!title) {
    const line = text.split('\n').map(clean).find(s => s.length >= 8 && s.length <= 100 && !bad.test(s));
    title = line || '';
  }

  // 主图：商品轮播以 background-image 渲染，取 800x800 系列，去重
  const main = [];
  for (const e of document.querySelectorAll('*')) {
    const bg = getComputedStyle(e).backgroundImage || '';
    const m = bg.match(/url\(["']?([^"')]+)["']?\)/);
    if (!m) continue;
    const u = m[1];
    if (u.startsWith('data:')) continue;
    if (!/ecombdimg|byteimg/.test(u)) continue;
    if (!/800-800|resize_q:1080|www800/.test(u)) continue;
    if (!main.includes(u)) main.push(u);
  }

  // 详情图：<img class*=product-big-img>
  const detail = [];
  for (const i of document.querySelectorAll('img')) {
    const src = i.src || '';
    if (!src || src.startsWith('data:') || !/ecombdimg|byteimg/.test(src)) continue;
    if (!(i.className || '').toString().includes('product-big-img')) continue;
    if (!detail.includes(src)) detail.push(src);
  }

  // 页面可见参数区（产地、保质期等）
  const params = {};
  const lines = text.split('\n').map(clean).filter(Boolean);
  for (const key of ['产地与包装','产地','生产企业名称','保质期','贮存条件','产品名称']) {
    const idx = lines.indexOf(key);
    if (idx >= 0 && idx + 1 < lines.length) params[key] = lines[idx+1];
  }

  return {
    url: location.href,
    title, main_images: main, detail_images: detail,
    params, text_sample: text.slice(0, 600)
  };
})()
"""


def extract_from_page(page, stable_checks=3, interval=1.0):
    """从已渲染商品页提取数据，等待图片数量稳定后返回。"""
    prev = None
    data = None
    for _ in range(10):
        data = page.eval(EXTRACT_JS)
        if not isinstance(data, dict) or "__error__" in data:
            time.sleep(interval)
            continue
        sig = (len(data.get("main_images", [])), len(data.get("detail_images", [])),
               data.get("title", ""))
        if sig == prev:
            stable_checks -= 1
            if stable_checks <= 0:
                break
        else:
            stable_checks = 3
        prev = sig
        time.sleep(interval)
    return data


def collect(url, workdir=None, keep_page=False):
    """完整采集流程：解析短链 → 检测登录 → 打开页面 → 提取 → 下载图片。"""
    result = {"input_url": url, "logged_in": None, "images": {}}
    resolved = resolve_short_link(url)
    result.update(resolved)
    result["logged_in"] = check_login()
    if not result["logged_in"].get("logged_in"):
        result["error"] = "抖音未登录或登录态不可确认，请先在浏览器登录抖音网页版"
        return result

    page = None
    target_id = None
    reused = False
    try:
        page, target_id, reused = open_product_page(
            resolved["final_url"], product_id=resolved.get("product_id"))
        data = extract_from_page(page)
        result["page_data"] = data
        if not data or not isinstance(data, dict):
            result["error"] = "页面数据提取失败"
            return result
        if not data.get("main_images") and resolved.get("goods_detail"):
            g = resolved["goods_detail"]
            img = g.get("img") or {}
            urls = img.get("url_list") or []
            if urls:
                data["main_images"] = [urls[0]]
                result["fallback"] = "主图来自分享链公开元数据"
        if workdir:
            result["images"] = download_images(data, workdir)
    finally:
        if page:
            page.close()
            if not reused and not keep_page and target_id:
                close_tab(target_id)
    return result


def _normalize_url(url):
    """把抖音图片 URL 转为可下载的原图/较大尺寸。"""
    url = url.replace("http://", "https://")
    # 尝试提升轮播缩略图尺寸
    url = re.sub(r"~tplv-[^~]*~", "~tplv-5mmsx3fupr-origin-q90.webp~", url)
    return url


def download_images(data, workdir, timeout=20):
    """下载主图与详情图，规范为 JPG。返回本地路径清单。"""
    os.makedirs(workdir, exist_ok=True)
    out = {"main": [], "detail": []}
    for kind, key in [("main", "main_images"), ("detail", "detail_images")]:
        for i, u in enumerate(data.get(key, []) or [], 1):
            try:
                r = requests.get(_normalize_url(u), headers=HEADERS, timeout=timeout)
                if r.status_code != 200 or len(r.content) < 1000:
                    continue
                path = os.path.join(workdir, f"{kind}_{i}.img")
                with open(path, "wb") as f:
                    f.write(r.content)
                out[kind].append(path)
            except Exception:
                continue
    return out
