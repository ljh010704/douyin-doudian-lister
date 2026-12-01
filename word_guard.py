#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""食品类目文案体检 —— 标题里的绝对化用语 / 功效宣称 自动清掉。

只干两件事，都不依赖任何第三方库：
1. clean_text()：把命中的违规词从标题里摘掉，返回 (新标题, 命中列表)；
2. write_image_review()：把 prepared 目录里的图排成一张本地 HTML 清单，
   上货前扫一眼就知道哪张图上带功效文案，方便在后台删掉那张。

注意：这里只管"文字"，管不了"图片上印的字"。图上带禁词只能换图或修图。
"""
import html
import os
import re

# 绝对化用语（广告法第九条一类）—— 命中即删
ABSOLUTE = [
    "最", "第一", "NO.1", "No.1", "no.1", "顶级", "顶尖", "极致", "极品", "唯一",
    "独家", "首个", "首创", "史上", "永久", "绝无仅有", "国家级", "世界级",
    "销量冠军", "领导品牌", "王牌", "至尊",
]

# 功效 / 医疗宣称 —— 食品绝不能碰
EFFICACY = [
    "治疗", "治愈", "疗效", "药效", "特效", "处方", "药用", "抗癌", "防癌", "抑制肿瘤",
    "降糖", "降血糖", "降脂", "降血脂", "降压", "降血压", "降尿酸", "调节三高",
    "排毒", "解毒", "养胃", "护肝", "补肾", "壮阳", "丰胸", "减肥", "瘦身", "代餐减肥",
    "增强免疫", "提高免疫", "提升免疫", "增强抵抗力", "改善睡眠", "助眠", "安神",
    "延缓衰老", "抗衰老", "补血", "补气", "祛湿", "去火", "降火", "消炎", "杀菌",
    "无副作用", "根治", "彻底治愈",
]

# 需要资质才能说的词 —— 命中即删（没有认证就是虚假宣传）
CLAIM = [
    "无添加", "零添加", "0添加", "无糖", "低糖", "低脂", "高钙", "富含", "不含防腐剂", "纯天然", "全天然", "纯天然无污染",
    "绿色食品", "有机", "野生", "特供", "专供", "内供", "非转基因",
    "纯手工", "手工制作", "古法", "祖传", "宫廷",
    "滋补", "养生", "调理", "清热", "抗氧化",
]

# 绝对承诺
PROMISE = ["100%", "百分之百", "绝对", "保证", "包治", "永不", "全网最低", "史上最低"]

GROUPS = [
    ("绝对化用语", ABSOLUTE),
    ("功效宣称", EFFICACY),
    ("无资质宣称", CLAIM),
    ("绝对承诺", PROMISE),
]

DEFAULT_EXTRA = []


def _patterns(extra=None):
    out = []
    for name, words in GROUPS:
        for w in words:
            out.append((name, w))
    for w in (extra or DEFAULT_EXTRA):
        if w:
            out.append(("自定义", w))
    # 长词优先，避免"最"先把"最低"吃掉
    out.sort(key=lambda x: -len(x[1]))
    return out


def scan_text(text, extra=None):
    """返回 [(分组, 命中词), ...]，按出现顺序。"""
    if not text:
        return []
    hits = []
    for group, word in _patterns(extra):
        if word in text:
            hits.append((group, word))
    return hits


def clean_text(text, extra=None):
    """删掉命中词，返回 (清理后的文本, 命中列表)。"""
    if not text:
        return text, []
    hits = scan_text(text, extra)
    out = text
    for _, word in hits:
        out = out.replace(word, "")
    out = re.sub(r"\s{2,}", " ", out).strip(" ，,、·-—")
    return out, hits


def _norm_for_compare(s):
    return re.sub(r"\s+", "", s or "")


def write_image_review(prepared_dir, out_path=None):
    """把 prepared 里的图排成一张 HTML 清单，方便人工扫一眼。返回文件路径。"""
    if not os.path.isdir(prepared_dir):
        return None
    names = sorted(
        [f for f in os.listdir(prepared_dir) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))],
        key=lambda s: (s.split("_")[0], s),
    )
    if not names:
        return None
    out_path = out_path or os.path.join(prepared_dir, "review.html")
    cards = []
    for i, n in enumerate(names, 1):
        kind = n.split("_")[0]
        cards.append(
            f'<figure><img src="{html.escape(n)}" loading="lazy">'
            f'<figcaption><b>{i}</b> · {html.escape(n)}<br><span>{html.escape(kind)}</span></figcaption></figure>'
        )
    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>主图体检 · {html.escape(os.path.basename(prepared_dir))}</title>
<style>
body{{margin:0;padding:20px;background:#f5f6f8;font:14px/1.6 "Microsoft YaHei",sans-serif;color:#1b1f27}}
h1{{font-size:16px;margin:0 0 6px}}
p.tip{{color:#6b7280;font-size:13px;margin:0 0 16px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px}}
figure{{margin:0;background:#fff;border:1px solid #e3e6ec;border-radius:10px;padding:10px}}
img{{width:100%;border-radius:6px;display:block}}
figcaption{{font-size:12px;color:#4b5563;margin-top:8px;word-break:break-all}}
figcaption span{{color:#9aa3b2}}
</style></head><body>
<h1>主图体检清单（{len(names)} 张）</h1>
<p class="tip">逐张确认：图上有"降糖/养胃/无添加/纯天然/最/第一"这类字样的，到抖店后台把那张删掉，别指望改图能洗干净。</p>
<div class="grid">{''.join(cards)}</div>
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return out_path


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        print(write_image_review(sys.argv[1]))
    else:
        for t in sys.argv[1:] or ["最正宗的纯天然野生菌菇，降糖养胃，100%无添加"]:
            print(t, "->", clean_text(t))
