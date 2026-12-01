"""图片准备：把采集到的 URL 下载为本地 JPG，并生成 3:4 主图。"""

import os
import re

import requests
from PIL import Image

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def normalize(url):
    url = url.replace("http://", "https://")
    url = re.sub(r"~tplv-[^~]*~", "~tplv-5mmsx3fupr-origin-q90.webp~", url)
    return url


def download(url, path, timeout=20):
    r = requests.get(normalize(url), headers=HEADERS, timeout=timeout)
    if r.status_code != 200 or len(r.content) < 500:
        raise RuntimeError(f"下载失败: {r.status_code}, {len(r.content)} bytes")
    with open(path, "wb") as f:
        f.write(r.content)
    return path


def to_jpg(src, dst, quality=92):
    im = Image.open(src).convert("RGB")
    im.save(dst, "JPEG", quality=quality)
    return dst


def make_34(src, dst, quality=92):
    """从主图居中裁切为 3:4（750x1000）。"""
    im = Image.open(src).convert("RGB")
    target_ratio = 3 / 4
    w, h = im.size
    if w / h > target_ratio:
        new_w = int(h * target_ratio)
        left = (w - new_w) // 2
        im = im.crop((left, 0, left + new_w, h))
    else:
        new_h = int(w / target_ratio)
        top = (h - new_h) // 2
        im = im.crop((0, top, w, top + new_h))
    im = im.resize((750, 1000), Image.LANCZOS)
    im.save(dst, "JPEG", quality=quality)
    return dst


def prepare_images(images, workdir, cfg=None):
    """images 来自 douyin.collect 的 images（本地 .img）或 page_data（URL）。

    返回 {"main":[jpg...], "aux":[jpg...], "detail":[jpg...], "main_34":[jpg...]}
    """
    cfg = cfg or {}
    quality = int(cfg.get("quality", 92))
    os.makedirs(workdir, exist_ok=True)
    out = {"main": [], "aux": [], "detail": [], "main_34": []}

    def as_source(item, kind, i):
        if isinstance(item, str):
            if os.path.isfile(item):
                return item
            path = os.path.join(workdir, f"{kind}_{i}.img")
            return download(item, path)
        return None

    mains = images.get("main", []) or images.get("main_images", []) or []
    details = images.get("detail", []) or images.get("detail_images", []) or []
    detail_limit = int(cfg.get("detail_limit", 50))

    main_jpgs = []
    for i, item in enumerate(mains[:5], 1):
        src = as_source(item, "main", i)
        if not src:
            continue
        dst = os.path.join(workdir, f"main_{i}.jpg")
        try:
            main_jpgs.append(to_jpg(src, dst, quality))
        except Exception:
            continue
    out["main"] = main_jpgs[:1]
    out["aux"] = main_jpgs[1:5]

    for i, item in enumerate(details[:detail_limit], 1):
        src = as_source(item, "detail", i)
        if not src:
            continue
        dst = os.path.join(workdir, f"detail_{i}.jpg")
        try:
            out["detail"].append(to_jpg(src, dst, quality))
        except Exception:
            continue

    if cfg.get("make_3to4_main", cfg.get("make_34_main", True)) and main_jpgs:
        # 5 张主图全部生成 3:4 版本（主图3:4 最多 5 个槽位）
        for i, src in enumerate(main_jpgs[:5], 1):
            dst = os.path.join(workdir, f"main_3to4_{i}.jpg")
            try:
                out["main_34"].append(make_34(src, dst, quality))
            except Exception:
                continue
    return out
