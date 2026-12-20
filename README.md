# Gemini Desktop Gateway

[中文使用指南](README.zh-CN.md) · v1.0.0 · macOS · MIT

Use your signed-in Gemini Mac app from an AI agent, shell or OpenAI-compatible Chat Completions client. Send text, images, short videos and documents without a separate model API key. The gateway uses macOS Accessibility in Chat mode, serializes requests from its own processes and checks that the displayed answer belongs to the request. It is an independent, unofficial project.

[Download v1.0.0](https://github.com/3tulong-star/gemini-desktop-gateway/releases/tag/v1.0.0) · [Agent installation](#connect-an-agent)

## Quick start

Use macOS with Apple's command line tools providing /usr/bin/python3 (3.9+). Install Gemini.app in /Applications, sign in, open its main Chat window and leave the input empty. Bring Terminal to the foreground.

```sh
/usr/bin/python3 -I build.py
./dist/gemini-gateway doctor
./dist/gemini-gateway doctor --window
```

The first diagnostic checks local prerequisites. The second reads the selector of an already running chat. Neither sends a prompt. If macOS denies access, review the source and enable Accessibility only for the host running the command under System Settings → Privacy & Security → Accessibility. Revoke it when no longer needed.

The command below creates a chat and sends your input to the account currently active in Gemini. Verify that account first. Read the [Google terms](https://policies.google.com/terms) and use only where permitted.

```sh
printf '%s' 'Suggest a name for a tea garden.' | ./dist/gemini-gateway ask --json
```

To install a standalone executable, run `/usr/bin/python3 -I build.py --install`. It creates `~/.local/bin/gemini-gateway` and refuses to overwrite an existing file. No pip, Node, background service or shell profile edits are required. Remove that executable to uninstall. State is separate.

## Connect an agent

From an extracted release or a checkout, choose one installation command. The executable uses only Apple's Python 3 standard library. No dashboard, daemon or API token is needed for MCP.

```sh
./install.sh --codex
# Or install the CLI only
./install.sh
```

The Codex option installs the [agent skill](skills/gemini-desktop-gateway/SKILL.md) and registers the stdio server using the Codex CLI. It preserves existing registrations and stops if a different skill occupies the same directory. Add `--upgrade` to replace an existing gateway executable. Restart the agent after installation. To disconnect, run `codex mcp remove gemini-desktop-gateway` and remove the installed skill under `~/.codex/skills/gemini-desktop-gateway` or the corresponding CODEX_HOME.

For any local MCP client, use the absolute path of `~/.local/bin/gemini-gateway` as the command with arguments `["mcp"]`. Allow several minutes for a tool call. The server accepts one request at a time. It offers four tools.

| Tool | Purpose |
| --- | --- |
| gemini_status | Check prerequisites and pending request metadata |
| gemini_models | List recognized labels, independent of account entitlement |
| gemini_ask | Send `prompt` with optional `key`, `model`, `fallback`, `schema`, `timeout`, `session` and authorized `files` |
| gemini_sessions | List names and retained turn counts |

Only grant access to trusted local clients. MCP file reading is off by default. To enable it, start the server with `mcp --allow-dir /absolute/path/to/inbox`. Pass relative filenames within that dedicated directory. Hidden paths, traversal and links are rejected. Keep unrelated data out of the inbox.

## Attachments and opt-in memory

```sh
~/.local/bin/gemini-gateway ask --file frame.png --file clip.mp4 --json 'Compare these two shots.'
~/.local/bin/gemini-gateway ask --session demo 'Remember the color amber.'
~/.local/bin/gemini-gateway ask --session demo 'Which color did I name?'
~/.local/bin/gemini-gateway sessions
~/.local/bin/gemini-gateway forget demo
```

- CLI and MCP allow up to four files totaling 32 MiB. Supported inputs are PNG, JPEG, WebP, MP4, MOV, PDF and UTF-8 TXT, Markdown, CSV and JSON. Gemini may impose additional limits. The native Open dialog needs Downloads in its sidebar and list view. Keep Gemini in the background. The gateway creates private temporary copies with random names under `~/Downloads` and checks the displayed names before sending. Gemini can receive the files as soon as they are attached. After a failure, inspect the composer before retrying. A forced termination can leave temporary `gdg-*` copies. Verify them before removing them.
- File bytes and order are part of a job's identity. Resume with the same inputs. For HTTP use small inline base64 data URLs only, as `image_url.url` or `file.file_data` alongside a text part in the final user message. The 512 KiB body cap includes base64. Remote URLs and local path references are rejected.
- A named session retains up to eight successful text turns in local plaintext SQLite. It replays a recent suffix of up to 32 KiB as context in each fresh chat. Oversized turns can be omitted. Files are never automatically reattached. Choose distinct session names for different projects. Session names are shared by trusted local callers. Forgetting clears only local history, leaving Gemini chats and duplicate suppression intact. HTTP callers provide their own history.

## Local Chat Completions API

Start `~/.local/bin/gemini-gateway serve` in a terminal. Use Ctrl+C to stop. Default base URL `http://127.0.0.1:8765/v1`, optional `--port`, loopback only. Use the local Bearer secret from `gemini-gateway token` in a trusted local client. Keep it private. No OpenAI account key is needed. Stop the server and move the api-token file out of the state directory to rotate on restart. Browser requests with an Origin header are rejected.

The optional [Python](examples/client.py) and [Node.js](examples/client.mjs) examples assume the openai client package and gemini-gateway on PATH. Both send a sample to the signed-in Gemini account. Disable client retries and allow 360 seconds for the queue and generation.

- GET /v1/models and GET /v1/models/{id} describe known model labels. Your account may have fewer available.
- POST /v1/chat/completions accepts a single text completion, plain text message parts and response_format types text, json_object and json_schema (subset below). The supplied system, developer, assistant and user messages become a transcript in a fresh chat ending with a user turn. Roles are prompt conventions only. HTTP never selects a fallback.
- With stream=true, the gateway emits SSE events only after full reply validation. There is no incremental token delivery. Unsupported options such as tools, sampling controls and multiple candidates are rejected. No Responses endpoint or invented usage metrics.
- Send a unique Idempotency-Key for duplicate suppression. CLI, MCP and HTTP share one journal and window lock. Status 409 can indicate an already completed key or an unresolved request. Inspect error.code before retrying. Disconnecting does not cancel the desktop request. Reuse the same body and key to resume a pending task. Queue timeouts return 429. Request bodies are limited to 512 KiB before prompt assembly.

## Structured output

```sh
printf '%s' 'Summarize: the morning train leaves at nine.' | \
  ~/.local/bin/gemini-gateway ask --schema examples/summary.json --json --key morning-01
```

Without a schema, plain output is the answer text. With a schema, it is a JSON object. Add `--json` for a receipt with id, requested_model, selected_model, fallback_used, resumed and result. Treat responses as untrusted data. The object schema subset supports properties, required, boolean additionalProperties, arrays with items, string, boolean, number, integer, and null. Other keywords fail before sending. The prompt plus output instructions must fit 96,000 UTF-8 bytes.

## Carbon

If the signed-in account offers Carbon with medium thinking, use `gemini-gateway ask --model carbon-medium --json` with a prompt on stdin. Carbon is explicit-only and has no automatic fallback. A lock icon may appear on a menu item that macOS still reports as enabled. The gateway checks the selector before sending and stops on a disabled option (`model_locked`) or an unconfirmed selection (`model_access_unconfirmed`). It never handles subscription or upgrade prompts.

## Reliability and limits

- Select `--model neon-medium` (default), `--model helium-medium` (氦) `--model hydrogen-medium` or `--model carbon-medium` when available. Helium and Hydrogen are distinct. Only an explicit `--fallback helium-medium` or `--fallback hydrogen-medium` allows an alternate submission from Neon if its menu entry is missing or the UI explicitly reports a substitution. This can send the same input twice. Selector labels and visible notices cannot attest to a backend model.
- Wait up to 60 seconds for the local window lock and poll for a reply for 235 seconds by default. Adjust with `--wait` and `--timeout`. The reply budget excludes launch and setup. The lock coordinates only this gateway. Keep other UI automation off the same Gemini window. A locked session, foreground user interaction, unknown controls or confirmation cards can pause the run.
- The command checks both question and answer for a unique request ID. An explicit failed-turn card matching the original question can be retried once. Interrupted or uncertain submissions leave a marker. Run `gemini-gateway status`, go back to the original conversation and repeat the same input and options to resume. A different request stays blocked. If you have reviewed Gemini and no longer need the pending result, run `gemini-gateway abandon ID`. This clears only the local marker. It cannot cancel a remote request. Resubmission may duplicate work.
- The optional `--key` suppresses repeats after success. Save stdout yourself, as completed answers cannot be replayed. A different input with the same key is rejected. Without a key each completed invocation is independent.
- The private state directory `~/Library/Application Support/GeminiDesktopGateway` stores the lock, request fingerprints, selected model, timing and keyed completion metadata. Prompt and reply text is saved there only for named sessions. Gemini may retain chats. Shell history, command arguments and output redirection are separate. Prefer stdin for private input. Removing state loses deduplication and recovery.
- Requires compatible Chinese or English UI labels, Chat mode and model access. It can open Gemini or restore its main window before a fresh submission. It never handles login or confirmation for you. No parallel desktop sessions, account switching or extraction of Gemini credentials.

## Tests and attribution

Run `/usr/bin/python3 -B -m unittest discover -s tests` from the project root. Tests use temporary storage and simulated desktop replies. For a live smoke test, run the two diagnostics and then the short sample above with an appropriate account.

See [LICENSE](LICENSE) and [third-party notices](NOTICE.md) for the MIT-licensed accessibility helpers from [gemini-task-bridge](https://github.com/xsj0413abc-ui/gemini-task-bridge).
