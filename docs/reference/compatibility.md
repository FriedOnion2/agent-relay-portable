# 兼容状态与验证证据

本页按验证范围区分文件回读、官方客户端识别和实际续聊。以下能力对应 **v1.7.1**，客户端对照于 2027-01-01 复测。已发布包的功能以对应版本的[更新日志](../../CHANGELOG.md)为准。

## 当前能力

| 内置来源 | 通用写入目标 | 读取范围与恢复位置 |
|---|---|---|
| [Codex](formats/codex.md) `codex` | 支持 | JSONL / Zstd、带祖先的分支、回退和同 ID 的独立 rollout。桌面索引由客户端维护 |
| [Claude Code](formats/claude.md) `claude`、[Claude Agent SDK](formats/claude_sdk.md) `claude_sdk` | 均支持 | 默认同一份 Claude 项目日志，按活跃父链读取，两个入口不能证明创建者 |
| [WorkBuddy](formats/workbuddy.md) `workbuddy`、[WorkBuddy AI](formats/workbuddy_ai.md) `workbuddy_ai` | 均支持 | 两版分开扫描与写入。原生文件恢复不登记桌面历史索引 |
| [CodeBuddy](formats/codebuddy.md) `codebuddy` | CLI | 同时读取 CLI 和 IDE。IDE 原生搬迁需唯一匹配已有工作区 |
| [DSH](formats/dsh.md) `dsh` | 支持 | 读取 v0–v4 日志，新写入兼容 v0 日志。客户端负责导入升级 |
| [DSH SQLite](formats/dsh_sqlite.md) `dsh_sqlite` | 只读 | schema 3、逻辑 v4，单条恢复至 `imports/dsh_sqlite` |
| [Grok Build](formats/grok.md) `grok` | 只读 | 更新日志或旧缓存，单条恢复至 `imports/grok` |
| Gemini CLI `gemini` | 只读 | JSON / JSONL，可另行导出脱敏后的 `--session-file` |
| Antigravity `antigravity` | 只读 | 逐轮日志与产物，导出文本接力或单份产物 |
| Gemini Apps `gemini_apps` | 只读 | Takeout JSON 或 Windows 已加载对话快照 |
| [腾讯元宝](formats/yuanbao.md) `yuanbao` | 只读 | 兼容 JSON，恢复至 AgentRelay 导出目录 |

13 个来源中，7 个可写入口互相迁移的 42 个有向组合覆盖文件层回归。独立[文件转换](../guide/convert-history.md)还接受 ChatGPT、Claude、Grok 网页导出和 OpenCode 文件。这些输入不增加本机来源数量。导入 OpenCode 和 Gemini 要使用各自的客户端。

## 官方程序与读取器对照

在 Windows 临时目录使用合成记录，没有登录真实账号、请求在线模型或执行历史工具。下列结果只适用于所列版本和操作。复现步骤见[开发测试](../dev/testing.md)。

| 程序 | 版本 | 已核对的行为 |
|---|---|---|
| Codex CLI | `0.180.0` | `app-server thread/resume` 读回两轮，核对工具记录和错误状态 |
| DeepSeek Harness | `0.4.0-rc.2` | 列出 v0 日志、导入 SQLite v4、追加、落盘、重开 |
| Grok Build | `1.0.122` | 官方 `grok export` 与本地读取结果对照。未写回 Grok |
| Claude Agent SDK | `0.3.358` | `listSessions` 和 `getSessionMessages` 可读迁入的两份项目记录，覆盖非 ASCII 路径 |
| Claude Code | `2.1.358` | 空输入 `--resume` 写入前报告 ID 不存在，写入后识别。禁用持久化后原文件未变，未验证登录续聊 |
| CodeBuddy Code | `2.192.0` | `--resume` 写入前拒绝同一 ID，写入后识别该 ID，文件未变。未验证登录后的正文显示和续聊 |
| Gemini CLI core | `0.74.1` | 读取生成的 JSON，核对 JSONL 补丁和回退 |
| OpenCode | `2.7.0` | `opencode session import` 导入单会话，再导出核对正文 |

