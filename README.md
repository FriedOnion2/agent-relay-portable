<p>
  <img src="docs/images/icon.svg" width="76" height="76" alt="AgentRelay Portable">
</p>

# AgentRelay Portable

[![Tests](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml)
[![Lint](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/FriedOnion2/agent-relay-portable?include_prereleases)](https://github.com/FriedOnion2/agent-relay-portable/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

**中文** | [English](README.en.md)

**你的 AI 工作记录随身库。换电脑、换模型、换客户端，随时继续之前的工作。**

AgentRelay Portable 在本机集中管理散落在不同 AI 编程助手里的对话与 Skill。你可以全文搜索、导出记录、跨客户端迁移会话，也可以在 Windows、macOS 和 Linux 之间进行完整备份、增量备份和恢复。

> 🔒 **纯本地处理**：服务仅监听本机回环地址，不上传会话、不调用云端模型；迁移前先预览「保留 / 降级 / 丢弃 / 未知」差异，确认后才写入，并支持按真实写入清单撤销。

![AgentRelay 任务首页：迁移会话、跨设备搬运、全文搜索与 Skill 资产](docs/images/task-home.jpg)

## 核心能力（按实际续聊程度分层）

- **原生格式双向互迁（7 个可写目标）**：在 **Claude Code、Claude Agent SDK、OpenAI Codex、DeepSeek Harness (DSH)、WorkBuddy 国内版、WorkBuddy AI 国际版、CodeBuddy CLI** 间双向转换（42 组有向组合已纳入回归校验），保留可表达的正文、思考与工具历史。
- **跨设备便携与增量备份**：将对话与完整 Skill 目录（含 `SKILL.md`、脚本与资源）打包为带 SHA-256 清单的原生 ZIP；支持按项目路径与起始日期筛选、基于基线包的**增量备份**、**备份体检**、目录映射与冲突预览（默认跳过已有 ID，也可恢复为独立副本）。
- **双系统直迁与零依赖总包**：支持 **Windows ↔ Ubuntu** 挂载分区/备份目录间的同款软件原生搬迁；Release 总包内置 Python 3.12 与 `zstandard`，解压即用，网页与 CLI 均支持中英双语（`relay --lang en` / `RELAY_LANG=en`）。
- **只读生态收拢与文本接力**：支持 **Gemini CLI** 脱敏会话 JSON 导出（`gemini --session-file`）、**Google Antigravity** 逐轮 JSONL/产物读取、**Gemini Apps**（Windows 桌面最近聊天抓拍 & Google Takeout JSON 去重导入）、**腾讯元宝**兼容 JSON 导入，以及一键生成 **Claude 桌面 / Gemini / Antigravity / 元宝** 接力文本。
- **离线搜索与证据驱动 Skill 提炼**：内置 SQLite / FTS5 全文搜索（支持中文短词、中英混合，默认排除思考内容）；可从至少 3 条独立相似会话中提炼带原始证据出处的 `SKILL.md` 草稿，人工审阅后导出或打包，不调用模型、不自动执行脚本。

## 适用场景

- **多工具换着用，不想从头喂上下文**：在 Codex 里改到一半切去 Claude Code 或 DSH，或把 CodeBuddy / 元宝里的方案讨论带进本地编程助手——先看保真度预览再写入或生成接力文本。
- **换电脑、重装系统或 Windows ↔ Ubuntu 双系统切换**：把原机对话与 Skill 目录打成搬家 ZIP（后续只导增量包），到新设备或已挂载分区映射目标项目路径即可恢复，不覆盖已有记录。
- **多端记录散落，建一个本地可搜的“个人经验库”**：把多个桌面/CLI 工具的历史收进本地 SQLite 索引，按来源、项目、工具或日期检索旧方案，并把重复工作流沉淀为 Skill。
- **无外网或跨机器安全携带**：把通用 Release 包连同 `storage/`、`index/` 放进移动盘即可跨系统运行；单条/批量转换及 Markdown 导出（含批量阅读包）支持扫描疑似 API Key / 口令并替换为 `[REDACTED:类型]`（原生 ZIP 搬家包仅作扫描提醒、不改动原文件且包本身未加密）。

## 快速开始

**最新正式版：[v1.6.1](https://github.com/FriedOnion2/agent-relay-portable/releases/tag/v1.6.1)**（各客户端实测与文件层边界见 [兼容状态](docs/reference/compatibility.md)）。

### 1. 开箱即用（推荐）

前往 [Releases](https://github.com/FriedOnion2/agent-relay-portable/releases) 下载 `AgentRelay-<版本>-universal.zip`（**不要**选择 GitHub 自动生成的 Source code 压缩包），完整解压后运行启动器即可。无需另装 Python / Node.js，首次启动不联网下载。

| 设备 | 启动入口 | 支持范围 |
|---|---|---|
| Windows | `启动_AgentRelay.bat` | Windows 10 / 11 x64 |
| macOS | `AgentRelay.app` 或 `bash 启动_AgentRelay.command` | Apple Silicon：macOS 14+；Intel：macOS 15+ |
| Linux | `bash 启动_AgentRelay.sh` | Ubuntu 22.04+ / glibc 2.35+ x64 |

启动后自动打开本机页面（默认 `http://127.0.0.1:8745/`，端口占用时自动顺延重试）；退出请点击网页右上角「退出服务」。macOS 未公证提示处理见 [安装与启动](docs/guide/install.md)。

### 2. 使用 pip / pipx 安装（CLI 与网页）

适合不需要 U 盘便携、仅在本机使用命令行和网页的用户：

```sh
pipx install git+https://github.com/FriedOnion2/agent-relay-portable   # 或 pip install .
relay serve
relay list codex
```

配置、日志与存储包默认存放于各系统用户数据目录（Linux `~/.local/share/agent-relay`，macOS `~/Library/Application Support/AgentRelay`，Windows `%APPDATA%\AgentRelay`），可通过 `RELAY_PORTABLE_ROOT` 指定自定义位置。

### 3. 从源码运行（Python 3.8+）

```sh
python -m pip install -r requirements-optional.txt              # 读写 DSH 压缩历史需要 zstandard
python app/cli.py serve                                         # 启动网页界面
python app/cli.py list codex                                    # 列出会话
python app/cli.py export codex <会话id> -o out.md               # 导出 Markdown
python app/cli.py transfer codex <会话id> --to dsh --dry-run    # 迁移前只读预览
python app/cli.py --lang en list codex                          # 英文输出（或设 RELAY_LANG=en）
```

Ubuntu / macOS 可使用 `Ubuntu首次准备.sh` / `Mac首次准备.command` 自动建立隔离环境，完整步骤见 [安装与启动](docs/guide/install.md)。

## 支持的助手与范围

### 1. 支持原生双向写回与跨设备搬家（7 个可写目标）

| 来源 / Agent | 默认会话位置 | 读取 / 导出 | 原生写入 | 验证与说明 |
|---|---|:---:|:---:|---|
| OpenAI Codex | `~/.codex/sessions` | ✅ | ✅ | 真实客户端续聊已验证 |
| DeepSeek Harness (DSH) | `~/.dsh/sessions` | ✅（v0–v4） | ✅ | 真实客户端续聊已验证 |
| Claude Code | `~/.claude/projects` | ✅ | ✅ | 导出已验证；支持「接力到 Claude 桌面」TXT |
| Claude Agent SDK | `~/.claude/projects`（与 Claude Code 共享） | ✅ | ✅ | 官方 SDK 可列出并读取迁入问答；界面标为“共享 Claude 记录” |
| WorkBuddy 国内版 | `~/.workbuddy/projects` | ✅ | ✅ | 文件层读写与双向转换已核对；详见互传矩阵 |
| WorkBuddy AI 国际版 | `~/.workbuddy-ai/[user-…/]projects` | ✅ | ✅ | 5.8.4 原生读取及 ZIP 往返实测；不登记桌面索引，恢复副本续聊未通过验证 |
| CodeBuddy CLI | `~/.codebuddy/projects` 等 | ✅ | ✅ | CodeBuddy Code 2.187.0 在 Windows 识别迁入 ID |

### 2. 只读接入、会话导入与文本接力（含 CodeBuddy IDE 只读部分）

| 来源 / Agent | 默认位置 / 入口 | 接入方式 | 续聊 / 恢复方式 |
|---|---|---|---|
| CodeBuddy IDE | IDE `Data` 目录 | 只读读取 & 迁出 | 仅支持迁出到可写目标，或通过双系统原生搬迁导入已有工作区 |
| Gemini CLI | `~/.gemini/tmp/<项目>/chats/` | 读取 JSON/JSONL 会话、工具与思考 | 通过 `gemini --session-file` 导入脱敏会话 JSON |
| Gemini Apps（桌面 / 网页） | Google Takeout JSON / Windows 桌面侧栏 | Takeout 去重导入 & 桌面聊天快照 | 导出「接力到 Gemini」TXT 或复制接力文本在新聊天续聊 |
| Google Antigravity | `~/.gemini/antigravity/` | 优先读取 `transcript_full.jsonl` 及产物 | 恢复单份产物/文本，或导出新聊天接力 TXT |
| 腾讯元宝 JSON 导出 | 便携目录 `imports/yuanbao` | 兼容 JSON 导入、搜索与迁出 | 存包恢复到 AgentRelay 导出目录，或文本接力；不直读桌面库或云端 |

### 来源说明与验证边界

- **迁移前排查受限会话**：来源卡片出现读取受限计数时，点「查看读取受限的会话」直达筛选列表。点开任一条可查看原因，不会修改原文件。
- **WorkBuddy 双版本独立识别**：国内版（`workbuddy` / `~/.workbuddy`）与国际版（`workbuddy_ai` / `~/.workbuddy-ai`）拥有独立的来源、目标、目录配置与原生包标识，不自动混合；DSH、CodeBuddy 亦保持独立。详见 [互传验证矩阵](docs/reference/compatibility.md#workbuddy-国内版与国际版互传)。
- **Gemini CLI / Apps 与 Antigravity**：
  - **Gemini CLI**：在会话详情点「导出 Gemini CLI 会话」或运行 `relay gemini-session <来源> <ID> -o session-agentrelay.json`，在目标项目执行 `gemini --session-file session-agentrelay.json` 即可在项目列表加载（含脱敏问答正文，不含工具/附件/思考）。
  - **Gemini Apps**：Windows 用户可在「Gemini Apps → 浏览会话」刷新并保存桌面版当前已加载的问答快照（自动跳过重复内容）；全平台均可通过 [Google Takeout](https://support.google.com/gemini/answer/16920332) 导出「我的活动 → Gemini Apps」JSON 后去重导入，并用「接力到 Gemini」TXT 在新聊天继续。
  - **Google Antigravity**：默认扫描桌面版、IDE 与 CLI 三个数据目录（可在「环境设置」限定目录），优先读取 `brain/<会话>/.system_generated/logs/transcript_full.jsonl`；恢复单位为单份产物或文本，可通过「导出新聊天接力 TXT」带回上下文。
- **腾讯元宝**：入口位于「迁移会话 → 腾讯元宝」，填入兼容 JSON 文件的本机绝对路径即可导入，详见 [元宝使用与格式说明](docs/reference/formats/yuanbao.md)。
- **验证边界**：“实机验证”指用真实客户端打开并续聊过迁移或恢复后的会话；其余来源为文件层读写与回归验证，厂商格式可能随版本变化，详见 [兼容状态](docs/reference/compatibility.md) 与 [当前限制](docs/reference/limitations.md)。

## 文档

完整索引见 [docs/README.md](docs/README.md)，按使用指南（`guide/`）、参考（`reference/`）、开发（`dev/`）与调研（`research/`）分类：

| 主题 | 文档 |
|---|---|
| 下载、安装、启动与退出 | [docs/guide/install.md](docs/guide/install.md) |
| 网页任务导航、恢复与草稿打包 | [docs/guide/web-workflow.md](docs/guide/web-workflow.md) |
| 批量存储、跨软件 / 双系统迁移与预览 | [docs/guide/storage-and-migration.md](docs/guide/storage-and-migration.md) |
| 全文搜索与 Skill 草稿提炼 | [docs/guide/search-and-skills.md](docs/guide/search-and-skills.md) |
| 便携存储、Ubuntu 双系统 | [docs/guide/portable-storage.md](docs/guide/portable-storage.md) · [docs/guide/ubuntu-dual-boot.md](docs/guide/ubuntu-dual-boot.md) |
| 配置与数据目录、故障排查 | [docs/guide/configuration.md](docs/guide/configuration.md) · [docs/guide/troubleshooting.md](docs/guide/troubleshooting.md) |
| 兼容状态、已知限制、来源格式 | [docs/reference/compatibility.md](docs/reference/compatibility.md) · [docs/reference/limitations.md](docs/reference/limitations.md) · [docs/reference/source-formats.md](docs/reference/source-formats.md) |
| 腾讯元宝接入范围 | [docs/reference/yuanbao-compatibility.md](docs/reference/yuanbao-compatibility.md) |
| 适配器与插件开发、测试 | [docs/dev/adapters.md](docs/dev/adapters.md) · [docs/dev/writing-a-plugin.md](docs/dev/writing-a-plugin.md) · [docs/dev/testing.md](docs/dev/testing.md) |
| 命令行完整说明 | [命令行参考](docs/reference/cli.md)（快速上手见 [使用说明.md](使用说明.md)） |

## 参与贡献

欢迎提 issue 与 PR：请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。安全问题请按 [SECURITY.md](SECURITY.md) 私密报告。版本变更见 [CHANGELOG.md](CHANGELOG.md)，维护流程见 [docs/dev/maintainers.md](docs/dev/maintainers.md)。

## 许可

[MIT License](LICENSE)
