# Desktop workspace / 桌面工作台

## 启动与职责

解压便携包，打开 `downloader.exe` 并保留相邻的 `_internal` 目录。`moodle-agent.exe` 是供外部 Agent 调用的 MCP stdio 服务。

源码运行：`python -m pip install -r requirements-gui.txt`，然后 `python -m moodle_scraper.gui`。双击 `启动下载器.bat` 也会打开 GUI。CLI/TUI 和 MCP 入口保留。

下载器负责 Moodle 登录、扫描、下载、文件校验，以及本地资料的索引、检索和正文读取。理解资料、制定复习计划和生成学习产物由外部 Agent 完成；应用不再提供内置复习计划、Obsidian 或 notebook 导出。

默认窗口 1180 × 780，最小 960 × 660。启动进入“连接 Moodle”首页；连接前，底部 Dock 仅显示“连接｜设置”。连接成功后，用 420ms 过渡展开为“课程｜任务｜资料｜设置”；课程入口从连接入口交叉淡入，任务和资料依次显现，设置保持同一控件与焦点。会话失效时反向收回。内容满宽、左对齐。顶部保留连接入口与中文 / EN；外观切换位于设置，选择立即生效并保存。课程页以单一主工作面呈现，次要动作可通过图标提示找到，保存路径在确认下载时展示。参见[设计规范](design.md)。

启动首页直接显示课件保存目录，可在连接前选择新位置；选择后记住该位置，只更新保存目录，不移动已有文件。

## 连接与同步

应用先检查本机保存的 Moodle 会话；缺失或失效时，在所选浏览器的新登录窗口完成登录及学校要求的验证。支持 Edge、Chrome、Firefox。自动模式按此顺序尝试，明确选择后只使用所选浏览器。准备过程及失败原因显示在界面中，可以取消等待或重试。连接通常进入课程页；已打开设置时保留设置页。

流程：勾选课程 → 扫描 → 预览文件与目标目录 → 确认下载。确认前不下载。课程依次处理，每门课内部并行下载，默认 24 线程。扫描显示当前课程、读取页面 / 子页面 / 解析资源 / 检查本地文件阶段，以及该阶段真实完成数。总数未知时显示等待条；不编造整体百分比、速度或 ETA。

每个可重试的文件最多尝试 **3 次（含首次）**，短暂等待后自动重试，显示当前次数；最终失败才计入失败数，任务允许部分成功。会话失效、取消和不可恢复的本地路径或权限错误直接反馈。结束后可以重试失败文件，保留此前确认的文件范围。

子页面或文件信息读取失败时，课程标为“扫描不完整”，详情列出失败来源及错误。已经找到的文件仍可确认下载；重新扫描成功后才清除警告。课程首页直接嵌入的附件也纳入扫描。网络请求使用设置中的请求超时。

下载先写 `.part`，完成格式结构校验后才原子替换目标。PDF 检查文档结构、页面及内容流，PPTX 检查 ZIP 完整性与演示文稿部件，旧版 PPT 检查 OLE 容器和必要流；网页、截断文件或格式不符不能作为成功文件保存。校验不代表远程版本最新，也不能保证任意第三方阅读器都兼容。

已有文件通过本地校验后跳过。旧文件若无效，会重新列为待下载；取得并验证正确文件后，旧内容保存在课程目录的 `.invalid-downloads`。下载或重试失败不会覆盖旧文件。

单课取消不影响后续课程；全局取消停止队列并停止派发新工作。在途请求返回或超时后清理临时文件。异常中断的任务等待手动重试，不自动恢复，没有暂停或断点续传。

修改保存目录或过滤规则会使旧扫描预览失效，须重新确认。新课程目录包含课程 ID，可关联已有目录，不自动移动或重命名已有资料。

## 资料库与 Agent 接入

本地资料按课程、类型和推测周次筛选，支持名称和可提取正文搜索；扫描版 PDF 仍可按文件名搜索。详情显示原路径、大小、时间和正文摘录，双击用系统应用打开。