除 Windows 本机测试外，[跨系统检查](https://github.com/FriedOnion2/agent-relay-portable/actions/runs/53103311138)还验证了 macOS 和 Linux 上的 Codex CLI 0.180.0 和 DSH 0.4.0-rc.2。Codex 原生会话包完成了 Windows → Ubuntu 22.04 → Windows 的两次迁移、续写与重启回读，回复由本机回环服务提供。

**开发版的兼容性变化**。v1.7.1 写入的 CodeBuddy CLI 会话在 Linux 和 macOS 上可能无法按项目找到。开发版已修正[项目目录命名](formats/codebuddy.md)。[三系统工作流](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/real-clients.yml)逐项报告八个官方客户端与读取器的版本和结果。两版 WorkBuddy 的桌面验证单独列为跳过。

CodeBuddy Code 和 WorkBuddy AI 计算目录名时只处理路径文本，不访问历史记录指向的目录。若项目通过符号链接打开，迁入时请指定链接指向的实际项目路径。

在 Windows 上还使用 v1.7.0 正式程序生成 12 条 Codex 会话的完整备份，每条含 10 条标题记录。移动该备份后，用 v1.7.1 候选程序继续增量备份。首次核对跳过 12 条，只改一个标题后重新打包 1 条。两个版本都能继续读取新的增量链，原始备份未变。

仍待真实环境确认的项目包括 Claude 桌面续聊、两版 WorkBuddy 的恢复后续聊、CodeBuddy 账号续聊和真实 xAI 网页导出包。历史验证中，WorkBuddy AI 5.8.4 的原生读取和 ZIP 往返通过，但恢复副本未出现在桌面侧栏或全局搜索。客户端版本变化后请先用一条非敏感会话复核。

## 2026-11-26 迁移验证记录

CodeBuddy CLI、Claude Agent SDK 与两版 WorkBuddy 已通过双向文件层回归。 7 个可写入口间的 42 个有向组合逐一核对四轮问答。Windows CodeBuddy Code 2.187.0 的 `--resume` 识别了迁入 ID；随机不存在的 ID 被客户端拒绝。整个探测没有发送模型请求。Claude Agent SDK 0.2.189 的 `list_sessions` 和 `get_session_messages` 读回了迁入问答。Gemini CLI 0.71.1 的 `--session-file` 生成了带新 ID 的原生记录，`--list-sessions` 可见，AgentRelay 可重新迁出。反重力通过逐轮 JSONL 迁出用户和助手正文；迁入通过新聊天文本接力。下方矩阵记录较早版本。

实现参考了 [Gemini CLI session import](https://github.com/google-gemini/gemini-cli/blob/main/packages/cli/src/gemini.tsx), [Antigravity transcript records](https://github.com/rimio-ai/rimz/blob/main/docs/externals/agent-adapter/antigravity-reference.md), [Antigravity native resume](https://antigravity.google/docs/cli/commands/resume/)。同类工具 [showagent](https://github.com/aytzey/showagent) 也区分反重力历史迁出和新聊天接力。

## WorkBuddy 国内版与国际版互传

以下为当前文件层能力，已合并后续对 CodeBuddy CLI 和 Claude Agent SDK 的写入支持。2026-10-20 的旧测试把这两个入口作为只读，不能用于判断当前版本。

| 另一端 | WorkBuddy 国内版 | WorkBuddy AI 国际版 |
|---|---|---|
| 另一版 WorkBuddy | 双向 | 双向 |
| DSH 日志、Claude Code、Codex | 双向 | 双向 |
| CodeBuddy CLI、Claude Agent SDK 共享存储 | 双向 | 双向 |
| Grok Build、DSH SQLite、Gemini CLI、Antigravity、Gemini Apps、元宝 | 仅从这些来源迁入 | 仅从这些来源迁入 |

不同样例的核对范围包括正文、可读思考、工具顺序、参数、错误标记、标题、项目映射和源文件不变。工具名映射不保证目标工具的参数协议兼容。共享 Claude JSONL 无法证明创建者。CodeBuddy IDE 不计入 CLI 双向写入。

两版使用相同会话 ID、不同正文的隔离测试还验证了列表来源、原生 ZIP 的 `agent` / `source` 标识、恢复目录与源文件不变，防止串版。Codex 中转曾丢失工具结果错误标记，现对 Relay 生成的记录保留显式注记，详见 [Codex 格式契约](formats/codex.md)。以上为文件层回读结果，国内版客户端恢复、国际版桌面索引及两版真实续聊均未因此获得通过结论。

同轮还在临时 Agent 目录逐项执行了 14 个方向的真实 CLI `transfer --json` 命令，检查来源/目标标识、正文、错误标记、项目映射与源文件不变，全部通过。本机 Codex `0.163.0-alpha.10.2` 的 `app-server thread/resume` 读取导入样本通过（2 轮，历史项数 5 / 2），确认新增注记没有阻断该版本历史恢复；该检查没有发送新一轮模型请求，不作为 WorkBuddy 客户端续聊证据。

网页「环境与兼容」检查本机 OS、CPU、数据目录写权限、剩余空间、实际运行时目录、Python 与 Zstandard。总包启动器启动时校验运行时压缩包 SHA-256；面板不会把已解压缓存标成完整性验证成功。只读介质可以查看，存储应在面板选择本机可写目录；保存设备配置需要可写的便携根目录。

支持 Windows 10/11 x64，Ubuntu 22.04+ / glibc 2.35+ x64，macOS ARM64 14+ / Intel 15+。四套运行时随一个总包提供，不依赖目标机 Python/Node。客户端安装、登录、Skill 外部依赖、挂载权限和厂商实际续聊仍需在目标设备检查。

2026-10-08 用户反馈第一阶段版本在自己的 Mac 上测试没有问题；未提供 CPU 架构、系统/客户端版本或测试项目，因此记录为用户实测反馈，不作为所有来源新版续聊通过的证据。第二阶段发布测试单独验证四套冻结运行时的 SQLite/FTS5、中文搜索、思考排除/移除、Skill 草稿与索引搬迁；见 [搜索与提炼](../guide/search-and-skills.md)。

## 1.0.0 发布验证

2026-10-10 的 [跨系统验证](https://github.com/FriedOnion2/agent-relay-portable/actions/runs/38003618966) 使用真实 Codex `0.162.1`，完成 Windows → Ubuntu 22.04 → Windows 原生会话包往返。每站核对正文、思考、两次工具调用的参数 / 结果 / 错误状态；映射当前设备项目后，完成续聊并重启客户端回读新增内容。也检查包校验和、源包不变、同 ID 冲突停止且目标文件不变。

样本与 Agent 根目录均为临时目录。续聊回答由 loopback Responses 测试接口提供，不登录、不调用付费模型、不执行历史工具；它验证客户端续聊及落盘恢复，不代表在线模型、真实项目环境或外部工具已经验证。正式发布流水线会再次执行这项不可跳过的门槛，并验证四套冻结运行时与最终总包启动。

同一轮三系统客户端检查中，Codex `0.162.1` 的历史恢复和 DSH `0.2.0-rc.2` 的列表、v0 → v4 升级及恢复均通过。此 DSH 版本的测试没有执行新轮次落盘；Claude / WorkBuddy / CodeBuddy 的客户端自动测试明确跳过，不能计为通过。

本机 Windows 的 Codex `0.162.0-alpha.17.2` 也通过恢复、续聊和重启回读。用户确认本轮 Mac 测试通过，未补充具体客户端范围。本机 WSL 仍因 Windows 虚拟化组件不可用而无法启动，因此 Ubuntu 实测环境为 GitHub 托管 Ubuntu 22.04，并非这台电脑的双系统分区。

当时的 `1.0.0` 尚未开放 CodeBuddy CLI 和 SDK 通用写入。当前版本以页首能力表为准。便携包 manifest v1、SQLite 索引 schema v1 保持本次发布的格式；未知版本继续拒绝读写，详见 [当前限制](limitations.md)。

## 样本看板

网页「运行格式自检」只在临时目录生成样本，不读取真实对话，不执行历史工具或调用模型。CLI 可导出 JSON 与静态 HTML：

```sh
python app/cli.py health --output health-output
```

[每日格式回归](https://github.com/FriedOnion2/agent-relay-portable/actions/workflows/format-health.yml) 在 Windows、Linux、Mac 各生成一份可下载 artifact（保留 30 天）。报告含时间、平台、样本版本、覆盖范围、失败信息；静态 HTML 可本地打开。第一版未部署 GitHub Pages。

| 来源 | `health` 样本范围 | 其他仓库回归覆盖 |
|---|---|---|
| WorkBuddy | writer 生成的 JSONL | 原生迁移、存包恢复与冲突 |
| WorkBuddy AI | 独立根目录中的 JSONL | 跨版本隔离、账号目录、工具配对 |
| DSH | writer 生成的 v0 seed / Zstd | v0–v4 读取、v4 原生迁移、官方格式目录验证入口 |
| CodeBuddy | CLI JSONL | IDE manifest/messages、工作区匹配与索引撤回 |
| Claude Code | writer 生成的 JSONL | 分支、工具块、原生迁移与路径映射 |
| Claude Agent SDK | Claude writer 生成的共享 JSONL | 官方 reader 主链语义、creator unknown、wire 记录拒绝 |
| Codex | writer 生成的 JSONL | 标题索引、原生迁移、存包与冲突 |
| DSH SQLite | schema 3 的分段数据库 | 继承、WAL、冷归档、压缩和异常数据 |
| Grok Build | 摘要和带工具的更新流 | 旧缓存、显示文本、撤回、隐藏会话与便携恢复 |
| Gemini CLI | 带工具的 JSONL | JSON、补丁与回退 |
| Gemini Apps | Takeout 活动记录 | 去重导入和本机快照 |
| Antigravity | 单份 Markdown 产物 | 逐轮日志与文本接力 |
| 腾讯元宝 JSON 导出 | 第三方批量结构的合成 JSON；证据为 `synthetic-export-read` | 导入去重、思考分离、多记录选择、迁出、导出 ZIP 搬迁与冲突；原生文件回读 `unsupported` |

样本通过代表此次样本读取成功；仅报告支持原生文件回读的来源验证该能力。客户端版本无确切依据显示未知；最新版兼容性 `unknown`、实际续聊 `not-tested`，不会因回归通过变为正常。社区来源显示未测试。测试失败或缺依赖会使内置健康度失败，详情仍可在网页查看。

## 迁移预览

### Codex 同 ID 的多份 rollout

从 v1.7.0 起，同一原生会话 ID 有多份 rollout 时，每个文件使用 `原生ID@选择后缀` 作为 Relay 选择 ID。CLI / UI 显示记录数、更新时间、轮次和文件路径；JSON 列表的 `native_id` 保留 Codex 原生 ID，`variant_count` 表示记录数量。单份记录的原生 ID 调用方式保持兼容。

读取、导出、原生打包或迁移时，使用列表中的选择 ID 明确指定文件。有多份记录时，仅提供原生 ID 或有歧义的短 ID 会停止操作；所选文件消失时不会回退到其他 rollout。原生恢复保留真正的 Codex ID，选择后缀不会写成目标客户端的会话 ID。

选择后缀来自 Agent 根目录内的相对文件路径，因此根目录移动后仍可定位；它不是内容校验和。会话包的 `session.id` 仍使用原生 ID，新增 `selection_id` 记录源文件选择标识，保持旧 v1 包读取兼容。预览 token 另行绑定所选文件内容，执行前源文件变化时拒绝写入。每次选择的是一份 rollout，不自动推断它是否最新、完整或与其他文件构成连续分片，也不自动合并多份历史。1.0.0 安装包不包含此修复。

网页通用迁移、Windows/Ubuntu 对应软件迁移和存包恢复先列出保留、降级、丢弃、未知，再确认执行；取消不写入。工具名映射不转换工具参数；图片描述及思考文本不等于原生功能保留。原生迁移保留记录，但附件、子代理旁路文件、Desktop 索引和续聊状态并不包含在完整保证内。

CLI 对迁移命令及 `restore-session` 增加 `--dry-run`，只输出预览；将返回的 `token` 用 `--preview-token` 传给相同命令，源记录、选项或目标目录变化时拒绝执行。旧的直接 CLI/API 调用保持兼容；不传 token 就不校验预览一致性。

token 绑定 IR、可读取的原生源文件/IDE 引用消息及选项；存包预览完整验证包内 SHA-256 和声明。预览不会锁住第三方软件，执行前需停止源和目标软件继续写入。目标 ID 冲突、原生格式严格验证、IDE 工作区唯一匹配仍在执行时检查，预览成功不能证明恢复必然成功。
