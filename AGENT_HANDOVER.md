# AGENT HANDOVER — 抖店上货助手

> 给接手的 AI Agent。读完这份就能动手，不需要问人。
> 生成时间：2026-11-30 22:15 ｜ 代码：`C:\Users\89728\Documents\auto_listing`

---

## 0. 快速事实卡

| 项 | 值 |
|---|---|
| 干什么 | 抖音商品链接 → 抖店「商品发布」页，自动填除价格外的所有字段，停在发布前 |
| 语言/环境 | Python 3.11（`C:\Users\89728\AppData\Local\Programs\Python\Python311\python.exe`） |
| 入口（GUI） | `上货助手.py` → 打包成 `dist\上货助手.exe`（30MB，单文件） |
| 入口（CLI） | `batch_test.py`（改 `LINKS` 后 `python -u batch_test.py`） |
| 核心模块 | `doudian.py`（1807 行，占了 90% 的复杂度） |
| 浏览器控制 | 原生 CDP（Chrome DevTools Protocol，端口 9222），**不用 Selenium/Playwright** |
| 代码总量 | 3336 行 / 9 个 py 文件 |
| 版本控制 | **无 git**。改代码前自己备份：`cp doudian.py doudian.py.bak` |
| 并发 | 2（`上货助手.py:41 MAX_PARALLEL`） |
| 最近改动 | 2026-11-28：加了文案体检（`word_guard.py`）和主图视频合成（`main_video.py`） |

---

## 1. 绝对约束 — 违反即事故

```python
# 这些是产品的立身之本，改代码时不许碰
1. 永不填写价格            # 平台「价格库存」里的价格输入框，一律不写
2. 永不点击「发布商品」     # listing.never_click_publish = true
3. 默认不点「保存草稿」     # config.save_draft = false（测试阶段）
4. 不伪造签名、不绕风控、不批量抓取、不导出 cookie
```

以上四条是用户明确要求。任何"顺手优化"都不许越过。

---

## 2. 环境准备（一次性）

```bash
cd C:/Users/89728/Documents/auto_listing

# 依赖
pip install requests websocket-client Pillow psutil pyinstaller

# 浏览器（Chrome 或 Edge 都行），必须带调试端口和独立 profile
chrome --remote-debugging-port=9222 --disable-gpu --restore-last-session \
       --user-data-dir=%USERPROFILE%\chrome-cdp-profile

# 验证 CDP 活着
curl -s http://127.0.0.1:9222/json/list
```

首次要在浏览器里手动登录 `douyin.com` 和 `fxg.jinritemai.com`。登录态存在 `chrome-cdp-profile`，长期有效。

**⚠ 必须知道的坑**：Chrome 是 `上货助手.exe` 的子进程。`Stop-Process 上货助手` 会**连带杀掉 Chrome**，所有开着的发布页标签和数据全部丢失（已发生过两次，丢了 5 个商品的成果）。所以打包/重启软件前先确认没有正在跑的任务。

---

## 3. 运行方式

### 3.1 GUI（用户日常用这个）
```bash
python 上货助手.py
# 或双击 dist\上货助手.exe
```
界面控件：`开始上货` ｜ `清空` ｜ `续填已开页面` ｜ ☐ 跳过 AI 解析（加速） ｜ ☐ 顺带生成主图视频
输入框支持多行，一行一个抖音分享链接，最多 2 个并行。

### 3.2 CLI 测试（Agent 调试用这个）
```bash
# 改 batch_test.py 顶部的 LINKS 和 MAX_PARALLEL，然后：
python -u batch_test.py 2>&1 | tee runs/test.log
```

### 3.3 打包
```bash
# 先关掉正在运行的软件（注意会连带杀 Chrome）
rm -rf build
python -m PyInstaller --noconfirm --onefile --windowed --name "上货助手" \
  --distpath dist --workpath build --specpath build "上货助手.py"
cp config.json dist/config.json
```

