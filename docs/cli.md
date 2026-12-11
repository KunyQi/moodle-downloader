# CLI 设置与流程

`python main.py`、`python -m moodle_scraper`、安装后的 `moodle-dl` 和便携包的 `moodle-dl.exe` 使用同一套参数。

Windows 便携包解压后，在终端运行 `./downloader/moodle-dl.exe --help`；与 GUI、MCP 入口共用旁边的 `_internal` 文件夹，无需安装 Python。便携包的 MCP 入口为 `moodle-agent.exe --library <输出目录>/.downloader/library.json`。

```powershell
python main.py --help
python main.py --show-config
python main.py 95383 --jobs standard --types pdf,ppt --all-names
python -m moodle_scraper --courses 95383,98120 --output ./materials --keywords lecture,notes
python main.py --config ./my-config.toml --show-config --lang en
```

- `--jobs low|standard|high` 对应同时下载 6／24／48 个文件；也可填写 1–64。原来的 `--workers` 保留。
- `--types pdf,ppt,word,.zip` 选择文件类型：`ppt` 包含 `.ppt` 和 `.pptx`，`word` 包含 `.doc` 和 `.docx`；带点的 `.ppt` 只选择这个扩展名。参数中明确填写的自定义扩展名会保留；`--types` 覆盖本次完整类型列表，禁止空值或通配符意外扩大范围。
- `--keywords lecture,notes` 接受任意关键词匹配；`--all-names` 明确关闭文件名筛选，仍保留文件类型限制。两者不能同时指定。
- `--output`／`-o` 设置本次保存位置，不搬移已有课件。路径有空格时加引号。
- `--browser auto|edge|chrome|firefox` 选择需要登录时打开的浏览器；`auto` 可覆盖配置中指定的浏览器。
- `--config` 读取指定 TOML，显式路径不存在或不是有效 TOML 时立即报错；`--show-config` 只查看本次实际设置。
- 命令行覆盖只用于本次运行，不写回配置；未提供的选项沿用配置。默认仍要求确认下载，只有显式 `--yes` 才跳过下载确认。
- `--plain` 直接输出到终端，`--tui` 使用全屏工作台；`--index [目录]` 仅建立本地索引。

终端布局：启动页采用左上紧凑品牌区，目录和操作同排；工作区以文件表格为主，配置压成两行上下文，多课程文件按课程分组，确认时收起已完成的扫描进度。窄窗口优先保留文件名和状态，隐藏类型和序号等次要列。

交互 TUI 启动页显示当前下载目录，可在开始前点击“选择下载目录”并输入或粘贴路径，Enter 确认、Esc 取消。新位置仅用于本次运行，不写回配置、不创建目录，也不触发登录。`--output` 提供初始值；启动页随后选择的新位置优先。

参数错误在认证、扫描和下载前报告；旧的课程 ID、`--workers`、`--browser`、`--lang`、`--index`、`--tui`、`--plain` 入口保持兼容。`--gui` 的参数直接交给桌面入口。


扫描与 GUI 使用同一套服务：按课程依次扫描与下载，文件名关键词和类型同时匹配；确认前仅预览，已存在的有效本地文件跳过。扫描显示真实阶段计数，下载失败自动尝试至多三次，校验成功后才提交文件。

子页面或文件信息读取失败会列出课程、来源链接和错误，保留已经找到的文件供确认。即使这些文件下载成功，扫描不完整仍返回 2；不会误报课程资料完整或没有匹配资料。请求超时遵循本次配置。

新课程目录包含课程 ID。CLI 的目录映射与资料库清单保存在所选输出根目录的 `.downloader/` 中，不改写 GUI 的偏好或目录关联。下载后为 MCP 更新资料清单；可使用 `python -m moodle_scraper.mcp_server --library <输出目录>/.downloader/library.json` 接入。`--index` 同时保留旧 `.moodle-index.json` 兼容入口。

EOF 不会同意下载；交互时直接 Enter 仍采用显示的确认默认值。只有显式 `--yes` 跳过确认，需要登录时仍须在浏览器完成学校验证。逐行模式结束后直接返回终端，不额外等待退出输入。退出码：0 完成或主动拒绝，1 运行失败（认证、扫描、索引等），2 参数错误或部分同步失败，130 中断。
