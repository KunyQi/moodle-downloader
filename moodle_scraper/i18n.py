"""
downloader — 国际化（中/英文案目录）

⚠️ 免责声明: 本工具仅供学生下载本人已注册课程的课件。
Disclaimer: For students to download their own course materials only.
"""
from __future__ import annotations

DEFAULT_LANGUAGE = "zh"

_ZH: dict[str, str] = {
    # ── 顶层流程 ──
    "app.press_enter_exit": "按 Enter 键退出...",
    "app.user_interrupt": "用户中断",
    "app.unexpected_error": "发生未预料的错误：",
    "lang.unsupported": "不支持的语言: {lang}，已使用默认语言 (zh / en)",

    # ── 认证 ──
    "auth.cookie_expired": "Cookie 已过期，需要重新登录",
    "auth.cached_valid": "已恢复 Moodle 会话",
    "auth.login_required": "请连接 Moodle 以获取课程",
    "auth.validation_failed": "暂时无法验证会话：{error}",
    "auth.session_expired": "会话已失效，请重新连接 Moodle",
    "auth.no_credentials": "无法获取有效的登录凭据",
    "auth.cookies_cleared": "已清除本地 Cookie",
    "auth.unsupported_browser": "不支持的浏览器: {browser}，可选: {options}",
    "auth.no_browser": (
        "未检测到可用浏览器。请安装以下任一 WebDriver：\n"
        "  - Chrome:  https://chromedriver.chromium.org/\n"
        "  - Edge:    https://developer.microsoft.com/en-us/microsoft-edge/tools/webdriver/\n"
        "  - Firefox: https://github.com/mozilla/geckodriver/releases"
    ),
    "auth.preparing_browser": "正在准备浏览器与登录组件…",
    "auth.browser_start_failed": "无法启动 {browser}：{error}",
    "auth.launching_browser": "正在唤起 {browser} 浏览器进行身份验证...",
    "auth.complete_login": "请在弹出的浏览器中完成登录和 Okta 验证",
    "auth.auto_continue": "登录成功后无需操作，脚本将自动接管...",
    "auth.login_success": "登录成功！Cookie 已安全保存",
    "auth.login_timeout": "登录等待超时，请重新运行",
    "auth.browser_error": "浏览器调用失败: {error}",

    # ── 扫描 ──
    "scanner.session_expired": "⚠️ 登录状态已过期，请重新登录",
    "scanner.subpage_failed": "部分资料页面读取失败",
    "scanner.metadata_failed": "文件信息读取失败",
    "scanner.incomplete": "扫描不完整，请重新扫描此课程",
    "cli.flow_scan_warning": "{course} · {name}\n{reason}\n{url}\n{error}",

    # ── 下载 ──
    "library.index_failed": '原文件已保存，但资料索引更新失败；可在资料页重建索引。',
    "downloader.queue_summary": "共 {total} 个目标，{existing} 个已存在，{pending} 个待下载",
    "downloader.progress": "{done}/{total} — 已成功 {ok} 个",
    "downloader.invalid_response": "返回的是网页，无法提取真实文件链接；请重新连接 Moodle 后重试",
    "downloader.invalid_format": "返回的文件格式不正确，未保存；请重新扫描后重试",

    "downloader.file_queued": '等待下载：{name}',
    "downloader.file_downloading": '正在下载：{name}（第 {attempt}/{max_attempts} 次）',
    "downloader.file_validating": '正在校验：{name}',
    "downloader.file_retrying": '下载未成功，正在重试：{name}（第 {attempt}/{max_attempts} 次）',
    "downloader.file_complete": '文件完成：{name}',
    "downloader.file_failed": '文件下载失败：{name}（已尝试 {attempt}/{max_attempts} 次）',
    "downloader.file_cancelled": '文件已取消：{name}',
    "downloader.request_failed": '网络请求失败，请检查连接后重试',
    "downloader.local_error": '无法写入本地文件，请检查目录、权限与可用空间',
    "downloader.path_assignments_invalid": "无法读取课件的文件名记录：{path}",
    "downloader.protected_document": '文件已加密，无法完成可用性校验',
    "downloader.validation_limit": '文件超出校验资源限制，未作为可用文件保存',

    # ── 主流程 ──
    "flow.confirm_login": "打开浏览器登录 UNSW Moodle？",
    "flow.cancelled": "已取消",
    "flow.auth_failed_title": "认证失败",
    "flow.auth_failed_detail": "无法获取有效的登录凭据",
    "flow.detecting_course": "正在识别课程 {course_id}...",
    "flow.scanning": "正在扫描课件文件...",
    "flow.scan_failed_title": "扫描失败",
    "flow.no_resources": "未找到任何课件资源",
    "flow.confirm_download": "共 {count} 个文件，确认下载？",
    "flow.downloading": "下载中...",
    "flow.no_courses_title": "无课程",
    "flow.no_courses_detail": "未找到任何课程",
    "flow.enrolled_title": "你注册了 {count} 门课程",
    "flow.invalid_range_title": "参数无效",
    "flow.invalid_range_detail": "扫描范围无效，请使用: --discover 起始ID-结束ID",
    "flow.discover_scanning": "扫描中...",
    "flow.discover_trying": "正在试 ID {course_id}...",
    "flow.discover_none_title": "无发现",
    "flow.discover_none_detail": "范围 {start}～{end} 内未找到可访问的课程",
    "flow.discover_found_title": "发现 {count} 门可访问的课程",

    # ── 学习 / Agent 集成 ──
    "study.indexing": "正在索引本地课件 {root}...",
    "study.index_done": "已索引 {courses} 门课程、{files} 个文件",
    "study.index_saved": "索引已保存到 {path}",
    "study.no_materials": "未找到任何已下载的课件，请先下载课程",
    "study.mcp_hint": "Agent 接入: python -m moodle_scraper.mcp_server",
    "study.failed_title": "操作失败",

    # ── 课程选择表格 ──
    "table.course_name": "课程名称",
    "table.course_id": "课程 ID",
    "table.pick_prompt": "输入序号选课，或直接输入课程 ID（回车退出）: ",
    "table.pick_invalid": "请输入数字序号或有效的课程 ID",

    # ── 全屏 TUI ──
    "tui.header_context": "UNSW Moodle  /  v{version}",
    "tui.ready": "待开始",
    "tui.running": "运行中",
    "tui.waiting": "等待输入",
    "tui.finished": "已完成",
    "tui.failed": "需要处理",
    "tui.welcome_title": "课程资料工作台",
    "tui.welcome_detail": "登录、选择课程，同步你的学习资料。",
    "tui.start_prompt": "准备好后，按 Enter 开始",
    "tui.start_placeholder": "开始新会话…",
    "tui.command_placeholder": "输入 /help 查看命令…",
    "tui.answer_placeholder": "在此输入并按 Enter 提交…",
    "tui.running_prompt": "任务在后台运行 · /help 查看命令",
    "tui.finished_prompt": "会话已结束 · /retry 再次运行 · /quit 退出",
    "tui.session_start": "开始会话 · {workers} 线程",
    "tui.key_hint": "enter 提交   ↑↓ 选择 / 历史   tab 切换   ctrl+c 退出   /help 命令",
    "tui.compact_key_hint": "↵ 提交  ^C 退出",
    "tui.help": "/help   查看命令\n/retry  再次运行当前任务\n/clear  清空活动记录\n/quit   退出工作台\n\n选课时可输入序号或课程 ID，也可用方向键和 Enter 选择。",
    "tui.already_running": "当前任务仍在运行。",
    "tui.unknown_command": "无法识别 {command}，输入 /help 查看命令。",
    "tui.summary": "{total} 个文件 · 新增 {new} · 已有 {skipped} · 失败 {failed}",

    # ── Rich UI ──
    "ui.app_name": "downloader",
    "ui.brand_name": "UNSW SYDNEY",
    "ui.brand_tagline": "AU #1 Uni",
    "ui.brand_motto": "Scientia Corde Manu et Mente",
    "ui.brand_motto_translation": "以心、手与脑求知",
    "ui.brand_subtitle": "Moodle 课件工作台",
    "ui.context_course": "课程  {course}",
    "ui.context_id": "ID  {course_id}",
    "ui.context_output": "保存至  {save_dir}",
    "ui.shortcut_hint": "Ctrl+C 中断",
    "ui.col_type": "类型",
    "ui.file_type": "文件",
    "ui.welcome_sub": (
        "课程  {course}   ·   ID  {course_id}   ·   "
        "并行  {workers} 线程   ·   保存至  {save_dir}/"
    ),
    "ui.scan_title": "发现  {count}  个文件",
    "ui.col_filename": "文件名",
    "ui.col_status": "状态",
    "ui.pending": "待下载",
    "ui.more_files": "… 还有 {count} 个文件",
    "ui.card_total": "总目标",
    "ui.card_new": "新增",
    "ui.card_skipped": "已有",
    "ui.card_failed": "失败",
    "ui.report_title": "下载报告",
    "ui.failed_list_title": "失败列表",
    "ui.up_to_date": "资料已是最新，无需更新！",
    "ui.added_files": "成功新增  {count}  个文件",
    "ui.dash_status_init": "初始化",
    "ui.dash_threads": "{count} 线程",
    "ui.dash_courses": "可访问 {count} 门课程",
    "ui.dash_save_dir": "保存至 {save_dir}/",
    "ui.dash_continue": "按 Enter 键继续",
}

