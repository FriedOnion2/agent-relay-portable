<p>
  <img src="docs/images/icon.svg" width="76" height="76" alt="AgentRelay Portable">
</p>

# AgentRelay Portable

[![Tests](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml)
[![Lint](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/FriedOnion2/agent-relay-portable)](https://github.com/FriedOnion2/agent-relay-portable/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

[中文](README.md) | **English**

**Take your work with you when you switch coding agents or computers.**

AgentRelay Portable moves and converts AI conversations offline. Say you tracked down a bug in Grok Build and want to finish the fix in Claude Code. Pick the conversation, see which messages and tool results will survive the move, then write a copy to the target project. To share your findings with a teammate, export a redacted Markdown file instead.

**13 built-in sources · 7 native write targets · 7 output formats · Windows, macOS and Linux**

[Download](https://github.com/FriedOnion2/agent-relay-portable/releases/latest) · [Migrate one session](docs/en/migrate-a-session.md) · [Convert a history file](docs/en/convert-history.md) · [Compatibility](docs/en/compatibility.md) · [Documentation](docs/en/README.md)

> **[v1.7.1](https://github.com/FriedOnion2/agent-relay-portable/releases/tag/v1.7.1)** fixes backup inconsistencies when you rename a Codex chat or switch source folders mid-backup. Batch backups run faster and long conversation previews use less memory. [Download the portable bundle](https://github.com/FriedOnion2/agent-relay-portable/releases/download/v1.7.1/AgentRelay-v1.7.1-universal.zip) · [Benchmarks](docs/dev/testing.md) · [Try two sample conversations](docs/samples/conversations.json)

![Desktop workspace with task shortcuts and detected session sources](docs/images/task-home-en.jpg)

## What are you starting with?

| You have | In AgentRelay | You get |
|---|---|---|
| An unfinished task in a different agent | **Migrate sessions** → choose a project → review the preview | A new session and a record of the writes you can verify or undo |
| A ChatGPT, Claude or Grok export | **Convert files** → drop a JSON or JSONL file → pick a chat or all chats | A readable copy, structured messages or a file another tool can import |
| History on an old computer | **Move between devices** → save a full or incremental archive → map project paths on the new machine | A ZIP with a SHA-256 manifest and a conflict check before restore |
| An error message or a tool name you remember | **Full-text search** → filter by project and date → jump between matches | The surrounding conversation and a link back to the original |
| A workflow you keep repeating | Review evidence from at least three independent sessions, edit a draft, then use **Skill assets** | A `SKILL.md` draft or a packaged Skill directory with scripts and assets |

## Get started

**Portable release** — Download `AgentRelay-<version>-universal.zip` from [Releases](https://github.com/FriedOnion2/agent-relay-portable/releases) and extract the whole archive. Python and Zstandard are included. First launch needs no downloads, separate interpreter, Node.js or database server. GitHub's automatic Source code archives only contain source files.

| System | Launcher |
|---|---|
| Windows 10 / 11 x64 | Double-click `启动_AgentRelay.bat` |
| macOS 14+ on Apple Silicon or 15+ on Intel | Open `AgentRelay.app` or run `bash 启动_AgentRelay.command` |
| Linux x64 with glibc 2.35+, including Ubuntu 22.04+ | Run `bash 启动_AgentRelay.sh` |

The desktop browser opens a local page at `http://127.0.0.1:8745/`, trying nearby ports if needed. Click **Stop service** when done. For first-launch and permission issues, see [installation](docs/en/install.md).

**Run from source** — Use Python 3.8+. Basic file conversion, search and the web app use the standard library. For Zstandard-compressed history, run `python -m pip install -r requirements-optional.txt` first. Reading DSH segment stores requires Python linked against SQLite 3.38+ with JSON support. Check with `python app/cli.py health`.

```sh
python app/cli.py --lang en serve
```

The web interface follows your browser language. Switch to English in the top bar. For an installed CLI, run `pipx install .` from the source directory and use `relay` or `agent-relay` in place of `python app/cli.py`. Installed copies use the system's per-user data directory. Override it with `RELAY_PORTABLE_ROOT`. See [configuration](docs/en/configuration.md).

## Check what survives a migration

Review **preserved, degraded, dropped and unknown** content before writing. AgentRelay keeps tool calls paired with their results where the target allows it. Batch migration starts with a dry run. After migration, compare the two histories or undo recorded writes. Undo protects files the client has since changed by default.

![A Grok Build conversation selected for migration to Claude Code](docs/images/grok-session-en.jpg)

```sh
python app/cli.py --lang en list grok
python app/cli.py --lang en transfer grok SESSION_ID --to claude --redact-secrets --dry-run
```

Replace `SESSION_ID` with the full ID from the list. This example only previews the move. Accounts, project files and running processes stay behind. Check the resulting conversation in the destination client after writing. For the same client on Windows and Ubuntu, see [native dual-boot transfer](docs/guide/ubuntu-dual-boot.md) (Chinese).

### Which clients can receive a session?

| Access | Tools and source keys | Details |
|---|---|---|
| Read and write | Codex `codex`, Claude Code `claude`, Claude Agent SDK `claude_sdk` | The Claude entries share history by default. Codex Desktop may depend on its own index |
| Read and write | DeepSeek Harness `dsh`, WorkBuddy `workbuddy`, WorkBuddy AI `workbuddy_ai`, CodeBuddy CLI `codebuddy` | DSH receives a compatible log. WorkBuddy editions are separate. CodeBuddy IDE is a source only for conversion |
| Read-only | Grok Build `grok`, DSH SQLite `dsh_sqlite` | Search, migrate out and save portable sessions. Restore into AgentRelay's imports folder |
| Read-only | Gemini CLI `gemini`, Antigravity `antigravity`, Gemini Apps `gemini_apps`, Tencent Yuanbao `yuanbao` | Local sessions, logs and artifacts, Takeout or snapshots, and compatible JSON exports respectively |

File-level regression tests cover **42 directed pairs** between the seven write targets. Client recognition, sidebar visibility and a successful follow-up turn each need separate verification. See the [tested versions and evidence](docs/en/compatibility.md).

## Convert conversation history

Unzip the export and drop in one JSON or JSONL file. Choose the conversation and output format, check the retained tools and omissions, then download. From a local session, choose **Convert files** or run `python app/cli.py --lang en convert-session grok SESSION_ID --to markdown --redact-secrets -o review.md`.

![Choose a conversation, output format and privacy options alongside the export preview](docs/images/convert-history-en.jpg)

- **For reading and handoff**, choose Markdown or plain text.
- **For further processing**, choose Messages JSON, line-oriented Messages JSONL or AgentRelay JSON with typed blocks and tool associations.
- **For another client**, create a Gemini CLI or OpenCode 2 session file. Both contain only redacted user and assistant text from one chat.

```sh
python app/cli.py --lang en convert-file docs/samples/conversations.json --preview
python app/cli.py --lang en convert-file docs/samples/conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python app/cli.py --lang en convert-file docs/samples/conversations.json --number 2 --to opencode-session -o session.json
```

These examples export the second conversation in the [included sample](docs/samples/conversations.json). Inputs include the current ChatGPT branch, Claude and Grok web exports, Gemini CLI, OpenCode, AgentRelay and generic messages. Input and output are each limited to 32 MiB. See the [format guide and examples](docs/en/convert-history.md).

## Read a match in context

The local SQLite index supports short Chinese terms, mixed-language queries and filters by source, project, tool and date. Move between results with the arrow keys, jump to individual matches in the right pane and press Esc to return from the reader to the selected result. Press Esc again for the search box. Thinking is excluded by default. Cached text remains readable after you detach an archive drive.

![Search results and a side-by-side reader with the current match highlighted](docs/images/search-context-en.jpg)

## Where does your data go?

- The app listens on loopback only. AgentRelay never uploads chats or calls a model. Its local service processes files without retaining an upload copy.
- Web conversion enables redaction by default. For ordinary CLI outputs, add `--redact-secrets`. Review the text before sharing. Detection can miss secrets, paths and personal details.
- **Native ZIP backups and the local index are unencrypted.** Native backups preserve original content. Secret scans only warn. Protect the ZIP, index and drive, and make a separate reading copy for sharing.
- Skill drafts require human review. Packaging and restoring a Skill does not run its scripts.

[CLI reference](docs/en/cli.md) · [Backups](docs/guide/portable-storage.md) (Chinese) · [Search and Skills](docs/guide/search-and-skills.md) (Chinese) · [Limitations](docs/en/limitations.md) · [Troubleshooting](docs/en/troubleshooting.md) · [Changelog](CHANGELOG.md)

[Issues](https://github.com/FriedOnion2/agent-relay-portable/issues) and [contributions](CONTRIBUTING.md) are welcome. Please use synthetic examples and report security concerns privately via [SECURITY.md](SECURITY.md). Released under the [MIT License](LICENSE).