---

## 4. 架构地图

### 4.1 模块职责

| 文件 | 行数 | 职责 | 什么时候要改它 |
|---|---|---|---|
| `doudian.py` | 1807 | 抖店发布页全流程：状态机、字段填写、图片校验、标品、品牌 | 90% 的需求都改这里 |
| `cdp_client.py` | 289 | CDP 封装：开标签、执行 JS、文件上传拦截、断线重连、内存守卫 | 浏览器层的问题 |
| `douyin.py` | 298 | 抖音商品页采集（标题/图片/参数） | 采集失效、字段抓不到 |
| `douyin_images.py` | 105 | 图片下载、转 jpg、生成 3:4 主图（750×1000） | 图片规格问题 |
| `word_guard.py` | 140 | 标题违禁词摘除 + 生成图片体检 HTML | 合规词库更新 |
| `main_video.py` | 139 | ffmpeg 合成主图视频（Ken Burns + 淡入淡出） | 视频效果/参数 |
| `上货助手.py` | 341 | tkinter GUI + 并发调度 | 界面、并发策略 |
| `batch_test.py` | 85 | 命令行批量（Agent 测试入口） | 调试 |
| `main.py` / `continue_fill.py` / `upload_probe.py` | — | 早期脚本，保留参考，日常不用 | 基本不用 |

### 4.2 主流程调用链（`doudian.run_fill`）

```
run_fill(cfg, collected, image_dir, skip_ai_parse=False, with_video=False, page=None)   # doudian.py:1664
├─ mem_guard()                        内存 < 1200MB 就等待
├─ init(page)                         注入 JS_HELPERS（window.__al）
├─ ensure_old_version(page)           新版 UI → 点「返回旧版」
├─ word_guard.clean_text(title)       标题违禁词摘除（绝对化/功效宣称）
├─ douyin_images.prepare_images()     下载→转 jpg→生成 5 张 3:4
├─ build_main_video()                 可选：合成 main_video.mp4
├─ fill_material_stage()              ★素材页：标题/品牌/标品/类目/主图/辅助图/详情图
│  ├─ set_title()
│  ├─ page.upload_files(idx, files)   0=主图 1..4=辅助 5=详情（每批 8 张）
│  ├─ ensure_category()
│  ├─ ensure_brand()                  ★必须在点「继续生成」之前
│  ├─ ensure_standard_product()       标品类目选产品名称
│  ├─ repair_material_images()        数缩略图，缺了补传
│  ├─ CONTINUE_CLICK_JS               点「确认信息，继续生成」
│  └─ wait_form_or_cancel()           等表单；卡 AI 解析 25s 就点「取消识别」
├─ page_has_form() → 否则 raise       没进表单直接报错，不谎报成功
├─ ensure_brand() + fill_fields()     ★表单页：20+ 字段
├─ ensure_form_images()               校验辅助图/3:4，点「从1:1主图智能裁剪」
└─ save_draft()                       仅当 cfg.save_draft = true
```

### 4.3 状态机（最重要的认知）

发布页有**四种**状态，`doudian.form_state(page)` 返回：

| 状态 | 判定依据 | 该做什么 |
|---|---|---|
| `material` | 页面有「确认信息，继续生成」 | 传图、填标题、选类目/品牌/标品、点继续 |
| `parsing` | 有「取消识别」或「继续解析你上传的材料」 | **不能当失败**：等或点取消识别 |
| `form` | 有「质量分」+「待完善」，或有「填写助手」+「价格库存」 | 填字段 |
| `other` | 都不匹配 | 可能还在加载，重试 |

**两个历史误判（别再犯）**：
- 把 `parsing` 当失败 → 误报"未进入正式表单"，白等 10 分钟
- 表单里出现「图片信息智能识别中，暂不支持编辑」时，所有输入框不可用，`fill_fields` 会全返回 `NO_*` → 必须先 `wait_editable()`

