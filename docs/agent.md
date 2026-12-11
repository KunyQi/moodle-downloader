# Agent / MCP：本地资料接口

下载器负责同步、索引和提供资料。复习规划、讲解、总结与出题由你选择的外部 Agent 完成。MCP 服务使用本机标准输入输出，不启动聊天模型或云端服务，使用本地资料不需要 Moodle 登录。

## 连接

在资料库管理资料来源，再从 **Agent / MCP** 复制当前机器的配置。GUI 与 MCP 使用同一个 `library.json` 清单和版本化索引，包含默认保存目录以及明确关联的课程目录；不会搬移文件。便携版使用同目录的 `moodle-agent.exe`，无需 Python；源码版使用 Python 解释器和包内 `mcp_entry.py` 的绝对路径，可以从 Agent 的任意工作目录启动。

以下适用于采用 `mcpServers` JSON 格式的客户端；其他客户端请在其 MCP 配置入口填写相同 command 和 args。

```json
{
  "mcpServers": {
    "moodle": {
      "command": "C:\\Tools\\downloader\\moodle-agent.exe",
      "args": ["--library", "C:\\Path\\To\\AppData\\library.json"]
    }
  }
}
```

源码示例：

```json
{
  "mcpServers": {
    "moodle": {
      "command": "C:\\Path\\To\\python.exe",
      "args": [
        "C:\\Path\\To\\downloader\\moodle_scraper\\mcp_entry.py",
        "--library",
        "C:\\Path\\To\\AppData\\library.json"
      ]
    }
  }
}
```

路径应以 GUI 复制的配置为准，保留 args 数组，含空格的路径不用额外拼接 shell 引号。`--library` 指向本机已经存在的清单，不会按 Agent 的工作目录推测资料位置。清单失效时返回资料库错误，不会退回扫描工作目录。

保留单目录兼容入口 `--root D:\Courses`，它只提供该根目录内的资料。旧索引可用 `--index D:\Courses\.moodle-index.json`；同时给出 `--root` 时，该 root 始终限制旧索引的可访问范围。关联目录需要使用 GUI 生成的 `--library` 配置。

显式索引不存在或损坏时同样返回错误，不回退到工作目录。缺少路径、空路径、拼错参数或把 `--library` 与旧范围参数混用会直接退出并返回 2。启动时清单或索引暂不可读，后续调用会重新检查原来指定的文件；修复或创建该文件后可继续使用同一 MCP 进程。

## 五项工具

| 工具 | 输入 | 输出 |
| --- | --- | --- |
| `list_courses` | `{}` | 课程、资料数、种类、推测周次及索引状态 |
| `search_materials` | `query`，可选 `course`、`offset`、`limit` | 文件名、课程名和已索引正文预览的搜索结果 |
| `get_material_text` | `id` 或兼容 `path`，可选 `offset`、`length` | 实际正文、页码或幻灯片来源以及下一段位置 |
| `course_overview` | `course`，可选 `offset`、`limit` | 课程统计、周次和分页资料清单 |
| `index_status` | 可选 `refresh: true` | 共享索引版本；true 时重新扫描清单中的目录并原子发布完整版本 |

每份资料包含稳定 `id`、原始 `path`、`relative_path`、`course_relative_path`、`ext`、`kind`、`size`、`modified`、`modified_at`、`week`、`available`、`index_stale`、`text_state` 和 `text_reason`。默认根目录内的 ID 基于相对路径；根外关联课程使用课程标识和课程内相对路径。内容更新后 ID 保持不变，改名或改变归属后可能变化。根外资料的 `relative_path` 使用 `@courses/` 命名空间，它是标识，不是任意磁盘路径。`week` 来自文件名推测，不代表 Moodle 的权威教学周次。

搜索和课程总览每页默认 20 条、最多 200 条，按 `next_offset` 取下一页。搜索范围明确为名称与已索引正文预览；需要完整内容时，Agent 应继续读取所需材料。