_EN: dict[str, str] = {
    # ── Top-level flow ──
    "app.press_enter_exit": "Press Enter to exit...",
    "app.user_interrupt": "Interrupted by user",
    "app.unexpected_error": "An unexpected error occurred:",
    "lang.unsupported": "Unsupported language: {lang} — falling back to default (zh / en)",

    # ── Auth ──
    "auth.cookie_expired": "Cookies expired — you need to log in again",
    "auth.cached_valid": "Moodle session restored",
    "auth.login_required": "Connect Moodle to load your courses",
    "auth.validation_failed": "Could not verify the session: {error}",
    "auth.session_expired": "Your session expired. Please reconnect Moodle",
    "auth.no_credentials": "Could not obtain valid login credentials",
    "auth.cookies_cleared": "Local cookies cleared",
    "auth.unsupported_browser": "Unsupported browser: {browser}. Options: {options}",
    "auth.no_browser": (
        "No usable browser detected. Please install one of these WebDrivers:\n"
        "  - Chrome:  https://chromedriver.chromium.org/\n"
        "  - Edge:    https://developer.microsoft.com/en-us/microsoft-edge/tools/webdriver/\n"
        "  - Firefox: https://github.com/mozilla/geckodriver/releases"
    ),
    "auth.preparing_browser": "Preparing the browser and sign-in components…",
    "auth.browser_start_failed": "Could not start {browser}: {error}",
    "auth.launching_browser": "Launching {browser} for authentication...",
    "auth.complete_login": "Complete the login and Okta verification in the browser window",
    "auth.auto_continue": "Once logged in, no further action is needed — the script takes over automatically...",
    "auth.login_success": "Login successful! Cookies saved securely",
    "auth.login_timeout": "Timed out waiting for login — please run again",
    "auth.browser_error": "Browser launch failed: {error}",

    # ── Scanner ──
    "scanner.session_expired": "⚠️ Session expired — please log in again",
    "scanner.subpage_failed": "Some material pages could not be read",
    "scanner.metadata_failed": "File information could not be read",
    "scanner.incomplete": "Scan incomplete; rescan this course",
    "cli.flow_scan_warning": "{course} · {name}\n{reason}\n{url}\n{error}",

    # ── Downloader ──
    "library.index_failed": 'Original files were saved, but the library index could not be updated. Rebuild it from Materials.',
    "downloader.queue_summary": "{total} targets — {existing} already exist, {pending} to download",
    "downloader.progress": "{done}/{total} — {ok} succeeded",
    "downloader.invalid_response": "The response is a web page without a file link. Reconnect Moodle and retry",
    "downloader.invalid_format": "The response has the wrong file format and was not saved. Scan again and retry",

    "downloader.file_queued": 'Queued: {name}',
    "downloader.file_downloading": 'Downloading: {name} (attempt {attempt}/{max_attempts})',
    "downloader.file_validating": 'Validating: {name}',
    "downloader.file_retrying": 'Retrying: {name} (attempt {attempt}/{max_attempts})',
    "downloader.file_complete": 'File complete: {name}',
    "downloader.file_failed": 'File failed: {name} ({attempt}/{max_attempts} attempts used)',
    "downloader.file_cancelled": 'File cancelled: {name}',
    "downloader.request_failed": 'The network request failed. Check your connection and retry.',
    "downloader.local_error": 'Cannot write the local file. Check the folder, permissions and free space.',
    "downloader.path_assignments_invalid": "Cannot read the saved download filenames: {path}",
    "downloader.protected_document": 'The document is encrypted and cannot be validated.',
    "downloader.validation_limit": 'The file exceeds validation resource limits and was not saved as a valid document.',

    # ── Main flow ──
    "flow.confirm_login": "Open a browser to log in to UNSW Moodle?",
    "flow.cancelled": "Cancelled",
    "flow.auth_failed_title": "Authentication failed",
    "flow.auth_failed_detail": "Could not obtain valid login credentials",
    "flow.detecting_course": "Identifying course {course_id}...",
    "flow.scanning": "Scanning for course files...",
    "flow.scan_failed_title": "Scan failed",
    "flow.no_resources": "No course resources found",
    "flow.confirm_download": "{count} files found. Download now?",
    "flow.downloading": "Downloading...",
    "flow.no_courses_title": "No courses",
    "flow.no_courses_detail": "No courses were found",
    "flow.enrolled_title": "You are enrolled in {count} courses",
    "flow.invalid_range_title": "Invalid arguments",
    "flow.invalid_range_detail": "Invalid scan range. Use: --discover START-END",
    "flow.discover_scanning": "Scanning...",
    "flow.discover_trying": "Trying ID {course_id}...",
    "flow.discover_none_title": "Nothing found",
    "flow.discover_none_detail": "No accessible courses found in range {start}-{end}",
    "flow.discover_found_title": "Found {count} accessible courses",

    # ── Study / agent integration ──
    "study.indexing": "Indexing local materials in {root}...",
    "study.index_done": "Indexed {courses} courses, {files} files",
    "study.index_saved": "Index saved to {path}",
    "study.no_materials": "No downloaded materials found — download a course first",
    "study.mcp_hint": "Agent access: python -m moodle_scraper.mcp_server",
    "study.failed_title": "Operation failed",

    # ── Course picker table ──
    "table.course_name": "Course Name",
    "table.course_id": "Course ID",
    "table.pick_prompt": "Enter a number to pick a course, or type a course ID (Enter to quit): ",
    "table.pick_invalid": "Please enter a list number or a valid course ID",

    # ── Full-screen TUI ──
    "tui.header_context": "UNSW Moodle  /  v{version}",
    "tui.ready": "Ready",
    "tui.running": "Running",
    "tui.waiting": "Awaiting input",
    "tui.finished": "Complete",
    "tui.failed": "Needs attention",
    "tui.welcome_title": "Your course workspace",
    "tui.welcome_detail": "Sign in, pick a course, sync your materials.",
    "tui.start_prompt": "Press Enter when you are ready",
    "tui.start_placeholder": "Start a new session…",
    "tui.command_placeholder": "Type /help for commands…",
    "tui.answer_placeholder": "Type your answer and press Enter…",
    "tui.running_prompt": "Task running in the background · /help for commands",
    "tui.finished_prompt": "Session finished · /retry to run again · /quit to exit",
    "tui.session_start": "Session started · {workers} workers",
    "tui.key_hint": "enter submit   ↑↓ select / history   tab focus   ctrl+c quit   /help commands",
    "tui.compact_key_hint": "↵ submit  ^C quit",
    "tui.help": "/help   Show commands\n/retry  Run the current task again\n/clear  Clear activity\n/quit   Exit the workspace\n\nPick a course by number or course ID, or use arrow keys and Enter.",
    "tui.already_running": "A task is already running.",
    "tui.unknown_command": "Unknown command: {command}. Type /help for commands.",
    "tui.summary": "{total} files · {new} new · {skipped} existing · {failed} failed",

    # ── Rich UI ──
    "ui.app_name": "downloader",
    "ui.brand_name": "UNSW SYDNEY",
    "ui.brand_tagline": "AU #1 Uni",
    "ui.brand_motto": "Scientia Corde Manu et Mente",
    "ui.brand_motto_translation": "Knowledge by Heart, Hand and Mind",
    "ui.brand_subtitle": "Moodle course materials",
    "ui.context_course": "Course  {course}",
    "ui.context_id": "ID  {course_id}",
    "ui.context_output": "Saving to  {save_dir}",
    "ui.shortcut_hint": "Ctrl+C to cancel",
    "ui.col_type": "Type",
    "ui.file_type": "FILE",
    "ui.welcome_sub": (
        "Course  {course}   ·   ID  {course_id}   ·   "
        "{workers} threads   ·   Saving to  {save_dir}/"
    ),
    "ui.scan_title": "Found  {count}  files",
    "ui.col_filename": "File Name",
    "ui.col_status": "Status",
    "ui.pending": "Pending",
    "ui.more_files": "… {count} more files",
    "ui.card_total": "Total",
    "ui.card_new": "New",
    "ui.card_skipped": "Existing",
    "ui.card_failed": "Failed",
    "ui.report_title": "Download Report",
    "ui.failed_list_title": "Failed Items",
    "ui.up_to_date": "Everything is already up to date!",
    "ui.added_files": "Added  {count}  new files",
    "ui.dash_status_init": "Initializing",
    "ui.dash_threads": "{count} threads",
    "ui.dash_courses": "{count} accessible courses",
    "ui.dash_save_dir": "Saving to {save_dir}/",
    "ui.dash_continue": "Press Enter to continue",
}

