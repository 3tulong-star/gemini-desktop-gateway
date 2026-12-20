# Gemini Desktop Gateway 使用指南

v1.0.0 把 Mac 上已登录的 Gemini 桌面聊天接入本地脚本。每次请求开启一段新对话，支持MCP、命令行、Chat Completions、图片、视频、文档、结构化 JSON 和中断恢复。采用 MIT 许可，属于非官方社区工具。

[下载 v1.0.0](https://github.com/3tulong-star/gemini-desktop-gateway/releases/tag/v1.0.0) · [给 AI 助手安装](#给-ai-助手安装)

## 安装和检查

需要 macOS、提供 /usr/bin/python3 的 Apple 命令行工具（Python 3.9 或更高版本），以及安装在 /Applications 的 Gemini.app。打开主窗口，确认登录账号，切到聊天模式并留空输入框，再回到终端。

需要接入 Codex 时，直接使用下方的一键安装方式。仅使用命令行时，在源码目录运行以下命令。安装不会覆盖同名命令，也不会修改终端配置或安装后台服务。已安装的用户可以直接运行后两行。

```sh
/usr/bin/python3 -I build.py --install
~/.local/bin/gemini-gateway doctor
~/.local/bin/gemini-gateway doctor --window
```

第一项检查本机条件，第二项读取现有窗口的模型选择器。两项都不会新建聊天或发送消息。若缺少权限，请先审阅代码，在「系统设置 → 隐私与安全性 → 辅助功能」中仅授权运行命令的宿主。停用时可撤销。只想在源码目录试用，可运行 `/usr/bin/python3 -I build.py` 后使用 `./dist/gemini-gateway`。

## 给 AI 助手安装

解压发布包或进入源码目录后，使用 Codex 的用户可以一条命令安装。仅需命令行时选择第二种方式。

```sh
./install.sh --codex
# 仅安装命令行
./install.sh
```

第一种方式需要已有 Codex CLI，会安装[调用说明](skills/gemini-desktop-gateway/SKILL.md)并注册本机 MCP 服务。已有同名注册会保留，遇到内容不同的同名技能会停止。更新已有网关时加 `--upgrade`。重新打开助手后即可使用。要移除注册，运行 `codex mcp remove gemini-desktop-gateway`，并移除 `~/.codex/skills/gemini-desktop-gateway` 或 CODEX_HOME 中对应的目录。

其他 MCP 客户端使用 `~/.local/bin/gemini-gateway` 展开后的绝对路径，参数为 `["mcp"]`。通过标准输入输出连接，按顺序处理任务，无需启动 HTTP 服务。客户端请为每次调用预留几分钟。

| 工具 | 用途 |
| --- | --- |
| gemini_status | 检查本机环境和未完成请求 |
| gemini_models | 列出网关认识的模型名称，实际权限以当前账号为准 |
| gemini_ask | 发送 prompt，可选 key、model、fallback、schema、timeout、session 和经授权的 files |
| gemini_sessions | 列出本机会话名和保留轮数 |

只连接可信的本地助手。MCP 默认不能读取文件。如需使用，启动参数改为 `mcp --allow-dir /absolute/path/to/inbox`，助手只能传这个专用目录内的相对路径。隐藏路径、越级访问和链接会被拒绝。目录里只放允许交给 Gemini 的文件。

## 附件与会话

```sh
~/.local/bin/gemini-gateway ask --file frame.png --file clip.mp4 --json '比较截图和短片的区别'
~/.local/bin/gemini-gateway ask --session demo '记住这个颜色，琥珀色。'
~/.local/bin/gemini-gateway ask --session demo '刚才是什么颜色？'
~/.local/bin/gemini-gateway sessions
~/.local/bin/gemini-gateway forget demo
```

- 命令行和 MCP 每次最多 4 个文件，共 32 MiB。支持 PNG、JPEG、WebP、MP4、MOV、PDF 及 UTF-8 编码的 TXT、Markdown、CSV、JSON。实际可用格式受 Gemini 限制。系统文件选择器需要在侧边栏显示「下载」，并使用列表视图。请让 Gemini 保持在后台。网关会在「下载」里建立仅当前用户可读的随机命名副本，发送前核对附件名称，结束后清理。添加附件时文件就可能上传给 Gemini。失败后先看输入框，强制退出后可能留下 `gdg-*` 临时副本，核实后再移除。
- 文件内容和顺序参与任务去重，续接时请保持原样。HTTP 支持在最后一条用户消息里，随文字通过 `image_url.url` 或 `file.file_data` 传入小型 base64 数据网址。整个请求含编码后数据上限 512 KiB，拒绝远程网址和本机路径。
- 仅在指定会话名时，本机 SQLite 明文保留最近 8 轮成功问答。每次新建聊天会带入最近最多 32 KiB 的文字上下文，过长的轮次可能省略，附件不会自动重传。可信本机调用方共用会话名，不同项目请分开命名。forget 只清理本地历史，保留请求去重记录和 Gemini 端的聊天。HTTP 客户端自行传入历史。

## 在本机接入 OpenAI 客户端

安装后在终端运行以下命令，按 Ctrl+C 关闭。服务只监听本机，默认不开机自启。

```sh
~/.local/bin/gemini-gateway serve
```

在可信的本地客户端中配置以下三项。

| 设置 | 填写内容 |
| --- | --- |
| Base URL | `http://127.0.0.1:8765/v1` |
| API Key | 运行 `~/.local/bin/gemini-gateway token` 获取本机密钥，妥善保管。无需 OpenAI 密钥 |
| Model | `neon-medium`，也可用账号已开放的其他模型 |

可直接参考 [Python 示例](examples/client.py) 和 [Node.js 示例](examples/client.mjs)。示例假定 gemini-gateway 已在 PATH 内，并在对应客户端环境安装了 openai SDK。网关本身没有 pip 或 npm 依赖。执行示例会向 Gemini 发送一条测试问题。先确认当前账号并让 Gemini 留在后台。客户端建议关闭自动重试，超时设为 360 秒。

| 接口 | 行为 |
| --- | --- |
| GET /v1/models | 列出网关认识的模型。实际权限以当前账号为准 |
| GET /v1/models/{id} | 读取单个模型的描述 |
| POST /v1/chat/completions | 处理文本、json_object 和受支持的 json_schema，支持 stream=true |

每次调用会把客户端传入的历史文本合并到一段新对话，包括 system、developer、assistant 和 user 角色。最后一条须来自用户。角色只作为提示词，无法保证严格隔离。网关等到整条回答的编号、模型和格式都核验通过后才按 SSE 返回，首段需要等整条回答生成。接口仅使用指定模型，不自动降级。目前不支持 Responses API、工具调用、采样参数或多候选输出，也不估算 token 用量。

可添加 Idempotency-Key 请求头，与命令行 --key 共享去重记录。已完成的请求返回 409，不会重播结果。连接断开不代表桌面任务已取消，请先运行 status。遇到 pending 时，用完全相同的正文、模型和编号重试。排队超时返回 429，请求体上限为 512 KiB，合并后的模型输入另受 96,000 字节限制。

服务使用 Bearer 认证。密钥保存在状态目录的 api-token 文件，只有本机用户可读。停止服务后移走该文件，重新启动即可换发密钥。不要把密钥交给网页或远程平台。带 Origin 的浏览器请求会被拒绝。命令行参数 --port 可更改端口，请同步更新客户端地址。

## 发出第一条请求

以下示例会将输入发送给 Gemini 当前登录的账号。使用前先确认账号及适用的 [Google 条款](https://policies.google.com/terms?hl=zh-CN)。不要和其他桌面自动化同时操作 Gemini。

```sh
printf '%s' '给茶园起一个简短的名字' | ~/.local/bin/gemini-gateway ask --json
```

需要指定结果字段时，在源码目录使用示例文件。

```sh
printf '%s' '提炼摘要和关键词。周末的茶园将开放采摘体验。' | \
  ~/.local/bin/gemini-gateway ask --schema examples/summary.json --json --key tea-001
```

默认输出正文，指定 schema 时输出 JSON 对象。加上 --json 会返回请求编号、指定和选中的模型、是否切换、是否续接以及结果。只支持对象、数组、基础类型、必填字段及是否允许额外字段等有限规则。不能识别的规则会在发送前报错。提示词与格式要求合计最多 96,000 个 UTF-8 字节。

## 使用 Carbon

已开通 Carbon 并且客户端提供中档思考等级时，运行以下命令。

```sh
printf '%s' '给出一个 Python 列表去重的例子' | ~/.local/bin/gemini-gateway ask --model carbon-medium --json
```

Carbon 只接受显式指定，既不作为备用模型，也不会自动改投其他模型。菜单项带锁时，macOS 仍可能将它报告为可点击。网关先检查菜单状态，再核对选择器，只有确认 Carbon 中档后才写入提示词。客户端可能显示套餐说明，网关不会代为升级或处理订阅。

## 模型和恢复

| 选项或现象 | 处理方式 |
| --- | --- |
| 默认模型 | neon-medium。用 `--model helium-medium` 选择氦。只有客户端提供 Hydrogen 时才能用 `--model hydrogen-medium`，两者独立匹配 |
| 可选降级 | 显式加 `--fallback helium-medium` 或 `--fallback hydrogen-medium` 才允许从 Neon 切到该模型。遇到明确替代提示会丢弃未核实的回答，可能再次发送，最多切换一次 |
| busy 或 screen_locked | 确认电脑已解锁、输入框为空、Gemini 在后台，且无人同时操作 |
| model_locked | 菜单明确显示锁定或不可用，未发送 |
| model_access_unconfirmed | 选择器没有确认目标模型，未向该模型发送。先查看客户端的账号权限和选择器 |
| model_menu_not_open | 客户端没有展开菜单。确认窗口可用后再试 |
| model_option_missing | 指定模型不在当前菜单里，查看可用模型再明确选择。不会把氦当成 Hydrogen |
| model_unavailable | 检查客户端版本、账号和中英文界面。工具只能核对选择器和可见提示，无法证明服务端实际模型 |
| pending、chat_changed 或中断 | 执行 `gemini-gateway status`，回到原对话，保持 Gemini 在后台，用相同内容和选项重新执行。仅在原问题明确显示失败时才允许点一次重试 |
| other_request_pending | 先处理上一项。确认不再需要结果时执行 `gemini-gateway abandon 请求编号`。只清本地标记，无法取消远端任务，再次提交可能重复 |
| already_completed | 指定的 --key 已经完成，不会重发。输出应由调用方自行保存 |
| queue_timeout | 默认排队上限 60 秒，--wait 可调整。默认等待回答 235 秒，--timeout 可调整，不含启动和选模型时间 |

不指定 --key 时，已完成的调用相互独立。网关只协调自己的进程。命令行、MCP 和本地 HTTP 服务共用同一把窗口锁，单窗口串行处理。

## 数据与卸载

本机状态目录为 `~/Library/Application Support/GeminiDesktopGateway`，保存锁、请求指纹、模型、时间及完成标记，仅在指定会话名时保存问答正文。Gemini 自身可能保留聊天。敏感输入建议走标准输入，避免进入终端历史。删除可执行文件即可卸载。若移除状态目录，去重与续接记录也会失效。

源码目录下执行 `/usr/bin/python3 -B -m unittest discover -s tests` 运行隔离测试，不会发送真实请求。上游驱动来源见 [NOTICE.md](NOTICE.md)。
