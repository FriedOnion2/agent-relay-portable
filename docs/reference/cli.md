# 命令行参考

入口是 `app/cli.py`，三个平台用法一致（Windows 上把 `python3` 换成 `python`）：

```bash
python3 app/cli.py <命令> [参数]
python3 app/cli.py <命令> --help      # 看该命令的全部参数
```

下面按用途列出全部命令。完整参数以 `--help` 为准；这里只写最常用的和容易踩坑的。

## 输出语言

命令行输出（含 `--help` 和错误信息）默认是中文。需要英文时，在子命令**之前**加 `--lang en`，或设置环境变量 `RELAY_LANG=en`：

```bash
python3 app/cli.py --lang en sources
RELAY_LANG=en python3 app/cli.py doctor
```

`--lang` 优先于环境变量；写了不认识的语言会回退到中文。语言**不会**从系统区域设置推断，所以已有脚本的输出不会变。`--json` 输出不受影响；`export` 生成的 Markdown 跟随所选语言。

## 对话历史转换

`convert-session <来源> <ID>` 读取一条本机会话并生成独立文件。使用 `list` 返回的完整 ID。读取限制按来源而定，输出最大 32 MiB。可用 `--preview` 先查看保留和省略内容。

```bash
python3 app/cli.py list grok
python3 app/cli.py convert-session grok SESSION_ID --to messages-jsonl --redact-secrets --preview
python3 app/cli.py convert-session grok SESSION_ID --to messages-jsonl --redact-secrets -o grok.jsonl
```

`convert-file <文件> --preview` 列出文件内的会话和导出统计。可用 `--number N` 从 1 开始选一条，省略时转换全部。预览不会创建文件，实际转换用 `-o` 指定新文件，已有文件不会被覆盖。

```bash
python3 app/cli.py convert-file conversations.json --preview
python3 app/cli.py convert-file conversations.json --number 2 --to markdown --redact-secrets -o handoff.md
python3 app/cli.py convert-file history.jsonl --to agentrelay-json -o archive.json
```

自动识别 ChatGPT 当前分支、Claude 和 Grok 网页导出、OpenCode、Gemini CLI、AgentRelay 和通用消息 JSON/JSONL。可用 `--from` 限定输入。七种输出为 `markdown`（默认）、`txt`、`messages-json`、`messages-jsonl`、`agentrelay-json`、`gemini-session` 和 `opencode-session`。

两个命令都默认排除可读思考，按需加 `--include-thinking`。普通输出使用 `--redact-secrets` 开启脱敏。Gemini CLI 与 OpenCode 2 格式要求单选，强制只保留脱敏问答。`convert-file` 输入和输出各限 32 MiB，最多 4,096 个会话、100,000 条消息、64 层嵌套。转换不回写客户端目录。见[格式清单与可运行样例](../guide/convert-history.md)。

## 一键搬家与阅读导出

`backup` 提供三个独立模式，输出 JSON（含持久包路径、数量和错误）；不选 `--agents` 时扫描内置本机来源。失败返回非零状态，部分导出的包会保留成功项并列出错误。

```bash
python3 app/cli.py backup --mode all --agents workbuddy workbuddy_ai codex
python3 app/cli.py backup --mode sessions --agents claude codex
python3 app/cli.py backup --mode markdown --agents claude --no-thinking --redact-secrets
python3 app/cli.py import-backup <搬家包.zip> --mapping mapping.json --dry-run
python3 app/cli.py import-backup <搬家包.zip> --mapping mapping.json --preview-token <预览输出的token>
```

`import-backup` 只接受原生搬家包，不能导入 Markdown 阅读包。映射文件是 JSON，例如 `{"projects":{"C:/old/project":"/home/alice/project"},"skills":{"codex":"/home/alice/.agents/skills"},"conflict":"skip"}`。目录以本机实际路径为准；`conflict` 可为 `skip`（默认）或 `copy`。预览本身不写入；确认导入必须带 token。有阻断项时全部停止，执行中的单项失败则保留其他已完成项并报告。完整限制见[跨设备存储](../guide/portable-storage.md)。

## 来源名

`list`、`show`、`transfer` 等命令里的「来源」取下列之一：

