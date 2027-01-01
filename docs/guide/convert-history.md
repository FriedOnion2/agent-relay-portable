# 转换对话历史

[English](../en/convert-history.md) · [命令行参考](../reference/cli.md) · [迁移一条会话](migrate-a-session.md)

格式转换会生成一个新文件，不修改来源，也不写入客户端。要在目标项目中直接创建会话，请使用「迁移会话」。要保留原生文件用于换机，请使用[便携存储](portable-storage.md)。

## 一分钟试用

1. 打开工作台的「格式转换」，拖入[两条合成会话](../samples/conversations.json)或点「选择对话文件」。使用源码时，文件在 `docs/samples/conversations.json`。厂商的 ZIP 导出包需要先解压。
2. 在「导出范围」选第 2 条 *Atlas · Release checklist*，选择「AgentRelay JSON」。右侧应显示 2 条消息、1 次工具调用、1 个结果，默认省略 1 个思考块。
3. 换成「OpenCode 2」。此时只保留脱敏问答正文，工具和思考都列入省略项。切回普通格式后，可自行选择是否保留思考。
4. 点「下载转换文件」。换一组数据前可点「清空」。已有本机记录时，直接在「迁移会话」选中一条记录，再从会话操作栏进入「格式转换」。

![多会话选择与导出预览](../images/convert-history.jpg)

本机服务每次预览和下载都重新核对请求。预览只返回会话标题、识别类型、数量等摘要，不返回正文片段。预览后若来源变动，请重新预览。清空页面选择不会删除原文件或已下载的副本。

## 用命令行转换

在仓库根目录运行下列命令。安装版可用 `relay` 代替 `python app/cli.py`。`--number` 从 1 开始，省略时处理全部会话。`--preview` 只显示 JSON 摘要，写文件要指定一个**不存在**的输出路径。

```sh
python app/cli.py convert-file docs/samples/conversations.json --preview
python app/cli.py convert-file docs/samples/conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python app/cli.py convert-file docs/samples/conversations.json --to messages-jsonl --redact-secrets -o messages.jsonl
python app/cli.py convert-file messages.jsonl --number 2 --to agentrelay-json -o selected.json
```

可用 `--from` 限定输入。默认 `auto` 自动识别，`jsonl` 强制按行解析。文件为 UTF-8，允许 BOM。一次处理一个文件，输入和渲染后输出各不超过 32 MiB。最多 4,096 条会话、100,000 条消息，嵌套深度上限 64。超过输出限制时，改选一条或减少导出内容。超过输入限制时，需要先按完整会话拆分。

如果记录已经在本机，运行 `python app/cli.py list grok` 找到完整 ID，再用 `python app/cli.py convert-session grok SESSION_ID --to markdown --redact-secrets -o review.md` 直接导出。换成其他[来源标识](../reference/cli.md)和对应 ID 也可以。原生日志遵循各自的读取限制，输出仍限 32 MiB。此命令同样支持 `--preview` 和下列七种输出。

## 可以读哪些文件？

| `--from` | 可识别的结构 | 处理规则 |
|---|---|---|
| `chatgpt` | `mapping` 与 `current_node` | 沿父链提取当前分支中公开的用户和助手消息。缺少游标时只接受唯一完整链 |
| `claude` | 网页导出的 `chat_messages` | 读取消息、可识别的内容块与时间。Claude Code 本地日志请走会话入口 |
| `grok` | `responses` 和可选的 `conversation` | 有父链时按当前叶节点回溯，平面记录按文件顺序。详见 [Grok](../reference/formats/grok.md) |
| `opencode` | `info`、`messages`，支持旧版 `parts` 和新版消息 | 忽略已撤回的后缀、合成内容和隐藏块。命令及结果只作历史记录 |
| `gemini` | Gemini CLI 会话 JSON 或 JSONL | 重放已识别的补丁和回退。一个日志只能属于一条会话 |
| `agentrelay` | `turns[].blocks` | 读取已知的角色、时间和块字段。不能用此入口还原原生 ZIP |
| `messages` | `messages` 数组、`role/content` 行或数组 | 文本和已识别的类型块，可包含工具、工具结果和可选思考 |

网页导出格式会变。遇到歧义分支、循环、无效角色或无法解析的结构会停止。识别为隐藏的消息在解析时就已排除。省略统计只覆盖识别到的内容块，不能证明厂商原始信息全部存在。部分会话没有可导出的内容时会跳过并报告，全部为空时停止。

## 选择输出

| `--to` | 用途 | 结构与损失 |
|---|---|---|
| `markdown`（默认） | 阅读或评审 | 按角色组织，工具参数和结果为代码块 |
| `txt` | 粘贴上下文 | 工具记录转成文字，无法还原结构 |
| `messages-json` | 交给脚本处理 | 普通正文为字符串，复杂消息用带 `type` 的内容块 |
| `messages-jsonl` | 逐行处理 | 每行一条消息，多会话以 `conversation_index` 分组，每组首行可含 `conversation_title` |
| `agentrelay-json` | 以后再次转换 | `format` 为 `agentrelay-conversation-v1`，保留可表达的角色、时间、内容块和工具关联 |
| `gemini-session` | 交给 Gemini CLI | 单条会话、脱敏问答、新 ID |
| `opencode-session` | 交给 OpenCode 2 | 单条会话、脱敏问答、新 ID |

Messages JSON 和 AgentRelay JSON 的单会话输出是一个对象，多会话使用 `{"conversations":[…]}`。JSONL 多会话序号从 1 开始、连续递增，不能交错。Messages 系列供文件交换使用，各厂商 API 对工具、角色和参数的约定可能不同。Markdown 和 TXT 只作输出。

### 在 Gemini CLI 或 OpenCode 2 中打开

先生成目标文件，再在目标项目目录运行对应客户端的导入命令。如果目录不同，请传入文件的完整路径。后两条客户端命令会在对应客户端中加载或导入记录。

```sh
python app/cli.py convert-file docs/samples/conversations.json --number 2 --to gemini-session -o session-agentrelay.json
python app/cli.py convert-file docs/samples/conversations.json --number 2 --to opencode-session -o session.json
gemini --session-file session-agentrelay.json
opencode session import session.json
```

两种文件都不带源项目、系统提示、附件、工具调用或思考。生成新 ID 可以避免覆盖已有会话，多次导入不同导出副本也可能出现重复项。客户端的账号、模型、权限和运行环境仍由目标端管理。

## 分享前检查

- 网页默认勾选脱敏，普通 CLI 转换需要 `--redact-secrets`。可读思考默认排除，只有显式启用 `--include-thinking` 才尝试保留。两种单会话客户端文件始终强制脱敏并排除思考。
- 不带出原生 `id`、`cwd`、路径字段、原始元数据或附件文件。工具参数、输出和正文仍可能包含路径、个人信息或未被识别的密钥。分享前请打开导出文件复查。
- 转换处理已导出的文件，无须登录或安装源客户端。请勿把完整私人导出包发到公开 Issue。遇到格式问题，可用上面的合成样例改写出最小复现。
