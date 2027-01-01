<p>
  <img src="docs/images/icon.svg" width="76" height="76" alt="AgentRelay Portable">
</p>

# AgentRelay Portable

[![Tests](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/tests.yml)
[![Lint](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml/badge.svg)](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/lint.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/FriedOnion2/agent-relay-portable)](https://github.com/FriedOnion2/agent-relay-portable/releases)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)

**中文** | [English](README.en.md)

**换 Agent、换电脑，把做过的工作一起带走。**

AgentRelay Portable 是一个离线的 AI 对话迁移与历史转换工具。比如你在 Grok Build 里排查了故障，想交给 Claude Code 继续处理。选中原会话，检查哪些消息、思考和工具结果能保留，再把副本写到目标项目。只想把排查过程发给同事，也可以导出一份脱敏的 Markdown。

**13 个内置来源 · 7 个原生写入目标 · 7 种转换输出 · Windows / macOS / Linux**

[下载正式版](https://github.com/FriedOnion2/agent-relay-portable/releases/latest) · [迁移一条会话](docs/guide/migrate-a-session.md) · [转换历史文件](docs/guide/convert-history.md) · [兼容性实测](docs/reference/compatibility.md) · [完整文档](docs/README.md)

> **[v1.7.1](https://github.com/FriedOnion2/agent-relay-portable/releases/tag/v1.7.1)** 修复了备份时改名或切换目录引起的记录不一致，加快批量备份，降低长对话转换的内存占用。[下载四平台便携包](https://github.com/FriedOnion2/agent-relay-portable/releases/download/v1.7.1/AgentRelay-v1.7.1-universal.zip) · [查看实测](docs/dev/testing.md) · [试用两条示例对话](docs/samples/conversations.json)

![桌面工作台，按任务选择入口，已发现的本机来源优先显示](docs/images/task-home.jpg)

## 你手里有什么？

| 起点 | 在 AgentRelay 里怎么做 | 得到什么 |
|---|---|---|
| 进行到一半的编程任务 | **迁移会话** → 选择目标项目 → 检查保真度预览 | 新会话和写入记录，可核对或撤销 |
| ChatGPT、Claude、Grok 等工具的导出文件 | **格式转换** → 拖入 JSON / JSONL → 选择一条或全部 | 阅读副本、结构化记录或可导入的单会话文件 |
| 要搬到另一台电脑的历史 | **跨设备搬运** → 保存完整包或增量包 → 在新设备映射项目目录 | 带 SHA-256 清单的 ZIP 和恢复冲突预览 |
| 只记得一个报错或工具名 | **全文搜索** → 筛选项目和时间 → 跳到命中位置 | 对话上下文、原始会话入口和可核查的证据 |
| 重复处理过的工作 | 从至少三条独立会话提炼草稿，审阅后导出，再到 **Skill 资产** 打包 | 可编辑的 `SKILL.md`，或包含脚本和资源的 Skill 目录包 |

## 开始使用

**便携版**　从 [Releases](https://github.com/FriedOnion2/agent-relay-portable/releases) 下载 `AgentRelay-<版本>-universal.zip`，完整解压。总包内置 Python 和 Zstandard，首次启动不用联网，也不用另装 Python、Node.js 或数据库。GitHub 自动生成的 Source code 压缩包只含源码。

| 系统 | 启动方式 |
|---|---|
| Windows 10 / 11 x64 | 双击 `启动_AgentRelay.bat` |
| Apple Silicon macOS 14+ / Intel macOS 15+ | 打开 `AgentRelay.app` 或运行 `bash 启动_AgentRelay.command` |
| Linux x64，Ubuntu 22.04+ / glibc 2.35+ | 运行 `bash 启动_AgentRelay.sh` |

桌面浏览器会打开本机页面，默认地址为 `http://127.0.0.1:8745/`，端口占用时会顺延。结束时点击「退出服务」。首次运行和系统权限问题见[安装与启动](docs/guide/install.md)。

**从源码运行**　使用 Python 3.8+。基础转换、搜索和网页只需标准库。要读写 Zstandard 压缩记录，先执行 `python -m pip install -r requirements-optional.txt`。读取 DSH 分段库需 Python 自带支持 JSON 的 SQLite 3.38+。可用 `python app/cli.py health` 检查。

```sh
python app/cli.py serve
```

也可在源码目录执行 `pipx install .`，之后用 `relay` 或 `agent-relay` 代替 `python app/cli.py`。安装版使用系统用户数据目录，`RELAY_PORTABLE_ROOT` 可指定自定义位置。详见[配置与数据目录](docs/guide/configuration.md)。

## 迁移前先看会丢什么

跨工具迁移时，先看 **保留、降级、丢弃、未知** 四类差异。工具调用和结果尽量成对保留，目标格式表达不了的内容会在预览里提示。批量迁移默认先预演。写入后可比较两端内容，按实际写入记录撤销。目标客户端已经改动过的文件默认受到保护。

![查看一条 Grok Build 记录并选择 Claude Code 为迁移目标](docs/images/grok-session.jpg)

```sh
python app/cli.py list grok
python app/cli.py transfer grok SESSION_ID --to claude --redact-secrets --dry-run
```

将 `SESSION_ID` 换成列表里的完整 ID。上面的命令只预演。迁移不会复制账号、项目代码或运行中的进程。写入成功后，请在目标工具中核对会话。Windows 和 Ubuntu 之间迁移同款软件时，还可以选择[双系统原生搬迁](docs/guide/ubuntu-dual-boot.md)。

### 哪些记录能写回客户端？

| 能力 | 工具与来源标识 | 边界 |
|---|---|---|
| 可读写 | Codex `codex`、Claude Code `claude`、Claude Agent SDK `claude_sdk` | Claude 两个入口默认共享历史。Codex 桌面列表还受客户端索引影响 |
| 可读写 | DeepSeek Harness `dsh`、WorkBuddy 国内版 `workbuddy`、国际版 `workbuddy_ai`、CodeBuddy CLI `codebuddy` | DSH 写入兼容日志。两版 WorkBuddy 独立管理。CodeBuddy IDE 部分只迁出 |
| 只读来源 | Grok Build `grok`、DSH SQLite `dsh_sqlite` | 可检索、迁出和保存单会话包，恢复到 AgentRelay 的导入目录 |
| 只读来源 | Gemini CLI `gemini`、Antigravity `antigravity`、Gemini Apps `gemini_apps`、腾讯元宝 `yuanbao` | 分别支持本地会话、日志与产物、Takeout 或快照、兼容 JSON 导入 |

7 个可写入口之间的 **42 个有向组合**有文件层回归测试。客户端识别、桌面侧栏显示、真实续聊是不同的验收项。[兼容性矩阵](docs/reference/compatibility.md)列出了版本和证据。

## 转换对话历史

解压导出包，拖入一个 JSON 或 JSONL 文件。选择会话和输出格式，检查右侧的工具记录与省略项，再下载。也可以从本机会话详情进入「格式转换」，或用 `python app/cli.py convert-session grok SESSION_ID --to markdown --redact-secrets -o review.md` 直接导出。

![历史转换页，左侧选择会话、格式与隐私选项，右侧核对保留和省略内容](docs/images/convert-history.jpg)

- **阅读和交接**可用 Markdown 或 TXT。
- **再处理**可用 Messages JSON、逐行的 Messages JSONL，或保留内容块和工具关联的 AgentRelay JSON。
- **在另一个工具打开**可用 Gemini CLI 或 OpenCode 2 单会话文件。这两种格式只保留脱敏后的用户和助手正文。

```sh
python app/cli.py convert-file docs/samples/conversations.json --preview
python app/cli.py convert-file docs/samples/conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python app/cli.py convert-file docs/samples/conversations.json --number 2 --to opencode-session -o session.json
```

以上示例使用[随仓库提供的合成样例](docs/samples/conversations.json)，导出第 2 条会话。支持 ChatGPT 当前分支、Claude 和 Grok 网页导出、Gemini CLI、OpenCode、AgentRelay 及通用消息格式。输入和输出各限 32 MiB。详见[格式清单与示例](docs/guide/convert-history.md)。

## 从命中位置读回原对话

本地 SQLite 索引支持中文短词、中英混搜以及来源、项目、工具和日期筛选。用方向键切换左栏结果，在右栏逐个跳转命中位置，在阅读器按 Esc 返回当前结果，再按一次回到搜索框。默认不索引思考。取下存有原始包的移动盘后，仍可查看已缓存的内容。

![全文搜索双栏视图，左侧匹配会话，右侧显示高亮的上下文](docs/images/search-context.jpg)

## 数据留在哪里？

- 网页服务只监听本机回环地址。AgentRelay 不上传对话，不调用模型。导出文件由本机服务处理，格式转换不保留上传副本。
- 网页格式转换默认脱敏。命令行普通输出需显式加 `--redact-secrets`。检测可能漏掉机密、路径或个人信息，分享前请复查正文。
- **原生备份包和本地索引未加密**。原生备份保留原内容，敏感信息扫描只作提醒。跨设备时请保护好 ZIP、索引和移动盘。要分享阅读副本，请单独导出。
- Skill 草稿需要人工审阅。打包和恢复不会自动执行脚本。

[命令行参考](docs/reference/cli.md) · [备份与恢复](docs/guide/portable-storage.md) · [搜索与 Skill](docs/guide/search-and-skills.md) · [已知限制](docs/reference/limitations.md) · [故障排查](docs/guide/troubleshooting.md) · [更新日志](CHANGELOG.md)

欢迎提交 [Issue](https://github.com/FriedOnion2/agent-relay-portable/issues) 或 [PR](CONTRIBUTING.md)。请用合成样例复现问题，安全问题按 [SECURITY.md](SECURITY.md) 私密报告。项目采用 [MIT 许可](LICENSE)。
