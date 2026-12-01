"""定位 setFileInputFiles 崩溃的精确触发条件：逐槽位上传 + 每步存活检查。
用法: python upload_probe.py
"""
import json
import time

from cdp_client import Page

PREPARED = r"C:/Users/89728/Documents/auto_listing/runs/20261125_170613/prepared"

steps = [
    ("slot0 x1主图", 0, [PREPARED + r"\main_3to4.jpg"]),
    ("slot1 x1辅图", 1, [PREPARED + r"\main_2.jpg"]),
    ("slot2 x1辅图", 2, [PREPARED + r"\main_3.jpg"]),
    ("slot5 x1详情", 5, [PREPARED + r"\detail_1.jpg"]),
    ("slot5 x2详情", 5, [PREPARED + r"\detail_2.jpg", PREPARED + r"\detail_3.jpg"]),
    ("slot5 x9详情", 5, [PREPARED + rf"\detail_{i}.jpg" for i in range(1, 10)]),
]

p = Page("ffa/g/create")
p.eval('[...document.querySelectorAll("button, a, div")].find(x => (x.innerText||"").trim() === "返回旧版")?.click()')
time.sleep(8)
print("start, file inputs:", p.eval('document.querySelectorAll("input[type=file]").length'), flush=True)

for name, idx, files in steps:
    print(f"== {name} ==", flush=True)
    try:
        p.upload_files(idx, files)
        time.sleep(2)
        alive = p.eval("1+1")
        print(f"   uploaded, alive={alive}", flush=True)
        if alive != 2:
            print("   RENDERER DEAD, stopping", flush=True)
            break
    except Exception as e:
        print(f"   FAIL: {str(e)[:120]}", flush=True)
        # 尝试重连，页面若死了就停
        try:
            p.reconnect()
            p.eval("1+1")
        except Exception:
            print("   page gone, stopping", flush=True)
            break

print("=== final state ===", flush=True)
try:
    t = p.eval('document.body.innerText.slice(0, 200)')
    print(repr(t[:180]), flush=True)
except Exception as e:
    print("page dead:", str(e)[:80], flush=True)
