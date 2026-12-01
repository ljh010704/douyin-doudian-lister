"""抖店商品发布页自动填写。

硬性约束：绝不点击「发布商品」「保存草稿」等提交按钮；价格字段一律留空；
脚本只填非价格信息，最终核对与发布由用户手动完成。
"""

import datetime as dt
import json
import os
import random
import re
import time

import websocket

import cdp_client
from cdp_client import Page, tabs


def _apply_browser_cfg(cfg):
    """同步 config.json 里的 browser.cdp_base，并返回 create_url。"""
    bcfg = (cfg or {}).get("browser") or {}
    if bcfg.get("cdp_base"):
        cdp_client.configure(bcfg["cdp_base"])
    return bcfg.get("create_url") or CREATE_URL


def safe_eval(page, expr, retries=2):
    """页面跳转/WS 超时容错执行：超时或重连后 __al 丢失时自动重注入并重试，最终失败返回 None。"""
    for i in range(retries + 1):
        try:
            res = page.eval(expr)
            if isinstance(res, dict) and "__error__" in res and i < retries:
                err = str(res.get("__error__", ""))
                if "__al" in err or "Cannot read properties of undefined" in err:
                    page.eval(JS_HELPERS)
                    continue
            return res
        except Exception:
            if i >= retries:
                return None
            time.sleep(2)
            try:
                page.reconnect()
                page.eval(JS_HELPERS)
            except Exception:
                return None


def _clear_focused_input(page):
    """清空当前已聚焦输入框的内容（Ctrl+A + Backspace），避免与已有文本拼接。"""
    try:
        page.call("Input.dispatchKeyEvent", type="keyDown", key="a", code="KeyA",
                  windowsVirtualKeyCode=65, modifiers=2)
        page.call("Input.dispatchKeyEvent", type="keyUp", key="a", code="KeyA",
                  windowsVirtualKeyCode=65, modifiers=2)
        page.call("Input.dispatchKeyEvent", type="keyDown", key="Backspace", code="Backspace",
                  windowsVirtualKeyCode=8)
        page.call("Input.dispatchKeyEvent", type="keyUp", key="Backspace", code="Backspace",
                  windowsVirtualKeyCode=8)
    except Exception:
        pass


CREATE_URL = "https://fxg.jinritemai.com/ffa/g/create?version=old"


class SkipProduct(Exception):
    """该商品按规则跳过（如类目品牌必填），不填、不发布、不留草稿。"""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


BRAND_STATE_JS = r"""
(() => {
  // 品牌表单项：含「品牌」文本、带 * 或 required 的容器，内部有 ecom-g-select
  const items = [...document.querySelectorAll('[class*=zform-item], [class*=form-item], [class*=categoryPropertiesItem]')]
    .filter(x => {
      const t = (x.innerText || '');
      return t.includes('品牌') && x.querySelector('[class*=ecom-g-select], .ant-select, select');
    });
  // 优先选文本最精简、且带 * 的那一项
  const item = items.find(x => /^\s*\*/.test((x.innerText || '').trim())) || items[0];
  if (!item) return JSON.stringify({found: false});
  const sel = item.querySelector('[class*=ecom-g-select], .ant-select, select');
  const cur = sel ? (sel.querySelector('[class*=selection-item]') || {}).innerText || '' : '';
  const txt = (item.innerText || '').trim();
  const required = /^\s*\*/.test(txt) || /required|has-error|is-error/.test((item.className || '').toString())
                   || txt.includes('该项为必填');
  return JSON.stringify({found: true, current: (cur || '').trim(), required, text: txt.replace(/\n/g,'|').slice(0,80)});
})()"""


def _brand_state(page):
    raw = safe_eval(page, BRAND_STATE_JS)
    try:
        return json.loads(raw) if isinstance(raw, str) else {}
    except Exception:
        return {}


def _pick_brand_none(page):
    """用键盘方式把品牌选成「无品牌」：点开 → 输入过滤 → 回车。返回选后当前值。"""
    ready = safe_eval(page, r"""
    (() => {
      const items = [...document.querySelectorAll('[class*=categoryPropertiesItem], [class*=zform-item], [class*=form-item]')]
        .filter(x => (x.innerText||'').includes('品牌') && x.querySelector('[class*=ecom-g-select]'));
      const item = items.find(x => /^\s*\*/.test((x.innerText||'').trim())) || items[0];
      if (!item) return 'no-item';
      window.__bsel = item.querySelector('[class*=ecom-g-select]');
      return 'ok';
    })()""")
    if ready != "ok":
        return ""

    mouse_click(page, 'window.__bsel.querySelector("[class*=selector]") || window.__bsel')
    time.sleep(1.2)
    for ch in "无品牌":
        page.call("Input.dispatchKeyEvent", type="char", text=ch)
        time.sleep(0.1)
    time.sleep(1.5)
    page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter",
              code="Enter", windowsVirtualKeyCode=13)
    page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter",
              code="Enter", windowsVirtualKeyCode=13)
    time.sleep(1.5)
    st = _brand_state(page)
    return st.get("current", "")


def ensure_brand(page):
    """品牌处理规则（用户要求）：
    1. 当前不是「无品牌」→ 强制切换成「无品牌」（平台自动匹配的品牌也换掉）
    2. 选不到「无品牌」且品牌必填 → 跳过该商品
    3. 选不到且非必填 → 保留原值
    """
    st = _brand_state(page)
    if not st.get("found"):
        safe_eval(page, r"""
        (() => {
          const t = [...document.querySelectorAll('[role=tab], [class*=tab]')]
            .find(x => (x.innerText||'').trim() === '基础信息');
          if (t) t.click();
        })()""")
        time.sleep(2)
        st = _brand_state(page)
    if not st.get("found"):
        return "not-required", "无品牌字段"

    cur = (st.get("current") or "").strip()
    if "无品牌" in cur:
        return "not-required", f"品牌已是无品牌"

    print(f"[品牌] 当前品牌「{cur or '空'}」，切换为「无品牌」…", flush=True)
    new_val = _pick_brand_none(page)
    if new_val and "无品牌" in new_val:
        print(f"[品牌] 已切换: {new_val}", flush=True)
        return "selected", "无品牌"

    if st.get("required"):
        print("[品牌] 无法选到「无品牌」，按规则跳过该商品", flush=True)
        return "skip", "品牌必填且无法选「无品牌」"
    return "not-required", f"无「无品牌」选项，保留: {cur}"


def _abort_skip(page, reason, result):
    """跳过该商品：清空页面状态（不保存草稿）后抛出 SkipProduct。"""
    print(f"[跳过] {reason}，不填该商品", flush=True)
    try:
        # 刷新页面丢弃半填状态（未点保存草稿，不会产生草稿）
        page.navigate("about:blank", wait=1)
    except Exception:
        pass
    try:
        page.close()
    except Exception:
        pass
    if result is not None:
        result["skipped"] = True
        result["skip_reason"] = reason
    raise SkipProduct(reason)

# 通用 JS 工具：设置受控输入值、读取 label 对应控件、下拉选择
JS_HELPERS = r"""
window.__al = {
  setVal(el, v) {
    if (!el) return null;
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, String(v));
    el.dispatchEvent(new Event('input', {bubbles:true}));
    el.dispatchEvent(new Event('change', {bubbles:true}));
    el.blur();
    return el.value;
  },
  byLabel(label, kind) {
    const les = [...document.querySelectorAll('span,div,label')].filter(
      e => e.children.length === 0 && (e.textContent||'').trim() === label);
    for (const le of les) {
      let cur = le;
      for (let i = 0; i < 8 && cur; i++) {
        const found = kind === 'select'
          ? [...cur.querySelectorAll('.ecom-g-select')]
          : [...cur.querySelectorAll('input,textarea')].filter(
              x => (x.className||'').toString().includes('ecom-g-input'));
        if (found.length) return found[0];
        cur = cur.parentElement;
      }
    }
    return null;
  },
  setText(label, v) {
    const el = this.byLabel(label, 'input');
    return this.setVal(el, v) ? {label, ok:true} : {label, ok:false};
  },
  openSelect(label) {
    const sel = this.byLabel(label, 'select');
    if (!sel) return 'NO_SELECT';
    const target = sel.querySelector('.ecom-g-select-selector') || sel;
    if (target.innerText.trim() !== '请选择' && target.innerText.trim()) {
      return 'ALREADY:' + target.innerText.trim().slice(0,40);
    }
    target.dispatchEvent(new MouseEvent('mousedown', {bubbles:true}));
    target.click();
    return 'OPENED';
  },
  selectValue(label, value) {
    const d = [...document.querySelectorAll('.ecom-g-select-dropdown')].find(
      e => e.className.includes('auto-dropdown-id-' + label) && e.offsetParent !== null);
    if (!d) return 'NO_DROPDOWN';
    const o = [...d.querySelectorAll('.ecom-g-select-item-option')].find(
      x => (x.innerText||'').trim() === value);
    if (!o) return 'NO_OPTION:' + [...d.querySelectorAll('.ecom-g-select-item-option')]
      .slice(0,30).map(x => x.innerText.trim()).join('|');
    o.click();
    return 'SELECTED';
  },
  selectValueDirect(label, value) {
    const r = this.openSelect(label);
    if (r !== 'OPENED') return r;
    return new Promise(res => setTimeout(() => res(this.selectValue(label, value)), 500));
  },
  getSelect(label) {
    const sel = this.byLabel(label, 'select');
    return sel ? sel.innerText.trim().slice(0,80) : null;
  },
  checkText() {
    const e = [...document.querySelectorAll('*')].filter(
      x => (x.innerText||'').trim() === '填写检查' && x.children.length <= 1).pop();
    if (e) { e.click(); return true; }
    return false;
  },
  bodyText() { return document.body.innerText || ''; }
};
return 'OK';
"""


