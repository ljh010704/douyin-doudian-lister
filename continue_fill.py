"""从当前素材页继续：点继续生成 -> 等 AI 表单 -> 填所有非价格字段。"""
import json
import sys
import time

sys.path.insert(0, r"C:/Users/89728/Documents/auto_listing")
import doudian
from cdp_client import Page

CFG_PATH = r"C:/Users/89728/Documents/auto_listing/config.json"
COLLECTED = r"C:/Users/89728/Documents/auto_listing/runs/20261125_170613/collected.json"

with open(CFG_PATH, encoding="utf-8") as f:
    cfg = json.load(f)
with open(COLLECTED, encoding="utf-8") as f:
    collected = json.load(f)

page = Page("ffa/g/create")
doudian.init(page)

raw_title = collected.get("title") or (collected.get("page_data") or {}).get("title", "")
title = doudian.norm_title(raw_title, cfg.get("listing", {}))
print("[续] 当前标题框值:", page.eval('(document.querySelector("textarea")||{value:""}).value'), flush=True)

# 确认标题框有值（AI 已推荐），没有才补填；标题框是 ecom-g-input，不是 textarea
TITLE_SEL = 'input.ecom-g-input[placeholder*="请输入2-60"]'
cur = page.eval(f'(() => {{ const el = document.querySelector({json.dumps(TITLE_SEL)}); return el ? el.value : "no-el"; }})()')
if cur in ("", "no-el"):
    print("[续] 标题为空，用 Input.insertText 键入标题…", flush=True)
    page.eval(f'document.querySelector({json.dumps(TITLE_SEL)}).focus()')
    time.sleep(0.3)
    page.call("Input.insertText", text=title)
    time.sleep(1)
    chk = page.eval(f'(document.querySelector({json.dumps(TITLE_SEL)})||{{value:""}}).value')
    print("[续] 标题回读:", repr(chk), flush=True)
    if not chk:
        print("[续] 标题写入失败，终止", flush=True)
        sys.exit(1)
    title = chk
else:
    title = cur
    print("[续] 使用现有标题:", title, flush=True)

print("[续] 点击「确认信息，继续生成」…", flush=True)
clicked = doudian.safe_eval(page, r"""
(() => {
  const b = [...document.querySelectorAll('button')].find(
    x => (x.innerText||'').trim() === '确认信息，继续生成');
  if (b && !b.disabled) { b.click(); return true; }
  return false;
})()""")
print("[续] clicked:", clicked, flush=True)

time.sleep(3)
print("[续] 等待 AI 表单…", flush=True)
ready = doudian.wait_ai_form(page, timeout=60)
print("[续] AI 表单就绪:", ready, flush=True)

if not ready:
    t = page.eval("document.body.innerText.slice(0, 300)") if page else ""
    print("[续] 页面状态:", repr((t or "")[:200]), flush=True)
    sys.exit(1)

try:
    doudian.init(page)
except Exception:
    page.reconnect()
    doudian.init(page)

params = collected.get("params") or (collected.get("page_data") or {}).get("params") or {}
print("[续] 填写正式表单字段…", flush=True)
fields = doudian.fill_fields(page, cfg, title, params)
print("[续] fields:", json.dumps(fields, ensure_ascii=False)[:600], flush=True)

try:
    doudian.init(page)
except Exception:
    page.reconnect()
    doudian.init(page)
txt = doudian.safe_eval(page, "document.body.innerText || ''", retries=3) or ""
import re
m = re.search(r"共\s*(\d+)\s*项待完善", txt)
todo = []
for line in txt.splitlines():
    s = line.strip()
    if s in ("价格", "营养成份", "主图视频", "现货库存") and s not in todo:
        todo.append(s)
print("[续] 待完善项:", m.group(1) if m else None, todo, flush=True)
print("[续] 完成。按约束停在发布前：价格留空，未点发布。", flush=True)