资料页统一管理默认资料根目录与明确关联的课程目录，下载位置和索引遵循同一份清单，已有资料不自动搬移。下载提交后自动注册并发布新索引；首次连接后，已有资料也会在后台建立索引。手动“重建资料索引”用于修复，普通使用不需要额外建索引。

Agent 接入位于“设置 → 外部 Agent 与 MCP”，提供配置和连接命令，不重复管理目录或索引。源码配置指向包内 `mcp_entry.py` 的绝对路径；便携配置指向 `moodle-agent.exe`。二者使用 `--library` 指向同一清单，运行中的 MCP 查询自动加载已发布的新版本。独立 MCP 不要求 Moodle 登录；单根目录的 `--root` 入口保留兼容。

五个工具：`list_courses`、`search_materials`、`get_material_text`、`course_overview`、`index_status`。PDF 和 PPTX 正文分别带页码与幻灯片号，普通文本保留原文。旧 PPT、扫描 PDF、受保护文档及解析限额明确返回对应状态。名称和正文预览用于检索，不将预览搜索冒称为完整全文搜索。

原文件成功下载但索引失败时，保留下载成功状态及原文件，并单独提示重建索引。每次下载使用独立任务和批次 ID，取消、失败重试保留当次确认的文件范围；同一课程的历史执行不会相互覆盖。

## 交互与数据

语言切换保留输入、勾选、焦点和运行任务，课程名、文件名、路径与原文保持原样。`Ctrl+K` 搜索，`Tab` 移动焦点，`Space` 勾选，`Enter` 操作当前控件，`Esc` 仅关闭浮层。关闭窗口时若有任务，选择留在应用或取消任务并退出。

GUI 配置、会话、目录关联和历史保存在 Windows 应用数据目录（`MoodleDownloader/downloader`），首次从项目配置初始化。GUI 设置不改写项目 `config.toml`，CLI/TUI 仍使用项目配置。Cookie 不进入源码仓库或便携包。

## 构建与离线验收

```powershell
python -m pip install -r requirements-build.txt
python scripts/build_desktop.py
python scripts/verify_desktop.py
python scripts/verify_frozen_browsers.py
```

输出 `dist/downloader/` 和 `dist/downloader-windows-x64.zip`，包含 Qt/QML、图标、品牌资产、Python 运行时与 MCP 服务。构建清理独立缓存，验收核对内嵌代码、QML、ZIP 完整性及会话排除，并在没有系统 Python 路径的环境验证界面和 MCP。

若旧版正在运行，可给构建和验收命令都添加 `--dist-dir dist/reviewed-2026-11-18`，将新版输出到独立目录。本轮修复与离线验证记录见[代码审查报告](code-review-2026-11-18.md)。

浏览器验收启动便携 EXE，使用临时配置和 localhost 页面检查驱动；不读取日常浏览器或真实 Moodle 会话。真实学校登录和远程下载仍需要实际学校环境验证。

`scripts/gen_gui_assets.py` 使用明确标记的离线数据生成中英文、双外观及 100% / 125% / 150% 缩放截图。

## English quick guide

Open `downloader.exe`, connect Moodle, select courses, scan, review files and confirm the queue. Home and Settings are always available. Before connection the dock contains Connect and Settings. A 420ms transition expands it to Courses, Tasks, Materials and Settings after connection, and reverses on session expiry. Language and appearance changes preserve input and running work.

Scanning shows real course and phase counts; an unknown total uses an indeterminate indicator. Each retryable download gets at most three attempts including the first. Only final failures count. Files are structurally checked before atomic replacement, and invalid originals are preserved until a valid replacement is available. Existing local files are checked without claiming remote freshness.

Failed pages or metadata produce an incomplete-scan warning with source details. Available files can still be reviewed and downloaded; a successful rescan clears the warning. Direct attachments on the course homepage are included, and requests use the configured timeout.

The app supplies materials through five MCP tools: list courses, search, read text, inspect a course and refresh the index. Your external Agent handles understanding, revision planning and generated study outputs. Copy the client configuration from Settings → Agent setup; portable builds use the bundled `moodle-agent.exe`. The source launcher works from any client working directory. Standalone MCP does not require a Moodle connection.
