---
name: moodle-revision
description: Use downloaded Moodle materials through this project's MCP server to explain topics, plan revision or quiz the user. Applies to local-course study requests; Moodle login and downloading remain separate downloader operations.
---

# Study with local Moodle materials

The downloader supplies source materials. You, the Agent, interpret them and choose a
study approach from the user's goals, deadlines and available time. The service does
not produce a revision schedule or export study documents.

## Read the available materials

Use the `downloader` MCP connection configured in the desktop app's Settings → Agent setup.
The portable server is `moodle-agent.exe --library <absolute library.json>`; the source launcher is
`python <absolute path to moodle_scraper/mcp_entry.py> --library <absolute library.json>`.

| Tool | Purpose |
| --- | --- |
| `index_status` | Inspect the shared revision; new downloads are visible automatically, and `refresh=true` is a repair/rescan action |
| `list_courses` | Find local courses and material counts |
| `course_overview` | Get a paged file inventory with types and inferred weeks |
| `search_materials` | Search file names and indexed text previews |
| `get_material_text` | Read actual document text using a returned stable material `id` |

Use `structuredContent` where supported. Follow `next_offset` until the relevant
material is covered; `offset` and `length` are character counts. Search covers indexed
previews, so a missing search result is not evidence that a topic is absent from the
whole document. Text reads return current source text; `index_stale` marks metadata
that may need refreshing. If `read_limit_reached` is true, the service cannot continue
beyond its text limit; state the incomplete coverage.

Keep original file names and cite the returned source path or material ID. Week labels
are inferred from names, and may be wrong. PDF pages and PPTX slides include source locators. Scanned PDFs and unsupported formats can
have no extractable text. Do not invent content from a file name; state the gap or
ask the user for the relevant content.

If MCP is unavailable and local file access is already authorized, the materials root
may contain `.moodle-index.json`. Its `courses` mapping contains material `path`,
`rel_path`, `name`, `course`, `ext`, `kind`, `week`, `size`, `modified` and a bounded
`text` preview. Treat previews as partial, and keep reads within the selected materials
root. The desktop app can rebuild the index.

## Teach or plan in the Agent

Resolve the course from the user's request; ask only if it remains ambiguous. Read a
course overview and relevant source text before giving topic-specific advice. Adapt
the plan to the requested exam, topic or time budget. No fixed day count or interval
schedule is imposed by the downloader.

For quizzes, ground questions and feedback in the source, keep the interaction paced,
and track weak points during the session. Separate source-supported statements from
your own explanations or suggested revision priorities. A gap in local files does not
establish that a university topic or week is missing.

Generate a summary, plan or notebook yourself only when the user requests it, using
their chosen format and output location. There is no built-in planner or notebook /
Obsidian export API. Preserve original materials and avoid overwriting existing output
without authorization. Do not access browser profiles or session cookies as part of
studying; Moodle connection and downloads belong to the downloader workflow.
