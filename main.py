#!/usr/bin/env python3
"""抖音商品链接 → 抖店商品发布页自动填写（停在发布前）。

用法：
  python main.py "https://v.douyin.com/xxxx/"              # 采集 + 填表
  python main.py --collect-only "https://v.douyin.com/xxx"  # 只采集
  python main.py --fill-only --collect-file runs/xxx/collected.json
  python main.py --precheck                                  # 只检测环境/登录态

硬约束：不填价格、不点击发布商品/保存草稿。
"""

import argparse
import datetime as dt
import json
import os
import sys

import douyin
import doudian
from cdp_client import is_available

HERE = os.path.dirname(os.path.abspath(__file__))


def load_config(path=None):
    path = path or os.path.join(HERE, "config.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def make_workdir(base, product_id=None):
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = ts + ("_" + product_id if product_id else "")
    path = os.path.join(HERE, base, name)
    os.makedirs(path, exist_ok=True)
    return path


def precheck(cfg):
    print("[1/3] CDP 浏览器:", "可用" if is_available() else "不可用")
    if not is_available():
        print("  请先启动带 --remote-debugging-port=9222 的 Chrome")
        return False
    print("[2/3] 抖音登录态:", end=" ")
    login = douyin.check_login()
    print("已登录" if login.get("logged_in") else "未登录")
    if not login.get("logged_in"):
        print("  请在浏览器登录抖音网页版后重试")
    print("[3/3] 抖店发布页:", end=" ")
    try:
        doudian.get_page().close()
        print("已打开")
        return True
    except Exception as e:
        print(f"未找到 ({e})")
        return False


def main():
    ap = argparse.ArgumentParser(description="抖音商品链接自动填写抖店发布页（不发布）")
    ap.add_argument("url", nargs="?", help="抖音商品分享链接")
    ap.add_argument("--config", help="配置文件路径")
    ap.add_argument("--collect-only", action="store_true", help="只采集，不填表")
    ap.add_argument("--fill-only", action="store_true", help="只填表（需 --collect-file）")
    ap.add_argument("--collect-file", help="已有采集结果 JSON")
    ap.add_argument("--precheck", action="store_true", help="只检查环境")
    ap.add_argument("--video", action="store_true", help="顺带生成主图视频（main_video.mp4）")
    args = ap.parse_args()

    cfg = load_config(args.config)

    if args.precheck:
        precheck(cfg)
        return

    if args.fill_only:
        if not args.collect_file:
            print("错误：--fill-only 需要 --collect-file")
            sys.exit(2)
        with open(args.collect_file, "r", encoding="utf-8") as f:
            collected = json.load(f)
        workdir = os.path.dirname(args.collect_file)
        product_id = collected.get("product_id")
    else:
        if not args.url:
            ap.error("需要提供商品链接")
        if not is_available():
            print("错误：CDP 浏览器不可用，请先启动调试端口 9222")
            sys.exit(2)
        workdir = make_workdir(cfg.get("workdir", "runs"))
        print(f"[采集] 工作目录: {workdir}")
        collected = douyin.collect(args.url, workdir=os.path.join(workdir, "images"))
        write_json(os.path.join(workdir, "collected.json"), collected)
        login = collected.get("logged_in") or {}
        if not login.get("logged_in"):
            print("[采集] 失败:", collected.get("error", "抖音未登录"))
            sys.exit(3)
        product_id = collected.get("product_id")
        d = collected.get("page_data") or {}
        print(f"[采集] 标题: {d.get('title')}")
        print(f"[采集] 主图 {len(d.get('main_images', []))} 张 / 详情图 {len(d.get('detail_images', []))} 张")
        if args.collect_only:
            print("[采集] 完成（--collect-only）")
            return

    print("[填表] 连接抖店发布页…")
    try:
        result = doudian.run_fill(cfg, collected, os.path.join(workdir, "prepared"),
                                  with_video=args.video)
    except doudian.SkipProduct as e:
        print(f"\n[跳过] 该商品已跳过：{e.reason}")
        print("[跳过] 未填写、未发布、未保存草稿。")
        write_json(os.path.join(workdir, "skipped.json"),
                   {"skipped": True, "reason": e.reason, "product_id": product_id})
        sys.exit(0)
    result["product_id"] = product_id
    result["collected_file"] = os.path.join(workdir, "collected.json")
    write_json(os.path.join(workdir, "fill_result.json"), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("\n[完成] 已停在发布前，未填写价格、未点击发布商品。请人工核对后发布。")
    print(f"[输出] {workdir}")


if __name__ == "__main__":
    main()
