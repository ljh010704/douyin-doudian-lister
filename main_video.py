#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""主图视频合成核心模块（供上货助手调用，也可单独用 make_main_video.py）。

把 3~5 张商品图合成一条 9~15 秒、无音轨、可循环的主图视频：
每张图轻微推拉（Ken Burns），图与图之间淡入淡出。
"""
import os
import shutil
import subprocess
import sys

RATIOS = {"1:1": (1, 1), "3:4": (3, 4), "9:16": (9, 16), "4:3": (4, 3)}

FALLBACK_FFMPEG = [
    r"D:\quark-43c434c2\Binyuan_ComfyUI_Qwen21H3_V1.0\ffmpeg-8.0.1\bin\ffmpeg.exe",
    r"C:\ffmpeg\bin\ffmpeg.exe",
]


class VideoError(RuntimeError):
    pass


def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for p in FALLBACK_FFMPEG:
        if os.path.isfile(p):
            return p
    return None


def _even(n):
    return n - (n % 2)


def _build_cmd(ffmpeg, images, out_path, w, h, seg, fade, fps, crf, fit="crop"):
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for p in images:
        # 单帧输入：zoompan 的 d 参数负责把一个静帧拉成 N 帧
        cmd += ["-i", p]

    filters = []
    frames = max(2, int(round(seg * fps)))
    for i in range(len(images)):
        if i % 2 == 0:
            z = "min(1.0+0.0016*on,1.12)"
        else:
            z = "if(eq(on,0),1.12,max(1.0,1.12-0.0016*on))"
        if fit == "pad":
            # 保留整张图（不裁字）：模糊背景铺满 + 原图居中
            filters.append(
                f"[{i}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
                f"crop={w * 2}:{h * 2},gblur=sigma=28[bg{i}]"
            )
            filters.append(
                f"[{i}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=decrease[fg{i}]"
            )
            filters.append(
                f"[bg{i}][fg{i}]overlay=(W-w)/2:(H-h)/2:format=auto[cp{i}]"
            )
            src_label = f"[cp{i}]"
        else:
            filters.append(
                f"[{i}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
                f"crop={w * 2}:{h * 2}[cp{i}]"
            )
            src_label = f"[cp{i}]"

        filters.append(
            f"{src_label}zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={w}x{h}:fps={fps},"
            f"trim=duration={seg:.3f},setpts=PTS-STARTPTS,format=yuv420p[v{i}]"
        )

    if len(images) == 1:
        chain = "[v0]"
    else:
        prev = "v0"
        for i in range(1, len(images)):
            offset = seg * i - fade * i
            label = f"x{i}"
            filters.append(
                f"[{prev}][v{i}]xfade=transition=fade:duration={fade}:offset={offset:.3f}[{label}]"
            )
            prev = label
        chain = f"[{prev}]"

    filters.append(f"{chain}format=yuv420p[outv]")

    total = seg * len(images) - fade * (len(images) - 1)
    cmd += ["-filter_complex", ";".join(filters), "-map", "[outv]",
            "-an", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
            "-movflags", "+faststart", "-t", f"{total:.3f}",
            out_path]
    return cmd, total


def make_video(images, out_path, ratio="1:1", duration=12.0, size=1080,
               fps=25, crf=23, fade=0.5, fit="crop"):
    """images: 图片路径列表；返回 (out_path, 总时长)。失败抛 VideoError。

    fit="crop" 裁切铺满（适合纯产品照）；fit="pad" 保留整图 + 模糊背景（适合带文字的海报）。
    """
    images = [p for p in images if p and os.path.isfile(p)]
    if not images:
        raise VideoError("没有可用图片")
    if len(images) > 6:
        images = images[:6]

    rw, rh = RATIOS.get(ratio, (1, 1))
    if rw >= rh:
        w, h = size, _even(int(size * rh / rw))
    else:
        h, w = size, _even(int(size * rw / rh))

    n = len(images)
    seg = (duration + fade * (n - 1)) / n
    if seg < 2.0:
        raise VideoError("图片太多或时长太短，每张不足 2 秒")
    if seg > 6.0:
        seg = 6.0

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise VideoError("找不到 ffmpeg（装一个或把它加进 PATH）")

    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    cmd, total = _build_cmd(ffmpeg, images, out_path, w, h, seg, fade, fps, crf, fit)
    r = subprocess.run(cmd, capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not os.path.isfile(out_path):
        tail = (r.stderr or "")[-600:]
        raise VideoError(f"ffmpeg 失败({r.returncode}): {tail}")
    return out_path, total