---

## 5. 平台页面的 6 个反直觉行为（改代码前必读）

### 5.1 所有下拉共用同一个选项容器
售后政策、品牌、产地、包装类型的选项**全渲染在同一个 `.ecom-g-select-item-option` 容器里**。按坐标点击会打到别的下拉的选项上（曾把售后政策选错、把产地选成国家名）。

```python
# 正确做法：对元素派发事件，不靠坐标
doudian.dispatch_option(page, "国产-预包装食品", must_contain="国产")
```

### 5.2 字段定位不能用"向上找最近的 select"
按标签向上遍历会抓到**相邻控件**的下拉。这个 bug 曾把「品牌」写成「Nestle Health Science/雀巢健康科学」。

```python
# 正确做法
d = doudian.locate_field(page, "产地")     # → {found, kind, current}
# 内部两阶段：①行级匹配（容器文本以标签开头、长度≤标签+60、只含一个控件）
#            ②布尔值兜底（值 ∈ {'', '请选择', '是', '否'}）
```

控件有三种形态，都要处理：`select` / `radio` / `input`（输入框+下拉组合，如「是否为有机食品」）。

### 5.3 品牌为空时，「继续生成」点了没反应
按钮可点（返回 True）但页面不动。这就是之前 10 分钟空等的真因。**必须在点击前 `ensure_brand()`**。

### 5.4 上传完成 ≠ 落地
`page.upload_files()` 只是把文件交给浏览器，平台异步处理（缩略图 3~5 秒后才出现）。类目选择会触发页面重渲染，打断在途上传。
→ 所有图片上传后必须**数缩略图**（`count_band_images`），不够就 `repair_material_images` 补传。

### 5.5 标品类目必须先选「产品名称」
蛋类零食、鸡肉零食、方便粉丝等类目属于「标准化商品」，页面上有「需确认标品信息」。产品名称不选，表单永远不生成。
→ 当前策略（用户拍板的方案 B）：**3 秒内 `SkipProduct` 快速失败**，人工在页面选好标品→点继续生成→点「续填已开页面」交给脚本。

### 5.6 AI 解析可以取消，但有代价
「取消识别」能跳过 AI 等待直接拿表单骨架，但**商品规格和类目属性不会生成**，需手工建。GUI 有勾选框控制，默认不勾。代码里还有自动降级：卡 `parsing` 超 25 秒自动取消。

---

## 6. 业务规则（用户明确定过的，别擅自改）

| 字段 | 规则 | 代码位置 |
|---|---|---|
| 产地 | 采集优先，没有就「中国大陆」 | `fill_fields` |
| 产地与包装 | 采集优先，没有就「国产-预包装食品」 | `fill_fields` |
| 包装类型 | 采集 → 标题推断（桶/袋/盒/罐/瓶/礼盒/箱/散）→ **强制覆盖 AI 填的** | `infer_package_type` |
| 是否临期 / 有机食品 / 绿色食品 / 地理标志品种 / 转基因 | 一律「否」 | `NO_FIELDS` + `ensure_no_fields` |
| 地理标志品种 | 「无」 | `ensure_geographical` |
| 品牌 | 「无品牌」；选不到则跳过该商品 | `ensure_brand` |
| 产品标准代码 | 采集（执行标准/标准号等）→ config.value → 池里随机 | `standard_code` |
| 库存 | 1000 | `config.listing.stock` |
| 生产日期 | 今天 ±1 个月 | `produce_dates` |
| 售后政策 | 首选「7天无理由退货（一次性包装未破损）」，必须精确匹配 | `pick_select_option` |
| 发货 | 现货 / 48小时 | config |
| 价格 | **永不填** | — |

---

## 7. 输出产物