_CLI_MESSAGES: dict[str, tuple[str, str]] = {
    "cli.description": ("下载、校验并整理 Moodle 课程资料。命令行覆盖仅用于本次运行。", "Download, validate and organise Moodle materials. Overrides apply only to this run."),
    "cli.examples": ("示例：\n  python main.py 95383 --jobs standard --types pdf,ppt --all-names\n  python -m moodle_scraper --courses 95383,98120 --output ./materials\n  python main.py --show-config --lang en\n  python main.py --gui", "Examples:\n  python main.py 95383 --jobs standard --types pdf,ppt --all-names\n  python -m moodle_scraper --courses 95383,98120 --output ./materials\n  python main.py --show-config --lang en\n  python main.py --gui"),
    "cli.arguments": ("课程", "Courses"),
    "cli.options": ("选项", "Options"),
    "cli.course_help": ("课程 ID，或逗号分隔的多个 ID；留空时从课程列表选择", "Course ID or comma-separated IDs; omit to choose from your courses"),
    "cli.courses_help": ("选择多门课程，例如 95383,98120", "Choose multiple courses, for example 95383,98120"),
    "cli.jobs_help": ("同时下载数量 1–64；low=6、standard=24（推荐）、high=48", "Files at a time: 1–64, or low=6, standard=24 (recommended), high=48"),
    "cli.types_help": ("文件类型：pdf、ppt、word 或自定义扩展名，用逗号分隔", "Comma-separated file types: pdf, ppt, word or custom extensions"),
    "cli.keywords_help": ("文件名包含任意关键词；多个词用逗号分隔", "Match any word in the file name; separate words with commas"),
    "cli.all_names_help": ("关闭文件名筛选，保留所选文件类型限制", "Accept any file name while keeping the selected file types"),
    "cli.output_help": ("资料保存位置；已有文件不会移动", "Download folder; existing files are not moved"),
    "cli.config_help": ("读取指定 TOML 配置；不改写配置文件", "Read preferences from this TOML file without modifying it"),
    "cli.show_config_help": ("查看本次实际设置，不登录、不扫描或下载", "Show effective settings without sign-in, scanning or downloads"),
    "cli.yes_help": ("明确同意下载，跳过下载确认", "Explicitly approve downloads without asking for confirmation"),
    "cli.browser_help": ("需要登录时使用的浏览器；auto 自动选择", "Browser used when sign-in is needed; auto selects automatically"),
    "cli.lang_help": ("界面语言，支持 zh / en 及已有语言别名", "Interface language: zh / en and existing language aliases"),
    "cli.index_help": ("建立本地资料索引，无需登录；目录默认当前目录", "Index local materials without sign-in; defaults to the current folder"),
    "cli.tui_help": ("使用全屏终端工作台", "Use the full-screen terminal workspace"),
    "cli.plain_help": ("直接在终端显示结果", "Print directly in the terminal"),
    "cli.jobs_invalid": ("同时下载数量须为 1–64，或 low / standard / high。", "Use 1–64 files at a time, or low / standard / high."),
    "cli.course_invalid": ("课程 ID 必须是大于 0 的 1–12 位数字；多个 ID 用逗号分隔。", "Course IDs must be 1–12 digits, greater than zero; separate multiple IDs with commas."),
    "cli.types_invalid": ("至少选择一种有效格式，例如 pdf,ppt 或 .pdf,.zip；不支持空值或通配符。", "Choose at least one format, for example pdf,ppt or .pdf,.zip; empty values and wildcards are not supported."),
    "cli.keywords_invalid": ("请输入关键词；不限文件名请使用 --all-names。", "Enter a word, or use --all-names to accept any file name."),
    "cli.output_invalid": ("保存位置必须是有效目录路径，不能是已有文件。", "Use a valid folder path, not an existing file."),
    "cli.config_invalid": ("无法读取有效的 TOML 配置：{path}", "Cannot read a valid TOML configuration: {path}"),
    "cli.range_invalid": ("课程范围应为 start-end，且 0 < start ≤ end。", "Use start-end with 0 < start ≤ end."),
    "cli.course_conflict": ("课程 ID 与 --courses 只需指定一种。", "Use either positional course IDs or --courses, not both."),
    "cli.discovery_conflict": ("--discover 不能与指定课程 ID 同时使用。", "--discover cannot be combined with explicit course IDs."),
}
_ZH.update({key: pair[0] for key, pair in _CLI_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _CLI_MESSAGES.items()})

