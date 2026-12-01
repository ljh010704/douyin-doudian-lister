# douyin-doudian-lister

抖音商城商品链接 → 抖店后台「商品发布」页，自动填写除价格外的所有字段，停在发布前一步，人工核对后发布。

私有项目。不对外分发。

---

## 安全边界

这四条是硬约束，写在代码里，不接受"顺手优化"：

- **永不填写价格**
- **永不点击「发布商品」**
- **默认不点「保存草稿」**（`config.json` 的 `save_draft` 控制）
- 不伪造签名、不绕过风控、不批量抓取、不导出 cookie

所有登录态来自本机浏览器会话，脚本不读取、不传输、不保存凭据。

---

## 快速开始

```bash
# 依赖
pip install requests websocket-client Pillow psutil pyinstaller

# 浏览器（独立 profile + 调试端口）
chrome --remote-debugging-port=9222 --disable-gpu --restore-last-session \
       --user-data-dir=%USERPROFILE%\chrome-cdp-profile

# 在浏览器里手动登录 douyin.com 和 fxg.jinritemai.com，然后
python 上货助手.py
```

图形界面：粘贴抖音分享链接（一行一个，最多 2 个并行）→ 点「开始上货」。

命令行批量：

```bash
# 修改 batch_test.py 顶部的 LINKS 后
python -u batch_test.py
```

打包成单文件 exe：

```bash
rm -rf build
python -m PyInstaller --noconfirm --onefile --windowed --name "上货助手" \
  --distpath dist --workpath build --specpath build "上货助手.py"
cp config.json dist/config.json
```

⚠ 打包前必须关掉正在运行的软件，否则 exe 被占用。注意 **Chrome 是软件的子进程，关软件会连带杀掉 Chrome**，所有开着的发布页标签会丢。

---

## 文档

| 文档 | 面向 | 内容 |
|---|---|---|
| `使用说明.md` | 使用者 | 完整操作手册：命令、配置、常见问题、Windows 安装 |
| `AGENT_HANDOVER.md` | 接手的开发者/AI | 技术交接：架构地图、页面状态机、反直觉行为、失败模式对照表 |

---

## 结构

```
doudian.py          核心：抖店发布页全流程（状态机、字段填写、图片校验）
cdp_client.py       Chrome DevTools Protocol 封装（原生 CDP，不用 Selenium）
douyin.py           抖音商品页采集
douyin_images.py    图片处理：转 jpg、生成 3:4 主图
word_guard.py       标题违禁词摘除 + 图片体检清单
main_video.py       ffmpeg 合成主图视频
上货助手.py          tkinter GUI（打包入口）
batch_test.py       命令行批量（调试入口）
config.json         业务配置
```

运行产物在 `dist/runs/<时间戳>_<序号>/`，含原图、处理图、`collected.json`、`fill_result.json`。该目录不入库。

---

## 已知限制

以下必须人工处理，脚本不做：

- 商品规格（口味/净含量）——平台是受控组件，自动化输入不成为正式规格标签
- 营养成份——需要食品包装图
- 食品生产许可证编号（SC）
- 价格
- 主图视频上传（文件会生成，上传动作手工）
- 标品类目的「产品名称」标品（人工选后点「续填已开页面」）

---

## 发布

二进制不进仓库历史。需要可执行文件时走 Release 附件：

```bash
gh release create v1.0.0 dist/上货助手.exe --title "v1.0.0" --notes "首个可用版本"
```
