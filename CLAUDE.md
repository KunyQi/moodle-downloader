# CLAUDE.md

Repository guidance for coding agents. Follow `AGENTS.md` for project conventions.

## Product and boundaries

UNSW Moodle material downloader, Python 3.11+. It provides authentication, course scanning, validated downloads and a local material library. An external Agent uses MCP to read the materials and handles explanations, revision planning and generated study outputs.

- PySide6 / Qt Quick GUI: connection home, courses, queue, local materials and settings; instant Chinese / English switching.
- Textual TUI and Rich line output: the same download and indexing services through a terminal.
- MCP over stdio: five local-material tools; no Moodle login is needed for local reads.

There is no built-in chat, revision planner, Obsidian/notebook export, browser extension or daily-browser session bridge. Authentication uses the application's saved Moodle cookies or a separate Selenium login window. Do not restore removed features as part of routine fixes.

## Commands

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-gui.txt  # desktop dependencies
python main.py --help
python main.py --show-config                 # read settings without login
python main.py --tui                         # full-screen terminal
python main.py --plain                       # Rich line output
python main.py --courses 95383,98120 --output ./materials
python -m moodle_scraper.gui                 # desktop
python main.py --index ./materials           # local indexing; no login
python -m moodle_scraper.mcp_server --root ./materials
python -m pytest tests/ -q
python -m compileall moodle_scraper/ main.py
```

`python -m moodle_scraper` shares the CLI parser. Installed commands are `moodle-dl` and `moodle-desktop`. CLI flags include `--config`, `--browser edge|chrome|firefox`, `--lang zh|en`, `--jobs` (or compatible `--workers`), `--types`, `--keywords`, `--all-names`, `--courses`, `--output` and `--yes`. See `--help` for supported arguments.

Use `--help`, `--show-config`, local indexing or injected services for automated checks. A normal download invocation needs user interaction and a real browser when saved authentication is unavailable. `main_impl()` returns an exit code; regular completion does not wait for a final Enter prompt. The source launcher's unexpected-crash guard waits only for an interactive terminal.

## Architecture

- `main.py` / `cli.py` / `__main__.py`: launcher, shared argparse validation, terminal orchestration. CLI overrides apply to a copied configuration rather than modifying the saved file.
- `application.py`: UI-independent service for authentication, course scans, selected downloads, cancellation, directory associations and library publication. Every task uses a configuration snapshot. `TaskSnapshot` and `events.TaskEvent` hold state and translation keys rather than pretranslated business state.
- `http.py`: `HttpClient` Protocol, production `RequestsHttpClient`, and `FakeHttpClient` for offline tests. Scanner and downloader depend on this seam. Resource resolution preserves the authenticated final target and filename metadata.
- `auth.py`: validate application-owned saved cookies, otherwise launch the selected Selenium browser and wait for Moodle login. Automatic browser order is Edge, Chrome, Firefox. Explicit browser selection stays explicit. Cancellation and authentication failures are distinct.
- `scanner.py`: list dashboard courses, fetch names, scan course and linked material pages, resolve resources, apply configured filters and report real scan stages. Authentication/cancellation must propagate; ordinary per-page failures must not look like complete scans.
- `downloader.py` / `download_validation.py`: parallel files within each sequential course, at most three attempts including the initial request for retryable failures, cancellation checks, temporary files and atomic commit. Structurally validate PDF/PPTX/PPT before declaring success. Preserve invalid old files until a valid replacement is available. Local existence/validation does not establish remote freshness.
- `config.py`: typed `AppConfig`, TOML load/defaults and atomic save that preserves comments and unknown fields. Use independent instances in tests; do not mutate the import-time singleton.
- `i18n.py`: paired Chinese/English catalogs. CLI uses `t()` and process language; GUI uses an explicit observable `LanguageController`, so switching GUI language must not change background-task language globally.
- `ui.py`, `tui.py`, `tui.tcss`: Rich output and Textual interaction. Keep blocking input/browser/network work off the UI thread.
- `gui/`: QML components and pages, controller/models, workers and packaged branding/icons. Before connection the dock is Connect / Settings; after connection it expands to Courses / Tasks / Materials / Settings. GUI preferences, session and history live in the platform application-data directory, separate from project `config.toml`.
- `library.py`: explicit default and associated directories, bounded paths, versioned shared index publication and refresh. GUI and MCP use the same manifest. Failed/cancelled refresh preserves the previous usable index.
- `study/index.py`: compatibility index dataclasses/persistence and material classification. `material_text.py` performs bounded text extraction with page/slide source locators and explicit unsupported/error states. No OCR or revision scheduling.
- `mcp_server.py` / `mcp_entry.py`: stdio JSON-RPC server and source launcher independent of client working directory. Tools: `list_courses`, `search_materials`, `get_material_text`, `course_overview`, `index_status`. `serve()` accepts injectable streams; protocol results must not be mixed with logs on stdout.

For MCP, prefer generated `--library <absolute manifest path>` configuration. Keep `--root` and `--index`/`--index-path` compatibility. A malformed explicit scope or unreadable explicit manifest/index must never fall back to scanning the Agent's working directory. Do not expose arbitrary-path reads, symlinks/junctions, hidden/private directories, or material outside declared roots. Stable IDs, original names, paths, links and machine fields are not translated.

## Implementation and testing

- Annotate function parameters and returns; use `from __future__ import annotations`.
- Group imports: standard library, third-party, local modules.
- Add user-facing messages to both language catalogs, with matching placeholders. `main.py` retains static bilingual crash text because package import may fail.
- Use domain exceptions and structured events. Do not infer status from translated text or silently downgrade authentication/cancellation errors to ordinary page/file failures.
- Tests must remain offline. Inject `FakeHttpClient`, fake authentication and temporary directories rather than contacting Moodle or reading actual cookies. GUI tests run with Qt's offscreen platform.
- Downloads require a scan preview and explicit file confirmation. Navigating or switching language must preserve running work; cancellation must stop dispatch and clean owned temporary files.
- Do not move or rename existing course folders automatically. Directory changes, failed persistence and cancelled tasks must leave coherent saved/in-memory state.

## Packaging and artifacts

```bash
python -m pip install -r requirements-build.txt
python scripts/build_desktop.py
python scripts/verify_desktop.py
```

The portable bundle is `dist/downloader/` plus `dist/downloader-windows-x64.zip`. It contains windowed `downloader.exe`, console `moodle-dl.exe`, stdio `moodle-agent.exe`, and shared `_internal` dependencies. Verification checks source/QML parity, archive integrity, excluded private state, offline GUI rendering and CLI/MCP execution without system Python on PATH. Live school login and remote downloads require a separate real environment check.

Refer to `docs/desktop.md`, `docs/agent.md`, `docs/design.md` and the bilingual README for current behaviour. UI preview generators include `scripts/gen_tui_assets.py` and `scripts/gen_gui_assets.py`.

## Private and user data

Downloaded course directories (including `ARTS1630-Japanese_1_(T2_26)/`, `PHYS1231_Materials/`, `UNSW_Moodle/` and other course outputs) are user data, not source. Leave them alone during implementation and cleanup. Cookie/session files contain credentials: never print, commit or package them. `.downloader` can contain persistent library manifests, directory mappings and history; it is not a disposable cache. `启动下载器.bat` opens the GUI by default.