_ZH.update({
    "cli.settings_title": "本次运行设置",
    "cli.settings_output": "保存位置：{path}",
    "cli.settings_jobs": "同时下载：{count} 个文件",
    "cli.settings_browser": "登录浏览器：{browser}",
    "cli.settings_types": "文件类型：{types}",
    "cli.settings_keywords": "文件名筛选：{keywords}",
    "cli.settings_auto_browser": "自动选择（优先 Edge）",
    "cli.settings_all_types": "全部文件类型",
    "cli.settings_any_name": "不限文件名",
    "cli.preview_existing": "已存在（跳过）",
    "ui.up_to_date": "本次没有新增文件。",
})
_EN.update({
    "cli.settings_title": "Settings for this run",
    "cli.settings_output": "Save folder: {path}",
    "cli.settings_jobs": "Files at a time: {count}",
    "cli.settings_browser": "Sign-in browser: {browser}",
    "cli.settings_types": "File types: {types}",
    "cli.settings_keywords": "File-name filter: {keywords}",
    "cli.settings_auto_browser": "Automatic (Edge first)",
    "cli.settings_all_types": "All file types",
    "cli.settings_any_name": "Any file name",
    "cli.preview_existing": "Existing (skip)",
    "ui.up_to_date": "No new files this run.",
})