```
dist/runs/<YYYYMMDD_HHMMSS>_<序号>/
├─ images/           抖音原图
├─ prepared/         处理后：main_1..5.jpg、main_3to4_1..5.jpg、detail_*.jpg
│  ├─ main_video.mp4 （勾选视频时）
│  └─ review.html    （图片体检清单，双击看图找图上违禁字）
├─ collected.json    采集原始数据（标题/图片/参数）
└─ fill_result.json  填写结果（每字段状态）
```

---

## 8. 当前状态（诚实版）

### 8.1 已验证可用
| 商品 | 类目类型 | 结果 |
|---|---|---|
| 麻六记酸辣粉 | 非标品（方便粉丝/粉条） | 全流程通过，质量分 88，字段全对 |
| 板栗烤蛋 | 标品（蛋类零食） | 表单生成后字段全对，88 分 |
| salami 小鸡腿 | 标品（鸡肉零食） | 表单生成后字段全对，88 分 |

实测通过的字段：现货库存 1000、生产日期、售后政策（一次性包装未破损）、产地=中国大陆、产地与包装=国产-预包装食品、包装类型（标题推断=袋装）、五个布尔项=否、地理标志品种=无、导购短标题。

### 8.2 未验证 / 待确认
1. **「续填已开页面」(`resume_tabs`) 没在真实标签上跑通过** — 测试时标签被误杀。逻辑简单，但必须实跑一次确认。
2. **`save_draft()` 未验证** — 价格为空时能否保存草稿未知。
3. **主图视频**生成成功但上传到抖店仍需手工。
4. **并发 3/5 未复测** — 降到 2 之后没再提升过。

### 8.3 已知必须人工的事
| 项 | 原因 |
|---|---|
| 商品规格（口味/净含量） | 平台是受控组件，自动化输入不成为正式规格标签，Enter/Tab/blur 都无效 |
| 营养成份 | 采集图都是展示图，没有包装标签图 |
| 食品生产许可证编号（SC） | 平台校验真实性，编不了 |
| 价格 | 约定留空 |
| 主图视频上传 | 文件生成了，上传动作要手工 |
| 发布 | 永不点，人工核对后发 |

---

## 9. 失败模式对照表（排错先查这张表）

| 现象 | 根因 | 检测信号 | 处理 |
|---|---|---|---|
| 继续生成点了没反应 | 品牌空 / 标品未选 / 属性没填全 | `CONTINUE_CLICK_JS` 返回 True 但 `form_state` 仍 `material` | 先 `ensure_brand`，标品空则快速失败 |
| 一直「AI 解析中」 | 平台排队，人多要 2~4 分钟 | `form_state == "parsing"` | `wait_form_or_cancel(ai_grace=25)` 自动取消 |
| 字段全 `NO_*` | 页面在「图片信息智能识别中」 | 页面文本含「暂不支持编辑」 | `wait_editable()` |
| 下拉选上了但显示没变 | 坐标点击打到别的下拉 | 返回值 `SELECTED:` 但字段值没变 | 改 `dispatch_option` 派发事件 |
| 图少了 / 主图只有 4 张 | 类目选择打断在途上传 | `count_band_images` < 预期 | `repair_material_images` 补传 |
| 品牌被改成奇葩值 | `locate_field` 抓到隔壁控件 | 品牌状态出现带 `/` 的厂家名 | 已修；再出现查 `LOCATE_JS` |
| 报「未进入正式表单」 | 真的没生成 / 之前误判 parsing | 页面停在素材页 | 看 `form_state`，别只看异常 |
| WS 断开 `socket is already closed` | 页面刷新/跳转 | 异常堆栈 | `Page.call` 已自动重连重试一次 |
| 浏览器整个消失 | 软件被 `Stop-Process`（Chrome 是子进程） | CDP 9222 无响应 | 重启软件，标签全丢，只能重跑 |

---

## 10. 调试配方