def get_page(cfg=None):
    """定位抖店发布页标签；没有就自动开一个。"""
    from cdp_client import open_tab
    create_url = _apply_browser_cfg(cfg)
    for part in ["ffa/g/create?version=old", "ffa/g/create", "morder/product/create"]:
        try:
            return Page(part)
        except RuntimeError:
            continue
    print("[填表] 未找到发布页标签，自动打开发布页…", flush=True)
    open_tab(create_url)
    time.sleep(10)
    for part in ["ffa/g/create", "morder/product/create"]:
        try:
            return Page(part)
        except RuntimeError:
            continue
    raise RuntimeError("未能打开发布页，请检查抖店登录状态")


def init(page):
    return page.eval(JS_HELPERS)


def norm_title(title, cfg):
    prefix = cfg.get("title_prefix_to_strip", "")
    if prefix and title.startswith(prefix):
        title = title[len(prefix):]
    return title.strip()


SHORT_SUFFIX = [
    (("罐头",), "开罐即食"),
    (("菌", "菇", "木耳", "干货"), "干货煲汤食材"),
    (("坚果", "果仁", "腰果", "巴旦木"), "每日坚果零食"),
    (("茶",), "茶叶"),
    (("面", "粉", "速食", "火锅"), "方便速食"),
    (("糖", "果冻", "蜜饯"), "糖果零食"),
    (("米", "粮", "油"), "粮油干货"),
    (("海鲜", "鱼", "虾", "蟹"), "海鲜水产"),
    (("肉", "禽", "蛋"), "肉禽蛋品"),
]


def gen_short_title(cfg, collected_title, category_leaf=None):
    """导购短标题：固定配置优先；否则按页面实际类目名生成，兜底用标题前段。"""
    if cfg.get("short_title"):
        return cfg["short_title"]
    maxlen = int(cfg.get("short_title_max", 24))
    leaf = (category_leaf or "").strip()
    if leaf:
        for kws, suffix in SHORT_SUFFIX:
            if any(k in leaf for k in kws):
                # 类目名已含义时不再叠加后缀，避免「方便粉丝/粉条方便速食」这种重复
                if suffix[:2] in leaf:
                    return leaf[:maxlen]
                return (leaf + suffix)[:maxlen]
        return leaf[:maxlen]
    # 无类目：用标题清理后前段
    t = re.sub(r"[【\[].{0,12}[】\]]", "", collected_title or "")
    t = re.sub(r"\d+(\.\d+)?\s*(g|kg|ml|L|克|千克|毫升|袋|包|盒|罐)", "", t)
    t = t.strip()
    for kws, suffix in SHORT_SUFFIX:
        if any(k in t for k in kws):
            for kw in kws:
                i = t.find(kw)
                if i >= 0:
                    return (t[max(0, i - 4):i + len(kw)] + suffix)[:maxlen]
    return t[:maxlen]


def page_category_leaf(page):
    """读当前选中类目的末级名称，如「粮油干货/方便速食 > 罐头 > 果蔬罐头」→ 果蔬罐头。"""
    r = safe_eval(page, r"""
    (() => {
      const texts = [...document.querySelectorAll('div,span,p,td')]
        .filter(x => x.children.length === 0)
        .map(x => (x.innerText || '').trim())
        .filter(t => t.includes(' > ') && t.length < 80);
      if (!texts.length) return '';
      const parts = texts[0].split('>').map(s => s.trim()).filter(Boolean);
      return parts[parts.length - 1] || '';
    })()""")
    return r if isinstance(r, str) else ""


def shelf_life(cfg, collected_params):
    """保质期：优先采集数据，其次配置，最后默认值。"""
    configured = cfg.get("shelf_life_months")
    if configured:
        return str(configured)
    for k, v in (collected_params or {}).items():
        if "保质期" in k and v:
            m = re.search(r"(\d+)", str(v))
            if m:
                return m.group(1)
    return str(cfg.get("shelf_life_fallback", 3))


def standard_code(cfg, collected_params=None):
    """产品标准代码：采集有就用采集（含"执行标准/标准号"等近似字段），
    其次 config 指定值，最后从 config 池随机取。"""
    for k, v in (collected_params or {}).items():
        if not v:
            continue
        if any(x in k for x in ("标准代码", "执行标准", "标准号", "产品标准")):
            return str(v).strip()
    c = cfg.get("product_standard_code") or {}
    if c.get("value"):
        return c["value"]
    pool = c.get("fallback_pool") or []
    return random.choice(pool) if pool else ""


def ingredients(cfg, collected_params):
    ing = cfg.get("ingredients") or {}
    if ing.get("value"):
        return ing["value"]
    for k, v in (collected_params or {}).items():
        if "配料" in k and v:
            return v
    return ing.get("fallback", "详情见包装")


PICK_DATE_JS = r"""
(() => {
  window.__pickDate = function(target) {
    const panels = [...document.querySelectorAll('.ecom-g-picker-panel')].filter(x => x.getClientRects().length);
    if (!panels.length) return 'no-panel';
    const panel = panels[panels.length - 1];
    const cell = panel.querySelector('[title="' + target + '"]');
    if (cell) { (cell.querySelector('[class*=inner]') || cell).click(); return 'clicked'; }
    const yb = panel.querySelector('.ecom-g-picker-year-btn');
    const mb = panel.querySelector('.ecom-g-picker-month-btn');
    if (!yb || !mb) return 'no-header';
    const cur = parseInt((yb.innerText||'').replace(/\D/g,'')) * 100
              + parseInt((mb.innerText||'').replace(/\D/g,''));
    const parts = target.split('-').map(Number);
    const want = parts[0] * 100 + parts[1];
    const btn = panel.querySelector(want < cur
      ? '.ecom-g-picker-header-prev-btn' : '.ecom-g-picker-header-next-btn');
    if (!btn) return 'no-nav';
    btn.click();
    return 'nav';
  };
  return 'ok';
})()"""


def mouse_click(page, expr):
    """用 CDP 真实鼠标事件点击元素中心（JS click 对 ecom 部分组件无效）。"""
    r = safe_eval(page, f"""(() => {{ const el = {expr}; if (!el) return null;
      el.scrollIntoView({{block: 'center'}});
      const b = el.getBoundingClientRect();
      if (!b || b.width === 0) return null;
      return JSON.stringify({{x: b.left + b.width / 2, y: b.top + b.height / 2}}); }})()""")
    try:
        pos = json.loads(r) if isinstance(r, str) else None
    except Exception:
        pos = None
    if not pos:
        return False
    page.call("Input.dispatchMouseEvent", type="mousePressed", x=pos["x"], y=pos["y"],
              button="left", clickCount=1)
    page.call("Input.dispatchMouseEvent", type="mouseReleased", x=pos["x"], y=pos["y"],
              button="left", clickCount=1)
    return True


def _panel_month(page):
    r = safe_eval(page, r"""
    (() => {
      const p = [...document.querySelectorAll('.ecom-g-picker-panel')]
        .find(x => x.getClientRects().length);
      if (!p) return '';
      const y = p.querySelector('.ecom-g-picker-year-btn');
      const m = p.querySelector('.ecom-g-picker-month-btn');
      if (!y || !m) return '';
      return (y.innerText||'').replace(/\D/g,'') + '-' + (m.innerText||'').replace(/\D/g,'');
    })()""")
    return r if isinstance(r, str) else ""


def click_cell(page, target):
    r = safe_eval(page, f"""(() => {{
      const c = [...document.querySelectorAll('.ecom-g-picker-cell[title="{target}"]')]
        .find(x => x.getClientRects().length);
      if (!c) return null;
      const b = c.getBoundingClientRect();
      return JSON.stringify({{x: b.left + b.width / 2, y: b.top + b.height / 2}}); }})()""")
    try:
        pos = json.loads(r) if isinstance(r, str) else None
    except Exception:
        pos = None
    if not pos:
        return False
    page.call("Input.dispatchMouseEvent", type="mousePressed", x=pos["x"], y=pos["y"],
              button="left", clickCount=1)
    page.call("Input.dispatchMouseEvent", type="mouseReleased", x=pos["x"], y=pos["y"],
              button="left", clickCount=1)
    return True


def pick_date_range(page, start, end):
    """生产日期是 React 日期范围选择器：程序化设值无效。
    可靠做法：真实鼠标点聚焦 → 键盘逐字输入 → Enter 提交。"""
    for ph, val in (("开始时间", start), ("结束时间", end)):
        expr = f'document.querySelector(\'input[placeholder="{ph}"]\')'
        if not mouse_click(page, expr):
            return "NO_INPUT"
        time.sleep(0.8)
        _clear_focused_input(page)
        time.sleep(0.2)
        for ch in str(val):
            page.call("Input.dispatchKeyEvent", type="char", text=ch)
            time.sleep(0.05)
        time.sleep(0.5)
        page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter",
                  code="Enter", windowsVirtualKeyCode=13)
        page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter",
                  code="Enter", windowsVirtualKeyCode=13)
        time.sleep(1.2)

    safe_eval(page, "document.body.click()")
    time.sleep(1.5)
    vals = safe_eval(page, r"""
    JSON.stringify([...document.querySelectorAll('input')]
      .filter(x => (x.placeholder||'').includes('时间'))
      .map(x => x.value))""")
    try:
        v = json.loads(vals) if isinstance(vals, str) else []
    except Exception:
        v = []
    if len(v) >= 2 and v[0] and v[1]:
        return v[:2]
    return f"FAIL:readback {vals}"


def produce_dates(cfg):
    pc = cfg.get("produce_date") or {}
    if not pc.get("enabled", True):
        return None
    today = dt.date.today()
    try:
        from dateutil.relativedelta import relativedelta
        start = today - relativedelta(months=int(pc.get("months_before", 1)))
        end = today + relativedelta(months=int(pc.get("months_after", 1)))
    except Exception:
        # 无 dateutil 时按 30 天近似
        start = today - dt.timedelta(days=30 * int(pc.get("months_before", 1)))
        end = today + dt.timedelta(days=30 * int(pc.get("months_after", 1)))
    return start.isoformat(), end.isoformat()