_CLI_FLOW_MESSAGES: dict[str, tuple[str, str]] = {'cli.flow_pick_courses': ('输入序号或课程 ID，多个用逗号分隔（回车退出）：',
                           'Enter course numbers or IDs, separated by commas (Enter to exit):'),
 'cli.flow_scan_course': ('{course} · {stage}', '{course} · {stage}'),
 'cli.flow_stage_loading': ('读取课程页面', 'Loading course page'),
 'cli.flow_stage_subpages': ('读取子页面', 'Reading linked pages'),
 'cli.flow_stage_metadata': ('识别资料文件', 'Resolving material files'),
 'cli.flow_stage_local_files': ('检查本地文件', 'Checking local files'),
 'cli.flow_download_course': ('{course} · 下载与校验', '{course} · Downloading and validating'),
 'cli.flow_course_folder': ('{course} → {path}', '{course} → {path}'),
 'cli.flow_preview_counts': ('待下载 {pending} 个 · 已存在 {existing} 个',
                             '{pending} to download · {existing} existing'),
 'cli.flow_confirm_pending': ('确认下载 {count} 个新文件？', 'Download {count} new files?'),
 'cli.flow_filter_hint': ('请检查文件类型和关键词；--all-names 可关闭文件名筛选。',
                          'Check file types and keywords; --all-names turns the file-name filter off.'),
 'cli.flow_download_failed': ('下载未完成', 'Download could not complete'),
 'cli.flow_retry_hint': ('处理连接或目录问题后，重新运行同一命令即可重试；已有文件会跳过。',
                         'Resolve connection or folder issues and rerun the same command; existing files '
                         'are skipped.'),
 'cli.flow_mcp_library': ('Agent 接入：{command}', 'Agent setup: {command}')}
