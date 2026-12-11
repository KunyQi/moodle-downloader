<div align="center">

# moodle-downloader

**同步 UNSW Moodle 课件，通过 MCP 向 Agent 提供本地资料。**
**Sync UNSW Moodle materials and provide local source files to your Agent through MCP.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-passing-brightgreen)](tests/)
[![MCP](https://img.shields.io/badge/MCP-ready-8A63D2)](#ai-revision)
[![Version](https://img.shields.io/badge/version-2.2.0-informational)](https://github.com/KunyQi/moodle-downloader/releases)

[中文版](#中文版) · [English Version](#english-version)

</div>

<div align="center">

**下载器 + 本地资料 MCP**　·　Okta SSO 登录　·　24 线程并行　·　中 / EN

</div>

> [!IMPORTANT]
> **使用声明 / Disclaimer**
>
> 本工具仅供学生下载**自己已选课程**的课件用于**离线学习**。请遵守你所在院校的 IT 可接受使用政策（IT Acceptable Use Policy）。
>
> This tool is intended **only** for students downloading materials from courses they are **enrolled in**, for **offline study**. Always comply with your institution's IT Acceptable Use Policy.

---

## 中文版

### 简介

`moodle-downloader` 是一个面向 UNSW Moodle（`moodle.telt.unsw.edu.au`）的课程资料下载器。它通过真实浏览器完成 Okta SSO 登录，自动列出你已选的课程，深度扫描课程页面里的 PDF、PPT 等文件，然后并行下载到本地。重复运行时只会补齐新增文件——把它当成课件的"同步"工具即可。

下载器通过本机 MCP 提供课程列表、资料搜索、原文和索引状态。复习计划、讲解与出题由你选择的外部 Agent 完成。

👉 **[跳到「接入 Agent（MCP）」](#ai-revision)**

<p align="center">
  <img src="assets/gui-home-zh.png" alt="底部 Dock 与双外观桌面 GUI：课程选择与同步（离线演示数据）" width="1000">
</p>

外观预览：[扁平](assets/gui-home-zh.png) · [拟物](assets/gui-home-tactile-zh.png) · [校徽启动页](assets/gui-welcome-tactile.png)。

### 工作原理

1. **浏览器登录** —— 优先检查应用保存的会话；需要时打开所选浏览器，完成 Moodle 登录
2. **选择课程** —— 自动列出你已选的全部课程，输入编号即可
3. **深度扫描** —— 遍历课程主页与子页面，挖出所有嵌套课件链接
4. **并行下载** —— 多线程同时下载，已有文件自动跳过，只补新增
5. **提供资料** —— 索引课件，通过 MCP 交给你选择的 Agent

### 亮点

- **Agent 资料接口（MCP）** —— 5 项工具提供课程、检索、总览、分页正文与索引刷新；稳定资料 ID、根目录边界和原文保持，复习由 Agent 组织
- **真实浏览器登录，支持 Okta SSO** —— 按需在浏览器中完成验证，有效会话保存在应用本机缓存中
- **自动列出已选课程** —— 从 Moodle 首页读取你的课程列表，按编号选择，或直接输入课程 ID
- **深度扫描** —— 除课程主页外，还会钻入子页面，找到别的工具漏掉的嵌套 / 内嵌文件
- **并行下载** —— 默认 24 线程（可通过 `config.toml` 或 `--workers` 调整）
- **原生桌面工具** —— 连接首页、底部 Dock、扁平与拟物双外观、多课程队列、扫描预览、失败重试；语言与外观即时切换，保留输入、勾选和后台任务；另保留 TUI 与纯文本入口
- **增量同步** —— 已存在于磁盘的文件自动跳过，随时重跑，只下新增
- **原子写入** —— 先写 `.part` 临时文件再重命名，绝不留下损坏的半成品
- **按关键词与扩展名过滤** —— 在 `config.toml` 中配置，只下你关心的文件
- **自动识别课程名** —— 文件保存到与课程同名的文件夹
- **中英双语界面**（v2.1.0 新增）—— `--lang en` 或配置文件一行切换
- **浏览器自动检测** —— Edge → Chrome → Firefox 依次尝试，也可用 `--browser` 指定其中一种
- **崩溃保护** —— 出错时控制台绝不闪退，错误信息完整可见
- **Windows 一键启动** —— 双击 `启动下载器.bat` 即可使用
- **隐私优先** —— 全程本地运行，不经手你的密码，不收集也不上传任何数据

### 安装

Windows 便携版：解压 `dist/downloader-windows-x64.zip`，打开 `downloader/downloader.exe`；命令行使用 `downloader/moodle-dl.exe --help`。保留同目录的 `_internal` 文件夹，无需安装 Python。

桌面源码版安装与启动：`python -m pip install -r requirements-gui.txt`，然后 `python -m moodle_scraper.gui`。详细功能与打包方法见 [桌面使用说明](docs/desktop.md)。下方依赖适用于原有命令行入口。

连接时先检查应用保存的 Moodle 会话，失效或不存在时打开浏览器登录窗口。自动模式依次尝试 Edge → Chrome → Firefox；显式指定后只使用所选浏览器。请在浏览器内完成学校要求的登录或验证，成功后的会话保存在本机以供后续连接使用。

需要 **Python 3.11+**。

```bash
git clone https://github.com/KunyQi/moodle-downloader.git
cd moodle-downloader
pip install -r requirements.txt
```

依赖：`requests`、`beautifulsoup4`、`selenium`、`rich`、`textual`。

另外需要至少一个浏览器驱动（与你的浏览器版本匹配）：

| 浏览器 | 驱动 |
| --- | --- |
| Edge | [msedgedriver](https://developer.microsoft.com/microsoft-edge/tools/webdriver/) |
| Chrome | [chromedriver](https://chromedriver.chromium.org/) |
| Firefox | [geckodriver](https://github.com/mozilla/geckodriver/releases) |

### 使用

```bash
python -m moodle_scraper.gui       # 原生桌面 GUI
python main.py --gui              # 桌面入口别名
python main.py                    # 自动登录 → 列出课程 → 选择下载
python main.py 98120              # 直接下载课程 98120
python main.py --browser chrome   # 指定浏览器 (chrome / edge / firefox)
python main.py --lang en          # 界面语言 (zh / en)
python main.py --workers 8        # 同时下载 8 个文件（旧参数保留）
python main.py --show-config      # 只查看本次设置，不登录
python main.py 98120 --jobs standard --types pdf,ppt --all-names
python -m moodle_scraper --courses 95383,98120 --output ./materials
python main.py --tui              # 强制使用全屏交互界面
python main.py --plain            # 使用逐行输出界面
```

参数与设置说明见 [CLI 使用说明](docs/cli.md)。命令行覆盖仅用于本次运行，不改写配置文件。

Windows 用户也可以直接双击 `启动下载器.bat` 打开桌面 GUI。

交互终端默认进入全屏 TUI。启动页按 Enter 开始；输入框支持序号、课程 ID 和确认回答，方向键可选择课程，Tab 切换焦点。`/help` 查看命令，`/retry` 再次运行当前任务，`/clear` 清空活动记录，`/quit` 或 Ctrl+C 退出。输出被重定向时自动使用逐行界面。

界面预览由实际应用离线渲染：`python scripts/gen_tui_assets.py`。

首次运行会打开浏览器窗口，在其中完成 Okta 登录即可；登录状态会保存在本地的 `moodle_cookies.json` 中，之后的运行通常无需再次登录。**该文件包含你的会话凭据，请勿提交到版本库或分享给他人。**

### 配置

编辑仓库根目录的 `config.toml`，重新运行即可生效：

```toml
[download]
max_workers = 24                          # 并行下载线程数

[filters]
file_keywords = ["lecture"]               # 文件名关键词（留空 = 全部接受）
file_extensions = [".pdf", ".ppt", ".pptx"]  # 扩展名白名单（留空 = 全部接受）

[ui]
language = "zh"                           # 界面语言: "zh" 或 "en"

[browser]
# browser = "chrome"                      # 留空 = 自动检测 (edge → chrome → firefox)
```

<a id="ai-revision"></a>

<a id="ai-revision"></a>
### 接入 Agent（MCP）

下载器提供本地资料，复习安排、总结与出题由外部 Agent 完成。本地资料功能无需 Moodle 登录。

```bash
python main.py --index   # 建立本地课件索引
```

在资料库统一管理默认目录和关联课程目录，再从 **Agent / MCP** 复制配置。便携版使用 `moodle-agent.exe --library <library.json绝对路径>`；源码版使用 Python 和包内 `moodle_scraper/mcp_entry.py` 的绝对路径。下载完成后发布共享索引，已连接的 MCP 在下一次查询时自动读取新版本；单根目录兼容入口 `--root` 保留。配置示例、参数边界和协议版本见 [Agent / MCP 使用说明](docs/agent.md)。

| 工具 | 作用 |
| --- | --- |
| `list_courses` | 本地课程与资料统计 |
| `search_materials` | 按名称和索引正文预览搜索，分页返回稳定 ID 与元数据 |
| `get_material_text` | 用 ID 或无歧义的已索引路径，分页读取原文 |
| `course_overview` | 按周次和类型返回分页资料总览 |
| `index_status` | 查看索引；`refresh=true` 发现新下载资料 |

搜索每页最多 200 条，正文每段最多 16,000 字符，Agent 按 `next_offset` 继续读取。只能读取配置根目录内已索引的支持格式，不能任意读取系统路径。PDF 正文提取使用可选 `pypdf`；扫描 PDF 或不支持的文档会明确说明无可提取正文。路径、机器字段及原文不自动翻译。

服务支持 stdio 和使用 `initialize` 的 MCP 2024-11-05 至 2025-11-25，未宣称支持 2026-07-28 的无握手模式。

### 测试

```bash
python -m pytest tests/ -q
```

全部 280+ 项测试完全离线运行——通过一个假 HTTP 客户端注入预设响应，不会碰真实网络。

### 工程质量

- 全量类型标注：所有函数参数与返回值均有类型注解
- HTTP 访问隐藏在一个 `Protocol` 接缝之后：扫描器与下载器只依赖接口，不依赖 `requests`，因此可以完全离线测试
- 单个文件或页面失败不会中断整批下载，失败项会在最终报告中列出

### 贡献

欢迎提 Issue 和 PR。提交前请：

1. 运行 `python -m pytest tests/ -q` 确保测试通过
2. 保持全量类型标注，新增外部依赖时沿用 `HttpClient` Protocol 接缝模式
3. 测试通过假 HTTP 客户端进行，不要访问真实网络
4. 用户可见文案一律通过 `moodle_scraper/i18n.py` 的 `t()` 取词，中英目录须同步更新

### 常见问题

<details>
<summary><b>Cookie 过期了怎么办？</b></summary>

工具会先检查应用保存的本地会话；需要登录时打开所选浏览器的登录窗口。按浏览器提示完成学校要求的登录或验证，新的会话会保存在本机以供后续连接使用。
</details>

<details>
<summary><b>文件下载到哪里了？</b></summary>

仓库目录下、以课程名自动命名的文件夹，例如 `PHYS1231_Higher_Physics_1B/`。重复运行只补新增文件，不会重复下载。
</details>

<details>
<summary><b>为什么有些文件没被扫描到？</b></summary>

检查 `config.toml` 的 `[filters]`。默认只保留文件名含 `lecture` 或后缀为 `.pdf/.ppt/.pptx` 的文件——把两个列表都设为 `[]` 即可下载全部文件。
</details>

<details>
<summary><b>我的账号信息安全吗？</b></summary>

登录发生在你本机弹出的真实浏览器窗口里，工具不经手你的密码；它只把会话 cookie 保存在本地 `moodle_cookies.json`（已被 `.gitignore` 排除），不收集、不上传任何数据。代码全部开源，欢迎审计。
</details>

<details>
<summary><b>AI 功能会把我的课件传到云端吗？</b></summary>

MCP 服务在本机运行，通过标准输入输出把请求到的资料交给你选择的 Agent 客户端，索引保存在本地。

需要留意的是：**当你让某个云端 AI（比如 Claude）读取这些内容时，被读到的那部分自然会发送给该服务商**——这取决于你用的是哪个 agent，与本工具无关。想完全离线，可以接本地模型。
</details>

<details>
<summary><b>没有 AI 也能用吗？</b></summary>

可以直接使用下载、扫描、过滤和本地索引；连接外部 Agent 是可选步骤。
</details>

### 许可证

[MIT](LICENSE)

---

**⭐ 如果它帮你省下了在 Moodle 里逐页点击的时间，欢迎点个 Star——这也是让更多同学发现它的最好方式。**

---

## English Version

### About

`moodle-downloader` is a course-material downloader for UNSW Moodle (`moodle.telt.unsw.edu.au`). It signs you in through a real browser window (Okta SSO), lists the courses you are enrolled in, deep-scans course pages for PDFs, PPTs and other files, and downloads them in parallel. Re-running it only fetches what's new — think of it as "sync" for your lecture materials.

The local MCP server supplies course lists, material search, original text and index status. Your external Agent handles study plans, explanation and quizzes.

👉 **[Jump to "Agent material access"](#ai-revision-en)**

<p align="center">
  <img src="assets/gui-home-en.png" alt="Native desktop tool with bottom dock, two appearances and course sync (offline demo data)" width="1000">
</p>

Appearance previews: [Flat](assets/gui-home-en.png) · [Tactile](assets/gui-home-tactile-en.png) · [Welcome](assets/gui-welcome-tactile.png).

### How it works

1. **Browser sign-in** — check the app’s saved session first, then open the selected browser to sign in to Moodle when needed
2. **Pick a course** — all your enrolled courses are listed automatically; just type a number
3. **Deep scan** — the course page and its sub-pages are crawled to surface every nested file link
4. **Parallel download** — multi-threaded downloads that skip anything already on disk
5. **Provide materials** — index local files and connect your chosen Agent through MCP

### Highlights

- **Agent material access (MCP)** — five tools for courses, search, overview, paged original text and index refresh; stable IDs and explicit root boundaries
- **Real-browser login with Okta SSO** — complete verification in the browser when needed; valid sessions are saved in the app’s local cache
- **Lists your enrolled courses** — read straight from the Moodle dashboard; pick by number or enter a course ID directly
- **Deep scan** — drills into course sub-pages to find nested / embedded files that other tools miss
- **Parallel downloads** — 24 threads by default (configurable via `config.toml` or `--workers`)
- **Native desktop tool** — Connection home, bottom dock, flat and tactile appearances, multi-course queue, scan preview and failed-item retry; switching language or appearance preserves input, selection and background work. TUI and plain output remain available
- **Incremental sync** — files already on disk are skipped; re-run anytime to fetch only what's new
- **Atomic writes** — downloads go to a `.part` temp file, then rename; no corrupt half-downloads, ever
- **Keyword and extension filters** — configure in `config.toml` to download only what you care about
- **Auto-detects the course name** — files are saved into a matching folder
- **Fully bilingual interface** (new in v2.1.0) — switch between Chinese and English with `--lang en` or one line of config
- **Browser auto-detect** — tries Edge → Chrome → Firefox, or select one with `--browser`
- **Crash guard** — the console never closes silently on error; you always see what went wrong
- **Windows one-click launcher** — double-click `启动下载器.bat` and go
- **Privacy-first** — everything runs locally; the tool never handles your password, collects nothing and uploads nothing

### Install

For the Windows portable edition, extract `dist/downloader-windows-x64.zip` and open `downloader/downloader.exe`, or run `downloader/moodle-dl.exe --help` in a terminal. Keep its `_internal` folder beside the executable. Python is not required; sign-in uses your installed browser.

For the desktop source edition, run `python -m pip install -r requirements-gui.txt`, then `python -m moodle_scraper.gui --language en`. See [Desktop guide](docs/desktop.md) for local storage, task behaviour and packaging. The installation below is for command-line entry points.

The app checks its saved Moodle session first and opens a browser sign-in window if it is missing or expired. Automatic mode tries Edge → Chrome → Firefox; an explicit selection uses only that browser. Complete any university sign-in or verification in the browser. The resulting session is saved locally for later connections.

Requires **Python 3.11+**.

```bash
git clone https://github.com/KunyQi/moodle-downloader.git
cd moodle-downloader
pip install -r requirements.txt
```

Dependencies: `requests`, `beautifulsoup4`, `selenium`, `rich`, `textual`.

You also need at least one WebDriver matching your browser:

| Browser | Driver |
| --- | --- |
| Edge | [msedgedriver](https://developer.microsoft.com/microsoft-edge/tools/webdriver/) |
| Chrome | [chromedriver](https://chromedriver.chromium.org/) |
| Firefox | [geckodriver](https://github.com/mozilla/geckodriver/releases) |

### Usage

```bash
python -m moodle_scraper.gui       # native desktop workspace
python main.py --gui              # desktop entry alias
python main.py                    # login → list courses → pick & download
python main.py 98120              # download course 98120 directly
python main.py --browser chrome   # force a browser (chrome / edge / firefox)
python main.py --lang en          # UI language (zh / en)
python main.py --workers 8        # 8 files at a time (compatible alias)
python main.py --show-config      # inspect settings without sign-in
python main.py 98120 --jobs standard --types pdf,ppt --all-names
python -m moodle_scraper --courses 95383,98120 --output ./materials
python main.py --tui              # force the full-screen interface
python main.py --plain            # use the line-by-line interface
```

See [CLI usage and preferences](docs/cli.md). Overrides apply only to this run and leave configuration files unchanged.

On Windows you can also just double-click `启动下载器.bat`.

The first run opens a browser window — complete the Okta login there. Your session is saved locally to `moodle_cookies.json`, so subsequent runs usually skip the login entirely. **That file holds your session credentials — never commit it or share it.**

### Configuration

Edit `config.toml` in the repo root; changes take effect on the next run:

```toml
[download]
max_workers = 24                          # parallel download threads

[filters]
file_keywords = ["lecture"]               # filename keywords (empty = accept all)
file_extensions = [".pdf", ".ppt", ".pptx"]  # extension whitelist (empty = accept all)

[ui]
language = "en"                           # UI language: "zh" or "en"

[browser]
# browser = "chrome"                      # empty = auto-detect (edge → chrome → firefox)
```

<a id="ai-revision-en"></a>

<a id="ai-revision-en"></a>
### Agent material access (MCP)

Downloader provides local source materials. Your external Agent handles study plans, explanation and quizzes. Local material access needs no Moodle sign-in.

```bash
python main.py --index   # index local course materials
```

Manage default and associated course directories in the library, then copy the generated **Agent / MCP** configuration. The portable entry is `moodle-agent.exe --library <absolute-library.json>`; the source entry uses Python plus the absolute package path `moodle_scraper/mcp_entry.py`. Downloads publish a shared index version that an existing MCP process picks up on its next query. The single-root `--root` entry remains compatible. See the [Agent / MCP guide](docs/agent.md) for configuration and protocol limits.

| Tool | Purpose |
| --- | --- |
| `list_courses` | Local courses and material counts |
| `search_materials` | Paged search over names and indexed text previews, with stable IDs and metadata |
| `get_material_text` | Bounded original-text reads by ID or unambiguous indexed path |
| `course_overview` | Paged course materials with inferred weeks and kinds |
| `index_status` | Index status; `refresh=true` discovers new downloads |

Search pages are limited to 200 items; text segments to 16,000 characters. Follow `next_offset` for more content. Reads are limited to indexed supported files inside the configured root. PDF extraction uses optional `pypdf`; unavailable text is reported explicitly. Paths, machine fields and original text are preserved.

The stdio server supports initialize-based MCP revisions from 2024-11-05 through 2025-11-25. It does not advertise the stateless 2026-07-28 revision.

### Tests

```bash
python -m pytest tests/ -q
```

All 280+ tests run fully offline — they inject pre-registered responses through a fake HTTP client and never touch the network.

### Engineering notes

- Fully type-annotated: every function parameter and return value carries a type hint
- HTTP access sits behind a `Protocol` seam: the scanner and downloader depend only on the interface, never on `requests`, which is what makes the test suite completely offline
- Per-item failure isolation: one bad page or file never aborts the batch; failures are listed in the final report

### Contributing

Issues and PRs are welcome. Before submitting:

1. Run `python -m pytest tests/ -q` and make sure everything passes
2. Keep full type annotations, and follow the `HttpClient` Protocol seam pattern when adding external dependencies
3. Write tests against the fake HTTP client — no real network access in tests
4. Route every user-visible string through `t()` in `moodle_scraper/i18n.py`, keeping the zh and en catalogs in sync

### FAQ

<details>
<summary><b>My cookies expired — what do I do?</b></summary>

The tool checks its saved local session first, then opens the selected browser’s sign-in window when needed. Complete any university login or verification prompts in the browser; the resulting session is saved locally for later connections.
</details>

<details>
<summary><b>Where do my files go?</b></summary>

Into a folder named after the course, right in the repo directory — e.g. `PHYS1231_Higher_Physics_1B/`. Re-running only fetches new files; nothing is downloaded twice.
</details>

<details>
<summary><b>Why are some files missing from the scan?</b></summary>

Check `[filters]` in `config.toml`. By default only filenames containing `lecture` or ending in `.pdf/.ppt/.pptx` are kept — set both lists to `[]` to download everything.
</details>

<details>
<summary><b>Is my account safe?</b></summary>

You log in inside a real browser window on your own machine — the tool never sees your password. It only stores the session cookie locally in `moodle_cookies.json` (already in `.gitignore`), collects nothing, and uploads nothing. The code is fully open source — audit away.
</details>

<details>
<summary><b>Do the AI features upload my materials to the cloud?</b></summary>

The MCP server runs locally and provides requested materials to the Agent client you choose over stdio. Its index stays on local disk.

Worth being clear about: **when you ask a cloud AI (Claude, for instance) to read that content, the parts it reads do go to that provider** — that follows from the agent you picked, not from this tool. Point it at a local model if you want to stay fully offline.
</details>

<details>
<summary><b>Can I use it without any AI?</b></summary>

Yes. Downloading, scanning, filtering and local indexing work independently. Connecting an external Agent is optional.
</details>

### License

[MIT](LICENSE)

---

**⭐ If this tool saved you from clicking through Moodle page by page, consider leaving a star — it's the best way to help other students find it.**
