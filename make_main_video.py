#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""主图视频合成器（命令行版）—— 抖店食品类目补「主图视频」用

用法：
    python make_main_video.py 图1.png 图2.png 图3.jpg
    python make_main_video.py 图1.png 图2.png -o 主图视频.mp4 --ratio 3:4 --duration 12
    python make_main_video.py 图目录/*.png --duration 15

参数：
    --ratio     1:1（默认）或 3:4 / 9:16 / 4:3
    --duration  目标总时长，秒（默认 12，建议 9~15）
    --size      输出边长基准像素（默认 1080）
    --fps       帧率（默认 25）
    --crf       画质（默认 23，越小越清晰文件越大）

核心逻辑在 main_video.py，上货助手用的是同一份。
"""

import argparse
import os
import sys

from main_video import RATIOS, VideoError, make_video


def main():
    ap = argparse.ArgumentParser(description="把多张主图合成主图视频")
    ap.add_argument("images", nargs="+", help="图片路径，3~5 张效果最好")
    ap.add_argument("-o", "--out", default="主图视频.mp4")
    ap.add_argument("--ratio", default="1:1", choices=list(RATIOS))
    ap.add_argument("--duration", type=float, default=12.0, help="目标总时长（秒）")
    ap.add_argument("--size", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=25)
    ap.add_argument("--crf", type=int, default=23)
    ap.add_argument("--fit", default="crop", choices=["crop", "pad"],
                    help="crop=裁切铺满（纯产品照）；pad=保留整图+模糊背景（带文字的海报）")
    args = ap.parse_args()

    imgs = [p for p in args.images if os.path.isfile(p)]
    if not imgs:
        sys.exit("[错误] 没找到可用图片。")
    try:
        out, total = make_video(imgs, args.out, ratio=args.ratio,
                                duration=args.duration, size=args.size,
                                fps=args.fps, crf=args.crf, fit=args.fit)
    except VideoError as e:
        sys.exit(f"[失败] {e}")
    mb = os.path.getsize(out) / 1024 / 1024
    print(f"[完成] {out}  {total:.1f}s  {mb:.1f} MB")


if __name__ == "__main__":
    main()
