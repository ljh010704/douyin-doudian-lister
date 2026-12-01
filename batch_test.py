"""批量并发上货测试：采集串行、填表并行（每商品独立标签页）。"""
import json
import os
import sys
import threading
import time
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import cdp_client
import doudian
import douyin

LINKS = [
    "https://v.douyin.com/pW4X9O3kp3E/",
]
MAX_PARALLEL = 2

cfg = json.load(open(os.path.join(BASE, "config.json"), encoding="utf-8"))
sem = threading.Semaphore(MAX_PARALLEL)
collect_lock = threading.Lock()
results = []
rlock = threading.Lock()

if not cdp_client.ensure_browser():
    raise SystemExit("浏览器不可用")


def one(idx, link):
    tag = f"[{idx}]"
    t0 = time.time()
    with sem:
        rec = {"idx": idx, "link": link, "status": "error", "msg": ""}
        try:
            print(f"{tag} 采集 {link}", flush=True)
            run_dir = os.path.join(BASE, "runs",
                                   time.strftime("%Y%m%d_%H%M%S") + f"_{idx}")
            os.makedirs(run_dir, exist_ok=True)
            with collect_lock:
                collected = douyin.collect(link, workdir=os.path.join(run_dir, "images"))
            if not (collected.get("logged_in") or {}).get("logged_in"):
                raise RuntimeError("采集失败：未登录或链接无效")
            d = collected.get("page_data") or {}
            print(f"{tag} 标题: {d.get('title')}", flush=True)
            with open(os.path.join(run_dir, "collected.json"), "w", encoding="utf-8") as f:
                json.dump(collected, f, ensure_ascii=False, indent=2)

            print(f"{tag} 开标签填表", flush=True)
            page = doudian.open_create_tab()
            res = doudian.run_fill(cfg, collected,
                                   os.path.join(run_dir, "prepared"), page=page)
            res["product_id"] = collected.get("product_id")
            with open(os.path.join(run_dir, "fill_result.json"), "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            rec["status"] = "ok"
            rec["msg"] = f"{res.get('title', '')[:28]} | 待完善: {res.get('todo_items')}"
            print(f"{tag} 完成 {time.time() - t0:.0f}s -> {rec['msg']}", flush=True)
        except doudian.SkipProduct as e:
            rec["status"] = "skip"
            rec["msg"] = e.reason
            print(f"{tag} 跳过: {e.reason}", flush=True)
        except Exception as e:
            rec["msg"] = str(e)[:150]
            print(f"{tag} 失败: {str(e)[:200]}", flush=True)
            print(traceback.format_exc()[-600:], flush=True)
        finally:
            with rlock:
                results.append(rec)


threads = [threading.Thread(target=one, args=(i, l), daemon=True)
           for i, l in enumerate(LINKS, 1)]
start = time.time()
for t in threads:
    t.start()
for t in threads:
    t.join()

print("\n===== 汇总 =====", flush=True)
for r in sorted(results, key=lambda x: x["idx"]):
    print(f"#{r['idx']} {r['status']}: {r['msg']}", flush=True)
print(f"总耗时 {time.time() - start:.0f}s", flush=True)