| 名称 | 含义 |
|---|---|
| `workbuddy` `workbuddy_ai` `dsh` `codebuddy` `claude` `claude_sdk` `codex` | 可读写。CodeBuddy 跨软件迁入写至 CLI |
| `yuanbao` `gemini` `antigravity` `gemini_apps` `grok` `dsh_sqlite` | 只读来源，可迁出到可写目标 |
| `windows_<名称>` | 已挂载的 Windows 分区里的同款会话（Ubuntu 双系统，只读） |
| `ubuntu_<名称>` | Windows 可访问的 Ubuntu 用户目录备份里的会话（只读） |

`transfer --to` 和双系统前缀只支持表中第一行的 7 个标识。`grok` 读取 Grok Build 本机历史，Grok 网页导出请用 `convert-file`。`dsh_sqlite` 只读数据库，迁入 DSH 使用 `--to dsh`。元宝从兼容 JSON 文件读取。

会话 id 用 `list` 输出里的完整 id（CodeBuddy 和 DSH 的 id 可能带路径前缀）；简写匹配到多个会话时会报错。

## 查看环境与会话

| 命令 | 作用 |
|---|---|
| `doctor` | 环境体检：Python、各来源的会话目录与数量。换机器后先跑这个 |
| `sources [--json]` | 各来源是否可用、有多少会话 |
| `list <来源> [-f 关键词] [-n 数量] [--json]` | 列出会话；`-f` 按标题、目录、id 过滤 |
| `show <来源> <id> [--role …] [--head N] [--max-chars N] [--json]` | 查看内容 |
| `health [--output 目录]` | 用临时合成样本自检；**不验证**真实客户端能否续聊 |
| `device-config [--agent 名称] [--home 目录]` | 查看设备检查；设置本机某个软件的会话根目录（省略 `--home` 则恢复自动探测），不影响其他设备 |

## 迁移与核对

| 命令 | 作用 |
|---|---|
| `transfer <来源> <id> --to <目标>` | 迁移单个会话到另一个软件 |
| `batch <来源> --to <目标>` | 批量迁移；**默认只预演，加 `--yes` 才写入** |
| `diff <来源> <id> <来源2> <id2> [--max N] [--json]` | 比较两个会话（迁移后核对有没有丢内容）。有差异时退出码为 1 |
| `scan <来源> <id> [--json]` | 扫描疑似密钥、令牌、口令；只报类型、位置、长度，不显示内容 |
| `history [--limit N] [--json]` | 列出写入目标软件的操作记录 |
| `undo <操作ID> [--force]` | 撤销一次写入：删掉新建文件、截回被追加的索引。写入后又被改过的文件默认保留，`--force` 才一并删除 |

`transfer` 常用参数：

| 参数 | 说明 |
|---|---|
| `--cwd 目录` | 目标工作目录，默认沿用源会话的目录。跨系统（Windows 来源、Mac 运行）时必须改成当前机器上的绝对路径 |
| `--session-id ID` | 指定新会话 id；不会覆盖同名会话，id 不能含路径分隔符 |
| `--title 标题` | 覆盖标题 |
| `--no-thinking` | 不迁移思考过程 |
| `--keep-tool-names` | 不做工具名互译 |
| `--redact-secrets` | 写入前把疑似密钥替换成 `[REDACTED:类型]` |
| `--dry-run` | 只出保真度报告，不写入。报告里有 `token` |
| `--preview-token 令牌` | 执行已确认的预览；这期间来源或选项变了就拒绝 |

`batch` 另有 `--ids a,b,c`（或用 `--filter` 选取）、`--limit`（上限 500）、`--on-conflict skip|new|fail`（目标里已有同一来源的迁移结果时的处理，默认 `skip`）、`--stop-on-error`。

## 导出与导入文件

| 命令 | 作用 |
|---|---|
| `export <来源> <id> [-o 文件]` | 导出成 Markdown 交接文档；`--no-thinking`、`--no-tools`、`--max-chars N`、`--redact-secrets` 可裁剪内容 |
| `import-yuanbao <JSON 文件>` | 导入元宝导出的 JSON（不读取也不修改元宝客户端的数据库） |
| `import-gemini-apps <JSON 文件>` | 导入已解压的「我的活动 → Gemini Apps」Takeout JSON。每条活动单独保存，重复记录会跳过。 |