def ensure_old_version(page, timeout=30):
    """若落在新版「复杂信息」UI，点「返回旧版」并等待旧版素材页就绪（6+ 文件输入框）。"""
    for _ in range(3):
        ins = page.eval("document.querySelectorAll('input[type=file]').length")
        has_back = page.eval(
            "!![...document.querySelectorAll('*')].find(x=>x.children.length<=1"
            "&&(x.innerText||'').trim()==='返回旧版')")
        if isinstance(ins, int) and ins >= 6:
            return True
        if not has_back:
            time.sleep(2)
            continue
        print("[填表] 新版 UI 检测到，点「返回旧版」…", flush=True)
        page.eval(
            "[...document.querySelectorAll('*')].find(x=>x.children.length<=1"
            "&&(x.innerText||'').trim()==='返回旧版')?.click()")
        deadline = time.time() + timeout
        while time.time() < deadline:
            ins = page.eval("document.querySelectorAll('input[type=file]').length")
            if isinstance(ins, int) and ins >= 6:
                time.sleep(1.5)
                return True
            time.sleep(1)
    return False


TITLE_SEL = 'input.ecom-g-input[placeholder*="请输入2-60"]'


def set_title(page, title):
    """填写商品标题。React 受控输入不吃程序化 setVal，优先用 CDP 原生键入。"""
    r = page.eval(
        f"(() => {{ const el = document.querySelector({json.dumps(TITLE_SEL)});"
        f" if (!el) return 'no-el'; el.focus(); return 'focused'; }})()")
    if r == "focused":
        # 清空已有内容，避免新旧标题拼接
        page.eval(
            f"(() => {{ const el = document.querySelector({json.dumps(TITLE_SEL)});"
            f" if (el && el.value) {{ el.select(); }} }})()")
        _clear_focused_input(page)
        page.call("Input.insertText", text=title)
        time.sleep(0.8)
        val = page.eval(
            f"(document.querySelector({json.dumps(TITLE_SEL)})||{{value:''}}).value")
        if val:
            return val
    # 兜底：旧的 setVal 全量输入框搜索
    v = page.eval(
        "window.__al.setVal([...document.querySelectorAll('input,textarea')]"
        ".find(x=>(x.placeholder||'').includes('标题')||(x.className||'').toString().includes('title')), "
        + json.dumps(title, ensure_ascii=False) + ")")
    time.sleep(0.5)
    return v


def ensure_category(page, timeout=60):
    """素材页需要选类目时：走手动选择 -> 智能推荐第一条 -> 确认。"""
    ok = page.eval(
        "!![...document.querySelectorAll('.ecom-g-select-selection-item')]"
        ".find(x=>(x.innerText||'').includes('>'))")
    if ok:
        return "already"
    # 等 AI 自动推荐（有的类目会自动带出）
    deadline = time.time() + 8
    while time.time() < deadline:
        if page.eval("!![...document.querySelectorAll('.ecom-g-select-selection-item')]"
                     ".find(x=>(x.innerText||'').includes('>'))"):
            return "already"
        time.sleep(1)
    btn = page.eval(
        "!![...document.querySelectorAll('button')].find(x=>(x.innerText||'').trim()==='手动选择类目')")
    if not btn:
        return "no-button"
    page.eval(
        "[...document.querySelectorAll('button')].find(x=>(x.innerText||'').trim()==='手动选择类目')?.click()")
    time.sleep(3)
    # 点智能推荐路径（叶节点，通常形如 '粮油干货/方便速食 > ... > 其他菌类干货'）
    picked = page.eval(r"""
    (() => {
      const el = [...document.querySelectorAll('*')].find(x =>
        x.children.length === 0 && (x.innerText||'').includes('>')
        && (x.innerText||'').includes('> ... >'));
      if (!el) return 'no-recommend';
      (el.closest('[class*=item],[class*=option],[class*=recommend],[class*=card]') || el).click();
      return 'clicked:' + el.innerText.trim().slice(0, 80);
    })()""")
    time.sleep(2)
    conf = page.eval(
        "(() => { const b=[...document.querySelectorAll('button')].filter(x=>x.offsetParent)"
        ".find(x=>(x.innerText||'').trim()==='确认'); if(b){b.click();return 'ok';} return 'no-confirm'; })()")
    time.sleep(3)
    return f"{picked} / {conf}"


COUNT_BAND_IMGS_JS = r"""
(() => {
  const heads = (t) => [...document.querySelectorAll('*')]
    .filter(x => (x.innerText||'').trim().startsWith(t))
    .map(x => ({top: x.getBoundingClientRect().top + window.scrollY,
                h: x.getBoundingClientRect().height}))
    .filter(o => o.h > 0 && o.h < 60);
  const a = heads(%s).pop();
  if (!a) return -1;
  const b = heads(%s).pop();
  const y0 = a.top, y1 = b ? b.top : y0 + 400;
  return [...document.querySelectorAll('img')].filter(im => {
    const r = im.getBoundingClientRect();
    const y = r.top + window.scrollY;
    return y > y0 && y < y1 && r.width > 60;
  }).length;
})()"""


def count_band_images(page, head, next_head):
    js = COUNT_BAND_IMGS_JS % (json.dumps(head, ensure_ascii=False),
                               json.dumps(next_head, ensure_ascii=False))
    r = safe_eval(page, js)
    return r if isinstance(r, int) else -1


def repair_material_images(page, files):
    """选完类目后校验主图区数量，缺图则把主图/辅助图按槽位重传一遍。
    files 顺序对应素材页 input 索引：0=主图, 1..4=辅助图。"""
    files = [f for f in (files or []) if f]
    if not files:
        return "no-files"
    time.sleep(2)
    before = count_band_images(page, "商品主图", "商品详情")
    if isinstance(before, int) and before >= len(files):
        return f"ok:{before}"
    print(f"[填表] 主图区只有 {before} 张（应为 {len(files)}），补传缺失…", flush=True)
    for i, f in enumerate(files[:5]):
        try:
            page.upload_files(i, [f])
            time.sleep(1.5)
        except Exception as e:
            print(f"[填表] 槽位 {i} 补传失败: {str(e)[:60]}", flush=True)
    time.sleep(3)
    after = count_band_images(page, "商品主图", "商品详情")
    print(f"[填表] 补传后主图区: {after} 张", flush=True)
    return f"repaired:{before}->{after}"


CANCEL_AI_JS = r"""
(() => {
  const b = [...document.querySelectorAll('button,a,span,div')]
    .find(x => x.children.length === 0 && (x.innerText||'').trim() === '取消识别');
  if (!b) return 'NO_BTN';
  b.scrollIntoView({block: 'center'});
  ['mousedown','mouseup','click'].forEach(t =>
    b.dispatchEvent(new MouseEvent(t, {bubbles: true})));
  b.click();
  return true;
})()"""


def cancel_ai_parse(page, wait=10):
    """AI 智能填写助手解析中时，点「取消识别」跳过等待，让表单骨架立刻出现。
    代价：AI 不会再自动生成商品规格/类目属性。"""
    deadline = time.time() + wait
    while time.time() < deadline:
        r = safe_eval(page, CANCEL_AI_JS)
        if r is True:
            print("[填表] 已点「取消识别」，跳过 AI 解析", flush=True)
            time.sleep(1.5)
            return True
        time.sleep(0.5)
    return False


def mem_free_mb():
    """系统可用内存（MB）。无 psutil 返回 None。"""
    try:
        import psutil
        return int(psutil.virtual_memory().available / 1024 / 1024)
    except Exception:
        return None