正文默认每段 6,000 字符，最多 16,000 字符；按字符偏移而非字节分页。单文件正文读取上限为 1,000,000 字符，原文件大小上限 128 MiB。抵达读取上限时，`read_limit_reached` 为 true 且 `next_offset` 为 null；`truncated` 提示仍有未返回内容。普通文本、可提取文字的 PDF 和 PPTX 支持正文读取；`segments` 保留原文件路径及页码或幻灯片定位。`text_state` 明确区分 `available`、`unavailable`、`unsupported`、`error`，`reason` 解释无法提取或达到预算的原因。扫描 PDF 不做 OCR，旧 PPT 不会伪装成已读取正文。

工具结果同时提供 MCP `content` 文本与 `structuredContent` 机器字段。名称、路径、机器字段与原文不随界面语言变化。不存在任意路径读取接口；只有清单明确声明的目录内、索引已列出的支持格式可读取。GUI 与 MCP 共用路径边界和提取策略；越界索引项、符号链接或 junction、隐藏目录和浏览器登录资料子目录不会暴露。文件名有歧义时使用稳定 ID。

## 下载新文件以后

向 Agent 发出明确请求，例如：

```text
查看 index_status，再列出 ELEC2134 的资料；手工添加了文件时先 refresh=true。
搜索与 Fourier transform 有关的讲义，用真实资料解释概念。
根据我的考试日期和每天可用时间，为我安排复习；先读取相关材料。
```

下载结束后会登记实际课程目录并发布共享索引。已运行的 MCP 在下一次工具查询时自动发现新版本，无需重启或另做一次刷新。GUI 的后台刷新与 `index_status(refresh=true)` 都发布到同一快照；失败或取消保留上一次可用版本。手工放入文件后可使用任一刷新入口。正文读取使用当前文件，metadata 的 `index_stale` 提示文件与索引快照有差异。

## 协议范围

实现 MCP stdio / JSON-RPC 2.0，一行一个 UTF-8 JSON 消息，stdout 仅输出协议响应。支持使用 `initialize` 握手的 `2024-11-05`、`2025-03-26`、`2025-06-18`、`2025-11-25`，优先版本为 `2025-11-25`；未知版本在握手响应中明确返回可支持版本，由客户端决定是否继续。

本服务未宣称支持 `2026-07-28` 引入的无握手、每请求元数据模式；能够回退到上述握手版本的客户端可使用本服务。工具参数错误返回 JSON-RPC 错误；资料不存在、歧义、不可读、越界或刷新失败返回 `isError: true` 的工具结果。畸形请求不会向 stdout 混入异常栈。

协议依据：[2025-11-25 生命周期](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)、[工具](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)、[stdio 传输](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)。新版差异见 [2026-07-28 版本兼容说明](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning)。

## English

Downloader supplies local source materials; your external Agent handles study plans, explanation and quizzes. Manage sources in the library, then copy the command and arguments from Agent / MCP. The portable entry is `moodle-agent.exe`; the source entry is the absolute package path `moodle_scraper/mcp_entry.py`. Both use `--library` with the absolute existing manifest path, so associated course folders remain available without moving files. `--root` remains a single-root compatibility entry.

Five tools cover course listing, indexed-preview search, bounded original-text reads, paged course metadata and index status/refresh. Use stable material IDs and follow `next_offset`. Downloads publish a shared atomic version; an existing MCP process loads it on the next query. Refresh after adding files manually. Failed or cancelled indexing preserves the previous version. Paths and source content remain unchanged. Only declared directories and indexed files are accessible; ambiguous names require an ID. Plain text, text-bearing PDFs and PPTX include source locators and explicit text states; image-only PDFs are not OCRed and legacy PPT is reported as unsupported.

The stdio server supports initialization-based MCP revisions from 2024-11-05 through 2025-11-25. It does not advertise the stateless 2026-07-28 protocol. A cloud Agent may send requested material excerpts to its chosen model provider; select and configure that client according to your needs.