_ZH.update({key: pair[0] for key, pair in _CLI_FLOW_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _CLI_FLOW_MESSAGES.items()})

_CLI_FINAL_MESSAGES = {'cli.flow_index_failed': ('资料已保存，但索引更新失败；请运行 {command}。',
                           'Materials were saved but indexing failed; run {command}.'),
 'ui.dash_threads': ('同时下载 {count} 个', '{count} files at a time'),
 'tui.session_start': ('开始会话 · 同时下载 {workers} 个文件', 'Starting session · {workers} files at a time')}
_ZH.update({key: pair[0] for key, pair in _CLI_FINAL_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _CLI_FINAL_MESSAGES.items()})

_ZH["cli.summary_unfinished"] = "未完成"
_EN["cli.summary_unfinished"] = "unfinished"

_TUI_STARTUP_MESSAGES = {
    "tui.folder_label": ("下载到", "Download to"),
    "tui.choose_folder": ("选择下载目录", "Choose folder"),
    "tui.choose_folder_short": ("目录", "Folder"),
    "tui.start_action": ("开始", "Start"),
    "tui.folder_title": ("选择下载目录", "Download folder"),
    "tui.folder_cancel": ("取消", "Cancel"),
    "tui.folder_use": ("选择", "Use"),
    "tui.folder_required": ("请输入保存目录。", "Enter a download folder."),
    "tui.folder_is_file": ("此路径是文件，请选择目录。", "This path is a file. Choose a folder."),
    "tui.folder_invalid": ("此目录路径无效，请重新选择。", "Choose a valid folder path."),
}
_ZH.update({key: pair[0] for key, pair in _TUI_STARTUP_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _TUI_STARTUP_MESSAGES.items()})