def mem_guard(min_free_mb=1200, timeout=180):
    """内存不足时等待，避免 Chrome 崩掉丢单。返回是否通过。"""
    free = mem_free_mb()
    if free is None or free >= min_free_mb:
        return True
    print(f"[内存] 可用 {free}MB < {min_free_mb}MB，等待释放…", flush=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(5)
        free = mem_free_mb()
        if free is None or free >= min_free_mb:
            print(f"[内存] 恢复至 {free}MB，继续", flush=True)
            return True
        print(f"[内存] 仍仅 {free}MB，继续等…", flush=True)
    print(f"[内存] 等待超时（{free}MB），继续执行但风险较高", flush=True)
    return False


def ensure_standard_product(page):
    """标准化类目：产品名称为空时，选中下拉里预置的标品，否则「继续生成」按钮会一直禁用。"""
    txt = safe_eval(page, "document.body.innerText.slice(0, 2000)")
    if not isinstance(txt, str) or "需确认标品信息" not in txt:
        return ""
    st = safe_eval(page, r"""
    (() => {
      const sels = [...document.querySelectorAll('[class*=ecom-g-select]')]
        .filter(s => s.getBoundingClientRect().width > 60);
      for (const s of sels) {
        const cur = ((s.querySelector('[class*=selection-item]') || {}).innerText || '').trim();
        if (cur) continue;
        let c = s, lab = '';
        for (let k = 0; k < 6 && c; k++) {
          c = c.parentElement;
          if (!c) break;
          const sp = [...c.querySelectorAll('span')]
            .find(x => x.children.length === 0 && (x.innerText||'').trim() === '产品名称');
          if (sp) { lab = '产品名称'; break; }
        }
        if (lab === '产品名称') {
          window.__pn = s;
          return JSON.stringify({ok: true});
        }
      }
      return JSON.stringify({ok: false});
    })()""")
    try:
        st = json.loads(st) if isinstance(st, str) else {"ok": False}
    except Exception:
        st = {"ok": False}
    if not st.get("ok"):
        return "NO_FIELD"

    mouse_click(page, 'window.__pn.querySelector("[class*=selector]") || window.__pn')
    time.sleep(1.5)
    opts = safe_eval(page, r"""[...document.querySelectorAll('.ecom-g-select-item-option')]
      .filter(o => o.getClientRects().length).map(o => (o.innerText||'').trim())""")
    if not isinstance(opts, list) or not opts:
        return "NO_OPTION"
    hit = dispatch_option(page, opts[0])
    time.sleep(1.5)
    print(f"[填表] 标品已选: {hit or opts[0]}", flush=True)
    return "SELECTED:" + (hit or opts[0])


def fill_material_stage(page, title, images, skip_ai_parse=False, cfg=None):
    """材料页：填标题、上传主图/辅助图/详情图，点确认继续生成。"""
    info = {"title": title, "uploaded": {}}
    min_mb = int((cfg or {}).get("min_free_mb", 1200)) if isinstance(cfg, dict) else 1200
    mem_guard(min_mb)
    print("[填表] 素材页：填写标题…", flush=True)
    info["title_set"] = set_title(page, title)

    # 识别上传控件并分类（材料页通常：0=主图,1-4=辅助图,5=详情图）
    ins = page.eval(
        "[...document.querySelectorAll('input[type=file]')].map((x,i)=>({i,multiple:x.multiple,accept:x.accept}))")
    if not isinstance(ins, list):
        ins = []
    uploads = []
    mains = images.get("main", [])
    aux = images.get("aux", [])
    details = images.get("detail", [])
    if mains:
        uploads.append((0, mains[:1]))
        for i, f in enumerate(mains[1:5], 1):
            uploads.append((i, [f]))
    # 辅助图：槽位 1-4
    for i, f in enumerate(aux[:4], 1):
        if any(u[0] == i for u in uploads):
            continue
        uploads.append((i, [f]))
    if details:
        detail_slot = 5 if len(ins) > 5 else (len(ins) - 1 if ins else 5)
        # 详情图分批上传（每批 8 张），避免一次塞几十张把浏览器内存打满
        listing_cfg = (cfg.get("listing") if isinstance(cfg, dict) and isinstance(cfg.get("listing"), dict) else cfg) or {}
        batch = max(1, int(listing_cfg.get("detail_batch", 8)))
        for i in range(0, len(details), batch):
            uploads.append((detail_slot, details[i:i + batch]))
        if len(details) > batch:
            print(f"[填表] 详情图 {len(details)} 张，分 {max(1, round(len(details)/batch + 0.49))} 批上传", flush=True)
    for idx, files in uploads:
        if not files or idx < 0:
            continue
        print(f"[填表] 素材页：上传槽位 {idx}（{len(files)} 张）…", flush=True)
        try:
            page.upload_files(idx, files)
            prev = info["uploaded"].get(str(idx), 0)
            info["uploaded"][str(idx)] = (prev if isinstance(prev, int) else 0) + len(files)
            print(f"[填表] 槽位 {idx} 上传完成（{len(files)} 张）", flush=True)
            time.sleep(2.0 if len(files) > 4 else 1.2)
            mem_guard(1000, timeout=60)
        except Exception as e:
            info["uploaded"][str(idx)] = f"FAIL:{str(e)[:80]}"
    # 类目：没选就自动选（AI 推荐缺省时走手动路径）
    print("[填表] 素材页：确认商品类目…", flush=True)
    info["category"] = ensure_category(page)
    print(f"[填表] 类目: {info['category']}", flush=True)

    # 类目选择会触发页面重渲染，可能打断在途上传 → 校验并补传
    all_main = (images.get("main", [])[:1] + images.get("aux", [])[:4])
    info["repair"] = repair_material_images(page, all_main)
    print(f"[填表] 主图校验: {info['repair']}", flush=True)

    # 关掉品牌等残留下拉，避免遮挡「继续生成」按钮（实测会导致点击无效）
    safe_eval(page, "(() => { document.body.click(); "
                    "if (document.activeElement) document.activeElement.blur(); return 1; })()")
    time.sleep(1)

    # 点继续生成：点完立刻高频轮询；平台生成表单通常 1-3 分钟，未出则补点
    # 品牌必须先在素材页定好，否则「继续生成」点了不生效
    try:
        b_status, b_detail = ensure_brand(page)
        info["brand"] = (b_status, b_detail)
        print(f"[填表] 素材页品牌: {info['brand']}", flush=True)
        if b_status == "skip":
            raise SkipProduct(f"品牌必填且无可选「无品牌」（{b_detail}）")
    except SkipProduct:
        raise
    except Exception as e:
        info["brand"] = f"FAIL:{str(e)[:60]}"

    # 标准化类目必须先选标品，否则按钮一直禁用
    sp = ensure_standard_product(page)
    if sp:
        info["standard_product"] = sp
    # 标品类目：产品名称选不上就无法生成表单，快速失败而不是空等
    txt_now = safe_eval(page, "document.body.innerText.slice(0, 2000)") or ""
    if isinstance(txt_now, str) and "需确认标品信息" in txt_now:
        pn = locate_field(page, "产品名称")
        if not pn or not (pn.get("current") or "").strip():
            raise SkipProduct("该商品属标品类目，需先选「产品名称」标品；请在页面上选好标品后重跑")

    print("[填表] 点「确认信息，继续生成」…", flush=True)
    clicked = False
    ready = False
    cancelled = False
    for attempt in range(3):
        r = safe_eval(page, CONTINUE_CLICK_JS)
        print(f"[填表] 第{attempt + 1}次点击: {r}", flush=True)
        if r == "DISABLED":
            sp2 = ensure_standard_product(page)
            if sp2:
                info["standard_product"] = sp2
                time.sleep(1.5)
                r = safe_eval(page, CONTINUE_CLICK_JS)
                print(f"[填表] 选标品后重试: {r}", flush=True)
        clicked = (r is True) or clicked
        if attempt == 0 and clicked and skip_ai_parse:
            cancelled = cancel_ai_parse(page, wait=8)
        # 给 AI 25 秒；卡住就点「取消识别」拿骨架，不再干等
        ready, c2 = wait_form_or_cancel(page, timeout=150,
                                        ai_grace=0 if skip_ai_parse else 25)
        cancelled = cancelled or c2
        print(f"[填表] 第{attempt + 1}轮：表单就绪={ready} 已取消AI={cancelled}", flush=True)
        if ready:
            break
        time.sleep(1)
    info["clicked_continue"] = clicked
    info["form_ready"] = ready
    info["ai_cancelled"] = cancelled
    return info


CONTINUE_CLICK_JS = r"""
(() => {
  const b = [...document.querySelectorAll('button')].find(
    x => (x.innerText||'').trim() === '确认信息，继续生成');
  if (!b) return 'NO_BTN';
  if (b.disabled) return 'DISABLED';
  b.scrollIntoView({block: 'center'});
  ['mousedown','mouseup','click'].forEach(t =>
    b.dispatchEvent(new MouseEvent(t, {bubbles: true})));
  b.click();
  return true;
})()"""


def form_state(page):
    """判定发布页阶段：material / parsing（AI 解析中）/ form（正式表单）/ other。"""
    t = safe_eval(page, "document.body.innerText.slice(0, 3000)")
    if not isinstance(t, str):
        return "unknown"
    if "确认信息，继续生成" in t:
        return "material"
    if "取消识别" in t or "继续解析你上传的材料" in t:
        return "parsing"
    if "质量分" in t and "待完善" in t:
        return "form"
    if "填写助手" in t and ("价格库存" in t or "发布商品" in t):
        return "form"
    if "价格库存" in t and "商品标题" in t:
        return "form"
    return "other"


def page_has_form(page):
    """页面是否已进入正式表单。"""
    return form_state(page) == "form"


def wait_form_or_cancel(page, timeout=150, ai_grace=25):
    """等表单：正常等待；若卡在「AI 解析中」超过 ai_grace 秒，点「取消识别」直接拿骨架。
    返回 (ready, cancelled)。"""
    deadline = time.time() + timeout
    parsing_since = None
    cancelled = False
    while time.time() < deadline:
        st = form_state(page)
        if st == "form":
            return True, cancelled
        if st == "parsing" and not cancelled:
            if parsing_since is None:
                parsing_since = time.time()
            elif time.time() - parsing_since >= ai_grace:
                print(f"[填表] AI 解析超过 {ai_grace}s，点「取消识别」直接拿表单", flush=True)
                cancelled = cancel_ai_parse(page, wait=4)
                parsing_since = None
        time.sleep(1)
    return form_state(page) == "form", cancelled


def wait_ai_form(page, timeout=90):
    """等表单就绪。高频轮询（0.6 秒），出现立即返回。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        txt = safe_eval(page, "window.__al.bodyText()")
        if isinstance(txt, str):
            if "价格库存" in txt and ("商品标题" in txt or "智能填写助手" in txt):
                return True
            if "质量分" in txt and "待完善" in txt:
                return True
            if "发布商品" in txt and "商品标题" in txt:
                return True
        time.sleep(0.6)
    return False


FIND_AUX_INPUT_JS = r"""
(() => {
  const ins = [...document.querySelectorAll('input[type=file]')];
  for (let i = 0; i < ins.length; i++) {
    let c = ins[i];
    for (let k = 0; k < 7 && c; k++) {
      const t = (c.innerText || '').trim();
      if (t && t.length < 40) { if (t.includes('上传辅助图')) return i; break; }
      c = c.parentElement;
    }
  }
  return -1;
})()"""

FIND_34_INPUTS_JS = r"""
(() => {
  const heads = (t) => [...document.querySelectorAll('*')]
    .filter(x => (x.innerText||'').trim().startsWith(t))
    .map(x => ({top: x.getBoundingClientRect().top + window.scrollY,
                h: x.getBoundingClientRect().height}))
    .filter(o => o.h > 0 && o.h < 60);
  const a = heads('主图3:4').pop();
  if (!a) return JSON.stringify([]);
  const b = heads('主图视频').pop();
  const y0 = a.top, y1 = b ? b.top : y0 + 400;
  const all = [...document.querySelectorAll('input[type=file]')];
  const out = [];
  all.forEach((inp, i) => {
    const lab = inp.closest('label');
    if (!lab) return;
    const r = lab.getBoundingClientRect();
    const y = r.top + window.scrollY;
    if (!(y > y0 + 5 && y < y1 - 5 && r.width > 20 && r.height > 20)) return;
    if (!(lab.innerText||'').includes('上传')) return;   // 排除「主图视频」等
    const filled = [...document.querySelectorAll('img')].some(im => {
      const b2 = im.getBoundingClientRect();
      if (b2.width < 40 || b2.height < 40) return false;
      return !(b2.right < r.left || b2.left > r.right || b2.bottom < r.top || b2.top > r.bottom);
    });
    out.push({i, filled});
  });
  return JSON.stringify(out);
})()"""


def ensure_form_images(page, prepared):
    """表单阶段兜底：辅助图槽位为空则补传，主图3:4 为空则补传 3:4 图。"""
    out = {"aux": 0, "main34": 0}
    safe_eval(page, r"""
    (() => {
      const t = [...document.querySelectorAll('[role=tab], [class*=tab]')]
        .find(x => (x.innerText||'').trim() === '图文信息');
      if (t) t.click();
    })()""")
    time.sleep(1.5)

    for f in (prepared.get("aux") or []):
        idx = safe_eval(page, FIND_AUX_INPUT_JS)
        if not isinstance(idx, int) or idx < 0:
            break
        try:
            page.upload_files(idx, [f])
            out["aux"] += 1
            time.sleep(1.2)
        except Exception:
            break

    m34 = prepared.get("main_34") or prepared.get("main34") or []
    # 首选：点平台「从 1:1 主图智能裁剪」，由平台基于 5 张主图自动生成 3:4
    used_auto = safe_eval(page, r"""(() => {
      const el = [...document.querySelectorAll('span,a,div,button')]
        .find(x => x.children.length === 0 && /智能裁剪/.test(x.innerText||''));
      if (!el) return 'not-found';
      window.__crop = el;
      return 'found';
    })()""")
    if used_auto == "found":
        mouse_click(page, "window.__crop")
        time.sleep(8)
        out["main34_auto"] = True

    # 兜底：仍有空槽时，用手工生成的 3:4 图补齐（逐张，等渲染再重查）
    for f in m34[:5]:
        time.sleep(1.5)
        slots = safe_eval(page, FIND_34_INPUTS_JS)
        try:
            slots = json.loads(slots) if isinstance(slots, str) else []
        except Exception:
            slots = []
        empty = [s["i"] for s in slots if not s.get("filled")]
        if not empty:
            break
        try:
            page.upload_files(empty[0], [f])
            out["main34"] += 1
            time.sleep(4.5)
        except Exception:
            break
    return out


def ensure_geographical(page, want=("无", "否", "不是")):
    """地理标志品种：必填时选「无」。返回状态描述；没有该字段返回空串。"""
    found = safe_eval(page, r"""
    (() => {
      const le = [...document.querySelectorAll('*')]
        .filter(e => e.children.length === 0 && (e.textContent||'').trim() === '地理标志品种').pop();
      if (!le) return 'no-field';
      let c = le;
      for (let k = 0; k < 12 && c; k++) {
        c = c.parentElement;
        if (!c) break;
        const sel = c.querySelector('[class*=ecom-g-select]');
        if (sel) {
          const cur = (sel.querySelector('[class*=selection-item]') || {}).innerText || '';
          window.__gi = sel;
          return JSON.stringify({found: true, current: (cur||'').trim()});
        }
      }
      return 'no-select';
    })()""")
    if not isinstance(found, str) or found == "no-field":
        return ""
    try:
        st = json.loads(found)
    except Exception:
        return ""
    if st.get("current"):
        return "ALREADY:" + st["current"]

    safe_eval(page, r"""
    (() => {
      const box = window.__gi && (window.__gi.querySelector('[class*=selector]') || window.__gi);
      if (!box) return;
      box.scrollIntoView({block: 'center'});
      ['mousedown','mouseup'].forEach(t => box.dispatchEvent(new MouseEvent(t, {bubbles: true})));
      box.click();
    })()""")
    time.sleep(1.2)

    for w in want:
        r = safe_eval(page, r"""
        (() => {
          const opts = [...document.querySelectorAll('[class*=select-item-option]')]
            .filter(o => o.getClientRects().length);
          const hit = opts.find(o => (o.innerText||'').trim() === %s);
          if (!hit) return '';
          ['mousedown','mouseup'].forEach(t => hit.dispatchEvent(new MouseEvent(t, {bubbles: true})));
          hit.click();
          return hit.innerText.trim();
        })()""" % json.dumps(w, ensure_ascii=False))
        if r:
            time.sleep(1)
            return "SELECTED:" + str(r)
    return "NO_OPTION"


def dispatch_option(page, text, must_contain=""):
    """在当前打开的下拉里，按文本直接派发鼠标事件选中选项。
    比坐标点击可靠：多个下拉共用同一个选项容器，坐标会打错行。"""
    js = f"""(() => {{
      const want = {json.dumps(text, ensure_ascii=False)};
      const mc = {json.dumps(must_contain, ensure_ascii=False)};
      const opts = [...document.querySelectorAll('.ecom-g-select-item-option')]
        .filter(o => o.getClientRects().length && (o.innerText||'').trim());
      let o = opts.find(x => (x.innerText||'').trim() === want);
      if (!o && mc) o = opts.find(x => (x.innerText||'').includes(mc));
      if (!o) return '';
      o.scrollIntoView({{block: 'center'}});
      ['mousedown','mouseup','click'].forEach(t =>
        o.dispatchEvent(new MouseEvent(t, {{bubbles: true}})));
      const inner = o.querySelector('[class*=content]');
      if (inner) ['mousedown','mouseup','click'].forEach(t =>
        inner.dispatchEvent(new MouseEvent(t, {{bubbles: true}})));
      return (o.innerText||'').trim();
    }})()"""
    r = safe_eval(page, js)
    return r if isinstance(r, str) else ""


def pick_select_option(page, label, text, force_open=False):
    """用真实鼠标事件选择下拉项：点开 select → 点匹配文本的选项。
    force_open=True 时即使已有默认值也强制打开并改选。"""
    sel_expr = (f'window.__al.byLabel({json.dumps(label)}, "select")'
                f'.querySelector(".ecom-g-select-selector")')
    if not force_open:
        cur = safe_eval(page, f"window.__al.getSelect({json.dumps(label)})")
        if isinstance(cur, str) and cur.startswith(text):
            return "ALREADY:" + cur
    if not mouse_click(page, sel_expr):
        return "NO_SELECT"
    time.sleep(1.2)
    hit = dispatch_option(page, text, must_contain=text if "（" not in text else "")
    if not hit:
        return "NO_OPTION"
    time.sleep(1.2)
    now = safe_eval(page, f"window.__al.getSelect({json.dumps(label)})")
    if isinstance(now, str) and now.strip():
        return "SELECTED:" + now
    return "SELECTED:" + hit


LOCATE_JS = r"""
(() => {
  const lab = %s;
  const le = [...document.querySelectorAll('*')]
    .filter(e => e.children.length === 0 && (e.textContent||'').trim() === lab).pop();
  if (!le) return JSON.stringify({found: false});
  const norm = (t) => (t || '').replace(/\s+/g, '');
  let c = le;
  for (let k = 0; k < 9 && c; k++) {
    c = c.parentElement;
    if (!c) break;
    const txt = norm(c.innerText);
    const t2 = txt.replace(/^\*+/, '');
    // 行级容器：文本以该标签开头
    if (!t2.startsWith(lab) || txt.length > lab.length + 60) continue;
    const sels = [...c.querySelectorAll('[class*=ecom-g-select]')]
      .filter(x => x.getBoundingClientRect().width > 40);
    if (sels.length) {
      const sel = sels[0];
      window.__fctl = sel;
      const cur = (sel.querySelector('[class*=selection-item]') || {}).innerText || '';
      return JSON.stringify({found: true, kind: 'select', current: (cur||'').trim()});
    }
    const radios = [...c.querySelectorAll('label.ecom-g-radio-wrapper')]
      .filter(x => x.getBoundingClientRect().width > 10);
    if (radios.length >= 2) {
      const checked = radios.find(r => (r.className||'').includes('checked'));
      return JSON.stringify({found: true, kind: 'radio',
        current: (checked ? (checked.innerText||'').trim() : ''),
        opts: radios.map(r => (r.innerText||'').trim())});
    }
    // combo 型：输入框 + 下拉（如「是否为有机食品」）
    const inp = [...c.querySelectorAll('input.ecom-g-input')]
      .find(x => x.getBoundingClientRect().width > 60);
    if (inp) {
      window.__fctl = inp;
      return JSON.stringify({found: true, kind: 'input', current: (inp.value||'').trim()});
    }
  }
  // 第二阶段：布尔类属性（值为 是/否/请选择）在兄弟节点里，按值特征识别
  c = le;
  for (let k = 0; k < 8 && c; k++) {
    c = c.parentElement;
    if (!c) break;
    const sels = [...c.querySelectorAll('[class*=ecom-g-select]')]
      .filter(x => x.getBoundingClientRect().width > 40);
    for (const sel of sels) {
      const cur = ((sel.querySelector('[class*=selection-item]') || {}).innerText || '').trim();
      if (cur === '' || cur === '请选择' || cur === '是' || cur === '否') {
        window.__fctl = sel;
        return JSON.stringify({found: true, kind: 'select', current: cur});
      }
    }
  }
  return JSON.stringify({found: false});
})()"""


def locate_field(page, label):
    """按标签定位离它最近的表单控件（下拉或单选），结果存 window.__fctl。"""
    raw = safe_eval(page, LOCATE_JS % json.dumps(label, ensure_ascii=False))
    try:
        d = json.loads(raw) if isinstance(raw, str) else {"found": False}
    except Exception:
        d = {"found": False}
    if not d.get("found"):
        return None
    return d


def force_select_no(page, label):
    """把指定字段（下拉或单选）强制选成「否」。字段不存在则跳过。"""
    d = locate_field(page, label)
    if not d:
        return ""
    if d.get("kind") == "input":
        cur = (d.get("current") or "").strip()
        if cur == "否":
            return "ALREADY:否"
        mouse_click(page, "window.__fctl")
        time.sleep(0.8)
        for ch in "否":
            page.call("Input.dispatchKeyEvent", type="char", text=ch)
            time.sleep(0.15)
        time.sleep(1.2)
        hit = dispatch_option(page, "否")
        if not hit:
            page.call("Input.dispatchKeyEvent", type="keyDown", key="Enter",
                      code="Enter", windowsVirtualKeyCode=13)
            page.call("Input.dispatchKeyEvent", type="keyUp", key="Enter",
                      code="Enter", windowsVirtualKeyCode=13)
        time.sleep(1.2)
        now = safe_eval(page, "(() => (window.__fctl && window.__fctl.value) ? window.__fctl.value.trim() : '')()")
        return "SELECTED:" + (str(now) if now else (hit or ""))

    if d.get("kind") == "radio":
        r = safe_eval(page, f"""(() => {{
          const le = [...document.querySelectorAll('*')]
            .filter(e => e.children.length === 0 && (e.textContent||'').trim() === {json.dumps(label, ensure_ascii=False)}).pop();
          const item = le.closest('[class*=zform-item], [class*=form-item]') || le.parentElement;
          const hit = [...item.querySelectorAll('label.ecom-g-radio-wrapper')]
            .find(l => (l.innerText||'').trim() === '否');
          if (!hit) return '';
          if ((hit.className||'').includes('checked')) return 'ALREADY';
          hit.click();
          return 'CLICKED';
        }})()""")
        if r == "ALREADY":
            return "ALREADY:否"
        if r == "CLICKED":
            return "SELECTED:否"
        return "NO_OPTION"

    cur = (d.get("current") or "").strip()
    if cur == "否":
        return "ALREADY:否"
    if not mouse_click(page, 'window.__fctl.querySelector("[class*=selector]") || window.__fctl'):
        return "NO_SELECT"
    time.sleep(1.2)
    hit = dispatch_option(page, "否")
    if not hit:
        return "NO_OPTION"
    time.sleep(1.2)
    now = safe_eval(page, """(() => {
      const sel = window.__fctl;
      if (!sel) return '';
      const items = [...sel.querySelectorAll('[class*=selection-item]')].map(x => (x.innerText||'').trim()).filter(Boolean);
      if (items.length) return items.join(',');
      const box = sel.querySelector('[class*=selector]') || sel;
      return (box.innerText || '').replace(/\s+/g, ' ').trim();
    })()""")
    return "SELECTED:" + (str(now) if now else hit)


NO_FIELDS = ("是否临期", "是否为有机食品", "是否为绿色食品", "是否地理标志品种",
             "是否有机食品", "是否绿色食品", "是否有地理标志", "是否转基因")


def infer_package_type(title):
    """从标题推断包装类型（采集没有时兜底）。"""
    if not title:
        return ""
    for kw, val in (
        ("桶装", "桶装"), ("桶", "桶装"),
        ("礼盒", "礼盒装"), ("礼盒装", "礼盒装"),
        ("罐装", "罐装"), ("听装", "罐装"), ("罐", "罐装"),
        ("瓶装", "瓶装"), ("瓶", "瓶装"),
        ("盒装", "盒装"), ("盒", "盒装"),
        ("袋装", "袋装"), ("袋", "袋装"),
        ("散装", "散装"),
        ("箱装", "箱装"), ("整箱", "箱装"),
    ):
        if kw in title:
            return val
    return ""


def ensure_no_fields(page, labels=None):
    """布尔类字段（临期/有机/绿色）统一选「否」。"""
    out = {}
    for label in (labels or NO_FIELDS):
        r = force_select_no(page, label)
        if r:
            out[label] = r
    return out


def set_select_by_label(page, label, values, force=False):
    """按标签设置下拉值。values 为候选列表（依次尝试，第一个成功即止）。
    force=False 时若已有值则保留。返回状态字符串。"""
    if isinstance(values, str):
        values = [values]
    d = locate_field(page, label)
    if not d:
        return "NO_FIELD"
    if d.get("kind") != "select":
        return "NOT_SELECT"
    cur = d.get("current") or ""
    if cur and (not force or cur in values):
        return "ALREADY:" + cur

    for val in values:
        if not val:
            continue
        if not mouse_click(page, 'window.__fctl.querySelector("[class*=selector]") || window.__fctl'):
            return "NO_SELECT"
        time.sleep(1.2)
        hit = dispatch_option(page, val, must_contain=val)
        if not hit:
            continue
        time.sleep(1.2)
        now = safe_eval(page, """(() => {
          const sel = window.__fctl;
          if (!sel) return '';
          const items = [...sel.querySelectorAll('[class*=selection-item]')]
            .map(x => (x.innerText || '').trim()).filter(Boolean);
          if (items.length) return items.join(',');
          const box = sel.querySelector('[class*=selector]') || sel;
          return (box.innerText || '').replace(/\s+/g, ' ').trim();
        })()""")
        if now:
            return "SELECTED:" + str(now)
    return "FAIL:" + (cur or "empty")


def wait_editable(page, timeout=120):
    """等「图片信息智能识别中」结束，字段可编辑后再填。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        t = safe_eval(page, "document.body.innerText.slice(0, 2000)")
        if isinstance(t, str) and "智能识别中" not in t and "暂不支持编辑" not in t:
            return True
        time.sleep(1.5)
    return False


def fill_fields(page, cfg, title, collected_params):
    """正式表单：补所有非价格字段。每步重新注入工具函数，避免页面刷新后丢失。"""
    out = {}
    listing = cfg.get("listing", {})
    # 字段可能被「智能识别中」锁住，先等可编辑
    if not wait_editable(page, timeout=90):
        out["WARN"] = "页面持续显示智能识别中，字段可能未填全"

    def js(expr, *args):
        """注入 JS_HELPERS 并执行表达式；expr 中可用 __al。"""
        prefix = JS_HELPERS.replace("return 'OK';", "")
        return page.eval("(() => {" + prefix + "\n" + expr + "\n})()")

    # 导购短标题在「基础信息」页签，先确保页签已挂载
    safe_eval(page, r"""
    (() => {
      const t = [...document.querySelectorAll('[role=tab], [class*=tab]')]
        .find(x => (x.innerText||'').trim() === '基础信息');
      if (t) t.click();
    })()""")
    time.sleep(1.5)

    leaf = page_category_leaf(page)
    short = gen_short_title(listing, title, leaf)
    out["类目末级"] = leaf
    out["导购短标题"] = js(
        "return window.__al.setText('导购短标题'," + json.dumps(short, ensure_ascii=False) + ");")

    stock = listing.get("stock", 1000)
    out["现货库存"] = js(r"""
      return (() => {
      const findByText = (t) => [...document.querySelectorAll('*')].find(
        e=>e.children.length===0 && (e.textContent||'').trim()===t);
      let le = findByText('价格填写进度');
      let c = le;
      if (le) { for(let i=0;i<5;i++) c=c.parentElement; }
      let inp = c ? [...c.querySelectorAll('input')].find(x=>x.placeholder==='请输入库存') : null;
      if (!inp) {
        // 兜底：直接按「现货库存」标签找输入框
        const le2 = findByText('现货库存') || findByText('库存');
        if (!le2) return 'NO_ANCHOR';
        let c2 = le2;
        for (let i=0;i<8 && c2;i++) {
          c2 = c2.parentElement;
          if (!c2) break;
          const cand = [...c2.querySelectorAll('input')].filter(x=>x.getBoundingClientRect().width>20);
          if (cand.length) { inp = cand.find(x=>x.placeholder==='请输入库存') || cand[cand.length-1]; break; }
        }
      }
      if(!inp) return 'NO_INPUT';
      window.__al.setVal(inp, %d);
      return inp.value;
      })();
    """ % int(stock))

    life = shelf_life(listing, collected_params)
    out["保质期"] = js(
        "return window.__al.setText('保质期'," + json.dumps(life) + ");")

    code = standard_code(listing, collected_params)
    if code:
        out["产品标准代码"] = js(
            "return window.__al.setText('产品标准代码'," + json.dumps(code, ensure_ascii=False) + ");")

    ing = ingredients(listing, collected_params)
    if ing:
        out["配料表"] = js(
            "return window.__al.setText('配料表'," + json.dumps(ing, ensure_ascii=False) + ");")

    dates = produce_dates(listing)
    if dates:
        out["生产日期"] = pick_date_range(page, dates[0], dates[1])

    # 发货模式 + 现货发货时间（默认 现货 / 48小时）
    mode = listing.get("delivery_mode", "现货")
    out["发货模式"] = js(r"""
      return (() => {
        const l = [...document.querySelectorAll('label.ecom-g-radio-wrapper')]
          .find(x => (x.innerText||'').trim() === %s);
        if (!l) return 'NO_OPTION';
        if ((l.className||'').includes('checked')) return 'ALREADY';
        l.scrollIntoView({block:'center'}); l.click();
        return (l.className||'').includes('checked') ? 'SELECTED' : 'CLICK_FAIL';
      })();
    """ % json.dumps(mode, ensure_ascii=False))

    dev_time = listing.get("delivery_time", "48小时")
    out["现货发货时间"] = js(r"""
      return (() => {
        const l = [...document.querySelectorAll('label.ecom-g-radio-wrapper')]
          .find(x => (x.innerText||'').trim() === %s);
        if (!l) return 'NO_OPTION';
        if ((l.className||'').includes('checked')) return 'ALREADY';
        l.scrollIntoView({block:'center'}); l.click();
        return (l.className||'').includes('checked') ? 'SELECTED' : 'CLICK_FAIL';
      })();
    """ % json.dumps(dev_time, ensure_ascii=False))

    # 订单库存计数：按标签定位，点「付款减库存」（radio 或 select 都支持）
    want = listing.get("order_stock_count", "付款减库存")
    out["订单库存计数"] = js(r"""
      return (() => {
        const le = [...document.querySelectorAll('*')].find(
          e => e.children.length === 0 && (e.textContent||'').trim() === '订单库存计数');
        if (!le) return 'NO_LABEL';
        let c = le;
        for (let k = 0; k < 8 && c; k++) {
          const labs = [...c.querySelectorAll('label.ecom-g-radio-wrapper')];
          const hit = labs.find(l => (l.innerText||'').trim() === %s);
          if (hit) {
            if ((hit.className||'').includes('checked')) return 'ALREADY';
            hit.scrollIntoView({block:'center'});
            hit.click();
            return (hit.className||'').includes('checked') ? 'SELECTED' : 'CLICK_FAIL';
          }
          c = c.parentElement;
        }
        return 'NO_OPTION';
      })();
    """ % json.dumps(want, ensure_ascii=False))

    # 运费模板（已符合则跳过；已有其他默认值时强制打开覆盖）
    freight = listing.get("freight_template", "销量模板")
    cur = js("return window.__al.getSelect('运费模板');")
    if not isinstance(cur, str):
        cur = ""
    if cur and freight in cur:
        out["运费模板"] = "ALREADY:" + cur
    else:
        fr_res = set_select_by_label(page, "运费模板", [freight], force=True)
        if not str(fr_res).startswith(("SELECTED", "ALREADY")):
            fr_res = pick_select_option(page, "运费模板", freight, force_open=True)
        out["运费模板"] = fr_res

    # 售后政策：必须是列表里第一个（最精确），平台默认值不算数
    policies = listing.get("after_sale_policy", [])
    want_pol = policies[0] if policies else ""
    cur = js("return window.__al.getSelect('售后政策');")
    if not isinstance(cur, str):
        cur = ""
    if want_pol and cur == want_pol:
        out["售后政策"] = "ALREADY:" + cur
    elif want_pol:
        res = pick_select_option(page, "售后政策", want_pol, force_open=True)
        # 校验：必须真的选到精确项（例如「一次性包装未破损」），否则重试一次
        if "（" in want_pol and want_pol not in str(res):
            time.sleep(1.2)
            res = pick_select_option(page, "售后政策", want_pol, force_open=True)
        out["售后政策"] = res
        if not str(res).startswith(("SELECTED", "ALREADY")):
            out["售后政策_回退"] = cur
    else:
        out["售后政策"] = "NO_CONFIG"

    # 地理标志品种：有「无」就选「无」
    gi = ensure_geographical(page)
    if gi:
        out["地理标志品种"] = gi

    # 布尔类：是否临期 / 有机食品 / 绿色食品 → 一律选「否」
    nf = ensure_no_fields(page)
    for label, v in list(nf.items()):
        if str(v).strip().endswith(":") or v == "SELECTED:":   # 读回为空 → 重试
            time.sleep(0.8)
            nf[label] = force_select_no(page, label)
    out.update(nf)

    # 产地 / 产地与包装：采集优先，取不到用固定兜底（失败重试一次）
    cp = collected_params or {}
    origin = next((v for k, v in cp.items() if k.strip() == "产地" and v), "")
    pkg = next((v for k, v in cp.items() if "产地与包装" in k and v), "")
    r1 = set_select_by_label(page, "产地", [origin, "中国大陆"])
    if str(r1).startswith("FAIL"):
        time.sleep(1.2)
        r1 = set_select_by_label(page, "产地", [origin, "中国大陆"], force=True)
    out["产地"] = r1
    out["产地与包装"] = set_select_by_label(page, "产地与包装",
                                           [pkg, "国产-预包装食品"])

    # 包装类型：采集优先，没有就按标题关键词推断
    pkg_type = next((v for k, v in cp.items() if "包装类型" in k and v), "")
    from_title = False
    if not pkg_type:
        pkg_type = infer_package_type(title)
        from_title = bool(pkg_type)
    if pkg_type:
        # 标题推断出的值优先级高于 AI 自动填的，强制覆盖
        r = set_select_by_label(page, "包装类型", [pkg_type], force=from_title)
        if str(r).startswith("FAIL"):
            r = set_select_by_label(page, "包装类型", [pkg_type], force=True)
        out["包装类型"] = r

    return out


SAVE_DRAFT_JS = r"""
(() => {
  const b = [...document.querySelectorAll('button')].find(
    x => (x.innerText||'').trim() === '保存草稿');
  if (!b) return 'NO_BTN';
  if (b.disabled) return 'DISABLED';
  b.scrollIntoView({block: 'center'});
  ['mousedown','mouseup','click'].forEach(t =>
    b.dispatchEvent(new MouseEvent(t, {bubbles: true})));
  b.click();
  return true;
})()"""


def read_page_title(page):
    """从页面读当前商品标题（用于包装类型推断）。"""
    r = safe_eval(page, r"""(() => {
      const inp = [...document.querySelectorAll('input')]
        .filter(x => x.getBoundingClientRect().width > 100)
        .sort((a, b) => (b.value||'').length - (a.value||'').length)[0];
      return inp ? (inp.value || '') : '';
    })()""")
    return r if isinstance(r, str) else ""


def resume_tabs(cfg):
    """续填：对已打开的发布页逐个补填（人工选好标品后使用）。"""
    from cdp_client import Page, tabs
    _apply_browser_cfg(cfg)
    ids = [t["id"] for t in tabs() if "ffa/g/create" in (t.get("url") or "")]
    out = []
    print(f"[续填] 发现 {len(ids)} 个发布页标签", flush=True)
    for i, tid in enumerate(ids, 1):
        rec = {"tab": i, "state": "", "fields": {}, "images": {}, "todo": 0}
        page = None
        try:
            page = Page(target_id=tid)
            init(page)
            st = form_state(page)
            rec["state"] = st
            print(f"[续填] #{i} 状态: {st}", flush=True)

            if st == "material":
                txt = safe_eval(page, "document.body.innerText.slice(0, 2000)") or ""
                if isinstance(txt, str) and "需确认标品信息" in txt:
                    pn = locate_field(page, "产品名称")
                    if not pn or not (pn.get("current") or "").strip():
                        rec["state"] = "blocked:产品名称未选"
                        print(f"[续填] #{i} 仍缺「产品名称」标品，跳过", flush=True)
                        out.append(rec)
                        continue
                b_status, b_detail = ensure_brand(page)
                if b_status == "skip":
                    rec["state"] = f"skipped:{b_detail}"
                    print(f"[续填] #{i} {b_detail}，跳过", flush=True)
                    out.append(rec)
                    continue
                save = safe_eval(page, CONTINUE_CLICK_JS)
                print(f"[续填] #{i} 点继续生成: {save}", flush=True)
                ok, _ = wait_form_or_cancel(page, timeout=180, ai_grace=25)
                rec["state"] = "form" if ok else f"wait-fail:{form_state(page)}"
            elif st == "parsing":
                print(f"[续填] #{i} 正在 AI 解析中，等待或自动取消…", flush=True)
                ok, _ = wait_form_or_cancel(page, timeout=180, ai_grace=25)
                rec["state"] = "form" if ok else f"wait-fail:{form_state(page)}"

            if form_state(page) == "form":
                rec["state"] = "form"
                wait_editable(page, timeout=120)
                b_status, b_detail = ensure_brand(page)
                if b_status == "skip":
                    rec["state"] = f"skipped:{b_detail}"
                    print(f"[续填] #{i} {b_detail}，跳过", flush=True)
                    out.append(rec)
                    continue
                title = read_page_title(page)
                rec["title"] = title
                rec["fields"] = fill_fields(page, cfg, title, {})
                rec["images"] = ensure_form_images(page, {})
                if cfg.get("save_draft", False):
                    try:
                        rec["draft"] = save_draft(page)
                    except Exception as e:
                        rec["draft"] = "FAIL:" + str(e)[:80]
                t = safe_eval(page, "document.body.innerText.slice(0, 500)") or ""
                m = re.search(r"共\s*(\d+)\s*项待完善", t if isinstance(t, str) else "")
                rec["todo"] = int(m.group(1)) if m else 0
                print(f"[续填] #{i} 完成，待完善 {rec['todo']} 项", flush=True)
        except Exception as e:
            rec["error"] = str(e)[:120]
            print(f"[续填] #{i} 出错: {str(e)[:150]}", flush=True)
        finally:
            if page:
                page.close()
        out.append(rec)
    ok = [r for r in out if r.get("state") == "form" and not r.get("error")]
    print(f"[续填] 结束：成功 {len(ok)} / 共 {len(out)}", flush=True)
    return out


def save_draft(page):
    """点「保存草稿」，避免浏览器崩溃/关闭导致整单丢失。不点发布。"""
    r = safe_eval(page, SAVE_DRAFT_JS)
    if r is not True:
        print(f"[填表] 保存草稿: {r}", flush=True)
        return str(r)
    time.sleep(3)
    msg = safe_eval(page, r"""(() => {
      const t = [...document.querySelectorAll('[class*=toast],[class*=message],[class*=notice]')]
        .map(x => (x.innerText||'').trim()).filter(Boolean).join(' ');
      return t.slice(0, 120);
    })()""")
    print(f"[填表] 已点保存草稿 {msg or ''}", flush=True)
    return "saved:" + str(msg or "")


def open_create_tab(cfg=None):
    """新开一个发布页标签，并绑定 Page 到该标签（并发上货时每个商品一个标签）。"""
    from cdp_client import open_tab
    create_url = _apply_browser_cfg(cfg)
    info = open_tab(create_url)
    tid = info.get("id")
    if not tid:
        raise RuntimeError("新开标签失败")
    time.sleep(2.5)
    return Page(target_id=tid)


def build_main_video(cfg, prepared, image_dir):
    """把已准备好的主图合成一条主图视频，返回 {path/seconds/images/fit} 或 {error}。
    只落文件，不碰页面；任何失败都不应影响上货流程。"""
    vcfg = cfg.get("video", {}) or {}
    ratio = vcfg.get("ratio", "1:1")
    srcs = ((prepared.get("main") or []) + (prepared.get("aux") or []))[:5]
    if len(srcs) < 2:
        print("[视频] 主图不足 2 张，跳过主图视频", flush=True)
        return {"error": "可用主图不足 2 张"}

    # 源图比例与画布差得多就补模糊背景，免得把图上文字裁掉
    fit = vcfg.get("fit")
    if not fit:
        fit = "crop"
        try:
            from PIL import Image as _Img

            with _Img.open(srcs[0]) as im:
                sw, sh = im.size
            tw, th = {"1:1": (1, 1), "3:4": (3, 4), "9:16": (9, 16), "4:3": (4, 3)}.get(ratio, (1, 1))
            if abs((sw / sh) - (tw / th)) > 0.08 * (tw / th):
                fit = "pad"
        except Exception:
            pass

    try:
        from main_video import make_video as _make_video

        vout, vdur = _make_video(
            srcs, os.path.join(image_dir, "main_video.mp4"),
            ratio=ratio,
            duration=float(vcfg.get("duration", 12)),
            size=int(vcfg.get("size", 1080)),
            fit=fit,
        )
        print(f"[视频] 主图视频已生成: {vout} ({vdur:.1f}s / {len(srcs)} 张图 / {fit})", flush=True)
        return {"path": vout, "seconds": round(vdur, 1), "images": len(srcs), "fit": fit}
    except Exception as e:
        print(f"[视频] 生成失败（不影响上货）: {str(e)[:150]}", flush=True)
        return {"error": str(e)[:150]}


def run_fill(cfg, collected, image_dir, skip_ai=False, page=None, skip_ai_parse=False,
             with_video=False):
    """完整填写流程。返回结构化结果；绝不点击发布。
    page 传入时在该标签页操作（并发模式），否则复用/新建发布页标签。"""
    _apply_browser_cfg(cfg)
    min_mb = int((cfg or {}).get("min_free_mb", 1200))
    if page is None:
        mem_guard(min_mb)
        page = get_page(cfg)
    init(page)
    # 若落在新版「复杂信息」UI，先切回旧版素材页
    result_old = {"switched": ensure_old_version(page)}
    listing = cfg.get("listing", {})
    raw_title = collected.get("title") or (collected.get("page_data") or {}).get("title", "")
    title = norm_title(raw_title, listing)
    # 食品类目文案体检：绝对化用语 / 功效宣称 / 无资质宣称 直接摘掉
    guard_cfg = cfg.get("guard", {}) or {}
    if guard_cfg.get("enabled", True):
        try:
            from word_guard import clean_text as _clean_text

            cleaned, hits = _clean_text(title, guard_cfg.get("extra_words"))
            if hits:
                detail = "、".join(f"{w}({g})" for g, w in hits)
                print(f"[文案] 标题命中 {len(hits)} 处违规词，已摘除: {detail}", flush=True)
                print(f"[文案] {title}  →  {cleaned}", flush=True)
                title = cleaned
                if len(title) < 8:
                    print("[文案] ⚠ 清理后标题过短，请在页面上手工补一个合规标题", flush=True)
        except Exception as e:
            print(f"[文案] 体检跳过（{str(e)[:80]}）", flush=True)
    images = collected.get("images") or (collected.get("page_data") or {}).get("images") or {}
    result = {"title": title, "stage": result_old, "fields": {}, "published": False}

    # 图片转换
    from douyin_images import prepare_images
    prepared = prepare_images(images, image_dir, cfg.get("images", {}))
    result["images"] = {k: len(v) for k, v in prepared.items()}

    # 生成图片体检清单（本地 HTML），上货前扫一眼就能看出哪张图带功效文案
    if (cfg.get("guard", {}) or {}).get("review_html", True):
        try:
            from word_guard import write_image_review as _review

            rp = _review(image_dir)
            if rp:
                result["review_html"] = rp
                print(f"[文案] 图片体检清单: {rp}", flush=True)
        except Exception as e:
            print(f"[文案] 清单生成跳过（{str(e)[:80]}）", flush=True)

    # 主图视频（可选）：主图合成 9~15 秒视频，停在文件落地，需人工上传
    if with_video:
        result["video"] = build_main_video(cfg, prepared, image_dir)

    # 阶段识别：已在正式表单则跳过材料页
    cur = page.eval("document.body.innerText || ''")
    if not isinstance(cur, str):
        cur = ""
    at_form = ("价格库存" in cur and "商品标题" in cur and
               "确认信息，继续生成" not in cur)
    result["stage"]["detected"] = "form" if at_form else "material"

    if not skip_ai and not at_form:
        try:
            result["stage"]["material"] = fill_material_stage(page, title, prepared, skip_ai_parse=skip_ai_parse, cfg=cfg)
        except SkipProduct as e:
            if "品牌" in e.reason:
                _abort_skip(page, e.reason, result)
            raise
        print("[填表] 推进表单（成形即填，不干等）…", flush=True)
        result["stage"]["ai_form_ready"] = (
            result["stage"]["material"].get("form_ready")
            or wait_ai_form(page, timeout=15)
        )
        print(f"[填表] 表单就绪: {result['stage']['ai_form_ready']}", flush=True)
        try:
            init(page)
        except Exception:
            page.reconnect()
            init(page)
    elif at_form:
        result["stage"]["note"] = "页面已在正式表单阶段，跳过材料上传"

    # 品牌：必填时优先选「无品牌」，没有可选才跳过该商品
    brand_status, brand_detail = ensure_brand(page)
    result["stage"]["brand"] = {"status": brand_status, "detail": brand_detail}
    print(f"[填表] 品牌处理: {brand_status} ({brand_detail})", flush=True)
    if brand_status == "skip":
        _abort_skip(page, f"品牌必填且无可选「无品牌」（{brand_detail}）", result)

    params = collected.get("params") or (collected.get("page_data") or {}).get("params") or {}
    result["collected_params"] = params
    # 以页面真实状态判定，而不是只看自己的点击结果（平台会自动推进到表单）
    form_now = page_has_form(page)
    result["stage"]["form_detected"] = form_now
    print(f"[填表] 检测到正式表单: {form_now}", flush=True)
    if not skip_ai and not form_now:
        # 兜底再来一轮：等 AI 或取消识别，仍不行才报错
        print("[填表] 表单未就绪，二次尝试（等待/取消 AI 解析）…", flush=True)
        ok2, c3 = wait_form_or_cancel(page, timeout=90, ai_grace=10)
        form_now = ok2
        print(f"[填表] 二次尝试结果: 表单={ok2} 取消AI={c3}", flush=True)
    if not skip_ai and not form_now:
        # 表单没生成就等于没完成，必须报错，不能当成功
        raise RuntimeError("未进入正式表单（平台 AI 生成未完成），该商品需重跑")
    if not skip_ai and form_now:
        print("[填表] 填写正式表单字段…", flush=True)
        result["fields"] = fill_fields(page, cfg, title, params)
        print(f"[填表] 字段填写结果: {json.dumps(result['fields'], ensure_ascii=False)[:600]}", flush=True)
        # 兜底补图：辅助图 + 主图3:4（素材页可能没传全）
        print("[填表] 校验辅助图/主图3:4…", flush=True)
        result["images_form"] = ensure_form_images(page, prepared)
        print(f"[填表] 补图结果: {result['images_form']}", flush=True)
        # 取消过 AI 解析：规格/类目属性可能没自动生成，提示人工确认
        # 收尾：保存草稿（默认关闭，测试阶段不需要；config 里开 save_draft 才执行）
        if cfg.get("save_draft", False):
            try:
                result["draft"] = save_draft(page)
            except Exception as e:
                result["draft"] = "FAIL:" + str(e)[:80]
        if result["stage"].get("material", {}).get("ai_cancelled"):
            txt = safe_eval(page, "document.body.innerText.slice(0, 3000)") or ""
            if isinstance(txt, str) and "净含量" not in txt:
                print("[填表] ⚠ 跳过了 AI 解析，商品规格可能为空，需手工补", flush=True)
                result.setdefault("warnings", []).append("AI 解析已取消：商品规格可能为空，需手工补充")

    # 检查待办（重新初始化，避免页面切换后工具对象丢失）
    try:
        init(page)
    except Exception:
        page.reconnect()
        init(page)
    txt = safe_eval(page, "document.body.innerText || ''", retries=3)
    if not isinstance(txt, str):
        try:
            page.reconnect()
            init(page)
            txt = page.eval("document.body.innerText || ''")
        except Exception:
            txt = ""
    m = re.search(r"共\s*(\d+)\s*项待完善", txt)
    result["todo_count"] = int(m.group(1)) if m else None
    todo_set = []
    for line in txt.splitlines():
        s = line.strip()
        if s in ("价格", "营养成份", "主图视频", "现货库存") and s not in todo_set:
            todo_set.append(s)
    result["todo_items"] = todo_set
    page.close()
    return result
