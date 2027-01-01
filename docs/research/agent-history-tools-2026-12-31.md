# 从查找到迁移，八个对话历史工具的设计取舍

2026-12-31（UTC）调研记录，**不是现行规范**。下表依据各项目公开 README 的固定版本，比较工作方式。没有用同一组历史对八个项目进行速度、准确率或安全性排名。AgentRelay 当前能力见[兼容状态](../reference/compatibility.md)。

## 从一个任务出发

假设工程师想在新电脑上继续排查一次发布失败。他只记得工具输出里有一段报错。要找回那次排查，他需要看到报错前的调用和后续重试。要继续工作，他还需要知道目标 Agent 能否理解这些记录，项目路径应当指向哪里，以及写错之后能否撤销。

这三个问题对应不同的产品选择。下表最后一列是 AgentRelay 的设计判断。

| 项目与阅读快照 | 值得借鉴的做法 | AgentRelay 的取舍 |
|---|---|---|
| [coding-agent-search / cass](https://github.com/Dicklesworthstone/coding_agent_session_search/tree/4e4d16a4717d1b393fad552b7ce06e66774c8a85) | 搜索命中带来源、会话和位置，CLI 可按命中展开上下文 | 保留结果列表，右栏跳转到命中，键盘返回原位置。离线时明确标出缓存 |
| [agentsview](https://github.com/kenn-io/agentsview/tree/3f703550fd25a85bf67d054bf16500b2db5a0598) | 本地 SQLite 和 FTS5，沿工具序列查看出错与恢复过程 | 优先做好中文短词检索、项目筛选和工具结果定位。保留可随盘搬走的单文件索引 |
| [Agent Sessions](https://github.com/jazzyalex/agent-sessions/tree/e2bd1d02bfaeb01c895c9e2047d41eac74d2c237) | 在 macOS 桌面按项目找历史，查看会话信息，再进入终端继续 | 桌面工作台以任务为入口，展示当前设备已发现的来源。Windows、macOS、Linux 共用本机页面 |
| [Agent Connect](https://github.com/1naruto-1/agent-connect/tree/42287c14a8fd381bc7ef7a96076a5cba5b4d75f6) | 用统一事件转换异构记录，目标格式无法表达工具时给出可读降级和迁移报告 | 写入前先展示保留、降级、丢弃和未知项。记录工具配对和错误状态，目标无可用内容时停止 |
| [sessionbridge](https://github.com/tongtongtju/sessionbridge/tree/97cacdd9bb53ddb345c2b552a471494a6e3d41e1) | 区分把摘要交给当前对话和创建新的会话文件 | 将阅读副本、独立格式转换、写入客户端和原生备份分开。每个入口说明交付物和损失 |
| [agent-hop](https://github.com/hetpatel-11/agent-hop/tree/5c077dd9b46d3508a513f11823acaabf48386ec7) | 在终端内切换工具，让同一项目中的任务跨客户端延续 | 沿用用户已有的客户端和终端。读取已经落盘的记录，交接时核对项目目录，无需常驻终端管理器 |
| [claude-session-sync](https://github.com/minikumachan/claude-session-sync/tree/d0742efe152ddf57196c0e0734357d74a61c50a0) | 设备切换时核对工作路径，提示同步冲突和未到齐的记录 | 面向离线搬运，保存带清单的完整包和增量包。在目标设备显式映射目录，预览冲突 |
| [codex-session-transfer](https://github.com/WuJianHITSZ/codex-session-transfer/tree/cd64c21e7f731667857be95cc028812ba27c9a01) | 在目标机本地化路径，记录写入操作并提供回滚 | 撤销以实际写入的文件为准，保护后来改过的记录。正文和工具参数内的历史路径仍保留原貌 |

## 优先解决哪些问题

1. **让迁移可核对。** 例如 Grok Build 读取当前可见记录，按目标格式检查工具和思考的去留，再迁入 Claude Code。改选来源、目标或参数后要重新预览。文件写入、客户端识别和账号续聊分别记录证据。
2. **给国内外工具同一套操作。** 两版 WorkBuddy、CodeBuddy、DeepSeek Harness 与 Codex、Claude 等共享迁移和核对流程。给只读来源明确的恢复位置，避免把恢复到 AgentRelay 的副本误认成原生会话。
3. **让分享和换机各有合适的副本。** 同一份记录可导出脱敏的阅读稿、保留工具关联的结构化文件，或保存便携包。原生包和索引包含未加密的本地数据，分享前应单独生成并检查阅读稿。
4. **把依赖留在验证环境。** 客户端、SDK 和浏览器自动化用于验证各自能读什么。核心转换和索引使用 Python 标准库与 SQLite，桌面界面使用静态资源。便携总包带 Python 和压缩库，离线使用时无需安装开发工具。

## 如何复核

- 用[两条合成会话](../samples/conversations.json)对照[七种输出](../guide/convert-history.md)。分别检查标题、工具调用、结果、可选思考和省略统计。
- 在[桌面检索](../guide/search-and-skills.md)中从报错返回前后问答，确认搜索结果与源文件的区别。
- 根据[开发测试](../dev/testing.md)运行合成文件基准与官方客户端检查。遇到新格式先留最小合成样例，并将证据对应到具体版本和操作。