_TUI_LAYOUT_MESSAGES = {
    "tui.header_context": ("Moodle / v{version}", "Moodle / v{version}"),
    "tui.welcome_title": ("下载课程资料", "Download course materials"),
    "tui.welcome_detail": ("选择保存位置，然后开始。", "Choose your folder, then start."),
    "tui.choose_folder": ("更改目录", "Change folder"),
    "tui.choose_folder_short": ("目录", "Folder"),
    "tui.start_action": ("开始", "Start"),
    "tui.start_placeholder": ("/help 查看命令", "Type /help for commands"),
    "tui.key_hint": ("Enter 提交  ·  Tab 切换  ·  /help 帮助  ·  Ctrl+C 退出", "Enter submit  ·  Tab focus  ·  /help commands  ·  Ctrl+C quit"),
}
_ZH.update({key: pair[0] for key, pair in _TUI_LAYOUT_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _TUI_LAYOUT_MESSAGES.items()})

_TUI_WORKSPACE_MESSAGES = {
    "tui.workspace_parallel": ("并发 {count}", "{count} at a time"),
    "tui.workspace_names": ("名称：{words}", "Names: {words}"),
    "tui.workspace_destination": ("保存到  {path}", "Save to  {path}"),
    "tui.workspace_courses": ("{count} 门课程", "{count} courses"),
    "tui.workspace_group_count": ("{count} 个文件", "{count} files"),
    "tui.workspace_exists": ("已有", "Exists"),
    "tui.workspace_pending": ("待下载", "Pending"),
}
_ZH.update({key: pair[0] for key, pair in _TUI_WORKSPACE_MESSAGES.items()})
_EN.update({key: pair[1] for key, pair in _TUI_WORKSPACE_MESSAGES.items()})