```bash
cd C:/Users/89728/Documents/auto_listing

# 1. 浏览器活着吗、有几个标签
curl -s http://127.0.0.1:9222/json/list | python -c "import json,sys;d=json.load(sys.stdin);print(len([t for t in d if t['type']=='page']))"

# 2. 某个标签现在什么状态
python -c "import sys;sys.path.insert(0,'.');import cdp_client,doudian;from cdp_client import Page;t=[x['id'] for x in cdp_client.tabs() if 'ffa/g/create' in (x.get('url') or '')];print(doudian.form_state(Page(target_id=t[0])))"

# 3. 字段能不能定位到（返回 None 就是没有这个字段）
python -c "import sys;sys.path.insert(0,'.');import cdp_client,doudian;from cdp_client import Page;t=[x['id'] for x in cdp_client.tabs() if 'ffa/g/create' in (x.get('url') or '')];p=Page(target_id=t[0]);doudian.init(p);[print(l,doudian.locate_field(p,l)) for l in ('产地','产地与包装','包装类型','是否临期')]"

# 4. 对已开标签补填（不再重新采集/传图）
python -c "import sys,json;sys.path.insert(0,'.');import doudian;print(doudian.resume_tabs(json.load(open('config.json',encoding='utf-8'))))"

# 5. 批量跑
python -u batch_test.py
```

**排查顺序永远是这三级**（跳过会浪费大量时间，这是血泪教训）：
1. 页面当前状态是哪个？(`form_state`)
2. 目标控件存在吗、是什么类型？(`locate_field` → `found/kind/current`)
3. 值写进去了吗？（回读，别信返回值）

---

## 11. 待办（按性价比排序）

| 优先级 | 任务 | 入口 | 验收标准 |
|---|---|---|---|
| P0 | 实跑验证「续填已开页面」 | `doudian.resume_tabs` / GUI 按钮 | 手工选完标品 → 点按钮 → 字段自动填完 |
| P0 | 验证 `save_draft()` 在价格为空时能否保存 | `doudian.save_draft` + `config.save_draft=true` | 价格空时点保存草稿不报错，草稿箱出现该商品 |
| P1 | 标品自动匹配（如果用户嫌人工烦） | `ensure_standard_product` | 用类目末级/标题关键词搜索标品，选完回读校验 |
| P1 | 主图视频自动上传 | 新增 | 视频落到「主图视频」槽位 |
| P2 | 并发 2 → 3 复测 | `MAX_PARALLEL` | 3 个商品全流程成功且内存不告警 |
| P2 | 营养成份自动填 | 新增 | 上传包装图触发 AI 识别，准确率抽检 |

---

## 12. 改动守则

1. **改动前备份**：`cp doudian.py doudian.py.bak`（没有 git）
2. **只改一处，立刻验证**：不要一次改多个字段定位逻辑，否则出错不知道是谁
3. **验证三级**（见第 10 节）：状态 → 控件 → 值
4. **不信任返回值**：`upload_files` 成功 ≠ 图落地，`SELECTED` ≠ 值写进去
5. **失败要显式报错**：宁可 `raise`，不要静默当成成功（曾把 3 个空表单报成"完成"）
6. **保守优先**：不确定的选择宁可不填，让用户手工补——填错比不填更难发现

---

## 13. 用户偏好（合作中观察到的）

- 讨厌空等和冗长的等待日志，宁可快速失败给明确原因
- 要求"上传了但没落地"这类问题必须校验，不许信任日志
- 明确反对编造数据（如 SC 许可证号），宁可留空
- 标品类目选择走人工，避免选错标品导致规格错乱（方案 B 是他拍板的）
- 沟通风格：直接给结论和原因，不要客套

---

## 附：与 `使用说明.md` 的关系

- `使用说明.md`（15KB）：**给用户看的**操作手册，含命令、配置、常见问题、Windows 安装步骤
- 本文档：**给接手的 Agent 看的**技术交接，含架构、状态机、反直觉行为、失败模式

两份都要维护，改功能时同步更新。