## Windows ↔ Ubuntu 原生搬迁

保留原生记录，详见 [Ubuntu 双系统](../guide/ubuntu-dual-boot.md)。这几条都支持 `--dry-run` / `--preview-token` / `--json`。

| 命令 | 作用 |
|---|---|
| `windows-users` | 探测已挂载 Windows 分区里的用户目录 |
| `windows-use <路径>` / `--clear` | 保存 / 清除 Windows 用户目录选择 |
| `import-windows <来源> <id> --cwd <Ubuntu 项目目录>` | Windows 会话导入到 Ubuntu 对应软件 |
| `export-windows <来源> <id> --cwd <D:\项目> --project-path <挂载路径>` | Ubuntu 会话写入已挂载的 Windows 对应软件 |
| `ubuntu-use <路径>` / `--clear` | 保存 / 清除 Windows 可访问的 Ubuntu 用户目录备份 |
| `import-ubuntu <来源> <id> --cwd <D:\项目>` | Windows 导入 Ubuntu 备份里的原生会话 |

很多读取类命令还接受 `--windows-user` / `--ubuntu-user`，临时指定用户目录而不保存配置。

## 便携存储

详见 [便携存储](../guide/portable-storage.md)。

| 命令 | 作用 |
|---|---|
| `store-sessions <来源> [id …] [--all] [--storage 目录]` | 把会话按软件分类存成独立的包 |
| `stored-sessions [--agent 名称] [--storage 目录]` | 列出已存的会话包 |
| `restore-session <包> --cwd <目录> [--dry-run]` | 校验并恢复会话包到当前设备 |
| `skills <来源> [--skills-dir 目录]` | 列出 SKILL.md 技能目录 |
| `store-skills <来源> [路径 …] [--all] [--skills-dir 目录]` | 保存完整 Skill 目录 |
| `stored-skills [--agent 名称]` | 列出已存的 Skill 包 |
| `restore-skill <包> [--agent …] [--skills-dir 目录] [--name 新名]` | 校验并恢复；已有同名目录不覆盖 |

存储包**不加密**，请按需要自行保管。

## 搜索与 Skill 草稿

详见 [搜索与 Skill](../guide/search-and-skills.md)。

| 命令 | 作用 |
|---|---|
| `index [--source 来源] [--include-thinking] [--no-packages]` | 更新离线全文索引；思考内容默认不索引 |
| `search [关键词] [--source …] [--project …] [--tool …] [--after 日期] [--before 日期] [--limit N]` | 跨来源搜索，支持中文短词 |
| `indexed-session <key>` | 打开索引里缓存的会话，不读旧设备路径 |
| `extract-skills` | 从索引会话提炼待审核的 Skill 草稿（不调用模型） |
| `export-draft <Markdown> --directory <目录> --confirm` | 审核后导出已编辑草稿；同名不覆盖，不自动安装 |

## 服务与插件

| 命令 | 作用 |
|---|---|
| `serve [--host …] [--port N] [--no-browser]` | 启动网页界面，默认端口 8745，被占用时自动试后面 5 个 |
| `plugins [list\|enable\|disable\|check] [名称] [路径]` | 管理可信的社区读取插件；不会自动发现或执行代码，见 [编写插件](../dev/writing-a-plugin.md) |

## 退出码

| 退出码 | 情况 |
|---|---|
| 0 | 成功 |
| 1 | 出错（错误信息写到标准错误）；`diff` 发现内容不一致；`batch` 有条目失败；存储类命令失败。设置环境变量 `RELAY_DEBUG=1` 可看到完整堆栈 |
| 2 | `scan` 发现了疑似敏感信息（没发现时返回 0），方便在脚本里做拦截 |
| 130 | 用户按 Ctrl+C 取消 |

### `gemini-session` 导出 Gemini CLI 会话文件

```sh
relay gemini-session codex <id> -o session-agentrelay.json
gemini --session-file session-agentrelay.json
```
