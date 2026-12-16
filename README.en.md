<p>
  <img src="docs/images/icon.svg" width="76" height="76" alt="AgentRelay Portable">
</p>

# AgentRelay Portable

[![Tests](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml)
[![Lint](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/FriedOnion2/agent-relay-portable?include_prereleases)](https://github.com/FriedOnion2/agent-relay-portable/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

[中文](README.md) | **English**

**Your portable AI work history. Pick up where you left off, even when you switch computers, models, or apps.**

AgentRelay Portable brings conversations and Skills from different AI coding assistants together on your device. Search and export your history, move sessions between clients, or create and restore full and incremental backups across Windows, macOS, and Linux.

> 🔒 **Local-first by design:** listens only on localhost, never uploads conversations, and never calls external models. Every migration previews `preserved / degraded / dropped / unknown` differences before writing, and supports undo based on recorded file writes.

![AgentRelay task home: session migration, cross-device transfer, full-text search, and Skill assets](docs/images/task-home-en.jpg)

## Key capabilities (by real resume level)

Different tools store transcripts differently. AgentRelay separates native session writes from read-only exports and handoff text instead of claiming lossless conversion everywhere:

- **Bidirectional native conversion (7 writable targets):** convert across **Claude Code, Claude Agent SDK, OpenAI Codex, DeepSeek Harness (DSH), WorkBuddy (Domestic), WorkBuddy AI (International), and CodeBuddy CLI** (42 directed pairs covered by regression checks), preserving representable text, reasoning, and tool history.
- **Portable archives & incremental backup:** bundle conversations and complete Skill directories (`SKILL.md`, scripts, and assets) into SHA-256 verified native ZIPs; filter by project path and start date, run **incremental backups** against a prior baseline, run **Check backup**, map target directories, and preview conflicts (skip existing IDs by default or restore as independent copies).
- **Dual-boot transfer & zero-dependency bundle:** migrate native records directly between **Windows ↔ Ubuntu** partitions or backup directories; the universal release bundles Python 3.12 and `zstandard`, and both the Web UI and CLI support switching `English / 中文` (`relay --lang en` / `RELAY_LANG=en`).
- **Read-only ingestion & chat handoff:** read **Gemini CLI** JSON/JSONL and export redacted JSON for `gemini --session-file`, read **Google Antigravity** `transcript_full.jsonl` and artifacts, capture **Gemini Apps** (Windows open-chat snapshots & deduplicated Google Takeout JSON), import **Tencent Yuanbao** JSON exports, and generate/copy continuation prompts for **Claude Desktop / Gemini / Antigravity / Yuanbao**.
- **Offline full-text search & evidence-backed Skill drafting:** local SQLite / FTS5 search with Chinese short-term segmentation and mixed-language queries (reasoning excluded by default); extract editable `SKILL.md` drafts from 3+ similar independent sessions with cited evidence — no model calls, auto-install, or script execution.

## Use cases

- **Switching coding assistants mid-task without losing context:** take an ongoing Codex debugging session into Claude Code or DSH, or bring a CodeBuddy / Yuanbao design discussion into your local CLI agent after previewing what stays intact.
- **Moving to a new machine or dual-booting Windows ↔ Ubuntu:** export conversations and Skill folders into a portable ZIP (and incremental deltas afterward), map project paths on the target machine, and restore without overwriting existing sessions.
- **Building a searchable local knowledge base across tools:** index fragmented chats from multiple desktop/CLI clients into one local SQLite database, filter by source, project, tool, or date, and turn repeated workflows into reviewed Skills.
- **Offline / air-gapped portability with secret checks:** keep the universal bundle plus `storage/` and `index/` on a removable drive; single/batch conversion and Markdown exports (including batch reading archives) can redact suspected API keys and passwords (`[REDACTED:kind]`), while native ZIP backups scan and warn without altering original files and remain unencrypted.

## Quick start

**Latest stable release: [v1.6.1](https://github.com/FriedOnion2/agent-relay-portable/releases/tag/v1.6.1)** (see [compatibility summary](docs/en/compatibility.md) for client-resume vs. file-level test coverage).

### 1. Portable release (recommended)

Download `AgentRelay-<version>-universal.zip` from [GitHub Releases](https://github.com/FriedOnion2/agent-relay-portable/releases) (**do not** use GitHub's auto-generated Source code archives), extract the full folder, and run the launcher for your OS. No Python/Node.js installation or first-launch downloads required.

| OS | Launcher | Supported systems |
|---|---|---|
| Windows | `启动_AgentRelay.bat` | Windows 10 / 11 x64 |
| macOS | `AgentRelay.app` or `bash 启动_AgentRelay.command` | Apple Silicon: macOS 14+; Intel: macOS 15+ |
| Linux | `bash 启动_AgentRelay.sh` | Ubuntu 22.04+ / glibc 2.35+ x64 |

The browser opens `http://127.0.0.1:8745/` (auto-retrying nearby ports if occupied). Click **Stop service** at the top right to shut down cleanly. For macOS Gatekeeper / unnotarized app steps, see [install and launch](docs/en/install.md).

### 2. Install via pip / pipx (CLI & Web without USB portability)

```sh
pipx install git+https://github.com/FriedOnion2/agent-relay-portable   # or pip install .
relay serve
relay list codex
```

Config, logs, and archives are stored in your per-user data directory (`~/.local/share/agent-relay` on Linux, `~/Library/Application Support/AgentRelay` on macOS, `%APPDATA%\AgentRelay` on Windows), or override with `RELAY_PORTABLE_ROOT`.

### 3. Run from source (Python 3.8+)

```sh
python -m pip install -r requirements-optional.txt              # zstandard is required for compressed DSH logs
python app/cli.py serve                                         # start the web UI
python app/cli.py list codex                                    # list sessions
python app/cli.py export codex <session-id> -o out.md           # export Markdown
python app/cli.py transfer codex <session-id> --to dsh --dry-run   # preview migration without writing
python app/cli.py --lang en list codex                          # English CLI output (or set RELAY_LANG=en)
```

On Ubuntu / macOS, run `Ubuntu首次准备.sh` or `Mac首次准备.command` to create an isolated virtual environment. Full instructions: [install and launch](docs/en/install.md).

## Supported agents & coverage

### 1. Bidirectional native conversion & portable backup (7 writable targets)

| Source / Agent | Default session location | Read / Export | Native Write | Verification & notes |
|---|---|:---:|:---:|---|
| OpenAI Codex | `~/.codex/sessions` | ✅ | ✅ | Verified in real Codex client |
| DeepSeek Harness (DSH) | `~/.dsh/sessions` | ✅ (v0–v4) | ✅ | Verified in real DSH client |
| Claude Code | `~/.claude/projects` | ✅ | ✅ | Export verified; supports **Continue in Claude Desktop** TXT |
| Claude Agent SDK | `~/.claude/projects` (shared with Claude Code) | ✅ | ✅ | Official SDK lists and reads migrated Q&A; labelled "Shared Claude records" |
| WorkBuddy (Domestic) | `~/.workbuddy/projects` | ✅ | ✅ | File-level read/write & conversion checked |
| WorkBuddy AI (International) | `~/.workbuddy-ai/[user-…/]projects` | ✅ | ✅ | 5.8.4 native read & ZIP roundtrip checked; desktop history index not registered, restored resume unverified |
| CodeBuddy CLI | `~/.codebuddy/projects` | ✅ | ✅ | CodeBuddy Code 2.187.0 on Windows recognizes imported IDs |

### 2. Read-only ingestion, export & chat handoff (including read-only CodeBuddy IDE)

| Source / Agent | Default location / entry | Ingestion | Handoff / Restore |
|---|---|---|---|
| CodeBuddy IDE | IDE `Data` directory | Read-only browse & export | Migrate out to writable targets, or dual-boot restore into an existing workspace |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/` | Reads JSON/JSONL sessions, tool calls, and reasoning | Export redacted JSON for `gemini --session-file` |
| Gemini Apps (Desktop / Web) | Google Takeout JSON / Windows sidebar | Deduplicated Takeout JSON & open-chat snapshots | Export or copy **Continue in Gemini** handoff text |
| Google Antigravity | `~/.gemini/antigravity/` | Prefers `transcript_full.jsonl` & artifacts | Restore single artifacts/text or export new-chat handoff TXT |
| Tencent Yuanbao JSON | Portable root `imports/yuanbao` | Import compatible JSON, search & migrate out | Restore into AgentRelay export folder or copy handoff text; no desktop DB or cloud access |

### Source notes & verification boundaries

- **Check unreadable sessions before moving:** when a source card reports unreadable sessions, choose **View unreadable sessions** to open the filtered list. Select a session to see the reason without changing the original file.
- **Separate WorkBuddy editions:** domestic (`workbuddy` / `~/.workbuddy`) and international (`workbuddy_ai` / `~/.workbuddy-ai`) use separate sources, targets, directory settings, and native archive IDs — never merged automatically. DSH and CodeBuddy also remain separate; see the [WorkBuddy edition transfer matrix](docs/en/compatibility.md#workbuddy-edition-transfer-matrix).
- **Gemini CLI / Apps & Antigravity:**
  - **Gemini CLI:** click **Export Gemini CLI session** or run `relay gemini-session <source> <id> -o session-agentrelay.json`, then load it with `gemini --session-file session-agentrelay.json` (contains redacted Q&A text; excludes source tools, attachments, and reasoning).
  - **Gemini Apps:** on Windows, open **Gemini Apps → Browse sessions** to snapshot loaded Q&A text from the active Gemini desktop chat (duplicates skipped). On all platforms, import **My Activity → Gemini Apps** JSON from [Google Takeout](https://support.google.com/gemini/answer/16920332) with deduplication, and export **Continue in Gemini** TXT.
  - **Google Antigravity:** scans desktop, IDE, and CLI roots by default (or a single configured root in **Environment**), preferring `brain/<session>/.system_generated/logs/transcript_full.jsonl`; restores per artifact/text file and exports **Export TXT for a new chat**.
- **Tencent Yuanbao:** open **Migrate sessions → Tencent Yuanbao** and provide the absolute path to a compatible local JSON export; see the [Yuanbao format guide](docs/reference/formats/yuanbao.md) (Chinese).
- **Verification boundary:** "verified in real client" means opening and continuing a migrated/restored session in the actual vendor client; file-level regression checks do not guarantee native resume compatibility across future vendor updates. See [compatibility summary](docs/en/compatibility.md) and [known limitations](docs/en/limitations.md).

## Documentation

English docs start at [docs/en/README.md](docs/en/README.md); full Chinese index at [docs/README.md](docs/README.md).

| Topic | Document |
|---|---|
| Download, install, launch & quit | [docs/en/install.md](docs/en/install.md) |
| Tutorial: migrate a session (CLI) | [docs/en/migrate-a-session.md](docs/en/migrate-a-session.md) |
| Web workflow, restore & Skill assets | [docs/guide/web-workflow.md](docs/guide/web-workflow.md) (Chinese) |
| Batch storage, conversion & preview | [docs/guide/storage-and-migration.md](docs/guide/storage-and-migration.md) (Chinese) |
| Full-text search & Skill drafting | [docs/guide/search-and-skills.md](docs/guide/search-and-skills.md) (Chinese) |
| Portable archives & Ubuntu dual boot | [docs/guide/portable-storage.md](docs/guide/portable-storage.md) · [docs/guide/ubuntu-dual-boot.md](docs/guide/ubuntu-dual-boot.md) (Chinese) |
| Configuration & troubleshooting | [docs/en/configuration.md](docs/en/configuration.md) · [docs/en/troubleshooting.md](docs/en/troubleshooting.md) |
| Compatibility, limitations & formats | [docs/en/compatibility.md](docs/en/compatibility.md) · [docs/en/limitations.md](docs/en/limitations.md) · [docs/reference/source-formats.md](docs/reference/source-formats.md) (Chinese) |
| Yuanbao compatibility scope | [docs/reference/yuanbao-compatibility.md](docs/reference/yuanbao-compatibility.md) (Chinese) |
| Adapters, plugins & testing | [docs/dev/adapters.md](docs/dev/adapters.md) · [docs/dev/writing-a-plugin.md](docs/dev/writing-a-plugin.md) · [docs/dev/testing.md](docs/dev/testing.md) (Chinese) |
| CLI reference | [docs/en/cli.md](docs/en/cli.md) (Quick start: [使用说明.md](使用说明.md)) |

## Contributing

Issues and pull requests are welcome — please read [CONTRIBUTING.md](CONTRIBUTING.md) first. Report security issues privately via [SECURITY.md](SECURITY.md). See [CHANGELOG.md](CHANGELOG.md) for release history and [docs/dev/maintainers.md](docs/dev/maintainers.md) for maintainer workflows.

## License

[MIT License](LICENSE)