CATALOGS: dict[str, dict[str, str]] = {"zh": _ZH, "en": _EN}

# 语言别名 → 规范代码
_ALIASES: dict[str, str] = {
    "zh": "zh", "cn": "zh", "zh-cn": "zh", "zh_cn": "zh",
    "zh-hans": "zh", "chinese": "zh", "中文": "zh",
    "en": "en", "en-us": "en", "en_us": "en", "en-gb": "en",
    "en-au": "en", "english": "en",
}

_current = DEFAULT_LANGUAGE


def resolve_language(lang: str) -> str | None:
    """解析语言别名 → 规范代码；无法识别时返回 None"""
    return _ALIASES.get((lang or "").strip().lower())


def set_language(lang: str) -> str:
    """切换当前语言（接受别名）；无法识别时抛 ValueError"""
    global _current
    resolved = resolve_language(lang)
    if resolved is None:
        raise ValueError(f"Unsupported language: {lang!r} (supported: {', '.join(CATALOGS)})")
    _current = resolved
    return resolved


def get_language() -> str:
    """当前语言代码"""
    return _current


def translate(key: str, language: str = "zh", **kwargs: object) -> str:
    """Translate explicitly without reading or changing the current UI language."""
    catalog = CATALOGS.get(resolve_language(language) or DEFAULT_LANGUAGE, _ZH)
    template = catalog.get(key, _ZH.get(key, key))
    if kwargs:
        try:
            return template.format(**kwargs)
        except (KeyError, IndexError):
            return template
    return template


def t(key: str, **kwargs: object) -> str:
    """
    取当前语言的文案并格式化

    未知 key 原样返回（便于发现漏翻译）；缺少格式参数时返回未格式化模板。
    """
    return translate(key, _current, **kwargs)
